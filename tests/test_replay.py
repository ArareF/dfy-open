"""离线回放器（第 13 节）的通用规矩：纯只读不写留痕、不出网、改了代码报第一处分叉、录得不全的和旧身体的段落照实拒绝。
清醒期一整天的回放见 tests/test_replay_awake.py。"""

import shutil

import pytest

from dfy import config
from dfy import events as ev
from dfy.inbox import Arrival
from dfy.replay import NotReplayable, replay
from dfy.simworld import day_script, local

from .conftest import DAY, AwakeRig
from .old_archive import VERSION, old_morning

REASON = "测试回放"
PERSONA = "我是测试用的它。"


@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    """新身体录好的一个白天（整个文件只录一次）：交回事件表文件。"""
    where = tmp_path_factory.mktemp("day")
    rig = AwakeRig(local(DAY, "06:50"), arrivals=day_script(DAY)[:3], db=where / "e.db", persona=lambda: PERSONA,
                   errands_at=10, errands=(("use", {"block": "聊天", "do": "说", "on": "晚点见"}),))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "16:00"))
    rig.log.close()
    return where / "e.db"


@pytest.fixture
def day_log(recorded, tmp_path):
    """录好的那一天，每个用例一份副本。"""
    shutil.copy(recorded, tmp_path / "e.db")
    log = ev.EventLog(tmp_path / "e.db")
    yield log
    log.close()


def kinds(log, kind):
    return [e for e in log.all() if e.kind == kind]


def test_changed_code_reports_first_divergence(day_log, monkeypatch):
    # 打字慢了：第一条经聊天软件发的话（「聊天·说」）发出去的时间就对不上了
    # （正文在客户端里说，不按打字速度等）
    monkeypatch.setattr(config, "TYPING_SECONDS_PER_CHAR", 10)
    r = replay(day_log, reason=REASON, persona=lambda: PERSONA)
    d = r.divergence
    assert d is not None and d.expected.kind == ev.MESSAGE_OUT and "时间差了" in d.why


def test_old_records_without_model_io_are_refused(day_log, tmp_path):
    old = ev.EventLog(tmp_path / "old.db")
    old.copy_in(e for e in day_log.all() if e.kind != ev.MODEL_IO)
    with pytest.raises(NotReplayable, match="model_io"):
        replay(old, reason=REASON)
    old.close()


def test_old_body_segment_names_the_version_to_check_out(tmp_path):
    """旧身体（v2 心跳）录的段落当前代码不回放：照实说检出哪个版本，不崩，也不留调阅痕迹（还没读）。"""
    log = ev.EventLog(tmp_path / "e.db")
    old_morning(log, DAY)
    with pytest.raises(NotReplayable, match=f"旧身体录的，请检出 boot 里记的版本 {VERSION} 再回放"):
        replay(log, reason=REASON)
    assert not kinds(log, ev.ACCESS)
    # 没记版本的（加 DFY_VERSION 之前录的）也照实说
    log.append(local(DAY, "10:00"), ev.BOOT, {"downtime_seconds": 3600, "activity": "sleep"})
    with pytest.raises(NotReplayable, match="boot 里没记代码版本：请检出v3 切换之前的版本"):
        replay(log, reason=REASON)
    log.close()


def test_old_kernel_segment_names_the_version_to_check_out():
    """清醒期（v3，boot 记着 body=awake）录的段落也不回放：说检出哪个版本，不留调阅痕迹。"""
    log = ev.EventLog(":memory:")
    log.append(local(DAY, "07:00"), ev.BOOT, {"downtime_seconds": None, "activity": None, "body": "awake",
                                              "version": "abc1234"})
    with pytest.raises(NotReplayable, match="旧内核录的，请检出 boot 里记的版本 abc1234 再回放"):
        replay(log, reason=REASON)
    assert not kinds(log, ev.ACCESS)
    log.close()


def test_what_another_process_wrote_mid_segment_replays(tmp_path):
    """别的进程半路写进来的（scripts/heal.py 放开她时那句 pending；身体自己也写 pending）：回放到那儿原样抄进去，零分叉。"""
    rig = AwakeRig(local(DAY, "10:00"), db=tmp_path / "e.db", persona=lambda: PERSONA)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:30"))
    ev.append_external(rig.log, local(DAY, "10:30"), ev.PENDING, {"text": "（身体）有人来看过你了。", "level": "plain"})
    rig.awake.run_until(local(DAY, "12:00"))
    assert any("有人来看过你了" in e.payload["text"] for e in kinds(rig.log, ev.STIMULUS))
    r = replay(rig.log, reason=REASON, persona=lambda: PERSONA, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    rig.log.close()


def test_new_body_segment_after_old_ones_still_replays(tmp_path):
    """旧档案接上新身体以后，新身体那一段照样回放；更早的旧段落要检出旧版本。"""
    db = tmp_path / "e.db"
    log = ev.EventLog(db)
    old_morning(log, DAY)
    log.close()
    rig = AwakeRig(local(DAY, "10:00"), db=db, persona=lambda: PERSONA)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "12:00"))
    assert replay(rig.log, reason=REASON, persona=lambda: PERSONA, clock=rig.clock).ok
    with pytest.raises(NotReplayable, match="旧身体录的"):
        replay(rig.log, reason=REASON, boot=0, persona=lambda: PERSONA, clock=rig.clock)
    rig.log.close()


def test_messages_landed_at_shutdown_replay_with_all_they_carried(tmp_path):
    """关机那一刻才落盘的私信：回放到关机前递回收件箱，带着当初的每一项（以前漏了 app、seen、heard，QQ 来的会分叉），
    引用的那条照 reply_to 重新算出编号。"""
    rig = AwakeRig(local(DAY, "10:00"), db=tmp_path / "e.db", persona=lambda: PERSONA,
                   arrivals=[Arrival(local(DAY, "10:20"), "明天去", platform_id="qq:1", app="qq")])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:40"))
    rig.inbox.deliver(rig.clock.now(), "还是后天", platform_id="qq:2", app="qq", reply_to="qq:1",
                      context="他引用了他的消息：「明天去」")
    rig.awake.shutdown("stop_signal")
    last = kinds(rig.log, ev.MESSAGE_IN)[-1].payload
    assert last["shutdown"] and last["app"] == "qq" and last["reply_seq"] == kinds(rig.log, ev.MESSAGE_IN)[0].seq
    r = replay(rig.log, reason=REASON, persona=lambda: PERSONA, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    rig.log.close()


def test_stimulus_recorded_before_recalled_key_replays(tmp_path):
    """加 recalled 之前录的刺激（想起了也没记是哪条）：回放照现在的代码多记了 recalled，不算分叉。"""
    rig = AwakeRig(local(DAY, "10:00"), db=tmp_path / "e.db", persona=lambda: PERSONA,
                   arrivals=[Arrival(local(DAY, "10:12"), "今天刷到函馆朝市的海胆盖饭视频好馋")])
    item = "- 函馆朝市门口挂着蓝布帘的那家海胆盖饭特别鲜"
    rig.log.append(local(DAY, "09:00", days=-30), ev.MEMORY, {
        "part": ev.LEARNED, "text": f"## 走街\n\n{item}", "sections": ["## 走街"],
        "items": [{"id": 1, "section": "## 走街", "text": item}], "next": 2, "ops": {"add": [{"id": 1}]}})
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:30"))
    assert any(e.payload.get("recalled") == [1] for e in kinds(rig.log, ev.STIMULUS))
    old = ev.EventLog(tmp_path / "old.db")
    old.copy_in(ev.Event(e.seq, e.ts, e.tick, e.kind, e.inner,
                         {k: v for k, v in e.payload.items() if k != "recalled"} if e.kind == ev.STIMULUS else e.payload)
                for e in rig.log.all())
    r = replay(old, reason=REASON, persona=lambda: PERSONA, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    old.close()
    rig.log.close()


def test_replay_is_readonly_and_writes_no_access(day_log):
    ro = ev.EventLog(day_log.path, readonly=True)
    try:
        r = replay(ro, persona=lambda: PERSONA)
        assert r.ok, r.divergence and r.divergence.why
    finally:
        ro.close()
    assert not kinds(day_log, ev.ACCESS)


def test_replay_never_touches_network(day_log, monkeypatch):
    import httpx

    def boom(*a, **k):
        raise AssertionError("回放不该出网")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", boom)
    r = replay(day_log, reason=REASON, persona=lambda: PERSONA)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
