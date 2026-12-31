"""她在浏览器里看自己的作品。复用客户端页面，只有主程序向作品服务出示令牌。"""
import re
from urllib.parse import urlsplit

import httpx

from .. import config
from ..things import Refused


class Preview:
    def __init__(self, env):
        self.play = env["PLAY_URL"].rstrip("/")
        self.sites = env["SITES_URL"].rstrip("/")
        self.token = env["PLAY_TOKEN"]
        self.urls = re.compile(r"^(?:" + re.escape(self.play) + "|" + re.escape(self.sites) + ")/")

    def target(self, url):
        """旧的 walks 入口仍能打开。分享链接里的令牌不带进她的浏览器。"""
        if url == "走过的街":
            return self.play + "/walk"
        if url == "作品集":
            return self.play + "/works"
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin == self.sites:
            if parts.path in ("", "/"):
                return self.play + "/works?tab=sites"
            if parts.path in ("/walks", "/walks/"):
                return self.play + "/walk" + ("?" + parts.query if parts.query else "")
            return url
        if origin == self.play:
            if parts.path not in ("/walk", "/works"):
                raise Refused("这里只能打开自己的作品。")
            return parts._replace(fragment="").geturl()

    async def serve(self, route):
        """只取作品和静态网页，不转发写操作、浏览器凭据或服务端跳转。"""
        request = route.request
        path = urlsplit(request.url).path
        if request.method != "GET" or request.frame.parent_frame:
            return await route.fulfill(status=403)
        headers = {}
        if request.url.startswith(self.play + "/"):
            if not re.fullmatch(r"/(?:walk|works|font\.woff|assets/collection\.(?:js|css)|"
                                r"api/(?:sites|works(?:/[^/]+)?|walks(?:/images/[a-f0-9]+\.webp)?))", path):
                return await route.fulfill(status=404)
            if path.startswith("/api/"):
                if not request.frame.url.startswith(self.play + "/") or request.is_navigation_request():
                    return await route.fulfill(status=403)
                headers["Authorization"] = "Bearer " + self.token
            port = config.PLAY_PORT
        else:
            port = config.SITES_PORT
            if "range" in request.headers:
                headers["Range"] = request.headers["range"]
        async with httpx.AsyncClient(trust_env=False, timeout=config.EXIT_SECONDS) as client:
            try:
                response = await client.get(f"http://127.0.0.1:{port}{path}", headers=headers)
            except httpx.RequestError:
                return await route.fulfill(status=503, body="作品服务暂时连不上。")
        if response.is_redirect:
            return await route.fulfill(status=404)
        outgoing = {k: response.headers[k] for k in ("content-type", "accept-ranges", "content-range")
                    if k in response.headers}
        outgoing.update({"cache-control": "no-store", "referrer-policy": "no-referrer"})
        await route.fulfill(status=response.status_code, headers=outgoing, body=response.content)
