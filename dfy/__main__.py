"""身体的常驻入口：真时钟 + 真模型 + 它手机上的聊天软件（Discord、QQ 各自可选），一直活下去（第 4、14 节）。接的是内核（dfy/core/life.py）：
旧身体的档案第一次接上时会先迁移（dfy/migrate.py）；清醒期（body=awake）录的档案第一次接上时开新一段，告诉她身体换了。

    python -m dfy

档案必须从冷启动开始（第 11 节）：还没冷启动就拒绝启动，免得往永不删的档案里写进出生之前的事件。
先跑 python -m dfy.cold_start。
"""

import logging
import signal
import threading
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from . import alive, config, devices
from . import events as ev
from .clock import Clock, RealClock
from .core.life import Core
from .events import EventLog
from .devices import Signals
from .groups import GroupBox
from .inbox import Inbox
from .phone import Phone
from .door import Door
from .wiring import build_from_env, discord_from_env, pet_from_env, qq_from_env

if TYPE_CHECKING:
    from .discord_im import DiscordIM
    from .pet import PetChannel
    from .qq_im import QQIM


def live(life: Core, clock: Clock, until: datetime | None = None, alive_path: Path = config.ALIVE_PATH) -> None:
    """启动后一段一段地跑主循环。存活信号新鲜说明主循环本身还在推进：启动前写一次，每段之间写一次，
    每写一条事件（Recorder.on_write）、主循环里每推进一步（Core.progress：一圈开始、每个工具之前、每轮想完）也写，
    离上次不到 ALIVE_THROTTLE 的不再写文件。被叫停（life.stop）就做完手上这一圈，记一笔被关掉了再返回。"""
    beat = _beater(clock, alive_path)
    life.progress = beat
    life.rec.on_write = lambda e: beat()
    beat()
    life.boot()
    while (until is None or clock.now() < until) and not life.stopped:
        beat()
        life.run_until(clock.now() + config.ALIVE_INTERVAL)
    if life.stopped:
        life.shutdown("stop_signal")


def _beater(clock: Clock, alive_path: Path) -> Callable[[], None]:
    """写存活信号，离上次写不到 ALIVE_THROTTLE 就不写（每条事件都调，别每条都碰一次文件）。
    写不了（盘满、权限）只记日志：信号过期了健康检查自然会判死，不能把正在写事件的主循环一起带倒。"""
    last: datetime | None = None

    def beat() -> None:
        nonlocal last
        now = clock.now()
        if last is not None and now - last < config.ALIVE_THROTTLE:
            return
        try:
            alive.beat(now, alive_path)
        except OSError:
            logging.getLogger(__name__).warning("写不了存活信号", exc_info=True)
            return
        last = now

    return beat


def last_platform_id(log: EventLog) -> str | None:
    """事件表里他的私信最新的 Discord 编号：补收从它往后（停机时还在收件箱里、没记下的也补得回来）。
    取最大的而不是最后一条：他改过的旧消息照原来的编号记在后面。旧档案没有编号为 None（按时间补）。"""
    ids = [int(p) for e in log.of_kinds(ev.MESSAGE_IN) if str(p := e.payload.get("platform_id") or "").isdigit()]
    return str(max(ids)) if ids else None


def qq_since(log: EventLog) -> tuple[datetime | None, frozenset[str], dict[int, datetime]]:
    """QQ 补收从哪儿起：（他最后一条 QQ 私信的发送时间，最近几条私信和群消息的编号，每个记过的 QQ 群最后一条的时间）。
    QQ 的编号是哈希、不递增，只能按时间，同一秒的按编号去重。没收过的不补。"""
    # 各群独立补收，别让活跃群把别的群在最后那一秒已收的编号挤掉。
    recent = defaultdict(lambda: deque(maxlen=max(config.QQ_KNOWN, config.QQ_CATCHUP_COUNT)))
    private_ids = set()
    for e in log.of_kinds(ev.MESSAGE_IN, ev.GROUP_IN):
        pid = str(e.payload.get("platform_id", ""))
        if not pid.startswith(config.QQ_PREFIX) or e.payload.get("kind", "message") != "message":
            continue
        if e.kind == ev.MESSAGE_IN:
            if pid in private_ids:  # 撤回通知和原信共用编号，撤回时间不能拿来当发送时间
                continue
            private_ids.add(pid)
            recent[None].append(e)
        else:
            recent[int(e.payload["channel"].removeprefix(config.QQ_PREFIX))].append(e)

    def boundary(rows: deque[ev.Event]) -> datetime:
        last = rows[-1]
        if last.payload.get("sent_at"):
            # 乱序到达的旧消息不把补收起点往回拉。
            return max(datetime.fromisoformat(e.payload["sent_at"]) for e in rows if e.payload.get("sent_at"))
        # 老档案只有本机到达时刻。QQ 精度到秒，保留这一整秒再按编号去重。
        arrived = last.payload.get("arrived_at")
        return (datetime.fromisoformat(arrived) if arrived else last.ts).replace(microsecond=0)

    known = frozenset(e.payload["platform_id"] for rows in recent.values() for e in rows)
    after = boundary(recent.pop(None)) if None in recent else None
    groups = {group: boundary(rows) for group, rows in recent.items()}
    return after, known, groups


def said_ids(log: EventLog) -> tuple[str, ...]:
    """他当面说过的那几条在客户端的编号：客户端没收到 ack 会照原编号重发，重启以后也认得出（桌宠通道去重）。"""
    recent = {}
    for e in log.latest(ev.MESSAGE_IN):
        if sid := e.payload.get("say_id"):
            recent[sid] = None
            if len(recent) >= config.PET_SAID_MAX:
                break
    return tuple(reversed(recent))


def stop_on_signals(life: Core) -> threading.Thread:
    """docker stop（SIGTERM）和 Ctrl+C（SIGINT）都让它好好关机，不是被掐断。
    信号处理跑在主线程上，主线程这时可能正拿着收件箱 wake 的锁（Event 的锁不可重入），在处理函数里直接 stop()
    会把自己锁死：处理函数只置一个主线程从不碰的标志，stop() 由等着它的线程去调。返回这个线程（测试等它）。"""
    asked = threading.Event()

    def stopper() -> None:
        asked.wait()
        life.stop()

    t = threading.Thread(target=stopper, name="stop", daemon=True)
    t.start()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda signum, frame: asked.set())
    return t


def serve(life: Core, im: "DiscordIM | None", clock: RealClock, *, alive_path: Path = config.ALIVE_PATH,
          need_discord: bool = False, pet: "PetChannel | None" = None, qq: "QQIM | None" = None,
          door: Door | None = None) -> None:
    """接上已配置的聊天软件、桌宠通道和停机信号，一直活下去。Discord 按最新一条的编号补收停机时的私信，旧档案按时间。
    真机试跑（scripts/discord_trial.py）也走这里。
    need_discord：连不上就不跑（试跑）；常驻时连不上也照样活，发消息时会照实失败，它自己会知道（第 13 节）。
    档案里还能去的设备从现在起算宽限，连不回来就记断开（没接桌宠通道也一样）；桌宠通道起不来也照样活。
    他当面说过的编号交给通道去重（客户端没等到 ack 会重发）。
    door：他的门（dfy/door.py），他看她工具的页面从这里进；起不来也照样活（她的工具照用，他那边打不开页面）。"""
    alive.beat(clock.now(), alive_path)  # 等 Discord 最多要半分钟
    last = life.rec.log.last()
    if last is not None:
        clock.not_before(last.ts)  # 停机期间墙钟往回跳过：事件时间也不倒流
    if im is not None:
        im.start(missed_since=last.ts if last else None, after_id=last_platform_id(life.rec.log),
                 group_after={g.channel: g.last_id for g in life.state.groups
                              if g.last_id and not g.channel.startswith(config.QQ_PREFIX)})
        if not im.wait_ready(config.DISCORD_READY_TIMEOUT_SECONDS):
            if need_discord:
                raise SystemExit(f"{config.DISCORD_READY_TIMEOUT_SECONDS} 秒内没连上 Discord，看上面的日志（token 对不对）")
            logging.getLogger(__name__).warning("%s 秒内没连上 Discord，先活着，继续等它连上",
                                                config.DISCORD_READY_TIMEOUT_SECONDS)
    elif need_discord:
        raise SystemExit("试跑需要接上 Discord")
    if qq is not None:
        after, known, group_after = qq_since(life.rec.log)
        qq.start(after=after, known=known, group_after=group_after)  # 连不上也照样活，发 QQ 时照实失败
    devices.expect_back(life.signals, life.state.devices, clock.now())
    if pet is not None:
        try:
            pet.start(at=life.state.at, said=said_ids(life.rec.log))
        except OSError:
            logging.getLogger(__name__).exception("桌宠通道没开起来，先不连形象")
    if door is not None:
        door.watch(lambda: life.rec.state, lambda: life.doors, life.plugins)
        try:
            door.start()
        except OSError:
            logging.getLogger(__name__).exception("他的门没开起来")
    stop_on_signals(life)
    try:
        live(life, clock, alive_path=alive_path)
    finally:
        if qq is not None:
            qq.stop()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    clock = RealClock()
    # 一进来先写一次：读事件表、等 Discord 都要时间，别让 healthcheck 拿上一个进程留下的旧信号把它判死
    alive.beat(clock.now())
    inbox = Inbox()
    groups = GroupBox(inbox.wake)
    signals = Signals(inbox.wake)
    im = discord_from_env(inbox, clock, groups)
    qq = qq_from_env(inbox, clock, groups)
    phone = Phone({config.CHAT_APP: im, "qq": qq})
    pet = pet_from_env(inbox, signals, clock)
    door = Door(signals, clock)
    life = build_from_env(clock, inbox=inbox, chat_apps=tuple(phone.apps), sender=phone.send, typing=phone.typing,
                          reactor=phone.react,
                          unsender=phone.unsend, poker=phone.poke, show_status=phone.status, hearer=phone.hear,
                          avatar=phone.avatar,
                          signals=signals, pet=pet,
                          groups=groups)
    if life.state.persona is None:
        raise SystemExit("还没冷启动：先跑 python -m dfy.cold_start（见设计文档第 11 节）")
    if qq is None:
        # 停用 QQ 后，监视器不应把上次运行留下的快照当成掉线。
        try:
            config.QQ_STATUS_PATH.unlink(missing_ok=True)
        except OSError as e:
            logging.getLogger(__name__).warning("清理不了 QQ 状态快照：%s", e)
    serve(life, im, clock, pet=pet, qq=qq, door=door)


if __name__ == "__main__":
    main()
