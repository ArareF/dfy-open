"""各家的首页和关注：只看标题、作者、链接，不点开。交回的从上到下就是网站上的先后。"""

import os
import time

from plugins.bili import api as bili
from plugins.browser import cdp, x
from plugins.common import ToolError
from plugins.run import CDP
from plugins.youtube import api as youtube

X_HOME = "https://x.com/home"
NEW_WITHIN = 2 * 24 * 3600  # 关注的人的视频，这么多秒以内发的才算新


def _bili(videos: list[dict]) -> list[dict]:
    return [{"title": v["title"], "by": v["up"], "url": f"{bili.REFERER}/video/{v['bvid']}"} for v in videos]


def bili_home() -> list[dict]:
    return _bili(bili.Bili().recommend())


def bili_following() -> list[dict]:
    since = time.time() - NEW_WITHIN
    return _bili([v for v in bili.Bili().following() if v["at"] >= since])


def _youtube(videos: list[dict]) -> list[dict]:
    return [{"title": v["title"], "by": v["channel"], "url": youtube.watch_url(v["id"])} for v in videos]


def youtube_home() -> list[dict]:
    return _youtube(youtube.YouTube().recommend())


def youtube_subscriptions() -> list[dict]:
    return _youtube(youtube.YouTube().subscriptions())


def x_home() -> list[dict]:
    """另开一页看首页时间线，她正看着的那一页不动。没有时间的是广告。"""
    browser = cdp.Chromium(os.environ.get("BROWSER_CDP", CDP))
    with browser._http, browser.scratch() as d:
        d.goto(X_HOME)
        if not d.poll(lambda: d.exists(x.S["tweet"]), cdp.READY_SECONDS):
            raise ToolError("X 首页没显示出来，可能没登录")
        posts = (d.js(x.READ_JS) or {}).get("posts") or []
    out = []
    for p in posts:
        text = p["text"] or ("（发了图）" if p["photos"] or p["posters"] else "")
        if p["url"] and p["time"] and text:
            out.append({"title": text, "by": " ".join(x._who(p["user"])).strip(), "url": x.status_url(p["url"])})
    return out


SOURCES = (
    ("B站", "关注的人新发的", bili_following),
    ("B站", "首页推荐", bili_home),
    ("油管", "订阅的频道新发的", youtube_subscriptions),
    ("油管", "首页推荐", youtube_home),
    ("X", "首页", x_home),
)
ERRORS = (ToolError, bili.BiliError, youtube.YouTubeError)
