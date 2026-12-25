"""身体的存活信号（第 14 节）：主循环按时写 data/body-alive，healthcheck 读它判断卡没卡死。

    python -m dfy.alive   # 信号新鲜退出 0，过期或读不出来退出 1
"""

import sys
from datetime import datetime
from pathlib import Path

from . import config
from .clock import RealClock


def beat(now: datetime, path: Path = config.ALIVE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(now.isoformat() + "\n", encoding="utf-8")


def last_beat(path: Path = config.ALIVE_PATH) -> datetime:
    """最近一次存活信号的时间。读不出来抛 OSError / ValueError。"""
    return datetime.fromisoformat(path.read_text(encoding="utf-8").strip())


def fresh(now: datetime, path: Path = config.ALIVE_PATH) -> bool:
    try:
        last = last_beat(path)
    except (OSError, ValueError) as e:
        print(f"读不出存活信号：{e}", file=sys.stderr)
        return False
    return now - last <= config.ALIVE_STALE


if __name__ == "__main__":
    sys.exit(0 if fresh(RealClock().now()) else 1)
