"""谁接谁，只写在这里。"""
from dataclasses import replace

from .brain import Brain
from .heart import Heart
from .llm import Models
from .received import Received
from .store import Store
from .things import Given


class Wiring:
    def __init__(self, data, soul, clock, keys, outlets, interval, disconnected, transport=None):
        """data：运行时的数据。soul：人格和说话方式的文件夹。outlets：Say、Type 等各交给谁。
        interval：多久自己跳一次。disconnected：她连不上了，告诉他那边。"""
        self.files = data / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self.store = Store(data / "dfy.sqlite3")
        self.clock, self.soul, self.outlets = clock, soul, outlets
        self.models = Models(clock, self.store.record_call, keys, self.files, transport)
        self.received = Received()
        self.finished = []
        self.select = self.originals
        self.opening = self.read_soul
        self.brain = Brain(self.store, clock, self.models, lambda: self.select(), self.render, lambda: self.opening())
        self.heart = Heart(clock, self.tick, self.dispatch, interval, lambda: self.brain.state["last"], disconnected)
        self.heart.conditions += [self.directed, self.idle]

    async def start(self):
        if not self.brain.state:
            await self.brain.open_session(await self.opening())

    async def read_soul(self):
        return "\n\n".join(p.read_text(encoding="utf-8") for p in sorted(self.soul.glob("*.md")))

    async def originals(self):
        return tuple(Given(item) for item in self.store.pending())

    async def directed(self):
        return any(a.directed and a.mark == "unseen" for a in self.store.pending())

    async def idle(self):
        return self.clock.now() - self.brain.state["last"] >= self.heart.interval()

    def arrive(self, item):
        """来了一样东西。"""
        self.store.add(replace(item, mark="seen") if item.who == "我" else item)
        self.heart.poke()

    def spoken(self, item):
        """嘴巴放完了一句。"""
        self.store.spoken(item)
        self.heart.poke()

    async def render(self, given, now, last, offline):
        return await self.received.render(given, now, last, offline, self.store.speech(last))

    async def tick(self):
        spent = await self.brain.step()
        for callback in self.finished:
            await callback(spent)
        await self.dispatch()

    async def dispatch(self):
        for delivery in self.store.deliveries():
            if await self.outlets[type(delivery.action)](delivery) is not False:
                self.store.sent(delivery.id)

    async def close(self):
        self.store.touch(self.brain.state["id"], self.clock.now(), self.brain.offline)
        await self.models.close()
        self.store.close()
