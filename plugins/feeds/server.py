"""新闻：读 RSS 订阅和热榜（设计文档第 5、12 节）。在工作室里由 plugins/run.py 每次调用建一个、调一次。

插件只管怎么做，不管什么时候做：这里不写定时、不写偏好，读哪个、什么时候读由它自己决定。
只读：只拉取，不发任何东西。返回的都是外来内容，身体那边当数据处理。
"""

import html
import re
import tomllib
from pathlib import Path
from typing import Any

import feedparser
import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from plugins.common import USER_AGENT, budget, meta, remaining

CONFIG_PATH = Path(__file__).with_name("feeds.toml")
FETCH_TIMEOUT_SECONDS = 15
SUMMARY_CHARS = 300  # 摘要最多留多少字
MAX_ITEMS = 10
HN_TOP = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM = "https://hacker-news.firebaseio.com/v0/item/{id}.json"
BILI_POPULAR = "https://api.bilibili.com/x/web-interface/popular?ps={n}&pn=1"  # 不用登录
BILI_VIDEO = "https://www.bilibili.com/zh-Hans/video/{bvid}"

_TAGS = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"\s+")


def load_config(path: Path = CONFIG_PATH) -> dict:
    with path.open("rb") as f:
        return tomllib.load(f)


def _meta(label: str, describe: str, params: dict[str, str]) -> dict:
    """第 5 节的能力声明（身体转成它的工具，dfy/tools/external.py）：只读，不花钱。归在名片的「新闻」一块
    （工作室里跑的时候摆法照 tools.toml；这里写的只在本机试跑、进程内直接接这一份时用）。"""
    return meta(label=label, describe=describe, params=params, level="read", cost_usd=0,
                block="新闻", do="看", kind="娱乐", card="想看看订阅的新闻和热榜时")


def build_server(config: dict | None = None, transport: httpx.BaseTransport | None = None) -> MCPServer:
    config = config or load_config()
    feeds: dict[str, dict[str, str]] = config.get("rss", {})  # 订阅名 → {url, about?}
    boards: dict[str, str] = config.get("hotlist", {})
    # 说明只放进描述里；订阅名本身不带括号，免得它照着描述填、却对不上名字
    annotated = "、".join(f"{n}（{f['about']}）" if f.get("about") else n for n, f in feeds.items())
    http = httpx.Client(transport=transport, timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=True,
                        headers={"User-Agent": USER_AGENT})
    srv = MCPServer("feeds", instructions="读 RSS 订阅和热榜，只读。")

    listed = "、".join(x for x in (annotated, "、".join(boards)) if x)
    known = "、".join([*feeds, *boards])

    # 订阅和热榜是同一件事：读一个源的最新几条。原来分成 rss、hotlist 两个工具（11-13 合并）
    @srv.tool(description="读一个订阅或热榜最新的几条。", meta=_meta(
        "看新闻",
        f"我能看新闻：订阅和热榜都在这里，{listed}。一次读一个的最新几条。",
        {"source": f"读哪个，填名字（不带括号里的说明）：{known}", "limit": f"读几条，最多 {MAX_ITEMS}"},
    ))
    def read(source: str, limit: int = 8) -> dict[str, Any]:
        if source in feeds:
            with budget():
                parsed = feedparser.parse(_get(http, feeds[source]["url"], source).content)
            items = [{
                "title": _clean(e.get("title", ""), 120),
                "summary": _clean(e.get("summary", "") or e.get("description", ""), SUMMARY_CHARS),
                "url": e.get("link", ""),
                "published": e.get("published", "") or e.get("updated", ""),
            } for e in parsed.entries[:_limit(limit)]]
            return {"source": source, "items": items}
        kind = boards.get(source)
        with budget():  # HN 是一条条串着取的，十来个请求加起来也不能超过总时限
            if kind == "hn":
                return {"source": source, "items": _hacker_news(http, _limit(limit))}
            if kind == "bili":
                return {"source": source, "items": _bili_popular(http, _limit(limit))}
        raise ToolError(f"没有叫「{source}」的订阅或热榜。有的是这些：{known}")

    return srv


def _get(http: httpx.Client, url: str, what: str) -> httpx.Response:
    """抓取失败是预料之中的事（网站挂了、被墙了）：用 ToolError 把原因原样交回身体。"""
    try:
        r = http.get(url, timeout=remaining(FETCH_TIMEOUT_SECONDS))
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise ToolError(f"读不到{what}：{type(e).__name__} {e}") from e
    return r


def _json(http: httpx.Client, url: str, what: str):
    response = _get(http, url, what)
    try:
        return response.json()
    except ValueError as e:
        raise ToolError(f"读不到{what}：回的不是 JSON") from e


def _hacker_news(http: httpx.Client, limit: int) -> list[dict]:
    items = []
    for story_id in _json(http, HN_TOP, "HN 榜单")[:limit]:
        story = _json(http, HN_ITEM.format(id=story_id), "HN 条目") or {}
        items.append({
            "title": _clean(story.get("title", ""), 200),
            "summary": f"{story.get('score', 0)} 分，{story.get('descendants', 0)} 条评论",
            "url": story.get("url") or f"https://news.ycombinator.com/item?id={story_id}",
            "published": "",
        })
    return items


def _bili_popular(http: httpx.Client, limit: int) -> list[dict]:
    data = _json(http, BILI_POPULAR.format(n=limit), "B 站热门")
    if data.get("code") != 0:
        raise ToolError(f"读不到B 站热门：{data.get('code')} {data.get('message')}")
    items = []
    for v in (data.get("data") or {}).get("list") or []:
        desc = (v.get("desc") or "").strip()
        about = f"{v.get('tname', '')}区，{(v.get('owner') or {}).get('name', '')} 投的"
        items.append({
            "title": _clean(v.get("title", ""), 200),
            "summary": _clean(f"{about}。{desc}" if desc and desc != "-" else about, SUMMARY_CHARS),
            "url": BILI_VIDEO.format(bvid=v.get("bvid", "")),
            "published": "",
        })
    return items[:limit]


def _limit(n: int) -> int:
    return max(1, min(int(n), MAX_ITEMS))


def _clean(text: str, limit: int) -> str:
    text = _SPACES.sub(" ", html.unescape(_TAGS.sub(" ", text or ""))).strip()
    return text if len(text) <= limit else text[:limit] + "…"
