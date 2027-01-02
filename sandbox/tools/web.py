"""在网上做的：四个工具共用的出口、读到哪儿和通知去重。"""
import asyncio
import base64
from datetime import timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

import httpx

from sandbox.tools.shared import chosen

VIDEO_SECONDS = 30  # 一次看几秒
COOLDOWN = 900  # 被拦了歇多久
BLOCKED = (403, 429)
ZONE = timezone(timedelta(hours=9))
LABELS = {"x": "推特", "youtube": "油管", "bili": "B 站", "browser": "浏览器"}


def result(text="", state="done", **more):
    return dict(text=text, state=state, images=[], sounds=[], files=[], cursor="", **more)


def objects(value):
    """只遍历外来的 JSON；各家字段在自己的工具里认。"""
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)


def squeeze(text):
    """网页会把一句话拆成几截，表情换成图，比的时候都去掉。"""
    return re.sub(r"\s|\[[^\]]*\]", "", text)


def item(key, who, when, text, url):
    heading = "　".join(word for word in (who, when) if word)
    return {"id": str(key), "who": who, "text": f"{heading}\n{text}", "url": url, "body": text}


def accepted(packets):
    """网站拒掉的去掉。一页里有好多小请求，未读数这类被拒了，正文照样能看。"""
    return [p for p in packets if p["status"] not in BLOCKED]


def video_key(url):
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    path = parts.path.rstrip("/")
    if parts.hostname in ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"):
        return "youtube:" + (query["v"][0] if path == "/watch" else path.split("/")[-1])
    if parts.hostname in ("bilibili.com", "www.bilibili.com", "m.bilibili.com"):
        return f"bili:{path}:{int(query.get('p', ['1'])[0])}"
    return parts._replace(query="", fragment="").geturl()


class Stopped(Exception):
    def __init__(self, got):
        self.got = got


class Web:
    def __init__(self, name, root, data, browse, now=time.time):
        self.name, self.root, self.browse, self.now = name, Path(root), browse, now
        data.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(data / "web.sqlite3")
        self.db.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY)")
        self.db.execute("CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, raw TEXT)")
        self.page = self.get("page", "")

    def get(self, key, default):
        row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO state VALUES (?,?)", (key, json.dumps(value, ensure_ascii=False)))

    async def ask(self, operation, **args):
        got = await self.browse(operation, args)
        if got["state"] != "done":
            if got.get("closed"):
                self.page = ""
                self.put("page", "")
            if operation == "open" and "page" in got:
                await self.browse("release", {"page": got["page"]})
            if got.get("status") in BLOCKED:
                self.put("blocked", self.now() + COOLDOWN)
            out = result(got["text"], got["state"])
            if "diagnostic" in got:
                out["diagnostic"] = got["diagnostic"]
            raise Stopped(out)
        return got

    async def open(self, url):
        if self.page:
            try:
                got = await self.ask("navigate", page=self.page, url=url)
            except Stopped:
                if self.page:
                    raise  # 页还在，是真没打开
        if not self.page:
            got = await self.ask("open", url=url)
            self.page = got["page"]
            self.put("page", self.page)
            got = await self.ask("screen", page=self.page)
        self.put("rows", [])
        return await self.screen(got)

    def unpack(self, packets):
        rows = []
        for packet in packets:
            try:
                rows.extend(self.parse(packet))
            except (KeyError, TypeError, ValueError) as error:
                raise Stopped(result("这页的内容没读出来。", "failed", diagnostic=str(error))) from error
        return rows

    def keep(self, encoded, suffix, permanent=False):
        relative = Path("works" if permanent else "raw") / self.name / (uuid4().hex + suffix)
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(encoded, validate=True))
        return relative.as_posix()

    async def screen(self, got):
        if "identity" in got:
            self.put("me", got["identity"])
        rows = {r["id"]: r for r in self.get("rows", [])}
        packets = accepted(got["packets"])
        rows.update((r["id"], r) for r in self.unpack(packets))
        self.put("rows", list(rows.values()))
        links = {v["url"] for v in got["visible"]}
        seen = squeeze(got["text"])
        shown = [r for r in rows.values() if r["url"] in links or squeeze(r["body"])[:12] in seen
                 or (r["url"] and got["cursor"].startswith(r["url"].rstrip("/")))]
        plain = self.name == "browser" or any(got["cursor"].startswith(self.destinations[k])
                    for k in ("messages", "compose") if k in self.destinations)
        if not plain and not shown:
            if len(packets) < len(got["packets"]):
                self.put("blocked", self.now() + COOLDOWN)
                return result("网页暂时拦住了，得过一阵才能看。", "failed")
            return result("这一屏没能读出来。", "failed")
        text = got["text"] if plain else "\n\n".join(r["text"] for r in shown)
        return self.present(got, text, shown)

    def present(self, got, text, rows=()):
        out = result(text)
        out["focus"] = {"place": "web:" + self.name,
                        "label": LABELS[self.name]}
        out["images"] = [self.keep(image, ".webp") for image in got.get("images", [])]
        out["cursor"] = json.dumps({"page": self.page, "url": got.get("cursor", ""),
                                    "controls": got.get("controls", []), "targets": list(rows),
                                    "uploads": got.get("uploads", []),
                                    "visible": got.get("visible", [])}, ensure_ascii=False)
        self.put("view", json.loads(out["cursor"]))
        return out

    async def act(self, args, context):
        steps = json.loads(args["steps"])
        for step in steps:
            values = step["args"]
            if step["operation"] == "upload":
                values["files"] = [{"name": f["name"], "data": f["data"]} for f in chosen(self.root, args, context)]
            if values.get("text") == "$原话":
                values["text"] = context["text"]
        got = await self.ask("batch", page=self.page, steps=steps, expect=args["expect"])
        out = self.present(got, got["text"])
        for file in got.get("files", []):
            path = self.keep(file["data"], Path(file["name"]).suffix)
            out["files"].append({"path": path, "description": "下载的文件"})
        return out

    async def glance(self, url):
        """另开一页看一眼就关，交回它的回包和里面认得的几条。正在看的那页不动。"""
        old_page = self.page
        try:
            self.page = (await self.ask("open", url=url))["page"]
            try:
                got = await self.ask("inbox" if self.name == "youtube" else "screen", page=self.page)
                packets = [p for p in accepted(got["packets"]) if self.name != "youtube" or "/notification/get_notification_menu" in p["url"]]
                rows = self.unpack(packets)
                if not packets:
                    raise Stopped(result("通知没能读出来。", "failed"))
                return packets, rows
            finally:
                await self.browse("release", {"page": self.page})
        finally:
            self.page = old_page
            self.put("page", old_page)

    def unseen(self, rows):
        return [r for r in rows if not self.db.execute("SELECT 1 FROM seen WHERE id=?", (r["id"],)).fetchone()]

    async def letters(self, packets):
        """看通知时的回包里有没有新私信。只说来了，不点进对话。"""
        return []

    async def notices(self):
        packets, rows = [], []
        for url in self.notifications:
            got = await self.glance(url)
            packets += got[0]
            rows += got[1]
        return self.deliver({r["id"]: r for r in self.unseen(rows + await self.letters(packets))})

    def deliver(self, fresh):
        with self.db:
            self.db.executemany("INSERT INTO seen VALUES (?)", ((key,) for key in fresh))
            self.db.executemany("INSERT INTO pending VALUES (?, ?)",
                                ((key, json.dumps(row, ensure_ascii=False)) for key, row in fresh.items()))
        rows = [json.loads(row[0]) for row in self.db.execute("SELECT raw FROM pending ORDER BY rowid")]
        if rows:
            self.put("notifications", rows)
        out = result("\n\n".join(r["text"] for r in rows))
        out["cursor"] = json.dumps({"targets": rows}, ensure_ascii=False)
        out["receipt"] = [row["id"] for row in rows]
        return out

    async def run(self, action, args, context):
        if self.now() < self.get("blocked", 0) and action != "close":
            return result("" if action == "news" else "刚才被网页拦住了，得过一会儿才能看。", "failed")
        try:
            if action == "open":
                return await self.open(args["url"])
            if action == "search":
                return await self.open(self.search.format(query=quote(args["query"])))
            if action in self.destinations:
                return await self.open(self.destinations[action])
            if action == "read":
                return await self.screen(await self.ask("screen", page=self.page))
            if action in ("next", "back"):
                return await self.screen(await self.ask(action, page=self.page))
            if action == "act":
                return await self.act(args, context)
            if action == "look":
                if not self.page:
                    return result("还没有打开的网页。", "failed")
                got = await self.ask("screen", page=self.page)
                return self.present(got, got["text"])
            if action == "news":
                with self.db:
                    self.db.executemany("DELETE FROM pending WHERE id=?", ((id,) for id in context.get("received", [])))
                return await self.notices()
            if action == "notifications":
                rows = self.get("notifications", [])
                out = result("\n\n".join(r["text"] for r in rows))
                out["cursor"] = json.dumps({"targets": rows}, ensure_ascii=False)
                return out
            if action in ("watch", "listen"):
                location = await self.ask("position", page=self.page)
                key = "video:" + video_key(location["url"])
                saved = self.get(key, {"position": 0, "ended": False})
                start = float(args.get("start", 0 if saved["ended"] else saved["position"]))
                got = await self.ask("video", page=self.page, start=start,
                                     seconds=VIDEO_SECONDS, listen=action == "listen")
                out = self.present(got, got["text"])
                if "audio" in got:
                    out["sounds"] = [self.keep(got["audio"], ".opus")]
                self.put(key, {"position": got["position"], "ended": got["ended"]})
                return out
            if action in ("save", "shot"):
                got = await self.ask("asset" if action == "save" else "screenshot", page=self.page, **args)
                out = result("收好了。")
                out["files"] = [{"path": self.keep(image, ".webp", permanent=True), "description": "收藏的图"}
                                for image in got["images"]]
                return out
            if action == "close":
                got = await self.ask("close", page=self.page)
                self.page = ""
                self.put("page", "")
                return result(got["text"])
            return await self.extra(action, args)
        except Stopped as error:
            return error.got
        except (httpx.HTTPError, OSError, ValueError, KeyError):
            return result("网页半路断了，没弄完。", "uncertain" if action == "act" else "failed")


def main(cls, name):
    async def work():
        root = Path(os.environ["SANDBOX_ROOT"])
        async with httpx.AsyncClient(base_url=os.environ["EXIT_URL"],
                headers={"Authorization": "Bearer " + os.environ["EXIT_TOKEN"]}, timeout=None) as http:
            async def browse(operation, args):
                response = await http.post("/browser", json={"operation": operation, "args": args})
                response.raise_for_status()
                return response.json()
            tool = cls(name, root, root / "tools" / name / "data", browse)
            call = json.load(sys.stdin)
            try:
                return await tool.run(call["action"], call["args"], call["context"])
            finally:
                tool.db.close()
    print(json.dumps(asyncio.run(work()), ensure_ascii=False))
