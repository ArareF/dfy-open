"""开新的一段会话时身体照实告诉它的几样（设计文档第 4 节）：上一段开始以后的事（recap）、断片、现在几点的说法。

都从状态和事件表拼出来，不改任何东西；什么时候说、说过没有由 dfy/core/life.py 的 _first 管。
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import body, config
from . import events as ev
from .events import EventLog
from .state import State

_WEEKDAYS = "一二三四五六日"
_DAYPARTS = ((5, "凌晨"), (8, "早上"), (11, "上午"), (13, "中午"), (18, "下午"), (23, "晚上"), (24, "深夜"))
# recap 要看的事件类型
_RECAP_KINDS = (ev.SESSION_END, ev.MIGRATE, ev.LAYERS, ev.MEMORY, ev.DIARY)


@dataclass
class Recap:
    """上一次醒来以后的事（recap）。"""
    last_end: dict | None = None  # 最近一条 session_end 的 payload
    changed: dict[str, bool] = field(default_factory=dict)  # 改过的记忆层：名字 → 一直在（顺序按最后一次改的时间）
    migrated: list[tuple[str, dict]] = field(default_factory=list)  # 上次醒来以后迁过档案：（migrate / layers，payload）


def recap(log: EventLog, before: int | None = None) -> Recap:
    """上一次醒来（上一条 session_start）以后的事：开新的一段时要告诉它的。before：只看这条之前的。
    只按类型读用得到的几种，不翻整张表。"""
    # 旧身体的档案没有 session_start：从它最后一次快照起
    start = log.last_of(ev.SESSION_START, ev.SNAPSHOT, before=before)
    r = Recap()
    for e in log.of_kinds(*_RECAP_KINDS, since=start.seq if start else 0, before=before):
        p = e.payload
        if e.kind == ev.SESSION_END:
            r.last_end = p
        elif e.kind == ev.MIGRATE:
            r.migrated.append(("migrate", p))  # 迁移以后还没醒过：只在这之后第一次醒来说一次
        elif e.kind == ev.LAYERS:
            r.migrated.append(("layers", p))
        elif e.kind == ev.MEMORY and not p.get("by"):
            # 它自己改的才算"上次醒来以后改过的"；迁移、冷启动写的不算
            r.changed["学到的" if p.get("part") == "learned" else "长期记忆"] = True
        elif e.kind == ev.DIARY and not p.get("by") and p.get("day"):
            r.changed[f"{p['day'][5:]} 的日记"] = True
    return r


def time_phrase(now: datetime) -> str:
    """"现在"的说法：周几、哪个时段、几点（生活时区）。"""
    local = now.astimezone(config.LIFE_TZ)
    part = next(name for end, name in _DAYPARTS if local.hour < end)
    return f"周{_WEEKDAYS[local.weekday()]}{part} {local:%H:%M}"


def blackout(s: State, label: Callable[[str], str]) -> str:
    """停机维护或意外中断：暂停了多久、之前在干嘛（label 给活动的说法）、没说出去的话。"""
    b = s.blackout
    if b is None:
        return "这是第一次醒来。"
    span = f"{_hhmm(b.since)} 到 {_hhmm(b.until)}"
    if b.until - b.since >= timedelta(days=1):
        span = f"{_mdhm(b.since)} 到 {_mdhm(b.until)}"
    was = f"之前在{label(b.was)}。" if b.was else ""
    dur = body.duration(b.until - b.since)
    if b.clean:
        text = f"身体停机维护了一阵：从 {span}，共{dur}。{was}"
    else:
        text = f"刚才突然中断了一阵：从 {span}，共{dur}。{was}像是意外断了。"
    if b.unsent:
        text += "之前没说出去的：" + "".join(f"「{x}」" for x in b.unsent)
    return text


def _hhmm(t: datetime) -> str:
    return f"{t.astimezone(config.LIFE_TZ):%H:%M}"


def _mdhm(t: datetime) -> str:
    return t.astimezone(config.LIFE_TZ).strftime("%m-%d %H:%M")
