"""离线回放器（第 13 节）：注入时钟，按事件表把一段生活用当前代码重跑一遍，逐条和原记录比对。

用来复现问题（代码没改，应当零分叉）和验证改动（代码改了，报告第一处分叉）。
只被 scripts/replay.py 调用，常驻入口不加载它，所以不算调试开关。

- 回放单位是一次进程的生命：从某条 boot 到下一条 boot。待发队列、插队标记只在内存里，重启就清空，
  从 boot 开始回放，内存状态正好对得上。boot 之前的事件原样抄进临时事件表，状态从那里折叠出来。
- 只回放 boot 记着 body=core 的段落，用 build_awake 重建。清醒期（v3，body=awake）、旧身体（v2 心跳）
  录的段落当前代码不回放：照实报出来，检出 boot 里记的那个代码版本（DFY_VERSION）再回放。
- 外界输入全按记录喂回去，全程不出网、不花钱：时钟、他的消息（按 message_in 的到达时间；关机前收件箱落盘的
  那几条到关机前才递进去）、群里的消息（group_in，同样按到达时间）、模型的原始响应（会话一轮、小脑、看图，都经 model_io 记了）、插件和搜索 / 抓取的
  返回（plugin_io）、消息发没发出去（message_out）、Discord 回应的结果、「群·听」取没取到听成什么（group_hear）。
  代码要发记录里没有的请求，就是分叉。
- 回放只读事件表，不写入调阅留痕，不告知她。
"""

import itertools
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

from . import config
from . import events as ev
from .capabilities import Capabilities, NEW_FIELDS
from .clock import Clock, SimClock
from .core import feel as feelmod
from .core.life import VOICE_ON
from .events import Event, EventLog
from .devices import SAID, Signal, Signals, replayed
from .groups import GroupBox, arrival as group_arrival
from .helper import ReplayHelper
from .images import PLACEHOLDER_PNG, is_mp4
from .inbox import Arrival, Inbox, SendError
from .llm import request_hash
from .paint import PaintError
from .phone import app_of
from .animate import AnimateError
from .compose import ComposeError
from .ear import EarError
from .voice import VoiceError, speakable
from .plugins import PluginError
from .recorder import Recorder
from .tools.external import WEB_IMAGES
from .web import WebError
from .wiring import build_awake

# 别的进程写进来的事件：回放时代码不会自己产生，到了位置原样抄进去。现在写的都带 ev.OUTSIDE；
# 历史遗留调阅事件、放回误删的条目只会从外面来，加这个标记以前的旧档案按种类认
EXTERNAL_KINDS = frozenset({ev.ACCESS, ev.RESTORE})
# 以前的身体会写、现在不写了的：到了位置原样抄进去
RETIRED_KINDS = frozenset({ev.VOICE_ZH})
# 开语音那句回话以前的写法：旧档里是哪一句，后续模型上下文里也保留哪一句，其他内容仍逐字对账
_OLD_VOICE_ON = ("之后出声说。日语出声，中文照旧出字；所在的那台出不了声也是打字。",
                 "之后出声说。日语能念，借得到中文嗓子时中文也能念。那台出不了声时就打字。")


def outside(e: Event) -> bool:
    """这一条是不是别的进程写进来的（scripts/heal.py 写的 sick、pending 和身体自己写的同种）。"""
    return e.kind in EXTERNAL_KINDS or bool(e.payload.get(ev.OUTSIDE))
# 回放时替网上的图占位的是 images.PLACEHOLDER_PNG（窥屏读字时原图不在也用它，所以定义在那边）
# 比对时不看的字段：代码版本本来就可能不同；提示词变了另列（见 Report.prompt_changes）。
# 清醒期会话开始时冻结进事件表的系统提示全文也不比：世界说明、人格改了，算提示词变了（照样从 model_io 报出来）。
IGNORED_KEYS = {ev.BOOT: {"version", "feel"}, ev.MODEL_IO: {"request_hash"}, ev.SESSION_START: {"system"},
                ev.HANDED: {"voice_by"}, ev.MESSAGE_OUT: {"voice_by"}}
# 身体量出来的数：一轮带的图有多重、在模型那边估成多少 token。回放时原图多半不在，带的是占位图，自己量的本来就不一样，
# 而脑子的余量、体力都从它们折出来。照原记录的记（原记录里没有就不记），同别的从外面来的东西一样
MEASURED_KEYS = {ev.TURN: {"image_bytes", "image_tokens"}}
# 后来才记的键：回放加这些键之前录的段落，原记录里没有就不算分叉；原记录里有，照常比
ADDED_KEYS = {ev.SESSION_START: {"tool_names"}, ev.STIMULUS: {"accessed", "sensed", "recalled"}, ev.SESSION_END: {"night"},
              ev.PENDING: {"cue", "kind"},
              ev.PEEK_FRAME: {"received"}, ev.DEVICE: {"received"}, ev.PRESENCE: {"received"},
              ev.KNOCK: {"received"}, ev.CRISIS: {"where"}, ev.TOOL_RESULT: {"read_block"},
              ev.TURN: {"tool_choice"}, ev.SENSE: {"tone"},
              ev.HANDED: {"voice_tone"}, ev.MESSAGE_OUT: {"voice_tone"}, ev.CALL: {"pace"}, ev.SCENE: {"id"},
              ev.DRAW: {"by"}, ev.BOOT: {"painters", "assist"} | NEW_FIELDS}


class Divergence(Exception):
    def __init__(self, why: str, expected: Event | None, got: Event | None):
        super().__init__(why)
        self.why = why
        self.expected = expected
        self.got = got


class EndOfRecord(Exception):
    """原记录到这里就没了（进程被停掉、或者是正在跑的那一段），回放还想接着写。"""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class NotReplayable(ValueError):
    pass


@dataclass
class PromptChange:
    role: str
    at: datetime


@dataclass
class Report:
    boot_seq: int
    started_at: datetime
    ended_at: datetime
    original_version: str | None
    current_version: str | None
    total: int  # 这一段原记录有多少条事件
    compared: int = 0  # 对上了多少条
    divergence: Divergence | None = None
    truncated: str | None = None  # 原记录到头后回放还想写的事件类型
    prompt_changes: list[PromptChange] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.divergence is None


class ReplayClock(SimClock):
    def advance_to(self, t: datetime) -> None:
        if t > self._now:
            self._now = t.astimezone(timezone.utc)


class ReplayRecorder(Recorder):
    """代码每写一条事件，就先把时钟拨到原记录里那一条的时间，写完立刻比对。"""

    def __init__(self, log: EventLog, clock: ReplayClock, expected: list[Event]):
        super().__init__(log, clock)
        self.expected = expected
        self.cursor = 0
        self.prompt_changes: list[PromptChange] = []
        self._stop: Exception | None = None

    def __call__(self, kind: str, payload: dict) -> Event:
        self._check()
        self.inject_external()
        if self.cursor >= len(self.expected):
            self._halt(EndOfRecord(kind))
        exp = self.expected[self.cursor]
        self.clock.advance_to(exp.ts)
        measured = MEASURED_KEYS.get(kind, set()) if kind == exp.kind else set()
        if measured:
            payload = ({k: v for k, v in payload.items() if k not in measured}
                       | {k: exp.payload[k] for k in measured if k in exp.payload})
        if kind == exp.kind == ev.TOOL_RESULT and payload["name"] == "face":
            for old in _OLD_VOICE_ON:
                if old in exp.payload["content"]:
                    payload = payload | {"content": payload["content"].replace(VOICE_ON, old, 1)}
        e = super().__call__(kind, payload)
        why = differ(exp, e)
        if why:
            self._halt(Divergence(why, exp, e))
        self.cursor += 1
        return e

    def inject_external(self) -> None:
        while self.cursor < len(self.expected) and (outside(self.expected[self.cursor])
                                                    or self.expected[self.cursor].kind in RETIRED_KINDS):
            self.log.copy_in([self.expected[self.cursor]])
            self.sync()
            self.cursor += 1

    def media_event(self) -> Event | None:
        """只在轮到这条记录时交回创作结果，不能抢在中途收到的消息前面。"""
        return self.expected[self.cursor] if self.cursor < len(self.expected) else None

    def peek(self) -> Event:
        """原记录里接下来的那一条（不管是哪种）。"""
        self._check()
        self.inject_external()
        if self.cursor >= len(self.expected):
            self._halt(EndOfRecord("（往下看）"))
        return self.expected[self.cursor]

    def ahead(self, kind: str, match) -> Event | None:
        """原记录里往后第一条这种、match(payload) 为真的事件；没有就是 None。"""
        return next((e for e in self.expected[self.cursor:] if e.kind == kind and match(e.payload)), None)

    def next_expected(self, kind: str) -> Event:
        """代码要从外界拿东西（模型响应、插件返回、发没发出去）时，原记录里下一条必须正好是它。"""
        self._check()
        self.inject_external()
        exp = self.expected[self.cursor] if self.cursor < len(self.expected) else None
        if exp is None:
            self._halt(EndOfRecord(kind))
        if exp.kind != kind:
            self._halt(Divergence(f"代码在这里要{_KIND_LABEL.get(kind, kind)}，原记录里这一步是 {exp.kind}", exp, None))
        return exp

    def _check(self) -> None:
        if self._stop is not None:
            raise self._stop

    def _halt(self, stop: Exception):
        self._stop = stop
        raise stop


_KIND_LABEL = {ev.MODEL_IO: "调模型", ev.PLUGIN_IO: "调插件"}
_PROVIDERS = {config.DEEPSEEK_URL: "deepseek", config.JEV_URL: "openrouter", config.ANTHROPIC_URL: "anthropic",
              config.GEMINI_DECISION_URL: "google", **{p["url"]: name for name, p in config.ASSIST_PROVIDERS.items()}}


class ReplayTransport(httpx.BaseTransport):
    """把记录下来的原始响应按顺序喂回去。"""

    def __init__(self, rec: ReplayRecorder):
        self._rec = rec

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        exp = self._rec.next_expected(ev.MODEL_IO)
        provider = _PROVIDERS.get(str(request.url))
        if exp.payload.get("provider") != provider:
            self._rec._halt(Divergence(f"代码在调 {provider}，原记录这里调的是 {exp.payload.get('provider')}", exp, None))
        if request_hash(json.loads(request.content)) != exp.payload.get("request_hash"):
            self._rec.prompt_changes.append(PromptChange(exp.payload.get("role", "?"), exp.ts))
        if exp.payload.get("exc"):
            cls = getattr(httpx, exp.payload["exc"], None)
            if not (isinstance(cls, type) and issubclass(cls, httpx.TransportError)):
                cls = httpx.TransportError
            raise cls(exp.payload.get("error", ""), request=request)
        return httpx.Response(exp.payload["status"], content=exp.payload["body"].encode("utf-8"), request=request)


class ReplayPlugins:
    """插件的工具清单和调用结果按记录喂回去。"""

    def __init__(self, rec: ReplayRecorder, names: list[str]):
        self._rec = rec
        self.names = tuple(names)

    def list_tools(self) -> dict:
        return self._expect("list", None, None)["result"]

    def call(self, plugin: str, tool: str, args: dict) -> dict:
        p = self._expect("call", plugin, tool)
        if "error" in p:
            raise PluginError(p["error"])
        result = p["result"]
        if result.get("images"):
            # 图的字节没进档案（plugins.loggable）：换成一张占位的小图。看图那次调用的提示词因此对不上，
            # 归进"提示词变了、输出照旧喂回去"，不算分叉
            result = result | {"images": [{"data": PLACEHOLDER_PNG, "mime": "image/png", "logged": x}
                                          for x in result["images"]]}
        return result

    def _expect(self, op: str, plugin: str | None, tool: str | None) -> dict:
        exp = self._rec.next_expected(ev.PLUGIN_IO)
        p = exp.payload
        if p.get("op") != op or (op == "call" and (p.get("plugin"), p.get("tool")) != (plugin, tool)):
            was = p.get("op") if p.get("op") == "list" else f"调 {p.get('plugin')}.{p.get('tool')}"
            now = "列插件能力" if op == "list" else f"调 {plugin}.{tool}"
            self._rec._halt(Divergence(f"代码在这里要{now}，原记录这里是{was}", exp, None))
        return p


class ReplayWeb:
    """搜索 / 抓取按记录喂回去：代码在这儿要调 Search / Fetch，原记录里下一条必须正好是它。"""

    def __init__(self, rec: ReplayRecorder):
        self._rec = rec

    def search(self, query: str, count: int) -> dict:
        return self._expect("search")

    def fetch(self, url: str) -> dict:
        return self._expect("fetch")

    def _expect(self, tool: str) -> dict:
        exp = self._rec.next_expected(ev.PLUGIN_IO)
        p = exp.payload
        if p.get("op") != "call" or (p.get("plugin"), p.get("tool")) != ("deepseek", tool):
            was = p.get("op") if p.get("op") == "list" else f"调 {p.get('plugin')}.{p.get('tool')}"
            now = "搜网上" if tool == "search" else "看网页"
            self._rec._halt(Divergence(f"代码在这里要{now}，原记录这里是{was}", exp, None))
        if "error" in p:
            raise WebError(p["error"])
        return p["result"]


def replay_sender(rec: ReplayRecorder):
    """消息发没发出去按记录给：原来没发出去的，这次也发不出去；发出去了的交回记着的编号。"""
    def send(text: str, image: dict | None = None, to: str | None = None, app: str | None = None,
             **_) -> list[str]:
        p = rec.next_expected(ev.GROUP_OUT if to else ev.MESSAGE_OUT).payload
        if p.get("failed"):
            raise SendError(p["failed"])
        return p.get("platform_ids", [])

    return send


class ReplayVoice:
    """念的服务按记录作答：真发那一刻才念，原记录里紧接着的就是这一段的 handed（交给那台了）或
    message_out（没送到），照它记着的 voice / voice_failed 作答，不再念（没送到的那段原来念了、记里没留 voice，按 0 秒给）。"""

    def __init__(self, rec: ReplayRecorder):
        self._rec = rec

    def can_say(self, text: str) -> bool:
        """现在念得出来的，和原来念了、现在不念了的（中文、夹着假名的中文，以前会念），都算。原来念没念看这一段记着的
        语音和静音标记；没送到的会去掉 voice，但判过语气的记录还在。"""
        if speakable(text):
            return True
        for e in self._rec.expected[self._rec.cursor:]:
            if e.kind in (ev.HANDED, ev.MESSAGE_OUT):
                return not {"voice", "voice_failed", "muted"}.isdisjoint(e.payload)
            if e.kind == ev.SENSE and e.payload["question"] == "body" and "tone" in (e.payload.get("answers") or {}):
                return True
        return False

    def say(self, text: str, **_) -> tuple[bytes, float]:
        p = self._rec.peek().payload
        if "voice_failed" in p:
            raise VoiceError(p["voice_failed"])
        return b"", p.get("voice", 0.0)


class ReplayPet:
    """桌宠通道不连客户端：去哪台不用告诉谁；她的话发没发出去按记录给，原来没送到的，这次也送不到；
    看屏幕看到的按记录给，截图从图片目录读回原图。"""

    def __init__(self, rec: ReplayRecorder, images_dir: Path, signals: Signals, writes: bool = False):
        self._rec = rec
        self.writes = writes  # 原跑接没接替客户端判画面、写字的那一层（boot 记着 writes）
        self._images = images_dir / WEB_IMAGES
        self._signals = signals

    def bubble(self, text: str, image: dict | None = None, look: dict | None = None, voice: bytes | None = None,
               id: str | None = None, muted: bool = False) -> None:
        """送没送到按原记录：交给那台了是 handed，没送到是一条 failed 的 message_out。送到了的，那台后来回的
        "说了"/"没放"（记在这一段的 message_out 里，带 received）这时按它到的时刻投回信号队列，同真客户端
        先收气泡、后回声；原来没回的（过了截止、关机）不投。"""
        e = self._rec.peek()
        if e.kind == ev.MESSAGE_OUT and e.payload.get("failed"):
            raise SendError(e.payload["failed"])
        back = self._rec.ahead(ev.MESSAGE_OUT, lambda p: p.get("id") == id and "received" in p) if id else None
        if back is not None:
            p = back.payload
            why = "dropped" if p.get("held") else "gone" if p.get("unsure") else "spoken"
            self._signals.deliver(Signal(datetime.fromisoformat(p["received"]), SAID, p.get("device", ""),
                                         not p.get("failed"), why, {"id": id}))

    def hush(self, device: str) -> None:
        pass  # 那台丢下了哪几段，交气泡时已经按记录投回去了

    def typing(self, on: bool) -> None:
        pass

    def knock_result(self, device: str, result: str) -> None:
        pass

    def place(self, device: str | None) -> None:
        pass

    def actions(self) -> dict[str, dict]:
        return self._rec.next_expected(ev.PET_ACTIONS).payload["devices"]

    def pose(self, action: str, seconds: int) -> None:
        p = self._rec.next_expected(ev.POSE).payload
        if "error" in p:
            raise SendError(p["error"])

    def point(self, box: list[float], seconds: int) -> None:
        self.pose("", seconds)  # 同一条 pose 记录（动作和框一起做时也只记一条）

    def react(self, action: str) -> None:
        pass

    def recorded(self, say_ids: list[str]) -> None:
        pass

    def state(self, awake: bool, activity: str, voice: bool = False, scene: str = "") -> None:
        pass

    def look(self, device: str, notes: bool = True) -> dict:
        """心跳要的一份按原记录给（记下的 scene，why asked）：图只是引用，原图在不在都照记下的说。"""
        p = self._rec.next_expected(ev.SCENE).payload
        if "error" in p:
            raise SendError(p["error"])
        return {k: p[k] for k in ("main", "board", "notes", "sound", "refused", "bad", "missed", "board_bad") if k in p}

    def call(self, device: str | None, see: bool = False, hear: bool = False, pace=None) -> None:
        pass

    def saw(self, device: str, scene_id: str | None = None) -> None:
        pass


def _original(rec: ReplayRecorder, event: Event, directory: Path, key: str = "file") -> bytes:
    """创作结果必须能和原件对上。原件丢了就停在这一笔，不造替代品。"""
    name = event.payload[key]
    try:
        return (directory / name).read_bytes()
    except OSError as exc:
        rec._halt(Divergence(f"创作原件读不到：{name}（{exc}）", event, None))


class ReplayPainter:
    """画画照 draw 读原件。接过哪几家照 boot 记的 painters，12-13 以前的只有 GPT。"""

    def __init__(self, rec: ReplayRecorder, images_dir: Path, names: tuple[str, ...] = ("GPT",)):
        self._rec = rec
        self._dir = images_dir / WEB_IMAGES
        self.names = names

    def draw(self, by: str, prompt: str, shape: str, refs: list) -> dict:
        event = self._rec.next_expected(ev.DRAW)
        p = event.payload
        if "save_error" in p:
            return {k: p[k] for k in ("save_error", "usage", "cost")}
        if "file" not in p:
            raise PaintError(p["error"], spent={k: p[k] for k in ("usage", "cost") if k in p})
        data = _original(self._rec, event, self._dir)
        return {"data": data, "usage": p.get("usage") or {}, "cost": p.get("cost", 0.0)}


class ReplayAnimator:
    """让图动起来照 animate 读原来的 mp4 和 GIF。"""

    def __init__(self, rec: ReplayRecorder, images_dir: Path):
        self._rec = rec
        self._dir = images_dir / WEB_IMAGES

    def animate(self, prompt: str, image: tuple, seconds: int) -> dict:
        event = self._rec.next_expected(ev.ANIMATE)
        p = event.payload
        if "save_error" in p:
            return {"save_error": p["save_error"], "cost": p["cost"]}
        if "file" not in p:
            raise AnimateError(p.get("error", ""), cost=p.get("cost"))
        clip = _original(self._rec, event, self._dir)
        if not is_mp4(clip):
            self._rec._halt(Divergence("动图原件不是可识别的 MP4", event, None))
        return {"video": clip, "gif": _original(self._rec, event, self._dir, "gif"),
                "cost": p.get("cost", 0.0)}


class ReplayComposer:
    """作曲照 compose 从 images/music 读原件。"""

    def __init__(self, rec: ReplayRecorder, images_dir: Path, sound_enabled=False, instrumental_enabled=False):
        self._rec = rec
        self._dir = images_dir / config.COMPOSED_IMAGES
        self.sound_enabled = sound_enabled
        self.instrumental_enabled = instrumental_enabled

    def sound(self, prompt, seconds, *, instrumental=False):
        return self.compose(prompt, "")

    def model_for(self, refs) -> str | None:
        # 作曲一次只接一首。发起和返回之间可能隔着其他事，也可能还没交回就停机了。
        event = self._rec.ahead(ev.COMPOSE, lambda _: True)
        return event.payload.get("model") if event else None

    def compose(self, prompt: str, lyrics: str, refs: list = ()) -> dict:
        event = self._rec.next_expected(ev.COMPOSE)
        p = event.payload
        if "save_error" in p:
            return {"save_error": p["save_error"]}
        if "file" not in p:
            raise ComposeError(p.get("error", ""))
        data = _original(self._rec, event, self._dir)
        return {"data": data, "type": p["type"], "text": p.get("text", "")} | {
            k: p[k] for k in ("export_error",) if k in p}


class ReplayEar:
    """替她听按记录喂回去：原记录里下一条必须正好是 listen。音频的字节没进档案，不用。
    他的语音是聊天软件那边听的，听写已经在 message_in 的正文里，回放不经这里。"""

    def __init__(self, rec: ReplayRecorder):
        self._rec = rec

    def listen(self, data: bytes, want: str = "", **_) -> dict:
        p = self._rec.next_expected(ev.LISTEN).payload
        if "error" in p:
            raise EarError(p["error"], p.get("cost", 0.0))
        return {"tags": []} | {k: p.get(k) for k in ("text", "compare", "tags", "seconds", "cut", "cost", "usage",
                                                      "compare_error", "tags_error") if k in p}


def replay_reactor(rec: ReplayRecorder):
    """回应的结果从原记录读取，回放不连聊天软件（记的 plugin 是那条消息所在的软件）。"""
    def react(message_id: str, emoji: str, channel: str | None = None) -> None:
        payload = rec.next_expected(ev.PLUGIN_IO).payload
        if (payload.get("plugin"), payload.get("tool")) != (app_of(message_id), "react"):
            rec._halt(Divergence(f"代码要回应 {app_of(message_id)} 上的消息，但原记录不是回应", None, None))
        if payload.get("error"):
            raise SendError(payload["error"])
    return react


def replay_unsender(rec: ReplayRecorder):
    """撤回的结果从原记录读取，回放不连聊天软件。"""
    def unsend(platform_ids: list[str], channel: str | None = None) -> None:
        payload = rec.next_expected(ev.PLUGIN_IO).payload
        if (payload.get("plugin"), payload.get("tool")) != (app_of(platform_ids[0]), "unsend"):
            rec._halt(Divergence(f"代码要撤回 {app_of(platform_ids[0])} 上的消息，但原记录不是撤回", None, None))
        if payload.get("error"):
            raise SendError(payload["error"])
    return unsend


def replay_poker(rec: ReplayRecorder):
    """戳一戳的结果从原记录读取，回放不连聊天软件。"""
    def poke(user_id: str | None = None, channel: str | None = None) -> None:
        payload = rec.next_expected(ev.PLUGIN_IO).payload
        if (payload.get("plugin"), payload.get("tool")) != ("qq", "poke"):
            rec._halt(Divergence("代码要在 QQ 上戳一戳，但原记录不是戳一戳", None, None))
        if payload.get("error"):
            raise SendError(payload["error"])
    return poke


def replay_avatar(rec: ReplayRecorder):
    """取头像的结果从原记录读取，回放不连聊天软件。"""
    def avatar(user_id: str, channel: str) -> dict:
        payload = rec.next_expected(ev.PLUGIN_IO).payload
        if (payload.get("plugin"), payload.get("tool")) != (app_of(channel), "avatar"):
            rec._halt(Divergence(f"代码要在 {app_of(channel)} 上取头像，但原记录不是取头像", None, None))
        if payload.get("error"):
            raise SendError(payload["error"])
        return payload["result"]
    return avatar


def replay_hearer(rec: ReplayRecorder):
    """「群·听」的结果按记录给（group_hear）：不连聊天软件、不再听写；原来没取到、没听成的这次也一样
    （照记录交回 error，下载下来了的带着 voice）。"""
    def hear(channel: str, platform_id: str, voice: dict) -> dict:
        p = rec.next_expected(ev.GROUP_HEAR).payload
        return {k: p[k] for k in ("text", "voice", "error") if k in p}
    return hear


def replay(source: EventLog, *, reason: str = "", boot: int = -1,
           persona=None, clock: Clock | None = None, images_dir: Path = config.IMAGES_DIR) -> Report:
    """回放 source 里第 boot 次启动（默认最后一次）的那一段。纯只读，不往档案写留痕。
    images_dir 是他发来的图存在哪：看图时把同一张图原样喂回去；回放备份时指到备份里解出来的 images/。"""
    del reason, clock  # 保留可选参数兼容既有测试调用，不再要求理由或写留痕
    boots = list(source.of_kinds(ev.BOOT))
    if not boots:
        raise NotReplayable("事件表里没有 boot 事件")
    try:
        start = boots[boot]
    except IndexError as e:
        raise NotReplayable(f"只有 {len(boots)} 次启动，没有第 {boot} 次") from e
    nth = boots.index(start) + 1
    nxt = boots[nth] if nth < len(boots) else None
    if start.payload.get("body") != config.CORE_BODY:
        # 清醒期（body=awake）、旧身体（v2 心跳，没记 body）录的：当前代码只有 core
        old_kernel = start.payload.get("body") == "awake"
        who_, before = ("旧内核", "11-18 删旧内核之前") if old_kernel else ("旧身体", "v3 切换之前")
        version = start.payload.get("version")
        raise NotReplayable(f"第 {nth} 次启动这段是{who_}录的，请检出 boot 里记的版本 {version} 再回放"
                            if version else f"第 {nth} 次启动这段是{who_}录的，boot 里没记代码版本："
                                            f"请检出{before}的版本再回放")
    upto = source.last().seq

    # 只读这一段：之前的原样抄进临时事件表（不在内存里攒着），之后的不读
    segment = list(itertools.takewhile(lambda e: e.seq <= upto and (nxt is None or e.seq < nxt.seq),
                                       source.since(start.seq - 1)))
    calls = sum(e.kind == ev.MODEL_CALL for e in segment)
    ios = sum(e.kind == ev.MODEL_IO for e in segment)
    if calls > ios:
        raise NotReplayable("这一段没有模型的原始输出（model_io），是加回放器之前录的，没法回放")

    try:
        caps = Capabilities.from_boot(start.payload, segment)
    except (TypeError, ValueError) as e:
        raise NotReplayable(f"无法还原启动能力：{e}") from e
    tmp = EventLog(":memory:")
    tmp.copy_in(itertools.takewhile(lambda e: e.seq < start.seq, source.all()))
    rclock = ReplayClock(start.ts)
    rec = ReplayRecorder(tmp, rclock, segment)
    received = [e for e in segment if e.kind in (ev.MESSAGE_IN, ev.REACTION_IN, ev.MEDIA_IN)]
    # 关机前收件箱落盘时才记下的（shutdown）：原来那一刻才收进来，回放也到关机前才递进收件箱
    inbox = Inbox([_arrival(e) for e in received if not e.payload.get("shutdown")])
    # 群里的（第 6 节"群聊"）同样按到达时间预先放进群信箱；关机前落盘的到关机前才放
    grouped = [e for e in segment if e.kind == ev.GROUP_IN]
    groups = GroupBox(inbox.wake, [group_arrival(e.payload) for e in grouped if not e.payload.get("shutdown")])
    # 设备来去、亮熄信号（第 17 节）照记下的时间递进队列；接过桌宠通道的（boot 记着 pet）才有 go_to，客户端不连
    signals = Signals(inbox.wake, replayed(segment))
    pet = ReplayPet(rec, images_dir, signals, caps.writes) if caps.pet else None
    plugins = ReplayPlugins(rec, caps.plugins) if caps.plugins else None
    life = build_awake(tmp, rclock, deepseek_key="replay", transport=ReplayTransport(rec),
                       openrouter_key="replay" if caps.jev else "", decision_key="replay" if caps.decision else "",
                       inbox=inbox, persona=persona, rec=rec, plugins=plugins, sender=replay_sender(rec),
                       images_dir=images_dir, web=ReplayWeb(rec), reactor=replay_reactor(rec), unsender=replay_unsender(rec),
                       poker=replay_poker(rec), hearer=replay_hearer(rec), avatar=replay_avatar(rec),
                       signals=signals, pet=pet, groups=groups,
                       anthropic_key="replay" if caps.claude_look or (caps.night_check and not caps.assist) else "",
                       night_check=caps.night_check, claude_look=caps.claude_look,
                       assist=caps.assist, assist_key="replay",
                       helper_=ReplayHelper(caps.helper, [
                           (e.ts, e.payload) for e in segment if e.kind == ev.HELPER and e.payload["op"] in ("step", "done")
                           and not e.payload.get("broken")]) if caps.helper else None,
                       media_async=caps.media_async, media_replay=rec.media_event, chat_apps=tuple(caps.chat_apps),
                       painter=ReplayPainter(rec, images_dir, tuple(caps.painters)) if caps.draw else None,
                       composer=ReplayComposer(rec, images_dir, caps.sound, caps.instrumental) if caps.compose else None,
                       animator=ReplayAnimator(rec, images_dir) if caps.animate else None,
                       ear=ReplayEar(rec) if caps.listen else None,
                       # 身体拼的图（网上的动图分镜）不往线上数据目录写：只按输入算名字
                       # （同样的输入同样的名字），模型那边按记录喂回
                       write_boards=False,
                       # 她的声音：接过（boot 记着 voice）才有，念的按记录作答
                       voice=ReplayVoice(rec) if caps.voice else None)
    life.aide.read_plans = caps.read_plan  # 旧档没有补读入口，名片和交付消息照当时的走
    report = Report(start.seq, start.ts, segment[-1].ts, start.payload.get("version"), life.version, len(segment))
    try:
        # 体力、精力照原来那次启动用的率算（没记率的旧 boot 接着用它之前的），不照 config 里现在的：
        # 不然指针走得不一样，强制歇、睡的那几下对不上。回放这边记的 feel 就是抄来的，不比
        life.boot(feelmod.boot_rates(start.payload, rec.state.feel.rates))
        for t in _noticed(segment):
            life.run_until(t)
            rec.inject_external()
        # 这一段是被好好关掉的：跑到关机那一刻，照样记一笔关机
        last = next((e for e in reversed(segment) if not outside(e)), segment[-1])
        if last.kind == ev.SHUTDOWN:
            life.run_until(last.ts)
            for e in received:
                if e.payload.get("shutdown"):
                    inbox.put(_arrival(e))  # 原样放回：带着的每一项都在（以前一项项抄，漏了 app、seen、heard）
            for e in grouped:
                if e.payload.get("shutdown"):
                    groups.deliver(group_arrival(e.payload))
            life.shutdown(last.payload["why"])
        else:
            life.run_until(segment[-1].ts + config.REPLAY_TIME_TOLERANCE)
        rec.inject_external()
        if rec.cursor < len(segment):
            missing = segment[rec.cursor]
            raise Divergence(f"回放跑到原记录结束的时间，还差 {len(segment) - rec.cursor} 条没出现", missing, None)
    except Divergence as d:
        report.divergence = d
    except EndOfRecord as x:
        report.truncated = x.kind
    finally:
        report.compared = rec.cursor
        report.prompt_changes = rec.prompt_changes
        tmp.close()
    return report


def _noticed(segment: list[Event]) -> list[datetime]:
    """别的进程半路写进来的（scripts/heal.py 放开她时那句 pending 这样），原来的身体是下一圈才看到的：常驻入口一段一段地跑
    （dfy/__main__.py 的 live），每段开头都转一圈。回放一口气跑完，没有这些圈；就在原来的身体看到以后写下的第一条那一刻停一下，
    抄进去再接着跑。多转的一圈什么都不写（常驻入口本来就多转这些圈）。"""
    out = set()
    for i, e in enumerate(segment):
        if outside(e):
            after = next((x for x in segment[i + 1:] if not outside(x)), None)
            if after is not None:
                out.add(after.ts)
    return sorted(out)


def _arrival(e: Event) -> Arrival:
    """一条记下的私信（回应、延迟预览）还原成当初到达收件箱的样子。"""
    p = e.payload
    return Arrival(datetime.fromisoformat(p["arrived_at"]), p["text"],
                   datetime.fromisoformat(p["sent_at"]) if p.get("sent_at") else None,
                   tuple(p.get("images", ())), p.get("context", ""), p.get("platform_id", ""),
                   {ev.REACTION_IN: "reaction", ev.MEDIA_IN: "media"}.get(e.kind, "message"),
                   p.get("device", ""), p.get("say_id", ""), p.get("retracts", 0), tuple(p.get("voices", ())),
                   p.get("app", ""), p.get("seen"), bool(p.get("heard")), p.get("reply_to", ""), bool(p.get("more")),
                   tuple(p.get("files", ())), p.get("board"), p.get("around") or {})


# ---- 比对 ----

def differ(exp: Event, got: Event) -> str | None:
    """两条事件对不上就说哪里不同；对得上返回 None。"""
    if exp.kind != got.kind:
        return f"原来是 {exp.kind}，现在是 {got.kind}"
    if abs(exp.ts - got.ts) > config.REPLAY_TIME_TOLERANCE:
        return f"{exp.kind} 的时间差了 {abs(exp.ts - got.ts)}"
    ignored = IGNORED_KEYS.get(exp.kind, set())
    added = ADDED_KEYS.get(exp.kind, set()) - set(exp.payload)
    a = {k: v for k, v in exp.payload.items() if k not in ignored}
    b = {k: v for k, v in got.payload.items() if k not in ignored and k not in added}
    path = _first_difference(a, b, "")
    return None if path is None else f"{exp.kind} 的内容不同：{path or '整条'}"


def _first_difference(a, b, path: str) -> str | None:
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                return f"{path}{k}（只有一边有）"
            d = _first_difference(a[k], b[k], f"{path}{k}.")
            if d is not None:
                return d
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{path.rstrip('.')}（长度 {len(a)} → {len(b)}）"
        for n, (x, y) in enumerate(zip(a, b)):
            d = _first_difference(x, y, f"{path}{n}.")
            if d is not None:
                return d
        return None
    if isinstance(a, bool) or isinstance(b, bool):
        return None if a == b else path.rstrip(".")
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        tol = config.REPLAY_TIME_TOLERANCE.total_seconds() if path.rstrip(".").endswith("_seconds") else 1e-9
        return None if math.isclose(a, b, rel_tol=1e-6, abs_tol=tol) else path.rstrip(".")
    if isinstance(a, str) and isinstance(b, str) and a != b:
        ta, tb = _as_time(a), _as_time(b)
        if ta and tb and abs(ta - tb) <= config.REPLAY_TIME_TOLERANCE:
            return None
    return None if a == b else path.rstrip(".")


def _as_time(s: str) -> datetime | None:
    if len(s) < 19 or "T" not in s:
        return None
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo else None
