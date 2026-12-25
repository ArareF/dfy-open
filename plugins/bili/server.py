"""bili 插件：刷 B 站国际版（https://www.bilibili.com/zh-Hans，设计文档第 5、12 节）。在工作室里由 plugins/run.py 每次调用建一个、调一步。

和逛网页是同一套动作（open / search / follow / more / back），再加一个看首页推荐的 home，每个都是它的一个工具，
走哪一步由身体那边的它决定，这里只照做，交回当前这一页。能看到的有四种页：首页推荐、搜索结果、一个视频（简介 +
一张沿时间线拼成的进度预览 + 字幕，分段往下读）、一个视频的热门评论。想看某几秒的画面用 frame：从视频流里现截
那几秒的真画面，拼成一张；想听某一段用 listen：现截那一段声音交给身体的耳朵。

看的时候只读，唯一的例外是观看历史：看了哪个视频、看到哪，记进它自己这个号的历史，推荐会跟着它的口味长（10-25 他定的）。
动手的几样是对外写（level write），身体那边单独开了才收：在正看着的视频上（视频页或它的评论区）点赞、评论、
回复评论区里第几条、关注 UP 主，和撤回的取消赞、取消关注；删评论按链接（她发的那一条的 #reply 链接）。不投币。
返回的都是外来内容，身体那边当数据处理。
"""

import base64
import html
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlsplit

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult

from plugins.browser.pictures import sniff
from plugins.common import acted, check_time, meta, outcome, locked_step, split

from plugins.video import (FRAME_MAX_TIMES, LISTEN_MAX_SECONDS, clock as _clock, parse_span, parse_times, pictures,
                           preview_note, shots_line, show, sound_result, spec)

from .api import MAX_COMMENT_PICTURES, MAX_PICTURE_BYTES, Bili, BiliError, is_short

MAX_LINKS = 20
PAGE_CHARS = 2000  # 一次交回多少字正文，往下读再给下一段
MAX_PAGES = 20  # 回退最多退几页：视频页带着整篇字幕，插件一跑几周，不能一直攒
HOME_URL = "https://www.bilibili.com/zh-Hans"
VIDEO_URL = "https://www.bilibili.com/zh-Hans/video/{bvid}"
SEARCH_URL = "https://search.bilibili.com/zh-Hans/all?keyword={q}"
SPACE_URL = "https://space.bilibili.com/{mid}"  # UP 主的主页
TOKYO = timezone(timedelta(hours=9))
_BVID = re.compile(r"BV[0-9A-Za-z]{10}")
_REPLY_ANCHOR = re.compile(r"#reply(\d+)")  # 她发的那条评论的链接：视频链接后面带 #reply 和编号（待真机核对跳不跳得到）
_TAGS = re.compile(r"<[^>]+>")
log = logging.getLogger(__name__)


def build_server(bili: Bili | None = None) -> MCPServer:
    srv = MCPServer("bili", instructions="刷 B 站（看过的记进它自己这个号的观看历史）；开了动手的几样，"
                                         "还能在正看着的视频上点赞、评论、关注，删自己发的评论。")
    view = _View(bili or Bili())
    srv.kept = Kept(view)  # 两次调用之间要留着的状态：每次调用起一个新进程时，先装回上一次存下的，做完再存

    def step(**more: Any) -> dict:
        """刷 B 站的每一步都是一个工具：在监视器上都是"刷 B 站"，只读（观看历史例外，见上）。"""
        return meta(label="刷 B 站", level="read", cost_usd=0, **more)

    @srv.tool(description="看 B 站首页给我推荐的视频。", meta=step(
        describe="我能刷 B 站：看首页给我推荐的视频，或者搜一个词，点开一个视频读简介、字幕，看一张沿时间线拼成的进度预览、"
                 "看热门评论。想看某几秒的真画面就用 frame。我看过的会记进我这个号的观看历史，首页推荐会跟着我的口味变。"
                 "不投币。"))
    def home() -> dict[str, Any]:
        return view.home()

    @srv.tool(description="打开一个 B 站视频（完整链接或 BV 号）。见闻里有 B 站视频链接的照抄；按标题找用 search；"
                          "打开当前页上的链接用 follow。", meta=step())
    def open(url: str) -> dict[str, Any]:
        return view.open(url.strip())

    @srv.tool(description="在 B 站搜一个词。", meta=step())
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

    def hand(**more: Any) -> dict:
        """动手的几样：对外写，身体那边默认不收，单独开了才有。"""
        return meta(label="在 B 站动手", level="write", cost_usd=0, **more)

    @srv.tool(description="给正看着的这个视频点赞（在视频页或它的评论区）。",
              meta=hand(describe="我能给正看着的 B 站视频点赞。"))
    @outcome
    def like() -> CallToolResult:
        return view.like(True)

    @srv.tool(description="在正看着的视频下面发一条评论，可以带图。",
              meta=hand(describe="我能在正看着的 B 站视频下面发评论，可以带图。", params={"text": "评论的内容", "pictures": "要带的图"}))
    @outcome
    def comment(text: str, pictures: list[dict[str, str]] | None = None) -> CallToolResult:
        return view.comment(text, pictures)

    @srv.tool(description="回复正看着的评论区里的第 n 条评论，可以带图。",
              meta=hand(describe="我能照编号回复 B 站评论区里的某一条，可以带图。",
                        params={"n": "评论区里的第几条", "text": "回复的内容", "pictures": "要带的图"}))
    @outcome
    def reply(n: int, text: str, pictures: list[dict[str, str]] | None = None) -> CallToolResult:
        return view.reply(n, text, pictures)

    @srv.tool(description="关注正看着的这个视频的 UP 主。", meta=hand(describe="我能关注正看着的 B 站视频的 UP 主。"))
    @outcome
    def subscribe() -> CallToolResult:
        return view.subscribe(True)

    @srv.tool(description="取消正看着的这个视频的赞。", meta=hand(describe="我能取消正看着的 B 站视频的赞。"))
    @outcome
    def unlike() -> CallToolResult:
        return view.like(False)

    @srv.tool(description="取消关注正看着的这个视频的 UP 主。", meta=hand(describe="我能取消关注正看着的 B 站视频的 UP 主。"))
    @outcome
    def unsubscribe() -> CallToolResult:
        return view.subscribe(False)

    @srv.tool(description="删掉我自己在 B 站发的一条评论或回复：url 填发的时候交回的那个链接（带 #reply 和编号）。",
              meta=hand(describe="我能删掉我自己在 B 站发的评论或回复。",
                        params={"url": "我发的那一条的链接（发的时候交回的，带 #reply 和编号）"}))
    @outcome
    def delete(url: str) -> CallToolResult:
        return view.delete(url)

    return srv


class Kept:
    """这一次调用留下、下一次调用还要用的状态：走过的几页和最近打开的视频（_View），加上 B 站那边的缓存（Bili：
    签名口令、登没登录、两路流、进度预览在哪）。snapshot 交出能 json.dumps 的一份，restore 把它装回去。
    存下的那份她改得到：看不懂的部分当成空的重新开始，不报错。"""

    def __init__(self, view: "_View"):
        self._view = view

    def snapshot(self) -> dict:
        return {"view": self._view.snapshot(), "bili": self._view.bili.snapshot()}

    def restore(self, data) -> None:
        data = data if isinstance(data, dict) else {}
        self._view.restore(data.get("view"))
        self._view.bili.restore(data.get("bili"))


class _View:
    """走过的几页（回退不用重新请求），和当前这一页读到了第几段。

    一次只走一步；一步有总时限，超了就报错，走过的几页不变（身体那边看到的还是上一页）。
    """

    def __init__(self, bili: Bili):
        self._bili = bili
        self._pages: list[dict[str, Any]] = []
        self._watching: dict | None = None  # 最近打开的视频，frame 看的是它
        self._lock = threading.Lock()

    @property
    def bili(self) -> Bili:
        return self._bili

    def snapshot(self) -> dict:
        """走过的几页（每页的分段、读到第几段、链接指向哪、是哪个视频、评论区每条的编号）和最近打开的视频。"""
        return {"pages": self._pages, "watching": self._watching}

    def restore(self, data) -> None:
        """装回 snapshot 存下的。有一处看不懂就整份不要：页是一摞，缺一页回退就对不上，不如从头开始。"""
        try:
            pages = [_kept_page(p) for p in data["pages"]][-MAX_PAGES:]
            watching = None if data.get("watching") is None else _kept_video(data["watching"])
        except (AttributeError, KeyError, TypeError, ValueError):
            pages, watching = [], None
        self._pages, self._watching = pages, watching

    def home(self) -> dict[str, Any]:
        with locked_step(self._lock):
            items = _ask(self._bili.recommend)
            return self._push("B 站首页推荐", HOME_URL, "search", _listing(items, "首页这会儿没推荐视频"),
                              [{"text": _entry(x), "video": x["bvid"]} for x in items])

    def search(self, query: str) -> dict[str, Any]:
        if not query:
            raise ToolError("没说搜什么")
        with locked_step(self._lock):
            items = _ask(self._bili.search, query)
            return self._push(f"B 站搜索：{query}", SEARCH_URL.format(q=quote(query)), "search",
                              _listing(items, "没搜到视频"), [{"text": _entry(x), "video": x["bvid"]} for x in items])

    def open(self, target: str) -> dict[str, Any]:
        short = is_short(target)
        if not short:
            bvid = _video_of(target)
            if bvid is None:
                raise ToolError(f"这里只开 B 站视频（链接或 BV 号）：{target[:200]}")
        with locked_step(self._lock):
            if short:
                # 他分享来的短链先解开：解开是视频就看；不是（主页、直播间、专栏……）就把网址告诉她
                url = _ask(self._bili.unshort, target)
                bvid = _video_of(url)
                if bvid is None:
                    raise ToolError(f"这个短链解开是 {url[:300]}，不是 B 站视频，这里开不了；要看就把这个网址当网页打开")
            return self._video(bvid)

    def follow(self, n: int) -> dict[str, Any]:
        with locked_step(self._lock):
            links = self._pages[-1]["links"] if self._pages else []
            if not 1 <= n <= len(links):
                raise ToolError(f"这一页没有第 {n} 个链接（一共 {len(links)} 个）")
            link = links[n - 1]
            if "video" in link:
                return self._video(link["video"])
            return self._comments(link["comments"])

    def more(self) -> dict[str, Any]:
        with locked_step(self._lock):
            page = self._pages[-1] if self._pages else None
            if page is None or page["part"] + 1 >= len(page["parts"]):
                raise ToolError("这一页已经读到底了")
            page["part"] += 1
            self._watched(page)
            return show(page)

    def back(self) -> dict[str, Any]:
        with locked_step(self._lock):
            if len(self._pages) < 2:
                raise ToolError("已经退到头了")
            self._pages.pop()
            return show(self._pages[-1])

    def _video(self, bvid: str) -> dict[str, Any] | CallToolResult:
        v = _ask(self._bili.video, bvid)
        try:
            sub = self._bili.subtitle(v["aid"], v["cid"])
            if sub is None:
                sub = _NO_SUBTITLE[self._bili.login_state]
        except BiliError as e:
            # 字幕没拿到不耽误看简介和画面，和进度预览一样降级
            log.warning("字幕没拿到：%s", e)
            sub = f"（字幕没拿到：{e}）"
        got, why = None, None
        try:
            got = self._bili.frames(v["bvid"], v["cid"])
        except BiliError as e:
            log.warning("进度预览没拿到：%s", e)
            why = str(e)
        except Exception as e:  # Pillow 之类出的意外：记下来，当没拿到预览，不让整个视频打不开
            log.exception("进度预览出错了")
            why = f"插件出了意外的错（{type(e).__name__}）"
        when = datetime.fromtimestamp(v["pubdate"], TOKYO).strftime("%Y-%m-%d") if v["pubdate"] else "不知道哪天"
        head = (f"UP 主：{v['up']} · {v['zone']} · {_length(v['seconds'])} · 播放 {v['views']} · {when} 发布\n\n"
                f"简介：{_clean(v['desc']) or '（没写）'}\n\n{preview_note(got, why=why)}\n\n字幕：")
        about = {"aid": v["aid"], "bvid": v["bvid"], "title": _clean(v["title"]), "up": v["up"], "mid": v["mid"]}
        page = self._push(about["title"], VIDEO_URL.format(bvid=v["bvid"]), "page", f"{head}\n{sub}",
                          [{"text": f"看热门评论（{v['replies']} 条）", "comments": about}], watch=v, about=about)
        self._watching = v  # 页推上去了才算打开了
        self._watched(self._pages[-1])
        if got is None:
            return page
        page["frames"] = [spec(got)]
        return pictures(page, got, preview_note(got))

    def frame(self, at: str) -> CallToolResult:
        with locked_step(self._lock):
            if self._watching is None:
                raise ToolError("先打开一个视频")
            got = _ask(self._bili.shots, self._watching, parse_times(at))
        return pictures({"frames": [spec(got)]}, got, shots_line(got))

    def listen(self, at: str) -> CallToolResult:
        with locked_step(self._lock):
            if self._watching is None:
                raise ToolError("先打开一个视频")
            v = self._watching
            start, end = parse_span(at, v["seconds"])
            data = _ask(self._bili.sound, v, start, end)
        return sound_result(data, {"title": _clean(v["title"]), "url": VIDEO_URL.format(bvid=v["bvid"]),
                                   "start": start, "end": end})

    def _comments(self, of: dict[str, Any]) -> dict[str, Any]:
        """评论区：每条带编号，回复照编号找到那一条（replies 里按顺序存着每条的 rpid）。"""
        items = _ask(self._bili.comments, of["aid"])
        text = "\n".join(f"{i}. {c['who']}（{c['likes']} 赞，{c['replies']} 条回复）：{_clean(c['text'])}"
                         for i, c in enumerate(items, 1)) or "（还没有评论，或者评论区关了）"
        return self._push(f"《{of['title']}》的热门评论", VIDEO_URL.format(bvid=of["bvid"]) + "#reply", "page",
                          text, [], about=of, replies=[{"rpid": c["rpid"], "who": c["who"]} for c in items])

    # ---- 动手：在正看着的视频上（视频页或它的评论区），删评论按链接 ----

    def like(self, on: bool) -> CallToolResult:
        with locked_step(self._lock):
            v = self._here()
            already = _ask(self._bili.like, v["aid"], on)
        title = f"《{v['title']}》"
        text = (f"{already}：{title}" if already else f"给{title}点了赞") if on else f"取消了{title}的赞"
        return acted(text, VIDEO_URL.format(bvid=v["bvid"]))

    def subscribe(self, on: bool) -> CallToolResult:
        with locked_step(self._lock):
            v = self._here()
            already = _ask(self._bili.subscribe, v["mid"], on)
        up = f"UP 主「{v['up']}」"
        text = (f"{already}：{up}" if already else f"关注了{up}") if on else f"取消关注了{up}"
        return acted(text, SPACE_URL.format(mid=v["mid"]))

    def comment(self, text: str, pictures: list[dict[str, str]] | None = None) -> CallToolResult:
        text, pics = _said(text, pictures)
        with locked_step(self._lock):
            v = self._here()
            got = _ask(self._bili.comment, v["aid"], text, pictures=pics)
        return acted(f"在《{v['title']}》下面发了评论{_toast(got, len(pics))}", _reply_url(v, got["rpid"]))

    def reply(self, n: int, text: str, pictures: list[dict[str, str]] | None = None) -> CallToolResult:
        text, pics = _said(text, pictures)
        with locked_step(self._lock):
            page = self._pages[-1] if self._pages else {}
            replies = page.get("replies")
            if replies is None:
                raise ToolError("回复照评论区里的编号：先打开这个视频的评论区")
            if not 1 <= n <= len(replies):
                raise ToolError(f"评论区这一页没有第 {n} 条（一共 {len(replies)} 条）")
            v, to = page["about"], replies[n - 1]
            got = _ask(self._bili.comment, v["aid"], text, to=to["rpid"], pictures=pics)
        return acted(f"回复了《{v['title']}》评论区第 {n} 条（{to['who']}）{_toast(got, len(pics))}", _reply_url(v, got["rpid"]))

    def delete(self, url: str) -> CallToolResult:
        url = url.strip()
        bvid, anchor = _video_of(url), _REPLY_ANCHOR.search(url)
        if bvid is None or anchor is None:
            raise ToolError(f"删的要是我在 B 站发的那一条的链接（视频链接后面带 #reply 和编号）：{url[:200]}")
        with locked_step(self._lock):
            v = _ask(self._bili.video, bvid)
            _ask(self._bili.delete, v["aid"], int(anchor.group(1)))
        return acted(f"删掉了我在《{_clean(v['title'])}》下面发的那一条", url)

    def _here(self) -> dict[str, Any]:
        """正看着的那个视频；不在视频页或它的评论区上就不动手。"""
        about = self._pages[-1]["about"] if self._pages else None
        if about is None:
            raise ToolError("先打开一个 B 站视频（或它的评论区），动手落在正看着的那个视频上")
        return about

    def _watched(self, page: dict[str, Any]) -> None:
        """看到第几段，就按比例记进观看历史。"""
        v = page.get("watch")
        if v:
            self._bili.report(v["aid"], v["cid"], v["seconds"] * (page["part"] + 1) // len(page["parts"]))

    def _push(self, title: str, url: str, kind: str, text: str, links: list[dict], watch=None, about=None,
              replies=None) -> dict[str, Any]:
        """about：这一页是哪个视频（视频页和它的评论区才有，动手就落在它上面）；replies：评论区每条的 rpid。"""
        page = {"title": title, "url": url, "kind": kind, "parts": split(text.strip(), PAGE_CHARS), "part": 0,
                "links": links[:MAX_LINKS], "watch": watch, "about": about, "replies": replies}
        check_time()
        self._pages.append(page)
        del self._pages[:-MAX_PAGES]
        return show(page)


# ---- 装回存下的状态时的核对（状态文件她改得到，可能是坏的）：不对就抛 ValueError，由 _View.restore 整份不要 ----

def _whole(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _need(ok: bool) -> None:
    if not ok:
        raise ValueError("存下的状态看不懂")


def _kept_video(v) -> dict:
    """Bili.video 交回的那一份：截画面、截声音、记观看历史要用的几样得在。"""
    _need(isinstance(v, dict) and isinstance(v.get("bvid"), str) and bool(v["bvid"])
          and _whole(v.get("aid")) and _whole(v.get("cid")) and _whole(v.get("seconds")) and v["seconds"] >= 0
          and isinstance(v.get("title"), str))
    return dict(v)


def _kept_about(v) -> dict:
    """这一页是哪个视频（动手落在它上面）。"""
    _need(isinstance(v, dict) and _whole(v.get("aid")) and isinstance(v.get("bvid"), str)
          and bool(v["bvid"]) and _whole(v.get("mid"))
          and isinstance(v.get("title"), str) and isinstance(v.get("up"), str))
    return {k: v[k] for k in ("aid", "bvid", "title", "up", "mid")}


def _kept_link(v) -> dict:
    _need(isinstance(v, dict) and isinstance(v.get("text"), str))
    if "video" in v:
        _need(isinstance(v["video"], str) and bool(v["video"]))
        return {"text": v["text"], "video": v["video"]}
    return {"text": v["text"], "comments": _kept_about(v.get("comments"))}


def _kept_page(p) -> dict:
    """_push 存的一页。"""
    _need(isinstance(p, dict) and all(isinstance(p.get(k), str) for k in ("title", "url")) and p.get("kind") in ("search", "page"))
    parts, links, replies = p.get("parts"), p.get("links"), p.get("replies")
    _need(isinstance(parts, list) and bool(parts) and all(isinstance(t, str) for t in parts)
          and _whole(p.get("part")) and 0 <= p["part"] < len(parts)
          and isinstance(links, list) and len(links) <= MAX_LINKS
          and (replies is None or isinstance(replies, list)))
    if replies is not None:
        _need(all(isinstance(r, dict) and _whole(r.get("rpid")) and isinstance(r.get("who"), str) for r in replies))
        replies = [{"rpid": r["rpid"], "who": r["who"]} for r in replies]
    return {"title": p["title"], "url": p["url"], "kind": p["kind"], "parts": list(parts), "part": p["part"],
            "links": [_kept_link(x) for x in links],
            "watch": None if p.get("watch") is None else _kept_video(p["watch"]),
            "about": None if p.get("about") is None else _kept_about(p["about"]), "replies": replies}


# 没字幕时按登录的三种说（Bili.login_state）：没登录的号 B 站一律不给字幕
_NO_SUBTITLE = {"in": "（这个视频没有字幕）",
                "lost": "（B 站的登录掉了：凭证还在，B 站却说没登录，看不到字幕；要他重新扫码登录）",
                "out": "（没登录，看不到字幕）"}


def _decode_pictures(pictures: list[dict[str, str]] | None) -> list[tuple[bytes, str]]:
    if not pictures:
        return []
    if len(pictures) > MAX_COMMENT_PICTURES:
        raise ToolError(f"一条评论最多带 {MAX_COMMENT_PICTURES} 张图，这次给了 {len(pictures)} 张，没发")
    pics = []
    for picture in pictures:
        try:
            raw = base64.b64decode(picture["data"], validate=True)
        except (KeyError, ValueError) as e:
            raise ToolError("图片数据读不出来，没发") from e
        if len(raw) > MAX_PICTURE_BYTES:
            raise ToolError("图太大了，没发")
        mime = sniff(raw)
        if not mime:
            raise ToolError("这不是能发的图（只发 png / jpeg / webp / gif），没发")
        pics.append((raw, mime))
    return pics


def _said(text: str, pictures: list[dict[str, str]] | None) -> tuple[str, list[tuple[bytes, str]]]:
    text = text.strip()
    pics = _decode_pictures(pictures)
    if not text and not pics:
        raise ToolError("没写要发的字，也没带图")
    return text, pics


def _toast(got: dict, count: int) -> str:
    note = f"（带了 {count} 张图）" if count else ""
    return note + (f"（B 站说：{got['toast']}）" if got["toast"] else "")


def _reply_url(v: dict, rpid: int) -> str:
    """她发的那一条的链接：视频链接后面带 #reply 和编号（删的时候照这个找）。"""
    return VIDEO_URL.format(bvid=v["bvid"]) + f"#reply{rpid}"


def _video_of(target: str) -> str | None:
    """B 站视频的链接或 BV 号里的 BV 号；别家网址里碰巧有 BV 的不算。"""
    found = _BVID.search(target)
    host = urlsplit(target).hostname or ""
    if found is None or ("://" in target and not (host == "bilibili.com" or host.endswith(".bilibili.com"))):
        return None
    return found.group()


def _ask(fn, *args, **kwargs):
    """B 站那边没给是预料之中的事：原因原样交回身体。"""
    try:
        return fn(*args, **kwargs)
    except BiliError as e:
        raise ToolError(str(e)) from e


def _entry(x: dict) -> str:
    bits = [b for b in (x["up"], x.get("zone", ""), x.get("length") or _length(x.get("seconds", 0))) if b]
    return f"{_clean(x['title'])}（{'，'.join(bits)}）"


def _listing(items: list[dict], empty: str) -> str:
    return "\n".join(f"{i}. {_entry(x)}" for i, x in enumerate(items, 1)) or f"（{empty}）"


def _length(seconds: int) -> str:
    return _clock(seconds) if seconds else ""


def _clean(text: str) -> str:
    return html.unescape(_TAGS.sub("", text or "")).strip()
