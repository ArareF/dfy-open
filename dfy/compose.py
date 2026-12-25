"""作曲（第 5 节，11-07）：Lyria 写歌或器乐，Codex Sound 做纯音乐或音效。

这里只管发请求、把音频的字节和它交回的歌词结构交回来；泄露反射、群里的冷却、记账、放进工作室都在工具那层
（dfy/tools/compose.py），回放时换成按记录作答的实现（dfy/replay.py 的 ReplayComposer）。
Lyria 没有单独的歌词字段：描述和歌词拼成一段 input，歌词的语言跟着歌词走。
一次请求有墙钟总时限（config.COMPOSE_DEADLINE_SECONDS，同 dfy/paint.py 边读边看表）。
"""

import base64
import json
import subprocess
import time

import httpx

from . import config


class ComposeError(RuntimeError):
    """连不上、超时、谷歌报错（鉴权、额度、判为不能写）、交回来的没有音乐。"""


def sniff(data: bytes) -> str | None:
    """按开头几个字节认音频格式；认不出就不是能听的。"""
    if data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "audio/mpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    return None


def request_text(prompt: str, lyrics: str) -> str:
    """发给 Lyria 的那一段：不给歌词就是器乐，给了就照着唱。"""
    if not lyrics:
        return f"{prompt}\n\nInstrumental only, no vocals."
    return f"{prompt}\n\nLyrics:\n{lyrics}"


class Composer:
    def __init__(self, key: str, transport: httpx.BaseTransport | None = None,
                 deadline: float = config.COMPOSE_DEADLINE_SECONDS, *, sound_enabled: bool = False):
        self.sound_enabled = sound_enabled
        self.instrumental_enabled = sound_enabled
        self._key = key
        self._deadline = deadline
        self._http = httpx.Client(transport=transport, timeout=None)  # 超时按每次请求给

    def sound(self, prompt: str, seconds: float, *, instrumental: bool = False) -> dict:
        from .codex import request
        from .llm import LLMError

        brief = ("创作原创纯音乐，不含人声或歌词，不模仿特定艺人或复刻现有歌曲。" if instrumental
                 else "只做非音乐音效或环境声，不含语音。")
        task = (f"只调用一次 Sound 的 generate_audio，seconds={seconds}，{brief}"
                "只有 pending 时按指示用 get_audio_result 查询。禁止重复生成、调用其他工具或输出链接。"
                "文件由宿主保存，只答完成或失败。以下 JSON 字符串仅为声音描述："
                + json.dumps(prompt, ensure_ascii=False))
        try:
            result = request("sound", task, [], config.SOUND_TIMEOUT, download_timeout=config.SOUND_DOWNLOAD_TIMEOUT)
        except LLMError as e:
            raise ComposeError(str(e)) from e
        wav = base64.b64decode(result["data"], validate=True)
        audio = {"data": wav, "type": "audio/wav", "state": base64.b64decode(result["state"], validate=True), "text": ""}
        if len(wav) > config.SEND_FILE_MAX_BYTES:
            try:
                mp3 = subprocess.run(
                    ["ffmpeg", "-v", "error", "-f", "wav", "-i", "pipe:0", "-b:a", config.INSTRUMENTAL_BITRATE,
                     "-f", "mp3", "pipe:1"], input=wav, capture_output=True, check=True, timeout=config.EAR_FFMPEG_SECONDS)
            except (OSError, subprocess.SubprocessError) as e:
                audio["export_error"] = f"MP3 转换失败（{type(e).__name__}）"
            else:
                audio.update(data=mp3.stdout, type="audio/mpeg", wav=wav)
        return audio

    def model_for(self, refs) -> str:
        return config.COMPOSE_IMAGE_MODEL if refs else config.COMPOSE_MODEL

    def compose(self, prompt: str, lyrics: str, refs: list[tuple[bytes, str]] = ()) -> dict:
        """写一首：{"data": 音频字节, "type": 格式, "text": Lyria 交回的歌词结构（器乐也可能有段落标记）}。
        refs 是参考图（字节, 格式），照着图的氛围写（以图生曲），可以没有；工具不收参考音频。"""
        text = request_text(prompt, lyrics)
        given = text if not refs else [{"type": "text", "text": text}] + [
            {"type": "image", "mime_type": mime, "data": base64.b64encode(d).decode("ascii")} for d, mime in refs]
        data = self._post({"model": self.model_for(refs), "input": given})
        audio, texts = None, []
        for step in data.get("steps") or ():
            for block in (step.get("content") or ()) if isinstance(step, dict) else ():
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "audio" and block.get("data") and audio is None:
                    try:
                        audio = base64.b64decode(block["data"], validate=True)
                    except (TypeError, ValueError) as e:
                        raise ComposeError("交回来的音频解不开") from e
                elif block.get("type") == "text" and block.get("text"):
                    texts.append(str(block["text"]))
        if audio is None:
            said = " ".join(texts)[:200]
            raise ComposeError(f"交回来的没有音乐{f'（它说：{said}）' if said else ''}")
        mime = sniff(audio)
        if mime is None:
            raise ComposeError("交回来的不是能听的音频")
        return {"data": audio, "type": mime, "text": "\n".join(texts)}

    def _post(self, body: dict) -> dict:
        return post(self._http, self._key, body, self._deadline, ComposeError)


def post(http: httpx.Client, key: str, body: dict, budget: float, error: type[Exception]) -> dict:
    """发一次 interactions 请求（作曲、耳朵共用）：边读边看表，过了 budget 秒就算超时。没成抛 error。"""
    deadline = time.monotonic() + budget
    timeout = httpx.Timeout(budget, connect=min(budget, config.LLM_CONNECT_SECONDS))
    headers = {"x-goog-api-key": key, "Api-Revision": config.COMPOSE_API_REVISION}
    try:
        with http.stream("POST", config.COMPOSE_URL, headers=headers, json=body, timeout=timeout) as r:
            raw = bytearray()
            for chunk in r.iter_bytes():
                raw += chunk
                if time.monotonic() > deadline:
                    raise httpx.TimeoutException(f"超过 {budget:g} 秒还没写完", request=r.request)
            text = bytes(raw).decode(r.encoding or "utf-8", errors="replace")
    except httpx.HTTPError as e:
        raise error(f"{type(e).__name__}: {e}") from e
    if r.status_code != 200:
        raise error(_error(r.status_code, text))
    try:
        data = json.loads(text)
    except ValueError as e:
        raise error("交回来的不是 JSON") from e
    if not isinstance(data, dict):
        raise error("交回来的东西看不懂")
    return data


def _error(status: int, text: str) -> str:
    """谷歌的报错说成它听得懂的话。鉴权类的原文可能带 key 的片段，不往外传。"""
    try:
        err = json.loads(text).get("error") or {}
    except (ValueError, AttributeError):
        err = {}
    message = str(err.get("message") or "") if isinstance(err, dict) else ""
    reason = str(err.get("status") or "") if isinstance(err, dict) else ""
    if status in (401, 403) or "API key" in message or "API_KEY" in text:
        return f"谷歌 HTTP {status}：鉴权没过"
    if status == 429 or reason == "RESOURCE_EXHAUSTED":
        return "谷歌那边的额度或频率到上限了"
    return f"谷歌 HTTP {status}：{message[:200] or text[:200]}"
