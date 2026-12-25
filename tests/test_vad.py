"""听一段有没有人声（dfy/vad.py）：本地的 Silero VAD，不出网。出错一律当有人声，不能把他说的话漏掉。"""

import random
import threading
import wave

import pytest
from faster_whisper import vad as silero

from dfy import config
from dfy.vad import has_speech

SAMPLES = config.ROOT / "build" / "stt-trial" / "新麦"  # 12-10 比耳朵时录的真录音（不进仓库，本机有才验）


def noise(seconds=2, level=300, seed=1) -> bytes:
    rng = random.Random(seed)
    return b"".join(rng.randint(-level, level).to_bytes(2, "little", signed=True)
                    for _ in range(config.PET_SOUND_RATE * seconds))


def test_silence_and_faint_noise_have_nobody_talking():
    assert has_speech(b"") is False and has_speech(b"\x00\x00" * config.PET_SOUND_RATE) is False
    assert has_speech(noise()) is False


def test_when_it_cannot_tell_it_hands_the_sound_on(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("模型坏了")
    monkeypatch.setattr(silero, "get_speech_timestamps", broken)
    assert has_speech(noise()) is True


def test_threads_can_ask_at_once():
    got = []
    threads = [threading.Thread(target=lambda: got.append(has_speech(noise()))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got == [False] * 4


@pytest.mark.skipif(not SAMPLES.is_dir(), reason="本机没有那批真录音")
def test_real_recordings():
    """m3 是他说"我下完了"，w6 是只敲了几下键盘，m9 是咳嗽（照样放过去，写成"在咳嗽"）。"""
    def pcm(name):
        with wave.open(str(SAMPLES / f"{name}.wav")) as w:
            return w.readframes(w.getnframes())
    assert [has_speech(pcm(n)) for n in ("m3", "w6", "m9")] == [True, False, True]
