"""QQ 戳一戳（私聊和群聊）：记 plugin_io 给回放、记 poked 给群记录和回看，不改状态；群里找人和 @ 共用名单；回话全中文。"""

from types import SimpleNamespace

import pytest

from dfy import events as ev
from dfy.clock import SimClock
from dfy.discord_im import DiscordIM
from dfy.events import EventLog
from dfy.groups import group_line, joined
from dfy.inbox import Inbox, SendError
from dfy.phone import Phone
from dfy.recorder import Recorder
from dfy.replay import Divergence, replay_poker
from dfy.simworld import local
from dfy.state import dialogue_line
from dfy.tools import groups as grouptools
from dfy.tools import phone
from tests.conftest import DAY


def _hands(poker=None, at="12:00"):
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, at)))
    calls = []
    senses = SimpleNamespace(hidden=lambda *a, **k: (False, True))
    crowd = SimpleNamespace(known=lambda *a, **k: "")
    hands = SimpleNamespace(
        rec=rec, state=rec.state, senses=senses, crowd=crowd, eyes=None, images_dir=None,
        poker=poker if poker is not None else (lambda *a, **k: calls.append((a, k))),
    )
    return hands, calls


def _group_msg(rec, channel, channel_name, author_id, author, text, *, him=False, kind="message", at="12:00"):
    rec.clock.wait_until(local(DAY, at), None)
    return rec(ev.GROUP_IN, {
        "kind": kind, "channel": channel, "channel_name": channel_name,
        "platform_id": f"{channel}:{rec.log.last().seq + 1 if rec.log.last() else 1}",
        "author_id": author_id, "author": author, "him": him, "text": text,
        "arrived_at": local(DAY, at).isoformat(),
    })


def test_private_poke_records_plugin_io_and_poked_without_touching_state():
    hands, calls = _hands(at="12:03")
    hands.rec(ev.BOOT, {"downtime_seconds": None, "body": "core"})
    before = hands.rec.state
    out = phone.poke(hands)
    assert out == "在 QQ 上戳了他一下。"
    assert "poke" not in out.lower()
    assert calls == [((), {})]
    io, poked = list(hands.rec.log.all())[-2:]
    assert io.kind == ev.PLUGIN_IO and io.payload == {
        "op": "call", "plugin": "qq", "tool": "poke", "args": {}, "result": {"ok": True},
    }
    assert poked.kind == ev.POKED and poked.payload == {"target": "他"}
    assert hands.rec.state == before  # 只记一笔，不改状态
    assert dialogue_line(poked, extras=True).text == "（在 QQ 上戳了戳他）"


def test_private_poke_failure_says_chinese_and_does_not_record_poked():
    def failed(*_, **__):
        raise SendError("QQ 没连上")

    hands, _ = _hands(failed)
    out = phone.poke(hands)
    assert out == "戳一戳没做成：QQ 没连上"
    assert "poke" not in out.lower()
    assert hands.rec.log.last().payload["error"] == "QQ 没连上"
    assert not list(hands.rec.log.of_kinds(ev.POKED))

    hands_off, _ = _hands()
    hands_off.poker = None
    out_off = phone.poke(hands_off)
    assert out_off == "戳一戳没做成：戳一戳功能没有连接"
    assert "poke" not in out_off.lower()


def test_group_poke_shares_people_list_with_mentions_and_shows_in_group_log():
    hands, calls = _hands()
    rec = hands.rec
    _group_msg(rec, "qq:500", "闲聊", "qq:11", "小明", "大家好", at="12:01")
    _group_msg(rec, "qq:500", "闲聊", "qq:22", "阿泽", "在呢", him=True, at="12:02")
    _group_msg(rec, "qq:500", "闲聊", "qq:33", "小红", "", kind="poke", at="12:02")  # 只戳过她、没说过话
    hands.state = rec.state

    # 共用名单：@ 和戳一戳都认说过话的和戳过她的人，也认「他」
    assert grouptools.people_in(rec.log, "qq:500") == {
        "小红": "qq:33", "阿泽": "qq:22", "他": "qq:22", "小明": "qq:11",
    }
    at, missed = grouptools.mentions(rec.log, "qq:500", "@小红 @他 晚上好")
    assert at == {"小红": "qq:33", "他": "qq:22"} and missed == []

    rec.clock.wait_until(local(DAY, "12:03"), None)
    out = grouptools.poke_in_group(hands, {"group": "闲聊", "who": "小明"})
    assert out == "在群「闲聊」里戳了小明一下。"
    assert "poke" not in out.lower()
    assert calls == [(("qq:11",), {"channel": "qq:500"})]

    io, poked = list(rec.log.all())[-2:]
    assert io.payload == {
        "op": "call", "plugin": "qq", "tool": "poke",
        "args": {"channel": "qq:500", "target": "qq:11"}, "result": {"ok": True},
    }
    assert poked.kind == ev.POKED and poked.payload == {
        "target": "小明", "target_id": "qq:11", "channel": "qq:500", "channel_name": "闲聊",
    }
    assert dialogue_line(poked, extras=True) is None  # 群里的不进私聊对话
    assert (group_line(poked).who, group_line(poked).text) == ("群「闲聊」我", "（戳了戳 小明）")

    # 群里戳「他」和戳「刚戳过她的人」都行
    assert grouptools.poke_in_group(hands, {"group": "闲聊", "who": "他"}) == "在群「闲聊」里戳了他一下。"
    assert grouptools.poke_in_group(hands, {"group": "闲聊", "who": "@小红"}) == "在群「闲聊」里戳了小红一下。"
    assert calls[1:] == [(("qq:22",), {"channel": "qq:500"}), (("qq:33",), {"channel": "qq:500"})]

    # 看群和往前翻都能看到「12:03 我戳了戳 小明」
    hands.state = rec.state
    looked = grouptools.look_at_group(hands, {"group": "闲聊"})
    assert "12:03 我戳了戳 小明" in looked
    assert "12:03 我戳了戳 他" in looked
    assert "12:03 我戳了戳 小红" in looked

    # 往前翻也能看到早先戳过的人
    _group_msg(rec, "qq:500", "闲聊", "qq:11", "小明", "新消息", at="12:10")
    hands.state = rec.state
    grouptools.look_at_group(hands, {"group": "闲聊"})
    hands.state = rec.state
    older = grouptools.scroll_group(hands, {"group": "闲聊"})
    assert "12:03 我戳了戳 小明" in older

    # 夜里回看能看到她在群里戳过人
    lines, _ = joined(rec.log.all())
    assert any(line.who == "群「闲聊」我" and line.text == "（戳了戳 小明）" for _, line in lines)


def test_group_poke_rejections_are_pure_chinese_and_do_not_call_poker():
    hands, calls = _hands()
    rec = hands.rec
    _group_msg(rec, "qq:500", "闲聊", "qq:11", "小明", "hi")
    _group_msg(rec, "900", "D群", "123", "小王", "hi")
    hands.state = rec.state

    for args, expected in [
        ({"group": "不存在", "who": "小明"}, "戳一戳没做：没有叫「不存在」的群"),
        ({"group": "D群", "who": "小王"}, "戳一戳没做：Discord 群里没法戳一戳。"),
        ({"group": "闲聊", "who": "  "}, "戳一戳没做：没写要戳谁。"),
        ({"group": "闲聊", "who": "路人"}, "戳一戳没做：群「闲聊」里没有叫「路人」的人"),
    ]:
        out = grouptools.poke_in_group(hands, args)
        assert expected in out and "poke" not in out.lower()

    assert calls == []
    assert not list(rec.log.of_kinds(ev.PLUGIN_IO))
    assert not list(rec.log.of_kinds(ev.POKED))


def test_phone_and_discord_poke_routing():
    qq_calls = []
    fake_qq = SimpleNamespace(poke=lambda uid=None, channel=None: qq_calls.append((uid, channel)))
    discord = DiscordIM("token", 42, Inbox(), SimClock(local(DAY, "10:00")))
    p = Phone({"discord": discord, "qq": fake_qq})
    p.poke()
    p.poke("qq:7", channel="qq:500")
    assert qq_calls == [(None, None), ("qq:7", "qq:500")]
    with pytest.raises(SendError, match="Discord 没有戳一戳"):
        p.poke("7", channel="900")
    only_discord = Phone({"discord": discord})
    with pytest.raises(SendError, match="手机上没有 QQ"):
        only_discord.poke()


def test_replay_poker_replays_ok_error_and_divergence():
    ok = SimpleNamespace(payload={"plugin": "qq", "tool": "poke", "result": {"ok": True}})
    replay_poker(SimpleNamespace(next_expected=lambda kind: ok))()
    err = SimpleNamespace(payload={"plugin": "qq", "tool": "poke", "error": "QQ 戳一戳失败"})
    with pytest.raises(SendError, match="QQ 戳一戳失败"):
        replay_poker(SimpleNamespace(next_expected=lambda kind: err))("qq:7", channel="qq:500")
    wrong = SimpleNamespace(payload={"plugin": "qq", "tool": "unsend", "result": {"ok": True}})
    halted = []

    def halt(d):
        halted.append(d)
        raise d

    with pytest.raises(Divergence):
        replay_poker(SimpleNamespace(next_expected=lambda kind: wrong, _halt=halt))()
    assert halted
