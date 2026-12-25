"""离线回放器回放清醒期：用新身体录的一天，用当前代码重跑，零分叉。
录的是 dfy/core（boot 记 body=core），回放按 boot 的 body 选内核重建。"""

from datetime import timedelta

from dfy import config, images, prompting
from dfy import events as ev
from dfy.inbox import Arrival
from dfy.replay import ReplayClock, ReplayPet, ReplayRecorder, replay
from dfy.simworld import day_script, local

from .conftest import DAY, AwakeRig

REASON = "测试回放"
PERSONA = "我是测试用的它。"
PNG = b"\x89PNG\r\n\x1a\n" + b"fake" * 10


def record_day(tmp_path):
    """用新身体录一天：消息、他插话、15:00 危机、一张图、JEV 一段时间挂掉；中午 12:50 好好关机重启一次。"""
    pics = tmp_path / "images"
    pics.mkdir()
    cat = images.save(PNG, "image/png", pics)
    arrivals = day_script(DAY) + [
        Arrival(local(DAY, "08:10") + timedelta(seconds=1), "别说了，我要去开会了"),
        Arrival(local(DAY, "10:00"), "（发了1张图片）", images=(cat,)),
    ]
    rig = AwakeRig(local(DAY, "06:50"), arrivals=arrivals, db=tmp_path / "e.db", images_dir=pics,
                   persona=lambda: PERSONA, jev_down=[(local(DAY, "18:00"), local(DAY, "18:30"))])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "12:50"))
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "08:30", days=1))
    return rig


def test_awake_records_every_outside_input(tmp_path):
    rig = record_day(tmp_path)
    ios = rig.events(ev.MODEL_IO)
    assert len(ios) == len(rig.events(ev.MODEL_CALL))
    roles = {e.payload["role"] for e in ios}
    assert {"awake", "look"} <= roles  # 会话一轮、看图
    assert any(e.payload["provider"] == "openrouter" for e in ios)  # 判断接口（JEV）
    assert any(e.payload["provider"] == "openrouter" and e.payload["status"] == 503 for e in ios)
    assert all(e.payload["body"] == config.CORE_BODY for e in rig.events(ev.BOOT))  # core 录的
    assert rig.events(ev.HELD) and rig.events(ev.LOOK)


def test_same_code_replays_awake_with_zero_divergence(tmp_path):
    rig = record_day(tmp_path)
    pics = tmp_path / "images"
    # 留痕按模拟时钟记：否则它落在现实时间，回放会一直跑到那时，在最后一段末尾报"原记录到此为止"
    for boot in (0, 1):
        r = replay(rig.log, reason=REASON, boot=boot, persona=lambda: PERSONA, images_dir=pics, clock=rig.clock)
        assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
        assert r.compared == r.total > 100
        assert not r.prompt_changes and not r.truncated


def test_replay_heartbeat_keeps_scene_diagnostics(tmp_path):
    at = local(DAY, "10:00")
    detail = {"missed": {"dropped": 2}, "board_bad": "小图解不开"}
    payload = {"device": "电脑", "why": "asked"} | detail
    scene = ev.Event(1, at, None, ev.SCENE, False, payload)
    rec = ReplayRecorder(ev.EventLog(":memory:"), ReplayClock(at), [scene])
    pet = ReplayPet(rec, tmp_path, None)

    assert pet.look("电脑", notes=False) == detail


def test_replay_feeds_back_send_failures(tmp_path):
    # 他那边收不到（她用「聊天·说」回，聊天软件断着）：原来没发出去的，回放时也发不出去，回执照旧
    from dfy.inbox import SendError

    from .test_phone import chatting

    def down(text, image=None):
        raise SendError("网络断了")

    rig = chatting(AwakeRig(local(DAY, "08:00"), arrivals=day_script(DAY)[:1], db=tmp_path / "e.db", sender=down,
                            persona=lambda: PERSONA))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "09:30"))
    assert all(e.payload.get("failed") for e in rig.events(ev.MESSAGE_OUT))
    r = replay(rig.log, reason=REASON, persona=lambda: PERSONA)
    assert r.ok, r.divergence and r.divergence.why


def test_world_change_is_reported_but_outputs_still_fed(tmp_path, monkeypatch):
    rig = record_day(tmp_path)
    original = prompting._template
    changed = prompting.Template(original("world_core").template + "\n你住在一台小服务器里。\n")
    monkeypatch.setattr(prompting, "_template", lambda name: changed if name == "world_core" else original(name))
    # 两段都开过新会话（06:50 醒来、第二天大睡醒来前整理完开的那段）：系统提示里的世界说明（world_core）是新的。
    # 会话一轮的请求变了，记进 prompt_changes；模型的输出照旧喂回去，后面的事件全都对得上
    for boot in (0, 1):
        r = replay(rig.log, reason=REASON, boot=boot, persona=lambda: PERSONA, images_dir=tmp_path / "images",
                   clock=rig.clock)
        assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
        assert r.compared == r.total
        assert r.prompt_changes and {c.role for c in r.prompt_changes} == {"awake"}


def test_awake_replay_writes_no_access(tmp_path):
    rig = record_day(tmp_path)
    before = rig.log.last().seq
    replay(rig.log, persona=lambda: PERSONA, images_dir=tmp_path / "images")
    assert not rig.events(ev.ACCESS)
    assert rig.log.last().seq == before


def test_replay_stops_where_the_record_ends(tmp_path):
    # 默认用法（scripts/replay.py 不传时钟）：纯只读回放到原记录末尾即止，不写留痕，不报"原记录到此为止"
    rig = record_day(tmp_path)
    last = rig.log.last()
    r = replay(rig.log, boot=1, persona=lambda: PERSONA, images_dir=tmp_path / "images")
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert not r.truncated and r.compared == r.total
    assert r.ended_at == last.ts and r.total == last.seq - rig.events(ev.BOOT)[1].seq + 1
    assert not rig.events(ev.ACCESS)


def test_inbox_flushed_at_shutdown_replays(tmp_path):
    """关机前收件箱落盘的那几条：回放到关机前才递进收件箱，零分叉。"""
    rig = AwakeRig(local(DAY, "10:00"), db=tmp_path / "e.db", persona=lambda: PERSONA)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:05"))
    rig.inbox.deliver(rig.clock.now() - timedelta(seconds=30), "关机前刚到的")
    rig.awake.shutdown("stop_signal")
    assert rig.events(ev.MESSAGE_IN)[-1].payload.get("shutdown")
    r = replay(rig.log, reason=REASON, boot=0, persona=lambda: PERSONA, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert r.compared == r.total and not r.truncated


def test_keys_added_later_are_not_divergences():
    """后来才记的键（session_start 的 tool_names、stimulus 的 accessed、session_end 的 night）：
    原记录里没有就不算分叉；原记录里有就照常比。"""
    from dfy.events import Event
    from dfy.replay import differ

    t = local(DAY, "10:00")

    def one(kind, payload):
        return Event(1, t, None, kind, kind in ev.INNER_KINDS, payload)

    start = {"tools": "h"}
    assert differ(one(ev.SESSION_START, start), one(ev.SESSION_START, start | {"tool_names": ["a"]})) is None
    assert differ(one(ev.STIMULUS, {"text": "x"}), one(ev.STIMULUS, {"text": "x", "accessed": [3]})) is None
    assert differ(one(ev.SESSION_END, {"why": "fuse"}), one(ev.SESSION_END, {"why": "fuse", "night": True})) is None
    assert differ(one(ev.SESSION_END, {"why": "fuse", "night": True}), one(ev.SESSION_END, {"why": "fuse"}))
    assert differ(one(ev.STIMULUS, {"text": "x", "accessed": [3]}), one(ev.STIMULUS, {"text": "x", "accessed": [4]}))
    assert differ(one(ev.TURN, {"content": ""}), one(ev.TURN, {"content": "", "tool_names": []}))  # 别的类型照常
    result = {"name": "use", "content": "【逛的说明】"}
    new = result | {"read_block": "逛"}
    assert differ(one(ev.TOOL_RESULT, result), one(ev.TOOL_RESULT, new)) is None
    assert differ(one(ev.TOOL_RESULT, new), one(ev.TOOL_RESULT, result | {"read_block": "群"}))


def test_measured_numbers_are_taken_from_the_record():
    """一轮带的图有多重、估成多少 token 是身体量的：回放时原图多半不在，自己量的不一样，照原记录的记
    （脑子的余量、体力都从它们折出来）。原记录里没量的那一轮，回放也不记。"""
    from dfy.events import Event, EventLog
    from dfy.replay import ReplayClock, ReplayRecorder

    t = local(DAY, "10:00")
    turn = {"content": "", "reasoning": "", "tool_calls": [], "prompt_tokens": 9, "output_tokens": 1}
    expected = [Event(1, t, None, ev.TURN, True, turn | {"image_bytes": 500, "image_tokens": 900}),
                Event(2, t, None, ev.TURN, True, turn)]
    log = EventLog(":memory:")
    rec = ReplayRecorder(log, ReplayClock(t), expected)
    first = rec(ev.TURN, turn | {"image_bytes": 3, "image_tokens": 1})
    assert (first.payload["image_bytes"], first.payload["image_tokens"]) == (500, 900) and rec.state.ctx_bytes == 500
    second = rec(ev.TURN, turn | {"image_bytes": 3, "image_tokens": 1})
    assert "image_bytes" not in second.payload and "image_tokens" not in second.payload
    log.close()
