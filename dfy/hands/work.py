"""一件件事怎么存、怎么排、怎么做。对应「排着做」「做完了吗」「作品」。"""
import asyncio
import json
import traceback
from dataclasses import asdict, dataclass, replace
from typing import Awaitable, Callable, Literal
from uuid import uuid4

from ..store import dump
from ..things import Arrived, Refused, Rejected, Unavailable, Withheld

UNREAD = "有一份工具结果，这会儿看不了。"


@dataclass(frozen=True)
class Work:
    file: str  # 存在哪
    description: str  # 做出来是什么样


@dataclass(frozen=True)
class Outcome:
    text: str  # 直接给她看的话
    state: Literal["done", "failed", "question", "uncertain"] = "done"
    seen: bool = False  # 她自己打开就看得到，或者只是给手用的，不用再告诉她
    images: tuple[str, ...] = ()  # 给她看的图，data/files 里的文件名
    works: tuple[Work, ...] = ()
    note: str = ""  # 只给手看的，比如编号
    outside: bool = False  # 外面来的内容，给她之前要查有没有藏着指令
    receipt: tuple[str, ...] = ()  # 轮询结果落盘后，下一次带回工具确认
    urgent: bool = False  # 马上告诉她，不等下次心跳


def refused(error):
    return Outcome(str(error), "failed", urgent=isinstance(error, Withheld))


@dataclass(frozen=True)
class Call:
    id: str  # 同一件事重试时不变
    want: str
    text: str  # 她写好要发的字
    items: dict[str, Arrived]  # 参数里挑中的原文
    works: dict[str, dict]  # 参数里挑中的作品


async def unknown(call, args):
    return Outcome("刚才那件事说不准成没成。", "uncertain")


async def unread(outcome):
    return replace(outcome, text=UNREAD, note="", images=(), outside=False,
                   works=tuple(Work(work.file, "") for work in outcome.works))


@dataclass(frozen=True)
class Tool:
    """参数里用固定的名字：where 是窗口，reply_to 是回哪一条，source 是拿哪条原文或哪件作品，text 填 $原话，她没单独写就照抄想做的事里那一句。"""
    name: str
    description: str
    parameters: dict  # 参数名 → 说明，或者整段 JSON schema
    run: Callable[[Call, dict], Awaitable[Outcome]]
    required: tuple[str, ...] = ()
    slow: bool = False  # 在后台做
    sends: bool = False  # 会发到外面，说不准时不重做
    awaited: bool = False  # 她等着结果，做好马上告诉她
    lane: str = ""  # 同一家的排队，不写就按工具名
    look: Callable[[Call, dict], Awaitable[Outcome]] = unknown  # 看一眼成没成，不重发
    stop: Callable[[Call], Awaitable[bool | None]] | None = None  # 叫停的时候，让那边也停。交回 False 是还什么都没发出去
    usage: str = ""  # 用法跟着程序换，交给手，不给她看


class Ledger:
    """手的存盘：交代的事、一步步在做的、记事、作品，各是一行。"""

    def __init__(self, store):
        self.db = store.db
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS hands (kind TEXT, id TEXT, open INTEGER, raw TEXT, PRIMARY KEY (kind, id));
            CREATE INDEX IF NOT EXISTS hands_open ON hands(kind, open);
            CREATE TABLE IF NOT EXISTS hands_said (raw TEXT);
        """)

    def put(self, kind, row, open=True):
        with self.db:
            self.db.execute("INSERT INTO hands VALUES (?, ?, ?, ?) ON CONFLICT(kind, id) "
                            "DO UPDATE SET open=excluded.open, raw=excluded.raw", (kind, row["id"], open, dump(row)))

    def get(self, kind, id):
        row = self.db.execute("SELECT raw FROM hands WHERE kind=? AND id=?", (kind, id)).fetchone()
        return json.loads(row["raw"]) if row else {}

    def open(self, kind):
        return [json.loads(r["raw"]) for r in self.db.execute(
            "SELECT raw FROM hands WHERE kind=? AND open ORDER BY rowid", (kind,))]

    def recent(self, kind, count):
        return [json.loads(r["raw"]) for r in self.db.execute(
            "SELECT raw FROM hands WHERE kind=? ORDER BY rowid DESC LIMIT ?", (kind, count))]


class Queue:
    def __init__(self, ledger, clock, tools, call, tell, finished, admit):
        """call(job) 备好这件事要用的；tell(text, urgent, images, outside, 哪一件) 告诉她；finished(job) 慢的做完了。"""
        self.ledger, self.clock, self.tools = ledger, clock, tools
        self.call, self.tell, self.finished = call, tell, finished
        self.admit = admit
        self.jobs, self.tasks = {}, {}
        self.completed = []  # async (job, outcome)：作品入账后通知网页
        self.check = unread  # 出口接入同一份外来内容检查

    def start(self):
        self.jobs = {}
        for job in self.ledger.open("job"):
            tool = self.tools.get(job["tool"])
            if not tool or job["state"] == "uncertain":  # 工具已经换掉的、早就告诉过她说不准的，都不留着
                self.ledger.put("job", job, False)
                continue
            self.jobs[job["id"]] = job
            if job["state"] == "running":
                # 上次做到一半没了：会发到外面的先看一眼，别的重做
                sends = tool.sends
                job["state"] = "uncertain" if sends else "queued"
                if sends and tool.slow:
                    self._launch(job)
        self.pump()

    def add(self, id, request, name, args, after=""):
        """after：做好以后接着办什么，跟着这件一起存。"""
        job = self.jobs.get(id) or self.ledger.get("job", id)
        if not job:
            job = {"id": id, "want": request["want"], "text": request["text"], "tool": name, "args": args, "after": after,
                   "state": "queued", "result": "", "front": 0, "at": self.clock.now(),
                   "origins": request.get("origins", ())}
            self.jobs[id] = job
            self._save(job)
        return job

    def _save(self, job):
        open = job["state"] in ("queued", "running")
        self.ledger.put("job", job, open)
        if not open:
            self.jobs.pop(job["id"], None)

    def _lane(self, job):
        lane = self.tools[job["tool"]].lane or job["tool"]
        if lane == "drawing" and job["args"].get("skip_codex"):
            return lane + ":skip_codex"
        return lane + ":" + job["args"].get("where", "") if lane == "chat" else lane

    def pump(self):
        busy = {self._lane(self.jobs[id]) for id in self.tasks}
        for job in sorted(self.jobs.values(), key=lambda j: -j["front"]):
            if job["state"] == "queued" and self.tools[job["tool"]].slow and self._lane(job) not in busy:
                busy.add(self._lane(job))
                self._launch(job)

    def _launch(self, job):
        async def run():
            try:
                await self.execute(job)
            finally:
                del self.tasks[job["id"]]
        self.tasks[job["id"]] = asyncio.create_task(run())
        self.tasks[job["id"]].add_done_callback(lambda task: task.cancelled() or task.result() or self.pump())

    async def execute(self, job):
        """做这一步，交回给手看的结果。"""
        # 说不准的只有重启后还在清单上的才去看，了结了的不再看
        if job["state"] != "queued" and not (job["state"] == "uncertain" and job["id"] in self.jobs):
            return job["result"]
        tool = self.tools[job["tool"]]
        starting = job["state"] == "queued"
        job["state"] = "running"
        self._save(job)
        got = await self._try(job, tool, tool.run if starting else tool.look, starting)
        if starting and tool.sends and got.state == "uncertain":
            # 自己再看一眼。还看不出来就照实告诉她，这件到此为止
            looked = await self._try(job, tool, tool.look)
            got = replace(looked, works=got.works + looked.works)
        if got.outside:
            got = await self.check(got)
        works = [asdict(w) | {"id": uuid4().hex, "wanted": job["want"], "at": self.clock.now(),
                              "complete": got.state == "done"} for w in got.works]
        for work in works:
            self.ledger.put("work", work)
        job["state"] = got.state
        job["result"] = "\n".join(filter(None, [got.text, got.note, *(f"作品编号 {w['id']}" for w in works)]))
        self._save(job)
        for completed in self.completed:
            await completed(job, got)
        if got.state != "done" or not got.seen:
            urgent = got.urgent or (bool(works) or tool.awaited if got.state == "done" else tool.awaited or not tool.sends)
            words = job["args"].get("text", "") if tool.sends and got.state != "done" else ""
            told = self.tell(f"「{words}」：{got.text}" if words else got.text, urgent, got.images, got.outside, job["id"])
            if got.images:
                job["result"] += f"\n图的编号 {told}"  # 手拿这个编号就能发
                job["images"], job["source"] = got.images, told
                self._save(job)
        if tool.slow and got.state == "done":
            self.finished(job)  # 还有后面的就接着办，办完一起告诉她
        return job["result"]

    async def _try(self, job, tool, act, starting=False):
        try:
            if starting:
                await self.admit(job)
            return await act(self.call(job), job["args"])
        except Refused as error:
            return refused(error)
        except (Unavailable, Rejected, OSError, TimeoutError):
            return await unknown(job, {}) if tool.sends else Outcome(f"「{job['want']}」没做成，刚才没连上。", "failed")
        except Exception:  # 各家的工具什么错都出得来，不能带倒她
            traceback.print_exc()
            return await unknown(job, {}) if tool.sends else Outcome(f"「{job['want']}」没做成。", "failed")

    async def cancel(self, job):
        task = self.tasks.get(job["id"])
        sent = task and self.tools[job["tool"]].sends
        if task:
            task.cancel()
            await asyncio.wait([task])
        if job["state"] not in ("queued", "running", "uncertain"):
            return "刚好做完了。"
        if task and self.tools[job["tool"]].stop:
            sent = await self.tools[job["tool"]].stop(self.call(job)) is not False and sent
        job["state"] = "uncertain" if sent else "cancelled"
        self._save(job)
        self.pump()
        return "停下了，不过刚才那下说不准发出去没有。" if sent else "停下了。"

    def hurry(self, job):
        job["front"] = max(j["front"] for j in self.jobs.values()) + 1
        self._save(job)

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
