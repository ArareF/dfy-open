"""记忆的几层（设计文档第 9 节）：一直带着的几份文档。

- revise_memory(add, edit, drop)：长期记忆，只在大睡那次整理时改。网上的东西不往这里写（world_core.md 里写着）。
- revise_learned(add, edit, drop)：学到的（知识、梗、网上来的），整理时改。来源一律按网上对待，不能当 revise_self 的依据。
- write_diary(text)：日记，大睡那次整理时写，一天一篇；同一个生活日再写一次就是改写那天那篇。属于病历，是它自己的隐私。
  生活日按 time.life_day：过了零点才睡，写的还是前一天的日记（醒来系统提示里"昨天的日记"就是它）。

长期记忆和学到的一条条加、改、删，删要写为什么（dfy/memdoc.py）；
日记照旧整篇写。改一次记一条事件（memory / diary，属于病历），memory 带改完的全部条目和这次做了什么（ops）。
系统提示在会话开始时冻结：夜里改的，醒来就是新的；歇着改的，歇成了、开了新的一段才带着。结果里照实说。
"""

from .. import events as ev
from .. import memdoc
from ..state import settling
from . import NIGHT, Tool
from .time import life_day


def _revise(hands, args: dict, part: str, name: str, label: str, after: str) -> str:
    """按 add / edit / drop 改这一层，记一条 memory；不成就照实说（整次不做）。"""
    doc = getattr(hands.state, part) or memdoc.Doc()
    done = memdoc.change(doc, args, default_untitled=True)
    if isinstance(done, list):
        return f"{name} 没做：" + "；".join(done) + "。"
    doc, ops = done
    hands.rec(ev.MEMORY, {"part": part, "text": memdoc.plain(doc), **memdoc.payload(doc), "ops": ops})
    return f"改好了{label}：{memdoc.report(doc, ops)}。{after}"


def _memory_later(hands, args: dict) -> str:
    return memdoc.later(hands, "revise", "长期记忆", hands.state.longterm or memdoc.Doc(), args, default_untitled=True)


def _revise_memory(hands, args: dict) -> str:
    return _revise(hands, args, ev.LONGTERM, "revise", "长期记忆", "醒来后用这一版。")


def _revise_learned(hands, args: dict) -> str:
    s = hands.state
    if not settling(s):
        return memdoc.later(hands, "revise", "学到的", s.learned or memdoc.Doc(), args, default_untitled=True)
    return _revise(hands, args, ev.LEARNED, "revise", "学到的", "下一段起用这一版。")


def _write_diary(hands, args: dict) -> str:
    text = args["text"].strip()
    if not text:
        return "write_diary 没做：什么也没写。"
    # 写的是哪一天：大睡醒来前的整理写的是入睡那天（hands.diary_day），别的时候就是现在这个生活日
    day = hands.diary_day() if hasattr(hands, "diary_day") else life_day(hands.rec.clock.now())
    again = any(x.day == day for x in hands.state.diaries)
    hands.rec(ev.DIARY, {"day": day.isoformat(), "text": text})
    done = f"重写了 {day:%m-%d} 的日记" if again else f"写好了 {day:%m-%d} 的日记"
    return f"{done}（{len(text)} 字）。"


WRITE_DIARY = Tool(
    "write_diary",
    "写今天的日记：第一人称，记我自己的回忆和感受，挑今天真正留在心里的写，不用面面俱到。"
    "一天一篇，同一个生活日再写一次会覆盖改写。只在大睡那次整理时写。",
    {"type": "object", "properties": {
        "text": {"type": "string", "description": "今天这一篇的全文"},
    }, "required": ["text"]},
    "整理", NIGHT, _write_diary)

TOOLS = (WRITE_DIARY,)
