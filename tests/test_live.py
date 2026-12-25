"""常驻入口和接线（dfy/__main__.py、dfy/wiring.py、dfy/clock.py）：存活信号、停机信号、墙钟、默认接哪个身体。"""

import signal
import threading
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import httpx
import pytest

from dfy import __main__ as entry
from dfy import alive, clock, config
from dfy import events as ev
from dfy.core.life import Core
from dfy.tools import Toolbox
from dfy.clock import RealClock, SimClock
from dfy.events import EventLog
from dfy.llm import DeepSeek
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.web import WebError
from dfy.wiring import build_from_env

from .conftest import DAY
from .test_core_loop import Script


def test_long_turn_keeps_beating(tmp_path, monkeypatch):
    """一轮里串着几个慢工具：每个工具之前都写存活信号，两次之间不会隔到过期。"""
    sim = SimClock(local(DAY, "10:00"))
    log = EventLog(":memory:")
    rec = Recorder(log, sim)
    script = Script([("", [("note", {"what": "约定", "with": {"op": "list"}})] * 4)])
    life = Core(rec, DeepSeek("k", sim, rec.model_call, httpx.MockTransport(script)), persona=lambda: "我是它。")
    slow = Toolbox.call

    def call(self, hands, name, raw, **kw):
        sim._now += timedelta(minutes=2)  # 每个工具都要两分钟
        return slow(self, hands, name, raw, **kw)

    monkeypatch.setattr(Toolbox, "call", call)  # 这一段会话的工具表是醒来时另拼的一份：在类上放慢
    beats = []
    monkeypatch.setattr(alive, "beat", lambda now, path=config.ALIVE_PATH: beats.append(now))
    entry.live(life, sim, until=local(DAY, "10:30"), alive_path=tmp_path / "alive")
    assert len(results := [e for e in log.all() if e.kind == ev.TOOL_RESULT]) == 4
    assert results[-1].ts - results[0].ts == timedelta(minutes=6)
    gaps = [b - a for a, b in zip(beats, beats[1:])]
    assert max(gaps) <= timedelta(minutes=2)
    log.close()


def test_every_event_refreshes_the_signal_but_not_every_time(awake_at, tmp_path, monkeypatch):
    """每写一条事件都刷新存活信号（一轮里只写事件、不经过 progress 的那几段也算数），但离上次不到 ALIVE_THROTTLE 不写文件。"""
    rig = awake_at("10:00")
    beats = []
    monkeypatch.setattr(alive, "beat", lambda now, path=config.ALIVE_PATH: beats.append(now))
    rig.awake.stop()
    entry.live(rig.awake, rig.clock, alive_path=tmp_path / "alive")
    assert beats  # 启动前那一次
    n = len(beats)
    rig.awake.progress = lambda: None  # 只剩 on_write 在刷
    rig.awake.rec(ev.ERROR, {"where": "test", "error": "x"})
    assert len(beats) == n  # 刚写过，节流
    rig.clock._now += config.ALIVE_THROTTLE
    rig.awake.rec(ev.ERROR, {"where": "test", "error": "y"})
    assert len(beats) == n + 1 and beats[-1] == rig.clock.now()


def test_signal_write_failure_does_not_stop_the_body(awake_at, tmp_path):
    """存活信号写不进去（目录被一个文件占了）：只记日志，事件照样写，过期了交给健康检查。"""
    rig = awake_at("10:00")
    (tmp_path / "挡着").write_text("不是目录", encoding="utf-8")
    rig.awake.stop()
    entry.live(rig.awake, rig.clock, alive_path=tmp_path / "挡着" / "alive")
    kinds = [e.kind for e in rig.events()]
    assert ev.BOOT in kinds and kinds[-1] == ev.SHUTDOWN  # 醒来那几条照写（醒来时还开会话、挪地方），最后照常关机


def test_main_beats_before_waiting_for_anything(monkeypatch):
    """一进来先写一次存活信号：后面读事件表、等 Discord 都要时间，旧进程留下的信号可能早就过期了。"""
    order = []
    monkeypatch.setattr(alive, "beat", lambda now, path=config.ALIVE_PATH: order.append("beat"))

    def discord(inbox, clk, groups=None):
        order.append("discord")
        raise SystemExit("到这儿就够了")

    monkeypatch.setattr(entry, "discord_from_env", discord)
    with pytest.raises(SystemExit):
        entry.main()
    assert order == ["beat", "discord"]


@pytest.mark.parametrize("with_qq", [False, True])
def test_main_without_discord(awake_at, tmp_path, monkeypatch, with_qq):
    """纯桌宠、只接 QQ 都能跑，发给停用的 Discord 不会改投 QQ。"""
    from dfy import qq_im, wiring
    from dfy.outbox import SendError

    monkeypatch.setattr(wiring, "load_dotenv", lambda path: None)
    for key in ("DISCORD_BOT_TOKEN", "DISCORD_USER_ID", config.DISCORD_GROUP_CHANNELS_ENV, config.QQ_TOKEN_ENV):
        monkeypatch.delenv(key, raising=False)
    if with_qq:
        monkeypatch.setenv(config.QQ_TOKEN_ENV, "test")
        monkeypatch.setenv(config.QQ_USER_ENV, "123")
    monkeypatch.setattr(config, "QQ_STATUS_PATH", tmp_path / "qq-status.json")
    config.QQ_STATUS_PATH.touch()
    rig = awake_at("10:00")
    rig.awake.rec(ev.PERSONA, {"version": 1, "autobiography": "我", "relationship": "他"})
    rig.awake.stop()
    qq, pet, build = Mock(), Mock(), Mock(return_value=rig.awake)
    monkeypatch.setattr(qq_im, "QQIM", Mock(return_value=qq))
    monkeypatch.setattr(entry, "pet_from_env", Mock(return_value=pet))
    monkeypatch.setattr(entry, "Door", Mock())
    monkeypatch.setattr(entry, "build_from_env", build)
    monkeypatch.setattr(entry, "stop_on_signals", Mock())
    monkeypatch.setattr(alive, "beat", Mock())
    entry.main()
    assert rig.events()[-1].kind == ev.SHUTDOWN
    pet.start.assert_called_once()
    assert qq.start.called == qq.stop.called == with_qq
    assert config.QQ_STATUS_PATH.exists() == with_qq
    phone = build.call_args.kwargs
    assert phone["chat_apps"] == (("qq",) if with_qq else ())
    phone["show_status"](False)
    with pytest.raises(SendError, match="没有 Discord"):
        phone["sender"]("在吗")
    qq.send.assert_not_called()
    if with_qq:
        phone["sender"]("在吗", app="qq")
        qq.send.assert_called_once()


def test_chat_changes_are_announced_on_resume_and_replay(awake_at, tmp_path):
    """双开、停用、恢复沿用同一段会话，重启后她立即知道手机接了什么。"""
    from dfy.replay import replay

    rig = awake_at("10:00", images_dir=tmp_path)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:05"))
    for apps, hint in [((), "手机没接聊天软件"), (("discord", "qq"), "手机接了 Discord 和 QQ")]:
        rig.awake.shutdown("stop_signal")
        rig.awake = rig.build()
        rig.awake.chat_apps = apps
        rig.awake.boot()
        reboot = rig.events(ev.BOOT)[-1]
        rig.awake.run_until(rig.clock.now() + config.HEART_GAP + timedelta(minutes=1))
        told = next(e for e in rig.events(ev.STIMULUS) if e.seq > reboot.seq)
        assert hint in told.payload["text"]
    assert len(rig.events(ev.SESSION_START)) == 1
    for boot in range(3):
        report = replay(rig.log, boot=boot, persona=rig.persona, images_dir=tmp_path)
        assert report.ok and report.compared == report.total, report.divergence
        assert not report.prompt_changes and not report.truncated


class _IM:
    def __init__(self, ready):
        self.ready = ready
        self.started = None
        self.after_id = None

    def start(self, missed_since=None, after_id=None, group_after=None):
        self.started, self.after_id = missed_since, after_id

    def wait_ready(self, timeout):
        return self.ready


def test_trial_refuses_without_discord(awake_at, tmp_path):
    rig = awake_at("10:00")
    with pytest.raises(SystemExit, match="Discord"):
        entry.serve(rig.awake, None, RealClock(), alive_path=tmp_path / "alive", need_discord=True)
    rig.log.append(local(DAY, "09:00"), ev.BOOT, {"downtime_seconds": None})
    im = _IM(ready=False)
    with pytest.raises(SystemExit):
        entry.serve(rig.awake, im, RealClock(), alive_path=tmp_path / "alive", need_discord=True)
    assert im.started == local(DAY, "09:00")  # 从档案最后一条起补收停机时他发的私信
    assert im.after_id is None  # 档案里没有带编号的私信：只能按时间补
    assert alive.fresh(datetime.now(timezone.utc), tmp_path / "alive")


def test_catch_up_starts_after_his_newest_message(awake_at, tmp_path):
    """补收按他最新那条私信的编号：停机时还在收件箱里的也补得回来。改过的旧消息记在后面，编号却是旧的，不能拿它当起点。"""
    rig = awake_at("10:00")
    for at, pid in (("09:00", "100"), ("09:01", "105"), ("09:02", "")):
        rig.log.append(local(DAY, at), ev.MESSAGE_IN,
                       {"text": "嗯", "sender": "他"} | ({"platform_id": pid} if pid else {}))
    rig.log.append(local(DAY, "09:03"), ev.MESSAGE_IN, {"text": "改过的", "sender": "他", "platform_id": "100",
                                                        "context": "他把之前发的「嗯」改成了这样"})
    assert entry.last_platform_id(rig.log) == "105"
    im = _IM(ready=False)
    with pytest.raises(SystemExit):
        entry.serve(rig.awake, im, RealClock(), alive_path=tmp_path / "alive", need_discord=True)
    assert im.after_id == "105" and im.started == local(DAY, "09:03")


def test_serve_lives_until_stopped(awake_at, tmp_path):
    rig = awake_at("10:00")
    rig.awake.stop()
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        entry.serve(rig.awake, _IM(ready=True), RealClock(), alive_path=tmp_path / "alive")
    finally:
        for s, h in old.items():
            signal.signal(s, h)
    assert [e.kind for e in rig.events()][-1] == ev.SHUTDOWN


def test_signal_does_not_set_wake_on_the_main_thread(awake_at):
    """信号处理跑在主线程上，主线程这时可能正拿着收件箱 wake 的锁（不可重入）：wake 得由别的线程去置。"""
    rig = awake_at("10:00")
    by_main = []

    class Wake(threading.Event):
        def set(self):
            by_main.append(threading.current_thread() is threading.main_thread())
            super().set()

    rig.inbox.wake = Wake()
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        stopper = entry.stop_on_signals(rig.awake)
        signal.raise_signal(signal.SIGTERM)
        stopper.join(5)
        assert rig.awake.stopped and by_main == [False]
    finally:
        for s, h in old.items():
            signal.signal(s, h)


def test_real_clock_never_goes_back(monkeypatch):
    t = datetime(2026, 10, 24, 1, 0, tzinfo=timezone.utc)
    walls = [t, t - timedelta(seconds=5), t + timedelta(seconds=1), t + timedelta(seconds=2)]

    class Wall(datetime):
        @classmethod
        def now(cls, tz=None):
            return walls.pop(0)

    monkeypatch.setattr(clock, "datetime", Wall)
    c = RealClock()
    assert c.now() == t
    assert c.now() == t  # 墙钟往回跳了 5 秒：停在上一次
    assert c.now() == t + timedelta(seconds=1)
    c.not_before(t + timedelta(hours=1))  # 重启时接上档案最后一条
    assert c.now() == t + timedelta(hours=1)


def test_build_from_env_is_the_core_body(tmp_path, monkeypatch):
    """常驻入口接的是 dfy/core 的身体。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    reacted = []
    life = build_from_env(SimClock(local(DAY, "10:00")), tmp_path / "e.db",
                          reactor=lambda message_id, emoji: reacted.append(emoji))
    try:
        assert isinstance(life, Core)
        life.reactor("1", "👍")
        assert reacted == ["👍"]
    finally:
        life.rec.log.close()


def test_web_uses_the_injected_transport(awake_at):
    """测试和模拟一天只给了假模型的 transport：搜网上也走它，不出网。"""
    rig = awake_at("10:00")
    with pytest.raises(WebError):
        rig.awake.web.search("深海鱼")
    assert rig.world.requests[-1]["url"] == config.DEEPSEEK_SEARCH_URL


def _script(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"script_{name}", config.ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_simulate_day_runs_the_core_body(capsys):
    """模拟一天跑的是 dfy/core 的身体（只有这一套，不用带开关）。"""
    _script("simulate_day").main([])
    out = capsys.readouterr().out
    assert "body=core" in out and "它想了" in out


def test_discord_trial_runs_the_core_body(tmp_path, monkeypatch):
    """真机试跑跑的是常驻入口那套身体，接上表情回应，走常驻入口同一条路。"""
    trial = _script("discord_trial")

    class IM:
        def __init__(self):
            self.reacted = []

        def send(self, text, image=None): ...
        def typing(self, on): ...
        def react(self, message_id, emoji):
            self.reacted.append((message_id, emoji))

    im = IM()
    served = {}
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(trial, "discord_from_env", lambda inbox, clk, groups=None: im)
    monkeypatch.setattr(trial, "qq_from_env", lambda inbox, clk, groups=None: None)
    monkeypatch.setattr(trial, "pet_from_env", lambda inbox, signals, clk, host: "通道")  # 不开真的通道
    monkeypatch.setattr(trial, "serve", lambda life, im_, clk, **kw: served.update(life=life, im=im_, **kw))
    monkeypatch.setattr("sys.argv", ["discord_trial.py", "--db", str(tmp_path / "trial.db")])
    trial.main()
    life = served["life"]
    try:
        life.reactor("7", "👍")  # 经手机交给 Discord
        assert isinstance(life, Core) and im.reacted == [("7", "👍")] and served["im"] is im
        assert life.chat_apps == ("discord",)
        assert served["need_discord"] and served["alive_path"] == tmp_path / "trial.alive" and served["pet"] == "通道"
    finally:
        life.rec.log.close()


def test_no_pet_token_no_body(monkeypatch):
    """她的正文只从客户端出：.env 里没有桌宠通道的令牌，身体不起来（不然她说什么都说不出去）。"""
    from dfy import wiring
    from dfy.devices import Signals
    from dfy.inbox import Inbox

    monkeypatch.setattr(wiring, "load_dotenv", lambda path: None)
    monkeypatch.delenv(config.PET_TOKEN_ENV, raising=False)
    inbox = Inbox()
    with pytest.raises(SystemExit, match=config.PET_TOKEN_ENV):
        wiring.pet_from_env(inbox, Signals(inbox.wake), SimClock(local(DAY, "10:00")))
