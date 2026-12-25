"""收件箱：他发来的消息先到这里，身体下一次处理时才写进事件表。"""

import threading
from bisect import insort
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(order=True, frozen=True)
class Arrival:
    at: datetime  # 进收件箱的时间
    text: str = field(compare=False)
    sent_at: datetime | None = field(default=None, compare=False)  # 他发出的时间：QQ、补收的私信，或当面开口的那一刻（say 的 ago）
    images: tuple[dict, ...] = field(default=(), compare=False)  # 他发的图，到的时候已经存好（dfy/images.py）
    context: str = field(default="", compare=False)  # 引用上下文，不是他这条消息的正文；edit 时是原来的文字（不知道就空着）
    platform_id: str = field(default="", compare=False)  # 聊天软件上的消息编号（QQ 的带 qq: 前缀），不展示为正文
    kind: str = field(default="message", compare=False)  # 消息、回应、预览；edit / delete 是他改了、删了 Discord 上的一条（身体收的时候换成消息）
    device: str = field(default="", compare=False)  # 他当面说的（桌宠，第 17 节）：在哪台说的；经聊天软件来的为空
    say_id: str = field(default="", compare=False)  # 当面说的那条在客户端的编号（去重用）
    retracts: int | list[int] = field(default=0, compare=False)  # 同一条私信的未读原文、编辑和预览编号。单条沿用旧格式。
    voices: tuple[dict, ...] = field(default=(), compare=False)  # 他发的语音，到的时候已经存好、听写进 text（dfy/hear.py）
    app: str = field(default="", compare=False)  # 哪个聊天软件来的（dfy/phone.py）；空的是默认的 Discord
    seen: dict | None = field(default=None, compare=False)  # 他当面说话时那台的画面（存在 images/peek）
    heard: bool = field(default=False, compare=False)  # 他当面说的是听写出来的（对着麦克风说的），不是打的字
    reply_to: str = field(default="", compare=False)  # 他引用的那条在聊天软件上的编号（身体在档案里找出是哪条）
    more: bool = field(default=False, compare=False)  # 对着麦克风说的这一段是说满上限被那台切开的，他还在说（等下一段接上）
    files: tuple[dict, ...] = field(default=(), compare=False)  # 他发的别的文件，到的时候已经原样存好（dfy/his_files.py）
    board: dict | None = field(default=None, compare=False)  # 他当面说话时那台带来的、之前变化大的几张拼的小图（存在 images/peek）
    around: dict = field(default_factory=dict, compare=False)  # 同时带来的攒着的字、这段时间的声音写成的字（{notes, sound}，dfy/pet.py）


class Inbox:
    """他发来的消息先到这里，身体下一次处理时才写进事件表。IM 适配器从别的线程 deliver。"""

    def __init__(self, arrivals: list[Arrival] | None = None):
        self._items = sorted(arrivals or [])
        self._lock = threading.Lock()
        self.wake = threading.Event()

    def deliver(self, at: datetime, text: str, sent_at: datetime | None = None, images: tuple[dict, ...] = (),
                context: str = "", platform_id: str = "", kind: str = "message", device: str = "",
                say_id: str = "", voices: tuple[dict, ...] = (), app: str = "", seen: dict | None = None,
                heard: bool = False, reply_to: str = "", more: bool = False, files: tuple[dict, ...] = (),
                board: dict | None = None, around: dict | None = None) -> None:
        self.put(Arrival(at, text, sent_at, images, context, platform_id, kind, device, say_id,
                         voices=voices, app=app, seen=seen, heard=heard, reply_to=reply_to, more=more, files=files,
                         board=board, around=around or {}))

    def put(self, a: Arrival) -> None:
        """放进一条现成的（回放关机前落盘的那几条：照原样放回，带着的每一项都在）。"""
        with self._lock:
            insort(self._items, a)
        self.wake.set()

    def next_at(self) -> datetime | None:
        with self._lock:
            return self._items[0].at if self._items else None

    def take(self, now: datetime) -> list[Arrival]:
        with self._lock:
            due = [a for a in self._items if a.at <= now]
            self._items = self._items[len(due):]
            return due


# SendError 是发送方的契约，搬去了 dfy/outbox.py；这里照旧能 import 到
from .outbox import SendError  # noqa: E402,F401


def message_preview(text: str, n_images: int) -> str:
    """锁屏预览：第一行。有图就补上张数；除了这句标记还有别的行，再补还剩几行。"""
    lines = text.splitlines() if text else []
    head = lines[0] if lines else ""
    mark = f"（发了{n_images}张图片）" if n_images else ""
    rest = lines[1:]
    if mark:
        rest = [line for line in rest if line != mark]
        if mark not in head:
            head = f"{head}{mark}" if head else mark
    if rest:
        head += f"（还有{len(rest)}行）"
    return head
