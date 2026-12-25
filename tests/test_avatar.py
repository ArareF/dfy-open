"""「群·看头像」：认人、取头像、看过以后当「看过的图」拿去用。"""

import io
from types import SimpleNamespace

import pytest
from PIL import Image

from dfy import config, images, qq_im
from dfy import events as ev
from dfy.core import executor
from dfy.groups import GroupBox, group_line
from dfy.inbox import Inbox
from dfy.outbox import SendError
from dfy.qq_im import QQIM
from dfy.replay import replay_avatar
from dfy.tools import collection, refs
from dfy.tools import groups as grouptools
from dfy.tools.draw import _ref_labeled
from tests.test_poke import _group_msg
from tests.test_poke import _hands as _poke_hands


def _png(color="purple") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(out, "PNG")
    return out.getvalue()


def _hands(tmp_path):
    hands, _ = _poke_hands()
    rec = hands.rec
    _group_msg(rec, "qq:500", "闲聊", "qq:11", "小明(bug,建议,@我)", "早")
    _group_msg(rec, "qq:500", "闲聊", "qq:22", "Hana", "早", him=True)
    hands.state, hands.images_dir = rec.state, tmp_path
    hands.asked, hands.looked = [], []

    def avatar(user, channel):
        hands.asked.append((user, channel))
        return images.receive(_png(), tmp_path, config.SEEN_IMAGES)

    def look(image, deadline=None):
        hands.looked.append(image["file"])
        return "一只紫色的猫"
    hands.avatar, hands.eyes = avatar, SimpleNamespace(look=look)
    return hands


def test_looks_at_an_avatar_and_can_use_it_as_a_seen_picture(tmp_path):
    hands = _hands(tmp_path)
    out = grouptools.look_avatar(hands, {"group": "闲聊", "who": "小明"})  # 名片括号里的后缀不用念
    assert out == "我看了小明(bug,建议,@我)的头像：一只紫色的猫"
    assert hands.asked == [("qq:11", "qq:500")]
    [look] = hands.rec.log.of_kinds(ev.GROUP_LOOK)
    text, seqs, _ = executor._recent_pictures(hands, drawing=True)
    assert f"看过的图:#{look.seq}：" in text and "小明(bug,建议,@我)的头像：一只紫色的猫" in text and look.seq in seqs
    for which in (f"#{look.seq}", "小明(bug,建议,@我)的头像", "紫色的猫"):
        got, why = refs.find_seen(hands.rec.log, tmp_path, which)
        assert got is not None, why
        assert refs.seen_bytes(got, tmp_path, "draw") == (_png(), "image/png") and not got.his_dm
    assert collection._matched_note(got) == "群「闲聊」里小明(bug,建议,@我)的头像「一只紫色的猫」"
    assert _ref_labeled(hands, f"看过的图:#{look.seq}")[2] == "群「闲聊」里小明(bug,建议,@我)的头像「一只紫色的猫」"
    assert group_line(look).text == "小明(bug,建议,@我)的头像：一只紫色的猫"
    # 没换过头像，再看不花钱；他的头像在群里谁都看得到，不算只给我的
    grouptools.look_avatar(hands, {"group": "闲聊", "who": "@小明(bug,建议,@我)"})
    assert len(hands.looked) == 1
    assert grouptools.look_avatar(hands, {"group": "闲聊", "who": "他"}).startswith("我看了他（Hana）的头像")
    assert refs.only_his(hands.state, hands.rec.log, refs.parse("看过的图:Hana的头像"), tmp_path) is None
    # 往前翻群记录会翻到看图的记录：头像不属于哪条消息，不碍事
    grouptools.look_at_group(hands, {"group": "闲聊"})
    hands.state = hands.rec.state
    grouptools.scroll_group(hands, {"group": "闲聊"})


def test_unsure_who_or_not_fetched_says_so(tmp_path):
    hands = _hands(tmp_path)
    assert "没有叫「路人」的人" in grouptools.look_avatar(hands, {"group": "闲聊", "who": "路人"})
    _group_msg(hands.rec, "qq:500", "闲聊", "qq:33", "小明（二号）", "早")
    out = grouptools.look_avatar(hands, {"group": "闲聊", "who": "小明"})
    assert "叫「小明」的有几个" in out and "小明（二号）" in out and "小明(bug,建议,@我)" in out
    assert hands.asked == []

    def fail(user, channel):
        raise SendError("QQ 没连上")
    hands.avatar = fail
    assert grouptools.look_avatar(hands, {"group": "闲聊", "who": "他"}) == "头像没看成：QQ 没连上"
    assert not list(hands.rec.log.of_kinds(ev.GROUP_LOOK))


def test_replay_gives_back_the_recorded_avatar():
    pic = {"file": "a.png", "dir": "seen", "type": "image/png", "bytes": 1}
    io_ = SimpleNamespace(payload={"plugin": "qq", "tool": "avatar", "result": pic})
    assert replay_avatar(SimpleNamespace(next_expected=lambda kind: io_))("qq:11", "qq:500") == pic
    io_.payload = {"plugin": "qq", "tool": "avatar", "error": "QQ 没连上"}
    with pytest.raises(SendError, match="没连上"):
        replay_avatar(SimpleNamespace(next_expected=lambda kind: io_))("qq:11", "qq:500")


def test_qq_avatar_is_fetched_by_number_and_kept_with_seen_pictures(tmp_path, monkeypatch):
    import asyncio
    asked = []

    async def download(url, *a, **k):
        asked.append(url)
        return _png()
    monkeypatch.setattr(qq_im, "download_image", download)
    im = QQIM("ws://unused", "secret", 42, Inbox(), None, tmp_path, groups=GroupBox(), channels=frozenset({500}))
    monkeypatch.setattr(im, "_sync", lambda coro, *a: asyncio.run(coro))
    got = im.avatar("qq:11", "qq:500")
    assert asked == ["https://q1.qlogo.cn/g?b=qq&nk=11&s=640"] and got["dir"] == config.SEEN_IMAGES
    with pytest.raises(SendError, match="这个群不在"):
        im.avatar("qq:11", "qq:999")
