"""Discord 接入：真发出去、发不出去照实记、只收他的私信（第 6、13、14 节）。经 Discord 发给他的是「聊天·说」
「聊天·发」（正文只在客户端里说），这里的假大脑读到他的话就用「聊天·说」回（tests/test_phone.py 的 chatting）。"""

import asyncio
from types import SimpleNamespace

import pytest

from dfy import config, his_files
from dfy import events as ev
from dfy.clock import SimClock
from dfy.discord_im import DiscordIM, chunks, incoming_text
from dfy.inbox import Arrival, Inbox, SendError
from dfy.replay import replay
from dfy.simworld import day_script, local
from dfy.tools.archive import recent_seen

from .conftest import DAY, AwakeRig
from .test_phone import chatting

PERSONA = "我是测试用的它。"

HIM = 42


class FakeSender:
    def __init__(self, fail=False):
        self.sent: list[str] = []
        self.fail = fail

    def __call__(self, text: str) -> None:
        if self.fail:
            raise SendError("Discord 没连上")
        self.sent.append(text)


def test_reply_is_actually_sent_before_recorded(awake_at):
    """她用「聊天·说」回：真发出去了才记 message_out。"""
    sender = FakeSender()
    rig = chatting(awake_at("10:00", arrivals=[Arrival(local(DAY, "10:03"), "在吗")], sender=sender))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:10"))
    outs = rig.events(ev.MESSAGE_OUT)
    assert outs and sender.sent == [e.payload["text"] for e in outs]
    assert all(e.payload["via"] == "discord" and "failed" not in e.payload for e in outs)


def test_failed_send_is_recorded_and_not_counted_as_said(awake_at):
    rig = chatting(awake_at("10:00", arrivals=[Arrival(local(DAY, "10:03"), "在吗")], sender=FakeSender(fail=True)))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:40"))
    outs = rig.events(ev.MESSAGE_OUT)
    assert outs and all(e.payload["failed"] == "Discord 没连上" for e in outs)
    s = rig.awake.state
    assert all(line.who == "他" for line in s.dialogue)  # 没发出去的不算说过
    assert s.last_out_at is None
    # 回执照实告诉它：是附带的，不单独叫醒她（叫醒的话，聊天软件断着时会"说→发不出去→叫醒→再说"一直转），
    # 跟着下一份有事的给——这里没别的事，就是心跳（隔 HEART_GAP）那一份
    [unsent] = [e for e in rig.events(ev.PENDING) if "没说出去" in e.payload.get("text", "")]
    assert unsent.payload["level"] == "along"
    assert "没说出去（Discord 没连上）：「看到了」「嗯，我在」" in unsent.payload["text"]
    first = next(e for e in rig.events(ev.STIMULUS) if e.seq > outs[-1].seq)
    assert "没说出去" in first.payload["text"] and "现在是" in first.payload["text"]
    assert first.ts <= outs[-1].ts + config.HEART_GAP


def test_edited_and_deleted_messages_find_the_original_in_the_archive(awake_at):
    """改了、删了的那条，原来的样子按编号在档案里找（重启前发的 discord.py 不记得）；删的不是他发给它的就不提。"""
    rig = awake_at("10:00", arrivals=[
        Arrival(local(DAY, "10:03"), "明天去", platform_id="7"),
        Arrival(local(DAY, "10:05"), "明天不去了", platform_id="7", kind="edit"),
        Arrival(local(DAY, "10:06"), "", platform_id="7", kind="delete"),
        Arrival(local(DAY, "10:07"), "", platform_id="99", kind="delete"),
        Arrival(local(DAY, "10:08"), "后天去", platform_id="8", kind="edit", context="后天"),
    ], sender=FakeSender())
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:30"))
    got = [(e.payload["text"], e.payload.get("context", "")) for e in rig.events(ev.MESSAGE_IN)]
    assert got == [("明天去", ""),
                   ("明天不去了", "他把之前发的「明天去」改成了这样"),
                   ("（他删掉了之前发的一条消息）", "删掉的是「明天不去了」"),
                   ("后天去", "他把之前发的「后天」改成了这样")]


def test_failed_sends_replay_with_zero_divergence(tmp_path):
    calls = {"n": 0}

    def flaky(text: str, image=None) -> None:
        calls["n"] += 1
        if calls["n"] % 3 == 0:
            raise SendError("Discord 发送超时")

    rig = chatting(AwakeRig(local(DAY, "06:50"), arrivals=day_script(DAY), db=tmp_path / "e.db", sender=flaky,
                            persona=lambda: PERSONA))  # 读到他的话就用「聊天·说」回：都经 Discord 发
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "20:00"))
    assert any("failed" in e.payload for e in rig.events(ev.MESSAGE_OUT))
    r = replay(rig.log, reason="测试回放", persona=lambda: PERSONA, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_incoming_text_says_what_it_cannot_see():
    assert incoming_text(" 早 ") == "早"
    assert incoming_text("看这个", images=2) == "看这个\n（发了2张图片）"  # 图读消息时才看（test_look.py）
    assert incoming_text("", files=(("a.pdf", "打不开"), ("b.txt", ""))) == "（发了一个文件「a.pdf」，打不开）\n（发了一个文件「b.txt」）"
    assert incoming_text("", stickers=("猫猫",)) == "（发了个贴纸「猫猫」）"
    assert incoming_text("   ") is None


def test_long_text_is_split_at_discord_limit():
    assert chunks("abcde", limit=2) == ["ab", "cd", "e"]
    assert chunks("短") == ["短"]


_ids = iter(range(1000, 10**6))


def _dm(author_id, content="", guild=None, attachments=(), stickers=(), created_at=None):
    return SimpleNamespace(id=next(_ids), author=SimpleNamespace(id=author_id), content=content, guild=guild,
                           attachments=list(attachments), stickers=list(stickers), created_at=created_at)


def test_only_his_direct_messages_reach_the_inbox(tmp_path):
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", HIM, inbox, clock, images_dir=tmp_path)

    async def read():
        return b"%PDF-1.4"
    doc = SimpleNamespace(content_type="application/pdf", filename="x.pdf", size=8, read=read)
    for m in (_dm(HIM, "在吗", attachments=[doc]), _dm(7, "我是别人"), _dm(HIM, "群里说的", guild=object())):
        asyncio.run(im.on_message(m))
    [a] = inbox.take(clock.now())
    assert a.text == "在吗\n（发了一个文件「x.pdf」）" and a.at == clock.now()
    [kept] = a.files  # 原样存下，想看再放进工作室（test_dm_voice.py）
    assert kept["name"] == "x.pdf" and his_files.path_of(kept, tmp_path).read_bytes() == b"%PDF-1.4"


def test_send_before_connected_fails_honestly():
    im = DiscordIM("token", HIM, Inbox(), SimClock(local(DAY, "10:00")))
    with pytest.raises(SendError):
        im.send("在吗")


class _FakeChannel:
    def __init__(self, messages):
        self.messages = messages
        self.asked_after = []

    async def history(self, after, oldest_first, limit):
        self.asked_after.append(after)
        floor = getattr(after, "id", None)
        for m in self.messages:
            if (m.id > floor) if floor is not None else (m.created_at > after):
                yield m


def _connected(im, channel):
    user = SimpleNamespace(dm_channel=channel)
    im._client = SimpleNamespace(user="它", get_user=lambda uid: user)


def test_messages_sent_while_down_are_caught_up_with_their_send_time():
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", HIM, inbox, clock)
    before = _dm(HIM, "停机前就收到的", created_at=local(DAY, "09:00"))
    down = [_dm(HIM, "你还在吗", created_at=local(DAY, "09:40")), _dm(7, "别人", created_at=local(DAY, "09:41")),
            _dm(HIM, "睡了？", created_at=local(DAY, "09:50"))]
    channel = _FakeChannel([before] + down)
    _connected(im, channel)
    im._missed_since = local(DAY, "09:30")
    asyncio.run(im.on_ready())
    got = inbox.take(clock.now())
    assert [(a.text, a.sent_at) for a in got] == [("你还在吗", local(DAY, "09:40")), ("睡了？", local(DAY, "09:50"))]
    assert all(a.at == clock.now() for a in got)  # 进收件箱的时间是连上的时候
    # 实时收到过的不重复补；重连时从最后一条往后补
    live = _dm(HIM, "回来了", created_at=local(DAY, "10:00"))
    asyncio.run(im.on_message(live))
    channel.messages.append(live)
    asyncio.run(im.on_ready())
    assert [a.text for a in inbox.take(clock.now())] == ["回来了"]
    assert channel.asked_after[-1].id == live.id


def test_caught_up_message_counts_from_its_send_time_and_replays(tmp_path):
    """停机时他发的、连上后才补进来的：等了多久从他发出的时候算，不是从补进来算。
    歇着时补进来直接给手机震动，看手机时仍用发送时间。"""
    rig = AwakeRig(local(DAY, "10:00"), db=tmp_path / "e.db", persona=lambda: PERSONA, rest_at=10, rest_minutes=60)
    rig.inbox.deliver(local(DAY, "10:10"), "你还在吗", sent_at=local(DAY, "09:40"))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:20"))
    [m] = rig.events(ev.MESSAGE_IN)
    assert m.payload["sent_at"] == local(DAY, "09:40").isoformat()
    wake = next(e for e in rig.events(ev.STIMULUS) if e.seq > m.seq)
    assert "回过神来" not in wake.payload["text"]
    assert "手机震了" in wake.payload["text"]
    phone = next(e for e in rig.events(ev.TOOL_RESULT) if e.seq > wake.seq)
    assert "09:40 他：你还在吗" in phone.payload["content"]  # 看手机时标的也是他发出的时间
    r = replay(rig.log, reason="测试回放", persona=lambda: PERSONA, clock=rig.clock)
    assert r.ok, r.divergence and r.divergence.why


def test_deleting_an_unread_message_takes_it_out_of_unread(awake_at):
    """删的那条还没读：从未读里拿掉，只说删了一条还没看的，不给原文；和原消息同一批到的，两条都不进。"""
    rig = awake_at("10:00", arrivals=[
        Arrival(local(DAY, "10:03"), "删前", platform_id="5"),
        Arrival(local(DAY, "10:03"), "", platform_id="5", kind="delete"),
    ], sender=FakeSender())
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:04"))
    assert rig.events(ev.MESSAGE_IN) == []
    seq = rig.awake.rec(ev.MESSAGE_IN, {"text": "说错了", "sender": "他", "platform_id": "7"}).seq
    assert [m.seq for m in rig.awake.state.unread] == [seq]
    rig.awake.inbox.deliver(rig.clock.now(), "", platform_id="7", kind="delete")
    rig.awake.cell.receive(rig.clock.now())
    [e] = [e for e in rig.events(ev.MESSAGE_IN) if e.seq > seq]
    assert e.payload["text"] == "他删掉了一条我还没看的消息。" and "context" not in e.payload
    assert e.payload["retracts"] == seq
    assert [m.text for m in rig.awake.state.unread] == ["他删掉了一条我还没看的消息。"]


@pytest.mark.parametrize("attached", ["edit", "media"])
@pytest.mark.parametrize("same_batch", [True, False])
def test_retraction_clears_unread_versions_and_previews(awake_at, attached, same_batch):
    """原信已入未读。编辑或链接预览无论与撤回一同到达，还是先到，都不能留下已撤回的内容。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    now = rig.clock.now()
    rig.inbox.deliver(now, "另一条", platform_id="6")
    rig.inbox.deliver(now, "原信", platform_id="7")
    rig.awake.cell.receive(now, buzz=False)
    rig.inbox.deliver(now, "后来的内容", platform_id="7", kind=attached)
    if not same_batch:
        rig.awake.cell.receive(now, buzz=False)
    rig.inbox.deliver(now, "", platform_id="7", kind="delete")
    rig.awake.cell.receive(now, buzz=False)
    assert [m.text for m in rig.awake.state.unread] == ["另一条", "他删掉了一条我还没看的消息。"]
    assert not rig.awake.state.unread[-1].context
    rig.awake.rec(ev.READ, {"seqs": [m.seq for m in rig.awake.state.unread], "by": "look_at_phone"})
    assert [e.payload["text"] for e, _ in recent_seen(rig.awake)] == ["另一条"]


# ---- 表情 ----

def test_custom_emojis_read_as_names_and_brackets_go_out_as_typed():
    """收到的 <:名:编号> 读成 [名字]；她话里的方括号照字发（12-05 撤了表情清单）。"""
    from dfy.discord_im import readable
    im = DiscordIM("token", HIM, Inbox(), SimClock(local(DAY, "10:00")))
    assert im._outgoing("[cat_smile] 好[cat]") == "[cat_smile] 好[cat]"
    assert readable("看<:cat_smile:10>和<a:cat:11>，<@42>") == "看[cat_smile]和[cat]，<@42>"
    inbox = Inbox()
    im = DiscordIM("token", HIM, inbox, SimClock(local(DAY, "10:00")))
    m = _dm(HIM, "早<:cat_smile:10>")
    m.embeds, m.reference = [], None
    asyncio.run(im.on_message(m))
    assert inbox.take(local(DAY, "10:00"))[0].text == "早[cat_smile]"


def test_a_reply_references_that_message():
    """回某一条：第一段带 MessageReference（那条没了也照发），群里不顺带 @ 原作者。"""
    im = DiscordIM("token", HIM, Inbox(), SimClock(local(DAY, "10:00")), groups=GroupBox(), channels=frozenset({500}))
    sent = []

    async def send(content=None, **kw):
        sent.append((content, kw.get("reference"), kw.get("mention_author")))
        return SimpleNamespace(id=len(sent))  # 发出去的那条（撤回认它的编号）

    dm = SimpleNamespace(id=300, send=send)
    im._client = SimpleNamespace(get_user=lambda uid: SimpleNamespace(dm_channel=dm, send=send),
                                 get_channel=lambda cid: SimpleNamespace(id=cid, send=send))
    asyncio.run(im._send("好" * (config.DISCORD_MESSAGE_LIMIT + 1), reply="77"))
    asyncio.run(im._send_group(500, "对", reply="88"))
    (first, ref, _), (second, none, _), (group, gref, mention) = sent
    assert (ref.message_id, ref.channel_id, ref.fail_if_not_exists) == (77, 300, False) and none is None
    assert (gref.message_id, gref.channel_id, mention) == (88, 500, False)


# ---- 他转发的消息：正文是空的，以前整条被丢 ----

import discord  # noqa: E402

from dfy.groups import GroupBox  # noqa: E402


def _forward(author_id, snapshots, guild=None, channel=None):
    m = _dm(author_id, "", guild=guild)
    m.reference = SimpleNamespace(type=discord.MessageReferenceType.forward, resolved=None, message_id=5)
    m.message_snapshots = snapshots
    m.embeds, m.channel, m.clean_content, m.mentions = [], channel, "", []
    return m


def _snapshot(content, attachments=()):
    return SimpleNamespace(content=content, attachments=list(attachments), stickers=[], embeds=[])


def _png():
    async def read():
        return b"\x89PNG\r\n\x1a\nimage"
    return SimpleNamespace(content_type="image/png", filename="a.png", size=20, read=read)


def test_his_forward_reaches_her_as_context(tmp_path):
    """他转发来的：正文说转发了一条，原话当上下文（不当他的新话，不进危机判断），快照里的图照存；不当成引用。"""
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", HIM, inbox, clock, images_dir=tmp_path)
    im._client = SimpleNamespace(user=SimpleNamespace(id=99))
    asyncio.run(im.on_message(_forward(HIM, [_snapshot("我不想活了（别人说的）", [_png()])])))
    [a] = inbox.take(clock.now())
    assert a.text == "（转发了一条消息）\n（发了1张图片）"
    assert a.context == "他转发的消息：「我不想活了（别人说的）」"
    assert len(a.images) == 1 and "file" in a.images[0]


def test_a_forward_in_the_group_is_read_too():
    clock = SimClock(local(DAY, "10:00"))
    groups = GroupBox()
    im = DiscordIM("token", HIM, Inbox(), clock, groups=groups, channels=frozenset({500}))
    im._client = SimpleNamespace(user=SimpleNamespace(id=99))
    m = _forward(7, [_snapshot("转来的话")], guild=SimpleNamespace(id=1), channel=SimpleNamespace(id=500, name="闲聊"))
    m.author = SimpleNamespace(id=7, display_name="小明", bot=False)
    asyncio.run(im.on_message(m))
    [a] = groups.take(clock.now())
    assert (a.text, a.context) == ("（转发了一条消息）", "转发的消息：「转来的话」")
