"""心跳：刺激断了才补位，递身体的完整状态（框架图"心跳"一组）。

- 补位：这之后没有新的刺激来，到 config.HEART_GAP 跳一次。一轮做完手上没事了她就歇着（dfy/core/life.py 的 _still）：
  不定多久的从歇下算起，定了多久（quiet 的 minutes）的到点跳，跳就把她叫回来。体力满了歇不下去、醒着安静待着的，
  从她一轮想完算起。睡着、整理时不跳（睡醒、整理完开新一段的第一条就是完整状态，见 dfy/core/brief.py）。
- 递什么：几点、三根数、客户端在不在、眼睛耳朵这会儿的、谁在等谁回、各家首页新出现了什么（dfy/organs/picks.py）。报的是当下的，不带之前攒着的（11-16 他定）。
- 心跳自己没有话：只报量得出来的事，不替她拿主意。只有一处例外：安静满了 HEART_GAP、这一段又攒得多时，
  体感后面多一句想整理的感觉（dfy/core/feel.py 的 tidy_urge），整不整理由她。
"""

from datetime import datetime

from .. import config
from ..speech import stamp
from ..wake_text import time_phrase
from . import feel as feelmod


def due(now: datetime, quiet_since: datetime | None, rest_until: datetime | None) -> bool:
    """该不该跳：她定的歇到点了，或者安静了 HEART_GAP 还没有新的刺激来。quiet_since 为 None 是她不在安静着（在做事）。"""
    if rest_until is not None:
        return now >= rest_until
    return quiet_since is not None and now - quiet_since >= config.HEART_GAP


def next_at(quiet_since: datetime | None, rest_until: datetime | None) -> datetime | None:
    """下一次该跳的时刻（主循环拿它算睡到几点再醒来看一眼）。"""
    if rest_until is not None:
        return rest_until
    return quiet_since + config.HEART_GAP if quiet_since is not None else None


def beat(now: datetime, *, feel: str, client: str, senses: str = "", waiting: str = "", picks: str = "",
         why: str = "") -> str:
    """一次心跳的那一条刺激。why：为什么这时候跳（歇到点了……），没有就不写。"""
    head = f"现在是{time_phrase(now)}。{why}".rstrip()
    lines = [stamp(now, head), f"{feel}。", client]
    lines += [x for x in (senses, waiting, picks) if x]
    return "\n".join(lines)


def overslept(f: feelmod.Feel) -> str:
    """精力已经到了睡觉能回到的头（FEEL_SLEEP_CAP）、体力还没到：要睡、小睡醒来时照实说精力不会再涨了。
    没到，或者两根都到了（睡够了，该醒了）就是空的。"""
    if f.energy < f.rates.sleep_cap or feelmod.slept_enough(f):
        return ""
    return f"精神已经养足了，再睡只回体力（精力 {round(f.energy)}）。"
