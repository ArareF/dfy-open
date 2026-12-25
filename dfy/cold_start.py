"""冷启动（第 11 节）：它读种子，写下第一版自传。只在还没开始的档案上跑一次，会花一点钱。

    python -m dfy.cold_start [--seeds 种子目录] [--db 事件表]

服务器上镜像里不带种子，从检出目录只读挂进去：
    docker compose run --rm -v ~/dfy/种子:/seeds:ro body python -m dfy.cold_start --seeds /seeds

自传属于病历，这里不打印内容，只报版本和字数；要看直接读事件表（第 15 节）。
"""

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv

from . import config, memdoc
from .clock import RealClock
from .events import EventLog
from .llm import DeepSeek
from .persona import ColdStartError, Deep, cold_start, read_seeds
from .recorder import Recorder


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default=str(config.SEEDS_DIR), help="种子目录")
    ap.add_argument("--db", default=str(config.DB_PATH), help="事件表路径")
    args = ap.parse_args()
    load_dotenv(config.ROOT / ".env")
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not key:
        raise SystemExit(".env 里缺少：DEEPSEEK_API_KEY（参考 .env.example）")
    clock = RealClock()
    log = EventLog(args.db)
    try:
        rec = Recorder(log, clock)
        persona = cold_start(rec, Deep(DeepSeek(key, clock, rec.model_call)), read_seeds(Path(args.seeds)))
    except ColdStartError as e:
        raise SystemExit(str(e)) from e
    finally:
        log.close()
    print(f"它醒了：第 {persona.version} 版自传，{len(memdoc.plain(persona.autobiography, prose=True))} 字。档案：{args.db}", flush=True)


if __name__ == "__main__":
    main()
