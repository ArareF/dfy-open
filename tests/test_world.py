"""几块接在一起：睡觉和整理、摸头和感受、记事本和叫醒。"""
import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from dfy import config
from dfy.brain import length
from dfy.clock import FakeClock
from dfy.face import AROUND
from dfy.fake import KEYS, Fake, act, called, say
from dfy.hands import Outcome, Tool
from dfy.things import Say, Sleep, Want
from dfy.world import World

ON = {"mic": True, "sound": True, "picture": True, "voice": True, "private": False, "live": False}


class Socket:
    def __init__(self):
        self.got = []

    async def send(self, data):
        self.got.append(json.loads(data) if isinstance(data, str) else data)


class Rig:
    def __init__(self, root):
        self.clock = FakeClock(datetime(2026, 12, 28, 13, tzinfo=timezone.utc).timestamp())  # 晚上十点
        self.turns, self.steps, self.asked = [], [], []
        (root / "soul").mkdir(parents=True, exist_ok=True)
        (root / "soul/人格.md").write_text("我是小雪。", encoding="utf-8")
        self.fake = Fake(self.think, lambda content, questions: {k: float("hidden" not in k) for k in questions})
        self.world = World(root, KEYS | {"HIS_NAME": "林舟"}, self.clock, self.fake.transport, self.voice, lambda: .5)

    async def voice(self, text, tone):
        return b"ogg"

    async def think(self, messages):
        last = messages[-1]["content"]
        last = last if isinstance(last, str) else "\n".join(p.get("text", "") for p in last)
        if messages[0]["content"].startswith("你是她的手"):
            return self.steps.pop(0) if self.steps else say()
        if last.startswith("现在是"):
            self.seen = last
            return self.turns.pop(0) if self.turns else act()
        self.asked.append(last)
        if "快醒了，想想" in last:
            return called(("remember", {"things": []}))
        for key, name in (("一直记着", "keep"), ("想想自己。", "reflect")):
            if key in last:
                return called((name, {}))
        return say("今天很安静。" if "写今天的日记" in last else "{}")

    async def pass_(self, seconds, step=60):
        for _ in range(int(seconds // step)):
            await self.clock.advance(step)
            for _ in range(60):
                await asyncio.sleep(0)

    async def start(self):
        await self.world.start()
        self.tasks = [asyncio.create_task(self.world.run())]
        await self.pass_(1, 1)
        self.socket = Socket()
        now = self.clock.now()
        self.pc = await self.world.face.join({"device": "pc", "name": "书房电脑", "kind": "desktop", "now": now,
                                              "present": True, "switches": ON, "have": []}, self.socket)

    async def says(self, text):
        now = self.clock.now()
        await self.world.face.receive(self.pc, {"type": "text", "id": f"{now}{text}", "at": now, "text": text}, [])
        await self.pass_(1, 1)

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        await self.world.close()


def run(scenario):
    asyncio.run(scenario())


def test_当面原话入库并勾起记忆(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.start()
        memory = rig.world.memory
        assert memory.him == "林舟"
        memory.cold.add("cat", "三花猫打翻了咖啡杯", "2026-12-01", [], "一般", "2026-12-01")
        await rig.says("三花猫打翻了咖啡杯")
        assert "想起2026-12-01的事" in rig.seen
        await rig.stop()
    run(scenario)


def test_播放结束开始休息后台还在做时继续算忙(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.start()
        rig.world.body.state["levels"]["stamina"] = 50
        rig.turns = [act(Say("嗯。"))]
        await rig.says("说一句")
        assert rig.world.body.state["activity"] == "busy"
        mouth = rig.world.face.mouth
        now = rig.clock.now()
        for id in list(mouth.saying):
            mouth.played(id, now - 1, now)
        assert rig.world.body.state["activity"] == "rest"
        before = rig.world.body.levels.stamina
        await rig.clock.advance(60)
        rig.world.body._advance()
        assert rig.world.body.levels.stamina > before

        release = asyncio.Event()

        async def make(call, args):
            await release.wait()
            return Outcome("好了。", seen=True)

        rig.world.hands.register(Tool("make", "做东西", {}, make, slow=True))
        rig.steps = [called(("make", {}))]
        rig.turns = [act(Want("做东西"))]
        await rig.says("开始")
        assert rig.world.body.state["activity"] == "busy"
        await rig.says("继续忙你的")
        assert rig.world.body.state["activity"] == "busy"
        release.set()
        await rig.pass_(1, 1)
        assert rig.world.body.state["activity"] == "rest"
        await rig.stop()
    run(scenario)


def test_手只按新增输出和工具结果耗体力重试不重复扣(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        hands, body = rig.world.hands, rig.world.body
        result = "街景" * 1000

        async def look(call, args):
            return Outcome(result, seen=True)

        hands.register(Tool("look", "看一眼", {}, look))
        await rig.world.start()
        first, last = called(("look", {})), say("看好了")
        rig.steps = [first, httpx.Response(400), last]
        hands._request("walk", "看街景", "")
        await rig.pass_(1, 1)
        spent = (round(min(len(result), config.BODY_HAND_READ_CAP) * config.BODY_HAND_SCALE) * config.BODY_READ_COST
                 + round(length(first.json()["choices"][0]["message"]) * config.BODY_HAND_SCALE) * config.BODY_WRITE_COST)
        assert body.levels.stamina == pytest.approx(config.BODY_FULL - spent)
        await rig.pass_(config.RETRY_FIRST, 1)
        spent += round(length(last.json()["choices"][0]["message"]) * config.BODY_HAND_SCALE) * config.BODY_WRITE_COST
        assert not hands.ledger.open("request")
        # 重试只等两秒，刚开始歇几乎不回体力。
        assert body.levels.stamina == pytest.approx(config.BODY_FULL - spent, abs=0.00001)
        assert body.levels.energy == pytest.approx(config.BODY_FULL - spent * config.BODY_EXERTION_COST
                                                   - config.BODY_AWAKE_COST * (1 + config.RETRY_FIRST) / config.BODY_HOUR)
        assert body.levels.clutter == 0
        await rig.world.close()
    run(scenario)


def test_夜里睡下整理完才醒醒来是新的一段(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.start()
        rig.world.body.state["levels"]["energy"] = 15
        face = rig.world.face
        now = rig.clock.now()
        for id, place in (("around", AROUND), ("talk", None)):
            face._store_sound(id, id.encode(), now)
            face._came(id, "电视在响。" if place else "早。", now, now, **({"place": place} if place else {"who": "林舟"}))
        around, = face.sound_files("around")
        talking, = face.sound_files("talk")
        rig.world.store.skip(("around", "talk"))
        face._store_sound("continued", b"long", now)
        face.continued["pc"] = [{"id": "continued", "words": "我想", "start": now, "end": now, "file": ""}]
        continued, = face.sound_files("continued")
        old = rig.world.app.brain.state["id"]
        rig.turns = [act(Sleep())]
        await rig.says("晚安")
        assert rig.world.body.sleeping and not rig.asked
        for _ in range(12 * 12):
            await rig.pass_(300, 300)
            if not rig.world.body.sleeping:
                break
        assert 5 < (rig.clock.now() + 9 * 3600) / 3600 % 24 < 11
        assert any("写今天的日记" in a for a in rig.asked) and rig.world.app.brain.state["id"] != old
        assert "今天很安静。" in rig.world.app.brain.state["messages"][0]["content"]
        assert "睡了一觉" in rig.seen
        assert rig.world.body.levels.clutter < 5
        assert not around.exists() and not face.sound_files("around") and not rig.world.store.items(("around",))
        assert talking.read_bytes() == b"talk"
        # 入睡切断自动麦，未交付的半句不再跨夜拼接，已交付的语音仍能重听。
        assert "pc" not in face.continued and not continued.exists()
        await rig.stop()
    run(scenario)


def test_睡着时当面叫醒说完接着是同一段(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.start()
        old = rig.world.app.brain.state["id"]
        rig.turns = [act(Sleep())]
        await rig.says("晚安")
        rig.turns = [act(Say("唔……"))]
        await rig.says("醒醒")
        assert not rig.world.body.sleeping and "被他叫醒了" in rig.seen and "林舟：醒醒" in rig.seen
        assert rig.world.app.brain.state["id"] == old and any(
            isinstance(m, dict) and m["type"] == "say" and m["text"] == "唔……" for m in rig.socket.got)
        await rig.stop()
    run(scenario)


def test_摸头身上松快记事本到点叫醒(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.start()
        await rig.world.face._move("pc")
        rig.world.body.state["levels"]["stamina"] = 40
        await rig.world.face.receive(rig.pc, {"type": "touch", "id": "t", "at": rig.clock.now(), "what": "head", "seconds": 40}, [])
        await rig.pass_(1, 1)
        assert "当面：他摸了摸我的头，摸了好一会儿。身上松快了些。" in rig.seen
        rig.steps = [called(("note", {"what": "看流星", "when": "2026-12-28 23:30"}))]
        rig.turns = [act(Want("十一点半叫我看流星"))]
        await rig.says("晚上有流星")
        rig.turns = [act(Sleep())]
        await rig.says("先睡会儿")
        assert rig.world.body.sleeping
        await rig.pass_(5400)
        assert not rig.world.body.sleeping and "手上：到点了，看流星" in rig.seen
        await rig.stop()
    run(scenario)


def test_屋里画哪张跟着她在做的在看的走(tmp_path):
    async def go():
        rig = Rig(tmp_path)
        await rig.start()
        world = rig.world
        assert world.scene() == "idle"
        world.seeing.focus("web:bili", "B 站")
        assert world.scene() == "phone"
        world.seeing.focus("chess:1", "棋局 窗边")
        assert world.scene() == "chess"
        world.hands.queue.jobs["a"] = {"tool": "drawing__draw", "state": "running", "want": "画雪", "at": 0}
        assert world.scene() == "draw"
        world.hands.queue.jobs.clear()
        await rig.stop()
    asyncio.run(go())
