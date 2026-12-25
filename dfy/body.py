"""身体那边几样小的说法：多久（"十来分钟""两个多小时"）、他上一句回没回。

身体报的是三根指针（dfy/core/feel.py），
监视器也改看指针。
"""

from datetime import timedelta

from .state import State


def replying(s: State) -> bool:
    """他上次说话以后它还没说过（没发出去的不算说过）：这时说的话是在回他，不是主动找他。"""
    return s.last_user_msg_at is not None and (s.last_out_at is None or s.last_user_msg_at > s.last_out_at)


def unanswered(s: State) -> bool:
    """他上一句读过了、之后它没说过话。还在未读里的不算：那是没看，不是没回。"""
    return not s.unread and replying(s)


def duration(d: timedelta) -> str:
    minutes = int(d.total_seconds() // 60)
    if minutes < 1:
        return "不到一分钟"
    if minutes < 10:
        return f"{minutes}分钟"
    if minutes < 25:
        return "十来分钟"
    if minutes < 50:
        return f"{round(minutes / 10) * 10}分钟"
    if minutes < 90:
        return "一个来小时"
    hours = minutes // 60
    if hours < 24:
        return f"{_count(hours)}个多小时"
    days = hours // 24
    return f"{_count(days)}天多"


def _count(n: int) -> str:
    return {1: "一", 2: "两", 3: "三"}.get(n, str(n))
