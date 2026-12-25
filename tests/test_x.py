"""读 X、在 X 上动手（plugins/browser/x.py）。

读：认推文页、时间换成东京时间、图要大的、一条推排成什么样，都是纯函数。整页怎么按推分段、往下读见 tests/test_browse.py。
动手：页面换成假的 FakeX（一个 Driver），browser 插件那几样工具走进程内 MCP，发帖带图另走一次真的 HTTP。都不出网。"""

import base64
import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from dfy.plugins import McpPlugins
from dfy.tools.external import tools_from
from plugins import common
from plugins.common import Unsure
from plugins.browser import x
from plugins.browser.server import build_server

POST = {
    "url": "https://x.com/neko/status/1858000000000000001",
    "time": "2026-11-20T01:31:00.000Z",
    "user": "ねこ\n@neko\n·\n2時間",
    "author": "https://x.com/neko",
    "text": "今日の猫\n\nかわいい ",
    "context": "",
    "cut": True,
    "quote": {"user": "いぬ\n@inu", "text": "犬もいる"},
    "links": [{"text": "#猫", "url": "https://x.com/hashtag/猫"}],
    "card": {"text": "example.test\n猫の記事", "url": "https://t.co/abc"},
    "photos": [{"url": "https://pbs.twimg.com/media/AbC?format=jpg&name=small", "alt": "画像"}],
    "posters": [{"url": "https://pbs.twimg.com/ext_tw_video_thumb/1/pu/img/v.jpg"}],
}


class Numbers:
    """block 用的编号：同一个地址只编一次，只收 https。"""

    def __init__(self):
        self.links: list[tuple[str, str]] = []
        self.pics: list[tuple[str, str]] = []

    def link(self, text: str, url: str) -> int | None:
        if not url.startswith("https://"):
            return None
        for i, (_, u) in enumerate(self.links, 1):
            if u == url:
                return i
        self.links.append((text, url))
        return len(self.links)

    def pic(self, url: str, alt: str) -> int | None:
        if not url.startswith("https://"):
            return None
        self.pics.append((url, alt))
        return len(self.pics)


def test_tells_status_pages_and_x_hosts():
    assert x.status_id("https://x.com/neko/status/1858000000000000001/photo/1") == "1858000000000000001"
    assert x.status_id("https://twitter.com/i/web/status/42") == "42"
    assert x.status_id("https://x.com/home") is None
    assert x.status_id("https://example.test/neko/status/1") is None  # 别家网址里碰巧有 status
    assert x.is_x("https://mobile.x.com/neko") and x.is_x("https://twitter.com/")
    assert not x.is_x("https://notx.com/") and not x.is_x("https://x.com.example.test/")
    assert x.is_notifications("https://x.com/notifications") and x.is_notifications("https://twitter.com/notifications/mentions")
    assert not x.is_notifications("https://x.com/notifications2") and not x.is_notifications("https://example.test/notifications")
    # 打开的那条：它自己的时间链接指着这一条
    assert x.focal("42") == 'article[data-testid="tweet"]:has(a[href$="/status/42"] time)'


def test_time_is_tokyo_and_pictures_are_the_large_ones():
    assert x.when("2026-11-20T01:31:00.000Z") == "2026-11-20 10:31"
    assert x.when("2026-11-20T23:59:00+00:00") == "2026-11-21 08:59"
    assert x.when("") == x.when("昨天") == x.when("2026-11-20T01:31") == ""  # 认不出、没带时区的不写
    small = "https://pbs.twimg.com/media/AbC?format=jpg&name=small"
    assert x.big(small) == "https://pbs.twimg.com/media/AbC?format=jpg&name=large"
    assert x.big("https://pbs.twimg.com/media/AbC.jpg") == "https://pbs.twimg.com/media/AbC.jpg?name=large"
    poster = "https://pbs.twimg.com/ext_tw_video_thumb/1/pu/img/v.jpg"
    assert x.big(poster) == poster and x.big("https://example.test/a.jpg?name=small").endswith("small")


def test_a_post_is_laid_out_with_its_own_links_and_pictures():
    nums = Numbers()
    text = x.block(3, POST, "1858000000000000001", nums.link, nums.pic)
    assert text.splitlines() == [
        "【第 3 条·打开的这条】ねこ（@neko） · 2026-11-20 10:31 · 链接 1",
        "今日の猫",
        "かわいい",
        "（带着一个链接：example.test 猫の記事，链接 4）",
        "（没显示全：点开链接 1 看全文）",
        "（引用 @inu：犬もいる）",
        "（图 1；视频，看得到封面：图 2）",
    ]
    assert nums.links == [("第 3 条推（@neko）", POST["url"]), ("@neko 的主页", "https://x.com/neko"),
                          ("#猫", "https://x.com/hashtag/猫"), ("第 3 条推带的链接：example.test 猫の記事", "https://t.co/abc")]
    assert nums.pics == [("https://pbs.twimg.com/media/AbC?format=jpg&name=large", "第 3 条推的图（画像）"),
                         (POST["posters"][0]["url"], "第 3 条推的视频封面")]
    # 不是打开的那条就不标；同一个作者的主页还是那个编号
    again = x.block(4, POST | {"url": "https://x.com/neko/status/7"}, "1858000000000000001", nums.link, nums.pic)
    assert again.startswith("【第 4 条】ねこ（@neko）") and nums.link("", "https://x.com/neko") == 2


def test_a_post_with_little_on_it_says_so():
    nums = Numbers()
    bare = {"url": "", "user": "", "text": "", "context": "ねこさんがリポストしました",
            "photos": ["坏的"], "quote": "坏的", "links": None}
    assert x.block(1, bare, None, nums.link, nums.pic).splitlines() == [
        "【第 1 条】（没认出是谁） · ねこさんがリポストしました", "（没有字）"]
    assert nums.links == [] and nums.pics == []
    # 认一条推：有链接按链接，没有链接按作者和字
    assert x.key(POST) == POST["url"]
    assert x.key({"user": "ねこ", "text": "にゃ"}) == "ねこ|にゃ"


def test_page_scripts_carry_the_selector_table():
    for sel in x.S.values():
        assert json.dumps(sel) in x.READ_JS  # 选择器只写在 S 表里，脚本照表取
    assert json.dumps(x.S["tweet"]) in x.READY_JS
    assert "SELECTORS" not in x.READ_JS and "HOST_TEST" not in x.READ_JS


# ---- 动手 ----

STATUS = "https://x.com/neko/status/2"
TIMELINE = "https://x.com/home"
PROFILE = "https://x.com/neko"
MINE = "https://x.com/dfy/status/99"
SENT = "https://x.com/dfy/status/100"
PNG = b"\x89PNG\r\n\x1a\n" + b"cat" * 50


class FakeX:
    """假的 X 页（一个 Driver）：只认 x.py 用到的那几个选择器和脚本，点了照 X 的样子变。
    时间不走：poll 看几次不成立就交回 False。refuse 是 X 不让做时弹的提示（点了不变，弹这句）；
    typo 是打进框里的字变成的样子；grey 是发送按钮一直灰；hang 是点了发送以后写字框一直不收
    （"budget" 是这时总时限到了）；late 是真正做事的那一下点了以后总时限就到了；mine 是打开的这条是她发的（菜单里有删除）。"""

    def __init__(self, url: str = STATUS, *, liked=False, reposted=False, following=False, refuse="", typo="",
                 grey=False, hang=False, link=True, mine=False, logged_in=True, late=False):
        self.at = url
        self.liked, self.reposted, self.following = liked, reposted, following
        self.refuse, self.typo, self.grey, self.hang, self.link, self.mine = refuse, typo, grey, hang, link, mine
        self.logged_in = logged_in
        self.menu = ""  # 开着的菜单：retweet / unretweet / caret
        self.sheet = ""  # 开着的确认：unfollow / delete
        self.box: str | None = None  # 开着的写字框里的字
        self.attached: list[bytes] = []
        self.picked = self.deleted = self.pressed_send = False
        self.late, self.committed = late, False  # committed：真正做事的那一下点过了
        self.notes: list[str] = []
        self.posted = ""
        self.clicks: list[str] = []
        self.went: list[str] = []
        self.sent: list[tuple[str, list[bytes]]] = []

    # 页面上现在有的
    def _present(self) -> set[str]:
        on = set()
        tid = x.status_id(self.at)
        if tid and not self.deleted:
            t = x.focal(tid)
            on |= {t, x.within(t, "unlike" if self.liked else "like"), x.within(t, "reply"),
                   x.within(t, "unretweet" if self.reposted else "retweet"), x.within(t, "caret"),
                   x.within(t, "unfollow" if self.following else "follow")}
        if self.at == PROFILE:
            on |= {x.S["profile"], x.within(x.S["head_actions"], "unfollow" if self.following else "follow")}
        on |= {"retweet": {x.S["retweet_confirm"]}, "unretweet": {x.S["unretweet_confirm"]},
               "caret": {x.PICKED} if self.picked else set()}.get(self.menu, set())
        if self.sheet:
            on.add(x.S["confirm"])
        if self.box is not None:
            on |= {x.S["box"], x.S["send"], x.S["file"]} | ({x.S["attached"]} if self.attached else set())
            if (self.box or self.attached) and not self.grey:
                on.add(x.SEND_READY)
        return on

    def _late(self) -> None:
        if (self.hang == "budget" and self.pressed_send) or (self.late and self.committed):
            raise common.TimeUp("这一步太久了，没做完，当前页没变")  # 和 common.remaining 到点时报的一样

    def url(self) -> str:
        return self.at

    def exists(self, sel: str) -> bool:
        self._late()
        return sel in self._present()

    def text(self, sel: str) -> str:
        return (self.box or "") if sel == x.S["box"] else ""

    def href(self, sel: str) -> str:
        if sel == x.S["toast_link"]:
            return self.posted
        tid = x.status_id(self.at)
        if tid and sel == f'{x.focal(tid)} {x.S["user"]} a[href]':
            return "https://x.com/neko"
        return ""

    def js(self, expression: str):
        self._late()
        if expression == x.SEEN_JS:
            return {"notes": self.notes, "url": self.at}
        assert expression == x.PICK_JS, expression  # 别的脚本 x.py 不该跑
        self.picked = self.menu == "caret" and self.mine
        return self.picked

    def poll(self, check, seconds: float) -> bool:
        return any(check() for _ in range(3))

    def goto(self, url: str) -> None:
        self.went.append(url)
        self.at = url if self.logged_in else "https://x.com/i/flow/login"
        if self.logged_in and url == x.COMPOSE_URL:
            self.box = ""

    def key(self, name: str) -> None:
        raise AssertionError("失败时不按 Escape 收写字框")

    def type(self, text: str) -> None:
        if self.box is not None:
            self.box += self.typo or text

    def upload(self, sel: str, path) -> None:
        assert sel == x.S["file"]
        self.attached.append(Path(path).read_bytes())

    def click(self, sel: str) -> None:
        if sel not in self._present():
            raise ToolError(f"页面上找不到要点的那一个（{sel}）")
        self.clicks.append(sel)
        t = x.focal(x.status_id(self.at) or "0")
        turn = {x.within(t, "like"): ("liked", True), x.within(t, "unlike"): ("liked", False),
                x.S["retweet_confirm"]: ("reposted", True), x.S["unretweet_confirm"]: ("reposted", False),
                x.within(t, "follow"): ("following", True),
                x.within(x.S["head_actions"], "follow"): ("following", True)}
        if sel in turn or sel == x.S["confirm"] and self.sheet == "unfollow":
            self.committed = True
            self.menu = self.sheet = ""
            field, value = turn.get(sel, ("following", False))
            if self.refuse:
                self.notes.append(self.refuse)
            else:
                setattr(self, field, value)
        elif sel in (x.within(t, "retweet"), x.within(t, "unretweet"), x.within(t, "caret")):
            self.menu = sel.rsplit('"', 2)[-2]  # retweet / unretweet / caret
        elif sel in (x.within(t, "unfollow"), x.within(x.S["head_actions"], "unfollow")):
            self.sheet = "unfollow"
        elif sel == x.PICKED:
            self.menu, self.picked, self.sheet = "", False, "delete"
        elif sel == x.S["confirm"]:
            self.committed = True
            self.sheet, self.deleted = "", True
            self.notes.append("Your post was deleted")
        elif sel == x.within(t, "reply"):
            self.box = ""
        elif sel == x.S["send"]:
            self.committed = self.pressed_send = True
            if not self.hang:
                self.sent.append((self.box, self.attached))
                self.box, self.attached = None, []
                self.posted = SENT if self.link else ""
                self.notes.append("Your post was sent.")


def test_like_clicks_once_waits_for_it_to_light_up_and_never_clicks_twice():
    d = FakeX()
    assert x.toggle(d, "like") == {"done": "点了赞", "url": STATUS}
    assert d.liked and d.clicks == [x.within(x.focal("2"), "like")]
    assert x.toggle(d, "like") == {"done": "本来就赞着，没再点", "url": STATUS}  # 点过不再点（再点就是取消了）
    assert len(d.clicks) == 1

    assert x.toggle(d, "unlike")["done"] == "取消了赞" and not d.liked
    assert x.toggle(d, "unlike")["done"] == "本来就没赞，没点" and len(d.clicks) == 2
    # 推文页的网址后面挂着别的（看图）也认得是这一条
    assert x.toggle(FakeX(STATUS + "/photo/1"), "like")["url"] == STATUS


@pytest.mark.parametrize("act", [lambda d: x.toggle(d, "like"), lambda d: x.toggle(d, "repost"),
                                 lambda d: x.toggle(d, "unlike"), lambda d: x.comment(d, "可爱")])
def test_acting_on_a_post_needs_one_opened_first(act):
    d = FakeX(TIMELINE)
    with pytest.raises(ToolError, match="要先在 X 上点开一条推"):
        act(d)
    assert d.clicks == []


def test_a_refusal_is_told_in_x_own_words_with_the_address():
    d = FakeX(refuse="You are over the daily limit for sending posts.")
    with pytest.raises(ToolError) as e:
        x.toggle(d, "like")
    said = str(e.value)
    assert "「You are over the daily limit for sending posts.」" in said and STATUS in said
    assert not any(guess in said for guess in ("限流", "验证"))  # 不猜是限流还是要验证


def test_repost_and_its_undo_each_need_the_confirm():
    d = FakeX()
    t = x.focal("2")
    assert x.toggle(d, "repost")["done"] == "转了这条推" and d.reposted
    assert d.clicks == [x.within(t, "retweet"), x.S["retweet_confirm"]]
    assert x.toggle(d, "unrepost")["done"] == "取消了转推" and not d.reposted
    assert d.clicks[2:] == [x.within(t, "unretweet"), x.S["unretweet_confirm"]]
    assert x.toggle(d, "unrepost")["done"] == "本来就没转，没点" and len(d.clicks) == 4


def test_reply_types_reads_it_back_then_sends():
    d = FakeX()
    assert x.comment(d, " 可爱\n好看 ") == {"done": "回复了这条推", "url": SENT}
    assert d.sent == [("可爱\n好看", [])]
    assert d.clicks == [x.within(x.focal("2"), "reply"), x.S["box"], x.S["send"]]
    with pytest.raises(ToolError, match="没写回复什么"):
        x.comment(FakeX(), "  ")
    # 提示条上没有链接：照实说没拿到
    assert x.comment(FakeX(link=False), "可爱") == {"done": "回复了这条推（没拿到回复的链接）"}


@pytest.mark.parametrize("fake, said", [
    (dict(typo="可"), "框里的字和要发的对不上，没发（框里是：可）"),
    (dict(grey=True), "发送按钮一直是灰的，没发"),
])
def test_nothing_is_sent_when_something_is_off_before_pressing_send(fake, said):
    d = FakeX(**fake)
    with pytest.raises(ToolError, match=said):
        x.comment(d, "可爱")
    assert d.sent == [] and x.S["send"] not in d.clicks  # 写字框留在页上，她离开时自然放弃


@pytest.mark.parametrize("hang", [True, "budget"])
def test_no_answer_after_send_says_it_may_have_gone_out(hang):
    d = FakeX(hang=hang)
    with pytest.raises(Unsure, match="点了「发送」.*写字框收起来.*可能已经发出去了，先看一眼我的主页"):
        x.comment(d, "可爱")


# 每一样真正做事的那一下（点了就收不回来）：（怎么做，那一页，那个按钮）
COMMITS = [
    (lambda d: x.toggle(d, "like"), {}, x.within(x.focal("2"), "like")),
    (lambda d: x.toggle(d, "unlike"), {"liked": True}, x.within(x.focal("2"), "unlike")),
    (lambda d: x.toggle(d, "repost"), {}, x.S["retweet_confirm"]),
    (lambda d: x.toggle(d, "subscribe"), {}, x.within(x.focal("2"), "follow")),
    (lambda d: x.toggle(d, "unsubscribe"), {"url": PROFILE, "following": True}, x.S["confirm"]),
    (lambda d: x.delete(d, MINE), {"url": "about:blank", "mine": True}, x.S["confirm"]),
    (lambda d: x.comment(d, "可爱"), {}, x.S["send"]),
]


@pytest.mark.parametrize("act, page, button", COMMITS)
def test_no_click_when_there_is_no_time_left_to_see_the_result(act, page, button):
    """点之前先看剩的时间够不够等结果：不够就不点，照实说没做（不是说不准）。"""
    d = FakeX(**page)
    with common.budget(1), pytest.raises(ToolError, match="剩下的时间不够等「.*」的结果，没点，这次没做") as e:
        act(d)
    assert not isinstance(e.value, Unsure) and button not in d.clicks and not d.committed


@pytest.mark.parametrize("act, page, button", COMMITS)
def test_running_out_of_time_after_the_click_is_unsure_not_undone(act, page, button):
    """点下去以后等结果时碰上总时限：已经点了，按说不准交回（可能做了），不说"没做完，当前页没变"。"""
    d = FakeX(late=True, **page)
    with pytest.raises(Unsure) as e:
        act(d)
    said = str(e.value)
    assert d.clicks[-1] == button and "到了这一步的时限" in said and "可能" in said and "没做完" not in said


def test_post_goes_to_the_compose_page_and_can_carry_a_picture(tmp_path):
    picture = tmp_path / "picture.png"
    picture.write_bytes(PNG)
    d = FakeX("about:blank")  # 另开的一页
    assert x.post(d, "今天的猫\n\n很困", picture) == {"done": "发出去了", "url": SENT}
    assert d.went == [x.COMPOSE_URL] and d.sent == [("今天的猫\n\n很困", [PNG])]
    assert d.clicks == [x.S["box"], x.S["send"]]
    # 只带图也发得了；什么都没带不发
    assert x.post(FakeX("about:blank"), "", picture)["done"] == "发出去了"
    with pytest.raises(ToolError, match="没写发什么"):
        x.post(FakeX("about:blank"), " ")
    # 没登着：写字框没出来，原样说落到了哪
    with pytest.raises(ToolError, match="写字框没出来，没发.*https://x.com/i/flow/login"):
        x.post(FakeX("about:blank", logged_in=False), "今天的猫")


def test_subscribe_needs_a_post_or_a_profile_open():
    d = FakeX(TIMELINE)
    with pytest.raises(ToolError, match="要先在 X 上点开一条推或一个人的主页"):
        x.toggle(d, "subscribe")
    assert d.clicks == []

    d = FakeX()  # 推文页：关注的是打开的这条推的作者
    assert x.toggle(d, "subscribe") == {"done": "关注了 @neko", "url": "https://x.com/neko"}
    assert d.following and d.clicks == [x.within(x.focal("2"), "follow")]

    d = FakeX(PROFILE)  # 主页：关注的是这个人，取关要确认
    assert x.toggle(d, "subscribe")["done"] == "关注了 @neko"
    assert x.toggle(d, "subscribe")["done"] == "本来就关注着 @neko，没再点"
    assert x.toggle(d, "unsubscribe") == {"done": "取消了关注 @neko", "url": "https://x.com/neko"}
    assert not d.following and d.clicks[1:] == [x.within(x.S["head_actions"], "unfollow"), x.S["confirm"]]
    assert x.toggle(d, "unsubscribe")["done"] == "本来就没关注 @neko，没点" and len(d.clicks) == 3


def test_delete_opens_her_post_and_deletes_it_through_the_menu():
    d = FakeX("about:blank", mine=True)  # 另开的一页
    assert x.delete(d, MINE + "?s=20") == {"done": "删掉了这条推", "url": MINE}
    assert d.went == [MINE] and d.deleted
    assert d.clicks == [x.within(x.focal("99"), "caret"), x.PICKED, x.S["confirm"]]

    d = FakeX("about:blank")  # 菜单里没有删除（不是她发的）：不删
    with pytest.raises(ToolError, match="菜单里没有「删除」，没删"):
        x.delete(d, STATUS)
    assert not d.deleted and x.S["confirm"] not in d.clicks
    d = FakeX("about:blank")
    with pytest.raises(ToolError, match="不是 X 上一条推的链接"):
        x.delete(d, "https://example.test/dfy/status/99")
    assert d.went == []


def test_delete_waits_for_caret_button_rendered_after_tweet():
    """推文外壳先出来、右上角菜单按钮稍后才挂载（12-22 真机撞到）：要等它出来再点，别直接报错。"""
    class LateCaret(FakeX):
        def __init__(self):
            super().__init__("about:blank", mine=True)
            self._caret_checks = 0

        def exists(self, sel: str) -> bool:
            if sel == x.within(x.focal("99"), "caret") and self._caret_checks == 0:
                self._caret_checks += 1
                return False
            return super().exists(sel)

    d = LateCaret()
    assert x.delete(d, MINE) == {"done": "删掉了这条推", "url": MINE}
    assert d.deleted and d.clicks == [x.within(x.focal("99"), "caret"), x.PICKED, x.S["confirm"]]


# ---- 插件上的工具 ----

HANDS = {"like", "comment", "repost", "subscribe", "unlike", "unrepost", "unsubscribe", "post", "delete"}


class HandTab:
    """browser 插件的标签页：她那一页是一个 FakeX（打开哪一页它就在哪），另开的每一页是新的 FakeX。"""

    def __init__(self, **fake):
        self.page = FakeX("about:blank", **fake)
        self.scratches: list[FakeX] = []
        self.fake = fake

    def goto(self, url: str) -> None:
        self.page.at = url

    def back(self) -> None:
        raise ToolError("已经退到头了")

    def read(self) -> dict:
        return {"title": "X", "url": self.page.at, "text": "", "links": [], "images": [],
                "x": {"posts": [], "head": ""}}

    def scroll(self) -> dict:
        return self.read() | {"moved": False}

    @contextmanager
    def driving(self):
        yield self.page

    @contextmanager
    def scratch(self):
        self.scratches.append(FakeX("about:blank", **self.fake))
        yield self.scratches[-1]


def test_the_hands_are_writes_and_off_unless_let_on():
    listing = McpPlugins({"browser": build_server(HandTab())}).list_tools()
    tools = {t["name"]: t["meta"]["dfy"] for t in listing["browser"]["tools"]}
    hands = {n for n, d in tools.items() if d.get("level") == "write"}
    on_any_page = {"press", "fill", "point", "drag", "wheel", "keys", "steps"}  # 一般网页上的按、填，和照画面动鼠标、敲键盘
    assert hands == HANDS | on_any_page
    assert all(tools[n]["label"] == "在 X 上动手" and tools[n]["describe"] for n in HANDS)
    assert all(tools[n]["label"] == "在网页上动手" for n in on_any_page)
    declared, skipped = tools_from(listing)
    assert set(skipped) == {f"browser_{n}" for n in hands} and all("默认关闭" in why for why in skipped.values())
    assert not {d.name for d in declared} & hands


def test_hands_on_her_page_need_a_page_open_post_and_delete_do_not():
    tab = HandTab()
    p = McpPlugins({"browser": build_server(tab)})
    r = p.call("browser", "like", {})
    assert r["is_error"] and "先在 X 上点开一条推" in r["text"]

    assert not p.call("browser", "open", {"url": STATUS})["is_error"]
    r = p.call("browser", "like", {})
    assert not r["is_error"] and (r["text"], r["structured"]) == ("点了赞", {"url": STATUS}) and tab.page.liked  # 和 B 站、油管同一个样子
    r = p.call("browser", "comment", {"text": "可爱"})
    assert (r["text"], r["structured"]) == ("回复了这条推", {"url": SENT}) and tab.scratches == []

    r = p.call("browser", "post", {"text": "今天的猫"})  # 发帖在另开的一页上，她那一页不动
    assert (r["text"], r["structured"]) == ("发出去了", {"url": SENT})
    assert [s.went for s in tab.scratches] == [[x.COMPOSE_URL]] and tab.page.at == STATUS
    r = p.call("browser", "post", {"text": "今天的猫", "where": "B站"})
    assert r["is_error"] and "只能在 X 上发帖" in r["text"] and len(tab.scratches) == 1

    r = p.call("browser", "delete", {"url": MINE})
    assert r["is_error"] and "菜单里没有「删除」" in r["text"]  # 不是她发的
    tab.fake["mine"] = True
    gone = p.call("browser", "delete", {"url": MINE})
    assert (gone["text"], gone["structured"]) == ("删掉了这条推", {"url": MINE})
    assert tab.scratches[-1].went == [MINE] and tab.page.at == STATUS


def test_after_pressing_send_with_no_answer_the_plugin_says_unsure():
    """点了发送、没等到写字框收起来：插件交回的是"说不准"（结构化结果标 unsure），身体照可能已经发出去了记。
    点之前出的问题照旧是没做成。"""
    p = McpPlugins({"browser": build_server(HandTab(hang=True))})
    r = p.call("browser", "post", {"text": "今天的猫"})
    assert r["is_error"] and "可能已经发出去了" in r["text"] and r["structured"] == {"unsure": True}
    r = McpPlugins({"browser": build_server(HandTab(grey=True))}).call("browser", "post", {"text": "今天的猫"})
    assert r["is_error"] and "发送按钮一直是灰的" in r["text"] and not (r["structured"] or {}).get("unsure")


def test_a_picture_that_is_not_one_is_not_posted():
    tab = HandTab()
    p = McpPlugins({"browser": build_server(tab)})
    for picture in ({"data": "不是 base64", "type": "image/png"},
                    {"data": base64.b64encode(b"<svg/>").decode(), "type": "image/png"}):
        r = p.call("browser", "post", {"text": "今天的猫", "picture": picture})
        assert r["is_error"] and "没发" in r["text"]
    assert tab.scratches == []
