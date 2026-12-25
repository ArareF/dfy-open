"""约定（设计文档第 5、10 节）：ledger(op, …)，醒着、夜里都能用。

一张带日期的单子：一件事加上哪天见分晓。
- add：我要做的一件事 / 我的一个判断，写哪天见分晓；到期那天的醒来消息里提醒我。
- done / drop：到期核对，写一句结果（做成了、没做成、不追了）。
- list：还在的，加最近有结果的（当自己的证据）。
长期愿望不在这里：并进人格和长期记忆。条目的 id 就是 add 那条事件的编号，只在程序里用；她指一条写那条里的一段原话
（dfy/pointing.py 的 pick，11-27）。"今天"是生活日（time.life_day）。
"""

from datetime import date

from .. import events as ev
from .. import pointing
from . import ANY, Tool
from .time import life_day

OPS = ("add", "done", "drop", "list")
_DONE = {"done": "有结果了", "drop": "不追了"}


def _ledger(hands, args: dict) -> str:
    op = str(args.get("op") or "").strip()
    if op not in OPS:
        return f"ledger 没做：能做的是 {'、'.join(OPS)}，收到的是 {op!r}"
    if op == "list":
        return _list(hands.state, _today(hands))
    result = str(args.get("result") or "").strip()
    if op == "add":
        return _add(hands, str(args.get("text") or "").strip(), str(args.get("due") or "").strip())
    which = str(args.get("which") or "").strip()
    if not which:
        return "ledger 没做：要写是哪条约定（which：那条里的一段原话）。"
    item, hits = pointing.pick(hands.state.agreements, which, lambda x: (x.text,))
    if item is None:
        return "ledger 没做：" + (f"约定里{pointing.many(which, hits, lambda x: x.text)}" if hits
                                  else f"约定里没有写着「{which}」的（list 看得到还在的）。")
    if not result:
        return f"ledger 没做：{_DONE[op]}要写一句结果（result）。"
    hands.rec(ev.AGREEMENT, {"op": op, "id": item.id, "result": result})
    return f"约定「{item.text}」：{_DONE[op]}——{result}"


def _add(hands, text: str, due_raw: str) -> str:
    if not text:
        return "ledger 没做：要写下是什么（text）。"
    try:
        due = date.fromisoformat(due_raw)
    except ValueError:
        return f"ledger 没做：要写哪天见分晓（due，写成 YYYY-MM-DD），收到的是 {due_raw!r}"
    today = _today(hands)
    if due < today:
        return f"ledger 没做：{due:%Y-%m-%d} 已经过去了（今天是 {today:%Y-%m-%d}）。"  # 带年份：写错年份才看得出来
    hands.rec(ev.AGREEMENT, {"op": "add", "text": text, "due": due.isoformat()})
    return f"记下了约定：{text}，{due:%m-%d} 见分晓。"


def _list(s, today: date) -> str:
    lines = [f"- {a.text}（{a.due:%m-%d} 见分晓" + ("，到了" if a.due <= today else "") + "）"
             for a in s.agreements]
    text = "约定：\n" + "\n".join(lines) if lines else "约定里没有还在的条目。"
    if s.settled:
        text += "\n最近有结果的：\n" + "\n".join(f"- {t}：{_DONE.get(op, op)}——{result}" for t, op, result in s.settled)
    return text


def _today(hands) -> date:
    return life_day(hands.rec.clock.now())


LEDGER = Tool(
    "ledger",
    "记下和查看我的约定（一张带日期的小单子）：add 记一件事和哪天见分晓，到日子会想起来；"
    "done 标做成了，drop 标不追了，这两样都要顺手写句结果；list 看还挂着的和最近有结果的。",
    {"type": "object", "properties": {
        "op": {"type": "string", "enum": list(OPS), "description": "add / done / drop / list"},
        "text": {"type": "string", "description": "add 时：是什么事"},
        "due": {"type": "string", "description": "add 时必写：哪天见分晓，YYYY-MM-DD"},
        "which": {"type": "string", "description": "done / drop 时：哪条约定（引那条里的一段原话）"},
        "result": {"type": "string", "description": "done / drop 时必写：一句结果"},
    }, "required": ["op"]},
    "记账", ANY, _ledger)

TOOLS = (LEDGER,)
