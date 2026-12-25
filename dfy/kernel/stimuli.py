"""推给她的事（刺激）排成一条队列。

每条刺激自己带着多急（Level）和是什么事（kind）；这时候来的一件事怎么办查在场表（dfy/core/presence.py）。

队列本身是事件表的折叠（state.pending，折叠在 pended），重启还在：
- 放进来记一条 pending（它的 seq 就是这条刺激的编号）；
- 给了她，记在那条 stimulus 的 took 里（给了哪几条）；
- 睡着、整理、病着时攒着的放回来，记 pending 的 op release；
- 不给了（这一份一个字都没有），记 pending 的 op drop。
所以先记 pending、再记"已读"的地方，中间断了最多是那句话她看到两次，不会一次都看不到。
每一条记着自己的图（通话送来的一份、他说话时的画面）：给哪一条就带哪一条的图，排在后面的那几条
下一轮给时照样带着；换会话、重启也不丢（图在 images/ 下，记的只是引用）。
"""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import IntEnum
from typing import Any, Iterable

from .. import events as ev


class Level(IntEnum):
    ALONG = 0  # 附带：跟着下一条刺激给，自己不叫她（回执、身体信号变了）
    PLAIN = 1  # 普通：私信、群里叫她、当面说的、工具的动静……做事时排着，歇着叫她，睡着、整理时排着（dfy/core/presence.py）
    RING = 1   # 旧档案里的叫醒级（"ring"）：同 PLAIN 的别名，折叠时读成普通的
    JOLT = 1   # 旧档案里的危机级（"jolt"，已撤）：同 PLAIN 的别名，折叠时读成普通的


@dataclass(frozen=True)
class Stimulus:
    text: str  # 已经带好 [HH:MM:SS] 的那一行
    level: Level
    kind: str = ""  # 是什么事（buzz 手机震、said 他当面说的、knock 敲门……）；附带的可以不写
    group: tuple[str, str] | None = None  # 群里的话：（群名，channel），给她时末尾提醒群里要在群里回
    held: bool = False  # 睡着、整理、病着时到的普通的事：先攒着，回到做事再给
    id: int = 0  # 记下它的那条 pending 事件的 seq
    images: tuple[dict, ...] = ()  # 跟着这一条给的图（file、type，在 images 下哪个目录的 dir），给了它就跟着这一轮的刺激走
    at: datetime | None = None  # 这件事是什么时候的（他开口、她那句放完的那一刻）：一份里按它排；没记的就是放进来的那一刻
    cue: str = ""  # 能勾起回忆的原话（他说的话、群里别人说的话）；空就不参与既视感（dfy/dejavu.py）


def pended(items: tuple[Stimulus, ...], e: ev.Event) -> tuple[Stimulus, ...]:
    """折叠：pending（放进来 / 攒着的放回来 / 不给了）和 stimulus 的 took（给了哪几条）。别的事件原样返回。"""
    p = e.payload
    if e.kind == ev.STIMULUS:
        took = set(p.get("took", ()))
        return tuple(x for x in items if x.id not in took) if took else items
    if e.kind != ev.PENDING:
        return items
    op = p.get("op", "add")
    if op == "add":
        group = tuple(p["group"]) if p.get("group") else None
        return items + (Stimulus(p["text"], Level[p["level"].upper()], p.get("kind", ""), group,
                                 bool(p.get("held")), e.seq, tuple(dict(x) for x in p.get("images", ())),
                                 datetime.fromisoformat(p["at"]) if p.get("at") else e.ts, p.get("cue", "")),)
    if op == "release":  # 攒着的放回来，这回不攒了：排在现有的后面
        return (tuple(x for x in items if not x.held)
                + tuple(replace(x, held=False) for x in items if x.held))
    gone = set(p["ids"])  # drop
    return tuple(x for x in items if x.id not in gone)


class Pending:
    """还没给她的刺激的读写口。队列在状态里（rec.state.pending），写就是记事件。"""

    def __init__(self, rec: Any) -> None:
        self._rec = rec  # dfy.recorder.Recorder：rec(kind, payload) 记事件，rec.state 是折叠出来的状态

    @property
    def _items(self) -> tuple[Stimulus, ...]:
        return self._rec.state.pending

    # ---- 写 ----

    def add(self, text: str, level: Level = Level.PLAIN, kind: str = "", *,
            group: tuple[str, str] | None = None, held: bool = False, images=(),
            at: datetime | None = None, cue: str = "") -> None:
        """at：这件事真正发生的时刻，和放进来的这一刻不一样时才填（他开口的那一刻、她那句放完的那一刻）。
        cue：能勾起回忆的原话（他说的话、群里别人说的话）；空就不参与既视感。"""
        payload: dict = {"text": text, "level": level.name.lower()}
        if at is not None:
            payload["at"] = at.isoformat()
        if images:
            payload["images"] = [{k: x[k] for k in ("file", "type", "dir") if k in x} for x in images]
        if kind:
            payload["kind"] = kind
        if group:
            payload["group"] = list(group)
        if held:
            payload["held"] = True
        if cue:
            payload["cue"] = cue
        self._rec(ev.PENDING, payload)

    def release(self) -> None:
        """攒着的放回来（醒了、整理完了、放开了）：排在现有的后面。"""
        if any(x.held for x in self._items):
            self._rec(ev.PENDING, {"op": "release"})

    def drop(self, ids: Iterable[int], why: str) -> None:
        """这几条不给了。why：empty 这一份一个字都没有。"""
        ids = list(ids)
        if ids:
            self._rec(ev.PENDING, {"op": "drop", "ids": ids, "why": why})

    # ---- 读 ----

    def ready(self) -> list[Stimulus]:
        """这一轮给她的：附带的在前，其余按先后；攒着的不在里面。"""
        out = [x for x in self._items if not x.held]
        return [x for x in out if x.level == Level.ALONG] + [x for x in out if x.level > Level.ALONG]

    def notes(self) -> list[str]:
        """附带的那些（回执之类）：还没交给她的。"""
        return [x.text for x in self._items if x.level == Level.ALONG]

    def stims(self) -> list[str]:
        """会叫她想一轮的那些（攒着的不算）。"""
        return [x.text for x in self._items if not x.held and x.level > Level.ALONG]

    def held(self) -> list[str]:
        """睡着、整理、病着时攒着的那些。"""
        return [x.text for x in self._items if x.held]

    def waiting(self) -> bool:
        """有该叫她想一轮的（攒着的不算，附带的自己不叫她）。"""
        return any(not x.held and x.level > Level.ALONG for x in self._items)
