"""迁移旧档案（设计文档第 9 节）：v2 的印象、梗、待说、日记、心情变成笔记本的几页。

    python -m dfy.migrate --db 事件表 [--dry-run]

新身体启动时也会自己调一次（Core.boot），所以服务器上第一次换新身体时不用另外跑；先在副本上看结果就用命令行。

只追加、只做一次：
- 已经有 migrate 事件就整体跳过；从没跑过旧身体（没有旧身体的 boot）的档案不用迁。
- 所有 note 和最后那条 migrate 在同一个事务里写（EventLog.atomic）：中途出错一条都不留，再跑一次从头来。
- 人格、愿望、两本账、收藏夹不动：新身体照样从同一批旧事件折叠出来。旧事件本身也不动（只追加）。

分页（来源规则见 dfy/notebook.py：来源是网上的页不能随身，不能拿来改人格）：
- 印象：来源是他或我的 → "我记得的事"（随身）；网上的 → "网上看到的"（来源网上）。
- 梗：我们之间的 → "我知道的梗"（随身）；网上的梗 → "网上看到的梗"（来源网上）。
- 没过期的待说 → "想跟他说的"：是夜里从见闻里挑出来的，来源网上。
- 每篇日记 → "日记 MM-DD"；最新一版心情 → "心情"。
- 别的页来源"迁移"；每页的 sources 是旧事件的 seq。
- 一页超过 NOTE_CHARS 就按条拆成几页（"（2）"……）。随身的一共只带 MIGRATE_PINNED_CHARS 字（梗先、印象后，
  印象里标了留着的先、新的先），给它以后自己写的随身页留出地方；带不下的那几页照样写进笔记本、只是不随身，
  migrate 事件和醒来消息里照实说。
"""

import argparse
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable

from . import config, prompting
from . import events as ev
from .clock import RealClock
from .events import EventLog
from .notebook import pinned_chars
from .recorder import Recorder
from .state import State

SOURCE = "迁移"  # 迁过来的页的来源（网上来的除外）
BY = "migrate"  # 迁移写的 note 带 by：和它自己写的分得开

# 页名
REMEMBER = "我记得的事"
WEB = "网上看到的"
MEMES = "我知道的梗"
WEB_MEMES = "网上看到的梗"
SHARE = "想跟他说的"
MOOD = "心情"
DIARY = "日记 {:%m-%d}"


@dataclass
class Page:
    title: str
    text: str
    pinned: bool
    source: str
    sources: list[int]


@dataclass
class Plan:
    pages: list[Page] = field(default_factory=list)
    left: list[str] = field(default_factory=list)  # 想随身、带不下的页
    counts: dict[str, int] = field(default_factory=dict)


def needed(log: EventLog) -> bool:
    """要不要迁：跑过旧身体（有不是清醒期、也不是 core 的 boot），还没迁过。"""
    return not log.exists(ev.MIGRATE) and any(e.payload.get("body") not in ("awake", config.CORE_BODY)
                                              for e in log.of_kinds(ev.BOOT))


def plan(s: State, diaries: Iterable[ev.Event], now: datetime) -> Plan:
    """按旧身体折叠出来的状态排好要写的几页（不写）。diaries：档案里的 diary 事件。"""
    out = Plan()
    taken = {x.title for x in s.old.notebook}
    budget = config.MIGRATE_PINNED_CHARS - pinned_chars(s.old.notebook)

    def add(base: str, items: list[tuple[str, int]], source: str, pin: bool) -> None:
        nonlocal budget
        part = 0
        while items:
            here = pin and source != config.NOTE_WEB and budget > 0
            cap = min(config.NOTE_CHARS, budget) if here else config.NOTE_CHARS
            n, size = 0, 0
            while n < len(items) and size + len(items[n][0]) + (1 if n else 0) <= cap:
                size += len(items[n][0]) + (1 if n else 0)
                n += 1
            if n == 0:
                if here:  # 剩下的随身地方连一条都放不下：这页不随身
                    budget = 0
                    continue
                items = [(items[0][0][:config.NOTE_CHARS], items[0][1])] + items[1:]  # 一条就超一页（不该有），截断
                continue
            chunk, items = items[:n], items[n:]
            part += 1
            title = _unique(base if part == 1 else f"{base}（{part}）", taken)
            text = "\n".join(t for t, _ in chunk)
            if here:
                budget -= len(text)
            elif pin:
                out.left.append(title)
            out.pages.append(Page(title, text, here, source, [seq for _, seq in chunk]))

    mine = [x for x in s.old.impressions if x.source != config.NOTE_WEB]
    mine.sort(key=lambda x: (not x.keep, -x.since.timestamp()))  # 标了留着的先，新的先：随身带不下时丢到后面的是旧的
    web = [x for x in s.old.impressions if x.source == config.NOTE_WEB]
    ours = [x for x in s.old.memes if x.source != config.NOTE_WEB]
    web_memes = [x for x in s.old.memes if x.source == config.NOTE_WEB]
    shares = [x for x in s.old.to_share if now - x.made_at < config.SHARE_TTL]
    diaries = list(diaries)

    add(MEMES, [(f"- {prompting.meme(x)}", int(x.id)) for x in ours], SOURCE, True)
    add(REMEMBER, [(f"- {prompting.impression(x)}", int(x.id)) for x in mine], SOURCE, True)
    add(WEB, [(f"- {prompting.impression(x)}", int(x.id)) for x in web], config.NOTE_WEB, False)
    add(WEB_MEMES, [(f"- {prompting.meme(x)}", int(x.id)) for x in web_memes], config.NOTE_WEB, False)
    add(SHARE, [(f"- {x.text}（{x.made_at.astimezone(config.LIFE_TZ):%m-%d} 记下）", int(x.id)) for x in shares],
        config.NOTE_WEB, False)
    for e in diaries:
        add(DIARY.format(e.ts.astimezone(config.LIFE_TZ)), [(e.payload["text"], e.seq)], SOURCE, False)
    if s.old.mood:
        add(MOOD, [(s.old.mood, s.old.mood_seq)], SOURCE, False)
    out.counts = {"impressions": len(mine), "web_impressions": len(web), "memes": len(ours),
                  "web_memes": len(web_memes), "shares": len(shares), "diaries": len(diaries), "mood": int(bool(s.old.mood))}
    return out


def _unique(title: str, taken: set[str]) -> str:
    """笔记本里已经有这个标题（或同一天两篇日记）：加编号。"""
    out, n = title, 1
    while out in taken:
        n += 1
        out = f"{title}（{n}）"
    taken.add(out)
    return out


def about(p: Plan) -> str:
    """迁移说明（记进 migrate 事件）：迁成了哪几页、哪些带不下。"""
    c = p.counts
    text = (f"旧身体的记忆搬进笔记本，一共 {len(p.pages)} 页：印象 {c['impressions']} 条、网上来的印象 {c['web_impressions']} 条、"
            f"我们之间的梗 {c['memes']} 个、网上的梗 {c['web_memes']} 个、没过期的待说 {c['shares']} 条、"
            f"日记 {c['diaries']} 篇、心情 {c['mood']} 版。网上来的几页来源记成网上，不随身。")
    if p.left:
        text += f"随身带不下（迁过来的随身页最多 {config.MIGRATE_PINNED_CHARS} 字）、没随身的：" + "".join(f"「{x}」" for x in p.left) + "。"
    return text


def migrate(rec: Recorder) -> ev.Event | None:
    """迁移。返回 migrate 事件；不用迁（已经迁过、没跑过旧身体）返回 None。
    整批在一个事务里（Recorder.atomic）：中途出错一条都不留，内存状态也退回去，异常照样抛出去。"""
    if not needed(rec.log):
        return None
    p = plan(rec.state, rec.log.of_kinds(ev.DIARY), rec.clock.now())
    with rec.atomic():
        pages = []
        for page in p.pages:
            e = rec(ev.NOTE, {"op": "write", "title": page.title, "text": page.text, "pinned": page.pinned,
                              "source": page.source, "sources": page.sources, "by": BY})
            pages.append({"title": page.title, "seq": e.seq, "pinned": page.pinned, "source": page.source,
                          "chars": len(page.text)})
        return rec(ev.MIGRATE, {"pages": pages, "left": p.left, "counts": p.counts, "about": about(p)})


def wake_text(p: dict) -> str:
    """迁移之后第一次醒来，醒来消息里的那一段（照 migrate 事件说）。"""
    diary = DIARY.split("{", 1)[0]
    diaries = [x for x in p["pages"] if x["title"].startswith(diary)]
    names = "".join(f"「{x['title']}」" + ("（随身）" if x["pinned"] else "")
                    for x in p["pages"] if not x["title"].startswith(diary))
    if diaries:
        names += ("，" if names else "") + f"还有 {len(diaries)} 篇日记（「{diaries[0]['title']}」起）"
    left = ("\n这几页没随身（一下子全带上，以后自己记的就没地方随身了）：" + "".join(f"「{x}」" for x in p["left"])
            + "。要不要带上由你。") if p["left"] else ""
    web = "网上来的那几页来源是网上，不能随身。" if any(x["source"] == config.NOTE_WEB for x in p["pages"]) else ""
    return prompting.render("migrated", pages=names or "一页也没有（旧的都是空的）", web=web, left=left).strip()


def main() -> None:
    ap = argparse.ArgumentParser(description="把旧身体的档案迁到新身体（只追加，迁过就跳过）")
    ap.add_argument("--db", default=str(config.DB_PATH), help="事件表路径")
    ap.add_argument("--dry-run", action="store_true", help="只列要写哪几页（标题、字数），不写")
    args = ap.parse_args()
    log = EventLog(args.db)
    try:
        rec = Recorder(log, RealClock())
        if not needed(log):
            print("不用迁：已经迁过，或者这份档案没跑过旧身体。", flush=True)
            return
        if args.dry_run:
            p = plan(rec.state, log.of_kinds(ev.DIARY), rec.clock.now())
            pages = [{"title": x.title, "chars": len(x.text), "pinned": x.pinned, "source": x.source} for x in p.pages]
        else:
            pages = migrate(rec).payload["pages"]
        # 只列标题和字数：页的内容属于病历，要看直接读事件表（第 15 节）
        for x in pages:
            print(f"「{x['title']}」{x['chars']} 字，来源{x['source']}" + ("，随身" if x["pinned"] else ""), flush=True)
        print(("要写" if args.dry_run else "写好了") + f" {len(pages)} 页。档案：{args.db}", flush=True)
    finally:
        log.close()


if __name__ == "__main__":
    main()
