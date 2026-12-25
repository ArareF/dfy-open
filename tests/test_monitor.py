"""状态监视器（第 15 节）：只读，只看生命体征，不露她的内心记录。"""

import json
import sqlite3
import threading
import urllib.request
from contextlib import contextmanager
from datetime import timedelta

import pytest

from dfy import alive, config
from dfy import vitals as vitals_module
from dfy import events as ev
from dfy.events import EventLog
from dfy.inbox import Arrival
from dfy.monitor import Vitals, serve
from dfy.simworld import local

from .conftest import DAY, AwakeRig, SEEDED



@pytest.fixture
def lived(tmp_path):
    """真文件的事件表上过了一上午：他早上发过消息，它读了、回过、之后闲着在等。"""
    db = tmp_path / "events.db"
    rig = AwakeRig(local(DAY, "07:00"), db=db, arrivals=[Arrival(local(DAY, "08:10"), "早，今天要加班")])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:00"))
    alive.beat(local(DAY, "10:00"), tmp_path / "body-alive")
    vitals = Vitals(db, tmp_path / "body-alive", tmp_path)
    yield rig, vitals
    vitals.close()
    rig.log.close()


@contextmanager
def served(vitals, clock):
    """在本机的临时端口上起监视器，交回它的地址；用完关掉。"""
    server = serve(vitals, clock, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_vitals_show_what_it_is_doing_without_its_thoughts(lived):
    rig, vitals = lived
    r = vitals.report(local(DAY, "10:00"))
    assert r["archive"] and r["alive"]["ok"]
    # 客户端双方都在。回完后可以继续陪着他，同时身体可以歇着。
    assert r["activity"]["label"] == "面对面" and r["tick"] is None and r["session"]["state"] in ("resting", "awake")
    # 画成屋里哪种样子也在这一份里（页面、手机端的摘要页都读它，自己不留表），和客户端屋里的同一份
    assert r["activity"]["scene"] in ("rest", "idle")
    assert r["boot"]["at"] == "07:00" and r["waiting"]["unread"] == 0
    assert r["spend"]["today"] > 0 and r["spend"]["energy"] is not None and "blown" not in r["spend"]  # 没有按天的上限
    text = json.dumps(r, ensure_ascii=False)
    # 内心记录不上页面：对话、它想的都不出现
    for secret in ("早，今天要加班", "嗯，我在", "回他一句", "没什么事"):
        assert secret not in text


def test_vitals_follow_new_events_and_flag_a_stale_signal(lived):
    rig, vitals = lived
    vitals.report(local(DAY, "10:00"))
    rig.awake.run_until(local(DAY, "10:30"))
    r = vitals.report(local(DAY, "10:30"))
    assert r["session"]["turns"] == len(rig.events(ev.TURN))
    # 存活信号很久没刷新：照实标出来
    r = vitals.report(local(DAY, "10:00") + config.ALIVE_STALE + timedelta(minutes=1))
    assert not r["alive"]["ok"] and r["alive"]["ago"]


def test_monitor_cannot_write_the_archive(lived):
    rig, _ = lived
    log = EventLog(rig.log._db.execute("PRAGMA database_list").fetchone()[2], readonly=True)
    with pytest.raises(sqlite3.OperationalError):
        log.append(local(DAY, "10:00"), ev.ERROR, {"fact": "不该写进去"})
    log.close()


def test_before_the_body_ever_ran(tmp_path):
    vitals = Vitals(tmp_path / "events.db", tmp_path / "body-alive", tmp_path)
    r = vitals.report(local(DAY, "10:00"))
    assert r["archive"] is False and r["alive"] == {"ok": False, "last": None, "ago": None}
    assert vitals.history(DAY.date(), 3, local(DAY, "10:00")) == {"first": None, "days": []}
    assert not (tmp_path / "events.db").exists()  # 只读：不替身体建档案


def test_archive_created_but_still_empty(tmp_path):
    """身体刚建好表、boot 还没落盘的那一瞬：时间轴是空的，不报错。"""
    EventLog(tmp_path / "events.db").close()
    vitals = Vitals(tmp_path / "events.db", tmp_path / "body-alive", tmp_path)
    now = local(DAY, "10:00")
    assert vitals.history(DAY.date(), 3, now) == {"first": None, "days": []}
    assert vitals.report(now)["archive"]
    vitals.close()


def test_page_and_api_are_served(lived):
    rig, vitals = lived
    with served(vitals, rig.clock) as base:
        page = urllib.request.urlopen(base + "/").read().decode("utf-8")
        assert "生命体征" in page
        assert "googleapis" not in page and "https://" not in page.split("<script>")[0]  # 不连外站
        data = json.loads(urllib.request.urlopen(base + "/api/vitals").read())
        assert data["activity"]["label"] == "面对面"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/nope")


def test_pet_frames_are_served_and_nothing_else(lived):
    rig, vitals = lived
    with served(vitals, rig.clock) as base:
        got = urllib.request.urlopen(base + "/pet/rest_day.webp")
        assert got.headers["Content-Type"] == "image/webp" and got.read()[:4] == b"RIFF"
        font = urllib.request.urlopen(base + "/pet/rounded_heavy.woff")  # 首屏的圆体字也从这里给
        assert font.headers["Content-Type"] == "font/woff" and font.read()[:4] == b"wOFF"
        for bad in ("/pet/nope.webp", "/pet/nope.woff", "/pet/../monitor.py", "/pet/..%2Fmonitor.html", "/pet/"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(base + bad)


def test_client_releases_are_served_as_files_and_nothing_else(lived, tmp_path):
    """桌宠客户端检查更新：发布目录里直接放着的文件原样给，路径穿越、点开头的、子目录里的都不给。"""
    rig, vitals = lived
    releases = tmp_path / "releases"
    (releases / "sub").mkdir(parents=True)
    (releases / "latest.json").write_text('{"version": "20261108-abc1234"}', encoding="utf-8")
    (releases / "setup.exe").write_bytes(b"MZ" + bytes(range(256)) * 10)
    (releases / ".hidden").write_text("x", encoding="utf-8")
    (releases / "sub" / "inner.txt").write_text("x", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("x", encoding="utf-8")
    server = serve(vitals, rig.clock, "127.0.0.1", 0, releases)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}{config.CLIENT_RELEASE_ROUTE}"
    try:
        with urllib.request.urlopen(base + "latest.json") as r:
            assert json.loads(r.read())["version"] == "20261108-abc1234"
            assert r.headers["Cache-Control"] == "no-store"
        with urllib.request.urlopen(base + "setup.exe") as r:
            assert r.read() == (releases / "setup.exe").read_bytes()
            assert r.headers["Content-Length"] == str(2 + 2560)
        for bad in ("", "nope.exe", ".hidden", "sub/inner.txt", "../secret.txt", "%2e%2e/secret.txt", "sub"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + bad)
            assert e.value.code == 404, bad
    finally:
        server.shutdown()
        server.server_close()


def test_studio_site_entry_only_when_deployed_with_an_address(lived, monkeypatch):
    rig, vitals = lived
    now = local(DAY, "10:00")
    monkeypatch.delenv("DFY_STUDIO_SITE_URL", raising=False)
    assert vitals.report(now)["studio_site"] is None
    monkeypatch.setenv("DFY_STUDIO_SITE_URL", "javascript:alert(1)")  # 只认 http(s)
    assert vitals.report(now)["studio_site"] is None
    monkeypatch.setenv("DFY_STUDIO_SITE_URL", " https://box.ts.net:8443/ ")
    assert vitals.report(now)["studio_site"] == "https://box.ts.net:8443/"


def test_today_timeline_has_times_and_kinds_only(lived):
    rig, vitals = lived
    t = vitals.report(local(DAY, "10:00"))["today"]
    assert t["now"] == 600
    kinds = [s["kind"] for s in t["segments"]]
    assert kinds[0] == "sleep" and "chat" in kinds
    assert kinds[-1] == "face" and t["segments"][-1]["label"] == "面对面"
    # 相邻两段不会是同一种
    assert all(a["label"] != b["label"] for a, b in zip(t["segments"], t["segments"][1:]))
    assert t["segments"][-1]["to"] == 600
    assert t["in"] == [490.0] and t["out"] and len(t["ticks"]) == len(rig.events(ev.TURN))
    assert sum(t["spend_by_hour"]) == pytest.approx(rig.awake.state.spent_today, abs=1e-3)
    assert t["date"] == "2026-10-24" and sum(t["triggers"].values()) == len(t["ticks"])


def test_timeline_of_other_days_splits_at_midnight(tmp_path):
    db = tmp_path / "events.db"
    log = EventLog(db)
    log.append(local(DAY, "22:00"), ev.BOOT, {})
    log.append(local(DAY, "22:00"), ev.TICK, {"trigger": "boot"}, tick=1)
    log.append(local(DAY, "22:30"), ev.ERROR, {"where": "mind", "fact": "想事情的时候脑子卡了一下"})
    log.append(local(DAY, "23:00"), ev.ACTION_START, {"action": "sleep"})
    log.append(local(DAY, "07:00", 1), ev.ACTION_END, {"action": "sleep"})
    log.append(local(DAY, "07:00", 1), ev.TICK, {"trigger": "scheduled"}, tick=2)
    log.append(local(DAY, "07:05", 1), ev.ACTION_START, {"action": "sleep"})  # 又睡了，到现在还没醒
    log.close()
    vitals = Vitals(db, tmp_path / "body-alive", tmp_path)
    now = local(DAY, "08:00", 1)
    # to 晚于今天也只给到今天；不早于档案里第一天
    h = vitals.history(local(DAY, "00:00", 5).date(), 30, now)
    assert h["first"] == "2026-10-24" and [d["date"] for d in h["days"]] == ["2026-10-24", "2026-10-25"]
    before, today = h["days"]
    assert before["now"] is None and today["now"] == 480
    # 跨过零点的睡觉切成两天各一段；醒着、手上没事的那几分钟是淡淡的"没在干什么"
    assert [(s["from"], s["to"], s["kind"]) for s in before["segments"]] == [(1320, 1380, "none"),
                                                                            (1380, 1440, "sleep")]
    assert [(s["from"], s["to"], s["kind"]) for s in today["segments"]] == [(0, 420, "sleep"), (420, 425, "none"),
                                                                           (425, 480, "sleep")]
    assert before["triggers"] == {"boot": 1} and today["triggers"] == {"scheduled": 1}
    assert before["errors"] == [{"at": 1350, "where": "mind", "fact": "想事情的时候脑子卡了一下"}]
    assert not today["errors"]
    assert vitals.report(now)["today"] == today
    # 往前翻只给要的那几天
    assert [d["date"] for d in vitals.history(DAY.date(), 1, now)["days"]] == ["2026-10-24"]
    vitals.close()


def test_idle_between_activities_is_drawn_but_downtime_is_not(tmp_path):
    """一轮没调工具、等下一件事：醒着，画成"没在干什么"；好好关机、突然断了的时段都空着；聊天照样填进去。"""
    db = tmp_path / "events.db"
    log = EventLog(db)
    log.append(local(DAY, "09:00"), ev.BOOT, {})
    log.append(local(DAY, "09:00"), ev.ACTION_START, {"action": "web_search", "label": "搜网上"})
    log.append(local(DAY, "09:05"), ev.ACTION_END, {"action": "web_search"})
    log.append(local(DAY, "09:30"), ev.MESSAGE_IN, {"text": "在吗"})
    log.append(local(DAY, "09:31"), ev.MESSAGE_OUT, {"text": "在"})
    log.append(local(DAY, "10:00"), ev.SHUTDOWN, {})
    log.append(local(DAY, "10:10"), ev.BOOT, {})
    log.append(local(DAY, "10:20"), ev.TURN, {})  # 之后突然断了，没有 shutdown
    log.append(local(DAY, "11:00"), ev.BOOT, {})
    log.append(local(DAY, "11:00"), ev.ACTION_START, {"action": "wait", "label": "发呆"})
    log.close()
    vitals = Vitals(db, tmp_path / "body-alive", tmp_path)
    t = vitals.report(local(DAY, "11:30"))["today"]
    assert [(s["from"], s["to"], s["label"]) for s in t["segments"]] == [
        (540, 545, "搜网上"), (545, 570, "没在干什么"), (570, 573, "和他聊"), (573, 600, "没在干什么"),
        (610, 620, "没在干什么"), (660, 690, "发呆")]
    vitals.close()


def test_days_endpoint(lived):
    rig, vitals = lived
    with served(vitals, rig.clock) as root:
        base = root + "/api/days"
        data = json.loads(urllib.request.urlopen(base + "?to=2026-10-24&n=3").read())
        # 档案从测试环境的客户端连上那天算起（conftest 的 SEEDED，开机前很早就连着了）
        assert data["first"] == SEEDED.date().isoformat() and [d["date"] for d in data["days"]] == ["2026-10-22", "2026-10-23", "2026-10-24"]
        for bad in ("", "?to=yesterday", "?to=2026-10-24&n=x"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + bad)
            assert e.value.code == 400


def test_vitals_falls_back_to_immutable_when_wal_unavailable_on_ro(lived, monkeypatch):
    """数据目录只读挂载（:ro）且身体正常停机删掉 -wal/-shm 时，sync 自动退到 immutable=1 只读兜底。"""
    rig, vitals = lived
    vitals.close()
    # 先把身体关掉、模拟 -wal 不存在且普通 mode=ro 报 OperationalError（只读目录建不了 -shm）
    rig.log.close()
    real_log = vitals_module.EventLog
    calls = []

    def fake_log(path, readonly=False, *, immutable=False):
        calls.append((readonly, immutable))
        if readonly and not immutable:
            raise sqlite3.OperationalError("unable to open database file")
        return real_log(path, readonly=readonly, immutable=immutable)

    monkeypatch.setattr(vitals_module, "EventLog", fake_log)
    now = local(DAY, "10:00")
    assert vitals.report(now)["archive"] is True
    assert any(ro and imm for ro, imm in calls)
    assert vitals._log is None  # 兜底连接用完即关，等身体重启后切回 mode=ro


def test_qq_status_is_reported_and_flags_offline_or_stale(lived, tmp_path):
    """监视器只读 data/qq-status.json：没接 QQ 时为 None；在线、掉登录态、断线、过期和坏文件各自照实报。"""
    _, vitals = lived
    now = local(DAY, "10:00")
    assert vitals.report(now)["qq"] is None
    status_file = tmp_path / config.QQ_STATUS_PATH.name

    status_file.write_text(json.dumps({
        "updated": now.isoformat(), "connected": True, "online": True,
        "app_name": "LLBot", "app_version": "5.1.0", "error": "",
    }), encoding="utf-8")
    q = vitals.report(now)["qq"]
    assert q["ok"] and q["connected"] and q["online"] and not q["stale"] and q["backend"] == "LLBot 5.1.0"

    # 账号不在线（如被强制更新踢下线）
    status_file.write_text(json.dumps({
        "updated": now.isoformat(), "connected": True, "online": False,
        "app_name": "SnowLuma", "app_version": "2.4.0", "error": "",
    }), encoding="utf-8")
    q = vitals.report(now)["qq"]
    assert not q["ok"] and q["connected"] and q["online"] is False

    # 超过 QQ_STATUS_STALE 未刷新
    q = vitals.report(now + config.QQ_STATUS_STALE + timedelta(minutes=1))["qq"]
    assert not q["ok"] and q["stale"]

    # 坏 JSON 不拖垮监视器
    status_file.write_text("{broken", encoding="utf-8")
    q = vitals.report(now)["qq"]
    assert not q["ok"] and q["error"]

    # JSON 可读，缺时区的时间也不能拿来和监视器的时钟相减。
    status_file.write_text(json.dumps({"updated": now.replace(tzinfo=None).isoformat(), "connected": True}),
                           encoding="utf-8")
    q = vitals.report(now)["qq"]
    assert not q["ok"] and q["stale"] and q["error"]

    status_file.write_text(json.dumps({"updated": now.isoformat(), "connected": True, "online": True,
                                      "online_at": (now - config.QQ_STATUS_STALE - timedelta(minutes=1)).isoformat()}),
                           encoding="utf-8")
    q = vitals.report(now)["qq"]
    assert not q["ok"] and q["connected"] and q["online"] is None and q["login_stale"] and not q["stale"]
