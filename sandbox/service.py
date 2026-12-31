"""她的沙盒：带令牌的 HTTP 口，网站和小游戏也从这里打开。"""
import asyncio
import hmac
import mimetypes
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit

from aiohttp import web

from .programs import Programs
from .runtime import inside


class SiteHead(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title, self.description, self.cover = "", "", ""
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            if attrs.get("name", "").lower() == "description":
                self.description = attrs.get("content", "")
            if attrs.get("property", "").lower() == "og:image":
                self.cover = attrs.get("content", "")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data


def application(runtime, token):
    limits = runtime.limits
    programs = Programs(runtime)

    @web.middleware
    async def gate(request, handler):
        # sites 是她做的网页，不含令牌；网页自己的请求不能进入管理接口。
        if not request.path.startswith("/sites/") and not hmac.compare_digest(
                request.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()):
            raise web.HTTPUnauthorized()
        try:
            return await handler(request)
        except (ValueError, LookupError, TypeError, OSError) as error:
            return web.json_response({"error": str(error)}, status=400)

    app = web.Application(middlewares=[gate], client_max_size=limits["body_bytes"])

    async def catalog(request):
        return web.json_response(runtime.catalog())

    async def call(request):
        data = await request.json()
        return web.json_response(await runtime.call(**data))

    async def edit(request):
        data = await request.json()
        return web.json_response(await runtime.code(data["operation"], data["args"]))

    async def cancel(request):
        return web.json_response(await runtime.cancel(**await request.json()))

    async def events(request):
        if request.method == "POST":
            ids = (await request.json())["ids"]
            with runtime.db:
                runtime.db.executemany("DELETE FROM events WHERE id=?", ((id,) for id in ids))
            return web.json_response({})
        return web.json_response([dict(row) for row in runtime.db.execute("SELECT * FROM events ORDER BY id")])

    async def version(request):
        data = await request.json()
        action = {"draft": runtime.draft, "install": runtime.install}[request.match_info["action"]]
        return web.json_response(await action(data["name"]))

    async def program(request):
        data = await request.json()
        if request.match_info["action"] == "start":
            await programs.put(**data)
        elif request.match_info["action"] == "stop":
            await programs.stop(data["name"])
        else:
            row = runtime.db.execute("SELECT log FROM programs WHERE name=?", (data["name"],)).fetchone()
            return web.json_response(row[0].decode(errors="replace"))
        return web.json_response({"text": "安排好了。"})

    async def file(request):
        root = runtime.root / "sites" if request.path.startswith("/sites/") else runtime.root
        path = inside(root, request.match_info["path"])
        headers = {"Content-Type": mimetypes.guess_type(path)[0] or "application/octet-stream",
                   "X-Content-Type-Options": "nosniff"}
        if root == runtime.root:
            return web.Response(body=path.read_bytes(), headers=headers)
        if path.is_dir():
            if not request.path.endswith("/"):
                raise web.HTTPFound(request.path + "/")
            path = inside(root, str(path.relative_to(root) / "index.html"))
            headers["Content-Type"] = "text/html"
        return web.FileResponse(path, headers=headers)

    async def sites(request):
        root, rows = runtime.root / "sites", []
        for index in root.glob("*/index.html"):
            path = inside(root, str(index.relative_to(root)))
            head = SiteHead()
            with path.open("rb") as source:
                head.feed(source.read(limits["site_head_bytes"]).decode("utf-8", errors="replace"))
            name = index.parent.name
            cover = urlsplit(urljoin("/" + quote(name) + "/", head.cover)).path if head.cover else ""
            if not cover:
                for image in (*sorted(index.parent.glob("*")), *sorted(index.parent.glob("*/*"))):
                    if image.is_file() and (mimetypes.guess_type(image)[0] or "").startswith("image/"):
                        inside(root, str(image.relative_to(root)))
                        cover = "/" + quote(image.relative_to(root).as_posix())
                        break
            rows.append({"name": name, "title": " ".join(head.title.split()) or name,
                         "description": " ".join(head.description.split()), "cover": cover, "at": path.stat().st_mtime})
        return web.json_response(sorted(rows, key=lambda row: row["at"], reverse=True))

    async def life(app):
        async def clean():
            while True:
                runtime.clean()
                await runtime.clock.sleep(limits["sweep_seconds"])
        programs.start()
        cleaner = asyncio.create_task(clean())
        yield
        cleaner.cancel()
        await asyncio.gather(cleaner, return_exceptions=True)
        await programs.close()
        runtime.db.close()

    app.cleanup_ctx.append(life)
    app.add_routes([web.get("/tools", catalog), web.post("/call", call), web.post("/code", edit),
                    web.post("/cancel", cancel),
                    web.get("/events", events), web.post("/events/ack", events),
                    web.post("/tools/{action}", version), web.post("/programs/{action}", program),
                    web.get("/file/{path:.*}", file), web.get("/sites", sites), web.get("/sites/{path:.*}", file)])
    return app
