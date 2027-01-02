"""DeepSeek 网页搜索、搜图/识图与正文抓取：查新闻、找出处、读文章秒出结果，不必事事开浏览器。"""
import asyncio
import base64
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit

import httpx

from .. import config
from .work import Outcome, Tool

PRIVATE_NETS = tuple(map(ip_network, (
    "0.0.0.0/8", "10.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
    "::/127", "fc00::/7", "fe80::/10",
)))


def _bad_url(url: str) -> str:
    if not url:
        return "要给一个网址。"
    if len(url) > config.FETCH_URL_CHARS:
        return f"网址最长 {config.FETCH_URL_CHARS} 个字符。"
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError:
        return "网址看不懂。"
    if parts.scheme not in ("http", "https"):
        return "网址要是 http 或 https 开头。"
    if not parts.hostname:
        return "网址里没有主机名。"
    if parts.username or parts.password:
        return "网址里不要带账号密码。"
    return ""


async def _is_local(hostname: str) -> bool:
    try:
        found = await asyncio.get_running_loop().getaddrinfo(hostname, None)
    except OSError:
        return False
    for item in found:
        ip = ip_address(item[4][0])
        if any(ip in net for net in PRIVATE_NETS if ip.version == net.version):
            return True
    return False


def _image_fields(item: dict) -> tuple[str, str, str]:
    """兼容嵌套 image 对象或平铺字段，返回 (preview_url, origin_url, alt)。"""
    nested = item.get("image") if isinstance(item.get("image"), dict) else {}
    preview = str(nested.get("thumbnail_url") or nested.get("url")
                  or item.get("thumbnail_url") or "").strip()
    origin = str(nested.get("originurl") or item.get("originurl") or "").strip()
    alt = str(nested.get("image_alt") or item.get("image_alt") or "").strip()
    return preview, origin, alt


def _same(text, earlier):
    """两段摘要是不是同一篇：短的那段大半都在另一段里。"""
    a, b = ({t[n:n + 2] for n in range(len(t) - 1)} for t in ("".join(x.split()) for x in (text, earlier)))
    return bool(a and b) and len(a & b) >= config.SEARCH_SAME * min(len(a), len(b))


def _excerpt(text, query):
    """摘要里搜索词最集中的那一小段，想看全文再去抓。"""
    text = "\n".join(filter(None, (line.strip() for line in text.splitlines())))
    size = config.SEARCH_SUMMARY_CHARS
    if len(text) <= size:
        return text
    words = {w.casefold() for w in query.replace('"', " ").split() if not w.startswith("-") and ":" not in w}
    starts = [0, *(n + 1 for n, c in enumerate(text) if c in "\n。！？" and text[n + 1:n + 2].strip())]
    hits = {n: sum(w in text[n:n + size].casefold() for w in words) for n in starts}
    most = max(hits.values())
    # 开头就够好便用开头，不然从最靠近搜索词的那一句起
    best = 0 if hits[0] == most else max(n for n in starts if hits[n] == most)
    return "…" * bool(best) + text[best:best + size] + "…" * (best + size < len(text))


class WebSearch:
    """复用 Models 的 http 客户端与记账口，调用 DeepSeek 官方 Search（文字/搜图/识图）与 Fetch 接口。"""

    def __init__(self, models, clock, private, pictures=None):
        self.models, self.clock, self.private, self.pictures = models, clock, private, pictures

    def tools(self):
        return [
            Tool(
                "web_search",
                "快速搜网页（查新闻、资料、攻略、找原帖链接优先用这个，比开浏览器快很多）。支持 site:、-词、\"短语\"、after:2025。",
                {"query": f"搜什么，最多 {config.SEARCH_QUERY_CHARS} 字",
                 "count": {"type": "integer", "description": f"要几条，1 到 {config.SEARCH_MAX_COUNT}，默认 {config.SEARCH_COUNT}"}},
                self.search, ("query",), awaited=True,
            ),
            Tool(
                "web_image_search",
                "以文搜图或以图搜图/识图（查图片出处、画师、动漫角色、地标、物品或找参考图）。给 source 或 url 就是识图，只给 query 就是以文搜图。",
                {"query": "搜图关键词，或识图时的辅助提示词（可选）",
                 "source": "要拿来识图的消息编号或作品编号（可选，和 url 二选一）",
                 "url": "要拿来识图的公开图片网址（可选，和 source 二选一）",
                 "count": {"type": "integer", "description": f"要几条，1 到 {config.SEARCH_MAX_COUNT}，默认 {config.SEARCH_COUNT}"}},
                self.image_search, (), awaited=True,
            ),
            Tool(
                "web_fetch",
                "快速抓一个公开网页的 Markdown 正文（读文章、文档、公告优先用这个；要登录、刷社交动态或看视频再用浏览器）。",
                {"url": "http 或 https 开头的网址"},
                self.fetch, ("url",), awaited=True,
            ),
        ]

    async def _post(self, url: str, body: dict, purpose: str, billable):
        usage = {
            "purpose": purpose, "model": "deepseek-tools", "at": self.clock.now(),
            "read": 0, "written": 0, "cost": 0.0,
            "provider": urlsplit(url).hostname, "ok": False, "stage": "request",
        }
        try:
            async with asyncio.timeout(config.SEARCH_TIMEOUT_SECONDS):
                response = await self.models.http.post(
                    url,
                    headers={"Authorization": f"Bearer {self.models.keys['DEEPSEEK_API_KEY']}",
                             "Content-Type": "application/json"},
                    json=body,
                )
            if response.status_code != 200:
                usage["stage"] = f"HTTP {response.status_code}"
                try:
                    msg = response.json().get("error", {}).get("message")
                except (ValueError, AttributeError):
                    msg = None
                return None, f"DeepSeek 返回 HTTP {response.status_code}：{msg or response.text[:120]}"
            data = response.json()
            if not isinstance(data, dict):
                usage["stage"] = "parse"
                return None, "返回格式看不懂。"
            usage["ok"] = True
            usage["stage"] = "done"
            usage["cost"] = config.SEARCH_PRICE_USD if billable(data) else 0.0
            return data, ""
        except (httpx.HTTPError, TimeoutError, ValueError) as error:
            return None, f"没连上搜索服务（{type(error).__name__}）。"
        finally:
            self.models.record(usage)

    def _format_results(self, items, query, *, with_image=False):
        rows, previews, pages = [], [], []
        for item in items:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            link = str(item.get("url") or "").strip()
            if not title and not link:
                continue
            site = str(item.get("site_name") or "").strip()
            date = str(item.get("date") or "")[:10]
            meta = " · ".join(filter(None, (site, date)))
            summary = str(item.get("summary") or item.get("snippet") or "").strip()
            if not with_image:
                if any(title and title == t or _same(summary, s) for t, s in pages):
                    continue
                pages.append((title, summary))
            head = f"{len(rows) + 1}. {title or link}" + (f"（{meta}）" if meta else "")
            lines = [head]
            if link and link != title:
                lines.append(link)
            if with_image:
                preview, origin, alt = _image_fields(item)
                if alt:
                    lines.append(f"图注：{alt}")
                if origin:
                    lines.append(f"原图：{origin}")
                if preview and len(previews) < config.SEARCH_IMAGES_SHOW:
                    previews.append(preview)
            if summary:
                lines.append(_excerpt(summary, query))
            rows.append("\n".join(lines))
        return rows, previews

    async def _download_previews(self, urls):
        if not self.pictures or not urls:
            return ()

        async def grab(url):
            if _bad_url(url) or await _is_local(urlsplit(url).hostname):
                return ""
            try:
                async with asyncio.timeout(10):
                    r = await self.models.http.get(url)
                if r.status_code == 200 and r.content:
                    return self.pictures.add(r.content)
            except (httpx.HTTPError, TimeoutError, OSError, ValueError):
                return ""
            return ""

        got = await asyncio.gather(*(grab(u) for u in urls))
        return tuple(f for f in got if f)

    async def search(self, call, args):
        query = args["query"].strip()
        if not query:
            return Outcome("没搜：要给搜索词。", "failed")
        if len(query) > config.SEARCH_QUERY_CHARS:
            return Outcome(f"没搜：搜索词最多 {config.SEARCH_QUERY_CHARS} 字。", "failed")
        count = args.get("count", config.SEARCH_COUNT)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= config.SEARCH_MAX_COUNT:
            return Outcome(f"没搜：条数得在 1 到 {config.SEARCH_MAX_COUNT} 之间。", "failed")
        perm = await self.private(query)
        if not perm.allowed:
            return Outcome(f"没去搜「{query}」，{perm.reason}。", "failed")
        data, err = await self._post(
            config.DEEPSEEK_SEARCH_URL, {"type": "text", "query": query, "count": count},
            "网页搜索", lambda d: bool(d.get("results")),
        )
        if err:
            return Outcome(f"没搜成：{err}", "failed")
        rows, _ = self._format_results(data.get("results") or (), query)
        if not rows:
            return Outcome("搜了，一条结果都没有。")
        return Outcome(f"搜到 {len(rows)} 条：\n\n" + "\n\n".join(rows), outside=True)

    async def image_search(self, call, args):
        query = str(args.get("query") or "").strip()
        source = str(args.get("source") or "").strip()
        url = str(args.get("url") or "").strip()
        if source and url:
            return Outcome("没搜：source 和 url 只能给一个。", "failed")
        if not source and not url and not query:
            return Outcome("没搜：要给搜图关键词，或者给要识图的 source / url。", "failed")
        if len(query) > config.SEARCH_QUERY_CHARS:
            return Outcome(f"没搜：提示词最多 {config.SEARCH_QUERY_CHARS} 字。", "failed")
        count = args.get("count", config.SEARCH_COUNT)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= config.SEARCH_MAX_COUNT:
            return Outcome(f"没搜：条数得在 1 到 {config.SEARCH_MAX_COUNT} 之间。", "failed")

        if source or url:
            purpose = "以图搜图"
            body = {"type": "image_to_image", "count": count}
            if query:
                body["query"] = query
            if source:
                file = ""
                if source in call.items and call.items[source].images:
                    file = call.items[source].images[0]
                elif source in call.works and call.works[source].get("file"):
                    file = call.works[source]["file"]
                if not file or not self.pictures or not self.pictures.has(file):
                    return Outcome("没搜：那一条里没有能拿来识的图。", "failed")
                perm = await self.private(query, (file,))
                if not perm.allowed:
                    return Outcome(f"没拿那张图去搜，{perm.reason}。", "failed")
                raw = (self.pictures.files / file).read_bytes()
                body["image"] = {"base64": base64.b64encode(raw).decode("ascii")}
            else:
                bad = _bad_url(url)
                if bad:
                    return Outcome(f"没搜：{bad}", "failed")
                if await _is_local(urlsplit(url).hostname):
                    return Outcome("这个网址不能拿来识图。", "failed")
                perm = await self.private("\n".join(filter(None, (query, url))))
                if not perm.allowed:
                    return Outcome(f"没拿那张图去搜，{perm.reason}。", "failed")
                body["image"] = {"url": url}
        else:
            purpose = "以文搜图"
            perm = await self.private(query)
            if not perm.allowed:
                return Outcome(f"没去搜「{query}」，{perm.reason}。", "failed")
            body = {"type": "text_to_image", "query": query, "count": count}

        data, err = await self._post(
            config.DEEPSEEK_SEARCH_URL, body, purpose, lambda d: bool(d.get("results")),
        )
        if err:
            return Outcome(f"没搜成：{err}", "failed")
        rows, previews = self._format_results(data.get("results") or (), query, with_image=True)
        if not rows:
            return Outcome("搜了，一条图都没找到。")
        images = await self._download_previews(previews)
        return Outcome(f"搜到 {len(rows)} 条图结果：\n\n" + "\n\n".join(rows), images=images, outside=True)

    async def fetch(self, call, args):
        url = args["url"].strip()
        bad = _bad_url(url)
        if bad:
            return Outcome(f"没抓：{bad}", "failed")
        if await _is_local(urlsplit(url).hostname):
            return Outcome("这个网址不能抓。", "failed")
        perm = await self.private(url)
        if not perm.allowed:
            return Outcome(f"没去打开 {url}，{perm.reason}。", "failed")
        data, err = await self._post(
            config.DEEPSEEK_FETCH_URL, {"url": url},
            "抓网页", lambda d: bool(str(d.get("content") or "").strip()),
        )
        if err:
            return Outcome(f"没抓成：{err}", "failed")
        content = str(data.get("content") or "").strip()
        if not content:
            return Outcome("抓回来了，但这一页没有可读正文（可能需要登录，或不是文章页）。", "failed")
        title = str(data.get("title") or "").strip() or url
        if len(content) > config.FETCH_CONTENT_CHARS:
            content = content[:config.FETCH_CONTENT_CHARS] + "\n…（后面的截断了）"
        return Outcome(f"网页：{title}\n网址：{url}\n\n{content}", outside=True)
