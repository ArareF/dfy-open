"""和客户端之间的那条线。协议在 docs/客户端协议.md。"""
import asyncio
import hmac
import json
from collections import deque
from dataclasses import dataclass, field

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from .. import config
from . import attachments

MEDIA = {"attachment": lambda m: 1, "picture": lambda m: 1, "audio": lambda m: 1 + bool(m.get("picture")),
         "text": lambda m: bool(m.get("picture"))}  # 后面跟几个二进制帧


@dataclass
class Device:
    id: str
    name: str
    kind: str
    socket: object
    offset: float  # 它的钟差多少
    present: bool
    switches: dict
    broken: set = field(default_factory=set)  # 开着但坏了的：mic、sound、picture
    outgoing: asyncio.Queue = field(default_factory=asyncio.Queue)
    views: dict[str, int] = field(default_factory=dict)  # 等原图进入她这一轮的消息编号 → 手机取景窗编号
    sender: asyncio.Task = field(init=False)
    upload: attachments.Upload | None = None
    hush: bool = False
    started: str = ""
    vision: int = 0
    confirmed: float | None = None
    ready: bool = True
    pending_knock: str = ""
    lost: int = 0
    owed: bool = False
    asks: deque = field(default_factory=deque)
    follow: tuple = ()  # 只接收这次判断所选的同一帧
    writing: asyncio.Task | None = None
    awaiting: str = ""
    sent_at: float = 0
    request: str = ""
    deciding: bool = False
    audio: dict[str, int] = field(default_factory=lambda: {"mic": 0, "sound": 0, "talk": 0})
    lens: int | None = None
    notes: list = field(default_factory=list)
    frames: deque = field(default_factory=lambda: deque(maxlen=config.FACE_CELLS))


def state(face, device, status):
    cadence = config.CADENCE[face.cadence] | {"look": config.FACE_LOOK[device.kind]}
    short, long = config.FACE_GAPS[face.cadence]
    cadence.update(min_gap=short * face.pace, max_gap=long * face.pace, wait=config.FACE_WAIT)
    if device.kind == "desktop":
        cadence["every"] = 0
    here = face.where == device.id
    return {
        "attachment_chunk": config.FACE_CHUNK if face.media else 0, "attachment_limit": config.CHAT_FILE_BYTES,
        "type": "state", "here": here, "watching": face.watching(device),
        "listening": face.listening(device), "focus": face.cadence, "cadence": cadence,
        "see": here and face.see, "hear": here and face.hear, "voice_mode": face.say,
        "error_at": face.error_at, "error_detail": face.error_detail,
        "where": face.devices[face.where].name if face.where in face.devices else "",
        "asleep": face.asleep(), "online": face.online} | face.play() | status


async def receive(socket):
    """一条消息，和跟在后面的图、声音。"""
    message = json.loads(await socket.recv())
    data = [await socket.recv() for _ in range(MEDIA.get(message["type"], lambda m: 0)(message))]
    return message, data


async def send(socket, message, data=b""):
    await socket.send(json.dumps(message, ensure_ascii=False))
    if data:
        await socket.send(data)


def listen(face, token, host, port):
    async def handle(socket):
        device = None
        try:
            hello, _ = await receive(socket)
            if not hmac.compare_digest(hello["token"].encode(), token.encode()):
                raise ValueError("令牌不对")
            device = await face.join(hello, socket)
            while True:
                await face.receive(device, *await receive(socket))
        except ConnectionClosed:
            pass
        except (ValueError, KeyError, TypeError):
            await socket.close(1008, "看不懂")
        finally:
            if device:
                await face.leave(device)

    return serve(handle, host, port, max_size=config.FACE_BYTES)
