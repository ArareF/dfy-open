"""手：假模型、假的钟、假工具。"""
import asyncio
import json
from dataclasses import replace
from datetime import datetime, timezone

import httpx
from PIL import Image

from dfy import config
from dfy.clock import FakeClock
from dfy.fake import KEYS, Fake, called, say
from dfy.hands import PLACE, Hands, Outcome, Tool, Work, check_privacy
from dfy.llm import Models
from dfy.store import Store
from dfy.things import Arrived, Delivery, Given, Place, Send, Spent, Turn, Want

YARD = Place("qq-1", "QQ", "群", "小院")


async def settle():
    for _ in range(50):
        await asyncio.sleep(0)


def text(message):
    return message["content"] if isinstance(message["content"], str) else "\n".join(
        p["text"] for p in message["content"] if p["type"] == "text")


class Rig:
    """script：手每一步的回复，用完了就停手。"""

    def __init__(self, root, *script, clock=None, decide=None):
        self.clock = clock or FakeClock(datetime(2026, 12, 28, tzinfo=timezone.utc).timestamp())
        self.script, self.ran = list(script), []
        self.store = Store(root / "hands.sqlite3")
        self.fake = Fake(self.think, decide)
        self.models = Models(self.clock, self.store.record_call, KEYS, root, self.fake.transport)
        self.hands = Hands(self.store, self.clock, self.models, self.recall)
        self.hands.arrive = self.store.add

    async def think(self, messages):
        step = self.script.pop(0) if self.script else say()
        return step(messages) if callable(step) else step

    async def recall(self, what):
        return f"那天的事：{what}"

    def tool(self, name, result=None, **more):
        async def run(call, args):
            self.ran.append((name, call, args))
            if callable(result):
                return await result(call, args)
            return result or Outcome(f"{name}好了。")
        self.hands.register(Tool(name, name, more.pop("parameters", {}), run, **more))

    async def show(self, *items):
        for item in items:
            self.store.add(item)
        given = tuple(Given(i) for i in items)
        await self.hands.saw(Spent(given, Turn(), {}, 0, 0, 0, 0))

    async def want(self, want, text="", id="w1"):
        await self.hands.accept(Delivery(id, "", Send(want, text) if text else Want(want), ()))
        await settle()

    def told(self):
        """告诉她的话，和是不是马上告诉她。"""
        return [(i.text, i.directed) for i in self.store.pending() if i.place == PLACE]


def message(id, words, place=YARD, who="小岚"):
    return Arrived(id, id, place, who, 0, 0, words)


def run(scenario):
    asyncio.run(scenario())


def test_一次交代三件都做原话照带(tmp_path):
    async def scenario():
        Image.new("RGB", (2, 2), "orange").save(tmp_path / "a.webp")
        rig = Rig(tmp_path, called(
            ("send", {"where": "qq-1", "reply_to": "m1", "text": "$原话"}), ("draw", {"after": "把画发到小院"}), ("calculate", {"what": "3*4"})))
        rig.tool("send", Outcome("回了小岚。", seen=True), sends=True, parameters={"where": "", "reply_to": "", "text": ""})
        rig.tool("draw", Outcome("画好了。", images=("a.webp",), works=(Work("a.webp", "一只猫"),)), slow=True)
        await rig.hands.start()
        await rig.show(message("m1", "去看雪吗？"))
        await rig.want("回小岚，画只猫，算 3 乘 4", "去！")
        send = next(r for r in rig.ran if r[0] == "send")
        assert send[2]["text"] == "去！" and send[1].items["m1"].text == "去看雪吗？"
        assert set(rig.told()) == {("画好了。", True), ("3*4 = 12", True)}
        first = text(rig.fake.requests[0]["messages"][-1])
        assert "m1｜QQ 群 小院（窗口 qq-1）｜小岚：去看雪吗？" in first and "现在是2026-12-28 09:00" in first
        after = text(rig.fake.requests[-1]["messages"][-1])
        assert "前面那件做好了：画好了。" in after and "接着办：把画发到小院" in after and "去！" not in after
        picture = next(i for i in rig.store.pending() if i.images)
        assert f"图的编号 {picture.id}" in after and not rig.hands._pick({"source": picture.id})
        receipts = rig.fake.requests[1]["messages"][-3:]
        assert all(m["role"] == "tool" and isinstance(m["content"], str) for m in receipts)
        assert receipts[1]["content"] == "交代下去了。"
        assert [p["type"] for p in rig.fake.requests[-1]["messages"][-1]["content"]] == ["image_url", "text"]
        count = len(rig.fake.requests)
        rig.script += [called(("draw", {}))]
        await rig.want("再画一只", id="w2")
        assert len(rig.fake.requests) == count + 2  # 没写后续，画好就完
        await rig.hands.changed("新的一段")
        rig.script += [called(("draw", {"after": "把画和 $原话 发到小院"}))]
        await rig.want("画好带句话", "送你一只猫！", id="w3")
        continuation = rig.hands.messages[-2]
        assert [p["type"] for p in continuation["content"]] == ["image", "text"]
        assert "送你一只猫！" in continuation["content"][-1]["text"]
        rig.hands._hide((0, continuation))
        assert "送你一只猫！" in continuation["content"][-1]["text"]
        await rig.hands.close()
    run(scenario)


def test_同一步的图在回执后给手且大脑转回不重复(tmp_path):
    async def scenario():
        for name, color in (("a", "orange"), ("b", "blue"), ("blocked", "red")):
            Image.new("RGB", (2, 2), color).save(tmp_path / f"{name}.webp")
        rig = Rig(tmp_path, called(("walk", {}), ("look", {})))
        rig.tool("walk", Outcome("走到了。", images=("a.webp", "blocked.webp"), outside=True), awaited=True)
        rig.tool("look", Outcome("看到了。", images=("b.webp",), outside=True))

        async def checked(outcome):
            return replace(outcome, images=tuple(f for f in outcome.images if f != "blocked.webp"), outside=False)

        rig.hands.queue.check = checked
        await rig.hands.start()
        await rig.want("往前走并看看")
        sent = rig.fake.requests[1]["messages"]
        assert [m["role"] for m in sent[-4:]] == ["assistant", "tool", "tool", "user"]
        pictures = [i for i in rig.store.pending() if i.images]
        assert [i.images for i in pictures] == [("a.webp",), ("b.webp",)]
        assert rig.told() == [("走到了。", True), ("看到了。", False)]
        parts = sent[-1]["content"]
        assert [p["type"] for p in parts] == ["text", "image_url", "text", "image_url"]
        assert parts[1] != parts[3]
        for n, picture in enumerate(pictures):
            assert parts[n * 2]["text"] == f"图的编号 {picture.id}"
            assert isinstance(sent[n - 3]["content"], str)
            assert parts[n * 2]["text"] in sent[n - 3]["content"]
            assert sent[n - 3]["tool_call_id"] == sent[-4]["tool_calls"][n]["id"]
        await rig.show(*pictures)
        rig.script += [called(("walk", {}), ("look", {}))]
        await rig.want("再看看", id="w2")
        next_request = rig.fake.requests[2]["messages"]
        assert next_request[:len(sent)] == sent
        assert all(p["type"] == "text" for p in next_request[-1]["content"])
        assert all(i.id in text(next_request[-1]) and i.text in text(next_request[-1]) for i in pictures)
        assert [m["role"] for m in rig.fake.requests[-1]["messages"][-3:]] == ["assistant", "tool", "tool"]
        assert [p["file"] for m in rig.hands.messages if isinstance(m["content"], list)
                for p in m["content"] if p["type"] == "image"] == ["a.webp", "b.webp"]
        pictured = next(m for m in rig.hands.messages if m["role"] == "user" and isinstance(m["content"], list)
                        and m["content"][-1]["type"] == "image")
        rig.hands._hide((0, pictured))
        assert pictured["content"] == "有一段看不了"  # 被拒收的图不再送一遍
        await rig.hands.close()
    run(scenario)


def test_回执存下后断开重启补图不重做(tmp_path, monkeypatch):
    async def scenario():
        Image.new("RGB", (2, 2), "orange").save(tmp_path / "a.webp")
        rig = Rig(tmp_path, called(("walk", {})))
        rig.tool("walk", Outcome("走到了。", images=("a.webp",)))
        say_message = rig.hands._say

        def interrupted(message):
            if message["role"] == "user" and any(p["type"] == "image" for p in message["content"]):
                raise asyncio.CancelledError
            say_message(message)

        monkeypatch.setattr(rig.hands, "_say", interrupted)
        await rig.hands.start()
        await rig.want("往前走")
        assert rig.hands.tasks[0].cancelled() and len(rig.ran) == 1
        saved = [json.loads(r["raw"]) for r in rig.store.db.execute("SELECT raw FROM hands_said ORDER BY rowid")]
        assert [m["role"] for m in saved[-2:]] == ["assistant", "tool"]
        told = rig.told()
        await rig.hands.close()
        rig.store.close()

        again = Rig(tmp_path, clock=rig.clock)
        again.tool("walk", Outcome("走到了。", images=("a.webp",)))
        await again.hands.start()
        await settle()
        sent = again.fake.requests[0]["messages"]
        assert sent[:-1] == saved and sent[-1]["role"] == "user"
        assert [p["type"] for p in sent[-1]["content"]] == ["text", "image_url"]
        assert sent[-1]["content"][0]["text"] in saved[-1]["content"]
        assert not again.ran and again.told() == told and not again.hands.ledger.open("request")
        await again.hands.close()
    run(scenario)


def test_看过的只给手一次前面不变(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        await rig.hands.start()
        await rig.show(message("m1", "第一句"))
        await rig.want("看看", id="w1")
        await rig.show(message("m2", "第二句"))
        await rig.want("再看看", id="w2")
        a, b = (r["messages"] for r in rig.fake.requests)
        assert b[:len(a)] == a
        assert "第二句" in text(b[-1]) and "第一句" not in text(b[-1])
        await rig.hands.close()
    run(scenario)


def test_编号挑错了退回重挑(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, called(("send", {"where": "qq-1", "reply_to": "没有的", "text": "$原话"})),
                  called(("send", {"where": "qq-1", "reply_to": "m2", "text": "$原话"})),
                  called(("send", {"where": "qq-1", "reply_to": "m1", "text": "自己抄的"})))
        rig.tool("send", sends=True, parameters={"where": "", "reply_to": "", "text": ""})
        await rig.hands.start()
        await rig.show(message("m1", "在吗"), message("m2", "别处的", Place("dc-1", "Discord", "私聊", "阿远")))
        await rig.want("回小岚", "在。")
        results = [m["content"] for m in rig.fake.requests[-1]["messages"] if m["role"] == "tool"]
        assert "没有 没有的 这一条" in results[0] and "不在这个窗口" in results[1] and "不是她写的原样" in results[2]
        assert not rig.ran
        await rig.hands.close()
    run(scenario)


def test_话写在想做的事里就照抄改过的不带(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, *(called(("voice", {"where": "qq-1", "text": words})) for words in
                              ("雪停了，看得清吗", " ", "$原话", "雪停了，看得见吗")))
        rig.tool("voice", sends=True, parameters={"where": "", "text": ""})
        await rig.hands.start()
        await rig.want("念一句给小院听，写的是：「雪停了，看得见吗」")
        results = [m["content"] for m in rig.fake.requests[-1]["messages"] if m["role"] == "tool"]
        assert [r.startswith("没做：她没单独写要发的字") for r in results] == [True, True, True, False]
        [(_, call, args)] = rig.ran
        assert args["text"] == call.text == "雪停了，看得见吗"
        await rig.hands.close()
    run(scenario)


def test_发送失败顺带给其他没做成和要问的马上说(tmp_path):
    async def scenario():
        async def broken(call, args):
            raise OSError

        rig = Rig(tmp_path, called(("sing", {}), ("post", {}), ("ask", {"question": "发给哪个小岚？"})))
        rig.tool("sing", broken)
        rig.tool("post", broken, sends=True)
        await rig.hands.start()
        await rig.want("唱首歌发出去")
        assert rig.told() == [("「唱首歌发出去」没做成，刚才没连上。", True), ("刚才那件事说不准成没成。", False), ("发给哪个小岚？", True)]
        await rig.hands.close()
    run(scenario)


def test_重启后接着做发到外面的只看一眼(tmp_path):
    async def scenario():
        async def hang(call, args):
            await asyncio.Event().wait()

        rig = Rig(tmp_path, called(("draw", {}), ("post", {})))
        rig.tool("draw", hang, slow=True)
        rig.tool("post", hang, slow=True, sends=True)
        await rig.hands.start()
        await rig.want("画一张，发一条")
        assert len(rig.ran) == 2
        rig.store.close()
        for task in [*rig.hands.tasks, *rig.hands.queue.tasks.values()]:
            task.cancel()

        async def look(call, args):
            return Outcome("那条已经在上面了。", seen=True)

        again = Rig(tmp_path, clock=rig.clock)
        again.tool("draw", slow=True)
        again.tool("post", slow=True, sends=True, look=look)
        await again.hands.start()
        await settle()
        assert [r[0] for r in again.ran] == ["draw"] and not again.hands.queue.jobs
        await again.hands.close()
    run(scenario)


def test_最后一步的工具归原任务且重启能修正旧版夹在中间的下一条(monkeypatch, tmp_path):
    async def scenario():
        monkeypatch.setattr(config, "HAND_STEPS", 1)
        rig = Rig(tmp_path, called(("walk", {}), ("look", {})), httpx.Response(400))
        rig.tool("walk")
        rig.tool("look")
        await rig.hands.start()
        await rig.want("往前走再看看")
        assert [(name, call.want) for name, call, _ in rig.ran] == [
            ("walk", "往前走再看看"), ("look", "往前走再看看")]
        await rig.want("看看私聊", id="w2")
        rows = rig.store.db.execute("SELECT rowid,raw FROM hands_said ORDER BY rowid").fetchall()[-4:]
        assert [json.loads(row["raw"])["role"] for row in rows] == ["assistant", "tool", "tool", "user"]
        await rig.hands.close()
        # 旧版在步数用尽时，把下一件交代插在工具回执前面。
        with rig.store.db as db:
            db.executemany("UPDATE hands_said SET raw=? WHERE rowid=?",
                           [(row["raw"], dest["rowid"]) for row, dest in zip([rows[3], rows[1], rows[2]], rows[1:])])
        rig.store.close()
        again = Rig(tmp_path)
        again.tool("walk")
        again.tool("look")
        await again.hands.start()
        await settle()
        assert not again.ran
        assert again.fake.requests[0]["messages"][-4:] == [json.loads(row["raw"]) for row in rows]
        assert not again.hands.ledger.open("request")
        await again.hands.close()
    run(scenario)


def test_同一家排队能插队能取消(tmp_path):
    async def scenario():
        gates = {}

        async def wait(call, args):
            gates[args["what"]] = asyncio.Event()
            await gates[args["what"]].wait()
            return Outcome(f"{args['what']}好了。")

        rig = Rig(tmp_path, called(*(("draw", {"what": w}) for w in "甲乙丙丁")))
        rig.tool("draw", wait, slow=True, parameters={"what": ""})
        await rig.hands.start()
        await rig.want("画四张")
        jobs = {j["args"]["what"]: j for j in rig.hands.queue.jobs.values()}
        assert list(gates) == ["甲"]
        rig.script += [called(("hurry", {"job": jobs["丙"]["id"]}), ("cancel", {"job": jobs["乙"]["id"]}))]
        await rig.want("先画丙，乙不要了", id="w2")
        gates["甲"].set()
        await settle()
        assert list(gates) == ["甲", "丙"]
        rig.script += [called(("cancel", {"job": jobs["丙"]["id"]}))]
        await rig.want("丙也不要了", id="w3")
        assert list(gates) == ["甲", "丙", "丁"]
        await rig.hands.close()
    run(scenario)


def test_她换新会话手也换带上没做完的(tmp_path):
    async def scenario():
        async def hang(call, args):
            await asyncio.Event().wait()

        rig = Rig(tmp_path, called(("draw", {})))
        rig.tool("draw", hang, slow=True)
        await rig.hands.start()
        await rig.show(message("m1", "旧的"))
        await rig.want("画猫")
        await rig.show(message("m2", "眼前的"))
        await rig.hands.changed("新的")
        await rig.want("接着", id="w2")
        sent = "\n".join(text(m) for m in rig.fake.requests[-1]["messages"])
        assert "画猫：在做" in sent and "眼前的" in sent and "旧的" not in sent
        await rig.hands.close()
    run(scenario)


def test_连不上等好了接着做(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, httpx.Response(503), called(("recall", {"what": "那场雪"})))
        await rig.hands.start()
        await rig.want("想想那场雪")
        await rig.clock.advance(2)
        await settle()
        assert rig.told() == [("现在做不了事，先放着，好了再接着办。", True), ("那天的事：那场雪", True)]
        assert len([m for m in rig.hands.messages if m["role"] == "user"]) == 1
        await rig.hands.close()
    run(scenario)


def test_拒收逐条跳过接着办全拒收才放下(tmp_path, monkeypatch):
    async def scenario():
        rig = Rig(tmp_path)
        rig.hands._open()
        rig.hands._say({"role": "user", "content": "留下这句"})
        rig.hands._say({"role": "assistant", "content": "不能收", "reasoning_content": "不能收",
                       "tool_calls": [{"id": "old", "type": "function", "function": {
                           "name": "calculate", "arguments": '{"what":"不能收"}'}}]})
        rig.hands._say({"role": "tool", "tool_call_id": "old", "content": "旧工具结果"})

        async def think(messages):
            if "不能收" in json.dumps(messages, ensure_ascii=False):
                return httpx.Response(400, text="Input blocked")
            return called(("calculate", {"what": "3*4"})) if messages[-1]["role"] == "user" else say()

        rig.fake.think = think
        monkeypatch.setattr(config, "HAND_STEPS", 2)
        await rig.hands.start()
        await rig.want("接着算")
        sent = [r["messages"] for r in rig.fake.requests]
        assert len(sent) == 5 and len({len(m) for m in sent[:4]}) == 1
        assert sent[1][-1]["content"] == "有一段看不了" and sent[1][-2]["content"] == "旧工具结果"
        assert sent[2][-2]["content"] == "有一段看不了" and sent[2][-3]["content"] == "不能收"
        assert sent[3][1]["content"] == "留下这句" and "不能收" not in json.dumps(sent[3], ensure_ascii=False)
        assert sent[3][2]["tool_calls"][0]["id"] == sent[3][3]["tool_call_id"] == "old"
        assert rig.told() == [("3*4 = 12", True)] and not rig.hands.ledger.open("request")
        saved = rig.hands.messages.copy()
        await rig.hands.close()
        rig.store.close()

        again = Rig(tmp_path, clock=rig.clock)
        assert again.hands.messages == saved

        async def reject(messages):
            return httpx.Response(400, text="Input blocked")

        again.fake.think = reject
        await again.hands.start()
        await again.want("这件放下", id="w2")
        assert again.hands.state["fresh"] and not again.hands.ledger.open("request")
        assert again.told()[-1] == ("「这件放下」没做成，里面有一段看不了。", True)
        again.fake.think = again.think
        await again.want("新的事", id="w3")
        assert not again.hands.state["fresh"]
        assert "这件放下" not in str(again.hands.messages) and "新的事" in str(again.hands.messages)
        await again.hands.close()
    run(scenario)


def test_发的话里答应了的事手看得到记下就提醒(tmp_path):
    async def scenario():
        line = "这家店今天不开门。附近好像还有一家面包店，我去地图上找找。"
        rig = Rig(tmp_path, called(("send", {"text": f"「{line}」"}), ("note", {"what": "去地图上找那家面包店", "when": "2026-12-28 09:00"})))
        rig.tool("send", Outcome("发了。", seen=True), sends=True, parameters={"text": ""})
        await rig.hands.accept(Delivery("w1", "", Send("发给他", line), ()))
        await rig.hands.accept(Delivery("w2", "", Want("算个数"), ()))
        await rig.hands.start()
        await settle()
        first = text(rig.fake.requests[0]["messages"][-1])
        assert rig.ran[0][2]["text"] == line  # 整句抄上来的也算原话
        assert line in first and "现在先别办）：\n算个数" in first
        assert ("到点了，去地图上找那家面包店", True) in rig.told()
        note, = rig.hands.ledger.open("note")
        assert f"编号 {note['id']}" in str(rig.hands.messages)
        rig.hands.state["fresh"] = True
        rig.script += [called(("cross", {"note": note["id"]}))]
        await rig.want("去地图上找那家面包店", id="w3")
        assert f"{note['id']} 去地图上找" in str(rig.hands.messages) and not rig.hands.ledger.open("note")
        await rig.hands.close()
    run(scenario)


def test_记事本到点叫她重启也不忘(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, called(("note", {"what": "看雪", "when": "2026-12-28 10:00"})))
        await rig.hands.start()
        await rig.want("十点提醒我看雪")
        await rig.hands.close()
        rig.store.close()

        again = Rig(tmp_path, clock=rig.clock)
        rung = []

        async def alarm():
            rung.append(rig.clock.now())

        again.hands.alarms.append(alarm)
        note = again.hands.ledger.open("note")[0]
        again.hands.ledger.put("note", note | {"inside": "雪化之前去"})
        await again.hands.start()
        await settle()
        await rig.clock.advance(3600)
        await settle()
        assert ("到点了，看雪\n雪化之前去", True) in again.told() and len(rung) == 1
        await again.hands.close()
    run(scenario)


def test_带出私事不发查不了也不发(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, decide=lambda content, questions: {"leak_0": .9 if "搬家" in content[1]["text"] else .1})
        ask = lambda words: check_privacy(rig.models, [{"type": "text", "text": words}], ["他下个月搬家"])
        assert not (await ask("他要搬家啦")).allowed
        assert (await ask("今天下雪了")).allowed
        rig.fake.decide = lambda content, questions: {}
        assert not (await ask("今天下雪了")).allowed
    run(scenario)


def test_拿不准的私事带上文复核(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, decide=lambda content, questions: {"leak_0": .7, "leak_1": .1})
        ask = lambda: check_privacy(rig.models, [{"type": "text", "text": "打八折"}], ["他下个月搬家", "他怕黑"], "小岚：我喜欢你")
        for answer, allowed in (('{"leaked": false}', True), ('{"leaked": true}', False), ("不知道", False)):
            rig.script.append(say(answer))
            assert (await ask()).allowed is allowed
        asked = text(rig.fake.requests[-1]["messages"][-1])
        assert "他下个月搬家" in asked and "他怕黑" not in asked and "小岚：我喜欢你" in asked and asked.endswith("打八折")
    run(scenario)


def test_填错了一直没填对的告诉她换个做法成了就不说(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        rig.tool("send", Outcome("发好了。", seen=True), sends=True, parameters={"where": "", "reply_to": "", "text": ""})
        rig.tool("open", Outcome("点开了。", seen=True))
        await rig.hands.start()
        wrong = ("send", {"where": "qq-1", "reply_to": "小岚那句", "text": "$原话"})
        rig.script += [called(wrong), called(("open", {})), say("再找找。")]
        await rig.want("引用小岚那句", "收下了。")
        assert rig.told() == [("「引用小岚那句」没办成，「收下了。」没发出去。", True)]
        rig.script += [called(wrong), called(("send", {"where": "qq-1", "text": "$原话"}))]
        await rig.want("回小岚", "收下了。", id="w2")
        rig.script += [called(wrong), called(("ask", {"question": "哪一句？"}))]
        await rig.want("再回小岚", "收下了。", id="w3")
        assert [words for words, _ in rig.told()][1:] == ["哪一句？"]
    run(scenario)


def test_群创作按来路限次续办重启和豁免(tmp_path):
    async def scenario():
        def decide(content, questions):
            task = json.loads(content[0]["text"])
            return {key: float(task["交代的事"] != "我自己想画") for key in questions}

        rig = Rig(tmp_path, decide=decide)
        tools = ("drawing__draw", "drawing__edit", "music__compose", "music__sound")
        for name in tools:
            rig.tool(name)
        rig.hands.request_owner = lambda item: item.who == "他"

        async def job(id, tool="music__compose", who="小岚", place=YARD, want="给他画图和写歌"):
            await rig.hands.accept(Delivery(id, "", Want(want), (Given(message(id, "请画图和写歌", place, who)),)))
            request = rig.hands.ledger.get("request", id)
            return rig.hands.queue.add(id, request, tool, {})

        first = await job("first")
        await rig.hands.queue.execute(first)
        await rig.hands.queue.execute(first)
        rig.hands._continue(first | {"after": "再写一首"})
        continued = rig.hands.queue.add("second", rig.hands.ledger.get("request", "first:done"), "music__compose", {})
        await rig.hands.queue.execute(continued)
        pending = await job("third")
        assert len(rig.ran) == 2
        rig.store.close()

        rig = Rig(tmp_path, clock=rig.clock, decide=decide)
        for name in tools:
            rig.tool(name)
        rig.hands.request_owner = lambda item: item.who == "他"
        result = await rig.hands.queue.execute(rig.hands.ledger.get("job", pending["id"]))
        assert result == "这个群刚写过2首，60分钟后能再写。" and not rig.ran
        assert rig.told()[-1] == (result, True)
        await rig.hands.accept(Delivery("both", "", Want("给两个群写歌"), (
            Given(message("a", "请写歌")), Given(message("b", "请写歌", Place("qq-2", "QQ", "群", "茶馆"))))))
        both = rig.hands.queue.add("both", rig.hands.ledger.get("request", "both"), "music__compose", {})
        await rig.hands.queue.execute(both)
        assert both["state"] == "failed" and not rig.ran
        for item in (await job("another", place=Place("discord-2", "Discord", "群", "小院")),
                     await job("owner", who="他"), await job("self", want="我自己想画"),
                     await job("sound", "music__sound")):
            await rig.hands.queue.execute(item)
            assert item["state"] == "done"
        for n in range(config.HAND_GROUP_DRAW[1] + 1):
            item = await job(f"draw{n}", tools[n % 2])
            await rig.hands.queue.execute(item)
        assert item["state"] == "failed" and "5分钟" in item["result"]
        await rig.clock.advance(config.HAND_GROUP_DRAW[0])
        item = await job("draw-later", "drawing__edit")
        await rig.hands.queue.execute(item)
        assert item["state"] == "done"
        await rig.clock.advance(config.HAND_GROUP_MUSIC[0] - config.HAND_GROUP_DRAW[0])
        item = await job("song-later")
        await rig.hands.queue.execute(item)
        assert item["state"] == "done"
        rig.store.close()
    run(scenario)


def test_没写要发的字就发不出去(tmp_path):
    async def scenario():
        rig = Rig(tmp_path, called(("post", {"text": "$原话"})))
        rig.tool("post", parameters={"text": "原话"}, sends=True)
        await rig.hands.start()
        await rig.want("看群里的新消息")
        assert not rig.ran
        await rig.hands.close()
    run(scenario)


def test_说不准的再看一眼就了结不挂在清单上(tmp_path):
    async def scenario():
        rig = Rig(tmp_path)
        rig.hands.register(Tool("browse", "看网页", {}, lambda call, args: asyncio.sleep(0, Outcome("超时了", "uncertain"))))
        looks = [Outcome("又看了一眼，还是拿不准。", "uncertain"), Outcome("发出去了。")]
        posted = []

        async def post(call, args):
            posted.append(call.id)
            return Outcome("发出去没", "uncertain", works=(Work("a.webp", "一只猫"),))

        async def look(call, args):
            return looks.pop(0)
        rig.hands.register(Tool("post", "发出去", {}, post, sends=True, look=look))
        legacy = {"id": "old-browse", "want": "旧超时", "text": "", "tool": "browse", "args": {},
                  "state": "uncertain", "result": "超时", "front": 0, "at": 1.0, "origins": ()}
        rig.hands.ledger.put("job", legacy, True)
        rig.hands.ledger.put("job", legacy | {"id": "old-post", "tool": "post"}, True)  # 早就告诉过她的，也了结
        await rig.hands.start()
        assert not rig.hands.queue.jobs and not rig.told()
        assert not rig.hands.ledger.open("job")
        job_b = rig.hands.queue.add("b1", {"want": "开网页", "text": ""}, "browse", {})
        await rig.hands.queue.execute(job_b)
        assert "b1" not in rig.hands.queue.jobs
        job_p = rig.hands.queue.add("p1", {"want": "发消息", "text": ""}, "post", {})
        before = len(rig.told())
        await rig.hands.queue.execute(job_p)
        assert not rig.hands.queue.jobs and not rig.hands.ledger.open("job")
        assert [t for t, _ in rig.told()[before:]] == ["又看了一眼，还是拿不准。"]
        assert len(rig.hands.ledger.recent("work", 9)) == 1
        # 手断线后再来问同一步，只交回原来的结果，不再看、不再发
        assert "还是拿不准" in await rig.hands.queue.execute(job_p) and len(looks) == 1
        job_q = rig.hands.queue.add("p2", {"want": "再发一条", "text": ""}, "post", {})
        await rig.hands.queue.execute(job_q)
        assert job_q["state"] == "done" and posted == ["p1", "p2"]
        await rig.hands.close()
    run(scenario)


def test_搜索结果同一篇只留一条每条只留相关的一段():
    from dfy.hands.web import WebSearch
    intro = "星见坂是小镇北边的一个地名，以风车和果园闻名，这里有一百多棵苹果树。"
    long = "无关的开头。\n" * 60 + "营业时间是十点到二十点，风车咖啡在一楼。\n" + "无关的结尾。\n" * 60
    rows, _ = WebSearch(None, None, None)._format_results([
        {"title": "星见坂", "url": "https://zh.example.org/a", "summary": intro},
        {"title": "星见坂", "url": "https://zh.example.org/b", "summary": "换了一段别的摘要"},
        {"title": "星见坂（存档）", "url": "https://web.example.org/c", "summary": "存档　" + intro},
        {"title": "风车咖啡", "url": "https://example.com/d", "summary": long},
    ], "风车咖啡 营业时间")
    assert [r.split("\n")[0] for r in rows] == ["1. 星见坂", "2. 风车咖啡"]
    assert "营业时间是十点到二十点，风车咖啡在一楼" in rows[1] and len(rows[1]) < 260


def test_deepseek网页搜索识图与抓正文走私事检查并记账(tmp_path):
    from io import BytesIO
    from PIL import Image
    from dfy.hands.privacy import Permission
    from dfy.hands.web import WebSearch
    from dfy.hands.work import Call
    from dfy.seeing.pictures import Pictures
    from dfy.things import Arrived

    async def scenario():
        sent_bodies, recorded = [], []
        png = BytesIO()
        Image.new("RGB", (32, 32), "orange").save(png, "PNG")
        png_bytes = png.getvalue()

        def handler(request):
            url = str(request.url)
            if url == config.DEEPSEEK_SEARCH_URL:
                body = json.loads(request.content)
                sent_bodies.append(body)
                if body["type"] == "text":
                    return httpx.Response(200, json={"type": "text", "results": [{
                        "title": "小镇天文台公告", "url": "https://example.com/sky",
                        "site_name": "Example", "date": "2026-12-31T04:00:00+08:00", "summary": "今晚开放到十点",
                    }]})
                return httpx.Response(200, json={"type": body["type"], "results": [{
                    "title": "雪地小狐狸原图", "url": "https://example.com/fox",
                    "image": {"thumbnail_url": "https://images.deepseek.com/thumb/1.png",
                              "originurl": "https://example.com/fox.png", "image_alt": "雪地狐狸"},
                    "summary": "画师页面",
                }]})
            if url == config.DEEPSEEK_FETCH_URL:
                return httpx.Response(200, json={"title": "声明全文", "content": "正文第一段"})
            if url == "https://images.deepseek.com/thumb/1.png":
                return httpx.Response(200, content=png_bytes)
            raise AssertionError(url)

        rig = Rig(tmp_path)
        rig.models.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        rig.models.record = recorded.append
        pics = Pictures(rig.store, tmp_path / "files", rig.clock)
        (tmp_path / "files").mkdir(exist_ok=True)
        pic_file = pics.add(png_bytes)

        async def private(text, images=()):
            if "私密" in text:
                return Permission(False, "里面带出了他的私事")
            return Permission(True)

        ws = WebSearch(rig.models, rig.clock, private, pics)
        tools = {t.name: t for t in ws.tools()}
        call = Call("c1", "搜", "", {"m1": Arrived("m1", "m1", YARD, "小岚", 0, 0, "这是啥", (pic_file,))}, {})

        # 1. 文本搜索 + 私事拦截
        blocked = await tools["web_search"].run(call, {"query": "私密住址"})
        assert blocked.state == "failed" and blocked.text == "没去搜「私密住址」，里面带出了他的私事。"
        res = await tools["web_search"].run(call, {"query": "star party", "count": 3})
        assert res.state == "done" and res.outside and "小镇天文台公告" in res.text
        assert sent_bodies[-1] == {"type": "text", "query": "star party", "count": 3}

        # 2. 以文搜图 + 缩略图下载
        t2i = await tools["web_image_search"].run(call, {"query": "雪地狐狸"})
        assert t2i.state == "done" and t2i.outside and len(t2i.images) == 1 and "雪地小狐狸原图" in t2i.text
        assert sent_bodies[-1]["type"] == "text_to_image"

        # 3. 以图搜图（从消息 source 取图转 base64）
        i2i = await tools["web_image_search"].run(call, {"source": "m1", "query": "画师"})
        assert i2i.state == "done" and sent_bodies[-1]["type"] == "image_to_image"
        assert "base64" in sent_bodies[-1]["image"] and sent_bodies[-1]["query"] == "画师"

        # 4. 抓网页正文 + 拒绝内网地址
        local_err = await tools["web_fetch"].run(call, {"url": "http://127.0.0.1:8083/"})
        assert local_err.state == "failed"
        fetched = await tools["web_fetch"].run(call, {"url": "https://example.com/sky"})
        assert fetched.state == "done" and fetched.outside and "正文第一段" in fetched.text

        assert [r["purpose"] for r in recorded] == ["网页搜索", "以文搜图", "以图搜图", "抓网页"]
        assert all(r["ok"] and r["cost"] == config.SEARCH_PRICE_USD for r in recorded)
        await rig.models.http.aclose()
        rig.store.close()
    run(scenario)
