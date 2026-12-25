"""油管社交收件：借工作室的浏览器读通知、评论和回复。只有 act 动手，不调未公开的接口。"""

import json
import os
import re
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

from mcp.server.mcpserver.exceptions import ToolError

from plugins.browser.cdp import Chromium
from plugins.common import Unsure, budget
from plugins.youtube import hands
from plugins.youtube.api import VIDEO_ID, watch_url

from . import PartialPoll

# 即使网址带 hl=en，登录后的页面也可能是日文。只认头像菜单里的当前频道。
_PAGE_SIZE = 8  # 长评论还可分段，另带主评论和点进来的那条回复。
_HANDLE = "ytd-active-account-header-renderer #channel-handle"
_BELL = "ytd-notification-topbar-button-renderer button"
_NOTICES = r"""(() => {
  const cards = [...document.querySelectorAll('ytd-notification-renderer, ytd-comment-notification-renderer')]
      .filter(e => e.getClientRects().length);
  if (!cards.length) {
    const menu = [...document.querySelectorAll('ytd-multi-page-menu-renderer')].find(e => e.getClientRects().length);
    const promo = menu?.querySelector('ytd-background-promo-renderer');
    if (promo?.getClientRects().length && promo.innerText.trim().startsWith('通知をオンにしましょう')
        && !promo.querySelector('a,button')) return [];
    return /no notifications|your notifications live here|通知はありません/i.test(menu?.innerText || '') ? [] : null;
  }
  return cards.map(e => ({text: e.innerText.trim(), url: e.querySelector('a[href*="lc="]')?.href || ''}));
})()"""
_SCROLL_NOTICES = """[...document.querySelectorAll('ytd-notification-renderer, ytd-comment-notification-renderer')]
  .filter(e => e.getClientRects().length).at(-1)?.scrollIntoView({block: 'end'})"""
# 只读通知第一句，避免把推荐标题、评论正文里的「回复」认成通知类型。
_TYPES = (
    ("回复", r"replied(?:\s+to\s+(?:your|you)\b|\s*:)"),
    ("提及", r"mentioned you\b"),
    ("互动", r"(?:liked|hearted|commented on) your (?:comment|reply|video|short)\b"),
)
_TYPES_JA = (
    ("回复", r"(?:あなたの)?(?:コメント|返信)に返信"),
    ("提及", r"(?:コメント|返信|動画|投稿)であなたをメンション"),
    ("互动", r"(?:あなたの)?(?:(?:コメント|返信)に(?:高評価|ハート)|(?:動画|ショート動画)にコメント)"),
)
_ID = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*")
_MORE = "[data-dfy-yt-more]"
_BOX = "[data-dfy-yt-editor] #contenteditable-root"
_SUBMIT = "[data-dfy-yt-editor] #submit-button button"
# button 的 value 常为空。要核对的是她看到的文字。
_REPLY_LABEL = f"document.querySelector({json.dumps(_SUBMIT)})?.innerText.trim()"

# 每次都从显示时间的永久链接定位。先找整串，再在串里逐条找，不能用整页第一个按钮。
_READ = r"""((video, lc) => {
  const visible = e => e.getClientRects().length;
  const all = (e, sel) => [...e.querySelectorAll(sel)].filter(visible);
  const thread = 'ytd-comment-thread-renderer';
  const entry = 'ytd-comment-view-model, ytd-comment-renderer';
  const root = document.querySelector('ytd-comments#comments');
  if (!root) return null;
  for (const a of ['data-dfy-yt-more','data-dfy-yt-editor','data-dfy-yt-id'])
    for (const el of root.querySelectorAll('[' + a + ']')) el.removeAttribute(a);
  const read = e => {
    const href = e.querySelector('#published-time-text a')?.href;
    if (!href) return null;
    const link = new URL(href), id = link.searchParams.get('lc');
    if (link.origin !== location.origin || link.searchParams.get('v') !== video || !id ||
        !/^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*$/.test(id)) return null;
    const author = e.querySelector('#author-text')?.innerText.trim();
    const body = e.querySelector('#content-text')?.innerText.trim();
    if (!author || !body) return null;
    e.setAttribute('data-dfy-yt-id', id);
    const like = e.querySelector('#like-button button');
    return {id, author, body, liked: like?.getAttribute('aria-pressed')};
  };
  const roots = [];
  for (const box of all(root, thread)) {
    const entries = all(box, entry);
    const first = entries.find(e => !e.closest('ytd-comment-replies-renderer, #replies'));
    const head = first && read(first);
    if (!head) continue;
    if (!lc) { roots.push(head); continue; }
    const rows = [head, ...entries.filter(e => e !== first).map(read).filter(Boolean)];
    // 有的通知直接指到折叠着的楼中楼。前缀只用于尝试展开，返回或动手前仍要找到完整编号。
    if (!rows.some(r => r.id === lc) && !lc.startsWith(head.id + '.')) continue;
    const more = all(box, 'ytd-comment-replies-renderer #more-replies button, ' +
      'ytd-comment-replies-renderer ytd-continuation-item-renderer button')
      .find(b => !b.disabled && b.getAttribute('aria-expanded') !== 'true' && !/hide/i.test(b.innerText));
    if (more) more.setAttribute('data-dfy-yt-more', '');
    const editors = all(box, 'ytd-commentbox').filter(e => e.querySelector('#contenteditable-root'));
    if (editors.length === 1) editors[0].setAttribute('data-dfy-yt-editor', '');
    return {rows, more: !!more, editing: editors.length > 0};
  }
  if (lc || !roots.length) return null;
  const more = all(root, 'ytd-continuation-item-renderer').find(e => !e.closest(thread));
  if (more) more.setAttribute('data-dfy-yt-more', '');
  return {rows: roots, more: !!more};
})"""
_SCROLL_MORE = f"document.querySelector('{_MORE}')?.scrollIntoView()"


def _parse(url: str) -> tuple[str, str]:
    try:
        p = urlsplit(url.strip())
        q = parse_qs(p.query, keep_blank_values=True)
        if p.scheme not in ("https", "http") or p.username or p.password or p.port:
            raise ValueError
        if p.hostname in ("youtu.be", "www.youtu.be"):
            video = p.path.strip("/")
        elif p.hostname in hands.YT_HOSTS and p.path.startswith(("/shorts/", "/live/")):
            video = p.path.rstrip("/").split("/", 2)[2]
        elif p.hostname in hands.YT_HOSTS and p.path == "/watch":
            video, = q.get("v", [])
        else:
            raise ValueError
        lc, = q.get("lc", [""])
        if not VIDEO_ID.fullmatch(video) or ("lc" in q and not _ID.fullmatch(lc)):
            raise ValueError
    except (ValueError, IndexError) as e:
        raise ToolError("要给油管视频或评论的链接，评论链接带 lc 编号。") from e
    return video, lc


def _link(video: str, lc: str) -> str:
    return watch_url(video) + (f"&lc={lc}" if lc else "")


def from_url(url: str) -> dict:
    video, lc = _parse(url)
    return {"id": f"{video}:{lc}", "kind": "互动", "title": "油管评论" if lc else "油管视频评论区",
            "url": _link(video, lc)}


@contextmanager
def _open(url: str, expected: str = ""):
    endpoint = os.environ.get("BROWSER_CDP")
    browser = Chromium(endpoint) if endpoint else Chromium()
    try:
        with budget(), hands.Hands(browser.scratch)._open(url) as page:
            page.click(hands.AVATAR)
            hands._wait(page, _HANDLE, "当前油管频道的帐号")
            account = page.text(_HANDLE).strip()
            page.key("Escape")
            if not re.fullmatch(r"@[^\s@]+", account):
                raise ToolError("没认出我在油管用的是哪个频道。")
            if expected and expected != account:
                raise ToolError("浏览器里换了油管频道，这次没做。")
            yield page, account
    except hands.HandsError as e:
        raise ToolError(str(e)) from e


def poll() -> list[dict]:
    """读铃铛里最近的评论通知，不点进单条。展开面板可能影响油管自己的未读角标。"""
    with _open(hands.HOME) as (page, account):
        hands._wait(page, _BELL, "油管通知铃铛")
        page.click(_BELL)
        notices = []

        def read():
            rows = page.js(_NOTICES)
            if rows is None or (notices and len(rows) <= len(notices)):
                return False
            notices[:] = rows
            return True

        if not hands._until(read, hands.LOAD_SECONDS):
            raise ToolError("油管通知面板没加载出来。")
        if notices:
            try:
                page.js(_SCROLL_NOTICES)
                hands._until(read, 1.0)
            except ToolError as exc:
                raise PartialPoll(f"油管只读到第一屏通知，往下翻时出了错（{exc}）",
                                  _items(notices, account)) from exc
    return _items(notices, account)


def _items(notices: list, account: str) -> list[dict]:
    found = {}
    for notice in notices:
        line = hands._same(notice["text"])
        kind = next((name for name, word in _TYPES
                     if re.match(r"^(?:[^:]{1,100}?\s+)?" + word, line, re.I)), "")
        if not kind:
            kind = next((name for name, word in _TYPES_JA
                         if re.match(r"^[^:：]{1,100}?さんが\s*" + word, line)), "")
        if not kind or not notice["url"]:
            continue
        try:
            video, lc = _parse(notice["url"])
        except ToolError:
            continue
        if not lc:
            continue
        key = f"{kind}:{video}:{lc}"
        found.setdefault(key, dict(id=key, kind=kind, title=f"油管{kind} · {line[:140]}",
                                   url=_link(video, lc), account=account))
    return list(found.values())


def _read(page, video: str, lc: str) -> dict | None:
    return page.js(f"{_READ}({json.dumps(video)}, {json.dumps(lc)})")


def _load(page, video: str, lc: str, count: int) -> dict:
    if _parse(page.url())[0] != video:
        raise ToolError("油管打开了别的视频。")
    if not hands._until(lambda: hands._scrolled(page) and
                        (page.exists(hands.COMMENTS_OFF) or _read(page, video, lc)), hands.LOAD_SECONDS):
        raise ToolError("没找到这条油管评论，可能已删或页面没加载出来。" if lc else "油管评论区没加载出来。")
    if page.exists(hands.COMMENTS_OFF):
        raise ToolError("油管评论区不可用。" + page.text(hands.COMMENTS_OFF)[:160])
    data = _read(page, video, lc)
    while data and data["more"]:
        n = len(data["rows"])
        if n >= count and (not lc or any(r["id"] == lc for r in data["rows"])):
            break
        if lc:
            page.click(_MORE)
        else:
            page.js(_SCROLL_MORE)
        if not hands._until(lambda: len((_read(page, video, lc) or {}).get("rows", [])) > n, hands.LOAD_SECONDS):
            raise ToolError("没等到油管加载后面的评论。")
        data = _read(page, video, lc)
    if not data or (lc and not any(row["id"] == lc for row in data["rows"])):
        raise ToolError("油管没显示指定的那条评论。")
    return data


def thread(item: dict, page: int = 1) -> dict:
    """视频链接逐页看主评论；带 lc 的链接逐页看那一串，始终带上主评论和点进来的那条。"""
    if page < 1:
        raise ToolError("评论页码从 1 开始。")
    video, lc = _parse(item["url"])
    start, end = (page - 1) * _PAGE_SIZE, page * _PAGE_SIZE
    with _open(_link(video, lc), item.get("account", "")) as (tab, account):
        data = _load(tab, video, lc, end + (2 if lc else 0))
    rows = data["rows"]
    body = [r for r in rows[1:] if r["id"] != lc] if lc else rows
    if page > 1 and start >= len(body):
        raise ToolError("油管评论已经翻到头了。")
    selected = [r for r in rows if r is rows[0] or r["id"] == lc] if lc else []
    selected.extend(body[start:end])
    targets, lines = [], []
    for row in selected:
        url = _link(video, row["id"])
        level = "主评论" if not lc or row is rows[0] else "回复"
        if row["id"] == lc:
            level = "选中的" + level
        label = f"{level} · {row['author']}  {hands._same(row['body'])[:70]}"
        targets.append(dict(label=label, url=url, account=account, root=rows[0]["id"] if lc else row["id"],
                            author=row["author"], body=row["body"]))
        lines.append(f"{level} · {row['author']}\n{row['body']}")
    return {"text": "\n\n".join(lines), "targets": targets, "more": data["more"] or len(body) > end}


def _confirm(page, selector, done, action):
    try:
        hands._click_then(page, selector, done, action)
    except Unsure:
        raise
    except ToolError as e:
        # 鼠标按下或松开时断线，同样不能说一定没发出去。
        raise Unsure(f"点「{action}」时没能确认结果，先看一眼再决定要不要重来。（{e}）") from e


def act(target: dict, action: str, text: str = "") -> dict:
    """只点已读过的那一条，重开后核对频道、视频、主评论、目标编号和内容。"""
    video, lc = _parse(target["url"])
    if not lc or not target.get("account") or action not in ("点赞", "取消赞", "回复"):
        raise ToolError("要先选定一条油管评论，再回复、点赞或取消赞。")
    if action == "回复" and not text.strip():
        raise ToolError("没写要回复的话。")
    with _open(_link(video, lc), target["account"]) as (page, account):
        data = _load(page, video, lc, 1)
        row = next(r for r in data["rows"] if r["id"] == lc)
        if (data["rows"][0]["id"], row["author"], row["body"]) != (target["root"], target["author"], target["body"]):
            raise ToolError("这条评论和上次看到的不一样，先重新看一眼。")
        selector = f'[data-dfy-yt-id="{lc}"]'
        if action != "回复":
            want = "true" if action == "点赞" else "false"
            if row.get("liked") not in ("true", "false"):
                raise ToolError("没看出这条油管评论有没有点过赞。")
            if row["liked"] == want:
                return {"text": "这条评论已经点过赞了。" if want == "true" else "这条评论本来就没点赞。"}

            def changed():
                current = _read(page, video, lc)
                return current and any(r["id"] == lc and r.get("liked") == want for r in current["rows"])

            _confirm(page, selector + " #like-button button", changed, action)
            return {"text": "给这条评论点了赞。" if want == "true" else "取消了给这条评论的赞。", "url": target["url"]}

        if data["editing"]:
            raise ToolError("这串评论已经有打开的回复框，没发。")
        page.click(selector + " #reply-button-end button")
        if not hands._until(lambda: page.exists(hands.CREATE_CHANNEL) or
                            (_read(page, video, lc) and page.exists(_BOX)), hands.LOAD_SECONDS):
            raise ToolError("没在这串评论下找到回复框。")
        if page.exists(hands.CREATE_CHANNEL):
            raise ToolError("这个号还没有油管频道，没发回复。")
        prefix = hands._same(page.text(_BOX))
        if prefix and prefix != row["author"]:
            raise ToolError("回复框里已经有别的内容，没发。")
        page.click(_BOX)
        page.type(text)
        typed = hands._same(page.text(_BOX))
        if typed != hands._same(f"{prefix} {text}") or page.js(_REPLY_LABEL) not in ("Reply", "REPLY", "返信"):
            raise ToolError("写字框里的话或回复按钮对不上，没发。")
        ready = _read(page, video, lc)
        if not ready or ready["rows"][0]["id"] != target["root"] or row not in ready["rows"]:
            raise ToolError("这条评论在写回复的时候变了，没发。")
        before = {r["id"] for r in ready["rows"]}
        posted = ""

        def confirmed():
            nonlocal posted
            current = _read(page, video, lc)
            if not current or current["editing"] or current["rows"][0]["id"] != target["root"]:
                return False
            posted = next((r["id"] for r in current["rows"][1:] if r["id"] not in before
                           and r["author"] == account and hands._same(r["body"]) == typed), "")
            return bool(posted)

        _confirm(page, _SUBMIT, confirmed, "回复")
        return {"text": "在油管回复了这条评论。", "url": _link(video, posted)}
