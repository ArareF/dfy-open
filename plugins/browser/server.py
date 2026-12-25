"""browser 插件：逛网页（设计文档第 5、12 节），在 X 上动手。在工作室里由 plugins/run.py 每次调用建一个、调一步。

每个动作（open / search / follow / more / back / look_image）都是它的一个工具，走哪一步由身体那边的它决定，
这里只照做，并交回当前这一页。插件只管怎么做，不管什么时候做、逛多久、走几步。

逛的几步只读：只做跳转、读取和往下滚。点链接是跳到它的地址，不是真的去点。
一般网页上能按、能填的（按钮、输入框……，controls.py）和链接编在同一串号里交给她：press 按一个，fill 填一个，
glance 照现在的样子重读一遍、连截图一起交回。按了哪个、填什么、登不登录都由她；密码和银行卡的框不填。
网页弹确认框时先点取消、把写的话交回，她要确认就带着 accept 再按一次。X 上不列这些：那里动手走下面专门的几样。
名单里认不出的（画布、地图、小游戏）照画面来：glance 交回眼前这一屏，point / drag / wheel / keys 动鼠标、敲键盘，
steps 把这些和按、填写成一行一步，一次照顺序做完；
做完都交回新的画面。位置是她最近看到的那张画面上的千分比（_frame 记着那张是整屏还是放大的哪一块，shots.py）；
页面被别的做法动过以后那张画面就作废，要先再看一眼。
一页分段交回，每段带这段里的链接和图（X 上按推分段，x.py）；往下读到底了就往下滚一屏，只交回新出来的。
它的号的 cookie 由他导进这个浏览器（login.py，10-30 起 X 这样登着），打开那些网站就是登录后的样子。
在 X 上动手的几样（like / comment / repost / subscribe 和撤回的 unlike / unrepost / unsubscribe，
发帖 post、删推 delete）是对外写，默认不放行，开不开由身体那边管（config.PLUGIN_WRITE_ALLOWED）。
前几样在她正看着的那一页上做（要先点开一条推，关注也可以打开一个主页）；post、delete 另开一页做，不碰她那一页。
做成了交回一句话（done）和那一条的链接（url，有的时候）；没做成报错，原样写页面上的提示和网址。
唯一会下载的是它想看的图（pictures.py）：存进缓存，交出字节，永不打开执行。
发帖带的图递过来的是字节，写进一个临时文件交给浏览器传，发完就删。
内网地址不开。返回的都是外来内容，身体那边当数据处理。
"""

import base64
import difflib
import ipaddress
import json
import re
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, ContextManager, Protocol
from urllib.parse import parse_qs, quote_plus, urlsplit

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, ImageContent, TextContent

from plugins.common import Unsure, acted, budget, check_time, cut, meta, outcome, locked_step, split

from . import controls, shots, x
from .keys import key as key_of
from .pictures import MAX_BYTES, Fetch, Store, http_fetch, sniff

SEARCH_URL = "https://html.duckduckgo.com/html/?q={q}"  # 不要脚本的搜索页
PAGE_CHARS = 2000  # 一次交回多少字正文，往下读再给下一段
MAX_LINKS = 40
LINK_CHARS = 80
MAX_IMAGES = 12
MAX_CONTROLS = 30  # 一页最多列几个能按、能填的
NEWS_CHARS = 600  # 按完、填完新冒出来的字最多交回多少
HOWS = {"单击": "在画面上点了一下", "双击": "在画面上双击了一下", "右键": "在画面上点了一下右键",
        "长按": "在画面上按住了一会儿", "移上去": "把鼠标移到了画面上的一点"}
_POINTS = {"点": "单击", "移": "移上去"} | {how: how for how in HOWS}  # 连着做里一行开头的词 → 怎么动
MAX_STEPS = 20  # 连着做一次最多几步
MAX_KEYS = 100  # 一次最多按几下
MAX_HOLD_SECONDS = 15  # 一次加起来最多按住、等多久
MAX_SCREENS = 10
NOT_READY = "（推还没显示出来：等了一会儿没等到，下面是这一页现在的样子）"
NO_POSTS = "（这一页上没有推）"
ONLY_LINKS = "（往下滚了一屏，字没有多，多了下面这些链接和图）"
STUCK = "这一页已经读到底了，往下也滚不动了"
NOTHING_NEW = "往下滚了一屏，没等到新的东西出来"
_BLANK_LINES = re.compile(r"\n\s*\n+")
_PRIVATE_NAMES = ("localhost", "body", "studio", "voice", "qq", "qq_pmhq", "qq_llbot")


class Tab(Protocol):
    """浏览器的一个标签页。真的在 cdp.py；测试里换成假的。"""

    def goto(self, url: str) -> None: ...

    def back(self) -> None: ...

    def read(self) -> dict[str, Any]:
        """{"title", "url", "text", "links": [{"text", "url"}], "images": [{"url", "alt"}]}，
        在 X 上另有 "x": {"posts", "head"}（x.READ_JS）；等推没等到的带 "ready": False。"""

    def scroll(self) -> dict[str, Any]:
        """往下滚一屏再读一遍：和 read 一样，另带 "moved"（真的往下滚了没有）。"""

    def glance(self, mouse: shots.Spot | None = None,
               area: shots.Area = shots.WHOLE) -> tuple[dict[str, Any], bytes]: ...

    def hand(self, steps: list[tuple], accept: bool = False, mouse: shots.Spot | None = None) -> dict[str, Any]:
        """照画面动鼠标、敲键盘，一次可以好几步（写法见 cdp.Chromium.hand）。"""

    def press(self, k: int, name: str, accept: bool = False) -> dict[str, Any]: ...

    def fill(self, k: int, name: str, text: str, enter: bool = False, accept: bool = False) -> dict[str, Any]: ...

    def driving(self) -> ContextManager[Any]:
        """在这一页上动手：交出一个 cdp.Driver。"""

    def scratch(self) -> ContextManager[Any]:
        """另开一页动手：交出那一页的 cdp.Driver，做完就关。"""


def build_server(tab: Tab, store: Store | None = None, fetch: Fetch | None = None) -> MCPServer:
    srv = MCPServer("browser", instructions="逛网页；在 X 上动手。")
    view = _View(tab)
    srv.kept = view  # 两次调用之间要记着的（snapshot / restore）：每次调用起一个进程时，由 plugins/run.py 存取
    store = store or Store()
    fetch = fetch or http_fetch(_safe)

    def step(**more: Any) -> dict:
        """逛网页的每一步都是一个工具：在监视器上都是"逛网页"，只读。"""
        return meta(label="逛网页", level="read", cost_usd=0, **more)

    def hand(describe: str) -> dict:
        """在 X 上动手的每一样：在监视器上都是"在 X 上动手"，对外写（默认不放行，身体那边管开不开）。"""
        return meta(label="在 X 上动手", level="write", cost_usd=0, describe=describe)

    @srv.tool(description="打开一个网址。", meta=step(
        describe="我能打开一个网址逛网页，之后自己点着看、往下读、回退、搜别的。见闻里有链接的照抄；"
                 "网址记不清就用 search 搜，别猜。有的网站（比如 X）登着我自己的号，打开就是登录后的样子。"
                 "一般网页上的按钮能按、框能填。"))
    def open(url: str) -> dict[str, Any]:
        return view.open(url.strip())

    @srv.tool(description="搜一个词。", meta=step())
    def search(query: str) -> dict[str, Any]:
        return view.search(query.strip())

    @srv.tool(description="点开当前这一页上的第几个链接。", meta=step())
    @outcome
    def follow(n: int) -> CallToolResult:
        return _told(view.follow(n))

    @srv.tool(description="这一页往下读：读到底了就往下滚一屏，交回新出来的。", meta=step())
    def more() -> dict[str, Any]:
        return view.more()

    @srv.tool(description="回上一页。", meta=step())
    def back() -> dict[str, Any]:
        return view.back()

    @srv.tool(description="看当前这一页上的第几张图：下载到电脑的缓存里，交出图给身体看。", meta=step())
    def look_image(n: int) -> dict[str, Any]:
        with budget():
            pic = view.image(n)
            info = store.put(fetch(pic["url"]))
        return _with_image({"image": info | {"alt": pic["alt"]}}, (store.cache / info["file"]).read_bytes(), info["type"])

    # ---- 在一般网页上动手：按、填 ----

    def drawn(got: dict[str, Any] | str, shot: bytes) -> CallToolResult:
        """一页，或者一句话（页面没大变），连同眼前这一屏的画面。"""
        said, page = (got, {}) if isinstance(got, str) else ("", got)
        return _with_image(page | {"frames": [{"alt": f"《{view.title()}》的截图"}]}, shot, "image/jpeg", said)

    @srv.tool(description="照现在的样子重读当前这一页，连同眼前这一屏的截图；x、y：只看那一块，放大。", meta=step())
    def glance(x: float | None = None, y: float | None = None) -> CallToolResult:
        return drawn(*view.glance(x, y))

    @srv.tool(description="按当前这一页上的第几个；accept：网页弹确认框时点确定。",
              meta=meta(label="在网页上动手", level="write", cost_usd=0))
    @outcome
    def press(n: int, accept: bool = False) -> CallToolResult:
        return _told(view.press(n, accept))

    @srv.tool(description="往当前这一页上的第几个框里填字；enter：填完按回车；accept：网页弹确认框时点确定。",
              meta=meta(label="在网页上动手", level="write", cost_usd=0))
    @outcome
    def fill(n: int, text: str, enter: bool = False, accept: bool = False) -> CallToolResult:
        return _told(view.fill(n, text, enter, accept))

    @srv.tool(description="在画面上的一点动鼠标（x、y 是千分比）；how：单击、双击、右键、长按、移上去。",
              meta=meta(label="在网页上动手", level="write", cost_usd=0))
    @outcome
    def point(x: float, y: float, how: str = "单击", accept: bool = False) -> CallToolResult:
        return drawn(*view.point(x, y, how, accept))

    @srv.tool(description="按住鼠标从 x、y（不写就是鼠标现在的位置）拖到 to_x、to_y。",
              meta=meta(label="在网页上动手", level="write", cost_usd=0))
    @outcome
    def drag(to_x: float, to_y: float, x: float | None = None, y: float | None = None) -> CallToolResult:
        return drawn(*view.drag(x, y, to_x, to_y))

    @srv.tool(description="在 x、y（不写就是鼠标现在的位置）上滚几屏，往下是正数。",
              meta=meta(label="在网页上动手", level="write", cost_usd=0))
    @outcome
    def wheel(screens: float, x: float | None = None, y: float | None = None) -> CallToolResult:
        return drawn(*view.wheel(screens, x, y))

    @srv.tool(description="敲键盘：先往光标所在的地方打 text，再按 keys（空格分开），重复 times 遍，每个按住 hold 秒。",
              meta=meta(label="在网页上动手", level="write", cost_usd=0))
    @outcome
    def keys(keys: str = "", text: str = "", times: int = 1, hold: float = 0, accept: bool = False) -> CallToolResult:
        return drawn(*view.keys(keys, text, times, hold, accept))

    @srv.tool(description="一次照顺序做好几步，steps 一行一步（写法见 _View._step）；accept：网页弹确认框时点确定。",
              meta=meta(label="在网页上动手", level="write", cost_usd=0))
    @outcome
    def steps(steps: str, accept: bool = False) -> CallToolResult:
        return drawn(*view.steps(steps, accept))

    # ---- 在 X 上动手（x.py）：前几样在她正看着的那一页上，post、delete 另开一页 ----

    @srv.tool(description="给打开的这条推点赞。", meta=hand("在 X 上要先点开一条推，赞的是打开的那条。"))
    @outcome
    def like() -> CallToolResult:
        return view.act(lambda d: x.toggle(d, "like"))

    @srv.tool(description="取消打开的这条推上的赞。", meta=hand("在 X 上要先点开那条推；本来就没赞的不点。"))
    @outcome
    def unlike() -> CallToolResult:
        return view.act(lambda d: x.toggle(d, "unlike"))

    @srv.tool(description="回复打开的这条推。",
              meta=hand("在 X 上评论就是回复打开的那条推（要先点开一条推），发出去带着回复的链接。"))
    @outcome
    def comment(text: str) -> CallToolResult:
        return view.act(lambda d: x.comment(d, text))

    @srv.tool(description="转推打开的这条推。", meta=hand("在 X 上要先点开一条推，转的是打开的那条。"))
    @outcome
    def repost() -> CallToolResult:
        return view.act(lambda d: x.toggle(d, "repost"))

    @srv.tool(description="取消转推打开的这条推。", meta=hand("在 X 上要先点开那条推；本来就没转的不点。"))
    @outcome
    def unrepost() -> CallToolResult:
        return view.act(lambda d: x.toggle(d, "unrepost"))

    @srv.tool(description="关注打开的这条推的作者，或者打开的这个主页上的人。",
              meta=hand("在 X 上关注的是打开的那条推的作者，或者打开的那个人的主页上的人（时间线上不知道是谁，不关注）。"))
    @outcome
    def subscribe() -> CallToolResult:
        return view.act(lambda d: x.toggle(d, "subscribe"))

    @srv.tool(description="取消关注打开的这条推的作者，或者打开的这个主页上的人。",
              meta=hand("在 X 上要先点开那人的一条推或主页；本来就没关注的不点。"))
    @outcome
    def unsubscribe() -> CallToolResult:
        return view.act(lambda d: x.toggle(d, "unsubscribe"))

    @srv.tool(description="在 X 上发一条推，可以带一张图（picture：{data: base64, type}）。",
              meta=hand("在 X 上发一条推，可以带一张图；不论正看着哪一页都能发，看着的那一页不动。"
                        "发出去带着这一条的链接。"))
    @outcome
    def post(text: str, where: str = "X", picture: dict[str, str] | None = None) -> CallToolResult:
        if where.strip().upper() != "X":
            raise ToolError(f"这里只能在 X 上发帖，没发（where 填的是 {where[:40]}）")
        with _picture_file(picture) as path:
            return view.act(lambda d: x.post(d, text, path), scratch=True)

    @srv.tool(description="删掉 X 上的一条推（给它的链接）。",
              meta=hand("在 X 上删掉我发的一条推：给它的链接，另开一页打开、在菜单里删，看着的那一页不动。"))
    @outcome
    def delete(url: str) -> CallToolResult:
        return view.act(lambda d: x.delete(d, url.strip()), scratch=True)

    return srv


@contextmanager
def _picture_file(picture: dict | None):
    """发帖带的图（{data: base64, type}）写进一个临时文件交给浏览器传，做完就删。认不出是图的不发。
    浏览器和插件在同一台电脑、同一个用户下，读得到这个文件。"""
    if not picture:
        yield None
        return
    try:
        data = base64.b64decode(str(picture.get("data") or ""), validate=True)
    except ValueError as e:
        raise ToolError("图的数据不对，没发") from e
    mime = sniff(data)
    if mime is None:
        raise ToolError("这不是能发的图（只发 png / jpeg / webp / gif），没发")
    if len(data) > MAX_BYTES:
        raise ToolError("图太大了，没发")
    with tempfile.TemporaryDirectory(prefix="dfy-post-") as folder:
        path = Path(folder) / f"picture.{mime.split('/')[1]}"
        path.write_bytes(data)
        yield path


def _told(got: dict[str, Any] | str) -> CallToolResult:
    """按完、填完交回的：一页，或者一句话（页面没大变，不用重看一遍）。"""
    if isinstance(got, str):
        return acted(got)
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(got, ensure_ascii=False))],
                          structured_content=got)


def _with_image(structured: dict[str, Any], data: bytes, mime: str, said: str = "") -> CallToolResult:
    """图的字节放在 MCP 的图片内容里，说明放在结构化结果里。said：文字那一份写这句话，不写结构化结果。"""
    return CallToolResult(content=[TextContent(type="text", text=said or json.dumps(structured, ensure_ascii=False)),
                                   ImageContent(type="image", data=base64.b64encode(data).decode("ascii"),
                                                mime_type=mime)],
                          structured_content=structured)


@dataclass
class _Part:
    """一页里的一段：这段的字，和这段里的链接、图（全页编号）。"""
    text: str
    links: list[int] = field(default_factory=list)
    images: list[int] = field(default_factory=list)


class _Numbers:
    """一页上链接和图的编号：全页统一编，同一个地址只编一次，往下读接着编。能按、能填的和链接编在同一串号里
    （links 里的一项带 control：它是页面上记着的第几个，见 controls.py），她只认一个号。
    改之前先 copy() 一份在副本上编，没超时才换上：超时的那一步不改当前页的编号。"""

    def __init__(self):
        self.links: list[dict[str, str]] = []
        self.images: list[dict[str, str]] = []
        self._link_at: dict[str | int, int] = {}  # 地址，或者能按、能填的是记着的第几个 → 编号
        self._image_at: dict[str, int] = {}

    def copy(self) -> "_Numbers":
        other = _Numbers()
        other.links, other.images = list(self.links), list(self.images)
        other._link_at, other._image_at = dict(self._link_at), dict(self._image_at)
        return other

    def link(self, text: str, url: str) -> int | None:
        """这个链接的编号；不开的地址交回 None。"""
        if not _safe(url):
            return None
        if url not in self._link_at:
            self.links.append({"text": cut(text, LINK_CHARS), "url": url})
            self._link_at[url] = len(self.links)
        return self._link_at[url]

    def control(self, item: dict) -> int:
        """能按、能填的一个的编号；编过的换成它现在的样子。"""
        k = item["k"]
        if k not in self._link_at:
            self.links.append({})
            self._link_at[k] = len(self.links)
        n = self._link_at[k]
        self.links[n - 1] = {"text": cut(controls.line(item), LINK_CHARS), "control": k, "name": controls.name(item)}
        return n

    def image(self, url: str, alt: str) -> int | None:
        if not _safe(url):
            return None
        if url not in self._image_at:
            self.images.append({"url": url, "alt": cut(alt, LINK_CHARS)})
            self._image_at[url] = len(self.images)
        return self._image_at[url]

    def new_links(self, items: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """（说明, 地址）里还没编过号的：往下滚以后只给这些编号，编过的不占名额。"""
        return [(text, url) for text, url in items if url not in self._link_at]

    def new_images(self, items: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """（地址, 说明）里还没编过号的。"""
        return [(url, alt) for url, alt in items if url not in self._image_at]


class _View:
    """当前这一页读出来的样子，和读到了第几段。

    一次只走一步（同一个标签页，两步同时走会互相踩）；一步有总时限，超了就报错，当前页不变：
    身体那边看到的还是上一页，接着按上一页的链接编号点才对得上。
    一页分成几段，每段只带这段里的链接和图；编号是全页的，点哪一段里的链接都按这个号。
    X 的页按推装段（_pack），通知页同时保留推文外的提醒。一般的页按字数切，链接和图每段都带全。
    """

    def __init__(self, tab: Tab):
        self._tab = tab
        self._page: dict[str, Any] | None = None
        self._numbers = _Numbers()
        self._parts: list[_Part] = []
        self._part = 0
        self._lines: list[str] = []  # 上一次读到的正文，往下滚以后比出新的行
        self._seen: set[str] = set()  # 交出去过的推（x.key）
        self._posts = 0  # 编到第几条推了
        self._frame: shots.Area | None = None  # 她最近看到的画面是这一屏的哪一块；还没看、看过又动了页面的是 None
        self._mouse: shots.Spot | None = None  # 鼠标在这一屏的哪里
        self._lock = threading.Lock()

    def open(self, url: str) -> dict[str, Any]:
        with locked_step(self._lock):
            return self._goto(url)

    def search(self, query: str) -> dict[str, Any]:
        if not query:
            raise ToolError("没说搜什么")
        with locked_step(self._lock):
            self._tab.goto(SEARCH_URL.format(q=quote_plus(query)))
            return self._load()

    def follow(self, n: int) -> dict[str, Any]:
        with locked_step(self._lock):
            item = self._item(n)
            if "url" in item:
                return self._goto(item["url"])
            return self._press(item, False)

    def press(self, n: int, accept: bool) -> dict[str, Any]:
        with locked_step(self._lock):
            item = self._item(n)
            return self._goto(item["url"]) if "url" in item else self._press(item, accept)

    def fill(self, n: int, text: str, enter: bool, accept: bool) -> dict[str, Any] | str:
        """填一个框。页面还是那一页、能按能填的也还是那几个，就只交回一句话；不然交回现在的这一页。"""
        with locked_step(self._lock):
            item = self._item(n)
            if "url" in item:
                raise ToolError(f"第 {n} 个是链接，填不了。")
            before = self._page["url"], self._order()
            self._frame = None
            raw = self._tab.fill(item["control"], item["name"], text, enter, accept)
            said = f"「{item['name']}」这个框里现在写着「{cut(str(raw.get('value') or ''), LINK_CHARS)}」"
            said += "，也按了回车。" if enter else "。"
            shown = self._load(raw, said)
            if not enter and (self._page["url"], self._order()) == before:
                return _noted(raw, said)
            return shown

    def title(self) -> str:
        return self._page["title"] if self._page else ""

    # ---- 照画面来 ----

    def glance(self, x: float | None, y: float | None) -> tuple[dict[str, Any], bytes]:
        with locked_step(self._lock):
            self._opened()
            area = shots.WHOLE if x is None and y is None else shots.around(self._spot(x, y))
            url, mouse = self._page["url"], self._mouse
            raw, shot = self._tab.glance(mouse, area)
            shown = self._load(raw)
            self._frame, self._mouse = area, mouse if self._page["url"] == url else None
            return shown, shot

    def point(self, x: float, y: float, how: str, accept: bool) -> tuple[dict[str, Any] | str, bytes]:
        with locked_step(self._lock):
            if how not in HOWS:
                raise ToolError(f"how 只能填{'、'.join(HOWS)}，没动。")

            def said(raw):
                return HOWS[how] + (f"，那里写着「{raw['names'][0]}」。" if raw["names"] else "。")
            return self._hand([("point", self._spot(x, y), how)], said, accept)

    def drag(self, x: float | None, y: float | None, to_x: float, to_y: float) -> tuple[dict[str, Any] | str, bytes]:
        with locked_step(self._lock):
            start = self._spot(x, y, "鼠标还没放在哪，要写从哪拖起（x、y），没动。")
            return self._hand([("drag", start, self._spot(to_x, to_y))], lambda raw: "从一点拖到了另一点。")

    def wheel(self, screens: float, x: float | None, y: float | None) -> tuple[dict[str, Any] | str, bytes]:
        with locked_step(self._lock):
            self._opened()
            at = (0.5, 0.5) if x is None and y is None and self._mouse is None else self._spot(x, y)
            said = f"往{'下' if screens > 0 else '上'}滚了 {abs(screens):g} 屏。"
            return self._hand([("wheel", at, _screens(screens))], lambda raw: said)

    def keys(self, keys: str, text: str, times: int, hold: float, accept: bool) -> tuple[dict[str, Any] | str, bytes]:
        with locked_step(self._lock):
            self._opened()
            pressed = [key_of(name) for name in keys.split()] * max(1, times)
            if not pressed and not text:
                raise ToolError("要写按什么键（keys）或者打什么字（text），没敲。")
            did = [f"打了「{cut(text, LINK_CHARS)}」"] if text else []
            if pressed:
                did.append(f"敲了 {cut(keys, LINK_CHARS)}" + (f"，一共 {times} 遍" if times > 1 else ""))
            return self._hand([("keys", pressed, text, hold)], lambda raw: "，又".join(did) + "。", accept)

    def steps(self, text: str, accept: bool) -> tuple[dict[str, Any] | str, bytes]:
        """一次做好几步，一行一步。有一行看不懂就一步都不做。"""
        with locked_step(self._lock):
            self._opened()
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            if not 1 <= len(lines) <= MAX_STEPS:
                raise ToolError(f"steps 要写 1 到 {MAX_STEPS} 步，一行一步，这次有 {len(lines)} 步，没做。")
            steps, mouse = [], self._mouse
            for i, line in enumerate(lines, 1):
                try:
                    step, mouse = self._step(line, mouse)
                except ToolError as e:
                    raise ToolError(f"第 {i} 步「{cut(line, LINK_CHARS)}」做不了，一步都没做：{e}") from e
                steps.append(step)

            def said(raw):
                did = raw["did"]
                out = f"{did} 步都做完了。" if did == len(steps) else (
                    f"停在第 {did + 1} 步「{cut(lines[did], LINK_CHARS)}」，从这一步起没做：{raw['stopped']}")
                if raw["names"]:
                    out += "点到的地方依次写着" + "".join(f"「{name}」" for name in raw["names"]) + "。"
                return out
            return self._hand(steps, said, accept)

    def _step(self, line: str, mouse: shots.Spot | None) -> tuple[tuple, shots.Spot | None]:
        """连着做里的一行 → （cdp.Chromium.hand 的一步，做完鼠标在哪）。能写的：
        点 / 双击 / 右键 / 长按 / 移 x y、拖 x y to_x to_y（或只写 to_x to_y）、滚 屏数（或 屏数 x y）、
        键 键名……、按住 键名…… 秒数、打字 字、按 编号、填 编号 字、等 秒数。"""
        verb, _, rest = line.partition(" ")
        rest = rest.strip()
        if verb == "打字" and rest:
            return ("keys", [], rest, 0), mouse
        if verb == "填":
            n, _, text = rest.partition(" ")
            item = self._control(*_numbers(n, 1))
            return ("fill", item["control"], item["name"], text.strip()), mouse
        if verb == "键" and rest:
            return ("keys", [key_of(name) for name in rest.split()], "", 0), mouse
        if verb == "按住" and (held := re.fullmatch(r"(.+?)\s+([\d.]+)\s*秒?", rest)):
            return ("keys", [key_of(name) for name in held[1].split()], "", *_numbers(held[2], 1)), mouse
        if verb == "按":
            item = self._control(*_numbers(rest, 1))
            return ("press", item["control"], item["name"]), mouse
        if verb == "等":
            return ("wait", *_numbers(rest, 1)), mouse
        if verb == "滚":
            screens, *at = _numbers(rest, 1, 3)
            return ("wheel", self._spot(*at) if at else mouse or (0.5, 0.5), _screens(screens)), (
                self._spot(*at) if at else mouse or (0.5, 0.5))
        if verb == "拖":
            spots = _numbers(rest, 2, 4)
            start, end = self._spot(*spots[:2]) if len(spots) == 4 else mouse, self._spot(*spots[-2:])
            if start is None:
                raise ToolError("鼠标还没放在哪，要写从哪拖起。")
            return ("drag", start, end), end
        if verb in _POINTS:
            at = self._spot(*_numbers(rest, 2))
            return ("point", at, _POINTS[verb]), at
        raise ToolError("看不懂这一步。")

    def _control(self, n: float) -> dict[str, Any]:
        item = self._item(int(n))
        if "url" in item:
            raise ToolError(f"第 {int(n)} 个是链接，要点开就单独点开。")
        return item

    def _hand(self, steps: list[tuple], said: Callable[[dict], str],
              accept: bool = False) -> tuple[dict[str, Any] | str, bytes]:
        """照画面动一下，或者连着动几下。交回新的画面，和一句话；换了页、名单变了的交回现在的这一页。"""
        count = sum(len(s[1]) for s in steps if s[0] == "keys")
        if count > MAX_KEYS:
            raise ToolError(f"一次最多按 {MAX_KEYS} 下，这次有 {count} 下，没做。")
        held = [s[3] * len(s[1]) if s[0] == "keys" else s[1] for s in steps if s[0] in ("keys", "wait")]
        if min(held, default=0) < 0 or sum(held) > MAX_HOLD_SECONDS:
            raise ToolError(f"按住和等的时间加起来最多 {MAX_HOLD_SECONDS} 秒，没做。")
        before = self._page["url"], self._order()
        try:
            raw = self._tab.hand(steps, accept, self._mouse)
        except ToolError as e:
            # 可能已经动了、或者为了按哪个滚过去了，那张画面不作数了；没动就被拒的还作数
            if isinstance(e, Unsure) or steps[0][0] in ("press", "fill"):
                self._frame = None
            raise
        words = said(raw)
        shown = self._load(raw, words)
        self._frame, self._mouse = shots.WHOLE, raw["mouse"] if self._page["url"] == before[0] else None
        return (_noted(raw, words) if (self._page["url"], self._order()) == before else shown), raw["shot"]

    def _opened(self) -> None:
        if self._page is None:
            raise ToolError("还没打开哪一页")

    def _spot(self, x: float | None, y: float | None, nowhere: str = "x 和 y 要一起写，没动。") -> shots.Spot:
        """她写的位置（最近那张画面上的千分比）在这一屏的哪里。x、y 都不写是鼠标现在的位置。"""
        self._opened()
        if x is None and y is None and self._mouse is not None:
            return self._mouse
        if x is None or y is None:
            raise ToolError(nowhere)
        if self._frame is None:
            raise ToolError("还没看过现在的画面，不知道点在哪，没动；要先「看一眼」。")
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ToolError("x、y 要写 0 到 1000 之间的数，没动。")
        left, top, w, h = self._frame
        return left + w * x / 1000, top + h * y / 1000

    def _item(self, n: int) -> dict[str, Any]:
        links = self._numbers.links if self._page else []
        if not 1 <= n <= len(links):
            raise ToolError(f"这一页没有第 {n} 个链接（一共 {len(links)} 个）")
        return links[n - 1]

    def _held(self) -> set[int]:
        return {x["control"] for x in self._numbers.links if "control" in x}

    def _order(self) -> list[str | int]:
        """现在哪个号是谁：有一个变了，她手上的编号就对不上了。"""
        return [x.get("url", x.get("control")) for x in self._numbers.links]

    def _press(self, item: dict[str, Any], accept: bool) -> dict[str, Any]:
        self._frame = None
        raw = self._tab.press(item["control"], item["name"], accept)
        return self._load(raw, f"按了「{item['name']}」这个按钮。")

    def more(self) -> dict[str, Any]:
        with locked_step(self._lock):
            if self._page is None:
                raise ToolError("这一页已经读到底了")
            if self._part + 1 >= len(self._parts):
                return self._scrolled(self._tab.scroll())
            self._part += 1
            return self._show()

    def back(self) -> dict[str, Any]:
        with locked_step(self._lock):
            self._tab.back()
            return self._load()

    def image(self, n: int) -> dict[str, Any]:
        with locked_step(self._lock):
            pics = self._numbers.images if self._page else []
            if not 1 <= n <= len(pics):
                raise ToolError(f"这一页没有第 {n} 张图（一共 {len(pics)} 张）")
            return pics[n - 1]

    def act(self, do: Callable[[Any], dict], scratch: bool = False) -> CallToolResult:
        """动手的一下，也是一步：在她正看着的那一页上（先得打开着一页），或者另开一页（不碰她那一页）。
        读出来的这一页和编号不变：动手不换页，她接着按原来的编号点。交回和 B 站、油管同一个样子（common.acted）：
        一句话，链接放在结构化结果的 url 里。"""
        with locked_step(self._lock):
            if scratch:
                with self._tab.scratch() as d:
                    got = do(d)
            else:
                if self._page is None:
                    raise ToolError("还没打开哪一页：要先在 X 上点开一条推（关注也可以打开一个人的主页）再动手")
                with self._tab.driving() as d:
                    got = do(d)
        return acted(got["done"], got.get("url") or "")

    def _goto(self, url: str) -> dict[str, Any]:
        if _bare(url):
            url = "https://" + url
        _check_url(url)
        self._tab.goto(url)
        return self._load()

    def _load(self, raw: dict[str, Any] | None = None, said: str = "") -> dict[str, Any]:
        """raw：已经读回来的这一页，不给就现读。said：这一页是她按了、填了什么以后的，写在正文前面。"""
        raw = self._tab.read() if raw is None else raw
        url = self._landed(raw)
        search = _is_search(url)
        numbers = _Numbers()
        found, posts = _posts(raw)
        text = _tidy(str(raw.get("text", "")))
        notices = x.is_notifications(url)
        if posts and not notices:
            intro = _Part(_tidy(str(found.get("head") or "")))
        else:
            shown = text
            if found is not None and not posts and not (notices and text):  # 通知页可以只有提醒，没有推
                shown = f"{NOT_READY if raw.get('ready') is False else NO_POSTS}\n\n{text}"
            links = _number(numbers.link, _links(raw, search), MAX_LINKS)
            pics = [] if search else _number(numbers.image, _pictures(raw), MAX_IMAGES)
            if found is None and not search:
                links += [numbers.control(item) for item in _controls(raw)]
            intro = _Part(shown, links, pics)
        if said:
            whole = len(split(intro.text, PAGE_CHARS)) == 1 and not posts
            said = _noted(raw, said, text if whole else "")
            intro.text = f"{said}\n\n{intro.text}" if intro.text else said
        parts = _pack(numbers, posts, x.status_id(url), 1, intro)
        check_time()
        self._page = {"title": str(raw.get("title", "")), "url": url, "kind": "search" if search else "page"}
        self._numbers, self._parts, self._part = numbers, parts, 0
        self._lines, self._seen, self._posts = text.splitlines(), {x.key(p) for p in posts}, len(posts)
        self._frame = self._mouse = None
        return self._show()

    def _scrolled(self, raw: dict[str, Any]) -> dict[str, Any]:
        """往下滚了一屏以后读到的：X 上只出没看过的推，通知页的提醒和一般网页按行比、只出新的行和新的链接、图。
        编号接着往下编，在副本上编，没超时才换上。上限（MAX_LINKS、MAX_IMAGES）只数新的：编过号的不占名额，
        前面已经编满了，滚下去以后新出来的照样编得上。什么新的都没有，分清是滚不动了还是滚了没等到。"""
        url = self._landed(raw)
        search = self._page["kind"] == "search"
        numbers = self._numbers.copy()
        _, posts = _posts(raw)
        text = _tidy(str(raw.get("text", "")))
        fresh = [p for p in posts if x.key(p) not in self._seen]
        intro = None
        if not posts or x.is_notifications(url):
            new = _new_lines(self._lines, text.splitlines())
            links = _number(numbers.link, numbers.new_links(_links(raw, search)), MAX_LINKS)
            if not posts and not search and not x.is_x(url):
                had = self._held()
                links += [numbers.control(item) for item in _controls(raw, had)]
            pics = [] if search else _number(numbers.image, numbers.new_images(_pictures(raw)), MAX_IMAGES)
            if new or links or pics:
                intro = _Part(_tidy("\n".join(new)) if new else ONLY_LINKS, links, pics)
        parts = _pack(numbers, fresh, x.status_id(self._page["url"]), self._posts + 1, intro)
        if not parts:
            raise ToolError(NOTHING_NEW if raw.get("moved") else STUCK)
        check_time()
        self._numbers, self._parts, self._part = numbers, self._parts + parts, len(self._parts)
        self._lines = text.splitlines()
        self._seen |= {x.key(p) for p in fresh}
        self._posts += len(fresh)
        self._frame = None
        return self._show()

    def _landed(self, raw: dict[str, Any]) -> str:
        """读到的这一页在哪。跳转、回退都可能落到内网或本机地址：退回去，不读。"""
        url = str(raw.get("url", ""))
        if not _safe(url):
            try:
                self._tab.back()
            except ToolError:
                pass
            raise ToolError(f"这一页跳到了不开的地址，退回去了：{url[:200]}")
        return url

    def snapshot(self) -> dict:
        """当前这一页读出来的样子，能存成 JSON：下一个进程 restore 以后，点链接、往下读、看图都接得上。
        浏览器里是哪个标签页不用存：它只留一个标签页，cdp.py 每次连上都找得到。"""
        return {"page": self._page, "links": self._numbers.links, "images": self._numbers.images,
                "parts": [[p.text, p.links, p.images] for p in self._parts], "part": self._part,
                "lines": self._lines, "seen": sorted(self._seen), "posts": self._posts,
                "frame": self._frame, "mouse": self._mouse}

    def restore(self, data: dict) -> None:
        """装回上一次 snapshot 的。看不懂的（文件被改坏了）当成还没打开过页。"""
        try:
            page = data["page"]
            if page is not None and not all(isinstance(page.get(k), str) for k in ("title", "url", "kind")):
                raise ValueError("page")
            numbers = _Numbers()
            numbers.links = [{"text": str(x["text"]), "url": str(x["url"])} if "url" in x else
                             {"text": str(x["text"]), "control": int(x["control"]), "name": str(x["name"])}
                             for x in data["links"]]
            numbers.images = [{"url": str(x["url"]), "alt": str(x["alt"])} for x in data["images"]]
            numbers._link_at = {x.get("url", x.get("control")): n for n, x in enumerate(numbers.links, 1)}
            numbers._image_at = {x["url"]: n for n, x in enumerate(numbers.images, 1)}
            parts = [_Part(str(text), [int(n) for n in links], [int(n) for n in images])
                     for text, links, images in data["parts"]]
            if any(not 1 <= n <= len(numbers.links) for p in parts for n in p.links) or any(
                    not 1 <= n <= len(numbers.images) for p in parts for n in p.images):
                raise ValueError("编号")
            part = int(data["part"])
            if page is not None and not 0 <= part < len(parts):
                raise ValueError("part")
            lines, seen, posts = [str(x) for x in data["lines"]], {str(x) for x in data["seen"]}, int(data["posts"])
            frame, mouse = (tuple(map(float, data[k])) if data.get(k) else None for k in ("frame", "mouse"))
        except (TypeError, ValueError, KeyError, AttributeError):
            page, numbers, parts, part, lines, seen, posts = None, _Numbers(), [], 0, [], set(), 0
            frame = mouse = None
        self._page, self._numbers, self._parts, self._part = page, numbers, parts, part
        self._lines, self._seen, self._posts = lines, seen, posts
        self._frame, self._mouse = frame, mouse

    def _show(self) -> dict[str, Any]:
        p, part, numbers = self._page, self._parts[self._part], self._numbers
        return {"page": {
            "title": p["title"], "url": p["url"], "kind": p["kind"],
            "text": part.text, "part": self._part + 1, "parts": len(self._parts),
            "links": [{"n": n, "text": numbers.links[n - 1]["text"]} for n in part.links],
            "images": [{"n": n, "alt": numbers.images[n - 1]["alt"]} for n in part.images],
        }}


def _pack(numbers: _Numbers, posts: list[dict], opened: str | None, first: int, intro: _Part | None) -> list[_Part]:
    """X 的推一条条装进段里，从第 first 条起编：再装一条就超了字数、链接数或图数，先收一段。
    一条推本身太长就切开，链接和图跟着第一截。主页介绍或通知页里的其他提醒排在前面。
    没有推时照一般网页切段。"""
    if not posts:
        return [_Part(t, intro.links, intro.images) for t in split(intro.text, PAGE_CHARS)] if intro else []
    blocks = []
    if intro and (intro.text or intro.links or intro.images):
        blocks.append((intro.text or "（通知页上的链接和图）", intro.links, intro.images))
    for k, post in enumerate(posts, first):
        links: list[int] = []
        pics: list[int] = []
        blocks.append((x.block(k, post, opened, _keep(numbers.link, links), _keep(numbers.image, pics)),
                       links, pics))
    parts: list[_Part] = []
    cur = _Part("")
    for text, links, pics in blocks:
        joined = _Part(f"{cur.text}\n\n{text}" if cur.text else text,
                       _merge(cur.links, links), _merge(cur.images, pics))
        if cur.text and (len(joined.text) > PAGE_CHARS or len(joined.links) > MAX_LINKS
                         or len(joined.images) > MAX_IMAGES):
            parts.append(cur)
            joined = _Part(text, list(links), list(pics))
        if len(joined.text) > PAGE_CHARS:
            pieces = split(joined.text, PAGE_CHARS)
            parts.append(_Part(pieces[0], joined.links[:MAX_LINKS], joined.images[:MAX_IMAGES]))
            parts += [_Part(piece) for piece in pieces[1:]]
            cur = _Part("")
            continue
        cur = _Part(joined.text, joined.links[:MAX_LINKS], joined.images[:MAX_IMAGES])
    if cur.text:
        parts.append(cur)
    return parts


def _screens(screens: float) -> float:
    if not 0 < abs(screens) <= MAX_SCREENS:
        raise ToolError(f"滚几屏要写数，往下是正数、往上是负数，最多 {MAX_SCREENS} 屏，没滚。")
    return screens


def _numbers(said: str, *counts: int) -> list[float]:
    """一行里的几个数，夹着的"到""秒"这些字不管；个数不对照实报。"""
    out = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", said)]
    if len(out) not in counts:
        raise ToolError(f"这里要写{'或'.join(map(str, counts))}个数。")
    return out


def _posts(raw: dict[str, Any]) -> tuple[dict | None, list[dict]]:
    """X 上读到的那一份（不在 X 上是 None）和里面的推。"""
    found = raw.get("x") if isinstance(raw.get("x"), dict) else None
    return found, [p for p in (found or {}).get("posts") or [] if isinstance(p, dict)]


def _new_lines(old: list[str], new: list[str]) -> list[str]:
    """往下滚以后新读到的行：和上一次读到的按行比，只要多出来、换掉的那些（虚拟列表把上面的删了也认得出）。"""
    out: list[str] = []
    for tag, _, _, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            out += new[j1:j2]
    return out


def _keep(add, into: list[int]):
    """编号的同时记下这一条推用到了哪些号。"""
    def numbered(*args: str) -> int | None:
        n = add(*args)
        if n and n not in into:
            into.append(n)
        return n
    return numbered


def _merge(a: list[int], b: list[int]) -> list[int]:
    return a + [n for n in b if n not in a]


def _number(add, items, limit: int) -> list[int]:
    """逐个编号，收满 limit 个为止（同一个号只算一次）。"""
    out: list[int] = []
    for item in items:
        if len(out) >= limit:
            break
        n = add(*item)
        if n and n not in out:
            out.append(n)
    return out


def _links(raw: dict, search: bool) -> list[tuple[str, str]]:
    """一般网页上的链接（说明, 地址）。搜索结果的链接是跳转地址，拆出真地址；搜索页自己的导航链接不列。"""
    out = []
    for link in raw.get("links") or []:
        if not isinstance(link, dict):
            continue
        href = str(link.get("url") or "")
        href = _result_url(href) if search else href
        if href:
            out.append((str(link.get("text") or ""), href))
    return out


def _controls(raw: dict, had: set[int] = frozenset()) -> list[dict]:
    """一般网页上能按、能填的，最多 MAX_CONTROLS 个；had 是已经列过的，不再列。"""
    return [c for c in raw.get("controls") or [] if isinstance(c, dict) and isinstance(c.get("k"), int)
            and c["k"] not in had][:MAX_CONTROLS]


def _noted(raw: dict, said: str, shown: str = "") -> str:
    """按完、填完的那几句：做了什么、网页弹的对话框写了什么、页面上新冒出来的字（shown 里已经有的不重复）。"""
    out = [said]
    answered = "点了确定" if raw.get("accepted") else "点了取消；要确认就带 accept 再来一次"
    for words in raw.get("asked") or []:
        out.append(f"网页弹窗写着「{cut(str(words), LINK_CHARS * 2)}」，{answered}。")
    have = {" ".join(line.split()) for line in shown.splitlines()}
    news = [line for line in raw.get("news") or [] if line not in have]
    if news:
        out.append("页面上新冒出来的字：\n" + cut("\n".join(news), NEWS_CHARS))
    return "\n".join(out)


def _pictures(raw: dict) -> list[tuple[str, str]]:
    return [(str(p["url"]), str(p.get("alt") or "")) for p in raw.get("images") or []
            if isinstance(p, dict) and p.get("url")]


def _bare(url: str) -> bool:
    """没写 http(s):// 的网址。urlsplit 会把 example.com:8080/x 里的 example.com 当成 scheme，
    带点、或者冒号后面跟着端口号的不算 scheme；javascript:、file: 这类照样认出来，后面拒绝。"""
    if "://" in url:
        return False
    scheme = urlsplit(url).scheme
    return not scheme or "." in scheme or url[len(scheme) + 1:][:1].isdigit()


def _check_url(url: str) -> None:
    if not _safe(url):
        raise ToolError(f"这个地址不开：{url[:200]}")


def _safe(url: str) -> bool:
    """只开公网上的 http(s)。防火墙也拦内网，这里先挡一道，免得白等超时。"""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        return False
    if host in _PRIVATE_NAMES or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True
    return ip.is_global


def _is_search(url: str) -> bool:
    return urlsplit(url).hostname in ("html.duckduckgo.com", "duckduckgo.com")


def _result_url(href: str) -> str | None:
    """搜索结果的链接是跳转地址（/l/?uddg=真地址），拆出真地址；不是结果的返回 None。"""
    parts = urlsplit(href)
    if parts.hostname not in ("duckduckgo.com", "html.duckduckgo.com"):
        return href
    if parts.path == "/l/":
        target = parse_qs(parts.query).get("uddg", [""])[0]
        return target or None
    return None


def _tidy(text: str) -> str:
    lines = (line.strip() for line in text.splitlines())
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()
