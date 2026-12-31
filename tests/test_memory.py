"""记忆：假模型、假的钟、编出来的灵魂。"""
import asyncio
import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone

import httpx
import pytest

from dfy.clock import FakeClock
from dfy.body import Body
from dfy.brain import WORLD
from dfy.fake import KEYS, Fake, act, say
from dfy.hands import Hands, PLACE as HANDS
from dfy.memory import Memory
from dfy.things import Arrived, Given, Place, Rejected, Say, Tidy, Unavailable
from dfy.wiring import Wiring

FACE = Place("face", "", "当面", "")
DAY = 86400


def content(message):
    return message["content"] if isinstance(message["content"], str) else "\n".join(p.get("text", "") for p in message["content"])


class Rig:
    """answers：整理时哪一步回什么，按问的话里的几个字认。"""

    def __init__(self, root, clock=None):
        self.clock = clock or FakeClock(datetime(2026, 12, 28, tzinfo=timezone.utc).timestamp())
        self.answers, self.turn, self.asked, self.said, self.full = {}, act(), [], [], False
        soul = root / "soul"
        soul.mkdir(exist_ok=True)
        if not (soul / "人格.md").exists():
            (soul / "人格.md").write_text("我是小雪。\n我怕冷。\n", encoding="utf-8")
            (soul / "说话方式.md").write_text("我说话短。\n", encoding="utf-8")
        self.app = Wiring(root, soul, self.clock, KEYS, {}, lambda: DAY * 9, None, Fake(self.think).transport)
        self.memory = Memory(self.app.store, self.clock, self.app.models, self.app.brain, soul, self.announce, lambda: self.full,
                             him="林舟")
        self.memory.connect(self.app)
        self.app.outlets[Say] = self.announce

    async def announce(self, what):
        self.said.append(what)

    async def think(self, messages):
        last = content(messages[-1])
        for key, title in (("快醒了，想想", "gather"), ("写今天的日记", "diary"), ("一直记着", "hot"), ("细节记不清了", "fade"),
                           ("想想自己。", "self"), ("停下来理", "sort"), ("新记下的一件事", "link")):
            if key in last:
                self.asked.append((title, last))
                got = self.answers.get(title, {"diary": "平平常常的一天。", "gather": {"things": []}}.get(title, {}))
                if isinstance(got, httpx.Response):
                    return got
                return say(got if isinstance(got, str) else json.dumps(got, ensure_ascii=False))
        self.seen = last
        return self.turn

    async def hear(self, words):
        now = self.clock.now()
        self.app.arrive(Arrived(words, words, FACE, "林舟", now, now, words, speech=words))
        await self.app.tick()

    async def night(self, /, **answers):
        """过一天，整理一次。"""
        self.answers, self.asked = answers, []
        await self.clock.advance(DAY)
        await self.memory.tidy()
        await self.memory.linking

    def soul(self, name):
        return self.memory.soul.read(name)

    async def close(self):
        await self.memory.close()
        await self.app.close()


def test_新会话免打扰群只报找她的未读(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        group = Place("qq:group:20", "QQ", "群", "小院")
        rig.app.store.put("muted", [group.id])
        rig.app.arrive(Arrived("a", "a", group, "小岚", 1, 1, "闲聊", directed=False))
        await rig.app.start()
        assert "小院" not in await rig.memory.opening()
        rig.app.arrive(Arrived("b", "b", group, "小岚", 2, 2, "在吗", directed=True))
        assert "QQ 群 小院还有1条没看。" in await rig.memory.opening()
        await rig.close()
    asyncio.run(scenario())


def thing(text, depth="一般", people=()):
    return {"text": text, "depth": depth, "people": list(people)}


def run(scenario):
    asyncio.run(scenario())


def test_过一天整理一次醒来就是新的一段(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        await rig.hear("我们去看雪吧")
        old = rig.app.brain.state["id"]
        await rig.night(gather={"things": [thing("和林舟约好去看雪", people=["林舟"]), thing("学会了一首歌叫白桦", "随手"), thing("外面吵")]},
                        diary="今天约好去看雪，有点期待。", hot={"add": [1, 2], "people": [{"name": "林舟", "changes": [{"old": "", "new": "跟我住在一起的人。"}]}]})
        assert [a for a, _ in rig.asked if a != "link"] == ["gather", "diary", "hot", "self"]
        assert rig.app.brain.state["id"] != old
        opening = rig.app.brain.state["messages"][0]["content"]
        assert opening == ("我是小雪。\n我怕冷。\n\n我说话短。\n\n# 长期记忆\n- 2026-12-28 学会了一首歌叫白桦\n\n"
                           f"# 林舟\n- 跟我住在一起的人。\n\n- 2026-12-28 和林舟约好去看雪\n\n# 2026-12-28\n今天约好去看雪，有点期待。\n\n{WORLD}")
        assert len(rig.memory.cold.find("外面吵")) == 1
        await rig.close()
    run(scenario)


def test_整理到一半断了接着做不重记(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        rig.answers = {"gather": {"things": [thing("捡到一只猫")]}, "hot": httpx.Response(503)}
        task = asyncio.create_task(rig.memory.tidy())
        for _ in range(200):
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await rig.close()

        again = Rig(tmp_path, rig.clock)
        again.answers = {"hot": {"add": [1]}}
        await again.memory.tidy()
        await again.memory.linking
        assert [a for a, _ in again.asked if a != "link"] == ["hot", "self"]
        assert again.soul("长期记忆").count("捡到一只猫") == 1
        await again.close()
    run(scenario)


def test_人格隔一晚才写进去别的当晚就能改(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        await rig.night(self={"self": [{"old": "我怕冷。", "new": "我其实不怕冷。"}], "voice": [{"old": "", "new": "困了会说「唔」。"}],
                              "ideas": [{"text": "我喜欢猫。", "why": "今天抱了一只"}, {"text": "我讨厌雨。", "why": "淋湿了"}]})
        assert rig.soul("人格") == "我是小雪。\n我其实不怕冷。" and "唔" in rig.soul("说话方式")
        await rig.night(self={"review": [{"n": 0, "text": "我喜欢猫，尤其是白的。"}, {"n": 1, "text": ""}]})
        assert "我喜欢猫。（今天抱了一只）" in dict(rig.asked)["self"]
        assert rig.soul("人格").endswith("我喜欢猫，尤其是白的。") and "雨" not in rig.soul("人格")
        await rig.night()
        assert "昨晚冒出来的" not in dict(rig.asked)["self"]
        await rig.close()
    run(scenario)


def test_淡掉的先压短再去掉冷记忆里还在(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        long = "冬至那天夜里在桥边等了很久的船，船没有来，风把灯吹灭了，后来走回家的时候天都快亮了，手冻得拿不住伞，鞋也全都湿透了。"
        await rig.night(gather={"things": [thing(long, "随手"), thing("第一次见到海", "很深")]}, hot={"add": [1, 2]})
        await rig.clock.advance(7 * DAY)
        await rig.night(fade={"1": "冬至夜里等过一条没来的船。"})
        assert "｜冬至夜里等过一条没来的船。" in rig.soul("长期记忆")
        await rig.hear("你还记得在桥边等了很久的船吗")
        assert f"想起2026-12-28的事：{long}" in rig.seen and long in rig.soul("长期记忆")
        await rig.hear("在桥边等了很久的船啊")
        assert "想起2026" not in rig.seen
        await rig.clock.advance(40 * DAY)
        await rig.night()
        assert "船" not in rig.soul("长期记忆") and "第一次见到海" in rig.soul("长期记忆")
        assert "桥边" in await rig.memory.recall("船")
        await rig.close()
    run(scenario)


def test_记错的不再冒出来说同一件的合成一条(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        await rig.night(gather={"things": [thing("小岚住在海边的灯塔里"), thing("小岚养了猫"), thing("小岚的猫叫雪球")]},
                        hot={"add": [1, 2, 3]})
        await rig.night(hot={"wrong": [1], "merge": [{"from": [2, 3], "text": "小岚养了只猫，叫雪球"}]})
        assert [e[4] for e in rig.memory.soul.entries()] == ["小岚养了只猫，叫雪球"]
        await rig.hear("小岚住在海边的灯塔里吗")
        assert "想起2026" not in rig.seen
        assert "灯塔" not in await rig.memory.recall("小岚")
        await rig.close()
    run(scenario)


def test_潜意识连线顺着线多带一条(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        await rig.night(gather={"things": [thing("林舟弹了一晚上旧钢琴")]})
        await rig.night(gather={"things": [thing("搬家那天旧钢琴留在了楼下")]},
                        link={"links": [{"n": 1, "why": "同一架琴"}], "words": ["那架老琴"]})
        await rig.hear("搬家那天真累啊")
        assert "搬家那天旧钢琴留在了楼下" in rig.seen and "弹了一晚上旧钢琴" in rig.seen
        await rig.close()
    run(scenario)


def test_主动查旧事原样给过且想完才记次数(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        cold = rig.memory.cold
        id = cold.add("旧事", "三花猫打翻了咖啡杯", "2026-12-01", [], "一般", "2026-12-01")
        hands = Hands(rig.app.store, rig.clock, rig.app.models, rig.memory.recall)
        hands.connect(rig.app)
        await hands._act({"id": "查一次", "want": "想想三花猫", "text": ""}, "a", "recall", {"what": "三花猫"})
        reply, = (i for i in rig.app.store.pending() if i.place == HANDS)
        assert cold.get(id)["times"] == 0 and cold.get(id)["recalled"] == "2026-12-01"

        async def notice():
            return (Given(reply, "notice", "有一条回话"),)

        rig.app.select = notice
        await rig.app.tick()
        assert cold.get(id)["times"] == 0
        rig.app.select = rig.app.originals
        rig.turn = httpx.Response(503)
        with pytest.raises(Unavailable):
            await rig.app.tick()
        assert cold.get(id)["times"] == 0
        await rig.close()

        rig = Rig(tmp_path, rig.clock)
        await rig.app.tick()
        assert reply.text in rig.seen
        assert rig.memory.cold.get(id)["times"] == 1
        assert rig.memory.cold.get(id)["recalled"] == rig.memory.today()
        await rig.app.tick()
        assert rig.memory.cold.get(id)["times"] == 1

        text = await rig.memory.recall("三花猫")
        rig.app.arrive(Arrived("拒收", "拒收", HANDS, "", 0, 0, text))
        chat = rig.app.models.chat

        async def reject(messages, *args, **kwargs):
            if text in content(messages[-1]):
                raise Rejected()
            return await chat(messages, *args, **kwargs)

        rig.app.models.chat = reject
        await rig.app.tick()
        assert "有一段看不了" in rig.seen and rig.memory.cold.get(id)["times"] == 1
        await rig.close()
    run(scenario)


def test_本段想起过的重启保留换会话清空(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        id = rig.memory.cold.add("旧事", "三花猫打翻了咖啡杯", "2026-12-01", [], "一般", "2026-12-01")
        await rig.hear("三花猫打翻了咖啡杯啊")
        assert "想起2026-12-01的事" in rig.seen
        session = rig.app.brain.state["id"]
        await rig.close()

        rig = Rig(tmp_path, rig.clock)
        await rig.hear("还记得三花猫打翻了咖啡杯吗")
        assert rig.app.brain.state["id"] == session and "想起2026-12-01的事" not in rig.seen
        assert rig.memory.cold.get(id)["times"] == 1
        await rig.app.brain.open_session(await rig.memory.opening())
        await rig.close()

        rig = Rig(tmp_path, rig.clock)
        await rig.hear("再说说三花猫打翻了咖啡杯")
        assert "想起2026-12-01的事" in rig.seen and rig.memory.cold.get(id)["times"] == 2
        await rig.close()
    run(scenario)


def test_白天理一理带上要点和最后几句(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        await rig.memory.room()
        assert len(rig.app.brain.state["messages"]) == 1  # 没乱也没想理，就不理
        rig.turn = act(Tidy(), content=" 好，先理一下。\n")
        await rig.hear("刚说到猫的名字")
        assert await rig.memory.wants_sorting()
        rig.answers = {"sort": "在给猫起名字，还没定。"}
        rig.app.arrive(Arrived("n", "n", FACE, "林舟", 0, 0, "叫雪球吧"))
        await rig.memory.room()
        points = rig.app.brain.state["messages"][1]["content"]
        assert "在给猫起名字，还没定。" in points and "林舟：刚说到猫的名字" in points and points.endswith("我：好，先理一下。")
        assert not await rig.memory.wants_sorting() and rig.app.store.pending()
        assert "她这会儿在理脑子，过一会儿回来。" in rig.said
        old, rig.full = rig.app.brain.state["id"], True
        await rig.memory.room()
        assert rig.app.brain.state["id"] != old
        await rig.close()
    run(scenario)


def test_一天睡两觉都记得下写错格式的重写(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        for word in ("早上下雪", "晚上停电"):
            await rig.hear(word)
            rig.answers = {"gather": {"things": [thing(word)]}, "diary": f"{word}。"}
            await rig.memory.tidy()
            await rig.memory.linking
        assert rig.soul("日记/2026-12-28") == "# 2026-12-28\n早上下雪。\n晚上停电。"
        assert await rig.memory.recall("早上下雪") and await rig.memory.recall("晚上停电")
        await rig.hear("说好明天再看")
        rig.answers, rig.asked = {"gather": {"things": ["不是这样写的"]}}, []
        session = rig.app.brain.state["id"]
        assert not await rig.memory.tidy()
        assert [a for a, _ in rig.asked if a != "link"] == ["gather"] * 3
        assert rig.app.brain.state["id"] == session
        assert rig.app.store.get("memory_jobs", [])[0]["step"] == 0
        await rig.close()
    run(scenario)


@pytest.mark.parametrize("bad", [httpx.Response(400, text="Input blocked"), "不是 JSON", {"things": [thing("第一条"), {"text": 7}]}])
def test_整理失败能醒旧材料重启后先补(tmp_path, bad):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        await rig.hear("周六一起去看雪")
        original = rig.app.brain.state["id"]
        rig.answers = {"gather": bad}
        body = Body(rig.app.store, rig.clock, rig.memory.tidy, lambda: 0, rig.app.store.pending, rig.app.heart.poke)
        await body._sleep(False)
        body.state["tidy_due"] = True
        await body.wake("")
        assert not body.sleeping and rig.app.brain.state["id"] == original
        assert body.state["tidy_due"]
        job = rig.app.store.get("memory_jobs", [])[0]
        assert job["step"] == 0 and "周六一起去看雪" in str(job["messages"])
        assert not rig.memory.cold.find("第一条") and not rig.soul("日记/2026-12-28")
        await rig.close()

        again = Rig(tmp_path, rig.clock)
        await again.clock.advance(DAY)
        await again.hear("今天看到了三花猫")
        again.answers = {"gather": {"things": [thing("周六一起去看雪")]}}
        seen, chat = [], again.app.models.chat

        async def answer(messages, purpose, *args, **kwargs):
            if "快醒了，想想" in content(messages[-1]):
                seen.append(str(messages[:-1]))
                again.answers["gather"] = {"things": [thing("周六一起去看雪" if len(seen) == 1 else "今天看到了三花猫")]}
            return await chat(messages, purpose, *args, **kwargs)

        again.app.models.chat = answer
        body = Body(again.app.store, again.clock, again.memory.tidy, lambda: 0,
                    again.app.store.pending, again.app.heart.poke)
        assert body.state["tidy_due"]
        await body._sleep(False)
        await body.wake("")
        assert not body.sleeping and not body.state["tidy_due"]
        assert "周六一起去看雪" in seen[0] and "三花猫" not in seen[0]
        assert "三花猫" in seen[1] and "周六一起去看雪" not in seen[1]
        assert len(again.memory.cold.find("看雪")) == 1 and len(again.memory.cold.find("三花猫")) == 1
        assert not again.app.store.get("memory_jobs", [])
        await again.close()
    run(scenario)


def test_整步回滚后换顺序不会串号(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        # 第二条日期写错，第一条已经走到入库，整步仍须回滚。
        rig.answers = {"gather": {"things": [thing("旧顺序第一条"), thing("第二条") | {"day": "日期写坏了"}]}}
        chat, times = rig.app.models.chat, 0

        async def answer(messages, purpose, *args, **kwargs):
            nonlocal times
            if "快醒了，想想" in content(messages[-1]):
                times += 1
                if times == 2:
                    assert rig.memory.cold.find("旧顺序") == []
                    rig.answers["gather"] = {"things": [thing("第二条"), thing("修正后的第一条")]}
            return await chat(messages, purpose, *args, **kwargs)

        rig.app.models.chat = answer
        assert await rig.memory.tidy()
        assert rig.memory.cold.get(1)["text"] == "第二条"
        assert rig.memory.cold.get(2)["text"] == "修正后的第一条"
        await rig.close()
    run(scenario)


def test_日记已提交文件没写完重启只补文件(tmp_path, monkeypatch):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        rig.answers = {"diary": "约好周六去看雪。"}
        write = rig.memory.soul.write

        def power_cut(name, text):
            if name.startswith("日记/") and rig.memory.soul.pending is None:
                raise OSError("模拟写文件时断电")
            write(name, text)

        monkeypatch.setattr(rig.memory.soul, "write", power_cut)
        with pytest.raises(OSError):
            await rig.memory.tidy()
        assert rig.app.store.get("memory_jobs", [])[0]["step"] == 2
        await rig.close()

        again = Rig(tmp_path, rig.clock)
        assert await again.memory.tidy()
        assert "diary" not in [name for name, _ in again.asked]
        assert again.soul("日记/2026-12-28").count("约好周六去看雪。") == 1
        assert len(again.memory.cold.find("周六")) == 1
        await again.close()
    run(scenario)


def test_新会话已落盘收尾未完成重启不再整理(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()

        async def power_cut(session):
            raise RuntimeError("模拟开新会话后断电")

        rig.app.brain.changed.insert(0, power_cut)
        with pytest.raises(RuntimeError):
            await rig.memory.tidy()
        session = rig.app.brain.state["id"]
        await rig.close()
        again = Rig(tmp_path, rig.clock)
        assert await again.memory.tidy()
        assert again.asked == [] and again.app.brain.state["id"] == session
        assert again.soul("日记/2026-12-28").count("平平常常的一天。") == 1
        await again.close()
    run(scenario)


def test_旧人物页只改点到的认识他那页不淡(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        soul = rig.memory.soul
        soul.write("认识的人/林舟", "# 林舟\n是老师。是我的室友。不能吃花生。\n- 2026-12-01｜随手｜一起守岁 <!--1-->")
        soul.write("认识的人/小岚", "# 小岚\n- 2026-12-01｜随手｜一起守岁 <!--1-->")
        rig.memory.cold.add("旧事", "一起守岁", "2026-12-01", ["林舟"], "随手", "2026-12-01")
        await rig.app.start()
        assert "不能吃花生。" in rig.app.brain.state["messages"][0]["content"]
        await rig.night(hot={"people": [{"name": "林舟", "changes": [
            {"old": "是老师。", "new": "现在是编辑。"}, {"old": "是我的室友。", "new": ""},
            {"old": "", "new": "喜欢散步。"}]}]})
        assert soul.facts("林舟") == ["现在是编辑。", "不能吃花生。", "喜欢散步。"]
        assert "是老师。" in dict(rig.asked)["hot"]
        await rig.clock.advance(400 * DAY)
        await rig.night()
        assert "｜很深｜一起守岁" in rig.soul("认识的人/林舟")
        assert "｜很深｜一起守岁" in rig.soul("认识的人/小岚")
        assert rig.memory.cold.get(1)["depth"] == "很深"
        await rig.close()
    run(scenario)


@pytest.mark.parametrize("bad", [httpx.Response(400, text="Input blocked"), "   "])
def test_白天拒绝或空要点保留会话(tmp_path, bad):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        await rig.hear("约好了明天去看雪")
        session = deepcopy(rig.app.brain.state)
        rig.memory._sort(True)
        rig.answers = {"sort": bad}
        assert await rig.memory.room()
        assert rig.app.brain.state == session and rig.memory.sorting
        await rig.close()
    run(scenario)


def test_联想只比原话双方都不能跨句凑词(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.app.start()
        cold = rig.memory.cold
        cold.add("1", "三花猫打翻了咖啡杯", "2026-12-01", [], "一般", "2026-12-01")
        cold.add("2", "三花猫跑走了。小岚收起咖啡杯。", "2026-12-01", [], "一般", "2026-12-01")
        assert not cold.like("三花猫。咖啡杯。", 2)
        assert [r["id"] for r in cold.like("三花猫和咖啡杯", 2)] == [1]
        item = Arrived("speech", "speech", FACE, "林舟", 0, 0, "三花猫打翻了咖啡杯（画面描述）")
        assert "想起" not in await rig.memory.message(Given(item), ())
        item = replace(item, speech="晚上好")
        assert "想起" not in await rig.memory.message(Given(item), ())
        rig.memory.offered.clear()
        item = replace(item, speech="三花猫打翻了咖啡杯")
        rig.app.arrive(item)
        await rig.app.brain.open_session(await rig.memory.opening())
        await rig.close()
        rig = Rig(tmp_path)
        item, = rig.app.store.items((item.id,))
        assert "想起" in await rig.memory.message(Given(item), ())
        with rig.app.store.db as db:
            db.execute("UPDATE arrivals SET raw=json_remove(raw, '$.speech', '$.revision')")
        await rig.close()
        rig = Rig(tmp_path)
        item, = rig.app.store.items((item.id,))
        assert item.speech == "" and "想起" not in await rig.memory.message(Given(item), ())
        with rig.app.store.db as db:
            db.execute("CREATE TABLE memory_speech (id TEXT PRIMARY KEY, text TEXT)")
            db.execute("INSERT INTO memory_speech VALUES (?, ?)", (item.id, "三花猫打翻了咖啡杯"))
        await rig.close()
        rig = Rig(tmp_path)
        item, = rig.app.store.items((item.id,))
        assert item.speech == "三花猫打翻了咖啡杯"
        assert not rig.app.store.db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_speech'").fetchone()
        await rig.close()
    run(scenario)
