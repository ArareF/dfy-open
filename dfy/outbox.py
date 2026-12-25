"""待发队列（第 6 节）：说出口的话排队，到点才真发。他插话时剩下的先停住（held），判断过再定（dfy/speech.py）。

图在 docs/新框架/客户端交互.html。有三条路，各走各的：
- 她的正文（说给他的话）是面对面说的，只从客户端出：出在她所在的那台，他得在那台前（devices.face_to_face；
  客户端只管面对面）。客户端里说话不等打字，几条之间照旧停一下。
  语音模式下（state.speak_mode）、她所在的那台出得了声（state.speakers）、念得出来（日语）的那一段，真发的那一刻
  交给念的服务（dfy/voice.py）念好，和字一起交给客户端：念完才发，后面的自然等着；当时在哪台就看哪台出不出得了声；
  被插话停住的还没念。念不成、念太久（VOICE_DEADLINE_SECONDS）那一段照文字出，记 voice_failed。
  念的那几秒主循环停着，她要等这几句说完才接着想。
  她不在客户端上、他不在那台前、那台没送到，照实记下没说出去，不改走聊天软件（身体不替她改道；
  他不在跟前，她要找他自己用「聊天·说」）。
  交给那台时记 handed（带气泡编号），那台放完回一声"说了"才记 message_out：回执、算不算她说过
  都以这一声为准。他插话时叫那台停（hush），它丢下没放的照实记"停住了"；过了截止（排在前面的放完、这一段放完，
  再宽 PET_SPOKEN_GRACE_SECONDS）还没回的、还没回那台就断了的，照实说不确定说出来没有。
- 发给他的消息（「聊天·说」「聊天·发」，社交工具）只走聊天软件：他最近一条私信来的那个（state.chat_app，
  真发那一刻定），按真人打字速度等，他那边显示"正在输入"（11-08 定的打字速度只管聊天软件）。
- 在群里说的（say_in，第 6 节"群聊"）同一个队列、同样的打字速度，发到那个群、记 group_out；他插话时也不停住。

说什么、停住的话怎么处理由调用方定；这里只管排队、定时、发和记 message_out。
"""

from bisect import insort
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Callable, Protocol

from . import config, devices
from . import events as ev
from .recorder import Recorder
from .voice import render_tone


class SendError(Exception):
    """消息没发出去（IM 断了、被拒了、超时不确定）。Sender 发不出去就抛它，别的异常不往外漏。"""


# 把一条消息真发给他；发不出去就抛 SendError。没接 IM 时（模拟、测试）为 None，只记事件。
# 发收藏的图时多一个参数：{"id", "file", "data"（字节）, "type"}，text 只是记给自己的说明，不发出去
# 发文件、语音也走这个参数，多 "name"（文件名）、"send_as"（"file" / "voice"）
# 在群里说的：sender(text, to=频道编号)，发图是 sender(text, 图, to=频道编号)。经 Discord 以外的软件发给他的多一个 app=（dfy/phone.py）
# 回某一条的那一段多一个 reply=（那条在聊天软件上的编号）
# 交回发出去的那几条在聊天软件上的编号（记进 platform_ids，撤回用）；不交回（模拟、测试的假发送）就不记
Sender = Callable[..., list[str] | None]
# 他那边显示不显示"正在输入"：待发队列里还有话时 True，发完或被插话停住时 False。只是显示，不进事件表。
# 要走的不是 Discord 时多一个 app=
Typing = Callable[..., None]


class Face(Protocol):
    """客户端那条路（dfy/pet.py）：她所在的那台。"""

    def bubble(self, text: str, image: dict | None = None, look: dict | None = None, voice: bytes | None = None,
               id: str | None = None, muted: bool = False) -> None:
        """在她所在的那台说一段（look 是说这句时的表情、小动作；voice 是念好的这一段，WAV；id 是气泡编号，那台放完
        回"说了"带着它，回声投进设备信号的队列，devices.SAID；muted 是本来要念、他在那台关了"放她的声音"，只出字）；
        发不出去抛 SendError。"""

    def hush(self, device: str) -> None:
        """他插话了：那台还没放的先别放，丢下的回一声"没放"（带编号）。只是叫一声，送不到就算了。"""

    def typing(self, on: bool) -> None:
        """她所在的那台显示不显示"正在说"。只是显示。"""


@dataclass(order=True, frozen=True)
class Outgoing:
    at: datetime
    text: str = field(compare=False)
    part: int = field(compare=False)
    of: int = field(compare=False)
    proactive: bool = field(compare=False)
    image: dict | None = field(default=None, compare=False)  # 收藏的图：id、file、data（字节）、type；字节不进事件表
    to: str = field(default="", compare=False)  # 发到哪个群（频道编号）；空的是对他说
    to_name: str = field(default="", compare=False)  # 那个群的名字（回执里说）
    chat: bool = field(default=False, compare=False)  # 发给他的消息（「聊天·说」「聊天·发」）：走聊天软件，不走客户端
    reply: str = field(default="", compare=False)  # 回的是哪一条（聊天软件上的编号）：只有第一段挂
    app: str = field(default="", compare=False)  # 发给他的消息走哪个软件：回某一条时是那条所在的；空的是真发那一刻他最近私信来的
    mentions: dict | None = field(default=None, compare=False)  # 群里这一段要 @ 的人：名字 → 号（只带这一段里出现的）


@dataclass
class Playing:
    """交给那台、还没回"说了"的一段：by 是等到几点（过了照实说不确定）。"""
    o: Outgoing
    id: str
    payload: dict  # 记 handed 的那些，加上 via；回声到了照它记 message_out
    by: datetime
    hushed: bool = False  # 他插话后叫那台停过了：等它回"没放"，不再算"剩下的"


# 排进队列的一条：（文字，第几条，共几条，主动不主动，图）
Item = tuple[str, int, int, bool, dict | None]
NO_CLIENT = "你不在客户端上"  # 她在自己这边、或者她在的那台连不上：正文没说出去的原因
AWAY = "他不在「{}」前"  # 她在的那台他不在跟前：正文没说出去的原因（填那台的名字）
DROPPED = "他插话了，那台没放"  # 插话后叫那台停，它丢下没放的
LATE = "那台一直没回放完了"  # 过了截止还没回"说了"
GONE = "那台断开了"  # 交出去还没回，那台就断了（开了隐私模式也算）：通道当场报（devices.SAID，why gone）


def _attached(image: dict) -> dict:
    """记进事件的附件：字节不记；不是图（文件、语音，send_studio_file）多记一个 send_as。"""
    return {"id": image["id"], "file": image["file"]} | ({"send_as": image["send_as"]} if image.get("send_as") else {})


def typing_seconds(text: str) -> float:
    """打这段字要多久：汉字、假名一个字要敲好几下，英文字母、数字、半角符号只敲一下，分开算。"""
    letters = sum(c.isascii() for c in text)
    return letters * config.TYPING_SECONDS_PER_LETTER + (len(text) - letters) * config.TYPING_SECONDS_PER_CHAR


class Outbox:
    def __init__(self, rec: Recorder, sender: Sender | None = None, typing: Typing | None = None,
                 face: Face | None = None, voice=None):
        self.rec = rec
        self.sender = sender
        self.typing = typing
        self.face = face  # 客户端（桌宠通道）；None = 没接，正文说不出去
        self.voice = voice  # 念的服务（dfy/voice.Voice，回放时是按记录作答的）；None = 没接，语音模式照文字出
        # 当面说的一段真发出去前挑表情、小动作及语音语气（{"expression", "motion", "tone"}，拿不准就没有）；None = 不挑
        self.dress: Callable[..., dict | None] | None = None
        self.queue: list[Outgoing] = []  # 按发出时间排好
        self.held: list[Outgoing] = []  # 被插话停住的话
        self.playing: list[Playing] = []  # 交给那台、还没回"说了"的，按交出去的先后
        self._ends: datetime | None = None  # 那台按先后放，放完交出去的这几段大约到几点
        self._back: list[tuple[Outgoing, dict]] = []  # 回声到了、记好了 message_out，等 send_due 交回
        self._ids = 0  # 气泡编号：这次启动以来第几段（回放时一样）

    def next_at(self) -> datetime | None:
        """下一件到点的事：排头的那段该发，或者交出去的哪段等到了截止。"""
        due = ([self.queue[0].at] if self.queue else []) + [x.by for x in self.playing]
        return min(due) if due else None

    def _voiced(self) -> bool:
        """她这头要念：接了念的服务、她在用语音、她所在的那台出得了声。他那头关了"放她的声音"（state.muted）另算：
        两头都开着才念，只开了她这头的那一段只出字、标 muted。"""
        s = self.rec.state
        return self.voice is not None and s.speak_mode == "语音" and s.at is not None and s.at in s.speakers

    def put(self, items: list[Item]) -> None:
        """她的正文（说给他的几段）：在客户端里说，不用等打字，两条之间停一下。"""
        t = self.rec.clock.now()
        for k, (text, part, of, pro, image) in enumerate(items):
            t += timedelta(seconds=config.TYPING_PAUSE_SECONDS if k else 0)
            insort(self.queue, Outgoing(t, text, part, of, pro, image))
        self.show_typing()

    def put_chat(self, items: list[Item], reply: str = "", app: str = "") -> None:
        """发给他的消息（「聊天·说」的几段、「聊天·发」的图和文件）：经聊天软件，按打字速度定时
        （typing_seconds，两条之间多停一下；图不用打字），接在队列里已有的后面。
        reply：回的是哪一条（只有第一段挂）；app：走哪个软件（回某一条时是那条所在的），空的真发那一刻再定。"""
        t = max([self.rec.clock.now()] + [o.at for o in self.queue])
        for k, (text, part, of, pro, image) in enumerate(items):
            typing = 0 if image else typing_seconds(text)
            t += timedelta(seconds=typing + (config.TYPING_PAUSE_SECONDS if k or self.queue else 0))
            insort(self.queue, Outgoing(t, text, part, of, pro, image, chat=True, reply=reply if not k else "", app=app))
        self.show_typing()

    def put_group(self, channel: str, name: str, parts: list[str], image: dict | None = None, reply: str = "",
                  at: dict | None = None) -> None:
        """在群里说的几段（say_in）：接在队列里已有的话后面，按同样的打字速度定时。
        image 是发到群里的一张图（parts 只有一段，是记给自己的说明，不发出去），图不用打字。reply 同 put_chat。
        at：要 @ 的人（名字 → 号），每一段只带这一段里写了 @名字 的。"""
        t = max([self.rec.clock.now()] + [o.at for o in self.queue])
        for k, text in enumerate(parts):
            t += timedelta(seconds=(0 if image else typing_seconds(text))
                           + (config.TYPING_PAUSE_SECONDS if k or self.queue else 0))
            here = {n: i for n, i in (at or {}).items() if f"@{n}" in text}
            insort(self.queue, Outgoing(t, text, k, len(parts), True, image, to=channel, to_name=name,
                                        reply=reply if not k else "", mentions=here or None))

    def send_due(self, now: datetime) -> list[tuple[Outgoing, dict]]:
        """发掉到点的，交回有了结果的：返回哪几条、各自记下的 message_out（发没发出去、走的哪条路），清醒期据此写回执。
        交给那台的等它回"说了"（heard_back）才算有了结果；过了截止还没回的，这里记成不确定。"""
        done, self._back = self._back, []
        while self.queue and self.queue[0].at <= now:
            o = self.queue.pop(0)
            p = self.send(o)
            if "id" not in p:
                done.append((o, p))
        for x in [x for x in self.playing if x.by <= now]:
            done.append(self._settle(x, {"failed": LATE, "unsure": True}))
        return done

    def heard_back(self, sig) -> None:
        """那台回了"说了"（sig.on）、"没放"（插话后丢下的，why dropped），或者通道报那台断了（why gone）：
        记 message_out，下一次 send_due 交回。认不得的编号不理（早就过了截止、这次启动以前的）。"""
        x = next((x for x in self.playing if x.id == sig.detail.get("id")), None)
        if x is not None:
            more = ({} if sig.on else {"failed": DROPPED, "held": True} if sig.why == "dropped"
                    else {"failed": GONE, "unsure": True})
            self._back.append(self._settle(x, {"received": devices.received(sig.at)} | more))

    def _settle(self, x: Playing, more: dict) -> tuple[Outgoing, dict]:
        self.playing.remove(x)
        if not self.playing:
            self._ends = None
        p = x.payload | more
        self.rec(ev.MESSAGE_OUT, p)
        return x.o, p

    def hold(self) -> None:
        """他插话了：对他说的、没发的先停住（正文和发给他的消息），不和新的回复交错着发；群里说的照发。
        交给那台还没放的，叫那台停（它丢下的回"没放"，记成停住了）。"""
        self.held += [o for o in self.queue if not o.to]
        self.queue = [o for o in self.queue if o.to]
        fresh = [x for x in self.playing if not x.hushed]
        for x in fresh:
            x.hushed = True
        for device in dict.fromkeys(x.payload["device"] for x in fresh):
            self.face.hush(device)

    def take_held(self) -> list[Outgoing]:
        held, self.held = self.held, []
        return held

    def clear(self) -> list[str]:
        """关机：停住的和没发的都不发了，交给那台还没回"说了"的也不等了，返回它们的文字。"""
        unsent = [x.o.text for x in self.playing] + [o.text for o in self.held + self.queue]
        self.held, self.queue, self.playing, self._ends, self._back = [], [], [], None, []
        self.show_typing()
        return unsent

    def send(self, o: Outgoing) -> dict:
        """先真发，再记。没发出去照实记下，它之后会知道；不重试，补不补由它自己定（第 13 节）。
        返回记下的 message_out：via 是走的哪条路（face 客户端，或聊天软件的名字），device 是出在哪台客户端，
        failed 是没发出去的原因。群里说的记 group_out（返回的那条带 channel）。"""
        if o.to:
            return self._send_group(o)
        payload = {"text": o.text, "part": o.part, "of": o.of, "proactive": o.proactive}
        if o.image:
            payload["image"] = _attached(o.image)
        if o.chat:
            app = o.app or self.rec.state.chat_app
            payload["via"] = app
            if o.reply:
                payload["reply_to"] = o.reply
            if self.sender is not None:
                other = ({"app": app} if app != config.CHAT_APP else {}) | ({"reply": o.reply} if o.reply else {})
                try:
                    ids = self.sender(o.text, o.image, **other) if o.image else self.sender(o.text, **other)
                    if ids:
                        payload["platform_ids"] = list(ids)  # 聊天软件给的编号：撤回时找那几条（她看不到）
                except SendError as e:
                    payload["failed"] = str(e)
        else:
            s = self.rec.state
            at = s.at
            payload["via"] = devices.FACE
            if self.face is None or at is None or at not in s.devices:
                payload["failed"] = NO_CLIENT
            elif not devices.face_to_face(s):
                payload["failed"] = AWAY.format(at)
            else:
                payload["device"] = at
                # 每段发的这一刻才挑：第一段只等它自己那一次，发不出去的不问
                will_voice = self._voiced() and not o.image and self.voice.can_say(o.text)
                will_say = will_voice and at not in s.muted
                dressed = (self.dress(o.text, voiced=will_say) if self.dress is not None and not o.image else None) or {}
                tone = dressed.get("tone") if will_say else None
                look = {k: v for k, v in dressed.items() if k != "tone"} or None
                wav = None
                if will_voice:
                    if at in s.muted:  # 本来要念，他在那台关了"放她的声音"：只出字，那台标出来
                        payload["muted"] = True
                    else:
                        try:
                            tts_text, style_caption = render_tone(o.text, tone)
                            wav, payload["voice"] = self.voice.say(
                                o.text, tone=tone, tts_text=tts_text, style_caption=style_caption)
                            if tone:
                                payload["voice_tone"] = tone
                        except Exception as e:  # 念不成什么原因都照文字出、照实记，不让主循环跟着崩
                            payload["voice_failed"] = str(e)[:200] or type(e).__name__
                self._ids += 1
                try:
                    self.face.bubble(o.text, o.image, look, wav, str(self._ids), muted=bool(payload.get("muted")))
                except SendError as e:
                    payload["failed"] = str(e)
                    payload.pop("voice", None)
                    payload.pop("voice_tone", None)
                else:
                    return self._handed(o, payload | ({"look": look} if look else {}) | {"id": str(self._ids)})
        self._keep_gaps(o, self.rec(ev.MESSAGE_OUT, payload).ts)
        self.show_typing()
        return payload

    def _handed(self, o: Outgoing, payload: dict) -> dict:
        """交给那台了：记 handed，等它回"说了"。那台按先后放，这一段排在前面那几段后面，放完再宽一会儿是截止。"""
        ts = self.rec(ev.HANDED, {k: v for k, v in payload.items() if k != "via"}).ts
        self._ends = max(ts, self._ends or ts) + timedelta(seconds=payload.get("voice", 0))
        self.playing.append(Playing(o, payload["id"], payload,
                                    self._ends + timedelta(seconds=config.PET_SPOKEN_GRACE_SECONDS)))
        self._keep_gaps(o, ts)
        self.show_typing()
        return payload

    def _send_group(self, o: Outgoing) -> dict:
        payload = {"channel": o.to, "channel_name": o.to_name, "text": o.text, "part": o.part, "of": o.of}
        if o.image:
            payload["image"] = _attached(o.image)
        if o.reply:
            payload["reply_to"] = o.reply
        if o.mentions:
            payload["at"] = o.mentions
        if self.sender is not None:
            more = ({"reply": o.reply} if o.reply else {}) | ({"at": o.mentions} if o.mentions else {})
            try:
                ids = self.sender(o.text, o.image, to=o.to, **more) if o.image else self.sender(o.text, to=o.to, **more)
                if ids:
                    payload["platform_ids"] = list(ids)
            except SendError as e:
                payload["failed"] = str(e)
        self._keep_gaps(o, self.rec(ev.GROUP_OUT, payload).ts)
        self.show_typing()
        return payload

    def _keep_gaps(self, o: Outgoing, sent_at: datetime) -> None:
        """这条发晚了（上传卡住、主循环在等模型）：后面的一起顺延，每条都等够自己的打字时间，不挤成一堆。
        按记下的时间算，回放时一模一样。"""
        late = sent_at - o.at
        if late > timedelta(0):
            self.queue = [replace(x, at=x.at + late) for x in self.queue]

    def show_typing(self) -> None:
        """待发队列里还有话，那条路上就显示"正在说 / 正在输入"：正文在她所在的那台，发给他的消息在聊天软件。
        每发完一条都再说一次：Discord 发出消息会把它灭掉；他走开了、她换了地方，也由调用方再叫一次。"""
        if self.face is not None:
            self.face.typing(any(not o.to and not o.chat for o in self.queue))
        if self.typing is not None:
            app = next((o.app for o in self.queue if o.chat and o.app), self.rec.state.chat_app)  # 回某一条走那条的软件
            self.typing(any(o.chat for o in self.queue), **({"app": app} if app != config.CHAT_APP else {}))
