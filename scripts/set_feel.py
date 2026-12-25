"""调指针（11-28）：手动改她的体力、精力。

体力、精力是从全部历史一路算下来的（dfy/core/feel.py）。她靠自己拉不回来了，他直接改：
记一条 feel_set（改成多少、谁、为什么），再往她的队列里放一句告诉她。折叠到这一条就照它的数，后面接着算。
不加 --write 只看她现在是多少。身体照常跑着也行（下一圈 rec.sync 就折进去）。
改感受的率（config.FEEL_*）不用它：率跟着启动记，改了本来就只往后算（feel.Rates）。

服务器上（以容器用户跑，事件表在 /app/data；镜像里还没有它也能从标准输入喂进去）：
    docker compose exec -T -u 10001 body python - data/events.db --energy 50 --reason "..." --write < scripts/set_feel.py
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

_SCRIPT = Path(globals().get("__file__") or "")
if _SCRIPT.name and _SCRIPT.is_file():
    sys.path.insert(0, str(_SCRIPT.resolve().parent.parent))

from dfy import events as ev  # noqa: E402
from dfy.clock import RealClock  # noqa: E402
from dfy.core import feel as feelmod  # noqa: E402
from dfy.events import EventLog, append_external  # noqa: E402
from dfy.speech import stamp  # noqa: E402
from dfy.state import fold  # noqa: E402

NAMES = {"vigor": "体力", "energy": "精力"}


def now_feel(log: EventLog, now: datetime) -> feelmod.Feel:
    """她这一刻的体力、精力。"""
    return feelmod.advance(fold(log.all()).feel, now)


def set_feel(log: EventLog, now: datetime, reason: str, who: str = "他", **values: float) -> str:
    """把体力、精力（vigor / energy，可以只给一根）改成给的数，告诉她一句；返回告诉她的那句。"""
    f = now_feel(log, now)
    if not f.on:
        raise SystemExit("档案里还没有新内核，没有指针可调。")
    if not values:
        raise SystemExit("要改成多少：--vigor、--energy 至少给一个")
    for k, v in values.items():
        if not 0 <= v <= 100:
            raise SystemExit(f"{NAMES[k]}要在 0 到 100 之间，现在是 {v}")
    append_external(log, now, ev.FEEL_SET, values | {"who": who, "reason": reason})
    changed = "，".join(f"{NAMES[k]}从 {round(getattr(f, k))} 调到了 {round(v)}" for k, v in values.items())
    told = stamp(now, f"{who}来看过了，把我的{changed}：{reason}")
    append_external(log, now, ev.PENDING, {"text": told, "level": "plain"})
    return told


def main() -> None:
    ap = argparse.ArgumentParser(description="手动改她的体力、精力")
    ap.add_argument("db", help="事件表")
    ap.add_argument("--vigor", type=float, help="体力改成多少（0 到 100）")
    ap.add_argument("--energy", type=float, help="精力改成多少（0 到 100）")
    ap.add_argument("--reason", default="", help="为什么（告诉她）")
    ap.add_argument("--who", default="他")
    ap.add_argument("--write", action="store_true", help="真的写；不加只看现在是多少")
    args = ap.parse_args()
    if not Path(args.db).is_file():
        raise SystemExit(f"找不到事件表：{args.db}")
    log = EventLog(args.db)
    try:
        now = RealClock().now()
        f = now_feel(log, now)
        print(f"现在：体力 {f.vigor:.1f}，精力 {f.energy:.1f}（{f.mode}）")
        if not args.write:
            return
        if not args.reason.strip():
            raise SystemExit("--reason 要写真实理由")
        values = {k: v for k, v in (("vigor", args.vigor), ("energy", args.energy)) if v is not None}
        print(f"告诉她：{set_feel(log, now, args.reason.strip(), args.who, **values)}")
    finally:
        log.close()


if __name__ == "__main__":
    main()
