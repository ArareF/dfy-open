"""改人格（设计文档第 9 节，12-03 松绑）：revise_self(part, add, edit, drop)，只在大睡整理时落定。
改说话方式（设计文档第 6 节，12-03 松绑）：revise_speech(add, edit, drop)，随时能改，下一段会话起生效。

12-03 取消强制原话举证（sources）与死板的跨天数校验，改为更高自由度：
- 说话方式：她随时按自己感受增删改，不再逼交原话证据。
- 底层人格（自传、我和他）：
  - 删旧条（drop）、改顺现有措辞（edit）：大睡整理时当场直接落定；
  - 新加自我认定（add）：若这次大睡前已经沉淀过（白天或上次大睡记过待定念头），大睡整理时直接落定；
    若是在大睡整理里首次提出的新念头，先记成留到下一次大睡再定的念头（next_big=True），
    期间可以在日记里琢磨或跟他聊聊，下次还认就直接写进人格。
"""

from datetime import date

from .. import config, memdoc, prompting
from .. import events as ev

PARTS = {"自传": "autobiography", "我和他": "relationship"}


def well_founded(days: set[date]) -> bool:
    """保留给历史测试/参考的旧跨天辅助函数（12-03 起底层人格改用隔一晚沉淀，不再按原话天数硬卡）。"""
    return len(days) >= config.PERSONA_MIN_DAYS


def _has_matured(tonight: tuple[dict, ...], name: str) -> bool:
    """这份人格在这一次大睡之前是否已有待沉淀念头（白天记下的，或上次大睡留到这次的 ready 项）。"""
    return any(x.get("about") == name and not x.get("next_big") for x in tonight)


def _defer_persona_add(hands, name: str, raw_add) -> None:
    """把大睡整理里首次提出的人格新条记成留到下一次大睡再落定的念头。"""
    hands.rec(ev.LATER, {"tool": "revise", "about": name, "args": {"doc": name, "add": raw_add}, "next_big": True})


def _revise(hands, args: dict) -> str:
    s = hands.state
    if s.persona is None:
        return "revise 没做：还没有第一版自传。"
    part = PARTS.get(args["part"].strip())
    if part is None:
        return f"revise 没做：part 要是{'或'.join(PARTS)}，收到的是 {args['part']!r}"
    name = args["part"].strip()
    old = getattr(s.persona, part)
    done = memdoc.change(old, args)
    if isinstance(done, list):
        return f"revise 没做（{name}）：" + "；".join(done) + "。"
    doc, ops = done

    # 新加自我认定：若此前未沉淀过，则新加部分留到下次大睡再定；改和删照常当场落定
    if "add" in ops and not _has_matured(s.tonight, name):
        _defer_persona_add(hands, name, args.get("add"))
        if "edit" not in ops and "drop" not in ops:
            return (f"这条放进「{name}」的新想法先记下来，留到下次大睡整理时再落定。"
                    "这段时间可以在日记里多琢磨下，或者跟他聊聊，下次还认就直接写进去。")
        # 既有改/删又有首次新加：先把改/删落定，新加留到下次大睡
        partial_args = {k: v for k, v in args.items() if k != "add"}
        doc, ops = memdoc.change(old, partial_args)
        settled_note = (f" 另外新加的 {len(args.get('add')) if isinstance(args.get('add'), list) else 1} 条先记着，"
                        "留到下次大睡整理时再落定。")
    else:
        settled_note = ""

    hands.rec(ev.PERSONA_REVIEW, {"part": part, "sources": [], "via": "revise_self", "change": True})
    version = s.persona.version + 1
    bio = doc if part == "autobiography" else s.persona.autobiography
    rel = doc if part == "relationship" else s.persona.relationship
    hands.rec(ev.PERSONA, {"version": version, "autobiography": memdoc.plain(bio, prose=True),
                           "relationship": memdoc.plain(rel, prose=True), "why": "revise_self", "part": part,
                           "sources": [], **memdoc.payload(doc), "ops": ops})
    return f"改好了{name}（第 {version} 版）：{memdoc.report(doc, ops)}。醒来后用这一版。{settled_note}"


def _self_later(hands, args: dict) -> str:
    """醒着想改人格：记成给今晚大睡的，到时再决定落不落定。"""
    s = hands.state
    if s.persona is None:
        return "revise 没做：还没有第一版自传。"
    part = PARTS.get(args["part"].strip())
    if part is None:
        return f"revise 没做：part 要是{'或'.join(PARTS)}，收到的是 {args['part']!r}"
    return memdoc.later(hands, "revise", args["part"].strip(), getattr(s.persona, part), args)


def _revise_speech(hands, args: dict) -> str:
    """改自己的「怎么说话」：随时能改，下一段起照新的说，不再要求交原话依据。"""
    old = prompting.speech_doc(hands.state)
    done = memdoc.change(old, args)
    if isinstance(done, list):
        return "revise 没做：" + "；".join(done) + "。"
    doc, ops = done
    hands.rec(ev.SPEECH_STYLE, {"text": memdoc.plain(doc), "sources": [], **memdoc.payload(doc), "ops": ops})
    return f"改好了说话方式：{memdoc.report(doc, ops)}。下一段起照新的说。"


_SOURCES = {"type": "array", "items": {"type": "string"},
            "description": "可选，不再强制要求"}

TOOLS = ()  # 改人格、改说话方式并进了 revise（dfy/tools/revise.py）
