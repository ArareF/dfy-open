"""创作时只把等待画师、作曲和动图服务的那一步交给线程。

工具在主循环里 yield 一次请求。拿到结果才继续原来的工具代码，顺延、记账、写作品、
排队通知都在主循环。同一种创作同时只接一件，避免群额度未落账时重复受理。
"""

import logging
from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import datetime
from queue import Empty, SimpleQueue
from threading import Thread

from .. import events as ev
from ..animate import AnimateError
from ..compose import ComposeError
from ..kernel.stimuli import Level
from ..paint import PaintError
from ..speech import stamp
from ..tools import Result
from . import Organ

_NAMES = {ev.DRAW: "画画", ev.COMPOSE: "作曲", ev.ANIMATE: "做动图"}
log = logging.getLogger(__name__)
Request = Callable[[], dict]
Steps = Generator[Request, dict, str | Result]


@dataclass
class _Job:
    steps: Steps
    request: Request
    seq: int

    def advance(self, answer: dict | Exception) -> str | Result | None:
        try:
            self.request = self.steps.throw(answer) if isinstance(answer, Exception) else self.steps.send(answer)
        except StopIteration as done:
            return done.value
        return None  # 换下一家


def _request(call: Request) -> dict | Exception:
    try:
        return call()
    except Exception as exc:
        # 跨线程原样交回，由主循环在 yield 处重新抛出，只有工具认识的服务错误才会被处理。
        return exc


class Creation(Organ):
    name = "创作"

    def __init__(self, core, replay: Callable[[], ev.Event | None] | None):
        super().__init__(core)
        self._replay = replay
        self._jobs: dict[str, _Job] = {}
        self._answers: SimpleQueue[tuple[str, dict | Exception]] = SimpleQueue()

    def start(self, kind: str, steps: Steps) -> str | Result:
        name = _NAMES[kind]
        if kind in self._jobs:
            return f"上一件还在{name}，这次没另开。做好了会告诉我。"
        job = _Job(steps, next(steps), 0)
        if not self.core.media_async:  # 旧档案的工具当场交回结果
            while (result := job.advance(_request(job.request))) is None:
                pass
            return result
        job.seq = self.rec(ev.MEDIA_TASK, {"op": "start", "kind": kind}).seq
        self._jobs[kind] = job
        self._submit(kind, job.request)
        return f"已经开始{name}了。我可以先做别的，结果回来就会知道。"

    def _submit(self, kind: str, call: Request) -> None:
        if self._replay is not None:
            return
        answers, wake = self._answers, self.core.inbox.wake

        def run():
            answers.put((kind, _request(call)))
            wake.set()

        Thread(target=run, name=kind, daemon=True).start()

    def _ready(self, stopping: bool) -> dict | None:
        event = self._replay()
        if event is not None and event.kind == ev.MEDIA_TASK:
            p = event.payload
            if p["op"] == "ready" and p["stopping"] == stopping and p["kind"] in self._jobs:
                return p
        return None

    def next_at(self) -> datetime | None:
        if not self._jobs:
            return None
        if self._replay is not None:
            ready = self._ready(False)
            return datetime.fromisoformat(ready["sense_at"]) if ready else None
        return None if self._answers.empty() else self.clock.now()

    def sense(self, now: datetime) -> None:
        self._collect(now, stopping=False)

    def shutdown(self, now: datetime) -> None:
        self._collect(now, stopping=True)
        # 未确认的请求可能已经计费。停机时不再顺延，重启时也不重新提交。
        self._jobs.clear()

    def boot(self) -> None:
        for kind, seq in self.state.media_running:
            self._finish(kind, seq, "上次中途断开了，没能确认结果，没有重新提交。", broken=True)

    def save_failed(self, kind: str, record: dict, reason: str) -> str:
        """已经生成，费用和群额度都照算。不能拿不存在的路径去发图，也不能换一家再付一次。"""
        self.rec(kind, {k: v for k, v in record.items() if k != "path"} | {"save_error": reason})
        return f"已经生成，但本地保存失败（{reason}），没放进工作室，没有重新提交。"

    def _collect(self, now: datetime, *, stopping: bool) -> None:
        while self._jobs:
            # 收到私信、处理其他器官和保存作品都要花时间。按进这一圈的时刻交回，不能拿落盘时刻排队。
            if self._replay is not None:
                ready = self._ready(stopping)
                if not ready or (not stopping and datetime.fromisoformat(ready["sense_at"]) > self.clock.now()):
                    return
                kind, sense_at = ready["kind"], ready["sense_at"]
                error = ready.get("request_error")
            else:
                try:
                    kind, answer = self._answers.get_nowait()
                except Empty:
                    return
                sense_at = now.isoformat()
                error = None
                if isinstance(answer, Exception) and not isinstance(answer, (PaintError, ComposeError, AnimateError)):
                    # 服务响应出错但拿不到可靠的用量，留痕并停止这一件。数据库和回放异常不经过这里。
                    log.error("后台创作 %s 请求异常", kind, exc_info=answer)
                    error = type(answer).__name__
            job = self._jobs[kind]
            receipt = {"op": "ready", "kind": kind, "id": job.seq, "sense_at": sense_at, "stopping": stopping}
            if error:
                self.rec(ev.MEDIA_TASK, receipt | {"request_error": error})
                self._finish(kind, job.seq, f"请求出错（{error}），没能确认结果，没有重新提交。", broken=True)
                del self._jobs[kind]
                continue
            self.rec(ev.MEDIA_TASK, receipt)
            if self._replay is not None:
                answer = _request(job.request)
            result = job.advance(answer)
            if result is not None:
                self._finish(kind, job.seq, result)
                del self._jobs[kind]
            elif not stopping:
                self._submit(kind, job.request)

    def _finish(self, kind: str, seq: int, result: str | Result, *, broken: bool = False) -> None:
        output = result if isinstance(result, Result) else Result(result)
        with self.rec.atomic():
            self.rec(ev.MEDIA_TASK, {"op": "broken" if broken else "done", "kind": kind, "id": seq})
            text = output.text.removeprefix(kind + " ")
            self.offer(stamp(self.clock.now(), f"{_NAMES[kind]}：{text}"), Level.PLAIN, "result",
                       images=output.images)
