"""形象的设备与在场、说话的出口（设计文档第 17 节）：桌宠通道（dfy/pet.py）报事实，主循环
（dfy/core/life.py）记事件、推刺激。去哪台她自己定（「面对面」的 at）：他到了哪台前、在哪台打字、敲门，身体只告诉她。
客户端只管面对面：她在那台、他在跟前，正文才当面说出去、动作才做；不面对面照实说没说出去，不改走 Discord
（她要找他自己用「聊天·说」）。手机开着应用就算他在跟前。不出网（通道只连本机）。"""

import base64
import io
import json
import struct
import zlib
from contextlib import ExitStack
from datetime import datetime, timedelta
import httpx
import pytest
from PIL import Image
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from dfy import config
from dfy import events as ev
from dfy.core import hand
from dfy.core.life import Core
from dfy.clock import SimClock
from dfy.__main__ import said_ids
from dfy.devices import Signal, Signals, received, situation
from dfy.events import EventLog
from dfy.inbox import Arrival, Inbox
from dfy.llm import Claude, DeepSeek, Jev
from dfy.look import Eyes
from dfy.tools import external
from dfy.outbox import AWAY, NO_CLIENT, SendError
from dfy import pet as petmod
from dfy.pet import PetChannel, check_hello
from dfy.recorder import Recorder
from dfy.replay import replay
from dfy.perception import JevPerceiver
from dfy.simworld import FakeWorld, echoes, fake_completion, local
from dfy.state import fold
from dfy.tools import devices as devicetools

from .conftest import DAY

PC, PHONE = "书房电脑", "手机"
TOKEN = "test-token"
ACTIONS = {"expression": [{"name": "平常"}, {"name": "开心"}], "motion": [{"name": "点头"}],
           "reaction": [{"name": "抬头"}], "pose": [{"name": "指屏幕", "about": "用手指着他屏幕上的某处"}]}


POSES = "这台能做的动作（move 填 action）：「指屏幕」用手指着他屏幕上的某处。"
LONE = chr(0xD800)  # 孤立的代理字符：json.loads 放得过，写 sqlite 时抛 UnicodeEncodeError
QUIET = ("", [])  # 没话说：正文空着、什么都不调（这一轮就是歇着）
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16


def hello(device=PC, **over):
    return {"type": "hello", "version": 2, "device": device, "actions": ACTIONS} | over


def at(hhmm):
    return local(DAY, hhmm)


def device(hhmm, name, on, why=None):
    return Signal(at(hhmm), ev.DEVICE, name, on, why or ("connect" if on else "disconnect"))


def presence(hhmm, name, on):
    return Signal(at(hhmm), ev.PRESENCE, name, on, "signal")


_logs: list[EventLog] = []


@pytest.fixture(autouse=True)
def _close_logs():
    yield
    while _logs:
        _logs.pop().close()


def results(events, name=None):
    return [e for e in events if e.kind == ev.TOOL_RESULT and (name is None or e.payload["name"] == name)]


class Script:
    """她的会话按脚本回：一轮一个 (正文, [(她手上的哪样, 参数)])，记下每次请求体。
    用完了是安静的一轮（正文空着、什么都不调，这一轮就是歇着）。"""

    def __init__(self, turns):
        self.turns = list(turns)
        self.bodies = []
        self.n = 0

    def __call__(self, request):
        self.bodies.append(json.loads(request.content))
        content, calls = self.turns.pop(0) if self.turns else QUIET
        tool_calls = []
        for name, args in calls:
            self.n += 1
            tool_calls.append({"id": f"c{self.n}", "type": "function",
                               "function": {"name": name, "arguments": json.dumps(args)}})
        msg = {"role": "assistant", "content": content, "reasoning_content": "嗯。"}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        return fake_completion(msg, {"prompt_tokens": 100, "prompt_cache_hit_tokens": 0,
                                     "prompt_cache_miss_tokens": 100, "completion_tokens": 10})


class FakePet:
    """记下它到了哪台、当面说了什么、"正在说"亮灭；broken 时气泡发不出去。"""

    def __init__(self, broken="", scene=None, echo=None):
        self.echo = echo  # 气泡放完回"说了"（simworld.echoes）；None 就一直不回
        self.writes = True  # 当作接了替客户端判画面、写字的那一层（Gemini）
        self.hushes = []  # 叫哪台停过
        self.ids = []  # 每条气泡的编号
        self.placed, self.bubbles, self.typings, self.looks, self.notes = [], [], [], [], []
        self.knocks, self.calls, self.asked = [], [], []  # 通话开关（设备、收不收画面、收不收声音）；要过的几份（设备）
        self.saws = []  # 回过几声"她看到那一份了"（哪台、那份的编号）
        self.paces = []  # 每次开关通话带的节奏（专注度换成的两个秒数）
        self.points = []  # 框出的几块（框、几秒）
        self.voices = []  # 每条气泡带的念好的声音（没带是 None）
        self.muted = []  # 每条气泡标没标：本来要念、他关了她的声音
        self.poses, self.reactions, self.states, self.acked = [], [], [], []
        self.declared = {PC: ACTIONS}  # 连着的几台声明的动作
        self.broken = broken
        self.scene = scene  # 要一份（look）时回什么：dict（同通道的 _scene_detail），或者 SendError；None 是没拍成

    def look(self, device, notes=True):
        self.asked.append((device,) if notes else (device, "no notes"))
        if isinstance(self.scene, Exception):
            raise self.scene
        return self.scene if self.scene is not None else {"refused": "failed"}

    def call(self, device, see=False, hear=False, pace=None):
        self.calls.append((device, see, hear) if device is not None else (None,))
        self.paces.append(pace)

    def saw(self, device, scene_id=None):
        self.saws.append((device, scene_id))

    def actions(self):
        return dict(self.declared)

    def pose(self, action, seconds):
        if self.broken:
            raise SendError(self.broken)
        self.poses.append((action, seconds))

    def point(self, box, seconds):
        if self.broken:
            raise SendError(self.broken)
        self.points.append((list(box), seconds))

    def react(self, action):
        self.reactions.append(action)

    def recorded(self, say_ids):
        self.acked += say_ids

    def state(self, awake, activity, voice=False, scene=""):
        if not self.states or self.states[-1] != (awake, activity):
            self.states.append((awake, activity))
        self.voice = voice
        self.room = scene  # 她不在那台时画成屋里的哪种样子

    def place(self, device):
        self.placed.append(device)

    def bubble(self, text, image=None, look=None, voice=None, id=None, muted=False):
        if self.broken:
            raise SendError(self.broken)
        self.bubbles.append(text)
        self.muted.append(muted)
        self.looks.append(look)
        self.voices.append(voice)
        self.ids.append(id)
        if id is not None and self.echo is not None:
            self.echo(id)

    def hush(self, device):
        self.hushes.append(device)

    def knock_result(self, device, result):
        self.knocks.append((device, result))

    def typing(self, on):
        self.typings.append(on)


class Body:
    """模拟时钟上的身体（Core），按脚本一轮一轮地回；pet 记下她在哪台、当面说了什么。
    declared：开机（开第一段会话）时各台声明的动作，不给就是书房电脑那份。"""

    def __init__(self, turns, signals=(), *, start="10:00", pet=True, log=None, messages=(), broken="",
                 images_dir=None, claude=None, declared=None, voice=None, echo=True, scene=None):
        self.clock = SimClock(at(start))
        self.log = log or EventLog(":memory:")
        _logs.append(self.log)
        rec = Recorder(self.log, self.clock)
        self.script = Script(turns)
        # messages：（几点，说什么）经 Discord；（几点，说什么，哪台）当面说的；当面说的还可以带
        # （几点，说什么，哪台，{"heard": True 对着麦克风说的, "seen": 那台当时的画面}）
        inbox = Inbox([Arrival(m[0] if isinstance(m[0], datetime) else at(m[0]), m[1], device=m[2] if len(m) > 2 else "",
                               say_id=f"s-{k}" if len(m) > 2 else "", **(m[3] if len(m) > 3 else {}))
                       for k, m in enumerate(messages)])
        # echo：那台放完就回"说了"；False 就一直不回，要的回声由测试排进 signals（气泡编号从 1 数）
        sig = Signals(inbox.wake, list(signals))
        self.pet = FakePet(broken, scene, echo=echoes(sig, self.clock, PC) if echo else None)
        if declared is not None:
            self.pet.declared = declared
        self.placed = self.pet.placed
        # 她的会话按脚本回；JEV（判断接口、直觉）用模拟世界的假规则：回放时也一样有 JEV。
        # claude：给了就接上 Claude（看图，同 wiring 里 DFY_ASSIST 是 Claude），它的请求交给这个函数作答
        jev = FakeWorld(self.clock).transport()

        def route(r):
            if str(r.url) == config.JEV_URL:
                return jev.handle_request(r)
            return claude(r) if str(r.url) == config.ANTHROPIC_URL else self.script(r)

        mock = httpx.MockTransport(route)
        ds = DeepSeek("k", self.clock, rec.model_call, mock)
        eyes = Eyes(ds, images_dir or config.IMAGES_DIR, Claude("k", rec.model_call, mock)) if claude else None
        self.core = Core(rec, ds, perceiver=JevPerceiver(Jev("k", rec.model_call, mock)),
                           inbox=inbox, persona=lambda: "我是它。", signals=sig,
                           pet=self.pet if pet else None, eyes=eyes,
                           voice=voice,  # 念的服务：给了就接上，测试里是假的
                           **({"images_dir": images_dir} if images_dir else {}))
        self.core.boot()

    def run(self, until):
        self.core.run_until(at(until))
        return self

    def events(self, *kinds):
        return [e for e in self.log.all() if not kinds or e.kind in kinds]

    def stimuli(self):
        return "\n".join(e.payload["text"] for e in self.events(ev.STIMULUS))

    def told(self):
        """推给它的一切：刺激、工具结果、还攒着没给的回执（回执跟着哪一个走都算）。"""
        return "\n".join([self.stimuli(), *(e.payload["content"] for e in results(self.events())), *self.core._q.notes()])

    def out(self):
        """说出去的每一条：（话，走的路，没说出去的原因）。"""
        return [(e.payload["text"], e.payload.get("via"), e.payload.get("failed")) for e in self.events(ev.MESSAGE_OUT)]


# ---- hello 的校验 ----

def test_a_good_hello_passes():
    assert check_hello(hello()) is None


@pytest.mark.parametrize("over, why", [
    ({"version": 1}, "version"),  # 第 1 版的客户端照实拒
    ({"device": ""}, "device"),
    ({"device": " 电脑"}, "device"),
    ({"device": "电" * (config.PET_DEVICE_NAME_MAX + 1)}, "最多"),
    ({"actions": ACTIONS | {"expression": [{"name": n} for n in "平常 一 二 三 四 五".split()]}}, "expression 超过"),
    ({"actions": ACTIONS | {"expression": [{"name": "开心"}]}}, "平常"),
    ({"actions": ACTIONS | {"pose": [{"name": "躲起来"}]}}, "about"),
    ({"actions": ACTIONS | {"motion": [{"name": "点头"}, {"name": "点头"}]}}, "重名"),
    ({"actions": ACTIONS | {"pose": [{"name": "抬头", "about": "抬起头"}]}}, "reaction 和 pose 不能重名：抬头"),
    ({"actions": ACTIONS | {"dance": []}}, "不认识"),
    ({"actions": []}, "actions"),
])
def test_a_bad_hello_says_why(over, why):
    assert why in check_hello(hello(**over))


def test_pose_can_have_more_than_five():
    poses = [{"name": f"动作{i}", "about": "一个动作"} for i in range(8)]
    assert check_hello(hello(actions=ACTIONS | {"pose": poses})) is None


# ---- 主循环：记事件、推刺激 ----

GO = ("", [("face", {"at": PC})])  # 她用手上的「面对面」去书房电脑（去哪台她自己定，11-19）
GO_PHONE = ("", [("face", {"at": PHONE})])
# 「面对面」两头各开着什么（Core._face_line）：面对面时、不面对面时（默认文字、不看、不听）
FACE_HERE = f"面对面：「{PC}」，他在跟前，没给画面，没开麦克风；说话用文字，没在看，没在听，专注度是「跟着」。"
FACE_NOT = "这会儿没在面对面；说话用文字，没在看，没在听，专注度是「跟着」。"


def test_he_comes_to_a_device_and_she_is_only_told():
    """去哪台她自己定（11-19）：他连上、亮了信号，身体只告诉她，不替她换台；她用「面对面」的 at 过去，
    到了时附带告诉她那台能做哪些动作、两头这会儿各开着什么。"""
    b = Body([QUIET, GO], [device("10:05", PC, True), presence("10:05", PC, True)]).run("10:30")
    came = received(at("10:05"))  # 信号到的时刻（回放时信号按它到）
    assert [(e.kind, e.payload) for e in b.events(ev.DEVICE, ev.PRESENCE, ev.MOVE)] == [
        (ev.DEVICE, {"name": PC, "on": True, "why": "connect", "received": came}),
        (ev.PRESENCE, {"device": PC, "on": True, "why": "signal", "received": came}),
        (ev.MOVE, {"to": PC, "why": "go_to"}),  # 她自己过去的，不是身体让她跟过去
    ]
    assert f"他在「{PC}」前了" in b.stimuli() and f"「{PC}」连上了" in b.stimuli()
    assert results(b.events(), "face")[0].payload["content"] == f"到了「{PC}」上。他在这台前。{POSES}\n{FACE_HERE}"
    assert b.placed == [PC]
    s = fold(b.events())
    assert (s.devices, s.present_at, s.at) == ((PC,), (PC,), PC)


def test_the_device_it_is_on_goes_away_after_the_grace():
    b = Body([QUIET, GO], [device("10:05", PC, True), presence("10:05", PC, True),
                           device("10:20", PC, False)]).run("10:30")
    gone = [(e.kind, e.payload) for e in b.events(ev.DEVICE, ev.PRESENCE, ev.MOVE)][3:]
    assert gone == [(ev.DEVICE, {"name": PC, "on": False, "why": "disconnect", "received": received(at("10:20"))}),
                    (ev.PRESENCE, {"device": PC, "on": False, "why": "disconnect"}),  # 跟着熄掉的不带 received
                    (ev.MOVE, {"to": None, "why": "gone"})]
    assert f"「{PC}」断开了，他刚才在那台前，回到了自己这边。" in b.stimuli()  # 一件事一句，不拆成两轮
    assert b.placed == [PC, None]
    assert fold(b.events()).at is None


def test_privacy_is_recorded_but_never_told():
    b = Body([QUIET, GO], [device("10:05", PC, True), presence("10:05", PC, True),
                           device("10:20", PC, False, "privacy")]).run("10:30")
    assert [e.payload["why"] for e in b.events(ev.DEVICE, ev.PRESENCE)][-2:] == ["privacy", "privacy"]
    told = b.stimuli() + "".join(e.payload["content"] for e in results(b.events()))
    assert "隐私" not in told and f"「{PC}」断开了，他刚才在那台前，回到了自己这边" in told


def test_repeated_signals_are_recorded_once():
    b = Body([], [device("10:05", PC, True), presence("10:05", PC, True), device("10:06", PC, True),
                  presence("10:06", PC, True), presence("10:07", PHONE, True)]).run("10:30")
    assert len(b.events(ev.DEVICE)) == 1 and len(b.events(ev.PRESENCE)) == 1  # 没连上的手机亮信号不算


def test_she_goes_and_comes_back_with_face():
    """她手上没有单独的 go_to：去哪台是「面对面」的 at（填设备名，写「自己这边」回去）。连着一台、他不在前面，
    身体也不替她落过去；去不了的照实说。"""
    turns = [("", [("go_to", {"device": PC})]), ("", [("face", {"at": "平板"})]), GO,
             ("", [("face", {"at": hand.HOME})])]
    b = Body(turns, [device("09:59", PC, True)]).run("10:30")
    assert results(b.events(), "go_to")[0].payload["content"] == "手上没有叫 go_to 的。"
    assert [e.payload["content"] for e in results(b.events(), "face")] == [
        f"face 没做：没有能去的「平板」。现在能去的：「{PC}」。\n{FACE_NOT}",
        f"到了「{PC}」上。他不在这台前，当面说的话这会儿说不出去。{POSES}\n{FACE_NOT}",
        f"从「{PC}」回到了自己这边。\n{FACE_NOT}"]
    assert b.placed == [PC, None]
    assert [e.payload for e in b.events(ev.MOVE)] == [{"to": PC, "why": "go_to"}, {"to": None, "why": "go_to"}]
    assert fold(b.events()).at is None


def test_when_he_walks_away_she_stays_and_is_told_where_he_went():
    """他走开她留在原处；他到了另一台前，身体只告诉她，不替她跟过去。"""
    two = HERE + [device("09:59", PHONE, True), presence("10:05", PC, False), presence("10:10", PHONE, True)]
    b = Body([GO], two).run("10:30")
    assert [e.payload for e in b.events(ev.MOVE)] == [{"to": PC, "why": "go_to"}]
    assert b.placed == [PC] and fold(b.events()).at == PC
    left = next(e for e in b.events(ev.STIMULUS) if f"他从「{PC}」走开了" in e.payload["text"])
    came = next(e for e in b.events(ev.STIMULUS) if f"他在「{PHONE}」前了" in e.payload["text"])
    assert (left.ts, came.ts) == (at("10:05"), at("10:10"))


def test_asleep_she_is_not_told_but_wakes_up_knowing():
    """睡着时他来了：不叫醒她，攒着；醒来那一份里一起给，完整状态里写着客户端那边、面对面两头开着什么。"""
    b = Body([GO, SLEEP60], [device("09:59", PC, True), presence("10:05", PC, True)]).run("11:30")
    assert b.events(ev.PRESENCE)
    woke = [e for e in b.events(ev.STIMULUS) if e.ts > at("10:00")]
    assert woke[0].ts == at("11:00") and f"[10:05:00] 他在「{PC}」前了。" in woke[0].payload["text"]
    # 睡了就不在那台了（11-23）：醒来在自己这边
    assert f"客户端：我在自己这边；他在「{PC}」前；连着的设备：「{PC}」。这会儿没在面对面" in woke[0].payload["text"]


def test_he_comes_or_walks_away_and_she_is_called_back_from_a_rest():
    """他到面前、走开都是普通的事，歇着时都叫得醒她。"""
    rest = ("", [("quiet", {"minutes": 8})])
    # 先连上（他不在跟前）：连上是普通的事，先想一轮，之后歇着时他到面前
    came = Body([QUIET, rest], [device("09:59", PC, True), presence("10:05", PC, True)]).run("11:00")
    told = next(e for e in came.events(ev.STIMULUS) if "前了" in e.payload["text"])
    assert told.ts == at("10:05") and "有事来了，回过神来" not in told.payload["text"]
    assert [e.payload for e in came.events(ev.ACT)][:2] == [{"act": "rest", "why": "self"},
                                                           {"act": "up", "why": "woke"}]
    left = Body([QUIET, rest], HERE + [presence("10:05", PC, False)]).run("11:00")
    told = next(e for e in left.events(ev.STIMULUS) if "走开了" in e.payload["text"])
    assert told.ts == at("10:05")


def test_without_the_channel_her_hand_is_the_same():
    """她手上那张表固定（缓存不断）：接没接通道都一样，客户端那一行照实写。"""
    b = Body([], pet=False).run("10:30")
    with_pet = Body([]).run("10:30")
    assert [x.events(ev.SESSION_START)[0].payload["tool_names"] for x in (b, with_pet)] == [list(hand.NAMES)] * 2
    assert "pet" not in b.events(ev.BOOT)[0].payload and with_pet.events(ev.BOOT)[0].payload["pet"] is True
    assert "客户端：没接。" in b.events(ev.STIMULUS)[0].payload["text"]
    assert "客户端：不在线。" in with_pet.events(ev.STIMULUS)[0].payload["text"]


def test_a_resumed_session_gets_the_body_tools_it_did_not_have(monkeypatch):
    """开会话时当面那个器官还没交 pose，重启接着这段会话时补上（工具按这份代码重新组）：做动作接得上了；回放一样。"""
    move = ("", [("move", {"action": "指屏幕"})])
    with monkeypatch.context() as m:
        m.setattr(devicetools, "FACE_TOOLS", tuple(t for t in devicetools.FACE_TOOLS if t.name != "pose"))
        first = Body([GO, move], HERE).run("10:10")
        first.core.shutdown("test")
    assert results(first.events(), "move")[0].payload["content"] == "move 没做：这一段没有接上它。"
    again = Body([move], log=first.log, start="10:20").run("10:30")
    assert "pose" in {t.name for t in again.core.toolbox.tools()}
    assert len(again.events(ev.SESSION_START)) == 1  # 接着原来那段，没开新的
    assert results(again.events(), "move")[-1].payload["content"] == (
        f"在「{PC}」上「指屏幕」，{config.PET_POSE_SECONDS} 秒。")
    r = replay(again.log, reason="测试回放", persona=lambda: "我是它。", clock=again.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_situation_reads_like_a_body_signal():
    b = Body([], [device("10:05", PC, True), device("10:05", PHONE, True), presence("10:06", PHONE, True)]).run("10:30")
    assert situation(fold(b.events())) == f"我在自己这边；他在「{PHONE}」前；连着的设备：「{PC}」、「{PHONE}」"


def test_replay_feeds_the_signals_back():
    b = Body([QUIET], [device("10:05", PC, True), presence("10:05", PC, True), presence("10:12", PC, False),
                       device("10:20", PC, False)]).run("10:40")
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert r.compared == r.total


# ---- 说话的出口：当面说的话要面对面（她在那台、他在跟前） ----

REST30 = ("", [("rest", {"minutes": 30})])  # 歇着：普通的事（当面、私信）都叫得醒她
# 他在书房电脑前：桌面那台是他亮"我在"才连上的，连上和在跟前一起报（dfy/pet.py）。她在不在那台由她自己定（GO）
HERE = [Signal(at("09:59"), ev.DEVICE, PC, True, "connect", {"present": True}), presence("09:59", PC, True)]
# 开机前亮的信号也是一件事：醒来那一份之后，"他在「书房电脑」前了"再叫她想一轮（一轮只给一份有事的）
SAW = QUIET


def message_him(text):
    """她手上的「聊天·说」（message_him）：经聊天软件给他发私信。"""
    return "use", {"block": "聊天", "do": "说", "on": text}


def test_where_it_is_with_him_it_says_it_face_to_face():
    b = Body([GO, ("你好呀", [])], HERE).run("10:30")
    assert b.out() == [("你好呀", "face", None)] and b.pet.bubbles == ["你好呀"]
    assert b.events(ev.MESSAGE_OUT)[0].payload["device"] == PC
    assert f"在「{PC}」说了：「你好呀」" in b.told()
    assert True in b.pet.typings and b.pet.typings[-1] is False


def test_in_the_client_it_does_not_wait_for_typing():
    """正文在客户端里当面说，马上出，几条之间只停一下（11-08）。「聊天·说」发给他的照旧按打字速度。"""
    def sent(b):
        return [e.ts for e in b.events(ev.MESSAGE_OUT)]

    def said_at(b):
        return [e for e in b.events(ev.TURN) if e.payload["content"] or e.payload["tool_calls"]][-1].ts
    pause = timedelta(seconds=config.TYPING_PAUSE_SECONDS)
    two = "你好呀\n\n吃了吗"
    face = Body([GO, (two, [])], HERE).run("10:30")
    chat = Body([("", [message_him(two)])], HERE).run("10:30")
    assert face.out() == [("你好呀", "face", None), ("吃了吗", "face", None)]
    first, second = sent(face)
    assert first == said_at(face) and second - first == pause
    assert [o[1] for o in chat.out()] == ["discord"] * 2 and chat.pet.bubbles == []
    first, second = sent(chat)
    typing = timedelta(seconds=3 * config.TYPING_SECONDS_PER_CHAR)
    assert first - said_at(chat) == typing and second - first == pause + typing


def test_when_he_walks_away_her_words_are_not_said_there():
    """他走开了，她留在那台：不面对面了，正文说不出去，照实说（不改走 Discord；要找他她自己用「聊天·说」）。"""
    b = Body([GO, QUIET, ("你好呀", [])], HERE + [presence("10:01", PC, False)]).run("10:30")
    away = AWAY.format(PC)
    assert b.out() == [("你好呀", "face", away)] and b.pet.bubbles == []
    assert f"没说出去（{away}）：「你好呀」" in b.told() and "用 Discord 发了" not in b.told()


def test_not_on_any_client_her_words_are_not_said():
    """她不在客户端上（没去过、或者那台断开了她回到了自己这边）：正文没说出去，照实说，不改走 Discord。"""
    never = Body([("你好呀", [])], HERE).run("10:30")
    gone = Body([GO, QUIET, ("你好呀", [])], HERE + [device("10:01", PC, False)]).run("10:30")
    assert fold(gone.events()).devices == () and fold(gone.events()).at is None
    for b in (never, gone):
        assert b.out() == [("你好呀", "face", NO_CLIENT)] and b.pet.bubbles == []
        assert f"没说出去（{NO_CLIENT}）：「你好呀」" in b.told() and "用 Discord 发了" not in b.told()


def test_writing_on_discord_she_answers_there_with_message_him():
    """他在 Discord 上说：正文照样当面说；想在 Discord 里回他，用「聊天·说」。"""
    b = Body([GO, QUIET, ("在的", [message_him("在的呀")])], HERE, messages=[("10:01", "在吗")]).run("10:30")
    assert b.out() == [("在的", "face", None), ("在的呀", "discord", None)] and b.pet.bubbles == ["在的"]
    assert f"在「{PC}」说了：「在的」" in b.told() and "用 Discord 发了：「在的呀」" in b.told()


def test_with_two_devices_she_speaks_where_she_is_and_goes_where_she_likes():
    """两台都亮着：她在哪台说，话就从哪台出；他在另一台当面说了一句，身体只告诉她（"你不在那台"），
    她自己过去了，再在那台说。"""
    two = HERE + [device("09:59", PHONE, True), presence("09:59", PHONE, True)]
    b = Body([GO_PHONE, ("早", []), QUIET, QUIET, GO, ("嗯", [])], two,
             messages=[("10:05", "我在电脑这边", PC)]).run("10:40")
    told = next(e.payload["text"] for e in b.events(ev.STIMULUS) if "我在电脑这边" in e.payload["text"])
    assert f"他在「{PC}」上跟我说，我不在那台：「我在电脑这边」" in told
    assert b.placed == [PHONE, PC] and b.pet.notes == []
    assert [(e.payload["via"], e.payload["device"]) for e in b.events(ev.MESSAGE_OUT)] == [("face", PHONE), ("face", PC)]
    assert b.pet.bubbles == ["早", "嗯"]


def test_a_bubble_that_cannot_go_out_is_told_not_sent_by_discord():
    """那台连着却没送到：照实记、照实说没说出去，不退回 Discord。"""
    b = Body([GO, ("你好呀", [])], HERE, broken="那台连不上").run("10:30")
    assert b.out() == [("你好呀", "face", "那台连不上")] and b.pet.bubbles == []
    assert b.events(ev.MESSAGE_OUT)[0].payload["device"] == PC
    assert "没说出去（那台连不上）：「你好呀」" in b.told() and "用 Discord 发了" not in b.told()


def test_he_walks_away_halfway_and_the_rest_is_not_said():
    """说到一半他走开了：说出口的照实说了，剩下的不面对面了，说不出去。"""
    first, second = "一" * 40, "二" * 40
    gone = Signal(at("10:00") + timedelta(seconds=1), ev.PRESENCE, PC, False, "signal")  # 当面不等打字，两句之间那一下走开
    b = Body([GO, (f"{first}\n\n{second}", [])], HERE + [gone]).run("10:30")
    away = AWAY.format(PC)
    assert b.out()[:2] == [(first, "face", None), (second, "face", away)] and b.pet.bubbles == [first]
    assert f"在「{PC}」说了：「{first}」" in b.told() and f"没说出去（{away}）：「{second}」" in b.told()


def test_without_the_channel_her_words_are_not_said():
    """没接通道（没有客户端）：正文说不出去，照实记下、照实说。"""
    b = Body([("你好呀", [])], pet=False).run("10:30")
    assert b.out() == [("你好呀", "face", NO_CLIENT)]
    assert f"没说出去（{NO_CLIENT}）：「你好呀」" in b.told()


def test_replay_reproduces_the_ways_out():
    """正文在客户端没送到、「聊天·说」经 Discord 发的：回放按记下的喂回去，零分叉。"""
    b = Body([GO, ("你好呀", [message_him("在吗")])], HERE, broken="那台连不上").run("10:30")
    assert b.out() == [("你好呀", "face", "那台连不上"), ("在吗", "discord", None)]
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


# ---- 当面说的话 ----

SLEEP60 = ("", [("sleep", {"minutes": 60})])  # 小睡一个钟头：普通的事攒着，危机叫得醒


def test_what_he_says_face_to_face_it_hears_at_once():
    b = Body([GO, ("", [("quiet", {"minutes": 30})]), ("嗯，在呢", [])], HERE,
             messages=[("10:05", "你在吗", PC)]).run("10:30")
    got = b.events(ev.MESSAGE_IN)[0].payload
    assert (got["via"], got["device"], got["say_id"]) == ("face", PC, "s-0")
    assert b.pet.acked == ["s-0"]  # 记进档案以后才回 ack
    assert f"他在「{PC}」上跟我说：「你在吗」" in b.stimuli()
    assert "手机震了" not in b.stimuli() and b.events(ev.READ)[0].payload["by"] == "face"
    woke = next(e for e in b.events(ev.STIMULUS) if "你在吗" in e.payload["text"])  # 歇着也听得见
    assert woke.ts == at("10:05") and "有事来了，回过神来" not in woke.payload["text"]
    assert b.out()[0] == ("嗯，在呢", "face", None)
    s = fold(b.events())
    assert s.unread == () and s.unheard == ()


@pytest.mark.parametrize("started, his_first", [(at("10:00") - timedelta(seconds=2), True), (None, False)])
def test_his_words_and_hers_come_in_the_order_they_happened(started, his_first):
    """一份里按真实先后排：他在她那句放完之前就开口了（话晚到），他的话排在她那句前面；之后才开口的排在后面。
    时刻到秒，她看得出隔了多久。"""
    said = {"sent_at": started} if started else {}
    b = Body([GO, ("一", [("quiet", {"minutes": 30})]), ("嗯", [])], HERE,
             messages=[("10:01", "你好", PC, said)]).run("10:30")
    text = next(e.payload["text"] for e in b.events(ev.STIMULUS) if "你好" in e.payload["text"])
    his, mine = text.index("跟我说：「你好」"), text.index("说了：「一」")
    assert (his < mine) is his_first
    assert f"[{'09:59:58' if started else '10:01:00'}] 他在「{PC}」上跟我说：「你好」" in text


def test_on_another_device_she_hears_it_and_may_go_there():
    """他在另一台当面说：照实说她那时不在那台，身体不替她换台；她自己过去，回他是当面。"""
    two = HERE + [device("09:59", PHONE, True), presence("09:59", PHONE, True)]  # 她先在手机上
    # 开机那一刻：她去手机，之后三轮各给一件（电脑连上、手机连上、他在手机前），10:05 他在电脑上说
    b = Body([GO_PHONE, QUIET, QUIET, QUIET, GO, ("来了", [])], two, messages=[("10:05", "你在吗", PC)]).run("10:30")
    told = next(e.payload["text"] for e in b.events(ev.STIMULUS) if "你在吗" in e.payload["text"])
    assert f"他在「{PC}」上跟我说，我不在那台：「你在吗」" in told and "他在用的那台" not in told
    assert b.placed == [PHONE, PC] and b.out()[0] == ("来了", "face", None)
    assert b.events(ev.MESSAGE_OUT)[0].payload["device"] == PC


def test_asleep_it_does_not_wake_and_hears_it_on_waking():
    b = Body([GO, SLEEP60], HERE, messages=[("10:05", "早", PC)]).run("11:30")
    woke = [e for e in b.events(ev.STIMULUS) if "早" in e.payload["text"]]
    assert len(woke) == 1 and woke[0].ts == at("11:00")
    assert f"他在「{PC}」上跟我说，我不在那台：「早」" in woke[0].payload["text"]  # 睡了就回了自己这边
    assert fold(b.events()).unheard == ()


def test_asleep_what_he_said_comes_with_the_waking():
    b = Body([GO, SLEEP60], HERE, messages=[("10:05", "早", PC)]).run("11:30")
    woke = next(e for e in b.events(ev.STIMULUS) if "早" in e.payload["text"])
    assert "小睡了" in woke.payload["text"]


def test_talking_over_it_asks_whether_to_go_on():
    """说到一半他当面插话：问判断接口他是不是在明确打断她（interrupt）。"""
    b = Body([GO, ("一" * 40 + "\n\n" + "二" * 40, [])], HERE,
             messages=[(at("10:00") + timedelta(seconds=1), "等等", PC)]).run("10:30")  # 两句之间那一下插话
    assert any(e.payload.get("question") == "interrupt" and e.payload["layer"] == "judge"
               for e in b.events(ev.SENSE))


def test_replay_hears_the_same():
    b = Body([GO, ("", [("quiet", {"minutes": 30})]), ("我在这边呢", [])], HERE,
             messages=[("10:05", "你在吗", PC)]).run("10:30")
    assert any(e.payload.get("act") == "up" and e.payload.get("why") == "woke" for e in b.events(ev.ACT))
    assert b.out()[0] == ("我在这边呢", "face", None)
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_said_ids_come_from_the_archive():
    b = Body([], HERE, messages=[("10:05", "你在吗", PC), ("10:06", "Discord 上的")]).run("10:30")
    assert said_ids(b.log) == ("s-0",)


def test_recorded_say_ids_do_not_grow_without_bound(monkeypatch):
    monkeypatch.setattr(config, "PET_SAID_MAX", 2, raising=False)
    pet = PetChannel(TOKEN, None, None, SimClock(at("10:00")))
    pet.recorded(["s-1", "s-2", "s-1", "s-3"])
    assert list(pet._said) == ["s-1", "s-3"]


# ---- 形象的动作：做动作要面对面（他在那台前） ----

def test_each_session_takes_the_action_lists_once():
    b = Body([], HERE).run("10:30")
    assert [e.payload for e in b.events(ev.PET_ACTIONS)] == [{"devices": {PC: ACTIONS}}]


def test_move_is_done_where_it_is():
    b = Body([GO, ("", [("move", {"action": "指屏幕", "seconds": 8}), ("move", {"action": "跳舞"})])],
             HERE).run("10:30")
    said = [e.payload["content"] for e in results(b.events(), "move")]
    assert said[0] == f"在「{PC}」上「指屏幕」，8 秒。"
    assert said[1].startswith(f"move 没做：「{PC}」上没有「跳舞」这个动作。这台能做的动作")
    assert b.pet.poses == [("指屏幕", 8)] and b.events(ev.POSE)[0].payload == {"device": PC, "action": "指屏幕",
                                                                                "seconds": 8}


def test_move_seconds_out_of_range_is_refused():
    b = Body([GO, ("", [("move", {"action": "指屏幕", "seconds": 0}),
                        ("move", {"action": "指屏幕", "seconds": config.PET_POSE_MAX_SECONDS + 1})])],
             HERE).run("10:30")
    said = [e.payload["content"] for e in results(b.events(), "move")]
    assert said == [f"move 没做：seconds 要在 1～{config.PET_POSE_MAX_SECONDS} 秒之间。"] * 2
    assert b.pet.poses == [] and b.events(ev.POSE) == []


def test_move_needs_him_there():
    """他不在那台前（他走开了她留着；连着一台、他没来过）：没人看得到，不做，照实说；她不在客户端上，也做不了。"""
    alone = Body([GO, QUIET, ("", [("move", {"action": "指屏幕"})])],
                 HERE + [presence("10:01", PC, False)]).run("10:30")
    unseen = Body([GO, ("", [("move", {"action": "指屏幕"})])], [device("09:59", PC, True)]).run("10:30")
    for b in (alone, unseen):
        assert results(b.events(), "move")[0].payload["content"] == f"move 没做：他不在「{PC}」前，没人看得到。"
        assert b.pet.poses == [] and b.events(ev.POSE) == []
    nowhere = Body([("", [("move", {"action": "指屏幕"})])]).run("10:30")
    assert results(nowhere.events(), "move")[0].payload["content"].startswith("move 没做：客户端上这会儿没有我")


def test_a_device_that_came_mid_session_is_known_next_session():
    b = Body([GO, ("", [("move", {"action": "指屏幕"})])], HERE, declared={}).run("10:30")  # 会话开始时那台还没声明动作
    assert results(b.events(), "face")[0].payload["content"] == (
        f"到了「{PC}」上。他在这台前。这台能做哪些动作，下一段会话才认得。\n{FACE_HERE}")  # 不认得那台的动作：不列
    assert results(b.events(), "move")[0].payload["content"] == f"move 没做：「{PC}」能做哪些动作，下一段会话才认得。"


def test_the_body_picks_her_face_and_first_reaction():
    """说话时小脑挑表情、小动作，跟着气泡发、记进 message_out、回执里顺带一句；他当面开口，反射先做第一下反应。"""
    b = Body([GO, ("我好开心，点头", []), QUIET], HERE, messages=[("10:05", "抬头看我", PC)]).run("10:30")
    look = {"expression": "开心", "motion": "点头"}
    assert b.pet.looks == [look] and b.pet.reactions == ["抬头"]
    assert b.events(ev.MESSAGE_OUT)[0].payload["look"] == look
    assert f"在「{PC}」说了：「我好开心，点头」（说的时候开心，点头）" in b.told()
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_her_own_move_is_not_covered_by_the_body():
    """她自己摆了样子：PET_POSE_HOLD 内说话不挑表情、他开口也不做第一下反应，不盖掉她摆的。"""
    b = Body([GO, ("", [("move", {"action": "指屏幕", "seconds": 60})]), ("我好开心", []), QUIET], HERE,
             messages=[(at("10:00") + timedelta(seconds=40), "抬头看我", PC)]).run("10:30")
    assert b.pet.poses == [("指屏幕", 60)]
    assert b.pet.looks == [None] and b.pet.reactions == []


def test_a_hand_used_as_a_block_is_told_to_call_it_directly():
    b = Body([GO, ("", [("use", {"block": "move", "do": "做", "action": "指屏幕"})]), QUIET], HERE).run("10:30")
    assert results(b.events(), "use")[0].payload["content"] == (
        "use 没做：move 是我手上的一样，不是工具块，要直接调 move，参数照它自己的写。")
    assert b.pet.poses == []


def test_the_idle_look_follows_what_it_is_doing():
    b = Body([("", [("quiet", {"minutes": 5})]), SLEEP60]).run("12:30")
    assert b.pet.states[:3] == [(False, "睡觉"), (False, ""), (True, "歇着")]  # 起来就推一份（还睡着），开第一段之前还算睡着
    assert (False, "睡觉") in b.pet.states and b.pet.states[-1][0] is True


def test_a_restart_while_she_sleeps_shows_her_asleep_at_once():
    """重启时她正睡着：起来就给通道一份她此刻的样子，之后连上的客户端不用等她醒才看到。"""
    b = Body([SLEEP60]).run("10:05")
    b.core.shutdown("test")
    again = Body([QUIET], log=b.log, start="10:10")
    assert again.pet.states and again.pet.states[0][0] is False


def test_replay_with_moves():
    b = Body([GO, ("", [("move", {"action": "指屏幕"})]), ("我好开心", []),
              QUIET], HERE,
             messages=[("10:20", "抬头看我", PC)]).run("11:00")
    assert b.pet.poses == [("指屏幕", config.PET_POSE_SECONDS)]
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


# ---- 通道：真的 WebSocket，只连本机 ----

class Channel:
    def __init__(self):
        self.clock = SimClock(at("10:00"))
        self.inbox = Inbox()
        self.signals = Signals(self.inbox.wake)
        self.pet = PetChannel(TOKEN, self.inbox, self.signals, self.clock, host="127.0.0.1", port=0)
        self.pet.start()
        self.clients = ExitStack()

    def client(self, token=TOKEN):
        return self.clients.enter_context(connect(f"ws://127.0.0.1:{self.pet.port}", open_timeout=5,
                                                  additional_headers={"Authorization": f"Bearer {token}"}))

    def joined(self, device=PC, **over):
        ws = self.client()
        ws.send(json.dumps(hello(device, **over)))
        assert recv(ws) == {"type": "here", "on": False}
        return ws

    def pending(self):
        """队列里还没取的（时间不限）。"""
        return [(s.kind, s.device, s.on, s.why, s.at) for s in self.signals.take(at("23:59"))]

    def wait_for(self, n):
        for _ in range(200):
            if len(self.signals._items) >= n:
                return
            self.inbox.wake.wait(0.05)
            self.inbox.wake.clear()
        raise AssertionError(f"队列里只有 {len(self.signals._items)} 条")


def recv(ws):
    return json.loads(ws.recv(timeout=5))


@pytest.fixture
def channel():
    c = Channel()
    yield c
    c.clients.close()
    c.pet.stop()


def test_a_wrong_token_is_turned_away(channel):
    with pytest.raises(InvalidStatus):
        channel.client("nope")


def test_a_bad_hello_is_rejected_and_closed(channel):
    ws = channel.client()
    ws.send(json.dumps(hello(device="")))
    assert recv(ws)["type"] == "rejected"
    with pytest.raises(ConnectionClosed):
        ws.recv(timeout=5)


def test_presence_reports_the_device_and_the_signal(channel):
    ws = channel.joined()
    ws.send(json.dumps({"type": "presence", "on": True}))
    channel.wait_for(2)
    assert [s[:4] for s in channel.pending()] == [(ev.DEVICE, PC, True, "connect"), (ev.PRESENCE, PC, True, "signal")]
    channel.pet.place(PC)
    assert recv(ws) == {"type": "here", "on": True}
    ws.send(json.dumps({"type": "scene", "req": "l-1", "refused": "off"}))
    assert recv(ws) == {"type": "rejected", "about": "scene", "reason": "身体没要过这一份（或者已经不等了）"}
    ws.close()


def test_a_disconnect_counts_only_after_the_grace_and_a_return_cancels_it(channel):
    ws = channel.joined()
    ws.send(json.dumps({"type": "presence", "on": True}))
    channel.wait_for(2)
    channel.pending()
    ws.close()
    channel.wait_for(1)
    assert channel.signals.next_at() == at("10:00") + config.PET_PRESENCE_GRACE
    back = channel.joined()
    back.send(json.dumps({"type": "presence", "on": True}))
    channel.wait_for(2)
    assert [s[:4] for s in channel.pending()] == [(ev.DEVICE, PC, True, "connect"), (ev.PRESENCE, PC, True, "signal")]
    back.close()


def test_a_new_connection_of_the_same_device_replaces_the_old(channel):
    old = channel.joined()
    old.send(json.dumps({"type": "presence", "on": True}))
    channel.wait_for(2)
    channel.pending()
    new = channel.joined()
    with pytest.raises(ConnectionClosed):
        old.recv(timeout=5)
    assert channel.pet.connected() == (PC,)
    assert channel.signals.next_at() is None  # 顶掉的旧连接不算断线
    new.close()


def test_privacy_leaves_at_once_and_then_nothing_is_sent(channel):
    ws = channel.joined()
    ws.send(json.dumps({"type": "presence", "on": True}))
    channel.wait_for(2)
    channel.pending()
    channel.pet.place(PC)
    assert recv(ws) == {"type": "here", "on": True}
    ws.send(json.dumps({"type": "privacy", "on": True}))
    assert recv(ws) == {"type": "here", "on": False}
    channel.wait_for(1)
    assert [s[:4] for s in channel.pending()] == [(ev.DEVICE, PC, False, "privacy")]
    channel.pet.place(None)
    ws.send(json.dumps({"type": "presence", "on": True}))
    assert recv(ws) == {"type": "rejected", "about": "presence", "reason": "隐私模式开着，不收 presence"}
    ws.close()
    channel.wait_for(0)
    assert channel.signals.next_at() is None  # 隐私模式下断开不再放"断线了"


def test_two_devices_at_once(channel):
    pc, phone = channel.joined(PC), channel.joined(PHONE)
    assert set(channel.pet.connected()) == {PC, PHONE}
    channel.pet.place(PHONE)
    assert recv(phone) == {"type": "here", "on": True}
    channel.pet.place(PC)
    assert recv(phone) == {"type": "here", "on": False} and recv(pc) == {"type": "here", "on": True}
    pc.close()
    phone.close()


def test_bubbles_and_typing_go_only_to_where_it_is(channel):
    pc, phone = channel.joined(PC), channel.joined(PHONE)
    channel.pet.place(PC)
    assert recv(pc) == {"type": "here", "on": True}
    channel.pet.typing(True)
    channel.pet.typing(True)  # 没变不再发
    channel.pet.bubble("你好呀")
    channel.pet.bubble("（发了一张图：猫）", {"type": "image/png", "data": b"png"})
    channel.pet.typing(False)
    assert [recv(pc) for _ in range(4)] == [
        {"type": "typing", "on": True}, {"type": "bubble", "text": "你好呀"},
        {"type": "bubble", "text": "", "image": {"format": "png", "data": base64.b64encode(b"png").decode()}},
        {"type": "typing", "on": False}]
    with pytest.raises(SendError, match="只能给他看图"):
        channel.pet.bubble("（发了一段视频）", {"type": "video/mp4", "data": b"mp4"})
    pc.close()
    channel.wait_for(1)
    with pytest.raises(SendError, match="那台连不上"):
        channel.pet.bubble("还在吗")  # 宽限里：档案里它还在那台，气泡发不出去
    with pytest.raises(TimeoutError):
        phone.recv(timeout=0.3)  # 手机那台什么都没收到
    phone.close()


def test_say_is_heard_once_and_acked_once_it_is_recorded(channel):
    ws = channel.joined()
    ws.send(json.dumps({"type": "say", "id": "c-1", "text": "你好"}))
    assert recv(ws) == {"type": "rejected", "about": "say", "reason": "没亮信号，不收 say", "id": "c-1"}
    ws.send(json.dumps({"type": "presence", "on": True}))
    for _ in range(2):  # 没等到 ack 照原 id 重发：还在收件箱里，不再收、也还不回
        ws.send(json.dumps({"type": "say", "id": "c-1", "text": "你好"}))
    ws.send(json.dumps({"type": "say", "id": "c-2", "text": " "}))
    assert recv(ws) == {"type": "rejected", "about": "say", "reason": "text 不能空", "id": "c-2"}  # 前两条什么都没回；带着是哪一句
    got = channel.inbox.take(at("23:59"))
    assert [(a.text, a.device, a.say_id) for a in got] == [("你好", PC, "c-1")]
    channel.pet.recorded(["c-1"])  # 主线程记进档案了
    assert recv(ws) == {"type": "ack", "id": "c-1"}
    ws.send(json.dumps({"type": "say", "id": "c-1", "text": "你好"}))
    assert recv(ws) == {"type": "ack", "id": "c-1"}  # 记下了的重发直接回
    assert channel.inbox.take(at("23:59")) == []
    # 孤立的代理字符、控制字符换成空格再收（原样写档案会抛错）；洗完是空的照样拒收
    ws.send(json.dumps({"type": "say", "id": "c-4", "text": "坏\ud800字\x07"}))
    ws.send(json.dumps({"type": "say", "id": "c-5", "text": "\x07\x08"}))
    assert recv(ws) == {"type": "rejected", "about": "say", "reason": "text 不能空", "id": "c-5"}
    assert [a.text for a in channel.inbox.take(at("23:59"))] == ["坏 字"]
    ws.send(json.dumps({"type": "privacy", "on": True}))
    ws.send(json.dumps({"type": "say", "id": "c-3", "text": "在吗"}))
    assert recv(ws) == {"type": "rejected", "about": "say", "reason": "隐私模式开着，不收 say", "id": "c-3"}
    ws.close()


def test_say_is_timed_from_when_he_started(channel):
    """他开口的那一刻：到的时刻往前推 ago（不信客户端的钟）；打的字不带 ago，就是到的那一刻。"""
    ws = channel.joined()
    ws.send(json.dumps({"type": "presence", "on": True}))
    ws.send(json.dumps({"type": "say", "id": "c-1", "text": "这样看得清吗", "heard": True, "ago": 12}))
    ws.send(json.dumps({"type": "say", "id": "c-2", "text": "在吗"}))
    ws.send(json.dumps({"type": "say", "id": "c-3", "text": "坏", "ago": -1}))
    assert recv(ws) == {"type": "rejected", "about": "say", "reason": f"ago 要是 0～{config.PET_SAY_AGO_MAX} 的整数秒",
                        "id": "c-3"}
    spoke, typed = channel.inbox.take(at("23:59"))
    assert spoke.sent_at == spoke.at - timedelta(seconds=12) and typed.sent_at == typed.at


def test_ids_heard_before_a_restart_are_not_heard_again():
    c = Channel.__new__(Channel)
    c.clock, c.inbox = SimClock(at("10:00")), Inbox()
    c.signals = Signals(c.inbox.wake)
    c.pet = PetChannel(TOKEN, c.inbox, c.signals, c.clock, host="127.0.0.1", port=0)
    c.pet.start(said={"c-1"})
    c.clients = ExitStack()
    try:
        ws = c.joined()
        ws.send(json.dumps({"type": "presence", "on": True}))
        ws.send(json.dumps({"type": "say", "id": "c-1", "text": "你好"}))
        assert recv(ws) == {"type": "ack", "id": "c-1"}
        assert c.inbox.take(at("23:59")) == []
    finally:
        c.clients.close()
        c.pet.stop()


def test_an_ack_for_a_device_that_reconnected_waits_for_the_resend(channel):
    ws = channel.joined()
    ws.send(json.dumps({"type": "presence", "on": True}))
    ws.send(json.dumps({"type": "say", "id": "c-1", "text": "你好"}))
    for _ in range(100):  # 等它进了收件箱
        if channel.inbox.next_at() is not None:
            break
        channel.inbox.wake.wait(0.05)
    ws.close()
    channel.pet.recorded(["c-1"])  # 记下时那台断着：送不到
    back = channel.joined()
    back.send(json.dumps({"type": "presence", "on": True}))
    back.send(json.dumps({"type": "say", "id": "c-1", "text": "你好"}))
    assert recv(back) == {"type": "ack", "id": "c-1"}
    assert len(channel.inbox.take(at("23:59"))) == 1
    back.close()


def test_typing_is_shown_again_when_its_device_reconnects(channel):
    pc = channel.joined()
    channel.pet.state(True, "和他聊")
    chatting = {"type": "state", "awake": True, "activity": "和他聊", "voice": False, "scene": "idle"}
    assert recv(pc) == chatting  # 它不在这台也发
    channel.pet.place(PC)
    channel.pet.typing(True)
    assert [recv(pc) for _ in range(3)] == [{"type": "here", "on": True}, chatting, {"type": "typing", "on": True}]
    pc.close()
    back = channel.client()
    back.send(json.dumps(hello()))
    assert [recv(back) for _ in range(3)] == [{"type": "here", "on": True}, chatting, {"type": "typing", "on": True}]
    channel.pet.typing(False)
    assert recv(back) == {"type": "typing", "on": False}
    back.close()


def test_the_idle_look_also_reaches_devices_it_is_not_at(channel):
    pc, phone = channel.joined(), channel.joined("手机")
    channel.pet.place(PC)
    assert recv(pc) == {"type": "here", "on": True}
    channel.pet.state(True, "刷 B 站", voice=True, scene="desk")  # 她出声说；屋里画成在电脑前
    busy = {"type": "state", "awake": True, "activity": "刷 B 站", "voice": True, "scene": "desk"}
    assert recv(pc) == busy and recv(phone) == busy  # 手机那边 here off 也收到
    phone.send(json.dumps({"type": "privacy", "on": True}))
    phone.send(json.dumps({"type": "presence", "on": True}))
    assert recv(phone)["about"] == "presence"  # 隐私模式开着了
    channel.pet.state(False, "", scene="asleep")
    asleep = {"type": "state", "awake": False, "activity": "", "voice": False, "scene": "asleep"}
    assert recv(pc) == asleep
    phone.send(json.dumps({"type": "privacy", "on": False}))
    assert recv(phone) == asleep  # 开着时没发，关了补上
    pc.close()
    phone.close()
    late = channel.joined("平板")  # 它不在的那台连上：here off 之后补发当前的
    assert recv(late) == asleep
    late.close()


def test_a_stuck_client_is_cut_off_instead_of_blocking(monkeypatch):
    import threading

    class Stuck:
        def __init__(self):
            self.cut = threading.Event()

        def send(self, text):
            self.cut.wait(5)  # 对端不读：发送一直堵着，直到连接被掐断
            raise OSError("socket closed")

        def close_socket(self):
            self.cut.set()

    monkeypatch.setattr(config, "PET_SEND_TIMEOUT_SECONDS", 0.2)
    conn = Stuck()
    with pytest.raises(TimeoutError):
        petmod._deliver(conn, "{}")
    assert conn.cut.is_set()


def test_pose_point_and_the_idle_look_go_to_where_it_is(channel):
    pc = channel.joined()
    assert channel.pet.actions() == {PC: {k: ACTIONS.get(k, []) for k in config.PET_ACTION_KINDS}}
    channel.pet.state(True, "刷 B 站")  # 它还不在哪台：连着的照样收到
    busy = {"type": "state", "awake": True, "activity": "刷 B 站", "voice": False, "scene": "idle"}
    assert recv(pc) == busy
    with pytest.raises(SendError):
        channel.pet.point([10.0, 20.0, 30.0, 40.0], 6)  # 它还不在哪台：框不了
    channel.pet.place(PC)
    assert recv(pc) == {"type": "here", "on": True}
    assert recv(pc) == busy
    channel.pet.state(True, "刷 B 站")  # 没变不再发
    channel.pet.pose("指屏幕", 5)
    channel.pet.react("抬头")
    channel.pet.point([10.0, 20.5, 30.0, 40.0], 6)  # 框出一块：她刚看到的那张画面上的百分比
    assert recv(pc) == {"type": "pose", "action": "指屏幕", "seconds": 5}
    assert recv(pc) == {"type": "pose", "action": "抬头", "seconds": config.PET_REACTION_SECONDS}
    assert recv(pc) == {"type": "point", "box": [10.0, 20.5, 30.0, 40.0], "seconds": 6}
    pc.close()
    channel.wait_for(1)
    with pytest.raises(SendError):
        channel.pet.pose("指屏幕", 5)
    with pytest.raises(SendError):
        channel.pet.point([10.0, 20.0, 30.0, 40.0], 6)
    channel.pet.react("抬头")  # 送不到就算了


# ---- 历史：他按 ↑ 时给客户端最近的私聊（11-07） ----

def test_history_is_the_recent_private_talk_with_where_each_line_went():
    log = EventLog(":memory:")
    _logs.append(log)
    log.append(at("10:00"), ev.MESSAGE_IN, {"text": "在吗", "via": "face", "device": PC, "say_id": "s-1"})
    log.append(at("10:01"), ev.MESSAGE_OUT, {"text": "在的", "part": 0, "of": 1, "proactive": False, "via": "note",
                                             "device": PC})
    log.append(at("10:02"), ev.MESSAGE_IN, {"text": "出门了", "app": "qq"})
    log.append(at("10:03"), ev.LOOK, {"seen": "一张猫的照片", "fact": "看了图"})
    log.append(at("10:04"), ev.MESSAGE_OUT, {"text": "路上小心", "part": 0, "of": 1, "proactive": False, "via": "qq"})
    log.append(at("10:05"), ev.MESSAGE_IN, {"text": "到了"})
    log.append(at("10:06"), ev.MESSAGE_OUT, {"text": "没发出去", "part": 0, "of": 1, "proactive": False,
                                             "failed": "断了"})
    from dfy.devices import history
    assert [(x["who"], x["text"], x["via"]) for x in history(fold(log.all()))] == [
        ("him", "在吗", "face"), ("her", "在的", "note"), ("him", "出门了", "qq"), ("her", "路上小心", "qq"),
        ("him", "到了", "discord")]


def test_the_channel_answers_history_from_the_body(channel):
    pc = channel.joined(PC)
    pc.send(json.dumps({"type": "history"}))
    assert recv(pc) == {"type": "history", "lines": []}  # 主线程还没接上
    channel.pet.serve_history(lambda: [{"who": "him", "text": "在吗", "via": "face", "at": "x"}])
    pc.send(json.dumps({"type": "history"}))
    assert recv(pc)["lines"][0]["text"] == "在吗"


# ---- 敲门（11-07）：双击呼吸灯，是他想她过来；来不来、什么时候来她定（11-19），按她看到后第一轮的结果回那台 ----

def knock(hhmm, name=PC):
    return Signal(at(hhmm), ev.KNOCK, name, True, "knock")


def results_of(b):
    return [(e.payload["device"], e.payload["result"]) for e in b.events(ev.KNOCK) if "result" in e.payload]


def test_a_knock_wakes_her_from_a_rest_and_what_she_says_is_said():
    """敲门是他想她过去（告诉她"想你过去"）：歇着也叫起来。她在手机上（他两台前都在），看到后那一轮没过去、
    在手机上当面回了一句，回那台 said。"""
    two = HERE + [device("09:59", PHONE, True), presence("09:59", PHONE, True)]
    b = Body([GO_PHONE, QUIET, QUIET, ("", [("quiet", {"minutes": 30})]), ("我在看视频，晚点过来", [])], two + [knock("10:05")]).run("10:30")
    woke = next(e for e in b.events(ev.STIMULUS) if f"他在「{PC}」上敲了敲门。" in e.payload["text"])
    assert woke.ts == at("10:05") and "有事来了，回过神来" not in woke.payload["text"]
    assert results_of(b) == [(PC, "said")] and b.pet.knocks == [(PC, "said")]
    assert b.pet.bubbles[0] == "我在看视频，晚点过来" and b.placed == [PHONE]


def test_a_knock_she_answers_by_going_there_is_came():
    """看到敲门的那一轮她过去了：回那台 came。她本来就在那台：当场 came，不再叫她。"""
    b = Body([QUIET, SAW, GO], HERE + [knock("10:05")]).run("10:30")
    assert results_of(b) == [(PC, "came")] and b.pet.knocks == [(PC, "came")] and b.placed == [PC]
    there = Body([GO], HERE + [knock("10:05")]).run("10:30")
    assert results_of(there) == [(PC, "came")]
    assert not [e for e in there.events(ev.STIMULUS) if "敲了敲门" in e.payload["text"]]


def test_a_knock_it_lets_pass_is_stayed():
    b = Body([QUIET, SAW, QUIET], HERE + [knock("10:05")]).run("10:30")  # 看到了，没过去、没说话：安静的一轮
    assert results_of(b) == [(PC, "stayed")] and b.placed == []  # 身体不替她过去


def test_a_knock_answered_with_words_that_did_not_get_out_is_stayed():
    """她没过去、在自己这边写了一句：这句说不出去（你不在客户端上），敲门的那台不能回"回了话"，照实回没来。"""
    b = Body([QUIET, SAW, ("等我一下。", [])], HERE + [knock("10:05")]).run("10:30")
    assert results_of(b) == [(PC, "stayed")] and b.placed == []
    assert b.out() == [("等我一下。", "face", NO_CLIENT)]


def test_a_knock_while_she_sleeps_or_tidies_is_answered_at_once_and_does_not_wake_her():
    """睡着、整理时敲门：单次不叫她（攒着，回到做事再给），当场回那台：睡着 asleep，整理 resting；连敲同类攒着的只留最新一条。"""
    b = Body([QUIET, SAW], HERE).run("10:01")
    b.core._act({"act": "sleep", "minutes": 60, "why": "self"})
    b.core.face._knock(at("10:02"), PC, received(at("10:02")))
    b.core.face._knock(at("10:02") + timedelta(seconds=10), PC, received(at("10:02") + timedelta(seconds=10)))
    assert results_of(b) == [(PC, "asleep"), (PC, "asleep")]
    assert len([x for x in b.core._q.held() if "敲了敲门" in x]) == 1 and not b.core._q.waiting()
    t = Body([QUIET, SAW], HERE).run("10:01")
    t.core._act({"act": "tidy", "why": "self"})
    t.core.face._knock(at("10:02"), PC, received(at("10:02")))
    t.core.face._knock(at("10:02") + timedelta(seconds=10), PC, received(at("10:02") + timedelta(seconds=10)))
    assert results_of(t) == [(PC, "resting"), (PC, "resting")]
    assert len([x for x in t.core._q.held() if "敲了敲门" in x]) == 1 and not t.core._q.waiting()


def test_three_knocks_in_window_wake_her_from_nap_and_replay():
    """小睡期间 60 秒内连敲 3 次吵醒：前两次回 asleep，第 3 次吵醒并按这一轮结果回那台；队列不堆重复敲门；回放零分叉。"""
    t0 = at("10:10")
    knocks = [Signal(t0 + timedelta(seconds=s), ev.KNOCK, PC, True, "knock") for s in (0, 15, 30)]
    sleep60 = ("", [("sleep", {"minutes": 60})])
    b = Body([QUIET, sleep60, GO, ("吵醒了", [])], HERE + knocks).run("10:30")
    assert results_of(b) == [(PC, "asleep"), (PC, "asleep"), (PC, "came")]
    ups = [e for e in b.events(ev.ACT) if e.payload.get("act") == "up"]
    assert any(e.payload.get("why") == "knock" for e in ups)
    stims = [e.payload["text"] for e in b.events(ev.STIMULUS) if "被敲门声吵醒了" in e.payload["text"]]
    assert len(stims) == 1 and stims[0].count("敲了敲门") == 1
    r = replay(b.log, reason="测试敲门吵醒回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_knocks_outside_window_do_not_wake_her():
    """三次敲门跨度超过 60 秒窗口：不吵醒，全回 asleep。"""
    t0 = at("10:10")
    knocks = [Signal(t0 + timedelta(seconds=s), ev.KNOCK, PC, True, "knock") for s in (0, 40, 80)]
    sleep60 = ("", [("sleep", {"minutes": 60})])
    b = Body([QUIET, sleep60, QUIET], HERE + knocks).run("10:30")
    assert results_of(b) == [(PC, "asleep"), (PC, "asleep"), (PC, "asleep")]
    assert b.core.doing().name == "SLEEP"


def test_forced_sleep_ignores_knocks_before_big_sleep_then_wakes_into_big_tidy():
    """昏睡（forced）未满 180 分钟敲不醒；满 180 分钟后不会因旧敲门误醒，此时再连敲 3 次进入大睡整理并回 resting。"""
    b = Body([QUIET, SAW], HERE).run("10:01")
    b.core._act({"act": "sleep", "minutes": 480, "why": "forced"})
    # 保护期最后一分钟敲的三下，到 13:01 仍在时间窗内，也不能补算。
    early = at("13:00")
    for s in (0, 10, 20):
        b.core.signals.deliver(Signal(early + timedelta(seconds=s), ev.KNOCK, PC, True, "knock"))
    b.run("13:01").run("13:05")
    assert results_of(b) == [(PC, "asleep"), (PC, "asleep"), (PC, "asleep")]
    assert b.core.doing().name == "SLEEP"
    # 满 180 分钟后再连敲 3 次：吵醒并先走大睡整理，第 3 下回 resting
    late = at("13:06")
    for s in (0, 10, 20):
        b.core.signals.deliver(Signal(late + timedelta(seconds=s), ev.KNOCK, PC, True, "knock"))
    b.run("13:07")
    assert results_of(b)[-3:] == [(PC, "asleep"), (PC, "asleep"), (PC, "resting")]
    assert any(e.payload == {"act": "tidy", "why": "big"} for e in b.events(ev.ACT))
    assert any("被敲门声吵醒了" in e.payload["text"] for e in b.events(ev.STIMULUS))


def test_a_knock_is_replayed():
    b = Body([QUIET, REST30, GO, ("来啦", [])], HERE + [knock("10:05")]).run("10:30")
    assert results_of(b) == [(PC, "came")] and b.out() == [("来啦", "face", None)]
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_the_channel_takes_a_knock_only_when_lit(channel):
    pc = channel.joined(PC)
    pc.send(json.dumps({"type": "knock"}))
    assert recv(pc) == {"type": "rejected", "about": "knock", "reason": "没亮信号，不收 knock"}
    pc.send(json.dumps({"type": "presence", "on": True}))
    pc.send(json.dumps({"type": "knock"}))
    channel.wait_for(3)
    assert [x[:4] for x in channel.pending()][-1] == (ev.KNOCK, PC, True, "knock")
    channel.pet.knock_result(PC, "stayed")
    assert recv(pc) == {"type": "knock_result", "result": "stayed"}


# ---- 以前窥屏那一段留下的：别的测试还在用的几样 ----

REST3 = ("", [("rest", {"minutes": 3})])  # 歇着时到的事攒着，不叫醒她
NOTHING = ("嗯。", [])


def test_saying_nothing_is_a_quiet_turn():
    """醒着时正文空着、什么都不调是安静的一轮（11-14），不算没想成。"""
    b = Body([QUIET, NOTHING], HERE).run("10:05")
    assert not b.events(ev.ERROR)
    assert [e.payload["content"] for e in b.events(ev.TURN)][0] == ""


def test_pictures_with_a_dir_are_read_from_their_own_folder(tmp_path):
    """刺激、工具结果里带 dir 的图（通话、他说话时的画面，在 images/peek）从那个目录读，没带的照旧从 images/web 读。"""
    (tmp_path / config.PEEK_IMAGES).mkdir()
    (tmp_path / "web").mkdir()
    (tmp_path / config.PEEK_IMAGES / "p.png").write_bytes(PNG)
    (tmp_path / "web" / "w.png").write_bytes(PNG)
    m = {"role": "user", "content": "看", "images": [{"file": "p.png", "type": "image/png", "dir": config.PEEK_IMAGES},
                                                      {"file": "w.png", "type": "image/png"}]}
    out = external.api_message(m, tmp_path)
    assert [part["type"] for part in out["content"]] == ["text", "image_url", "image_url"]
    assert "看不到" not in out["content"][0]["text"]


SCREEN_W, SCREEN_H = 160, 90  # 测试用的画面多大


def picture(width=SCREEN_W, height=SCREEN_H, color=0, fmt="JPEG"):
    """一张真图（通道按文件头查像素，假字节过不了），color 不同字节就不同、存成不同的文件。"""
    out = io.BytesIO()
    Image.new("RGB", (width, height), (color, 80, 120)).save(out, fmt)
    return {"format": fmt.lower(), "image": base64.b64encode(out.getvalue()).decode()}


def huge_png(width, height):
    """只有文件头的 PNG：几十个字节，声明 width×height 像素（解压炸弹的样子）。"""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IEND", b""))
    return {"format": "png", "image": base64.b64encode(data).decode()}


def jpeg_claiming(width, height):
    """一张小 JPEG，文件头（SOF0）里改成声明 width×height 像素。"""
    data = bytearray(base64.b64decode(picture()["image"]))
    sof = data.index(b"\xff\xc0")
    data[sof + 5:sof + 9] = struct.pack(">HH", height, width)
    return {"format": "jpeg", "image": base64.b64encode(bytes(data)).decode()}


# ---- 两路审查挑出来的（11-19 第 4 块开头） ----

def test_a_knock_is_answered_only_after_she_has_seen_it():
    """一轮只给她一件有事的：他亮"我在"和敲门同时到，先给的是"他在前了"，那一轮做完不回敲门；看到敲门的那一轮做完才回。"""
    b = Body([QUIET] * 6, [device("09:59", PC, True), presence("10:05", PC, True), knock("10:05")]).run("10:30")
    knocked = next(e for e in b.events(ev.STIMULUS) if "敲了敲门" in e.payload["text"])
    [answer] = [e for e in b.events(ev.KNOCK) if "result" in e.payload]
    assert answer.seq > knocked.seq and answer.payload["result"] == "stayed"


def test_going_there_and_speaking_in_the_same_turn_says_it_there():
    """同一轮里写了话又用「面对面」过去：「面对面」先于这一轮的话生效（先过去再说），话在那台说出来，跟着话的动作照做；
    结果照调用的先后记。回放一样。"""
    b = Body([QUIET, SAW, ("来啦", [("face", {"at": PC}), ("move", {"action": "指屏幕"})])], HERE,
             messages=[("10:05", "在吗")]).run("10:30")
    assert b.out() == [("来啦", "face", None)] and b.placed == [PC] and b.pet.poses == [("指屏幕", 5)]
    assert [e.payload["name"] for e in results(b.events())][-2:] == ["face", "move"]
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_a_knock_answered_by_chat_is_said():
    """她没过去，用「聊天·说」回了他：也算回了话（said）。"""
    b = Body([QUIET, SAW, ("", [("use", {"block": "聊天", "do": "说", "on": "在忙，晚点过去"})])],
             HERE + [knock("10:05")]).run("10:30")
    assert results_of(b) == [(PC, "said")] and b.placed == []


def test_sound_lines_keep_which_way_they_came():
    """一份里声音那几条的 from（11-26）：room、computer 照留，认不得的当没带；攒着的字不收 from。"""
    from collections import Counter

    from dfy.pet import _lines
    raw = [{"ago": 1, "text": "", "sound": "钢琴", "from": "computer"}, {"ago": 2, "text": "在吗", "sound": "", "from": "room"},
           {"ago": 3, "text": "", "sound": "风", "from": "窗外"}]
    got = _lines(raw, ("text", "sound"), "sound", Counter(), tagged=True)
    assert [x.get("from") for x in got] == [None, "room", "computer"]
    assert "from" not in _lines([{"ago": 1, "text": "字", "from": "room"}], ("text",), "notes", Counter())[0]



@pytest.mark.parametrize("vigor, energy, brief", [
    (30, 50, "体力有点累"),
    (50, 80, "精力太多"),
    (80, 10, "体力待不住、精力很困"),
    (50, 50, ""),
])
def test_dress_passes_only_nonempty_brief_to_jev(vigor, energy, brief):
    from unittest.mock import patch

    b = Body([GO, QUIET], HERE).run("10:10")
    b.core.rec(ev.FEEL_SET, {"vigor": vigor, "energy": energy})
    senses = b.core.senses
    with patch.object(senses, "body_language", wraps=senses.body_language) as language, \
            patch.object(senses.jev, "ask", wraps=senses.jev.ask) as ask:
        b.core.face.dress("我好开心，点头")
    language.assert_called_once()
    assert language.call_args.kwargs["feel"] == brief
    ask.assert_called_once()
    state = ask.call_args.args[0]
    if brief:
        assert state["它现在的状态"] == brief
    else:
        assert "它现在的状态" not in state
