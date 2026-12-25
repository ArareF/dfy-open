"""X 的收件、翻回复、选定某条互动。复用「逛」的假标签页，不开浏览器。"""

from contextlib import nullcontext

import pytest

from plugins.browser import x
from plugins.common import ToolError, Unsure
from plugins.social import PartialPoll
from plugins.social import x as social
from tests.test_x import FakeX, POST, SENT


def post(n, text, author="neko", to=""):
    return POST | {"url": f"https://x.com/{author}/status/{n}", "author": f"https://x.com/{author}",
                   "recipients": [f"https://x.com/{to}"] if to else [], "text": text, "cut": False}


class Page(FakeX):
    account = "alice"
    matches = 1

    def __init__(self):
        super().__init__()
        self.pages = []
        self.index = 0

    def goto(self, url):
        super().goto(url)
        self.pressed_send = False
        self.index = 0

    def href(self, sel):
        if sel == x.S["account"]:
            return "https://x.com/" + self.account if self.logged_in else ""
        return super().href(sel)

    def exists(self, sel):
        if sel == x.S["account"]:
            return self.logged_in
        if sel == x.S["tweet"]:
            return bool(self.pages[self.index])
        if sel == x.S["empty"]:
            return not self.pages[self.index]
        return super().exists(sel)

    def js(self, expression):
        if expression == x.READ_JS:
            return {"posts": self.pages[self.index]}
        if expression == social._SCROLL:
            self.index = min(len(self.pages) - 1, self.index + 1)
            return
        if expression.startswith("document.querySelectorAll("):
            return self.matches
        return super().js(expression)


@pytest.fixture
def tab(monkeypatch):
    d = Page()
    monkeypatch.setattr(social, "_scratch", lambda: nullcontext(d))
    return d


def test_read_mentions_and_direct_replies_ignores_recommendations_and_repeated_rows(tab):
    reply = post(5, "来啦", to="ALICE") | {"time": "2026-11-21T01:31:00.000Z"}
    tab.pages = [[post(3, "早上好 @Alice！"), post(4, "@alice2 只是同名前缀")],
                 [reply, post(3, "早上好 @Alice！"), post(2, "@Alice", author="alice")],
                 [post(1, "推荐", to="someone")]]
    items = social.poll()
    assert [(p["id"], p["kind"]) for p in items] == [("5", "回复"), ("3", "提及")]
    assert tab.went == [social.MENTIONS] and not tab.clicks
    tab.pages = [[]]
    assert social.poll() == []
    tab.logged_in = False
    with pytest.raises(ToolError, match="登录"):
        social.poll()


def test_poll_keeps_verified_rows_if_account_changes_while_scrolling(tab, monkeypatch):
    tab.pages = [[post(5, "第一屏", to="alice"), post(4, "推荐")],
                 [post(3, "第二屏 @alice")], [post(2, "别的号", to="alice")]]
    js = tab.js

    def switch(expression):
        result = js(expression)
        if expression == social._SCROLL and tab.index == 2:
            tab.account = "bob"
        return result

    monkeypatch.setattr(tab, "js", switch)
    with pytest.raises(PartialPoll, match="账号换了") as partial:
        social.poll()
    assert [(v["account"], v["id"]) for v in partial.value.items] == [("alice", "5"), ("alice", "3")]
    assert not tab.clicks


def test_long_conversation_keeps_every_context_row_and_does_not_cut_the_body(tab):
    opened = post(42, "这条很长" * 600)
    parents = [post(n, f"上文 {n}") for n in range(1, 22)]
    tab.pages = [[*parents, opened]]
    item = social.from_url(opened["url"])
    first, last = social.thread(item), social.thread(item, 2)
    assert len(first["targets"]) == social.MAX_TARGETS and first["more"] and not last["more"]
    assert opened["text"] in first["text"]
    assert [t["url"] for p in (first, last) for t in p["targets"][1:]] == [p["url"] for p in parents]


def test_thread_carries_opened_post_and_only_related_replies_and_acts_on_selected_url(tab, monkeypatch):
    monkeypatch.setattr(social, "PAGE_SIZE", 1)
    opened, first, second = post(2, "为什么", to="alice"), post(3, "第一条", "sora", to="neko"), post(4, "第二条", to="sora")
    tab.pages = [[post(1, "上文", "alice"), opened, first], [first, second, post(5, "推荐")]]
    item = social.from_url("https://twitter.com/neko/status/2?s=20")
    a, b = social.thread(item), social.thread(item, 2)
    assert a["more"] and not b["more"]
    assert [t["url"] for t in a["targets"]] == [opened["url"], tab.pages[0][0]["url"], first["url"]]
    assert [t["url"] for t in b["targets"]] == [opened["url"], second["url"]]
    assert "推荐" not in b["text"] and not tab.clicks
    target = b["targets"][-1]
    tab.pages = [[second]]
    social.act(target, "点赞")
    assert tab.liked and tab.clicks == [x.within(x.focal("4"), "like")]
    social.act(target, "取消赞")
    assert not tab.liked
    assert social.act(target, "回复", "我明白啦")["url"] == SENT
    assert tab.sent == [("我明白啦", [])] and tab.went[-1] == second["url"]
    tab.hang = "budget"
    with pytest.raises(Unsure):
        social.act(target, "回复", "另一句")
    assert tab.clicks.count(x.S["send"]) == 2

    def lost_click(selector):
        raise ToolError("刚点下就失去了连接")

    tab.hang = False
    monkeypatch.setattr(tab, "click", lost_click)
    with pytest.raises(Unsure):
        social.act(target, "点赞")


def test_bad_link_wrong_account_and_ambiguous_or_deleted_targets_never_click(tab):
    with pytest.raises(ToolError):
        social.from_url("https://x.com.example.test/neko/status/5")
    with pytest.raises(ToolError):
        social.from_url("https://x.com/neko/status/5bad")
    tab.pages = [[post(5, "来啦", to="alice")]]
    item = social.poll()[0]
    target = social.thread(item)["targets"][0]
    tab.account = "bob"
    with pytest.raises(ToolError, match="账号换了"):
        social.act(target, "回复", "不应发")
    tab.account, tab.matches = "alice", 2
    with pytest.raises(ToolError, match="认不准"):
        social.act(target, "点赞")
    tab.matches = 1
    original = tab.pages[0][0]
    for changed in ({"author": "https://x.com/another"}, {"text": "改过的字"}):
        tab.pages = [[original | changed]]
        with pytest.raises(ToolError, match="变了"):
            social.act(target, "回复", "不应发")
    tab.pages = [[post(7, "别的推")]]
    with pytest.raises(ToolError, match="认不出"):
        social.act(target, "点赞")
    assert not tab.clicks
