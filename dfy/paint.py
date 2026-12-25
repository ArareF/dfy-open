"""画画（第 5 节，11-03）：几家画师（config.DRAW_PAINTERS）按优先级顺延，身体自己出网，用 .env 里各家的 key 或 Codex 订阅。

这里只管发请求、把图的字节、用量和花了多少交回来；顺延调度、参考图从哪来、群里的冷却、记账、放进工作室都在工具那层
（dfy/tools/draw.py），回放时换成按记录作答的实现（dfy/replay.py 的 ReplayPainter）。
每种接口一种画法（按画师的 api 分）：
- codex：经隔离 Unix 套接字调订阅版 Codex 内置生图，交回 PNG，无按量费用。
- openai：不带参考图走 generations（JSON），带了走 edits（multipart，image[] 几张）。
- gemini：generateContent，描述和参考图放进同一段，只要图；交回来的是 JPEG。
- xai：不带参考图走 generations，带了走 edits（均为 JSON，单图 image / 多图 images），按 cost_in_usd_ticks 记账。
一次请求有单家墙钟总时限（各画师 deadline，默认 config.DRAW_DEADLINE_SECONDS，同 dfy/web.py 边读边看表）。
"""

import base64
import json
import time

import httpx

from . import codex, config
from .llm import LLMError


class PaintError(RuntimeError):
    """没画成。接口已经交回用量的，顺延前仍要把这一次的账记下来。"""

    def __init__(self, message: str, *, spent: dict | None = None):
        super().__init__(message)
        self.spent = spent if spent is not None else {}


class Painter:
    def __init__(self, keys: dict[str, str], transport: httpx.BaseTransport | None = None,
                 deadline: float | None = None, *, codex_image: bool = False):
        """keys：环境变量名 → key（config.OPENAI_KEY_ENV 这些），按 DRAW_PAINTERS 顺序接上有配置的几家。"""
        self._keys = {name: keys[p["key_env"]] for name, p in config.DRAW_PAINTERS.items()
                      if p.get("key_env") and keys.get(p["key_env"])}
        self._codex = codex_image
        self.names = tuple(name for name, p in config.DRAW_PAINTERS.items()
                           if (codex_image if p["api"] == "codex" else name in self._keys))
        self._deadline = deadline
        self._http = httpx.Client(transport=transport, timeout=None)  # 超时按每次请求给

    def draw(self, by: str, prompt: str, shape: str, refs: list[tuple[bytes, str]]) -> dict:
        """请 by 画一张：{"data": 图的字节, "usage": 那家给的用量, "cost": 美元}。refs 是参考图（字节, 格式），可以没有。"""
        p = config.DRAW_PAINTERS[by]
        budget = self._deadline if self._deadline is not None else p.get("deadline", config.DRAW_DEADLINE_SECONDS)
        return _APIS[p["api"]](self, p, self._keys.get(by, ""), prompt, p["sizes"][shape], refs, budget)

    def _codex(self, _p: dict, _key: str, prompt: str, size: str, refs: list, budget: float) -> dict:
        try:
            return codex.draw(prompt, size, refs, budget)
        except (LLMError, ValueError) as e:
            raise PaintError(str(e)) from e

    def _openai(self, p: dict, key: str, prompt: str, size: str, refs: list, budget: float) -> dict:
        form = {"model": p["model"], "prompt": prompt, "quality": p["quality"], "size": size}
        headers = {"Authorization": f"Bearer {key}"}
        if refs:
            files = [("image[]", (f"ref{i}.{config.IMAGE_TYPES.get(mime, 'png')}", data, mime))
                     for i, (data, mime) in enumerate(refs, 1)]
            data = self._post(config.OPENAI_EDIT_URL, headers, _openai_error, budget, data=form, files=files)
        else:
            data = self._post(config.OPENAI_DRAW_URL, headers, _openai_error, budget, json=form)
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        spent = {"usage": usage, "cost": _openai_cost(p, usage)}
        try:
            image = base64.b64decode(data["data"][0]["b64_json"], validate=True)
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise PaintError("交回来的没有图", spent=spent) from e
        return {"data": image} | spent

    def _gemini(self, p: dict, key: str, prompt: str, ratio: str, refs: list, budget: float) -> dict:
        parts = [{"text": prompt}] + [{"inline_data": {"mime_type": mime, "data": base64.b64encode(d).decode("ascii")}}
                                      for d, mime in refs]
        body = {"contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseModalities": ["IMAGE"],
                                     "imageConfig": {"aspectRatio": ratio, "imageSize": p["image_size"]}}}
        data = self._post(config.GEMINI_DRAW_URL.format(model=p["model"]), {"x-goog-api-key": key}, _gemini_error,
                          budget, json=body)
        usage = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
        spent = {"usage": usage, "cost": _gemini_cost(p, usage)}
        feedback = data.get("promptFeedback")
        blocked = isinstance(feedback, dict) and feedback.get("blockReason")
        image, said, finish = None, [], None
        for c in data.get("candidates") or ():
            if not isinstance(c, dict):
                continue
            finish = finish or c.get("finishReason")
            for part in (c.get("content") or {}).get("parts") or ():
                if not isinstance(part, dict) or part.get("thought"):
                    continue
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data") and image is None:
                    try:
                        image = base64.b64decode(inline["data"], validate=True)
                    except (TypeError, ValueError) as e:
                        raise PaintError("交回来的图解不开", spent=spent) from e
                elif part.get("text"):
                    said.append(str(part["text"]))
        if image is None:
            if blocked or (finish and ("SAFETY" in finish or "PROHIBITED" in finish or finish == "BLOCKLIST")):
                raise PaintError("谷歌判这段描述（或参考图）按它的规定不能画", spent=spent)
            words = " ".join(said)[:200]
            raise PaintError(f"交回来的没有图{f'（它说：{words}）' if words else ''}", spent=spent)
        return {"data": image} | spent

    def _xai(self, p: dict, key: str, prompt: str, ratio: str, refs: list, budget: float) -> dict:
        body: dict = {"model": p["model"], "prompt": prompt, "aspect_ratio": ratio,
                      "resolution": p["resolution"], "quality": p["quality"], "response_format": "b64_json"}
        if refs:
            pics = [{"url": f"data:{mime};base64,{base64.b64encode(d).decode('ascii')}", "type": "image_url"}
                    for d, mime in refs]
            body["image" if len(pics) == 1 else "images"] = pics[0] if len(pics) == 1 else pics
            url = config.XAI_EDIT_URL
        else:
            url = config.XAI_DRAW_URL
        data = self._post(url, {"Authorization": f"Bearer {key}"}, _xai_error, budget, json=body)
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        spent = {"usage": usage, "cost": _xai_cost(usage)}
        try:
            item = data["data"][0]
            b64 = item.get("b64_json") if isinstance(item, dict) else None
            if not isinstance(b64, str) or not b64:
                raise ValueError
            image = base64.b64decode(b64, validate=True)
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise PaintError("交回来的没有图", spent=spent) from e
        return {"data": image} | spent

    def _post(self, url: str, headers: dict, error, budget: float, **body) -> dict:
        deadline = time.monotonic() + budget
        timeout = httpx.Timeout(budget, connect=min(budget, config.LLM_CONNECT_SECONDS))
        try:
            with self._http.stream("POST", url, headers=headers, timeout=timeout, **body) as r:
                raw = bytearray()
                for chunk in r.iter_bytes():
                    raw += chunk
                    if time.monotonic() > deadline:
                        raise httpx.TimeoutException(f"超过 {budget:g} 秒还没画完", request=r.request)
                text = bytes(raw).decode(r.encoding or "utf-8", errors="replace")
        except httpx.HTTPError as e:
            raise PaintError(f"{type(e).__name__}: {e}") from e
        if r.status_code != 200:
            raise PaintError(error(r.status_code, text))
        try:
            data = json.loads(text)
        except ValueError as e:
            raise PaintError("交回来的不是 JSON") from e
        if not isinstance(data, dict):
            raise PaintError("交回来的东西看不懂")
        return data


_APIS = {"codex": Painter._codex, "openai": Painter._openai, "gemini": Painter._gemini, "xai": Painter._xai}


def _err_body(text: str) -> dict:
    try:
        err = json.loads(text).get("error") or {}
    except (ValueError, AttributeError):
        err = {}
    return err if isinstance(err, dict) else {}


def _openai_error(status: int, text: str) -> str:
    """OpenAI 的报错说成她听得懂的话。鉴权类的原文可能带 key 的片段，不往外传。"""
    if status in (401, 403):
        return f"OpenAI HTTP {status}：鉴权没过"
    err = _err_body(text)
    code = str(err.get("code") or err.get("type") or "")
    message = str(err.get("message") or "")
    if code in ("insufficient_quota", "billing_hard_limit_reached"):
        return "OpenAI 那边的余额用完了"
    if code == "moderation_blocked":
        return "OpenAI 判这段描述（或参考图）按它的规定不能画"
    return f"OpenAI HTTP {status}：{message or text[:200]}"


def _gemini_error(status: int, text: str) -> str:
    """谷歌的报错说成她听得懂的话（同 dfy/compose.py）。鉴权类的原文可能带 key 的片段，不往外传。"""
    err = _err_body(text)
    message = str(err.get("message") or "")
    if status in (401, 403) or "API key" in message or "API_KEY" in text:
        return f"谷歌 HTTP {status}：鉴权没过"
    if status == 429 or err.get("status") == "RESOURCE_EXHAUSTED":
        return "谷歌那边的额度或频率到上限了"
    return f"谷歌 HTTP {status}：{message[:200] or text[:200]}"


def _xai_error(status: int, text: str) -> str:
    """xAI 的报错说成她听得懂的话（同 dfy/animate.py）。鉴权类的原文可能带 key 的片段，不往外传。"""
    if status in (401, 403):
        return f"xAI HTTP {status}：鉴权没过"
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = {}
    err = parsed.get("error") if isinstance(parsed, dict) else None
    code = str((err.get("code") if isinstance(err, dict) else parsed.get("code") if isinstance(parsed, dict) else "") or "")
    message = str((err.get("message") if isinstance(err, dict) else err if isinstance(err, str) else "") or "")
    if status == 429 or "quota" in code.lower() or "rate" in code.lower():
        return "xAI 那边的额度或频率到上限了"
    low = f"{code} {message}".lower()
    if any(k in low for k in ("moderation", "safety", "content_policy", "violat")):
        return "xAI 判这段描述（或参考图）按它的规定不能画"
    return f"xAI HTTP {status}：{message[:200] or text[:200]}"


def _openai_cost(p: dict, usage: dict) -> float:
    given = usage.get("input_tokens_details") if isinstance(usage.get("input_tokens_details"), dict) else {}
    image_in = given.get("image_tokens") or 0
    text_in = given.get("text_tokens", (usage.get("input_tokens") or 0) - image_in) or 0
    out = usage.get("output_tokens") or 0
    price = p["prices"]
    return (text_in * price["text_in"] + image_in * price["image_in"] + out * price["out"]) / 1e6


def _gemini_cost(p: dict, usage: dict) -> float:
    """谷歌：输入一个价；交回来的图一个价，思考和文字一个价。"""
    image_out = sum(d.get("tokenCount") or 0 for d in usage.get("candidatesTokensDetails") or ()
                    if isinstance(d, dict) and d.get("modality") == "IMAGE")
    text_out = (usage.get("candidatesTokenCount") or 0) - image_out + (usage.get("thoughtsTokenCount") or 0)
    price = p["prices"]
    return ((usage.get("promptTokenCount") or 0) * price["in"] + image_out * price["out"]
            + text_out * price["think"]) / 1e6


def _xai_cost(usage: dict) -> float:
    """xAI：直接按接口回报的 usage.cost_in_usd_ticks（1 美元 = 10^10 ticks）折算。"""
    ticks = usage.get("cost_in_usd_ticks")
    return ticks / config.XAI_COST_TICKS_PER_USD if isinstance(ticks, (int, float)) else 0.0
