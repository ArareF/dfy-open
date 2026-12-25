"""今日已经发生（设计文档第 4、9 节）：write_today（她整理时用「记·今日已经发生」调到），和系统提示里列出来的那段。

write_today 把上次整理以后的事一条条加进"今日已经发生"（add），已经记下的原样留着；要删得点名哪一条、写为什么、
并进这次 add 的第几条（drop 的 into，就此删掉写 0；身体核对那条真写了，11-09 起，之前好几次说并进了、那条却没写）。
10-31 起这样：以前每次整段重写，删是重写时漏写出来的，10-30 早上定的名字下午就这么丢了。记 today（add、drop 带好编号，
upto 是写下时最新的那条事件）。编号只在程序里用：她看到的条目不带编号，删哪一条写那条里的一段原话（dfy/pointing.py，11-27）。
"""

from datetime import datetime
import re

from .. import config, pointing
from .. import events as ev
from ..body import duration
from ..state import State, TodayItem, fold
from . import ANY, Tool

# 系统展示今日条目时自动加上的前缀（如「- 15:18 记（7个多小时前）：」或「11-28 15:18 记：」），写入时剥离防重复
_TODAY_PREFIX = re.compile(r"^(?:-\s*)?(?:\d{2}-\d{2}\s+)?\d{2}:\d{2}\s*记(?:（[^）]*）)?[：:]\s*")


def _clean_today_entry(text: str) -> str:
    s = text.strip()
    while (cleaned := _TODAY_PREFIX.sub("", s, count=1).strip()) != s:
        s = cleaned
    return s




def _write_today(hands, args: dict) -> str:
    s = hands.state
    if s.tidy is None:
        return "write_today 没做：今日已经发生在整理时记，这会儿不用记。"
    if s.tidy == "big":  # 大睡那次整理完今日已经发生就清空了：要留的记进别的几份
        return "write_today 没做：大睡那次整理完今日已经发生就清空了，这次不记；要留下的记进长期记忆、学到的这几份。"
    raw_add = args.get("add")
    if isinstance(raw_add, str):
        raw = [raw_add]
    elif isinstance(raw_add, list):
        raw = list(raw_add)
    elif raw_add is None:
        raw = []
    else:
        return "write_today 没做：add 要是一组条目（字符串列表）。"
    cleaned = [_clean_today_entry(t) if isinstance(t, str) else "" for t in raw]
    written = [k for k, t in enumerate(cleaned) if t]  # add 里有字的那几条（下标）
    adds = [cleaned[k] for k in written]
    # 编号接着今天用过的往下数（删掉的号不再用），夜里整理完从 1 重新数
    first = max((x.id for x in s.today + tuple(x for x, _ in s.today_dropped)), default=0) + 1
    drops, problems = [], []
    raw_drop = args.get("drop")
    if raw_drop is None:
        drop_list = []
    elif isinstance(raw_drop, list):
        drop_list = raw_drop
    elif isinstance(raw_drop, dict):
        drop_list = [raw_drop]
    else:
        return "write_today 没做：drop 要是一个列表。"
    for d in drop_list:
        said = str(d.get("which") or "").strip() if isinstance(d, dict) else ""
        why = str(d.get("why") or "").strip() if isinstance(d, dict) else ""
        into = d.get("into") if isinstance(d, dict) else None
        item, hits = pointing.pick(s.today, said, lambda x: (x.text,))
        that = f"「{pointing.clip(item.text)}」那条" if item is not None else ""
        if not said:
            problems.append("drop 里有一条没写删哪一条（which：那条里的一段原话）")
        elif item is None:
            problems.append(pointing.many(said, hits, lambda x: x.text) if hits else f"没有写着「{said}」的一条")
        elif not why:
            problems.append(f"删{that}要写为什么")
        elif any(x["id"] == item.id for x in drops):
            problems.append(f"{that}点了两次")
        elif not isinstance(into, int) or isinstance(into, bool) or into < 0:
            # 11-08、11-09：好几次删了说"并进新的一条"，那条却没写，整晚的事就这么丢了。并进哪条要点名，身体核对
            problems.append(f"删{that}要写 into：并进这次 add 的第几条（从 1 数），不并进哪条、就此删掉写 0")
        elif into and into - 1 not in written:
            problems.append(f"{that}说并进 add 的第 {into} 条，可这次 add 里没有第 {into} 条"
                            f"（只写了 {len(adds)} 条；已经记下的条目改不了，要并就把它也删了，在 add 里写一条合起来的）")
        else:
            drops.append({"id": item.id, "why": why} | ({"into": first + written.index(into - 1)} if into else {}))
    if problems:
        return "write_today 没做：" + "；".join(problems) + ("" if s.today else "（现在还一条都没有）") + "。"
    if not adds and not drops:
        return "write_today 没做：什么也没写。"
    hands.rec(ev.TODAY, {"add": [{"id": first + i, "text": t} for i, t in enumerate(adds)], "drop": drops,
                         "upto": hands.rec.log.last().seq})
    return "写好了，整理完眼前的细节就放下了。"


def items_text(items: tuple[TodayItem, ...], now: datetime | None = None) -> str:
    """一条条列出来：记下的时间（身体标的）、内容，不带编号。给了 now 再标多久以前记的（整理时看得出哪些旧了，可以压得狠一点）；
    系统提示是冻结的，不标。"""
    ago = (lambda x: f"（{duration(now - x.at)}前）") if now is not None else (lambda x: "")
    return "\n".join(f"- {_hm(x.at)} 记{ago(x)}：{x.text}" for x in items)




def system_text(s: State) -> str:
    """系统提示里世界说明之前的那段：今日已经发生的条目。没有（还没整理过、都删了，或大睡那次整理完清空了）为空。"""
    if not s.today:
        return ""
    return f"# 今日已经发生（{s.today_at.astimezone(config.LIFE_TZ):%m-%d}，整理时一条条记的）\n\n{items_text(s.today)}"


def restore(log: ev.EventLog, now: datetime, ids: list[int], reason: str = "", who: str = "") -> list[TodayItem]:
    """把白天误删的条目放回今日已经发生（scripts/restore_today.py，别的进程调）：先核对这些编号都在"白天删掉的"里，
    再写入一条 restore（不写调阅留痕、不告知她）。返回放回的条目。"""
    del who
    dropped = {x.id: x for x, _ in fold(log.all()).today_dropped}
    missing = [n for n in ids if n not in dropped]
    if missing:
        raise ValueError(f"这几条不在白天删掉的里：{missing}（可能已经放回、或夜里整理过了）")
    ev.append_external(log, now, ev.RESTORE, {"ids": sorted(ids), "about": reason})
    return [dropped[n] for n in sorted(ids)]


def _hm(t: datetime) -> str:
    return f"{t.astimezone(config.LIFE_TZ):%H:%M}"


WRITE_TODAY = Tool(
    "write_today", '把上次整理以后的事一条条记进「今日已经发生」，只在平常整理时用（大睡整理完会清空，不用记）。'
                   "越近的事留越细，刚发生的别压缩；隔久了的可以几条合并成一条：在 drop 里指明要删的旧条（引原话）、"
                   "写清理由和并进这次 add 的第几条（into），再在 add 里写合并后的那条。直接写事情本身，不用抄时间前缀。",
    {"type": "object", "properties": {
        "add": {"type": "array", "items": {"type": "string"},
                "description": "加在后面的新条目，一条一件事：上次整理以来的经历，越近越细（聊到哪了、来龙去脉、原话、没做完或答应过的事），顺手写上几点发生的"},
        "drop": {"type": "array", "description": "要删的旧条目，不删就不写；合并旧条时把它们放进 drop，再在 add 里写合并后的新条",
                 "items": {"type": "object", "properties": {
                     "which": {"type": "string", "description": "删哪一条：引那条里的一段原话"},
                     "why": {"type": "string", "description": "为什么删：并进了新的一条，或者大睡整理时也用不上了"},
                     "into": {"type": "integer", "description": "并进这次 add 的第几条（从 1 数）；就此删掉不并进任何条写 0"},
                 }, "required": ["which", "why", "into"]}},
    }},
    "", ANY, _write_today)  # 什么时候能写由它自己判（平常的整理时）；label 为空：整理时一直算"整理"，被拒也不算换了一件事

TOOLS = (WRITE_TODAY,)
