"""在网上做的、一屏一屏看：接住网页回包，保留眼前这一屏。"""
import asyncio
import json
import re
from urllib.parse import urlsplit

from playwright.async_api import Error, TimeoutError

from .. import config
from ..things import Refused

MUTE = """(() => {
  const mute = e => { if (e instanceof HTMLMediaElement) e.muted = true; };
  document.addEventListener('play', e => mute(e.target), true);
  new MutationObserver(() => document.querySelectorAll('video,audio').forEach(mute))
    .observe(document, {childList:true, subtree:true});
})();"""
VISIBLE = """() => [...document.querySelectorAll('a[href],img')].filter(e => {
  const r=e.getBoundingClientRect();
  return r.width && r.height && r.bottom>0 && r.top<innerHeight;
}).map(e => ({url:e.href || e.currentSrc, text:e.innerText || e.alt || '', image:e.tagName==='IMG'}))"""
API = re.compile(r'https://(?:x\.com/i/api/graphql/.*|(?:www\.)?youtube\.com/youtubei/v1/.*|'
                 r'api\.bilibili\.com/x/(?:web-interface/(?:nav|popular|wbi/index/top/feed/rcmd|wbi/search/type)|'
                 r'polymer/web-dynamic/v1/feed/all|v2/reply(?:/wbi/main|/reply)?|msgfeed/(?:reply|at))(?:\?.*)?|'
                 r'api\.vc\.bilibili\.com/(?:session_svr/v1/session_svr/get_sessions|account/v1/user/cards)(?:\?.*)?|'
                 r'www\.google\.com/maps/photometa/v1.*)')
DISMISS = re.compile(r'^(拒绝所有|仅必要|关闭广告|Reject all|Only necessary|Close ad)$', re.I)


class WebPage:
    def __init__(self, browser):
        self.browser = browser
        self.responses, self.tasks, self.count, self.api_count = {}, {}, {}, {}
        self.listeners = {}

    async def prepare(self, id, page):
        self.responses[id], self.tasks[id], self.count[id], self.api_count[id] = [], set(), 0, 0
        await page.add_init_script(MUTE)

        async def received(response):
            try:
                body = json.loads((await response.text()).removeprefix(")]}'"))  # 谷歌在 JSON 前面垫了这几个字
            except (Error, ValueError):
                body = {"unreadable": True}
            self.responses[id].append({"url": response.url, "status": response.status, "body": body})

        def capture(response):
            self.count[id] += 1
            if API.fullmatch(response.url):
                self.api_count[id] += 1
                task = asyncio.create_task(received(response))
                self.tasks[id].add(task)
                task.add_done_callback(self.tasks[id].discard)
        page.on("response", capture)
        self.listeners[id] = (page, capture)

    async def forget(self, id):
        page, capture = self.listeners.pop(id)
        page.remove_listener("response", capture)
        await asyncio.gather(*self.tasks.pop(id))
        del self.responses[id], self.count[id], self.api_count[id]

    async def settle(self, id, page):
        """等网页自己忙完：抓到目标接口回包后，接口静默即放行；不因埋点、心跳等无关请求干等。"""
        host = urlsplit(page.url).hostname or ""
        api_only = host == "x.com" and not page.url.startswith(("https://x.com/messages", "https://x.com/compose"))
        for _ in range(config.WEB_SETTLE_TRIES):
            before_all, before_api = self.count[id], self.api_count[id]
            await asyncio.sleep(config.WEB_SETTLE_SECONDS)
            if self.tasks[id]:
                continue
            if self.api_count[id] > 0 and self.api_count[id] == before_api:
                return
            if not api_only and self.api_count[id] == 0 and self.count[id] == before_all:
                return

    async def act(self, id, page, operation, args):
        b = self.browser
        if operation == "screen":
            await self.settle(id, page)
            await self.dismiss(id, page)
            got = await b.read(id, page)
            host = urlsplit(page.url).hostname
            if host == "x.com":  # 油管登没登录，read 已经问过它自己了
                account = page.locator('a[data-testid="AppTabBar_Profile_Link"]')
                try:
                    await account.wait_for(timeout=config.WEB_ACCOUNT_SECONDS * 1000)
                except TimeoutError:
                    b.asks[host] = "她的账号掉登录了，要重新登一下。"
                    raise Refused("账号掉登录了，得等他重新登。")
                got["identity"] = (await account.get_attribute("href")).strip("/")
            packets = self.responses[id][:]
            self.responses[id].clear()
            # 油管首屏的数据、B 站视频自己的简介，都随网页一起回来，不另外去要
            if host == "www.youtube.com":
                initial = await page.evaluate("() => ({data:window.ytInitialData, player:window.ytInitialPlayerResponse})")
                packets.append({"url": page.url, "status": 200, "body": initial})
            if host == "www.bilibili.com":
                video = await page.evaluate("() => window.__INITIAL_STATE__?.videoData")
                if video:
                    packets.append({"url": "https://api.bilibili.com/x/web-interface/view", "status": 200, "body": {"code": 0, "data": video}})
            for packet in packets:
                api = urlsplit(packet["url"])
                if api.hostname not in ("api.bilibili.com", "api.vc.bilibili.com"):
                    continue
                body = packet["body"]
                nav = api.path == "/x/web-interface/nav"
                # 通知接口本身是 JSON，没有登录框。等下次接口确认登录后再撤提示。
                if body.get("code") == -101 or (nav and body.get("code") == 0 and not body["data"]["isLogin"]):
                    b.asks["B 站"] = "B 站要重新登录。"
                    raise Refused("B 站掉登录了，得等他重新登。")
                if body.get("code") == 0 and (nav or api.path.startswith(("/x/msgfeed/", "/session_svr/"))):
                    b.asks.pop("B 站", None)
            if re.search(r"账号已被冻结|账号已被封禁|Your account is suspended", got["text"]):
                b.asks[urlsplit(page.url).netloc] = "她的账号被封了，要去看看。"
                raise Refused("这个网站的账号被封了，得等他来看看。")
            return got | {"packets": packets, "visible": await page.evaluate(VISIBLE),
                          "uploads": await page.locator('input[type="file"]').evaluate_all(
                              "els => els.map((e,i) => ({file_input:i,accept:e.accept,multiple:e.multiple}))"),
                          "images": [b.pictures.add(await page.screenshot(type="png"))]}
        if operation == "next":
            await page.mouse.wheel(0, await page.evaluate("innerHeight"))
        elif operation == "back":
            await page.go_back(wait_until="domcontentloaded")
        elif operation == "navigate":
            self.api_count[id] = 0
            await b.goto(page, await b.destination(args["url"]))
        elif operation == "inbox":
            async with page.expect_response("**/youtubei/v1/notification/get_notification_menu*"):
                await page.locator("ytd-notification-topbar-button-renderer button").click()
        elif operation == "resume":
            await page.evaluate("y => window.scrollTo(0,y)", args["offset"])
        elif operation == "position":
            return {"state": "done", "text": "记住读到这里了。", "url": page.url,
                    "offset": await page.evaluate("scrollY")}
        elif operation == "batch":
            return await self.batch(id, page, args)
        elif operation == "asset":
            visible = await page.evaluate(VISIBLE)
            if args["url"] not in [v["url"] for v in visible if v["image"]]:
                raise Refused("眼前没有那张图。")
            response = await page.request.get(args["url"])
            if not response.ok:
                return {"state": "failed", "text": "图没能存下来。"}
            return {"state": "done", "text": "收好了。", "images": [b.pictures.add(await response.body())]}
        else:
            raise ValueError("没有这个做法。")
        return await self.act(id, page, "screen", {})

    async def dismiss(self, id, page):
        got = await self.browser.read(id, page)
        for control in got["controls"]:
            if DISMISS.fullmatch(control["text"].strip()):
                await (await self.browser.control(id, page, control["id"])).click()
                break

    async def batch(self, id, page, args):
        b = self.browser
        for step in args["steps"]:
            op, values = step["operation"], dict(step["args"])
            if op not in ("click", "fill", "select", "upload", "press", "point", "drag", "download"):
                raise Refused("这一步做不了。")
            got = await b.read(id, page)
            if "label" in values:
                label = values.pop("label")
                deadline = asyncio.get_running_loop().time() + config.EXIT_SECONDS
                while True:
                    matches = [c for c in got["controls"] if c["text"].strip() == label]
                    if matches or asyncio.get_running_loop().time() >= deadline:
                        break
                    await asyncio.sleep(config.WEB_SETTLE_SECONDS)
                    got = await b.read(id, page)
                if len(matches) != 1:
                    return {"state": "failed", "text": "网页上没找准要点的按钮。"}
                values["control"] = matches[0]["id"]
            if op in ("click", "press", "point", "drag"):
                # 转发已有文字和图也会公开，不能只查新填的字。
                await b.gate.check(got["text"])
                await b.gate.file("screen.png", await page.screenshot(type="png"))
            if op == "upload" and "file_input" in values:
                await b.upload(page.locator('input[type="file"]').nth(values["file_input"]), values["files"])
            elif op == "select":
                await b.gate.check(values["text"])
                await (await b.control(id, page, values["control"])).select_option(label=values["text"])
            elif op == "drag":
                canvas = page.locator("canvas").nth(values["canvas"])
                box = await canvas.bounding_box()
                await page.mouse.move(box["x"] + values["x"], box["y"] + values["y"])
                await page.mouse.down()
                await page.mouse.move(box["x"] + values["to_x"], box["y"] + values["to_y"])
                await page.mouse.up()
            else:
                got = await b.perform(id, page, op, values)
                if got["state"] != "done" or op == "download":
                    return got
        got = await self.act(id, page, "screen", {})
        # 没出现预期的网页原文，不宣称已经发出，也不补点一次。
        if args["expect"] not in got["text"] or not args["expect"]:
            return got | {"state": "uncertain", "text": "网页上点过了，但没看出成没成。"}
        return got
