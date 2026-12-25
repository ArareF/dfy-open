"""只在内存里演练油管页面。借用真实的登录、按钮确证与说不准逻辑。"""

from contextlib import contextmanager

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from plugins.common import Unsure
from plugins.social import youtube as yt
from plugins.youtube import hands

VIDEO = "https://www.youtube.com/watch?v=abcdefghijk"
LINK = VIDEO + "&lc=Root.2"


def row(lc, author="@对方", body="同一句话"):
    return dict(id=lc, author=author, body=body, liked="false")


class Site:
    def __init__(self):
        self.channel = "@她"
        self.rows = [row("Root"), *(row(f"Root.{n}") for n in range(1, 12))]
        self.notices = [
            {"text": "Ada replied to your comment: Hi", "url": LINK},
            {"text": "Recommended: A mentioned you", "url": LINK},
            {"text": "Uploads replied: example", "url": VIDEO},
            {"text": "Ada replied: Hi", "url": LINK},
            {"text": "Bob mentioned you in a comment", "url": VIDEO + "&lc=Bob"},
        ]
        self.sent_by = self.channel
        self.reply_label = "返信"
        self.offline = False
        self.actions = []

    @contextmanager
    def scratch(self):
        yield self

    def goto(self, url):
        self.at = url
        self.editing = False
        self.limit = 1
        self.box = ""

    def url(self):
        return self.at

    def exists(self, sel):
        return {hands.AVATAR: bool(self.channel), hands.SIGN_IN: not self.channel,
                yt._HANDLE: True, yt._BELL: True, yt._BOX: self.editing}.get(sel, False)

    def text(self, sel):
        return {yt._HANDLE: self.channel, yt._BOX: self.box, yt._SUBMIT: ""}[sel]

    def key(self, key):
        assert key == "Escape"

    def type(self, text):
        self.box += text

    def js(self, script):
        if script in (hands.SCROLL_TO_COMMENTS, hands.NOTICE_JS):
            return ""
        if script == yt._NOTICES:
            return self.notices[:self.limit]
        if script == yt._REPLY_LABEL:
            return self.reply_label
        if script == yt._SCROLL_NOTICES and self.offline:
            raise ToolError("断线")
        if script in (yt._SCROLL_NOTICES, yt._SCROLL_MORE):
            self.limit += 10
            return
        assert script.startswith(yt._READ)
        return dict(rows=[r.copy() for r in self.rows[:self.limit]], more=self.limit < len(self.rows),
                    editing=self.editing)

    def click(self, sel):
        if sel in (hands.AVATAR, yt._BELL, yt._BOX):
            return
        if sel == yt._MORE:
            self.limit += 5
            return
        if sel == yt._SUBMIT:
            self.actions.append(self.box)
            self.editing = False
            self.rows.insert(1, row("Root.new", self.sent_by, self.box))
            return
        assert sel.startswith('[data-dfy-yt-id="Root.2"] ')
        if sel.endswith("#reply-button-end button"):
            self.editing = True
            self.box = "@对方 "
            return
        assert sel.endswith("#like-button button")
        self.actions.append("切换赞")
        item = self.rows[2]
        item["liked"] = "true" if item["liked"] == "false" else "false"


@pytest.fixture
def site(monkeypatch):
    site = Site()
    monkeypatch.setattr(yt, "Chromium", lambda *a: site)
    monkeypatch.setattr(hands, "_until", lambda check, seconds: bool(check()))
    return site


def test_notifications_and_channel(site):
    notices = yt.poll()
    assert [(r["kind"], r["url"]) for r in notices] == [("回复", LINK), ("提及", VIDEO + "&lc=Bob")]
    assert notices == yt.poll()
    site.offline = True
    with pytest.raises(yt.PartialPoll) as partial:
        yt.poll()
    assert partial.value.items == notices[:1]
    jp = yt._items([{"text": "あめ さんがあなたのコメントに返信しました：こんにちは", "url": LINK},
                    {"text": "おすすめ：コメントに返信しました", "url": LINK}], site.channel)
    assert [(r["kind"], r["url"]) for r in jp] == [("回复", LINK)]
    site.channel = "@另一个号"
    with pytest.raises(ToolError, match="换了油管频道"):
        yt.thread(notices[0])
    site.channel = ""
    with pytest.raises(ToolError, match="没登着油管"):
        yt.poll()
    assert not site.actions


def test_links_pages_and_missing_comment(site):
    with pytest.raises(ToolError):
        yt.from_url("https://evil.example/watch?v=abcdefghijk&lc=Root")
    with pytest.raises(ToolError):
        yt.from_url(LINK + "&lc=Root")
    item = yt.from_url("https://youtu.be/abcdefghijk")
    assert item["url"] == VIDEO
    roots = yt.thread(item)
    assert roots["targets"][0]["url"] == VIDEO + "&lc=Root" and roots["more"]
    first = yt.thread(yt.from_url(LINK))
    second = yt.thread(yt.from_url(LINK), 2)
    assert first["more"] and not second["more"]
    for page in (first, second):
        assert page["targets"][0]["url"] == VIDEO + "&lc=Root"
        assert page["targets"][1]["url"] == LINK
        assert len(page["targets"]) <= 20
    others = [r["url"] for page in (first, second) for r in page["targets"][2:]]
    assert others == [VIDEO + "&lc=" + r["id"] for r in site.rows[1:] if r["id"] != "Root.2"]
    site.rows.pop(2)
    with pytest.raises(ToolError, match="没显示指定"):
        yt.thread(yt.from_url(LINK))
    assert not site.actions


def test_exact_reply_and_idempotent_toggle(site):
    target = yt.thread(yt.poll()[0])["targets"][1]
    yt.act(target, "点赞")
    assert "已经" in yt.act(target, "点赞")["text"]
    yt.act(target, "取消赞")
    assert "本来" in yt.act(target, "取消赞")["text"]
    done = yt.act(target, "回复", "你好")
    assert done["url"] == VIDEO + "&lc=Root.new"
    assert site.actions == ["切换赞", "切换赞", "@对方 你好"]


def test_changed_target_does_not_post_and_unconfirmed_is_unsure(site):
    target = yt.thread(yt.from_url(LINK))["targets"][1]
    site.reply_label = "キャンセル"
    with pytest.raises(ToolError, match="按钮对不上"):
        yt.act(target, "回复", "你好")
    site.reply_label = "Reply"
    site.channel = "@他"
    with pytest.raises(ToolError, match="换了油管频道"):
        yt.act(target, "回复", "你好")
    site.channel = "@她"
    site.rows[2]["body"] = "编辑了"
    with pytest.raises(ToolError, match="不一样"):
        yt.act(target, "点赞")
    assert not site.actions
    target = yt.thread(yt.from_url(LINK))["targets"][1]
    site.sent_by = "@别人"
    site.rows.insert(3, row("Root.old", "@她", "@对方 你好"))
    with pytest.raises(Unsure):
        yt.act(target, "回复", "你好")
    assert site.actions == ["@对方 你好"]
