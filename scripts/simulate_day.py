"""用模拟时钟跑一天，打印事件表。跑的是线上那套身体（dfy/core/）：一段会话里它自己调工具。

默认用假模型（不出网、不花钱）。加 --real 用 .env 里的密钥真调 JEV 和 DeepSeek，
时钟仍是模拟的，消息仍按脚本到达；一天大约一百多次调用，会花一点钱。

    python scripts/simulate_day.py
    python scripts/simulate_day.py --real --db data/sim-real.db
    python scripts/simulate_day.py --real --feeds-local --db data/sim-feeds.db
    python scripts/simulate_day.py --no-client    # 一台客户端都没有（她的正文都说不出去）
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dfy import config  # noqa: E402
from dfy import events as ev  # noqa: E402
from dfy.clock import SimClock  # noqa: E402
from dfy.events import EventLog  # noqa: E402
from dfy.inbox import Inbox  # noqa: E402
from dfy.devices import Signals  # noqa: E402
from dfy.simworld import PET_DEVICE, FakeAgent, FakeClient, FakeWorld, day_script, echoes, local, pet_day, scenes  # noqa: E402
from dfy.wiring import build_awake, build_from_env, local_feeds  # noqa: E402

# 展开打印的：会话、刺激、它的每一轮、工具结果、小脑的判断
_SHOW = {ev.BOOT, ev.MESSAGE_IN, ev.READ, ev.MESSAGE_OUT, ev.CRISIS, ev.ERROR, ev.SESSION_START, ev.SESSION_END,
         ev.STIMULUS, ev.TURN, ev.TOOL_RESULT, ev.SENSE, ev.HELD, ev.SHUTDOWN, ev.DEVICE, ev.PRESENCE, ev.MOVE,
         ev.CALL, ev.GIVE, ev.SCENE}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="真调模型（花钱）")
    ap.add_argument("--db", default=":memory:", help="事件表路径，默认只在内存里")
    ap.add_argument("--date", default="2026-10-24", help="模拟哪一天（按它的生活时区）")
    ap.add_argument("--no-client", action="store_true",
                    help="不接客户端（默认接一台假的，放完就回说了，按时间表模拟他在不在电脑前）")
    ap.add_argument("--feeds-local", action="store_true",
                    help="和 --real 一起用：feeds 插件直接在本进程里跑（抓真实网站），不连它的电脑")
    args = ap.parse_args(argv)

    day = datetime.fromisoformat(args.date).replace(tzinfo=config.LIFE_TZ)
    clock = SimClock(local(day, "06:50"))
    inbox = Inbox(day_script(day))
    signals = Signals(inbox.wake, pet_day(day))
    # 假客户端：放完就回"说了"，开着通话时照模拟时钟送一份份（只有声音写成的字）
    client = FakeClient(echoes(signals, clock, PET_DEVICE), scenes(signals, clock, PET_DEVICE))
    pet = {} if args.no_client else {"signals": signals, "pet": client}
    if args.real:
        plugins = local_feeds() if args.feeds_local else None
        life = build_from_env(clock, args.db, inbox=inbox, plugins=plugins, **pet)
    else:
        # 假的她听到他到了电脑前就过去（去哪台她自己定），开着看、听，开成通话
        world = FakeWorld(clock, jev_down=[(local(day, "18:00"), local(day, "18:30"))],
                          agent=FakeAgent(clock, goes_to_him=True, opens_eyes=True))
        life = build_awake(EventLog(args.db), clock, deepseek_key="fake", openrouter_key="fake",
                           transport=world.transport(), inbox=inbox, **pet)

    try:
        life.boot()
        life.run_until(local(day, "08:30", days=1))
        events = list(life.rec.log.all())
    finally:
        life.rec.log.close()
    for e in events:
        if e.kind not in _SHOW:
            continue
        t = e.ts.astimezone(config.LIFE_TZ).strftime("%m-%d %H:%M:%S")
        print(f"{t}  #{e.seq:<5} {e.kind:<16} {_brief(e.payload)}")
    kinds = {k: sum(1 for e in events if e.kind == k) for k in (ev.TURN, ev.MODEL_CALL, ev.MESSAGE_OUT)}
    total = sum(e.payload.get("cost", 0.0) for e in events if e.kind == ev.MODEL_CALL)
    print(f"\n共 {len(events)} 条事件；它想了 {kinds[ev.TURN]} 轮，模型调用 {kinds[ev.MODEL_CALL]} 次，"
          f"发出 {kinds[ev.MESSAGE_OUT]} 条；这次一共花费 ${total:.4f}")


def _brief(payload: dict) -> str:
    keep = {k: v for k, v in payload.items() if k not in ("arrived_at", "seqs", "params", "system") or v}
    return ", ".join(f"{k}={v}" for k, v in keep.items())[:160]


if __name__ == "__main__":
    main()
