"""把各块接成一个她。"""
import asyncio
import random

from . import config
from .body import Body, describe, feelings
from .chat import Chat
from .chat.qq import QQ
from .chat.window import Window
from .chat.discord import Discord
from .exit import Exit
from .face import Face
from .face.mouth import Voice
from .face.sound import opus
from .hands import Hands, check_privacy
from .hands.web import WebSearch
from .memory import Memory
from .monitor.feed import Feed
from .pastimes import Pastimes
from .seeing import CHAT, Seeing
from .things import Place, Say, Type
from .wiring import Wiring


class World:
    def __init__(self, data, env, clock, transport=None, voice=None, chance=random.random):
        """data：她的数据，灵魂在 data/soul。env：.env 里的那些。transport、voice：测试时换成假的。"""
        self.clock, self.him = clock, env["HIS_NAME"]
        soul = data / "soul"
        self.app = app = Wiring(data, soul, clock, env, {}, lambda: config.IDLE_SECONDS, self.disconnected, transport)
        self.store, self.models = app.store, app.models
        self.secrets = data / "私事.txt"  # 他的私事，一行一条
        self.asks = {}  # 要他动手的事：哪一家 → 一句话
        self.kind = "歇着"  # 上一轮在干什么

        self.hands = Hands(self.store, clock, self.models, self.recall)
        self.seeing = Seeing(self.store, clock, self.models, app.files, lambda: self.body.threshold(),
                             asleep=lambda: self.body.sleeping)
        if env.get("DEEPSEEK_API_KEY"):
            for tool in WebSearch(self.models, clock, self.private, self.seeing.pictures).tools():
                self.hands.register(tool)
        self.memory = Memory(self.store, clock, self.models, app.brain, soul, self.note, lambda: self.body.full(),
                             him=self.him, his=[f"{kind}:{env[name]}" for kind, name in
                                                (("qq", "QQ_USER_ID"), ("discord", "DISCORD_USER_ID")) if env.get(name)])
        self.body = Body(self.store, clock, self.memory.cut, self.memory.tidy, chance, self.store.pending, app.heart.poke)
        self.face = Face(self.store, clock, self.models, self.seeing.pictures, self.him,
                         voice=voice or Voice(env["VOICE_URL"]), private=self.private, stroke=self.stroke,
                         status=self.status, knock=self.body.knock, asleep=lambda: self.body.sleeping, his=lambda: self.chat.mine(),
                         chatting=self.seeing.chatting,
                         play=lambda: self.pastimes.links() if self.exit else {"fun": [], "works": []})
        self.store.cleaned.append(self.face.clean_sounds)

        self.seeing.connect(app, self.hands)
        self.hands.connect(app)
        self.memory.connect(app)
        self.body.connect(app)
        self.face.connect(app, self.hands)
        self.chat = Chat(self.store, clock, self.seeing.pictures, self.private, self.face.senses.hear,
                         self.face.mouth.voice, opus, self.hands.tell, self.note, self.asks,
                         him=self.him)
        self.seeing.later = self.face.hearing.picture_waits
        self.face.recordings = self.recordings
        self.face.media = self.chat.media
        self.qq_window = None
        if env.get("QQ_WS_URL"):
            qq = QQ(self.chat, env["QQ_WS_URL"], env.get("QQ_ACCESS_TOKEN", ""), env["QQ_USER_ID"])
            self.chat.add(qq)
            self.qq_window = Window(qq, self.models, env["QQ_WINDOW_URL"], transport)
            self.qq_window.register(self.hands)
            self.chat.room(Place(f"qq:private:{env['QQ_USER_ID']}", "QQ", "私聊", self.him),
                           env["QQ_USER_ID"], env["QQ_USER_ID"])
        if env.get("DISCORD_TOKEN"):
            self.chat.add(Discord(self.chat, env["DISCORD_TOKEN"], env["DISCORD_USER_ID"]))
        self.chat.connect(app, self.seeing, self.hands)
        self.chat.sleeping = self.body.sleeping
        self.body.sleep_changed.append(self.face.sleep_changed)
        self.body.sleep_changed.append(self.chat.sleep)
        self.hands.him = self.him
        self.hands.his = lambda item: item.place.id in ("face", *self.chat.mine()) and item.who not in ("", "我")
        self.hands.request_owner = lambda item: self.hands.his(item) or self.chat.is_his(item)
        self.hands.alarms.append(self.body.alarm)
        app.heart.changed = self.activity
        self.hands.changed_activity = self.activity
        self.hands.exert = self.body.hand_work
        app.finished.append(self.moved)
        self.monitor = Feed(self.store, clock, self.models, self.look)
        self.exit = None
        self.pastimes = None
        if env.get("SANDBOX_URL"):
            self.exit = Exit(env, self.store, clock, self.models, self.private, self.check_file, self.asks,
                             self.seeing.pictures, self.hands, self.face.senses.hear, transport)
            self.exit.remote.opened.append(self.seeing.focus)
            self.pastimes = Pastimes(self.exit.remote.call, self.exit.remote.file, self.store, clock, self.seeing, self.face.push,
                                     self.him, env["PLAY_URL"], env["PLAY_TOKEN"], env.get("HOST", "127.0.0.1"),
                                     self.hands.ledger, app.files, self.exit.remote.sites, self.exit.remote.site, env["SITES_URL"])
            self.pastimes.connect(app)
            self.exit.remote.completed.append(self.pastimes.completed)
            self.hands.queue.completed.append(self.pastimes.finished)

    async def start(self):
        await self.app.start()
        if self.exit:
            await self.exit.start()
            await self.pastimes.refresh("chess", "walks", "sites")
        await self.hands.start()
        self.seeing.start()
        self.chat.start()

    async def run(self):
        async with self.monitor, asyncio.TaskGroup() as group:
            for part in filter(None, (self.app.heart, self.face, self.hands, self.monitor, self.exit, self.pastimes)):
                group.create_task(part.run())

    async def close(self):
        await self.hands.close()
        if self.exit:
            await self.exit.close()
        await self.seeing.close()
        if self.qq_window:
            await self.qq_window.close()
        await self.chat.close()
        await self.memory.close()
        await self.app.close()

    # 各块互相要的

    async def disconnected(self, text):
        await self.face.disconnected(text)

    async def note(self, text):
        await self.face.note(text)

    async def recall(self, what):
        return await self.memory.recall(what)

    async def stroke(self, seconds):
        return self.body.stroke(seconds)

    async def check_file(self, name, data):
        return await self.chat.media.check_bytes(self.private, name, data)

    def recordings(self, source):
        return self.face.sound_files(source) + [file for kind, file in self.chat.media.attachments(source) if kind == "voice"]

    async def private(self, text, images=(), before=""):
        """要给外人看到的字和图，只对照私事.txt 查有没有带出他的私事。before：那个窗口里前面聊的。"""
        secrets = [line for line in self.secrets.read_text(encoding="utf-8").splitlines() if line.strip()] if self.secrets.exists() else []
        content = [*([{"type": "text", "text": text}] if text else []),
                   *({"type": "image", "file": f, "resolution": "low"} for f in images)]
        return await check_privacy(self.models, content, secrets, before)

    async def moved(self, spent):
        """记下这一轮在做什么，忙不忙由实际活动决定。"""
        kinds = {g.item.place.kind for g in spent.given if g.mode == "original"}
        if kinds & {"当面", *CHAT} or any(isinstance(a, (Say, Type)) for a in spent.turn.actions):
            self.kind = "在聊天"
        else:
            self.kind = "在逛逛" if kinds - {"手上"} else "歇着"

    def activity(self):
        busy = (self.app.heart.busy or self.hands.working or self.face.mouth.tasks or self.face.mouth.saying
                or self.seeing.typing.tasks or self.seeing.typing.active
                or any(j["state"] == "running" for j in self.hands.queue.jobs.values()))
        self.body.activity("busy" if busy else "rest")

    async def status(self):
        """给他的客户端看的几样。"""
        frame = self.monitor.sample()
        running = [j["at"] for j in frame["jobs"] if j["state"] == "running"]
        since = self.body.state["slept"] if self.body.sleeping else (running[0] if running else 0)
        return {k: frame[k] for k in ("doing", "scene", "feeling", "levels", "spent", "asks")} | {"since": since}

    def look(self):
        """她现在的样子，监视器一分钟记一次。"""
        now, levels, jobs = self.clock.now(), self.body.levels, list(self.hands.queue.jobs.values())
        making = any(j["state"] == "running" for j in jobs)
        troubles = list(self.seeing.typing.troubles)
        for job in self.hands.ledger.recent("job", config.HAND_KEEP):
            tool = self.hands.tools.get(job["tool"])
            if tool and tool.sends and job["state"] in ("failed", "uncertain"):
                troubles.append((job["at"], f"{tool.description} {job['result']}"))
        return {"kind": "睡着了" if self.body.sleeping else "在做东西" if making else self.kind, "doing": self.doing(),
                "scene": self.scene(),
                "feeling": describe(feelings(levels, now)), "asks": list(self.asks.values()), "online": self.face.online,
                "levels": {"stamina": levels.stamina, "energy": levels.energy, "clutter": levels.clutter},
                "night": [(hour + levels.phase) % 24 for hour in (config.BODY_NIGHT_START, config.BODY_WAKE_HOUR)],
                "jobs": [{k: j[k] for k in ("want", "state", "at")} for j in jobs],
                "troubles": sorted(t for t in troubles if t[0] > now - config.TROUBLE_SECONDS)}

    def doing(self):
        if self.body.sleeping:
            return "睡着了"
        making = [j["want"] for j in self.hands.queue.jobs.values() if j["state"] == "running"]
        if making:
            return f"在忙：{making[0]}"
        looking = [label for id, (_, label) in self.seeing.focused.items() if self.seeing.looking(id)]
        return f"在看{looking[-1]}" if looking else "闲着"

    def scene(self):
        """屋里画她哪种样子，客户端和监视器照这个挑图。"""
        if self.body.sleeping:
            return "asleep"
        for job in self.hands.queue.jobs.values():
            made = config.SCENE_MAKING.get(job["tool"].split("__")[0])
            if made and job["state"] == "running":
                return made
        looking = [id for id in self.seeing.focused if self.seeing.looking(id)]
        if looking:
            return config.SCENE_LOOKING.get(looking[-1], config.SCENE_LOOKING.get(looking[-1].split(":")[0], "phone"))
        return "rest" if self.body.levels.stamina < config.SCENE_TIRED else "idle"
