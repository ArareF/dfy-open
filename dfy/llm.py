"""云端模型的薄 HTTP 层。每次调用（成败都算）经 on_call 交给身体记进事件表，插件和模型自己不写事件表。
交出去的 record 里，io 是原始响应（身体记成 model_io，属于病历），其余是花费等（记成 model_call）。

测试里注入 httpx.MockTransport，走真实的请求拼装和响应解析，但不出网、不花钱。
"""

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx

from . import config
from .clock import Clock

CallHook = Callable[[dict[str, Any]], None]


class LLMError(RuntimeError):
    """调模型没成：连不上、超时、HTTP 错、响应形状不对。模型层往外只抛这一种（第 13 节）。"""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # HTTP 状态码；不是 HTTP 错为 None


class InputBlockedError(LLMError):
    """输入被上游安全策略拦截（如 Gemini Decisions API 返回 HTTP 400 Input blocked）。
    属于单条内容触发安全审查，不是服务故障：熔断器不计失败，群图分类直接按擦边跳过。"""


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    # 超时按每次调用给（_post），这里不设
    return httpx.Client(transport=transport, timeout=None)


def request_hash(body: dict) -> str:
    """请求体的指纹。回放时比对它，就知道提示词变没变；请求全文不存，同一版代码能重新拼出来。"""
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _post(http: httpx.Client, url: str, body: dict, headers: dict, record: dict, budget: float) -> tuple[int, str]:
    """发请求，并把原始响应（或网络层报错）放进 record["io"]，由身体记成 model_io 事件。
    budget 是墙钟总时长：边读边看表，服务端排队时持续回的保活空行也算在里面（httpx 的超时只管每一步各自多久）。
    最坏是快到点时又卡住一次读超时，所以实际最多约两倍 budget。"""
    io = record["io"] = {"request_hash": request_hash(body)}
    deadline = time.monotonic() + budget
    timeout = httpx.Timeout(budget, connect=min(budget, config.LLM_CONNECT_SECONDS))
    try:
        with http.stream("POST", url, json=body, headers=headers, timeout=timeout) as r:
            data = bytearray()
            for chunk in r.iter_bytes():
                data += chunk
                if time.monotonic() > deadline:
                    raise httpx.TimeoutException(f"超过 {budget:g} 秒还没回完", request=r.request)
            text = bytes(data).decode(r.encoding or "utf-8", errors="replace")
    except httpx.HTTPError as e:
        io.update(exc=type(e).__name__, error=str(e))
        raise
    io.update(status=r.status_code, body=text)
    return r.status_code, text


def _call(http: httpx.Client, on_call: CallHook, name: str, url: str, headers: dict, body: dict, record: dict,
          budget: float, parse: Callable[[dict], Any]) -> Any:
    """一次调用的骨架：发请求 → 查状态 → 解析 → 记账 → finally 把记录交给身体。
    parse 拿到的是 JSON 对象，先记花费再检查内容（空内容也花了钱）。边界上的一切错都变成 LLMError；
    ok 只在全部解析完才为 True。"""
    try:
        status, text = _post(http, url, body, headers, record, budget)
        if status in (401, 403):
            # 鉴权类的报错原文可能带 key 的片段：不往外传，原文只在 model_io 里
            raise LLMError(f"{name} HTTP {status}：鉴权没过", status)
        if status != 200:
            raise LLMError(f"{name} HTTP {status}: {text[:200]}", status)
        data = json.loads(text)
        if not isinstance(data, dict):
            raise LLMError(f"{name} 返回的不是 JSON 对象")
        out = parse(data)
        record["ok"] = True
        return out
    except Exception as e:
        # 系统边界：响应形状不对（choices 是空的、usage 是 null……）、网络错，一律照实变成 LLMError
        record["ok"] = False
        record["error"] = str(e) or type(e).__name__
        if isinstance(e, LLMError):
            raise
        raise LLMError(record["error"]) from e
    finally:
        on_call(record)


def _bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _deadline(role: str) -> float:
    return config.LLM_DEADLINES.get(role) or config.LLM_BEATING_DEADLINES.get(role, config.LLM_DEADLINE_SECONDS)


def _retryable(e: LLMError) -> bool:
    return e.status == 429 or (e.status or 0) >= 500


class DeepSeek:
    def __init__(self, api_key: str, clock: Clock, on_call: CallHook, transport: httpx.BaseTransport | None = None):
        self._key = api_key
        self._clock = clock
        self._on_call = on_call
        self._http = _client(transport)

    def _send(self, role: str, model: str, body: dict, parse: Callable[[dict], Any]) -> Any:
        """发一次；短调用（看图、替身感知）遇到 429 / 5xx 歇一下再试（config.LLM_RETRIES），每次都单独记一笔。"""
        tries = config.LLM_RETRIES.get(role, 0)
        while True:
            record = {"role": role, "provider": "deepseek", "model": model, "ok": False, "cost": 0.0}
            try:
                return _call(self._http, self._on_call, "DeepSeek", config.DEEPSEEK_URL, _bearer(self._key), body,
                             record, _deadline(role), lambda data: parse(data, record))
            except LLMError as e:
                if tries <= 0 or not _retryable(e):
                    raise
                tries -= 1
                self._clock.wait_until(self._clock.now() + timedelta(seconds=config.LLM_RETRY_SECONDS),
                                       threading.Event())

    def _usage(self, model: str, data: dict, record: dict) -> dict:
        usage = data.get("usage") or {}
        record.update(_deepseek_usage(model, usage, self._clock.now()), served_model=data.get("model"))
        return usage

    def chat(self, role: str, model: str, messages: list[dict], *, thinking: bool,
             max_tokens: int, effort: str | None = None, json_mode: bool = False, cut_note: str = "") -> str:
        """单轮对话，返回正文。写满 max_tokens 被截断时：JSON 模式算没成（半截 JSON 解析不了），
        文字照原样给、末尾接上 cut_note（看图写下的样子会进档案，得照实标出没写完）。"""
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "thinking": {"type": "enabled" if thinking else "disabled"},
            "stream": False,
        }
        if thinking and effort:
            body["reasoning_effort"] = effort
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        def parse(data: dict, record: dict) -> str:
            self._usage(model, data, record)
            choice = data["choices"][0]
            finish = record["finish"] = choice.get("finish_reason") or ""
            content = choice["message"].get("content") or ""
            if not content.strip():
                raise LLMError("DeepSeek 返回了空内容")
            if finish == "length":
                if json_mode:
                    raise LLMError("DeepSeek 写到一半被截断了，JSON 不完整")
                content = content.rstrip() + cut_note
            return content

        return self._send(role, model, body, parse)

    def turn(self, role: str, model: str, system: str, messages: list[dict], tools: list[dict], *,
             effort: str, max_tokens: int, quiet: bool = False, tool_choice: str | None = None) -> "Turn":
        """会话里的一轮：思考开着、带工具，不用 JSON 模式。messages 原样发出去
        （历史 assistant 的 reasoning_content 要在里面，DeepSeek 带 tools 时要求回传）。
        quiet：想过了、正文空着、什么都没调也算安静的一轮（她醒着时都这样，11-14；夜里、歇下来整理时不算，照旧是没想成）。
        tool_choice：不传时请求原样发出；面对面提醒过"有话没说"后的那一轮传 "none"（tools 照原样发）。"""
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "system", "content": system}] + list(messages),
            "tools": tools,
            "max_tokens": max_tokens,
            "thinking": {"type": "enabled"},
            "reasoning_effort": effort,
            "stream": False,
        }
        if tool_choice is not None:
            body["tool_choice"] = tool_choice

        def parse(data: dict, record: dict) -> Turn:
            usage = self._usage(model, data, record)
            choice = data["choices"][0]
            finish = record["finish"] = choice.get("finish_reason") or ""
            return _turn(choice["message"], finish, usage.get("prompt_tokens", 0), quiet,
                         usage.get("completion_tokens", 0))

        return self._send(role, model, body, parse)


@dataclass(frozen=True)
class Turn:
    """会话里它的一轮：正文（它的思考）、思考内容、工具调用（原样，回传要用）。"""
    content: str
    reasoning: str
    tool_calls: tuple[dict, ...]  # id、type、function.name、function.arguments（JSON 字符串）
    finish: str
    prompt_tokens: int
    output_tokens: int = 0  # 这一轮她写了多少（思考、正文、工具调用）：停顿按它和眼前新增的算（state.Strand）


def _turn(msg: dict, finish: str, prompt_tokens: int, quiet: bool = False, output_tokens: int = 0) -> Turn:
    calls = []
    for i, c in enumerate(msg.get("tool_calls") or []):
        fn = dict(c.get("function") or {})
        args = fn.get("arguments")
        if not isinstance(args, str):
            fn["arguments"] = json.dumps(args if args is not None else {}, ensure_ascii=False)
        calls.append({"id": c.get("id") or f"call_{i}", "type": c.get("type") or "function", "function": fn})
    content = msg.get("content") or ""
    if finish == "length":
        for c in calls:
            try:
                json.loads(c["function"]["arguments"] or "{}")
            except json.JSONDecodeError as e:
                raise LLMError(f"想到一半被截断了，工具参数不完整：{c['function'].get('name')}") from e
    reasoning = msg.get("reasoning_content") or ""
    # 正文空着、也没调工具：quiet 时想过了就算安静的一轮（没话说就不说）；
    # 连思考都没有、或者想到一半被截断的，照旧算没想成。不是 quiet（夜里、歇下来整理）一律算没想成
    if not content.strip() and not calls and not (quiet and reasoning.strip() and finish != "length"):
        raise LLMError("DeepSeek 返回了空内容，也没有调工具")
    return Turn(content, reasoning, tuple(calls), finish, int(prompt_tokens or 0), int(output_tokens or 0))


def _deepseek_usage(model: str, usage: dict, now: datetime) -> dict:
    prices = config.DEEPSEEK_PRICES_PEAK[model]
    factor = 1.0 if is_peak(now) else config.DEEPSEEK_OFFPEAK_FACTOR
    hit = usage.get("prompt_cache_hit_tokens", 0)
    miss = usage.get("prompt_cache_miss_tokens", usage.get("prompt_tokens", 0) - hit)
    out = usage.get("completion_tokens", 0)
    cost = (hit * prices["hit"] + miss * prices["miss"] + out * prices["out"]) / 1e6 * factor
    return {"input_tokens": hit + miss, "cache_hit_tokens": hit, "output_tokens": out, "cost": cost}


def is_peak(now: datetime) -> bool:
    utc = now.astimezone(timezone.utc)
    if utc.weekday() >= 5:
        return False
    return any(start <= utc.hour < end for start, end in config.DEEPSEEK_PEAK_HOURS_UTC)


def parse_json(content: str) -> dict:
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        # 模型偶尔把结构里的逗号、冒号写成全角；只修字符串外面的，字符串里的中文标点不动
        try:
            data = json.loads(_ascii_structure(content))
        except json.JSONDecodeError as e:
            raise LLMError(f"JSON 解析失败：{content[:200]}") from e
    if not isinstance(data, dict):
        raise LLMError(f"期望 JSON 对象，拿到 {type(data).__name__}")
    return data


_FULLWIDTH = {"，": ",", "：": ":"}


def _ascii_structure(content: str) -> str:
    out, in_str, escaped = [], False, False
    for ch in content:
        if in_str:
            if ch == '"' and not escaped:
                in_str = False
            escaped = ch == "\\" and not escaped
        elif ch == '"':
            in_str = True
        else:
            ch = _FULLWIDTH.get(ch, ch)
        out.append(ch)
    return "".join(out)


class Jev:
    """OpenRouter 上的 TypeSafe JEV：POST /api/alpha/decisions，state + questions → answers。"""

    def __init__(self, api_key: str, on_call: CallHook, transport: httpx.BaseTransport | None = None):
        self._key = api_key
        self._on_call = on_call
        self._http = _client(transport)

    def decide(self, state: Any, questions: dict[str, dict]) -> dict[str, dict]:
        body = {"model": config.JEV_MODEL, "state": state, "questions": questions}
        record = {"role": "perceive", "provider": "openrouter", "model": config.JEV_MODEL, "ok": False, "cost": 0.0}

        def parse(data: dict) -> dict[str, dict]:
            usage = data.get("usage") or {}
            cost = usage.get("cost")
            if cost is None:
                cost = usage.get("input_tokens", 0) * config.JEV_PRICE_PER_M_INPUT / 1e6
            # 钉死的 typesafe/jev-1.14 实际落到带日期的版本（如 jev-1.14-20261014），记下来以便发现版本漂移
            record.update(cost=cost, input_tokens=usage.get("input_tokens", 0),
                          output_tokens=usage.get("output_tokens", 0), served_model=data.get("model"))
            answers = data["answers"]
            if not isinstance(answers, dict):
                raise LLMError(f"JEV 的 answers 不是对象：{str(answers)[:200]}")
            return answers

        return _call(self._http, self._on_call, "JEV", config.JEV_URL, _bearer(self._key), body, record,
                     config.JEV_DEADLINE_SECONDS, parse)


class GeminiDecision:
    """谷歌的 Decisions API（11-13）：和 JEV 一样是 questions → answers，输入可以带图、带声音。
    blocks 是内容块（{"type": "text", "text"} / {"type": "image", "mime_type", "data", "resolution"}）。"""

    def __init__(self, api_key: str, on_call: CallHook, transport: httpx.BaseTransport | None = None):
        self._key = api_key
        self._on_call = on_call
        self._http = _client(transport)

    def decide(self, blocks: list[dict], questions: dict[str, dict]) -> dict[str, dict]:
        body = {"model": config.GEMINI_DECISION_MODEL, "input": blocks, "questions": questions}
        record = {"role": "perceive", "provider": "google", "model": config.GEMINI_DECISION_MODEL, "ok": False,
                  "cost": 0.0}

        def parse(data: dict) -> dict[str, dict]:
            tokens = (data.get("usage") or {}).get("total_input_tokens") or 0
            record.update(cost=tokens * config.GEMINI_DECISION_PRICE_PER_M_INPUT / 1e6, input_tokens=tokens,
                          output_tokens=0)
            answers = data["answers"]
            if not isinstance(answers, dict):
                raise LLMError(f"Gemini Decision 的 answers 不是对象：{str(answers)[:200]}")
            return answers

        try:
            return _call(self._http, self._on_call, "Gemini Decision", config.GEMINI_DECISION_URL,
                         {"x-goog-api-key": self._key}, body, record, config.GEMINI_DECISION_DEADLINE_SECONDS, parse)
        except LLMError as e:
            msg = str(e)
            if e.status == 400 and ("Input blocked" in msg or "Prohibited Use" in msg):
                raise InputBlockedError(msg, e.status) from e
            raise


def _claude_usage(model: str, usage: dict) -> dict:
    """Claude 的用量和花费。input_tokens 记总共看了多少（含读写缓存）；用过缓存才记 cache_hit_tokens。"""
    prices = config.CLAUDE_PRICES[model]
    plain, wrote, read = (usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                      "cache_read_input_tokens"))
    out = usage.get("output_tokens") or 0  # 思考也算在里面
    searches = (usage.get("server_tool_use") or {}).get("web_search_requests") or 0
    cost = (plain * prices["in"] + wrote * prices["write"] + read * prices["read"] + out * prices["out"]) / 1e6
    return ({"cost": cost + searches * config.CLAUDE_SEARCH_PRICE_USD, "input_tokens": plain + wrote + read,
             "output_tokens": out} | ({"cache_hit_tokens": read} if read else {})
            | ({"searches": searches} if searches else {}))


def _claude_image(url: str) -> dict:
    """data:image/png;base64,... 换成 Claude 的图。"""
    head, data = url.split(",", 1)
    return {"type": "image", "source": {"type": "base64", "media_type": head[5:].split(";")[0], "data": data}}


@dataclass(frozen=True)
class Step:
    """子代理的一轮：说的话、要调的工具（id、名字、参数），和这一轮怎么停的。
    stop：tools 要调工具 / done 说完了 / pause 服务端工具循环到头，接着发就行 / cut 写满上限 / refused 拒答。"""
    text: str
    calls: tuple[tuple[str, str, Any], ...]
    stop: str


@dataclass(frozen=True)
class ToolAnswer:
    """工具调用的结果：文字，和 images（[{"data": base64, "mime": ...}]）。"""
    call_id: str
    text: str
    is_error: bool = False
    images: tuple[dict, ...] = ()


def _claude_refused(model: str) -> str:
    """拒答时的报错：没有服务端换模型重跑的（config.CLAUDE_NO_FALLBACK_MODELS）不提换模型。"""
    if model in config.CLAUDE_NO_FALLBACK_MODELS:
        return "Claude 拒答了"
    return "Claude 拒答了（换模型重跑也没成）"


class Claude:
    """Anthropic 的 Messages API：夜里的校对员（dfy/nightcheck.py）、看图、子代理（dfy/helper.py）。
    拒答时服务端换模型重跑（fallbacks: default；config.CLAUDE_NO_FALLBACK_MODELS 里的模型没有这项，不带）；
    还是拒答、写满 max_tokens 被截断，都算没成（子代理由它自己看 stop）。"""

    provider = "anthropic"
    searches = True  # 自带网页搜索和抓取（服务端工具），子代理不用另给

    def __init__(self, api_key: str, on_call: CallHook, transport: httpx.BaseTransport | None = None):
        self._key = api_key
        self._on_call = on_call
        self._http = _client(transport)

    def _send(self, role: str, model: str, body: dict, parse: Callable[[dict, str], Any]) -> Any:
        fallback = model not in config.CLAUDE_NO_FALLBACK_MODELS
        headers = {"x-api-key": self._key, "anthropic-version": config.CLAUDE_API_VERSION}
        if fallback:
            headers["anthropic-beta"] = config.CLAUDE_FALLBACK_BETA
        record = {"role": role, "provider": self.provider, "model": model, "ok": False, "cost": 0.0}

        def parsed(data: dict) -> Any:
            stop = record["finish"] = data.get("stop_reason") or ""
            record.update(_claude_usage(model, data.get("usage") or {}), served_model=data.get("model"))
            return parse(data, stop)

        return _call(self._http, self._on_call, "Claude", config.ANTHROPIC_URL, headers,
                     body | {"model": model} | ({"fallbacks": "default"} if fallback else {}), record,
                     _deadline(role), parsed)

    def ask_json(self, role: str, system: str, content: str, schema: dict) -> dict:
        body = {
            "max_tokens": config.CLAUDE_MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": config.CLAUDE_EFFORT, "format": {"type": "json_schema", "schema": schema}},
        }

        def parse(data: dict, stop: str) -> dict:
            if stop == "refusal":
                raise LLMError(_claude_refused(config.CLAUDE_MODEL))
            if stop == "max_tokens":
                raise LLMError("Claude 写到一半被截断了，JSON 不完整")
            text = next(b["text"] for b in data["content"] if b.get("type") == "text")
            out_json = json.loads(text)
            if not isinstance(out_json, dict):
                raise LLMError(f"Claude 返回的不是 JSON 对象：{text[:200]}")
            return out_json

        return self._send(role, config.CLAUDE_MODEL, body, parse)

    def describe(self, role: str, model: str, system: str, parts: list[dict], *, effort: str, max_tokens: int,
                 cut_note: str = "") -> str:
        """看一眼图，写一段文字。parts 是 OpenAI 格式（text / image_url，图是 data URL）。"""
        content = [_claude_image(p["image_url"]["url"]) if p["type"] == "image_url" else p for p in parts]
        body: dict = {"max_tokens": max_tokens, "messages": [{"role": "user", "content": content}],
                      "output_config": {"effort": effort}}
        if system:
            body["system"] = system

        def parse(data: dict, stop: str) -> str:
            if stop == "refusal":
                raise LLMError(_claude_refused(model))
            text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
            if not text.strip():
                raise LLMError("Claude 返回了空内容")
            return text.rstrip() + cut_note if stop == "max_tokens" else text

        return self._send(role, model, body, parse)

    def talk(self, system: str, task: str, tools: list[dict]) -> "_ClaudeTalk":
        return _ClaudeTalk(self, system, task, tools)


class _ClaudeTalk:
    """子代理的一段对话：只往后追加，回传整段回复（思考块要原样带回去）；顶层开自动缓存。"""

    def __init__(self, claude: Claude, system: str, task: str, tools: list[dict]):
        self._claude = claude
        self._messages: list[dict] = [{"role": "user", "content": task}]
        self._body = {
            "max_tokens": config.HELPER_MAX_TOKENS, "system": system, "cache_control": {"type": "ephemeral"},
            "output_config": {"effort": config.HELPER_EFFORT},
            "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["schema"]} for t in tools]
            + [{"type": "web_search_20260209", "name": "web_search"}, {"type": "web_fetch_20260209", "name": "web_fetch"}],
        }

    def step(self, role: str) -> Step:
        def parse(data: dict, stop: str) -> Step:
            content = data["content"]
            self._messages.append({"role": "assistant", "content": content})
            text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
            calls = tuple((b["id"], b["name"], b.get("input") or {}) for b in content if b.get("type") == "tool_use")
            how = {"tool_use": "tools", "pause_turn": "pause", "max_tokens": "cut", "refusal": "refused"}.get(stop, "done")
            return Step(text, calls, how)

        return self._claude._send(role, config.HELPER_MODEL, self._body | {"messages": list(self._messages)}, parse)

    def answer(self, results: list[ToolAnswer], note: str = "") -> None:
        content: list[dict] = []
        for r in results:
            blocks = [{"type": "text", "text": r.text or "（没有输出）"}]
            blocks += [{"type": "image", "source": {"type": "base64", "media_type": p["mime"], "data": p["data"]}}
                       for p in r.images]
            content.append({"type": "tool_result", "tool_use_id": r.call_id, "content": blocks, "is_error": r.is_error})
        if note:
            content.append({"type": "text", "text": note})
        self._messages.append({"role": "user", "content": content})


class OpenAICompat:
    """兼容 OpenAI 接口的一家（config.ASSIST_PROVIDERS）：当校对员和子代理；填了 look 的还细看图。改 .env 的 DFY_ASSIST 就切过来。"""

    searches = False  # 没有服务端搜索：子代理的搜索和抓取由身体的 Web 接（dfy/helper.py）

    def __init__(self, name: str, api_key: str, clock: Clock, on_call: CallHook,
                 transport: httpx.BaseTransport | None = None):
        self.provider = name
        self._entry = config.ASSIST_PROVIDERS[name]
        self._key = api_key
        self._clock = clock
        self._on_call = on_call
        self._http = _client(transport)

    @property
    def look(self) -> tuple[str, str] | None:
        """这家细看图用的（模型, 思考挡）；没有就是不看图（config.ASSIST_PROVIDERS 的 look）。"""
        return self._entry.get("look")

    def _send(self, role: str, body: dict, parse: Callable[[dict], Any], model: str | None = None) -> Any:
        model = model or self._entry["model"]
        record = {"role": role, "provider": self.provider, "model": model, "ok": False, "cost": 0.0}

        def parsed(data: dict) -> Any:
            usage = data.get("usage") or {}
            prices = self._entry["prices"]
            if prices is None:  # 按 DeepSeek 的峰谷价算
                record.update(_deepseek_usage(model, usage, self._clock.now()))
            else:
                prices = prices[model]
                given = usage.get("prompt_tokens") or 0
                hit = (usage.get("prompt_cache_hit_tokens")
                       or (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
                # 写出来的含思考：Gemini 的 completion_tokens 不含思考（11-28 实测），总数减输入才是；DeepSeek 两种算法一样
                out = max(usage.get("completion_tokens") or 0, (usage.get("total_tokens") or 0) - given)
                record.update(input_tokens=given, cache_hit_tokens=hit, output_tokens=out,
                              cost=(hit * prices["hit"] + (given - hit) * prices["miss"] + out * prices["out"]) / 1e6)
            record["served_model"] = data.get("model")
            return parse(data)

        return _call(self._http, self._on_call, self.provider, self._entry["url"], _bearer(self._key),
                     {"model": model, "stream": False} | self._entry.get("extra", {}) | body, record,
                     _deadline(role), parsed)

    def describe(self, role: str, model: str, system: str, parts: list[dict], *, effort: str, max_tokens: int,
                 cut_note: str = "") -> str:
        """看一眼图，写一段文字（同 Claude.describe）。parts 是 OpenAI 格式（text / image_url，图是 data URL）。"""
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": parts}]
        body = {"max_tokens": max_tokens, "reasoning_effort": effort, "messages": messages}

        def parse(data: dict) -> str:
            choice = data["choices"][0]
            if choice.get("finish_reason") == "content_filter":
                raise LLMError(f"{self.provider} 不肯看这张图")
            text = choice["message"].get("content") or ""
            if not text.strip():
                raise LLMError(f"{self.provider} 返回了空内容")
            return text.rstrip() + cut_note if choice.get("finish_reason") == "length" else text

        return self._send(role, body, parse, model)

    def ask_json(self, role: str, system: str, content: str, schema: dict) -> dict:
        wanted = f"{system}\n\n只回一个 JSON 对象，符合这个 schema：\n{json.dumps(schema, ensure_ascii=False)}"
        body = {"max_tokens": config.CLAUDE_MAX_TOKENS, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": wanted}, {"role": "user", "content": content}]}

        def parse(data: dict) -> dict:
            choice = data["choices"][0]
            if choice.get("finish_reason") == "length":
                raise LLMError(f"{self.provider} 写到一半被截断了，JSON 不完整")
            return parse_json(choice["message"].get("content") or "")

        return self._send(role, body, parse)

    def talk(self, system: str, task: str, tools: list[dict]) -> "_OpenAITalk":
        return _OpenAITalk(self, system, task, tools)


class _OpenAITalk:
    """子代理的一段对话，OpenAI 的格式。思考（reasoning_content）要回传：DeepSeek 带 tools 时要求。"""

    def __init__(self, owner: OpenAICompat, system: str, task: str, tools: list[dict]):
        self._owner = owner
        self._messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": task}]
        self._tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                         "parameters": t["schema"]}} for t in tools]

    def step(self, role: str) -> Step:
        body = {"messages": list(self._messages), "tools": self._tools, "max_tokens": config.HELPER_MAX_TOKENS}

        def parse(data: dict) -> Step:
            choice = data["choices"][0]
            msg = choice["message"]
            self._messages.append({k: v for k, v in msg.items() if v is not None})
            calls = []
            for i, c in enumerate(msg.get("tool_calls") or ()):
                fn = c.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = None  # 参数坏了：check_args 照实交回去，让它重写
                calls.append((c.get("id") or f"call_{i}", fn.get("name") or "", args))
            finish = choice.get("finish_reason") or ""
            how = "tools" if calls else {"length": "cut", "content_filter": "refused"}.get(finish, "done")
            return Step(msg.get("content") or "", tuple(calls), how)

        return self._owner._send(role, body, parse)

    def answer(self, results: list[ToolAnswer], note: str = "") -> None:
        for r in results:
            text = r.text or "（没有输出）"
            content: Any = text
            if r.images:
                content = [{"type": "text", "text": text}] + [
                    {"type": "image_url", "image_url": {"url": f"data:{p['mime']};base64,{p['data']}"}} for p in r.images]
            self._messages.append({"role": "tool", "tool_call_id": r.call_id, "content": content})
        if note:
            self._messages.append({"role": "user", "content": note})
