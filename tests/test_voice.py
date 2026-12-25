"""她的声音：念的服务（voice/server.py，模型是假的）、语气，和哪些话念得出来（dfy/voice.py 的 speakable）。"""

import io
import threading
import wave
from types import SimpleNamespace

import httpx
import pytest

from dfy import config
from dfy.voice import speakable
from voice import chibi, server


def test_say_rejects_invalid_content_length(monkeypatch):
    handler = object.__new__(server.Handler)
    handler.path = "/say"
    handler.headers = {"Content-Length": "非数字"}
    replies = []
    handler._reply = lambda status, body: replies.append((status, body))
    monkeypatch.setattr(server.VOICE, "ready", True)
    handler.do_POST()
    assert replies[0][0] == 400 and "Content-Length" in replies[0][1]["error"]


def wav(secs, rate=8000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate), w.writeframes(b"\0\0" * int(secs * rate))
    return out.getvalue()


def test_the_service_hands_the_tone_to_the_model(monkeypatch):
    """/say 把语气名交给模型，不看给上一版的那两个字段。"""
    seen = []
    monkeypatch.setattr(server.VOICE, "ready", True)
    monkeypatch.setattr(server.VOICE, "_chibi", SimpleNamespace(render=lambda text, tone: seen.append((text, tone))))
    monkeypatch.setattr(server, "_wav", lambda wave: wav(0.1))
    body = {"text": " おはよう ", "tone": "吐槽", "tts_text": "[amused, wry]おはよう", "style_caption": "少し呆れた"}
    with server.VoiceServer(("127.0.0.1", 0), server.Handler) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{http.server_address[1]}/say"
        assert httpx.post(url, json=body).content == wav(0.1)
        assert httpx.post(url, json={"text": "おはよう"}).status_code == 200
        http.shutdown()
    assert seen == [("おはよう", "吐槽"), ("おはよう", None)]


def test_a_tone_the_model_never_learned_is_read_as_the_base_tone():
    assert chibi.TONES[0] == config.VOICE_BASE_TONE and set(chibi.TONES) <= set(config.VOICE_TONES)
    assert [chibi.tone_index(t) for t in chibi.TONES] == list(range(len(chibi.TONES)))
    assert [chibi.tone_index(t) for t in ("小声", "没这个", "", None, 3, ["吐槽"])] == [0] * 6


def test_loading_says_which_model_files_are_missing(tmp_path):
    for name in chibi.FILES[2:]:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(b"")
    v = server.Voice(tmp_path)
    with pytest.raises(FileNotFoundError, match="缺模型文件：tts/config.json、tts/model.safetensors$"):
        v.load()
    assert not v.ready


@pytest.mark.parametrize("text, yes", [
    ("你好呀", False), ("今日は寒い", True), ("オッケー、了解。", True), ("hello……", False),
    ("右边那个小雨あめ是谁啊？", False), ("点左边菜单里那个「名前を付けて保存」，再直接关", False), ("这一站差不多是みなと口", False),  # 中文里夹着日语
    ("「看他怎么收场吧」って冷たいね。", True), ("金曜日か。", True), ("「今日はカレー」", True),  # 引用中文的日语、汉字多的短句、整段都在引号里
])
def test_only_lines_that_are_mostly_japanese_are_read(text, yes):
    assert speakable(text) is yes
