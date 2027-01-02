"""用 ffmpeg 压声音。"""
import asyncio

from ..things import Unreadable


def duration(data):
    """Ogg Vorbis 的采样率和最后一页的采样数给出播放秒数。"""
    rate = int.from_bytes(data[data.index(b"\x01vorbis") + 12:][:4], "little")
    return _samples(data) / rate


def opus_seconds(data, fallback):
    """Ogg Opus 的时间轴固定为 48 kHz，扣除起始预跳采样。缺页时用客户端段长。"""
    if data[28:36] == b"OpusHead":
        skip = int.from_bytes(data[38:40], "little")
        samples = _samples(data)
        if samples > skip:
            return (samples - skip) / 48000
    return fallback


def _samples(data):
    offset, samples = 0, 0
    while offset + 27 <= len(data):
        count = data[offset + 26]
        sizes = data[offset + 27:offset + 27 + count]
        granule = int.from_bytes(data[offset + 6:offset + 14], "little", signed=True)
        if granule >= 0:
            samples = granule
        offset += 27 + count + sum(sizes)
    return samples


async def _convert(data, *args, to="ogg"):
    process = await asyncio.create_subprocess_exec("ffmpeg", "-v", "error", "-i", "pipe:0", *args, "-f", to, "pipe:1",
                                                   stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                   stderr=asyncio.subprocess.PIPE)
    out, error = await process.communicate(data)
    if process.returncode:
        raise Unreadable(error.decode(errors="replace"))
    return out


async def vorbis(data):
    """给客户端放的。Godot 只认这个。"""
    return await _convert(data, "-c:a", "libvorbis", "-q:a", "4")


async def mp3(data):
    """Gemini 听的，它不收 ogg。"""
    return await _convert(data, "-vn", "-c:a", "libmp3lame", "-b:a", "48k", to="mp3")


async def music(data):
    """作品，压得轻一点。"""
    return await _convert(data, "-vn", "-c:a", "libopus", "-b:a", "96k")


async def opus(data, start=0, seconds=600):
    """给耳朵听的，哪种音频、视频都行。"""
    return await _convert(data, "-ss", str(start), "-t", str(seconds), "-vn", "-ac", "1", "-ar", "16000",
                          "-c:a", "libopus", "-b:a", "24k")
