"""手：接下她想做的事，一件件去办，办完说真发生了什么。"""
import asyncio
import json
import math
from dataclasses import asdict, replace
from uuid import uuid4

from .. import config
from ..brain import length, skip_latest
from ..llm import calls, function
from ..received import local, quoted
from ..store import arrived, dump
from ..things import Arrived, Place, Refused, Rejected, Send, Unavailable, Want
from .privacy import Permission, check_privacy
from .tools import STATES, Builtins
from .work import Call, Ledger, Outcome, Queue, Tool, Work

ORIGINAL = "$原话"
AFTER = {"after": f"做好以后还要接着办的事，写全：发到哪儿、怎么发。要用她写好的字，就在里面写 {ORIGINAL}。没有就不写"}
APPROVED = {"approved": "他点头的那一条的编号，还没问过他就不写"}  # 要先问过他的工具，参数里带上这个
PLACE = Place("hands", "", "手上", "")
HIDDEN = {"type": "text", "text": "有一段看不了"}

OPENING = f"""你是她的手。她说想做什么，你用工具去办。
一次说了几件就全办，没说的不多做。拿不准就问她，不猜。
她看到的原文会给你，前面的编号只给你挑，窗口编号也是。
她要发出去的字已经写好了，text 只填 {ORIGINAL}，会原样带过去。没单独写、但想做的事里写着那句话的，text 就照抄那一句，一个字不改。
慢的交代下去就行，结果会直接给她，接着办别的，不用守着。做好以后还有下一步的，写进那一步的 after，到时候会把结果和这句话给你；没写就到此为止。
聊天里的话和图按你叫的顺序发，不用等前一条。图和作品的编号都能填进 source 直接发。
查新闻、资料、文章或先找链接，优先用 web_search 和 web_fetch；搜图、识图查出处优先用 web_image_search；需要登录、刷推/B站/油管、看视频或点网页按钮，才去那个网站上办，一趟把要办的写全。
没做成就停下，不自己重试。工具回的才是真的。
发消息时顺便看一眼：她的话里说了自己接下来要去做什么、又没交代去办的，发的同时用 note 记一条。what 只写要做的事，不带「她要」「她说」。
说现在就去的、没说什么时候的，when 都填现在的时间；说过一会儿、几点再做的，when 按那个时间填。只记，不替她去做。
已经在办的、后面排着的、本子上已经记了的，不记。
随口一说的（先歇会儿、去睡了、回头再说）、已经做完的、让别人去做的、只是在聊以后的，都不记。
之后她交代去办的事，正好是本子上记着的那件，就顺手用 cross 划掉。
"""


def _restore_messages(rows):
    """旧版到步数上限时，下一件交代会插在工具调用和回执之间。按编号归位，不重做。"""
    messages = []
    pending = set()
    for row in rows:
        message = json.loads(row["raw"])
        if message["role"] == "assistant":
            pending = {call["id"] for call in message.get("tool_calls", ())}
            position = len(messages) + 1
        if message["role"] == "tool" and message["tool_call_id"] in pending:
            messages.insert(position, message)
            pending.remove(message["tool_call_id"])
            position += 1
        else:
            messages.append(message)
    return messages


def check(schema, args):
    """模型填的参数对不对。"""
    for name in schema.required:
        if name not in args:
            raise ValueError(f"少了 {name}")
    for name, value in args.items():
        if name not in schema.parameters:
            raise ValueError(f"没有 {name} 这个参数")
        spec = schema.parameters[name]
        if isinstance(spec, str) and not isinstance(value, str):
            raise ValueError(f"{name} 要写成字")
        if isinstance(spec, dict) and spec.get("type") == "integer" and not isinstance(value, int):
            raise ValueError(f"{name} 要写成整数")
        if isinstance(spec, dict) and value not in spec.get("enum", [value]):
            raise ValueError(f"{name} 只能是 {spec['enum']}")


class Hands:
    def __init__(self, store, clock, models, recall):
        """recall(想找什么) 异步交回旧事。"""
        self.store, self.clock, self.models = store, clock, models
        self.ledger = Ledger(store)
        self.tools = {}
        self.him = ""  # 他的名字
        self.his = lambda item: False  # 这一条是不是他亲口说的
        self.request_owner = lambda item: self.his(item)  # 群里也按账号认他
        self.alarms = []  # 记事本到点时叫，async ()
        self.queue = Queue(self.ledger, clock, self.tools, self._call, self.tell, self._continue, self._limit)
        self.builtins = Builtins(self.ledger, clock, self.queue, recall, self._due)
        for tool in self.builtins.tools():
            self.register(tool)
        self.messages = _restore_messages(store.db.execute("SELECT raw FROM hands_said ORDER BY rowid"))
        # view：她最近一轮看到的；new：她看过、还没给手看的
        self.state = store.get("hands", {"view": [], "new": [], "fresh": True})
        self.event = asyncio.Event()
        self.working = False
        self.undone = set()  # 这一件里填错了、还没做成的：会发到外面的是 True，别的是 False
        self.changed_activity = self.poke = lambda: None
        self.exert = lambda read_chars, write_chars: None
        self.queue.completed.append(self._completed)
        store.db.execute("CREATE TABLE IF NOT EXISTS hands_seen (id TEXT PRIMARY KEY, raw TEXT)")
        store.db.execute("CREATE TABLE IF NOT EXISTS hands_quota (id TEXT, place TEXT, kind TEXT, at REAL, PRIMARY KEY(id, place))")

    def register(self, tool: Tool):
        """登记或者换掉一个工具，下一步就用新的。"""
        if tool.slow and (tool.awaited or not tool.sends):  # 做出东西、带回东西的，才有拿着结果接着办的事
            tool = replace(tool, parameters=tool.parameters | AFTER)
        self.tools[tool.name] = tool

    def manuals(self):
        """工具的用法，有变的补在后面。"""
        told = self.state["manuals"]
        fresh = {t.name: t.usage for t in self.tools.values() if t.usage and told.get(t.name) != t.usage}
        if fresh:
            self._say({"role": "user", "content": "工具现在的用法：\n" + "\n".join(f"{k}：{v}" for k, v in fresh.items())})
            told.update(fresh)
            self.store.put("hands", self.state)

    def connect(self, app):
        app.outlets[Want] = app.outlets[Send] = self.accept
        self.poke = app.heart.poke
        app.brain.changed.append(self.changed)
        app.finished.append(self.saw)
        self.arrive = app.arrive

    # 她那边来的

    async def saw(self, spent):
        given = [[g.item.id, g.mode, g.notice] for g in spent.given if g.item.place != PLACE or g.item.images]
        with self.store.db:
            self.store.db.executemany("INSERT OR REPLACE INTO hands_seen VALUES (?, ?)",
                                     [(g.item.id, dump(asdict(g.item))) for g in spent.given if g.mode == "original"])
        if given:
            self.state["view"] = given
            self.state["new"] = given if self.state["fresh"] else self.state["new"] + given
            self.store.put("hands", self.state)

    async def accept(self, delivery):
        if not self.ledger.get("request", delivery.id):
            origins = [{"item": asdict(g.item), "his": self.request_owner(g.item)} for g in delivery.given
                       if g.mode == "original" and g.item.who not in ("", "我")
                       and (g.item.place.kind == "群" or self.request_owner(g.item))]
            self._request(delivery.id, delivery.action.want, getattr(delivery.action, "text", ""), origins=origins)

    async def changed(self, session):
        self.state["fresh"] = True
        self.store.put("hands", self.state)

    # 告诉她

    def tell(self, text, urgent=False, images=(), outside=False, job=""):
        """job：是清单里哪一件的结果。交回这条的编号。"""
        id, now = uuid4().hex, self.clock.now()
        self.arrive(Arrived(id, job or id, PLACE, "", now, now, text, tuple(images), directed=urgent, checked=not outside))
        return id

    def holding(self, job):
        """这一步的结果还不到给她的时候：叫它的那件交代还没办完，或者做好以后接着办的还没办完，比如画好了正往群里发。"""
        after = job + ":done"
        return any(job.startswith(r["id"] + ":") or r["id"].startswith(after) for r in self.ledger.open("request")) or any(
            j["id"].startswith(after) for j in self.ledger.open("job"))

    async def _due(self, text):
        self.tell(f"到点了，{text}", True)
        for alarm in self.alarms:
            await alarm()

    # 一件件办

    def _request(self, id, want, text, result="", origins=(), images=()):
        """result：接着前一件办的，前一件的结果。"""
        self.ledger.put("request", {"id": id, "want": want, "text": text, "result": result, "started": False,
                                    "origins": origins, "images": images})
        self.working = True
        self.event.set()

    def _continue(self, job):
        if after := job.get("after"):
            self._request(job["id"] + ":done", after, job["text"] if ORIGINAL in after else "", job["result"],
                          job["origins"], job.get("images", ()))

    async def _limit(self, job):
        kind = {"drawing__draw": "画", "drawing__edit": "画", "music__compose": "歌"}.get(job["tool"])
        if not kind or not job.get("origins"):
            return
        if "groups" not in job:
            origins = job["origins"]
            content = [{"type": "text", "text": dump({"交代的事": job["want"], "这一步": job["tool"],
                       "做法": job["args"], "看到的话": [o["item"] for o in origins]})}]
            answers = await self.models.decide(content, {str(n): (
                f"这一步创作是在满足第 {n} 条原话里那个人提出的创作请求吗？她自己想做、只是受到启发，不算。",
                "是在满足请求", "不是") for n in range(len(origins))}, "手的来路")
            asked = [o for n, o in enumerate(origins) if answers[str(n)] >= .5]
            job["groups"] = list(dict.fromkeys(o["item"]["place"]["id"] for o in asked)) if not any(o["his"] for o in asked) else []
            self.queue._save(job)
        if not job["groups"]:
            return
        span, count = config.HAND_GROUP_DRAW if kind == "画" else config.HAND_GROUP_MUSIC
        now, db = self.clock.now(), self.store.db
        with db:
            db.execute("DELETE FROM hands_quota WHERE at <= ?", (now - max(config.HAND_GROUP_DRAW[0], config.HAND_GROUP_MUSIC[0]),))
            if db.execute("SELECT 1 FROM hands_quota WHERE id=?", (job["id"],)).fetchone():
                return
            for group in job["groups"]:
                rows = db.execute("SELECT at FROM hands_quota WHERE place=? AND kind=? AND at>? ORDER BY at",
                                  (group, kind, now - span)).fetchall()
                if len(rows) >= count:
                    minutes = math.ceil((rows[-count]["at"] + span - now) / 60)
                    action, unit = ("画", "张") if kind == "画" else ("写", "首")
                    raise Refused(f"这个群刚{action}过{count}{unit}，{minutes}分钟后能再{action}。")
            db.executemany("INSERT INTO hands_quota VALUES (?, ?, ?, ?)",
                           [(job["id"], group, kind, now) for group in job["groups"]])

    def _say(self, message):
        self.messages.append(message)
        with self.store.db:
            self.store.db.execute("INSERT INTO hands_said VALUES (?)", (dump(message),))

    def _open(self):
        """跟她一起换新的一段，带上没做完的和她眼前的。"""
        with self.store.db:
            self.store.db.execute("DELETE FROM hands_said")
            # 做完的事只留最近一些，作品和记事不动
            self.store.db.execute("DELETE FROM hands WHERE NOT open AND kind IN ('job', 'request') AND rowid < "
                                  "(SELECT MAX(rowid) FROM hands) - ?", (config.HAND_KEEP,))
        self.messages.clear()
        him = f"没点名的「他」都是指{self.him}。\n" if self.him else ""
        self._say({"role": "system", "content": OPENING + him})
        self.state["manuals"] = {}
        self.manuals()
        jobs = "\n".join(f"{j['id']} {j['want']}：{STATES[j['state']]}" for j in self.queue.jobs.values())
        if jobs:
            self._say({"role": "user", "content": f"清单上的这些已经交代过了，别重做：\n{jobs}"})
        notes = "\n".join(f"{n['id']} {n['text']}" for n in self.ledger.open("note"))
        if notes:
            self._say({"role": "user", "content": f"记事本上记着：\n{notes}"})
        self.state |= {"new": self.state["view"], "fresh": False}
        self.store.put("hands", self.state)

    def _item(self, id):
        return next(iter(self.store.items([id])), None)

    def _shown(self, id):
        row = self.store.db.execute("SELECT raw FROM hands_seen WHERE id=?", (id,)).fetchone()
        return arrived(json.loads(row["raw"])) if row else self._item(id)

    def _unseen(self, parts):
        """这一段里已经有的图，不放第二遍。"""
        seen = {p["file"] for m in self.messages if isinstance(m["content"], list)
                for p in m["content"] if p["type"] == "image"}
        fresh = []
        for part in parts:
            if part["type"] == "image":
                if part["file"] in seen:
                    continue
                seen.add(part["file"])
            fresh.append(part)
        return fresh

    def _begin(self, request):
        parts = [{"type": "text", "text": "她刚看到的："}] if self.state["new"] else []
        for id, mode, notice in self.state["new"]:
            item = self._shown(id)
            if mode == "notice":
                if notice and item:
                    parts.append({"type": "text", "text": f"{notice}（窗口 {item.place.id}）"})
                continue
            if not item:
                continue  # 过了日子，删了
            parts.append({"type": "text", "text":
                          f"{id}｜{item.place.label}（窗口 {item.place.id}）｜{item.who}：{item.text}"})
            parts += [{"type": "image", "file": f} for f in item.images]
        parts += [{"type": "image", "file": f} for f in request.get("images", ())]
        text = f"现在是{local(self.clock.now()):%Y-%m-%d %H:%M}。"
        text += (f"前面那件做好了：{request['result']}\n接着办：{request['want']}" if request.get("result")
                 else f"她想做的：{request['want']}")
        if request["text"]:
            text += (f"\n要发出去的字她写好了，一共 {len(request['text'])} 个字，会整段原样带过去。"
                     f"写的是：「{request['text']}」。")
        later = "\n".join(r["want"] for r in self.ledger.open("request") if not r["started"] and r["id"] != request["id"])
        if later:
            text += f"\n后面还排着没办的事（这些轮到了会再交代，现在先别办）：\n{later}"
        parts.append({"type": "text", "text": text})
        self._say({"role": "user", "content": self._unseen(parts)})
        self.state["new"] = []
        self.store.put("hands", self.state)
        request["started"] = True
        self.ledger.put("request", request)

    def _call(self, job):
        self.changed_activity()
        ids = [job["args"][k] for k in ("reply_to", "source") if k in job["args"]]
        items = {id: item for id in ids if (item := self._item(id))}
        if "source" in job["args"] and (source := job["args"]["source"]) in items:
            item = items[source]
            if item.reply_to and (reply := self._item(item.reply_to)):
                item = quoted(item, reply)
            shown = self._shown(source)
            items[source] = replace(item, images=tuple(f for f in shown.images if f in item.images))
        works = {id: work for id in ids if (work := self.ledger.get("work", id))}
        return Call(job["id"], job["want"], job["text"] or job["args"].get("text", ""), items, works)

    async def _completed(self, job, outcome):
        if outcome.state == "done":
            self.exert(len(job["result"]), 0)
        self.changed_activity()

    def _pick(self, args):
        """编号得是真有的，回的那条得在同一个窗口里。"""
        for key in ("reply_to", "source", "approved"):
            if key in args and not self._item(args[key]) and not (key == "source" and self.ledger.get("work", args[key])):
                raise ValueError(f"没有 {args[key]} 这一条，重新挑")
        if "reply_to" in args and self._item(args["reply_to"]).place.id != args.get("where", self._item(args["reply_to"]).place.id):
            raise ValueError("要回的那条不在这个窗口，重新挑")
        if "job" in args and args["job"] not in self.queue.jobs:
            raise ValueError("清单里没有这件，重新挑")
        if "note" in args and not self.ledger.get("note", args["note"]):
            raise ValueError("记事本里没有这条，重新挑")

    async def _act(self, request, id, name, args):
        if name not in self.tools:
            return f"没有 {name} 这个工具"
        try:
            tool = self.tools[name]
            check(tool, args)
            self._pick(args)
            if "approved" in tool.parameters and not ("approved" in args and self.his(self._item(args["approved"]))):
                raise ValueError("这件要先问过他。告诉她去问，他点头了再做")
            if tool.sends and "text" in args:
                if request["text"] and args["text"].strip("「」\n ") == request["text"].strip("「」\n "):
                    args["text"] = ORIGINAL  # 整句抄上来的，和填记号一样
                if request["text"] and args["text"] != ORIGINAL:
                    raise ValueError(f"这不是她写的原样。text 里就写 {ORIGINAL} 这个记号，会自动换成她写的那段字")
                if not request["text"] and not (args["text"].strip() and args["text"] in request["want"]):
                    raise ValueError("她没单独写要发的字。想做的事里写着的，text 照抄那一句，一个字不改；没写就问她")
        except ValueError as error:
            self.undone.add(tool.sends)
            return f"没做：{error}"
        self.undone -= {True, False} if name == "ask" else {tool.sends}  # 换了个做法做成的，或者已经问她了，就不算
        after = args.pop("after", "")
        args = {k: request["text"] if v == ORIGINAL else v for k, v in args.items()}
        job = self.queue.add(f"{request['id']}:{id}", request, name, args, after)
        if tool.slow:
            self.queue.pump()
            return "交代下去了。"
        return await self.queue.execute(job)

    def _waiting(self):
        """上一步叫了、还没有结果的工具。"""
        for i in range(len(self.messages) - 1, -1, -1):
            if self.messages[i]["role"] == "assistant":
                done = {m["tool_call_id"] for m in self.messages[i + 1:] if m["role"] == "tool"}
                return [c for c in calls(self.messages[i]) if c[0] not in done]
        return []

    def _hide(self, entry):
        """先换掉看到的，她交代的那句留着；还不收再连它一起换。"""
        message = entry[1]
        seen = (isinstance(message["content"], list) and len(message["content"]) > 1
                and message["content"][0] != HIDDEN and message["content"][-1]["type"] == "text")  # 工具带回的图那条没有她的话
        message["content"] = [HIDDEN, message["content"][-1]] if seen else HIDDEN["text"]
        message.pop("reasoning_content", None)
        for call in message.get("tool_calls", ()):
            call["function"]["arguments"] = "{}"

    async def _finish_tools(self, request):
        for id, name, args in self._waiting():
            self._say({"role": "tool", "tool_call_id": id, "content": await self._act(request, id, name, args)})
        last = max((n for n, m in enumerate(self.messages) if m["role"] == "assistant"), default=0)
        parts = []
        for message in self.messages[last:]:
            if message["role"] == "tool":
                job = self.ledger.get("job", f"{request['id']}:{message['tool_call_id']}")
                # 慢的当时只回了“交代下去了”，回执里没有编号，图等接着办时再给
                if job.get("images") and job["source"] in message["content"]:
                    parts.append({"type": "text", "text": f"图的编号 {job['source']}"})
                    parts += [{"type": "image", "file": f} for f in job["images"]]
        parts = self._unseen(parts)
        if any(p["type"] == "image" for p in parts):
            self._say({"role": "user", "content": parts})

    async def _process(self, request):
        if not request["started"]:
            if self.state["fresh"] or self._waiting() or sum(map(length, self.messages)) > config.HAND_CONTEXT_CHARS:
                self._open()
            self._begin(request)
        else:
            await self._finish_tools(request)  # 重启后只补当前任务没收完的回执
        self.undone = set()
        for _ in range(config.HAND_STEPS):
            self.manuals()
            schemas = [function(t.name, t.description, t.parameters, t.required) for t in self.tools.values()]
            while True:
                try:
                    answer, _ = await self.models.chat(self.messages, "手", schemas, config.HAND_MODEL)
                    break
                except Rejected:
                    readable = [(n, m) for n, m in enumerate(self.messages)
                                if m["role"] != "system" and m["content"] != HIDDEN["text"]]
                    if not skip_latest(readable, self._hide, lambda entry: entry[0]):
                        raise
                finally:
                    rows = self.store.db.execute("SELECT rowid, raw FROM hands_said ORDER BY rowid").fetchall()
                    with self.store.db:
                        self.store.db.executemany("UPDATE hands_said SET raw=? WHERE rowid=?",
                            [(dump(m), r["rowid"]) for r, m in zip(rows, self.messages) if dump(m) != r["raw"]])
            self._say(answer)
            self.exert(0, length(answer))
            if not answer.get("tool_calls"):
                if self.undone:
                    words = f"，「{request['text']}」没发出去" if request["text"] else ""
                    self.tell(f"「{request['want']}」没办成{words}。", True)
                return
            await self._finish_tools(request)
        self.tell(f"「{request['want']}」试了好几步，还是没办完。", True)

    async def _run(self):
        delay = config.RETRY_FIRST
        while True:
            self.event.clear()
            for request in self.ledger.open("request"):
                try:
                    self.working = True
                    self.changed_activity()
                    await self._process(request)
                except Unavailable:
                    self.working = False
                    self.changed_activity()
                    if delay == config.RETRY_FIRST:
                        self.tell("现在做不了事，先放着，好了再接着办。", True)
                    await self.clock.sleep(delay)
                    delay = min(delay * config.RETRY_FACTOR, config.RETRY_MAX)
                    self.event.set()
                    break
                except Rejected:
                    self.tell(f"「{request['want']}」没做成，里面有一段看不了。", True)
                    self.state["fresh"] = True
                    self.store.put("hands", self.state)
                self.ledger.put("request", request, open=False)
                self.poke()  # 这件办完了，它点开的、查到的一起给她
                delay = config.RETRY_FIRST
            if not self.event.is_set():  # 办的时候没有新来的
                self.working = False
                self.changed_activity()
                self.poke()
            await self.event.wait()

    async def start(self):
        self.queue.start()
        self.tasks = [asyncio.create_task(self._run()), asyncio.create_task(self.builtins.reminders())]

    async def run(self):
        """守着，哪个坏了就一起报出来。"""
        await asyncio.gather(*self.tasks)

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.queue.close()
