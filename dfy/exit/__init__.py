"""沙盒的出口。登录、私事、花钱都守在这边，沙盒里的程序只能从这两个口子出来。"""
import asyncio
import base64
import hmac

from aiohttp import web
from playwright.async_api import Error, async_playwright

from sandbox import LIMITS

from .. import config
from ..hands.work import Call
from ..things import Refused
from .browser import Browser
from .creative import Creative
from .gate import Gate
from .mouse import Mouse
from .preview import Preview
from .materials import Materials
from .remote import Remote

READ_ONLY_BROWSE = frozenset({
    "open", "navigate", "read", "screen", "next", "back",
    "screenshot", "still", "asset", "position", "resume", "inbox", "video",
})


class Exit:
    def __init__(self, env, store, clock, models, private, check_file, asks, pictures, hands, hear, transport=None):
        """private(字)、check_file(文件名, 内容) → Permission。asks：要他动手的事。"""
        self.env, self.asks, self.pictures = env, asks, pictures
        self.gate = Gate(private, check_file, store, clock, env)
        self.remote = Remote(env["SANDBOX_URL"], env["SANDBOX_TOKEN"], store, clock, pictures, hands, hear)
        self.creative = Creative(env, clock, transport)
        self.creative.connect(self.gate)
        self.materials = Materials(models, pictures)
        hands.queue.check = self.materials.outcome
        self.mouse = Mouse(models, self.browse, self.public, read=self.materials.read)
        hands.register(self.mouse.tool())
        self.playwright = self.browser = self.runner = None
        self.opening = asyncio.Lock()

    async def _browser(self):
        async with self.opening:
            if not self.browser or not self.browser.context.browser.is_connected():
                self.playwright = self.playwright or await async_playwright().start()
                try:
                    chromium = await self.playwright.chromium.connect_over_cdp(self.env["CHROMIUM_CDP"])
                except Error as error:
                    self.asks["浏览器"] = "她的浏览器没开，帮她开一下。"
                    raise Refused("浏览器没开着，得等他打开。") from error
                self.asks.pop("浏览器", None)
                browser = Browser(chromium.contexts[0], self.gate, self.pictures, self.asks,
                                  self.env["SANDBOX_URL"].rstrip("/") + "/sites/", self.gate.store, Preview(self.env))
                # 续上所有登录页以后，后台才可以逐页检查。
                await browser.restore()
                self.browser = browser
            return self.browser

    async def public(self, text, operation):
        await self.gate.check(text)
        return await operation()

    async def browse(self, operation, args):
        try:
            return await (await self._browser()).act(operation, args)
        except Refused as error:
            return {"state": "question", "text": str(error)}
        except (Error, OSError) as error:
            if operation in ("open", "navigate") and "ERR_NAME_NOT_RESOLVED" in str(error):
                return {"state": "failed", "text": "这个网址的域名解析不了，网页没打开。", "error": str(error)}
            if operation in READ_ONLY_BROWSE:
                return {"state": "failed", "text": "网页卡住没反应，刚才没打开。", "error": str(error)}
            return {"state": "uncertain", "text": "网页卡住没反应，拿不准刚才那下成没成。", "error": str(error)}

    def application(self):
        @web.middleware
        async def guard(request, handler):
            if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), f"Bearer {self.env['EXIT_TOKEN']}".encode()):
                raise web.HTTPUnauthorized()
            try:
                return web.json_response(await handler(await request.json()))
            except Refused as error:
                return web.json_response({"state": "question", "text": str(error)})
            except (KeyError, ValueError, TypeError) as error:
                return web.json_response({"state": "failed", "text": "参数不对。", "error": repr(error)}, status=400)

        async def browser(data):
            got = await self.browse(data["operation"], data["args"])
            images = [base64.b64encode((self.pictures.files / f).read_bytes()).decode() for f in got.get("images", ())]
            return got | {"images": images}

        async def paid(data):
            return await self.gate.paid(**data)

        async def creators(data):
            return self.creative.catalog(data)

        async def check(data):
            await self.gate.check(data["text"])
            return {"state": "done", "text": "可以。"}

        async def mouse(data):
            text = data.get("text", "")
            got = await self.mouse.run(Call("", text, text, {}, {}), data)
            return {"state": got.state, "text": got.text}

        app = web.Application(middlewares=[guard], client_max_size=LIMITS["body_bytes"])
        app.add_routes([web.post("/browser", browser), web.post("/paid", paid),
                        web.post("/creative", creators), web.post("/creative/stop", self.creative.stop),
                        web.post("/creative/result", self.creative.result),
                        web.post("/creative/check", check),
                        web.post("/creative/browser_mouse", mouse)])
        return app

    async def start(self):
        """重启前没做完的活会接着找出口，所以先开门。"""
        self.runner = web.AppRunner(self.application())
        await self.runner.setup()
        await web.TCPSite(self.runner, self.env.get("EXIT_HOST", "127.0.0.1"), int(self.env.get("EXIT_PORT", config.EXIT_PORT))).start()
        await self.remote.refresh()

    async def run(self):
        async def waiting():
            while True:
                await asyncio.sleep(5)
                if self.browser:
                    await self.browser.waiting()
        async with asyncio.TaskGroup() as group:
            group.create_task(self.remote.watch())
            group.create_task(waiting())

    async def close(self):
        if self.runner:
            await self.runner.cleanup()
        await self.remote.http.aclose()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
