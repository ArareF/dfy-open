"""定时安静抬头（quiet(minutes?)）与群机器人回复 JEV 问法测试。

覆盖：
1. quiet(minutes=5) 歇下、回体力，到点叫起来，且回放零分叉
2. 越界分钟自动夹到 1..QUIET_MAX_MINUTES；体力满了歇不下去就醒着安静待着，定的点照样响
3. 定时 quiet 期间提前来了新消息：正常响应并清掉旧定时，原定时间不再误响
4. quiet() 不填 minutes：回话「安静待着。」，歇到默认 HEART_GAP（30 分钟）心跳
5. 说话正文 + quiet(minutes=5) 同轮调用：话照发，5 分钟后照常抬头
6. senses.GROUP_TALK_ACTIVE 问法覆盖她刚发群机器人指令的回执/出图，同时排除别人玩机器人
"""


from dfy import config, senses
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core import hand
from dfy.core.life import Core
from dfy.devices import Signals
from dfy.events import EventLog
from dfy.inbox import Inbox
from dfy.llm import DeepSeek, Jev
from dfy.perception import JevPerceiver
from dfy.recorder import Recorder
from dfy.replay import replay
from dfy.simworld import FakeClient, FakeWorld, echoes, local

from .conftest import DAY, seed_client
from .test_core_loop import QUIET, Script

import httpx


def _run_core(turns, *, until="10:15", start="10:00", arrivals=()):
    clock = SimClock(local(DAY, start))
    log = EventLog(":memory:")
    rec = Recorder(log, clock)
    seed_client(log)
    script = Script(turns)
    jev = FakeWorld(clock).transport()
    mock = httpx.MockTransport(lambda r: jev.handle_request(r) if str(r.url) == config.JEV_URL else script(r))
    inbox = Inbox()
    for when, text in arrivals:
        inbox.deliver(when, text, device="书房电脑", heard=True)
    signals = Signals(inbox.wake)
    core = Core(
        rec, DeepSeek("k", clock, rec.model_call, mock),
        perceiver=JevPerceiver(Jev("k", rec.model_call, mock)),
        inbox=inbox, persona=lambda: "我是它。",
        pet=FakeClient(echoes(signals, clock)), signals=signals,
    )
    core.boot()
    core.run_until(local(DAY, until))
    return core, script, list(log.all()), log, clock


def test_quiet_minutes_rests_until_the_time_and_replays():
    """quiet(minutes=5)：歇下（回体力），5 分钟后叫起来（不等 30 分钟），且回放零分叉。"""
    core, _script, events, log, clock = _run_core(
        [("", [("quiet", {"minutes": 5})]), QUIET],
        until="10:08",
    )
    res = [e for e in events if e.kind == ev.TOOL_RESULT and e.payload.get("name") == hand.QUIET]
    assert len(res) == 1
    assert "5 分钟" in res[0].payload["content"]

    acts = [e.payload for e in events if e.kind == ev.ACT]
    assert acts[:2] == [{"act": "rest", "minutes": 5, "why": "self"}, {"act": "up", "why": "done"}]

    # 10:05 准点叫起来（远早于 30 分钟 HEART_GAP）
    beats = [e for e in events if e.kind == ev.STIMULUS and "到点了，抬头看一眼。" in e.payload.get("text", "")]
    assert len(beats) == 1
    assert beats[0].ts.astimezone(config.LIFE_TZ).strftime("%H:%M") == "10:05"

    r = replay(log, reason="测试 quiet(minutes) 定时抬头回放", persona=lambda: "我是它。", clock=clock)
    log.close()
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_quiet_minutes_clamps_out_of_range():
    """越界分钟夹到 1..QUIET_MAX_MINUTES。"""
    core, _script, events, log, _clock = _run_core(
        [
            ("", [("quiet", {"minutes": 0})]),
            ("", [("quiet", {"minutes": 999})]),
            QUIET,
        ],
        until="10:03",
    )
    res = [e for e in events if e.kind == ev.TOOL_RESULT and e.payload.get("name") == hand.QUIET]
    assert len(res) == 2
    assert "1 分钟" in res[0].payload["content"]
    assert f"{config.QUIET_MAX_MINUTES} 分钟" in res[1].payload["content"]
    log.close()


def test_quiet_minutes_cancelled_when_new_message_arrives_early():
    """定时 quiet 10 分钟期间 10:03 来了新消息：正常响应并取消旧定时，10:10 不再误唤醒。"""
    _core, _script, events, log, _clock = _run_core(
        [
            ("", [("quiet", {"minutes": 10})]),
            ("收到了。", []),
            QUIET,
        ],
        until="10:15",
        arrivals=[(local(DAY, "10:03"), "先看一眼")],
    )
    assert any(e.kind == ev.TURN and e.payload.get("content") == "收到了。" for e in events)
    beats = [e for e in events if e.kind == ev.STIMULUS and "到点了，抬头看一眼。" in e.payload.get("text", "")]
    assert len(beats) == 0
    log.close()


def test_quiet_without_minutes_preserves_default_heart_gap():
    """不传 minutes 时：回话仍为「安静待着。」，歇着不定多久，按默认 30 分钟心跳。"""
    _core, _script, events, log, _clock = _run_core(
        [("", [("quiet", {})]), QUIET],
        until="10:20",
    )
    res = [e for e in events if e.kind == ev.TOOL_RESULT and e.payload.get("name") == hand.QUIET]
    assert len(res) == 1 and res[0].payload["content"] == "安静待着。"
    rests = [e for e in events if e.kind == ev.ACTION_START and e.payload.get("action") == "rest"]
    assert rests and rests[0].payload.get("until") is None
    # 10:20 未满 30 分钟，不应提前心跳
    stims = [e for e in events if e.kind == ev.STIMULUS]
    assert len(stims) == 1
    log.close()


def test_quiet_minutes_works_alongside_spoken_reply():
    """正文说话 + 同轮调用 quiet(minutes=5)：正文正常发出，且 5 分钟后准点抬头。"""
    _core, _script, events, log, _clock = _run_core(
        [("行，我五分钟后再看一眼。", [("quiet", {"minutes": 5})]), QUIET],
        until="10:08",
    )
    assert any(e.kind == ev.MESSAGE_OUT and "五分钟后" in e.payload.get("text", "") for e in events)
    beats = [e for e in events if e.kind == ev.STIMULUS and "到点了，抬头看一眼。" in e.payload.get("text", "")]
    assert len(beats) == 1
    assert beats[0].ts.astimezone(config.LIFE_TZ).strftime("%H:%M") == "10:05"
    log.close()


def test_group_talk_active_prompt_covers_her_bot_commands_and_excludes_others():
    """GROUP_TALK_ACTIVE 覆盖群机器人回复她刚发指令的场景，同时明确排除别人发指令与回复别人。"""
    prompt = senses.GROUP_TALK_ACTIVE.instructions
    assert "机器人" in prompt and "指令" in prompt
    assert "别人" in prompt and "机器人回复别人" in prompt
    # 未发言场景的 GROUP_TALK 保持独立
    assert "最近没有发言" in senses.GROUP_TALK.instructions
