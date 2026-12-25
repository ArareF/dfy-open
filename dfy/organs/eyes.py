"""眼睛：面对面时他那头过来的画面和声音（图在 docs/新框架/客户端状态.html 的"三条线"）。

面对面有文字、声音、图像三条线，两头各管自己那一头，两头都开着才通。这里管从他那头过来的图像和声音：
他那头给不给由那台的开关定（give：屏幕、摄像头还是不给画面，开没开麦克风）；她那头收不收是她「面对面」里的看、听
（state.see / hear，设一次一直这样）。面对面（她在那台、他在跟前，devices.face_to_face）、她在（做事、歇着）、
她开着看或听，身体就和那台开通话（call，带她那头收什么）；有一样不成就关。开、关、改都在 settle 一处算，不按原因分头写。
开着时那台自己挑：画面变化够大、判成重要才送一份来（主图、之前几张拼的小图、攒着的字、这段时间的声音写成的字，
交接文档 scene 一节）；他对她说的话走他当面说话那条入口（dfy/organs/phone.py）。身体这边不拼图、不判叫不叫她、
不定节奏：一份到了查过、记下，按普通级交给她，图跟着这一条走（dfy/kernel/stimuli.py）；给到她的那一轮回那台一声
"她看到了"（saw，view），那台才送下一份。
心跳时通话开着，向那台要一份当下的（只要画面和声音，攒着的字留给下一份）。
她框出一块（做动作的"框哪"，dfy/tools/devices.py）：要这次通话里看到过那台的画面。
一份里的字是模型替她写的（画面是 Claude Haiku 或 DeepSeek flash，声音是 Gemini；经客户端转来），可能有错，
也是外来内容：整份过一次遮挡。
"""

import logging
from datetime import datetime, timedelta

from .. import config, devices
from .. import events as ev
from ..core import feel as feelmod
from ..kernel.stimuli import Level
from ..outbox import SendError
from ..speech import stamp
from ..tools import frames as frametools
from . import Organ

log = logging.getLogger(__name__)

# 那台没给的原因（config.PET_REFUSED，交接文档 scene 一节）
REFUSED_SAID = {"off": "他关着那边的开关", "blocked": "他前台的程序不给看",
                "absent": "他没亮着信号", "failed": "那边没拍成"}
_SOURCE = "通话那边写成的字"  # 过遮挡时的来源
_VEILED = "这一段读着不对劲，没细看。"


class Sight(Organ):
    name = "眼睛"

    def __init__(self, core):
        super().__init__(core)
        self._seen = False  # 这次通话、这一段会话里她看到过那台的画面（框出一块要它）
        self._awaiting_saw: dict[int, tuple[str, str | None]] = {}  # 队列条目编号 → 那台和这份画面的编号

    def reset(self) -> None:
        self._seen = False  # 新的一段会话：之前的画面不在她眼前了

    def boot(self) -> None:
        """上次关机时开着通话：客户端重连后不会再送，记成停了（面对面时 settle 再开）。
        旧档案里还开着的窥屏、看摄像头同样记成停了。"""
        s = self.state
        self._seen = False
        if s.peeking is not None:
            self.rec(ev.PEEK, {"device": s.peeking, "on": False, "why": "restart"})
        if s.watching is not None:
            self.rec(ev.WATCH, {"device": s.watching, "on": False, "why": "restart"})
        if s.call is not None:
            self.rec(ev.CALL, {"device": s.call, "on": False, "why": "restart"})

    def signal(self, now: datetime, sig) -> bool:
        if sig.kind == ev.SCENE:
            self._scene(now, sig)
        elif sig.kind == ev.GIVE:
            self._give(now, sig)
        elif sig.kind == ev.RELAY:  # 替客户端问了一次（dfy/relay.py）：答案已经回给客户端了，这里只记下
            self.rec(ev.RELAY, {"device": sig.device, "received": devices.received(sig.at)} | sig.detail)
        else:
            return False
        return True

    def tools(self) -> tuple:
        """接了桌宠通道才有：翻他给她看过的画面（放进工作室的那一样要接了工作室，dfy/core/life.py 的 _studio_tools）。"""
        return (frametools.REVIEW,) if self.pet is not None else ()

    # ---- 通话 ----

    @property
    def writes(self) -> bool:
        """接了替客户端判画面、写字的那一层（Gemini）：没有就开不了通话（看、听都不行）。"""
        return self.pet is not None and self.pet.writes

    def _want(self) -> tuple[str, bool, bool, tuple[int, int]] | None:
        """通话该是什么样：面对面、她在、她开着看或听，就和她所在的那台开着，带她那头收什么、她的专注度换成的节奏；
        不然是 None。"""
        s = self.state
        pace = config.FACE_FOCUS.get(s.focus, config.FACE_FOCUS[config.FACE_FOCUS_DEFAULT])
        low = feelmod.body_state(s.feel).low_level
        m = config.BODY_PACE_MULT.get(low, 1.0)
        pace = (int(round(pace[0] * m)), int(round(pace[1] * m)))
        return ((s.at, s.see, s.hear, pace) if self.writes and (s.see or s.hear) and devices.face_to_face(s)
                and self.here() else None)

    def settle(self, now: datetime) -> None:
        """通话和该是的样子不一样就改（记 call，告诉那台）。她改了「面对面」、走了来了、他走了来了、睡下了、那台断了，
        都走这里。"""
        s = self.state
        want = self._want()
        have = (s.call, s.call_see, s.call_hear, s.call_pace) if s.call is not None else None
        if want == have:
            return
        if want is None:
            self.rec(ev.CALL, {"device": s.call, "on": False})
            if self.pet is not None:
                self.pet.call(None)
        else:
            self.rec(ev.CALL, {"device": want[0], "on": True, "see": want[1], "hear": want[2], "pace": list(want[3])})
            self.pet.call(*want)
        if want is None or have is None or want[0] != have[0] or not want[1]:
            self._seen = False

    def can_point(self) -> str:
        """她能不能框出一块：能是空串，不能是原因。"""
        s = self.state
        if s.call is None or s.call != s.at:
            return "没在看他给的画面，要面对面、开着看才行"
        if not s.call_see or not self._seen:
            return "这次还没看到他那边的画面"
        return ""

    def _scene(self, now: datetime, sig) -> None:
        """通话里那台挑出来的一份：还开着和这台的通话才要（信号排在队列里时她走了、睡下了、他走开了，迟到的不要）。
        记下来，按普通级交给她，图跟着这一条。那边没给看、坏了照实说一句，不叫她。"""
        d, got = sig.device, sig.detail
        want = self._want()
        if self.state.call != d or want is None or want[0] != d:
            # 不是这台的通话，或者她刚睡下、走开、他刚走开、通话还没来得及停：这一份不要，也不在这儿记停
            # （这一份没记，回放不会喂回来；停留给这一圈末尾的 settle，原跑和回放记在同一个地方）
            return
        payload = {"device": d, "why": sig.why, "received": devices.received(sig.at)} | got
        self.rec(ev.SCENE, payload)
        scene_id = got.get("id")
        if "refused" in got:
            self.tell(now, f"「{d}」那边这会儿没给看：{REFUSED_SAID.get(got['refused'], REFUSED_SAID['failed'])}。",
                      wakes=False)
            self.pet.saw(d, scene_id)  # 这一份没有要等她看的：当场让那台接着送
        elif "bad" in got:
            self.tell(now, f"「{d}」那边送来的一份坏了（{got['bad']}），没看成。", wakes=False)
            self.pet.saw(d, scene_id)
        else:
            head = {"first": f"「{d}」那边开始给我看、给我听了", "due": f"「{d}」那边一阵没送新的，到点送来一份"}.get(
                sig.why, f"「{d}」那边有了变化")
            text, pics = self._told(sig.at, d, payload, head)
            if self.offer(stamp(now, text), Level.PLAIN, "scene", images=pics):
                self._awaiting_saw[self.state.pending[-1].id] = (d, scene_id)
            self._seen = self._seen or "main" in payload

    def view(self, now: datetime, taken=()) -> None:
        """按这一轮实际给她的先后取回执，回正在通话的那台最新一份的编号。"""
        latest = None
        for item in taken:
            receipt = self._awaiting_saw.pop(item.id, None)
            if receipt is not None and receipt[0] == self.state.call:
                latest = receipt
        if latest is not None:
            self.pet.saw(*latest)

    def _told(self, at: datetime, device: str, p: dict, head: str, notes: bool = True) -> tuple[str, list[dict]]:
        """一份写成给她的话和跟着的图：先说是哪台、为什么送，再说图是什么，攒着的字、这段时间的声音各一段。
        at 是收到的时刻：字的时刻按它往前推（不信客户端的钟）。字整份过一次遮挡。notes=False：心跳要的，不带攒着的字。"""
        pics = [{k: p[part][k] for k in ("file", "type")} | {"dir": config.PEEK_IMAGES}
                for part in ("main", "board") if part in p]
        image = devices.gives(self.state, device)[0]
        if pics:
            lines = [f"{head}，现在是{devices.IMAGE_SAID.get(image, '画面')}："]
        elif "refused" in p:  # 画面那一路没拍成，声音那一路照样有
            lines = [f"{head}，这次没有画面：{REFUSED_SAID.get(p['refused'], REFUSED_SAID['failed'])}。"]
        elif self.state.call_see:
            lines = [f"{head}，" + ("这次没有画面。" if image else "他那边没给画面。")]
        else:
            lines = [f"{head}："]
        lines += self.around(at, p.get("notes", ()) if notes else (), p.get("sound", ()))
        if not pics and not p.get("sound"):
            lines.append("这段时间没听到什么。")
        if p.get("board_bad"):
            lines.append(f"之前变化大的那几张拼成的小图坏了（{p['board_bad']}），这次没带。")
        missed = _missed(p.get("missed") or {})
        if missed:
            lines.append(f"另外，这段时间{missed}。")
        return "\n".join(lines), pics

    def around(self, at: datetime, notes, sound) -> list[str]:
        """攒着的字、这段时间的声音写成的字各写成一段（一份里的，或者他说话时那台一起带来的，dfy/organs/phone.py）。
        at 是收到的时刻：字的时刻按它往前推（不信客户端的钟）。字整份过一次遮挡。都没有是空的。"""
        said = [(x["ago"], x["text"]) for x in notes]
        heard = [(x["ago"], _sound(x)) for x in sound]
        if not said and not heard:
            return []
        veiled = self.senses.hidden(_SOURCE, "", "\n".join(t for _, t in said + heard))[0]
        lines = []
        if said:
            lines.append("这之前没来得及看的画面：" + (_VEILED if veiled else "")
                         + ("" if veiled else "".join(f"\n{_clock(at, ago)} {t}" for ago, t in said)))
        if heard:
            lines.append("这段时间听到的：" + (_VEILED if veiled else "")
                         + ("" if veiled else "".join(f"\n{_clock(at, ago)} {t}" for ago, t in heard)))
        return lines

    # ---- 心跳 ----

    def snapshot(self) -> tuple[str, list[dict]]:
        """心跳时通话开着：向那台要一份当下的（只要画面和声音，攒着的字留给下一份），放进完整状态里"眼睛耳朵这会儿的"
        那一格。没开、没拿到就是空的。回放时通道按记下的作答。"""
        s = self.state
        if s.call is None or self.pet is None:
            return "", []
        device = s.call
        try:
            got = self.pet.look(device, notes=False)
        except SendError as e:
            self.rec(ev.SCENE, {"device": device, "why": "asked", "error": str(e)})
            return "", []
        at = self.rec(ev.SCENE, {"device": device, "why": "asked"} | got).ts  # 交回来、记下的那一刻
        if "bad" in got or ("refused" in got and not got.get("sound") and not got.get("missed")):
            return "", []  # 没拍成、也没有声音写成的字、没报漏了什么：这一格空着
        self._seen = self._seen or "main" in got
        # 字的时刻按记下的那一刻往前推（回放一样）
        return self._told(at, device, got, f"「{device}」那边这会儿", notes=False)

    # ---- 他那头给什么 ----

    def _give(self, now: datetime, sig) -> None:
        """他那头给什么（give：画面、麦克风、放不放她的声音、电脑里的声音）：和状态比，变了才记。他在她所在的那台拨了开关（不是连上时
        就这样）告诉她：多给了什么叫她（他想给她看、给她听），收回去的跟着下一条给。他换了画面（屏幕换摄像头、收回去），
        她之前看到的那张就对不上了，框不了。"""
        s, d = self.state, sig.device
        before = devices.his_end(s, d)
        after = (sig.detail.get("image") or "", bool(sig.detail.get("sound")),
                 sig.detail.get("voice", True) is not False, bool(sig.detail.get("computer")))
        if before == after:
            return
        self.rec(ev.GIVE, {"device": d, "image": after[0], "sound": after[1], "voice": after[2]}
                 | ({"computer": True} if after[3] else {}) | {"why": sig.why, "received": devices.received(sig.at)})
        if before[0] != after[0] and d == s.call:
            self._seen = False
        if sig.why == "switch" and d == s.at:
            more = ((after[0] and after[0] != before[0]) or (after[1] and not before[1]) or (after[2] and not before[2])
                    or (after[3] and not before[3]))
            self.tell(now, devices.give_changed(d, before, after), wakes=bool(more))


def _missed(m: dict) -> str:
    """那台报的这段时间漏了的（丢了、没写成、没给看）写成一句；都没有是空串。"""
    parts = [f"有 {m['dropped']} 段没来得及送就丢了" if m.get("dropped") else "",
             f"有 {m['unwritten']} 段没写成字" if m.get("unwritten") else "",
             f"那边有 {m['refused']} 次没给看" if m.get("refused") else ""]
    return "、".join(x for x in parts if x)


SOUND_FROM = {"room": "他那边", "computer": "电脑里"}  # 一段声音是哪一路录的，写在那一行开头（11-26）


def _sound(x: dict) -> str:
    """一段声音写成的字：有人说话是「听写」，后面跟听起来怎样；知道是哪一路录的，开头说是他那边还是电脑里。"""
    where = SOUND_FROM.get(x.get("from", ""), "")
    said = f"{where}有人说：「{x['text']}」" if x.get("text") else ""
    sound = f"{'' if said else where}听起来：{x['sound']}" if x.get("sound") else ""
    return "；".join(t for t in (said, sound) if t)


def _clock(at: datetime, ago: int) -> str:
    return "[" + (at - timedelta(seconds=ago)).astimezone(config.LIFE_TZ).strftime("%H:%M:%S") + "]"
