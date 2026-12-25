"""她病了以后放开她（dfy/core/life.py；框架图"判断模型和病了"）。

有一根指针到头、判断接口判出她已经没法自己把状态配平，身体就强制她停下（sick 事件，op=start），等他介入：
监视器"身体"那一栏写着"病了……等他介入"。怎么治是他手动的事；处理过了，用这个脚本放开：记一条 sick（op=end，
写明谁、为什么），再往她的队列里放一句，告诉她停了多久、是身体判的、谁来看过、为什么。身体照常跑着也行
（下一圈 rec.sync 就折进去）。不加 --write 只看她现在病没病、从几点起。

服务器上（以容器用户跑，事件表在 /app/data）：
    docker compose exec -T -u 10001 body python scripts/heal.py data/events.db --reason "..." --write
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dfy import config  # noqa: E402
from dfy import events as ev  # noqa: E402
from dfy.body import duration  # noqa: E402
from dfy.clock import RealClock  # noqa: E402
from dfy.events import EventLog, append_external  # noqa: E402
from dfy.speech import stamp  # noqa: E402
from dfy.state import fold  # noqa: E402


def heal(log: EventLog, now: datetime, reason: str, who: str = "他") -> str:
    """放开：记 sick op=end，往她的队列里放一句（普通级：歇着、闲着就叫她起来看）。返回告诉她的那句。"""
    s = fold(log.all())
    if s.sick is None:
        raise SystemExit("她现在没在病着，不用放开。")
    since = datetime.fromisoformat(s.sick["since"])
    told = stamp(now, f"你停了{duration(now - since)}：身体判你没法自己把状态配平了（{s.sick['what']}），"
                      f"强制你停下。{who}来看过了：{reason}")
    append_external(log, now, ev.SICK, {"op": "end", "who": who, "reason": reason})
    append_external(log, now, ev.PENDING, {"text": told, "level": "plain"})
    return told


def main() -> None:
    ap = argparse.ArgumentParser(description="她病了以后放开她")
    ap.add_argument("db", help="事件表")
    ap.add_argument("--reason", required=True, help="看了什么、怎么处理的（告诉她）")
    ap.add_argument("--who", default="他", help="谁来看过（默认：他）")
    ap.add_argument("--write", action="store_true", help="真的放开；不加只看她病没病")
    args = ap.parse_args()
    if not Path(args.db).is_file():
        raise SystemExit(f"找不到事件表：{args.db}")
    log = EventLog(args.db)
    try:
        if not args.write:
            s = fold(log.all())
            if s.sick is None:
                print("她现在没在病着。")
            else:
                since = datetime.fromisoformat(s.sick["since"]).astimezone(config.LIFE_TZ)
                print(f"病了：{s.sick['what']}，{since:%m-%d %H:%M} 起停着。加 --write 放开。")
            return
        print(heal(log, RealClock().now(), args.reason, args.who))
    finally:
        log.close()


if __name__ == "__main__":
    main()
