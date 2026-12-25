"""说出口（设计文档第 6 节）：正文直接说出口。不是工具。

- 正文按空行分段，一段一条，直接排队，不调用 JEV 判说话对象。
- 说出口的进待发队列（dfy/outbox.py）：正文在客户端里说、不等打字；发给他的消息、群里的按打字速度。发送由主循环
  （dfy/core/life.py）按时间推进。
- 说到一半他发来消息：手机那个器官在"到点发下一条之前、收件箱里来了新消息"这一刻调 heard()，交给放出去那一关
  （dfy/core/gate.py 的 Gate）问判断接口剩下的还要不要接着说；"否"（包括挂了、拿不准）就停住（hold_rest）。
- 这一轮说完（队列空了），finish() 交回回执：在哪台说了、用哪个聊天软件发了、停住的、没说出去的（客户端不在、
  那台没送到，不改走聊天软件），她知道自己是在客户端里说还是在发消息。回执作为刺激文字交给调用方，
  平时不单独叫醒它；没发出去的（failed）也一样跟着下一份给（叫醒它会"说→发不出去→叫醒→再说"一直转，11-18）。
- 发给他的消息（「聊天·说」「聊天·发」）走 start_chat，经聊天软件，同一个队列、同一份回执。
  他的消息也是这一轮说完后才推给它（手机震由调用方攒着）。

插话判断的记录在判断接口那边（dfy/core/judge.py，记 sense，layer=judge）。
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from itertools import groupby

from . import config
from . import events as ev
from .body import replying
from .outbox import Outbox
from .tools import refs

_PARAGRAPH = re.compile(r"\n\s*\n")
# DeepSeek 偶尔把自己的工具调用标记当成字写出来（11-07 群里发出去一条「<｜｜DSML｜｜ calls>…」）：从这里起都不是话
_MARKUP = re.compile(r"<\s*[｜|]+\s*(?:DSML|tool[▁_])")
MARKUP_CUT = "末尾混进了一段工具调用的标记，那一段没发出去。"


def stamp(at: datetime, text: str) -> str:
    """她感觉到的一条：开头带着时刻，到秒（面对面一来一回只差几秒，到分钟分不出先后和隔了多久）。
    世界说明里讲明带时刻开头的不是他说的话。"""
    return f"[{at.astimezone(config.LIFE_TZ):%H:%M:%S}] {text}"


def cut_markup(text: str) -> tuple[str, bool]:
    """截掉混进话里的工具调用标记（连同后面的）。返回（剩下的，截没截）。"""
    m = _MARKUP.search(text or "")
    return (text, False) if m is None else (text[:m.start()], True)


def split(content: str) -> list[str]:
    """正文按空行分段，一段一条。"""
    return [x.strip() for x in _PARAGRAPH.split(content or "") if x.strip()]


_BRACKETED = re.compile(r"[（(][^（）()]*[）)]")
_LATIN = re.compile(r"[A-Za-z][A-Za-z0-9\s,.'’!?;:\-…]*")


def aside_shaped(part: str) -> bool:
    """正文的一段是不是像旁白的形状：整段在一对括号里，或整段是英文（思考里的半句漏进来常是这样）。
    是的话要问判断接口（dfy/core/judge.py 的 aside），平常的话不问。"""
    part = part.strip()
    return bool(_BRACKETED.fullmatch(part) or _LATIN.fullmatch(part))


@dataclass(frozen=True)
class Receipt:
    """说完的一轮（Speech.finish）：交回给它的回执，有没有哪句真说出口了（聊天安静的计时从这儿起，dfy/core/life.py），
    有没有没发出去的（有就叫醒它）。notes 每条是（那件事的时刻，带好时刻的那一行）：说出口的一句一条，
    时刻是他那边放完、发出去的那一刻，跟他的话按真实先后排进同一份（dfy/core/intake.py 的 select）。"""
    notes: list[tuple[datetime, str]] = field(default_factory=list)
    said: bool = False
    failed: bool = False
    unsaid: bool = False  # 正文有没全说出口的（停住的、没说出去的、不确定的；发给他的消息、群里的不算）


@dataclass
class _Round:
    """这一轮正文：说出口了哪些（连着走的哪条路，见 _how）、停住了哪些、哪些没发出去。"""
    said: list[tuple[str, tuple[str, str], dict | None, datetime]] = field(default_factory=list)  # （话，走的路，表情动作，说出口的时刻）
    pictures: list[tuple[str, tuple[str, str], dict | None]] = field(default_factory=list)  # 发出去的图（附件，不是说出口的话）
    held: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)  # 交给那台了、他插话后那台丢下没放的（排在 held 前面：先交出去的）
    failed: list[tuple[str, str]] = field(default_factory=list)  # 没说出去的：（话，原因）
    unsure: list[tuple[str, str, str]] = field(default_factory=list)  # 交给那台、没等到"说了"的：（话，哪台，为什么）
    group: list[tuple[str, str]] = field(default_factory=list)  # 在群里说出口的：（群名，话）
    group_pictures: list[tuple[str, str]] = field(default_factory=list)  # 发到群里的图：（群名，身体记的说明）
    group_failed: list[tuple[str, str]] = field(default_factory=list)
    cut: bool = False  # 正文里混进了工具调用标记，截掉了
    stickers_cut: list[str] = field(default_factory=list)  # 面对面暂不出表情包图：正文里剥掉的已知 [名字]
    unsaid: bool = False  # 正文（在客户端里说的）有没说出口的：停住的、没说出去的、不确定的（发给他的消息、群里的不算）


class Speech:
    def __init__(self, rec, outbox: Outbox):
        self.rec = rec
        self.outbox = outbox
        self.gate = None  # 放出去那一关（dfy/core/gate.py 的 Gate，造它时挂上）；None = 没接（测试）：他插话也不停嘴
        self._round: _Round | None = None

    @property
    def busy(self) -> bool:
        """这一轮还有话没说完：没发的，和交给那台还没回"说了"的。"""
        return bool(self.outbox.queue or self.outbox.playing)

    def start(self, content: str) -> list[str]:
        """这一轮的正文：分段，全部按打字速度排进队列（不判说话对象，第 6 节）。返回排进去的几段。
        混进的工具调用标记先截掉（cut_markup），回执里告诉它。"""
        content, cut = cut_markup(content)
        if cut:
            self._round = self._round or _Round()
            self._round.cut = True
        content, stripped = refs.spoken_stickers(self.rec.state, content)  # 面对面暂不出表情包图，剥掉已知 [名字] 免得原样露给用户
        if stripped:
            self._round = self._round or _Round()
            self._round.stickers_cut += [x for x in stripped if x not in self._round.stickers_cut]
        parts = split(content)
        if parts:
            proactive = not replying(self.rec.state)  # 他上次说话以后还没说过：这是在回他；否则是主动找他
            self._round = self._round or _Round()
            self.outbox.put([(text, i, len(parts), proactive, None) for i, text in enumerate(parts)])
        return parts

    def start_chat(self, parts: list[str], image: dict | None = None, reply: str = "", app: str = "") -> None:
        """发给他的消息（「聊天·说」的几段，或「聊天·发」的一个附件，parts 是那一句说明）：经聊天软件，排进同一个队列，
        说完和这一轮的话一起交回执。reply、app：回某一条，见 Outbox.put_chat。"""
        self._round = self._round or _Round()
        proactive = not replying(self.rec.state)
        self.outbox.put_chat([(text, i, len(parts), proactive, image) for i, text in enumerate(parts)], reply, app)

    def start_group(self, channel: str, name: str, parts: list[str], image: dict | None = None,
                    reply: str = "", at: dict | None = None) -> None:
        """在群里说的几段（say_in），或发到群里的一张图（parts 是那一句说明）：排进同一个队列，说完和这一轮的话一起交回执。
        reply、at 见 Outbox.put_group。"""
        self._round = self._round or _Round()
        self.outbox.put_group(channel, name, parts, image, reply, at)

    def heard(self, previews: list[str]) -> bool:
        """他在它说话时发来消息（调用方已收进未读）：交给放出去那一关（dfy/core/gate.py 的 Gate.heard，问判断接口）
        判剩下的还要不要接着说。返回停没停。没接那一关（测试）就接着说。"""
        return bool(self.gate.heard(previews)) if self.gate is not None else False

    def rest_for_him(self) -> list[str]:
        """还没说出口、说给他的那几段：交给那台还没放的，和还没发的（群里说的不归他插话管）。"""
        return [x.o.text for x in self.outbox.playing if not x.hushed] + [o.text for o in self.outbox.queue if not o.to]

    def said_so_far(self) -> list[str]:
        """这一轮已经说出口的几段。"""
        return [t for t, *_ in self._round.said] if self._round else []

    def hold_rest(self, why: dict) -> list[str]:
        """他插话了，剩下的先停住：不和之后的话交错着发；停住的交还给它，下一轮由它决定说完、改口还是算了。
        why 记进 HELD（判断接口的；旧档案里是小脑的 p）。返回停住的几段。"""
        rnd = self._round or _Round()
        self.outbox.hold()
        taken = self.outbox.take_held()
        rnd.unsaid = rnd.unsaid or any(not o.chat for o in taken)
        held = [o.text for o in taken]
        if held:  # 只剩交给那台、叫停了的：丢下哪几段等那台回"没放"再记
            self.rec(ev.HELD, {"texts": held} | why)
        rnd.held += held
        self._round = rnd
        self.outbox.show_typing()
        return held

    def send_due(self, now: datetime) -> set[str]:
        """发掉到点的。返回真发出去了的是哪几条路：face（正文在客户端说了）、chat（发给他的消息）、group（群里说的）。"""
        sent: set[str] = set()
        for o, p in self.outbox.send_due(now):
            rnd = self._round = self._round or _Round()
            if o.to:
                (rnd.group_failed if p.get("failed") else rnd.group_pictures if o.image else rnd.group).append(
                    (o.to_name, o.text))
                if not p.get("failed"):
                    sent.add("group")
            elif p.get("held"):
                rnd.dropped.append(o.text)
                rnd.unsaid = True
            elif p.get("unsure"):
                rnd.unsure.append((o.text, p.get("device", ""), p["failed"]))
                rnd.unsaid = True
            elif p.get("failed"):
                rnd.failed.append((o.text, p["failed"]))
                rnd.unsaid = rnd.unsaid or not o.chat
            else:
                # 说出口的时刻：交给那台的是那台回"说了"的那一刻，发消息的是发出去的这一刻
                at = datetime.fromisoformat(p["received"]) if p.get("received") else now
                (rnd.pictures if o.image else rnd.said).append((o.text, _how(p), p.get("look"), at))
                sent.add("chat" if o.chat else "face")
        return sent

    def finish(self, now: datetime) -> Receipt:
        """这一轮说完了：交回回执（平时跟着下一条刺激或工具结果一起给，有没发出去的才叫醒它）。还没说完、或这一轮没说话时为空。"""
        if self.busy or self._round is None:
            return Receipt()
        rnd, self._round = self._round, None
        notes = [(at, stamp(at, _SAID[how[0]].format(app=how[1], why=how[2], where=how[3]) + f"「{t}」{_looked(look)}"))
                 for t, how, look, at in rnd.said]
        rest = []
        for how, group in groupby(rnd.pictures, key=lambda x: x[1]):
            # 图的说明是身体记的，不进"说出口了"：免得它当成自己打的字、学着在正文里写旁白
            rest.append(stamp(now, _SHOWN[how[0]].format(app=how[1], why=how[2], where=how[3]) + "："
                               + "".join(t for t, *_ in group)))
        if rnd.dropped or rnd.held:
            rest.append(stamp(now, "他插话了，这几句还没说出口，先停住了："
                               + "".join(f"「{x}」" for x in rnd.dropped + rnd.held)))
        for why, group in groupby(rnd.failed, key=lambda x: x[1]):
            rest.append(stamp(now, f"没说出去（{why}）：" + "".join(f"「{t}」" for t, _ in group)))
        for (where, why), group in groupby(rnd.unsure, key=lambda x: x[1:]):
            rest.append(stamp(now, f"交给「{where}」了，可{why}，不确定他看到、听到没有："
                               + "".join(f"「{t}」" for t, *_ in group)))
        if rnd.cut:
            rest.append(stamp(now, "正文" + MARKUP_CUT))
        if rnd.stickers_cut:
            rest.append(stamp(now, "当面发不了表情包，这几个没发出去：" + "".join(f"[{x}]" for x in rnd.stickers_cut)))
        for name, group in groupby(rnd.group, key=lambda x: x[0]):
            rest.append(stamp(now, f"在群「{name}」说出口了：" + "".join(f"「{t}」" for _, t in group)))
        for name, group in groupby(rnd.group_pictures, key=lambda x: x[0]):
            rest.append(stamp(now, f"在群「{name}」发了附件："
                               + "".join(t for _, t in group)))
        for name, x in rnd.group_failed:
            rest.append(stamp(now, f"在群「{name}」有一条没发出去：「{x}」"))
        notes += [(now, x) for x in rest]  # 别的回执：这一轮说完的这一刻
        # said 只算对他说的：聊天安静的计时、"他上一句你还没回"都只看和他的对话
        return Receipt(notes, bool(rnd.said or rnd.pictures), bool(rnd.failed or rnd.unsure or rnd.group_failed),
                       rnd.unsaid)

    def clear(self) -> list[str]:
        """关机：没发的都不发了，返回它们的文字。"""
        self._round = None
        return self.outbox.clear()


# 回执里怎么说走的哪条路（按 _how 的第一项；app 是聊天软件的名字，where 是出在哪台客户端）
_SAID = {"face": "在「{where}」说了：", "voice": "在「{where}」出声说了：",
         "muted": "在「{where}」说了，他那边不放我的声音，只出了字：", "chat": "用 {app} 发了："}
_SHOWN = {"face": "在「{where}」给他看了", "chat": "用 {app} 发了附件"}


def _looked(look: dict | None) -> str:
    """当面说这句时脸上、身上（小脑挑的，第 17 节）：附在回执那句后面，它知道自己当时什么样子。"""
    if not look:
        return ""
    return "（说的时候" + "，".join(x for x in (look.get("expression"), look.get("motion")) if x) + "）"


def _how(p: dict) -> tuple[str, str, str, str]:
    """这一条走的哪条路（face 客户端打字 / voice 客户端出声 / chat 聊天软件）、聊天软件的名字、（留着的一格）、出在哪台客户端。"""
    if p.get("via") == "face":
        return ("voice" if p.get("voice") else "muted" if p.get("muted") else "face"), "", "", p.get("device", "")
    return "chat", config.CHAT_APP_NAMES.get(p.get("via", ""), p.get("via", "")), "", ""
