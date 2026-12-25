"""夜里的校对员（设计文档第 9 节"夜里整理"）。

大睡那次整理完、她调 tidy 收尾时，身体先请校对员（帮手那家，11-28 起 Gemini Neon，以前是 Claude）把这次的整理看一遍：这次回看的材料（开始整理时那条刺激原文）、上次整理以后各层的改动
（加了什么、改前改后、删了什么和理由）、整理后的各层（带编号）、这次写的日记、约定。校对员只读、只指出来，
只报删得没道理的、该放下没放下的、和档案对不上的、该关没关的约定；不评文风，不替它写。
有话就推一条刺激给它（prompts/night_check.md），它处理完再调 tidy 才起来；一次整理只看一次（state.night_checked）。
记 night_check：findings，或者没看成时的 error。没看成照常起来，不拦它。
"""

import threading
from contextlib import contextmanager
from datetime import datetime

from . import config, helper, memdoc, prompting
from . import events as ev
from .llm import LLMError
from .speech import stamp
from .tools.time import life_day

KINDS = ("删得没道理", "该放下没放下", "和档案对不上", "该关没关的约定", "该归拢或瘦身", "值得往上沉淀")
SCHEMA = {
    "type": "object",
    "properties": {"findings": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": list(KINDS)},
            "where": {"type": "string", "description": "哪一层、附一小段该条目的原话，或者哪条约定"},
            "what": {"type": "string", "description": "对它说的话，一两句"},
            "evidence": {"type": "string", "description": "依据：事件的 #编号，或条目里的一段原话"},
        },
        "required": ["kind", "where", "what", "evidence"],
        "additionalProperties": False,
    }}},
    "required": ["findings"],
    "additionalProperties": False,
}
CHAT_SCHEMA = {
    "type": "object",
    "properties": {"reply": {"type": "string", "description": "直接回应它的问题或反驳，简明清晰，不代写句子、不替它做决定"}},
    "required": ["reply"],
    "additionalProperties": False,
}
_LAYERS = (ev.MEMORY, ev.SPEECH_STYLE, ev.PERSONA, ev.PERSON)
_PARTS = {"longterm": "长期记忆", "learned": "学到的", "autobiography": "自传", "relationship": "\"我和他\""}


@contextmanager
def _beating(progress):
    """等校对员时隔一会儿刷一次存活信号：思考挡高，一次要读几分钟，不写事件，健康检查会当成卡死。调用自己有时限。"""
    done = threading.Event()

    def beat():
        while not done.wait(config.NIGHT_CHECK_BEAT_SECONDS):
            progress()

    t = threading.Thread(target=beat, name="night-check-beat", daemon=True)
    t.start()
    try:
        yield
    finally:
        done.set()
        t.join()


def check(hands, now: datetime, *, done: str = "done", before: str = "睡着之前", then: str = "睡") -> str | None:
    """看一遍：有话返回推给它的那条刺激；没话、没看成为 None（照常睡）。都记 night_check。
    done / before / then：收尾那一下叫什么（大睡醒来前 tidy 了就起来；清醒期的旧档案是 done 了就睡）。"""
    if hands.checker.provider == "anthropic" and helper.month_left(hands.state, now) <= 0:
        hands.rec(ev.NIGHT_CHECK, {"error": "这个月 Claude 的额度用完了"})
        return None
    system = prompting.render("night_check_system", max=str(config.NIGHT_CHECK_MAX_FINDINGS)).strip()
    try:
        given = materials(hands, now)
        with _beating(hands.progress):
            out = hands.checker.ask_json("night_check", system, given, SCHEMA)
        findings = [{k: str(x[k]) for k in ("kind", "where", "what", "evidence")}
                    for x in out["findings"]][:config.NIGHT_CHECK_MAX_FINDINGS]
    except (LLMError, KeyError, TypeError) as e:  # 系统边界：调用没成，或者回来的形状不对
        hands.rec(ev.NIGHT_CHECK, {"error": str(e) or type(e).__name__})
        return None
    hands.rec(ev.NIGHT_CHECK, {"findings": findings})
    if not findings:
        return None
    lines = [f"{i}. {x['kind']}（{x['where']}）：{x['what']}（依据：{x['evidence']}）" for i, x in enumerate(findings, 1)]
    return stamp(now, prompting.render("night_check", findings="\n".join(lines), done=done, before=before,
                                       then=then).strip())


def consult(hands, now: datetime, question: str) -> str:
    """大睡整理期间和校对员有限次双向商量（方案 A，硬上限 config.NIGHT_CHECK_MAX_CHATS 轮）。
    只读、不替它改；每次记一条带 asked 的 night_check，整理完清零。"""
    s = hands.state
    limit = config.NIGHT_CHECK_MAX_CHATS
    if s.night_chats >= limit:
        return f"校对员 没做：这次整理已经和校对员商量过 {limit} 轮了，剩下的由你自己拿主意。"
    if hands.checker.provider == "anthropic" and helper.month_left(s, now) <= 0:
        hands.rec(ev.NIGHT_CHECK, {"asked": question, "error": "这个月 Claude 的额度用完了"})
        return "校对员 没做成：校对员这个月的额度用完了，剩下的由你自己定。"
    system = prompting.render("night_check_chat").strip()
    prior = _prior_checks(hands.rec.log, s.memory_tidied_seq)
    content = materials(hands, now)
    if prior:
        content += "\n\n# 这次整理中已经和校对员沟通过的内容\n\n" + prior
    content += f"\n\n# 她现在问你 / 对你说的话\n\n{question}"
    try:
        with _beating(hands.progress):
            out = hands.checker.ask_json("night_check_chat", system, content, CHAT_SCHEMA)
        reply = str(out["reply"]).strip()
        if not reply:
            raise LLMError("校对员返回了空回复")
    except (LLMError, KeyError, TypeError) as e:
        hands.rec(ev.NIGHT_CHECK, {"asked": question, "error": str(e) or type(e).__name__})
        return f"校对员 没做成：{e or type(e).__name__}。先由你自己决定吧。"
    hands.rec(ev.NIGHT_CHECK, {"asked": question, "reply": reply})
    left = max(0, limit - hands.state.night_chats)
    tail = f"（这是校对员的看法，改不改由你；这次整理还能商量 {left} 轮。）" if left else "（这是校对员的看法，改不改由你；这次整理的商量次数用完了。）"
    return f"校对员回你：\n{reply}\n\n{tail}"


def _prior_checks(log: ev.EventLog, since: int) -> str:
    """这次大睡整理里已有的校对意见和商量记录，供下一轮追问时衔接上下文。"""
    blocks = []
    for e in log.of_kinds(ev.NIGHT_CHECK, since=since):
        p = e.payload
        if p.get("findings"):
            lines = [f"- {x['kind']}（{x['where']}）：{x['what']}（依据：{x['evidence']}）" for x in p["findings"]]
            blocks.append("校对员刚才指出的意见：\n" + "\n".join(lines))
        elif p.get("asked") and p.get("reply"):
            blocks.append(f"她问：{p['asked']}\n校对员答：{p['reply']}")
    return "\n\n".join(blocks)


def materials(hands, now: datetime) -> str:
    """给校对员看的：今晚回看的材料、上次整理以后各层的改动、整理后的各层、今晚的日记、约定。"""
    s, log = hands.state, hands.rec.log
    since = s.memory_tidied_seq
    # 从进入整理那一刻起：大睡醒来前的那次整理（act tidy big）；清醒期的旧档案是 night start
    start = next(e for e in reversed(list(log.of_kinds(ev.NIGHT, ev.ACT, since=since)))
                 if (e.kind == ev.NIGHT and e.payload["op"] == "start")
                 or (e.kind == ev.ACT and e.payload.get("act") == "tidy" and e.payload.get("why") == "big"))
    told = next(log.of_kinds(ev.STIMULUS, since=start.seq)).payload["text"]
    changes, people = [], {}
    for e in log.of_kinds(*_LAYERS, since=since):
        p = e.payload
        if e.kind == ev.PERSON:
            people[p["id"]] = p["name"]
        if p.get("ops"):
            changes += _ops(e)
    layers = [("自传", memdoc.numbered(s.persona.autobiography, prose=True) if s.persona else ""),
              ("\"我和他\"", memdoc.numbered(s.persona.relationship, prose=True) if s.persona else ""),
              ("长期记忆", memdoc.numbered(s.longterm)), ("学到的", memdoc.numbered(s.learned)),
              ("说话方式", memdoc.numbered(prompting.speech_doc(s)))]
    layers += [(f"认识的人·{x.name}", memdoc.numbered(x.doc)) for x in s.people if x.id in people]
    day = hands.diary_day() if hasattr(hands, "diary_day") else life_day(now)  # 大睡入睡那天
    diary = next((x.text for x in s.diaries if x.day == day), "（今晚没写）")
    agreements = [f"#{a.id} {a.text}（{a.due:%m-%d} 见分晓）" for a in s.agreements]
    settled = [f"#{p['id']} {_said(log, p['id'])}——{'有结果了' if p['op'] == 'done' else '不追了'}：{p.get('result', '')}"
               for p in (e.payload for e in log.of_kinds(ev.AGREEMENT, since=since)) if p["op"] in ("done", "drop")]
    return "\n\n".join((
        f"# 今晚回看的材料（进入夜里时身体推给它的那条，原样）\n\n{told}",
        "# 上次整理以后这几层的改动（#事件编号）\n\n" + ("\n".join(changes) or "（没改）"),
        "# 整理后的各层（方括号里是条目编号）\n\n" + "\n\n".join(f"## {name}\n\n{text or '（空的）'}" for name, text in layers),
        f"# 今晚的日记（{day:%m-%d}）\n\n{diary}",
        "# 约定\n\n还在的：\n" + ("\n".join(agreements) or "（没有）") + "\n\n上次整理以后有结果的：\n" + ("\n".join(settled) or "（没有）"),
    ))


def _ops(e: ev.Event) -> list[str]:
    p = e.payload
    layer = (f"认识的人·{p['name']}" if e.kind == ev.PERSON else "说话方式" if e.kind == ev.SPEECH_STYLE
             else _PARTS[p["part"]])
    ops = p["ops"]
    return ([f"#{e.seq} {layer} 加 [{x['id']}]：{x['text']}" for x in ops.get("add", ())]
            + [f"#{e.seq} {layer} 改 [{x['id']}]：{x['was']} → {x['text']}" for x in ops.get("edit", ())]
            + [f"#{e.seq} {layer} 删 [{x['id']}]：{x['text']}（理由：{x['why']}）" for x in ops.get("drop", ())])


def _said(log: ev.EventLog, agreement: str) -> str:
    """约定的原文（约定的编号就是记下它的那条事件）。"""
    return log.get(int(agreement)).payload["text"]
