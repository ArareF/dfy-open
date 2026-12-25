"""撤回她自己发的一句（11-26）：按那句话找最近一条对得上的，只撤发出去了、有编号的，撤成了记 unsent；回放照记录。"""

from types import SimpleNamespace

import pytest

from dfy import events as ev
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.groups import group_line
from dfy.inbox import SendError
from dfy.outbox import Outbox, Outgoing
from dfy.recorder import Recorder
from dfy.replay import replay_sender, replay_unsender
from dfy.simworld import local
from dfy.state import dialogue_line
from dfy.tools import groups as grouptools
from dfy.tools import phone
from tests.conftest import DAY


def _hands(unsender=None):
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    calls = []
    hands = SimpleNamespace(rec=rec, unsender=unsender or (lambda ids, **k: calls.append((ids, k))))
    return hands, calls


def test_unsend_takes_back_the_latest_matching_line_to_him():
    hands, calls = _hands()
    rec = hands.rec
    rec(ev.MESSAGE_OUT, {"text": "明天见", "via": "qq", "platform_ids": ["qq:1"]})
    rec(ev.MESSAGE_OUT, {"text": "当面说的明天见", "via": "face"})  # 当面说的没有编号，收不回
    rec(ev.MESSAGE_OUT, {"text": "明天见啦", "via": "qq", "failed": "QQ 没连上"})  # 没发出去的不算
    later = rec(ev.MESSAGE_OUT, {"text": "那明天见吧", "via": "qq", "platform_ids": ["qq:2", "qq:3"]})
    assert phone.unsend(hands, "「明天见」") == "撤回了发给他的「那明天见吧」。"
    assert calls == [(["qq:2", "qq:3"], {})]  # 切成几条发的，一起撤
    io, gone = list(rec.log.all())[-2:]
    assert io.payload == {"op": "call", "plugin": "qq", "tool": "unsend", "args": {"msg": later.seq},
                          "result": {"ok": True}}
    assert gone.kind == ev.UNSENT and gone.payload == {"msg": later.seq, "text": "那明天见吧"}
    assert dialogue_line(gone, extras=True).text == "（撤回了「那明天见吧」）"
    phone.unsend(hands, "明天见")  # 撤过的不再撤：往前找到更早那条
    assert calls[-1] == (["qq:1"], {})
    assert "没找到我发给他的「明天见」" in phone.unsend(hands, "明天见")
    assert "没写要撤回哪句" in phone.unsend(hands, "  ")


def test_unsend_normalizes_case_width_whitespace_and_quotes():
    hands, calls = _hands()
    hands.rec(ev.MESSAGE_OUT, {"text": "　Ａ Ｂ　", "via": "qq", "platform_ids": ["qq:9"]})

    assert phone.unsend(hands, "『ab』").startswith("撤回了发给他的")
    assert calls == [(["qq:9"], {})]


def test_unsend_failure_is_said_and_not_marked():
    def refused(ids, **_):
        raise SendError("QQ 撤回失败：超过了时间")
    hands, _ = _hands(refused)
    hands.rec(ev.MESSAGE_OUT, {"text": "说错了", "via": "qq", "platform_ids": ["qq:1"]})
    assert phone.unsend(hands, "说错了") == "unsend 没做成：QQ 撤回失败：超过了时间"
    assert hands.rec.log.last().payload["error"] == "QQ 撤回失败：超过了时间"
    assert not list(hands.rec.log.of_kinds(ev.UNSENT))


def test_unsend_in_group_only_looks_in_that_group():
    hands, calls = _hands()
    rec = hands.rec
    rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "闲聊", "platform_id": "qq:7",
                      "author_id": "qq:3", "author": "小明", "him": False, "text": "在吗",
                      "arrived_at": local(DAY, "10:00").isoformat()})
    rec(ev.GROUP_OUT, {"channel": "qq:600", "channel_name": "别处", "text": "在的", "platform_ids": ["qq:8"]})
    hands.state = rec.state
    assert "没找到我在群「闲聊」说的「在的」" in grouptools.unsend_in_group(hands, {"group": "闲聊", "text": "在的"})
    said = rec(ev.GROUP_OUT, {"channel": "qq:500", "channel_name": "闲聊", "text": "在的", "platform_ids": ["qq:9"]})
    hands.state = rec.state
    assert grouptools.unsend_in_group(hands, {"group": "闲聊", "text": "在的"}) == "在群「闲聊」撤回了「在的」。"
    assert calls == [(["qq:9"], {"channel": "qq:500"})]
    gone = rec.log.last()
    assert gone.payload == {"msg": said.seq, "text": "在的", "channel": "qq:500", "channel_name": "闲聊"}
    assert (group_line(gone).who, group_line(gone).text) == ("群「闲聊」我", "（撤回了「在的」）")
    assert dialogue_line(gone, extras=True) is None  # 群里的不进和他的对话
    assert "没有叫「别的」的群" in grouptools.unsend_in_group(hands, {"group": "别的", "text": "在的"})


def test_sent_messages_keep_the_ids_the_app_gave():
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    box = Outbox(rec, sender=lambda text, image=None, **k: ["qq:1"] if k.get("to") else ["qq:2", "qq:3"])
    box.send(Outgoing(local(DAY, "10:00"), "你好", 0, 1, False, chat=True))
    box.send(Outgoing(local(DAY, "10:00"), "大家好", 0, 1, False, to="qq:500", to_name="闲聊"))
    out, group = rec.log.all()
    assert out.payload["platform_ids"] == ["qq:2", "qq:3"] and group.payload["platform_ids"] == ["qq:1"]
    quiet = Outbox(rec, sender=lambda *a, **k: None)  # 假的发送不交回编号：不记
    quiet.send(Outgoing(local(DAY, "10:00"), "你好", 0, 1, False, chat=True))
    assert "platform_ids" not in rec.log.last().payload


def test_replay_gives_back_recorded_ids_and_unsend_results():
    sent = SimpleNamespace(payload={"text": "你好", "platform_ids": ["qq:2"]})
    assert replay_sender(SimpleNamespace(next_expected=lambda kind: sent))("你好", app="qq") == ["qq:2"]
    old = SimpleNamespace(payload={"text": "你好"})  # 以前录的没有编号
    assert replay_sender(SimpleNamespace(next_expected=lambda kind: old))("你好") == []
    ok = SimpleNamespace(payload={"plugin": "qq", "tool": "unsend", "result": {"ok": True}})
    replay_unsender(SimpleNamespace(next_expected=lambda kind: ok))(["qq:2"])
    no = SimpleNamespace(payload={"plugin": "discord", "tool": "unsend", "error": "Discord 撤回失败"})
    with pytest.raises(SendError, match="Discord 撤回失败"):
        replay_unsender(SimpleNamespace(next_expected=lambda kind: no))(["5"], channel="7")


def test_discord_unsend_deletes_in_the_dm_or_that_group():
    import asyncio

    from dfy.discord_im import DiscordIM
    from dfy.inbox import Inbox
    deleted = []

    def channel(name):
        async def delete(mid):
            deleted.append((name, mid))
        return SimpleNamespace(get_partial_message=lambda mid: SimpleNamespace(delete=lambda: delete(mid)))
    im = DiscordIM("token", 42, Inbox(), SimClock(local(DAY, "10:00")))
    dm = channel("私信")

    async def get_dm():
        return dm
    im._dm = get_dm
    im._client = SimpleNamespace(get_channel=lambda cid: channel(f"群{cid}"))
    asyncio.run(im._unsend(["5", "6"], None))
    asyncio.run(im._unsend(["7"], "500"))
    assert deleted == [("私信", 5), ("私信", 6), ("群500", 7)]
