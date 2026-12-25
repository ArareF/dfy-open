"""显式回忆（第 9 节）：它想翻以前的事时（recall 工具，dfy/tools/archive.py），程序从档案里挑出最像的几句，
原样交给它自己看，不再多调一次深度档转述。

挑法不分词：按相邻两个字（英文、数字按词）算和这次要找的话有多少重合，越少见的重合越算数。
挑出最像的几句，各带前后几句，按时间排好。他的回应、链接预览、旧身体的草稿也算进来。
"""

import math
from collections import Counter
from dataclasses import dataclass
from typing import Iterable

from . import config
from . import events as ev
from .groups import group_line
from .state import DIALOGUE_EXTRA_KINDS, Line, dialogue_line

# 她自己留下的：看到过的（见闻）、歇下来时记的今日已经发生。以前只搜对话的原话，这些翻不到；
# 今日已经发生夜里整理完就清空，之后只有病历里有（11-13）
OWN_KINDS = (ev.SEEN, ev.TODAY)

# 翻档案要读的事件类型：archive_lines(log.of_kinds(*ARCHIVE_KINDS))。群里的也算（第 6 节"群聊"），说话人带群名
ARCHIVE_KINDS = DIALOGUE_EXTRA_KINDS + (ev.GROUP_IN, ev.GROUP_OUT, ev.GROUP_LOOK) + OWN_KINDS


@dataclass(frozen=True)
class Passage:
    seq: int
    line: Line


def grams(text: str) -> set[str]:
    out, run, word = set(), "", ""
    for ch in text.lower() + " ":
        if ch.isascii() and ch.isalnum():
            word += ch
            continue
        if word:
            out.add(word)
            word = ""
        if ch.isalnum():
            run += ch
            continue
        out.update(run[i:i + 2] for i in range(len(run) - 1))
        run = ""
    return out


def archive_lines(events: Iterable[ev.Event]) -> list[Passage]:
    out = []
    for e in events:
        if e.kind in OWN_KINDS:
            out += [Passage(e.seq, line) for line in own_lines(e)]
            continue
        line = dialogue_line(e, extras=True) or group_line(e)
        if line is not None:
            out.append(Passage(e.seq, line))
    return out


def own_lines(e: ev.Event) -> list[Line]:
    """见闻的一条、今日已经发生里记下的每一条，各算一句。判为藏了指令的见闻只留标题。"""
    p = e.payload
    if e.kind == ev.SEEN:
        text = p.get("title", "") + ("" if p.get("flagged") or not p.get("summary") else f"：{p['summary']}")
        return [Line(e.ts, f"我在{p.get('platform', '网上')}看到", text)] if text else []
    return [Line(e.ts, "我记的今日已经发生", x["text"]) for x in p.get("add", ()) if isinstance(x, dict) and x.get("text")]


def candidates(lines: list[Passage], query: str, exclude: Iterable[int] = ()) -> list[Passage]:
    """和 query 最像的几句（重合按少见程度加权），各带前后 RECALL_CONTEXT 句，最多 RECALL_LINES 句。"""
    skip = set(exclude)
    pool = [p for p in lines if p.seq not in skip]
    q = grams(query)
    if not q or not pool:
        return []
    each = [grams(p.line.text) & q for p in pool]
    df = Counter(g for gs in each for g in gs)
    scores = [sum(math.log(len(pool) / df[g]) + 1 for g in gs) for gs in each]
    hits = sorted((i for i, sc in enumerate(scores) if sc > 0), key=lambda i: -scores[i])[:config.RECALL_HITS]
    picked: set[int] = set()
    for i in hits:
        window = range(max(0, i - config.RECALL_CONTEXT), min(len(pool), i + config.RECALL_CONTEXT + 1))
        if len(picked | set(window)) > config.RECALL_LINES:
            break
        picked |= set(window)
    return [pool[i] for i in sorted(picked)]
