"""记忆分成的几层（设计文档第 9 节）。

从细到粗：会话（当下）→ 今日已经发生（休息时一条条记，dfy/tools/rest.py）→ 日记（一天一篇）→
长期记忆（笼统、只记我们之间值得记住的大事，只在夜里改）→ 学到的（知识、梗，休息和夜里都能改）→
人格（revise_self，更新阻力照旧）。最底下是档案（事件表），只追加，什么都不丢。

这里管的是这几层本身的读法：系统提示里那几段、recall 能翻到的几份文档、约定的到期。
写它们的工具在 dfy/tools/layers.py 和 dfy/tools/ledger.py。

迁移（一次性，参照 dfy/migrate.py 的写法）：

    python -m dfy.layers --db 事件表 [--dry-run]

新身体启动时也会自己调一次（Core.boot，跟在旧档案迁移后面）。按页的来源和标题机械地搬，不调模型：
- 随身页、来源是"他"或"我"的页（"我记得的事"等）→ 长期记忆
- 梗、"网上看到的"、来源是网上的页 → 学到的
- "日记 MM-DD" → 那一天的日记
- "心情"、"想跟他说的"、其余页 → 长期记忆末尾，各加一个小标题
- 没放下的长期愿望 → 长期记忆里"我想做的事"一节
- 没结的承诺和预测 → 约定（承诺没写日子的，按迁移后第二天到期记，迁移说明里照实说）
迁移不按固定字数截断。旧事件一条也不动；
state.py 对旧的 note / wish / promise / prediction 照样折叠，回放旧档案不受影响。
"""

import argparse
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, Iterable

from . import config, memdoc, prompting
from . import events as ev
from .clock import RealClock
from .events import LEARNED, LONGTERM, EventLog  # noqa: F401  memory 事件的 part，照旧能从这里取
from .migrate import MOOD, SHARE
from .notebook import Page
from .recorder import Recorder
from .state import Diary, State
from .tools.time import life_day

BY = "layers"  # 迁移写的带 by：和它自己写的分得开
_DIARY_TITLE = re.compile(r"日记\s*(\d{1,2})-(\d{1,2})")  # 旧迁移写的是"日记 MM-DD"（migrate.DIARY），同一天两篇的带"（2）"
_APPENDIX = (MOOD, SHARE)  # 并进长期记忆末尾、各加一个小标题的页（旧迁移的页名）


# ---- 读：系统提示、recall、约定到期 ----

def system_text(s: State, now: datetime) -> str:
    """系统提示里人格之后、今日已经发生之前的那几段：长期记忆 → 学到的 → 昨天的日记（第 9 节）。
    昨天按生活日算（time.life_day）：熬夜过了零点还算前一天，日记也是按它记的。"""
    day = life_day(now) - timedelta(days=1)
    d = diary_on(s, day)
    return "\n\n".join((
        f"# 长期记忆\n\n{memdoc.shown(s.longterm) or '（还是空的）'}",
        f"# 学到的\n\n{memdoc.shown(s.learned) or '（还是空的）'}",
        f"# 昨天的日记（{day:%m-%d}）\n\n" + (d.text if d is not None else "（昨天没写）"),
    ))


def diary_on(s: State, day: date) -> Diary | None:
    return next((x for x in s.diaries if x.day == day), None)


def documents(s: State) -> list[tuple[str, str]]:
    """recall 里找像的几篇：长期记忆、学到的、每一篇日记（第 9 节）。日记带年份：活过一年，同一天就有两篇。"""
    out = [(name, text) for name, doc in (("长期记忆", s.longterm), ("学到的", s.learned)) if (text := memdoc.plain(doc))]
    out += [(f"{x.day:%Y-%m-%d} 的日记", x.text) for x in s.diaries]
    return out


def due(s: State, today: date) -> list[str]:
    """到期的约定（开新一段的第一条、大睡那次整理的材料里提醒）：到了那天还没 done / drop 的。"""
    return [f"约定「{a.text}」（{a.due:%m-%d} 见分晓）" for a in s.agreements if a.due <= today]


def coming(s: State, today: date) -> list[str]:
    """快到的约定：明天、后天到期的（config.AGREEMENT_AHEAD_DAYS），近的在前。今天到期的在 due 里，更远的不提。"""
    names = {1: "明天", 2: "后天"}
    near = sorted((a for a in s.agreements if 0 < (a.due - today).days <= config.AGREEMENT_AHEAD_DAYS),
                  key=lambda a: a.due)
    return [f"{names.get((a.due - today).days, f'{a.due:%m-%d}')}到期：约定「{a.text}」" for a in near]


# ---- 迁移：把笔记本和两本账机械地搬到新几层 ----

@dataclass
class NewAgreement:
    text: str
    due: date
    source: str  # 从哪一条来（"承诺 #12" / "预测 #15"）
    guessed: bool = False  # 承诺原来没写日子：按迁移后第二天到期记


@dataclass
class Plan:
    longterm: str = ""
    learned: str = ""
    diaries: list[tuple[date, str]] = field(default_factory=list)  # （哪一天，正文）
    agreements: list[NewAgreement] = field(default_factory=list)
    pages: dict[str, list[str]] = field(default_factory=dict)  # 搬去哪儿 → 哪几页的标题
    counts: dict[str, int] = field(default_factory=dict)


def needed(log: EventLog) -> bool:
    """要不要迁：有第一步之前的记忆（笔记本、愿望、两本账），还没迁过。"""
    return not log.exists(ev.LAYERS) and log.exists(ev.NOTE, ev.WISH, ev.PROMISE, ev.PREDICTION)


def plan(s: State, log: EventLog, now: datetime) -> Plan:
    """按旧的事件表排好新几层要写成什么（不写）。"""
    out = Plan()
    sources = _note_sources(log.of_kinds(ev.NOTE))
    today = now.astimezone(config.LIFE_TZ).date()

    longterm, learned, diaries, appendix = [], [], [], []

    def move(where: str, page: Page) -> None:
        out.pages.setdefault(where, []).append(page.title)

    for page in s.old.notebook:
        kind = _where(page)
        if kind == "diary":
            day = _diary_day(page, sources.get(page.title, ()), log.get, now)
            diaries.append((day, page.text))
            move("日记", page)
        elif kind == "learned":
            learned.append((page.title, page.text))
            move("学到的", page)
        elif kind == "appendix":
            appendix.append((page.title, page.text))
            move("长期记忆", page)
        else:
            longterm.append((page.title, page.text))
            move("长期记忆", page)

    parts: list[tuple[str | None, str]] = []
    if longterm:
        parts.append((None, "\n\n".join(text for _, text in longterm)))
    if s.old.wishes:
        parts.append(("我想做的事", "\n".join(f"- {prompting.wish(w)}" for w in s.old.wishes)))
    parts += [(title, text) for title, text in appendix]
    out.longterm = "\n\n".join(text if heading is None else f"## {heading}\n\n{text}" for heading, text in parts)

    out.learned = "\n\n".join(text for _, text in learned)

    out.diaries = sorted(diaries, key=lambda x: x[0])
    out.agreements = _agreements(s, today)
    out.counts = {"pages": len(s.old.notebook), "longterm": len(longterm), "learned": len(learned),
                  "diaries": len(diaries), "appendix": len(appendix), "wishes": len(s.old.wishes),
                  "agreements": len(out.agreements)}
    return out


def _note_sources(events: Iterable[ev.Event]) -> dict[str, list[int]]:
    """迁移写的页带着来源事件的 seq（日记页靠它认出是哪一天；同一标题改写过就取最后一次带来源的）。"""
    out: dict[str, list[int]] = {}
    for e in events:
        p = e.payload
        if e.kind == ev.NOTE and p.get("op") == "write" and p.get("sources"):
            out[p["title"]] = list(p["sources"])
    return out


def _where(page: Page) -> str:
    """这一页搬去哪：diary / learned / appendix（长期记忆末尾）/ longterm。标题比来源更说明问题。"""
    title = page.title.strip()
    if _DIARY_TITLE.match(title):
        return "diary"
    if "梗" in title or "网上" in title:
        return "learned"
    if any(title.startswith(x) for x in _APPENDIX):
        return "appendix"
    if page.pinned or page.source in ("他", "我") or "我记得" in title:
        return "longterm"
    if page.source == config.NOTE_WEB:
        return "learned"
    return "appendix"


def _diary_day(page: Page, sources: Iterable[int], get: Callable[[int], ev.Event | None], now: datetime) -> date:
    """日记页是哪一天的：先看迁来的那一篇日记事件的时间，认不出就按标题的 MM-DD 和页最后改的年份算。"""
    for seq in sources:
        e = get(seq)
        if e is not None:
            return e.ts.astimezone(config.LIFE_TZ).date()
    m = _DIARY_TITLE.match(page.title.strip())
    today = now.astimezone(config.LIFE_TZ).date()
    if not m:
        return page.at.astimezone(config.LIFE_TZ).date()
    d = date(page.at.astimezone(config.LIFE_TZ).year, int(m.group(1)), int(m.group(2)))
    return d if d <= today else d.replace(year=d.year - 1)


def _agreements(s: State, today: date) -> list[NewAgreement]:
    """没结的承诺和预测 → 约定。承诺原来没写日子的，按迁移后第二天到期记（迁移说明和醒来消息里照实说）。"""
    out = [NewAgreement(p.text, p.due, f"承诺 #{p.id}") if p.due else
           NewAgreement(p.text, today + timedelta(days=1), f"承诺 #{p.id}", guessed=True) for p in s.old.promises]
    return out + [NewAgreement(p.text, p.due, f"预测 #{p.id}") for p in s.old.predictions]


def about(p: Plan) -> str:
    """迁移说明（记进 layers 事件）：搬成了什么。"""
    c = p.counts
    moved = "、".join(f"{k}「{'」「'.join(v)}」" if len(v) <= 3 else f"{k} {len(v)} 页"
                     for k, v in p.pages.items())
    text = (f"笔记本里的 {c['pages']} 页和旧的愿望、两本账搬成了分层记忆："
            f"长期记忆里有 {c['longterm']} 页"
            + (f"、末尾另有 {c['appendix']} 页小标题" if c["appendix"] else "")
            + (f"、{c['wishes']} 条想做的事" if c["wishes"] else "")
            + f"；学到的 {c['learned']} 页；日记 {c['diaries']} 篇；约定 {c['agreements']} 条。"
            + (f" 搬过去的：{moved}。" if moved else ""))
    guessed = [a for a in p.agreements if a.guessed]
    if guessed:
        text += f" 其中 {len(guessed)} 条承诺原来没写日子，先按第二天到期记着。"
    return text


def migrate(rec: Recorder) -> ev.Event | None:
    """迁移。返回 layers 事件；不用迁（已经迁过、没有旧的分层前的记忆）返回 None。
    整批在一个事务里（Recorder.atomic）：中途出错一条都不留，内存状态也退回去，异常照样抛出去。"""
    if not needed(rec.log):
        return None
    p = plan(rec.state, rec.log, rec.clock.now())
    # cut：迁移不截断，照旧带个空的，回放以前录的迁移对得上
    with rec.atomic():
        if p.longterm:
            rec(ev.MEMORY, {"part": LONGTERM, "text": p.longterm, "cut": [], "by": BY})
        if p.learned:
            rec(ev.MEMORY, {"part": LEARNED, "text": p.learned, "cut": [], "by": BY})
        for day, text in p.diaries:
            rec(ev.DIARY, {"day": day.isoformat(), "text": text, "cut": "", "by": BY})
        for a in p.agreements:
            rec(ev.AGREEMENT, {"op": "add", "text": a.text, "due": a.due.isoformat(), "from": a.source, "by": BY})
        return rec(ev.LAYERS, {"pages": p.pages, "counts": p.counts, "cut": [],
                               "about": about(p), "empty": not (p.longterm or p.learned or p.diaries or p.agreements)})


_LEAD = ("你的记忆换了个形状：以前笔记本里的页，现在分成长期记忆、学到的、日记三层；"
         "长期愿望并进了长期记忆和人格，两本账并成了一张约定。")
# 旧档案第一次接上新代码：身体变了、记忆也变了，两件事在同一次启动里发生，合成一段讲
_RENEWED = ("你的身体和记忆都换了个形状：身体从隔一阵叫你想一下变成一天一段连着的会话——做事用工具、"
            "什么时候做由你，替你判断要不要打断的那部分没了，现在只是感觉；记忆分成长期记忆、学到的、"
            "日记三层，长期愿望并进了长期记忆和人格，两本账并成了一张约定。")


def wake_text(p: dict, renewed: bool = False) -> str:
    """迁移之后第一次醒来，醒来消息里的那一段（照 layers 事件说；以前截断过的，cut 里记着截掉了哪几页）。
    renewed：同一段里还有前一步的迁移（旧身体 → 新身体），两段合成一段讲。"""
    if p.get("empty"):
        return ""
    parts = []
    for where, titles in p["pages"].items():
        shown = "」「".join(titles[:3]) + ("」等" if len(titles) > 3 else "」")
        parts.append(f"{where}（「{shown}）")
    pages = "、".join(parts) or "没有"
    cut = ("\n太长没全带上的：" + "、".join(f"「{x}」" for x in p["cut"]) + "（原文都还在档案里）。"
           if p.get("cut") else "")
    return prompting.render("migrated_layers", lead=_RENEWED if renewed else _LEAD, pages=pages, cut=cut).strip()


def main() -> None:
    ap = argparse.ArgumentParser(description="把笔记本和两本账迁到长期记忆 / 学到的 / 日记 / 约定（只追加，迁过就跳过）")
    ap.add_argument("--db", default=str(config.DB_PATH), help="事件表路径")
    ap.add_argument("--dry-run", action="store_true", help="只列会写成什么（各部分字数、哪几页），不写")
    args = ap.parse_args()
    log = EventLog(args.db)
    try:
        rec = Recorder(log, RealClock())
        if not needed(log):
            print("不用迁：已经迁过，或者这份档案没有分层之前的记忆。", flush=True)
            return
        if args.dry_run:
            p = plan(rec.state, log, rec.clock.now())
            for where, titles in p.pages.items():
                print(f"{where}：{'、'.join(f'「{x}」' for x in titles)}", flush=True)
            print(f"长期记忆 {len(p.longterm)} 字，"
                  f"学到的 {len(p.learned)} 字，"
                  f"日记 {len(p.diaries)} 篇，约定 {len(p.agreements)} 条", flush=True)
        else:
            e = migrate(rec)
            print(e.payload["about"] if e else "没有要迁的。", flush=True)
        print(("要看" if args.dry_run else "迁好了") + f"。档案：{args.db}", flush=True)
    finally:
        log.close()


if __name__ == "__main__":
    main()
