"""浏览器：登录都留在 Chromium 里，出去的只有字、按钮和画面。"""
import asyncio
import base64
import mimetypes
import re
from io import BytesIO
from ipaddress import ip_address, ip_network
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from PIL import Image
from playwright.async_api import Error

from .. import config
from ..things import Refused
from .webpage import WebPage

VISIBLE = """const inView = r => r.width && r.height && r.bottom > 0 && r.top < innerHeight;"""
# 有的网页把内容包在组件里面（B 站的评论就是），一层层走进去读
TEXT = "() => {" + VISIBLE + """
  const lines = [], range = document.createRange();
  const walk = (node, shown) => {
    if (node.nodeType === Node.TEXT_NODE) {
      if (!node.textContent.trim()) return;
      range.selectNodeContents(node);
      if (shown && inView(range.getBoundingClientRect())) lines.push(node.textContent.trim());
      return;
    }
    if (['SCRIPT', 'STYLE', 'NOSCRIPT'].includes(node.tagName)) return;
    if (node.nodeType === Node.ELEMENT_NODE) shown = getComputedStyle(node).visibility !== 'hidden';
    for (const child of (node.shadowRoot || node).childNodes) walk(child, shown);
  };
  walk(document.body, true);
  return lines.join('\\n');
}"""
CONTROLS = "() => {" + VISIBLE + """
  const all = root => [...root.querySelectorAll('*')].flatMap(e => e.shadowRoot ? [e, ...all(e.shadowRoot)] : [e]);
  return all(document).filter(e => e.matches('button, a, input, textarea, select, [role=button], [contenteditable=true]'))
    .filter(e => inView(e.getBoundingClientRect()) && getComputedStyle(e).visibility !== 'hidden');
}"""
LABELS = """list => list.map((e, i) => ({id: i + 1, type: e.type || '',
  text: e.getAttribute('aria-label') || e.placeholder || e.innerText || '', value: e.type === 'password' ? '' : e.value || ''}))"""
LOCKED = """() => [...document.querySelectorAll('input[type=password], iframe[src*="captcha"], [data-sitekey]')]
  .some(e => e.getBoundingClientRect().width)"""
HIS = re.compile(r"密码|验证码|人机验证|银行卡|付款|支付|password|captcha|credit.card|checkout", re.I)
NEVER = re.compile(r"投币|打赏|充电|送礼|购买|coin|donat|super chat|purchase", re.I)  # 花钱的
ASK_FIRST = re.compile(r"注册|同意.*条款|sign.up|create.account|accept.*terms", re.I)
HOME = tuple(map(ip_network, ("0.0.0.0/8", "10.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
                              "::/127", "fc00::/7", "fe80::/10")))
# 只留画布，盖在上面的按钮、小地图都不进图
CANVAS = ("body * { visibility: hidden !important; transition: none !important } canvas { visibility: visible !important } "
          "body *:not(canvas, :has(canvas)) { opacity: 0 !important }")
KEYS = ("Enter", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Space")


class Browser:
    def __init__(self, context, gate, pictures, asks, sites="", store=None, preview=None):
        """sites：她自己那些网页在哪儿。"""
        self.sites, self.opening = sites, asyncio.Lock()
        self.context, self.gate, self.pictures, self.asks = context, gate, pictures, asks
        self.pages, self.controls, self.locks = {}, {}, {}
        self.web = WebPage(self)
        self.preview = preview
        self.store = store
        # 她的程序重启，浏览器不跟着关。开着的页和在等他登录的都记下，重启后接着用
        self.opened = store.get("browser_opened", {}) if store else {}
        self.paused = store.get("browser_paused", {}) if store else {}

    def save(self):
        if self.store:
            self.store.put("browser_opened", self.opened)
            self.store.put("browser_paused", self.paused)

    async def target(self, page):
        session = await self.context.new_cdp_session(page)
        info = await session.send("Target.getTargetInfo")
        await session.detach()
        return info["targetInfo"]["targetId"]

    async def pause(self, id, page):
        if urlsplit(page.url).netloc in self.asks:
            if id not in self.paused:
                self.paused[id] = {"url": page.url, "release": False}
            self.save()

    async def restore(self):
        pages = {await self.target(page): page for page in self.context.pages}
        self.opened = {id: target for id, target in self.opened.items() if target in pages}
        self.paused = {id: state for id, state in self.paused.items() if id in self.opened}
        self.save()
        for id, target in self.opened.items():
            await self.take(id, pages[target])

    async def take(self, id, page):
        page.set_default_timeout(config.EXIT_SECONDS * 1000)
        self.pages[id], self.locks[id], self.controls[id] = page, asyncio.Lock(), None
        await self.web.prepare(id, page)

    async def drop(self, id):
        self.opened.pop(id, None)
        self.save()
        await self.pages.pop(id).close()
        await self.web.forget(id)
        del self.controls[id], self.locks[id]

    async def waiting(self):
        for id, lock in [(id, self.locks[id]) for id in self.paused]:
            async with lock:
                if id not in self.paused:
                    continue
                page = self.pages[id]
                try:
                    async with asyncio.timeout(5):
                        if not page.is_closed():
                            await self.ready(page, urlsplit(self.paused[id]["url"]).hostname)
                except (Refused, Error, TimeoutError):
                    continue
                state = self.paused.pop(id)
                self.asks.pop(urlsplit(state["url"]).netloc, None)
                self.save()
            if state["release"] or page.is_closed():
                await self.act("close", {"page": id})

    async def act(self, operation, args):
        if operation == "open":
            return await self.open(args["url"])
        id = args["page"]
        async with self.locks.get(id, self.opening):
            if id not in self.pages:
                return {"state": "failed", "text": "那个网页已经关了。", "closed": True}
            if operation == "release" and id in self.paused:
                self.paused[id]["release"] = True
                self.save()
                return {"state": "question", "text": "这个网页要登录或过验证，得等他来。", "page": id}
            if operation in ("close", "release"):
                paused = self.paused.pop(id, None)
                if paused:
                    self.asks.pop(urlsplit(paused["url"]).netloc, None)
                await self.drop(id)
                return {"state": "done", "text": "网页关了。"}
            try:
                await self.ready(self.pages[id])
                return await self.perform(id, self.pages[id], operation, args)
            except Refused:
                await self.pause(id, self.pages[id])
                raise

    async def reach(self, url):
        """只去外面的网站和她自己的网页，家里别的机器和服务不给碰。"""
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise Refused("这个网址打不开。")
        if self.sites and url.startswith(self.sites):
            return
        try:
            found = await asyncio.get_running_loop().getaddrinfo(parts.hostname, None)
        except OSError:
            return  # 查不到地址，浏览器自己会打不开
        if any(ip_address(address[4][0]) in net for address in found for net in HOME if ip_address(address[4][0]).version == net.version):
            raise Refused("这个网址不能打开。")

    async def destination(self, url):
        target = self.preview and self.preview.target(url)
        if target:
            return target
        await self.reach(url)
        return url

    async def goto(self, page, url):
        if self.preview:
            if page.url != "about:blank":
                await page.unroute(self.preview.urls)
            if self.preview.urls.match(url):
                await page.route(self.preview.urls, self.preview.serve)
        await page.goto(url, wait_until="domcontentloaded")
        if self.preview and url.startswith(self.preview.play + "/"):
            # 足迹重新归类时可能几秒没有回包，等页面完成第一次渲染再交给手。
            await page.wait_for_function("() => document.getElementById('count')?.textContent || "
                                         "document.getElementById('error')?.textContent")

    async def open(self, url):
        if any(state["release"] and state["url"] == url for state in self.paused.values()):
            return {"state": "question", "text": "这个网页要登录或过验证，得等他来。"}
        url = await self.destination(url)
        page = await self.context.new_page()
        id = uuid4().hex
        self.opened[id] = await self.target(page)
        self.save()
        await self.take(id, page)
        try:
            await self.goto(page, url)
        except Error:
            await self.drop(id)
            raise
        try:
            return await self.read(id, page)
        except Refused as error:
            await self.pause(id, page)
            return {"state": "question", "text": str(error), "page": id}

    async def ready(self, page, waiting_for=None):
        """登录掉了、要验证了，就叫他来。好了自己撤掉。"""
        site = urlsplit(page.url).netloc
        # 登录途中会跳到谷歌，回到油管并确认已登录才能释放原页。
        youtube = "www.youtube.com"
        if site == youtube or waiting_for == youtube:
            logged_in = site == youtube and await page.evaluate("() => window.ytcfg?.get('LOGGED_IN')")
            if logged_in is False or (waiting_for == youtube and not logged_in):
                self.asks[youtube] = "油管要重新登录。"
                raise Refused("油管掉登录了，得等他重新登。")
        if re.search(r"/(login|signin|challenge)(/|\?|$)", page.url, re.I) or await page.evaluate(LOCKED):
            self.asks[site] = f"{site} 要重新登录或者验证。"
            raise Refused("这个网页要登录或过验证，得等他来。")
        self.asks.pop(site, None)

    async def read(self, id, page):
        await self.ready(page)
        if self.controls[id]:
            await self.controls[id].dispose()
        self.controls[id] = await page.evaluate_handle(CONTROLS)
        return {"state": "done", "text": await page.evaluate(TEXT), "title": await page.title(), "page": id, "cursor": page.url,
                "controls": await self.controls[id].evaluate(LABELS)}

    async def control(self, id, page, number):
        item = (await self.controls[id].get_property(str(number - 1))).as_element()
        if not item:
            raise Refused("网页刚变了样，刚才那个按钮找不到了。")
        label = " ".join([await item.inner_text(), await item.get_attribute("type") or "",
                          await item.get_attribute("aria-label") or ""])
        if HIS.search(label):
            self.asks[urlsplit(page.url).netloc] = f"{urlsplit(page.url).netloc} 碰到密码、验证或付款了，要你来点。"
            raise Refused("这一步涉及密码、验证或付款，得等他自己来点。")
        if NEVER.search(label):
            raise Refused("这一步要花钱或打赏，没点。")
        if ASK_FIRST.search(label):
            raise Refused("要注册或者同意条款，得先问过他。")
        return item

    async def perform(self, id, page, operation, args):
        if operation in ("screen", "next", "back", "navigate", "inbox", "resume", "position", "batch", "asset"):
            return await self.web.act(id, page, operation, args)
        if operation == "video":
            from .video import segment
            return await segment(page, self.pictures, args)
        if operation == "screenshot":
            return {"state": "done", "text": "眼前是这样。", "images": [self.pictures.add(
                await (self.still(page) if args.get("still") else page.screenshot(type="png")))]}
        if operation == "request":
            return await self.request(page, args)
        if operation == "wait":
            # 先等着，再去点，等它自己的那次请求回来
            async with page.expect_response(args["url"]) as pending:
                if "then" in args:
                    await self.perform(id, page, args["then"]["operation"], args["then"]["args"])
            response = await pending.value
            return {"state": "done" if response.ok else "failed", "text": await response.text(), "status": response.status}
        if operation == "download":
            async with page.expect_download() as pending:
                await (await self.control(id, page, args["control"])).click()
            got = await pending.value
            data = Path(await got.path()).read_bytes()
            await got.delete()
            return {"state": "done", "text": "文件下好了。", "files": [{"name": got.suggested_filename, "data": base64.b64encode(data).decode()}]}
        if operation == "click":
            await (await self.control(id, page, args["control"])).click()
        elif operation == "fill":
            item = await self.control(id, page, args["control"])
            await self.gate.check(args["text"])
            await item.fill(args["text"])
        elif operation == "upload":
            await self.upload(await self.control(id, page, args["control"]), args["files"])
        elif operation == "scroll":
            await page.mouse.wheel(args["x"], args["y"])
        elif operation == "point":
            # 只给读不出按钮的画布用，别的照编号点
            await page.locator("canvas").nth(args["canvas"]).click(position={"x": args["x"], "y": args["y"]})
        elif operation == "press" and args["key"] in KEYS:
            if "canvas" in args:  # 键要落在画布上：等它画出来，再选中它
                await self.still(page)
                await page.locator("canvas").nth(args["canvas"]).evaluate("c => (c.closest('[tabindex]') || c).focus()")
            await page.keyboard.press(args["key"], delay=args.get("hold", 0) * 1000)
        elif operation != "read":
            raise ValueError("没有这个做法。")
        return await self.read(id, page)

    async def still(self, page):
        """等画布上的画面出来、停下再截，只截画布。中间一片纯色，就是还没画出来。"""
        before = None
        async with asyncio.timeout(config.STILL_SECONDS):
            while True:
                shot = await page.screenshot(type="png", style=CANVAS)
                image = Image.open(BytesIO(shot)).convert("L")
                w, h = image.size
                middle = image.crop((w // 4, h // 4, w * 3 // 4, h * 3 // 4))
                low, high = middle.getextrema()
                if low != high and middle.tobytes() == before:
                    return shot
                before = middle.tobytes()
                await asyncio.sleep(config.STILL_GAP)

    async def upload(self, item, files):
        ready = [{"name": f["name"], "buffer": base64.b64decode(f["data"]),
                  "mimeType": mimetypes.guess_type(f["name"])[0] or "application/octet-stream"} for f in files]
        for file in ready:
            await self.gate.file(file["name"], file["buffer"])
        await item.set_input_files(ready)

    async def request(self, page, args):
        """借这一页的登录，跟同一个网站要东西。"""
        url, method, body = args["url"], args["method"].upper(), args.get("body", "").encode()
        if urlsplit(url)[:2] != urlsplit(page.url)[:2]:
            raise Refused("只能借这一页的登录办事。")
        kind = args.get("content_type", "application/json")
        if method != "GET" or body:
            await self.gate.request(url, body, kind)
        response = await page.request.fetch(url, method=method, data=body or None, headers={"Content-Type": kind}, max_redirects=0)
        if response.status in (401, 403):
            self.asks[urlsplit(url).netloc] = f"{urlsplit(url).netloc} 进不去了，可能要重新登录。"
            raise Refused("这个网页进不去了，可能掉了登录，得等他重新登。")
        return {"state": "done" if response.ok else "failed", "text": await response.text(), "status": response.status}

    async def close(self):
        """只关她开的页，浏览器和登录都留着。"""
        for id, page in self.pages.items():
            if id not in self.paused:
                await page.close()
            await self.web.forget(id)
