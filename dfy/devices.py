"""形象的设备与在场（设计文档第 17 节）：几台设备可以同时连着，它一次只在一台上，去哪台由它自己定。

桌宠通道（dfy/pet.py）只上报事实，投进这里的队列（和收件箱共用 wake，叫醒主循环）；事件只由主线程记
（dfy/core/life.py 的 _sense_signals、dfy/organs/face.py）。断线不立刻算走：通道放一条"这台不能去了"，时间定在断线时刻加宽限，
宽限内同一台重连上就撤回。时间按注入的时钟走，测试、回放都只看最后记下的事件。
开着隐私模式的那台对它来说不存在：推给它的话里不提隐私模式，只说断开了。
"""

import threading
from bisect import insort
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import config
from . import events as ev
from .state import PICTURE_WHO, State, app_tag


@dataclass(order=True, frozen=True)
class Signal:
    at: datetime  # 什么时候算数（断线的是断线时刻加宽限）
    # ev.DEVICE / ev.PRESENCE / ev.KNOCK；ev.GIVE 是他那头给什么（画面、麦克风）；ev.SCENE 是通话里送来的一份；
    # SAID 是那台回的"说了"；ev.RELAY 是替客户端问了一次；ev.DOOR 是他在她工具的页面上的操作
    kind: str = field(compare=False)
    device: str = field(compare=False)  # 他的门的是哪个工具
    on: bool = field(compare=False)
    why: str = field(compare=False)  # 同事件里的 why；他的门的是哪种操作，页面发的参数在 detail 的 body
    # 通话里的一份（ev.SCENE）：通道校验过、图存好了的 main / board / notes / sound，或者 refused、bad（dfy/pet.py 的 _scene_detail）
    # DEVICE 连上：speech 那台出得了她的声音，present 是连上时他就在跟前（桌面是他亮"我在"才连上的，手机开着应用就算）
    # GIVE：image（screen / camera / 空）、sound、voice（放不放她的声音）
    # 替客户端问了一次（ev.RELAY）：why 是问的什么，detail 是记进 RELAY 的那些（dfy/relay.py）
    detail: dict = field(default_factory=dict, compare=False)


class Signals:
    """设备和在场的事实先到这里，主线程到点取。通道从别的线程 deliver / cancel_gone。"""

    def __init__(self, wake: threading.Event, signals: list[Signal] | None = None):
        self._items = sorted(signals or [])
        self._lock = threading.Lock()
        self.wake = wake

    def deliver(self, signal: Signal) -> None:
        with self._lock:
            insort(self._items, signal)
        self.wake.set()

    def cancel_gone(self, device: str) -> None:
        """这台在宽限内回来了：撤回还没到点的"这台不能去了"。"""
        with self._lock:
            self._items = [s for s in self._items
                           if not (s.kind == ev.DEVICE and s.device == device and not s.on and s.why == "disconnect")]

    def next_at(self) -> datetime | None:
        with self._lock:
            return self._items[0].at if self._items else None

    def take(self, now: datetime, kind: str | None = None) -> list[Signal]:
        """到点的取走；给了 kind 只取这一种（那台回的"说了"每一圈先取，devices.SAID）。"""
        with self._lock:
            due = [s for s in self._items if s.at <= now and (kind is None or s.kind == kind)]
            self._items = [s for s in self._items if not (s.at <= now and (kind is None or s.kind == kind))]
            return due


def expect_back(signals: Signals, names, now: datetime) -> None:
    """身体刚起来：档案里还能去的设备都从现在起算宽限，连不回来就记断开（连回来、发了 presence 就撤回）。
    没接桌宠通道也要放：不然它一直以为那几台还能去。"""
    for name in names:
        signals.deliver(Signal(now + config.PET_PRESENCE_GRACE, ev.DEVICE, name, False, "disconnect"))


def received(at: datetime) -> str:
    """信号到的时刻（Signal.at）记进事件的写法：ISO、UTC，同 ts 的格式。回放时 replayed 按它把信号放回去。"""
    return at.astimezone(timezone.utc).isoformat()


def replayed(events) -> list[Signal]:
    """回放：记下的设备来去、亮熄信号、敲门、他那头给什么、通话里送来的一份、他在页面上的操作还原成当初到的样子。断线、隐私模式连带熄掉的在场由主线程跟着记，不另喂。
    都按信号自己到的时刻（received）送回：她在想、跑工具时到的几条，主线程下一圈才取、才一起记，按记下的 ts 喂回去
    会晚一圈，同一圈里谁先谁后也会反过来。11-10 以前录的没有 received，按 ts。"""
    out = []
    for e in events:
        p = e.payload
        got = datetime.fromisoformat(p["received"]) if "received" in p else e.ts
        if e.kind == ev.DEVICE:
            out.append(Signal(got, ev.DEVICE, p["name"], p["on"], p["why"],
                              {k: True for k in ("speech", "present") if p.get(k)}))
        elif e.kind == ev.PRESENCE and p.get("why") == "signal":
            out.append(Signal(got, ev.PRESENCE, p["device"], p["on"], "signal"))
        elif e.kind == ev.KNOCK and "result" not in p:
            out.append(Signal(got, ev.KNOCK, p["device"], True, "knock"))
        elif e.kind == ev.GIVE:
            out.append(Signal(got, ev.GIVE, p["device"], True, p["why"],
                              {k: p[k] for k in ("image", "sound", "voice", "computer") if k in p}))
        elif e.kind == ev.SCENE and p.get("why") != "asked" and "received" in p:
            # 通话里那台挑出来送来的一份（why 是 first / changed / refused）；身体要的那几份（心跳）由回放的通道
            # 按记录作答（ReplayPet.look）
            out.append(Signal(got, ev.SCENE, p["device"], True, p["why"],
                              {k: v for k, v in p.items() if k not in ("device", "why", "received")}))
        elif e.kind == ev.RELAY:
            out.append(Signal(got, ev.RELAY, p["device"], True, p["what"],
                              {k: v for k, v in p.items() if k not in ("device", "received")}))
        elif e.kind == ev.DOOR:
            out.append(Signal(got, ev.DOOR, p["tool"], True, p["path"], {"body": p.get("body") or {}}))
    return out


# ---- 说法（只写事实，不附建议）----

def came(device: str) -> str:
    return f"他在「{device}」前了。"


def knocked(device: str) -> str:
    return f"他在「{device}」上敲了敲门。"


def left(device: str) -> str:
    return f"他从「{device}」走开了。"


def lost_here(device: str) -> str:
    return f"「{device}」断开了，回到了自己这边。"


def connected(device: str, present: bool = False) -> str:
    return f"「{device}」连上了，他在那台前。" if present else f"「{device}」连上了。"


def disconnected(device: str) -> str:
    return f"「{device}」断开了。"


def gone(device: str, present: bool, here: bool) -> str:
    """一台断开了（过了宽限，或者开了隐私模式）：他原来在不在那台前、她在不在那台上，合成一句。"""
    was = "，他刚才在那台前" if present else ""
    return f"「{device}」断开了{was}，回到了自己这边。" if here else f"「{device}」断开了{was}。"


IMAGE_SAID = {"screen": "屏幕", "camera": "摄像头"}


def gave(image: str, sound: bool, voice: bool = True, computer: bool = False) -> str:
    """他那头给了什么（面对面时）：画面（屏幕 / 摄像头）、麦克风、电脑里的声音；不放她的声音时也说一句。"""
    shown = f"给了{IMAGE_SAID.get(image, '画面')}" if image else "没给画面"
    return (shown + ("，开着麦克风" if sound else "，没开麦克风") + ("，电脑里放的声音也让我听" if computer else "")
            + ("" if voice else "，不放我的声音，我出声说的只出字"))


def give_changed(device: str, before: tuple[str, bool, bool, bool], after: tuple[str, bool, bool, bool]) -> str:
    """他在那台拨了开关（画面、麦克风、放不放她的声音、电脑里的声音）：变了哪样说哪样。"""
    said = []
    if before[0] != after[0]:
        said.append(f"给了{IMAGE_SAID.get(after[0], '画面')}" if after[0] else "关了画面")
    if before[1] != after[1]:
        said.append("开了麦克风" if after[1] else "关了麦克风")
    if before[2] != after[2]:
        said.append("又放我的声音了" if after[2] else "不放我的声音了，我出声说的只出字")
    if before[3] != after[3]:
        said.append("让我听电脑里放的声音了" if after[3] else "不让我听电脑里的声音了")
    return f"他在「{device}」那边" + "、".join(said) + "。"


def gives(s: State, device: str) -> tuple[str, bool]:
    """他在那台给了什么：（画面 screen / camera / 空，开没开麦克风）。"""
    return next(((g[1], g[2]) for g in s.gives if g[0] == device), ("", False))


def his_end(s: State, device: str) -> tuple[str, bool, bool, bool]:
    """他在那台那头开着什么：（画面，麦克风，放不放她的声音，电脑里的声音给不给听）。"""
    computer = next((g[3] for g in s.gives if g[0] == device and len(g) > 3), False)
    return (*gives(s, device), device not in s.muted, computer)


def face_to_face(s: State) -> bool:
    """面对面：她在一台上，那台连着，他在那台前（桌面亮着"我在"，手机开着应用）。"""
    return s.at is not None and s.at in s.devices and s.at in s.present_at


def quoted(names) -> str:
    return "、".join(f"「{n}」" for n in names)


def situation(s: State) -> str:
    """完整状态里"客户端"那行：它在哪台、他在哪几台前、哪几台连着。从没有过设备就不说。"""
    if not s.devices and s.at is None:
        return ""
    here = f"我在「{s.at}」上" if s.at else "我在自己这边"
    him = f"他在{quoted(s.present_at)}前" if s.present_at else "他不在哪台设备前"
    can = f"连着的设备：{quoted(s.devices)}" if s.devices else "现在没有连着的设备"
    return f"{here}；{him}；{can}"


SAID = "said"  # 那台回的"说了"/"没放"（信号的 kind；detail 是气泡编号 id）：交给待发队列，不是哪个器官的事
FACE = "face"  # 说出口的路（message_out 的 via）：客户端（只有这一条，面对面时才说得出去）
NOTE = "note"  # 旧档案里的纸条（11-07～11-18）：他在电脑前、它不在那台
WATCH = "watch"  # 旧档案里的通话那台（11-14～11-18）：它正通过那台的摄像头看


def history(s: State) -> list[dict]:
    """他按 ↑ 时客户端要的历史（11-07）：状态里最近的私聊（当面、纸条、聊天软件都在一条线上，不含群），
    每句带谁说的（him / her）、走的哪条路、什么时候。它看他发的图那一行是它自己的，不给。"""
    out = []
    for line in s.dialogue:
        if line.who == "他":
            tag = app_tag(line.via) if line.via in config.CHAT_APP_NAMES else ""  # QQ 来的正文带着"（QQ）"
            who, text = "him", line.text.removeprefix(tag)
        elif line.who in ("我", PICTURE_WHO):
            who, text = "her", line.text
        else:
            continue
        out.append({"who": who, "text": text, "via": line.via or config.CHAT_APP, "at": line.ts.isoformat()})
    return out


def heard(device: str, text: str, here: bool, voice: bool = False) -> str:
    """他当面说的一句（第 17 节）：在它所在的那台是当面；别的台它也听得见，照实说它不在那台。
    voice：对着麦克风说的，听写出来的（可能听错）。"""
    where = "" if here else "，我不在那台"
    said = "开口跟我说" if voice else "跟我说"
    return f"他在「{device}」上{said}{where}：「{text}」"
