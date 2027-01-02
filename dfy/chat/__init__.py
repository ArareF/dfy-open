"""QQ、Discord 共用的窗口、打字、转发、撤回与出口。对应「在聊天软件上做的」「做成了吗」「没做成」。"""
import asyncio
import json
import re
from collections import defaultdict
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from .. import config
from ..face.mouth import WORDLESS, language
from ..hands import Outcome, Tool
from ..hands.work import refused
from ..received import clock as hour
from ..store import dump
from ..things import Arrived, Place, Refused, Rejected, Unavailable, Withheld
from ..seeing.typing import pieces
from .media import VOICE, Media

SENT = {"done": "发出去了", "uncertain": "说不准到没到", "retracted": "撤回了"}


class Chat:
    def __init__(self, store, clock, pictures, private, hear, voice, pack, tell, note, asks, transport=None, him=""):
        """private(字, 图, before=前面聊的)→Permission；hear(声音)→(原话, 听感)；voice(字, 语气)→声音；pack(声音)→Opus。
        tell(话, 急) 告诉她；note(话) 告诉他；asks 是客户端首页的人工作业；him 是他的名字，各家的昵称都换成它。"""
        self.him = him
        self.store, self.clock, self.private = store, clock, private
        self.voice, self.tell, self.note, self.asks = voice, tell, note, asks
        self.media = Media(store, clock, pictures, hear, pack, transport)
        self.db = store.db
        self.adapters, self.tasks, self.typing = {}, [], {}
        self.incoming = defaultdict(asyncio.Lock)
        self.presences = defaultdict(asyncio.Lock)
        self.sleeping = False
        self.rooms = store.get("chat_rooms", {})
        self.latest = store.get("chat_latest", "")
        self.latest_at = store.get("chat_latest_at", 0)
        self.db.execute("""CREATE TABLE IF NOT EXISTS chat_sent (
            id TEXT PRIMARY KEY, batch TEXT, place TEXT, ids TEXT, state TEXT, at REAL, about TEXT)""")
        self.db.execute("CREATE TABLE IF NOT EXISTS chat_batches (id TEXT PRIMARY KEY, at REAL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS chat_people (place TEXT, user TEXT, name TEXT, at REAL, PRIMARY KEY(place,user))")
        self.db.execute("CREATE TABLE IF NOT EXISTS chat_changes (id TEXT PRIMARY KEY, deleted INTEGER)")

    def add(self, adapter):
        self.adapters[adapter.name] = adapter

    def connect(self, app, seeing, hands):
        self.arrive, self.seeing, self.hands = app.arrive, seeing, hands
        for name in self.adapters:
            seeing.typing.senders[name] = self.sender
        seeing.typing.allow = self.allow
        seeing.preparing.append(self.prepare)
        for tool in (
            Tool("chat_windows", "查看聊天窗口。她想查免打扰名单时，填 muted_only=true。",
                 {"muted_only": {"type": "boolean", "description": "只列正在免打扰的群，把名单告诉她"}}, self.windows, awaited=True),
            Tool("chat_send", "到指定窗口说话；不写窗口就是去他最近用的那个。",
                 {"where": "窗口编号", "text": "原话", "reply_to": "引用哪一条。她说了要引用才填，只说回谁不算", "at": {
                     "type": "object", "description": "要 @ 的名字与用户编号", "additionalProperties": {"type": "string"}}},
                 self.send_words, ("text",), slow=True, sends=True, lane="chat", look=self.look),
            Tool("chat_file", "发一条里的附件或一件作品，排在话后面。",
                 {"where": "窗口编号", "source": "原文或作品", "kind": {"type": "string", "enum": ["image", "voice", "file", "video"]},
                  "which": {"type": "integer", "description": "里面有好几个时发第几个，从 1 数。不写就全发"}},
                 self.send_file, ("where", "source", "kind"), slow=True, sends=True, lane="chat", look=self.look),
            Tool("chat_voice", "说一句发成语音，中文日语都行。", {"where": "窗口编号", "text": "要说的话"},
                 self.send_voice, ("where", "text"), slow=True, sends=True, lane="chat", look=self.look),
            Tool("chat_forward", "把看到的一条转过去，两边都能转。", {"where": "窗口编号", "source": "原文"},
                 self.forward, ("where", "source"), slow=True, sends=True, lane="chat", look=self.look),
            Tool("chat_retract", "撤回自己刚才的一整段，包括拆开的几条。",
                 {"where": "窗口编号", "batch": "发送记录编号"}, self.retract, ("where", "batch")),
            Tool("chat_mute", "给群开关免打扰。开了只提醒找她的消息，想看时仍能点开。",
                 {"where": "群窗口编号", "on": {"type": "boolean", "description": "true 开免打扰，false 恢复提醒"}},
                 self.mute, ("where", "on")),
            Tool("chat_profile", "看一个人的资料和头像。", {"where": "窗口编号", "user": "用户编号"},
                 self.profile, ("where", "user"), awaited=True),
            Tool("chat_people", "认一认这个窗口里说话的人，方便找人和 @。", {"where": "窗口编号"},
                 self.people, ("where",)),
            Tool("chat_reaction", "给一条消息加表情回应。", {"where": "窗口编号", "reply_to": "原文", "emoji": "表情"},
                 self.reaction, ("where", "reply_to", "emoji"), slow=True, sends=True, lane="chat"),
            Tool("chat_recent_sent", "看自己刚才发过的几段，方便撤回。", {"where": "窗口编号"},
                 self.recent_sent, ("where",)),
        ):
            self.register(tool)
        for adapter in self.adapters.values():
            adapter.register(self)
        app.finished.append(self.clean)

    def register(self, tool):
        """聊天工具都从这儿登记，动手前先看填的窗口在不在。"""
        def checked(act):
            async def run(call, args):
                if "where" in args and args["where"] not in self.rooms:
                    return Outcome("没找到这个窗口，先看看聊天窗口。", "failed")
                return await act(call, args)
            return run
        self.hands.register(replace(tool, run=checked(tool.run), look=checked(tool.look)))

    def known(self, software, user, name):
        """他在各家的昵称不一样，都叫他的名字。"""
        adapter = self.adapters.get(software)
        return self.him if self.him and adapter and str(user) == adapter.owner else name

    def room(self, place, target, peer=""):
        place = replace(place, name=self.known(place.software, peer, place.name))
        previous = self.rooms.get(place.id, {})
        self.rooms[place.id] = previous | {"place": asdict(place), "target": str(target), "peer": str(peer)}
        self.store.put("chat_rooms", self.rooms)
        return place.id

    def adapter(self, where):
        return self.adapters[self.rooms[where]["place"]["software"]]

    def his(self, where):
        room = self.rooms[where]
        return room["place"]["kind"] == "私聊" and room["peer"] == self.adapter(where).owner

    def is_his(self, item):
        if item.place.id not in self.rooms:
            return False
        return bool(self.db.execute("SELECT 1 FROM chat_authors WHERE id=? AND user=?",
                                    (item.id, self.adapter(item.place.id).owner)).fetchone())

    async def prepare(self, items):
        """没有字的语音，给她看之前让耳朵听。"""
        for item in items:
            if item.blocked or VOICE not in item.text:
                continue
            async with self.incoming[item.place.id]:
                item, = self.store.items((item.id,))
                text, speech = item.text, item.speech
                for row in self.db.execute("SELECT file, heard FROM chat_files WHERE source=? AND kind='voice' ORDER BY rowid",
                                           (item.id,)).fetchall():
                    heard = row["heard"]
                    if not heard:
                        try:
                            words, sound = await self.media.hear((self.media.files / row["file"]).read_bytes())
                        except (Unavailable, Rejected, FileNotFoundError):
                            continue  # 听不了就先是一段语音，她想听再让「仔细听」去
                        speech = "\n".join(filter(None, (speech, words)))
                        heard = f"（耳朵听到{'：' * bool(sound)}{sound}）{words}" if words or sound else "（声音没听清）"
                        with self.db:
                            self.db.execute("UPDATE chat_files SET heard=? WHERE file=?", (heard, row["file"]))
                    text = text.replace(VOICE, heard, 1)
                if text != item.text:
                    self.store.revise(item.id, text=text, speech=speech)

    def id(self, where, source):
        return f"{where}/{source}"

    def has(self, where, source):
        return bool(self.store.items((self.id(where, source),)))

    def deleted(self, where, source):
        return bool(self.db.execute("SELECT 1 FROM chat_changes WHERE id=? AND deleted=1",
                                    (self.id(where, source),)).fetchone())

    def revise(self, where, source, text, images=(), reply="", directed=False, deleted=False, edited=True, speech=""):
        id = self.id(where, source)
        old = self.store.revise(id, text=text, images=tuple(images), reply_to=self.id(where, reply) if reply else "",
                                directed=directed or self.his(where), speech=speech)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO chat_changes VALUES (?, ?)", (id, deleted))
        if old is None:
            return
        change = f"change:{source}"
        target = id
        if old.mark == "seen":
            target = self.id(where, change)
            words = f"把那句改成了：{text}" if edited and not deleted else text
            if self.store.revise(self.id(where, change), text=words, images=tuple(images), mark="unseen", speech=speech) is None:
                self.received(where, change, old.who, self.clock.now(), words, images, str(source), old.directed, speech=speech)
        else:
            self.store.revise(id, mark="unseen")
        self.arrive(self.store.items((target,))[0])

    def quote(self, where, source, who, at, text, images=(), speech=""):
        """引用的原句留在同一个窗口，供 reply_to 找到，不当成新消息。"""
        self.store.add(Arrived(self.id(where, source), str(source), Place(**self.rooms[where]["place"]),
                               who, at, at, text, tuple(images), mark="seen", speech=speech))

    def received(self, where, source, who, at, text, images=(), reply="", directed=False, author="", speech=""):
        room = self.rooms[where]
        who = self.known(room["place"]["software"], author, who)
        if author:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO chat_people VALUES (?, ?, ?, ?)", (where, author, who, at))
                self.db.execute("INSERT OR REPLACE INTO chat_authors VALUES (?, ?)", (self.id(where, source), str(author)))
        if author == self.adapter(where).owner and self.his(where) and at >= self.latest_at:
            self.latest = where
            self.latest_at = at
            self.store.put("chat_latest", where)
            self.store.put("chat_latest_at", at)
        self.arrive(Arrived(self.id(where, source), str(source), Place(**room["place"]), who, at, at, text,
                            tuple(images), self.id(where, reply) if reply else "", directed or self.his(where), speech=speech))
        room["last"] = max(at, room.get("last", at))
        self.store.put("chat_rooms", self.rooms)

    async def allow(self, where, text):
        """整段一次查完，只发给他的不查。"""
        if text and not self.his(where):
            before = "\n".join(f"{'她' if i.who == '我' else i.who}：{i.text}"
                               for i in self.store.page(where, "", config.HAND_LEAK_BEFORE) if i.checked or i.who == "我")
            permission = await self.private(text, before=before)
            if not permission.allowed:
                raise Withheld(f"{permission.reason}，没说出去。")

    async def disconnected(self, software, text):
        key = f"chat_down_{software}"
        if not self.store.get(key, 0):
            self.store.put(key, self.clock.now())
            self.tell(text, True)
            await self.note(text)
        self.asks[software] = text

    async def connected(self, software):
        await self.presence(software)
        if self.store.get(f"chat_down_{software}", 0):
            self.tell(f"{software} 连上了。")
        self.store.put(f"chat_down_{software}", 0)
        self.asks.pop(software, None)

    async def presence(self, software):
        async with self.presences[software]:
            if self.adapters[software].online:
                got = await self.attempt(self.adapters[software].presence(self.sleeping))
                if got.state != "done":
                    self.tell(got.text)

    async def sleep(self, sleeping):
        self.sleeping = sleeping
        for software in self.adapters:
            await self.presence(software)

    def gap(self, where, start, end):
        place = Place(**self.rooms[where]["place"])
        self.tell(f"{place.label}，{hour(start)}到{hour(end)}的消息没收齐。", True)

    async def ready(self, where):
        """刚开机、闪断的时候等它连上。"""
        until = self.clock.now() + config.CHAT_WAIT
        while not self.adapter(where).online and self.clock.now() < until:
            await self.clock.sleep(1)

    async def sender(self, where, kind, value, id):
        if kind == "typing":
            if value:
                await self.ready(where)
            if value and where not in self.typing:
                self.typing[where] = asyncio.create_task(self.keep_typing(where))
            elif not value and where in self.typing:
                task = self.typing.pop(where)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            return
        try:
            await self.send_one(where, kind, value, id, id.rsplit(":", 1)[0])
        except (Unavailable, Rejected, OSError, TimeoutError) as error:
            raise Refused("半路断了，不知道刚才那条到没到。") from error

    async def keep_typing(self, where):
        while True:
            try:
                await self.adapter(where).typing(where)
            except (Refused, Unavailable, OSError, TimeoutError):
                return
            await self.clock.sleep(config.CHAT_TYPING_SECONDS)

    async def send_one(self, where, kind, value, id, batch, reply="", at=None):
        row = self.db.execute("SELECT * FROM chat_sent WHERE id=?", (id,)).fetchone()
        if row:
            if row["state"] == "done":
                return json.loads(row["ids"])
            raise Refused("刚才那条还没确认到没到，没重发。")
        # 字在开头整段查过了，表情包是她自己那套
        if kind not in ("text", "sticker") and not self.his(where):
            try:
                permission = await self.media.check(self.private, kind, value)
            except (Unavailable, Rejected, OSError) as error:
                raise Refused("查不了会不会带出他的私事，先没发。") from error
            if not permission.allowed:
                raise Withheld(f"{permission.reason}，没说出去。")
        with self.db:
            about = value[:config.CHAT_SENT_PREVIEW] if kind == "text" else {
                "image": "图片", "sticker": "表情", "voice": "语音", "video": "视频", "file": "文件"}[kind]
            self.db.execute("INSERT INTO chat_sent VALUES (?, ?, ?, '[]', 'uncertain', ?, ?)",
                            (id, batch, where, self.clock.now(), about))
        try:
            ids = await self.adapter(where).send(where, kind, value, reply, at or {}, id)
        except Refused:
            with self.db:
                self.db.execute("DELETE FROM chat_sent WHERE id=?", (id,))
            raise
        with self.db:
            self.db.execute("UPDATE chat_sent SET ids=?, state='done' WHERE id=?", (dump(ids), id))
        if ids:
            self.received(where, ids[0], "我", self.clock.now(), value if kind == "text" else f"（{about}）")
        return ids

    async def words(self, where, text, batch, reply="", at=None):
        async with self.seeing.typing.locks[where]:
            await self._words(where, text, batch, reply, at)

    async def _words(self, where, text, batch, reply="", at=None, stickers=True):
        await self.allow(where, text)
        async def emit(n, kind, value):
            if value:
                await self.send_one(where, kind, value, f"{batch}:{n}", batch, reply if n == 0 else "", at)
        self.seeing.typing.active.add(where)
        try:
            await self.seeing.typing.type(self.sender, where, pieces(text) if stickers else [("text", text)], emit)
        finally:
            self.seeing.typing.active.remove(where)

    async def windows(self, call, args):
        if args.get("muted_only"):
            groups = [Place(**r["place"]).label for id, r in self.rooms.items() if id in self.seeing.muted]
            return Outcome("开着免打扰的群有" + "、".join(groups) + "。" if groups else "现在没有群开着免打扰。")
        labels = {id: Place(**r["place"]).label + (" · 免打扰" if id in self.seeing.muted else "")
                  for id, r in self.rooms.items()}
        return Outcome("\n".join(labels.values()), seen=True,
                       note="\n".join(f"{id}：{label}" for id, label in labels.items()))

    async def attempt(self, work, batch="", done="好了。"):
        """batch：发的是哪一段，成了记一笔。"""
        try:
            await work
        except Refused as error:
            return refused(error)
        except (Unavailable, Rejected, TimeoutError, OSError):
            return Outcome("刚才那下没回音，不知道成没成。", "uncertain")
        if batch:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO chat_batches VALUES (?, ?)", (batch, self.clock.now()))
        return Outcome(done)

    async def deliver(self, where, work, batch, what=""):
        """发出去，说一声发到了哪儿：她自己发的不会再摆到眼前。"""
        return await self.attempt(work, batch, f"{what}发到{Place(**self.rooms[where]['place']).label}了。")

    async def send_words(self, call, args):
        where = args.get("where", self.latest)
        if not where:
            return Outcome("还不知道他在用哪个聊天窗口。", "failed")
        reply = call.items[args["reply_to"]].source_id if args.get("reply_to") else ""
        if reply and call.items[args["reply_to"]].place.id != where:
            return Outcome("要回的那句不在这个窗口里。", "failed")
        return await self.deliver(where, self.words(where, args["text"], call.id, reply, args.get("at", {})), call.id)

    async def files(self, where, attachments, batch):
        async with self.seeing.typing.locks[where]:
            await self._files(where, attachments, batch)

    async def _files(self, where, attachments, batch):
        await self.ready(where)
        for n, (kind, file) in enumerate(attachments):
            await self.send_one(where, kind, file, f"{batch}:file:{n}", batch)

    async def send_file(self, call, args):
        source = args["source"]
        if source in call.works:
            attachments = [(args["kind"], self.media.files / call.works[source]["file"])]
        else:
            item = call.items[source]
            attachments = self.media.for_item(item)
            attachments = [(kind, file) for kind, file in attachments if kind == args["kind"]]
        if "which" in args:
            attachments = attachments[args["which"] - 1:args["which"]] if args["which"] > 0 else []
        if not attachments:
            return Outcome("那条里没有这个附件，或者已经过期了。", "failed")
        return await self.deliver(args["where"], self.files(args["where"], attachments, call.id), call.id,
                                  {"image": "图", "video": "视频", "voice": "语音", "file": "文件"}[args["kind"]])

    async def send_voice(self, call, args):
        if not language(args["text"]):
            return Outcome(WORDLESS, "failed")
        async def send():
            audio = await self.media.pack(await self.voice(args["text"], "平常"))
            file = self.media.files / f"{uuid4().hex}.opus"
            file.write_bytes(audio)
            try:
                await self.files(args["where"], [("voice", file)], call.id)
            finally:
                file.unlink(missing_ok=True)
        return await self.deliver(args["where"], send(), call.id)

    async def forward(self, call, args):
        item, where = call.items[args["source"]], args["where"]
        async def send():
            async with self.seeing.typing.locks[where]:
                await self._words(where, f"{item.place.label}，{item.who}：{item.text}", call.id, stickers=False)
                await self._files(where, self.media.for_item(item), call.id)
        return await self.deliver(where, send(), call.id)

    async def retract(self, call, args):
        async def remove():
            async with self.seeing.typing.locks[args["where"]]:  # 还在一句句发的，等发完再一起撤
                rows = self.db.execute("SELECT * FROM chat_sent WHERE batch=? AND place=? ORDER BY rowid",
                                       (args["batch"], args["where"])).fetchall()
                if not rows:
                    raise Refused("没找到我发的那一段。")
                for row in rows:
                    if row["state"] == "retracted":
                        continue
                    if row["state"] != "done" or not json.loads(row["ids"]):
                        raise Refused("其中有一条没确认发出去，撤不了。")
                    for id in json.loads(row["ids"]):
                        await self.adapter(args["where"]).retract(args["where"], id)
                    with self.db:
                        self.db.execute("UPDATE chat_sent SET state='retracted' WHERE id=?", (row["id"],))
        return await self.attempt(remove(), done="撤回了。")

    async def recent_sent(self, call, args):
        rows = self.db.execute("SELECT batch, GROUP_CONCAT(about, '') AS about, GROUP_CONCAT(DISTINCT state) AS states "
                               "FROM chat_sent WHERE place=? "
                               "GROUP BY batch ORDER BY MAX(rowid) DESC LIMIT ?",
                               (args["where"], config.CHAT_PAGE)).fetchall()
        return Outcome("找到了刚才发的记录。", seen=True, note="\n".join(
            f"{r['batch']}：{r['about']}（{'、'.join(SENT[s] for s in r['states'].split(','))}）" for r in rows))

    async def people(self, call, args):
        rows = self.db.execute("SELECT user, name FROM chat_people WHERE place=?", (args["where"],)).fetchall()
        return Outcome("、".join(r["name"] for r in rows), seen=True,
                       note="\n".join(f"{r['user']}：{r['name']}" for r in rows))

    async def mute(self, call, args):
        where = args["where"]
        if self.rooms[where]["place"]["kind"] != "群":
            return Outcome("没找到这个群，先看看聊天窗口。", "failed")
        if not isinstance(args["on"], bool):
            return Outcome("免打扰开关需要填 true 或 false。", "failed")
        self.seeing.mute(where, args["on"])
        return Outcome("不再提醒这个群的闲聊了。" if args["on"] else "这个群会照常提醒了。")

    async def profile(self, call, args):
        try:
            return await self.adapter(args["where"]).profile(args["where"], args["user"])
        except Refused as error:
            return Outcome(str(error), "failed")

    async def reaction(self, call, args):
        return await self.attempt(self.adapter(args["where"]).reaction(
            args["where"], call.items[args["reply_to"]].source_id, args["emoji"]))

    async def public(self, where, text, operation):
        """做一件别人看得到的事。where 空着就是谁都看得到。"""
        if not where or not self.his(where):
            permission = await self.private(text)
            if not permission.allowed:
                raise Withheld(f"{permission.reason}，没说出去。")
        return await operation()

    def mine(self):
        """跟他的私聊是哪几个窗口。"""
        return [where for where in self.rooms if self.rooms[where]["place"]["software"] in self.adapters and self.his(where)]

    async def look(self, call, args):
        if self.db.execute("SELECT 1 FROM chat_batches WHERE id=?", (call.id,)).fetchone():
            return Outcome("刚才那段发出去了。")
        # 每一条发之前先记下，没记过的就是还没轮到它
        states = {r["state"] for r in self.db.execute("SELECT state FROM chat_sent WHERE batch=?", (call.id,))}
        if "uncertain" not in states:
            return Outcome("刚才那段前面发出去了，后面的没发。" if states else "刚才那段没发出去。", "failed")
        where = args.get("where", self.latest)
        await self.adapter(where).history(where)
        return Outcome("翻了翻最近的消息，还是拿不准有没有全发出去。", "uncertain")

    async def clean(self, spent=None):
        self.media.clean()
        with self.db:
            self.db.execute("DELETE FROM chat_sent WHERE at < ?", (self.clock.now() - config.RAW_SECONDS,))
            self.db.execute("DELETE FROM chat_batches WHERE at < ?", (self.clock.now() - config.RAW_SECONDS,))
            self.db.execute("DELETE FROM chat_people WHERE at < ?", (self.clock.now() - config.RAW_SECONDS,))

    def start(self):
        self.media.clean()
        self.tasks = [asyncio.create_task(adapter.run()) for adapter in self.adapters.values()]

    async def close(self):
        for task in [*self.tasks, *self.typing.values()]:
            task.cancel()
        await asyncio.gather(*self.tasks, *self.typing.values(), return_exceptions=True)
        for adapter in self.adapters.values():
            await adapter.close()
        await self.media.close()
