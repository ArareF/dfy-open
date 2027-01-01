"""身体和睡觉：假的钟、假的模型、真实存盘，只跑这一块。"""
import asyncio
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone

import pytest

from dfy import config as c
from dfy.body import Body, Levels, describe, entrain, evolve, feelings, local_hours
from dfy.clock import FakeClock
from dfy.fake import KEYS, Fake, act
from dfy.things import Arrived, Delivery, Place, Sleep, Spent, Turn
from dfy.wiring import Wiring

ZONE = timezone(timedelta(hours=c.TIMEZONE_HOURS))


def stamp(day=1, hour=8):
    return datetime(2026, 1, day, hour, tzinfo=ZONE).timestamp()


async def settle():
    for _ in range(30):
        await asyncio.sleep(0)


class Rig:
    def __init__(self, root, now=stamp()):
        self.clock = FakeClock(now)
        self.draw, self.bedtime = .5, False
        self.tidied = self.cuts = 0
        self.release, self.tidying = asyncio.Event(), asyncio.Event()
        self.release.set()
        soul = root / "soul"
        soul.mkdir(exist_ok=True)
        (soul / "人格.md").write_text("我是小雪。", encoding="utf-8")
        self.fake = Fake(self.think)
        self.app = Wiring(root, soul, self.clock, KEYS, {}, lambda: 1800,
                          self.disconnected, self.fake.transport)
        self.body = Body(self.app.store, self.clock, self.cut, self.tidy, lambda: self.draw,
                         self.app.store.pending, self.app.heart.poke)
        self.body.connect(self.app)

    async def think(self, messages):
        hour = local_hours(self.clock.now()) % 24
        return act(Sleep()) if self.bedtime and (hour >= 23 or hour < 6) else act()

    async def disconnected(self, message):
        raise AssertionError(message)

    def cut(self):
        self.cuts += 1

    async def tidy(self):
        self.tidying.set()
        await self.release.wait()
        await self.app.brain.open_session("我是整理过的小雪。")
        self.tidied += 1
        return True

    def levels(self, **values):
        self.body.state["levels"] = asdict(replace(self.body.levels, **values))
        self.body._save()

    async def sleep(self, id="sleep-1"):
        await self.body.sleep(Delivery(id, self.app.brain.state["id"], Sleep(), ()))

    def hear(self, id, kind="私聊", who="林舟", directed=True):
        now = self.clock.now()
        self.app.arrive(Arrived(id, id, Place(kind, "小院", kind, ""), who, now, now, id, directed=directed))

    async def start(self):
        await self.app.start()
        self.task = asyncio.create_task(self.app.heart.run())
        await settle()

    async def advance(self, seconds):
        target = self.clock.now() + seconds
        while self.clock.now() < target:
            await self.clock.advance(min(300, target - self.clock.now()))
            await settle()

    async def stop(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        await self.app.close()


def test_忙两小时歇一个半小时读写只记一次(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        rig.body.activity("busy")
        await rig.clock.advance(7200)
        await rig.body.finished(Spent((), Turn(), {"cost": 999}, 80000, 20000, 7200, 100_000))
        busy = rig.body.levels
        assert busy.stamina == 60 and busy.energy == pytest.approx(91.96) and busy.clutter == 50
        await rig.body.head()
        await rig.body.finished(Spent((), Turn(), {}, 0, 0, 0, 100_000))
        rig.body.activity("rest")
        await rig.clock.advance(5400)
        resting = await rig.body.head()
        assert rig.body.levels.stamina == pytest.approx(77.67859)
        assert rig.body.levels.energy == pytest.approx(87.06462)
        assert "没那么累了" in resting
        assert rig.body.levels.clutter == 50
        before = rig.body.levels
        await rig.body.finished(Spent((), Turn(), {}, 0, 0, 9000, 100_000))
        assert rig.body.levels == before
        await rig.app.brain.open_session("我是小雪。")
        assert rig.body.levels.clutter == 0
        await rig.app.close()
    asyncio.run(scenario())


def test_连续休息按同一条曲线恢复且体力精力互相影响():
    start = stamp()
    tired = Levels(stamina=20, energy=70)
    short = evolve(tired, start, start + 60, "rest")
    assert 20 < short.stamina < 20.06
    full = evolve(tired, start, start + 3600, "rest", awake=8)
    split = tired
    for minute in range(60):
        at = start + minute * 60
        split = evolve(split, at, at + 60, "rest", elapsed=minute / 60, awake=8 + minute / 60)
    assert split.stamina == pytest.approx(full.stamina)
    assert split.energy == pytest.approx(full.energy)
    fresh = evolve(Levels(stamina=80, energy=70), start, start + 3600, "rest", awake=8)
    assert full.stamina - 20 > fresh.stamina - 80 and full.energy < fresh.energy
    assert evolve(Levels(energy=20), start, start, "busy", write_chars=10000).stamina == 87.5


def test_睡着手继续做不扣体力精力小睡不重置清醒时长(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        await rig.clock.advance(8 * 3600)
        await rig.body.head()
        rig.levels(stamina=60, energy=30)
        await rig.sleep()
        for _ in range(12):
            await rig.clock.advance(300)
            rig.body.hand_work(20000, 1000)
        await rig.body.alarm()
        assert rig.body.levels.stamina == pytest.approx(78.047535)
        assert rig.body.levels.energy == pytest.approx(35 + 5 / 6)
        assert rig.clock.now() - rig.body.state["awake_since"] == 8 * 3600
        before = rig.body.levels
        rig.body.hand_work(4000, 0)
        small = before.stamina - rig.body.levels.stamina
        assert 0.2 < small < 0.35
        mid = rig.body.levels
        rig.body.hand_work(80000, 0)
        assert mid.stamina - rig.body.levels.stamina < 0.65
        await rig.app.close()
    asyncio.run(scenario())


def test_三天会困会睡早上醒(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        rig.bedtime = True
        await rig.start()
        rows = []
        for _ in range(74 * 12):
            was_sleeping = rig.body.sleeping
            await rig.advance(300)
            if rig.body.sleeping != was_sleeping:
                event = "睡" if rig.body.sleeping else "醒"
                when = rig.body.state["slept"] if rig.body.sleeping else rig.clock.now()
                values = rig.body.levels
                words = rig.body.state["said"]
                rows.append((event, when, values, words))
        assert [row[0] for row in rows] == ["睡", "醒"] * 3
        assert rig.tidied == 3
        for asleep, awake in zip(rows[::2], rows[1::2]):
            assert 7 <= (awake[1] - asleep[1]) / 3600 <= 10
            assert 7 <= local_hours(awake[1]) % 24 <= 10
            assert asleep[2].energy < 45 and awake[2].energy > 90
            assert "困" in asleep[3] or "眼皮" in asleep[3]
        await rig.stop()
    asyncio.run(scenario())


def test_只有见底才掷一次且自然醒不随机(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, stamp(hour=1))
        await rig.app.start()
        rolls = []
        rig.body.random = lambda: rolls.append(rig.clock.now()) or .99
        rig.body.activity("busy")
        for stamina, energy in [(1, 5), (0, 90), (90, 0), (0, 0)]:
            rig.levels(stamina=stamina, energy=energy)
            await rig.clock.advance(60)
            assert await rig.body.before()
        assert len(rolls) == 3
        rig.levels(stamina=100, energy=100)
        await rig.sleep()
        await rig.clock.advance(300)
        assert not await rig.body.ready()
        await rig.clock.advance(7 * 3600)
        assert await rig.body.ready()
        assert len(rolls) == 3
        await rig.app.close()
    asyncio.run(scenario())


def test_手耗尽体力等本轮结束再睡(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        rig.body.activity("busy")
        rig.levels(stamina=0.15, energy=95)
        rig.draw = 0
        await rig.clock.advance(60)
        rig.body.hand_work(4000, 0)
        assert not rig.body.sleeping and rig.body.levels.stamina == 0
        rig.body.activity("rest")
        await rig.clock.advance(1)
        assert not await rig.body.ready()
        assert rig.body.sleeping and rig.body.state["collapsed"]
        await rig.clock.advance(300)
        assert await rig.body.ready()
        await rig.app.close()
    asyncio.run(scenario())


def test_硬撑昏睡留住消息密集心跳不放大概率(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, stamp(hour=1))
        await rig.start()
        rig.levels(energy=0, stamina=10)
        rig.draw = .05
        for _ in range(20):
            await rig.clock.advance(.1)
            assert await rig.body.before()
        await rig.clock.advance(600)
        rig.hear("醒了再看")
        rig.app.heart.poke()
        await settle()
        assert rig.body.sleeping and len(rig.fake.requests) == 1
        assert [a.text for a in rig.app.store.pending()] == ["醒了再看"]
        await rig.body.alarm()
        await settle()
        assert not rig.body.sleeping and not rig.app.store.pending()
        incoming = str(rig.fake.requests[-1]["messages"][-1])
        assert "撑不住，睡过去了" in incoming and "醒了再看" in incoming
        assert rig.tidied == 0
        await rig.stop()
    asyncio.run(scenario())


def test_睡着不想普通消息攒着当面和连续找都能叫醒(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, stamp(hour=23))
        await rig.start()
        rig.levels(energy=10)
        rig.hear("睡前的话", "当面")
        await rig.sleep()
        await settle()
        assert rig.body.sleeping
        rig.hear("普通群消息", "群", directed=False)
        rig.hear("一次私聊")
        await settle()
        assert rig.body.sleeping and len(rig.fake.requests) == 1
        rig.hear("再叫一次", "群")
        rig.hear("第三次找你", "私聊")
        await settle()
        assert not rig.body.sleeping and len(rig.fake.requests) == 2
        assert "连着找我" in str(rig.fake.requests[-1])
        assert not rig.app.store.pending()
        await rig.sleep("sleep-2")
        rig.hear("另一个人当面叫", "当面", "小岚")
        await settle()
        assert not rig.body.sleeping and len(rig.fake.requests) == 3
        assert rig.tidied == 0
        await rig.stop()
    asyncio.run(scenario())


def test_夜里自然醒先等整理换会话才清混乱(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, stamp(hour=23))
        await rig.app.start()
        rig.levels(energy=10, clutter=90)
        old = rig.app.brain.state["id"]
        await rig.sleep()
        rig.release.clear()
        await rig.clock.advance(9 * 3600)
        waking = asyncio.create_task(rig.body.ready())
        await settle()
        assert rig.tidying.is_set() and rig.body.sleeping and not waking.done()
        assert rig.body.levels.clutter == 90
        rig.release.set()
        assert await waking
        assert rig.app.brain.state["id"] != old and rig.body.levels.clutter == 0
        assert not rig.body.state["tidy_due"] and rig.tidied == 1
        assert "睡了一觉，不困了" in await rig.body.head()
        await rig.app.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("hour, hours, tidied", [(20, 12.5, 1), (13, 3, 0)])
def test_天没黑就睡一觉到早上也整理午觉不整理(tmp_path, hour, hours, tidied):
    async def scenario():
        rig = Rig(tmp_path, stamp(hour=hour))
        await rig.app.start()
        rig.levels(energy=60)
        await rig.sleep()
        await rig.clock.advance(hours * 3600)
        assert await rig.body.ready()
        assert rig.tidied == rig.cuts == tidied and not rig.body.state["tidy_due"]
        await rig.app.close()
    asyncio.run(scenario())


def test_叫醒后会话不换欠下的整理留到下一觉(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, stamp(hour=23))
        await rig.app.start()
        rig.levels(energy=10, clutter=80)
        original = rig.app.brain.state["id"]
        await rig.sleep()
        await rig.clock.advance(2 * 3600)
        await rig.body.alarm()
        assert rig.app.brain.state["id"] == original and rig.body.levels.clutter == 80
        assert rig.tidied == 0 and rig.cuts == 1 and rig.body.state["tidy_due"]
        await rig.clock.advance(11 * 3600)
        await rig.sleep("nap")
        for _ in range(72):
            await rig.clock.advance(300)
            if await rig.body.ready():
                break
        assert not rig.body.sleeping and rig.tidied == 1
        assert rig.app.brain.state["id"] != original and not rig.body.state["tidy_due"]
        session = rig.app.brain.state["id"]
        await rig.sleep("another-nap")
        await rig.clock.advance(300)
        assert await rig.body.ready()
        assert rig.tidied == 1 and rig.app.brain.state["id"] == session
        await rig.app.close()
    asyncio.run(scenario())


def test_睡着时重启和普通消息不推迟已排好的自然醒检查(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        await rig.clock.advance(3600)
        await rig.sleep()
        due = rig.body.state["next_check"]
        await rig.clock.advance(120)
        await rig.app.close()
        again = Rig(tmp_path, rig.clock.now())
        await again.start()
        await again.advance(120)
        again.hear("普通群消息", "群", directed=False)
        await settle()
        await again.advance(due - again.clock.now() - 1)
        assert again.body.sleeping
        await again.advance(1)
        assert not again.body.sleeping
        await again.stop()
    asyncio.run(scenario())


def test_睡到半路重启接上重复交睡觉不再睡一次(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, stamp(hour=23))
        await rig.app.start()
        rig.levels(energy=0, clutter=60)
        await rig.sleep()
        await rig.clock.advance(4 * 3600)
        await rig.app.close()
        again = Rig(tmp_path, rig.clock.now())
        await again.app.start()
        assert again.body.sleeping
        await again.body.ready()
        assert again.body.levels.energy == pytest.approx(100 / 3) and again.body.levels.clutter == 60
        await again.sleep()
        assert again.body.state["slept"] == stamp(hour=23)
        await again.clock.advance(5 * 3600)
        assert await again.body.ready()
        assert again.tidied == 1 and again.body.levels.energy == 100
        assert again.body.state["awake_since"] == again.clock.now()
        await again.sleep()
        assert not again.body.sleeping
        await again.app.close()
    asyncio.run(scenario())


def test_连着晚睡往后挪白天也能算夜里再逐渐调回(tmp_path):
    async def scenario():
        levels = Levels()
        start = stamp()
        shifts = []
        for day in range(40):
            slept = stamp(hour=11) + day * 86400
            woke = slept + 9 * 3600
            levels = entrain(evolve(levels, start, woke, "sleep"), slept, woke)
            shifts.append(levels.phase)
            start = woke
        assert 0 < shifts[0] <= .5 and shifts[-1] > 8
        rig = Rig(tmp_path, start + 15 * 3600)
        await rig.app.start()
        rig.levels(phase=shifts[-1])
        await rig.sleep()
        assert rig.body._night(rig.clock.now())
        late = levels.phase
        for day in range(40):
            slept = stamp(hour=23) + (41 + day) * 86400
            woke = slept + 9 * 3600
            levels = entrain(evolve(levels, start, woke, "sleep"), slept, woke)
            start = woke
        assert min(levels.phase, 24 - levels.phase) < 1 < late
        await rig.app.close()
    asyncio.run(scenario())


def test_摸头立即恢复递减门槛间隔只看累困(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        rig.levels(stamina=30, energy=30)
        tired_threshold, tired_interval = rig.body.threshold(), rig.body.interval()
        start = rig.body.levels
        words = rig.body.stroke(30)
        first = rig.body.levels
        rig.levels(stamina=30, energy=30)
        rig.body.stroke(60)
        second = rig.body.levels
        assert 0 < second.stamina - first.stamina < first.stamina - start.stamina
        assert 0 < second.energy - first.energy < first.energy - start.energy
        assert second.stamina < 36 and second.energy < 31.5
        assert "身上松快了些" in words and not any(char.isdigit() for char in words)
        rig.levels(stamina=100, energy=100)
        threshold, interval = rig.body.threshold(), rig.body.interval()
        assert threshold < tired_threshold and interval > tired_interval
        assert not rig.body.full()
        rig.levels(clutter=100)
        assert rig.body.full() and rig.body.threshold() == threshold and rig.body.interval() == interval
        clear = describe(feelings(Levels(), rig.clock.now()))
        assert "清楚" in clear
        assert "但一点不困" in describe((0.6, 0.1, 0)) and "不困" not in describe((0.6, 0.4, 0))
        await rig.app.close()
    asyncio.run(scenario())


def test_敲门只算本次睡眠最近一分钟(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, stamp(hour=23))
        await rig.start()
        rig.levels(energy=10)
        await rig.sleep()
        await rig.body.knock()
        await rig.clock.advance(61)
        await rig.body.knock()
        await rig.body.knock()
        assert rig.body.sleeping
        await rig.body.knock()
        assert not rig.body.sleeping
        await rig.stop()
    asyncio.run(scenario())
