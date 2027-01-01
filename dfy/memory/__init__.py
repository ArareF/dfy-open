"""记忆：开机时装进去的、每天整理、白天理一理、想起来的、潜意识。"""
import asyncio
import json
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, time
from uuid import uuid4

from .. import config
from ..brain import TOOLS
from ..hands import PLACE as HANDS
from ..llm import calls, function
from ..received import ZONE, local
from ..store import dump
from ..things import Rejected, Tidy, Unavailable
from .cold import Cold
from .people import People
from .soul import Soul

NAMES = "提到别人都写名字，不写他、她，免得以后分不清是谁；自己就写我。"

FIRST = """快醒了，想想{day}这一天。
哪些事想记住？碰到的、新知道的、喜欢上的，一件一件写。没有就空着。"""

MORE = """快醒了，接着想想{day}这一天，我已经记下这些了：
{done}
除了上面这些，还有哪些没记过的新事想记住？碰到的、新知道的、喜欢上的，一件一件写，记过的别换个说法再写一遍；同一件事后来有了新进展，只写新进展。没有就空着。"""

GATHER = """
记多深自己定，随手的过几天就忘了，很深的会记一辈子。""" + NAMES

DIARY = """写今天的日记。发生了什么，我是什么感觉，约好了什么，还有什么没做完，想到哪写到哪，写给自己看。""" + NAMES + "只写日记本身。"

HOT = """一直记着的有这些：
{old}

今天新记下的有这些：
{new}

认识的人：
{people}

今天这几件里，哪些要一直记着？以前的有没有记错的，有没有几条其实是一回事？对谁有了新的认识？今天有没有人明说过哪几个名字其实是同一个人（光名字像不算）？没有就空着。"""

FADE = """这几件事有一阵没想起来了，细节记不清了：
{old}

大概还记得什么？一件写一两句。""" + NAMES

SELF = """想想自己。
{pending}过完今天，有没有觉得哪里不一样了，说话的样子有没有变？多半是没有的，没有就空着。
新的想法先放着，明晚再看还认不认。以前写得不对、不顺的，现在就能改。"""

SORT = """脑子太乱了，先停下来理一下。
聊到哪儿了、哪些事还没完、哪些得记着，记下要点就行，理完接着刚才的。只写要点。"""

LINK = """新记下的一件事：
{new}

以前的事：
{old}

哪几件真的跟它有关？最多两件，写一句为什么。再给新的这件想几个别的说法，以后换个说法也找得到。
只回 JSON：{{"links": [{{"n": 编号, "why": "为什么"}}], "words": ["别的说法"]}}"""

# 每步一张表：叫什么、是做什么的、要填哪些。可省略的带问号
REMEMBER = ("remember", "记下这一天想记住的事。", {"things": [{
    "text": (str, "一件事"), "day?": (str, "哪一天，要写成 2026-12-31 这种样子"),
    "people?": [(str, "只写别人的名字，照聊天里显示的全名写，别只写简称，不写我，跟别人无关就空着")],
    "depth?": (("随手", "一般", "很深"), "随手、一般或很深")}]})
KEEP = ("keep", "挑出要一直记着的事，记下哪些记错了、哪些要合成一条，还有对人的新认识和哪几个名字是同一个人。", {
    "add?": [(int, "要一直记着的那条今天的编号")], "wrong?": [(int, "记错了的编号")],
    "merge?": [{"from": [(int, "要合成一条的那条编号")], "text": (str, "合成一条")}],
    "people?": [{"name": (str, "那个人的名字"), "changes": [{"old?": (str, "原来那一条，新增就空着"), "new?": (str, "现在的认识，删掉就空着")}]}],
    "same?": [{"names": [(str, "同一个人的其中一个名字")], "by": [(str, "说这话的人的名字")]}]})
BLUR = ("blur", "记下这几件记不清的事大概还记得什么。", {"things": [{"n": (int, "那件事的编号"), "text": (str, "大概还记得什么")}]})
REFLECT = ("reflect", "看看昨晚的想法还认不认，改改自己和说话的样子，再记下新冒出来的想法。", {
    "review?": [{"n": (int, "昨晚那几条想法的编号"),
                 "text": (str, "还认同就写成直接放进人格里的完整句子，别带「还认」这类回复口吻；不认了就空着")}],
    "self?": [{"old": (str, "人格里的原句"), "new": (str, "改成什么")}],
    "voice?": [{"old?": (str, "说话方式里的原句，新加的就空着"), "new": (str, "改成什么")}],
    "ideas?": [{"text": (str, "新冒出来的想法"), "why": (str, "为什么这么想")}]})


def schema(shape):
    if isinstance(shape, dict):
        return {"type": "object", "properties": {k.removesuffix("?"): schema(v) for k, v in shape.items()},
                "required": [k for k in shape if not k.endswith("?")]}
    if isinstance(shape, list):
        return {"type": "array", "items": schema(shape[0])}
    kind, about = shape
    if isinstance(kind, tuple):
        return {"type": "string", "enum": list(kind), "description": about}
    return {"type": {str: "string", int: "integer"}[kind], "description": about}


def check(value, shape):
    """模型回的整份格式先查完，可省略的字段带问号。"""
    kind = type(shape) if isinstance(shape, (dict, list)) else shape[0]
    if value not in kind if isinstance(kind, tuple) else type(value) is not kind:
        raise ValueError("整理格式不对")
    if isinstance(shape, dict):
        for key, child in shape.items():
            name = key.removesuffix("?")
            if not key.endswith("?") or name in value:
                check(value[name], child)
        if value.keys() - {k.removesuffix("?") for k in shape}:
            raise ValueError("整理字段不对")
    elif isinstance(shape, list):
        for item in value:
            check(item, shape[0])


def numbered(rows):
    return "\n".join(f"{n}. {text}" for n, text in rows) or "（没有）"


def talk(messages, count):
    """最后几句原话。"""
    lines = []
    for message in messages[1:]:
        if message["role"] == "user":
            content = message["content"]
            lines += [content] if isinstance(content, str) else [p["text"] for p in content if p["type"] == "text"]
        elif message["role"] == "assistant" and (message.get("content") or "").strip():
            lines.append("我：" + message["content"].strip())
        lines += ["我：" + args["text"] for _, name, args in calls(message) if name in ("say", "type")]
    return "\n".join(lines[-count:])


class Memory:
    def __init__(self, store, clock, models, brain, folder, announce, full, *, him="", his=()):
        """folder：灵魂的文件夹。announce(一句话)：她要停下来理一理，跟他说一声。
        full()：脑子装满了没有，由身体给。"""
        self.store, self.clock, self.models, self.brain, self.announce = store, clock, models, brain, announce
        self.full = full
        self.soul, self.cold = Soul(folder), Cold(store)
        self.him = him
        self.people = People(store, self.soul, him, his)
        store.db.executescript("""
            CREATE TABLE IF NOT EXISTS memory_files (name TEXT PRIMARY KEY, text TEXT);
        """)
        self._flush()
        used = store.get("memory_used", {"session": "", "ids": []})
        self.used = set(used["ids"]) if brain.state and used["session"] == brain.state["id"] else set()
        self.offered = store.get("memory_offered", {})
        self.sorting = store.get("memory_sorting", False)
        self.linking = None
        if not store.get("memory_day", ""):
            store.put("memory_day", self.today())
        finishing = store.get("memory_finishing", "")
        if finishing and brain.state["id"] != finishing:
            self._complete()

    def connect(self, app):
        app.opening = self.opening
        app.heart.before.append(self.room)
        app.heart.conditions.append(self.wants_sorting)
        app.finished.append(self.finished)
        app.brain.changed.append(self.changed)
        app.outlets[Tidy] = self.accept
        self.poke, self.line, app.received.message = app.heart.poke, app.received.message, self.message

    def today(self):
        return f"{local(self.clock.now()):%Y-%m-%d}"

    async def opening(self):
        muted = set(self.store.get("muted", []))
        left = Counter(i.place.label for i in self.store.pending() if i.place != HANDS and i.place.kind != "当面"
                       and (i.place.id not in muted or i.directed))
        unread = "\n".join(f"{label}还有{n}条没看。" for label, n in left.items())
        return "\n\n".join(filter(None, [self.soul.opening(config.DIARY_DAYS), unread]))

    # 想起来的

    async def message(self, entry, spoken):
        line, item = await self.line(entry, spoken), entry.item
        if entry.mode != "original" or item.blocked or item.place == HANDS or item.who in ("", "我"):
            return line
        if not item.speech:
            return line
        if item.id not in self.offered:
            linked = [ids for key, ids in self.offered.items() if not key.startswith("recall:")]
            taken = self.used.union(*linked)
            found = self.cold.like(item.speech, config.RECALL_WORDS, taken)[:1] if sum(map(len, linked)) < 2 else []
            if found and (beside := self.cold.beside(found[0]["id"], taken)):
                found.append(beside)
            self.offered[item.id] = [r["id"] for r in found]
        return "\n".join([line, *(f"想起{r['day']}的事：{r['text']}" for r in map(self.cold.get, self.offered[item.id]))])

    async def finished(self, spent):
        """真的给过她、也想完了，才算想起过。"""
        for entry in spent.given:
            if entry.mode != "original":
                continue
            key = "recall:" + entry.item.text if entry.item.place == HANDS else entry.item.id
            ids = self.offered.pop(key, [])
            if entry.item.blocked:
                continue
            self._recalled(ids)
            if entry.item.place != HANDS and len(ids) == 2:
                self.cold.link(*ids)
        self.store.put("memory_offered", self.offered)
        self.store.put("memory_used", {"session": self.brain.state["id"], "ids": sorted(self.used)})

    def _recalled(self, ids):
        self.used.update(ids)
        self.cold.touch(ids, self.today(), 1)
        for id in ids:
            self.soul.replace(id, self.cold.get(id)["text"])

    async def recall(self, what):
        """她自己想找的，手来叫。没有就是空的。"""
        rows = self.cold.find(what)
        text = "\n".join(f"{r['day']}，{r['text']}" for r in rows)
        if rows:
            self.offered["recall:" + text] = [r["id"] for r in rows]
            self.store.put("memory_offered", self.offered)
        return text

    async def changed(self, session):
        if self.store.get("memory_finishing", ""):
            self._complete()
        self._sort(False)
        self.used.clear()
        self.store.put("memory_used", {"session": session, "ids": []})
        self.offered = {key: ids for key, ids in self.offered.items() if key.startswith("recall:")}
        self.store.put("memory_offered", self.offered)

    # 问她自己

    async def _ask(self, messages, purpose, prompt, form=None):
        """接着眼前这段会话问她，给了表就让她填表。没连上就隔一阵再问，直到有回话。交回（写的, 这一问一答）。"""
        delay = config.RETRY_FIRST
        incoming = {"role": "user", "content": prompt}
        while True:
            try:
                if form:
                    name, about, shape = form
                    answer, _ = await self.models.chat(
                        messages + [incoming], purpose, [function(name, about, **{k: v for k, v in schema(shape).items() if k != "type"})],
                        tool_choice={"type": "function", "function": {"name": name}})
                    filled = calls(answer)
                    if [f[1] for f in filled] != [name]:
                        raise ValueError("没把表填好")
                    id, _, got = filled[0]
                    check(got, shape)
                    return got, [incoming, answer, {"role": "tool", "tool_call_id": id, "content": "好了。"}]
                answer, _ = await self.models.chat(messages + [incoming], purpose, TOOLS, tool_choice="none")
                got = answer["content"].strip()
                if not got:
                    raise ValueError("整理内容为空")
                return got, [incoming, answer]
            except Unavailable:
                await self.clock.sleep(delay)
                delay = min(delay * config.RETRY_FACTOR, config.RETRY_MAX)

    # 每天整理

    def _put(self, name, value):
        self.store.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (name, dump(value)))

    def _flush(self):
        """文件是已提交内容的副本，没写完的重启后继续覆盖。"""
        for row in self.store.db.execute("SELECT * FROM memory_files").fetchall():
            self.soul.write(row["name"], row["text"])
        with self.store.db:
            self.store.db.execute("DELETE FROM memory_files")

    def _complete(self):
        with self.store.db:
            self._put("memory_jobs", [])
            self._put("memory_cursor", {"session": self.brain.state["id"], "count": len(self.brain.state["messages"])})
            self._put("memory_finishing", "")

    def cut(self):
        """睡过一夜，上次以后聊的每一段都算那一天的材料。白天理过几次脑子就有几段。"""
        jobs, cursor = self.store.get("memory_jobs", []), self.store.get("memory_cursor", {})
        day, today = self.store.get("memory_day", ""), self.today()
        sessions = self.store.sessions(cursor.get("session", ""))
        parts = []
        for session, count in sessions:
            start = cursor["count"] if session == cursor.get("session") else 1
            if start < count:
                parts.append({"session": session, "start": start, "stop": count})
        session, count = sessions[-1]
        if not parts and (not cursor or day != today):
            parts = [{"session": session, "start": count, "stop": count}]  # 一句没聊，这一天也照样整理
        if parts and jobs and jobs[-1]["day"] == day and not jobs[-1]["step"]:
            jobs[-1]["parts"] += parts
        elif parts:
            jobs.append({"source": uuid4().hex, "day": day, "parts": parts, "step": 0, "said": [], "new": []})
        with self.store.db:
            self._put("memory_jobs", jobs)
            self._put("memory_cursor", {"session": session, "count": count})
            self._put("memory_day", today)

    async def tidy(self):
        """正常整理完再醒；拒绝或反复写错时留着进度，这次先醒。"""
        self._flush()
        self.cut()
        jobs = self.store.get("memory_jobs", [])
        if not jobs:
            return True
        for n in range(len(jobs)):
            steps = [self._gather] * len(jobs[n]["parts"]) + [self._people, self._diary, self._hot, self._fade]
            steps += [self._self] * (n == len(jobs) - 1)  # 欠了几天也一晚只想一次自己
            while jobs[n]["step"] < len(steps):
                for _ in range(config.TIDY_TRIES):
                    job = deepcopy(jobs[n])
                    try:
                        with self.store.db:
                            await steps[job["step"]](job["day"], job)
                            job["step"] += 1
                            self.store.db.executemany("INSERT OR REPLACE INTO memory_files VALUES (?, ?)",
                                                      self.soul.pending.items())
                            self._put("memory_jobs", jobs[:n] + [job] + jobs[n + 1:])
                        jobs[n] = job
                        break
                    except Rejected:
                        return False
                    except (ValueError, KeyError):
                        continue
                    finally:
                        self.soul.pending = None
                else:
                    return False
                self._flush()
        self.store.put("memory_finishing", self.brain.state["id"])
        self.brain.offline = 0  # 睡着时重启过也不算断
        await self.brain.open_session(await self.brain.opening())
        self.store.clean(self.clock.now())
        self.linking = asyncio.create_task(self._link())
        return True

    async def _think(self, job, prompt, form=None):
        """接着那一段问。一段一段过完以后，后面几步都接着最后一段。"""
        part = job["parts"][min(job["step"], len(job["parts"]) - 1)]
        messages = self.store.messages(part["session"])
        got, said = await self._ask(messages[:1] + messages[part["start"]:part["stop"]] + job["said"], "每天整理", prompt, form)
        job["said"] += said
        self._begin()
        return got

    def _begin(self):
        """回复拿齐以后才开始暂存，后面直到提交都不再等待。"""
        self.soul.pending = {}
        self.store.db.execute("BEGIN")

    async def _gather(self, day, job):
        job["said"] = []
        done = self.cold.of(day)
        prompt = (MORE if done else FIRST) + GATHER
        things = (await self._think(job, prompt.format(day=day, done="\n".join(done)), REMEMBER))["things"]
        since = datetime.combine(date.fromisoformat(day), time(), ZONE).timestamp()
        for n, thing in enumerate(things, len(job["new"])):
            depth = thing.get("depth", "一般")
            if not thing["text"].strip():
                raise ValueError("记忆内容为空")
            date.fromisoformat(thing.get("day", day))
            people = self.people.pages(thing.get("people", []), since)
            if self.him in people:
                depth = "很深"
            job["new"].append(self.cold.add(f"{job['source']}#{n}", thing["text"], thing.get("day", day), people, depth, self.today()))

    async def _people(self, day, job):
        """这一步不问她。"""
        self._begin()
        self.people.settle()

    async def _diary(self, day, job):
        text = await self._think(job, DIARY)
        # 一天睡了两觉，就接着写
        self.soul.write(f"日记/{day}", f"{self.soul.read(f'日记/{day}') or f'# {day}'}\n{text}")
        self.cold.add(f"{job['source']}#日记", text, day, [], "一般", self.today())

    async def _hot(self, day, job):
        old = {e[5]: e[4] for e in self.soul.entries() if e[5]}
        new = {id: self.cold.get(id) for id in job["new"]}
        got = await self._think(job, HOT.format(old=numbered(old.items()),
                                                new=numbered((id, r["text"]) for id, r in new.items()),
                                                people=dump(self.soul.people())), KEEP)
        # 编号写错的只丢那一条，不让整步重来
        for id in new.keys() & set(got.get("add", [])):
            self._keep(new[id])
        for id in old.keys() & set(got.get("wrong", [])):
            self.cold.wrong(id)
            self.soul.replace(id)
        for n, one in enumerate(got.get("merge", [])):
            if not one["from"] or not one["text"].strip() or set(one["from"]) - (old.keys() | new.keys()):
                continue
            rows = [self.cold.get(id) for id in one["from"]]
            people = sorted({p for r in rows for p in json.loads(r["people"])})
            depth = max((r["depth"] for r in rows), key=("随手", "一般", "很深").index)
            id = self.cold.add(f"{job['source']}#合{n}", one["text"], rows[-1]["day"], people, depth, self.today())
            for row in rows:
                self.soul.replace(row["id"])
                self.cold.link(row["id"], id, "合成了一条")
            self._keep(self.cold.get(id))
        for person in got.get("people", []):
            for page in self.people.pages([person["name"]]):
                self.soul.know(page, person["changes"])
        for one in got.get("same", []):
            self.people.same(one["names"], one["by"])

    def _keep(self, row):
        people = self.people.pages(json.loads(row["people"]))
        depth = "很深" if self.him in people else row["depth"]
        self.soul.add(people, row["day"], depth, row["text"], row["id"])

    async def _fade(self, day, job):
        """有一阵没碰到的压短，再久的从心上去掉。冷记忆里都还在。"""
        long, dropped, deep = {}, [], []
        entries = self.soul.entries()
        lasting = {e[5] for e in entries if e[0] == f"认识的人/{self.him}" and e[5]}
        for page, line, _, depth, text, id in entries:
            if id in lasting or page == f"认识的人/{self.him}":
                deep.append((page, line, depth, id))
                continue
            if id and depth in config.FADE_DAYS:
                shorten, drop = config.FADE_DAYS[depth]
                away = (date.fromisoformat(self.today()) - date.fromisoformat(self.cold.get(id)["recalled"])).days
                if away >= drop:
                    dropped.append(id)
                elif away >= shorten and len(text) > config.SHORT_CHARS:
                    long[id] = text
        if long:
            things = (await self._think(job, FADE.format(old=numbered(long.items())), BLUR))["things"]
            got = {t["n"]: t["text"] for t in things}
            if got.keys() != long.keys() or not all(text.strip() for text in got.values()):
                raise ValueError("压短的记忆没写全")
            for id, text in got.items():
                self.soul.replace(id, text)
        else:
            self._begin()
        for id in dropped:
            self.soul.replace(id)
        for page, line, depth, id in deep:
            self.soul.write(page, self.soul.read(page).replace(line, line.replace(f"｜{depth}｜", "｜很深｜", 1)))
            self.store.db.execute("UPDATE memories SET depth='很深' WHERE id=?", (id,))

    async def _self(self, day, job):
        ideas = self.store.get("memory_ideas", [])
        pending = "昨晚冒出来的想法，今天再看：\n" + numbered(
            (n, f"{i['text']}（{i['why']}）") for n, i in enumerate(ideas)) + "\n" if ideas else ""
        got = await self._think(job, SELF.format(pending=pending), REFLECT)
        seen = {r["n"]: r["text"] for r in got.get("review", [])}
        for n in range(len(ideas)):
            if seen.get(n):
                self.soul.edit("人格", "", seen[n])
        for name, key in (("人格", "self"), ("说话方式", "voice")):
            for one in got.get(key, []):
                if one.get("old") or name == "说话方式":
                    self.soul.edit(name, one.get("old", ""), one["new"])
        self._put("memory_ideas", [i for n, i in enumerate(ideas) if n not in seen] + got.get("ideas", []))

    # 白天理一理

    async def accept(self, delivery):
        if delivery.session == self.brain.state["id"]:
            self._sort(True)
            self.poke()

    def _sort(self, wanted):
        self.sorting = wanted
        self.store.put("memory_sorting", wanted)

    async def wants_sorting(self):
        return self.sorting

    async def room(self):
        """跳之前看还装不装得下。装不下，或者她自己想理，就先理。"""
        messages = self.brain.state["messages"]
        if self.sorting or self.full():
            await self.announce("她这会儿在理脑子，过一会儿回来。")
            for _ in range(config.TIDY_TRIES):
                try:
                    points, _ = await self._ask(messages, "理一理", SORT)
                    break
                except Rejected:
                    return True
                except ValueError:
                    continue
            else:
                return True
            await self.brain.open_session(await self.brain.opening(), f"刚停下来理了下脑子，前面的细节记不清了，要点是这些：\n{points}\n\n"
                                          f"刚才说到：\n{talk(messages, config.LAST_LINES)}")
        return True

    # 潜意识

    async def _link(self):
        """在后台给新的几条找关系。没连上就留到下次。"""
        for row in self.cold.unlinked():
            old = {r["id"]: r["text"] for r in self.cold.like(row["text"], 1, {row["id"]})[:config.LINK_LOOK]}
            try:
                answer, _ = await self.models.chat(
                    [{"role": "user", "content": LINK.format(new=row["text"], old=numbered(old.items()))}], "潜意识",
                    model=config.DEEPSEEK_CHEAP, response_format={"type": "json_object"})
                got = json.loads(answer["content"])
            except (Unavailable, Rejected, ValueError):
                return
            for one in got.get("links", [])[:2]:
                if one["n"] in old:
                    self.cold.link(row["id"], one["n"], one["why"])
                    self.cold.touch([one["n"]], self.today())
            self.cold.linked(row["id"], got.get("words", []))

    async def close(self):
        if self.linking:
            self.linking.cancel()
            await asyncio.gather(self.linking, return_exceptions=True)
