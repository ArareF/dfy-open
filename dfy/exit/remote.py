"""沙盒里的工具接到手上：登记、叫它做、把结果和作品拿回来。"""
import base64
import json
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import httpx

from sandbox import LIMITS
from sandbox.tools.web import LABELS

from .. import config
from ..face.sound import opus
from ..hands.work import Call, Outcome, Tool, Work
from ..hands import PLACE
from ..things import Arrived, Place, Unavailable
from .errand import Errand
from .works import SOUNDS, keep


class Remote:
    def __init__(self, url, token, store, clock, pictures, hands, hear, transport=None):
        """hear(声音) → (说了什么, 听上去怎样)。"""
        self.http = httpx.AsyncClient(base_url=url, headers={"Authorization": "Bearer " + token},
                                      timeout=LIMITS["seconds"] + config.EXIT_SECONDS, transport=transport)
        self.store, self.clock, self.pictures, self.hands, self.hear = store, clock, pictures, hands, hear
        self.catalog, self.down, self.looked = {}, False, {}
        self.trips = {}  # 正在上网的一趟趟，工具换了版也找得到
        self.opened = []  # focus(place, label)：打开网页就算专注
        self.completed = []  # async (工具名, 做法, 参数, Outcome)，给棋局这样的窗口送新东西。
        self._register(store.get("sandbox_tools", {}))  # 沙盒还没起来，先照上次的

    async def refresh(self):
        try:
            catalog = (await self._get("/tools")).json()
        except httpx.HTTPError:
            if not self.down:
                self.down = True
                self.hands.tell("上网、画画这些连不上了。")
            return
        self.down = False
        if catalog != self.catalog:
            self._register(catalog)
            self.store.put("sandbox_tools", catalog)

    def _register(self, catalog):
        self.catalog = catalog
        for name, spec in catalog.items():
            tools = [Tool(
                f"{name}__{action}", method["description"], method["parameters"], self._runner(name, action),
                tuple(method["required"]), slow=method["slow"], sends=method["sends"], lane=name,
                awaited=method.get("awaited", False), look=self._runner(name, action, True), usage=method["usage"],
                stop=self._stopper(name)) for action, method in spec["actions"].items()
                if "every" not in method]  # 自己到点去看的，手不用叫
            if name in LABELS:  # 网页要看一眼才知道下一步点哪儿，整趟另开一小段去办
                tools = [Errand(self.hands, self.store, self.trips, name, LABELS[name], tools).tool()]
            for tool in tools:
                self.hands.register(tool)

    def _stopper(self, name):
        async def stop(call):
            with suppress(httpx.HTTPError):  # 那边没应，这边也算停了
                await self.http.post("/cancel", json={"id": call.id, "name": name})
        return stop

    def _runner(self, name, action, looking=False):
        async def run(call, args):
            method = self.catalog.get(name, {"actions": {}})["actions"].get(action)
            if not method:
                return Outcome("这个做法没了。", "failed")
            if looking:
                return await self.call(name, method["look"], call, args, True)
            try:
                got = await self.call(name, action, call, args)
            except httpx.TransportError:
                got = Outcome("刚才没回应，不知道成没成。", "uncertain")
            # 会发到外面的，说不准就先看一眼，不重发
            return await self.call(name, method["look"], call, args, True) if method["sends"] and got.state == "uncertain" else got
        return run

    async def call(self, name, action, call, args, looking=False, received=()):
        files = {f for item in call.items.values() for f in item.images} | {w["file"] for w in call.works.values()}
        seconds = self.catalog.get(name, {}).get("seconds", LIMITS["seconds"])
        response = await self.http.post("/call", timeout=seconds + config.EXIT_SECONDS if seconds else None, json={
            "name": name, "action": action, "id": uuid4().hex if looking else call.id, "args": args, "context": {
            "text": call.text, "items": {k: asdict(v) for k, v in call.items.items()}, "works": call.works,
            "received": received,
            "files": {f: base64.b64encode((self.pictures.files / f).read_bytes()).decode() for f in files if self.pictures.has(f)}}})
        response.raise_for_status()
        got = response.json()
        if got.get("reverted"):
            self.hands.tell("新换上的那版坏了，退回原来的了。")
        if "focus" in got and got["state"] == "done":
            for opened in self.opened:
                opened(**got["focus"])
        images = [self.pictures.add((await self._get("/file/" + path)).content) for path in got["images"]]
        heard = [await self._heard(path) for path in (
            *got["sounds"], *(w["path"] for w in got["files"] if Path(w["path"]).suffix.lower() in SOUNDS))]
        works = [Work(await keep(self.pictures.files, w["path"], (await self._get("/file/" + w["path"])).content), w["description"])
                 for w in got["files"]]
        await self.refresh()
        outcome = Outcome("\n".join([got["text"], *heard]), got["state"], images=tuple(images), works=tuple(works),
                          note=got["cursor"], outside=True, receipt=tuple(got.get("receipt", ())))
        for completed in self.completed:
            await completed(name, action, args, outcome)
        return outcome

    async def _heard(self, path):
        """借耳朵听一遍，写给她。"""
        try:
            words, sound = await self.hear(await opus((await self._get("/file/" + path)).content))
        except Unavailable:
            return "（声音没听清）"
        return f"（{sound}）{words}" if sound else words or "（声音没听清）"

    async def _news(self):
        """隔一阵自己去看一眼的那些，有新的才说。"""
        for name, spec in list(self.catalog.items()):
            for action, method in spec["actions"].items():
                key, now = f"{name}__{action}", self.clock.now()
                if "every" in method and now - self.looked.get(key, 0) >= method["every"]:
                    self.looked[key] = now
                    pending = self.store.get("sandbox_news", {})
                    delivery = pending.setdefault(key, {"id": uuid4().hex, "received": []})
                    self.store.put("sandbox_news", pending)
                    try:
                        got = await self.call(name, action, Call(delivery["id"], "看有没有新的", "", {}, {}), {},
                                              received=delivery["received"])
                    except httpx.HTTPError:
                        continue
                    if got.state == "done" and got.text:
                        if name in LABELS:
                            place = Place("web:" + name, LABELS[name], "通知", "")
                            for row in json.loads(got.note)["targets"]:
                                id = f"{place.id}/{row['id']}"
                                self.hands.arrive(Arrived(id, row["id"], place, row.get("who", ""), now, now,
                                                         row["text"], directed=True))
                        else:
                            await self.deliver(delivery["id"], got.text, got.images)
                    if got.state == "done":
                        pending[key] = {"id": uuid4().hex, "received": list(got.receipt)}
                    else:
                        delivery["id"] = uuid4().hex
                    self.store.put("sandbox_news", pending)

    async def deliver(self, id, text, images=(), urgent=False):
        now = self.clock.now()
        id = "sandbox:" + id
        if self.store.items((id,)):
            return
        got = await self.hands.queue.check(Outcome(text, images=tuple(images), outside=True))
        self.hands.arrive(Arrived(id, id, PLACE, "", now, now, got.text, got.images, directed=urgent, checked=True))

    async def events(self):
        try:
            events = (await self._get("/events")).json()
            for event in events:
                await self.deliver("program:" + str(event["id"]), event["text"], urgent=True)
            if events:
                response = await self.http.post("/events/ack", json={"ids": [e["id"] for e in events]})
                response.raise_for_status()
        except httpx.HTTPError:
            return

    async def _get(self, path):
        response = await self.http.get(path)
        response.raise_for_status()
        return response

    async def file(self, path):
        return (await self._get("/file/" + path)).content

    async def sites(self):
        return (await self._get("/sites")).json()

    def site(self, path, method, headers):
        return self.http.stream(method, "/sites/" + quote(path, safe="/"),
                                headers=headers | {"Accept-Encoding": "identity"})

    async def watch(self):
        while True:
            await self.clock.sleep(config.SANDBOX_POLL_SECONDS)
            await self.refresh()
            await self._news()
            await self.events()
            with self.store.db:
                self.store.db.execute("DELETE FROM exit_paid WHERE at < ?", (self.clock.now() - config.RAW_SECONDS,))
