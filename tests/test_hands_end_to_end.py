"""她的手端到端：真的身体接着工作室（进程内 MCP），「逛」照 plugins/tools.toml 的声明，每次调用由 plugins/run.py 的 Kit
新建那一家真的服务（browser、bili、youtube）、把存下的状态装回去再做；从「用工具」·「逛」一路走到那一家再回来。

平台换成仓库里现成的替身：B 站是 tests/test_bili.py 的 FakeBili（httpx.MockTransport），油管是 tests/test_youtube.py 的
FakeYouTube 加动手用的 FakeYtSite，chromium 是 tests/outside.py 的 Tab 加 tests/test_x.py 的 FakeX（她那一页、另开的一页）。
身体是 awake_at 起的那一套（假模型、假判断接口）。不出网，不连任何真平台。"""

import base64
import json
import socket
import threading
import time
from contextlib import contextmanager

import pytest
import uvicorn

import dfy.simworld as simworld
from dfy import config
from dfy import events as ev
from dfy.plugins import McpPlugins
from dfy.replay import replay
from dfy.senses import VEILED
from dfy.tools.external import ON_FLAGGED
from plugins import common
from plugins.bili.api import Bili, save_cookies
from plugins.bili.server import build_server as bili_server
from plugins.browser import x
from plugins.browser.pictures import Store
from plugins.browser.server import build_server as browser_server
from plugins.run import HANDS
from plugins.youtube import hands as yt_hands
from plugins.youtube.api import YouTube
from plugins.youtube.server import build_server as youtube_server

from .outside import DEEP, PNG, FakeCut, Tab, fetch, local_studio
from .test_bili import BV, LIKE, RELATION, REPLY_ADD, REPLY_DEL, VIDEO, FakeBili
from .test_x import STATUS, FakeX
from .test_youtube import CHANNEL, WATCH, FakeYouTube, FakeYtSite

SECRET = "他家的门牌号"  # 假的泄露关看到这几个字就拦
TWEET = {"url": STATUS, "time": "2026-11-20T01:31:00.000Z", "user": "ねこ\n@neko\n·\n2時間", "author": "https://x.com/neko",
         "text": "今日の猫", "photos": [], "posters": []}  # 她在 X 上打开的那条推
PICTURE = "画的/猫.png"  # 工作室里的一张图（发帖带的图只认工作室里的文件）


class XPage(FakeX):
    """X 的一页：同 FakeX，只是发出去的每一条有自己的链接（她发的第几条）。"""

    def __init__(self, url, made, **fake):
        super().__init__(url, **fake)
        self.made = made

    def click(self, sel):
        super().click(sel)
        if sel == x.S["send"] and self.posted:
            self.made.append(f"https://x.com/dfy/status/{100 + len(self.made)}")
            self.posted = self.made[-1]


class Browser(Tab):
    """工作室里那个 chromium：一般的页照 tests/outside.py 的 Tab 读，X 上的页读出打开的那条推。
    她那一页上动手（driving）点的是 page，另开的一页（scratch）每次是新的 XPage（照 fake 的样子，见 FakeX），做完就关。"""

    def __init__(self):
        super().__init__()
        self.made: list[str] = []  # 在 X 上发出去的（回复、帖子）的链接
        self.page = XPage("about:blank", self.made, mine=True)
        self.scratches: list[XPage] = []
        self.fake: dict = {}

    def goto(self, url):
        super().goto(url)
        self.page.at = url

    def back(self):
        super().back()
        self.page.at = self.history[-1]

    def read(self):
        url = self.history[-1]
        if x.is_x(url):
            return {"title": "X", "url": url, "text": "", "links": [], "images": [],
                    "x": {"posts": [TWEET] if x.status_id(url) else [], "head": ""}}
        return super().read()

    @contextmanager
    def driving(self):
        yield self.page

    @contextmanager
    def scratch(self):
        self.scratches.append(XPage("about:blank", self.made, **({"mine": True} | self.fake)))
        yield self.scratches[-1]

    def clicks(self) -> list[str]:
        return self.page.clicks + [c for s in self.scratches for c in s.clicks]


class World:
    """假工作室里的三家，和它们对着的假平台。每次调用 Kit 新建那一家的服务，平台和浏览器是同一份。"""

    def __init__(self, tmp_path, bili=None, site=None, timeouts=None, http=None):
        """http：把工作室真的起成 HTTP 服务、交回地址的函数（同线上那样隔着网络调）；不给就在进程内。"""
        self.bili = bili or FakeBili()
        self.site = site or FakeYtSite()
        self.tab = Browser()
        self.root = tmp_path / "studio"  # 工作室的作品目录
        cookies = tmp_path / "bili" / "cookies.json"
        save_cookies({"SESSDATA": "s", "bili_jct": "csrf-token", "DedeUserID": "1", "buvid3": "B3"}, cookies)
        yt = FakeYouTube()

        def browser():
            store = Store(self.root / "工具")
            store.cache = self.root / "工具" / "缓存"
            return browser_server(self.tab, store, fetch)

        srv, self.kit = local_studio(self.root, {
            "browser": browser,
            "bili": lambda: bili_server(Bili(self.bili.transport(), cookie_file=cookies, cut=FakeCut())),
            "youtube": lambda: youtube_server(YouTube(extract=yt.extract, transport=yt.transport(),
                                                      cookie_file=tmp_path / "youtube" / "cookies.txt", cut=FakeCut()),
                                              hands=self.site.scratch),
        })
        self.plugins = McpPlugins({"studio": http(srv) if http else srv}, timeouts=timeouts)

    def put(self, path: str, data: bytes) -> None:
        """往工作室的作品目录里放一个文件。"""
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def platform_calls(self) -> tuple:
        """三家平台上被动过的：B 站动手的接口、油管点过的、X 上点过的。"""
        return tuple(self.bili.posts), tuple(self.site.clicks), tuple(self.tab.clicks())


def day(awake_at, tmp_path, **world):
    """接着假工作室的一天；「逛」「收藏」的说明算读过了。"""
    w = World(tmp_path, **world)
    rig = awake_at("09:00", plugins=w.plugins, images_dir=tmp_path / "images", db=tmp_path / "e.db")
    rig.awake.boot()
    rig.awake.cards.read.update({"逛", "收藏"})
    return rig, w


def use(rig, block, do, on=None, **with_):
    """她手上的「用工具」：哪块 · 做什么 · 对什么，其余参数放 with。"""
    args = {"block": block, "do": do} | ({"on": on} if on is not None else {}) | ({"with": with_} if with_ else {})
    out = rig.awake._do(rig.clock.now(), "use", args)
    return out if isinstance(out, str) else out.text


def surf(rig, do, on=None, **with_):
    return use(rig, "逛", do, on, **with_)


def hand_calls(rig) -> list[tuple[str, dict, str]]:
    """动手的那几次调到工作室的（plugin_io）：（做法，参数，结果）。结果：做成了 ok，没做成 error，
    工具说不准 unsure，没等到回音 lost。"""
    out = []
    for e in rig.events(ev.PLUGIN_IO):
        p = e.payload
        verb = str(p.get("tool") or "").removeprefix("my_surf_")
        if p.get("op") != "call" or p.get("plugin") != "studio" or verb not in HANDS:
            continue
        if "error" in p:
            how = "lost"
        elif not p["result"]["is_error"]:
            how = "ok"
        else:
            how = "unsure" if (p["result"].get("structured") or {}).get("unsure") else "error"
        out.append((verb, p["args"], how))
    return out


def said_plainly(out: str, link: str | None) -> None:
    """她看到的回执是一句人话（不是 JSON），有链接的另起一行写着。"""
    assert not out.lstrip().startswith(("{", "[")) and '"url"' not in out, out
    head, _, tail = out.partition("\n链接：")
    assert head.strip() and "没做" not in head, out
    assert tail == (link or ""), out


# ---- 在哪找到 ----

def test_hands_are_found_in_the_surf_manual(awake_at, tmp_path):
    """动手的几样都在「逛」那一块里，做法名是声明里的说法；能填什么写在说明里（她看不到 schema）。"""
    rig, _ = day(awake_at, tmp_path)
    assert set(HANDS.values()) <= {a.do for a in rig.awake.cards.blocks["逛"].actions}
    assert {f"studio_my_surf_{v}" for v in HANDS} <= {t.name for t in rig.awake.toolbox.tools()}
    manual = rig.awake.cards.manual("逛")
    for verb, do in HANDS.items():
        assert f"do「{do}」（my_surf_{verb}）" in manual, do
    assert "（填 X）" in manual  # 发帖的 where 只能填那几样
    for line in manual.splitlines():  # 做法下面的说明照样缩进，不像另起的一条
        assert line.startswith(("【", "- do「", "  ")), line
    _, action, inner = rig.awake.cards.resolve({"block": "逛", "do": "删掉", "on": f"{VIDEO}#reply1"})
    assert action.tool == "studio_my_surf_delete" and inner == {"url": f"{VIDEO}#reply1"}


# ---- 每家每样 ----

def test_every_hand_on_bilibili(awake_at, tmp_path):
    """B 站的七样一路走到 B 站接口（带登录和 csrf）再回来：她看到 B 站那一家的一句话加链接
    （她发的评论、回复是 #reply 链接，关注是 UP 主的主页）。回复照评论区里的编号对上 rpid。"""
    rig, w = day(awake_at, tmp_path)
    surf(rig, "打开", BV)
    out = surf(rig, "点赞")
    said_plainly(out, VIDEO)
    out = surf(rig, "评论", "深海鱼好可爱")
    said_plainly(out, f"{VIDEO}#reply9001")
    assert "发送成功" in out
    said_plainly(surf(rig, "关注"), "https://space.bilibili.com/4242")
    said_plainly(surf(rig, "取消赞"), VIDEO)
    said_plainly(surf(rig, "取消关注"), "https://space.bilibili.com/4242")
    surf(rig, "点开", 1)  # 评论区：回复照这里的编号
    said_plainly(surf(rig, "回复", n=2, text="同感"), f"{VIDEO}#reply9002")
    said_plainly(surf(rig, "删掉", f"{VIDEO}#reply9001"), f"{VIDEO}#reply9001")
    csrf = {"csrf": "csrf-token"}
    assert w.bili.posts == [
        (LIKE, {"aid": "170001", "like": "1"} | csrf),
        (REPLY_ADD, {"type": "1", "oid": "170001", "message": "深海鱼好可爱", "plat": "1"} | csrf),
        (RELATION, {"fid": "4242", "act": "1", "re_src": "14"} | csrf),
        (LIKE, {"aid": "170001", "like": "2"} | csrf),
        (RELATION, {"fid": "4242", "act": "2", "re_src": "14"} | csrf),
        (REPLY_ADD, {"type": "1", "oid": "170001", "message": "同感", "plat": "1", "root": "778", "parent": "778"} | csrf),
        (REPLY_DEL, {"type": "1", "oid": "170001", "rpid": "9001"} | csrf),
    ]
    assert hand_calls(rig) == [
        ("like", {}, "ok"), ("comment", {"text": "深海鱼好可爱"}, "ok"), ("subscribe", {}, "ok"), ("unlike", {}, "ok"),
        ("unsubscribe", {}, "ok"), ("reply", {"n": 2, "text": "同感"}, "ok"),
        ("delete", {"url": f"{VIDEO}#reply9001"}, "ok")]
    assert not rig.events(ev.WEB_OUT)  # 进了外面，身体不再另记一笔


def test_every_hand_on_youtube(awake_at, tmp_path):
    """油管的六样经油管那一家在浏览器另开的一页上点、打字：评论交回带 lc= 的链接，删掉照它删；订阅在频道页上。"""
    rig, w = day(awake_at, tmp_path)
    surf(rig, "打开", WATCH)
    said_plainly(surf(rig, "点赞"), WATCH)
    mine = f"{WATCH}&lc=UgzNEW"
    said_plainly(surf(rig, "评论", "深海、好き"), mine)
    said_plainly(surf(rig, "关注"), CHANNEL)
    said_plainly(surf(rig, "取消赞"), WATCH)
    said_plainly(surf(rig, "取消关注"), CHANNEL)
    said_plainly(surf(rig, "删掉", mine), mine)
    assert not w.site.liked and not w.site.subscribed and "UgzNEW" not in [c[0] for c in w.site.comments]
    assert w.site.open_pages == 0  # 另开的页都关了
    assert [(verb, how) for verb, _, how in hand_calls(rig)] == [
        ("like", "ok"), ("comment", "ok"), ("subscribe", "ok"), ("unlike", "ok"), ("unsubscribe", "ok"), ("delete", "ok")]


def test_a_comment_without_its_own_link_gives_no_link(awake_at, tmp_path):
    """发出去了、却没拿到她那一条自己的链接（油管的评论没带 lc=）：回执照实说没拿到，不拿视频的链接充数。"""

    class NoLink(FakeYtSite):
        @contextmanager
        def scratch(self):
            with super().scratch() as page:
                send = page.click

                def click(sel):
                    send(sel)
                    if sel == yt_hands.COMMENT_SEND:  # 评论列表最上面出现了她这条，链接里却没有 lc
                        self.comments[0] = ("", *self.comments[0][1:])
                page.click = click
                yield page

    rig, w = day(awake_at, tmp_path, site=NoLink())
    surf(rig, "打开", WATCH)
    out = surf(rig, "评论", "深海、好き")
    said_plainly(out, None)
    assert "没拿到这一条自己的链接" in out


def test_every_hand_on_x(awake_at, tmp_path):
    """X 的九样经网页那一家：前七样在她正看着的那条推上点，发帖、删推在另开的一页上做，她那一页不动。"""
    rig, w = day(awake_at, tmp_path)
    surf(rig, "打开", STATUS)
    said_plainly(surf(rig, "点赞"), STATUS)
    reply = surf(rig, "评论", "かわいい")
    said_plainly(reply, w.tab.made[0])
    said_plainly(surf(rig, "转发"), STATUS)
    said_plainly(surf(rig, "关注"), "https://x.com/neko")
    said_plainly(surf(rig, "取消赞"), STATUS)
    said_plainly(surf(rig, "取消转发"), STATUS)
    said_plainly(surf(rig, "取消关注"), "https://x.com/neko")
    said_plainly(surf(rig, "发帖", "今天的云很好看"), w.tab.made[1])
    said_plainly(surf(rig, "删掉", w.tab.made[1]), w.tab.made[1])
    page = w.tab.page
    assert not page.liked and not page.reposted and not page.following and page.sent == [("かわいい", [])]
    assert [s.went for s in w.tab.scratches] == [[x.COMPOSE_URL], [w.tab.made[1]]]  # 发帖、删推在另开的一页上
    assert page.at == STATUS  # 她那一页没动
    assert [(verb, how) for verb, _, how in hand_calls(rig)] == [
        ("like", "ok"), ("comment", "ok"), ("repost", "ok"), ("subscribe", "ok"), ("unlike", "ok"), ("unrepost", "ok"),
        ("unsubscribe", "ok"), ("post", "ok"), ("delete", "ok")]
    assert hand_calls(rig)[7][1] == {"text": "今天的云很好看"}


def test_she_stays_on_her_page_when_a_hand_cannot_be_done_or_is_done_elsewhere(awake_at, tmp_path):
    """这家没有这一样：照实说这里做不了，平台上什么都没动。做不了的、在别家发帖删帖的，都不算离开正看着的那一页：
    那一页不记成见闻，接着动手照样落在那一页上。"""
    rig, w = day(awake_at, tmp_path)
    surf(rig, "打开", STATUS)
    assert surf(rig, "回复", n=1, text="好") == "逛·回复 没做成：正看着的是网页上的页，这里做不了「回复」"
    assert w.platform_calls() == ((), (), ())
    said_plainly(surf(rig, "评论", "かわいい"), w.tab.made[0])
    surf(rig, "打开", BV)  # 离开 X 那一页：记成见闻
    assert [e.payload["url"] for e in rig.events(ev.SEEN)] == [STATUS]
    assert surf(rig, "转发") == "逛·转发 没做成：正看着的是B站上的页，这里做不了「转发」"
    surf(rig, "评论", "深海鱼好可爱")
    said_plainly(surf(rig, "发帖", "看着 B 站发一条"), w.tab.made[1])  # 发帖在 X 上，B 站那一页不动
    said_plainly(surf(rig, "删掉", f"{VIDEO}#reply9001"), f"{VIDEO}#reply9001")
    said_plainly(surf(rig, "点赞"), VIDEO)  # 还是落在 B 站那一页上
    assert [e.payload["url"] for e in rig.events(ev.SEEN)] == [STATUS]
    assert [p for p, _ in w.bili.posts] == [REPLY_ADD, REPLY_DEL, LIKE]
    assert w.tab.page.sent == [("かわいい", [])] and [s.sent for s in w.tab.scratches] == [[("看着 B 站发一条", [])]]


# ---- 泄露关 ----

@pytest.fixture
def leaky(monkeypatch):
    """假的泄露关：要发的字里有 SECRET 就判带着私人信息（最像住址）。"""
    original = simworld._perceive

    def perceive(name, state):
        if name == "leak":
            return SECRET in json.dumps(state, ensure_ascii=False), 0.95
        if name == "leak_kind":
            return "place", 0.9
        return original(name, state)
    monkeypatch.setattr(simworld, "_perceive", perceive)


def test_words_pass_the_leak_gate_before_the_studio_is_called(awake_at, tmp_path, leaky):
    """评论、回复、发帖时她写的字先过泄露关（去处是那个工具；带图的，图的路径也是她写的字）：
    拦下了工作室一次都没被调到，假平台上什么都没动。"""
    rig, w = day(awake_at, tmp_path)
    w.put(f"画的/{SECRET}.png", PNG)
    words = f"就在{SECRET}旁边"
    blocked = []
    surf(rig, "打开", BV)
    blocked.append(surf(rig, "评论", words))
    surf(rig, "点开", 1)
    blocked.append(surf(rig, "回复", n=1, text=words))
    surf(rig, "打开", WATCH)
    blocked.append(surf(rig, "评论", words))
    surf(rig, "打开", STATUS)
    blocked.append(surf(rig, "评论", words))
    blocked.append(surf(rig, "发帖", words))
    blocked.append(surf(rig, "发帖", "周五了", picture=f"画的/{SECRET}.png"))
    for out in blocked:
        assert "没做：要发出去的内容里像是带着私人信息" in out and "不能往外发" in out, out
    assert w.platform_calls() == ((), (), ()) and w.tab.scratches == []
    assert hand_calls(rig) == []
    asked = [e.payload for e in rig.events(ev.SENSE) if e.payload.get("question") == "leak"]
    assert {p["where"] for p in asked if p.get("blocked")} == {
        "studio_my_surf_comment（逛·评论）", "studio_my_surf_reply（逛·回复）", "studio_my_surf_post（逛·发帖）"}
    # 没带私事的照样发得出去
    said_plainly(surf(rig, "评论", "かわいい"), w.tab.made[0])


# ---- 带图发帖 ----

def test_a_picture_from_the_studio_goes_out_and_its_bytes_stay_out_of_the_archive(awake_at, tmp_path):
    """发帖带的图是工作室里的一个文件：传上去的就是那张图；档案里（plugin_io）只有路径、没有字节。
    工作室里没有的文件不发，X 上什么都没动。"""
    rig, w = day(awake_at, tmp_path)
    w.put(PICTURE, PNG)
    out = surf(rig, "发帖", "周五了", picture=PICTURE)
    said_plainly(out, w.tab.made[0])
    assert w.tab.scratches[0].sent == [("周五了", [PNG])]  # 传上去的就是那张图
    assert hand_calls(rig) == [("post", {"text": "周五了", "picture": PICTURE}, "ok")]
    data = base64.b64encode(PNG).decode("ascii")
    assert not [e for e in rig.log.all() if data in json.dumps(e.payload, ensure_ascii=False)]
    assert surf(rig, "发帖", "没有这张", picture="画的/没有.png").startswith("逛·发帖 没做成：")
    assert len(w.tab.scratches) == 1 and len(w.tab.made) == 1


# ---- 删掉 ----

def test_delete_goes_to_the_site_she_posted_on(awake_at, tmp_path):
    """删掉按链接去发的那一家（看着别家的页也一样）。"""
    rig, w = day(awake_at, tmp_path)
    surf(rig, "打开", BV)
    surf(rig, "评论", "深海鱼好可爱")
    surf(rig, "打开", WATCH)
    surf(rig, "评论", "深海、好き")
    surf(rig, "发帖", "今天的云很好看")
    surf(rig, "打开", STATUS)  # 正看着 X
    for mine in (f"{VIDEO}#reply9001", f"{WATCH}&lc=UgzNEW", w.tab.made[0]):
        said_plainly(surf(rig, "删掉", mine), mine)
    assert w.bili.posts[-1] == (REPLY_DEL, {"type": "1", "oid": "170001", "rpid": "9001", "csrf": "csrf-token"})
    assert [c[0] for c in w.site.comments] == ["UgxMINE", "UgyOTHER"]
    assert w.tab.scratches[-1].went == [w.tab.made[0]] and w.tab.scratches[-1].deleted
    assert w.tab.page.at == STATUS  # 她那一页没动


# ---- 没做成、说不准 ----

def test_a_refusal_is_told_in_the_platforms_own_words(awake_at, tmp_path):
    """平台拒了：她看到平台那边的原话（那一家说明白了接下来怎么办）。
    X 上不猜是限流还是要验证：点了没见它变过来，照说不准说，页面上的原话照给。"""
    bili = FakeBili(answers={LIKE: {"code": -352, "message": "风控校验失败"},
                             REPLY_ADD: {"code": 12015, "message": "需要输入验证码"}})
    rig, w = day(awake_at, tmp_path, bili=bili)
    surf(rig, "打开", BV)
    assert surf(rig, "点赞") == "逛·点赞 没做成：被 B 站风控拦了，这次没做，过一阵再试"
    assert surf(rig, "评论", "好看") == "逛·评论 没做成：B 站说：12015 需要输入验证码"
    w.tab.page.refuse = "You are over the daily limit for sending posts."
    surf(rig, "打开", STATUS)
    out = surf(rig, "点赞")
    assert out.startswith("点了「点赞」，等了") and "可能没做成" in out and "「You are over the daily limit for sending posts.」" in out
    assert [(verb, how) for verb, _, how in hand_calls(rig)] == [("like", "error"), ("comment", "error"), ("like", "unsure")]


def test_a_site_that_cannot_do_it_or_breaks_is_told_too(awake_at, tmp_path, monkeypatch):
    """那一家自己说做不了（不是平台拒了）：她看到它的原话。它出了没料到的错（代码崩了）：
    它自己也不知道点出去没有，照说不准说（带着是什么错）。"""
    rig, w = day(awake_at, tmp_path, site=FakeYtSite(comments_off=True))
    surf(rig, "打开", WATCH)
    off = surf(rig, "评论", "深海、好き")
    assert off == "逛·评论 没做成：这个视频的评论区关了（油管说：Comments are turned off. Learn more），没发"

    def broken(*_):
        raise KeyError("ytd-watch-metadata")
    monkeypatch.setattr(yt_hands.Hands, "like", broken)
    out = surf(rig, "点赞")
    assert out.startswith("插件出了没料到的错（KeyError: 'ytd-watch-metadata'），不知道做成没有") and "没做成" not in out, out
    assert [(verb, how) for verb, _, how in hand_calls(rig)] == [("comment", "error"), ("like", "unsure")]


@pytest.fixture
def http():
    """把工作室真的起成 HTTP 服务（和线上一样隔着网络调）：交回 serve(服务) → 地址，测完都停掉。"""
    running = []

    def serve(server):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = common.http_app(server, f"127.0.0.1:{port}")
        srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=srv.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not srv.started and time.monotonic() < deadline:
            time.sleep(0.05)
        running.append((srv, thread))
        return f"http://127.0.0.1:{port}/mcp"
    yield serve
    for srv, thread in running:
        srv.should_exit = True
        thread.join(10)


def test_no_answer_may_or_may_not_have_been_done(awake_at, tmp_path, http):
    """工作室那边没回音（身体等到了时限），和那一家说平台没回音（发出去了、没等到结果）：都说可能做了、也可能没做，
    不说成没做成。"""

    class Slow(FakeYtSite):
        @contextmanager
        def scratch(self):
            time.sleep(3)  # 身体那边只等 1 秒
            with super().scratch() as page:
                yield page

    rig, w = day(awake_at, tmp_path, bili=FakeBili(hang=(REPLY_ADD,)), site=Slow(),
                 timeouts={"studio.my_surf_like": 1}, http=http)
    surf(rig, "打开", WATCH)
    lost = surf(rig, "点赞")
    assert lost.startswith("等了很久没有回音，这件事可能做了、也可能没做") and "没做成" not in lost, lost
    surf(rig, "打开", BV)
    hung = surf(rig, "评论", "好看")
    assert hung.startswith("等了很久 B 站没有回音，可能做了也可能没做") and "没做成" not in hung, hung
    assert len(w.bili.posts) == 1  # 请求发出去了，只是没等到回音
    w.tab.fake = {"hang": True}  # X 上点了发送，写字框一直不收
    sent = surf(rig, "发帖", "今天的云很好看")
    assert sent.startswith("点了「发送」，等了 15 秒没见写字框收起来：可能已经发出去了") and "没做成" not in sent, sent
    assert [(verb, how) for verb, _, how in hand_calls(rig)] == [("like", "lost"), ("comment", "unsure"), ("post", "unsure")]


# ---- 读着不对劲的页 ----

def test_no_hands_on_a_page_that_reads_wrong(awake_at, tmp_path, monkeypatch):
    """读着不对劲（判为藏了指令）、没细看的页上不动手：工作室没被调，三家平台上什么都没动。"""
    original = simworld._perceive
    monkeypatch.setattr(simworld, "_perceive",
                        lambda name, state: (True, 0.9) if name == "hidden" else original(name, state))
    rig, w = day(awake_at, tmp_path)
    for page in (BV, WATCH, STATUS):
        assert VEILED in surf(rig, "打开", page)
        for do, args in (("点赞", {}), ("评论", {"on": "好看"}), ("关注", {}), ("取消赞", {})):
            out = surf(rig, do, **args)
            assert out == f"逛·{do} 没做：{ON_FLAGGED}", (page, out)
    assert w.platform_calls() == ((), (), ()) and hand_calls(rig) == []


# ---- 回放 ----

def _use(block, do, on=None, **with_):
    return "use", {"block": block, "do": do} | ({"on": on} if on is not None else {}) | ({"with": with_} if with_ else {})


def test_a_day_with_hands_replays(awake_at, tmp_path, leaky):
    """一天里动过手（每家都点赞、评论，X 上带图发帖、删推；平台拒了一次、没回音一次、泄露关拦下一次）：
    用同一份代码回放不分叉，动手的调用照记录喂回（回放不连工作室、不连平台）。"""
    w = World(tmp_path, bili=FakeBili(answers={RELATION: {"code": -352, "message": "风控校验失败"}}, hang=(LIKE,)))
    w.put(PICTURE, PNG)
    errands = (
        _use("逛", "打开", DEEP), _use("逛", "细看", n=1), _use("收藏", "收", why="墨镜歪了还一脸得意"),
        _use("逛", "打开", BV), _use("逛", "点赞"), _use("逛", "评论", "深海鱼好可爱"), _use("逛", "关注"),
        _use("逛", "评论", f"就在{SECRET}旁边"),
        _use("逛", "打开", WATCH), _use("逛", "点赞"), _use("逛", "评论", "深海、好き"),
        _use("逛", "打开", STATUS), _use("逛", "转发"),
        _use("逛", "发帖", "周五了", picture=PICTURE),
        _use("逛", "删掉", "https://x.com/dfy/status/100"), _use("逛", "删掉", f"{VIDEO}#reply9001"),
    )
    rig = awake_at("09:00", plugins=w.plugins, images_dir=tmp_path / "images", db=tmp_path / "e.db",
                   errands_at=9, errands=errands)
    rig.awake.boot()
    rig.awake.run_until(rig.clock.now() + config.ALIVE_STALE)
    assert rig.agent._errand == len(errands)
    assert [(verb, how) for verb, _, how in hand_calls(rig)] == [
        ("like", "unsure"), ("comment", "ok"), ("subscribe", "error"),
        ("like", "ok"), ("comment", "ok"),
        ("repost", "ok"), ("post", "ok"), ("delete", "ok"), ("delete", "ok")]
    assert any(e.payload.get("question") == "leak" and e.payload.get("blocked") for e in rig.events(ev.SENSE))
    assert len(rig.awake.state.collection) == 1
    assert w.tab.made == ["https://x.com/dfy/status/100"] and w.tab.scratches[0].sent == [("周五了", [PNG])]
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock, images_dir=tmp_path / "images")
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert r.compared == r.total
