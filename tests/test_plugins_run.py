"""逛、新闻每次调用跑一次的入口（plugins/run.py 的 Kit）：分到哪一家、状态存取、结果写成工作室的工具契约。
三家都是假的（假浏览器、假 B 站、假油管），现截的画面和声音也是假的，不出网、不跑 ffmpeg。"""

import base64
import hashlib
import json
import os
import time

import httpx
import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult

from plugins import run
from plugins.bili.api import Bili, save_cookies
from plugins.bili.server import build_server as bili_server
from plugins.browser.pictures import Store
from plugins.common import Unsure, acted, outcome
from plugins.run import Kit, site_of, verb_of
from plugins.youtube.api import YouTube
from plugins.youtube.server import build_server as youtube_server

from .outside import DEEP, FEEDS, FISH, PNG, FakeCut, Tab, browser_server, feeds_server, fetch, sound_bytes
from .outside import _web as feeds_web
from .test_bili import BV, UPLOAD, FakeBili
from .test_youtube import VID, FakeYouTube

BILI_VIDEO = f"https://www.bilibili.com/zh-Hans/video/{BV}"
YT_VIDEO = f"https://www.youtube.com/watch?v={VID}"


# ---- 分到哪一家 ----

def test_open_goes_by_the_address():
    """打开按网址分：B 站只开视频，B 站别的页当网页开；油管只开视频和频道。和各家自己认的一致。"""
    assert site_of(BV) == site_of(f"https://www.bilibili.com/video/{BV}?p=2") == "bili"
    assert site_of(f"m.bilibili.com/video/{BV}") == "bili"
    assert site_of("https://space.bilibili.com/123") == "browser"
    assert site_of(f"https://example.test/{BV}") == "browser"  # 别家网址里碰巧有 BV
    assert site_of("abcdefghijk") == site_of("https://youtu.be/abcdefghijk") == "youtube"
    # 油管那一家只开视频和频道：别的页当网页开
    for url in ("https://www.youtube.com/playlist?list=PL123", "https://www.youtube.com/results?search_query=cat",
                "https://www.youtube.com/post/abc", "https://music.youtube.com/"):
        assert site_of(url) == "browser", url
    for url in ("https://www.youtube.com/watch?v=abcdefghijk", "https://www.youtube.com/@someone",
                "https://www.youtube.com/shorts/abcdefghijk", "youtube.com/channel/UC123"):
        assert site_of(url) == "youtube", url
    assert site_of("https://www.youtube.com/@someone") == site_of("m.youtube.com/watch?v=abcdefghijk") == "youtube"
    assert site_of("https://example.test/deep") == site_of("example.com") == site_of("") == "browser"
    # B 站的短链（他分享来的多半是这种）：交给 B 站那一家先解开
    for url in ("https://b23.tv/AbCd123", "b23.tv/AbCd123", "https://bili2233.cn/xyz"):
        assert site_of(url) == "bili", url
    assert site_of("https://notb23.tv/x") == "browser"


def test_search_without_words_is_home_and_look_takes_n_or_at():
    assert verb_of("search", {"query": "深海", "where": "B站"}) == ("search", {"query": "深海", "where": "B站"}, None)
    assert verb_of("search", {"where": "油管"}) == ("home", {"where": "油管"}, None)
    assert verb_of("search", {"query": "  ", "where": "B站"})[0] == "home"
    assert "要写搜什么" in verb_of("search", {})[2]
    assert verb_of("look", {"n": 2}) == ("look_image", {"n": 2}, None)
    assert verb_of("look", {"at": "1:30", "n": 2}) == ("frame", {"at": "1:30"}, None)  # 都填了看视频
    assert "要写看什么" in verb_of("look", {})[2]
    assert verb_of("more", {}) == ("more", {}, None)


# ---- 假的三家：每次调用都新建一个服务，像另起了一个进程 ----

class World:
    def __init__(self, tmp_path, bili: FakeBili | None = None, yt: FakeYouTube | None = None, cut: FakeCut | None = None):
        self.home = tmp_path / "studio" / "工具"
        self.tab, self.bili, self.yt, self.cut = Tab(), bili or FakeBili(), yt or FakeYouTube(), cut or FakeCut()
        self.cookies = tmp_path / "bili" / "cookies.json"
        save_cookies({"SESSDATA": "s", "bili_jct": "csrf-token", "DedeUserID": "1", "buvid3": "B3"}, self.cookies)
        self.built: list[str] = []  # 每次调用新建的是哪一家
        self.kit = Kit(self.home, {"browser": self._browser, "bili": self._bili, "youtube": self._youtube,
                                   "feeds": self._feeds})

    def _browser(self):
        self.built.append("browser")
        store = Store(self.home)
        store.cache = self.kit.cache
        return browser_server(self.tab, store, fetch)

    def _bili(self):
        self.built.append("bili")
        return bili_server(Bili(self.bili.transport(), cookie_file=self.cookies, cut=self.cut))

    def _youtube(self):
        self.built.append("youtube")
        return youtube_server(YouTube(extract=self.yt.extract, transport=self.yt.transport(),
                                      cookie_file=self.home.parent / "youtube.txt", cut=self.cut))

    def _feeds(self):
        self.built.append("feeds")
        return feeds_server(FEEDS, transport=httpx.MockTransport(feeds_web))

    def surf(self, do: str, **args) -> dict:
        return self.kit.run("surf", do, args)

    def state(self, name: str = "surf") -> dict:
        return json.loads((self.kit.state / f"{name}.json").read_text(encoding="utf-8"))

    def file(self, path: str) -> bytes:
        """结果里写的路径（从作品目录算起）上的那个文件。"""
        return (self.home.parent / path).read_bytes()


def test_each_site_opens_its_own_pages_and_the_state_says_where_she_is(tmp_path):
    """三家各打开一页：正看着哪一家（current）跟着最近打开的那一页走，最近的视频在哪一家（video）只跟着视频页走。"""
    w = World(tmp_path)
    assert w.surf("open", url=FISH)["page"]["title"] == "深海鱼为什么长得丑"
    assert w.state() == {"current": "browser"}
    assert w.surf("open", url=BV)["page"]["url"] == BILI_VIDEO
    assert w.state() == {"current": "bili", "video": "bili"}
    assert w.surf("open", url=f"https://youtu.be/{VID}")["page"]["url"] == YT_VIDEO
    assert w.state() == {"current": "youtube", "video": "youtube"}
    assert w.surf("open", url=DEEP)["page"]["title"] == "深海"  # 回到网页：视频还是油管那个
    assert w.state() == {"current": "browser", "video": "youtube"}
    # 搜：按 where 去那一家，结果是那一页，之后点链接也去那一家；不填 where 是网页
    assert w.surf("search", query="深海", where="B站")["page"]["kind"] == "search"
    assert w.state() == {"current": "bili", "video": "youtube"}  # 搜索结果页不是视频页
    assert "duckduckgo" in w.surf("search", query="深海鱼")["page"]["url"] and w.state()["current"] == "browser"
    assert w.built == ["browser", "bili", "youtube", "browser", "bili", "browser"]  # 一次调用只建落到的那一家
    assert w.surf("search", query="x", where="微博") == {"error": "where 只能填 网页 / B站 / 油管"}
    assert w.surf("search", where="网页") == {"error": "网页上没有这一步"}  # 网页没有首页推荐
    assert w.surf("dance") == {"error": "不认识「dance」这个做法"}
    assert w.kit.run("news", "write", {}) == {"error": "不认识 news write"}


def test_steps_on_the_page_go_where_the_page_is_and_carry_on_from_the_saved_state(tmp_path):
    """点链接、往下读、回退去正看着的那一家；每一步都是新建的服务，靠存下的状态接着上一步。"""
    w = World(tmp_path)
    for do, args in (("follow", {"n": 1}), ("more", {}), ("back", {}), ("look", {"n": 1}), ("like", {})):
        assert "还没在看哪一页" in w.surf(do, **args)["error"]
    assert w.built == []  # 还没开页：哪一家都不去
    assert w.surf("open", url=FISH)["page"]["links"] == [{"n": 1, "text": "更多深海"}]
    deep = w.surf("follow", n=1)["page"]
    assert (deep["title"], deep["part"], deep["parts"]) == ("深海", 1, 2)
    assert w.surf("more")["page"]["part"] == 2
    assert w.surf("back")["page"]["title"] == "深海鱼为什么长得丑"
    assert w.built == ["browser"] * 4 and set(w.state("browser")) >= {"page", "links", "parts", "part"}
    # 换到 B 站：之后的这几步去 B 站那一家，网页那一家的状态原样留着
    kept = w.state("browser")
    home = w.surf("search", where="B站")["page"]
    assert home["kind"] == "search" and home["links"]
    assert w.surf("follow", n=1)["page"]["url"] == BILI_VIDEO
    assert w.built[-2:] == ["bili", "bili"] and w.state("browser") == kept
    assert w.surf("follow", n=99)["error"].startswith("这一页没有第 99 个链接")


def test_a_site_without_that_step_says_so(tmp_path):
    w = World(tmp_path)
    w.surf("open", url=BV)
    assert w.surf("look", n=1) == {"error": "正看着的是B站上的页，没有能点开的图（点开图只在网页上）"}
    assert w.surf("repost") == {"error": "正看着的是B站上的页，这里做不了「转发」"}
    w.surf("open", url=VID)
    assert w.surf("reply", n=1, text="好") == {"error": "正看着的是油管上的页，这里做不了「回复」"}  # 这个假油管没接动手的那几样
    assert w.surf("delete", url=f"{YT_VIDEO}&lc=Ugx") == {"error": "油管上做不了「删掉」"}
    assert w.surf("post", text="早", where="微博") == {"error": "where 只能填 X"}


def test_look_and_listen_go_to_the_latest_video(tmp_path):
    """细看某几秒、听一段去最近打开视频的那一家，正看着别的页也一样；画面、声音存进缓存，结果里写路径。"""
    w = World(tmp_path, bili=FakeBili(shots=True))
    assert w.surf("look", at="10") == {"error": "还没打开过视频"}
    assert w.surf("listen", at="0:10-0:20") == {"error": "还没打开过视频"}
    opened = w.surf("open", url=BV)
    [board] = opened["images"]  # 视频页带一张进度预览拼图
    assert set(board) == {"path", "cells"} and len(board["cells"]) == 8
    assert board["path"].startswith("工具/缓存/") and w.file(board["path"]).startswith(b"\xff\xd8\xff")
    w.surf("open", url=FISH)  # 转去看网页
    shot = w.surf("look", at="0:15")
    assert shot["text"].strip() == "0:15 的真画面，上方写着第几秒。"
    assert [{k: v for k, v in pic.items() if k != "path"} for pic in shot["images"]] == [{"cells": [{"at": 15}], "real": True}]
    assert [at for _, at in w.cut.shots] == [15]
    heard = w.surf("listen", at="1:30-2:00")
    assert heard["sound"] == {"path": heard["sound"]["path"], "title": "深海鱼", "url": BILI_VIDEO, "start": 90, "end": 120}
    assert heard["sound"]["path"].endswith(".ogg") and w.file(heard["sound"]["path"]) == sound_bytes(90, 30)
    assert w.built == ["bili", "browser", "bili", "bili"] and w.state() == {"current": "browser", "video": "bili"}
    assert sum(1 for r in w.bili.requests if r.url.path == "/x/player/wbi/playurl") == 1  # 流地址跟着状态走，不重取
    # 又打开一个油管视频：之后细看、听去油管
    w.surf("open", url=VID)
    assert w.surf("look", at="5")["images"][0]["real"] is True and w.built[-1] == "youtube"
    assert w.surf("listen", at="0:10-0:30")["sound"]["url"] == YT_VIDEO
    assert "超过了视频长度" in w.surf("listen", at="20:00-21:00")["error"]  # 那一家说做不了的，原样是没做成


def test_a_clicked_picture_is_kept_in_the_cache_with_what_the_page_said(tmp_path):
    w = World(tmp_path)
    w.surf("open", url=DEEP)
    name = hashlib.sha256(PNG).hexdigest() + ".png"
    assert w.surf("look", n=1) == {"text": "点开了第 1 张图（戴墨镜的猫），出自《深海》。",
                                   "images": [{"path": f"工具/缓存/{name}", "alt": "戴墨镜的猫"}]}
    assert (w.kit.cache / name).read_bytes() == PNG and [p.name for p in w.kit.cache.iterdir()] == [name]
    assert w.surf("look", n=2)["error"].startswith("这一页没有第 2 张图")


def test_broken_state_files_start_over(tmp_path):
    """状态文件在她的作品目录里，改坏了当成空的：没在看哪一页，重新打开就好。"""
    w = World(tmp_path)
    w.surf("open", url=FISH)
    for name, text in (("surf", "{不是 JSON"), ("browser", "[1, 2]")):
        (w.kit.state / f"{name}.json").write_text(text, encoding="utf-8")
    assert "还没在看哪一页" in w.surf("follow", n=1)["error"]
    (w.kit.state / "surf.json").write_text(json.dumps({"current": "browser", "video": "没有这一家"}), encoding="utf-8")
    assert w.surf("follow", n=1)["error"].startswith("这一页没有第 1 个链接")  # 网页那一家的状态坏了：当成没开过页
    assert w.surf("look", at="3") == {"error": "还没打开过视频"}
    assert w.surf("open", url=FISH)["page"]["links"] and w.surf("follow", n=1)["page"]["title"] == "深海"


def test_old_cache_files_are_cleared(tmp_path):
    w = World(tmp_path)
    w.kit.cache.mkdir(parents=True)
    old, fresh = w.kit.cache / "old.jpg", w.kit.cache / "fresh.jpg"
    for path in (old, fresh):
        path.write_bytes(b"x")
    long_ago = time.time() - run.CACHE_KEEP_SECONDS - 60
    os.utime(old, (long_ago, long_ago))
    w.surf("open", url=FISH)
    assert not old.exists() and fresh.exists()


# ---- 新闻 ----

def test_news_reads_a_source_or_lists_them(tmp_path):
    w = World(tmp_path)
    assert w.kit.run("news", "read", {}) == {"text": "有的是这些：少数派"}
    assert w.kit.run("news", "read", {"source": " "}) == {"text": "有的是这些：少数派"}
    got = w.kit.run("news", "read", {"source": "少数派", "limit": 1})
    assert got["source"] == "少数派" and [x["title"] for x in got["items"]] == ["深海鱼为什么长得丑"]
    assert set(got["items"][0]) == {"title", "summary", "url", "published"}
    assert w.kit.run("news", "read", {"source": "没有的"}) == {"error": "没有叫「没有的」的订阅或热榜。有的是这些：少数派"}
    assert not w.kit.state.exists()  # 新闻不留状态


# ---- 动手：那一家交回的写成"做成没" ----

class Site:
    """假的一家：只有动手的几样。说了什么照 said 交回（"" 是不说话），posted 记下收到的参数。"""

    def __init__(self, said: str = "点了赞。", url: str = "", fail: Exception | None = None):
        self.said, self.url, self.fail = said, url, fail
        self.posted: list[dict] = []
        self.restored: list[dict] = []

    def server(self) -> MCPServer:
        srv = MCPServer("browser")
        srv.kept = self

        def done(**got) -> CallToolResult:
            self.posted.append(got)
            if self.fail is not None:
                raise self.fail
            return acted(self.said, self.url)

        @srv.tool()
        @outcome
        def like() -> CallToolResult:
            return done()

        @srv.tool()
        @outcome
        def comment(text: str) -> CallToolResult:
            return done(text=text)

        @srv.tool()
        @outcome
        def post(text: str, where: str = "X", picture: dict[str, str] | None = None) -> CallToolResult:
            return done(text=text, where=where, picture=picture)

        @srv.tool()
        @outcome
        def delete(url: str) -> CallToolResult:
            return done(url=url)

        return srv

    def snapshot(self) -> dict:
        return {"posted": len(self.posted)}

    def restore(self, data: dict) -> None:
        self.restored.append(data)


def acting(tmp_path, site: Site) -> Kit:
    kit = Kit(tmp_path / "studio" / "工具", {"browser": site.server})
    kit._save("surf", {"current": "browser"})
    return kit


def test_a_hand_done_comes_back_as_one_line_and_its_link(tmp_path):
    site = Site("赞了这条推。", "https://x.com/a/status/1")
    kit = acting(tmp_path, site)
    assert kit.run("surf", "like", {}) == {"done": "赞了这条推。", "url": "https://x.com/a/status/1"}
    site.said, site.url = "", ""
    assert kit.run("surf", "like", {}) == {"done": "「点赞」做成了。"}
    # 状态每次装回、做完再存：动手也一样
    assert site.restored == [{}, {"posted": 1}] and json.loads((kit.state / "browser.json").read_text("utf-8")) == {"posted": 2}


def test_a_hand_that_failed_or_may_have_gone_out_is_told_apart(tmp_path):
    """那一家说没做成的（平台拒了）是 error；点了没等到结果、代码崩了的是 unsure，带着那句话。"""
    site = Site(fail=ToolError("这条推点不了赞：已经被删了"))
    kit = acting(tmp_path, site)
    assert kit.run("surf", "like", {}) == {"error": "这条推点不了赞：已经被删了"}
    site.fail = Unsure("点了赞，没等到它亮起来")
    assert kit.run("surf", "like", {}) == {"unsure": True, "text": "点了赞，没等到它亮起来"}
    site.fail = KeyError("button")
    crashed = kit.run("surf", "like", {})
    assert crashed["unsure"] is True and "不知道做成没有" in crashed["text"]


@pytest.mark.parametrize("paths, verb", [
    ("猫.png", "comment"), ("猫.png, 鱼.gif", "comment"), ("猫.png， 鱼.gif", "reply"),
    (" 猫.png\n\n鱼.gif ", "reply"), (["猫.png", "鱼.gif"], "comment"),
])
def test_bili_comment_and_reply_read_studio_pictures(tmp_path, paths, verb):
    w = World(tmp_path)
    w.surf("open", url=BV)
    (w.home.parent / "猫.png").write_bytes(PNG)
    (w.home.parent / "鱼.gif").write_bytes(b"GIF89a")
    args = {}
    if verb == "reply":
        w.surf("follow", n=1)
        args["n"] = 2
    result = w.surf(verb, text="看", pictures=paths, **args)
    assert "done" in result
    assert [form["file_up"][2] for path, form in w.bili.posts if path == UPLOAD] == (
        [PNG] if paths == "猫.png" else [PNG, b"GIF89a"])


def test_bad_comment_picture_paths_never_call_bili(tmp_path):
    w = World(tmp_path)
    w.surf("open", url=BV)
    (tmp_path / "外面.png").write_bytes(PNG)
    (w.home.parent / "猫.png").write_bytes(PNG)
    w.built.clear()
    for path in ("没有.png", "../外面.png"):
        assert path in w.surf("comment", text="看", pictures=f"猫.png,{path}")["error"]
    assert not w.built


def test_comment_picture_limits_reject_before_reading_or_calling_bili(tmp_path, monkeypatch):
    from pathlib import Path
    w = World(tmp_path)
    w.surf("open", url=BV)
    (w.home.parent / "猫.png").write_bytes(PNG)
    big = w.home.parent / "大.png"
    with big.open("wb") as f:
        f.seek(20 * 1024 * 1024)
        f.write(b"x")
    w.built.clear()
    called = []
    real_read = Path.read_bytes

    def guarded_read(self):
        if self.name in ("猫.png", "大.png"):
            called.append(self.name)
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", guarded_read)
    assert "最多带 9 张图" in w.surf("comment", text="看", pictures=",".join(["猫.png"] * 10))["error"]
    assert w.surf("comment", text="看", pictures="大.png") == {"error": "图太大了，没发"}
    assert called == [] and not w.built


@pytest.mark.parametrize("plugin, site", [("browser", "网页"), ("youtube", "油管")])
def test_only_bili_accepts_comment_pictures(tmp_path, plugin, site):
    fake = Site()
    kit = Kit(tmp_path / "studio" / "工具", {plugin: fake.server})
    kit._save("surf", {"current": plugin})
    for verb in ("comment", "reply"):
        assert kit.run("surf", verb, {"text": "看", "pictures": "猫.png"}) == {
            "error": f"正看着的是{site}上的页，这里评论带不了图"}
    for args in ({}, {"pictures": " ,\n，"}):
        assert "done" in kit.run("surf", "comment", {"text": "好", **args})
    assert fake.posted == [{"text": "好"}] * 2


def test_post_goes_to_x_with_a_picture_from_the_studio(tmp_path):
    """发帖不用先开页；where 只有一家可以不填；带的图是工作室里的文件（路径从作品目录算起），作品目录外面的不读。"""
    site = Site("发出去了。", "https://x.com/me/status/9")
    kit = Kit(tmp_path / "studio" / "工具", {"browser": site.server})
    assert kit.run("surf", "post", {"text": "早"}) == {"done": "发出去了。", "url": "https://x.com/me/status/9"}
    assert site.posted == [{"text": "早", "where": "X", "picture": None}]
    assert not (kit.state / "surf.json").exists()  # 发帖不动正看着的那一页
    drawn = tmp_path / "studio" / "画的" / "猫.png"
    drawn.parent.mkdir(parents=True)
    drawn.write_bytes(PNG)
    kit.run("surf", "post", {"text": "看猫", "where": "X", "picture": "画的/猫.png"})
    assert site.posted[-1]["text"] == "看猫" and base64.b64decode(site.posted[-1]["picture"]["data"]) == PNG
    (tmp_path / "secret.png").write_bytes(PNG)
    for bad in ("画的/没有.png", "../secret.png", str(tmp_path / "secret.png"), "画的"):
        assert kit.run("surf", "post", {"text": "x", "picture": bad}) == {"error": f"工作室里没有 {bad} 这个文件，没发出去"}
    assert len(site.posted) == 2  # 图读不了的那几次没去发


def test_delete_goes_by_the_link(tmp_path):
    site = Site("删掉了。")
    kit = Kit(tmp_path / "studio" / "工具", {"browser": site.server, "bili": lambda: pytest.fail("不该去 B 站")})
    assert kit.run("surf", "delete", {"url": "https://x.com/me/status/9"}) == {"done": "删掉了。"}
    assert site.posted == [{"url": "https://x.com/me/status/9"}]


def test_the_entry_prints_one_json_line_even_when_it_breaks(tmp_path, monkeypatch, capsys):
    """命令行入口：参数在 ARGS_JSON 里，结果是最后一行的一个 JSON 对象；工具自己出了错也照实交回一句，不是一屏报错。"""
    site = Site("赞了。")
    monkeypatch.setattr(run, "Kit", lambda: acting(tmp_path, site))
    monkeypatch.setenv("ARGS_JSON", "{}")
    assert run.main(["surf", "like"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {"done": "赞了。"}
    monkeypatch.setenv("ARGS_JSON", "[不是 JSON")
    assert run.main(["surf", "like"]) == 0
    assert json.loads(capsys.readouterr().out)["error"].startswith("这份工具代码自己出错了，原因是 JSONDecodeError")
    assert run.main(["surf"]) == 2 and "用法" in json.loads(capsys.readouterr().out)["error"]
