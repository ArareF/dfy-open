"""回应必须指向他的私信，并把成功、失败记录下来。"""

import asyncio
from types import SimpleNamespace

import pytest

from dfy import events as ev
from dfy.clock import SimClock
from dfy.discord_im import DiscordIM
from dfy.events import EventLog
from dfy.inbox import Inbox, SendError
from dfy.recorder import Recorder
from dfy.replay import replay_reactor
from dfy.simworld import local
from dfy.tools import phone
from tests.conftest import DAY


def test_reaction_records_real_result_and_message_identity():
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    msg = rec(ev.MESSAGE_IN, {"text": "你好", "platform_id": "123"})
    rec(ev.READ, {"seqs": [msg.seq], "by": "look_at_phone"})
    calls = []
    hands = SimpleNamespace(rec=rec, state=rec.state, reactor=lambda message, emoji: calls.append((message, emoji)))
    result = phone.react(hands, "他", "👍")  # 写「他」是他最近那条（11-27 起不写编号）
    assert calls == [("123", "👍")]
    assert "加了" in result
    assert rec.log.last().payload["result"] == {"ok": True}


def test_reaction_failure_is_recorded_and_missing_message_is_not_sent():
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    msg = rec(ev.MESSAGE_IN, {"text": "你好", "platform_id": "123"})
    rec(ev.READ, {"seqs": [msg.seq], "by": "look_at_phone"})
    def failed(message, emoji):
        raise SendError("连接中断")
    hands = SimpleNamespace(rec=rec, state=rec.state, reactor=failed)
    assert "连接中断" in phone.react(hands, "你好", "👍")
    assert rec.log.last().payload["error"] == "连接中断"
    assert "没找到「不在的话」" in phone.react(hands, "不在的话", "👍")


def test_reaction_in_private_chat_is_delivered_without_impersonating_a_message():
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", 42, inbox, clock)
    async def fetch_message(message_id):
        return SimpleNamespace(author=SimpleNamespace(id=7), content="刚说的话")
    channel = SimpleNamespace(id=123, fetch_message=fetch_message)
    user = SimpleNamespace(dm_channel=channel)
    im._client = SimpleNamespace(user=SimpleNamespace(id=7), get_user=lambda _: user)
    payload = SimpleNamespace(user_id=42, guild_id=None, channel_id=123, message_id=50, emoji="👍")
    asyncio.run(im.on_raw_reaction_add(payload))
    [arrival] = inbox.take(clock.now())
    assert arrival.kind == "reaction"
    assert "刚说的话" in arrival.text and "👍" in arrival.text
    payload.channel_id = 999
    asyncio.run(im.on_raw_reaction_add(payload))
    assert inbox.take(clock.now()) == []


def test_reaction_does_not_count_as_new_user_message():
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    rec(ev.REACTION_IN, {"text": "他点了 👍"})
    assert rec.state.last_user_msg_at is None
    assert rec.state.unread[0].kind == "reaction"


def test_reaction_replay_uses_recorded_result_without_network():
    event = SimpleNamespace(payload={"plugin": "discord", "tool": "react", "result": {"ok": True}})
    recorder = SimpleNamespace(next_expected=lambda kind: event)
    replay_reactor(recorder)("123", "👍")
    qq = SimpleNamespace(payload={"plugin": "qq", "tool": "react", "error": "QQ 认不出"})
    with pytest.raises(SendError, match="QQ 认不出"):
        replay_reactor(SimpleNamespace(next_expected=lambda kind: qq))("qq:5", "👍", channel="qq:500")


# ---- 群消息回应 ----

def _group_hands():
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    said = rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "闲聊", "platform_id": "qq:7",
                             "author_id": "qq:3", "author": "小明", "him": False, "text": "哈哈",
                             "arrived_at": local(DAY, "10:00").isoformat()})
    calls = []
    hands = SimpleNamespace(rec=rec, state=None, reactor=lambda *a, **k: calls.append((a, k)))
    hands.state = rec.state
    return hands, said, calls


def test_reaction_on_a_group_message_goes_to_that_group():
    hands, said, calls = _group_hands()
    assert "没找到「哈哈」" in phone.react(hands, "哈哈", "微笑", hands.state.groups[0])  # 还没看群
    hands.rec(ev.GROUP_READ, {"channel": "qq:500", "upto": said.seq, "n": 1})
    hands.state = hands.rec.state
    g = hands.state.groups[0]
    assert phone.react(hands, "小明", "微笑", g) == "给群「闲聊」里小明那条「哈哈」加了 微笑 回应。"  # 写名字是他最近那条
    assert calls == [(("qq:7", "微笑"), {"channel": "qq:500"})]
    assert hands.rec.log.last().payload == {"op": "call", "plugin": "qq", "tool": "react",
                                            "args": {"seq": said.seq, "emoji": "微笑"}, "result": {"ok": True}}


def test_discord_group_reaction_preserves_unicode_and_checks_channel():
    clock = SimClock(local(DAY, "10:00"))
    im = DiscordIM("token", 42, Inbox(), clock, groups=SimpleNamespace(), channels=frozenset({500}))
    added = []

    class Partial:
        def __init__(self, mid):
            self.mid = mid

        async def add_reaction(self, emoji):
            added.append((self.mid, emoji))

    channel = SimpleNamespace(get_partial_message=Partial)
    im._client = SimpleNamespace(get_channel=lambda cid: channel if cid == 500 else None)
    asyncio.run(im._react(77, " 👩‍💻 ", "500"))
    asyncio.run(im._react(78, "👍", "500"))
    assert added == [(77, "👩‍💻"), (78, "👍")]
    with pytest.raises(SendError, match="这个群不在"):
        im.react("79", "👍", channel="600")


