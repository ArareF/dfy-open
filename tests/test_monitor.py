"""监视器：账、时间轴、读不到私事、要令牌。"""
import asyncio
import json
import sqlite3
import threading
from dataclasses import asdict
from types import SimpleNamespace

import httpx
import pytest

from dfy.clock import FakeClock
from dfy import config
from dfy.monitor.feed import Feed, midnight
from dfy.monitor.read import Reader, charts, timeline
from dfy.monitor.server import Server, memory, publish
from dfy.store import Store, dump
from dfy.things import Arrived, Place, Spoken
from scripts.monitor_demo import NOW, seed


def test_账和时间轴(tmp_path):
    store, _, _ = seed(tmp_path)
    store.record_call({"at": NOW - 86400, "cost": 1, "purpose": "手", "model": "gemini", "provider": "google", "ok": False})
    store.record_call({"at": NOW - 60, "cost": 0, "purpose": "手", "model": "gemini", "provider": "google", "ok": False})
    store.close()
    reader = Reader(tmp_path / "dfy.sqlite3")
    data = reader.snapshot(NOW)
    assert round(data["bill"]["today"], 3) == .33 and round(data["bill"]["total"], 3) == 4.21
    assert data["issues"] == ["QQ 掉线了，要扫码", "gemini 刚才没叫通。"]
    start = midnight(NOW)
    assert [(round((s["end"] - s["start"]) / 3600), s["doing"]) for s in data["timeline"]] == [
        (7, "睡着了"), (2, "在聊天"), (2, "在逛逛"), (3, "在做东西"), (2, "歇着"), (0, "在做东西")]
    assert len(data["days"]) == 7 and len(data["charts"]) <= 144
    assert sum(row["messages"]["him"] for row in data["charts"]) == data["state"]["messages"]["him"] == 29
    assert round(sum(sum(row["providers"].values()) for row in data["hourly"]), 3) == .33
    yesterday = reader.snapshot(NOW, start - 86400)
    assert yesterday["selected"] == start - 86400 and len(yesterday["charts"]) == 144
    assert round(sum(sum(row["providers"].values()) for row in yesterday["hourly"]), 3) == 1.48
    assert len(json.dumps(data).encode()) < 40000
    gap = timeline([{"at": start + 60, "kind": "歇着"}, {"at": start + 600, "kind": "歇着"}], start, start + 660)
    assert [s["doing"] for s in gap] == ["没有记录", "歇着", "没有记录", "歇着"]
    missing = charts([{"at": start + 60, "levels": {}, "messages": {"him": 1, "her": 0}},
                      {"at": start + 3600, "levels": {}, "messages": {"him": 20, "her": 10}}], start)
    assert missing[-1]["messages"] is None
    assert reader.snapshot(NOW + 600)["issues"][0] == "她停住了，没有新的记录。"
    reader.close()


def test_消息只计当面和私聊重采不重复跨天归零(tmp_path):
    store, clock = Store(tmp_path / "dfy.sqlite3"), FakeClock(NOW)
    feed = Feed(store, clock, SimpleNamespace(keys={"QQ_USER_ID":"him", "DISCORD_USER_ID":"him"}), lambda: {})
    rooms = {}
    for name, kind, software in (("face", "当面", ""), ("qq", "私聊", "QQ"), ("discord", "私聊", "Discord"),
                                 ("group", "群", "QQ"), ("screen", "当面", ""), ("someone", "私聊", "QQ")):
        place = Place("face" if name == "screen" else name, software, kind, "")
        rooms[name] = {"place":asdict(place), "peer":"other" if name == "someone" else "him"}
        for who in ("小林", "我") if name != "screen" else ("",):
            item = Arrived(name + who, name + who, place, who, NOW, NOW, "不要送到网页的原文")
            store.add(item)
            store.add(item)
    store.put("chat_rooms", rooms)
    for source in ("delete:1", "friend_recall:2:3", "notify:4:5", "reaction:6:7:8"):
        store.add(Arrived(source, source, Place("qq", "QQ", "私聊", ""), "小林", NOW, NOW, "一条通知"))
    store.spoken(Spoken("当面说了一句", NOW, NOW))
    assert feed.sample()["messages"] == {"him": 3, "her": 4}
    assert feed.sample()["messages"] == {"him": 3, "her": 4}
    raw = store.db.execute("SELECT raw FROM monitor").fetchone()[0]
    assert "原文" not in raw and "当面说了一句" not in raw
    clock.time = midnight(NOW) + 86400
    assert feed.sample()["messages"] == {"him": 0, "her": 0}
    store.close()


def test_没令牌进不去也读不到她的私事(tmp_path):
    store, clock, _ = seed(tmp_path)
    store.close()
    reader = Reader(tmp_path / "dfy.sqlite3")
    for table in ("messages", "arrivals", "state", "speech", "sessions", "outbox"):
        with pytest.raises(sqlite3.DatabaseError):
            reader.db.execute(f"SELECT * FROM {table}")
    with pytest.raises(sqlite3.DatabaseError):
        reader.db.execute("DELETE FROM monitor")
    reader.close()
    (tmp_path / "a.zip").write_bytes(b"new")
    for version in ("1", "2"):
        publish(tmp_path / "client", "desktop", version, tmp_path / "a.zip")
    server = Server(("127.0.0.1", 0), tmp_path, "对的", clock, lambda: 1,
                    lambda: {"memory_free": 100, "memory_total": 200})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False) as web:
        assert web.get("/api/status").status_code == 401
        assert web.get("/api/status", headers={"Cookie": "monitor=9999999999.x"}).status_code == 401
        assert web.post("/login", data={"token": "错的"}).status_code == 401
        assert web.post("/login", data={"token": "对的"}).status_code == 303
        assert web.get("/api/status").json()["host"]["cpu"] == 1
        assert web.get("/api/status").json()["host"]["memory_free"] == 100
        assert web.get("/api/bill", params={"day": midnight(NOW)}).json()["details"]
        assert web.get("/api/status", params={"day": midnight(NOW) - 86400}).json()["selected"] == midnight(NOW) - 86400
        assert web.get("/api/status", params={"day": "nan"}).status_code == 400
        assert web.get("/client/latest.json?kind=desktop").json() == {"version": "2", "file": "desktop-2.zip"}
        assert web.get("/client/desktop-2.zip").content == b"new"
        assert [web.get(u).status_code for u in ("/client/desktop-1.zip", "/client/%2e%2e/dfy.sqlite3")] == [404, 404]
    server.shutdown()


def test_日账跨清理保留合计和交叉明细(tmp_path):
    store = Store(tmp_path / "dfy.sqlite3")
    at = NOW - config.CALLS_SECONDS
    usage = {"at": at - 60, "provider": "google", "model": "gemini", "purpose": "看图",
             "read": 10, "written": 2, "cost": .1, "ok": True}
    # 旧账的公司别名也要合并；清理到一天中间时，剩下的明细不能漏算或重复算。
    with store.db:
        store.db.execute("INSERT INTO calls VALUES (?)", (dump(usage),))
    store.record_call(usage | {"at": at + 60, "provider": "generativelanguage.googleapis.com", "ok": False})
    store.record_call(usage | {"at": at, "provider": "draw_gemini", "model": "draw_gemini", "purpose": "draw_gemini", "ok": False})
    reader = Reader(tmp_path / "dfy.sqlite3")
    before = reader.bill(NOW, midnight(at))
    assert before["providers"] == [{"name": "Google", "cost": .3}]
    assert len(before["details"]) == 2
    assert not before["failing"]  # 久远的失败不长期挂在模型状态里
    assert "Google · 画画" in reader.bill(at + 60, midnight(at))["failing"]
    assert before["details"][0] == {"provider": "Google", "model": "gemini", "purpose": "看图",
                                    "calls": 2, "failed": 1, "read": 20, "written": 4, "cost": .2}
    for now in (NOW, NOW, NOW + 120):
        store.clean(now)
        after = reader.bill(now, midnight(at))
        assert after["total"] == pytest.approx(before["total"])
        assert after["details"] == before["details"]
        assert store.spent(0) == pytest.approx(.3)
    assert not store.calls()
    assert store.db.execute("SELECT COUNT(*) FROM call_days").fetchone()[0] == 2
    assert after["details"][1]["model"] == ""
    reader.close()
    store.close()


def test_时间轴翻到仍有记录的最早一天(tmp_path):
    store, clock, feed = seed(tmp_path)
    clock.time = midnight(NOW) - 20 * 86400
    feed.sample()
    reader = Reader(tmp_path / "dfy.sqlite3")
    old = reader.snapshot(NOW, clock.time)
    assert old["earliest"] == old["selected"] == clock.time
    assert old["timeline"][0]["doing"] != "没有记录"
    assert old["days"][-1]["start"] == clock.time
    assert old["delta"] == reader.snapshot(NOW)["delta"]
    clock.time = NOW
    server = Server(("127.0.0.1", 0), tmp_path, "test", clock, lambda: 1, lambda: {})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False) as web:
        web.post("/login", data={"token": "test"})
        assert web.get("/api/status", params={"day": old["earliest"]}).json()["selected"] == old["earliest"]
        assert web.get("/api/status", params={"day": old["earliest"] - 86400}).status_code == 400
    server.shutdown()
    reader.close()
    store.close()


def test_余额每种货币和失败时间都保留(tmp_path):
    async def scenario():
        store, clock = Store(tmp_path / "dfy.sqlite3"), FakeClock(NOW)
        def respond(request):
            if clock.now() == NOW + config.BALANCE_SECONDS:
                return httpx.Response(503)
            return httpx.Response(200, json={"balance_infos": [{"total_balance": "2", "currency": "USD"},
                                                               {"total_balance": "0", "currency": "CNY"}],
                                             "data": {"total_credits": 10, "total_usage": 3}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            feed = Feed(store, clock, SimpleNamespace(http=http, keys={"DEEPSEEK_API_KEY": "test", "OPENROUTER_API_KEY": "test"}), lambda: {})
            task = asyncio.create_task(feed.run())
            await asyncio.sleep(0)
            assert feed.balances["DeepSeek"]["amounts"] == [[2, "USD"], [0, "CNY"]]
            await clock.advance(config.BALANCE_SECONDS)
            await asyncio.sleep(0)
            balance = feed.sample()["balances"]["DeepSeek"]
            assert balance == {"amounts": [[2, "USD"], [0, "CNY"]], "at": NOW,
                               "checked": clock.now(), "error": "HTTP 503"}
            await clock.advance(config.BALANCE_SECONDS)
            await asyncio.sleep(0)
            assert feed.balances["DeepSeek"]["error"] == ""
            assert feed.balances["DeepSeek"]["at"] == clock.now()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        store.close()
    asyncio.run(scenario())


def test_启动记录区分正常停止和异常退出(tmp_path):
    async def scenario():
        store, clock = Store(tmp_path / "dfy.sqlite3"), FakeClock(NOW)
        def start():
            return Feed(store, clock, SimpleNamespace(keys={}), lambda: {})
        first = start()
        assert first.sample()["runtime"]["unexpected"] is None
        async with first:
            pass
        clock.time += 60
        second = start()
        assert second.runtime["unexpected"] is False and second.runtime["started"] == clock.now()
        with pytest.raises(RuntimeError):
            async with second:
                raise RuntimeError("停住了")
        third = start()
        assert third.runtime["unexpected"] is True
        with pytest.raises(asyncio.CancelledError):
            async with third:
                raise asyncio.CancelledError
        assert start().runtime["unexpected"] is False
        store.close()
    asyncio.run(scenario())


def test_手发消息失败离开队列后仍显示原因(tmp_path):
    from dfy.fake import KEYS, Fake
    from dfy.world import World
    from dfy.hands.work import Outcome

    async def scenario():
        fake, clock = Fake(lambda _: None), FakeClock(NOW)
        world = World(tmp_path, KEYS | {"HIS_NAME": "小林"}, clock, fake.transport, lambda *_: None)
        async def refused(call, args):
            return Outcome("QQ 连接已断开。", "failed")
        from dataclasses import replace
        world.hands.register(replace(world.hands.tools["chat_file"], run=refused))
        job = world.hands.queue.add("image", {"want": "发图", "text": ""}, "chat_file", {})
        await world.hands.queue.execute(job)
        assert not world.hands.queue.jobs
        assert any("QQ 连接已断开。" in text for _, text in world.monitor.sample()["troubles"])
        await world.models.close()
        await world.chat.media.close()
        world.store.close()
    asyncio.run(scenario())


def test_机器内存取可用而不是空闲(monkeypatch):
    from pathlib import Path
    monkeypatch.setattr(Path, "read_text", lambda self: "MemTotal: 8192 kB\nMemFree: 128 kB\nMemAvailable: 2048 kB\n")
    assert memory() == {"memory_free": 2048 * 1024, "memory_total": 8192 * 1024}
