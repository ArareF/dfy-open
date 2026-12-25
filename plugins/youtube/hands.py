"""油管动手：在工作室里那个登着她账号的 chromium 上另开一页，点按钮、打字，做完整页关掉。

另开一页由 plugins/browser/cdp.py 的 Chromium.scratch 给（__main__ 里接上）。交出来的页这里只用这几样：
js、url、exists、text、href、goto、click、type（按选择器找元素，点的是真鼠标）。测试换成假的页。
浏览器里登着的谷歌号是另导进去的一份 cookie（plugins.browser.login），不和 yt-dlp 那份共用。

- 打开的页一律带 hl=en：按钮上的字是英文，认状态（订没订上）、认菜单里的哪一项靠这些字。
- 打开以后先认落到哪：不是油管的页就是谷歌要验证；右上角没头像就是没登着。
- 点之前先看状态：点过的赞不再点（再点就是取消了），本来没赞的不取消，订着的不再订。
- 真正做事的那一下经 _click_then：剩下的时间不够等结果就不点；点了以后在 SETTLE_SECONDS 里等结果
  （赞亮了、订上了、评论列表最上面出现她这条、那条评论没了）。没等到，就带上油管的提示原话说"可能没发出去，也可能发了"
  （做没做成说不准，common.Unsure）。

页面上要找的元素全写成常量集中在下面，都还没在真页面上核对过（待真机核对）。

只看浏览器里登没登着：python -m plugins.youtube.hands --check
"""

import json
import os
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

from mcp.server.mcpserver.exceptions import ToolError

from plugins.common import TimeUp, Unsure, remaining

from .api import VIDEO_ID, watch_url

SETTLE_SECONDS = 8.0  # 点了以后最多等多久结果出来（先拍的数，待真机量）
LOAD_SECONDS = 10.0  # 打开以后最多等多久要找的元素出来（先拍的数，待真机量）
MARGIN_SECONDS = 2.0  # 点之前除了等结果，还要留出读提示、关页的时间
POLL_SECONDS = 0.3
HOME = "https://www.youtube.com/"
YT_HOSTS = ("www.youtube.com", "youtube.com", "m.youtube.com")  # 落到别处就是被谷歌拦去验证了

# ---- 页面上要找的元素（hl=en 的桌面版，全部待真机核对） ----
AVATAR = "ytd-masthead #avatar-btn"  # 右上角的头像：登着才有
SIGN_IN = 'ytd-masthead a[href^="https://accounts.google.com/ServiceLogin"]'  # 没登着时右上角的 Sign in
LIKE = "ytd-watch-metadata like-button-view-model button"  # 视频下面的赞
LIKED = LIKE + '[aria-pressed="true"]'  # 点过的赞
SUBSCRIBE = "#page-header yt-subscribe-button-view-model button"  # 频道页上的订阅按钮
SUBSCRIBED_WORD = "Subscribed"  # 订着时按钮上的字（没订是 Subscribe）
UNSUBSCRIBE_WORD = "Unsubscribe"  # 订着时点按钮弹出的菜单里那一项
CONFIRM = "yt-confirm-dialog-renderer #confirm-button button"  # 确认对话框上的那个按钮（取消订阅、删评论）
COMMENTS = "ytd-comments#comments"  # 评论区：滚到跟前才加载
COMMENTS_OFF = "ytd-comments#comments ytd-message-renderer"  # 评论区关了时那一句（Comments are turned off）
COMMENT_OPEN = "ytd-comments #simplebox-placeholder"  # Add a comment…：点了才展开写字框
CREATE_CHANNEL = "ytd-channel-creation-dialog-renderer"  # 没频道的号点写字框，弹出来要先建频道
COMMENT_BOX = "ytd-comments ytd-commentbox #contenteditable-root"  # 写字框
COMMENT_SEND = "ytd-comments ytd-commentbox #submit-button button"  # 写字框下面的 Comment
THREAD = "ytd-comments ytd-comment-thread-renderer"  # 评论列表里的一条；按选择器找到的是最上面那条
THREAD_TEXT = THREAD + " #content-text"
THREAD_LINK = THREAD + " #published-time-text a"  # 那条评论的时间，链接带 lc=（这一条自己的编号）
THREAD_MENU = THREAD + " #action-menu button"  # 那条评论右边的三个点
MENU_ITEMS = ("tp-yt-iron-dropdown ytd-menu-service-item-renderer, tp-yt-iron-dropdown ytd-menu-navigation-item-renderer, "
              "tp-yt-iron-dropdown yt-list-item-view-model")  # 弹出菜单里的一项
DELETE_WORD = "Delete"  # 自己那条评论的菜单里那一项
NOTICES = "tp-yt-paper-toast, yt-notification-action-renderer, tp-yt-paper-dialog"  # 油管弹的提示和对话框

HIT_ATTR = "data-dfy-hit"
HIT = f"[{HIT_ATTR}]"  # mark_js 按字找到、标上的那一项


def mark_js(css: str, word: str) -> str:
    """一段脚本：在 css 里找看得见、字正好是 word 的第一个，标上 HIT_ATTR（点它用 HIT），交回找没找到。
    菜单里的项只能按字认（hl=en）。"""
    return (f"(() => {{ for (const e of document.querySelectorAll('{HIT}')) e.removeAttribute('{HIT_ATTR}');"
            f" const hit = [...document.querySelectorAll({json.dumps(css)})]"
            f".find(e => e.getClientRects().length && e.innerText.trim() === {json.dumps(word)});"
            f" if (hit) hit.setAttribute('{HIT_ATTR}', ''); return !!hit; }})()")


# 把评论区滚到跟前（它这才加载）
SCROLL_TO_COMMENTS = f"document.querySelector({json.dumps(COMMENTS)})?.scrollIntoView()"
# 油管这会儿弹着的提示和对话框，原话
NOTICE_JS = (f"[...document.querySelectorAll({json.dumps(NOTICES)})].filter(e => e.getClientRects().length)"
             r".map(e => e.innerText.replace(/\s+/g, ' ').trim()).filter(Boolean).join(' / ').slice(0, 300)")


class HandsError(RuntimeError):
    """没做成：原因照实交回她。点了却没等到结果的不是这个，是 common.Unsure（说不准）。"""


class Hands:
    """scratch：每次调用另开一页的 contextmanager（Chromium.scratch），交出来的页做完就关。"""

    def __init__(self, scratch: Callable):
        self._scratch = scratch

    def check(self) -> str:
        with self._open(HOME):
            return "浏览器里登着油管"

    def like(self, video_id: str, on: bool = True) -> str:
        """点赞（on=False 是取消）。交回做了什么的一句话。"""
        with self._open(watch_url(video_id)) as page:
            _wait(page, LIKE, "赞的按钮")
            if page.exists(LIKED) == on:
                return "本来就点过赞了" if on else "本来就没点赞"
            _click_then(page, LIKE, lambda: page.exists(LIKED) == on, "赞" if on else "取消赞")
            return "点了赞" if on else "取消了赞"

    def subscribe(self, channel_url: str, on: bool = True) -> str:
        """订阅频道（on=False 是取消），一律到频道页去订。交回做了什么的一句话。"""
        with self._open(channel_url) as page:
            _wait(page, SUBSCRIBE, "订阅按钮")
            if _subscribed(page) == on:
                return "本来就订阅着" if on else "本来就没订阅"
            if on:
                _click_then(page, SUBSCRIBE, lambda: _subscribed(page), "订阅")
                return "订阅了"
            page.click(SUBSCRIBE)  # 订着时点它是弹出菜单
            _pick(page, UNSUBSCRIBE_WORD, "订阅按钮的菜单里没有取消订阅，这次没做")
            _wait(page, CONFIRM, "确认取消订阅的按钮")
            _click_then(page, CONFIRM, lambda: not _subscribed(page), "确认取消订阅")
            return "取消了订阅"

    def comment(self, video_id: str, text: str) -> str:
        """在这个视频下面发一条评论，交回这一条的链接（带 lc=）；没拿到是空的（不拿视频的链接充数：
        身体把交回的链接当成她发的那一条，「删掉」照它认）。"""
        with self._open(watch_url(video_id)) as page:
            if not _until(lambda: _scrolled(page) and (page.exists(COMMENT_OPEN) or page.exists(COMMENTS_OFF)),
                          LOAD_SECONDS):
                raise HandsError(f"评论区没出来{_notice(page)}，这次没发")
            if page.exists(COMMENTS_OFF):
                raise HandsError(f"这个视频的评论区关了（油管说：{page.text(COMMENTS_OFF).strip()[:200]}），没发")
            page.click(COMMENT_OPEN)
            if not _until(lambda: page.exists(COMMENT_BOX) or page.exists(CREATE_CHANNEL), LOAD_SECONDS):
                raise HandsError(f"写字框没出来{_notice(page)}，这次没发")
            if page.exists(CREATE_CHANNEL):
                raise HandsError("这个号还没有油管频道，评论要先建一个（频道名是公开的，要他定），这次没发")
            page.click(COMMENT_BOX)
            page.type(text)
            typed = page.text(COMMENT_BOX)
            if _same(typed) != _same(text):
                raise HandsError(f"写字框里的字和要发的对不上（框里是「{typed.strip()[:100]}」），没发")
            before = _top_link(page)
            _click_then(page, COMMENT_SEND, lambda: _top_link(page) not in ("", before)
                        and _same(page.text(THREAD_TEXT)) == _same(text), "发送评论")
            lc = parse_qs(urlsplit(_top_link(page)).query).get("lc", [""])[0]
            return f"{watch_url(video_id)}&lc={lc}" if lc else ""

    def delete(self, url: str) -> None:
        """删掉她自己发的一条评论：打开带 lc= 的链接（那条顶到评论区最上面），菜单里点删除，再确认。"""
        lc = _lc_of(url)
        if lc is None:
            raise HandsError(f"删的要是我在油管发的那条评论的链接（视频链接带 lc=）：{url[:200]}")
        with self._open(url) as page:
            if not _until(lambda: _scrolled(page) and _top_is(page, lc), LOAD_SECONDS):
                raise HandsError(f"打开链接以后没找到那条评论（可能已经删了）{_notice(page)}，这次没删")
            page.click(THREAD_MENU)
            _pick(page, DELETE_WORD, "那条评论的菜单里没有删除（可能不是我发的），这次没删")
            _wait(page, CONFIRM, "确认删除的按钮")
            _click_then(page, CONFIRM, lambda: not _top_is(page, lc), "确认删除")

    @contextmanager
    def _open(self, url: str):
        """另开一页打开 url（带 hl=en），先认落到哪：不是油管就是谷歌要验证；没头像就是没登着。"""
        with self._scratch() as page:
            page.goto(_en(url))
            at = page.url()
            if (urlsplit(at).hostname or "") not in YT_HOSTS:
                raise HandsError(f"打开油管落到了 {at[:200]}：谷歌要验证，这次没做")
            if not _until(lambda: page.exists(AVATAR) or page.exists(SIGN_IN), LOAD_SECONDS) \
                    or not page.exists(AVATAR):
                raise HandsError("浏览器里没登着油管（右上角没有头像），这次没做：要他把谷歌号的 cookie 导进浏览器")
            yield page


def _click_then(page, sel: str, done: Callable[[], bool], doing: str) -> None:
    """真正做事的那一下：剩下的时间不够等结果就不点；点了在 SETTLE_SECONDS 里等 done 成立，
    没等到（或者等的时候浏览器出了错），带上油管的提示原话说"可能没发出去，也可能发了"（Unsure）。"""
    need = SETTLE_SECONDS + MARGIN_SECONDS
    if remaining(need) < need:
        raise HandsError(f"这一步剩下的时间不够等「{doing}」的结果，没点，这次没做")
    page.click(sel)
    try:
        if _until(done, SETTLE_SECONDS):
            return
        why = f"{SETTLE_SECONDS:g} 秒里没等到结果{_notice(page)}"
    except TimeUp:  # 已经点了：不是"没做完"
        why = "等结果的时候到了这一步的时限"
    except ToolError as e:
        why = f"之后没看到结果（{e}）"
    raise Unsure(f"点了「{doing}」，{why}：可能没发出去，也可能发了，先看一眼再决定要不要重来")


def _until(check: Callable[[], bool], seconds: float) -> bool:
    """隔一会儿看一次，成立了就交回 True；等满 seconds（不超过这次调用的总时限）还不成立是 False。"""
    deadline = time.monotonic() + remaining(seconds)
    while True:
        if check():
            return True
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(POLL_SECONDS, left))


def _wait(page, sel: str, what: str) -> None:
    if not _until(lambda: page.exists(sel), LOAD_SECONDS):
        raise HandsError(f"页面上没找到{what}{_notice(page)}：油管可能改了样子，这次没做")


def _pick(page, word: str, missing: str) -> None:
    """弹出的菜单里按字找到那一项，点它。"""
    if not _until(lambda: bool(page.js(mark_js(MENU_ITEMS, word))), LOAD_SECONDS):
        raise HandsError(missing)
    page.click(HIT)


def _notice(page) -> str:
    try:
        said = str(page.js(NOTICE_JS) or "").strip()
    except ToolError:
        return ""
    return f"（油管提示：{said}）" if said else "（油管没给提示）"


def _scrolled(page) -> bool:
    """把评论区滚到跟前，好让它加载（每看一次滚一次）。"""
    page.js(SCROLL_TO_COMMENTS)
    return True


def _subscribed(page) -> bool:
    return SUBSCRIBED_WORD in page.text(SUBSCRIBE)


def _top_link(page) -> str:
    """评论区最上面那条的链接；还没有评论是空的。"""
    return page.href(THREAD_LINK) if page.exists(THREAD_LINK) else ""


def _top_is(page, lc: str) -> bool:
    return bool(lc) and lc in parse_qs(urlsplit(_top_link(page)).query).get("lc", ())


def _same(text: str) -> str:
    return " ".join(text.split())


def _en(url: str) -> str:
    """同一个地址换成 hl=en。"""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "hl"] + [("hl", "en")]
    return urlunsplit(parts._replace(query=urlencode(query)))


def _lc_of(url: str) -> str | None:
    """她发的那条评论的链接里的评论编号（watch?v=…&lc=…）；不是这种链接是 None。"""
    parts = urlsplit(url.strip())
    query = parse_qs(parts.query)
    lc = query.get("lc", [""])[0]
    if (parts.hostname or "") not in YT_HOSTS or not VIDEO_ID.fullmatch(query.get("v", [""])[0]) or not lc:
        return None
    return lc


def main() -> None:
    if "--check" not in sys.argv[1:]:
        print("用法：python -m plugins.youtube.hands --check（只看浏览器里登没登着油管）", file=sys.stderr)
        sys.exit(2)
    from plugins.browser.cdp import Chromium

    try:
        print(Hands(Chromium(os.environ.get("BROWSER_CDP", "http://127.0.0.1:9223")).scratch).check())
    except (HandsError, ToolError) as e:
        print(e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
