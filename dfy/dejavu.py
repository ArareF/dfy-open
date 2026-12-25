"""碰到相关的事想起以前记过的（设计文档第 9 节）：上游把真正能勾起回忆的话（他说的话、群里别人说的话）
记在刺激的 cue 里，这里拿它按句比沉在后面的学到的（dfy/memview.py）和以前的日记，撞得上就在这一轮刺激
末尾顺带写上一两条。系统提示不动（缓存前缀不变），写进 stimulus 的是原文，回放照样出同样的字。

- 比法（Matcher）默认是 BigramIdfMatcher：同 dfy/recall.py，按相邻两字（英文、数字按词）算重合，
  越少见的越算数。刺激、学到的、日记都按句切，逐句比取最高分，避免长文里零散词拼凑误命中；不看多久以前记的。
- 门槛按在意度分档：重的 DEJAVU_HEAVY_MIN_SCORE、常的 DEJAVU_MIN_SCORE、轻的 DEJAVU_LIGHT_MIN_SCORE；
  还要至少撞上 DEJAVU_MIN_OVERLAP 处。一轮最多 DEJAVU_MAX_ITEMS 条，这一段里想起过的（seen）不再提。
- 以后想换成向量比，写一个 Matcher 传进 awaken 就行。
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Protocol, Sequence

from . import config, memdoc
from .recall import grams


@dataclass(frozen=True)
class Cand:
    """一条能被想起的候选句：学到的其中一句，或旧日记里的一句。display 为空时直接用 text 呈现。"""
    key: str  # learned:{编号} / diary:{YYYY-MM-DD}
    item_id: int | None  # 学到的那条的编号；日记为 None
    text: str
    when: str  # 哪天记的（YYYY-MM-DD；只有 MM-DD 的旧条目照它；不知道为空）
    care: int = memdoc.CARE_NORMAL
    display: str = ""


@dataclass(frozen=True)
class Echo:
    key: str
    item_id: int | None
    text: str
    when: str
    score: float


class Matcher(Protocol):
    def score(self, query: str, pool: Sequence[Cand]) -> list[tuple[Cand, float, int]]:
        """每条撞上了的：（那条, 分, 撞上几处）。没撞上的不用给。"""
        ...


# 按句切：刺激、学到的、旧日记都按句比，避免长段里跨句零散重合凑分
_SENTENCE = re.compile(r"[^\n。！？!?]+[。！？!?]*")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.findall(text or "") if s.strip()]


def _usable_sentences(text: str) -> list[str]:
    return [s for s in _sentences(text) if len("".join(s.split())) >= config.DEJAVU_MIN_QUERY_CHARS]


class BigramIdfMatcher:
    """按句比相邻两字的重合，每条候选取与各句重合的最高分（按在这一池里少见的程度加权）。
    权重除以最罕见时的值，每处落在 (0, 1]：只在一条里出现的恒为 1，池子多大门槛都是同一个意思。"""

    def score(self, query: str, pool: Sequence[Cand]) -> list[tuple[Cand, float, int]]:
        q_sents = [gs for s in _usable_sentences(query) if (gs := grams(s))]
        if not q_sents or not pool:
            return []
        q_all = set().union(*q_sents)
        each = [grams(c.text) & q_all for c in pool]
        df = Counter(g for gs in each for g in gs)
        n = len(pool) + 1
        denom = math.log(n) + 1
        out: list[tuple[Cand, float, int]] = []
        for c, c_gs in zip(pool, each):
            if not c_gs:
                continue
            best_score, best_overlap = 0.0, 0
            for qs in q_sents:
                ov = c_gs & qs
                if not ov:
                    continue
                sc = sum((math.log(n / df[g]) + 1) / denom for g in ov)
                if (sc, len(ov)) > (best_score, best_overlap):
                    best_score, best_overlap = sc, len(ov)
            if best_overlap:
                out.append((c, best_score, best_overlap))
        return out


def _threshold(care: int) -> float:
    if care >= memdoc.CARE_HEAVY:
        return config.DEJAVU_HEAVY_MIN_SCORE
    if care <= memdoc.CARE_LIGHT:
        return config.DEJAVU_LIGHT_MIN_SCORE
    return config.DEJAVU_MIN_SCORE


def _pool(deep: Iterable[memdoc.Item], diaries: Iterable) -> list[Cand]:
    # 条目开头的「- 」去掉，浮上来时不和那一段自己的「- 」叠在一起；按句匹配，命中后展示整条学到的
    out: list[Cand] = []
    for x in deep:
        full = x.text.removeprefix("- ").strip()
        when = x.at_iso or x.at
        for s in _sentences(full):
            out.append(Cand(f"learned:{x.id}", x.id, s, when, x.care, full))
    for d in diaries:  # dfy.state.Diary
        day = d.day.isoformat()
        out += [Cand(f"diary:{day}", None, s, day) for s in _sentences(d.text)]
    return out


def awaken(text: str, deep: Iterable[memdoc.Item], diaries: Iterable = (), *,
           seen: Iterable[str] = (), matcher: Matcher | None = None) -> list[Echo]:
    """这一轮的话让她想起了哪几条（最像的在前）。deep：沉在后面的学到的；diaries：系统提示里没有的旧日记。"""
    if not _usable_sentences(text):
        return []
    pool = _pool(deep, diaries)
    if not pool:
        return []
    skip = set(seen)
    best: dict[str, tuple[Cand, float]] = {}
    for c, score, overlap in (matcher or BigramIdfMatcher()).score(text, pool):
        if c.key in skip or overlap < config.DEJAVU_MIN_OVERLAP or score < _threshold(c.care):
            continue
        if c.key not in best or score > best[c.key][1]:
            best[c.key] = (c, score)
    picked = sorted(best.values(), key=lambda x: (-x[1], x[0].key))[:config.DEJAVU_MAX_ITEMS]
    return [Echo(c.key, c.item_id, c.display or c.text, c.when, score) for c, score in picked]


def format_echoes(echoes: Sequence[Echo]) -> str:
    """接在这一轮刺激末尾的那一段；没想起什么为空。"""
    if not echoes:
        return ""
    body = "\n".join(f"- {e.when}：{e.text}" if e.when else f"- {e.text}" for e in echoes)
    return f"顺带想起以前记过的：\n{body}"
