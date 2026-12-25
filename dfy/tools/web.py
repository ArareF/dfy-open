"""网上的搜索和抓取（设计文档第 5、9 节）：DeepSeek 的 Search / Fetch API，身体自己出网。

它和插件看到的网页走同一套规矩：
- 结果先过遮挡（藏了指令、拿不准、没判成只给标题），新的记成见闻（同一链接只记一次，搜索过的链接不再算新的），
  每次都记一条 browsed（输入新鲜度照旧按它算：重复看同一页，new 就是 0）。
- 查询词、原始返回、花费照实记进事件表（plugin_io，回放靠它；花费是每成功一次 0.00075 美元）。
  取回来的正文只存 FETCH_CONTENT_CHARS 字（进会话、过遮挡、记见闻的都在这以内，回放照样够用）。
- 搜索的摘要是搜索引擎给的，不是它的想法；取回来的一页，标题、链接、开头就记成见闻。
- 它自己看过的图不在这里（Search / Fetch 只给文字）。
"""

from urllib.parse import urlsplit

from .. import config
from .. import events as ev
from ..senses import veil
from ..state import seen_key
from ..web import WebError
from . import Tool, cut
from ..kernel.gates import leaking
from .external import ingest

SEARCH_COUNT = {"type": "integer", "description": f"要几条，1 到 {config.SEARCH_MAX_COUNT}，默认 {config.SEARCH_COUNT}"}


def search(hands, args, said: str = "web_search") -> str:
    """搜网上。said：照实说时用的工具名。"""
    query = args["query"].strip()
    if not query:
        return f"{said} 没做：要给一句话。"
    if len(query) > config.SEARCH_QUERY_CHARS:
        return f"{said} 没做：一句话最多 {config.SEARCH_QUERY_CHARS} 字。"
    count = args.get("count", config.SEARCH_COUNT)
    if not 1 <= count <= config.SEARCH_MAX_COUNT:
        return f"{said} 没做：要几条得在 1 到 {config.SEARCH_MAX_COUNT} 之间。"
    if hands.web is None:
        return f"{said} 没做成：这边没接搜索。"
    leak = leaking(hands.senses, said, f"{said}（搜的话要发给搜索引擎）", query)
    if leak:
        return leak
    data, why = _call(hands, "search", {"query": query, "count": count},
                      lambda: hands.web.search(query, count), lambda d: bool(d.get("results")), said=said)
    if why is not None:
        return why
    items = _items(data)
    if not items:
        return "搜了，一条都没有。"
    lines, total, fresh = ingest(hands.rec, hands.senses, "web_search", "搜索", items)
    if not fresh:
        return f"搜到 {total} 条，都看过了（同一链接只记一次）。"
    head = f"搜到 {total} 条" if fresh == total else f"搜到 {total} 条，其中 {fresh} 条是新的"
    return f"{head}：\n" + "\n\n".join(lines)


def fetch(hands, args, said: str = "web_fetch") -> str:
    """取一页的正文。said：照实说时用的工具名。"""
    url = args["url"].strip()
    bad = _bad_url(url)
    if bad:
        return f"{said} 没做：{bad}"
    if hands.web is None:
        return f"{said} 没做成：这边没接搜索。"
    leak = leaking(hands.senses, said, f"{said}（网址要发给取网页的服务）", url)
    if leak:
        return leak
    data, why = _call(hands, "fetch", {"url": url}, lambda: hands.web.fetch(url),
                      lambda d: bool(str(d.get("content") or "").strip()),
                      lambda d: d | {"content": cut(str(d.get("content") or ""), config.FETCH_CONTENT_CHARS)}, said=said)
    if why is not None:
        return why
    content = str(data.get("content") or "").strip()
    if not content:
        return "取回来了，但这一页没有能读的正文（可能要登录，或者不是文章）。"
    title = str(data.get("title") or "").strip() or url
    host = urlsplit(url).hostname or "网页"
    content = cut(content, config.FETCH_CONTENT_CHARS)
    # 遮挡看的是这一页最前面那段：进会话的就是它（结果还会再截到 TOOL_RESULT_CHARS）
    hidden, checked = hands.senses.hidden(host, title, content[:config.TOOL_RESULT_CHARS])
    item = {"title": cut(title, config.SEEN_TITLE_CHARS),
            "summary": cut(content, config.SEEN_SUMMARY_CHARS), "url": url, "published": ""}
    new = seen_key(host, item) not in hands.state.seen_keys
    if new:
        hands.rec(ev.SEEN, {"source": "网上", "platform": host, "via": "web_fetch", **item,
                            "flagged": hidden, "checked": checked})
    hands.rec(ev.BROWSED, {"via": "web_fetch", "platform": host, "total": 1, "new": int(new)})
    if hidden:
        return veil(title)
    return f"网页：{title}\n网址：{url}\n\n{content}"


def _call(hands, tool: str, args: dict, run, billable, logged=lambda d: d, *,
          said: str) -> tuple[dict | None, str | None]:
    """调一次 Search / Fetch：返回和花费照实记（plugin_io，logged 是存进档案的样子），回放按它喂回来。"""
    payload = {"op": "call", "plugin": "deepseek", "tool": tool, "args": args}
    try:
        data = run()
    except WebError as e:
        hands.rec(ev.PLUGIN_IO, payload | {"error": str(e)})
        return None, f"{said} 没做成：{e}"
    hands.rec(ev.PLUGIN_IO, payload | {"result": logged(data),
                                       "cost": config.SEARCH_PRICE_USD if billable(data) else 0.0})
    return data, None


def _items(data: dict) -> list[dict]:
    out = []
    for r in data.get("results") or []:
        if not isinstance(r, dict) or not str(r.get("title") or "").strip():
            continue
        out.append({
            "title": cut(str(r["title"]), config.SEEN_TITLE_CHARS),
            "summary": cut(str(r.get("summary") or r.get("snippet") or ""), config.SEEN_SUMMARY_CHARS),
            "url": str(r.get("url") or ""),
            "published": str(r.get("date") or "")[:10],
            "site": str(r.get("site_name") or ""),
        })
    return out


def _bad_url(url: str) -> str | None:
    """Fetch 只收 http(s)、带主机、没有账号密码、不超过 8192 字符（API 的规矩，先在身体这边查）。"""
    if not url:
        return "要给一个网址。"
    if len(url) > config.FETCH_URL_CHARS:
        return f"网址最长 {config.FETCH_URL_CHARS} 个字符。"
    try:
        parts = urlsplit(url)
        parts.port  # 主机名或端口不合法时这里会抛
    except ValueError:  # 全角冒号之类，连解析都过不去
        return "网址看不懂（主机名或端口里不合法的字符）。"
    if parts.scheme not in ("http", "https"):
        return "网址要是 http 或 https 开头。"
    if not parts.hostname:
        return "网址里没有主机名。"
    if parts.username or parts.password:
        return "网址里不要带账号密码。"
    return None


SEARCH = Tool(
    "web_search",
    "我能搜网上的东西：给一句话，拿回几条的标题、网址、日期和摘要。搜过的链接不会再算新的。"
    "一句话里可以用 site:、-词、\"短语\"、after:2025 这些写法。",
    {"type": "object", "properties": {
        "query": {"type": "string", "description": f"搜什么，最多 {config.SEARCH_QUERY_CHARS} 字"},
        "count": SEARCH_COUNT},
     "required": ["query"]},
    "搜网上", run=search, work=True)

FETCH = Tool(
    "web_fetch",
    "我能把一个网址的正文取回来（Markdown）。要登录的、纯图的页面取不回来。",
    {"type": "object", "properties": {
        "url": {"type": "string", "description": "http 或 https 开头的网址"}},
     "required": ["url"]},
    "看网页", run=fetch, work=True)

TOOLS = (SEARCH, FETCH)
