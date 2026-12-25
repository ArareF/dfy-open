"""把一件事交给子代理（dfy/helper.py）：ask_helper。它只写计划书，不替她动手。交出去就接着过，
写好了存进工作室、推一条刺激告诉她（dfy/organs/aide.py）。
要交出去的话先过泄露反射：模型在外面，同工作室往外写的工具。"""

from .. import config, helper
from .. import events as ev
from ..kernel.gates import leaking
from . import AWAKE, Tool


def _ask(hands, args: dict) -> str:
    task = args["task"].strip()
    if not task:
        return "ask_helper 没做：要写让它办什么。"
    if len(task) > config.HELPER_TASK_CHARS:
        return f"ask_helper 没做：交代最多 {config.HELPER_TASK_CHARS} 字，细节可以先写进工作室的文件，让它去读。"
    if hands.helper is None:
        return "ask_helper 没做成：这边没接帮手。"
    s = hands.state
    if s.helper_running is not None:
        return "ask_helper 没做：它还在做上一件，一次一件。"
    budget = config.HELPER_TASK_USD
    if hands.helper.provider == "anthropic":
        room = helper.left_today(s, hands.rec.clock.now()) - config.HELPER_RESERVE_USD
        if room < config.HELPER_MIN_USD:
            return "ask_helper 没做：今天请不动它了，改天再说。"
        budget = min(budget, room)
    leak = leaking(hands.senses, "ask_helper", "ask_helper（要交给外面的模型）", task, what="交代的话")
    if leak:
        return leak
    e = hands.rec(ev.HELPER, {"op": "start", "task": task, "budget": round(budget, 4), "provider": hands.helper.provider})
    hands.helper.start(e.seq, task, budget)
    return "交给它了。它在旁边写计划书，写好了会知道。"


ASK = Tool(
    "ask_helper",
    "我能把一件事交给帮手，让它先想清楚、写一份我照着就能做的计划书。它能列工作室里的文件、读文件、看图、读手册，也能搜网页、读网页；但改不了我的文件，也跑不了程序，动手的是我自己。它在旁边单独写，我不用等，写好了会知道；计划书放在工作室的「帮手的计划/」里，我用「工作室·读」看。它不认识我，也没有我的记忆，所以要写清楚要什么、在哪、做到什么程度算好；私人信息不要写进去。一次交一件。人格和记忆我自己定，不交给它。",
    {"type": "object", "properties": {"task": {"type": "string", "description": "交代的话：要什么、在哪、做到什么程度算好"}},
     "required": ["task"]},
    "托帮手办事", AWAKE, _ask, work=True)


def _read_plan(hands, args: dict) -> str:
    """只认这份计划送达时给的补读标记。旧档只记了 told，无法据此推断审核结果。"""
    number = args["id"]
    plan = None
    for e in hands.rec.log.of_kinds(ev.HELPER, since=number):
        p = e.payload
        if p.get("id") != number:
            continue
        if p["op"] == "done" and p["ok"]:
            plan = p["report"]
        if p["op"] == "told":
            if p.get("readable") and plan is not None:
                return plan
            break
    return "read_plan 没做：没有这个编号可以补读的计划书。"


READ_PLAN = Tool(
    "read_plan", "帮手的计划书没放进工作室或文件太大时，我能按提醒里的编号读原文。没看完用「接着看」。",
    {"type": "object", "properties": {"id": {"type": "integer", "description": "计划书编号"}},
     "required": ["id"]},
    "读帮手的计划", AWAKE, _read_plan, numbered=frozenset({"id"}))
