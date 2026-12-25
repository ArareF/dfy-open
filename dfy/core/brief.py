"""大脑的描述：开会话时拼好的系统提示，和开新一段时的第一条（框架图"大脑的描述"一组）。

- 系统提示开会话时拼好就不再动，依次是：人格（自传、我和他）、长期记忆、学到的、最近一篇日记（写了才有）、
  今日已经发生（有才有）、说话方式、世界说明、工具名片。说话方式并进来，不再每轮追加（改了下一段起照新的）。
- 开新一段的第一条，是心跳那份完整状态：现在几点、为什么开了新的一段、三根数、客户端在不在、眼睛耳朵这会儿的、
  谁在等谁回，再把原来醒来消息里交代的几样跟在后面（断了多久、没说出去的话、改过哪几条记忆、
  快到期的约定）。
"""

from datetime import datetime

from .. import memdoc, memview, prompting
from ..state import State
from ..tools.rest import system_text as today_text
from ..tools.time import life_day
from ..wake_text import time_phrase


def system(s: State, cards_text: str, *, now: datetime | None = None) -> str:
    """开会话时的系统提示。cards_text：这一段的工具名片（dfy/core/cards.py 的 card_text）。
    给了 now，学到的只放眼前的那些，早的沉在后面（dfy/memview.py）；不给照整份放。"""
    if now is not None and s.learned is not None:
        view = memview.partition(s.learned, life_day(now))
        learned = memview.render_learned(view)
    else:
        learned = memdoc.shown(s.learned)
    parts = [
        prompting.persona_text(s.persona) or prompting.NO_PERSONA,
        f"# 长期记忆\n\n{memdoc.shown(s.longterm) or '（还是空的）'}",
        f"# 学到的\n\n{learned or '（还是空的）'}",
    ]
    if s.diaries:
        d = max(s.diaries, key=lambda x: x.day)
        parts.append(f"# 最近一篇日记（{d.day:%m-%d}）\n\n{d.text}")
    today = today_text(s)
    if today:
        parts.append(today)
    parts.append(prompting.render("speech_core", style=memdoc.shown(prompting.speech_doc(s))).strip())
    parts.append(prompting.render("world_core").strip())
    parts.append(f"# 工具名片\n\n{cards_text}" if cards_text else "# 工具名片\n\n（这一段没有接上的工具。）")
    return "\n\n".join(p.rstrip() for p in parts) + "\n"


def first(now: datetime, *, why: str, feel: str, client: str, senses: str = "", waiting: str = "",
          notes: tuple[str, ...] = ()) -> str:
    """开新一段的第一条：心跳那份完整状态，后面跟着原来醒来消息里那几样（有才写）。
    why：为什么开了新的一段（刚醒、整理过、身体换了……），身体照实说，被强制的说清不是她选的。
    调用方用 speech.stamp 加上时刻。"""
    lines = [f"现在是{time_phrase(now)}。{why}".rstrip(), f"{feel}。", client]
    lines += [x for x in (senses, waiting, *notes) if x]
    return "\n".join(lines)
