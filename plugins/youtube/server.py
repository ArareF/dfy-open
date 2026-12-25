"""youtube 插件：刷油管（设计文档第 5、12 节）。在工作室里由 plugins/run.py 每次调用建一个、调一步。

和刷 B 站是同一套动作（home / open / search / follow / more / back / frame），每个都是它的一个工具，
走哪一步由身体那边的它决定，这里只照做，交回当前这一页。能看到的有四种页：首页推荐、搜索结果、
一个频道最近的视频（这三种是列表）、一个视频（简介 + 一张沿时间线拼成的进度预览 + 字幕，分段往下读）、一个视频的热门评论。
想看某几秒用 frame：从流里现截那几秒的真画面，拼成一张；想听某一段用 listen：现截那一段声音交给身体的耳朵。

看的时候只读，唯一的例外和 B 站一样是观看记录：登录了的，打开的视频记进它自己这个号（推荐跟着它的口味走）。
接了浏览器（build_server 的 hands，__main__ 里是 Chromium.scratch）才有动手的几样，都是对外写，身体那边单独开了才收：
在正看着的视频上（视频页或它的评论区）点赞、评论，订阅它的频道（频道页上也订得了），和撤回的取消赞、取消订阅；
删评论按链接（她发的那一条，带 lc=）。做法在 hands.py：在浏览器另开一页点按钮、打字。
返回的都是外来内容，身体那边当数据处理。

两次调用之间要留着的那些（走过的几页、最近打开的视频）能存能装回：build_server 交回的 srv.kept（Kept）。
"""

import json
import logging
import threading
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlsplit

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult

from plugins.common import acted, check_time, meta, outcome, locked_step, split
from plugins.video import (FRAME_MAX_TIMES, LISTEN_MAX_SECONDS, clock, parse_span, parse_times, pictures, preview_note,
                           shots_line, show, sound_result, spec)

from .api import VIDEO_ID, YouTube, YouTubeError, watch_url
from .hands import Hands, HandsError

MAX_LINKS = 20
PAGE_CHARS = 2000  # 一次交回多少字正文，往下读再给下一段
MAX_PAGES = 20  # 回退最多退几页：视频页带着整篇字幕
HOME_URL = "https://www.youtube.com/"
SEARCH_URL = "https://www.youtube.com/results?search_query={q}"
_HOSTS = ("youtube.com", "youtu.be")
_CHANNEL_PATHS = ("/@", "/channel/", "/c/", "/user/")
log = logging.getLogger(__name__)


def build_server(yt: YouTube | None = None, hands=None) -> MCPServer:
    """hands：另开一页的 contextmanager（Chromium.scratch），动手用；不给就只有看的几样。"""
    srv = MCPServer("youtube", instructions="刷油管（登录了的，看过的记进它自己这个号的观看记录）"
                                            + ("；开了动手的几样，还能点赞、评论、订阅，删自己发的评论。" if hands else "。"))
    view = _View(yt or YouTube(), Hands(hands) if hands else None)
    srv.kept = Kept(view)

    def step(**more: Any) -> dict:
        return meta(label="刷油管", level="read", cost_usd=0, **more)

    @srv.tool(description="看油管首页给我推荐的视频（要登着我的号）。", meta=step(
        describe="我能刷油管：看首页推荐（登着我的号才有），或者搜一个词，点开一个视频读简介、字幕，看一张沿时间线拼成的"
                 "进度预览、看热门评论、看这个频道最近的视频。想看某几秒的真画面就用 frame。"))
    def home() -> dict[str, Any]:
        return view.home()

    @srv.tool(description="打开一个油管视频或频道（完整链接，或 11 位的视频 ID）。见闻里有油管链接的照抄；"
                          "按标题找用 search；打开当前页上的链接用 follow。", meta=step())
    def open(url: str) -> dict[str, Any]:
        return view.open(url.strip())

    @srv.tool(description="在油管搜一个词。", meta=step())
    def search(query: str) -> dict[str, Any]:
        return view.search(query.strip())

    @srv.tool(description="点开当前这一页上的第几个链接。", meta=step())
    def follow(n: int) -> dict[str, Any]:
        return view.follow(n)

    @srv.tool(description="这一页往下读。", meta=step())
    def more() -> dict[str, Any]:
        return view.more()

    @srv.tool(description="回上一页。", meta=step())
    def back() -> dict[str, Any]:
        return view.back()

    @srv.tool(description="看最近打开的这个视频在某几秒的真画面（从视频里现截那几秒），拼成一张。at 填秒数，"
                          f"多个用逗号或空格分开，也可以写 1:30 这样的分:秒。一次最多 {FRAME_MAX_TIMES} 个。",
              meta=step(params={"at": "要看的时间，秒，或分:秒；多个用逗号或空格分开"}))
    def frame(at: str) -> CallToolResult:
        return view.frame(at)

    @srv.tool(description="听最近打开的这个视频的一段（从视频里现截那一段声音，交给身体的耳朵听写）。at 写从哪到哪，"
                          f"比如 1:30-2:00；超过视频长度的截到结尾，一次最多 {LISTEN_MAX_SECONDS // 60} 分钟。",
              meta=step(params={"at": "从哪到哪，比如 1:30-2:00，或 90-120（秒）"}))
    def listen(at: str) -> CallToolResult:
        return view.listen(at)

    if hands is None:
        return srv

    def hand(**more: Any) -> dict:
        """动手的几样：对外写，身体那边默认不收，单独开了才有。"""
        return meta(label="在油管动手", level="write", cost_usd=0, **more)

    @srv.tool(description="给正看着的这个视频点赞（在视频页或它的评论区）。", meta=hand(describe="我能给正看着的油管视频点赞。"))
    @outcome
    def like() -> CallToolResult:
        return view.like(True)

    @srv.tool(description="在正看着的这个视频下面发一条评论（在视频页或它的评论区）。",
              meta=hand(describe="我能在正看着的油管视频下面发一条评论。", params={"text": "评论的内容"}))
    @outcome
    def comment(text: str) -> CallToolResult:
        return view.comment(text)

    @srv.tool(description="订阅正看着的视频的频道（或正看着的这个频道）。",
              meta=hand(describe="我能订阅正看着的油管视频的频道。"))
    @outcome
    def subscribe() -> CallToolResult:
        return view.subscribe(True)

    @srv.tool(description="取消正看着的这个视频的赞。", meta=hand(describe="我能取消正看着的油管视频的赞。"))
    @outcome
    def unlike() -> CallToolResult:
        return view.like(False)

    @srv.tool(description="取消订阅正看着的视频的频道（或正看着的这个频道）。",
              meta=hand(describe="我能取消订阅正看着的油管视频的频道。"))
    @outcome
    def unsubscribe() -> CallToolResult:
        return view.subscribe(False)

    @srv.tool(description="删掉我自己在油管发的一条评论：url 填发的时候交回的那个链接（带 lc=）。",
              meta=hand(describe="我能删掉我自己在油管发的评论。",
                        params={"url": "我发的那一条的链接（发的时候交回的，带 lc=）"}))
    @outcome
    def delete(url: str) -> CallToolResult:
        return view.delete(url)

    return srv


class _View:
    """走过的几页（回退不用重新请求），和当前这一页读到了第几段。一次只走一步，超了时限走过的几页不变。"""

    def __init__(self, yt: YouTube, hands: Hands | None = None):
        self._yt = yt
        self._hands = hands
        self._pages: list[dict[str, Any]] = []
        self._watching: dict | None = None  # 最近打开的视频，frame 看的是它
        self._lock = threading.Lock()

    def home(self) -> dict[str, Any]:
        with locked_step(self._lock):
            return self._listing("油管首页推荐", HOME_URL, _ask(self._yt.recommend), "首页这会儿没推荐视频")

    def search(self, query: str) -> dict[str, Any]:
        if not query:
            raise ToolError("没说搜什么")
        with locked_step(self._lock):
            return self._listing(f"油管搜索：{query}", SEARCH_URL.format(q=quote_plus(query)),
                                 _ask(self._yt.search, query), "没搜到视频")

    def open(self, target: str) -> dict[str, Any]:
        video, channel = _target(target)
        if video is None and channel is None:
            raise ToolError(f"这里只开油管的视频或频道（链接或 11 位视频 ID）：{target[:200]}")
        with locked_step(self._lock):
            return self._video(video) if video else self._channel(channel)

    def follow(self, n: int) -> dict[str, Any]:
        with locked_step(self._lock):
            links = self._pages[-1]["links"] if self._pages else []
            if not 1 <= n <= len(links):
                raise ToolError(f"这一页没有第 {n} 个链接（一共 {len(links)} 个）")
            link = links[n - 1]
            if "video" in link:
                return self._video(link["video"])
            if "channel" in link:
                return self._channel(link["channel"])
            return self._comments(link["comments"])

    def more(self) -> dict[str, Any]:
        with locked_step(self._lock):
            page = self._pages[-1] if self._pages else None
            if page is None or page["part"] + 1 >= len(page["parts"]):
                raise ToolError("这一页已经读到底了")
            page["part"] += 1
            return show(page)

    def back(self) -> dict[str, Any]:
        with locked_step(self._lock):
            if len(self._pages) < 2:
                raise ToolError("已经退到头了")
            self._pages.pop()
            return show(self._pages[-1])

    def frame(self, at: str) -> CallToolResult:
        with locked_step(self._lock):
            if self._watching is None:
                raise ToolError("先打开一个视频")
            got = _ask(self._yt.shots, self._watching, parse_times(at))
        return pictures({"frames": [spec(got)]}, got, shots_line(got))

    def listen(self, at: str) -> CallToolResult:
        with locked_step(self._lock):
            if self._watching is None:
                raise ToolError("先打开一个视频")
            v = self._watching
            start, end = parse_span(at, v["seconds"])
            data = _ask(self._yt.sound, v, start, end)
        return sound_result(data, {"title": v["title"], "url": watch_url(v["id"]), "start": start, "end": end})

    # ---- 动手：在正看着的视频或频道上，删评论按链接 ----

    def like(self, on: bool) -> CallToolResult:
        with locked_step(self._lock):
            v = self._here("id", "先打开一个油管视频（或它的评论区），动手落在正看着的那个视频上")
            said = _act(self._hands.like, v["id"], on)
        return acted(f"{said}：《{v['title']}》", watch_url(v["id"]))

    def comment(self, text: str) -> CallToolResult:
        text = text.strip()
        if not text:
            raise ToolError("没写要发的字")
        with locked_step(self._lock):
            v = self._here("id", "先打开一个油管视频（或它的评论区），评论发在正看着的那个视频下面")
            url = _act(self._hands.comment, v["id"], text)
        missing = "" if url else "（没拿到这一条自己的链接）"
        return acted(f"在《{v['title']}》下面发了评论{missing}", url)

    def subscribe(self, on: bool) -> CallToolResult:
        with locked_step(self._lock):
            c = self._here("channel_url", "先打开一个油管视频或频道，订阅的是它的频道")
            said = _act(self._hands.subscribe, c["channel_url"], on)
        return acted(f"{said}：频道「{c['channel']}」", c["channel_url"])

    def delete(self, url: str) -> CallToolResult:
        url = url.strip()
        with locked_step(self._lock):
            _act(self._hands.delete, url)
        return acted("删掉了我在油管发的那条评论", url)

    def _here(self, need: str, missing: str) -> dict[str, Any]:
        """正看着的那一页是哪个视频或频道（要有 need 这一项）；不是就不动手。"""
        about = self._pages[-1]["about"] if self._pages else None
        if not about or not about.get(need):
            raise ToolError(missing)
        return about

    def _video(self, video_id: str) -> dict[str, Any] | CallToolResult:
        v = _ask(self._yt.video, video_id)
        try:
            got = self._yt.subtitle(v)
            sub_head, sub = ("字幕：", "（这个视频没有字幕）") if got is None else (f"字幕（{got[1]}）：", got[0])
        except YouTubeError as e:
            sub_head, sub = "字幕：", f"（字幕没拿到：{e}）"  # 不耽误看简介和画面
        board, why = None, None
        try:
            board = self._yt.frames(v)
        except YouTubeError as e:
            log.warning("进度预览没拿到：%s", e)
            why = str(e)
        except Exception as e:  # Pillow 之类出的意外：记下来，当没拿到预览，不让整个视频打不开
            log.exception("进度预览出错了")
            why = f"插件出了意外的错（{type(e).__name__}）"
        note = preview_note(board, why=why)
        bits = [b for b in (v["channel"], v["category"], "直播中" if v["live"] else _length(v["seconds"]),
                            f"播放 {v['views']}", _date(v["date"])) if b]
        head = f"频道：{' · '.join(bits)}\n\n简介：{v['desc'].strip() or '（没写）'}\n\n{note}\n\n{sub_head}"
        about = {"id": v["id"], "title": v["title"], "channel": v["channel"], "channel_url": v["channel_url"]}
        links = [{"text": f"看热门评论（{v['comments']} 条）" if v["comments"] else "看热门评论", "comments": about}]
        if v["channel_url"]:
            links.append({"text": f"看频道「{v['channel']}」最近的视频", "channel": v["channel_url"]})
        page = self._push(v["title"], watch_url(v["id"]), "page", f"{head}\n{sub}", links, about)
        self._watching = v  # 页推上去了才算打开了
        if board is None:
            return page
        return pictures(page | {"frames": [spec(board)]}, board, note)

    def _channel(self, url: str) -> dict[str, Any]:
        c = _ask(self._yt.channel, url)
        return self._listing(f"频道「{c['title']}」最近的视频", url, c["items"], "这个频道还没有视频",
                             {"channel": c["title"], "channel_url": url})

    def _comments(self, of: dict[str, Any]) -> dict[str, Any]:
        items = _ask(self._yt.comments, of["id"])
        text = "\n".join(f"{c['who']}（{c['likes']} 赞）：{c['text'].strip()}" for c in items) \
            or "（还没有评论，或者评论区关了）"
        return self._push(f"《{of['title']}》的热门评论", watch_url(of["id"]) + "#comments", "page", text, [], of)

    def _listing(self, title: str, url: str, items: list[dict], empty: str, about=None) -> dict[str, Any]:
        text = "\n".join(f"{i}. {_entry(x)}" for i, x in enumerate(items, 1)) or f"（{empty}）"
        return self._push(title, url, "search", text, [{"text": _entry(x), "video": x["id"]} for x in items], about)

    def _push(self, title: str, url: str, kind: str, text: str, links: list[dict], about=None) -> dict[str, Any]:
        """about：这一页是哪个视频或频道（视频页、它的评论区、频道页才有），动手就落在它上面。"""
        page = {"title": title, "url": url, "kind": kind, "parts": split(text.strip(), PAGE_CHARS), "part": 0,
                "links": links[:MAX_LINKS], "about": about}
        check_time()
        self._pages.append(page)
        del self._pages[:-MAX_PAGES]
        return show(page)


class Kept:
    """两次调用之间要留着的那些：每次调用起一个新进程时，做完 snapshot 存成 JSON，下一次 restore 装回来。

    - pages：走过的几页（_View._pages）。每页的标题、网址、是不是列表、切好的几段和读到第几段（往下读接着读）、
      链接指到哪（点开第 n 个：视频 ID、频道地址、哪个视频的评论区）、这一页是哪个视频或频道（动手落在它上面）。
      整摞都留着，回退不用重新请求。
    - watching：最近打开的视频（_View._watching）里细看、听要用的几项：ID、标题、多长、挑好的那两路流的地址和请求头。
      简介、字幕地址、进度预览的地址打开那一步用完了，不留。流地址过了期，截的时候 ffmpeg 照实报错，重新打开视频就有新的。
    不留的：预览大图（YouTube._sheets，是字节，只在打开视频那一步用，要用时重新下）；登没登着每次现读 cookies.txt。
    这里没有用 time.monotonic() 记的时刻。"""

    def __init__(self, view: "_View"):
        self._view = view

    def snapshot(self) -> dict:
        """能 json.dumps 的一份（拷出来的，之后再走几步不会跟着变）。"""
        v = self._view
        watching = None if v._watching is None else {k: v._watching[k] for k in _WATCHING_KEYS}
        return json.loads(json.dumps({"pages": v._pages, "watching": watching}))

    def restore(self, data) -> None:
        """装回上一次 snapshot 的那份。状态文件在她的作品目录里，可能被改坏：缺字段、类型不对、整份不是那个样子，
        都当成空的重新开始（没打开过哪一页、没打开过视频），不报错。"""
        try:
            pages = [_kept_page(p) for p in _typed(data["pages"], list)][-MAX_PAGES:]
            watching = None if data.get("watching") is None else _kept_watching(data["watching"])
        except (KeyError, TypeError, ValueError):
            pages, watching = [], None
        self._view._pages, self._view._watching = pages, watching


_WATCHING_KEYS = ("id", "title", "seconds", "streams")  # 最近打开的视频里细看、听要用的几项


def _typed(value, kind):
    """value 得是 kind 这种类型（bool 不当整数），不是就算坏数据。"""
    if not isinstance(value, kind) or isinstance(value, bool):
        raise TypeError(f"要的是 {kind}，拿到 {type(value).__name__}")
    return value


def _kept_page(p) -> dict[str, Any]:
    parts = [_typed(x, str) for x in _typed(_typed(p, dict)["parts"], list)]
    part = _typed(p["part"], int)
    if p["kind"] not in ("page", "search") or not 0 <= part < len(parts):
        raise ValueError("这一页对不上")
    return {"title": _typed(p["title"], str), "url": _typed(p["url"], str), "kind": p["kind"], "parts": parts,
            "part": part, "links": [_kept_link(x) for x in _typed(p["links"], list)][:MAX_LINKS],
            "about": None if p.get("about") is None else _kept_about(p["about"])}


def _kept_link(link) -> dict[str, Any]:
    """一个链接：说明，加上指到哪（视频 ID、频道地址、哪个视频的评论区，三样里的一样）。"""
    text = _typed(_typed(link, dict)["text"], str)
    if "video" in link:
        if not VIDEO_ID.fullmatch(_typed(link["video"], str)):
            raise ValueError("视频 ID 不对")
        return {"text": text, "video": link["video"]}
    if "channel" in link:
        return {"text": text, "channel": _typed(link["channel"], str)}
    about = _kept_about(link["comments"])
    if "id" not in about:
        raise ValueError("评论区不知道是哪个视频的")
    return {"text": text, "comments": about}


def _kept_about(about) -> dict[str, str]:
    """这一页是哪个视频或频道：视频页和它的评论区有 id、title、channel、channel_url，频道页只有后两样。"""
    out = {k: _typed(v, str) for k, v in _typed(about, dict).items() if k in ("id", "title", "channel", "channel_url")}
    if "id" in out and ("title" not in out or not VIDEO_ID.fullmatch(out["id"])):
        raise ValueError("视频对不上")
    if "channel_url" in out and "channel" not in out:
        raise ValueError("频道对不上")
    return out


def _kept_watching(v) -> dict[str, Any]:
    streams = _typed(_typed(v, dict)["streams"], dict)
    if not VIDEO_ID.fullmatch(_typed(v["id"], str)) or _typed(v["seconds"], int) < 0:
        raise ValueError("视频对不上")
    return {"id": v["id"], "title": _typed(v["title"], str), "seconds": v["seconds"],
            "streams": {k: _kept_stream(streams[k]) for k in ("video", "audio")}}


def _kept_stream(s) -> dict[str, Any] | None:
    """一路流：只认 https 的地址（和打开视频时挑流的规矩一样，api._streams），请求头是字 → 字。"""
    if s is None:
        return None
    url = _typed(_typed(s, dict)["url"], str)
    if not url.startswith("https://"):
        raise ValueError("流地址不是 https 的")
    return {"url": url, "headers": {_typed(k, str): _typed(x, str) for k, x in _typed(s["headers"], dict).items()}}


def _target(text: str) -> tuple[str | None, str | None]:
    """（视频 ID，频道地址）：认得的只有一个是非空的。"""
    if VIDEO_ID.fullmatch(text):
        return text, None
    parts = urlsplit(text if "://" in text else "https://" + text)
    host = (parts.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in _HOSTS):
        return None, None
    if host.endswith("youtu.be"):
        vid = parts.path.strip("/").split("/")[0]
    elif parts.path.startswith(("/shorts/", "/live/", "/embed/")):
        vid = parts.path.split("/")[2]
    elif parts.path.startswith(_CHANNEL_PATHS):
        segs = parts.path.strip("/").split("/")
        keep = 1 if segs[0].startswith("@") else 2  # /@名字，或 /channel/ID 这样两段
        if len(segs) < keep or segs[keep - 1] in ("", "@"):
            return None, None
        return None, "https://www.youtube.com/" + "/".join(segs[:keep])
    else:
        vid = parse_qs(parts.query).get("v", [""])[0]
    return (vid, None) if VIDEO_ID.fullmatch(vid) else (None, None)


def _ask(fn, *args):
    try:
        return fn(*args)
    except YouTubeError as e:
        raise ToolError(str(e)) from e


def _act(fn, *args):
    """动手没做成：原因照实交回身体（说不准的是 Unsure，照原样往外走，outcome 另标）。"""
    try:
        return fn(*args)
    except HandsError as e:
        raise ToolError(str(e)) from e


def _entry(x: dict) -> str:
    bits = [b for b in (x["channel"], "直播中" if x["live"] else _length(x["seconds"])) if b]
    return f"{x['title']}（{'，'.join(bits)}）" if bits else x["title"]


def _length(seconds: int) -> str:
    return clock(seconds) if seconds else ""


def _date(yyyymmdd: str) -> str:
    try:
        return datetime.strptime(yyyymmdd, "%Y%m%d").strftime("%Y-%m-%d") + " 发布"
    except ValueError:
        return ""
