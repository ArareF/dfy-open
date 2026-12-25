"""逛、新闻的入口：每次调用起一个进程。工作室的 tools.toml 里每种做法声明的命令都是它：

    cd 工具 && /opt/venv/bin/python -m plugins.run surf open
    cd 工具 && /opt/venv/bin/python -m plugins.run news read

参数在环境变量 ARGS_JSON 里（工作室给的），结果是输出最后一行的一个 JSON 对象（工作室的 own_result 照它交回身体）。

- 逛（surf）：网页、B 站、油管三家同一套做法。打开按网址分到哪一家（site_of），搜和首页按 where，点链接、往下读、
  回退、看图和在页面上动手的几样去正看着的那一家，看某几秒、听一段去最近打开视频的那一家，发帖按 where，删掉按链接。
- 每一家照旧是 browser / bili / youtube 里的那一套（build_server）：这里建出来、把上一次存的状态装回去（srv.kept.restore）、
  调一个工具、再把状态存下（snapshot）。状态在 工具/状态/ 里，一家一个 JSON 文件；正看着哪一家、最近的视频在哪一家记在 surf.json。
- 交回的图、截下的声音先存进 工具/缓存/（留一天），结果里写它们的路径。
- 新闻（news）：feeds 那一套，订阅单是 feeds/feeds.toml。
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

HOME = Path(__file__).resolve().parent.parent  # 工具/
CDP = "http://127.0.0.1:9223"  # 工作室里那个登着她账号的 chromium 的调试端口（只听本机）
CACHE_KEEP_SECONDS = 24 * 3600
MAX_COMMENT_PICTURES = 9  # 同 bili/api.py 的 MAX_COMMENT_PICTURES：读图前先拦，不先把超量文件全读进内存
MAX_PICTURE_BYTES = 20 * 1024 * 1024  # 同 bili/api.py 的 MAX_PICTURE_BYTES：读图前先按大小拦下
SITES = {"网页": "browser", "B站": "bili", "油管": "youtube"}  # where 的说法 → 哪一家
POST_SITES = {"X": "browser"}  # 发帖的 where → 哪一家（眼下只有 X，在网页那一家发）
HANDS = {"like": "点赞", "comment": "评论", "reply": "回复", "repost": "转发", "subscribe": "关注", "post": "发帖",
         "unlike": "取消赞", "unrepost": "取消转发", "unsubscribe": "取消关注", "delete": "删掉",
         "press": "按", "fill": "填", "point": "点画面", "drag": "拖", "wheel": "滚", "keys": "敲键盘",
         "steps": "连着做"}
# 在正看着的那一页上做的
ON_PAGE = frozenset({"follow", "more", "back", "look_image", "like", "comment", "reply", "repost", "subscribe",
                     "unlike", "unrepost", "unsubscribe", "press", "fill", "glance",
                     "point", "drag", "wheel", "keys", "steps"})
_BVID = re.compile(r"BV[0-9A-Za-z]{10}")
_YT_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_YT_HOSTS = ("youtube.com", "youtu.be")
_SHORT_HOSTS = ("b23.tv", "bili2233.cn")  # B 站的短链：交给 B 站那一家解开（同 bili/api.py 的 SHORT_HOSTS）
# 油管那一家开得了的：视频（watch、短链、shorts、直播、嵌入页）和频道；别的（播放列表、帖子、搜索页）当网页开
_YT_PATHS = ("/watch", "/shorts/", "/live/", "/embed/", "/@", "/channel/", "/c/", "/user/")
_SDK_ERROR = re.compile(r"^Error executing tool [\w-]+:?\s*")  # MCP 给报错加的英文前缀
_SOURCES = re.compile(r"^.*?没有叫「」的订阅或热榜。", re.S)  # 没填读哪个：只留"有的是这些：……"
_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif", "audio/ogg": "ogg"}


def site_of(url: str) -> str:
    """打开一个网址去哪一家：B 站视频（BV 号、B 站链接里的 BV、短链）、油管（链接、11 位视频 ID）各回各家，别的当网页开。"""
    url = url.strip()
    parts = urlsplit(url if "://" in url else "https://" + url)
    host = (parts.hostname or "").lower()
    if _BVID.search(url) and ("://" not in url or host == "bilibili.com" or host.endswith(".bilibili.com")):
        return "bili"
    if any(host == h or host.endswith("." + h) for h in _SHORT_HOSTS):
        return "bili"
    if _YT_ID.fullmatch(url):
        return "youtube"
    if any(host == h or host.endswith("." + h) for h in _YT_HOSTS):
        if host.endswith("youtu.be") or parts.path.startswith(_YT_PATHS):
            return "youtube"
    return "browser"


def _picture_paths(value: str | list[str]) -> list[str]:
    paths = re.split(r"[,\n，]", value) if isinstance(value, str) else value
    return [path.strip() for path in paths if path.strip()]


def verb_of(do: str, args: dict) -> tuple[str, dict, str | None]:
    """她的做法落到那一家的哪个工具上：（工具，参数，做不了的说明）。
    搜不写 query 是看首页推荐（home）；细看填 at 是看视频某几秒（frame），填 n 是看网页上的图（look_image）。"""
    if do == "search" and not str(args.get("query") or "").strip():
        if not args.get("where"):
            return do, args, "要写搜什么（query）；想看首页推荐就只填 where"
        return "home", {"where": args["where"]}, None
    if do == "look":
        if args.get("at"):
            return "frame", {"at": args["at"]}, None
        if args.get("n") is not None:
            return "look_image", {"n": args["n"]}, None
        return do, args, "要写看什么：n（网页上的第几张图）或 at（视频里的第几秒）"
    return do, args, None


def _video_page(plugin: str, url: str) -> bool:
    """B 站、油管的视频页（frame、listen 去的就是最近这个）。"""
    if plugin == "bili":
        return "/video/" in url
    return plugin == "youtube" and "/watch?v=" in url


class Kit:
    """一次调用。home 是 工具/ 目录；builders（哪一家 → 建出它的 MCP 服务）测试里换成假的。"""

    def __init__(self, home: Path = HOME, builders: dict[str, Callable[[], Any]] | None = None):
        self.home = home
        self.state = home / "状态"
        self.cache = home / "缓存"
        self.builders = builders or self._builders()

    def _builders(self) -> dict[str, Callable[[], Any]]:
        cdp = os.environ.get("BROWSER_CDP", CDP)

        def browser():
            from plugins.browser.cdp import Chromium
            from plugins.browser.pictures import Store
            from plugins.browser.server import build_server
            store = Store(self.home)
            store.cache = self.cache  # 点开的图直接存进缓存，结果里写的就是这个路径
            return build_server(Chromium(cdp), store)

        def bili():
            from plugins.bili.server import build_server
            return build_server()

        def youtube():
            from plugins.browser.cdp import Chromium
            from plugins.youtube.server import build_server
            return build_server(hands=Chromium(cdp).scratch)

        def feeds():
            from plugins.feeds.server import build_server
            return build_server()

        return {"browser": browser, "bili": bili, "youtube": youtube, "feeds": feeds}

    # ---- 入口 ----

    def run(self, block: str, do: str, args: dict) -> dict:
        self._trim()
        if block == "surf":
            return self.surf(do, args)
        if block == "news" and do == "read":
            srv = self.builders["feeds"]()
            if not str(args.get("source") or "").strip():
                return {"text": _SOURCES.sub("", _call(srv, "read", {"source": ""})["text"]).strip()}
            return self._shape("feeds", "read", args, _call(srv, "read", args), None)
        return {"error": f"不认识 {block} {do}"}

    def surf(self, do: str, args: dict) -> dict:
        st = self._load("surf")
        verb, args, why = verb_of(do, args)
        if why is None:
            plugin, why = self._route(verb, args, st)
        if why is not None:
            return {"error": why}
        sent = {k: v for k, v in args.items() if k != "where" or verb == "post"}
        if verb in ("comment", "reply"):
            paths = _picture_paths(sent.pop("pictures", ""))
            if paths and plugin != "bili":
                site = next(w for w, p in SITES.items() if p == plugin)
                return {"error": f"正看着的是{site}上的页，这里评论带不了图"}
            if paths:
                if len(paths) > MAX_COMMENT_PICTURES:
                    return {"error": f"一条评论最多带 {MAX_COMMENT_PICTURES} 张图，这次给了 {len(paths)} 张，没发"}
                pics = []
                for path in paths:
                    got = self._picture(path)
                    if isinstance(got, str):
                        return {"error": got}
                    pics.append(got)
                sent["pictures"] = pics
        srv = self.builders[plugin]()
        if not _has(srv, verb):
            return {"error": self._cannot(plugin, verb)}
        srv.kept.restore(self._load(plugin))
        if verb == "post" and sent.get("picture"):
            got = self._picture(str(sent["picture"]))
            if isinstance(got, str):
                return {"error": got}
            sent["picture"] = got
        else:
            sent.pop("picture", None)
        result = _call(srv, verb, sent)
        kept = srv.kept.snapshot()
        self._save(plugin, kept)
        out = self._shape(plugin, verb, sent, result, kept)
        page = out.get("page")
        if isinstance(page, dict):  # 打开了一页：之后点链接、往下读、动手都去这一家
            st["current"] = plugin
            if _video_page(plugin, str(page.get("url") or "")):
                st["video"] = plugin
            self._save("surf", st)
        return out

    def _route(self, verb: str, args: dict, st: dict) -> tuple[str | None, str | None]:
        """（哪一家，做不了的说明）。"""
        if verb in ("open", "delete"):
            return site_of(str(args.get("url") or "")), None
        if verb == "post":
            where = str(args.get("where") or "").strip() or (next(iter(POST_SITES)) if len(POST_SITES) == 1 else "")
            if where not in POST_SITES:
                return None, f"where 只能填 {' / '.join(POST_SITES)}"
            args["where"] = where
            return POST_SITES[where], None
        if verb in ("search", "home"):
            plugin = SITES.get(str(args.get("where") or ("网页" if verb == "search" else "")))
            return (plugin, None) if plugin else (None, f"where 只能填 {' / '.join(SITES)}")
        if verb in ("frame", "listen"):
            plugin = st.get("video")
            return (plugin, None) if plugin in self.builders else (None, "还没打开过视频")
        if verb in ON_PAGE:
            plugin = st.get("current")
            if plugin not in self.builders:
                return None, "还没在看哪一页：先「打开」一页，或者「搜」时填 where（在哪一家搜）"
            return plugin, None
        return None, f"不认识「{verb}」这个做法"

    def _cannot(self, plugin: str, verb: str) -> str:
        site = next((w for w, p in SITES.items() if p == plugin), plugin)
        if verb == "look_image":
            return f"正看着的是{site}上的页，没有能点开的图（点开图只在网页上）"
        if verb == "glance":
            return f"正看着的是{site}上的页，这里做不了「看一眼」"
        if verb in ON_PAGE and verb in HANDS:
            return f"正看着的是{site}上的页，这里做不了「{HANDS[verb]}」"
        if verb in HANDS:
            return f"{site}上做不了「{HANDS[verb]}」"
        return f"{site}上没有这一步"

    def _picture(self, path: str) -> dict | str:
        """发帖或评论带的图：工作室里的一个文件（路径从作品目录算起）。交回那一家要的 {data, type}；读不了或太大是照实的一句。"""
        root = self.home.parent.resolve()
        target = (root / path).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            return f"工作室里没有 {path} 这个文件，没发出去"
        if target.stat().st_size > MAX_PICTURE_BYTES:
            return "图太大了，没发"
        return {"data": base64.b64encode(target.read_bytes()).decode("ascii"), "type": ""}

    # ---- 结果 ----

    def _shape(self, plugin: str, verb: str, sent: dict, r: dict, kept: dict | None) -> dict:
        """那一家交回的（MCP 的结果）写成工作室的工具契约：一页、一批条目、图、声音、做成没。"""
        text, s = r["text"], r["structured"] if isinstance(r["structured"], dict) else {}
        if r["is_error"]:
            said = _SDK_ERROR.sub("", text).strip() or "那边出了错，没说为什么"
            return {"unsure": True, "text": said} if s.get("unsure") is True else {"error": said}
        if "clip" in s and r["files"]:
            data, mime = r["files"][0]
            return {"text": text, "sound": {"path": self._keep(data, mime)} | s["clip"]}
        specs = s.get("frames") if isinstance(s.get("frames"), list) else []
        pics = [{"path": self._keep(data, mime)} | {k: spec[k] for k in ("alt", "cells", "real", "at") if k in spec}
                for (data, mime), spec in zip(r["files"], specs) if isinstance(spec, dict)]
        if "page" in s:
            return {"page": s["page"]} | ({"images": pics} if pics else {})
        if "items" in s:
            return {"items": s["items"], "source": s.get("source") or ""}
        if isinstance(s.get("image"), dict) and r["files"]:  # 点开网页上的一张图
            alt = str(s["image"].get("alt") or "")
            title = ((kept or {}).get("page") or {}).get("title") if isinstance((kept or {}).get("page"), dict) else ""
            where = f"，出自《{title}》" if title else ""
            data, mime = r["files"][0]
            return {"text": f"点开了第 {sent.get('n')} 张图（{alt or '网页没写说明'}）{where}。",
                    "images": [{"path": self._keep(data, mime), "alt": alt}]}
        if pics:
            return {"text": text, "images": pics}
        if verb in HANDS:
            return {"done": text or f"「{HANDS[verb]}」做成了。"} | ({"url": s["url"]} if s.get("url") else {})
        return {"text": text}

    def _keep(self, data: bytes, mime: str) -> str:
        """一张图、一段声音存进缓存，交回从作品目录算起的路径（工作室照它取）。按内容起名，同一份只存一次。"""
        name = f"{hashlib.sha256(data).hexdigest()}.{_EXT.get(mime, 'bin')}"
        self.cache.mkdir(parents=True, exist_ok=True)
        path = self.cache / name
        if not path.exists():
            partial = path.with_name(f"{name}.{os.getpid()}.partial")
            partial.write_bytes(data)
            partial.replace(path)
        return f"{self.home.name}/{self.cache.name}/{name}"

    def _trim(self) -> None:
        """缓存里放了一天以上的删掉。"""
        try:
            old = time.time() - CACHE_KEEP_SECONDS
            for path in self.cache.iterdir():
                if path.is_file() and path.stat().st_mtime < old:
                    path.unlink(missing_ok=True)
        except OSError:
            pass

    # ---- 状态 ----

    def _load(self, name: str) -> dict:
        try:
            data = json.loads((self.state / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, name: str, data: dict) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        path = self.state / f"{name}.json"
        partial = path.with_name(f"{name}.json.{os.getpid()}.partial")
        partial.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        partial.replace(path)


def _has(srv, tool: str) -> bool:
    return srv._tool_manager.get_tool(tool) is not None


def _call(srv, tool: str, args: dict) -> dict:
    """在这个进程里调那一家的一个工具：{"is_error", "structured", "text", "files": [(字节, 格式)]}。"""
    from mcp import Client

    async def go():
        async with Client(srv) as c:
            return await c.call_tool(tool, args)

    r = asyncio.run(go())
    files = [(base64.b64decode(b.data), b.mime_type) for b in r.content if getattr(b, "type", "") == "image"]
    return {"is_error": bool(r.is_error), "structured": r.structured_content,
            "text": "\n".join(getattr(b, "text", "") for b in r.content if getattr(b, "type", "") == "text"),
            "files": files}


def main(argv: list[str]) -> int:
    # 各家每发一个请求都记一行日志；工作室把输出和日志合在一起、只留开头一截，日志多了会把最后那行结果挤掉
    logging.disable(logging.INFO)
    if len(argv) != 2:
        print(json.dumps({"error": "用法：python -m plugins.run <surf|news> <做法>"}, ensure_ascii=False))
        return 2
    try:
        args = json.loads(os.environ.get("ARGS_JSON") or "{}")
        out = Kit().run(argv[0], argv[1], args if isinstance(args, dict) else {})
    except Exception as e:  # noqa: BLE001  这份代码她会改：出什么错都照实交回一句，不让结果变成一屏报错
        out = {"error": f"这份工具代码自己出错了，原因是 {type(e).__name__}: {e}"}
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
