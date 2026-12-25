"""好好关机 + 醒来知道自己断片了（第 4 节）。"""

import signal
from datetime import timedelta

from dfy import events as ev
from dfy.__main__ import live, stop_on_signals
from dfy.inbox import Arrival
from dfy.replay import replay
from dfy.simworld import local

from .conftest import DAY, AwakeRig


def run_then_stop(tmp_path):
    """10:03 他发消息，它读了在客户端回他：第一段当场说了，第二段还在两段之间那一下停顿里，这时被叫停。"""
    rig = AwakeRig(local(DAY, "10:00"), arrivals=[Arrival(local(DAY, "10:03"), "在吗")], db=tmp_path / "e.db")
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:03") + timedelta(seconds=0.5))
    rig.awake.stop()
    rig.awake.run_until(local(DAY, "10:20"))  # 叫停之后不再往下跑
    rig.awake.shutdown("stop_signal")
    return rig


def test_clean_shutdown_records_unsent_and_wakes_knowing(tmp_path):
    rig = run_then_stop(tmp_path)
    [down] = rig.events(ev.SHUTDOWN)
    # 正文在客户端里说，不等打字：第一段当场说了，第二段要等两段之间那一下（TYPING_PAUSE_SECONDS），没来得及
    assert down.payload["unsent"] == ["嗯，我在"]
    assert [(e.payload["text"], e.payload["via"]) for e in rig.events(ev.MESSAGE_OUT)] == [("看到了", "face")]
    assert rig.clock.now() < local(DAY, "10:04")
    rig.log.close()

    again = AwakeRig(local(DAY, "10:30"), db=tmp_path / "e.db")
    again.awake.boot()
    again.awake.run_until(local(DAY, "10:31"))
    boot = again.events(ev.BOOT)[-1]
    told = next(e for e in again.events(ev.STIMULUS) if e.seq > boot.seq).payload["text"]
    assert "身体停机维护了一阵：从 10:03 到 10:30，共30分钟" in told
    assert "之前没说出去的：「嗯，我在」" in told
    again.log.close()


def test_shutdown_segment_replays(tmp_path):
    rig = run_then_stop(tmp_path)
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert r.compared == r.total
    rig.log.close()


def test_live_shuts_down_cleanly_when_stopped(awake_at, tmp_path):
    rig = awake_at("10:00", client=False)  # 要看档案第一条是 boot：不预先记客户端连着
    rig.awake.stop()
    live(rig.awake, rig.clock, until=local(DAY, "11:00"), alive_path=tmp_path / "alive")
    # 全新的档案一起来就开了一段（boot 里开的），叫停了就不再往下想，好好记下关机
    kinds = [e.kind for e in rig.events()]
    assert kinds[0] == ev.BOOT and kinds[-1] == ev.SHUTDOWN
    assert ev.STIMULUS not in kinds and ev.TURN not in kinds


def test_signals_ask_it_to_stop(awake_at):
    rig = awake_at("10:00")
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        stopper = stop_on_signals(rig.awake)
        signal.raise_signal(signal.SIGINT)
        stopper.join(5)  # 处理函数只置标志，stop() 由这个线程调
        assert rig.awake.stopped
    finally:
        for s, h in old.items():
            signal.signal(s, h)
