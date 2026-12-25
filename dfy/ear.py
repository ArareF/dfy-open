"""耳朵：她自己听不到声音（DeepSeek 只收文字和图），由专门的模型听写成文字给她。

- 他发的语音：voice，听写 + 听起来怎样（语气、语速、背景），到的时候在聊天软件那条线程里听（dfy/hear.py 的 hear；
  没接、没听成退回本地 whisper）。
- 工作室里的音频：listen，替她听（比喻、场景、按时间走一遍）；她写了想要什么样的，再对照着听一遍说哪里不像。
  先不告诉它她想要什么，免得意图带偏耳朵（dfy/tools/listen.py）。
- 视频里的一段（逛·听，dfy/tools/external.py）：同一个 listen，换 ear_clip 的问法（照实按时间听写，再说音乐、环境声、语气），
  按 SURF_LISTEN_MAX_SECONDS 截。
- 替客户端写声音（dfy/relay.py）：write_sound 把客户端录到的一段写成听写和"听起来是什么"，只写不判
  （对不对她说由判断接口判）；听写时带上最近几句对话和那台的画面写成的那一句（11-23）。画面写成一句不归这里（11-20 改给 Claude Haiku、退 DeepSeek flash，见 dfy/relay.py）。
  麦克风通过人声检测后和电脑声音一样，先交给 OpenRouter（CheapEar），没成再交给 Gemini。
  替客户端用的这两只耳朵都接 on_call：每次请求交一条调用记录（同别的模型客户端），花费照记录记。

交出去之前一律用 ffmpeg 转成 16k 单声道 opus、截到上限（clip）：格式统一，也顺手量出多长。
listen 时同一份解好的 PCM 再交给本地分类模型认是什么声音（11-08，dfy/tags.py），读数和 Gemini 写的一起交回。
请求不留存（store: false）：他的声音不在谷歌那边多放 55 天。回放时换成按记录作答的（dfy/replay.py 的 ReplayEar）。
"""

import base64
import json
import subprocess

import httpx

from . import config, prompting
from .compose import post
from .llm import CallHook, LLMError, _bearer, _call
from .tags import TagError

OPUS = "audio/ogg"
VOICE_SCHEMA = {"type": "object", "properties": {"transcript": {"type": "string"}, "sound": {"type": "string"}},
                "required": ["transcript", "sound"]}


def duration(seconds: float) -> str:
    """多长，说成"26秒""3分4秒"（语音消息、listen 共用）。"""
    s = max(1, round(seconds))
    return f"{s // 60}分{s % 60}秒" if s >= 60 else f"{s}秒"


class EarError(RuntimeError):
    """解不开这段声音、连不上、超时、谷歌报错、交回来的看不懂。cost：请求已经花了的钱（交回来的看不懂、是空的时候）；
    接住它的那边照实记进花费（listen 事件的 cost、语音那一项的 cost），不因为没听成就当没花。"""

    def __init__(self, message: str, cost: float = 0.0):
        super().__init__(message)
        self.cost = cost


def clip(data: bytes, max_seconds: int) -> tuple[bytes, bytes, float, bool]:
    """转成 16k 单声道 opus，只要开头 max_seconds 秒：（opus 字节, 截好的 16 位 PCM, 秒数, 截没截）。不许网络协议。"""
    rate = config.EAR_SAMPLE_RATE
    pcm = _ffmpeg(["-i", "pipe:0", "-t", str(max_seconds + 1), "-vn", "-ac", "1", "-ar", str(rate),
                   "-f", "s16le", "pipe:1"], data)
    limit = max_seconds * rate * 2  # 16 位，一个采样两字节
    cut = len(pcm) > limit
    pcm = pcm[:limit]
    if not pcm:
        raise EarError("这段声音是空的")
    opus = _ffmpeg(["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0", "-c:a", "libopus",
                    "-b:a", config.EAR_BITRATE, "-f", "ogg", "pipe:1"], pcm)
    return opus, pcm, len(pcm) / (rate * 2), cut


def _ffmpeg(args: list[str], data: bytes) -> bytes:
    try:
        done = subprocess.run(["ffmpeg", "-v", "error", "-protocol_whitelist", "pipe", "-threads", "1", *args],
                              input=data, capture_output=True, timeout=config.EAR_FFMPEG_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise EarError(f"解不开这段声音（{type(e).__name__}）") from e
    if done.returncode != 0:
        why = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise EarError("解不开这段声音" + (f"（{why[-1][:200]}）" if why else ""))
    return done.stdout


def cost(usage: dict) -> float:
    """按谷歌交回的 usage 算钱。输出和思考分两项记着（文档没写输出含不含思考），加起来算，宁可多算。"""
    price_in, price_out = config.EAR_PRICE
    tokens_in = usage.get("total_input_tokens") or 0
    tokens_out = (usage.get("total_output_tokens") or 0) + (usage.get("total_thought_tokens") or 0)
    return round((tokens_in * price_in + tokens_out * price_out) / 1_000_000, 6)


def _write_asked(recent: str, screen: str) -> str:
    """两条听写路径共用的基础提示，有最近几句对话和画面描述就带上。"""
    before = "\n\n".join(part for part in (f"最近几句对话：\n{recent}" if recent else "",
                                           f"他那边的画面：{screen}" if screen else "") if part)
    asked = prompting.render("ear_write")
    if before:
        asked = f"{asked.rstrip()}\n\n{prompting.render('ear_write_before', before=before)}"
    return asked


def _written(text: str, spent: float) -> tuple[str, str]:
    """交回来的听写解开：（听写, 听起来怎样）。看不懂抛 EarError（钱已经花了，照记）。
    前后多写了字（包了一层代码块之类）时只取最外面那对大括号里的。"""
    start, end = text.find("{"), text.rfind("}")
    try:
        got = json.loads(text[start:end + 1] if 0 <= start < end else text)
        return str(got["transcript"]).strip(), str(got["sound"]).strip()
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise EarError("交回来的听写看不懂", spent) from e


class Ear:
    def __init__(self, key: str, transport: httpx.BaseTransport | None = None,
                 deadline: float = config.EAR_DEADLINE_SECONDS, tagger=None, on_call: CallHook | None = None):
        """tagger：认是什么声音（PCM -> 读数，dfy/tags.py 的 tag），没装模型为 None，listen 就只有 Gemini 写的。
        on_call：每次请求交一条调用记录（替客户端写声音时接 dfy/relay.py 的 Calls）；不接就只在交回的结果里报花费。"""
        self._key = key
        self._tagger = tagger
        self._deadline = deadline
        self._on_call = on_call
        self._http = httpx.Client(transport=transport, timeout=None)  # 超时按每次请求给

    def voice(self, data: bytes) -> dict:
        """听他的一条语音：{"text" 听写, "sound" 听起来怎样, "seconds", "cut", "cost", "usage"}。"""
        return self._heard(prompting.render("ear_voice"), data, config.HEAR_MAX_SECONDS)

    def _heard(self, asked: str, data: bytes, max_seconds: int, schema: dict = VOICE_SCHEMA) -> dict:
        audio, _, seconds, cut = clip(data, max_seconds)
        text, spent, usage = self._ask([asked, audio], config.EAR_VOICE_THINKING, config.EAR_VOICE_MAX_TOKENS, schema)
        heard, sound = _written(text, spent)
        return {"text": heard, "sound": sound, "seconds": seconds, "cut": cut, "cost": spent, "usage": usage}

    def listen(self, data: bytes, want: str = "", prompt: str = "ear_listen",
               max_seconds: int = config.LISTEN_MAX_SECONDS) -> dict:
        """替她听一段：{"text" 听到的, "compare" 对照她想要的（没写想要什么为空）, "tags" 分类模型的读数（没装为空）,
        "seconds", "cut", "cost", "usage"}。对照、分类没成不算没听成：听到的照样交回，compare_error、tags_error 写原因。
        prompt：第一遍用哪个问法（工作室·听是 ear_listen，逛·听是 ear_clip）；max_seconds：只听开头这么长。"""
        audio, pcm, seconds, cut = clip(data, max_seconds)
        heard, spent, usage = self._ask([prompting.render(prompt), audio], config.EAR_LISTEN_THINKING,
                                        config.EAR_LISTEN_MAX_TOKENS)
        if not heard.strip():
            raise EarError("它什么都没写回来", spent)
        got = {"text": heard.strip(), "compare": "", "tags": [], "seconds": seconds, "cut": cut, "cost": spent,
               "usage": [usage]}
        if self._tagger is not None:
            try:
                got["tags"] = self._tagger(pcm)
            except TagError as e:
                got["tags_error"] = str(e)
        if want:
            try:
                compare, more, usage = self._ask([prompting.render("ear_compare", want=want, heard=heard), audio],
                                                 config.EAR_LISTEN_THINKING, config.EAR_LISTEN_MAX_TOKENS)
            except EarError as e:
                return got | {"compare_error": str(e), "cost": round(spent + e.cost, 6)}
            got |= {"compare": compare.strip(), "cost": round(spent + more, 6), "usage": [*got["usage"], usage]}
        return got

    def write_sound(self, data: bytes, recent: str = "", screen: str = "") -> dict:
        """替客户端写一段声音：{"text" 听写, "sound" 听起来是什么, "seconds", "cut", "cost", "usage"}。
        只写不判：说完没有、是不是对她说的，都不在这里（电视、视频里的人声在听写里照旧标出来）。
        recent、screen：这段声音之前的最近几句对话、那台的画面写成的那一句，给它分辨同音字和行话（有哪样带哪样，
        都没有就照原来的问）。11-23 拿 25 句真录音比过：短句、行话原来常被写成别的话，带上以后意思对的从约 13 句到约 20 句，
        没照着这两样编；问法改之前先重新比。"""
        return self._heard(_write_asked(recent, screen), data,
                           config.PET_SOUND_MAX_SECONDS + config.PET_SOUND_SLACK_SECONDS)

    def _ask(self, parts: list, thinking: str, max_tokens: int, schema: dict | None = None) -> tuple[str, float, dict]:
        """一次请求：parts 里字符串是文字、字节是 opus、（格式, 字节）是图。交回（写的字, 花了多少, usage）。"""
        given = [{"type": "text", "text": p} if isinstance(p, str) else
                 {"type": "image", "mime_type": p[0], "data": base64.b64encode(p[1]).decode("ascii")}
                 if isinstance(p, tuple) else
                 {"type": "audio", "mime_type": OPUS, "data": base64.b64encode(p).decode("ascii")} for p in parts]
        body = {"model": config.EAR_MODEL, "input": given, "store": False,
                "generation_config": {"thinking_level": thinking, "max_output_tokens": max_tokens}}
        if schema is not None:
            body["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}
        try:
            data = post(self._http, self._key, body, self._deadline, EarError)
        except EarError as e:
            self._called(False, 0.0, {}, str(e))
            raise
        texts = [str(block["text"]) for step in data.get("steps") or () if isinstance(step, dict)
                 and step.get("type", "model_output") == "model_output"
                 for block in step.get("content") or () if isinstance(block, dict)
                 and block.get("type") == "text" and block.get("text")]
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        usage = {k: usage[k] for k in ("total_input_tokens", "total_output_tokens", "total_thought_tokens")
                 if isinstance(usage.get(k), int)}
        spent = cost(usage)
        self._called(True, spent, usage)
        return "".join(texts), spent, usage

    def _called(self, ok: bool, spent: float, usage: dict, error: str = "") -> None:
        """接了 on_call 就交一条调用记录（同 dfy/llm.py 那几样的口径：输出含思考）。"""
        if self._on_call is None:
            return
        self._on_call({"role": "relay", "provider": "google", "model": config.EAR_MODEL, "ok": ok, "cost": spent,
                       "input_tokens": usage.get("total_input_tokens") or 0,
                       "output_tokens": (usage.get("total_output_tokens") or 0) + (usage.get("total_thought_tokens") or 0)}
                      | ({"error": error} if error else {}))


class CheapEar:
    """替客户端写麦克风和电脑声音：在 Ear.write_sound 的情景后追加中日原文要求，交回的格式一样。
    不思考；请求里要 provider 不留存（data_collection: deny），同 Gemini 那边的 store: false。
    出错、超时、交回的看不懂都抛 EarError（dfy/relay.py 当场交给 Gemini）；调用记录交给 on_call，花费照记录记。"""

    def __init__(self, key: str, on_call: CallHook, transport: httpx.BaseTransport | None = None,
                 deadline: float = config.EAR_CHEAP_DEADLINE_SECONDS):
        self._key = key
        self._on_call = on_call
        self._deadline = deadline
        self._http = httpx.Client(transport=transport, timeout=None)  # 超时按每次请求给

    def write_sound(self, data: bytes, recent: str = "", screen: str = "") -> dict:
        audio, _, seconds, cut = clip(data, config.PET_SOUND_MAX_SECONDS + config.PET_SOUND_SLACK_SECONDS)
        asked = _write_asked(recent, screen) + "\n\n" + prompting.render("ear_write_languages").strip()
        body = {"model": config.EAR_CHEAP_MODEL,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": asked},
                    {"type": "input_audio", "input_audio": {"data": base64.b64encode(audio).decode("ascii"),
                                                            "format": "ogg"}}]}],
                "reasoning": {"effort": "none"},
                "provider": {"data_collection": "deny"},
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": "ear_write", "strict": True, "schema": VOICE_SCHEMA | {"additionalProperties": False}}},
                "max_tokens": config.EAR_CHEAP_MAX_TOKENS}
        record = {"role": "relay", "provider": "openrouter", "model": config.EAR_CHEAP_MODEL, "ok": False, "cost": 0.0}

        def parse(got: dict) -> str:
            usage = got.get("usage") or {}
            tokens_in, tokens_out = usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0
            price_in, price_out = config.EAR_CHEAP_PRICE
            spent = usage.get("cost")
            if spent is None:
                spent = (tokens_in * price_in + tokens_out * price_out) / 1_000_000
            record.update(cost=spent, input_tokens=tokens_in, output_tokens=tokens_out, served_model=got.get("model"))
            return str(got["choices"][0]["message"].get("content") or "")

        try:
            text = _call(self._http, self._on_call, "OpenRouter", config.EAR_CHEAP_URL, _bearer(self._key), body,
                         record, self._deadline, parse)
        except LLMError as e:
            raise EarError(str(e), record["cost"]) from e
        heard, sound = _written(text, record["cost"])
        return {"text": heard, "sound": sound, "seconds": seconds, "cut": cut, "cost": record["cost"]}
