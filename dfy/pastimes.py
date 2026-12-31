"""走街、下棋、作品：主程序给他的网页；棋局和足迹仍归沙盒工具。"""
import asyncio
import hmac
import json
import re
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import httpx
from aiohttp import web

from . import config
from .hands.work import Call
from .things import Arrived, Place


FONT = Path(__file__).with_name("monitor") / "static/assets/rounded_bold.woff"
ASSETS = Path(__file__).with_name("assets")


class Pastimes:
    def __init__(self, call, file, store, clock, seeing, changed, him, url, token, host, ledger, files,
                 sites, site, sites_url):
        """call(工具, 做法, Call, 参数) → Outcome；file(沙盒相对路径) → bytes。
        seeing 管她专注在哪儿，changed() 让客户端刷新；url 是客户端能打开的本站地址。
        """
        self.invoke, self.file, self.store, self.clock = call, file, store, clock
        self.seeing, self.changed, self.him = seeing, changed, him
        self.base, self.token, self.host = url.rstrip("/"), token, host
        self.ledger, self.files = ledger, files
        self.sites, self.site, self.sites_base = sites, site, sites_url.rstrip("/")
        self.game = store.get("chess_current", "")
        self.kinds, self.games, self.trips, self.pages = {}, [], 0, 0
        self.cached = {"fun": [], "works": []}
        self.dirty, self.refreshing = set(), asyncio.Lock()

    def connect(self, app):
        self.arrive = app.arrive

    def links(self):
        return self.cached

    def link(self, title, detail, path):
        return {"title": title, "detail": detail, "url": f"{self.base}{path}#{self.token}"}

    def work_file(self, work):
        path = (self.files / work["file"]).resolve()
        if path.is_relative_to(self.files.resolve() / "作品") and path.suffix in (".webp", ".opus") and path.is_file():
            return path

    async def refresh(self, *parts):
        async with self.refreshing:
            self.dirty.update(parts)
            for part in tuple(self.dirty):
                try:
                    if part == "chess":
                        got = await self.invoke("chess", "list", Call(uuid4().hex, "看棋局", "", {}, {}), {})
                        if got.state != "done":
                            continue
                        listed = json.loads(got.note)
                        self.kinds, self.games = listed["kinds"], listed["games"]
                    elif part == "walks":
                        got = await self.invoke("street", "clean", Call(uuid4().hex, "收照片", "", {}, {}), {})
                        if got.state != "done":
                            continue
                        visits = json.loads(await self.file("data/street/walks.json"))
                        self.trips = len({v["trip"] for v in visits})
                    elif part == "sites":
                        self.pages = len(await self.sites())
                except httpx.HTTPError:
                    continue  # 沙盒没连上，保留上次的，下次再取
                self.dirty.remove(part)
            fun = [self.link(title, "开一盘", "/chess/new/" + quote(kind)) for kind, title in self.kinds.items()]
            fun += [self.link(g["name"], self.kinds[g["kind"]] + "，轮到" + ("她" if g["turn"] == g["mine"] else "你"),
                              "/chess/" + g["id"]) for g in self.games if g["paired"] and g["turn"]]
            files = [path.suffix for w in self.ledger.open("work") if (path := self.work_file(w))]
            works = [self.link(title, str(count), path) for title, count, path in (
                ("画", files.count(".webp"), "/works?tab=images"), ("声音", files.count(".opus"), "/works?tab=sounds"),
                ("网页", self.pages, "/works?tab=sites"), ("走过的街", self.trips, "/walk")) if count]
            links = {"fun": fun, "works": works}
            if links != self.cached:
                self.cached = links
                await self.changed()

    async def finished(self, job, outcome):
        if outcome.works:
            await self.refresh()

    async def completed(self, name, action, args, outcome):
        if outcome.state != "done":
            return
        if name == "street":
            if action in ("open", "move", "next", "back", "note", "keep"):
                await self.refresh("walks")
            return
        if name != "chess":
            await self.refresh("sites")
            return
        if action not in ("new", "open", "move"):
            return
        game = json.loads(outcome.note)
        place = Place("chess:" + game["id"], "", "棋局", game["name"])
        if args.get("actor") == "他":
            now = self.clock.now()
            source = f"{game['id']}:new" if action == "new" else f"{game['id']}:{game['revision']}"
            self.arrive(Arrived(uuid4().hex, source, place, self.him, now, now,
                               outcome.text, outcome.images, checked=True,
                               directed=self.seeing.looking(place.id)))  # 她去干别的了，就只是条通知
        else:
            self.seeing.focus(place.id, place.label)
            self.store.skip([i.id for i in self.store.pending() if i.place.id == place.id])  # 棋盘她刚看过了
        if action in ("new", "open") or args.get("actor") != "他":
            self.game = game["id"] if game["paired"] else ""
            self.store.put("chess_current", self.game)
        await self.refresh("chess")

    def application(self):
        @web.middleware
        async def guard(request, handler):
            if request.path.startswith("/api/") and not hmac.compare_digest(
                    request.headers.get("Authorization", "").encode(), f"Bearer {self.token}".encode()):
                raise web.HTTPUnauthorized()
            try:
                response = await handler(request)
            except httpx.HTTPError:
                return web.json_response({"text": "那边没连上，等一会儿再看。"}, status=503)
            response.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                     "X-Content-Type-Options": "nosniff"})
            return response

        async def saved(name, form, path):
            """沙盒里存着的一份，没有就是 404。"""
            if not re.fullmatch(form, name):
                raise web.HTTPNotFound()
            try:
                return await self.file(path.format(name))
            except httpx.HTTPStatusError as error:
                if error.response.status_code == 400:
                    raise web.HTTPNotFound() from error
                raise

        async def page(request):
            name = "chess" if request.path.startswith("/chess/") else "street"
            return web.Response(body=await self.file(f"tools/{name}/current/page.html"), content_type="text/html")

        async def chess(request):
            if not self.game:
                raise web.HTTPNotFound(text="还没有一起下的棋。")
            raise web.HTTPFound("/chess/" + self.game)

        async def works_page(request):
            return web.FileResponse(ASSETS / "works.html")

        async def asset(request):
            return web.FileResponse(ASSETS / request.match_info["name"])

        async def new_page(request):
            return web.FileResponse(ASSETS / "chess-new.html")

        async def new_game(request):
            try:
                data = await request.json()
                if not isinstance(data, dict) or not re.fullmatch(r"[a-f0-9]{32}", data["id"]):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return web.json_response({"text": "没认清这次开局。"}, status=400)
            got = await self.invoke("chess", "new", Call("human:" + data["id"], "开一盘", "", {}, {}),
                                    {"kind": request.match_info["kind"], "name": "", "mode": "一起", "color": "黑", "actor": "他"})
            if got.state != "done":
                return web.json_response({"text": got.text}, status=409)
            return web.json_response({"url": "/chess/" + json.loads(got.note)["id"]})

        async def sites(request):
            return web.json_response([row | {"url": self.sites_base + "/" + quote(row["name"]) + "/",
                                             "cover": self.sites_base + row["cover"] if row["cover"] else ""}
                                      for row in await self.sites()])

        async def works(request):
            rows = [{k: work[k] for k in ("id", "description", "at")} | {
                "kind": "image" if path.suffix == ".webp" else "audio"}
                for work in self.ledger.open("work") if (path := self.work_file(work))]
            return web.json_response(sorted(rows, key=lambda work: work["at"], reverse=True))

        async def work(request):
            row = self.ledger.get("work", request.match_info["id"])
            if not row or not (path := self.work_file(row)):
                raise web.HTTPNotFound()
            return web.FileResponse(path, headers={"Content-Type": "image/webp" if path.suffix == ".webp" else "audio/ogg"})

        async def font(request):
            return web.FileResponse(FONT)

        async def board(request):
            game = json.loads(await saved(request.match_info["game"], r"[a-f0-9]+", "data/chess/{}.json"))
            return web.json_response(game | {"poll": config.PLAY_POLL_SECONDS})

        async def move(request):
            try:
                data = await request.json()
                if not isinstance(data, dict) or not all(type(data[k]) is int for k in ("row", "column", "revision")):
                    raise ValueError
                if not re.fullmatch(r"[a-f0-9]+", data["id"]):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return web.json_response({"text": "没认清要落在哪里。"}, status=400)
            got = await self.invoke("chess", "move", Call("human:" + data["id"], "下棋", "", {}, {}),
                                    {k: data[k] for k in ("row", "column", "revision")} | {"game": request.match_info["game"], "actor": "他"})
            return web.json_response({"text": got.text}, status=200 if got.state == "done" else 409)

        async def walks(request):
            await self.invoke("street", "clean", Call(uuid4().hex, "收照片", "", {}, {}), {})
            return web.Response(body=await self.file("data/street/walks.json"), content_type="application/json")

        async def image(request):
            return web.Response(body=await saved(request.match_info["image"], r"[a-f0-9]+\.webp", "data/street/images/{}"),
                                content_type="image/webp")

        app = web.Application(middlewares=[guard], client_max_size=config.PLAY_REQUEST_BYTES)
        app.add_routes([web.get("/chess", chess), web.get("/chess/new/{kind}", new_page), web.get("/chess/{game}", page), web.get("/walk", page),
                        web.get("/works", works_page), web.get("/api/works", works), web.get("/api/works/{id}", work),
                        web.get("/assets/{name:collection\\.(?:css|js)}", asset), web.post("/api/chess/new/{kind}", new_game),
                        web.get("/api/sites", sites),
                        web.get("/font.woff", font),
                        web.get("/api/chess/{game}", board), web.post("/api/chess/{game}", move),
                        web.get("/api/walks", walks), web.get("/api/walks/images/{image}", image)])
        return app

    def sites_application(self):
        async def page(request):
            path = request.match_info["path"]
            if path in ("", "walks", "walks/"):
                target = f"{self.base}/walk#{self.token}" if path else f"{self.base}/works?tab=sites#{self.token}"
                raise web.HTTPFound(target, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
            if ".." in path.split("/") or "\\" in path:
                raise web.HTTPNotFound()
            headers = {key: request.headers[key] for key in ("Range", "If-Range") if key in request.headers}
            async with self.site(path, request.method, headers) as upstream:
                headers = {key: upstream.headers[key] for key in (
                    "Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag")
                    if key in upstream.headers}
                if "Location" in upstream.headers:
                    headers["Location"] = upstream.headers["Location"].removeprefix("/sites")
                headers["X-Content-Type-Options"] = "nosniff"
                response = web.StreamResponse(status=upstream.status_code, headers=headers)
                await response.prepare(request)
                async for chunk in upstream.aiter_raw():
                    await response.write(chunk)
                return response

        app = web.Application()
        app.router.add_get("/{path:.*}", page)
        return app

    async def run(self):
        runner = web.AppRunner(self.application())
        sites = web.AppRunner(self.sites_application())
        await runner.setup()
        await sites.setup()
        try:
            await web.TCPSite(runner, self.host, config.PLAY_PORT).start()
            await web.TCPSite(sites, self.host, config.SITES_PORT).start()
            while True:
                await self.clock.sleep(config.SANDBOX_POLL_SECONDS)
                await self.refresh("chess", "sites")
        finally:
            await sites.cleanup()
            await runner.cleanup()
