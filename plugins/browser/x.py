"""读 X、在 X 上动手。

读：X 的页面一条推一个 article。读一般网页的 _READ_JS（cdp.py）只取第一个 article，在 X 上就只读得到第一条推。
所以在 X 上另跑一段 READ_JS，把每条推的链接、时间、作者、正文、谁转的、没显示全、引用、链接卡片、图、视频封面
都取出来（作者主页上面那一块也取），由 server.py 按推分段。

动手：在一个 cdp.Driver 上点按钮、打字、传图，点了都等页面变过来才算做成。点赞、转推、关注和它们的撤回（toggle）
先看状态，本来就是那样的不点。回复（comment）对着推文页上打开的那条；关注对着打开的那条推的作者，或者打开的主页。
发帖（post）、删推（delete）由 server.py 放在另开的一页上做，她正看着的那一页不动。没做成照实说，
原样写页面上的提示条、警告、对话框和网址（_seen），不猜是限流还是要验证；点了却没等到页面变过来的，
做没做成说不准（common.Unsure）。真正做事的那一下（点赞、转推、关注和撤回、确认删除、发送）都经 _click_then：
剩下的时间不够等结果就不点，照实说没做；点了以后等结果时碰上总时限，也按说不准说，不说没做完（照油管的做法）。

X 改版时只改 S 表：页面上的选择器全写在这里，脚本照表取。表里的都还没对着真页面核对过（待真机核对）。
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from mcp.server.mcpserver.exceptions import ToolError

from plugins.common import TimeUp, Unsure, cut, remaining

if TYPE_CHECKING:
    from pathlib import Path

    from .cdp import Driver

HOSTS = ("x.com", "twitter.com")
# 推的时间按东京时间写。电脑的镜像里不一定有 tzdata；东京没有夏令时，固定 +9
TOKYO = timezone(timedelta(hours=9))
CARD_CHARS = 80  # 链接卡片写多少字

# 动手的时长（先拍的数，待真机量）
ACT_SECONDS = 8  # 点了以后最多等多久见到页面变过来（按钮亮了、菜单出来了、写字框出来了）
UPLOAD_SECONDS = 20  # 图最多等多久传上去（发送按钮传完才能按）
SEND_SECONDS = 15  # 点了发送以后最多等多久写字框收起来
LINK_SECONDS = 3  # 发出去以后最多等多久提示条上出现那一条的链接
COMPOSE_URL = "https://x.com/compose/post"  # 发帖的写字框
DELETE_WORDS = ("Delete", "削除", "删除")  # 推的菜单里"删除"那一项的字（待真机核对：菜单项没有 data-testid）
NOTE_CHARS = 200  # 页面上的一条提示最多写多少字

# 页面上的选择器（待真机核对）
S = {
    # 读
    "tweet": 'article[data-testid="tweet"]',  # 一条推
    "text": '[data-testid="tweetText"]',  # 正文
    "user": '[data-testid="User-Name"]',  # 名字和 @
    "context": '[data-testid="socialContext"]',  # 谁转的、置顶
    "show_more": '[data-testid="tweet-text-show-more-link"]',  # 长推没显示全
    "photo": '[data-testid="tweetPhoto"] img',
    "card": '[data-testid="card.wrapper"]',  # 链接卡片
    "quote": 'div[role="link"]',  # 引用的那条推套在这里面
    "profile": '[data-testid="UserName"], [data-testid="UserDescription"], '
               '[data-testid="UserProfileHeader_Items"]',  # 作者主页上面那一块（有它就是在主页上）
    "account": 'a[data-testid="AppTabBar_Profile_Link"]',  # 导航里登录账号自己的主页
    "empty": '[data-testid="emptyState"]',
    # 一条推上的按钮
    "like": '[data-testid="like"]',
    "unlike": '[data-testid="unlike"]',  # 赞过的
    "retweet": '[data-testid="retweet"]',
    "unretweet": '[data-testid="unretweet"]',  # 转过的
    "retweet_confirm": '[data-testid="retweetConfirm"]',  # 点了转推弹出来的菜单里的"转推"
    "unretweet_confirm": '[data-testid="unretweetConfirm"]',  # 点了已转推弹出来的菜单里的"取消转推"
    "reply": '[data-testid="reply"]',
    "caret": '[data-testid="caret"]',  # 推右上角的"更多"
    "menu_item": '[role="menu"] [role="menuitem"]',  # 点了"更多"弹出来的菜单项
    # 关注：推文页上在打开的那条推里，主页上在上面那一块里
    "follow": '[data-testid$="-follow"]',
    "unfollow": '[data-testid$="-unfollow"]',  # 关注着的
    "head_actions": '[data-testid="placementTracking"]',  # 主页上关注按钮所在的那一块
    "confirm": '[data-testid="confirmationSheetConfirm"]',  # 取关、删推要再点一下的确认
    # 写字框：回复和发帖都在弹出来的那一块里写
    "box": '[role="dialog"] [data-testid="tweetTextarea_0"]',
    "send": '[role="dialog"] [data-testid="tweetButton"]',
    "file": '[role="dialog"] input[data-testid="fileInput"]',
    "attached": '[role="dialog"] [data-testid="attachments"]',  # 传上去的图
    "toast_link": '[data-testid="toast"] a[href*="/status/"]',  # 发出去以后提示条上那一条的链接
    # 没做成时原样写给她的：提示条、警告、对话框
    "notice": '[data-testid="toast"], [role="alert"], [role="alertdialog"], [role="dialog"]',
}
SEND_READY = f'{S["send"]}:not([aria-disabled="true"]):not([disabled])'  # 发送按钮能按了
PICKED = '[data-dfy-pick="delete"]'  # 菜单里找到的"删除"那一项（PICK_JS 给它做的记号）
_HOST_JS = r"/(^|\.)(x|twitter)\.com$/.test(location.hostname)"
_NOTIFICATIONS = "/notifications"
NOTIFICATIONS_JS = (f"{_HOST_JS} && (location.pathname === '{_NOTIFICATIONS}'"
                    f" || location.pathname.startsWith('{_NOTIFICATIONS}/'))")

# 不在 X 上交回 null。时间链接在引用里的不算这条推自己的；引用里的名字和字单独交
READ_JS = """(() => {
  const S = SELECTORS;
  if (!HOST_TEST) return null;
  const said = (el) => ((el && el.innerText) || '').trim();
  const posts = [...document.querySelectorAll(S.tweet)].map((art) => {
    const outer = (el) => { const q = el.closest(S.quote); return !q || !art.contains(q); };
    const own = (sel) => [...art.querySelectorAll(sel)].filter(outer);
    const quoted = (sel) => [...art.querySelectorAll(sel)].filter((el) => !outer(el));
    const time = own('a[href*="/status/"] time')[0], user = own(S.user)[0], text = own(S.text)[0];
    const card = art.querySelector(S.card), cardLink = card && card.querySelector('a[href]');
    const author = user && user.querySelector('a[href]');
    // 作者栏、正文、引用和卡片里的 @ 都不能拿来认回复对象。
    const recipients = own('a[href]').filter((a) => said(a).startsWith('@') &&
      !user?.contains(a) && !text?.contains(a) && !card?.contains(a) && !a.closest(S.context));
    return {
      url: time ? time.closest('a').href : '', time: time ? time.getAttribute('datetime') || '' : '',
      user: said(user), author: author ? author.href : '', text: said(text),
      recipients: recipients.map((a) => a.href),
      context: said(art.querySelector(S.context)), cut: !!art.querySelector(S.show_more),
      quote: quoted(S.user)[0] || quoted(S.text)[0]
        ? {user: said(quoted(S.user)[0]), text: said(quoted(S.text)[0])} : null,
      links: text ? [...text.querySelectorAll('a[href]')].map((a) => ({text: said(a), url: a.href})) : [],
      card: cardLink ? {text: said(card), url: cardLink.href} : null,
      photos: [...art.querySelectorAll(S.photo)].map((i) => ({url: i.currentSrc || i.src, alt: i.alt || ''})),
      posters: [...art.querySelectorAll('video[poster]')].map((v) => ({url: v.poster})),
    };
  });
  const head = [...document.querySelectorAll(S.profile)].map(said).filter(Boolean).join('\\n');
  return {posts, head};
})()""".replace("SELECTORS", json.dumps(S, ensure_ascii=False)).replace("HOST_TEST", _HOST_JS)

# 推显示出来了没有：不在 X 上的页不用等
READY_JS = f"(() => !{_HOST_JS} || !!document.querySelector({json.dumps(S['tweet'])}))()"

# 菜单里找"删除"那一项，给它做个记号好点它（PICKED）；没有交回 false
PICK_JS = f"""(() => {{
  const words = {json.dumps(DELETE_WORDS, ensure_ascii=False)};
  const item = [...document.querySelectorAll({json.dumps(S["menu_item"])})]
    .find((el) => words.includes((el.innerText || '').trim()));
  if (item) item.setAttribute('data-dfy-pick', 'delete');
  return !!item;
}})()"""

# 页面上的提示条、警告、对话框（原样的字，去重），和网址
SEEN_JS = f"""(() => {{
  const notes = [];
  for (const el of document.querySelectorAll({json.dumps(S["notice"])})) {{
    const s = (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, {NOTE_CHARS});
    if (s && !notes.includes(s)) notes.push(s);
  }}
  return {{notes: notes.slice(0, 4), url: location.href}};
}})()"""

_STATUS = re.compile(r"^/(?:[^/]+|i/web)/status/(\d+)")


def is_x(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in HOSTS)


def is_notifications(url: str) -> bool:
    path = urlsplit(url).path
    return is_x(url) and (path == _NOTIFICATIONS or path.startswith(_NOTIFICATIONS + "/"))


def status_id(url: str) -> str | None:
    """推文页打开的是哪一条；不是推文页交回 None。"""
    m = _STATUS.match(urlsplit(url).path) if is_x(url) else None
    return m.group(1) if m else None


def status_url(url: str) -> str:
    """一条推的链接，去掉后面挂着的（/photo/1、?s=20 这些）；不是推的链接交回空。"""
    m = _STATUS.match(urlsplit(url).path) if is_x(url) else None
    return f"https://x.com{m.group(0)}" if m else ""


def focal(tweet_id: str) -> str:
    """推文页上打开的那一条：它自己的时间链接指着这一条（回复、上文的时间链接指着别的）。"""
    return f'{S["tweet"]}:has(a[href$="/status/{tweet_id}"] time)'


def within(scope: str, key: str) -> str:
    """scope 那一块里的 S[key]（比如打开的那条推上的赞）。"""
    return f"{scope} {S[key]}"


def when(iso) -> str:
    """推的时间（页面给的是 UTC 的 ISO）换成东京时间；认不出、没带时区的交回空。"""
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return ""
    return t.astimezone(TOKYO).strftime("%Y-%m-%d %H:%M") if t.tzinfo else ""


def big(url: str) -> str:
    """推里的图：页面上摆的是缩小的，细看要大的（name=large）。别的地址照旧。"""
    parts = urlsplit(url)
    if parts.hostname != "pbs.twimg.com" or not parts.path.startswith("/media/"):
        return url
    return urlunsplit(parts._replace(query=urlencode(dict(parse_qsl(parts.query)) | {"name": "large"})))


def key(post: dict) -> str:
    """认一条推：往下滚以后靠它认出哪些看过了。有链接按链接，没有按作者和字。"""
    return str(post.get("url") or "") or f"{post.get('user')}|{post.get('text')}"[:300]


def block(k: int, post: dict, opened: str | None,
          link: Callable[[str, str], int | None], pic: Callable[[str, str], int | None]) -> str:
    """第 k 条推排成几行字。链接和图交给 link(说明, 地址)、pic(地址, 说明) 编号，它们交回编号（不收的交回 None）。
    opened 是推文页打开的那一条，标出来。"""
    name, handle = _who(post.get("user"))
    who = f"{name}（{handle}）" if name and handle else (name or handle or "（没认出是谁）")
    url = str(post.get("url") or "")
    head = [f"【第 {k} 条{'·打开的这条' if opened and status_id(url) == opened else ''}】{who}"]
    if t := when(post.get("time")):
        head.append(t)
    if c := _one_line(post.get("context")):
        head.append(c)
    n = link(f"第 {k} 条推（{handle or name}）", url) if url else None
    if n:
        head.append(f"链接 {n}")
    lines = [" · ".join(head), _clean(post.get("text")) or "（没有字）"]
    if post.get("author"):
        link(f"{handle or name} 的主页", str(post["author"]))
    for a in post.get("links") or []:
        if isinstance(a, dict) and a.get("url"):
            link(_one_line(a.get("text")), str(a["url"]))
    card = post.get("card")
    if isinstance(card, dict) and card.get("url"):
        about = cut(_one_line(card.get("text")), CARD_CHARS) or "链接"
        c = link(f"第 {k} 条推带的链接：{about}", str(card["url"]))
        lines.append(f"（带着一个链接：{about}" + (f"，链接 {c}）" if c else "）"))
    if post.get("cut"):
        lines.append(f"（没显示全：点开链接 {n} 看全文）" if n else "（没显示全）")
    quote = post.get("quote")
    if isinstance(quote, dict) and (quote.get("text") or quote.get("user")):
        qn, qh = _who(quote.get("user"))
        lines.append(f"（引用 {qh or qn or '别人'}：{_clean(quote.get('text')) or '（没有字）'}）")
    photos = _numbered(pic, post.get("photos"), lambda p: (
        big(str(p["url"])), f"第 {k} 条推的图" + (f"（{_one_line(p['alt'])}）" if p.get("alt") else "")))
    posters = _numbered(pic, post.get("posters"), lambda p: (str(p["url"]), f"第 {k} 条推的视频封面"))
    bits = (["图 " + "、".join(map(str, photos))] if photos else []) + (
        ["视频，看得到封面：图 " + "、".join(map(str, posters))] if posters else [])
    if bits:
        lines.append("（" + "；".join(bits) + "）")
    return "\n".join(lines)


def _numbered(pic, items, spec) -> list[int]:
    """推里的图（或视频封面）逐张编号，交回编上了的那些号。"""
    out = []
    for p in items or []:
        if isinstance(p, dict) and p.get("url") and (n := pic(*spec(p))):
            out.append(n)
    return out


def _who(user) -> tuple[str, str]:
    """User-Name 那一块的字是"名字 / @号 / · / 几小时前"几行：取名字和 @号。"""
    lines = [s.strip() for s in str(user or "").splitlines() if s.strip()]
    handle = next((s for s in lines if s.startswith("@")), "")
    name = lines[0] if lines and lines[0] != handle else ""
    return name, handle


def _clean(s) -> str:
    return "\n".join(line.strip() for line in str(s or "").splitlines() if line.strip())


def _one_line(s) -> str:
    return " ".join(line.strip() for line in str(s or "").splitlines() if line.strip())


# ---- 动手 ----

@dataclass(frozen=True)
class _Switch:
    """开关一样的一样：点 press（要确认的再点 confirm），页面上变成 became 才算做成。"""
    doing: str  # 报错时说她在做什么
    press: str  # S 表里要点的
    became: str  # 点完变成的
    confirm: str | None
    did: str  # 做成了说什么（{who} 是关注的那个人）
    already: str  # 本来就是那样时说什么


_SWITCHES = {
    "like": _Switch("点赞", "like", "unlike", None, "点了赞", "本来就赞着，没再点"),
    "unlike": _Switch("取消赞", "unlike", "like", None, "取消了赞", "本来就没赞，没点"),
    "repost": _Switch("转推", "retweet", "unretweet", "retweet_confirm", "转了这条推", "本来就转着，没再点"),
    "unrepost": _Switch("取消转推", "unretweet", "retweet", "unretweet_confirm", "取消了转推", "本来就没转，没点"),
    "subscribe": _Switch("关注", "follow", "unfollow", None, "关注了 {who}", "本来就关注着 {who}，没再点"),
    "unsubscribe": _Switch("取消关注", "unfollow", "follow", "confirm", "取消了关注 {who}",
                           "本来就没关注 {who}，没点"),
}


def toggle(d: "Driver", verb: str, *, expected_id: str = "") -> dict:
    """点赞、转推、关注和它们的撤回（verb 是 _SWITCHES 里的一样）。先看状态：本来就是要的样子就不点。"""
    s = _SWITCHES[verb]
    if s.press in ("follow", "unfollow"):
        scope, url, who = _person(d, s.doing)
    else:
        (scope, url), who = _opened(d, s.doing, expected_id), ""
    press, became = within(scope, s.press), within(scope, s.became)
    if not d.poll(lambda: d.exists(press) or d.exists(became), ACT_SECONDS):
        raise _failed(d, f"找不到{s.doing}的按钮，没点")
    if d.exists(became):
        return _done(s.already.format(who=who), url)
    if s.confirm:  # 先点的那一下只是弹出菜单、确认框，点确认才算做了
        d.click(press)
        if not d.poll(lambda: d.exists(S[s.confirm]), ACT_SECONDS):
            raise _failed(d, f"点了以后没出来确认{s.doing}的按钮，没做成")
        press = S[s.confirm]
    _click_then(d, press, lambda: d.exists(became), ACT_SECONDS, s.doing, "它变过来")
    return _done(s.did.format(who=who), url)


def comment(d: "Driver", text: str, *, expected_id: str = "") -> dict:
    """回复推文页上打开的那条推。"""
    text = _words(text, "回复")
    tweet, _ = _opened(d, "回复", expected_id)
    _press(d, within(tweet, "reply"), "这条推上找不到回复的按钮，没回复")
    link = _compose(d, text)
    return _done("回复了这条推" + ("" if link else "（没拿到回复的链接）"), link)


def post(d: "Driver", text: str, picture: "Path | None" = None) -> dict:
    """发一条推（可以带一张图，picture 是电脑这一侧的文件）。打开发帖的写字框写，server.py 放在另开的一页上做。"""
    text = str(text or "").strip()
    if not text and picture is None:
        raise ToolError("没写发什么")
    d.goto(COMPOSE_URL)
    link = _compose(d, text, picture)
    return _done("发出去了" + ("" if link else "（没拿到这条的链接）"), link)


def delete(d: "Driver", url: str) -> dict:
    """删掉 X 上的一条推：打开它的链接，在它的菜单里点删除，再确认。菜单里没有删除（不是她发的）就不删。
    server.py 放在另开的一页上做。"""
    link = status_url(url)
    if not link:
        raise ToolError(f"这不是 X 上一条推的链接，没删：{url[:200]}")
    d.goto(link)
    tweet = focal(status_id(link) or "")
    if not d.poll(lambda: d.exists(tweet), ACT_SECONDS):
        raise _failed(d, "打开链接没见到这条推，没删")
    _press(d, within(tweet, "caret"), "这条推上找不到菜单，没删")
    if not d.poll(lambda: d.js(PICK_JS), ACT_SECONDS):
        raise _failed(d, "这条推的菜单里没有「删除」，没删")
    d.click(PICKED)
    if not d.poll(lambda: d.exists(S["confirm"]), ACT_SECONDS):
        raise _failed(d, "没出来确认删除的按钮，没删")
    _click_then(d, S["confirm"], lambda: not d.exists(tweet), ACT_SECONDS, "删除", "这条推没了",
                "可能删了也可能没删，先打开链接看一眼")
    return _done("删掉了这条推", link)


def _compose(d: "Driver", text: str, picture: "Path | None" = None) -> str | None:
    """在弹出来的写字框里写好、发出去，交回发出去的那一条的链接（提示条上没有就是 None）。
    等写字框，点它，有图就传图并等传上去，打字，读回来比一遍，等发送按钮能按，再点发送。
    点发送之前出了问题照实说没发，写字框不收：留在她那一页上的，她下一步离开时就放弃了（beforeunload 放行）；
    另开的那一页做完整页关掉。点了发送以后没等到写字框收起来（或者等的时候碰上总时限），说可能已经发出去了。"""
    if not d.poll(lambda: d.exists(S["box"]), ACT_SECONDS):
        raise _failed(d, "写字框没出来，没发")
    d.click(S["box"])
    if picture is not None:
        d.upload(S["file"], picture)
        if not d.poll(lambda: d.exists(S["attached"]), UPLOAD_SECONDS):
            raise _failed(d, "图没传上去，没发")
    d.type(text)
    got = d.text(S["box"])
    if _bare(got) != _bare(text):
        raise _failed(d, f"框里的字和要发的对不上，没发（框里是：{cut(got.strip(), NOTE_CHARS) or '空的'}）")
    if not d.poll(lambda: d.exists(SEND_READY), UPLOAD_SECONDS if picture is not None else ACT_SECONDS):
        raise _failed(d, "发送按钮一直是灰的，没发")
    _click_then(d, S["send"], lambda: not d.exists(S["box"]), SEND_SECONDS, "发送", "写字框收起来",
                "可能已经发出去了，先看一眼我的主页再决定要不要重发")
    try:
        d.poll(lambda: bool(d.href(S["toast_link"])), LINK_SECONDS)
        return status_url(d.href(S["toast_link"])) or None
    except ToolError:
        return None


def _click_then(d: "Driver", sel: str, done: Callable[[], bool], seconds: float, doing: str, seen: str,
                maybe: str = "可能没做成，也可能做了，先看一眼再决定要不要重来") -> None:
    """真正做事的那一下（点了就收不回来）：剩下的时间不够等 seconds 就不点，照实说没做；点了以后在 seconds 里等 done
    （见到 seen）成立。没等到、等的时候碰上总时限（common.TimeUp）、浏览器出了错，都是已经点下去了：按说不准交回
    （Unsure），写清为什么没等到、maybe（接下来怎么办）和页面上现在写着什么，不说没做完。照油管的 _click_then。"""
    if remaining(seconds) < seconds:
        raise ToolError(f"这一步剩下的时间不够等「{doing}」的结果，没点，这次没做")
    try:
        d.click(sel)
    except ToolError as exc:
        raise _failed(d, f"点「{doing}」时浏览器失去了回音（{exc}）：{maybe}", Unsure) from exc
    try:
        if d.poll(done, seconds):
            return
        why = f"等了 {seconds:g} 秒没见{seen}"
    except TimeUp:
        why = f"还没见{seen}就到了这一步的时限"
    except ToolError as e:
        why = f"等着见{seen}的时候浏览器出了错（{e}）"
    raise _failed(d, f"点了「{doing}」，{why}：{maybe}", Unsure)


def _opened(d: "Driver", doing: str, expected_id: str = "") -> tuple[str, str]:
    """推文页上打开的那一条：交回（它的选择器, 它的链接）。不在推文页上不动手。"""
    url = d.url()
    tid = status_id(url)
    if expected_id and tid != expected_id:
        raise ToolError(f"打开的不是选中的那条推，没{doing}")
    if not tid:
        raise ToolError(f"要先在 X 上点开一条推才能{doing}：现在这一页是 {url[:200]}")
    tweet = focal(tid)
    if not d.poll(lambda: d.exists(tweet), ACT_SECONDS):
        raise _failed(d, f"打开的这条推没显示出来，没{doing}")
    if expected_id and d.js(f"document.querySelectorAll({json.dumps(tweet)}).length") != 1:
        raise ToolError(f"认不准要动手的是哪一条推，没{doing}")
    return tweet, status_url(url)


def _person(d: "Driver", doing: str) -> tuple[str, str, str]:
    """关注的是谁：推文页上是打开的那条推的作者，主页上是这个人。交回（关注按钮所在的那一块, 主页链接, @号）。
    别的页（比如时间线）不动手：不知道是要关注谁。"""
    url = d.url()
    if status_id(url):
        tweet, _ = _opened(d, doing)
        home = d.href(f'{tweet} {S["user"]} a[href]')
        if not home:
            raise _failed(d, f"认不出打开的这条推是谁发的，没{doing}")
        return tweet, home, _handle(home)
    if is_x(url) and d.exists(S["profile"]):
        home = f"https://x.com/{urlsplit(url).path.strip('/').split('/')[0]}"
        return S["head_actions"], home, _handle(home)
    raise ToolError(f"要先在 X 上点开一条推或一个人的主页才能{doing}（关注的是推的作者，或者主页上的这个人）："
                    f"现在这一页是 {url[:200]}")


def _handle(home: str) -> str:
    return "@" + urlsplit(home).path.strip("/").split("/")[0]


def _press(d: "Driver", sel: str, missing: str) -> None:
    if not d.poll(lambda: d.exists(sel), ACT_SECONDS):
        raise _failed(d, missing)
    d.click(sel)


def _words(text: str, doing: str) -> str:
    text = str(text or "").strip()
    if not text:
        raise ToolError(f"没写{doing}什么")
    return text


def _bare(s: str) -> str:
    """比打进去的字时不管空白（写字框会改换行、空格的样子）。"""
    return re.sub(r"[\s\u200b-\u200d\ufeff]+", "", s)


def _done(said: str, url: str | None) -> dict:
    return {"done": said} | ({"url": url} if url else {})


def _failed(d: "Driver", what: str, kind: type[ToolError] = ToolError) -> ToolError:
    """没做成（kind 是 Unsure 时是说不准）：what 后面接上页面上现在写着什么。"""
    return kind(f"{what}。{_seen(d)}")


def _seen(d: "Driver") -> str:
    """页面上现在写着什么：提示条、警告、对话框的原话和网址。读不出来也照实说。"""
    try:
        got = d.js(SEEN_JS)
    except ToolError:
        return "（页面上的样子读不出来）"
    got = got if isinstance(got, dict) else {}
    notes = [str(n) for n in got.get("notes") or [] if str(n).strip()]
    said = "页面上写着：" + "".join(f"「{n}」" for n in notes) if notes else "页面上没有提示"
    return f"{said}；网址：{str(got.get('url') or '')[:200]}"
