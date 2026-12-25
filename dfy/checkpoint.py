"""可丢弃的状态快照。事件只追加，快照和事件同库；失效时照常从头折叠。

只存 JSON。还原时类型由本地 State 的字段声明决定，档案中没有可执行的类名或函数。
"""

import json
import logging
import sqlite3
from dataclasses import fields, is_dataclass
from datetime import date, datetime, timedelta
from types import UnionType
from typing import get_args, get_origin
from zlib import crc32

from .events import EventLog
from .kernel.stimuli import Level
from .session import SessionView
from .state import SeenKeys, State

VERSION = 4  # 感受里多记这一阵各件事费了多少体力。快照格式或旧事件折叠规则改变时递增。
log = logging.getLogger(__name__)


def _json(value):
    if is_dataclass(value):
        return vars(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return value.days, value.seconds, value.microseconds
    if isinstance(value, SeenKeys):
        return list(value)
    if isinstance(value, SessionView):
        return value.seq, value.system, value.messages
    raise TypeError(type(value).__name__)


def _restore(kind, value):
    """只沿声明的字段和元组往下走。事件原文、工具参数等 dict 里本来就是 JSON。"""
    origin = get_origin(kind)
    if origin is UnionType:  # State 中的可选字段都是 T | None
        return None if value is None else _restore(get_args(kind)[0], value)
    if origin is tuple and isinstance(value, list):
        types = get_args(kind)
        if types[-1] is Ellipsis:
            return tuple(_restore(types[0], item) for item in value)
        return tuple(_restore(t, item) for t, item in zip(types, value, strict=True))
    if is_dataclass(kind) and isinstance(value, dict):
        spec = fields(kind)
        if len(value) != len(spec):
            raise ValueError("快照字段有变")
        return kind(**{f.name: _restore(f.type, value[f.name]) for f in spec})
    if kind in (datetime, date):
        return kind.fromisoformat(value)
    if kind is timedelta:
        days, seconds, micros = value
        return timedelta(days, seconds, micros)
    if kind is Level:
        return Level(value)
    if kind is SeenKeys and isinstance(value, list):
        return SeenKeys(value)
    if kind is SessionView:
        return SessionView.from_messages(*value)
    if type(value) is kind or (kind is float and type(value) is int):
        return value
    raise ValueError("快照字段类型有变")


def _dump(value) -> bytes:
    return json.dumps(value, default=_json, ensure_ascii=False, separators=(",", ":")).encode()


def _checksum(events: EventLog, seq: int, body: bytes) -> int:
    # 同库的事件历史不可覆盖。额外核对首条和折叠截止那条，防止误拷缓存或内容损坏。
    first, last = events.get(1), events.get(seq)
    if first is None or last is None:
        raise ValueError("找不到快照对应的事件")
    return crc32(body, crc32(_dump((first, last))))


def load(events: EventLog) -> tuple[State, int]:
    try:
        row = events.checkpoint()
        if row is not None:
            seq, version, body, checksum = row
            if version != VERSION:
                log.warning("状态快照版本不符，按现行规则从头折叠")
            elif _checksum(events, seq, body) != checksum:
                log.warning("状态快照损坏或与事件不符，从头折叠")
            else:
                return _restore(State, json.loads(body)), seq
    except (sqlite3.Error, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        log.warning("状态快照读不了（%s），从头折叠", type(exc).__name__)
    return State(), 0


def save(events: EventLog, seq: int, state: State) -> None:
    try:
        # 序列化时没有持有写锁，最后只用一条语句换掉旧快照。
        body = _dump(state)
        events.save_checkpoint(seq, VERSION, body, _checksum(events, seq, body))
    except (sqlite3.Error, ValueError, TypeError, RecursionError) as exc:
        log.warning("第 %d 条后的状态快照未保存（%s），已提交的事件不受影响", seq, type(exc).__name__)
