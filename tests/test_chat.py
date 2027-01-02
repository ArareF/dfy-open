"""QQ、Discord：假协议端、假模型、假钟，只走聊天这条路。"""
import asyncio
import base64
import json
from contextlib import asynccontextmanager
from copy import copy
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace as NS

import discord
import httpx
import pytest
from PIL import Image

from dfy import config
from dfy.chat import Chat
from dfy.chat.discord import Discord
from dfy.chat.qq import QQ
from dfy.clock import FakeClock
from dfy.fake import KEYS, Fake, act, called, say
from dfy.hands import Call, Hands, check_privacy
from dfy.things import Delivery, Place, Refused, Sleep, Type, Unavailable
from dfy.seeing import Seeing
from dfy.wiring import Wiring


async def settle():
    for _ in range(50):
        await asyncio.sleep(0)


def picture():
    out = BytesIO()
    Image.new("RGB", (8, 8), "pink").save(out, "PNG")
    return out.getvalue()


def qq_message(id, text="下雪了", group=True, user=7, at=1000):
    return {"post_type": "message", "message_type": "group" if group else "private", "message_id": id,
            "group_id": 20, "user_id": user, "time": at, "sender": {"nickname": "小岚", "card": ""},
            "message": [{"type": "text", "data": {"text": text}}]}


class Socket:
    def __init__(self):
        self.queue, self.calls, self.history, self.fail = asyncio.Queue(), [], [], {}
        self.number = 100
        self.responses = {
            "fetch_ptt_text": {"text": "おかえり"},
            "get_record": {"file": "https://gchat.qpic.cn/voice.silk", "url": "https://gchat.qpic.cn/voice.silk",
                           "file_size": "5", "file_name": "voice.silk", "out_format": "wav",
                           "base64": base64.b64encode(b"wav").decode()},
            "get_forward_msg": {"messages": [{"sender": {"nickname": "小禾"}, "message_id": 0,
                "message": [{"type": "text", "data": {"text": "雪很厚"}}]}]},
        }

    def __aiter__(self):
        return self

    async def __anext__(self):
        value = await self.queue.get()
        if value is None:
            raise StopAsyncIteration
        return json.dumps(value)

    async def send(self, raw):
        packet = json.loads(raw)
        self.calls.append(packet)
        action = packet["action"]
        if action in self.fail:
            await self.queue.put({"echo": packet["echo"], "status": "failed", "retcode": 1, "message": self.fail[action]})
            return
        self.number += 1
        data = {"get_login_info": {"user_id": 900}, "get_status": {"online": True},
                "get_group_info": {"group_name": "小院"}, "get_group_member_info": {"nickname": "阿澄", "card": ""},
                "get_msg": {"user_id": 900, "time": 900, "message": [{"type": "text", "data": {"text": "我先说的"}}]},
                "get_stranger_info": {"nickname": "小禾"}, "get_group_msg_history": {"messages": self.history},
                "get_friend_msg_history": {"messages": [qq_message(50, "我说过的", group=False, user=900)]}} | self.responses
        await self.queue.put({"echo": packet["echo"], "status": "ok", "retcode": 0,
                              "data": data.get(action, {"message_id": self.number} if action.startswith("send_") else None)})

    async def close(self):
        await self.queue.put(None)


class Channel:
    def __init__(self, client, id, group=False):
        self.client, self.id = client, id
        self.guild = NS(name="茶馆") if group else None
        self.type = discord.ChannelType.text if group else discord.ChannelType.private
        self.name, self.recipient = "闲聊", NS(id=7, display_name="小岚")
        self.sent, self.deleted, self.reactions, self.past, self.threads = [], [], [], [], []
        self.typing_count = 0

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))
        return NS(id=100 + len(self.sent))

    async def typing(self):
        self.typing_count += 1

    def get_partial_message(self, id):
        async def delete():
            self.deleted.append(id)
        async def react(text):
            self.reactions.append((id, text))
        return NS(id=id, delete=delete, add_reaction=react)

    async def history(self, **kwargs):
        messages = [m for m in self.past if kwargs["after"] < m.created_at < kwargs["before"]]
        for message in sorted(messages, key=lambda m: m.created_at, reverse=not kwargs["oldest_first"])[:kwargs["limit"]]:
            yield message

    async def fetch_message(self, id):
        for message in self.past:
            if message.id == id:
                return message
        raise discord.NotFound(NS(status=404, reason="Not Found"), {})

    async def create_thread(self, **kwargs):
        thread = Channel(self.client, 40, True)
        thread.name = kwargs["name"]
        self.client.channels[40] = thread
        self.threads.append(kwargs)
        return thread


class Client:
    def __init__(self):
        self.user = NS(id=900)
        self.channels = {id: Channel(self, id, group) for id, group in ((30, False), (31, True))}
        self.events, self.presence = {}, []
        self.is_ready = lambda: True

    def event(self, callback):
        self.events[callback.__name__] = callback

    async def fetch_channel(self, id):
        return self.channels[id]

    async def fetch_user(self, id):
        async def dm():
            return self.channels[30]
        return NS(id=id, display_name="小岚", create_dm=dm, display_avatar=NS(url="https://cdn.discordapp.com/avatar.png"))

    async def change_presence(self, **kwargs):
        self.presence.append(kwargs)

    async def close(self):
        pass


def dc_message(client, id, text="到家了", channel=30, author=7, attachments=()):
    room = client.channels[channel]
    if not room.guild:
        room = copy(room)
        room.recipient = None  # 真的私聊消息刚到时，不带对方是谁
    return NS(id=id, author=NS(id=author, display_name="小岚"), channel=room, guild=room.guild,
              clean_content=text, content=text, created_at=datetime.fromtimestamp(1000 + id, timezone.utc),
              mentions=[], mention_everyone=False, reference=None, attachments=attachments,
              message_snapshots=[], stickers=[], embeds=[])


class Rig:
    def __init__(self, root):
        self.clock = FakeClock(2000)
        self.private_calls, self.notes, self.heard = [], [], []
        self.fake = Fake(self.think, lambda content, questions: {
            key: float("秘密" in str(content[1:])) if key.startswith("leak") else 0 for key in questions})
        (root / "soul").mkdir()
        self.app = Wiring(root, root / "soul", self.clock, KEYS, {}, lambda: 86400, None, self.fake.transport)
        self.hands = Hands(self.app.store, self.clock, self.app.models, None)
        self.see = Seeing(self.app.store, self.clock, self.app.models, self.app.files, lambda: .6)
        self.see.connect(self.app, self.hands)
        self.hands.connect(self.app)
        self.http = httpx.MockTransport(lambda request: httpx.Response(200, content=
            picture() if request.url.path.endswith(".png") else b"sound"))
        self.chat = Chat(self.app.store, self.clock, self.see.pictures, self.private, self.hear, self.voice,
                         self.pack, self.hands.tell, self.note, {}, self.http)
        self.socket, self.client = Socket(), Client()
        self.qq = QQ(self.chat, "ws://fake", "", "7")
        self.dc = Discord(self.chat, "fake", "7", self.client)
        self.chat.add(self.qq)
        self.chat.add(self.dc)
        self.chat.connect(self.app, self.see, self.hands)
        self.chat.room(Place("qq:private:7", "QQ", "私聊", "小岚"), 7, 7)
        self.chat.room(Place("qq:group:20", "QQ", "群", "小院"), 20)
        self.dc.room(self.client.channels[30])
        self.dc.room(self.client.channels[31])

    async def think(self, messages):
        return act()

    async def private(self, text, images=(), before=""):
        self.private_calls.append((text, images))
        return await check_privacy(self.app.models, [{"type": "text", "text": text},
            *({"type": "image", "file": f} for f in images)], ["他的秘密"])

    async def hear(self, data):
        self.heard.append(data)
        return "おかえり", "轻轻地说"

    async def voice(self, text, tone):
        return b"spoken"

    async def pack(self, data):
        return b"opus:" + data

    async def note(self, text):
        self.notes.append(text)

    async def start(self):
        await self.app.start()
        self.qq.ws, self.qq.online, self.qq.self_id = self.socket, True, "900"
        self.readers = [asyncio.create_task(self.qq.read()), asyncio.create_task(self.qq.consume())]

    async def finish(self, task):
        for _ in range(100):
            await settle()
            if task.done():
                return await task
            await self.clock.advance(10)
        raise AssertionError("假钟走完还没结束")

    async def stop(self):
        for task in self.readers:
            task.cancel()
        await asyncio.gather(*self.readers, return_exceptions=True)
        await self.chat.close()
        await self.see.close()
        await self.app.close()


def test_qq收多种消息同一条只存一次(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        event = qq_message(1)
        event["message"] += [
            {"type": "face", "data": {"id": 4}}, {"type": "at", "data": {"qq": "900"}},
            {"type": "reply", "data": {"id": "8"}}, {"type": "image", "data": {"url": "https://multimedia.nt.qq.com.cn/a.png"}},
            {"type": "record", "data": {"file": "voice.silk", "url": "https://gchat.qpic.cn/voice.silk"}},
            {"type": "file", "data": {"url": "https://gchat.qpic.cn/a.txt", "file": "笔记.txt"}},
            {"type": "forward", "data": {"id": "f1"}}]
        await r.socket.queue.put(event)
        await r.socket.queue.put(event)
        await settle()
        item, = r.app.store.items(("qq:group:20/1",))
        assert item.directed and item.reply_to == "qq:group:20/8"
        assert "[得意]@我" in item.text and "おかえり" in item.text and "小禾：雪很厚" in item.text
        assert "おかえり" in item.speech and "雪很厚" in item.speech and "笔记.txt" not in item.speech and "[得意]" not in item.speech
        assert len(item.images) == 1 and item.images[0].endswith(".webp")
        assert len(r.chat.media.attachments(item.id)) == 2 and not r.heard
        voice = r.chat.media.attachments(item.id)[0][1]
        assert voice.read_bytes() == b"opus:wav"
        r.see.show(item.place.id)
        seen = await r.app.select()
        rendered = await r.app.render(seen, r.clock.now(), 0, 0)
        assert "雪很厚" in str(rendered) and "qq:group" not in str(rendered)
        r.socket.responses["get_msg"] = {"message": [{"type": "video", "data": {
            "file": "clip.mp4", "url": "https://gchat.qpic.cn/clip.mp4"}}]}
        assert await r.qq.media_bytes(item.place.id, "video", {"file": "clip.mp4"}, 1) == b"sound"
        assert not any(p["action"] == "get_file" for p in r.socket.calls)
        await r.stop()
    asyncio.run(scenario())


def test_discord收附件回复转发撤回自己说的也留着(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        item = dc_message(r.client, 1, "@小岚 看这里", channel=31, attachments=[
            NS(content_type="image/png", url="https://cdn.discordapp.com/a.png", filename="照片.png"),
            NS(content_type="audio/ogg", url="https://cdn.discordapp.com/a.ogg", filename="语音.ogg")])
        item.mentions = [r.client.user]
        item.reference = NS(message_id=6)
        await r.dc.on_message(item)
        await r.dc.on_message(item)
        await r.dc.on_message(dc_message(r.client, 2, "我在呢", author=900))
        mine, = r.app.store.page("discord:30", "", 20)
        assert mine.who == "我" and mine.mark == "seen"
        item, = r.app.store.page("discord:31", "", 20)
        assert item.directed and item.reply_to == "discord:31/6" and len(item.images) == 1
        assert item.speech == "@小岚 看这里" and "（一段语音）" in item.text
        await r.chat.prepare([item])  # 点开了才听
        item, = r.app.store.items((item.id,))
        assert item.speech == "@小岚 看这里\nおかえり" and "轻轻地说" not in item.speech
        assert "おかえり" in item.text
        forwarded = dc_message(r.client, 3)
        forwarded.message_snapshots = [NS(content="小禾说雪停了", attachments=[])]
        await r.dc.on_message(forwarded)
        await r.dc.on_raw_message_delete(NS(channel_id=31, message_id=1))
        assert r.app.store.page("discord:31", "", 20)[-1].text == "撤回了一条消息。"
        assert "小禾说雪停了" in r.app.store.page("discord:30", "", 20)[-1].text
        await r.qq.message(qq_message(8, group=False, at=900))
        assert r.chat.latest == "discord:30"
        await r.stop()
    asyncio.run(scenario())


def test_专注打字原字保留表情在后重交不重发(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        r.see.focus("discord:30", "Discord 私聊 小岚")
        delivery = Delivery("typing1", "s", Type("Discord 私聊 小岚", "  到[得意]家了。\n好冷！"), ())
        await r.see.typing.accept(delivery)
        await r.finish(next(iter(r.see.typing.tasks.values())))
        sent = r.client.channels[30].sent
        assert "".join(text for text, _ in sent if text is not None) == "到家了。好冷！"
        assert "file" in sent[-1][1] and r.client.channels[30].typing_count
        await r.see.typing.accept(delivery)
        await settle()
        assert len(sent) == 3
        await r.see.typing.accept(Delivery("bad", "s", Type("Discord 群 别处", "不要发"), ()))
        assert len(sent) == 3 and not r.private_calls
        await r.stop()
    asyncio.run(scenario())


def test_出口查群和别人私聊本人免查附件查不了不发(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        await r.chat.allow("discord:30", "秘密")
        assert not r.private_calls
        with pytest.raises(Refused):
            await r.chat.words("discord:31", "天气好\n秘密", "b")
        r.private_calls.pop()
        withheld = await r.chat.send_words(Call("w", "", "秘密", {}, {}), {"where": "discord:31", "text": "秘密"})
        assert withheld.state == "failed" and withheld.urgent  # 马上告诉她，好换个说法
        other = r.client.channels[32] = Channel(r.client, 32)
        other.recipient = NS(id=8, display_name="小禾")
        r.dc.room(other)
        with pytest.raises(Refused):
            await r.chat.words("discord:32", "秘密", "c")
        seen = []
        judge = r.fake.decide
        r.fake.decide = lambda content, questions: (seen.append([p["type"] for p in content]), judge(content, questions))[1]
        shot = r.app.files / "图.png"
        shot.write_bytes(picture())
        await r.chat.send_one("discord:31", "image", shot, "e", "e")
        assert "image" in seen[0]  # 模型真看到了图
        r.client.channels[31].sent.clear()
        r.private_calls.pop()
        file = r.app.files / "资料.bin"
        file.write_bytes(b"\xff\x00")
        with pytest.raises(Refused):
            await r.chat.send_one("discord:31", "file", file, "d", "d")
        assert not r.client.channels[31].sent and not other.sent
        assert len(r.private_calls) == 2
        await r.stop()
    asyncio.run(scenario())


def test_手回复并at跨平台转发整段撤回(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        await r.qq.message(qq_message(1))
        item, = r.app.store.page("qq:group:20", "", 20)
        call = Call("reply", "回小岚", "", {item.id: item}, {})
        # 私事模型只看要发的内容，不把测试用的私事列表判成泄漏。
        r.fake.decide = lambda content, questions: {key: 0 for key in questions}
        got = await r.finish(asyncio.create_task(r.chat.send_words(call, {
            "where": item.place.id, "reply_to": item.id, "text": "@小岚 好呀\n我来了", "at": {"小岚": "7"}})))
        assert got.state == "done"
        sent = [p for p in r.socket.calls if p["action"] == "send_group_msg"]
        assert sent[0]["params"]["message"][:2] == [
            {"type": "reply", "data": {"id": "1"}}, {"type": "at", "data": {"qq": "7"}}]
        assert len(sent) == 2
        got = await r.chat.retract(call, {"where": item.place.id, "batch": call.id})
        assert got.text == "撤回了。"
        assert "（撤回了）" in (await r.chat.recent_sent(call, {"where": item.place.id})).note
        assert (await r.chat.look(Call("还没轮到", "", "", {}, {}), {"where": item.place.id})).text == "刚才那段没发出去。"
        assert len([p for p in r.socket.calls if p["action"] == "delete_msg"]) == 2
        got = await r.finish(asyncio.create_task(r.chat.forward(Call("forward", "转给他", "", {item.id: item}, {}),
                                                              {"where": "discord:30", "source": item.id})))
        assert got.state == "done" and "QQ 群 小院，小岚：下雪了" == r.client.channels[30].sent[0][0]
        await r.stop()
    asyncio.run(scenario())


def test_未知回执不重发补看也不冒充成功(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        channel = r.client.channels[30]
        async def lost(content=None, **kwargs):
            channel.sent.append((content, kwargs))
            raise OSError("连接断了")
        channel.send = lost
        call = Call("lost", "说一句", "", {}, {})
        first = await r.finish(asyncio.create_task(r.chat.send_words(call, {"where": "discord:30", "text": "在吗"})))
        second = await r.finish(asyncio.create_task(r.chat.send_words(call, {"where": "discord:30", "text": "在吗"})))
        assert first.state == "uncertain" and second.state == "failed" and len(channel.sent) == 1
        assert (await r.chat.look(call, {"where": "discord:30"})).state == "uncertain"
        await r.stop()
    asyncio.run(scenario())


def test_窗口填错了照实说没做成(tmp_path, capsys):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        request = {"id": "q", "want": "说一句「在呢」", "text": ""}
        for state in ("queued", "uncertain"):
            job = r.hands.queue.add(f"q:{state}", request, "chat_voice", {"where": "face", "text": "在呢"})
            job["state"] = state
            assert await r.hands.queue.execute(job) == "没找到这个窗口，先看看聊天窗口。"
            assert job["state"] == "failed" and job["id"] not in r.hands.queue.jobs
        assert "Traceback" not in capsys.readouterr().err
        await r.stop()
    asyncio.run(scenario())


def test_qq断线补收保留原时间冻结后停止(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        await r.qq.message(qq_message(1, at=1000))
        for task in r.readers:
            task.cancel()
        await asyncio.gather(*r.readers, return_exceptions=True)
        first, second = Socket(), Socket()
        second.history = [qq_message(9, "上礼拜说的", at=900), qq_message(1, at=1000), qq_message(2, "刚才说的", at=1100)]
        connections = iter([first, second])
        @asynccontextmanager
        async def dial(*args, **kwargs):
            yield next(connections)
        r.qq.dial, r.qq.online = dial, False
        runner = asyncio.create_task(r.qq.run())
        r.chat.tasks.append(runner)
        await settle()
        await first.close()
        await settle()
        assert "QQ" not in r.chat.asks
        await r.clock.advance(config.RETRY_FIRST)
        await settle()
        items = r.app.store.page("qq:group:20", "", 20)
        assert len(items) == 2 and items[-1].started == 1100 and "QQ" not in r.chat.asks
        assert [(i.who, i.text) for i in r.app.store.page("qq:private:7", "", 20)] == [("我", "我说过的")]
        second.fail["send_private_msg"] = "账号冻结"
        with pytest.raises(Refused):
            await r.chat.send_one("qq:private:7", "text", "你好", "frozen", "frozen")
        before = len(second.calls)
        with pytest.raises(Refused):
            await r.chat.send_one("qq:private:7", "text", "你好", "other", "other")
        with pytest.raises(Refused):
            await r.qq.reaction("qq:group:20", "1", "❤")
        assert len(second.calls) == before and r.qq.frozen and "冻结" in r.chat.asks["QQ"]
        assert len(r.notes) == 1
        await r.stop()
    asyncio.run(scenario())


def test_discord补收与额外工具走私事出口(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        r.fake.decide = lambda content, questions: {key: 0 for key in questions}
        r.client.channels[30].past = [dc_message(r.client, 1)]
        r.client.is_ready = lambda: False
        gone = asyncio.create_task(r.dc.on_disconnect())
        await settle()
        assert "Discord" not in r.chat.asks
        await r.clock.advance(60)
        await gone
        assert "Discord" in r.chat.asks
        await r.dc.on_ready()
        await r.dc.on_resumed()
        assert len(r.app.store.page("discord:30", "", 20)) == 1 and "Discord" not in r.chat.asks
        call = Call("tools", "投票", "", {}, {})
        await r.dc.poll(call, {"where": "discord:31", "question": "喝什么", "answers": ["茶", "牛奶"]})
        await r.dc.thread(call, {"where": "discord:31", "name": "聊电影"})
        await r.dc.status(call, {"state": "看雪"})
        await r.dc.reaction("discord:30", "1", "❤")
        assert len(r.private_calls) == 3 and r.client.channels[31].sent[0][1]["poll"].question == "喝什么"
        assert r.client.channels[31].threads and "discord:40" in r.chat.rooms
        assert r.client.channels[30].reactions == [(1, "❤")]
        assert r.client.presence
        await r.stop()
    asyncio.run(scenario())


def test_同窗口排队不同窗口并行免打扰仍保留原话(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        request = {"want": "说话", "text": ""}
        q = r.hands.queue
        for id, where, text in (("a", "discord:30", "甲" * 50), ("b", "discord:30", "乙"), ("c", "qq:private:7", "丙")):
            q.add(id, request, "chat_send", {"where": where, "text": text})
        q.pump()
        assert set(q.tasks) == {"a", "c"}
        await settle()
        await r.clock.advance(1)
        await settle()
        assert any(p["action"] == "send_private_msg" for p in r.socket.calls)
        assert not r.client.channels[30].sent
        await r.finish(q.tasks["a"])
        await settle()
        if "b" in q.tasks:
            await r.finish(q.tasks["b"])
        assert [text for text, _ in r.client.channels[30].sent] == ["甲" * 50, "乙"]
        call = Call("mute", "", "", {}, {})
        assert (await r.chat.mute(call, {"where": "qq:private:7", "on": True})).state == "failed"
        assert (await r.chat.mute(call, {"where": "qq:group:20", "on": "false"})).state == "failed"
        assert "没有群" in (await r.chat.windows(call, {"muted_only": True})).text
        await r.hands._act({"id": "mute", "want": "给小院开免打扰", "text": ""}, "on", "chat_mute",
                           {"where": "qq:group:20", "on": True})
        assert "QQ 群 小院 · 免打扰" in (await r.chat.windows(call, {})).note
        await r.hands._act({"id": "list", "want": "哪些群开着免打扰", "text": ""}, "list", "chat_windows",
                           {"muted_only": True})
        assert any(i.text == "开着免打扰的群有QQ 群 小院。" and i.directed for i in r.app.store.pending())
        await r.qq.message(qq_message(1))
        assert not any(g.item.place.id == "qq:group:20" for g in await r.app.select())
        assert r.app.store.page("qq:group:20", "", 20)[0].mark == "unseen"
        ping = qq_message(2, "在吗")
        ping["message"].append({"type": "at", "data": {"qq": "900"}})
        await r.qq.message(ping)
        assert [g.item.source_id for g in await r.app.select() if g.item.place.id == "qq:group:20"] == ["2"]
        r.see.show("qq:group:20")
        assert any(g.item.text == "下雪了" for g in await r.app.select())
        await r.hands._act({"id": "restore", "want": "恢复小院的提醒", "text": ""}, "off", "chat_mute",
                           {"where": "qq:group:20", "on": False})
        assert r.app.store.get("muted", None) == []
        await q.close()
        await r.stop()
    asyncio.run(scenario())


def test_附件清理语音复用与world按配置装配(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        _, images, _ = await r.chat.media.receive("original", "image", picture())
        await r.chat.media.receive("original", "voice", b"sound")
        file = r.chat.media.attachments("original")[0][1]
        assert file.suffix == ".opus" and file.read_bytes() == b"opus:sound"
        voice = await r.chat.send_voice(Call("job:voice", "说话", "", {}, {}), {"where": "discord:30", "text": "おかえり"})
        assert voice.state == "done" and not list(r.app.files.glob("job*"))
        r.see.pictures.keep(images[0], "喜欢")
        await r.clock.advance(config.PICTURE_SECONDS + 1)
        await r.chat.clean()
        assert not file.exists() and (r.app.files / images[0]).exists()
        from dfy.world import World
        root = tmp_path / "world"
        (root / "soul").mkdir(parents=True)
        world = World(root, KEYS | {"HIS_NAME": "小岚", "VOICE_URL": "http://fake"}, r.clock,
                      transport=r.fake.transport, voice=r.voice)
        assert world.chat.adapters == {}
        assert "qq_window" not in world.hands.tools and "qq_add" not in world.hands.tools
        await world.start()
        await world.close()
        configured_root = tmp_path / "configured"
        (configured_root / "soul").mkdir(parents=True)
        configured = World(configured_root, KEYS | {"HIS_NAME": "小岚", "VOICE_URL": "http://fake",
            "QQ_WS_URL": "ws://fake", "QQ_WINDOW_URL": "http://fake-window", "QQ_USER_ID": "7",
            "DISCORD_TOKEN": "fake", "DISCORD_USER_ID": "7"},
            r.clock, transport=r.fake.transport, voice=r.voice)
        assert set(configured.seeing.typing.senders) == {"QQ", "Discord"}
        assert configured.chat.his("qq:private:7")
        assert configured.exit is None and {"qq_window", "qq_add"} <= configured.hands.tools.keys()
        configured.chat.start = lambda: None
        await configured.start()
        await configured.close()
        await r.stop()
    asyncio.run(scenario())


def test_先问过他的他点头了才做(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        r.hands.his = lambda item: item.place.id in r.chat.mine() and item.who != "我"
        await r.socket.queue.put({"post_type": "request", "request_type": "friend", "user_id": 8, "flag": "f", "comment": "我是小禾"})
        await settle()
        id, = r.app.store.get("qq_requests", {})
        await r.qq.message(qq_message(1, "可以加", group=False))
        await r.qq.message(qq_message(2, "可以加"))
        request = {"id": "q", "want": "加小禾", "text": ""}

        async def act_(n, **more):
            return await r.hands._act(request, n, "qq_answer", {"request": id, "yes": True} | more)
        assert "先问过他" in await act_("1") and "先问过他" in await act_("2", approved="qq:group:20/2")
        assert (await act_("3", approved="qq:private:7/1")).startswith("答应了：")
        done = [p["params"] for p in r.socket.calls if p["action"] == "set_friend_add_request"]
        assert done == [{"flag": "f", "approve": True}] and not r.app.store.get("qq_requests", {})
        await r.qq.event({"post_type": "request", "request_type": "group", "sub_type": "invite", "user_id": 8, "flag": "invite"})
        id, = r.app.store.get("qq_requests", {})
        await act_("4", approved="qq:private:7/1")
        assert r.socket.calls[-1]["params"] == {"flag": "invite", "sub_type": "invite", "approve": True}
        await r.stop()
    asyncio.run(scenario())


def test_qq官方转字补收失败与聊天语音仔细听(tmp_path, monkeypatch):
    async def same(audio):
        return audio

    async def scenario():
        monkeypatch.setattr("dfy.face.senses.mp3", same)
        from dfy.world import World
        r = Rig(tmp_path)
        await r.start()
        root = tmp_path / "world"
        (root / "soul").mkdir(parents=True)
        world = World(root, KEYS | {"HIS_NAME": "小岚", "VOICE_URL": "http://fake", "QQ_WS_URL": "ws://fake",
            "QQ_WINDOW_URL": "http://fake-window", "QQ_USER_ID": "7"}, r.clock, r.fake.transport, r.voice)
        world.chat.start = lambda: None
        await world.start()
        world.chat.media.pack, world.chat.media.hear = r.pack, r.hear
        qq = world.chat.adapters["QQ"]
        qq.ws, qq.online, qq.self_id = r.socket, True, "900"
        reader = asyncio.create_task(qq.read())
        # 共用假协议端时只留这一个读回执的。
        for task in r.readers:
            task.cancel()
        await asyncio.gather(*r.readers, return_exceptions=True)
        record = {"type": "record", "data": {"file": "voice.silk", "url": "https://gchat.qpic.cn/voice.silk"}}
        await qq.message(qq_message(-1) | {"message": [record]})
        r.socket.history = [qq_message(-2) | {"message": [record]}]
        r.socket.fail["fetch_ptt_text"] = "转写失败"
        await qq.history("qq:group:20")
        r.socket.fail.clear()
        r.socket.responses["fetch_ptt_text"] = {"text": ""}
        await qq.message(qq_message(-3) | {"message": [record]})
        r.socket.responses["get_forward_msg"] = {"messages": [{"sender": {"nickname": "小禾"}, "message_id": 888,
            "message": [record, {"type": "forward", "data": {"id": "nested"}}]}]}
        await qq.message(qq_message(-4) | {"message": [{"type": "forward", "data": {"id": "outer"}}]})
        items = world.store.items([f"qq:group:20/{n}" for n in (-1, -2, -3, -4)])
        assert items[0].text == "（语音）おかえり"
        assert [i.text for i in items[1:3]] == ["（一段语音）"] * 2
        assert items[3].text.count("（一段语音）") == 2
        assert not r.heard
        transcribed = [p["params"]["message_id"] for p in r.socket.calls if p["action"] == "fetch_ptt_text"]
        assert transcribed == [-1, -2, -3]
        assert all(p["params"] == {"file": "voice.silk", "out_format": "wav"}
                   for p in r.socket.calls if p["action"] == "get_record")
        assert all(file.read_bytes() == b"opus:wav" for item in items for file in world.recordings(item.id))

        await world.chat.media.http.aclose()
        world.chat.media.http = httpx.AsyncClient(transport=r.http)
        dc = Discord(world.chat, "fake", "7", r.client)
        world.chat.add(dc)
        # QQ 没转出字的，点开时才让耳朵听；听过的不再听
        await world.chat.prepare(items)
        assert len(r.heard) == 4
        items = world.store.items([i.id for i in items])
        assert items[0].text == "（语音）おかえり" and items[1].text == "（耳朵听到：轻轻地说）おかえり"
        assert items[1].speech == "おかえり" and items[3].text.count("耳朵听到") == 2
        await world.chat.prepare(items)
        assert len(r.heard) == 4
        r.heard.clear()
        attachment = NS(content_type="audio/ogg", url="https://cdn.discordapp.com/voice.ogg", filename="voice.ogg")
        message = dc_message(r.client, 5, attachments=[attachment])
        message.message_snapshots = [NS(content="转来的", attachments=[attachment])]
        await dc.on_message(message)
        items += world.store.items(["discord:30/5"])
        assert not r.heard
        world.seeing.show("discord:30")
        given = await world.seeing.select()
        assert len(r.heard) == 2
        assert next(g.item for g in given if g.item.id == "discord:30/5").text.count("耳朵听到") == 2
        async def listen(messages):
            return say("00:00，小禾说：欢迎回来。")
        r.fake.think = listen
        for item in items:
            before = len(r.fake.requests)
            result = await world.hands.tools["listen_again"].run(Call("", "再听听", "", {item.id: item}, {}),
                                                               {"source": item.id, "what": "说了什么"})
            requests = r.fake.requests[before:]
            assert len(requests) == len(world.recordings(item.id))
            assert all(req["model"] == config.HELIUM["id"] and any(
                item.text in part["text"] for msg in req["messages"] for part in msg["content"] if part["type"] == "text")
                for req in requests)
            assert "欢迎回来" in result.text
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        await world.close()
        await r.stop()
    asyncio.run(scenario())


def test_discord打开才听原文缓存重看和新消息(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        attachment = NS(content_type="audio/ogg", url="https://cdn.discordapp.com/a.ogg", filename="a.ogg")
        message = dc_message(r.client, 70, "听这段", channel=31, author=8, attachments=[attachment])
        await r.dc.on_message(message)
        notices = await r.see.select()
        assert not r.heard and all(g.mode == "notice" for g in notices)
        assert r.app.store.items(["discord:31/70"])[0].text == "听这段（一段语音）"
        r.see.show("discord:31")
        shown = await r.see.select()
        assert len(r.heard) == 1 and "耳朵听到：轻轻地说" in shown[0].item.text
        assert shown[0].item.checked
        await r.see.select()
        # 换一个 Media 实例，结果仍在库里，声音也还在。
        from dfy.chat.media import Media
        await r.chat.media.close()
        r.chat.media = Media(r.app.store, r.clock, r.see.pictures, r.hear, r.pack, r.http)
        await r.see.select()
        assert len(r.heard) == 1
        await r.dc.on_message(dc_message(r.client, 71, channel=31, author=8, attachments=[attachment]))
        assert len(r.heard) == 1
        await r.see.select()
        assert len(r.heard) == 2
        await r.dc.on_message(dc_message(r.client, 72, "同名的人", channel=31, author=7))
        a, b = r.app.store.items(["discord:31/71", "discord:31/72"])
        assert a.who == b.who and not r.chat.is_his(a) and r.chat.is_his(b)
        await r.stop()
    asyncio.run(scenario())


def test_睡醒恢复状态离线和重连按当时睡意(tmp_path):
    async def scenario():
        from dfy.body import Body
        r = Rig(tmp_path)
        await r.start()
        async def tidy():
            pass
        body = Body(r.app.store, r.clock, lambda: None, tidy, lambda: 1, r.app.store.pending, r.app.heart.poke)
        body.sleep_changed.append(r.chat.sleep)
        call = Call("", "", "", {}, {})
        await r.dc.status(call, {"state": "看雪"})
        await r.qq.change_status(call, {"state": "睡觉"})
        await body.sleep(Delivery("sleep", "", Sleep(), ()))
        assert r.client.presence[-1]["status"] == discord.Status.idle
        assert r.client.presence[-1]["activity"].name == "睡觉中"
        await body.wake("醒了")
        assert r.client.presence[-1]["activity"].name == "看雪"
        assert r.client.presence[-1]["status"] == discord.Status.online
        assert r.socket.calls[-1]["params"] == config.CHAT_QQ_STATUS["睡觉"]
        await r.qq.change_status(call, {"state": "在线"})
        r.qq.online = False
        r.client.is_ready = lambda: False
        before = (len(r.socket.calls), len(r.client.presence))
        await body._sleep(True)
        assert before == (len(r.socket.calls), len(r.client.presence))
        # 重建身体后，连上按存下来的睡眠状态挂。
        body = Body(r.app.store, r.clock, lambda: None, tidy, lambda: 1, r.app.store.pending, r.app.heart.poke)
        body.sleep_changed.append(r.chat.sleep)
        r.chat.sleeping = body.sleeping
        r.client.is_ready = lambda: True
        await r.dc.on_resumed()
        await r.qq.status({"online": True})
        assert r.client.presence[-1]["activity"].name == "睡觉中"
        assert r.socket.calls[-1]["params"] == config.CHAT_QQ_STATUS["睡觉"]
        await body.wake("醒了")
        assert r.client.presence[-1]["activity"].name == "看雪"
        assert r.socket.calls[-1]["params"] == config.CHAT_QQ_STATUS["在线"]
        await r.stop()
    asyncio.run(scenario())


def test_在qq窗口点完一件事每步看图先查私事(tmp_path, monkeypatch):
    async def scenario():
        from http.server import HTTPServer
        from threading import Thread
        from deploy import qq_window
        from dfy.chat.window import Window
        r = Rig(tmp_path)
        await r.start()
        moves, clipboard, checked = [], [], []
        out = BytesIO()
        Image.new("RGB", (1920, 1080), "pink").save(out, "PNG")
        png = out.getvalue()
        def command(*args, **kwargs):
            moves.append(args)
            return png if args[0] == "ffmpeg" else b""
        def clip(args, **kwargs):
            text = kwargs["input"].decode("utf-8")
            assert text in [text for text, _ in r.private_calls]
            clipboard.append(text)
        monkeypatch.setattr(qq_window, "command", command)
        monkeypatch.setattr(qq_window.subprocess, "run", clip)
        monkeypatch.setenv("DISPLAY", ":1")
        move = qq_window.move
        def act(operation, args):
            checked.append({"operation": operation, "args": args})
            return move(operation, args)
        monkeypatch.setattr(qq_window, "move", act)
        server = HTTPServer(("127.0.0.1", 0), qq_window.Handler)
        server.authorization = b"Bearer token"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        r.qq.token = "token"
        window = Window(r.qq, r.app.models, f"http://127.0.0.1:{server.server_port}")
        denied = await window.http.post("/", json={"operation": "screenshot", "args": {}}, headers={"Authorization": "Bearer wrong"})
        assert denied.status_code == 401 and not checked
        window.register(r.hands)
        steps = [called(("window", {"operation": "click", "args": {"x": 1100, "y": 520, "sending": ""}})),
                 called(("window", {"operation": "write", "args": {"text": "$原话"}})),
                 called(("window", {"operation": "press", "args": {"key": "Return", "sending": "$原话"}})),
                 called(("finish", {"text": "接龙填好了。", "state": "done"}))]
        async def think(messages):
            assert messages[-1]["content"][1]["type"] == "image_url"
            return steps.pop(0)
        r.fake.think = think
        result = await r.hands.tools["qq_window"].run(Call("one", "参加接龙", "小禾，参加", {}, {}), {})
        assert result.text == "接龙填好了。" and result.outside
        assert [c["operation"] for c in checked] == ["screenshot", "click", "write", "press"]
        assert clipboard == ["小禾，参加"] and ("xdotool", "mousemove", "--sync", "1100", "520") in moves
        assert sum(c[0] == "ffmpeg" for c in moves) == 4
        assert all(Image.open(r.app.files / row["file"]).size == (1920, 1080)
                   for row in r.app.store.db.execute("SELECT file FROM pictures"))
        assert r.hands.tools["qq_window"].lane == r.hands.tools["qq_add"].lane != r.hands.tools["chat_send"].lane
        assert "先问过他" in await r.hands._act({"id": "add", "want": "加小禾", "text": ""}, "1", "qq_add", {})

        steps.append(called(("window", {"operation": "write", "args": {"text": "他的秘密"}})))
        denied = await window.run(Call("two", "写一句话", "", {}, {}), {})
        assert denied.state == "question" and clipboard == ["小禾，参加"]
        before = len(checked)
        for operation, args in (("click", {"x": 100, "y": 100}), ("double_click", {"x": 100, "y": 100}),
                                ("press", {"key": "Return"})):
            steps.append(called(("window", {"operation": operation, "args": args | {"sending": "他的秘密"}})))
            assert (await window.run(Call("forward", "转发已有的话", "", {}, {}), {})).state == "question"
        assert [c["operation"] for c in checked[before:]] == ["screenshot"] * 3
        assert [text for text, _ in r.private_calls].count("小禾，参加") == 2
        steps.extend([called(("window", {"operation": "click", "args": {"x": 100, "y": 100, "sending": ""}})),
                      called(("finish", {"text": "还看不准。", "state": "uncertain"}))])
        # 不确定的活重开只看，不会再点一次发送。
        async def checking(messages):
            return steps.pop(0)
        r.fake.think = checking
        before = len(moves)
        assert (await window.look(Call("one", "接龙做好了吗", "", {}, {}), {})).state == "uncertain"
        # 点了半天没按过发送的，是没办完；按过的才是说不准
        for sending, state in (("", "failed"), ("参加", "uncertain")):
            steps.extend([called(("window", {"operation": "click", "args": {"x": 100, "y": 100, "sending": sending}})), say("好了")])
            assert (await window.run(Call("half", "签到", "", {}, {}), {})).state == state
        before = len(moves) - 1
        assert [m[0] for m in moves[before:]] == ["ffmpeg"]
        await window.close()
        await asyncio.to_thread(server.shutdown)
        server.server_close()
        thread.join()
        await r.stop()
    asyncio.run(scenario())


def test_qq空间翻页评论带图与相册接口(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        r.socket.responses.update({
            "get_qzone_feeds": {"feeds": [{"uin": 8, "nickname": "小禾", "time": 1000, "appid": 311,
                "key": "feed", "html": "", "tid": "post-1", "content": "下雪了", "content_complete": True,
                "images": ["https://qzonestyle.gtimg.cn/snow.png"], "like_count": 1, "comment_count": 1}],
                "has_more": True, "next_cursor": "next-page"},
            "get_qzone_msg_list": {"total": 1, "msglist": [{"tid": "post-1", "content": "下雪了", "time": 1000,
                "comment_num": 1, "is_private": False, "images": ["https://qpic.cn/snow.png"]}]},
            "get_qzone_msg_detail": {"tid": "post-1", "content": "下雪了", "comment_num": 1,
                "comments": [{"uin": 9, "name": "阿澄", "time": 1010, "content": "看到了", "comment_id": "0",
                    "replies": [{"uin": 10, "name": "小雨", "time": 1011, "content": "我也看到了", "comment_id": "2",
                                 "parent_comment_id": "0", "parent_comment_uin": 9}]}]},
            "send_qzone_msg": {"tid": "my-post", "time": 2000}, "comment_qzone": {"comment_id": "3"},
            "get_group_album_list": [{"id": "album-1", "name": "雪景", "picNum": 1, "createTime": 1000,
                "last_upload_time": 1000, "cover": None, "createuin": "8", "createnickname": "小禾"}],
            "get_group_album_media_list": {"mediaList": [{"image": {"defaultUrl": {"url": "https://qpic.cn/snow.png"}}},
                                                        {"image": None, "video": {"id": "v"}}], "nextAttachInfo": ""},
        })
        call = Call("space", "看空间", "", {}, {})
        async def run(name, **args):
            return await r.hands.tools[name].run(call, args)
        feeds = await run("qq_space")
        assert "小禾" in feeds.text and "下雪了" in feeds.text and "post-1" not in feeds.text
        assert feeds.images and feeds.outside
        await run("qq_space", cursor=json.loads(feeds.note)["cursor"])
        await run("qq_posts", user="8")
        detail = await run("qq_post", user="8", post="post-1")
        assert "小雨" in detail.text and "我也看到了" in detail.text
        args = json.loads(detail.note)["comments"][1]
        await run("qq_comment", user="8", post="post-1", text="我也是", **args)
        params = [p["params"] for p in r.socket.calls if p["action"] == "comment_qzone"][-1]
        assert params == {"target_uin": 8, "tid": "post-1", "content": "我也是", "comment_id": "0",
                          "comment_uin": 9, "reply_uin": 10, "reply_name": "小雨"}
        _, pics, _ = await r.chat.media.receive("pic", "image", picture())
        call = Call("space", "发图", "", {}, {"pic": {"file": pics[0]}})
        sent = await run("qq_publish", text="今天下雪了", source="pic")
        assert json.loads(sent.note)["tid"] == "my-post"
        await run("qq_comment", user="8", post="post-1", text="送你一张", source="pic")
        for on in (True, False):
            await run("qq_like", user="8", post="post-1", at=1000, on=on)
        await run("qq_delete_post", post="my-post")
        assert (await run("qq_publish", text="他的秘密")).state == "failed"
        assert len([p for p in r.socket.calls if p["action"] == "send_qzone_msg"]) == 1
        publish = next(p["params"] for p in r.socket.calls if p["action"] == "send_qzone_msg")
        assert publish["images"][0].startswith("base64://") and any(images for _, images in r.private_calls)
        async def no_image(private, kind, value):
            from dfy.hands import Permission
            return Permission(False, "图里带了私事")
        check, r.chat.media.check = r.chat.media.check, no_image
        assert (await run("qq_publish", text="这张图", source="pic")).state == "failed"
        r.chat.media.check = check
        assert (await run("qq_photos", where="qq:group:20")).images
        assert (await run("qq_album", where="qq:group:20", source="pic")).state == "done"
        await run("qq_notice", where="qq:group:20", text="今晚看雪")
        upload = next(p["params"] for p in r.socket.calls if p["action"] == "upload_image_to_qun_album")
        assert upload["album_id"] == "album-1" and upload["album_name"] == "雪景" and "file" in upload
        assert next(p["params"] for p in r.socket.calls if p["action"] == "_send_group_notice")["confirm_required"] == 0
        assert [p["params"].get("cursor") for p in r.socket.calls if p["action"] == "get_qzone_feeds"] == [None, "next-page"]
        await r.stop()
    asyncio.run(scenario())


def test_编辑撤回改原记录重开后仍能对应并清掉旧检查(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        message = dc_message(r.client, 1, "三点见")
        await r.dc.on_message(message)
        r.app.store.show(r.app.store.items(("discord:30/1",))[0], "查过的三点见")
        r.dc = Discord(r.chat, "fake", "7", r.client)
        message.clean_content = "四点见"
        r.client.channels[30].past = [message]
        event = NS(channel_id=30, message_id=1, data={"content": "四点见"})
        await r.dc.on_raw_message_edit(event)
        item, = r.app.store.page("discord:30", "", 20)
        assert item.text == "四点见" and item.speech == "四点见" and not item.checked
        r.app.store.skip((item.id,))
        for text in ("五点见", "六点见"):
            message.clean_content = text
            await r.dc.on_raw_message_edit(event)
        assert [i.text for i in r.app.store.pending()] == ["把那句改成了：六点见"]
        await r.dc.on_raw_message_delete(event)
        assert all(i.text == "撤回了一条消息。" and not i.images and not i.speech for i in r.app.store.page("discord:30", "", 20))
        await r.dc.on_raw_message_edit(event)
        await r.dc.on_message(message)
        assert "六点" not in str(r.app.store.pending())
        await r.qq.message(qq_message(2, "还没看就撤回", group=False))
        await r.qq.event({"post_type": "notice", "notice_type": "friend_recall", "user_id": 7,
                          "message_id": 2, "time": 2001})
        assert r.app.store.items(("qq:private:7/2",))[0].text == "撤回了一条消息。"
        assert "还没看就撤回" not in str(r.app.store.pending())
        await r.stop()
    asyncio.run(scenario())


def test_后补的动图缩略图保留原件并能转发收藏(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        raw = BytesIO()
        Image.new("RGB", (40, 40), "red").save(raw, "GIF", save_all=True,
            append_images=[Image.new("RGB", (40, 40), "blue")], duration=500, loop=0)
        await r.chat.media.http.aclose()
        r.chat.media.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=raw.getvalue())))
        message = dc_message(r.client, 1, "动图")
        await r.dc.on_message(message)
        r.client.channels[30].past = [message]
        message.embeds = [discord.Embed(type="image").set_thumbnail(url="https://cdn.discordapp.com/a.gif")]
        await r.dc.on_raw_message_edit(NS(channel_id=30, message_id=1, data={"embeds": []}))
        item, = r.app.store.page("discord:30", "", 20)
        assert item.text == "动图" and len(item.images) == 1
        attachments = r.chat.media.for_item(item)
        assert len(attachments) == 1 and attachments[0][1].read_bytes() == raw.getvalue()
        r.see.pictures.keep(item.images[0], "变蓝")
        assert r.see.pictures.kept()["变蓝"].read_bytes() == raw.getvalue()
        result = await r.finish(asyncio.create_task(r.chat.forward(Call("gif", "转发", "", {item.id: item}, {}),
            {"where": "discord:30", "source": item.id})))
        assert result.state == "done" and r.client.channels[30].sent[-1][1]["file"].filename.endswith(".gif")
        await r.stop()
    asyncio.run(scenario())


def test_长转发和展开后的提及都按平台上限发送并整段撤回(tmp_path, monkeypatch):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        monkeypatch.setattr(config, "TYPE_SECONDS", 0)
        text = "https://example.test/" + "字" * 6200 + "\n尾巴"
        await r.qq.message(qq_message(1, text))
        item, = r.app.store.items(("qq:group:20/1",))
        call = Call("long", "转发", "", {item.id: item}, {})
        result = await r.finish(asyncio.create_task(r.chat.forward(call, {"where": "discord:30", "source": item.id})))
        sent = r.client.channels[30].sent
        assert result.state == "done" and all(len(s) <= 2000 for s, _ in sent)
        assert "".join(s for s, _ in sent) == f"{item.place.label}，{item.who}：{text}"
        await r.chat.retract(call, {"where": "discord:30", "batch": call.id})
        assert len(r.client.channels[30].deleted) == len(sent)
        await r.chat.send_one("qq:private:7", "text", text, "qq-long", "qq-long")
        chunks = [p["params"]["message"] for p in r.socket.calls if p["action"] == "send_private_msg"]
        assert "".join(p["data"]["text"] for chunk in chunks for p in chunk) == text
        assert all(sum(len(p["data"]["text"]) for p in chunk) <= 3000 for chunk in chunks)
        before = len(sent)
        await r.dc.send("discord:30", "text", "@甲 " * 400, "", {"甲": "123456789012345678"}, "mentions")
        assert all(len(s) <= 2000 for s, _ in sent[before:])
        assert all(s.count("<@") == s.count(">") for s, _ in sent[before:])
        await r.stop()
    asyncio.run(scenario())


def test_附件原名跨平台发送不变(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        for n, name in enumerate(("十二月账单.pdf", "一月账单.pdf")):
            text, _, speech = await r.chat.media.receive(str(n), "file", b"pdf", name)
            assert speech == ""
            assert name in text
            _, path = r.chat.media.attachments(str(n))[0]
            await r.dc.send("discord:30", "file", path, "", {}, str(n))
            await r.qq.send("qq:private:7", "file", path, "", {}, str(n))
        assert [kwargs["file"].filename for _, kwargs in r.client.channels[30].sent] == ["十二月账单.pdf", "一月账单.pdf"]
        assert [p["params"]["name"] for p in r.socket.calls if p["action"] == "upload_private_file"] == ["十二月账单.pdf", "一月账单.pdf"]
        await r.stop()
    asyncio.run(scenario())


def test_qq卡片两种转发节点引用和图床地址(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        r.socket.responses["get_forward_msg"] = {"messages": [
            {"type": "node", "data": {"nickname": "阿甲", "content": [{"type": "json", "data": {"data": json.dumps(
                {"meta": {"news": {"title": "今日新闻", "desc": "下雪了", "jumpUrl": "https://example.test/news"}}})}}]}},
            {"sender": {"nickname": "阿乙"}, "message": [{"type": "xml", "data": {
                "data": '<msg url="https://example.test/a?x=1&amp;y=2"><title><![CDATA[标题]]></title><summary>简介</summary></msg>'}}]},
            {"type": "node", "data": {}},
            {"type": "node", "data": {"nickname": "阿丙", "content": [{"type": "text", "data": {"text": "最后一句"}}]}}]}
        await r.qq.message(qq_message(1) | {"message": [{"type": "forward", "data": {"id": "mixed"}},
            {"type": "reply", "data": {"id": "8"}}]})
        item, = r.app.store.items(("qq:group:20/1",))
        assert all(s in item.text for s in ("阿甲", "今日新闻", "https://example.test/news", "阿乙", "简介", "x=1&y=2", "最后一句"))
        quote, = r.app.store.items((item.reply_to,))
        assert quote.who == "我" and quote.text == "我先说的" and quote.mark == "seen"
        requests = []
        await r.chat.media.http.aclose()
        r.chat.media.http = httpx.AsyncClient(transport=httpx.MockTransport(
            lambda req: (requests.append(req.url), httpx.Response(200, content=picture()))[1]))
        await r.qq.media_bytes(item.place.id, "image", {"url": "http://gchat.qpic.cn/a.png"})
        from dfy.chat.qzone import Qzone
        await Qzone(r.qq).images(["http://qzonestyle.gtimg.cn/a.png"])
        assert all(url.scheme == "https" for url in requests)
        quoted = dc_message(r.client, 10, "原话", author=900)
        r.client.channels[30].past = [quoted]
        reply = dc_message(r.client, 11, "回你")
        reply.reference = NS(message_id=10)
        await r.dc.on_message(reply)
        got, = r.app.store.items(("discord:30/11",))
        assert r.app.store.items((got.reply_to,))[0].text == "原话"
        await r.stop()
    asyncio.run(scenario())


def test_qq附件等过文字期限仍接收回执(tmp_path, monkeypatch):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        async def slow(future, timeout):
            if timeout < 45:
                raise TimeoutError
            return await future
        monkeypatch.setattr(asyncio, "wait_for", slow)
        image = r.app.files / "图.png"
        image.write_bytes(picture())
        ids = await r.chat.send_one("qq:private:7", "image", image, "slow-image", "slow")
        assert ids and r.chat.db.execute("SELECT state FROM chat_sent WHERE id='slow-image'").fetchone()[0] == "done"
        with pytest.raises(Unavailable):
            await r.qq.send("qq:private:7", "text", "字", "", {}, "slow-text")
        await r.stop()
    asyncio.run(scenario())


def test_discord没聊过的人私聊也收得到(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        r.client.channels[33] = Channel(r.client, 33)
        r.client.channels[33].recipient = NS(id=8, display_name="小禾")
        await r.dc.on_message(dc_message(r.client, 1, "你好", 33, 8))
        assert r.app.store.page("discord:33", "", 20)[0].text == "你好"
        assert r.chat.rooms["discord:33"]["place"]["name"] == "小禾"
        await r.stop()
    asyncio.run(scenario())


def test_discord私信补完百条以上实时消息不能推进补收起点(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        r.dc.cursors["discord:30"] = 1000
        channel = r.client.channels[30]
        channel.past = [dc_message(r.client, n) for n in range(1, 151)]
        original = r.client.fetch_user
        async def user(id):
            await r.dc.on_message(dc_message(r.client, 500))
            return await original(id)
        r.client.fetch_user = user
        await r.dc.on_ready()
        assert len(r.app.store.page("discord:30", "", 1000)) == 151
        assert r.app.store.get("discord_history", {})["discord:30"] == 2000
        assert r.app.store.items(("discord:30/1",))[0].started == 1001
        r.client.channels[31].past = [dc_message(r.client, n, channel=31) for n in range(1, 151)]
        r.dc.cursors["discord:31"] = 1000
        await r.dc.history("discord:31")
        assert len(r.app.store.page("discord:31", "", 1000)) == 100
        assert not r.app.store.items(("discord:31/1",))
        async def broken(**kwargs):
            yield dc_message(r.client, 600)
            raise OSError("补收中途掉线")
        channel.history = broken
        with pytest.raises(OSError):
            await r.dc.history("discord:30")
        assert r.app.store.get("discord_history", {})["discord:30"] == 2000
        await r.stop()
    asyncio.run(scenario())


def test_discord整个连接退出会重开账号错误才停(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        await r.start()
        class Reconnecting(Client):
            starts, cleared = 0, 0
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                await self.close()
            async def start(self, *args, **kwargs):
                self.starts += 1
                if self.starts == 1:
                    raise OSError("断线")
                if self.starts == 3:
                    raise discord.LoginFailure("账号失效")
            def clear(self):
                self.cleared += 1
        client = Reconnecting()
        adapter = Discord(r.chat, "fake", "7", client)
        task = asyncio.create_task(adapter.run())
        await r.finish(task)
        assert client.starts == 3 and client.cleared == 2
        assert "登不上" in r.chat.asks["Discord"]
        async def forbidden(*args, **kwargs):
            raise discord.ConnectionClosed(NS(close_code=4004), shard_id=None)
        client.start = forbidden
        await Discord(r.chat, "fake", "7", client).run()
        assert client.cleared == 2
        await r.stop()
    asyncio.run(scenario())


def test_视频分镜覆盖过程转发只发原视频(tmp_path):
    async def scenario():
        import os
        import subprocess
        r = Rig(tmp_path)
        await r.start()
        for n, color in enumerate(("red", "green", "yellow", "purple", "orange", "blue")):
            Image.new("RGB", (64, 48), color).save(tmp_path / f"frame{n}.png")
        video = tmp_path / "原视频.mp4"
        process = await asyncio.create_subprocess_exec(
            "ffmpeg", "-v", "error", "-framerate", "1", "-i", str(tmp_path / "frame%d.png"),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
        _, error = await process.communicate()
        assert process.returncode == 0, error.decode()
        await r.chat.media.http.aclose()
        r.chat.media.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=video.read_bytes())))
        message = dc_message(r.client, 1, "动图")
        message.embeds = [discord.Embed.from_dict({"type": "gifv", "video": {"url": "https://cdn.discordapp.com/a.mp4"}})]
        await r.dc.on_message(message)
        item, = r.app.store.items(("discord:30/1",))
        with Image.open(r.app.files / item.images[0]) as preview:
            assert preview.getpixel((20, 40))[0] > 200
            assert preview.getpixel((980, 330))[2] > 200
        attachments = r.chat.media.for_item(item)
        assert len(attachments) == 1 and attachments[0][0] == "video"
        assert attachments[0][1].read_bytes() == video.read_bytes()
        r.see.pictures.keep(item.images[0], "动态表情")
        await r.qq.send("qq:private:7", "sticker", r.see.pictures.kept()["动态表情"], "", {}, "video-sticker")
        sent = next(p for p in r.socket.calls if p["action"] == "send_private_msg")
        assert sent["params"]["message"][0]["type"] == "video"
        await r.stop()
    asyncio.run(scenario())


def test_他在各家都叫他的名字(tmp_path):
    async def scenario():
        r = Rig(tmp_path)
        r.chat.him = "阿树"
        r.dc.room(r.client.channels[30])
        r.chat.received("discord:30", "m1", "昵称", 1000, "早", author="7")
        r.chat.received("qq:group:20", "m2", "路人", 1000, "早", author="8")
        assert [(i.place.name, i.who) for i in r.app.store.pending()] == [("阿树", "阿树"), ("小院", "路人")]
    asyncio.run(scenario())
