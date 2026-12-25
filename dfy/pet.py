"""桌宠通道（设计文档第 17 节；协议在 docs/桌宠客户端交接.md）：几台设备的客户端经 WebSocket 连身体。

收：每台连上先发 hello（设备名、动作清单，dfy/pet_protocol.py 校验）；之后的 presence、privacy 化成事实投进 dfy/devices.py 的
   队列，由主线程记事件。一台收到 presence 才算能去（开着隐私模式的发的是 privacy on，那台对它来说不存在）。
   断线不立刻算走：放一条"这台不能去了"，时间定在断线时刻加宽限，宽限内同一台重连、发了 presence 就撤回。
   say（他当面说的话）：亮着信号、没开隐私模式的哪一台都收，进收件箱（和 Discord 的私信同一个）；
   主线程记进档案（message_in）以后才回 ack（recorded）：收件箱只在内存里，先回 ack 再崩，这一句就丢了，
   客户端也不会再发。按 id 去重（客户端没等到 ack 会重发，身体重启后也认得之前的，dfy/__main__.said_ids）：
   记下了的重发直接回 ack，还在收件箱里的不再收，记下时一起回。
   他那头给什么（give）：画面（屏幕、摄像头，还是不给）、开没开麦克风、放不放她的声音，化成事实投进队列。手机不带动作清单、
   不发 presence，hello 里说了 speech 的一连上就算一台客户端、他就在跟前（开着应用就算）。
   通话：开着通话的那台自己挑画面和声音，挑出来的一份（scene）送来：主图、之前几张拼的小图、
   攒着的字、这段时间的声音写成的字，逐项校验（_scene_detail），图存进 images/peek（只留一天、不进备份），
   作为一条信号交给主线程。他对着麦克风说的、打的字都走 say，可以带当时的画面（同样存进 images/peek）。
   ask（dfy/relay.py）：客户端要身体替它问一道判断、写一段字。另起线程问，答案（answer）当场回给那台，
   结果和花费作为一条信号进队列，由主线程记；同时在问的、一分钟里问的都有上限（每一次都花钱，客户端不可信）。
   spoken / dropped：那台放完一条气泡、插话后丢下没放的，按交出去的先后投进队列。
发：它到了哪台（place）就给那台发 here on、原来那台发 here off；开着隐私模式的那台什么都不发。
   她的话（bubble，带编号）、"正在说"（typing）只发给它在的那台；那台断着（宽限里、或刚开了隐私模式）就抛
   SendError，这一条照实记没说出去，原因里不提隐私模式。他插话时叫交出去还没放的那几台停（hush）。
   通话（call，带她那头收不收画面、声音）：发给开着通话的那台，那台连回来、通话还开着就补发。要一份（look，心跳）：
   发给那台，在主线程上等它回带同一个 req 的 scene，最多 PET_LOOK_TIMEOUT_SECONDS 秒。
   动作（pose）、框出一块（point）也只发给它在的那台；待机样子（state，带她说话用不用语音）发给连着的每一台
   （开着隐私模式的不发），记着最近一次，连上、它到了新的那台、关掉隐私模式时补发。

websockets 的同步服务端跑在自己的线程里，每个连接一个线程。同一个设备名的新连接顶掉旧的；
旧连接收尾时已经不是登记着的那个，不算断线。客户端一侧不可信，协议字段和音画由 pet_protocol 校验，坏的照实回 rejected。
推一条有时限（_deliver）：对端卡住时 websockets 的发送和心跳会一起堵着，主线程不能跟着等，超时就掐断那个连接、按断线算。
"""

import base64
import hmac
import json
import logging
import secrets
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import Server, ServerConnection, serve

from . import config, images
from . import events as ev
from . import pet_protocol as protocol
from .cache import remember
from .clock import Clock
from .core import labels
from .devices import SAID, Signal, Signals, received
from .inbox import Inbox
from .outbox import SendError
from .pet_protocol import check_hello, check_say
from .pet_protocol import lines as _lines
from .pet_protocol import sound_pcm as _sound_pcm
from .ws_send import parse_frame
from .ws_send import send as ws_send

log = logging.getLogger(__name__)

PROTOCOL_VERSION = protocol.PROTOCOL_VERSION


@dataclass
class _Look:
    """一次要一份：问的是哪台、她那头收不收画面和声音（问的那一刻的通话）、回来的结果（_scene_detail 的形状）。"""
    device: str
    see: bool = True
    hear: bool = True
    done: threading.Event = field(default_factory=threading.Event)
    result: dict | None = None


@dataclass
class _Device:
    conn: ServerConnection
    actions: dict = field(default_factory=dict)  # hello 里校验过的动作清单
    privacy: bool = False  # 隐私模式开着：这台对它来说不存在，什么都不发给它
    shown: bool = False  # 这个连接报过"能去了"（收到过 presence）
    lit: bool = False  # 亮着"我在"信号
    camera: bool = False  # hello 里说这台有摄像头（11-11）：才能给 camera 的画面
    speech: bool = False  # hello 里说她的话（字、语音）能在这台出来（11-14）
    gave: tuple[str, bool, bool, bool] | None = None  # 这个连接上次报的他给什么（give）；还没报过是 None
    unplayed: list = field(default_factory=list)  # 交给这台、还没回"说了"/"没放"的气泡编号，按交出去的先后（锁里改）
    screen: str = ""  # 这台最近一张画面写成的那一句（ask 的 write_picture）：听写时交给耳朵分辨同音字；画面那一路一停就清掉


class PetChannel:
    def __init__(self, token: str, inbox: Inbox, signals: Signals, clock: Clock, *, host: str = config.PET_HOST,
                 port: int = config.PET_PORT, frames_dir: Path | None = None, relay=None):
        self._token = token
        self._inbox = inbox
        self._signals = signals
        self._clock = clock
        self._host, self._port = host, port
        self._lock = threading.Lock()
        self._devices: dict[str, _Device] = {}  # 连着的，按设备名
        self._at: str | None = None  # 它在哪台（主线程经 place 改）
        self._typing = False  # 它在的那台上现在显示着"正在说"（只在变了时发）
        self._state: dict | None = None  # 最近一次的待机样子（state 消息）
        self._server: Server | None = None
        self._said: OrderedDict[str, None] = OrderedDict()  # 记进档案了的 say 的 id
        self._pending: dict[str, str] = {}  # 进了收件箱、还没记进档案的 say：id → 哪台说的（记下时回 ack）
        self._looks: dict[str, _Look] = {}  # 等着回的"要一份"（look），按 req
        self._look_boot = secrets.token_hex(3)  # look 的编号带上这次启动的记号，重启后不和之前的撞
        self._look_seq = 0
        self._frames_dir = frames_dir  # 通话、他说话时送来的图存哪（images/peek）；None 不收
        self._pruned_at: float | None = None  # 上次清 images/peek 里旧图的时候（time.monotonic；和文件修改时间一样按真实的钟）
        self._calling: tuple[str, bool, bool, tuple[int, int]] | None = None  # 开着通话的那台、她那头收不收画面、声音、节奏；连回来时补发 call on
        self._history: Callable[[], list[dict]] = list  # 客户端按 ↑ 要的历史（主线程接上 serve_history 之前是空的）
        self._relay = relay  # 替客户端问判断、写字（dfy/relay.py）；None 是没接
        self._asking = 0  # 正替客户端问着的有几个
        self._asked: list[datetime] = []  # 最近一分钟里收下的几次 ask（按收到的时刻）

    def serve_history(self, source: Callable[[], list[dict]]) -> None:
        """客户端要历史（他按 ↑）时从哪取：身体给最近的私聊（dfy/devices.history），客户端不存聊天记录。"""
        self._history = source

    # ---- 生命周期 ----

    def start(self, at: str | None = None, said: Iterable[str] = ()) -> None:
        """开始听。at：档案里它在哪台（重启后那台宽限内连回来，它还在）；said：档案里他当面说过的编号。
        端口占着之类起不来就抛 OSError。"""
        self._at = at
        self._said.clear()
        for sid in said:
            remember(self._said, sid, None, config.PET_SAID_MAX)
        self._server = serve(self._handle, self._host, self._port, process_request=self._check,
                             max_size=config.PET_MESSAGE_MAX_BYTES, open_timeout=config.PET_HELLO_TIMEOUT_SECONDS)
        threading.Thread(target=self._server.serve_forever, name="pet", daemon=True).start()
        log.info("桌宠通道在听 %s:%s", self._host, self.port)

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()

    @property
    def port(self) -> int:
        """实际听着的端口（测试用 0 让系统挑）。"""
        return self._server.socket.getsockname()[1] if self._server else self._port

    @property
    def writes(self) -> bool:
        """能替客户端判画面、写字（接了 Gemini，dfy/relay.py 的 sees）：没有就开不了通话（看、听都不行）。"""
        return self._relay is not None and self._relay.sees

    @property
    def relay(self):
        """替客户端问判断、写字的那一套（dfy/relay.py）；没接是 None。身体接上它的 claude_allowed（当月额度）。"""
        return self._relay

    def connected(self) -> tuple[str, ...]:
        """现在连着哪几台（给监视器看）。"""
        with self._lock:
            return tuple(self._devices)

    # ---- 发 ----

    def place(self, device: str | None) -> None:
        """它到了哪台（None 回自己那边）：原来那台 here off、新的那台 here on。从主线程调；发不出去只记日志。"""
        with self._lock:
            before, self._at = self._at, device
            if before == device:
                return
            self._typing = False  # here off 那台客户端自己收掉；新的那台从没在说开始
            state = self._state
        if before is not None:
            self._push(before, {"type": "here", "on": False})
        if device is not None:
            self._push(device, {"type": "here", "on": True})
            if state is not None:
                self._push(device, state)

    def bubble(self, text: str, image: dict | None = None, look: dict | None = None, voice: bytes | None = None,
               id: str | None = None, muted: bool = False) -> None:
        """在它所在的那台出一条气泡（带图就随气泡给他看，那条 text 为空；look 是表情、小动作；voice 是念好的这一段，
        WAV，那台 hello 里说了 speech 才带，交接文档"它的语音"；id 是气泡编号，那台放完回 spoken 带着它；muted 是本来要念、
        他在那台关了"放她的声音"，那台标一个划掉的小喇叭）。从主线程调；那台不在、断着、开着隐私模式、只给得了图以外的东西，
        都抛 SendError。"""
        msg = ({"type": "bubble"} | ({"id": id} if id is not None else {}) | _shown(text, image, "当面只能给他看图")
               | (look or {}))
        with self._lock:
            at = self._at
            dev = self._devices.get(at) if at is not None else None
        if voice is not None and dev is not None and dev.speech:
            msg["voice"] = {"format": config.PET_VOICE_FORMAT, "data": base64.b64encode(voice).decode("ascii")}
        if muted:
            msg["muted"] = True
        self._hand_over(at, msg, id)

    def _hand_over(self, device: str | None, msg: dict, id: str | None = None) -> None:
        """气泡这种要确认送到的：发给那台，送不到抛 SendError。带编号的先记进那台还没回的（发出去和回声、断开之间
        不留空当），送不到再拿掉。"""
        with self._lock:
            dev = self._devices.get(device) if device is not None else None
            if dev is None or dev.privacy:
                raise SendError("那台连不上")
            if id is not None:
                dev.unplayed.append(id)
        try:
            _deliver(dev.conn, json.dumps(msg, ensure_ascii=False))
        except (ConnectionClosed, OSError, RuntimeError) as e:
            with self._lock:
                dev.unplayed = [i for i in dev.unplayed if i != id]
            raise SendError(f"那台没收到（{e}）") from e

    def _gone(self, name: str, dev: _Device) -> None:
        """那台断了、开了隐私模式：交给它还没回的气泡算没了（那台不会再放），当场报给待发队列，不让她白等到截止。"""
        with self._lock:
            ids, dev.unplayed = dev.unplayed, []
        now = self._clock.now()
        for i in ids:
            self._signals.deliver(Signal(now, SAID, name, False, "gone", {"id": i}))

    def hush(self, device: str) -> None:
        """他插话了：那台还没放的气泡先别放（交接文档"说了"）。从主线程调；送不到就算了（等不到回声，过了截止照实说）。"""
        self._push(device, {"type": "hush"})

    def knock_result(self, device: str, result: str) -> None:
        """他在那台敲的门有结果了（came / said / stayed / asleep / resting）：告诉那台。从主线程调；送不到就算了。"""
        self._push(device, {"type": "knock_result", "result": result})

    def typing(self, on: bool) -> None:
        """它在的那台显示不显示"正在说"。只是显示：变了才发，发不出去只记日志。"""
        with self._lock:
            if on == self._typing:
                return
            self._typing = on
            at = self._at
        if at is not None:
            self._push(at, {"type": "typing", "on": on})

    def actions(self) -> dict[str, dict]:
        """现在连着、没开隐私模式的几台各自声明的动作（会话开始时取，dfy/core/life.py 记 pet_actions）。
        没有形象、能出她的话的那台（手机）记成一份空的：她去了照实知道那台做不了动作。"""
        with self._lock:
            return {name: dev.actions for name, dev in self._devices.items()
                    if not dev.privacy and (dev.actions or dev.speech)}

    def pose(self, action: str, seconds: int) -> None:
        """在它在的那台做一个动作（pose 或 reaction 类），做 seconds 秒回到待机；那台连不上抛 SendError。"""
        self._to_here({"type": "pose", "action": action, "seconds": seconds})

    def point(self, box: list[float], seconds: int) -> None:
        """在它在的那台框出一块：box 是她刚看到的那张画面上的左、上、右、下（百分比），那台在他屏幕上（手机在
        预览上）画一个框，停 seconds 秒；那台连不上抛 SendError。"""
        self._to_here({"type": "point", "box": box, "seconds": seconds})

    def _to_here(self, msg: dict) -> None:
        with self._lock:
            dev = self._devices.get(self._at) if self._at is not None else None
            if dev is None or dev.privacy:
                raise SendError("那台连不上")
        try:
            _deliver(dev.conn, json.dumps(msg, ensure_ascii=False))
        except (ConnectionClosed, OSError, RuntimeError) as e:
            raise SendError(f"那台没收到（{e}）") from e

    def react(self, action: str) -> None:
        """当面的第一下反应：做 PET_REACTION_SECONDS 秒；送不到就算了（只记日志），不进会话。"""
        try:
            self.pose(action, config.PET_REACTION_SECONDS)
        except SendError as e:
            log.warning("第一下反应没送到：%s", e)

    def state(self, awake: bool, activity: str, voice: bool = False, scene: str = labels.SCENE_IDLE) -> None:
        """待机样子：醒没醒、在干什么（活动的说法）、说话用不用语音（那台显示她现在出声说还是打字）、
        她不在那台时画成屋里的哪种样子（scene，dfy/core/labels.py 的 SCENES）。
        变了才发，发给连着的每一台（隐私模式开着的不发），它不在的那台也显示"它在睡觉 / 在做什么"。"""
        msg = {"type": "state", "awake": awake, "activity": activity, "voice": voice, "scene": scene}
        with self._lock:
            if msg == self._state:
                return
            self._state = msg
            names = list(self._devices)
        for name in names:
            self._push(name, msg)

    def look(self, device: str, notes: bool = True) -> dict:
        """向开着通话的那台要一份当下的（心跳）：两头都开着的那几路那台才给（她收着、他给着）。
        回来的是查过、存好的（形状同 scene 的 detail，见 _scene_detail）、{"refused": 原因代码} 或 {"bad": 哪里坏了}。
        notes=False：这一份不要攒着的字（客户端留给下一份）。
        那台连不上、PET_LOOK_TIMEOUT_SECONDS 没回，抛 SendError。从主线程调。"""
        with self._lock:
            dev = self._devices.get(device)
            if dev is None or dev.privacy:
                raise SendError("那台连不上")
            self._look_seq += 1
            req = f"l-{self._look_boot}-{self._look_seq}"
            calling = self._calling if self._calling is not None and self._calling[0] == device else None
            waiting = self._looks[req] = _Look(device, *(calling[1:3] if calling else (True, True)))
        try:
            _deliver(dev.conn, json.dumps({"type": "look", "req": req} | ({} if notes else {"notes": False})))
            if not waiting.done.wait(config.PET_LOOK_TIMEOUT_SECONDS):
                raise SendError(f"那台 {config.PET_LOOK_TIMEOUT_SECONDS} 秒没回")
        except (ConnectionClosed, OSError, RuntimeError) as e:
            raise SendError(f"那台没收到（{e}）") from e
        finally:
            with self._lock:
                self._looks.pop(req, None)
        return waiting.result

    def call(self, device: str | None, see: bool = False, hear: bool = False,
             pace: tuple[int, int] = config.FACE_FOCUS[config.FACE_FOCUS_DEFAULT]) -> None:
        """开 / 关通话：告诉那台开始自己挑（call on，see / hear 是她那头收不收画面、声音，pace 是她挑的专注度换成的
        （两份之间最少隔几秒, 最多隔几秒）；他那头给不给由那台的开关定），原来那台停（call off）。
        一次只开一台。同一台只改了收什么、节奏：再发一次 call on，不先关（没变的那一路照常接着，
        他正说着的话不断；路上那一份按新的 see / hear 收，_scene_detail）。从主线程调；送不到就算了（那台连回来时补发）。"""
        with self._lock:
            before, self._calling = self._calling, ((device, see, hear, tuple(pace)) if device is not None else None)
            calling = self._calling
            if before is not None and before[0] in self._devices and not (see and before[0] == device):
                self._devices[before[0]].screen = ""  # 她不看那台了：那台的画面写成的那一句不再作数
        if before is not None and (device is None or before[0] != device):
            self._push(before[0], {"type": "call", "on": False})  # 换了台、关了
        if calling is not None and before != calling:
            self._push(device, _call_on(*calling[1:]))

    def saw(self, device: str, scene_id: str | None = None) -> None:
        """把看过的那一份的编号回给那台。从主线程调；送不到就算了（那台等久了自己不等）。"""
        self._push(device, {"type": "saw"} | ({"id": scene_id} if scene_id is not None else {}))

    def recorded(self, say_ids) -> None:
        """这几句当面说的已经记进档案（主线程记完 message_in 调）：这时才回 ack。说的那台连着就回给它；
        断着的，重连后客户端照原 id 重发，那时直接回 ack。"""
        for sid in say_ids:
            with self._lock:
                remember(self._said, sid, None, config.PET_SAID_MAX)
                dev = self._devices.get(self._pending.pop(sid, ""))
            if dev is not None:
                self._send(dev.conn, {"type": "ack", "id": sid})

    def _push(self, name: str, msg: dict) -> None:
        with self._lock:
            dev = self._devices.get(name)
            if dev is None or dev.privacy:
                return
        self._send(dev.conn, msg)

    @staticmethod
    def _send(conn: ServerConnection, msg: dict) -> None:
        try:
            _deliver(conn, json.dumps(msg, ensure_ascii=False))
        except (ConnectionClosed, OSError, RuntimeError) as e:
            log.warning("没发到客户端：%s（%s）", msg.get("type"), e)

    # ---- 收 ----

    def _check(self, connection: ServerConnection, request):
        """握手：令牌不对直接回 401，不升级成 WebSocket。"""
        got = request.headers.get("Authorization") or ""
        if not hmac.compare_digest(got.encode(), f"Bearer {self._token}".encode()):
            log.warning("桌宠通道：令牌不对，拒绝了 %s", connection.remote_address)
            return connection.respond(HTTPStatus.UNAUTHORIZED, "令牌不对\n")
        return None

    def _handle(self, conn: ServerConnection) -> None:
        """一个连接：先等 hello，登记设备，之后一条一条处理，断了收尾。"""
        try:
            raw = conn.recv(timeout=config.PET_HELLO_TIMEOUT_SECONDS)
        except TimeoutError:
            conn.close(1008, "没有 hello")
            return
        except ConnectionClosed:
            return
        msg = parse_frame(raw)
        why = "第一条要是 hello" if msg is None or msg.get("type") != "hello" else check_hello(msg)
        if why is not None:
            self._send(conn, {"type": "rejected", "about": "hello", "reason": why})
            conn.close(1008, "hello 不对")
            return
        name = msg["device"]
        acts = msg.get("actions")  # 只有摄像头的设备不带（check_hello 放过的）
        dev = _Device(conn, {k: acts.get(k, []) for k in config.PET_ACTION_KINDS} if acts is not None else {},
                      camera=msg.get("camera", False), speech=msg.get("speech", False))
        dev.shown = acts is None and dev.speech
        with self._lock:
            old = self._devices.get(name)
            self._devices[name] = dev
            here = self._at == name
            state, typing = self._state, self._typing and here
            calling = self._calling if self._calling is not None and self._calling[0] == name else None
        if old is not None:
            # 旧连接在别的线程里关：它是半开的（手机换了网络）时，关的握手要等到超时，不能让新连上的这台跟着等
            # （11-13 复盘第 45 条：以前同步关，最坏卡 10 秒）
            threading.Thread(target=old.conn.close, args=(1000, config.PET_REPLACED_REASON), daemon=True).start()
        log.info("桌宠通道：「%s」连上了", name)
        if acts is None and dev.speech:
            # 手机：没有形象、不发 presence，能出她的话就算一台客户端，一连上就能去；开着应用就算他在跟前，
            # 他在上面打的字也收
            self._signals.cancel_gone(name)  # 宽限内回来了
            self._signals.deliver(Signal(self._clock.now(), ev.DEVICE, name, True, "connect",
                                         {"speech": True, "present": True}))
        self._send(conn, {"type": "here", "on": here})
        if state is not None:
            self._send(conn, state)
        if typing:  # 断线时客户端自己收掉了"正在说"，它还在说就补上
            self._send(conn, {"type": "typing", "on": True})
        if calling is not None:  # 断线时客户端自己停了通话，宽限内连回来、通话还开着就补上
            self._send(conn, _call_on(*calling[1:]))
        try:
            for raw in conn:
                self._on(name, dev, parse_frame(raw))
        except ConnectionClosed:
            pass
        finally:
            self._closed(name, dev)

    def _on(self, name: str, dev: _Device, msg: dict | None) -> None:
        kind = msg.get("type") if msg is not None else None
        on = msg.get("on") if msg is not None else None
        if kind == "presence" and isinstance(on, bool):
            with self._lock:
                private, shown = dev.privacy, dev.shown
                if not private:
                    dev.shown, dev.lit = True, on
            if private:
                return self._reject(dev, kind, "隐私模式开着，不收 presence")
            now = self._clock.now()
            if not shown:
                self._signals.cancel_gone(name)  # 宽限内回来了
                # 桌面那台是他亮"我在"才连上的：连上和他在跟前是同一件事，一起报（当面那个器官合成一句告诉她）
                self._signals.deliver(Signal(now, ev.DEVICE, name, True, "connect",
                                             ({"speech": True} if dev.speech else {}) | ({"present": True} if on else {})))
            self._signals.deliver(Signal(now, ev.PRESENCE, name, on, "signal"))
        elif kind == "privacy" and isinstance(on, bool):
            with self._lock:
                if dev.privacy == on:
                    return
                dev.privacy = on
                here, state = self._at == name, self._state
                phone = dev.speech and not dev.actions
                dev.shown = not on and phone
                if on:
                    dev.lit = False
                    dev.gave = None
            if on:
                if here:
                    self._send(dev.conn, {"type": "here", "on": False})  # 当即走，不等主线程
                self._gone(name, dev)  # 那台对她不存在了：还没放的也就不放了
                self._signals.cancel_gone(name)
                self._signals.deliver(Signal(self._clock.now(), ev.DEVICE, name, False, "privacy"))
            else:
                if phone:  # 手机不发 presence：关掉隐私模式就当又连上了，他在跟前
                    self._signals.deliver(Signal(self._clock.now(), ev.DEVICE, name, True, "connect",
                                                 {"speech": True, "present": True}))
                if state is not None:  # 开着时没发给这台，补上当前的
                    self._send(dev.conn, state)
        elif kind == "say":
            self._say(name, dev, msg)
        elif kind == "history":
            self._send(dev.conn, {"type": "history", "lines": self._history()})
        elif kind == "knock":
            with self._lock:
                private, present = dev.privacy, dev.lit or (dev.shown and not dev.actions)
            if private:
                return self._reject(dev, kind, "隐私模式开着，不收 knock")
            if not present:  # 手机连上就算他在跟前（同 say）
                return self._reject(dev, kind, "没亮信号，不收 knock")
            self._signals.deliver(Signal(self._clock.now(), ev.KNOCK, name, True, "knock"))
        elif kind == "scene":
            self._scene(name, dev, msg)
        elif kind == "give":
            self._give(name, dev, msg)
        elif kind == "ask":
            self._ask(name, dev, msg)
        elif kind in ("spoken", "dropped"):
            self._played(name, dev, kind, msg)
        elif kind in ("presence", "privacy"):
            self._reject(dev, kind, "on 要是 true 或 false")
        elif kind == "hello":
            self._reject(dev, kind, "已经 hello 过了")
        else:
            self._reject(dev, str(kind or ""), "看不懂这条消息")

    def _give(self, name: str, dev: _Device, msg: dict) -> None:
        """他那头给什么（交接文档 give 一节）：image 是 screen / camera / 空（不给画面），sound 是开没开麦克风
        （真有声音进来），voice（可以不带，默认放）是放不放她的声音，computer（可以不带，默认不给，11-26）是电脑里放出来的
        声音给不给她听（没有麦克风的电脑也能给）。这个连接头一回报的是连上时的样子（connect），之后的是他拨了开关
        （switch）；和档案里一样的主线程不记。"""
        image, sound, voice = msg.get("image", ""), msg.get("sound"), msg.get("voice", True)
        computer = msg.get("computer", False)
        with self._lock:
            private = dev.privacy
        if private:
            return self._reject(dev, "give", "隐私模式开着，不收 give")
        if image not in ("", *config.PET_GIVE_IMAGES) or not all(isinstance(x, bool) for x in (sound, voice, computer)):
            return self._reject(dev, "give", f"image 要是 {' / '.join(config.PET_GIVE_IMAGES)} 或空，"
                                             "sound、voice、computer 要是 true 或 false")
        if image == "camera" and not dev.camera:
            return self._reject(dev, "give", "hello 里没说这台有摄像头")
        with self._lock:
            if dev.gave is None or dev.gave[0] != image:
                dev.screen = ""  # 他换了给的画面：原来那一句不再作数
            first, dev.gave = dev.gave is None, (image, sound, voice, computer)
        self._signals.deliver(Signal(self._clock.now(), ev.GIVE, name, True, "connect" if first else "switch",
                                     {"image": image, "sound": sound, "voice": voice, "computer": computer}))

    def _played(self, name: str, dev: _Device, kind: str, msg: dict) -> None:
        """那台放完一条气泡（spoken，带 id），或者插话后丢下没放的（dropped，带 ids）：投进设备信号的队列，主线程交给
        待发队列（dfy/outbox.py 的 heard_back）。只认交给这台、还没回的编号（别的台的、回过的不理），按交出去的先后报。"""
        ids = [msg.get("id")] if kind == "spoken" else msg.get("ids")
        if not isinstance(ids, list) or not ids or len(ids) > config.PET_DROPPED_MAX or not all(
                isinstance(i, str) and 0 < len(i) <= 32 for i in ids):
            return self._reject(dev, kind, "spoken 要带 id，dropped 要带 ids（字符串）")
        with self._lock:  # 客户端列的先后不作数：回放按气泡的先后投回去
            ids = [i for i in dev.unplayed if i in ids]
            dev.unplayed = [i for i in dev.unplayed if i not in ids]
        now = self._clock.now()
        for i in ids:
            self._signals.deliver(Signal(now, SAID, name, kind == "spoken", kind, {"id": i}))

    def _say(self, name: str, dev: _Device, msg: dict) -> None:
        """他当面说的一句：合规矩、亮着信号（手机连上就算）、没开隐私模式才收；同一个 id 只进一次收件箱。
        记进档案了的回 ack（重发的也回）；刚收下的、还在收件箱里的，等主线程记下时由 recorded 回。"""
        why = check_say(msg)
        with self._lock:
            if why is None and dev.privacy:
                why = "隐私模式开着，不收 say"
            if why is None and not (dev.lit or (dev.shown and not dev.actions)):
                why = "没亮信号，不收 say"
        if why is not None:  # id 本身合规矩就带回去：客户端好知道是哪一句没收（同时可能有几句等着 ack）
            sid = msg.get("id")
            ok = isinstance(sid, str) and sid and len(sid) <= config.PET_SAY_ID_MAX and sid.isprintable()
            return self._reject(dev, "say", why, sid if ok else None)
        sid = msg["id"]
        text = protocol.clean(msg["text"], config.PET_SAY_MAX_CHARS, keep="\n")  # 孤立的代理字符、控制字符换掉（写档案时会抛错）
        if not text:
            return self._reject(dev, "say", "text 不能空", sid)
        with self._lock:
            done, waiting = sid in self._said, sid in self._pending
            if done:
                self._said.move_to_end(sid)
            if not done and not waiting:
                self._pending[sid] = name
        if done:
            self._send(dev.conn, {"type": "ack", "id": sid})
        elif not waiting:
            # 他开口的那一刻：到的时刻往前推 ago（不信客户端的钟）；打的字不带，就是到的这一刻。
            # 她看到的时刻照它，不照主线程腾出手记下的那一刻（她跑着工具时会晚几十秒）
            now = self._clock.now()
            board, around = self._said_around(name, msg)
            self._inbox.deliver(now, text, now - timedelta(seconds=protocol.integer(msg.get("ago")) or 0), device=name,
                                say_id=sid, seen=self._seen(name, msg), board=board, around=around,
                                heard=msg.get("heard") is True, more=msg.get("more") is True)

    def _seen(self, name: str, msg: dict) -> dict | None:
        """他说话时那台的画面：查过存进 images/peek（一天后删、不进备份）；坏了只丢画面，话照收。"""
        if "image" not in msg or self._frames_dir is None:
            return None
        got = protocol.shot(msg["image"], config.PET_MAIN_MAX_PIXELS, config.PET_MAIN_ASPECT)
        if isinstance(got, str):
            log.warning("桌宠通道：「%s」说话时带的画面不收：%s", name, got)
            return None
        self._prune()
        return images.save(got[0], got[1], self._frames_dir)

    def _said_around(self, name: str, msg: dict) -> tuple[dict | None, dict]:
        """他说话时那台跟这句一起带来的（交接文档 say 一节）：之前变化大的几张拼的小图（查过存进 images/peek）、
        攒着的字、这段时间的声音写成的字（同 scene 的查法）。只收开着通话的那台、她那头开着的那几路（see：小图和攒着的字，
        hear：声音）；不合规矩的丢掉那一样，记日志。返回（小图, {"notes", "sound"} 里有的那几样）。"""
        with self._lock:
            calling = self._calling if self._calling is not None and self._calling[0] == name else None
        if calling is None:
            return None, {}
        see, hear = calling[1], calling[2]
        dropped: Counter[str] = Counter()
        board = None
        if see and "board" in msg and self._frames_dir is not None:
            got = protocol.shot(msg["board"], config.BOARD_MAX_PIXELS, config.PET_BOARD_ASPECT)
            if isinstance(got, str):
                dropped[f"小图{got}，没收"] += 1
            else:
                self._prune()
                board = images.save(got[0], got[1], self._frames_dir)
        notes = _lines(msg.get("notes"), ("text",), "notes", dropped) if see else []
        sound = _lines(msg.get("sound"), ("text", "sound"), "sound", dropped, tagged=True) if hear else []
        if dropped:
            log.warning("桌宠通道：「%s」说话时带来的有不合规矩的，截掉了：%s", name,
                        "；".join(what.replace("{n}", str(n)) for what, n in dropped.items()))
        return board, ({"notes": notes} if notes else {}) | ({"sound": sound} if sound else {})

    def _scene(self, name: str, dev: _Device, msg: dict) -> None:
        """客户端送来的一份（交接文档 scene 一节）：带 req 的是身体要过的（对得上这台要过的才收），
        不带的是通话里它自己挑出来的（只收开着通话的那台；通话关了以后迟到的不要）。查过、图存进 images/peek，
        要过的交回等着的那一处，通话里的作为一条信号交给主线程（回放时按记下的喂回去）。"""
        req = msg.get("req")
        if req is not None:
            with self._lock:
                waiting = self._looks.get(req)
            if waiting is None or waiting.device != name:
                return self._reject(dev, "scene", "身体没要过这一份（或者已经不等了）")
            waiting.result = self._scene_detail(name, msg, waiting.see, waiting.hear)
            waiting.done.set()
            return
        with self._lock:
            calling = self._calling if not dev.privacy else None
        if calling is None or calling[0] != name:
            self._reject(dev, "scene", "身体没在和这台通话")
            # 顺手告诉它通话关着：重连时补发的 call on 和主线程关通话的 call off 先后撞了，它会以为还开着、一直白花钱
            return self._send(dev.conn, {"type": "call", "on": False})
        detail = self._scene_detail(name, msg, calling[1], calling[2])
        if "id" in msg:
            scene_id = msg["id"]
            if isinstance(scene_id, str) and 1 <= len(scene_id) <= config.PET_SCENE_ID_MAX and scene_id.isprintable():
                detail["id"] = scene_id
            else:
                log.warning("桌宠通道：「%s」送来的一份 id 不合规矩，按没带编号收", name)
        why = "refused" if "refused" in detail else msg.get("why") if msg.get("why") in config.PET_SCENE_WHY else "changed"
        self._signals.deliver(Signal(self._clock.now(), ev.SCENE, name, True, why, detail))

    def _scene_detail(self, name: str, msg: dict, see: bool = True, hear: bool = True) -> dict:
        """一份里的东西查过、存好：{"main"、"board"（没有就不带）, "notes", "sound"}；没拍成是 {"refused", "sound"}
        （画面那一路没拍成，声音那一路照样有，两路各管各的），主图坏了是 {"bad"}（图都不存）。只收她那头开着的那几路
        （see：图，hear：这段时间的声音），别的丢掉；没带主图就是这一份没有画面（他没给、只送声音），不算坏。
        小图坏了、字不合规矩的丢掉那一样，记日志。"""
        if "refused" in msg:
            dropped: Counter[str] = Counter()
            sound = _lines(msg.get("sound"), ("text", "sound"), "sound", dropped, tagged=True) if hear else []
            missed = protocol.missed(msg.get("missed"), dropped)
            if dropped:
                log.warning("桌宠通道：「%s」送来的一份有不合规矩的，截掉了：%s", name,
                            "；".join(what.replace("{n}", str(n)) for what, n in dropped.items()))
            return ({"refused": protocol.refused(name, "scene", msg["refused"])} | ({"sound": sound} if sound else {})
                    | ({"missed": missed} if missed else {}))
        if self._frames_dir is None and see and ("main" in msg or "board" in msg):
            return {"bad": "身体这边没地方存图"}
        dropped: Counter[str] = Counter()
        detail: dict = {}
        if see and "main" in msg:
            main = protocol.shot(msg.get("main"), config.PET_MAIN_MAX_PIXELS, config.PET_MAIN_ASPECT)
            if isinstance(main, str):
                return {"bad": f"主图{main}"}
            self._prune()
            detail["main"] = images.save(main[0], main[1], self._frames_dir)
        if see and "board" in msg:
            board = protocol.shot(msg["board"], config.BOARD_MAX_PIXELS, config.PET_BOARD_ASPECT)
            if isinstance(board, str):
                dropped[f"小图{board}，没收"] += 1
                detail["board_bad"] = board  # 照实告诉她这次没带
            else:
                self._prune()
                detail["board"] = images.save(board[0], board[1], self._frames_dir)
        detail["notes"] = _lines(msg.get("notes"), ("text",), "notes", dropped)
        detail["sound"] = _lines(msg.get("sound"), ("text", "sound"), "sound", dropped, tagged=True) if hear else []
        missed = protocol.missed(msg.get("missed"), dropped)
        if missed:
            detail["missed"] = missed
        if dropped:
            log.warning("桌宠通道：「%s」送来的一份有不合规矩的，截掉了：%s", name,
                        "；".join(what.replace("{n}", str(n)) for what, n in dropped.items()))
        return detail

    def _ask(self, name: str, dev: _Device, msg: dict) -> None:
        """客户端要身体替它问一道判断、写一段字（交接文档 ask 一节）。先查：请求号、问什么、带的图和声音
        （同 scene 的查法）；最近几句对话由身体自己填，不收客户端给的。同时在问的超过 PET_ASK_BUSY_MAX 个、
        一分钟里超过 PET_ASK_PER_MINUTE 次，回"太快了"（带 busy：等一会儿再问就行）。问要几秒，另起线程（_relayed），
        这条连接接着收别的。"""
        req = msg.get("req")
        if not isinstance(req, str) or not req or len(req) > config.PET_SAY_ID_MAX or not req.isprintable():
            return self._reject(dev, "ask", f"req 要是不长于 {config.PET_SAY_ID_MAX} 个字符的字符串")
        with self._lock:
            private = dev.privacy
        if private:
            return self._answer(dev, req, {"error": "隐私模式开着"})
        if self._relay is None:
            return self._answer(dev, req, {"error": "身体没接这一层"})
        try:
            what, material = self._ask_material(dev, msg)
        except ValueError as e:
            return self._answer(dev, req, {"error": str(e)})
        now = self._clock.now()
        with self._lock:
            self._asked = [t for t in self._asked if now - t < timedelta(minutes=1)]
            busy = self._asking >= config.PET_ASK_BUSY_MAX or len(self._asked) >= config.PET_ASK_PER_MINUTE
            if not busy:
                self._asked.append(now)
                self._asking += 1
        if busy:
            return self._answer(dev, req, {"error": "太快了", "busy": True})
        try:
            threading.Thread(target=self._relayed, args=(name, dev, req, what, material, now), name="pet-ask",
                             daemon=True).start()
        except RuntimeError:  # 起不了新线程：名额退回去，照实回
            with self._lock:
                self._asking -= 1
            self._answer(dev, req, {"error": "身体这边出错了"})

    def _ask_material(self, dev: _Device, msg: dict) -> tuple[str, dict]:
        """ask 带的东西查过、解好：（问什么, 交给 relay 的）。不合规矩抛 ValueError（原因照实回给客户端）。"""
        what = msg.get("what")
        if what not in ("important", "to_her", "write_picture", "write_sound"):
            raise ValueError("what 只能是 important、to_her、write_picture、write_sound")
        if what == "write_sound":  # 听写时的情景身体自己填：最近几句对话、这台的画面写成的那一句
            source = msg.get("from", "")  # 哪一路录的（旧客户端不带）：交给哪只耳朵、要不要先听有没有人声
            if source not in ("", *config.PET_SOUND_FROM):
                raise ValueError(f"from 只能是 {'、'.join(config.PET_SOUND_FROM)}")
            pcm = _sound_pcm(msg)
            with self._lock:
                screen = dev.screen
            return what, {"wav": protocol.wav(pcm), "pcm": pcm, "recent": self._recent(), "screen": screen} | (
                {"from": source} if source else {})
        if what == "to_her":
            text, sound = msg.get("text"), msg.get("sound", "")
            if isinstance(text, str):
                text = protocol.clean(text, config.PET_SOUND_TEXT_MAX_CHARS, keep="\n")
            if not isinstance(text, str) or not text or not isinstance(sound, str):
                raise ValueError("to_her 要带 text（听写，不能空）和 sound（听起来是什么，可以空）")
            return what, {"text": text, "sound": protocol.clean(sound, config.PET_SOUND_TEXT_MAX_CHARS), "recent": self._recent()}
        pictures = {}
        for key in ("before", "now"):
            if key not in msg:
                continue
            got = protocol.picture(msg[key], config.PET_MAIN_MAX_PIXELS * config.PET_PEEK_PIXELS_SLACK)
            if isinstance(got, str):
                raise ValueError(f"{key}：{got}")
            pictures[key] = (got[1], got[0])
        if "now" not in pictures or (what == "important" and "before" not in pictures):
            raise ValueError("important 要带 before 和 now 两张图，write_picture 至少带 now")
        return what, pictures | ({"recent": self._recent()} if what == "important" else {})

    def _recent(self) -> str:
        """最近几句对话（判断的材料）：从客户端按 ↑ 要的那份历史里取最后几句，身体自己填。"""
        lines = self._history()[-config.JUDGE_EARLIER_LINES:]
        return "\n".join(f"{'他' if x.get('who') == 'him' else '她'}：{x.get('text', '')}" for x in lines)

    def _relayed(self, name: str, dev: _Device, req: str, what: str, material: dict, asked: datetime) -> None:
        """替客户端问一次：结果和花费作为一条信号交给主线程记（回放时按记下的喂回去，不再问模型），再把答案回给那台。
        信号的时刻是问完、交出去的那一刻（回放时它在这一刻回到队列，同原跑主线程能取到它的时候）；收到 ask 的时刻另记 asked。"""
        try:
            answer, detail = self._relay.ask(what, material)
        except Exception as e:  # 线程里出了什么错都要回话、都要把计数退回去
            log.exception("桌宠通道：替「%s」问 %s 时出错", name, what)
            answer, detail = {"error": "身体这边出错了"}, {"what": what, "error": str(e)[:200], "cost": 0.0, "calls": []}
        finally:
            with self._lock:
                self._asking -= 1
        for key in ("text", "sound"):
            if key in answer:  # 截断的末尾标"没写完"，连标一起不超过上限（客户端原样带回来时不会再被截掉）
                answer[key] = detail[key] = protocol.cut(str(answer[key]))
        if what == "write_picture" and "text" in answer:
            with self._lock:  # 画面那一路还通着（她在看这台、他给着画面）才留：问的这几秒里停了的，不留一句过时的
                if (self._calling or ())[:2] == (name, True) and dev.gave is not None and dev.gave[0]:
                    dev.screen = answer["text"]
        self._signals.deliver(Signal(self._clock.now(), ev.RELAY, name, True, what,
                                     {"req": req, "asked": received(asked)} | detail))
        self._answer(dev, req, answer)

    def _answer(self, dev: _Device, req: str, answer: dict) -> None:
        self._send(dev.conn, {"type": "answer", "req": req} | answer)

    def _prune(self) -> None:
        """images/peek 里的图（通话、他说话时送来的）留 PEEK_IMAGES_KEEP（11-10 用户定）：最多 PEEK_IMAGES_PRUNE_EVERY
        清一次。只在通道线程里调。"""
        with self._lock:
            now = time.monotonic()
            if self._pruned_at is not None and now - self._pruned_at < config.PEEK_IMAGES_PRUNE_EVERY.total_seconds():
                return
            self._pruned_at = now
        removed = images.prune_older(self._frames_dir, config.PEEK_IMAGES_KEEP)
        if removed:
            log.info("桌宠通道：清掉了 %d 张一天前的图（images/peek）", removed)

    def _reject(self, dev: _Device, about: str, reason: str, id: str | None = None) -> None:
        msg = {"type": "rejected", "about": about, "reason": reason}
        if id is not None:
            msg["id"] = id
        self._send(dev.conn, msg)

    def _closed(self, name: str, dev: _Device) -> None:
        """断了：还是登记着的那个连接才算这台断线（被新连接顶掉的不算），过了宽限才算不能去。
        隐私模式开着的已经不能去了，不再放。档案里不算能去的，主线程会略过。"""
        with self._lock:
            current = self._devices.get(name) is dev
            if current:
                del self._devices[name]
                if not dev.privacy:
                    # 注销和排入断线必须在同一把锁内，否则新连接可能先撤销，旧连接再补入断线。
                    self._signals.deliver(Signal(self._clock.now() + config.PET_PRESENCE_GRACE, ev.DEVICE, name, False,
                                                 "disconnect"))
        self._gone(name, dev)  # 这个连接上交出去还没回的就丢了（被新连接顶掉的也是：客户端重连时不补放）
        if current:
            log.info("桌宠通道：「%s」断开了", name)


def _call_on(see: bool, hear: bool, pace: tuple[int, int]) -> dict:
    return {"type": "call", "on": True, "see": see, "hear": hear, "min_gap": pace[0], "max_gap": pace[1]}


def _shown(text: str, image: dict | None, not_image: str) -> dict:
    """气泡的正文：带图的那条 text 为空、图按协议编码；不是图（视频、文件）抛 SendError（not_image 是原因）。"""
    if not image:
        return {"text": text}
    mime = str(image.get("type") or "")
    if not mime.startswith("image/"):
        raise SendError(not_image)
    return {"text": "", "image": {"format": mime.removeprefix("image/"),
                                  "data": base64.b64encode(image["data"]).decode("ascii")}}


def _deliver(conn: ServerConnection, text: str) -> None:
    """推一条，有时限（PET_SEND_TIMEOUT_SECONDS，大的按 PET_SEND_BYTES_PER_SECOND 加时间）：对端卡住
    （网断了没回、不读了，发送缓冲满）时 websockets 的发送不会自己超时，心跳也排在它后面。超时就掐断这个连接
    （按断线算，客户端会重连），抛 TimeoutError。"""
    ws_send(conn, text, config.PET_SEND_TIMEOUT_SECONDS + len(text.encode()) / config.PET_SEND_BYTES_PER_SECOND)
