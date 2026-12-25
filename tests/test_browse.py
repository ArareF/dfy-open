"""逛网页（第 12 节）的 browser 插件本身：走进程内 MCP，浏览器换成假的标签页，不出网。
它在会话里怎么用这些工具见 tests/test_tools_external.py。"""

import base64
import json
import subprocess
import sys
import time
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from dfy.plugins import McpPlugins
from plugins import common
from plugins.browser import cdp, controls, pictures, shots, x
from plugins.browser.cdp import PARKED, Chromium
from plugins.browser.keys import key
from plugins.browser.pictures import Store
from plugins.browser.server import MAX_IMAGES, MAX_LINKS, PAGE_CHARS, build_server

PNG = b"\x89PNG\r\n\x1a\n" + b"cat" * 50


def test_unrelated_cdp_events_do_not_extend_the_deadline(monkeypatch):
    now, messages = 0.0, 0

    class Browser(nullcontext):
        def send(self, raw):
            self.id = json.loads(raw)["id"]

        def recv(self, timeout):
            nonlocal now, messages
            now += cdp.CALL_TIMEOUT_SECONDS
            messages += 1
            return json.dumps({"id": self.id}) if messages >= 3 else '{"method": "Other.event"}'

    monkeypatch.setattr(cdp.time, "monotonic", lambda: now)
    monkeypatch.setattr(cdp, "connect", lambda *a, **k: Browser())
    with pytest.raises(ToolError, match="浏览器卡住了"), Chromium()._connected("ws://fixture"):
        pytest.fail("超时后收到的回包不应成功")


def test_cdp_reports_disconnect_while_answering_dialog(monkeypatch):
    class Browser(nullcontext):
        def send(self, raw):
            if "handleJavaScriptDialog" in raw:
                raise OSError("连接关闭")

        def recv(self, timeout):
            return '{"method":"Page.javascriptDialogOpening","params":{"type":"alert"}}'

    monkeypatch.setattr(cdp, "connect", lambda *a, **k: Browser())
    with pytest.raises(ToolError, match="浏览器断开了"), Chromium()._connected("ws://fixture"):
        pytest.fail("浏览器已经断开")


def test_picture_fetch_wraps_network_errors(monkeypatch):
    def unavailable(request):
        raise httpx.ReadError("测试读失败", request=request)

    client_type = httpx.Client
    monkeypatch.setattr(pictures.httpx, "Client",
                        lambda **kw: client_type(transport=httpx.MockTransport(unavailable), **kw))
    with pytest.raises(ToolError, match="ReadError"):
        pictures.http_fetch(lambda _: True)("https://example.test/image.png")


def test_picture_fetch_checks_deadline_between_chunks(monkeypatch):
    now = 0.0

    class Image(httpx.SyncByteStream):
        def __iter__(self):
            nonlocal now
            yield PNG
            now += pictures.FETCH_TIMEOUT_SECONDS + 1
            yield PNG

    client_type = httpx.Client
    transport = httpx.MockTransport(lambda r: httpx.Response(200, stream=Image()))
    monkeypatch.setattr(pictures.httpx, "Client", lambda **kw: client_type(transport=transport, **kw))
    monkeypatch.setattr(time, "monotonic", lambda: now)
    with pytest.raises(ToolError, match="超时"):
        pictures.http_fetch(lambda _: True)("https://example.test/image.png")


def test_picture_cache_does_not_trim_in_progress_files(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.cache.mkdir()
    pending = store.cache / "image.1.partial"
    pending.write_bytes(PNG)
    monkeypatch.setattr(pictures, "CACHE_KEEP", 0)
    store.put(PNG)
    assert pending.exists()

FISH = "https://example.test/fish"
DEEP = "https://example.test/deep"
PAGES = {
    FISH: {"title": "深海鱼为什么长得丑", "text": "压力和黑暗。\n" + "省能量。" * 600,
           "links": [{"text": "更多深海", "url": DEEP}, {"text": "内网", "url": "http://10.0.0.1/"},
                     {"text": "本机", "url": "file:///etc/passwd"}]},
    DEEP: {"title": "深海", "text": "很深。", "links": []},
}


class FakeTab:
    def __init__(self):
        self.history: list[str] = []

    def goto(self, url: str) -> None:
        self.history.append(url)

    def back(self) -> None:
        if len(self.history) < 2:
            raise ToolError("已经退到头了")
        self.history.pop()

    def read(self) -> dict:
        url = self.history[-1]
        if urlsplit(url).hostname == "html.duckduckgo.com":
            q = parse_qs(urlsplit(url).query)["q"][0]
            jump = "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.test%2Ffish&rut="
            return {"title": f"{q} at DuckDuckGo", "url": url, "text": "深海鱼为什么长得丑\nexample.test/fish",
                    "links": [{"text": "深海鱼为什么长得丑", "url": jump + "a"},
                              {"text": "example.test/fish", "url": jump + "b"},  # 同一条结果的网址链接
                              {"text": "DuckDuckGo", "url": "https://html.duckduckgo.com/html/"}]}
        return {"url": url} | PAGES[url]

    def scroll(self) -> dict:
        return self.read() | {"moved": False}  # 这些页都不长：滚不动


def browser_plugins(tab=None) -> McpPlugins:
    return McpPlugins({"browser": build_server(tab or FakeTab())})


def page(result: dict) -> dict:
    assert not result["is_error"], result["text"]
    return result["structured"]["page"]


def test_browser_plugin_searches_follows_reads_on_and_goes_back():
    p = browser_plugins()
    s = page(p.call("browser", "search", {"query": "深海鱼 为什么丑"}))
    assert s["kind"] == "search"
    assert s["links"] == [{"n": 1, "text": "深海鱼为什么长得丑"}]  # 跳转地址拆开、去重，搜索页自己的链接不列

    f = page(p.call("browser", "follow", {"n": 1}))
    assert (f["url"], f["kind"], f["part"], f["parts"]) == (FISH, "page", 1, 2)
    assert len(f["text"]) <= PAGE_CHARS
    assert [x["text"] for x in f["links"]] == ["更多深海"]  # 内网和本机文件不列
    assert page(p.call("browser", "more", {}))["part"] == 2
    r = p.call("browser", "more", {})
    assert r["is_error"] and "读到底" in r["text"]

    assert page(p.call("browser", "back", {}))["kind"] == "search"
    r = p.call("browser", "follow", {"n": 5})
    assert r["is_error"] and "没有第 5 个链接" in r["text"]


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://127.0.0.1:9223/json", "http://10.250.0.2/",
                                 "http://localhost/", "http://studio:8768/mcp", "javascript:alert(1)"])
def test_browser_plugin_refuses_local_and_odd_addresses(url):
    tab = FakeTab()
    r = browser_plugins(tab).call("browser", "open", {"url": url})
    assert r["is_error"] and "不开" in r["text"]
    assert tab.history == []


# ---- X：一页按推分段，每段带自己的链接和图 ----

def post(i: int, user: str = "neko", **more) -> dict:
    return {"url": f"https://x.com/{user}/status/{i}", "time": "2026-11-20T01:31:00.000Z",
            "user": f"{user}\n@{user}\n·\n2時間", "author": f"https://x.com/{user}",
            "text": f"第 {i} 条的字。" + "喵" * 150, "context": "", "cut": False, "quote": None,
            "links": [], "card": None, "photos": [], "posters": []} | more


TIMELINE = "https://x.com/home"
PROFILE = "https://x.com/neko"
STATUS = "https://x.com/neko/status/2"
GONE = "https://x.com/nobody"
X_PAGES = {
    TIMELINE: {"posts": [post(i, ("neko", "inu")[i % 2]) for i in range(1, 13)], "head": ""},
    PROFILE: {"posts": [post(1, photos=[{"url": "https://pbs.twimg.com/media/A?format=jpg&name=small", "alt": "画像"}],
                             posters=[{"url": "https://pbs.twimg.com/ext_tw_video_thumb/1/pu/img/v.jpg"}]),
                        post(3)], "head": "ねこ\n@neko\n猫です"},
    STATUS: {"posts": [post(1), post(2), post(3, "inu")], "head": ""},
    GONE: {"posts": [], "head": ""},
}


class XTab(FakeTab):
    """X 的页：一般网页那一份只读得到第一个 article（第一条推），推在 x 那一项里。"""

    def read(self) -> dict:
        url = self.history[-1]
        if not x.is_x(url):
            return super().read()
        found = X_PAGES.get(url) or {"posts": [post(int(x.status_id(url) or 0))], "head": ""}
        text = found["posts"][0]["text"] if found["posts"] else "このアカウントは存在しません"
        return {"title": "X", "url": url, "text": text, "images": [],
                "links": [{"text": "ホーム", "url": TIMELINE}], "x": found}


def x_plugins(tab=None, fetch=None, tmp_path=None) -> McpPlugins:
    store = Store(tmp_path / "pc") if tmp_path else None
    return McpPlugins({"browser": build_server(tab or XTab(), store, fetch)})


def read_through(p: McpPlugins, first: dict) -> list[dict]:
    parts = [first]
    while parts[-1]["part"] < parts[-1]["parts"]:
        parts.append(page(p.call("browser", "more", {})))
    return parts


def test_timeline_reads_every_post_and_numbers_carry_on_across_parts():
    tab = XTab()
    p = x_plugins(tab)
    parts = read_through(p, page(p.call("browser", "open", {"url": TIMELINE})))
    assert len(parts) >= 2 and all(len(s["text"]) <= PAGE_CHARS for s in parts)
    text = "\n".join(s["text"] for s in parts)
    assert [k for k in range(1, 13) if f"【第 {k} 条】" in text] == list(range(1, 13))  # 每条推都读到
    assert "ホーム" not in str(parts)  # X 的页只列推里的链接

    # 全页统一编号：每段只列自己的链接，号接着往下编；同一个作者的主页还是那一个号
    seen = {}
    for s in parts:
        for link in s["links"]:
            assert seen.setdefault(link["n"], link["text"]) == link["text"]
    assert sorted(seen) == list(range(1, len(seen) + 1))
    assert [n for n, t in seen.items() if t == "@inu 的主页"] == [2]  # 第 1 条是 @inu 的
    assert any(link["n"] == 2 for link in parts[-1]["links"])
    last = next(n for n, t in seen.items() if t == "第 12 条推（@neko）")
    assert last not in [link["n"] for link in parts[0]["links"]]
    page(p.call("browser", "follow", {"n": last}))
    assert tab.history[-1] == "https://x.com/neko/status/12"


def test_status_page_marks_the_opened_post_and_profile_head_comes_first(tmp_path):
    p = x_plugins()
    s = page(p.call("browser", "open", {"url": STATUS}))
    assert "【第 2 条·打开的这条】neko（@neko）" in s["text"]
    assert s["text"].count("打开的这条") == 1

    fetched = []
    p = x_plugins(fetch=lambda url: fetched.append(url) or PNG, tmp_path=tmp_path)
    s = page(p.call("browser", "open", {"url": PROFILE}))
    assert s["text"].startswith("ねこ\n@neko\n猫です\n\n【第 1 条】")  # 主页上面那一块排在最前面
    assert "（图 1；视频，看得到封面：图 2）" in s["text"]
    assert s["images"] == [{"n": 1, "alt": "第 1 条推的图（画像）"}, {"n": 2, "alt": "第 1 条推的视频封面"}]
    assert not p.call("browser", "look_image", {"n": 1})["is_error"]
    assert fetched == ["https://pbs.twimg.com/media/A?format=jpg&name=large"]  # 细看的是大图


def test_x_page_without_posts_says_so():
    s = page(x_plugins().call("browser", "open", {"url": GONE}))
    assert s["text"] == "（这一页上没有推）\n\nこのアカウントは存在しません"
    assert s["links"] == [{"n": 1, "text": "ホーム"}]  # 没有推就照一般网页读


# ---- 连浏览器那一层（cdp.py）：不在读的时候把空白页换到前面 ----

class FakeBrowser:
    """假的调试端口：只记有哪些标签页、哪一个在前面。新开的排在最前，和真的一样。"""

    def __init__(self, *urls: str):
        self.tabs = [{"id": f"t{i}", "type": "page", "url": u, "webSocketDebuggerUrl": f"ws://t{i}"}
                     for i, u in enumerate(urls)]
        self.front = self.tabs[0]["id"] if self.tabs else None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, query = request.url.path, unquote(request.url.query.decode())
        if path == "/json/list":
            return httpx.Response(200, json=self.tabs)
        if path == "/json/new":
            tab = {"id": f"t{len(self.tabs)}n", "type": "page", "url": query, "webSocketDebuggerUrl": "ws://new"}
            self.tabs.insert(0, tab)
            self.front = tab["id"]
            return httpx.Response(200, json=tab)
        kind, tab_id = path.removeprefix("/json/").split("/")
        if kind == "close":
            self.tabs = [t for t in self.tabs if t["id"] != tab_id]
        else:
            self.front = tab_id
        return httpx.Response(200, text="ok")

    def urls(self) -> list[str]:
        return sorted(t["url"] for t in self.tabs)


def chromium(browser: FakeBrowser) -> Chromium:
    c = Chromium("http://browser.test")
    c._http = httpx.Client(transport=httpx.MockTransport(browser))
    return c


def test_page_is_in_front_only_while_a_step_runs():
    browser = FakeBrowser("https://example.test/map", "https://example.test/popup")
    c = chromium(browser)

    assert c._target() == "ws://t0"
    assert browser.front == "t0"
    assert browser.urls() == [PARKED, "https://example.test/map"]  # 弹出来的那页关了，空白页留着

    c._step_aside()
    assert next(t["url"] for t in browser.tabs if t["id"] == browser.front) == PARKED

    assert c._target() == "ws://t0"  # 下一步：还是它那一页，换回前面，不再多开
    assert browser.front == "t0" and len(browser.tabs) == 2


def test_restarted_plugin_does_not_take_the_blank_page_for_its_own():
    browser = FakeBrowser(PARKED, "https://example.test/map")  # 空白页排在前面

    assert chromium(browser)._target() == "ws://t1"
    assert browser.urls() == [PARKED, "https://example.test/map"]


# ---- 一次连接里做的事（cdp._read）：读之前等推显示出来 ----

class FakeCdp:
    """假的一次连接（cdp 里的 send）：按跑的是哪段脚本作答。ready、where 是 READY_JS、_WHERE_JS 依次交回的值，
    用完了一直交回最后一个。滚轮事件记在 wheels 里。"""

    def __init__(self, page: dict, ready=(True,), thrown: str = "", where=({"top": 0, "sig": "a"},)):
        self.page = page
        self.ready = list(ready)
        self.where = list(where)
        self.thrown = thrown
        self.calls: list[str] = []
        self.wheels: list[dict] = []

    def __call__(self, method: str, params: dict) -> dict:
        self.calls.append(method)
        if method == "Input.dispatchMouseEvent":
            self.calls[-1] = "wheel"
            self.wheels.append(params)
            return {}
        assert method == "Runtime.evaluate" and params["returnByValue"]
        expr = params["expression"]
        if expr == x.READY_JS:
            self.calls[-1] = "ready"
            value = self.ready.pop(0) if len(self.ready) > 1 else self.ready[0]
            return {"result": {"type": "boolean", "value": value}}
        if expr == cdp._WHERE_JS:
            self.calls[-1] = "where"
            value = self.where.pop(0) if len(self.where) > 1 else self.where[0]
            return {"result": {"type": "object", "value": {"w": 1000, "h": 800} | value}}
        assert expr in (cdp._PAGE_JS, cdp._SCROLLED_JS), expr
        self.calls[-1] = "read" if expr == cdp._PAGE_JS else "read ahead"
        if self.thrown:
            return {"result": {"type": "object"}, "exceptionDetails": {"text": self.thrown}}
        return {"result": {"type": "object", "value": dict(self.page)}}


X_HOME = {"title": "ホーム / X", "url": "https://x.com/home", "text": "", "links": [], "images": [],
          "x": {"posts": [], "head": ""}}


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(cdp, "POLL_SECONDS", 0)


def test_reading_waits_for_the_posts_to_show(quick):
    send = FakeCdp(X_HOME, ready=(False, False, True))
    assert cdp._read(send) == X_HOME  # 等到了：照常读，不多写什么
    assert send.calls == ["ready", "ready", "ready", "read"]
    # 读一般网页的那段脚本原样不动，在 X 上另交回 x；往下滚以后读的那次，X 的推照同一段脚本读
    assert cdp._READ_JS in cdp._PAGE_JS and x.READ_JS in cdp._PAGE_JS and x.READ_JS in cdp._SCROLLED_JS
    # 两次读只差一处：往下滚以后的那次，链接和图先取没滚过去的
    assert cdp._READ_JS.replace("(false)", "(true)") in cdp._SCROLLED_JS and cdp._READ_JS.endswith("(false)")


def test_posts_that_never_show_are_read_anyway_and_said_so(quick, monkeypatch):
    monkeypatch.setattr(cdp, "READY_SECONDS", 0.05)
    send = FakeCdp(X_HOME, ready=(False,))
    got = cdp._read(send)
    assert got["ready"] is False and send.calls[-1] == "read" and send.calls.count("read") == 1
    # 插件照读，写明推还没显示出来
    tab = FakeTab()
    tab.read = lambda: got
    shown = page(browser_plugins(tab).call("browser", "open", {"url": "https://x.com/home"}))
    assert shown["text"].startswith("（推还没显示出来")

    with pytest.raises(ToolError, match="读不出来"):
        cdp._read(FakeCdp(X_HOME, thrown="Uncaught TypeError"))


# ---- 往下读到底时往下滚一屏（所有站） ----

def test_scrolling_sends_a_real_wheel_and_waits_for_the_page_to_settle(quick):
    # 滚一屏：页面变了（b），又停下来了（还是 b），再读一遍
    send = FakeCdp(X_HOME, where=({"top": 0, "sig": "a"}, {"top": 720, "sig": "b"}, {"top": 720, "sig": "b"}))
    got = cdp._scroll(send)
    assert send.calls == ["where", "wheel", "where", "where", "ready", "read ahead"]
    assert send.wheels == [{"type": "mouseWheel", "x": 500, "y": 400, "deltaX": 0, "deltaY": 720}]
    assert got["moved"] is True and got["url"] == X_HOME["url"]


def test_scrolling_that_brings_nothing_waits_its_time_and_reads_anyway(quick, monkeypatch):
    monkeypatch.setattr(cdp, "SCROLL_WAIT_SECONDS", 0.05)
    send = FakeCdp(X_HOME)  # 一直是 a：滚不动、也没有新的
    got = cdp._scroll(send)
    assert got["moved"] is False and send.calls[-1] == "read ahead" and send.calls.count("wheel") == 1


class ScrollTab(XTab):
    """往下滚一屏读到的依次是 after 里的样子；delay 秒以后才交回（慢的那一次）。"""

    def __init__(self, *after: dict, delay: float = 0):
        super().__init__()
        self.after = list(after)
        self.delay = delay

    def scroll(self) -> dict:
        if self.delay:
            time.sleep(self.delay)
            self.delay = 0
        return {"title": "X", "url": self.history[-1], "images": [], "links": []} | self.after.pop(0)


def test_timeline_scrolls_on_and_shows_only_posts_not_seen_yet():
    later = [post(i, ("neko", "inu")[i % 2]) for i in range(8, 13)] + [post(20), post(21, "tori")]
    tab = ScrollTab({"text": "", "x": {"posts": later, "head": ""}, "moved": True},
                    {"text": "", "x": {"posts": later, "head": ""}, "moved": False})
    p = x_plugins(tab)
    parts = read_through(p, page(p.call("browser", "open", {"url": TIMELINE})))
    numbered = max(link["n"] for s in parts for link in s["links"])

    s = page(p.call("browser", "more", {}))  # 读到底了：往下滚一屏
    assert (s["part"], s["parts"]) == (len(parts) + 1, len(parts) + 1)
    assert s["text"].startswith("【第 13 条】neko（@neko）") and "第 20 条的字" in s["text"]
    assert "【第 14 条】tori（@tori）" in s["text"] and "第 8 条的字" not in s["text"]
    links = {link["text"]: link["n"] for link in s["links"]}
    assert links["第 13 条推（@neko）"] == numbered + 1  # 接着编
    assert links["@neko 的主页"] < numbered  # 看过的作者还是原来那个号
    r = p.call("browser", "more", {})  # 再滚：没有新的推，也滚不动了
    assert r["is_error"] and "滚不动" in r["text"]
    page(p.call("browser", "follow", {"n": numbered + 1}))
    assert tab.history[-1] == "https://x.com/neko/status/20"


def test_x_notifications_keep_non_post_items_when_mixed_and_scrolled():
    url = "https://x.com/notifications/mentions?from=home"
    first = {"text": "小明关注了你", "links": [{"text": "小明", "url": "https://x.com/ming"}],
             "images": [{"url": "https://example.test/a.jpg", "alt": "提醒配图"}],
             "x": {"posts": [post(1, photos=[{"url": "https://example.test/b.jpg"}])]}}
    later = first | {"text": "小明关注了你\n小林点赞了", "moved": True}
    both = {"text": "小林点赞了\n小田关注了你", "x": {"posts": [post(1), post(2)]}, "moved": True}
    tab = ScrollTab(later, both, both)
    tab.read = lambda: first | {"url": tab.history[-1]}
    view = build_server(tab).kept
    s = view.open(url)["page"]
    assert "小明关注了你" in s["text"] and "第 1 条的字" in s["text"]
    assert {v["text"] for v in s["links"]} >= {"小明", "第 1 条推（@neko）"}
    assert len(s["images"]) == 2
    restored = build_server(tab).kept
    restored.restore(view.snapshot())
    assert restored.more()["page"]["text"] == "小林点赞了"
    fresh = restored.more()["page"]
    assert "小田关注了你" in fresh["text"] and "第 2 条的字" in fresh["text"]
    assert "小林点赞了" not in fresh["text"] and "第 1 条的字" not in fresh["text"]
    with pytest.raises(ToolError, match="没等到新的"):
        restored.more()
    n = next(v["n"] for v in s["links"] if v["text"] == "小明")
    restored.follow(n)
    assert tab.history[-1] == "https://x.com/ming"


GENERAL = "https://example.test/feed"
PAGES[GENERAL] = {"title": "动态", "text": "第一段\n回复\n第二段\n回复",
                  "links": [{"text": "更多", "url": "https://example.test/a"}],
                  "images": [{"url": "https://example.test/1.png", "alt": "一"}]}
PAGES["https://example.test/c"] = {"title": "再下一页", "text": "到了。", "links": []}


def test_general_page_scrolls_on_and_shows_only_new_lines_links_and_pictures():
    tab = ScrollTab(
        # 虚拟列表：上面的删了，下面多了
        {"text": "第二段\n回复\n第三段\n回复\n第四段", "moved": True,
         "links": [{"text": "更多", "url": "https://example.test/a"}, {"text": "下一页", "url": "https://example.test/b"}],
         "images": [{"url": "https://example.test/1.png", "alt": "一"}, {"url": "https://example.test/2.png", "alt": "二"}]},
        # 字没多，多了一个链接
        {"text": "第三段\n回复\n第四段", "moved": True,
         "links": [{"text": "再下一页", "url": "https://example.test/c"}]},
        # 滚了，没等到新的
        {"text": "第三段\n回复\n第四段", "moved": True, "links": [{"text": "再下一页", "url": "https://example.test/c"}]},
        # 滚不动了
        {"text": "第三段\n回复\n第四段", "moved": False},
    )
    p = x_plugins(tab)
    first = page(p.call("browser", "open", {"url": GENERAL}))
    assert (first["parts"], first["links"], first["images"]) == (1, [{"n": 1, "text": "更多"}], [{"n": 1, "alt": "一"}])

    s = page(p.call("browser", "more", {}))
    assert (s["text"], s["part"], s["parts"]) == ("第三段\n回复\n第四段", 2, 2)
    assert s["links"] == [{"n": 2, "text": "下一页"}] and s["images"] == [{"n": 2, "alt": "二"}]

    s = page(p.call("browser", "more", {}))
    assert s["text"].startswith("（往下滚了一屏，字没有多") and s["links"] == [{"n": 3, "text": "再下一页"}]

    r = p.call("browser", "more", {})
    assert r["is_error"] and "没等到新的" in r["text"]
    r = p.call("browser", "more", {})
    assert r["is_error"] and "读到底" in r["text"] and "滚不动" in r["text"]
    assert page(p.call("browser", "follow", {"n": 3}))["url"] == "https://example.test/c"


def _long(links, pics, lines) -> dict:
    """一般网页上读到的一份：第 links 个链接、第 pics 张图、lines 行字（地址各不相同）。"""
    return {"text": "\n".join(f"第{i}行" for i in lines),
            "links": [{"text": f"链接{i}", "url": f"https://example.test/l{i}"} for i in links],
            "images": [{"url": f"https://example.test/p{i}.jpg", "alt": f"图{i}"} for i in pics]}


def test_scrolling_numbers_new_links_and_pictures_even_after_a_full_page():
    """往下滚以后的上限只数新的：前面已经编满 MAX_LINKS 个链接、MAX_IMAGES 张图（交回的比上限多），滚下去以后
    没编过号的链接和图照样编上号，接着往下编；编过号的不再占名额。新出来的超过上限，也只编到上限。"""
    first = _long(range(MAX_LINKS + 10), range(MAX_IMAGES), range(10))
    PAGES["https://example.test/long"] = {"title": "长页"} | first
    PAGES[f"https://example.test/l{MAX_LINKS + 19}"] = {"title": "点开的", "text": "到了。", "links": []}
    tab = ScrollTab(_long(range(MAX_LINKS + 20), range(MAX_IMAGES + 3), range(20)) | {"moved": True},
                    _long(range(4 * MAX_LINKS), range(MAX_IMAGES + 3), range(30)) | {"moved": True})
    p = x_plugins(tab)
    opened = page(p.call("browser", "open", {"url": "https://example.test/long"}))
    assert (len(opened["links"]), len(opened["images"])) == (MAX_LINKS, MAX_IMAGES)
    s = page(p.call("browser", "more", {}))
    assert s["text"].startswith("第10行")
    assert [link["n"] for link in s["links"]] == list(range(MAX_LINKS + 1, MAX_LINKS + 21))
    assert [link["text"] for link in s["links"]] == [f"链接{i}" for i in range(MAX_LINKS, MAX_LINKS + 20)]
    assert [pic["n"] for pic in s["images"]] == [MAX_IMAGES + 1, MAX_IMAGES + 2, MAX_IMAGES + 3]
    s = page(p.call("browser", "more", {}))  # 再滚：新的有 2 * MAX_LINKS 个，只编到上限
    assert [link["n"] for link in s["links"]] == list(range(MAX_LINKS + 21, 2 * MAX_LINKS + 21)) and s["images"] == []
    assert page(p.call("browser", "follow", {"n": MAX_LINKS + 20}))["url"] == f"https://example.test/l{MAX_LINKS + 19}"


def test_scroll_over_the_time_limit_leaves_the_page_unchanged(monkeypatch):
    monkeypatch.setattr(common, "CALL_SECONDS", 0.2)
    new = {"text": "第一段\n回复\n第二段\n回复\n第三段", "moved": True,
           "links": [{"text": "下一页", "url": "https://example.test/b"}]}
    tab = ScrollTab(new, dict(new), delay=0.3)
    p = x_plugins(tab)
    page(p.call("browser", "open", {"url": GENERAL}))
    slow = p.call("browser", "more", {})
    assert slow["is_error"] and "太久" in slow["text"]
    s = page(p.call("browser", "more", {}))  # 编号没被超时的那一步占掉
    assert (s["text"], s["part"], s["links"]) == ("第三段", 2, [{"n": 2, "text": "下一页"}])


# ---- 动手（cdp.Driver）：真的鼠标、按行打字、传图 ----

class FakeSend:
    """假的一次连接：记下发了什么。Runtime.evaluate 按 answers（脚本 → 值）作答，没有的交回 None；
    DOM.querySelector 只认 nodes 里的选择器。"""

    def __init__(self, answers: dict | None = None, nodes: tuple = ()):
        self.answers = answers or {}
        self.nodes = nodes
        self.sent: list[tuple[str, dict]] = []

    def __call__(self, method: str, params: dict) -> dict:
        self.sent.append((method, params))
        if method == "Runtime.evaluate":
            return {"result": {"value": self.answers.get(params["expression"])}}
        if method == "DOM.getDocument":
            return {"root": {"nodeId": 1}}
        if method == "DOM.querySelector":
            return {"nodeId": 7 if params["selector"] in self.nodes else 0}
        return {}

    def mouse(self) -> list[dict]:
        return [p for m, p in self.sent if m == "Input.dispatchMouseEvent"]


def test_click_waits_for_a_menu_item_to_unfold(quick):
    """菜单刚打开时高度是 0，里面那一项的位置上还是垫在底下的那层：等它露出来再点，只点一次。"""
    spot = cdp._spot_js("#go")
    looks = iter([{"x": 5, "y": 6, "cover": "div"}, {"x": 5, "y": 6, "cover": "div"}, {"x": 7, "y": 8, "cover": None}])

    class Unfolding(FakeSend):
        def __call__(self, method, params):
            if params.get("expression") == spot:
                self.answers[spot] = next(looks)
            return super().__call__(method, params)

    send = Unfolding()
    cdp.Driver(send).click("#go")
    assert [(m["type"], m["x"], m["y"]) for m in send.mouse()] == [
        ("mouseMoved", 7, 8), ("mousePressed", 7, 8), ("mouseReleased", 7, 8)]


def test_click_scrolls_to_the_middle_checks_nothing_covers_it_then_clicks_for_real(monkeypatch):
    spot = cdp._spot_js("#go")
    assert "scrollIntoView({block: 'center'" in spot and "elementFromPoint" in spot
    send = FakeSend({spot: {"x": 300.5, "y": 200, "cover": None}})
    cdp.Driver(send).click("#go")
    assert [(m["type"], m["x"], m["y"]) for m in send.mouse()] == [
        ("mouseMoved", 300.5, 200), ("mousePressed", 300.5, 200), ("mouseReleased", 300.5, 200)]
    assert send.mouse()[1]["button"] == "left" and send.mouse()[1]["clickCount"] == 1

    # 一直被挡住：照实说挡在上面的是什么，不点
    monkeypatch.setattr(cdp, "COVER_WAIT_SECONDS", 0)
    send = FakeSend({spot: {"x": 1, "y": 1, "cover": "Cookie の設定"}})
    with pytest.raises(ToolError, match="挡住.*Cookie の設定"):
        cdp.Driver(send).click("#go")
    assert send.mouse() == []
    with pytest.raises(ToolError, match="找不到"):
        cdp.Driver(FakeSend()).click("#go")


def test_typing_inserts_line_by_line_with_enter_between_and_keys_are_real_presses():
    send = FakeSend()
    d = cdp.Driver(send)
    d.type("第一行\n\n第三行")
    d.key("Escape")
    assert [(m, p.get("type"), p.get("key") or p.get("text")) for m, p in send.sent] == [
        ("Input.insertText", None, "第一行"),
        ("Input.dispatchKeyEvent", "keyDown", "Enter"), ("Input.dispatchKeyEvent", "keyUp", "Enter"),
        ("Input.dispatchKeyEvent", "keyDown", "Enter"), ("Input.dispatchKeyEvent", "keyUp", "Enter"),
        ("Input.insertText", None, "第三行"),
        ("Input.dispatchKeyEvent", "rawKeyDown", "Escape"), ("Input.dispatchKeyEvent", "keyUp", "Escape")]
    assert send.sent[1][1]["text"] == "\r"  # 回车要带字才换得了行
    with pytest.raises(ToolError, match="不认得"):
        d.key("F13")
    # 等一个条件：可以给脚本，也可以给一个函数
    answers = iter([False, False, True])
    assert d.poll(lambda: next(answers), 5) is True
    assert d.poll(lambda: False, 0) is False


def test_upload_hands_the_file_to_the_file_input():
    send = FakeSend(nodes=('input[type="file"]',))
    cdp.Driver(send).upload('input[type="file"]', Path("pictures") / "a.png")
    assert send.sent[-1] == ("DOM.setFileInputFiles", {"files": [str(Path("pictures") / "a.png")], "nodeId": 7})
    with pytest.raises(ToolError, match="找不到"):
        cdp.Driver(FakeSend()).upload("#nope", "a.png")


# ---- 一般网页上按、填、看一眼 ----

MARKET = "https://example.test/market"
SHOT = b"\xff\xd8\xff shot"
QQ = {"k": 0, "kind": "fill", "label": "你的 QQ 号", "hint": "例如 123456789", "value": ""}
CODE = {"k": 1, "kind": "press", "label": "获取登录验证码"}
OPEN = {"k": 2, "kind": "press", "label": "确认开多"}


class FormTab(FakeTab):
    """一页有框有按钮的：按、填以后读到的依次是 after 里的样子。did 记下按了、填了什么。"""

    def __init__(self, *after: dict):
        super().__init__()
        self.after = list(after)
        self.did: list[tuple] = []

    def read(self) -> dict:
        return {"title": "鱼市", "url": self.history[-1], "text": "登录", "images": [],
                "links": [{"text": "更多深海", "url": DEEP}], "controls": [QQ, CODE]}

    def press(self, k, name, accept=False):
        self.did.append(("press", k, name, accept))
        return self.read() | {"news": [], "asked": [], "accepted": accept} | self.after.pop(0)

    def fill(self, k, name, text, enter=False, accept=False):
        self.did.append(("fill", k, name, text, enter))
        return self.read() | {"news": [], "asked": [], "accepted": accept, "value": text} | self.after.pop(0)

    def glance(self, mouse=None, area=shots.WHOLE):
        self.did.append(("glance", mouse, area))
        return self.read() | {"text": "现在的样子"}, SHOT

    def hand(self, steps, accept=False, mouse=None):
        self.did += steps
        after = self.after.pop(0) if self.after else {}
        if isinstance(after, Exception):
            raise after
        for step in steps:
            mouse = {"point": step[1], "wheel": step[1], "drag": step[-1]}.get(step[0], mouse)
        return self.read() | {"news": [], "asked": [], "accepted": accept, "shot": SHOT, "mouse": mouse, "names": [],
                              "did": len(steps), "stopped": ""} | after


def test_buttons_and_fields_share_the_numbers_with_links():
    tab = FormTab({"text": "发送：网页登录 G2T6CB", "news": ["发送：网页登录 G2T6CB", "闪了一下"]}, {})
    p = browser_plugins(tab)
    first = page(p.call("browser", "open", {"url": MARKET}))
    assert [(x["n"], x["text"]) for x in first["links"]] == [
        (1, "更多深海"), (2, "[输入框] 你的 QQ 号（例如 123456789）"), (3, "[按钮] 获取登录验证码")]

    # 按：交回变过以后的那一页；新冒出来的字里，这一页正文已经有的不重复
    after = page(p.call("browser", "press", {"n": 3}))
    assert tab.did == [("press", 1, "获取登录验证码", False)]
    assert after["text"] == "按了「获取登录验证码」这个按钮。\n页面上新冒出来的字：\n闪了一下\n\n发送：网页登录 G2T6CB"
    # 「点开」编号落在按钮上就是按；「按」编号落在链接上就是点开
    page(p.call("browser", "follow", {"n": 3}))
    assert tab.did[-1] == ("press", 1, "获取登录验证码", False)
    assert page(p.call("browser", "press", {"n": 1}))["url"] == DEEP
    assert "没有第 9 个" in p.call("browser", "press", {"n": 9})["text"]


def test_a_dialog_is_dismissed_and_told_until_she_says_accept():
    asked = {"asked": ["确认全平当前库存喵？"]}
    tab = FormTab(asked, asked)
    p = browser_plugins(tab)
    page(p.call("browser", "open", {"url": MARKET}))
    assert "网页弹窗写着「确认全平当前库存喵？」，点了取消；要确认就带 accept 再来一次。" in page(
        p.call("browser", "press", {"n": 3}))["text"]
    assert "「确认全平当前库存喵？」，点了确定。" in page(p.call("browser", "press", {"n": 3, "accept": True}))["text"]
    assert [d[3] for d in tab.did] == [False, True]
    assert cdp._dialog_answer({"params": {"type": "confirm"}}, True) is True


def test_filling_says_one_line_unless_the_page_changed():
    tab = FormTab({"news": ["名义 5,000"]}, {"controls": [QQ, CODE, OPEN]}, {})
    p = browser_plugins(tab)
    page(p.call("browser", "open", {"url": MARKET}))
    r = p.call("browser", "fill", {"n": 2, "text": "12345"})
    assert not r["is_error"] and "page" not in (r["structured"] or {})
    assert r["text"] == "「你的 QQ 号」这个框里现在写着「12345」。\n页面上新冒出来的字：\n名义 5,000"
    # 多出一个能按的，或者按了回车：交回现在的这一页
    assert page(p.call("browser", "fill", {"n": 2, "text": "1"}))["links"][-1]["text"] == "[按钮] 确认开多"
    assert "也按了回车" in page(p.call("browser", "fill", {"n": 2, "text": "1", "enter": True}))["text"]
    assert "是链接，填不了" in p.call("browser", "fill", {"n": 1, "text": "1"})["text"]


def test_a_glance_reads_the_page_again_with_its_picture():
    p = browser_plugins(FormTab())
    assert "还没打开哪一页" in p.call("browser", "glance", {})["text"]
    page(p.call("browser", "open", {"url": MARKET}))
    r = p.call("browser", "glance", {})
    assert page(r)["text"] == "现在的样子" and len(r["images"]) == 1
    assert r["structured"]["frames"] == [{"alt": "《鱼市》的截图"}]


def looking(*after) -> tuple[FormTab, McpPlugins]:
    """打开了那一页、看过一眼。"""
    tab = FormTab(*after)
    p = browser_plugins(tab)
    page(p.call("browser", "open", {"url": MARKET}))
    page(p.call("browser", "glance", {}))
    return tab, p


def test_positions_are_read_off_the_last_picture_she_saw():
    tab, p = looking({"names": ["放大"]})
    r = p.call("browser", "point", {"x": 250, "y": 500})
    assert not r["is_error"] and r["text"].strip() == "在画面上点了一下，那里写着「放大」。" and len(r["images"]) == 1
    assert "page" not in r["structured"]  # 页面没大变：一句话和新的画面
    assert tab.did[-1] == ("point", (0.25, 0.5), "单击")
    # 放大一块再点：照放大的那张算；鼠标在哪画在画面上
    page(p.call("browser", "glance", {"x": 500, "y": 500}))
    assert tab.did[-1] == ("glance", (0.25, 0.5), shots.around((0.5, 0.5)))
    p.call("browser", "point", {"x": 1000, "y": 0, "how": "移上去"})
    assert tab.did[-1][1] == pytest.approx((2 / 3, 1 / 3)) and tab.did[-1][2] == "移上去"
    # 动过以后看到的又是整屏；不写从哪拖起就是鼠标现在的位置
    p.call("browser", "drag", {"to_x": 100, "to_y": 200})
    assert tab.did[-1][1] == pytest.approx((2 / 3, 1 / 3)) and tab.did[-1][2] == (0.1, 0.2)
    p.call("browser", "wheel", {"screens": -0.5})
    assert tab.did[-1] == ("wheel", (0.1, 0.2), -0.5)


def test_a_picture_goes_stale_once_the_page_was_moved_some_other_way():
    tab, p = looking(ToolError("那里是人机验证，不点。"), {}, common.Unsure("说不准"), {}, {})
    spot = {"x": 1, "y": 1}
    assert "人机验证" in p.call("browser", "point", spot)["text"]
    assert not p.call("browser", "point", spot)["is_error"]  # 没动就被拒的，那张画面还作数
    assert p.call("browser", "point", spot)["is_error"]
    assert "先「看一眼」" in p.call("browser", "point", spot)["text"]
    page(p.call("browser", "glance", {}))
    page(p.call("browser", "press", {"n": 3}))  # 按、填会把页面滚过去
    did = len(tab.did)
    for tool, args, said in (("point", spot, "先「看一眼」"), ("point", {"x": 1, "y": 1, "how": "戳"}, "how 只能填"),
                             ("drag", {"to_x": 1, "to_y": 1}, "从哪拖起"), ("wheel", {"screens": 0}, "滚几屏"),
                             ("keys", {}, "没敲"), ("keys", {"keys": "a", "times": 101}, "最多按 100 下"),
                             ("keys", {"keys": "a b", "hold": 8}, "加起来最多"), ("keys", {"keys": "a Foo"}, "不认得「Foo」")):
        r = p.call("browser", tool, args)
        assert r["is_error"] and said in r["text"], r["text"]
    page(p.call("browser", "glance", {}))
    assert "0 到 1000" in p.call("browser", "point", {"x": 1200, "y": 1})["text"]
    assert len(tab.did) == did + 1  # 都没碰到浏览器


def test_a_hand_on_the_picture_gives_the_page_back_when_the_list_changed():
    _, p = looking({"controls": [QQ, CODE, OPEN]}, {"links": []})
    r = p.call("browser", "keys", {"keys": "ArrowUp Space", "text": "你好", "times": 2})
    assert page(r)["links"][-1]["text"] == "[按钮] 确认开多" and len(r["images"]) == 1
    assert page(r)["text"].startswith("打了「你好」，又敲了 ArrowUp Space，一共 2 遍。")
    # 少了一个链接，后面的号全变了：也要把新名单给她
    assert page(p.call("browser", "wheel", {"screens": 1}))["links"][0]["text"].startswith("[输入框]")


def test_several_steps_go_in_one_call():
    tab, p = looking({"names": ["马"]}, {"did": 1, "stopped": "网页弹了确认框。", "asked": ["真的？"]})
    r = p.call("browser", "steps", {"steps": "点 100 200\n双击 300, 400\n\n拖 到 500 600\n滚 -1 屏\n键 ArrowUp Space\n"
                                             "按住 w 2 秒\n打字 你好 呀\n按 3\n填 2 12 34\n等 0.5"})
    assert not r["is_error"] and r["text"].strip() == "10 步都做完了。点到的地方依次写着「马」。" and len(r["images"]) == 1
    assert tab.did[-10:] == [
        ("point", (0.1, 0.2), "单击"), ("point", (0.3, 0.4), "双击"), ("drag", (0.3, 0.4), (0.5, 0.6)),
        ("wheel", (0.5, 0.6), -1), ("keys", [key("ArrowUp"), key("Space")], "", 0), ("keys", [key("w")], "", 2),
        ("keys", [], "你好 呀", 0), ("press", 1, "获取登录验证码"), ("fill", 0, "你的 QQ 号", "12 34"), ("wait", 0.5)]
    r = p.call("browser", "steps", {"steps": "点 1 2\n点 3 4"})
    assert "停在第 2 步「点 3 4」，从这一步起没做：网页弹了确认框。" in r["text"] and "「真的？」，点了取消" in r["text"]
    # 有一行做不了，一步都不做
    did = len(tab.did)
    for steps, said in (("点 1 2\n戳 3 4", "第 2 步「戳 3 4」做不了，一步都没做：看不懂"), ("点 1", "要写2个数"), ("点 x y", "要写2个数"),
                        ("按 1", "是链接"), ("填 9 a", "没有第 9 个"), ("键 Foo", "不认得"), ("滚 99", "最多 10 屏"),
                        ("等 9\n按住 a 9", "加起来最多"), ("点 1 2\n" * 21, "1 到 20 步"), ("  ", "1 到 20 步")):
        r = p.call("browser", "steps", {"steps": steps})
        assert r["is_error"] and said in r["text"], r["text"]
    assert len(tab.did) == did


def test_the_picture_she_saw_survives_a_restart():
    first = build_server(FormTab())
    p = McpPlugins({"browser": first})
    page(p.call("browser", "open", {"url": MARKET}))
    page(p.call("browser", "glance", {}))
    page(p.call("browser", "glance", {"x": 0, "y": 0}))
    tab = FormTab()
    tab.history = [MARKET]
    second = build_server(tab)
    second.kept.restore(json.loads(json.dumps(first.kept.snapshot())))
    McpPlugins({"browser": second}).call("browser", "point", {"x": 1000, "y": 1000})
    assert tab.did[-1][1] == pytest.approx((1 / 3, 1 / 3))


def test_the_ring_marks_the_mouse_and_zooming_keeps_the_size():
    png = BytesIO()
    img = Image.new("RGB", (300, 150), "blue")
    img.putpixel((150, 75), (255, 255, 255))
    img.save(png, "PNG")
    whole = Image.open(BytesIO(shots.picture(png.getvalue(), (0.5, 0.5))))
    red = whole.getpixel((150 + shots.RING, 75))
    assert whole.size == (300, 150) and red[0] > 150 > red[2]
    near = Image.open(BytesIO(shots.picture(png.getvalue(), None, shots.around((0.5, 0.5)))))
    assert near.size == (300, 150) and min(near.getpixel((151, 76))) > 100
    assert shots.around((0, 1)) == pytest.approx((0, 2 / 3, 1 / 3, 1 / 3))  # 贴边的往里收


def test_key_names_and_combinations():
    assert key("w") == {"key": "w", "code": "KeyW", "windowsVirtualKeyCode": 87, "text": "w"}
    assert key("Ctrl+A") == {"key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65, "modifiers": 2}  # 快捷键不打字
    assert key("shift+tab")["modifiers"] == 8 and key("W")["modifiers"] == 8 and key("上")["key"] == "ArrowUp"
    assert key("+")["text"] == "+" and key("Ctrl++") == {
        "key": "=", "code": "Equal", "windowsVirtualKeyCode": 187, "modifiers": 2}
    for bad in ("Foo", "Hyper+a", "Ctrl+Foo"):
        with pytest.raises(ToolError, match="不认得"):
            key(bad)


def test_controls_are_not_listed_on_x_and_survive_a_restart():
    tab = XTab()
    server = build_server(tab)
    p = McpPlugins({"browser": server})
    tab.read = lambda: {"title": "X", "url": "https://x.com/home", "text": "", "links": [], "images": [],
                        "x": {"posts": [], "head": ""}, "controls": [CODE]}
    assert page(p.call("browser", "open", {"url": "https://x.com/home"}))["links"] == []

    first, again = build_server(FormTab()), FormTab({})
    page(McpPlugins({"browser": first}).call("browser", "open", {"url": MARKET}))
    second = build_server(again)
    second.kept.restore(json.loads(json.dumps(first.kept.snapshot())))
    again.history = [MARKET]
    page(McpPlugins({"browser": second}).call("browser", "press", {"n": 3}))
    assert again.did == [("press", 1, "获取登录验证码", False)]


class FormWs:
    """假的一次连接，页面上有 items 这几个能按能填的；点下去以后 broken 就断开。"""

    def __init__(self, *items: dict, broken: bool = False, focus: str = "", robot: bool = False, url: str = MARKET):
        self.items, self.broken = list(items), broken
        self.focus, self.robot, self.url, self.scroll = focus, robot, url, "0,0"
        self.clicks = 0
        self.sent: list[tuple[str, dict]] = []

    def __call__(self, method: str, params: dict) -> dict:
        if method.startswith("Input."):
            self.sent.append((method, params))
        if method == "Page.captureScreenshot":
            png = BytesIO()
            Image.new("RGB", (200, 100)).save(png, "PNG")
            return {"data": base64.b64encode(png.getvalue()).decode()}
        if method == "Input.dispatchMouseEvent":
            self.clicks += params["type"] == "mousePressed"
            return {}
        if self.broken and self.clicks:
            raise ToolError("浏览器断开了")
        value = None
        if method == "Runtime.evaluate":
            expr = params["expression"]
            if expr == controls.LIST_JS:
                value = self.items
            elif "scrollIntoView" in expr:
                value = {"x": 1, "y": 2, "cover": None}
            elif expr == cdp._WHOLE_JS:
                value = {"title": "鱼市", "url": MARKET, "text": "", "links": [], "images": []}
            elif expr == "location.href":
                value = self.url
            elif expr == cdp._SCROLL_JS:
                value = self.scroll
            elif expr == "document.readyState":
                value = "complete"
            elif expr == cdp._WINDOW_JS:
                value = {"w": 1000, "h": 500}
            elif "elementFromPoint" in expr:
                value = {"name": "放大", "robot": self.robot}
            elif expr == controls.FOCUS_JS:
                value = self.focus
            elif expr == x.READY_JS:
                value = True
        return {"result": {"value": value}}


def pressing(monkeypatch, send) -> Chromium:
    monkeypatch.setattr(cdp, "PRESS_SETTLE_SECONDS", 0)
    monkeypatch.setattr(cdp, "PRESS_QUIET_SECONDS", 0)
    monkeypatch.setattr(cdp, "PRESS_WAIT_SECONDS", 0)
    c = chromium(FakeBrowser(MARKET))
    monkeypatch.setattr(c, "_connected", lambda url: nullcontext(send))
    return c


def test_a_button_that_is_gone_or_says_something_else_is_not_pressed(quick, monkeypatch):
    send = FormWs(OPEN | {"label": "确认开空"}, CODE | {"off": True}, QQ | {"k": 4, "kind": "secret"})
    c = pressing(monkeypatch, send)
    for call, said in ((lambda: c.press(2, "确认开多"), "现在写的变成了「确认开空」"),
                       (lambda: c.press(7, "没了"), "已经不在这一页上了"),
                       (lambda: c.press(1, "获取登录验证码"), "按不了"),
                       (lambda: c.fill(4, "你的 QQ 号", "x"), "密码和银行卡"),
                       (lambda: c.fill(2, "确认开空", "x"), "不是能填的框")):
        with pytest.raises(ToolError, match=said):
            call()
    assert send.clicks == 0
    # 只差数字的（价格、倒计时在跳）还是它：照按
    send.items = [OPEN | {"label": "买入 84.05"}]
    assert c.press(2, "买入 83.90")["url"] == MARKET and send.clicks == 1


def test_an_error_after_the_press_may_have_gone_through(quick, monkeypatch):
    c = pressing(monkeypatch, FormWs(OPEN, broken=True))
    with pytest.raises(common.Unsure, match="可能已经做了"):
        c.press(2, "确认开多")


def test_the_mouse_does_not_touch_x_or_robot_checks(quick, monkeypatch):
    for send, said in ((FormWs(robot=True), "人机验证"), (FormWs(url="https://x.com/home"), "X 上动手")):
        c = pressing(monkeypatch, send)
        for step in (("point", (0.5, 0.5), "单击"), ("drag", (0, 0), (1, 1)), ("wheel", (0.5, 0.5), 1)):
            with pytest.raises(ToolError, match=said):
                c.hand([step])
        assert send.sent == []


def test_words_only_go_into_a_field_she_can_write_in(quick, monkeypatch):
    for focus, text, keys, said in (("secret", "x", "", "密码"), ("secret", "", "a", "密码"), ("frame", "x", "", "看不出是什么框"),
                                    ("", "x", "", "没在能写字的地方")):
        send = FormWs(focus=focus)
        with pytest.raises(ToolError, match=said):
            pressing(monkeypatch, send).hand([("keys", [key(k) for k in keys], text, 0)])
        assert send.sent == []
    send = FormWs(focus="frame")  # 嵌进来的小游戏照样按得了键
    pressing(monkeypatch, send).hand([("keys", [key("w")], "", 0)])
    assert [p["type"] for _, p in send.sent] == ["keyDown", "keyUp"]


def test_mouse_moves_are_real_events(quick, monkeypatch):
    def mouse(send):
        return [(p["type"], p.get("button"), p.get("clickCount")) for m, p in send.sent if m == "Input.dispatchMouseEvent"]

    send = FormWs()
    got = pressing(monkeypatch, send).hand([("point", (0.5, 1), "双击")])
    assert got["names"] == ["放大"] and got["mouse"] == (0.5, 1) and got["shot"].startswith(b"\xff\xd8")
    assert send.sent[0][1] == {"type": "mouseMoved", "x": 500, "y": 499}  # 落在窗口里面
    assert mouse(send)[1:] == [("mousePressed", "left", 1), ("mouseReleased", "left", 1),
                               ("mousePressed", "left", 2), ("mouseReleased", "left", 2)]
    send = FormWs()
    pressing(monkeypatch, send).hand([("drag", (0, 0), (0.5, 0.5))])
    moves = [p for m, p in send.sent if m == "Input.dispatchMouseEvent"]
    assert [p["type"] for p in moves] == ["mouseMoved", "mousePressed"] + ["mouseMoved"] * cdp.DRAG_STEPS + ["mouseReleased"]
    assert moves[2]["buttons"] == 1 and (moves[-1]["x"], moves[-1]["y"]) == (500, 250)
    # 网页自己的拖放：浏览器把拖着的东西交过来，直接送到终点
    send = FormWs()
    c = pressing(monkeypatch, send)
    real = send.__call__

    def dragged(method, params):
        if params.get("buttons") == 1:
            c._carried = {"items": []}
        return real(method, params)
    monkeypatch.setattr(c, "_connected", lambda url: nullcontext(dragged))
    c.hand([("drag", (0, 0), (0.5, 0.5))])
    assert [p["type"] for m, p in send.sent if m == "Input.dispatchDragEvent"] == ["dragEnter", "dragOver", "drop"]


def test_steps_stop_where_something_came_up(quick, monkeypatch):
    monkeypatch.setattr(cdp, "STEP_GAP_SECONDS", 0)
    tap = ("point", (0.1, 0.1), "单击")
    send = FormWs(OPEN)
    got = pressing(monkeypatch, send).hand([tap, ("press", 2, "确认开多"), ("press", 7, "没了"), tap])
    assert (got["did"], send.clicks) == (2, 2) and "已经不在这一页上了" in got["stopped"]
    # 换了页、滚动过、弹了确认框、时间不够了：后面的都不做
    for change, said in (("url", "换了一页"), ("scroll", "滚动过"), ("ask", "确认框"), ("time", "时间不够")):
        send = FormWs()
        c = pressing(monkeypatch, send)

        def changed(method, params, change=change, send=send, c=c):
            out = send(method, params)
            if send.clicks and params.get("type") == "mouseReleased":
                if change == "url":
                    send.url = DEEP
                elif change == "scroll":
                    send.scroll = "0,300"
                elif change == "ask":
                    c._asked.append("真的？")
            return out
        monkeypatch.setattr(c, "_connected", lambda url, changed=changed: nullcontext(changed))
        monkeypatch.setattr(cdp, "SETTLE_SECONDS", 0)
        with common.budget(5 if change == "time" else 40):
            got = c.hand([tap, tap])
        assert (got["did"], send.clicks) == (1, 1) and said in got["stopped"]


def test_control_lines_say_what_it_is_now():
    assert controls.line({"kind": "slide", "label": "鱼力", "value": "10", "range": ["1", "100"]}) == (
        "[拖动条] 鱼力，现在 10，1 到 100")
    assert controls.line({"kind": "pick", "label": "周期", "value": "5分", "options": ["5分", "15分"]}) == (
        "[下拉框] 周期，现在「5分」，能选：5分、15分")
    assert controls.line({"kind": "check", "label": "记住我", "on": False}) == "[勾选框] 记住我，没勾"
    assert controls.line({"kind": "press", "label": "下单", "off": True}) == "[按钮] 下单，现在用不了"


class FakeWs:
    """假的调试连接（websocket）：每个请求都答应。dialog_on 那一步先弹一个 kind 对话框；
    脚本按 values（脚本 → 值）作答，加载状态一律是 complete。"""

    def __init__(self, dialog_on: str = "", kind: str = "beforeunload", values: dict | None = None):
        self.dialog_on, self.kind = dialog_on, kind
        self.values = {"document.readyState": "complete"} | (values or {})
        self.queue: list[dict] = []
        self.sent: list[str] = []
        self.answers: list[bool] = []
        self.urls: list[str] = []

    def at(self, url: str) -> "FakeWs":
        self.urls.append(url)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def send(self, raw: str) -> None:
        msg = json.loads(raw)
        self.sent.append(msg["method"])
        if msg["method"] == "Page.handleJavaScriptDialog":
            self.answers.append(msg["params"]["accept"])
            return
        if msg["method"] == self.dialog_on:
            self.queue.append({"method": "Page.javascriptDialogOpening", "params": {"type": self.kind, "message": ""}})
        result = {}
        if msg["method"] == "Runtime.evaluate":
            result = {"result": {"value": self.values.get(msg["params"]["expression"])}}
        self.queue.append({"id": msg["id"], "result": result})

    def recv(self, timeout=None) -> str:
        if not self.queue:
            raise TimeoutError
        return json.dumps(self.queue.pop(0))


@pytest.fixture
def ws(monkeypatch, quick):
    monkeypatch.setattr(cdp, "SETTLE_SECONDS", 0)
    fake = FakeWs(values={"location.href": "https://x.com/compose/post"})
    monkeypatch.setattr(cdp, "connect", lambda url, **kw: fake.at(url))
    return fake


@pytest.mark.parametrize("kind, accept", [("beforeunload", True), ("alert", False), ("confirm", False),
                                          ("prompt", False)])
def test_leaving_a_page_with_unsent_words_goes_ahead_other_dialogs_are_dismissed(ws, kind, accept):
    # 写字框里留着没发的字，离开这一页时网页会问"要离开吗"：放行，下一步照样打得开别的页
    ws.dialog_on, ws.kind = "Page.navigate", kind
    chromium(FakeBrowser("https://x.com/neko/status/2")).goto("https://example.test/next")
    assert ws.answers == [accept] and "Page.navigate" in ws.sent
    assert cdp._dialog_answer({"params": {"type": kind}}) is accept


def test_scratch_page_opens_beside_hers_and_is_closed_after(ws):
    browser = FakeBrowser("https://x.com/neko/status/2")  # 她正看着的那一页
    c = chromium(browser)
    with c.driving() as d:  # 在她那一页上动手：那一页在前面
        assert browser.front == c._tab and d.url() == "https://x.com/compose/post"
    hers, park = c._tab, c._park
    assert browser.front == park  # 做完换回空白页

    with c.scratch() as d:
        assert browser.front not in (hers, park) and len(browser.tabs) == 3  # 另开的一页在前面
        d.goto("https://x.com/compose/post")
        assert d.url() == "https://x.com/compose/post"
    assert ws.urls[-1] == "ws://new" and "Page.navigate" in ws.sent
    assert browser.urls() == [PARKED, "https://x.com/neko/status/2"] and browser.front == park

    with pytest.raises(ToolError, match="没做成"):  # 做的时候出了错也关掉
        with c.scratch():
            raise ToolError("没做成")
    assert browser.urls() == [PARKED, "https://x.com/neko/status/2"] and browser.front == park


def test_another_plugins_scratch_page_leaves_her_page_alone(ws):
    # 油管插件自己的 Chromium：不认得她那一页、也还没有空白页
    browser = FakeBrowser("https://x.com/home")
    with chromium(browser).scratch() as d:
        d.goto("https://www.youtube.com/watch?v=abcdefghijk")
    assert browser.urls() == [PARKED, "https://x.com/home"]
    assert next(t["url"] for t in browser.tabs if t["id"] == browser.front) == PARKED
    c = chromium(browser)  # browser 插件下一步：还是那一页、那张空白页，不多开
    assert c._target() == "ws://t0" and len(browser.tabs) == 2


# 另一个进程（油管插件）占着锁，等这边说"不要了"才放开
_HOLD = ("import fcntl, sys\n"
         "f = open(sys.argv[1], 'a')\n"
         "fcntl.flock(f, fcntl.LOCK_EX)\n"
         "print('locked', flush=True)\n"
         "sys.stdin.read()\n")


@pytest.mark.skipif(cdp.fcntl is None, reason="Windows 上没有 fcntl，不锁")
def test_only_one_plugin_drives_chromium_at_a_time(tmp_path, monkeypatch, ws):
    monkeypatch.setattr(cdp, "LOCK_FILE", tmp_path / "driving.lock")
    other = subprocess.Popen([sys.executable, "-c", _HOLD, str(cdp.LOCK_FILE)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert other.stdout.readline() == b"locked\n"
        browser = FakeBrowser("https://x.com/home", "https://www.youtube.com/watch?v=abcdefghijk")
        c = chromium(browser)

        def scratch():
            with c.scratch():
                pass

        for step in (c.read, scratch):
            with common.budget(0.3), pytest.raises(ToolError, match="另一个插件"):
                step()
        # 没轮到就什么都不碰：油管插件开着的那一页没被当成别的标签页关掉
        assert len(browser.tabs) == 2 and browser.front == "t0"
    finally:
        other.stdin.close()
        other.wait(10)
    with c.scratch():  # 放开了就轮得到
        pass


def test_without_fcntl_nothing_is_locked(monkeypatch):
    monkeypatch.setattr(cdp, "fcntl", None)
    with cdp._driving(), cdp._driving():
        pass
