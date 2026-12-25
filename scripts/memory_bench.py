"""记忆分层与既视感的离线基准：上线前照真档案看阈值合不合适（dfy/config.py 的 MEMORY_*、DEJAVU_*）。

三组数：
1. 瘦身效果：学到的整份有多少字、系统提示里只放眼前的剩多少字，逐小节几条留着几条沉了。
2. 既视感回放：最近 --days 天真给过她的话再过一遍 dfy/dejavu.py，看多少次会想起以前记过的。沉在后面的那些和
   旧日记都按档案最新时刻的算（不是那条话当时的），"想起过的不再提"照那时的会话分段重新算。
3. 跨年烟雾验证：内存里造两条三年前的，在意的要想得起来，随手记的广告不该冒出来。和档案无关。

纯只读打开事件表（不写调阅留痕、不告知她）。只打印条数、字数、分值和每条开头几个字，不打印整段原文。

本机的档案：
    python scripts/memory_bench.py data/events.db
服务器上的档案（脚本从标准输入喂进容器；容器里装的 dfy 要已经带 memview、dejavu）：
    ssh user@your-server 'cd ~/dfy && docker compose exec -T monitor python -' < scripts/memory_bench.py
"""

import argparse
import sys
from datetime import timedelta
from pathlib import Path

# 只在真有这个脚本文件时才调路径：从标准输入喂进去跑（python -）时 __file__ 是 "<stdin>"（或者没有），用装好的 dfy
_SCRIPT = Path(globals().get("__file__") or "")
if _SCRIPT.name and _SCRIPT.is_file():
    sys.path.insert(0, str(_SCRIPT.resolve().parent.parent))

from dfy import config, dejavu, memdoc, memview  # noqa: E402
from dfy import events as ev  # noqa: E402
from dfy.state import fold  # noqa: E402
from dfy.tools.time import life_day  # noqa: E402

DB = "/app/data/events.db"
SAMPLES = 15


def clip(text: str, n: int) -> str:
    """开头 n 个字，换行压成空格。"""
    flat = " ".join(text.split())
    return flat if len(flat) <= n else flat[:n] + "…"


def section_name(section: str) -> str:
    return section.lstrip("#").strip() or "（没有标题）"


def slimming(doc: memdoc.Doc, view: memview.MemoryView) -> None:
    print("== 1. 瘦身效果 ==")
    full, slim = len(memdoc.shown(doc)), len(memview.render_learned(view))
    ratio = f"{slim / full:.1%}" if full else "—"
    print(f"学到的一共 {len(doc.items)} 条：眼前 {len(view.surface.items)} 条，沉在后面 {len(view.deep)} 条")
    print(f"整份 {full} 字 → 放进系统提示 {slim} 字（剩 {ratio}）")
    print("逐小节（总 / 眼前 / 沉底）：")
    for section in doc.sections:
        total = sum(x.section == section for x in doc.items)
        sunk = view.folded_by_section.get(section, 0)
        note = "  下面有一句还有几条" if sunk >= config.MEMORY_CLUSTER_MIN else ""
        print(f"  {total:4d} / {total - sunk:4d} / {sunk:4d}  {section_name(section)}{note}")


def cues(log: ev.EventLog, start):
    """start 以后真正能勾起回忆的话（pending 的 cue；旧档案没记 cue 时从 message_in 和群 @/回复取原话），按先后给（ts, cue, 会话编号）。"""
    session = 0
    seen_pending_cue = False
    for e in log.of_kinds(ev.SESSION_START, ev.PENDING):
        if e.kind == ev.PENDING and e.ts >= start and e.payload.get("cue"):
            seen_pending_cue = True
            break
    if seen_pending_cue:
        for e in log.of_kinds(ev.SESSION_START, ev.PENDING):
            if e.kind == ev.SESSION_START:
                session += 1
            elif e.ts >= start and (cue := (e.payload.get("cue") or "").strip()):
                yield e.ts, cue, session
        return
    for e in log.of_kinds(ev.SESSION_START, ev.MESSAGE_IN, ev.GROUP_IN):
        if e.kind == ev.SESSION_START:
            session += 1
        elif e.ts >= start:
            p = e.payload
            if e.kind == ev.GROUP_IN and not (p.get("mentions_me") or p.get("reply_to_me")):
                continue
            if p.get("kind", "message") != "message":
                continue
            if cue := (p.get("text") or "").strip():
                yield e.ts, cue, session


def playback(log: ev.EventLog, view: memview.MemoryView, diaries, now, days: int) -> None:
    print(f"\n== 2. 既视感回放（最近 {days} 天）==")
    deep = {x.id: x for x in view.deep}
    old_diaries = diaries[:-1]  # 最近一篇在系统提示里
    print(f"能被想起的：沉底的学到的 {len(deep)} 条，旧日记 {len(old_diaries)} 篇")
    total = hits = echoed = 0
    seen: set[str] = set()
    current = None
    samples = []
    for ts, text, session in cues(log, now - timedelta(days=days)):
        if session != current:
            seen, current = set(), session
        total += 1
        echoes = dejavu.awaken(text, view.deep, old_diaries, seen=seen)
        if not echoes:
            continue
        seen |= {x.key for x in echoes}
        hits += 1
        echoed += len(echoes)
        size = len("".join(text.split()))
        for x in echoes:
            if len(samples) < SAMPLES:
                where = section_name(deep[x.item_id].section) if x.item_id is not None else "日记"
                samples.append(f"  {ts.astimezone(config.LIFE_TZ):%m-%d %H:%M}  {x.key}  分 {x.score:.1f}  "
                               f"话长 {size}  {where}：「{clip(x.text, 30)}」")
    rate = f"{hits / total:.1%}" if total else "—"
    print(f"有效的话 {total} 次，想起过东西 {hits} 次（命中率 {rate}），一共浮现 {echoed} 条")
    if samples:
        print(f"前 {len(samples)} 条样本：")
        print("\n".join(samples))


def smoke(today) -> None:
    print("\n== 3. 跨年烟雾验证 ==")
    long_ago = (today - timedelta(days=3 * 365)).isoformat()
    kept = memdoc.Item(1, "", "他说小时候养过一只叫团子的橘猫，走丢以后他难过了很久",
                       care=memdoc.CARE_HEAVY, at_iso=long_ago)
    noise = memdoc.Item(2, "", "超市广告：本周猫粮限时优惠，满减活动不要错过",
                        care=memdoc.CARE_LIGHT, at_iso=long_ago)
    said = "刚才路上看到一只橘猫，突然想起团子了，小时候走丢的那只。超市的猫粮好像在优惠。"
    woke = {x.key for x in dejavu.awaken(said, (kept, noise))}
    print(f"三年前很在意的事想得起来：{'PASS' if 'learned:1' in woke else 'FAIL'}")
    print(f"三年前随手记的广告不冒出来：{'PASS' if 'learned:2' not in woke else 'FAIL'}")


def main() -> None:
    ap = argparse.ArgumentParser(description="记忆分层与既视感的离线基准（只读）")
    ap.add_argument("db", nargs="?", default=DB, help=f"事件表（默认 {DB}）")
    ap.add_argument("--days", type=int, default=7, help="回放最近几天（默认 7）")
    args = ap.parse_args()
    if not Path(args.db).is_file():
        raise SystemExit(f"找不到事件表：{args.db}")
    log = ev.EventLog(args.db, readonly=True)
    try:
        now = log.last_ts()
        if now is None:
            raise SystemExit("事件表是空的")
        s = fold(log.all())
        doc = s.learned or memdoc.Doc()
        view = memview.partition(doc, life_day(now))
        print(f"档案最新时刻 {now.astimezone(config.LIFE_TZ):%Y-%m-%d %H:%M}\n")
        slimming(doc, view)
        playback(log, view, s.diaries, now, args.days)
    finally:
        log.close()
    smoke(life_day(now))


if __name__ == "__main__":
    main()
