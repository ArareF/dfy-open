"""地基的九条：假模型、假的钟、真的 SQLite。"""
import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from dfy import config
from dfy.brain import WORLD
from dfy.clock import FakeClock
from dfy.fake import KEYS, Fake, act, called
from dfy.store import Store
from dfy.things import ACTIONS, Arrived, Place, Say, Send, Sleep, Spoken, Tidy, Turn, Type, Unavailable, Want
from dfy.wiring import Wiring

FACE = Place("face-1", "", "当面", "")


def text(message):
    return "\n".join(p["text"] for p in message["content"] if p["type"] == "text")


async def settle():
    for _ in range(30):
        await asyncio.sleep(0)


class Rig:
    def __init__(self, root, think, clock=None):
        self.clock = clock or FakeClock(datetime(2026, 12, 28, tzinfo=timezone.utc).timestamp())
        self.sent, self.status, self.speaking = [], [], False
        soul = root / "soul"
        soul.mkdir(parents=True, exist_ok=True)
        (soul / "人格.md").write_text("我是小雪。", encoding="utf-8")
        self.fake = Fake(think)
        self.app = Wiring(root, soul, self.clock, KEYS, {cls: self.accept for cls in ACTIONS.values()},
                          lambda: 600, self.disconnected, self.fake.transport)
        self.app.heart.ready.append(self.ready)

    async def accept(self, delivery):
        self.sent.append(delivery)

    async def disconnected(self, message):
        self.status.append(message)

    async def ready(self):
        return not self.speaking

    def hear(self, words, **extra):
        now = self.clock.now()
        self.app.arrive(Arrived(words, words, FACE, "林舟", now, now, words, **extra))

    def seen(self, n=-1):
        """第几次叫模型时，新给她的那段。"""
        return text(self.fake.requests[n]["messages"][-1])

    async def start(self):
        await self.app.start()
        self.task = asyncio.create_task(self.app.heart.run())
        await settle()

    async def stop(self):
        self.task.cancel()
        await self.app.close()


def run(scenario):
    asyncio.run(scenario())


async def quiet(messages):
    return act()


def test_他打一句她看到原话再说出来(tmp_path):
    async def scenario():
        async def think(messages):
            return act(content="  （微笑）回来啦。\n", prompt_tokens=100, prompt_cache_hit_tokens=40, total_tokens=112)

        rig = Rig(tmp_path, think)
        (rig.app.files / "a.webp").write_bytes(b"webp")
        await rig.app.start()
        rig.hear("我回来了", images=("a.webp",))
        rig.hear("我回来了")
        await rig.app.tick()
        assert rig.seen() == "现在是2026年12月28日 星期一 09:00。离刚才过了0秒。\n09:00:00 当面，林舟：我回来了"
        assert rig.fake.requests[0]["messages"][-1]["content"][-1]["image_url"]["url"].startswith("data:image/webp")
        assert [d.action for d in rig.sent] == [Say("（微笑）回来啦。")]
        assert "tool_calls" not in rig.app.brain.state["messages"][-1]
        assert all(tool["function"]["name"] != "say" for tool in rig.fake.requests[0]["tools"])
        assert rig.sent[0].given[0].item.text == "我回来了"
        assert rig.app.store.calls()[0]["cost"] == pytest.approx((40 * .006 + 60 * .3 + 12 * 1.2) / 1e6 * .5)
        await rig.app.close()
    run(scenario)


def test_在想在说的时候来的等说完一起给(tmp_path):
    async def scenario():
        release = asyncio.Event()

        async def think(messages):
            if len(rig.fake.requests) == 1:
                await release.wait()
                return act(Say("我还想说两句。"))
            return act()

        rig = Rig(tmp_path, think)
        rig.hear("第一句")
        await rig.start()
        rig.hear("你慢慢想")
        rig.speaking = True
        release.set()
        await settle()
        began = rig.clock.now()
        await rig.clock.advance(1)
        rig.hear("我还在听")
        await rig.clock.advance(1)
        assert len(rig.fake.requests) == 1
        rig.speaking = False
        rig.app.spoken(Spoken("我还想说两句。", began + .5, rig.clock.now()))
        await settle()
        assert len(rig.fake.requests) == 2
        assert "林舟，我09:00:00开口时还没听到这句：你慢慢想\n" in rig.seen()
        assert "林舟，我还没说完时说的：我还在听" in rig.seen()
        assert rig.seen().index("你慢慢想") < rig.seen().index("我还想说两句") < rig.seen().index("我还在听")
        assert "09:00:00到09:00:02 我：我还想说两句。" in rig.seen()
        await rig.stop()
    run(scenario)


def test_连不上时攒着恢复后只给一次(tmp_path):
    async def scenario():
        async def think(messages):
            if len(rig.fake.requests) == 1:
                raise httpx.ConnectError("断线")
            return httpx.Response(503) if len(rig.fake.requests) == 2 else act()

        rig = Rig(tmp_path, think)
        rig.hear("等你回来")
        await rig.start()
        await rig.clock.advance(2)
        await settle()
        rig.hear("我没走")
        await rig.clock.advance(4)
        await settle()
        assert len(rig.fake.requests) == 3 and len(rig.status) == 1
        assert "过了6秒才接上。" in rig.seen()
        assert json.dumps(rig.app.brain.state["messages"], ensure_ascii=False).count("等你回来") == 1
        assert "我没走" in rig.seen() and not rig.app.store.pending()
        await rig.stop()
    run(scenario)


@pytest.mark.parametrize("stage", ["还在想", "存好了没交", "交出去了"])
def test_半路没了重开接得上(tmp_path, stage):
    async def scenario():
        async def think(messages):
            if stage == "还在想" and len(rig.fake.requests) == 1:
                await asyncio.Event().wait()
            return act(Say("只说一遍。"))

        rig = Rig(tmp_path, think)
        await rig.app.start()
        rig.hear("别丢了这句")
        if stage == "还在想":
            task = asyncio.create_task(rig.app.brain.step())
            await settle()
            task.cancel()
        else:
            await rig.app.brain.step()
            if stage == "交出去了":
                await rig.app.dispatch()
        before = rig.app.brain.state
        rig.app.store.close()
        await rig.clock.advance(7)

        async def after(messages):
            return act(Say("只说一遍。")) if stage == "还在想" else act()

        again = Rig(tmp_path, after, rig.clock)
        await again.start()
        assert again.app.brain.state["id"] == before["id"]
        assert again.fake.requests[0]["messages"][:len(before["messages"])] == before["messages"]
        assert "过了7秒才接上" in again.seen(0)
        assert len(rig.sent + again.sent) == 1 and not again.app.store.pending()
        await again.stop()
    run(scenario)


def test_不收的那条换掉别的照常(tmp_path):
    async def scenario():
        async def think(messages):
            if "不能收" in text(messages[-1]) or messages[0]["content"].startswith("旧会话不收"):
                return httpx.Response(400, text="Content Exists Risk")
            return act()

        rig = Rig(tmp_path, think)
        await rig.app.start()
        rig.hear("留下这句")
        await rig.clock.advance(1)
        rig.hear("这段不能收")
        await rig.app.tick()
        assert "留下这句" in rig.seen() and "林舟：有一段看不了" in rig.seen()
        await rig.app.tick()
        assert len(rig.fake.requests) == 3 and "看不了" not in rig.seen()

        await rig.app.brain.open_session("旧会话不收")
        old = rig.app.brain.state["id"]
        rig.hear("接着来")
        await rig.app.tick()
        assert rig.app.brain.state["id"] != old and not rig.app.store.pending()
        await rig.app.close()
    run(scenario)


def test_前面的一个字不变(tmp_path):
    async def scenario():
        async def think(messages):
            return act(Say("嗯。"))

        rig = Rig(tmp_path, think)
        await rig.app.start()
        for i in range(10):
            rig.hear(f"第{i}句")
            await rig.app.tick()
        sent = [r["messages"] for r in rig.fake.requests]
        assert all(new[:len(old)] == old for old, new in zip(sent, sent[1:]))
        assert rig.app.store.current()["messages"] == rig.app.brain.state["messages"]
        await rig.app.close()
    run(scenario)


def test_几样一起做和什么都不做(tmp_path):
    async def scenario():
        actions = (Say("好。"), Want("看看日历"), Send("跟小岚问声好", "今天也想你。"), Type("QQ 群 小院", "晚安。"), Sleep(), Tidy())

        async def think(messages):
            return act(*actions) if len(rig.fake.requests) == 1 else act()

        rig = Rig(tmp_path, think)
        await rig.app.start()
        rig.hear("一起做吧")
        await rig.app.tick()
        assert tuple(d.action for d in rig.sent) == actions
        rig.hear("不用回答")
        assert (await rig.app.brain.step()).turn == Turn(())
        assert not rig.app.store.pending() and not rig.app.store.deliveries()
        await rig.app.close()
    run(scenario)


def test_安静待着不叫手也不发东西(tmp_path):
    async def scenario():
        turns = [called(("quiet", {})), called(("quiet", {}), content="嗯。")]

        async def think(messages):
            return turns.pop(0)

        rig = Rig(tmp_path, think)
        await rig.app.start()
        rig.hear("我先写会儿东西")
        await rig.app.tick()
        assert not rig.sent and not rig.app.store.deliveries() and not rig.app.store.pending()
        rig.hear("你在就行")
        await rig.app.tick()
        assert [d.action for d in rig.sent] == [Say("嗯。")]
        assert not turns and rig.app.brain.state["messages"][-1]["content"] == "ok"
        await rig.app.close()
    run(scenario)


def test_先回一句再去办发到叫她的那个地方(tmp_path):
    async def scenario():
        yard = Place("g1", "QQ", "群", "小院")
        do = lambda reply: called(("do", {"reply": reply, "want": "搜一下"}))
        turns = [do("好，我去看看。"), do("嗯。"), do(""), do("等下。")]

        async def think(messages):
            return turns.pop(0)

        rig = Rig(tmp_path, think)
        await rig.app.start()

        async def tick(*heard):
            rig.sent.clear()
            for n, (place, words, directed) in enumerate(heard):
                now = rig.clock.now() + n
                rig.app.arrive(Arrived(words, words, place, "小岚", now, now, words, directed=directed))
            await rig.app.tick()
            return [d.action for d in rig.sent]

        assert await tick((yard, "你去搜", True), (yard, "哈哈", False)) == [Type("QQ 群 小院", "好，我去看看。"), Want("搜一下")]
        assert await tick((FACE, "帮我搜", True)) == [Say("嗯。"), Want("搜一下")]
        assert await tick((FACE, "随便说说", True)) == [Want("搜一下")]
        assert await tick() == [Want("搜一下")]
        assert "没发出去" in rig.app.brain.state["messages"][-1]["content"]
        await rig.app.close()
    run(scenario)


def test_旧的说话工具按未知工具拒绝(tmp_path):
    async def scenario():
        async def think(messages):
            return called(("say", {"text": "好。"}))

        rig = Rig(tmp_path, think)
        await rig.app.start()
        rig.hear("在吗")
        with pytest.raises(Unavailable, match="叫了没有的工具"):
            await rig.app.tick()
        assert rig.app.store.pending() and not rig.sent
        await rig.app.close()
    run(scenario)


def test_换新会话没给过的还在(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, quiet)
        await rig.app.start()
        rig.hear("留给下一段")
        changed = []

        async def on_changed(session):
            changed.append(session)

        rig.app.brain.changed.append(on_changed)
        await rig.app.brain.open_session("我是整理过的小雪。", "记着刚才的约定。")
        assert changed == [rig.app.brain.state["id"]]
        await rig.app.close()

        again = Rig(tmp_path, quiet, rig.clock)
        await again.start()
        messages = again.fake.requests[0]["messages"]
        assert [m["content"] for m in messages[:2]] == [f"我是整理过的小雪。\n\n{WORLD}", "记着刚才的约定。"]
        assert "留给下一段" in again.seen(0)
        await again.stop()
    run(scenario)


def test_没人说话到点自己跳(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, quiet)
        awake = False

        async def body():
            return awake

        rig.app.heart.before.append(body)
        rig.hear("醒了再看")
        await rig.start()
        assert not rig.fake.requests and rig.app.store.pending()
        awake = True
        rig.app.heart.poke()
        await settle()
        await rig.clock.advance(599)
        assert len(rig.fake.requests) == 1
        await rig.clock.advance(1)
        await settle()
        assert len(rig.fake.requests) == 2 and "离刚才过了10分钟。" in rig.seen()
        await rig.stop()
    run(scenario)


def test_聊天的字一直留着别的过了日子就清(tmp_path):
    store = Store(tmp_path / "a.sqlite3")
    for id, kind, who in (("chat", "群", "小岚"), ("web", "网页", "某站"), ("look", "当面", "")):
        store.add(Arrived(id, id, Place(id, "", kind, ""), who, 0, 0, id, mark="unseen" if id == "chat" else "seen"))
    store.clean(10 ** 9)
    assert [i.id for i in store.items(["chat", "web", "look"])] == ["chat"]
    assert [i.id for i in store.pending()] == ["chat"]
    store.close()


@pytest.mark.parametrize("bad", [
    {"finish_reason": "stop", "message": {"content": ""}},
    {"finish_reason": "length", "message": {"content": "没写完"}},
    {"finish_reason": "tool_calls", "message": {"tool_calls": [
        {"id": "a", "function": {"name": "type", "arguments": "{"}}]}},
])
def test_空的或没解析完的记费用但不消费消息(tmp_path, bad):
    async def scenario():
        async def think(messages):
            return httpx.Response(200, json={"choices": [bad], "usage": {"prompt_tokens": 10, "total_tokens": 12}})

        rig = Rig(tmp_path, think)
        await rig.app.start()
        rig.hear("别漏掉")
        with pytest.raises(Unavailable):
            await rig.app.tick()
        usage, = rig.app.store.calls()
        assert not usage["ok"] and usage["stage"] == "parse" and usage["cost"] > 0
        assert rig.app.store.pending() and not rig.sent
        rig.fake.think = quiet
        await rig.app.tick()
        assert not rig.app.store.pending() and rig.app.store.calls()[-1]["ok"]
        await rig.app.close()
    run(scenario)


def test_另一种缓存字段也按命中价格算(tmp_path):
    async def scenario():
        async def think(messages):
            return act(prompt_tokens=100, prompt_tokens_details={"cached_tokens": 80}, total_tokens=125)

        rig = Rig(tmp_path, think)
        await rig.app.start()
        await rig.app.tick()
        usage, = rig.app.store.calls()
        assert usage["written"] == 25
        assert usage["cost"] == pytest.approx((80 * .006 + 20 * .3 + 25 * 1.2) / 1e6 * .5)
        await rig.app.close()
    run(scenario)


def test_图太重提前成批退掉后续前缀和重启都不变(tmp_path, monkeypatch):
    async def scenario():
        monkeypatch.setattr(config, "MODEL_BYTES", 16000)
        rig = Rig(tmp_path, quiet)
        await rig.app.start()
        for n in range(3):
            (rig.app.files / f"{n}.webp").write_bytes(b"x" * 4000)
            rig.hear(f"图{n}", images=(f"{n}.webp",))
            await rig.app.tick()
        sent = rig.fake.requests[-1]["messages"]
        assert sum(p["type"] == "image_url" for m in sent if isinstance(m["content"], list) for p in m["content"]) == 1
        assert "有张图" in json.dumps(sent, ensure_ascii=False)
        assert len(json.dumps(rig.fake.requests[-1]).encode()) < config.MODEL_BYTES
        rig.hear("接着说")
        await rig.app.tick()
        assert rig.fake.requests[-1]["messages"][:len(sent)] == sent
        state = rig.app.brain.state["messages"]
        assert rig.app.store.current()["messages"] == state
        await rig.app.close()
        again = Rig(tmp_path, quiet, rig.clock)
        await again.app.start()
        assert again.app.brain.state["messages"] == state
        await again.app.close()
    run(scenario)
