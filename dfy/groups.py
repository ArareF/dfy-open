"""群聊（第 6 节"群聊"）：白名单里的 Discord 频道和 QQ 群（群号带 qq: 前缀）。
身体这边不分软件，只有给 JEV 的来源里说是哪个软件上的群（label）。

群消息不进未读、不震、不叫醒它：聊天软件的线程放进群信箱（GroupBox），身体的循环醒一下记成 group_in 就接着等，
它那边什么也不知道（和设备来去的 Signals 一样，与收件箱共用 wake）。回放时按记下的到达时间预先放好，
循环在同一时刻醒、同一圈取出来，记录对得上。
停机时还在信箱里的，关机前落盘（shutdown）；突然断了丢了的，连上时按每个群记下的最后一条编号补回来。
"""

import re
import threading
from bisect import insort
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable

from . import config
from . import events as ev
from .phone import app_of
from .core.judge import SKIPPED
from .state import PICTURE_WHO, Line, quoted


@dataclass(order=True, frozen=True)
class GroupArrival:
    at: datetime  # 进信箱的时间
    channel: str = field(compare=False)  # 频道编号
    channel_name: str = field(default="", compare=False)
    platform_id: str = field(default="", compare=False)  # 消息编号
    author_id: str = field(default="", compare=False)
    author: str = field(default="", compare=False)  # 说话人当时的名字
    him: bool = field(default=False, compare=False)  # 是他（按用户 ID 认）
    text: str = field(default="", compare=False)
    kind: str = field(default="message", compare=False)  # message / edit / delete / gap（补收翻不完，中间漏了）
    #                                                        / media（Discord 后补上的链接预览）/ poke（QQ 里戳了它，不算消息）
    sent_at: datetime | None = field(default=None, compare=False)  # 平台发送时间，QQ 实时消息和历史补收都带
    context: str = field(default="", compare=False)  # 引用的旧消息
    at_me: bool = field(default=False, compare=False)  # @ 了它
    reply_to_me: bool = field(default=False, compare=False)  # 回复的是它说的话
    bot: bool = field(default=False, compare=False)  # 说话的是机器人
    called: bool = field(default=False, compare=False)  # 正文里叫了它的名字（没 @）
    me: str = field(default="", compare=False)  # 它在这个群里的名字（判"是不是在跟它说话"时给 JEV）
    images: tuple[dict, ...] = field(default=(), compare=False)  # 存好的图（同私信，没下载下来的带 error）
    # 带的语音：只记怎么取（QQ 的 record 段的 file，Discord 附件的文件名和格式），不存字节；想听才「群·听」
    voices: tuple[dict, ...] = field(default=(), compare=False)
    reply_to: str = field(default="", compare=False)  # 引用的那条在聊天软件上的编号（身体在同一个群里找出是哪条）


NO_WORDS = "（没有文字）"  # 引用的那条没有字时，context 里写这一句；是图的由 dfy/organs/crowd.py 换成几点发的图
VOICE_NOTE = "（发了一条语音）"  # 群里来了语音、没有转好的字（Discord，或 QQ 没转成）时，正文里写这一句


class GroupBox:
    """群信箱：聊天软件的线程 deliver，身体 take。"""

    def __init__(self, wake: threading.Event | None = None, arrivals: list[GroupArrival] | None = None):
        self._items = sorted(arrivals or [])
        self._lock = threading.Lock()
        self._wake = wake or threading.Event()

    def deliver(self, a: GroupArrival) -> None:
        with self._lock:
            insort(self._items, a)
        self._wake.set()

    def next_at(self) -> datetime | None:
        with self._lock:
            return self._items[0].at if self._items else None

    def take(self, now: datetime) -> list[GroupArrival]:
        with self._lock:
            due = [a for a in self._items if a.at <= now]
            self._items = self._items[len(due):]
            return due


def payload(a: GroupArrival, shutdown: bool = False) -> dict:
    """一条群消息记进事件表的样子（group_in）；只记有的键，回放按同一份还原。"""
    p = {"kind": a.kind, "channel": a.channel, "channel_name": a.channel_name, "platform_id": a.platform_id,
         "author_id": a.author_id, "author": a.author, "him": a.him, "text": a.text, "arrived_at": a.at.isoformat()}
    if a.sent_at is not None:
        p["sent_at"] = a.sent_at.isoformat()
    if a.context:
        p["context"] = a.context
    if a.reply_to:
        p["reply_to"] = a.reply_to
    for k in ("at_me", "reply_to_me", "called", "bot"):
        if getattr(a, k):
            p[k] = True
    if a.me:
        p["me"] = a.me
    if a.images:
        p["images"] = list(a.images)
    if a.voices:
        p["voices"] = list(a.voices)
    if shutdown:
        p["shutdown"] = True
    return p


def arrival(p: dict) -> GroupArrival:
    """记下的 group_in 还原成当初进信箱的样子（回放用）：照 payload 的键一项项还原，加了新的一项不用再改这里。"""
    kept = {k: p[k] for k in GroupArrival.__dataclass_fields__ if k in p and k not in ("at", "sent_at")}
    return GroupArrival(datetime.fromisoformat(p["arrived_at"]), **kept | {
        k: tuple(p[k]) for k in ("images", "voices") if k in p},
        sent_at=datetime.fromisoformat(p["sent_at"]) if p.get("sent_at") else None)


def hit(p: dict) -> str | None:
    """一条群消息是不是冲着它来的（硬规则，不问 JEV）：@ 了它、回它的话、叫了它的名字、戳了它。返回说法，不是为 None。"""
    if p.get("kind") == "poke":
        return "戳了戳我"
    if p.get("kind", "message") != "message":
        return None
    if p.get("at_me"):
        return "@了我"
    if p.get("reply_to_me"):
        return "回了我的话"
    if p.get("called"):
        return "提到了我"
    return None


def buzzes(p: dict) -> str | None:
    """一条群消息直接震她的那几种：@ 了她、回她的话、戳了她。叫她名字和别的交给 JEV 判（organs/crowd.py）。"""
    return hit(p) if p.get("kind") == "poke" or p.get("at_me") or p.get("reply_to_me") else None


def aliases(names: Iterable[str]) -> list[str]:
    """她在群里认得出是在叫自己的名字：群名片/昵称之外，带 _ 后缀的（如 小雨点_rain）把至少两字的前缀也算上。"""
    out: list[str] = []
    for n in names:
        if not n:
            continue
        out.append(n)
        if "_" in n:
            head = n.split("_", 1)[0]
            if len(head) >= 2:
                out.append(head)
    return list(dict.fromkeys(out))


def me_label(me: str) -> str:
    """交给 JEV 判群时她的名字写法：带 _ 后缀的附上简称，方便识别日常称呼。"""
    if not me:
        return "（不知道）"
    if "_" in me:
        head = me.split("_", 1)[0]
        if len(head) >= 2:
            return f"{me}（常简称「{head}」）"
    return me


def at_pattern(names: Iterable[str]) -> str:
    """她话里的 @名字 怎么认：认 @ 的是谁（dfy/tools/groups.py 的 mentions）、QQ 发成 @ 段
    （dfy/qq_im.py 的 segments）、Discord 换成 <@号>（dfy/discord_im.py 的 _outgoing）三处共用这一个。
    @ 后面的名字要整段对上，紧跟着的不是字（是空格、标点或结尾）才算：@小明明 不是 @小明，@他们 不是 @他。
    名字长的先比。交回一段正则，名字在分组 at 里；没有名字为空。"""
    names = sorted({n for n in names if n}, key=len, reverse=True)
    return "@(?P<at>" + "|".join(map(re.escape, names)) + r")(?!\w)" if names else ""


def label(channel: str, name: str) -> str:
    """一个群在给 JEV 的来源里怎么称呼：哪个软件上的群「名字」。"""
    return f"{config.CHAT_APP_NAMES[app_of(channel)]} 群「{name}」"


def who(p: dict) -> str:
    """群里说话的人怎么称呼：他就是他（带上他在群里的名字），别人用名字。"""
    return f"他（{p.get('author', '')}）" if p.get("him") else (p.get("author") or "有人")


def reply_in_group(names: list[str]) -> str:
    """群里的话推给它时末尾那一句（第 6 节"群聊"）：要回就在群里回，正文只发他的私信。"""
    where = "、".join(f"群「{n}」" for n in names)
    return f"{where}里的话要回，用「群·说」在群里说。正文只说给他。"


LOOK_WHO = "我看群里的图"  # 群里看图那一行的说话人（私信里是 state.LOOK_WHO）


def group_line(e: ev.Event) -> Line | None:
    """一条群里的事在档案里是哪一句（翻档案、夜里回看用）：别人 / 他说的、后补的链接预览，我在群里说出口的、撤回的，
    我看群里的图；改、删、漏了的不算。说话人前面带上群名，和私信里的对话分得开。"""
    p = e.payload
    where = f"群「{p.get('channel_name', '')}」"
    if e.kind == ev.GROUP_LOOK:  # 细看的照写；扫一眼的、没看的（表情、擦边，11-28 起）、没看成的写在括号里
        said = (p["seen"] if p.get("seen") else f"（扫了一眼：{p['glance']}）" if p.get("glance")
                else SKIPPED[p["as"]] if p.get("as") in SKIPPED else f"（{p['fact']}）")
        if p.get("avatar"):
            said = f"{p['text']}：{said}"
        return Line(e.ts, f"{where}{LOOK_WHO}", said)
    if e.kind == ev.GROUP_OUT and not p.get("failed"):
        return Line(e.ts, f"{where}{PICTURE_WHO if p.get('image') else '我'}", p["text"])
    if e.kind == ev.UNSENT:
        return Line(e.ts, f"{where}我", f"（撤回了「{p['text']}」）") if p.get("channel") else None
    if e.kind == ev.POKED:
        return Line(e.ts, f"{where}我", f"（戳了戳 {p['target']}）") if p.get("channel") else None
    if e.kind == ev.GROUP_IN and p.get("kind", "message") in ("message", "media"):
        return Line(e.ts, f"{where}{who(p)}", p["text"] + quoted(p.get("context", "")))
    return None


def joined(events: Iterable[ev.Event]) -> tuple[list[tuple[int, Line]], dict[str, int]]:
    """它在群里参与过的（夜里回看今天）：它说出口的、冲着它的（@、回它、叫名字）、正在聊时读给它的，
    它撤回的、戳过人的，和这几条里它看过的图。返回（这些句子，其余每个群还有几条），events 要带 group_in、group_out、group_read、
    group_look、unsent、poked。"""
    events = list(events)
    chatted = {e.payload["upto"] for e in events if e.kind == ev.GROUP_READ and e.payload.get("by") == "chatting"}
    lines, rest, shown = [], Counter(), set()
    for e in events:
        line = group_line(e)
        if line is None:
            continue
        if e.kind == ev.GROUP_LOOK:
            if e.payload.get("msg") in shown:
                lines.append((e.seq, line))
        elif e.kind in (ev.GROUP_OUT, ev.UNSENT, ev.POKED) or hit(e.payload) or e.seq in chatted:
            lines.append((e.seq, line))
            shown.add(e.seq)
        elif e.payload.get("kind", "message") == "message":
            rest[e.payload.get("channel_name", "")] += 1
    return lines, dict(rest)


def channels_from(value: str) -> frozenset[int]:
    """.env 里的白名单（逗号分隔的频道 ID / QQ 群号）。写错了不猜，直接说。"""
    ids = [v.strip() for v in value.split(",") if v.strip()]
    bad = [v for v in ids if not v.isdigit()]
    if bad:
        raise ValueError(f"群的频道 ID 应该是一串数字：{', '.join(bad)}")
    return frozenset(int(v) for v in ids)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def event_time(e: ev.Event) -> datetime:
    """事件发生时刻：补收的消息有原本的 sent_at，优先按它算新旧，其余按记入时刻 ts。"""
    sent = e.payload.get("sent_at")
    return datetime.fromisoformat(sent) if sent else e.ts


def is_chat_event(e: ev.Event, channel: str) -> bool:
    """是不是同一个群里能拼进近期对话上下文的事件（含她自己的发言/发图、戳人、别人说话/戳她）。"""
    p = e.payload
    return p.get("channel") == channel and (
        (e.kind == ev.GROUP_IN and p.get("kind", "message") in ("message", "poke"))
        or (e.kind == ev.GROUP_OUT and not p.get("failed"))
        or e.kind == ev.POKED
    )


def context_line(e: ev.Event, *, chars: int = config.GROUP_JUDGE_CHARS,
                 quote_chars: int = config.GROUP_JUDGE_QUOTE_CHARS, show_time: bool = True) -> str:
    """给判断模型用的群聊一行（她自己的发言标"她"，群图分类与判群共用）。"""
    p = e.payload
    prefix = f"{event_time(e).astimezone(config.LIFE_TZ):%H:%M} " if show_time else ""
    if e.kind == ev.GROUP_OUT:
        return f"{prefix}她：{_cut(p['text'], chars)}"
    if e.kind == ev.POKED:
        return f"{prefix}她：（戳了戳 {p.get('target', '')}）"
    name = p.get("author") or "有人"
    if p.get("kind") == "poke":
        return f"{prefix}{name}：（戳了戳她）"
    ctx = _cut(quoted(p.get("context", "")), quote_chars) if quote_chars else ""
    rep = "（回复她）" if p.get("reply_to_me") else ""
    return f"{prefix}{name}{rep}：{_cut(p['text'], chars)}{ctx}"


def recent_before(log, channel: str, before_seq: int, *, limit: int, scan: int,
                  chars: int = config.GROUP_PICTURE_LINE, quote_chars: int = 0, show_time: bool = False) -> list[str]:
    """某条群消息之前最近 limit 句同群对话（含她自己的发言 GROUP_OUT），用于群图分类等上下文。"""
    events = [
        e for e in log.of_kinds(ev.GROUP_IN, ev.GROUP_OUT, ev.POKED,
                                since=max(0, before_seq - scan), before=before_seq)
        if is_chat_event(e, channel) and (e.kind != ev.GROUP_IN or e.payload.get("text") or e.payload.get("kind") == "poke")
    ][-limit:]
    return [context_line(e, chars=chars, quote_chars=quote_chars, show_time=show_time) for e in events]
