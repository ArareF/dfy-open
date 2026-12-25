"""B 站的回复、提及、评论串。读和动手分开，只有 act 在重看目标后才发一次 POST。

通知字段见 bilibili-API-collect 的 message/msg.md，评论见 comment/list.md、comment/action.md。
只拿通知里的链接定位作品，不拿通知摘要、评论区排序或昵称当作发表回复的依据。
"""

import re
from contextlib import contextmanager
from urllib.parse import urlsplit

from plugins.bili import api
from plugins.common import ToolError, budget, cut

from . import PartialPoll

_FEEDS = {"reply": "回复", "at": "提及"}
_PAGES = 3  # 每种通知先收最近一批，有下一页再补两批
_SIZE = 10  # 一页回复之外，另带主评和打开的那条
_DYNAMIC = api.API + "/x/polymer/web-dynamic/v1/detail"
_VIDEO = re.compile(r"/(?:zh-Hans/)?video/(BV[A-Za-z0-9]{10}|av[1-9]\d*)/?")
_OPUS = re.compile(r"/(?:zh-Hans/)?opus/([1-9]\d*)/?")
_REPLY = re.compile(r"reply([1-9]\d*)")
_CHANGED = "B 站上这条评论变了或已看不到，重新打开这串看看"
_FORMAT = "B 站给的消息或评论格式认不出来"


class _Session(api.Bili):
    """一次调用固定用同一份登录，避免核对账号之后、发出之前读到另一份凭证。"""

    _fixed = None

    def _cookies(self):
        if self._fixed is None:
            self._fixed = super()._cookies()
        return self._fixed


@contextmanager
def _account(expected: str = ""):
    with budget():
        client = _Session()
        with client._http:
            client._http.follow_redirects = False  # 不跟着跳转再提交一遍
            try:
                if client.login_state != "in" or not client.nav_mid:
                    raise ToolError("没认出我的 B 站账号，要先登录")
                account = str(client.nav_mid)
                if expected and account != expected:
                    raise ToolError("B 站换了账号，先用现在的号重新打开")
                yield client, account
            except api.BiliError as e:
                raise ToolError(str(e)) from e
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                raise ToolError(_FORMAT) from e


def _line(value: str, limit: int) -> str:
    return cut(" ".join(value.split()), limit)


def from_url(url: str) -> dict:
    """作品链接打开评论区，带 #reply 的链接进入这一串。只提取编号，不向传入的网址发请求。"""
    try:
        u = urlsplit(url)
    except ValueError as e:
        raise ToolError("没看懂这个 B 站链接") from e
    if u.scheme in ("https", "http") and u.netloc in ("www.bilibili.com", "bilibili.com", "m.bilibili.com",
                                                       "t.bilibili.com"):
        video = _VIDEO.fullmatch(u.path)
        post = re.fullmatch(r"/([1-9]\d*)/?", u.path) if u.hostname == "t.bilibili.com" else _OPUS.fullmatch(u.path)
        anchor = _REPLY.fullmatch(u.fragment)
        if (video or post) and (anchor or u.fragment in ("", "reply")):
            return {"id": url, "url": url, "kind": "互动", "title": "B 站的评论区",
                    "video": video[1] if video else "", "post": post[1] if post else "",
                    "focus": int(anchor[1]) if anchor else 0}
    raise ToolError("用 B 站视频、动态或那条评论的完整链接打开")


def _notice(row: dict, feed: str, account: str) -> dict:
    item = row["item"]
    user = row["user"]["nickname"]
    uri = item.get("uri") or "https://message.bilibili.com/"
    body = item.get("source_content") or item.get("title") or ""
    received = [f"{user}：{body}"] if body else []
    if item.get("target_reply_content"):
        received.append("回复的是：" + item["target_reply_content"])
    notice = {"id": f"{feed}:{row['id']}", "account": account, "kind": _FEEDS[feed],
              "title": _line(f"{user}：{body or item.get('business') or '没有文字'}", 110),
              "received": "\n".join(received), "url": uri, "time": int(row[feed + "_time"]),
              "hide_reply": bool(item.get("hide_reply_button")), "hide_like": bool(item.get("hide_like_button"))}
    if feed == "reply" and item.get("source_id"):
        notice["focus"] = int(item["source_id"])
        notice["root"] = int(item.get("root_id") or notice["focus"])
    return notice


def _feed(client, feed: str, account: str):
    params = {}
    for _ in range(_PAGES):
        data = client._json("GET", f"{api.API}/x/msgfeed/{feed}", params=params)
        for row in data["items"] or ():
            yield _notice(row, feed, account)
        cursor = data.get("cursor")
        if not cursor or cursor["is_end"] or not data["items"] or cursor["id"] == params.get("id"):
            break
        params = {"id": cursor["id"], feed + "_time": cursor["time"]}


def poll() -> list[dict]:
    """只 GET 提及、回复，不发读回执。站点可能自行更新 last_view_at，不凭它决定收哪几条。"""
    items, errors = {}, []
    with _account() as (client, account):
        for feed, name in _FEEDS.items():
            try:
                for item in _feed(client, feed, account):
                    items.setdefault(item["id"], item)
            except (api.BiliError, ToolError) as e:
                errors.append(f"{name}没收全，{e}")
            except (KeyError, TypeError, ValueError, AttributeError):
                errors.append(f"{name}没收全，{_FORMAT}")
    ordered = sorted(items.values(), key=lambda x: x["time"], reverse=True)
    if errors:
        raise PartialPoll("。".join(errors), ordered)
    return ordered


def _subject(client, link: dict) -> tuple[dict, str]:
    """动态的链接编号与评论区编号可能不同，后者只取详情里的 basic。"""
    if video := link["video"]:
        query = {"bvid": video} if video.startswith("BV") else {"aid": int(video[2:])}
        v = client._json("GET", api.VIEW, params=query)
        if any(v[k] != value for k, value in query.items()):
            raise ToolError("B 站给的视频和打开的链接对不上")
        return {"type": api.VIDEO_COMMENTS, "oid": v["aid"]}, (
            f"视频《{v['title']}》 · {v['owner']['name']}\n{v.get('desc') or ''}")
    post = client._json("GET", _DYNAMIC, params={"id": link["post"]})["item"]
    basic, modules = post["basic"], post["modules"]
    if post["id_str"] != link["post"] or not basic["comment_id_str"]:
        raise ToolError("B 站没给这条动态的评论区")
    desc = modules["module_dynamic"].get("desc") or {}
    return {"type": basic["comment_type"], "oid": int(basic["comment_id_str"])}, (
        f"{modules['module_author']['name']} 的动态\n{desc.get('text') or '这条动态没有显示文字'}")


def _seek(client, subject: dict, rpid: int) -> dict | None:
    """链接可以指向楼中楼。只接受实际找到的同一条，不把排序靠前的别条认成目标。"""
    data = client._json("GET", api.REPLY + "/wbi/main", wbi=True, params=subject | {"mode": 3, "seek_rpid": rpid})
    for root in data["replies"] or ():
        for r in (root, *(root.get("replies") or ())):
            if r["rpid"] == rpid:
                return r
    return None


def _page(client, subject: dict, root: int, page: int) -> tuple[list[dict], bool, bool]:
    query = {"root": root} if root else {"sort": api.REPLY_BY_LIKES, "nohot": 1}
    data = client._json("GET", api.REPLY + ("/reply" if root else ""),
                        params=subject | query | {"pn": page, "ps": _SIZE})
    p = data["page"]
    if p["num"] != page or (root and (not data.get("root") or data["root"]["rpid"] != root)):
        raise ToolError(_CHANGED)
    rows = ([data["root"]] if root else []) + (data["replies"] or [])
    return rows, p["num"] * p["size"] < p["count"], bool((data.get("control") or {}).get("input_disable"))


def _check(r: dict, subject: dict, root: int):
    if (r["oid"] != subject["oid"] or r["type"] != subject["type"] or r["rpid"] <= 0
            or r["root"] != (root if r["rpid"] != root else 0) or r.get("invisible")):
        raise ToolError(_CHANGED)


def thread(item: dict, page: int = 1) -> dict:
    if page < 1:
        raise ToolError("B 站的评论从第 1 页开始")
    try:
        link = from_url(item["url"])
        with _account(item.get("account", "")) as (client, account):
            return _thread(client, account, item, link, page)
    except ToolError as e:
        if not item.get("received"):
            raise
        return {"text": f"没打开这串，{e}。\n收到的原提醒：\n{item['received']}",
                "targets": [], "more": False, "unavailable": True}


def _thread(client, account: str, item: dict, link: dict, page: int) -> dict:
    base = link["url"].split("#")[0]
    focus, root = item.get("focus", link["focus"]), item.get("root", 0)
    if item["kind"] in _FEEDS.values() and not focus:
        raise ToolError("提醒里没有可以确认的原评论")
    subject, title = _subject(client, link)
    found = None
    if focus and not root:
        found = _seek(client, subject, focus)
        root = (found["root"] if found else 0) or focus
    rows, more, locked = _page(client, subject, root, page)
    if focus and not any(r["rpid"] == focus for r in rows):
        found = found or _seek(client, subject, focus)
        if found:
            rows.insert(1, found)
        elif page == 1:
            raise ToolError(_CHANGED)

    lines, targets = [title.rstrip()], []
    for r in rows:
        _check(r, subject, root)
        rid = r["rpid"]
        role = "打开的评论" if rid == focus else "回复" if r["root"] else "主评"
        who = "我" if str(r["mid"]) == account else r["member"]["uname"]
        body = r["content"]["message"] or "没有文字"
        label = _line(f"{role} · {who}：{body}", 58)
        marks = []
        if r["action"] == 1:
            marks.append("我赞过")
        if not r["root"] and r["rcount"]:
            marks.append(f"{r['rcount']} 条回复")
        hide_reply = locked or (rid == focus and item.get("hide_reply", False))
        hide_like = rid == focus and item.get("hide_like", False)
        if hide_reply:
            marks.append("不能回复")
        if hide_like:
            marks.append("不能点赞")
        lines.append(f"{role} · {who}：{body}" + ("（" + "，".join(marks) + "）" if marks else ""))
        targets.append({"label": label, "url": f"{base}#reply{rid}", "account": account, **subject,
                        "root": r["root"] or rid, "rpid": rid, "author": r["mid"], "body": r["content"]["message"],
                        "page": page, "scope": root, "hide_reply": hide_reply, "hide_like": hide_like})
    if not rows:
        lines.append("本页没看到评论")
    return {"text": "\n".join(lines), "targets": targets, "more": more}


def act(target: dict, action: str, text: str = "") -> dict:
    """重读刚才那页，按作品、主评、评论编号、作者和原话核对。被删、换号或没找到的都不发。"""
    if action not in ("回复", "点赞", "取消赞"):
        raise ToolError("B 站评论只能回复、点赞或取消赞")
    if action == "回复" and (not text.strip() or len(text) > 1000):
        raise ToolError("回复要有内容，最多 1000 字")
    if not target.get("account"):
        raise ToolError("先用现在的 B 站账号打开这串评论")
    link = from_url(target["url"])
    rid = link["focus"]
    with _account(target["account"]) as (client, _):
        subject, _ = _subject(client, link)
        if not rid or rid != target["rpid"] or any(target[k] != v for k, v in subject.items()):
            raise ToolError(_CHANGED)
        rows, _, locked = _page(client, subject, target["scope"], target["page"])
        current = next((r for r in rows if r["rpid"] == rid), None) or _seek(client, subject, rid)
        if not current or current["mid"] != target["author"] or current["content"]["message"] != target["body"]:
            raise ToolError(_CHANGED)
        _check(current, subject, target["root"])
        if action == "回复":
            if locked or target["hide_reply"]:
                raise ToolError("这条 B 站评论不能回复")
            sent = client.comment(subject["oid"], text, to=rid, root=target["root"], subject_type=subject["type"])
            return {"text": "已回复这条 B 站评论" + ("，" + sent["toast"] if sent["toast"] else ""),
                    "url": link["url"].split("#")[0] + f"#reply{sent['rpid']}"}
        if target["hide_like"]:
            raise ToolError("这条 B 站评论不能点赞或取消赞")
        on = action == "点赞"
        if (current["action"] == 1) == on:
            return {"text": "已经赞过这条评论" if on else "本来就没赞这条评论", "url": link["url"]}
        client.like_comment(subject["type"], subject["oid"], rid, on)
        return {"text": f"已{action}这条 B 站评论", "url": link["url"]}
