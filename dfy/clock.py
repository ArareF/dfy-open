"""心脏和各块共用的时钟。"""
import asyncio
import heapq
import itertools
import time


class Clock:
    def now(self) -> float:
        return time.time()

    async def sleep(self, seconds: float):
        await self.until(self.now() + seconds)

    async def until(self, when: float):
        await asyncio.sleep(max(0, when - self.now()))

    async def wait(self, event: asyncio.Event, when: float):
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(event.wait()), group.create_task(self.until(when))]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in tasks:
                task.cancel()


class FakeClock(Clock):
    def __init__(self, now: float):
        self.time = now
        self.waiters = []
        self.order = itertools.count()

    def now(self) -> float:
        return self.time

    async def until(self, when: float):
        if when > self.time:
            future = asyncio.get_running_loop().create_future()
            heapq.heappush(self.waiters, (when, next(self.order), future))
            await future

    async def advance(self, seconds: float):
        target = self.time + seconds
        while self.waiters and self.waiters[0][0] <= target:
            when, _, future = heapq.heappop(self.waiters)
            self.time = max(self.time, when)
            if not future.done():
                future.set_result(None)
                await asyncio.sleep(0)
        self.time = target
        await asyncio.sleep(0)
