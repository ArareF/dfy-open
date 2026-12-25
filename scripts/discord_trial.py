"""Discord 真机试跑：真时钟 + 真模型 + 真 Discord，跑的是线上那套身体（清醒期），会花一点钱，Ctrl+C 停。

写单独的试跑库，不碰正式档案（正式档案必须从冷启动开始，第 11 节）；试跑库不要求冷启动过。
启动、接 Discord、停机和常驻入口走同一条路（dfy/__main__.serve），只是连不上 Discord 就不跑。
试完可以直接删掉试跑库，也可以先用 scripts/replay.py 回放它。
桌宠通道一直开着（她的正文只从客户端出，.env 要有 DFY_PET_TOKEN），只听本机 127.0.0.1:8082，本机的客户端连 ws://127.0.0.1:8082。

    python scripts/discord_trial.py --feeds-local
    python scripts/discord_trial.py --feeds-local --door

--door：同时开他的门，只听本机（接了工作室，浏览器打开 http://127.0.0.1:8083/ 就是她工具的页面）。
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dfy import alive, config  # noqa: E402
from dfy.__main__ import serve  # noqa: E402
from dfy.clock import RealClock  # noqa: E402
from dfy.devices import Signals  # noqa: E402
from dfy.groups import GroupBox  # noqa: E402
from dfy.inbox import Inbox  # noqa: E402
from dfy.phone import Phone  # noqa: E402
from dfy.door import Door  # noqa: E402
from dfy.wiring import build_from_env, discord_from_env, local_feeds, pet_from_env, qq_from_env  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(config.DATA_DIR / "discord-trial.db"), help="试跑库路径")
    ap.add_argument("--feeds-local", action="store_true", help="feeds 插件直接在本进程里跑，不连它的电脑（本机用）")
    ap.add_argument("--door", action="store_true",
                    help=f"同时开他的门，只听本机：http://127.0.0.1:{config.DOOR_PORT}/（接了工作室才有页面）")
    args = ap.parse_args()
    if Path(args.db).resolve() == config.DB_PATH.resolve():
        raise SystemExit("试跑不能写正式档案")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    clock = RealClock()
    alive_path = Path(args.db).with_suffix(".alive")
    alive.beat(clock.now(), alive_path)
    inbox = Inbox()
    groups = GroupBox(inbox.wake)
    im = discord_from_env(inbox, clock, groups)
    if im is None:
        raise SystemExit("Discord 试跑需要配置 DISCORD_BOT_TOKEN 和 DISCORD_USER_ID")
    qq = qq_from_env(inbox, clock, groups)  # .env 里有 DFY_QQ_TOKEN 才接（DFY_QQ_URL 指到能连的 SnowLuma）
    phone = Phone({config.CHAT_APP: im, "qq": qq})
    signals = Signals(inbox.wake)
    pet = pet_from_env(inbox, signals, clock, host="127.0.0.1")
    life = build_from_env(clock, args.db, inbox=inbox, chat_apps=tuple(phone.apps),
                          plugins=local_feeds() if args.feeds_local else None,
                          sender=phone.send, typing=phone.typing, reactor=phone.react, hearer=phone.hear,
                          unsender=phone.unsend, poker=phone.poke, show_status=phone.status,
                          signals=signals, pet=pet,
                          groups=groups)
    door = Door(signals, clock, host="127.0.0.1") if args.door else None
    print(f"试跑库：{args.db}。连上 Discord 以后去私信它吧。桌宠客户端连 ws://127.0.0.1:8082。"
          + (f"他的门在 http://127.0.0.1:{config.DOOR_PORT}/ 。" if door else ""), flush=True)
    serve(life, im, clock, alive_path=alive_path, need_discord=True, pet=pet, qq=qq, door=door)


if __name__ == "__main__":
    main()
