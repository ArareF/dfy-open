"""当面：桌宠那几台设备（第 17 节）。

通道是 dfy/pet.py，设备来去的说法在 dfy/devices.py，她的工具（go_to、pose；看、听是「面对面」里的，在眼睛那边）
在 dfy/tools/devices.py。去哪台、什么时候去她自己定（11-19）：他到了哪台前、在哪台打字、敲门，这里只告诉她。
这里管：设备连上、断开，他到面前、走开，敲门；她在哪台（place）、摆样子（pose）、框出一块（point）；说话时的表情小动作（dress，小脑）
和当面的第一下反应（react，JEV 反射，不经过她）。各台能做哪些动作由那头自己声明（pet_actions），一段会话里不变。
他当面说的话走收件箱，和私信一起收（dfy/organs/phone.py 的 hear）。
"""

from datetime import datetime, timedelta

from .. import config, devices
from .. import events as ev
from ..core import feel as feelmod
from ..core.presence import Doing
from ..kernel.stimuli import Level
from ..speech import stamp
from ..tools import devices as devicetools
from . import Organ


KNOCK = "knock:"  # 敲门那条刺激的 kind：后面跟敲的是哪台（她看到了哪台的敲门，这一轮做完回那台）


def knock_woke(log, f: feelmod.Feel, now: datetime) -> bool:
    """这一觉期间是否被连续敲门吵醒（从事件表里敲门事件的 received 算，保证回放确定）。
    昏睡（f.forced）且还没睡满大睡时长（FEEL_BIG_SLEEP_MINUTES）时敲不醒。"""
    if f.mode != feelmod.SLEEP or f.mode_since is None:
        return False
    # 昏睡期间已经回过“睡着了”的敲门，不能在保护期结束时补算。
    since = f.mode_since
    if f.forced:
        since += timedelta(minutes=config.FEEL_BIG_SLEEP_MINUTES)
    if now < since:
        return False
    # 最新一下离现在不超过一个窗口，其余几下离最新一下也不超过一个窗口。
    since = max(since, now - 2 * config.KNOCK_WAKE_WINDOW)
    times: list[datetime] = []
    for e in log.latest(ev.KNOCK):
        if e.ts < since:
            break
        got = e.payload.get("received")
        if not got:
            continue
        at = datetime.fromisoformat(got)
        if at >= since:
            times.append(at)
    if len(times) < config.KNOCK_WAKE_COUNT:
        return False
    times.sort(reverse=True)
    newest = times[0]
    return (now - newest <= config.KNOCK_WAKE_WINDOW
            and newest - times[config.KNOCK_WAKE_COUNT - 1] <= config.KNOCK_WAKE_WINDOW)


class FaceToFace(Organ):
    name = "当面"

    def __init__(self, core):
        super().__init__(core)
        self._actions: dict[str, dict] = {}  # 这一段会话认的各台动作清单（会话开始时定，记 pet_actions）
        self._posed_until: datetime | None = None  # 它摆的样子到这之前，JEV 的两层不盖掉

    def tools(self) -> tuple:
        """接了桌宠通道才有：去哪台、摆样子。"""
        return devicetools.FACE_TOOLS if self.pet is not None else ()

    def reset(self) -> None:
        self._knocks: list[str] = []  # 敲了门、还没推给它的那几台
        self._answering: list[str] = []  # 这一轮推给它的敲门：这一轮做完按结果回给那几台

    def boot(self) -> None:
        listed = self.rec.log.last_of(ev.PET_ACTIONS)
        self._actions = dict(listed.payload["devices"]) if listed else {}

    def session(self) -> None:
        """新的一段会话：各台的动作清单这一段里不变（同插件清单）；没连着的那台沿用最近一次的。"""
        if self.pet is not None:
            self._actions = self._actions | self.pet.actions()
            self.rec(ev.PET_ACTIONS, {"devices": self._actions})

    def signal(self, now: datetime, sig) -> bool:
        """通道报来的设备来去、亮熄信号：和状态比，变了才记。一台不能去了，他在那台的在场一并熄掉，
        它在那台就回到自己这边。推给它的只写事实，不提隐私模式（那台对它来说只是断开了）。
        信号自己的时刻（sig.at：通道收到的时刻，断线的是断线时刻加宽限）记进事件的 received，回放时信号按它到
        （devices.replayed）：她在想、跑工具时到的几条要等主线程下一圈才一起记，ts 几乎一样，排不出先后。
        跟着记下的（断线连带熄掉的在场）不另记，回放时也是跟着记的。"""
        s, d = self.state, sig.device
        got = devices.received(sig.at)
        if sig.kind == ev.DEVICE and sig.on:
            speech = bool(sig.detail.get("speech"))
            present = bool(sig.detail.get("present")) and d not in s.present_at
            if d not in s.devices or speech != (d in s.speakers):
                # speech：那台 hello 里说了能出她的话（出得了声），记进档案，说话时看它；
                # 宽限内重连、换了说法的也再记一条（不再告诉她连上了）
                self.rec(ev.DEVICE, {"name": d, "on": True, "why": sig.why, "received": got}
                         | ({"speech": True} if speech else {}) | ({"present": True} if present else {}))
                if present:  # 桌面那台是他亮"我在"才连上的：他在跟前一起记，合成一句（后面那条 presence 就没变化了）
                    self.rec(ev.PRESENCE, {"device": d, "on": True, "why": "connect"})
                if d not in s.devices:
                    self._updown(now, devices.connected(d, present), kind="came" if present else "")
                elif present:  # 宽限内连回来（说法变了才再记一条），他又亮了"我在"
                    if d == s.at:
                        self.react("他到你面前了")
                    self.tell(now, devices.came(d), wakes=True, kind="came")
        elif sig.kind == ev.DEVICE:
            if d not in s.devices:
                return True
            self.rec(ev.DEVICE, {"name": d, "on": False, "why": sig.why, "received": got})
            present, here = d in s.present_at, s.at == d
            if present:
                self.rec(ev.PRESENCE, {"device": d, "on": False, "why": sig.why})
            if here:
                self.rec(ev.MOVE, {"to": None, "why": "gone"})
                self.place(None)
            self._updown(now, devices.gone(d, present, here))  # 一件事说一句：不拆成"他走开了""断开了"两轮
        elif sig.kind == ev.KNOCK:
            self._knock(now, d, got)
        elif sig.kind == ev.PRESENCE:
            if d in s.devices and (d in s.present_at) != sig.on:
                self.rec(ev.PRESENCE, {"device": d, "on": sig.on, "why": sig.why, "received": got})
                if d == s.at:
                    self.react("他到你面前了" if sig.on else "他从你面前走开了")
                self.tell(now, devices.came(d) if sig.on else devices.left(d), wakes=True,
                          kind="came" if sig.on else "")
        else:
            return False
        return True

    def _updown(self, now: datetime, text: str, kind: str = "") -> None:
        """客户端上线、下线：她在（做事、歇着）就按普通级当场告诉她；睡着、整理、病着时不排队，
        醒来的完整状态里照实写着现在连着哪几台。"""
        if self.here():
            self.tell(now, text, wakes=True, kind=kind)

    def view(self, now: datetime, taken=()) -> None:
        """她要想一轮了：这一轮真给到她的敲门（一轮只给一件有事的，排在后面的还等着），这一轮做完按结果回给那几台
        （turn_done）。"""
        seen = {x.kind.removeprefix(KNOCK) for x in taken if x.kind.startswith(KNOCK)}
        self._answering += [d for d in self._knocks if d in seen]
        self._knocks = [d for d in self._knocks if d not in seen]

    def dress(self, text: str, *, voiced: bool = False) -> dict | None:
        """这一段要当面说：问小脑说这句时带什么表情、小动作，语音模式下顺带判语气（这一段真发出去前问）。
        不当面说不问；刚摆了样子时不问表情和小动作，但出声说仍要判语气。"""
        s, now = self.state, self.clock.now()
        if s.at is None:
            return None
        posed = self._posed_until is not None and now < self._posed_until
        if posed and not voiced:
            return None
        actions = {} if posed else self._actions.get(s.at, {})
        heard = next((line.text for line in reversed(s.dialogue) if line.who == "他"), "")
        feel = feelmod.state_brief(feelmod.advance(s.feel, now)) if s.feel.on else ""
        return self.senses.body_language(text, heard, self.core.label(s.activity) if s.activity else "",
                                         actions, voiced=voiced, feel=feel)

    def react(self, what: str) -> None:
        """当面的第一下反应（JEV 反射）：他在它所在的那台当面说话、亮信号、走开的那一刻，在它想好怎么回之前。
        不进会话；它刚摆了样子就不动。"""
        s, now = self.state, self.clock.now()
        if self.pet is None or s.at is None or not self.here():
            return
        if self._posed_until is not None and now < self._posed_until:
            return
        chosen = self.senses.reaction(what, self._actions.get(s.at, {}).get("reaction", []))
        if chosen is not None:
            self.pet.react(chosen)

    def _knock(self, now: datetime, device: str, received: str) -> None:
        """他在某台敲门（11-07）：作为普通的事推给它（歇着也叫起来），它看到后第一轮做完按结果回给那台；
        睡着时 KNOCK_WAKE_WINDOW 内连敲 KNOCK_WAKE_COUNT 次才吵醒（昏睡未满大睡时长仍敲不醒），未达阈值当场回"睡着了"；
        睡满大睡时长被吵醒先走大睡整理，当场回"在歇"；病着不叫醒回"睡着了"；整理时攒着回"在歇"。它已经在那台就算来了。received 是信号到的时刻（devices.received）。"""
        s = self.state
        if device not in s.devices:
            return
        self.rec(ev.KNOCK, {"device": device, "received": received})
        if s.at == device:
            return self._knock_done(device, "came")
        kind = KNOCK + device
        dup = [x.id for x in s.pending if x.held and x.kind == kind]
        if dup:
            self.queue.drop(dup, "replaced")
        doing = self.core.doing()
        tidying = doing is Doing.TIDY
        if not self.offer(stamp(now, devices.knocked(device)), Level.PLAIN, kind):
            if doing is Doing.SLEEP and knock_woke(self.rec.log, s.feel, now):
                slept = now - s.feel.mode_since if s.feel.mode_since else timedelta(0)
                if slept >= timedelta(minutes=config.FEEL_BIG_SLEEP_MINUTES):
                    return self._knock_done(device, "resting")
                if device not in self._knocks:
                    self._knocks.append(device)
                return
            return self._knock_done(device, "asleep")
        if tidying:
            return self._knock_done(device, "resting")
        if device not in self._knocks:
            self._knocks.append(device)

    def _knock_done(self, device: str, result: str) -> None:
        self.rec(ev.KNOCK, {"device": device, "result": result})
        if self.pet is not None:
            self.pet.knock_result(device, result)

    def turn_done(self, said: bool) -> None:
        """看到敲门的那一轮做完了（工具跑完，或停在 rest 上）：去了那台是来了，说了话是没来但说了，不然是没来。"""
        for device in self._answering:
            came = self.state.at == device
            self._knock_done(device, "came" if came else "said" if said else "stayed")
        self._answering = []

    def poses(self, device: str) -> list[dict] | None:
        """那台这一段会话认的有意动作（pose 类）；这一段还不认识那台为 None。"""
        acts = self._actions.get(device)
        return None if acts is None else list(acts.get("pose", []))

    def pose(self, action: str, seconds: int) -> None:
        """在它所在的那台做一个动作（pose 工具调）；送不到抛 SendError。做了以后 PET_POSE_HOLD 内 JEV 不盖掉它。"""
        self.pet.pose(action, seconds)
        self._posed_until = self.clock.now() + max(config.PET_POSE_HOLD, timedelta(seconds=seconds))

    def point(self, box: list[float], seconds: int) -> None:
        """在它所在的那台框出一块（pose 工具的 box 调）；送不到抛 SendError。"""
        self.pet.point(box, seconds)

    def place(self, device: str | None) -> None:
        """它到了哪台（None 回自己那边）：让通道告诉各台客户端。move 由调用方记。"""
        if self.pet is not None:
            self.pet.place(device)
        self.core.outbox.show_typing()
