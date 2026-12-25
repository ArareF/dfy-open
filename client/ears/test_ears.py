"""耳朵里录音之外的部分（降采样、分块、两路各开各关、编码、消回声）：不开设备、不录他这边的声音。
跑法（在 dfy 根目录，用耳朵自己的环境，消回声要 livekit）：
  uv run --directory client/ears --with pytest pytest test_ears.py -p no:cacheprovider
"""

import base64
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ears  # noqa: E402


def tone(seconds: float, rate: int, amp: float, channels: int = 2) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    mono = (amp * np.sin(2 * np.pi * 440 * t) * 32767).astype("<i2")
    return np.repeat(mono[:, None], channels, axis=1).tobytes()


def test_disconnected_loopback_reports_the_read_error(monkeypatch):
    def read(*args, **kwargs):
        raise OSError("测试设备断开")

    stream = SimpleNamespace(read=read, close=lambda: closed.append(True))
    closed, messages = [], []
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", SimpleNamespace(paInt16=1))
    monkeypatch.setattr(ears, "say", messages.append)
    pyaudio = SimpleNamespace(open=lambda **kw: stream)
    ears.Ears().capture(pyaudio, {"name": "回环", "index": 1, "defaultSampleRate": 16000, "maxInputChannels": 1})
    assert closed == [True]
    assert "测试设备断开" in messages[0]["error"]


def test_the_mic_stops_reading_once_it_is_closed(monkeypatch):
    e = ears.Ears()
    e.set_listening(True, False)
    gen, reads = e._mic_gen, []

    def read(*args, **kwargs):
        reads.append(1)
        if len(reads) == 2:
            e.set_listening(False, False)  # 读到第二下时关了
        return tone(0.05, 16000, 0.3, 1)

    closed = []
    stream = SimpleNamespace(read=read, close=lambda: closed.append(True))
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", SimpleNamespace(paInt16=1))
    e.record(SimpleNamespace(open=lambda **kw: stream),
             {"name": "麦克风", "index": 2, "defaultSampleRate": 16000, "maxInputChannels": 1}, gen)
    assert len(reads) == 2 and closed == [True]
    assert len(e.mic) == 0  # 关了以后读到的那一下不留


def test_resuming_after_sleep_resets_the_block_deadline(monkeypatch):
    now, sleeps, messages = 0.0, [], []

    def wait(seconds):
        nonlocal now
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise StopIteration
        now += seconds
        if len(sleeps) == 1:
            now += 3600

    monkeypatch.setattr(ears.time, "monotonic", lambda: now)
    monkeypatch.setattr(ears.time, "sleep", wait)
    monkeypatch.setattr(ears, "say", messages.append)
    device = ears.Ears()
    device.set_listening(False, True)
    with pytest.raises(StopIteration):
        device.tick()
    assert sleeps[:2] == pytest.approx([ears.BLOCK_SECONDS, ears.BLOCK_SECONDS])
    assert messages == [{"quiet": ears.BLOCK}] * 2


def test_device_audio_comes_down_to_16k_mono():
    out = ears.to_mono_16k(tone(1.0, 48000, 0.5), 2, 48000)
    assert out.dtype == np.float32 and len(out) == ears.SR
    assert 0.45 < float(np.max(np.abs(out))) < 0.55
    assert len(ears.to_mono_16k(b"", 2, 48000)) == 0
    assert len(ears.to_mono_16k(tone(0.5, 44100, 0.1, channels=6), 6, 44100)) == ears.SR // 2


def test_a_computer_block_is_padded_and_silence_is_quiet():
    line = ears.line_for(np.full(ears.BLOCK // 2, 0.5, np.float32))
    pcm = np.frombuffer(base64.b64decode(line["pcm"]), "<i2")
    assert len(pcm) == ears.BLOCK  # 不够一小块的后面补静
    assert pcm[0] == int(0.5 * 32767) and pcm[-1] == 0
    assert ears.line_for(np.zeros(ears.BLOCK, np.float32)) == {"quiet": ears.BLOCK}
    assert ears.line_for(np.zeros(0, np.float32)) == {"quiet": ears.BLOCK}


def test_each_way_opens_and_closes_by_itself():
    e = ears.Ears()
    assert e.set_listening(False, True) is False
    e.hear(tone(0.2, ears.HEAR_RATE, 0.3, channels=ears.HEAR_CHANNELS))
    with e.lock:
        e.mic = np.ones(ears.BLOCK, np.float32)
    assert e.take_mic() == []  # 麦克风没开：攒着的也不交
    assert "pcm" in e.take_block() and len(e.heard) == ears.BLOCK
    assert e.set_listening(True, True) is True  # 麦克风刚打开
    assert e.set_listening(True, True) is False
    assert len(e.heard) == ears.BLOCK  # 电脑那一路没动
    e.set_listening(True, False)
    e.hear(tone(0.2, ears.HEAR_RATE, 0.3, channels=ears.HEAR_CHANNELS))
    assert len(e.heard) == 0


def test_mic_blocks_come_with_an_equal_reference_padded_with_silence():
    seen = []
    canceller = SimpleNamespace(process=lambda m, r: seen.append((m.copy(), r.copy())) or m)
    e = ears.Ears(canceller)
    e.set_listening(True, False)
    with e.lock:
        e.mic = np.full(ears.BLOCK * 2 + 10, 0.1, np.float32)
        e.ref = np.full(ears.BLOCK + 50, 0.2, np.float32)  # 回环有一阵没给数据
    blocks = e.take_mic()
    assert len(blocks) == 2 and len(e.mic) == 10 and len(e.ref) == 0
    assert all(len(r) == ears.BLOCK for _, r in seen)
    assert seen[1][1][49] == pytest.approx(0.2) and seen[1][1][50] == 0.0  # 不够的按静补


def test_samples_are_clipped_into_16_bits():
    pcm = np.frombuffer(base64.b64decode(ears.encode(np.array([2.0, -2.0, 0.0], np.float32))), "<i2")
    assert list(pcm) == [32767, -32767, 0]


def _db(a, b):
    return 10 * np.log10(np.sum(a ** 2) / (np.sum(b ** 2) + 1e-12))


def test_the_canceller_takes_out_the_echo_and_keeps_his_voice():
    pytest.importorskip("livekit")
    rng = np.random.default_rng(0)
    seconds, delay = 8, int(0.18 * ears.SR)
    far = (rng.standard_normal(seconds * ears.SR) * 0.1).astype(np.float32)  # 音箱放的
    echo = np.concatenate([np.zeros(delay, np.float32), far[:-delay] * 0.3])  # 晚 180 毫秒、小一些漏进麦克风
    c = ears.Canceller()
    out = np.concatenate([c.process(echo[i:i + ears.BLOCK], far[i:i + ears.BLOCK])
                          for i in range(0, len(far), ears.BLOCK)])
    tail = slice(-2 * ears.SR, None)  # 收敛以后
    assert _db(echo[tail], out[tail]) > 15
    t = np.arange(2 * ears.SR) / ears.SR
    voice = (0.1 * np.sin(2 * np.pi * 300 * t) * (1 + np.sin(2 * np.pi * 3 * t))).astype(np.float32)  # 他说话，音箱不出声
    kept = np.concatenate([c.process(voice[i:i + ears.BLOCK], np.zeros(ears.BLOCK, np.float32))
                           for i in range(0, len(voice), ears.BLOCK)])
    assert abs(_db(voice[ears.SR:], kept[ears.SR:])) < 2
