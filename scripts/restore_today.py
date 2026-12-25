"""把白天误删的"今日已经发生"放回去（dfy/tools/rest.py 的 restore）。

歇息时删了条目、说并进了新的一条，那条却没写（11-08、11-09 好几次），删掉的只在夜里整理时才回到它眼前。
这个脚本按编号把它们从"白天删掉的"挪回今日已经发生：原来的文字、记下的时间都不变；静默写回 restore，
不写调阅留痕、不告知她。身体照常跑着也行（下一次写之前就折进去）。
不加 --write 只列出要放回的条目。

服务器上（以容器用户跑，事件表在 /app/data）：
    docker compose exec -T -u 10001 body python scripts/restore_today.py data/events.db --ids 1-8,22
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dfy import config  # noqa: E402
from dfy.clock import RealClock  # noqa: E402
from dfy.events import EventLog  # noqa: E402
from dfy.state import fold  # noqa: E402
from dfy.tools.rest import restore  # noqa: E402


def _ids(raw: str) -> list[int]:
    out = []
    for part in raw.split(","):
        a, _, b = part.strip().partition("-")
        out += list(range(int(a), int(b) + 1)) if b else [int(a)]
    return sorted(set(out))


def main() -> None:
    ap = argparse.ArgumentParser(description="把白天误删的今日已经发生放回去")
    ap.add_argument("db", help="事件表")
    ap.add_argument("--ids", required=True, help="要放回的编号，比如 1-8,22,27-31")
    ap.add_argument("--reason", default="", help="可选运维备注（仅记在 restore.about，不告知她）")
    ap.add_argument("--write", action="store_true", help="真的写进去；不加只列出来")
    args = ap.parse_args()
    if not Path(args.db).is_file():
        raise SystemExit(f"找不到事件表：{args.db}")
    log = EventLog(args.db, readonly=not args.write)
    ids = _ids(args.ids)
    if args.write:
        items = restore(log, RealClock().now(), ids, args.reason)
    else:
        dropped = {x.id: (x, why) for x, why in fold(log.all()).today_dropped}
        if missing := [n for n in ids if n not in dropped]:
            raise SystemExit(f"这几条不在白天删掉的里：{missing}")
        items = [dropped[n][0] for n in ids]
        for n in ids:
            print(f"  [{n}] 删掉时写的：{dropped[n][1]}")
    for x in items:
        print(f"[{x.id}] {x.at.astimezone(config.LIFE_TZ):%m-%d %H:%M} 记：{x.text[:80]}")
    print(("放回了" if args.write else "（没写，加 --write 才写）要放回") + f" {len(items)} 条")
    log.close()


if __name__ == "__main__":
    main()
