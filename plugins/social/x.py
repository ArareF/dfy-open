"""X 的提及和回复。每次另开一页，只读它实际显示的内容，只有 act 会动手。"""

import json
import os
import re
from contextlib import contextmanager
from itertools import chain, islice
from urllib.parse import urlsplit

from plugins.browser import cdp, x
from plugins.common import ToolError, budget, cut
from plugins.run import CDP

from . import PartialPoll

MENTIONS = "https://x.com/notifications/mentions"
RECENT_BATCHES = 3  # 先读眼前这一批，最多再往下读两批
PAGE_SIZE = 10  # 每页几条回复，打开的这一条每页都带
MAX_TARGETS = 20  # 第一页还可以带上文；更早的对话很长时，上文也分页
_STATUS = re.compile(r"/(?:[A-Za-z0-9_]+|i/web)/status/[0-9]+(?:/(?:photo|video)/[0-9]+)?/?")
_PROFILE = re.compile(r"/([A-Za-z0-9_]+)/?")
_MENTION = re.compile(r"(?<![a-zA-Z0-9_/@])@([a-zA-Z0-9_]+)")
_SCROLL = (f"[...document.querySelectorAll({json.dumps(x.S['tweet'])})].at(-1)"
           "?.scrollIntoView({block:'start',behavior:'instant'})")


@contextmanager
def _scratch():
    browser = cdp.Chromium(os.environ.get("BROWSER_CDP", CDP))
    with browser._http, browser.scratch() as d:
        yield d


def _link(url: str) -> str:
    try:
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or p.username or p.password or p.port:
            return ""
    except ValueError:
        return ""
    return x.status_url(url) if _STATUS.fullmatch(p.path) else ""


def from_url(url: str) -> dict:
    link = _link(url)
    if not link:
        raise ToolError("要用 X 上那条推本身的链接")
    return {"url": link, "id": x.status_id(link), "title": "X 上的这条推", "kind": "互动"}


def _profile(url: str) -> str:
    m = _PROFILE.fullmatch(urlsplit(url).path) if x.is_x(url) else None
    return m[1].lower() if m else ""


def _account(d: cdp.Driver, tid: str | None, expected: str) -> str:
    url = d.url()
    if not x.is_x(url) or urlsplit(url).path.startswith(("/i/flow/", "/login", "/account/")):
        raise ToolError("X 没登录或需要验证，先看一下浏览器里登着的账号")
    if tid:
        if x.status_id(_link(url)) != tid:
            raise ToolError("X 打开的不是选中的那条推")
    elif urlsplit(url).path.rstrip("/") != urlsplit(MENTIONS).path:
        raise ToolError("X 没有打开提及页，没把别的页面当成通知")
    account = _profile(d.href(x.S["account"]))
    if not account:
        raise ToolError("认不出 X 当前登录的账号，可能没登录或页面有变")
    if expected and account != expected:
        raise ToolError("X 登录的账号换了，没用另一个账号继续")
    return account


def _open(d: cdp.Driver, item: dict | None = None) -> tuple[str, str | None]:
    if item is None:
        url, tid = MENTIONS, None
    else:
        link = from_url(item["url"])
        url, tid = link["url"], link["id"]
        if "id" in item and item["id"] != tid:
            raise ToolError("X 这条推的链接和编号对不上")
    d.goto(url)
    d.poll(lambda: d.exists(x.S["account"]) or "/i/flow/" in d.url(), cdp.READY_SECONDS)
    account = _account(d, tid, item.get("account", "") if item else "")
    if tid:
        if not d.poll(lambda: d.exists(x.focal(tid)), cdp.READY_SECONDS):
            raise ToolError("X 没显示选中的那条推，可能看不到了")
    elif not d.poll(lambda: d.exists(x.S["tweet"]) or d.exists(x.S["empty"]), cdp.READY_SECONDS):
        raise ToolError("X 提及页没有读出来，没法确认有没有新消息")
    return account, tid


def _read(d: cdp.Driver, account: str, tid: str | None) -> dict[str, dict]:
    raw = d.js(x.READ_JS)
    _account(d, tid, account)  # 翻页过程里如果换了账号，这一屏不能混进前面已核对的几屏
    if not raw:
        raise ToolError("没能读到 X 这一页")
    posts = {}
    for p in raw["posts"]:
        link = _link(p["url"])
        if not link:
            continue
        author = _profile(p["author"]) or urlsplit(link).path.split("/")[1].lower()
        recipients = {_profile(a) for a in p["recipients"]} - {""}
        context = p["context"].lower()
        if context.startswith(("replying to ", "返信先", "回复", "回覆")):
            recipients.update(_MENTION.findall(context))
        posts[x.status_id(link)] = dict(p, url=link, by=author, to=recipients)
    if raw["posts"] and not posts:
        raise ToolError("X 的推文没有能对上的原链接，可能页面有变")
    return posts


def _more(d: cdp.Driver, account: str, tid: str | None, seen: set[str]):
    """只滚到已读的最后一条。上面几条会从页面消失，用这一趟见过的推文编号去重。"""
    while True:
        d.js(_SCROLL)
        fresh = {}

        def read_new():
            fresh.update((k, p) for k, p in _read(d, account, tid).items() if k not in seen)
            return bool(fresh)

        if not d.poll(read_new, cdp.SCROLL_WAIT_SECONDS):
            return
        seen.update(fresh)
        yield fresh


def _label(p: dict) -> str:
    text = " ".join(p["text"].split())
    return f"@{p['by']} " + cut(text or "这条推没有文字", 55)


def poll() -> list[dict]:
    """只收提及页上明确写到当前账号或回复给当前账号的推。平台打开这页时可能会清掉提醒角标。"""
    with budget(), _scratch() as d:
        account, _ = _open(d)
        posts = _read(d, account, None)
        if not posts:
            if d.exists(x.S["empty"]):
                return []
            raise ToolError("X 提及页还没读到内容，没法确认有没有新消息")
        try:
            for batch in islice(_more(d, account, None, set(posts)), RECENT_BATCHES - 1):
                posts.update(batch)
        except ToolError as exc:
            raise PartialPoll(f"X 提及页只收到一部分，往下翻时出了错（{exc}）", _items(account, posts)) from exc
    return _items(account, posts)


def _items(account: str, posts: dict[str, dict]) -> list[dict]:
    items = []
    for tid, p in sorted(posts.items(), key=lambda pair: pair[1]["time"], reverse=True):
        if account == p["by"]:
            continue
        if account in p["to"]:
            kind = "回复"
        elif account in _MENTION.findall(p["text"].lower()):
            kind = "提及"
        else:
            continue
        items.append({"id": tid, "kind": kind, "title": _label(p), "url": p["url"], "account": account})
    return items


def thread(item: dict, page: int = 1) -> dict:
    """每次从原链接重读。只认能对上回复对象的留言，不把后面的推荐推文列作回复。"""
    if page < 1:
        raise ToolError("X 的回复从第 1 页开始")
    with budget(), _scratch() as d:
        account, tid = _open(d, item)
        posts = _read(d, account, tid)
        if tid not in posts:
            raise ToolError("X 上没有读到选中的那条推")
        focal = posts[tid]
        split = list(posts).index(tid)
        rows = [("上文", p) for p in list(posts.values())[:split]]
        extra = min(len(rows), MAX_TARGETS - 1 - PAGE_SIZE)
        start = 0 if page == 1 else extra + (page - 1) * PAGE_SIZE
        end = extra + page * PAGE_SIZE
        authors = {focal["by"]}
        batches = _more(d, account, tid, set(posts))
        for batch in chain([list(posts.values())[split + 1:]], (b.values() for b in batches)):
            before = len(rows)
            for p in batch:
                if p["to"] & authors:
                    rows.append(("回复", p))
                    authors.add(p["by"])
            if len(rows) > end or (batch and len(rows) == before):  # 滚到整批都是无关推文就停
                break
    if page > 1 and start >= len(rows):
        raise ToolError("这一串推没读到那一页，可能顺序变了，重新看一下前一页")
    targets, lines = [], []
    for role, p in [("打开的推", focal), *rows[start:end]]:
        targets.append({"label": f"{role} · {_label(p)}", "url": p["url"], "account": account,
                        "id": x.status_id(p["url"]), "author": p["by"], "body": p["text"]})
        body = p["text"] or "这条推没有文字"
        if p["cut"]:
            body += "（没有显示全）"
        if p["quote"]:
            body += f"\n引用 {p['quote']['user']}：{p['quote']['text']}"
        lines.append(f"{role} · @{p['by']} {x.when(p['time'])}\n{body}")
    return {"text": "\n\n".join(lines), "targets": targets, "more": len(rows) > end}


def act(target: dict, action: str, text: str = "") -> dict:
    """只在刚核对过的账号和原帖上动手。确认及点完没等到回音的处理沿用「逛」。"""
    if action not in ("回复", "点赞", "取消赞"):
        raise ToolError("X 这条推只能回复、点赞或取消赞")
    if not target.get("account"):
        raise ToolError("先用当前账号打开这串推，选好要动手的那一条")
    with budget(), _scratch() as d:
        account, tid = _open(d, target)
        current = _read(d, account, tid).get(tid)
        if current is None:
            raise ToolError("X 上认不出要动手的那条推")
        if (current["url"], current["by"], current["text"]) != (target["url"], target["author"], target["body"]):
            raise ToolError("X 上这条推的作者或内容变了，重新打开那条推看看")
        result = (x.comment(d, text, expected_id=tid) if action == "回复"
                  else x.toggle(d, "like" if action == "点赞" else "unlike", expected_id=tid))
    return {"text": result["done"]} | ({"url": result["url"]} if "url" in result else {})
