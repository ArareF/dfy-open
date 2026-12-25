"""记录员：唯一往事件表写东西的地方（第 9 节）。"""

from contextlib import contextmanager
from typing import Callable

from . import checkpoint, config, events as ev
from .clock import Clock
from .events import EventLog
from .state import State, apply


class Recorder:
    """唯一往事件表写东西的地方；每写一条就把它折进内存里的状态视图。"""

    def __init__(self, log: EventLog, clock: Clock, *, checkpoints: bool = False):
        self.log = log
        self.clock = clock
        self._checkpoints = checkpoints and log.can_checkpoint
        self.state, self._seen = checkpoint.load(log) if self._checkpoints else (State(), 0)
        self._next_checkpoint = self._seen + config.CHECKPOINT_EVENTS
        # 每写进一条就调一次（写进去、折进状态以后）：常驻入口（dfy/__main__.live）接到存活信号上，
        # 有事件在写就说明主循环还在推进
        self.on_write: Callable[[ev.Event], None] = lambda e: None
        self.sync()

    def sync(self) -> None:
        """把别的进程追加的事件（比如放回误删的条目、放开病了的她）按顺序折进状态。"""
        for e in self.log.since(self._seen):
            self._fold(e)
        self._maybe_checkpoint()

    def _maybe_checkpoint(self) -> None:
        # 一整批提交后才保存。写失败也等下一个间隔再试，避免故障期间每写一条都重试。
        if self._checkpoints and self._seen >= self._next_checkpoint and self.log.can_checkpoint:
            self._next_checkpoint = self._seen + config.CHECKPOINT_EVENTS
            checkpoint.save(self.log, self._seen, self.state)

    def _fold(self, e: ev.Event) -> None:
        self.state = apply(self.state, e)
        self._seen = e.seq

    def __call__(self, kind: str, payload: dict) -> ev.Event:
        # 先折叠、折得进去才提交：写入方的格式错了（比如漏了字段）就在入档前抛出来。
        # 写进去就改不了了，之后每次写入、每次重启都会在这一条上折叠出错。
        # 整个在一个写事务里：别的进程（放开病了的她、手动调指针等）插不到 sync 和这一条之间
        with self.log.writing():
            self.sync()
            e = self.log.append(self.clock.now(), kind, payload)
            state = apply(self.state, e)
        self.state, self._seen = state, e.seq
        self.on_write(e)
        self._maybe_checkpoint()
        return e

    @contextmanager
    def atomic(self):
        """这期间写的几条要么一起写进去，要么一条都不留（EventLog.atomic）；回滚了，内存状态也退回这一批之前。"""
        state, seen = self.state, self._seen
        try:
            with self.log.atomic():
                yield
        except BaseException:
            self.state, self._seen = state, seen
            raise
        self._maybe_checkpoint()

    def model_call(self, record: dict) -> None:
        record = dict(record)
        io = record.pop("io", None)
        if io is not None:
            self(ev.MODEL_IO, {"role": record["role"], "provider": record["provider"]} | io)
        self(ev.MODEL_CALL, record)

    def perceiver_switch(self, frm: str, to: str, error: str) -> None:
        self(ev.PERCEIVER_SWITCH, {"from": frm, "to": to, "error": error})
