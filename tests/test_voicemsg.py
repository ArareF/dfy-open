"""Discord 的语音消息（11-13）：语音发成带波形的语音气泡；太长、转不了、Discord 不收就照旧当附件。"""
import asyncio
import base64
import io
import json
import math
import shutil
import struct
import wave
from types import SimpleNamespace

import discord
import pytest

from dfy import config, discord_im, voicemsg
from dfy.ear import EarError

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="这台电脑上没有 ffmpeg")


@pytest.mark.parametrize("form", [b"WEBP", b"AVI "])
def test_riff_container_is_not_necessarily_wav(form, monkeypatch):
    def decode(*args):
        raise EarError("测试解码失败")

    monkeypatch.setattr(voicemsg, "_ffmpeg", decode)
    with pytest.raises(EarError, match="测试解码失败"):
        voicemsg.wav(b"RIFF\0\0\0\0" + form, "声音.wav")
    data = b"RIFF\0\0\0\0WAVE"
    assert voicemsg.wav(data, "声音.bin") == data


def wav(seconds: float, rate: int = 16000) -> bytes:
    """前一半响、后一半轻的一段正弦。"""
    n = int(seconds * rate)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int((12000 if i < n // 2 else 1200) * math.sin(i * 0.2)))
                               for i in range(n)))
    return out.getvalue()


class FakeChannel:
    """记下走的是哪条路：语音消息（底下那层的 send_message）还是普通附件（send）。"""

    def __init__(self, refuse: bool = False):
        self.id = 7
        self.voice, self.files = [], []
        self._state = SimpleNamespace(http=SimpleNamespace(send_message=self._send_message))
        self._refuse = refuse

    async def _send_message(self, channel_id, *, params):
        if self._refuse:
            raise discord.HTTPException(SimpleNamespace(status=400, reason="Bad Request"), "不收")
        payload = json.loads(params.multipart[0]["value"])  # 带文件时正文在 multipart 的 payload_json 里
        self.voice.append((channel_id, payload, [f.filename for f in params.files]))
        return {"id": 42}

    async def send(self, file):
        self.files.append(file.filename)
        return SimpleNamespace(id=43)


VOICE = {"id": None, "file": "voice/a.wav", "type": "application/octet-stream", "name": "a.wav", "send_as": "voice"}


@needs_ffmpeg
def test_pack_gives_opus_duration_and_a_waveform_that_follows_the_loudness():
    ogg, seconds, wave_b64 = voicemsg.pack(wav(2.0))
    assert ogg[:4] == b"OggS" and b"OpusHead" in ogg[:64]
    assert seconds == pytest.approx(2.0, abs=0.05)
    points = base64.b64decode(wave_b64)
    assert len(points) == 20 and max(points) == 255
    assert min(points[:9]) > 200 and max(points[11:]) < 40  # 前一半响，后一半轻


@needs_ffmpeg
def test_waveform_never_has_more_points_than_discord_takes(monkeypatch):
    monkeypatch.setattr(config, "VOICE_MESSAGE_WAVE_POINTS", 8)
    assert len(base64.b64decode(voicemsg.pack(wav(2.0))[2])) == 8


@needs_ffmpeg
def test_too_long_is_not_packed(monkeypatch):
    monkeypatch.setattr(config, "VOICE_MESSAGE_MAX_SECONDS", 1)
    assert voicemsg.pack(wav(2.0)) is None


@needs_ffmpeg
def test_voice_goes_out_as_a_voice_message():
    channel = FakeChannel()
    asyncio.run(discord_im._post(channel, VOICE | {"data": wav(1.0)}))
    assert channel.files == []
    (channel_id, payload, names), = channel.voice
    assert channel_id == 7 and payload["flags"] == 8192 and "content" not in payload
    attachment, = payload["attachments"]
    assert attachment["filename"] == config.VOICE_MESSAGE_NAME == names[0]
    assert attachment["duration_secs"] == pytest.approx(1.0, abs=0.05) and attachment["waveform"]


def test_a_plain_file_is_still_an_attachment():
    channel = FakeChannel()
    asyncio.run(discord_im._post(channel, VOICE | {"data": b"abc", "name": "b.txt", "send_as": "file"}))
    assert channel.files == ["b.txt"] and channel.voice == []


@pytest.mark.parametrize("packed", [None, EarError("解不开")])
def test_too_long_or_undecodable_voice_falls_back_to_the_audio_file(monkeypatch, packed):
    def pack(data):
        if isinstance(packed, Exception):
            raise packed
        return packed

    monkeypatch.setattr(voicemsg, "pack", pack)
    channel = FakeChannel()
    asyncio.run(discord_im._post(channel, VOICE | {"data": b"x"}))
    assert channel.files == ["a.wav"] and channel.voice == []


def test_voice_falls_back_when_discord_refuses_it(monkeypatch):
    monkeypatch.setattr(voicemsg, "pack", lambda data: (b"OggS", 1.0, "AAAA"))
    channel = FakeChannel(refuse=True)
    asyncio.run(discord_im._post(channel, VOICE | {"data": b"x"}))
    assert channel.files == ["a.wav"]
