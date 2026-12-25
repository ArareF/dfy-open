"""手机：他发来的私信，和他当面说的话（都先到收件箱）。

聊天软件的接入在 dfy/discord_im.py、dfy/qq_im.py、dfy/phone.py，收件箱在 dfy/inbox.py，她的工具（look_at_phone、
react_to_message）在 dfy/tools/phone.py。这里管：到了的记进事件表（进未读）；正在聊就直接读给她，不然手机震一下、给预览；
他当面说的醒着就直接听见（hear），睡着、整理时攒着。她睡着时聊天软件上挂睡着的样子，醒了换回在线（_show_status）。
手机震和当面说的都是普通级：做事时排着、一轮想完就给，歇着时叫她起来，睡着、整理时攒着（dfy/core/presence.py 的表）。
她对他说完话、之后没动静（11-14）：闲着时隔一阵问一次直觉，话题结束了、
或者该在意他没回了，才告诉她一句（_quiet_judge）；说不上就什么都不做，交给时间。
他在聊天软件上一条条发（11-18 他定）：记进未读照旧当场记，交给她（手机震、正在聊时直接读）要等他这一阵说完——
每来一条问一次判断接口"说完了吗"，说完了马上给；没说完、判断接口挂了，就等他停 config.DM_SETTLE 没新消息再给。
她这期间自己去看了手机，看过的就不再给。
他当面说的不问这道题（_said_out）：打的字、对着麦克风静下来才切出的一段，到了就听见；只等说满上限被切开的那一段。
"""

from dataclasses import replace
from datetime import datetime

from .. import config, devices, senses, wake_text
from .. import events as ev
from ..inbox import Arrival, message_preview
from ..core.presence import Doing
from ..kernel.stimuli import Level
from ..speech import stamp
from ..state import app_tag
from ..tools import phone
from . import Organ


class Phone(Organ):
    name = "手机"

    def __init__(self, core):
        super().__init__(core)
        # 他这一阵发来、还没交给她的：（编号，到达的那条，预览）；等他说完（_settle）。换会话也不丢
        self._held: list[tuple[int, Arrival, str]] = []
        self._held_until: datetime | None = None
        # 他对着麦克风说满上限被切开的那一段（more）到了、下一段还没到：等到这一刻没有新的就听见
        self._hear_until: datetime | None = None
        self._shown_asleep: bool | None = None  # 聊天软件上现在挂的是睡着还是在线；起来以后第一圈照实挂一次

    def reset(self) -> None:
        self._spoke_at: datetime | None = None  # 这一轮开始时，她对他说的最后一句是几点（做完时比，变了就是这一轮说了话）
        self._quiet_since: datetime | None = None  # 在留意的那段沉默从她哪一句算起；None 是没在留意
        self._quiet_asked = 0  # 这段沉默问过直觉几次了（SILENCE_CHECKS 里的第几个）

    def _show_status(self) -> None:
        """她睡着了，聊天软件上挂睡着的样子（QQ 的「睡觉中」、Discord 的闲置）；醒了换回在线（11-26 他定）。只在变了时换。"""
        asleep = self.core.doing() is Doing.SLEEP
        if asleep != self._shown_asleep and self.core.show_status is not None:
            self.core.show_status(asleep)
        self._shown_asleep = asleep

    def next_at(self) -> datetime | None:
        due = [t for t in (self.core.inbox.next_at(), self._quiet_due(), self._held_until, self._hear_until)
               if t is not None]
        return min(due) if due else None

    def sense(self, now: datetime) -> None:
        self.receive(now)
        if self._held_until is not None and now >= self._held_until:
            self._give(now)  # 他停了这么久没新消息：说没说完都给她
        if self._hear_until is not None and now >= self._hear_until:
            self._hear_until = None  # 被切开的那段等了这么久、下一段没到：先听见
            if self.here():
                self.hear()
        self._quiet_judge(now)
        self._show_status()

    def view(self, now: datetime, taken=()) -> None:
        self._spoke_at = self.state.last_out_at

    def turn_done(self, said: bool) -> None:
        """这一轮做完了：这一轮里对他说了话（发出去了），就从那一句起留意他回没回；没说（做了别的、什么都没写、
        刚听完身体说的那句）就不留意了。所以同一段沉默最多告诉她一次，她接着又说了才重新算。"""
        out = self.state.last_out_at
        self._quiet_since, self._quiet_asked = (out if out != self._spoke_at else None), 0

    def _quiet_due(self) -> datetime | None:
        """在留意的那段沉默，下一次几点该问直觉；不用问是 None。只在她闲着（歇着也算）、没有别的事等着她时问：
        在做事、在说话时不问（过了点的几次，闲下来一起算一次）。他回了、她又说了、问够了次数，都不再问。"""
        s, since = self.state, self._quiet_since
        if (since is None or self.senses.jev is None or s.last_out_at != since
                or self._quiet_asked >= len(config.SILENCE_CHECKS)
                or (s.last_user_msg_at is not None and s.last_user_msg_at >= since)
                or not self._idle() or self.queue.waiting() or self.core._followup):
            return None
        return since + config.SILENCE_CHECKS[self._quiet_asked]

    def _idle(self) -> bool:
        """闲着：歇就是"什么都不做"（等他回也是，11-18），歇着也算闲着。"""
        d = self.core.doing()
        return d is Doing.REST or (d is Doing.WORK and not self.core.speech.busy and self.core._pending is None)

    def _quiet_judge(self, now: datetime) -> None:
        """到点了问一次直觉（senses.silence）。话题结束了、该在意了，告诉她一句事实，之后怎么办由她定；
        说不上就什么都不做，等下一次（问完 SILENCE_CHECKS 就不再问，交给心跳）。"""
        due = self._quiet_due()
        if due is None or due > now:
            return
        s, since = self.state, self._quiet_since
        elapsed = now - since
        self._quiet_asked = sum(t <= elapsed for t in config.SILENCE_CHECKS)  # 过了点的几次这一次一起算
        talk = [x for x in s.dialogue if x.who in ("他", "我")][-config.SILENCE_LINES:]
        lines = [f"[{x.ts.astimezone(config.LIFE_TZ):%H:%M}] {'她' if x.who == '我' else '他'}："
                 f"{' '.join(x.text.split())[:config.SILENCE_LINE_CHARS]}" for x in talk]
        lane = {devices.FACE: "当面", devices.NOTE: "纸条"}.get(talk[-1].via if talk else "", "聊天软件")
        said = self.senses.silence(lines, lane, _ago(elapsed), wake_text.time_phrase(now), since.isoformat())
        if said is None:
            return
        self._quiet_since = None
        if said == senses.SILENCE_OVER_SAID:
            self.queue.add(stamp(now, "和他的话告一段落了。"))
        else:
            self.queue.add(stamp(now, f"{since.astimezone(config.LIFE_TZ):%H:%M} 说的那句过了 {_ago(elapsed)}，他还没回。"))

    def shutdown(self, now: datetime) -> None:
        """收件箱里已经到了、还没记下的先落盘（收件箱只在内存里，停机就丢了）：只记下来（带 shutdown，回放时到这一刻
        才递进收件箱），不震、不读、不问小脑。"""
        arrivals = self._resolve(self.core.inbox.take(now))
        self._record(arrivals, shutdown=True)

    def receive(self, now: datetime, buzz: bool = True) -> None:
        """收私信：记 message_in；她说到一半的交给说话那一关判停不停；
        其余等他说完攒成手机震（睡着、病着时不震，醒来再说）。
        buzz=False：正拿着手机要看（look_at_phone），不再推手机震。"""
        arrivals = self._resolve(self.core.inbox.take(now))
        if not arrivals:
            return
        seqs = self._record(arrivals)
        previews = [message_preview(a.text, len(a.images)) for a in arrivals]
        # 表情回应、延迟加载的预览不算他新说了话：不判插话（第 6 节）
        messages = [(a, p) for a, p in zip(arrivals, previews) if a.kind == "message"]
        if messages:
            self.core.speech.heard([p for _, p in messages])
        # 他当面说的（第 17 节）不在手机上：她在（做事、歇着）就直接听见，睡着、整理、病着时攒着（unheard），回来再听见
        face = any(a.device for a, _ in messages)
        phone_side = [(s, a, p) for s, a, p in zip(seqs, arrivals, previews) if not a.device]
        if face and self.here():
            if self._said_out([a for a, _ in messages if a.device]):
                self._hear_until = None
                self.hear()
            else:
                self._hear_until = now + config.DM_SETTLE  # 对着麦克风说满上限被切开的：等下一段，最多这么久
        if any(a.retracts for a in arrivals):
            unread = {m.seq for m in self.state.unread}
            self._held = [item for item in self._held if item[0] in unread]
        if not phone_side or not buzz or self.away():
            return  # 睡着了：普通消息不震，醒来再看
        self._held += phone_side
        if self._said_all():
            self._give(now)
        else:
            self._held_until = now + config.DM_SETTLE  # 没说完（或判不成）：等他停这么久，来了新的从新的算

    def holding(self) -> int:
        """攒着等他说完、还没交给她的几条（私信，和对着麦克风说、还没说完的）。"""
        return len(self._held) + (len(self.state.unheard) if self._hear_until is not None else 0)

    @property
    def settling(self) -> bool:
        """他对着麦克风说满上限被切开、在等下一段：这时不急着听见（主循环"回到做事就听见"那一步也等）。"""
        return self._hear_until is not None

    def _said_out(self, face: list[Arrival]) -> bool:
        """他当面这一阵说完了没有：打的字算说完了；对着麦克风说的，那台等他静下来才切出一段，到了也算
        说完了。只有一口气说满上限被切开的那一段（more）后面还接着：等下一段到了一起听见，等不到就过 DM_SETTLE。
        不问判断接口（11-22：线上两天 17 句有 9 句被判成没说完，每句白等 30 秒）。"""
        return not (face and face[-1].more)

    def _said_all(self) -> bool:
        """他这一阵说完了没有：只有表情回应这类、没有新说的话，不用等；不然问判断接口，挂了、拿不准按没说完。"""
        said = [(seq, a.text or p) for seq, a, p in self._held if a.kind == "message"]
        if not said:
            return True
        judge = self.core.judge
        first, _ = said[0]
        talk = [x for x in self.state.dialogue if x.seq < first][-config.JUDGE_EARLIER_LINES:]
        before = "\n".join(f"{'她' if x.who == '我' else x.who}：{x.text}" for x in talk)
        return judge.finished("\n".join(text for _, text in said), before)

    def _give(self, now: datetime) -> None:
        """把攒着的交给她：正在聊就直接读完，不然一条条手机震、给预览。她这期间自己看过的不再给。"""
        unread = {m.seq for m in self.state.unread}
        held = [(a, p) for s, a, p in self._held if s in unread]
        self._held, self._held_until = [], None
        if not held:
            return
        arrivals, previews = [a for a, _ in held], [p for _, p in held]
        if self.chatting(now):
            # 正在聊：手机就在眼前，直接读完全部未读并看图，不再只给第一行
            self._read_chatting(arrivals)
        elif not self.away():
            # 不在聊：手机震一下给预览，做事时排着、歇着叫她、整理时攒着（怎么办查在场那张表）。
            # 他这一阵发的几条一起给：一次手机震，几条预览（不拆成几件、让她一条条回）
            lines = [f"预览{app_tag(a.app)}：「{p}」" for a, p in zip(arrivals, previews)]
            head = "手机震了。" if len(lines) == 1 else f"手机震了 {len(lines)} 下。"
            cue = "\n".join(line for a in arrivals if (line := _preview_cue(a)))
            self.offer(stamp(arrivals[-1].at, head + ("\n".join(lines) if len(lines) > 1 else lines[0])),
                       Level.PLAIN, "buzz", cue=cue)

    def hear(self, level: Level = Level.PLAIN) -> str:
        """听见他当面说的（攒着的都算），记 read（by face）作为刺激给它；返回听到的话。
        带上是在哪台说的；它不在那台也听得见，照实说（过不过去由它定，第 17 节）。"""
        s = self.state
        heard = s.unheard
        if not heard:
            return ""
        self._hear_until = None
        # 一阵说的几句合成一条（同私信"一阵几条一起给"）：对着麦克风说、30 秒被切开的接在一起；附图只留最新的画面和
        # 最新的小图（各找各的：小图只在画面变过的那一句里有）避免重复撑爆上下文。那台一起带来的攒着的字、声音写成的字跟在那一句后面
        lines = []
        for m in heard:
            lines.append(stamp(m.ts, devices.heard(m.device, m.text, here=s.at == m.device, voice=m.heard)))
            if m.around:
                lines += self.core.sight.around(datetime.fromisoformat(m.around["at"]), m.around.get("notes", ()),
                                                m.around.get("sound", ()))
        pics = [x for x in (next((m.seen for m in reversed(heard) if m.seen), None),
                            next((m.board for m in reversed(heard) if m.board), None)) if x]
        cue = "\n".join(m.text.strip() for m in heard if m.text.strip())
        self.queue.add("\n".join(lines), level, "said", images=pics, at=heard[0].ts, cue=cue)  # 按他开口的那一刻排
        self.rec(ev.READ, {"seqs": [m.seq for m in heard], "by": devices.FACE})  # 先排上、再记听见了
        here = [m for m in heard if m.device == s.at]
        if here:
            self.core.face.react(f"他当面跟你说：「{here[-1].text}」")
        return "\n".join(m.text for m in heard)

    def chatting(self, now: datetime) -> bool:
        """醒着，且最近几分钟说过话或读过他的消息：新消息直接读，不再只给锁屏预览。
        歇也算（歇就是"什么都不做"，等他回也是，11-18）：正在聊时歇着，他的话照样直接读给她。"""
        s = self.state
        if not self.here():
            return False
        latest = max((t for t in (s.last_out_at, s.last_read_at) if t is not None), default=None)
        return latest is not None and now - latest <= config.CHATTING_WITHIN

    def _read_chatting(self, arrivals: list[Arrival]) -> None:
        """聊天中手机震：读完全部未读并看图，记 read（by=chatting）。"""
        def deliver(text: str) -> None:
            cue = "\n".join(m.text.strip() for m in self.state.unread
                            if m.kind == "message" and _human_cue(m.text))
            self.offer(stamp(arrivals[-1].at, f"手机震了，正看着屏幕，直接看到了：\n{text}"),
                       Level.PLAIN, "buzz", cue=cue)
        self.core.read_for_it(phone.CHATTING, deliver)

    def _resolve(self, arrivals: list[Arrival]) -> list[Arrival]:
        """他改了、删了 Discord 上的一条：原来的样子按编号在档案里找（重启前发的 discord.py 已经不记得了），
        写成一句上下文，之后和一条普通消息一样进未读、震手机。删的那条档案里找不到（不是他发给它的）就不提；
        还没读的：从未读里拿掉（retracts），只说删了一条还没看的，不给原文；和原消息同一批到的，两条都不进。"""
        out = []
        for a in arrivals:
            if a.kind == "delete" and a.platform_id:
                # 同批来的可能只是编辑或后补的链接预览。丢掉它们以后，还得看原信是否已经入档。
                out = [x for x in out if x.platform_id != a.platform_id]
            if a.kind in ("edit", "delete"):
                found = self._original(a.platform_id)
                old = a.context or (found[1] if found else "")
                if a.kind == "edit":
                    context = f"他把之前发的「{old}」改成了这样" if old else "他改了之前发的一条消息，原来写的什么没找到"
                    a = replace(a, kind="message", context=context)
                elif found:
                    unread = [m.seq for m in self.state.unread
                              if self.rec.log.get(m.seq).payload.get("platform_id") == a.platform_id]
                    if unread:
                        a = replace(a, kind="message", text="他删掉了一条我还没看的消息。", context="",
                                    retracts=unread[0] if len(unread) == 1 else unread)
                    else:
                        a = replace(a, kind="message", text="（他删掉了之前发的一条消息）", context=f"删掉的是「{old}」")
                else:
                    continue
            out.append(a)
        return out

    def _original(self, platform_id: str) -> tuple[int, str] | None:
        """档案里这条 Discord 消息最近一次的（编号，文字）：改过就是改过的，文字截到引用的长度；找不到为 None。"""
        if not platform_id:
            return None
        e = next((e for e in self.rec.log.latest(ev.MESSAGE_IN) if e.payload.get("platform_id") == platform_id), None)
        return (e.seq, e.payload["text"][:config.DISCORD_REFERENCE_CHARS]) if e else None

    def _record(self, arrivals: list[Arrival], shutdown: bool = False) -> list[int]:
        """到了的私信、回应、延迟加载的预览记进事件表（进未读）。shutdown：关机前落盘时才记下的。返回各条的编号。"""
        seqs = []
        for a in arrivals:
            payload = {"text": a.text, "sender": "他", "arrived_at": a.at.isoformat()}
            if a.sent_at is not None:
                payload["sent_at"] = a.sent_at.isoformat()
            if a.images:
                payload["images"] = list(a.images)
            if a.voices:
                payload["voices"] = list(a.voices)
            if a.files:
                payload["files"] = list(a.files)
            if a.context:
                payload["context"] = a.context
            if a.reply_to:  # 他引用的那条：档案里找到了就记下编号（只在程序里用，她看到的是引的原文）
                found = self._original(a.reply_to)
                payload |= {"reply_to": a.reply_to} | ({"reply_seq": found[0]} if found else {})
            if a.platform_id:
                payload["platform_id"] = a.platform_id
            if a.retracts:
                payload["retracts"] = a.retracts
            if a.app:
                payload["app"] = a.app
            if a.device:
                payload |= {"via": devices.FACE, "device": a.device, "say_id": a.say_id}
                if a.seen:  # 他说话时那台的画面：存在 images/peek，一天后删、不进备份
                    payload["seen"] = {"file": a.seen["file"], "type": a.seen["type"], "dir": config.PEEK_IMAGES}
                if a.board:  # 同时带来的之前变化大的几张拼的小图（同上）
                    payload["board"] = {"file": a.board["file"], "type": a.board["type"], "dir": config.PEEK_IMAGES}
                if a.around:  # 同时带来的攒着的字、这段时间的声音写成的字（ago 按 arrived_at 往前推）
                    payload["around"] = a.around
                if a.heard:
                    payload["heard"] = True
                if a.more:
                    payload["more"] = True
            if shutdown:
                payload["shutdown"] = True
            kind = {"reaction": ev.REACTION_IN, "media": ev.MEDIA_IN}.get(a.kind, ev.MESSAGE_IN)
            seqs.append(self.rec(kind, payload).seq)
        said = [a.say_id for a in arrivals if a.say_id]
        if said and self.pet is not None:
            self.pet.recorded(said)  # 记下了才回 ack
        return seqs


_SYSTEM_DELETE_NOTICES = ("他删掉了一条我还没看的消息。", "（他删掉了之前发的一条消息）")


def _human_cue(text: str) -> str:
    s = (text or "").strip()
    return "" if not s or s in _SYSTEM_DELETE_NOTICES else s


def _preview_cue(a: Arrival) -> str:
    """锁屏预览只给她看了第一行，cue 也只取第一行，不把她还没看到的后文拿去触发联想；撤回提示不参与。"""
    if a.kind != "message" or a.retracts or not _human_cue(a.text):
        return ""
    return next((ln.strip() for ln in a.text.splitlines() if ln.strip()), "")


def _ago(d) -> str:
    """过了多久，给直觉看、也对她说："30 秒""5 分钟"。"""
    seconds = int(d.total_seconds())
    return f"{seconds // 10 * 10} 秒" if seconds < 60 else f"{seconds // 60} 分钟"
