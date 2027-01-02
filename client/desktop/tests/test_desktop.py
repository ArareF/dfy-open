"""只验变化、切段、断线重送；不录真实声音、不出网。"""
import asyncio
from array import array
from pathlib import Path
import json
import os
import sys
import subprocess
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from PIL import Image

EARS = Path(__file__).resolve().parents[1] / "ears"
sys.path.insert(0, str(EARS))
C = json.loads((EARS / "config.json").read_text(encoding="utf-8"))
from media import Pictures, Segmenter
from outbox import Outbox
import main as desktop
import windows
import update
import httpx


@pytest.fixture
def queue_path():
    directory = Path(__file__).resolve().parents[1] / "build"
    directory.mkdir(exist_ok=True)
    path = directory / (uuid4().hex + ".sqlite")
    yield path
    path.unlink()


def test_picture_compares_last_judged_and_keeps_original_for_its_reply():
    eyes = Pictures(C)
    pace = {"min_gap": 45, "max_gap": 300, "wait": 90}
    first = eyes.prepare(Image.new("RGB", (3840, 2160), "white"), [])
    assert first.size == (1920, 1080)
    assert eyes.choose(first, 100, pace) == "main"
    assert not eyes.choose(first, 160, pace)
    assert eyes.choose(first, 400, pace) == "main"
    changed = first.copy()
    changed.paste("black", (0, 0, 96, 1080))
    assert not eyes.choose(changed, 401, pace)
    changed.paste("black", (0, 0, 960, 1080))
    assert eyes.choose(changed, 402, pace) == "probe"
    assert eyes.picked("write", 402) is changed
    assert not eyes.choose(changed, 403, pace)
    assert eyes.choose(first, 404, pace) == "probe"
    eyes.picked("owed", 404)
    assert not eyes.choose(changed, 405, pace) and len(eyes.cells) == 1
    assert not eyes.choose(changed, 445, pace)
    eyes.waiting = False
    assert eyes.choose(changed, 448, pace) == "main"
    assert eyes.picked("full", 404) is None
    assert eyes.choose(first, 451, pace) == "probe"
    later = Image.new("RGB", first.size, "black")
    assert not eyes.choose(later, 454, pace)
    assert eyes.picked("write", 451) is first
    assert eyes.choose(later, 457, pace) == "probe"


def test_masked_changes_never_leave_the_computer():
    eyes = Pictures(C)
    masks = [(0, 0, 50, 99)]
    first = eyes.prepare(Image.new("RGB", (100, 100), "white"), masks)
    cadence = {"min_gap": 45, "max_gap": 300, "wait": 90}
    assert eyes.choose(first, 100, cadence)
    hidden = Image.new("RGB", (100, 100), "white")
    hidden.paste("red", (0, 0, 50, 99))
    assert not eyes.choose(eyes.prepare(hidden, masks), 101, cadence)
    assert first.getpixel((20, 20)) == (0, 0, 0)


@pytest.mark.parametrize("mic", [False, True])
def test_pause_resume_and_close_with_trimmed_preroll(mic):
    cutter = Segmenter(C, pause=mic)
    quiet = bytes(C["block"] * 2)
    loud = array("h", [2000] * C["block"]).tobytes()
    now = 100.0
    starts, segments = [], []
    for block in [quiet] * 100 + [loud] * 50 + [quiet] * 150 + [loud] * 50 + [quiet] * 300:
        now += C["block"] / C["rate"]
        started, segment = cutter.feed(block, now)
        starts.append(started)
        if segment:
            segments.append((now, *segment, cutter.more, cutter.paused))
    if mic:
        assert sum(starts) == 2 and len(segments) == 3
        expected = [(102.3, 100.7, 101.8, True, True), (104.3, 102.7, 103.8, True, True),
                    (106.5, 106.5, 106.5, False, False)]
    else:
        assert sum(starts) == 1 and len(segments) == 1
        expected = [(106.5, 100.7, 103.8, False, False)]
    for (at, start, end, data, more, paused), want in zip(segments, expected):
        assert (at, start, end) == pytest.approx(want[:3])
        assert (more, paused) == want[3:]
        assert len(data) == round((end - start) * C["rate"]) * 2
    assert not cutter.parts and not cutter.continuing

    # 两次短响一起攒够门槛后才送，第一次停顿不拆掉不足 0.4 秒的声音。
    cutter = Segmenter(C, pause=True)
    for n, block in enumerate([loud] * 20 + [quiet] * 80 + [loud] * 20 + [quiet] * 80):
        _, segment = cutter.feed(block, n / 100)
        assert bool(segment) == (n == 199)
    assert cutter.paused and segment[2].count(loud) == 40


def test_long_audio_splits_and_new_capture_drops_unfinished_audio():
    cutter = Segmenter(C, pause=True)
    loud = array("h", [2000] * C["block"]).tobytes()
    done = []
    for n in range(2000):
        _, segment = cutter.feed(loud, (n + 1) / 100)
        if segment:
            done.append(segment)
    assert len(done) == 1 and len(done[0][2]) == C["rate"] * 2 * C["segment"]
    assert cutter.more and not cutter.paused
    for n in range(300):
        _, end = cutter.feed(bytes(C["block"] * 2), 20 + (n + 1) / 100)
    assert end and not cutter.more  # 最长处刚好停口，也必须交出结束段
    cutter = Segmenter(C)
    assert not any(cutter.feed(bytes(C["block"] * 2), n / 100)[1] for n in range(100))


def test_sample_window_sends_continuous_sound_before_max_length():
    cutter = Segmenter(C)
    loud = array("h", [2000] * C["block"]).tobytes()
    for n in range(300):
        assert not cutter.feed(loud, 10 + (n + 1) / 100)[1]
    start, end, data = cutter.finish()
    assert (start, end, len(data)) == (10, 13, C["rate"] * 2 * 3)
    assert not cutter.parts


def test_disconnect_after_accept_replays_original_id_without_duplicate(queue_path):
    queue = Outbox(queue_path)
    words = {"type": "text", "id": "one", "text": "我回来了", "at": 10}
    voice = {"type": "audio", "id": "two", "from": "mic", "start": 11, "end": 12, "picture": True}
    queue.put(words)
    queue.put(words)
    queue.put(voice, b"opus", b"webp")
    accepted = {}

    async def dropped(message, audio, picture):
        accepted.setdefault(message["id"], (message, audio, picture))
        raise ConnectionError()

    try:
        asyncio.run(queue.replay(dropped))
    except ConnectionError:
        pass
    queue.close()
    queue = Outbox(queue_path)

    async def delivered(message, audio, picture):
        accepted.setdefault(message["id"], (message, audio, picture))
        queue.ack(message["id"])

    asyncio.run(queue.replay(delivered))
    assert list(accepted) == ["one", "two"]
    assert accepted["two"] == (voice | {"picture": False}, b"opus", b"")
    assert queue.items() == []
    queue.close()


@pytest.fixture
def client(monkeypatch):
    messages = []
    monkeypatch.setattr(desktop, "emit", lambda message, data=b"": messages.append(message))
    directory = EARS.parent / "build" / uuid4().hex
    directory.mkdir()
    app = desktop.Desktop(123, directory)
    app.events = messages
    settings = {"server": "ws://old.invalid", "token": "test", "device": "one", "name": "桌面", "present": True,
                "blocked": [], "switches": {"mic": True, "sound": True, "picture": True, "voice": True, "private": False, "live": False}}
    asyncio.run(app.configure(settings))
    app.state = {"type": "state", "here": True, "watching": True, "listening": True, "cadence": {"look": 5, "every": 0, "listen": 5}}
    app.socket = SimpleNamespace(send=AsyncMock(), close=AsyncMock())
    yield app
    app.outbox.close()
    (directory / "pending.sqlite").unlink()
    directory.rmdir()


def test_pending_respects_privacy_and_server_and_never_replays_pictures(client):
    async def run():
        words = {"type": "text", "id": "a", "text": "还没送到"}
        await client.outgoing(words, picture=b"old picture")
        client.settings["switches"]["private"] = True
        client.connected = True
        await client.replay()
        client.socket.send.assert_not_awaited()
        client.settings["switches"]["private"] = False
        await client.replay()
        assert client.socket.send.await_count == 1
        settings = deepcopy(client.settings) | {"server": "ws://new.invalid"}
        await client.configure(settings)
        assert not client.outbox.items()
    asyncio.run(run())


def test_layout_settings_keep_recording_and_text_picture_uses_current_screen(client):
    async def run():
        epoch = client.capture_epoch.copy()
        await client.configure(deepcopy(client.settings) | {"along": .4, "avatar_scale": .8, "text_scale": 1.2})
        assert client.capture_epoch == epoch
        client.connected = True
        image = Image.new("RGB", (4, 4), "white")
        frame = [1920, 0, 1920, 1080]
        client.snapshot = AsyncMock(return_value=(image, frame))
        words = {"type": "text", "id": "a", "text": "这个是什么"}
        endpoint = client.settings["server"], client.settings["token"]
        await client.text(words, endpoint)
        packets = [call.args[0] for call in client.socket.send.await_args_list]
        assert json.loads(packets[0])["picture"] and packets[1].startswith(b"RIFF")
        assert client.seen_screen == frame
        view = json.loads(packets[0])["view"]
        client.utterance = "我还没说完"
        audio_epoch = client.capture_epoch.copy()
        client.accept_state(client.state | {"watching": False})
        assert not client.allowed("picture") and client.allowed("mic")
        client.accept_state(client.state | {"watching": True})
        assert client.utterance == "我还没说完" and client.capture_epoch == audio_epoch
        client.socket.send.reset_mock()
        await client.outgoing({"type": "picture", "at": 1}, b"webp", screen=frame)
        new_view = json.loads(client.socket.send.await_args_list[0].args[0])["view"]
        assert new_view != view
        client.accept_state(client.state | {"here": False, "watching": False, "listening": False})
        assert client.allowed("mic") and not client.allowed("sound") and not client.allowed("picture")
        assert client.utterance == "我还没说完" and client.capture_epoch["mic"] == audio_epoch["mic"]
        client.accept_state(client.state | {"here": True, "watching": True, "listening": True})
        assert client.outbox.items()[0][2] == b""
        client.socket.send.reset_mock()
        client.settings["switches"]["picture"] = False
        await client.text(words | {"id": "b"}, endpoint)
        assert client.socket.send.await_count == 1
        assert not json.loads(client.socket.send.call_args.args[0])["picture"]
        client.socket.send.reset_mock()
        await client.text(words, ("ws://elsewhere.invalid", "test"))
        client.socket.send.assert_not_awaited()
        client.connected = False
        await client.outgoing({"type": "history", "before": 10})
        assert client.events[-1]["type"] == "history_failed"
    asyncio.run(run())


def test_speaker_leak_does_not_become_a_message_but_simultaneous_speech_does(client, monkeypatch):
    import numpy as np

    async def run():
        client.connected = True
        client.state.update(listening=False, watching=False, here=False)
        assert client.allowed("mic") and not client.allowed("sound")
        # 模拟电脑外放经两条不同延迟的声路漏进麦克风。后半段再加入独立近讲信号。
        rate, block = C["rate"], C["block"]
        rng = np.random.default_rng(13)
        ref = rng.normal(0, .095, rate * 14)
        mic = np.zeros_like(ref)
        for ms, gain in [(180, .28), (213, .06)]:
            lag = rate * ms // 1000
            mic[lag:] += ref[:-lag] * gain
        t = np.arange(rate * 2) / rate
        voice = .09 * np.sin(2 * np.pi * 310 * t) * (1 + .7 * np.sin(2 * np.pi * 3 * t))
        mic[rate*12:] += voice
        def pcm(values):
            return (values * 32767).astype("<i2").tobytes()
        stream = iter((pcm(mic[i:i+block]), pcm(ref[i:i+block])) for i in range(0, len(mic), block))
        silence = bytes(block * 2)
        tail = 0
        async def read(n):
            nonlocal tail
            pair = next(stream, None)
            if pair is None:
                tail += 1
                if tail > 360:
                    raise EOFError
                pair = (silence, silence)
            return b"".join(pair)[:n]
        process = SimpleNamespace(stdout=SimpleNamespace(readexactly=read), returncode=0, wait=AsyncMock())
        monkeypatch.setattr(desktop.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
        with pytest.raises(EOFError):
            await client.record("mic")
        assert client.mic_segments.qsize() == 2
        segment, _, more, utterance, pause = client.mic_segments.get_nowait()
        assert more and pause is not None
        tail, _, more, same, pause = client.mic_segments.get_nowait()
        assert not more and same == utterance and not tail[2] and pause is None
        out = np.frombuffer(segment[2], "<i2").astype(float) / 32767
        assert len(out) < 3 * rate
        assert np.std(out) > .035
    asyncio.run(run())


def test_echo_rejects_single_delay_jump_and_checks_residual():
    import numpy as np

    echo = desktop.EchoCanceller(C)
    rng = np.random.default_rng(7)
    ref = rng.integers(-5000, 5000, size=(echo.window, C["block"]), dtype="<i2")

    def measure(delay):
        mic = np.roll(ref, delay, axis=0)
        echo.probe = [(m.tobytes() + r.tobytes(), i, False) for i, (m, r) in enumerate(zip(mic, ref))]
        echo.measure()
        return echo.delay

    assert [measure(ms // 10) for ms in (210, 0, 210, 140, 140)] == [19, 19, 19, 19, 12]
    echo.refs.extend(row.tobytes() for row in ref)
    echo.cleaned = [(row.tobytes(), 0, False) for row in ref[-31:-21]]
    assert echo.matches_playback()
    echo.cleaned = [(row.tobytes(), 0, False) for row in ref[:10]]
    assert not echo.matches_playback()


def test_playback_mutes_mic_and_tail_without_losing_previous_speech(client, monkeypatch):
    async def run():
        client.connected = True
        client.echo = desktop.EchoCanceller(C)
        monkeypatch.setattr(client.echo, "clean", lambda pair: pair[:C["block"] * 2])
        signal = b"\xc2\x01" * C["block"]
        silence = bytes(len(signal))
        async def frames():
            for _ in range(50):
                yield signal
            client.playback({"on": True, "id": "one"})
            assert client.events[-1] == {"type": "voice_ready", "id": "one"}
            for _ in range(100):
                yield signal
            client.playback({"on": False})
            for _ in range(35):
                yield signal
            client.mic_quiet_until = 0
            for _ in range(50):
                yield signal
            for _ in range(310):
                yield silence
            for _ in range(50):
                yield signal
            for _ in range(80):
                yield silence
            client.playback({"on": True, "id": "two"})
            for _ in range(10):
                yield signal
        stream = frames()
        async def read(_):
            data = await anext(stream, None)
            if data is None:
                raise EOFError
            return data + silence
        process = SimpleNamespace(stdout=SimpleNamespace(readexactly=read), returncode=0, wait=AsyncMock())
        monkeypatch.setattr(desktop.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
        with pytest.raises(EOFError):
            await client.record("mic")
        assert client.mic_segments.qsize() == 5
        first, _, more, utterance, pause = client.mic_segments.get_nowait()
        assert not more and pause is None and first[2].count(signal) == 50
        second, _, more, next_utterance, pause = client.mic_segments.get_nowait()
        assert more and pause is not None and second[2].count(signal) == 50
        assert next_utterance != utterance
        tail, _, more, same, pause = client.mic_segments.get_nowait()
        assert not more and not tail[2] and same == next_utterance and pause is None
        third, _, more, last_utterance, pause = client.mic_segments.get_nowait()
        assert more and pause is not None and third[2].count(signal) == 50
        tail, _, more, same, pause = client.mic_segments.get_nowait()
        assert not more and not tail[2] and same == last_utterance and pause is None
    asyncio.run(run())


@pytest.mark.parametrize("queued", [False, True])
def test_paused_mic_notifies_resume_while_encoding_and_closes_with_short_opus(client, monkeypatch, queued):
    async def run():
        client.connected = True
        client.echo = SimpleNamespace(last_echo_at=0, reset=lambda: None)
        checked = []
        client.speech = SimpleNamespace(accepts=lambda raw, echo: checked.append(raw) or True)
        client.snapshot = AsyncMock(return_value=(Image.new("RGB", (4, 4)), client.screen))
        process = SimpleNamespace(stdout=None, returncode=0, wait=AsyncMock())
        create_process = asyncio.create_subprocess_exec
        monkeypatch.setattr(desktop.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
        first_encoding, second_encoding, first_sent, finished = [asyncio.Event() for _ in range(4)]
        resume, close, release_first, release_second = [asyncio.Event() for _ in range(4)]
        encoded = []
        real_opus = client.opus

        async def opus(raw):
            encoded.append(raw)
            if len(encoded) == 1:
                first_encoding.set()
                await release_first.wait()
            elif len(encoded) == 2:
                second_encoding.set()
                await release_second.wait()
            return b"opus"

        client.opus = opus
        packets = []

        async def send(packet):
            if isinstance(packet, str):
                message = json.loads(packet)
                packets.append(message)
                if message["type"] == "audio":
                    (first_sent if message.get("more") else finished).set()

        client.socket.send.side_effect = send
        quiet = bytes(C["block"] * 2)
        loud = array("h", [2000] * C["block"]).tobytes()

        async def samples(*_):
            n = 0
            for blocks, gate in [([quiet] * 50 + [loud] * 50 + [quiet] * 80, resume),
                                 ([quiet] * 70 + [loud] * 50 + [quiet] * 80, close),
                                 ([quiet] * 220, None)]:
                for raw in blocks:
                    n += 1
                    yield raw, 100 + n / 100, False
                if gate is not None:
                    await gate.wait()

        monkeypatch.setattr(client, "samples", samples)
        sender = asyncio.create_task(client.send_mic())
        recorder = asyncio.create_task(client.record("mic"))
        try:
            await asyncio.wait_for(first_encoding.wait(), 2)
            assert client.events[-1]["phase"] == "idle"
            if not queued:
                release_first.set()
                await asyncio.wait_for(first_sent.wait(), 2)
            resume.set()
            await asyncio.sleep(0)
            if queued:
                assert not packets
                release_first.set()
            await asyncio.wait_for(second_encoding.wait(), 2)
            speech = [m for m in packets if m["type"] == "speaking"]
            assert speech == [{"type": "speaking", "utterance": packets[0]["utterance"], "at": 102.5}]
            assert all(m["type"] == "audio" for m, _, _ in client.outbox.items())
            assert [m["phase"] for m in client.events if m["type"] == "capture" and m["phase"] == "recording"] == ["recording"] * 2
            close.set()
            release_second.set()
            await asyncio.wait_for(finished.wait(), 2)
            await recorder
            audio = [m for m in packets if m["type"] == "audio"]
            assert len(audio) == 3 and len({m["utterance"] for m in audio}) == 1
            assert len({m["id"] for m in audio}) == 3
            assert [(m.get("more", False), m.get("paused", False)) for m in audio] == [(True, True), (True, True), (False, False)]
            for message, times in zip(audio, [(100.2, 101.3), (102.2, 103.3), (105.94, 106)]):
                assert (message["start"], message["end"]) == pytest.approx(times)
            assert len(checked) == client.snapshot.await_count == 2
            assert 0 < len(encoded[-1]) / (2 * C["rate"]) < .1 and not any(encoded[-1])
            assert not audio[-1]["picture"] and not client.utterance
        finally:
            sender.cancel()
            recorder.cancel()
            await asyncio.gather(sender, recorder, return_exceptions=True)
        monkeypatch.setattr(desktop.asyncio, "create_subprocess_exec", create_process)
        assert (await real_opus(encoded[-1])).startswith(b"OggS")
    asyncio.run(run())


def test_stalled_capture_reopens_and_blocked_audio_keeps_microphone(client, monkeypatch):
    async def run():
        client.connected = True
        client.settings["switches"]["picture"] = False
        client.blocked_sound = True
        client.opus = AsyncMock(return_value=b"opus")
        await client.transmit_segment("mic", (1, 2, b"pcm"), client.capture_epoch["mic"], True, "turn")
        assert json.loads(client.socket.send.await_args_list[0].args[0])["more"]
        count = client.socket.send.await_count
        await client.transmit_segment("sound", (1, 2, b"pcm"), client.capture_epoch["sound"])
        assert client.socket.send.await_count == count
        async def stalled(_):
            await asyncio.Event().wait()
        killed = []
        process = SimpleNamespace(stdout=SimpleNamespace(readexactly=stalled), returncode=None,
                                  kill=lambda: killed.append(True), wait=AsyncMock())
        monkeypatch.setattr(desktop.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
        monkeypatch.setitem(desktop.C, "ears_retry", .001)
        with pytest.raises(OSError, match="没有继续交数据"):
            await client.record("mic")
        assert killed and process.wait.await_count == 1
    asyncio.run(run())


def test_rejected_pause_closes_sent_audio_and_disabled_mic_discards_continuation(client):
    async def run():
        client.connected = True
        client.echo = SimpleNamespace(last_echo_at=0)
        accepted = iter([False, True, False])
        client.speech = SimpleNamespace(accepts=lambda *_: next(accepted))
        client.opus = AsyncMock(return_value=b"opus")
        client.snapshot = AsyncMock(return_value=(Image.new("RGB", (4, 4)), client.screen))
        epoch = client.capture_epoch["mic"]
        rejected, sent = desktop.Pause(at=2), desktop.Pause(at=4)
        for segment, more, pause in [((0, 1, b"noise"), True, rejected), ((2, 3, b"voice"), True, sent),
                                     ((4, 5, b"noise"), False, None)]:
            client.mic_segments.put_nowait((segment, epoch, more, "turn", pause))
        finished = asyncio.Event()
        packets = []

        async def send(packet):
            if isinstance(packet, str):
                message = json.loads(packet)
                packets.append(message)
                if message["type"] == "audio" and not message.get("more"):
                    finished.set()

        client.socket.send.side_effect = send
        sender = asyncio.create_task(client.send_mic())
        try:
            await asyncio.wait_for(finished.wait(), 2)
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        assert not rejected.sent and sent.sent
        assert [m["type"] for m in packets] == ["audio", "speaking", "audio"]
        assert packets[1] == {"type": "speaking", "utterance": "turn", "at": 4}
        assert client.snapshot.await_count == 1 and not packets[-1]["picture"]
        assert not any(client.opus.call_args.args[0])
        assert len(client.opus.call_args.args[0]) / (2 * C["rate"]) == C["mic_tail"]

        enabled = deepcopy(client.settings)
        for stop in ("mic", "private", "present", "drop"):
            await client.configure(deepcopy(enabled))
            epoch = client.capture_epoch["mic"]
            await client.transmit_segment("mic", (10, 11, b"voice"), epoch, True, "unfinished", True)
            client.mic_segments.put_nowait(((12, 13, b"voice"), epoch, False, "unfinished", None))
            settings = deepcopy(enabled)
            if stop == "drop":
                client.drop_mic()
            else:
                if stop == "present":
                    settings[stop] = False
                else:
                    settings["switches"][stop] = stop == "private"
                await client.configure(settings)
            assert not client.utterance and client.mic_segments.empty() and not client.outbox.items()
            assert client.events[-1] == {"type": "capture", "phase": "stopped"}
            count = len(packets)
            await client.speaking("unfinished", desktop.Pause(at=12, sent=True), epoch)
            await client.transmit_segment("mic", (12, 13, b"voice"), epoch, False, "unfinished")
            assert len(packets) == count
    asyncio.run(run())


def test_broken_device_is_reported_after_retry_and_cleared(client, monkeypatch):
    async def run():
        monkeypatch.setitem(C, "poll", 0)
        monkeypatch.setitem(C, "ears_retry", 0)
        client.connected = True
        tries = 0

        async def record(kind):
            nonlocal tries
            tries += 1
            if tries < 4:
                raise OSError("没有麦克风")
            await client.tried(kind, True)
            await asyncio.Event().wait()
        client.record = record
        task = asyncio.create_task(client.ears("mic"))
        while tries < 4:
            await asyncio.sleep(0)
        await asyncio.sleep(0)
        said = [json.loads(call.args[0]) for call in client.socket.send.await_args_list]
        assert [m["broken"] for m in said if m["type"] == "switches"] == [["mic"], []]
        assert client.settings["switches"]["mic"]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await client.tried("picture", False)
        assert client.sharing()["broken"] == []  # 重试一次就好的不报
        await client.tried("picture", False)
        assert client.sharing()["broken"] == ["picture"]
        settings = deepcopy(client.settings)
        settings["switches"]["picture"] = False
        await client.configure(settings)
        assert client.sharing()["broken"] == []
    asyncio.run(run())


def test_screen_coordinates_masks_and_window_animation(monkeypatch):
    timeline = []
    monkeypatch.setattr(windows, "rectangles", lambda blocked: timeline.append("list") or [(-1900, -150, -1800, -50)])
    monkeypatch.setattr(windows.user, "GetSystemMetrics", lambda code: -1920 if code == 76 else -200)
    monkeypatch.setattr(windows.time, "sleep", lambda seconds: timeline.append(seconds))
    monkeypatch.setattr(windows, "grab", lambda *rect: timeline.append(rect) or Image.new("RGB", rect[2:]))
    _, masks = windows.capture(["QQ"], [0, 0, 1920, 1080])
    assert timeline == ["list", (-1920, -200, 1920, 1080), "list"]
    assert masks == [(20, 50, 120, 150)] * 2
    assert windows.subtract((20, 20, 80, 80), (0, 0, 100, 100)) == []
    assert windows.subtract((0, 0, 100, 100), (0, 0, 50, 100)) == [(50, 0, 100, 100)]


def test_window_ownership_and_enumeration_failure_never_look_clear(monkeypatch):
    assert windows.normal(" QQ.EXE ") == windows.normal("QQ") == "qq"
    monkeypatch.setattr(windows.user, "HungWindowFromGhostWindow", lambda hwnd: 10 if hwnd == 1 else 0)
    def pid(hwnd, out):
        out._obj.value = {10: 100, 2: 200, 3: 300}[hwnd]
    monkeypatch.setattr(windows.user, "GetWindowThreadProcessId", pid)
    monkeypatch.setattr(windows.user, "EnumChildWindows", lambda hwnd, callback, _: callback(3, 0) if hwnd == 2 else 0)
    assert windows.listed(1, {100: "qq"}, {"qq"})
    assert windows.listed(2, {200: "host", 300: "qq"}, {"qq"})
    with pytest.raises(OSError, match="没有列出来"):
        windows.listed(2, {200: "host"}, {"qq"})
    monkeypatch.setattr(windows.user, "GetForegroundWindow", lambda: 1)
    monkeypatch.setattr(windows, "process_names", lambda: {100: "qq"})
    with pytest.raises(PermissionError):
        windows.rectangles(["qq"])
    monkeypatch.setattr(windows, "process_names", lambda: {})
    monkeypatch.setattr(windows.user, "EnumWindows", lambda *_: 0)
    with pytest.raises(OSError):
        windows.rectangles(["qq"])


def test_presence_rejects_notification_and_keeps_video_grace_and_single_instance():
    presence = windows.Presence(600)
    assert not presence.sample(1000, 900, False, True)
    assert not presence.sample(1001, 901, False, False)
    for now in range(1002, 1007):
        active = presence.sample(now, 900, False, True)
    assert active
    assert presence.sample(1100, 900, False, False)
    assert not presence.sample(1606, 900, False, False)
    name = "Local\\winter-test-" + uuid4().hex
    first, second = windows.Instance(name), windows.Instance(name)
    try:
        assert first.first and not second.first and first.wake() and not first.wake()
    finally:
        second.close()
        first.close()


@pytest.mark.parametrize("state, failed, expected", [
    (5, 0, False),  # 平常，窗口最大化也是这个
    (1, 0, False),  # 锁屏
    (2, 0, True), (3, 0, True), (4, 0, True),
    (2, 1, False),  # 没问到
])
def test_fullscreen_asks_system_and_maximized_window_lets_him_leave(monkeypatch, state, failed, expected):
    def query(out):
        out._obj.value = state
        return failed
    monkeypatch.setattr(windows, "shell", SimpleNamespace(SHQueryUserNotificationState=query))
    fullscreen = windows.activity()[1]
    assert fullscreen is expected
    presence = windows.Presence(300)
    assert presence.sample(1000, 400, fullscreen, False) is expected


def test_bad_update_manifest_does_not_stop_helper(client, monkeypatch):
    factory = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"version": "next"}))
    monkeypatch.setattr(update.httpx, "AsyncClient", lambda **kwargs: factory(transport=transport, **kwargs))
    monkeypatch.setitem(desktop.C, "version", "test")
    async def run():
        client.asked.set()
        task = asyncio.create_task(client.upgrades())
        for _ in range(20):
            await asyncio.sleep(0)
            if any(message["type"] == "checked" for message in client.events):
                break
        assert not task.done()
        assert client.events[-1] == {"type": "checked", "text": "没查成，等会儿再试"}
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_playback_receipt_keeps_actual_times_until_ack(queue_path):
    queue = Outbox(queue_path)
    receipt = {"type": "played", "id": "played:say1", "say": "say1", "start": 10, "end": 13}
    queue.put(receipt)
    sent = []

    async def send(message, *_):
        sent.append(message)

    asyncio.run(queue.replay(send))
    asyncio.run(queue.replay(send))
    assert sent == [receipt, receipt]
    queue.ack(receipt["id"])
    assert queue.items() == []
    queue.close()


def test_headless_desktop_interaction():
    script = EARS.parent / "build" / "desktop_checks.gd"
    script.write_text('''extends SceneTree
class App extends "res://main.gd":
	func _ready():
		c = JSON.parse_string(FileAccess.get_file_as_string("res://ears/config.json"))
		add_child(root)
		add_child(bridge)
		_build()
	func _load_settings():
		settings = {"server":"ws://test.invalid", "token":"test", "name":"桌面", "device":"one", "present":true,
			"blocked":[], "switches":{"mic":true,"sound":false,"picture":true,"voice":false,"private":false,"live":false}}
	func _place(): pass
	func _reshape(): pass
	func _process(_delta): pass
	func _save(_configure = true): pass
	func _body(_others: Array[Rect2]) -> Array[Rect2]:
		return [Rect2(avatar.position, avatar.area.size)]

func _initialize():
	run.call_deferred()

func click(view: SubViewport, at: Vector2):
	for pressed in [true, false]:
		var event := InputEventMouseButton.new()
		event.button_index = MOUSE_BUTTON_LEFT
		event.pressed = pressed
		event.position = at
		view.push_input(event, true)

func run():
	create_timer(12).timeout.connect(func(): quit(1))
	var view := SubViewport.new()
	view.size = Vector2i(780, 720)
	root.add_child(view)
	var app := App.new()
	view.add_child(app)
	var here := app.state.merged({"here":true,"online":true,"listening":true,"type":"state"}, true)
	app._receive(here, PackedByteArray())
	app._receive({"type":"connection", "online":true}, PackedByteArray())
	var watching := here.merged({"watching":true,"focus":"跟着"}, true)
	app._receive(watching, PackedByteArray())
	assert(app.avatar.state_name == "peek_right" and app.avatar.retreat == 0)
	app.avatar.say("开心", ["点头"])
	var gesture = app.avatar.clip
	app._receive(watching.merged({"focus":"盯着"}, true), PackedByteArray())
	app.avatar._process(app.c.focus_shift)
	assert(app.avatar.posture == "focus_right" and app.avatar.pose.ParamPeek == 3)
	assert(app.avatar.attention == 1 and app.avatar.retreat == 0 and app.avatar.clip == gesture)
	app.avatar.finish_speaking()
	app._receive(watching, PackedByteArray())
	assert(app.avatar.posture == "peek_right" and app.avatar.retreat == 0)
	app._receive(watching.merged({"focus":"瞄一眼"}, true), PackedByteArray())
	assert(app.avatar.state_name == "lean_idle_right" and app.avatar.attention == 0)
	app._receive(here.merged({"here":false}, true), PackedByteArray())
	app._receive(here, PackedByteArray())
	assert(app.avatar.state_name == "peek_right" and app.avatar.retreat == 1)
	app._receive(here.merged({"watching":false, "scene":"phone"}, true), PackedByteArray())
	await create_timer(app.c.arrival_seconds + .1).timeout
	assert(app.avatar.state_name == "lean_phone_right")
	app._receive(here, PackedByteArray())
	assert(app.avatar.state_name == "lean_idle_right")
	await process_frame
	await process_frame
	app._show_menu()
	await process_frame
	assert(app.menu.size.y < view.size.y and app.menu.entries.mic.visible)
	app.menu.reveal(false)
	app.chat.add_message("pending", "等回执", true, true)
	app._switch("private", true)
	await process_frame
	assert(not app.chat.live_scroll.visible and app.chat.rows[0].pending)
	app._switch("private", false)
	app.chat.ack("pending")
	app.chat.clear()
	await create_timer(app.c.motion_seconds + .05).timeout
	var head: Array = app.avatar.manifest.states[app.avatar.state_name].touch.head
	click(view, app.avatar.rig.to_global(Vector2(head[0], head[1])))
	assert(not app.holding and not app.chat.input_open and app.touch_release > 0)
	app.touch_release = 0
	app.touch_kind = ""
	app.chat.open_input()
	await create_timer(.2).timeout
	app.holding = true
	app.press_at = -1
	click(view, app.chat.input.get_global_rect().get_center())
	assert(not app.holding)
	app.chat.request_history()
	app.chat.connection(false)
	assert(not app.chat.history_waiting and not app.chat.earlier.disabled)
	app.chat.connection(true)
	assert(app.chat.history_waiting)
	app.chat.show_history([{"who":"他","text":"你好","at":1,"from":"qq"}, {"who":"她","text":"嗯","at":2}])
	assert(app.chat.past[0].words == "QQ · 你好" and app.chat.past[1].words == "嗯")
	app._receive({"type":"capture", "phase":"recording"}, PackedByteArray())
	app._receive({"type":"capture", "phase":"waiting", "id":"heard", "utterance":"turn"}, PackedByteArray())
	assert(app.chat.recording)
	app._receive({"type":"capture", "phase":"idle"}, PackedByteArray())
	app._receive({"type":"heard", "id":"heard", "text":"我回来了"}, PackedByteArray())
	assert(app.chat.hearing.is_empty() and app.chat.rows[-1].words == "我回来了")
	app.chat.rows[-1].until = 0
	app._receive({"type":"capture", "phase":"waiting", "id":"joined", "utterance":"turn"}, PackedByteArray())
	app._receive({"type":"heard", "id":"joined", "text":"，带了点心", "join":true}, PackedByteArray())
	assert(app.chat.rows.size() == 1 and app.chat.rows[-1].words == "我回来了，带了点心")
	assert(not app.chat.recording and app.chat.rows[-1].until > app.chat._now() + app.chat.reading("我回来了"))
	app._receive({"type":"capture", "phase":"waiting", "id":"unfinished", "utterance":"turn"}, PackedByteArray())
	app._receive({"type":"ack", "id":"unfinished"}, PackedByteArray())
	app._receive({"type":"capture", "phase":"stopped"}, PackedByteArray())
	assert(app.chat.hearing.is_empty() and not app.chat.recording and not app.chat.failed)
	app.chat.heard({"id":"empty", "text":""})
	assert(app.chat.rows.size() == 1)
	assert(app.chat.reading("长".repeat(100)) == 60)
	app.settings.avatar_scale = .5
	app.settings.text_scale = 1.5
	app._sizes()
	assert(app.avatar.area.size.y == app.c.avatar_height * .5)
	assert(app.chat.theme.default_font_size == roundi(app.c.font_size * 1.5))
	app.speech.voice = false
	var receipts: Array = []
	app.speech.receipt.connect(func(message): receipts.append(message))
	app.speech.receive({"id":"one","text":"一句话","audio":false,"face":"开心","moves":[],"more":true}, PackedByteArray())
	app.speech.receive({"id":"two","text":"下一句","audio":false,"face":"","moves":[],"more":false}, PackedByteArray())
	app.preferences.open(false)
	await create_timer(.2).timeout
	assert(app.preferences.size.y < 720)
	app.preferences.scroll.scroll_vertical = int(app.preferences.stack.size.y)
	await process_frame
	click(view, app.preferences.switches.private.get_global_rect().get_center())
	assert(app.settings.switches.private)
	assert(app.chat.rows.is_empty() and app.chat.past.is_empty() and app.chat.input.text.is_empty())
	assert(app.speech.current.is_empty() and app.speech.queue.is_empty())
	assert(receipts.size() == 2 and receipts[0].say == "one" and receipts[1].say == "two")
	app._switch("private", false)
	app.preferences.hide()
	app.edge = "right"
	app.settings.switches.picture = true
	app.state.watching = false
	app._show_state()
	assert(app.avatar.state_name == "lean_idle_right" and not app.chat.indicators.picture.active)
	app.state.watching = true
	app.state.focus = "跟着"
	app._show_state()
	assert(app.avatar.state_name == "peek_right" and app.chat.indicators.picture.active)
	app._switch("picture", false)
	assert(app.avatar.state_name == "lean_idle_right")
	app._switch("picture", true)
	app.state.here = false
	app._show_state()
	assert(not app.avatar.visible and not app.chat.indicators.picture.active and app.chat.indicators.mic.active)
	app.state.here = true
	app.edge = "top"
	app._show_state()
	assert(app.avatar.state_name == "peek_top" and app.avatar.retreat == 0)
	app.state.watching = false
	app._show_state()
	assert(app.avatar.state_name == "awake")
	app.avatar.show_state("held")
	app.dragging = true
	app._show_state()
	app.avatar.say("开心", ["点头"])
	assert(app.avatar.state_name == "held" and app.avatar.clip == "PocketHeld")
	app.avatar.finish_speaking()
	app.avatar._process(7)
	assert(app.avatar.face.is_empty())
	app.dragging = false
	app.avatar.show_state("lean_idle_right")
	app.avatar.say("开心", [])
	assert(app.avatar.clip == "RightPocketBright")
	app.avatar._process(.1)
	app.avatar.say("不高兴", [])
	assert(not app.avatar.previous.is_empty())
	app.avatar.touched = "head"
	head = app.avatar.manifest.states[app.avatar.state_name].touch.head
	app.avatar.touch_at(app.avatar.rig.to_global(Vector2(head[0] - head[2] / 2, head[1])))
	assert(app.avatar.touch_side < 0)
	app.avatar._process(.11)
	app.avatar.touched = ""
	app.avatar._process(.1)
	assert(app.avatar.touch_amount > 0 and app.avatar.touch_amount < 1)
	app.state.scene = "phone"
	app.state.asleep = true
	app._show_state()
	app.avatar.say("开心", ["点头"])
	app.avatar.hear()
	assert(app.avatar.clip == "SleepBreath" and app.avatar.face.is_empty())
	var breath = app.avatar.clips.SleepBreath
	assert(app.avatar.rig.get_parameter_ids().size() == breath.curves.size())
	for channel in breath.curves:
		assert(channel in app.avatar.rig.get_parameter_ids())
	var peak = breath.curves.ParamBreath[1][0]
	app.avatar._process(peak)
	assert(app.avatar.rig.get_parameter("ParamBreath") > .99)
	assert(app.avatar.rig.get_parameter("ParamQuilt") > .9)
	app._show_state()
	assert(app.avatar.elapsed == peak)
	app.avatar._process(breath.seconds - peak)
	assert(app.avatar.rig.get_parameter("ParamBreath") < .01)
	assert(app.avatar.area.size.x > app.avatar.area.size.y)
	head = app.avatar.manifest.states.asleep.touch.head
	assert(app.avatar.hit(app.avatar.rig.to_global(Vector2(head[0], head[1]))) == "head")
	app._grab()
	app._follow(app.drag_origin + Vector2i(0, 100), .1)
	assert(app.dragging and app.avatar.asleep)
	app._drop()
	assert(app.avatar.asleep and is_equal_approx(app.avatar.elapsed, breath.seconds))
	app.state.asleep = false
	app.edge = "right"
	app._show_state()
	assert(app.avatar.state_name == "lean_phone_right" and not app.avatar.clip.is_empty())
	app.avatar._process(.1)
	print("DESKTOP_CHECKS_OK")
	app.free()
	view.free()
	quit()
''', encoding="utf-8", newline="\n")
    try:
        result = subprocess.run([os.environ.get("GODOT", "godot"), "--headless", "--audio-driver", "Dummy",
                                 "--path", str(EARS.parent), "--log-file", str(EARS.parent / "build/desktop_checks.log"),
                                 "--script", str(script)], capture_output=True, encoding="utf-8", timeout=25, creationflags=0x08000000)
        output = result.stdout + result.stderr
        assert result.returncode == 0 and "DESKTOP_CHECKS_OK" in output and "SCRIPT ERROR" not in output, output
    finally:
        script.unlink()
