"""它手机上的几个聊天软件（第 6 节"送到哪"，dfy/phone.py）：「聊天·说」走他最近私信来的那个，QQ 来的标出来。"""

import re
from datetime import timedelta
from types import SimpleNamespace

import pytest

from dfy import config, events as ev
from dfy.inbox import Arrival, SendError
from dfy.phone import Phone, app_of
from dfy.simworld import FakeAgent, _text, _use, local
from dfy.state import fold
from dfy.tools.phone import LOOK_AT_PHONE, message_him, react, sticker_extras, sticker_line

from .conftest import DAY


class ChatAgent(FakeAgent):
    """读到他的私信就用「聊天·说」（message_him）回：正文只在客户端里说，想在聊天软件里回他要用这一样。"""

    def _say(self, reasoning, calls, parts=()):
        if parts and parts == self.reply:
            return super()._say(reasoning, [*calls, _use("聊天", "说", "\n\n".join(parts))])
        return super()._say(reasoning, calls, parts)


def chatting(rig):
    """开机前把 rig 的假大脑换成 ChatAgent。返回 rig。"""
    rig.agent = rig.world.agent = ChatAgent(rig.clock)
    return rig


class Sent:
    """记下每一条发给谁、经哪个软件（没给 app 的是默认的 Discord）。"""

    def __init__(self):
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, text, image=None, to=None, app=None):
        self.calls.append((text, app))


class FakeApp:
    def __init__(self):
        self.sent, self.typed = [], []

    def send(self, text, image=None, to=None):
        self.sent.append((text, to))

    def typing(self, on):
        self.typed.append(on)


def told(rig) -> str:
    """推给它的全部文字：刺激和工具结果。"""
    return "\n".join(e.payload.get("text") or e.payload.get("content") or ""
                     for e in rig.events() if e.kind in (ev.STIMULUS, ev.TOOL_RESULT))


def test_reply_goes_back_through_the_app_he_used(awake_at):
    """他在 QQ 上说的：她用「聊天·说」回，走 QQ。"""
    sender = Sent()
    rig = chatting(awake_at("10:00", arrivals=[Arrival(local(DAY, "10:03"), "在吗", platform_id="qq:5", app="qq")],
                            sender=sender))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "11:10"))  # 回执跟着下一条刺激给：回完就闲着，下一条是一小时后的走神
    assert rig.events(ev.MESSAGE_IN)[0].payload["app"] == "qq"
    assert rig.awake.state.chat_app == "qq"
    outs = rig.events(ev.MESSAGE_OUT)
    assert outs and all(e.payload["via"] == "qq" for e in outs)
    assert sender.calls == [(e.payload["text"], "qq") for e in outs]
    text = told(rig)
    assert "（QQ）" in text and "在吗" in text  # 它看到是 QQ 上来的
    assert "用 QQ 发了：" in text  # 回执说经 QQ 发的


def test_back_on_discord_replies_go_by_discord(awake_at):
    """他换回 Discord 发：「聊天·说」走 Discord（交给 sender 不带 app），message_out 记 via，消息不标。"""
    sender = Sent()
    rig = chatting(awake_at("10:00", arrivals=[Arrival(local(DAY, "10:03"), "在吗", platform_id="qq:5", app="qq"),
                                               Arrival(local(DAY, "10:20"), "在吗", platform_id="77")], sender=sender))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:40"))
    assert rig.awake.state.chat_app == "discord"
    last = rig.events(ev.MESSAGE_IN)[-1].payload
    assert "app" not in last
    later = [e for e in rig.events(ev.MESSAGE_OUT) if e.ts > local(DAY, "10:20")]
    assert later and all(e.payload["via"] == "discord" for e in later)
    assert sender.calls[-len(later):] == [(e.payload["text"], None) for e in later]


def test_old_archives_fold_to_discord():
    """旧档案的私信没有 app：折叠出来回话照旧走 Discord，对话里也不标。"""
    log = [ev.Event(1, local(DAY, "10:00"), None, ev.MESSAGE_IN, False,
                    {"text": "在吗", "sender": "他", "arrived_at": local(DAY, "10:00").isoformat()})]
    s = fold(log)
    assert s.chat_app == "discord" and s.unread[0].app == ""
    assert s.dialogue[-1].text == "在吗"


def test_finished_context_ends_before_the_first_held_message(awake_at, monkeypatch):
    core = awake_at("10:00").awake
    core.boot()
    now = core.clock.now()
    phone = core.cell
    calls = []

    def finished(text, before):
        calls.append((text, before))
        return False

    monkeypatch.setattr(core.judge, "finished", finished)
    phone._record([Arrival(now, "这句已经说完了")])
    core.rec(ev.LOOK, {"seen": "纸上的画"})
    core.rec(ev.MESSAGE_OUT, {"text": "我发的照片", "image": {"file": "a.png"}})
    for said in ("我跟你说", "还有一件事"):
        arrival = Arrival(now, said)
        [seq] = phone._record([arrival])
        phone._held.append((seq, arrival, said))
        if said == "我跟你说":
            core.rec(ev.MESSAGE_OUT, {"text": "我等你说完"})

    assert phone._said_all() is False
    [(text, before)] = calls
    assert text == "我跟你说\n还有一件事"
    assert "他：这句已经说完了" in before
    assert "我看他发的图：纸上的画" in before
    assert "我发的附件" in before and "他：我发的照片" not in before
    assert "我跟你说" not in before and "我等你说完" not in before


def test_face_does_not_change_which_app_to_reply_on():
    """当面说的不算哪个软件：回话的软件还是他最近一条私信来的那个。"""
    t = local(DAY, "10:00").isoformat()
    log = [ev.Event(1, local(DAY, "10:00"), None, ev.MESSAGE_IN, False,
                    {"text": "在吗", "sender": "他", "arrived_at": t, "app": "qq"}),
           ev.Event(2, local(DAY, "10:01"), None, ev.MESSAGE_IN, False,
                    {"text": "我在你旁边", "sender": "他", "arrived_at": t, "via": "face", "device": "书房电脑",
                     "say_id": "s-1"})]
    assert fold(log).chat_app == "qq"


def test_no_reactions_on_qq_private_messages(awake_at):
    """QQ 私聊没有表情回应：照实说，不调软件、不记 plugin_io（回放也就没什么要对）。"""
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:03"), "在吗", platform_id="qq:5", app="qq")],
                   sender=Sent())
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:10"))
    seq = rig.events(ev.MESSAGE_IN)[0].seq
    assert any(seq in e.payload["seqs"] for e in rig.events(ev.READ))  # 读过了
    assert react(rig.awake, "在吗", "👍") == "react_to_message 没做：QQ 私聊没法加回应。"
    assert not rig.events(ev.PLUGIN_IO)


def test_what_he_quotes_is_found_in_the_archive(awake_at):
    """他引用了哪一条（平台编号存在 reply_to）：身体在档案里找到那条，记下编号（reply_seq，只在程序里用）；
    看手机时只写引的原文，不写编号（11-27）。档案里找不到的（引用的是她说的话）不记。"""
    rig = awake_at("10:00", sender=Sent(), arrivals=[
        Arrival(local(DAY, "10:03"), "明天去", platform_id="qq:1", app="qq"),
        Arrival(local(DAY, "10:20"), "还是后天吧", platform_id="qq:2", app="qq", context="他引用了他的消息：「明天去」",
                reply_to="qq:1"),
        Arrival(local(DAY, "10:40"), "这个呢", platform_id="qq:3", app="qq", context="他引用了我的消息：「好」",
                reply_to="qq:99")])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "11:00"))
    first, second, third = rig.events(ev.MESSAGE_IN)
    assert (second.payload["reply_to"], second.payload["reply_seq"]) == ("qq:1", first.seq)
    assert third.payload["reply_to"] == "qq:99" and "reply_seq" not in third.payload
    text = told(rig)
    assert "（他引用了他的消息：「明天去」）" in text and "那条是" not in text
    assert "（他引用了我的消息：「好」）" in text


def test_sticker_list_rides_with_the_chat_and_group_manuals(awake_at):
    """「聊天」「群」的说明后面附表情包名单（自带 Q 版与收藏夹起名分段列明）；名单从状态里来，不问手机。"""
    assert sticker_extras([]) == ""
    text = sticker_extras(["开心", "墨镜猫"])
    assert text.startswith("【我的表情包】") and "[名字]" in text
    assert text.endswith("\n我自己的 Q 版表情包：开心\n收藏的表情包：墨镜猫")
    assert sticker_extras(["墨镜猫"]).endswith("\n收藏的表情包：墨镜猫")
    rig = awake_at("10:00")
    rig.awake.boot()
    manual = rig.awake.cards.manual("聊天")  # 「群」那块要进了群才有，附的是同一段
    assert "【我的表情包】" in manual and f"我自己的 Q 版表情包：{'、'.join(config.STICKER_PACK)}" in manual


def test_the_sticker_list_comes_with_new_messages_not_with_the_system_prompt(awake_at):
    """名单跟在新消息末尾：震给她的、她自己拿起手机看的都有；系统提示里、没有新消息时没有。"""
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:03"), "在吗", platform_id="77")])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:05"))
    line = sticker_line(rig.awake.state)
    assert f"我自己的 Q 版表情包：{'、'.join(config.STICKER_PACK)}" in line and "[名字]" in line
    assert "收藏的表情包" not in line
    with_list = [e.payload["text"] for e in rig.events(ev.STIMULUS) if line in e.payload["text"]]
    assert len(with_list) == 1 and "在吗" in with_list[0] and with_list[0].count(line) == 1
    assert "我的表情包" not in rig.events(ev.SESSION_START)[-1].payload["system"]
    assert "我自己的 Q 版表情包" not in rig.events(ev.SESSION_START)[-1].payload["system"]
    LOOK_AT_PHONE.run(rig.awake, {})
    assert LOOK_AT_PHONE.run(rig.awake, {}) == "没有新消息"
    rig.awake.rec(ev.COLLECT, {"op": "add", "file": "a.png", "description": "墨镜猫", "source": "他", "sticker": "墨镜猫"})
    line_with_saved = sticker_line(rig.awake.state)
    assert "；收藏的表情包：墨镜猫。私信或群里写 [名字] 就发图。" in line_with_saved
    rig.awake.rec(ev.MESSAGE_IN, {"text": "晚上吃啥", "platform_id": "78"})
    assert LOOK_AT_PHONE.run(rig.awake, {}).endswith("晚上吃啥" + line_with_saved)


def test_a_sticker_in_what_she_says_follows_her_words(awake_at):
    """私信里话里写 [名字]：对上名单的拿掉，字先发，那张表情包跟在后面；对不上的方括号照字发。只有表情包也行。"""
    sender = Sent()
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:03"), "在吗", platform_id="77")], sender=sender)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:05"))
    before = len(rig.events(ev.MESSAGE_OUT))
    assert message_him(rig.awake, {"text": "好呀[开心][不存在]"}).endswith("后面跟着发表情包「开心」。")
    assert message_him(rig.awake, {"text": "[哼]"}) == "后面跟着发表情包「哼」。"
    rig.awake.run_until(local(DAY, "10:08"))
    said = [e.payload["text"] for e in rig.events(ev.MESSAGE_OUT)[before:]]
    assert said == ["好呀[不存在]", "（发了一个表情包：开心）", "（发了一个表情包：哼）"]


class ReplyAgent(FakeAgent):
    """读到他的私信就用「聊天·说」回，with 里填 reply 回最后那一条（写那条里的话）。"""

    def _say(self, reasoning, calls, parts=()):
        if parts and parts == self.reply:
            said = re.findall(r"\d\d:\d\d 他（?\w*）?：(.+)", "\n".join(self.seen))
            return super()._say(reasoning, [*calls, _use("聊天", "说", "\n\n".join(parts), reply=said[-1])])
        return super()._say(reasoning, calls, parts)

    def respond(self, body):
        self.seen = [_text(m.get("content")) for m in body["messages"] if m["role"] == "tool"]
        return super().respond(body)


class Replies:
    """发给他的每一条：（文字，经哪个软件，回的哪一条）。"""

    def __init__(self):
        self.calls = []

    def __call__(self, text, image=None, to=None, app=None, reply=None):
        self.calls.append((text, app, reply))


def test_message_him_can_answer_one_message_and_replays(tmp_path):
    """「聊天·说」with 里填 reply：回的是那一条，走那条所在的软件（他最近私信来的是 Discord 也一样）；
    只有第一段挂引用。回放零分叉。"""
    from dfy.replay import replay

    from .conftest import AwakeRig

    sender = Replies()
    rig = AwakeRig(local(DAY, "10:00"), db=tmp_path / "e.db", sender=sender, arrivals=[
        Arrival(local(DAY, "10:03"), "在吗", platform_id="qq:5", app="qq")])
    rig.agent = rig.world.agent = ReplyAgent(rig.clock)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:30"))
    assert sender.calls == [("看到了", "qq", "qq:5"), ("嗯，我在", "qq", None)]
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_message_him_reply_must_be_his_message(awake_at):
    rig = awake_at("10:00", sender=Sent(), arrivals=[Arrival(local(DAY, "10:03"), "在吗", platform_id="77")])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:10"))
    assert message_him(rig.awake, {"text": "嗯", "reply": "不在的话"}) == (
        "message_him 没做：要回的那条，在他的私信里看过的消息中没找到「不在的话」（写那条里的一段话）。")


def test_phone_hands_each_message_to_its_app():
    discord, qq = FakeApp(), FakeApp()
    phone = Phone({"discord": discord, "qq": qq})
    phone.send("在吗")
    phone.send("在的", app="qq")
    phone.send("大家好", to="qq:123")  # 群按前缀认
    phone.send("hi", to="456")
    assert discord.sent == [("在吗", None), ("hi", "456")]
    assert qq.sent == [("在的", None), ("大家好", "qq:123")]
    phone.typing(True, app="qq")
    assert (discord.typed, qq.typed) == ([False], [True])  # 只在要发的那个上亮，别的灭掉
    assert app_of("qq:1") == "qq" and app_of("1") == "discord"


def test_phone_hands_each_reaction_to_its_app():
    """回应按消息编号的前缀分给对应的软件；群里的带上是哪个群。"""
    got = []
    discord = SimpleNamespace(react=lambda pid, emoji, **k: got.append(("discord", pid, emoji, k)))
    qq = SimpleNamespace(react=lambda pid, emoji, **k: got.append(("qq", pid, emoji, k)))
    phone = Phone({"discord": discord, "qq": qq})
    phone.react("12", "👍")
    phone.react("qq:5", "赞", channel="qq:500")
    assert got == [("discord", "12", "👍", {}), ("qq", "qq:5", "赞", {"channel": "qq:500"})]
    with pytest.raises(SendError, match="手机上没有 QQ"):
        Phone({"discord": discord}).react("qq:5", "赞", channel="qq:500")


def test_phone_without_that_app_says_so():
    phone = Phone({"discord": FakeApp()})
    with pytest.raises(SendError, match="手机上没有 QQ"):
        phone.send("在吗", app="qq")


def test_a_day_on_two_apps_replays_with_zero_divergence(tmp_path):
    """QQ 和 Discord 交替来的一段，用当前代码重跑没有分叉（回放的 sender 认 app）。"""
    from dfy.replay import replay

    from .conftest import AwakeRig

    rig = chatting(AwakeRig(local(DAY, "10:00"), db=tmp_path / "e.db", sender=Sent(), arrivals=[
        Arrival(local(DAY, "10:03"), "在吗", platform_id="qq:5", app="qq"),
        Arrival(local(DAY, "10:30"), "在吗", platform_id="77"),
        Arrival(local(DAY, "11:00"), "在吗", platform_id="qq:6", app="qq")]))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "11:40"))
    assert {e.payload["via"] for e in rig.events(ev.MESSAGE_OUT)} == {"qq", "discord"}
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_late_sends_replay_with_zero_divergence(tmp_path):
    """「聊天·说」发得慢、后面的话顺延了：回放按记下的时间算，时间一条不差。"""
    from dfy.replay import replay

    from .conftest import AwakeRig

    def slow(text, image=None, to=None, app=None):
        rig.clock.wait_until(rig.clock.now() + timedelta(seconds=20), None)

    rig = chatting(AwakeRig(local(DAY, "10:00"), db=tmp_path / "e.db", sender=slow,
                            arrivals=[Arrival(local(DAY, "10:03"), "在吗", platform_id="qq:5", app="qq")]))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "11:00"))
    outs = [e.payload for e in rig.events(ev.MESSAGE_OUT)]
    assert any(p["of"] > 1 and p["via"] == "qq" for p in outs)  # 经聊天软件发、有几段的，才看得出顺延
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_qq_catches_up_from_his_last_qq_message():
    """QQ 的编号不递增：补收从他最后一条 QQ 私信、每个 QQ 群最后一条的时间起，最近几条的编号算收过的；
    Discord 的不算，群里改、删、漏了的不算。"""
    from dfy.__main__ import qq_since
    from dfy.events import EventLog

    log = EventLog(":memory:")
    assert qq_since(log) == (None, frozenset(), {})  # 没收过 QQ 的不补
    t = local(DAY, "10:00")
    for pid, extra in (("qq:1", {}), ("qq:2", {"sent_at": local(DAY, "09:58").isoformat()}), ("88", {})):
        log.append(t, ev.MESSAGE_IN, {"text": "在吗", "sender": "他", "arrived_at": t.isoformat(),
                                      "platform_id": pid} | extra)
    for channel, pid, kind, at in (("qq:7", "qq:31", "message", "10:05"), ("55", "56", "message", "10:06"),
                                   ("qq:7", "qq:31", "delete", "10:09")):
        log.append(local(DAY, at), ev.GROUP_IN, {"kind": kind, "channel": channel, "platform_id": pid, "text": "嗯"})
    assert qq_since(log) == (local(DAY, "09:58"), frozenset({"qq:1", "qq:2", "qq:31"}), {7: local(DAY, "10:05")})
    log.close()


def test_message_him_can_explicitly_choose_discord_or_qq(awake_at):
    """即使他最近在 QQ 发消息，她也能在「聊天·说」里显式指定 app='discord'（或 'DC'）切去 Discord 发给他。"""
    sender = Sent()
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:03"), "去DC聊吧", platform_id="qq:5", app="qq")],
                   sender=sender)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:05"))
    assert rig.awake.state.chat_app == "qq"

    out = message_him(rig.awake, {"text": "我来 Discord 了", "app": "DC"})
    assert "正在用 Discord 打字发给他" in out
    rig.awake.run_until(local(DAY, "10:06"))
    assert sender.calls[-1] == ("我来 Discord 了", None)  # None 表示走默认 Discord
    assert rig.events(ev.MESSAGE_OUT)[-1].payload["via"] == "discord"

    bad = message_him(rig.awake, {"text": "试试", "app": "telegram"})
    assert "没做" in bad and "telegram" in bad

    conflict = message_him(rig.awake, {"text": "回这句", "reply": "去DC聊吧", "app": "discord"})
    assert "没做" in conflict and "QQ" in conflict


def test_send_can_explicitly_choose_discord_even_when_chat_app_is_qq(awake_at):
    """即使 chat_app 是 qq，「聊天·发」指定 app='discord' 也能直接走 Discord 发出附件/表情包。"""
    from dfy.tools.collection import SEND

    sender = Sent()
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:03"), "发DC", platform_id="qq:5", app="qq")],
                   sender=sender)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:05"))
    assert rig.awake.state.chat_app == "qq"

    out = SEND.run(rig.awake, {"what": "表情包:开心", "app": "discord"})
    assert "Discord" in out
    rig.awake.run_until(local(DAY, "10:06"))
    assert rig.events(ev.MESSAGE_OUT)[-1].payload["via"] == "discord"
    assert sender.calls[-1][1] is None


def test_chat_card_mentions_both_discord_and_qq(awake_at):
    """「聊天」名片明确写出 Discord 和 QQ 都在身体里自带，避免她误去工作室找 Discord 凭证。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    text = rig.awake.cards.card_text()
    chat_line = next(line for line in text.splitlines() if line.startswith("- 聊天"))
    assert "Discord" in chat_line and "QQ" in chat_line


def test_replying_after_complete_preview_clears_unread_but_keeps_partial_unread(awake_at):
    """单行纯文字私信预览已给全文，她直接「聊天·说」回复后自动标已读，半小时后不再重复报未读；
    多行/带图等预览不全的私信、以及睡着未推预览的私信则保留未读。"""
    sender = Sent()
    rig = awake_at("10:00", arrivals=[
        Arrival(local(DAY, "10:05"), "修一下看群的问题", platform_id="m1"),
        Arrival(local(DAY, "10:05"), "不是你的问题", platform_id="m2"),
    ], sender=sender)
    # 假大脑不主动看手机，模拟她看完锁屏预览后直接回复
    rig.agent.respond = lambda body: rig.agent._say("静着", [])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:06"))
    assert len(rig.awake.state.unread) == 2
    assert any("预览：「修一下看群的问题」" in e.payload["text"] for e in rig.events(ev.STIMULUS))

    # 直接「聊天·说」回复，不调看手机 -> 两条单行已预览私信自动标已读
    assert "正在用 Discord 打字发给他" in message_him(rig.awake, {"text": "好，我列给你"})
    assert rig.awake.state.unread == ()
    assert rig.events(ev.READ)[-1].payload["by"] == "preview"

    # 再来一条多行（预览不全）+ 一条单行（预览即全文）
    rig.inbox.deliver(local(DAY, "10:20"), "第一行\n第二行藏着重点", platform_id="m3")
    rig.inbox.deliver(local(DAY, "10:20"), "这句很短", platform_id="m4")
    rig.awake.run_until(local(DAY, "10:21"))
    assert len(rig.awake.state.unread) == 2
    assert "正在用 Discord 打字发给他" in message_him(rig.awake, {"text": "收到"})
    # 只消了单行完整预览那条，多行那条留在未读里等她点「看手机」
    assert [m.text for m in rig.awake.state.unread] == ["第一行\n第二行藏着重点"]
    # 没推过锁屏预览的单行消息（例如刚落盘还没交给她）：不能被误标已读
    rig.awake.rec(ev.MESSAGE_IN, {"text": "还没推预览的", "sender": "他",
                                  "arrived_at": local(DAY, "10:25").isoformat(), "platform_id": "m5"})
    assert "正在用 Discord 打字发给他" in message_him(rig.awake, {"text": "再说一句"})
    assert [m.text for m in rig.awake.state.unread] == ["第一行\n第二行藏着重点", "还没推预览的"]


def test_dm_reply_by_seq_and_react_by_he(awake_at):
    """私信支持手脚层 #seq 精准引用并在回执写明引用原文（不漏 #seq）；react_to_message 写「他」命中最新私信，不撞旧话里的「他」。"""
    from dfy.tools.phone import LOOKED, react, read_unread

    reacted = []
    sender = Replies()
    rig = awake_at("10:00", sender=sender, arrivals=[
        Arrival(local(DAY, "10:01"), "他昨天跟我说了一件事", platform_id="m1"),
        Arrival(local(DAY, "10:02"), "不过确实好用", platform_id="m2"),
    ])
    rig.awake.reactor = lambda pid, emoji, **kw: reacted.append((pid, emoji, kw))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:03"))
    read_unread(rig.awake, LOOKED)
    first, second = [e for e in rig.events(ev.MESSAGE_IN) if e.payload.get("platform_id")]

    told = message_him(rig.awake, {"text": "我也喜欢左边那张", "reply": f"#{second.seq}"})
    assert "正在用 Discord 打字发给他" in told and "不过确实好用" in told and f"#{second.seq}" not in told

    r_out = react(rig.awake, "他", "👍")
    assert "不过确实好用" in r_out and reacted == [("m2", "👍", {})]
    assert first.seq != second.seq


def test_previewed_unread_dm_is_visible_for_reply_before_look_at_phone(awake_at):
    """复现 12-09 20:47 事故：私信通过锁屏预览推给过她但还没点看手机（仍在 unread 中），
    recent_seen 与 find_message 必须认得这些已预览消息，绝不退回引上一轮的旧私信；没推过预览的仍不可见。"""
    from dfy.tools.archive import recent_seen
    from dfy.tools.phone import LOOKED, read_unread

    sender = Replies()
    rig = awake_at("10:00", sender=sender, arrivals=[
        Arrival(local(DAY, "10:01"), "今天有点忙啊", platform_id="m1"),
    ])
    rig.agent.respond = lambda body: rig.agent._say("静着", [])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:02"))
    read_unread(rig.awake, LOOKED)

    # 新私信推了锁屏预览但未调看手机
    rig.inbox.deliver(local(DAY, "10:05"), "外面雨停了呢", platform_id="m2")
    rig.awake.run_until(local(DAY, "10:06"))
    # 再落盘一条未推过预览的私信
    unpreviewed = rig.awake.rec(ev.MESSAGE_IN, {"text": "没推预览的", "sender": "他",
                                                "arrived_at": local(DAY, "10:06").isoformat(), "platform_id": "m3"})
    previewed = [e for e in rig.events(ev.MESSAGE_IN) if e.payload.get("platform_id") == "m2"][-1]

    recent_seqs = [e.seq for e, _ in recent_seen(rig.awake)]
    assert previewed.seq in recent_seqs
    assert unpreviewed.seq not in recent_seqs

    assert "没找到" in message_him(rig.awake, {"text": "嗯", "reply": f"#{unpreviewed.seq}"})
    told = message_him(rig.awake, {"text": "那先慢慢来吧", "reply": f"#{previewed.seq}"})
    assert "外面雨停了呢" in told



