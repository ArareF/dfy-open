"""硬性条件、心脏：条件放行、跳前拦截、忙完再跳和退避。"""
import asyncio

from . import config
from .things import Unavailable


class Heart:
    def __init__(self, clock, tick, replay, interval, last, disconnected):
        self.clock, self.tick, self.replay = clock, tick, replay
        self.interval, self.last, self.disconnected = interval, last, disconnected
        self.conditions, self.before, self.ready = [], [], []
        self.wake = asyncio.Event()
        self.busy = False
        self.changed = lambda: None

    def poke(self):
        self.changed()
        self.wake.set()

    async def run(self):
        await self.replay()
        boot, retry, delay = True, False, config.RETRY_FIRST
        while True:
            self.wake.clear()
            ready = all([await check() for check in self.ready])
            due = boot or retry
            if ready and not due:
                for check in self.conditions:
                    if await check():
                        due = True
                        break
            allowed = ready and due
            if allowed:
                for check in self.before:
                    if not await check():
                        allowed = False
                        break
            if allowed:
                try:
                    self.busy = True
                    self.changed()
                    await self.tick()
                except Unavailable:
                    self.busy = False
                    self.changed()
                    if not retry:
                        await self.disconnected("她现在连不上。")
                    retry = True
                    await self.clock.sleep(delay)
                    delay = min(delay * config.RETRY_FACTOR, config.RETRY_MAX)
                    continue
                finally:
                    self.busy = False
                    self.changed()
                boot, retry, delay = False, False, config.RETRY_FIRST
            deadline = self.last() + self.interval()
            if deadline <= self.clock.now():
                deadline = self.clock.now() + self.interval()
            await self.clock.wait(self.wake, deadline)
