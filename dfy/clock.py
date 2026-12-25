"""时钟。编排核心只通过注入的时钟拿时间，测试里用模拟时钟快进。时间一律是带时区的 UTC。"""

import threading
from datetime import datetime, timezone
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...

    def wait_until(self, t: datetime, wake: threading.Event) -> None:
        """等到 t，或者 wake 被置位（来了外部事件）。"""


class RealClock:
    """墙钟。墙钟往回跳（NTP 校时）时停在上一次给出的时间，等它追上来：事件表的时间不许倒流（dfy/events.py），
    倒流一次主循环就崩，重启了还会接着崩。Discord 的线程也读它，所以加锁。"""

    def __init__(self):
        self._last = datetime.min.replace(tzinfo=timezone.utc)
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            self._last = max(self._last, datetime.now(timezone.utc))
            return self._last

    def not_before(self, t: datetime) -> None:
        """重启时接上事件表最后一条的时间：停机期间墙钟往回跳过，也不会写出比它早的事。"""
        with self._lock:
            self._last = max(self._last, t)

    def wait_until(self, t: datetime, wake: threading.Event) -> None:
        seconds = (t - self.now()).total_seconds()
        if seconds > 0:
            wake.wait(seconds)
        wake.clear()


class SimClock:
    def __init__(self, start: datetime):
        if start.tzinfo is None:
            raise ValueError("模拟时钟的起点必须带时区")
        self._now = start.astimezone(timezone.utc)

    def now(self) -> datetime:
        return self._now

    def wait_until(self, t: datetime, wake: threading.Event) -> None:
        if t > self._now:
            self._now = t.astimezone(timezone.utc)
