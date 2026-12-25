"""Discord 的语音消息（11-13）：把一段音频包成带波形的语音气泡要的三样东西。

Discord 的语音消息 = 一个 OGG Opus 附件 + 时长 + 波形（每个点一字节、最多 256 个点，base64），消息带语音标记、
不能有正文。官方文档只写了格式"目前是"单声道 48k Opus，没写别的收不收，所以照着转。
太长的不包（config.VOICE_MESSAGE_MAX_SECONDS）：语音消息是单声道的，歌那样的长音频还是当文件发。
"""
from __future__ import annotations

import base64
import io
import wave
from array import array

from . import config
from .ear import EarError, _ffmpeg

_RATE = 48000


def pack(data: bytes) -> tuple[bytes, float, str] | None:
    """（OGG Opus 字节, 秒数, 波形）；太长就是 None。解不开抛 EarError。"""
    pcm = _ffmpeg(["-i", "pipe:0", "-t", str(config.VOICE_MESSAGE_MAX_SECONDS + 1), "-vn", "-ac", "1",
                   "-ar", str(_RATE), "-f", "s16le", "pipe:1"], data)
    seconds = len(pcm) / (_RATE * 2)  # 16 位，一个采样两字节
    if not pcm:
        raise EarError("这段声音是空的")
    if seconds > config.VOICE_MESSAGE_MAX_SECONDS:
        return None
    ogg = _ffmpeg(["-f", "s16le", "-ar", str(_RATE), "-ac", "1", "-i", "pipe:0", "-c:a", "libopus",
                   "-b:a", config.VOICE_MESSAGE_BITRATE, "-f", "ogg", "pipe:1"], pcm)
    return ogg, seconds, waveform(pcm, seconds)


def waveform(pcm: bytes, seconds: float) -> str:
    """每 0.1 秒一个点、最多 256 个：这一小段里最响的那一下，按整段最响的缩到 0–255。"""
    samples = array("h")
    samples.frombytes(pcm[:len(pcm) // 2 * 2])
    points = max(1, min(config.VOICE_MESSAGE_WAVE_POINTS, round(seconds * 10)))
    step = max(1, len(samples) // points)
    peaks = [max(max(part), -min(part)) for part in (samples[i:i + step] for i in range(0, step * points, step)) if part]
    top = max(peaks) or 1
    return base64.b64encode(bytes(min(255, p * 255 // top) for p in peaks)).decode("ascii")


def wav(data: bytes, name: str = "") -> bytes:
    """一段音频变成 wav（通话那台放她的语音用，交接文档"它的语音"）：本来就是 wav 的原样给，别的解成 16 位单声道再包上头。
    解不开抛 EarError。"""
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return data
    pcm = _ffmpeg(["-i", "pipe:0", "-vn", "-ac", "1", "-ar", str(_RATE), "-f", "s16le", "pipe:1"], data)
    if not pcm:
        raise EarError("这段声音是空的")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(_RATE)
        w.writeframes(pcm)
    return out.getvalue()
