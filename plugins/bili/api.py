"""B 站国际版网页接口（字段按 bilibili-API-collect 文档和 dsh-bili-scroll 核对，10-25）。

站点是 https://www.bilibili.com/zh-Hans 。接口主机仍是 api.bilibili.com，每个请求带国际版页面
同样的 x-bili-locale-json，Referer 也是这个首页。


凭证在账号那块盘里：扫码登录（login.py）写进 COOKIE_FILE，这里每次请求前读一遍。
登没登录上，凭证文件一变、或者隔一小时，就重新问一次 B 站。分三种（login_state）：登着、凭证还在却掉了、从没登过。
他分享来的短链（b23.tv）先解开（unshort）：只跟一次跳转，不带她的登录。
没登录也能看首页、搜索、简介、评论和进度预览，只是看不到字幕、推荐不跟着它的口味走。
细看要的那几秒从 playurl 给的 DASH 流现截（plugins/video.py 的 Ffmpeg），不登录也给 480P 以内的。
流地址会过期：地址里带着 B 站自己写的过期时间（deadline），到了点就重新取（streams）；地址里没写的，
截失败一次就重新取一次再截（_Renewing）。
动手（点赞、评论、回复、关注，和撤回的取消赞、取消关注、删评论）都是 POST 表单，带着她的登录，csrf 填 bili_jct；
没登着就不发（_write）。B 站拒了只分出她接下来要做的事不一样的几种，其余照 B 站原话；
发出去了却没等到回音、回的看不懂、说成了却没给编号的，报做没做成说不准（common.Unsure）。
"""

import json
import logging
import math
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from functools import reduce
from hashlib import md5
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from plugins.common import USER_AGENT, Unsure, remaining, save_private
from plugins.video import (NO_TIME, STREAM_HEIGHT, Cut, CutError, Ffmpeg, Sheets, preview_board, short_of_time,
                           shots_board)

log = logging.getLogger(__name__)

COOKIE_FILE = Path(os.environ.get("BILI_HOME", Path.home() / "bili")) / "cookies.json"
REFERER = "https://www.bilibili.com/zh-Hans"
# 国际版首页脚本把这段塞进每个接口的查询参数；WBI 要把它算进签名（10-25 实请求 code 0）
LOCALE_PARAM = "x-bili-locale-json"
LOCALE_JSON = '{"c_locale":{"language":"zh","script":"Hans"},"always_translate":false}'
TIMEOUT_SECONDS = 15
LOGIN_RECHECK_SECONDS = 3600  # 凭证文件没变时，多久再问一次登没登录上（cookie 可能在白天过期）
WBI_REJECTED = (-403, -352)  # 签名不对（口令换了）或校验没过：换一次口令重试

API = "https://api.bilibili.com"
NAV = API + "/x/web-interface/nav"
COOKIE_INFO = "https://passport.bilibili.com/x/passport-login/web/cookie/info"  # 凭证要不要刷新（login --check 用）
# 他分享来的短链：302 到真正的地址（同 dfy/tools/external.py 的 _SHORT_HOSTS，tests/test_plugin_boundaries.py 对账）
SHORT_HOSTS = ("b23.tv", "bili2233.cn")
TOKYO = timezone(timedelta(hours=9))
BUVID = API + "/x/web-frontend/getbuvid"
RCMD = API + "/x/web-interface/wbi/index/top/feed/rcmd"
FOLLOWING = API + "/x/polymer/web-dynamic/v1/feed/all"  # 关注的人的动态
SEARCH = API + "/x/web-interface/wbi/search/type"
VIEW = API + "/x/web-interface/view"
PLAYER = API + "/x/player/wbi/v2"
VIDEOSHOT = API + "/x/player/videoshot"  # 进度预览，不签名（10-25 实测）
PLAYURL = API + "/x/player/wbi/playurl"  # 视频流（细看现截用），WBI 签名
DASH = 16  # playurl 的 fnval：要 DASH（音视频分开的两路）
AVC = 7  # DASH 里 codecid：7 是 AVC（解得最快），12 是 HEVC，13 是 AV1
STREAM_REFERER = "https://www.bilibili.com/"  # CDN 上的流不带 Referer 回 403
REPLY = API + "/x/v2/reply"
HISTORY_REPORT = API + "/x/v2/history/report"
# 动手（字段照 bilibili-API-collect 文档，待真机核对）
LIKE = API + "/x/web-interface/archive/like"  # aid、like：1 点赞，2 取消
UPLOAD_BFS = API + "/x/dynamic/feed/draw/upload_bfs"
UPLOAD_CATEGORY = "daily"
UPLOAD_BIZ = "new_dyn"
MAX_COMMENT_PICTURES = 9
MAX_PICTURE_BYTES = 20 * 1024 * 1024
_PICTURE_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}
REPLY_ADD = API + "/x/v2/reply/add"  # type、oid（aid）、message、plat；回复再加 root、parent（那一条的 rpid）
REPLY_LIKE = API + "/x/v2/reply/action"  # 评论点赞用 action=1、取消赞用 0，与视频点赞不同
REPLY_DEL = API + "/x/v2/reply/del"  # type、oid、rpid
RELATION = API + "/x/relation/modify"  # fid（UP 主的 mid）、act：1 关注，2 取消；re_src
ON, OFF = 1, 2  # like 和 act 都是这两个数
FOLLOW_FROM_VIDEO = 14  # re_src：从视频页关注的
WEB = 1  # plat：网页
# 写的时候 B 站拒了：只分出她接下来要做的事不一样的几种，其余照 B 站原话（"B 站说：<code> <message>"）。
# 真机上碰到别的、要她换个做法的码，再加进来
RELOGIN = "B 站的登录失效了，这次没做：要他重新扫码登录 B 站"
GUARDED = "被 B 站风控拦了，这次没做，过一阵再试"
MAYBE = "等了很久 B 站没有回音，可能做了也可能没做：先看一眼再决定要不要重来"
_REFUSED = {-101: RELOGIN, -111: RELOGIN, -352: GUARDED, -412: GUARDED}
_ALREADY = {65006: "已经点过赞了", 22014: "已经关注着了"}  # 算成了
_NOT_IN = {"lost": RELOGIN, "out": "没登录 B 站，这次没做：要他扫码登录 B 站"}

_MAX_CELL = 1280  # 外部接口说的格子尺寸，大过这个就不裁（10-25 实测是 480×270）
_MAX_GRID = 20

RCMD_SIZE = 12
HOME_LOCATION = 1430650  # 首页的 web_location
REPLY_SIZE = 20
REPLY_BY_LIKES = 1
VIDEO_COMMENTS = 1  # 评论区类型：视频
SUBTITLE_LANGS = ("ai-zh", "zh-CN", "zh-Hans", "zh")  # 先挑中文字幕
MIXIN_KEY_ENC_TAB = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
)
_WBI_DROP = str.maketrans("", "", "!'()*")


class BiliError(RuntimeError):
    """B 站那边没给（拦了、没这个视频、网断了）。原因原样交回身体。"""


def mixin_key(img_key: str, sub_key: str) -> str:
    raw = img_key + sub_key
    return reduce(lambda s, i: s + raw[i], MIXIN_KEY_ENC_TAB, "")[:32]


def sign(params: dict[str, Any], key: str, wts: int) -> dict[str, str]:
    """WBI 签名：加 wts，按键名排序，去掉值里的 !'()*，按 encodeURIComponent 编码后拼上 mixin key 取 MD5。"""
    signed = {k: str(v).translate(_WBI_DROP) for k, v in sorted((params | {"wts": wts}).items())}
    query = urlencode(signed, quote_via=quote, safe="")
    return signed | {"w_rid": md5((query + key).encode()).hexdigest()}


def _file_stem(url: str) -> str:
    """口令伪装成图片地址，取文件名（不能去访问它）。"""
    return str(url).rsplit("/", 1)[-1].split(".")[0]


def load_cookies(path: Path = COOKIE_FILE) -> dict[str, str]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise BiliError(f"凭证文件读不出来：{type(e).__name__}") from e
    if not isinstance(raw, dict):
        raise BiliError("凭证文件读不出来：不是一个对象")
    # 旧版扫码登录还存过 refresh_token：从来不用，也不该当 cookie 发出去
    return {str(k): str(v) for k, v in raw.items() if k != "refresh_token"}


def save_cookies(cookies: dict[str, str], path: Path = COOKIE_FILE) -> None:
    save_private(path, json.dumps(cookies, ensure_ascii=False))


class Bili:
    def __init__(self, transport: httpx.BaseTransport | None = None, cookie_file: Path = COOKIE_FILE,
                 clock=time.time, cut: Cut | None = None):
        self._cut = cut or Ffmpeg()
        self._http = httpx.Client(transport=transport, timeout=TIMEOUT_SECONDS, follow_redirects=True,
                                  headers={"User-Agent": USER_AGENT, "Referer": REFERER})
        self._cookie_file = cookie_file
        self._clock = clock
        self._wbi: tuple[date, str] | None = None  # 口令每天换（文档：每日更替）
        self._logged_in = False
        self.nav_mid: int | None = None  # 本次请求 nav 确认的账号，不沿用存档里的登录状态来认人
        self.me: dict = {}  # 登着的话，nav 说的这个号：昵称、等级、绑没绑手机（login --check 用）
        self._nav: tuple[float, int | None] = (0.0, None)  # 上次问 nav 的时间，和那时凭证文件的修改时间
        self._buvid = ""
        self._fresh = 0  # 首页推荐翻到第几刷
        # 最近一个视频的预览（每格的时间和大图；没有预览是 None），指定时间不用再下
        self._shot: tuple[tuple[str, int], tuple[list[int], Sheets] | None] | None = None
        self._plan: dict | None = None  # _shot 那些大图的时间和地址（_shot_plan）：存状态用，大图的字节不存
        self._streams: tuple[tuple[str, int], dict] | None = None  # 最近一个视频的两路流，没过期就不再取

    # ---- 两次调用之间留着的 ----

    def snapshot(self) -> dict:
        """这一次调用留下、下一次调用还要用的（能 json.dumps）：签名口令和那次问到的登录情况（重拿会招风控）、
        buvid、首页推荐翻到第几刷、最近一个视频的进度预览在哪（时间和大图地址）、最近一个视频的两路流。
        时刻都是墙钟（self._clock），换一个进程照样对得上。凭证不在这里：每次请求前现读凭证文件。"""
        return {
            "wbi": [self._wbi[0].isoformat(), self._wbi[1]] if self._wbi else None,
            "logged_in": self._logged_in, "me": dict(self.me), "nav": list(self._nav),
            "buvid": self._buvid, "fresh": self._fresh,
            "shot": {"key": list(self._shot[0]), "plan": self._plan} if self._shot else None,
            "streams": {"key": list(self._streams[0]), "dash": self._streams[1]} if self._streams else None,
        }

    def restore(self, data) -> None:
        """把 snapshot 存下的装回来。哪一样缺了、看不懂，那一样就当没有（下次用到时重新问 B 站），不报错。"""
        data = data if isinstance(data, dict) else {}
        wbi, nav = _kept_wbi(data.get("wbi")), _kept_nav(data.get("nav"))
        if wbi is None or nav is None:  # 口令和登没登录是同一次问到的：缺一样就都当没问过
            self._wbi, self._nav, self._logged_in, self.me = None, (0.0, None), False, {}
        else:
            self._wbi, self._nav, self._logged_in = wbi, nav, data.get("logged_in") is True
            self.me = dict(data["me"]) if self._logged_in and isinstance(data.get("me"), dict) else {}
        self._buvid = data["buvid"] if isinstance(data.get("buvid"), str) else ""
        self._fresh = data["fresh"] if _whole(data.get("fresh")) and data["fresh"] >= 0 else 0
        self._shot, self._plan, self._streams = None, None, None
        shot = data.get("shot") if isinstance(data.get("shot"), dict) else {}
        key = _kept_key(shot.get("key"))
        if key is not None and "plan" in shot and shot["plan"] is None:
            self._shot = (key, None)  # 这个视频没有进度预览
        elif key is not None and (plan := _kept_plan(shot.get("plan"))) is not None:
            self._plan, self._shot = plan, (key, _sheets(plan, self._bytes))
        streams = data.get("streams") if isinstance(data.get("streams"), dict) else {}
        key, dash = _kept_key(streams.get("key")), _kept_dash(streams.get("dash"))
        if key is not None and dash is not None:
            self._streams = (key, dash)

    # ---- 凭证 ----

    def _cookies(self) -> dict[str, str]:
        cookies = load_cookies(self._cookie_file)
        if not cookies.get("buvid3"):
            # 搜索要 buvid3（没有会被 -412 拦）；扫码登录时会存下，没登录过就现要一个
            if not self._buvid:
                self._buvid = str(self._json("GET", BUVID, cookies={})["buvid"])
            cookies["buvid3"] = self._buvid
        return cookies

    @property
    def logged_in(self) -> bool:
        self._wbi_key()
        return self._logged_in

    @property
    def cookie_file(self) -> Path:
        return self._cookie_file

    @property
    def login_state(self) -> str:
        """in 登着；lost 凭证还在，B 站却说没登录（掉了，要他重新扫码）；out 从没登过（凭证文件里没有 SESSDATA）。"""
        if self.logged_in:
            return "in"
        return "lost" if load_cookies(self._cookie_file).get("SESSDATA") else "out"

    def _wbi_key(self) -> str:
        now = self._clock()
        today = date.fromtimestamp(now)
        stamp = self._cookie_stamp()
        asked_at, asked_stamp = self._nav
        if self._wbi is None or self._wbi[0] != today or stamp != asked_stamp \
                or now - asked_at > LOGIN_RECHECK_SECONDS:
            # 没登录时 nav 回 -101，但口令照样给
            data = self._raw("GET", NAV, self._cookies(), params={LOCALE_PARAM: LOCALE_JSON}).get("data") or {}
            img = data.get("wbi_img") or {}
            self._wbi = (today, mixin_key(_file_stem(img.get("img_url", "")), _file_stem(img.get("sub_url", ""))))
            was = self._logged_in
            self._logged_in = bool(data.get("isLogin"))
            if was and not self._logged_in and stamp == asked_stamp:
                log.warning("B 站的登录掉了：凭证文件没变，B 站却说没登录（要他重新扫码登录）")
            self.me = {"uname": str(data.get("uname") or ""),
                       "level": (data.get("level_info") or {}).get("current_level"),
                       "mobile": bool(data.get("mobile_verified"))} if self._logged_in else {}
            self.nav_mid = data.get("mid") if self._logged_in else None
            self._nav = (now, stamp)
        return self._wbi[1]

    def _cookie_stamp(self) -> int | None:
        try:
            return self._cookie_file.stat().st_mtime_ns
        except OSError:
            return None

    # ---- 请求 ----

    def _raw(self, method: str, url: str, cookies: dict[str, str], **kw) -> dict:
        header = "; ".join(f"{k}={v}" for k, v in cookies.items() if v)
        try:
            r = self._http.request(method, url, headers={"Cookie": header} if header else {},
                                   timeout=self._timeout(), **kw)
            if r.status_code == 412:
                raise BiliError("被 B 站拦了（412，请求太频繁或者被当成机器）")
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise BiliError(f"连不上 B 站：{type(e).__name__} {e}") from e

    def _timeout(self) -> float:
        """这一次请求最多等多久：截在这次工具调用的总时限里（时限到了就不再发请求）。"""
        try:
            return remaining(TIMEOUT_SECONDS)
        except ToolError as e:  # 插件那层的总时限到了
            raise BiliError(str(e)) from e

    def _json(self, method: str, url: str, cookies: dict[str, str] | None = None, wbi: bool = False,
              **kw) -> Any:
        params = dict(kw.get("params") or {})
        params[LOCALE_PARAM] = LOCALE_JSON
        kw.pop("params", None)
        cookies = self._cookies() if cookies is None else cookies
        body = self._raw(method, url, cookies,
                         params=sign(params, self._wbi_key(), round(self._clock())) if wbi else params, **kw)
        if wbi and body.get("code") in WBI_REJECTED:
            # 口令按日期缓存，B 站换口令的时刻不一定是零点：清掉重取一次再试
            self._wbi = None
            body = self._raw(method, url, cookies, params=sign(params, self._wbi_key(), round(self._clock())), **kw)
        code = body.get("code")
        if code == -412:
            raise BiliError("被 B 站拦了（-412，请求太频繁或者被当成机器）")
        if code != 0:
            raise BiliError(f"B 站说：{code} {body.get('message', '')}")
        data = body.get("data")
        if isinstance(data, dict) and set(data) == {"v_voucher"}:
            # 风控：回"成功"，但只给一张验证码凭据、不给内容（10-25 本机没登录时搜索实测碰到）
            raise BiliError("被 B 站风控拦了（要过验证码），过一阵再试，或者先看别的")
        return data

    def needs_refresh(self) -> bool | None:
        """B 站说这份凭证该不该刷新了；没登着、问不出来是 None。"""
        cookies = self._cookies()
        if not cookies.get("bili_jct"):
            return None
        try:
            data = self._json("GET", COOKIE_INFO, cookies=cookies, params={"csrf": cookies["bili_jct"]})
        except BiliError:
            return None
        return bool((data or {}).get("refresh"))

    # ---- 短链 ----

    def unshort(self, url: str) -> str:
        """他分享来的短链指向哪：只跟一次跳转，不带她的登录（短链是外来的，带去哪都不该带凭证）。"""
        target = url if "://" in url else "https://" + url
        try:
            r = self._http.get(target, follow_redirects=False, timeout=self._timeout())
        except httpx.HTTPError as e:
            raise BiliError(f"连不上 B 站：{type(e).__name__} {e}") from e
        where = r.headers.get("Location", "")
        if not r.is_redirect or not where:
            raise BiliError(f"短链没解开（B 站回了 {r.status_code}）：{url[:200]}")
        return urljoin(target, where)

    # ---- 能看的 ----

    def recommend(self) -> list[dict]:
        """首页推荐，只留视频（直播、边栏、推广不要）。"""
        self._fresh += 1
        data = self._json("GET", RCMD, wbi=True, params={
            "fresh_type": 4, "ps": RCMD_SIZE, "fresh_idx": self._fresh, "fresh_idx_1h": self._fresh,
            "brush": self._fresh, "web_location": HOME_LOCATION})
        return [{"bvid": x["bvid"], "title": x.get("title", ""), "up": (x.get("owner") or {}).get("name", ""),
                 "seconds": x.get("duration") or 0}
                for x in (data or {}).get("item") or []
                if x.get("goto") == "av" and not x.get("business_info") and x.get("bvid")]

    def following(self) -> list[dict]:
        """关注的人最近发的视频，新的在前。at 是发出的时刻（秒）。"""
        if self.login_state != "in":
            raise BiliError(_NOT_IN.get(self.login_state, RELOGIN))
        data = self._json("GET", FOLLOWING, params={"type": "video", "page": 1})
        out = []
        for x in (data or {}).get("items") or []:
            author, major = x["modules"]["module_author"], x["modules"]["module_dynamic"].get("major") or {}
            if v := major.get("archive"):
                out.append({"bvid": v["bvid"], "title": v["title"], "up": author["name"], "at": int(author["pub_ts"])})
        return out

    def search(self, keyword: str) -> list[dict]:
        data = self._json("GET", SEARCH, wbi=True, params={"search_type": "video", "keyword": keyword, "page": 1})
        return [{"bvid": x["bvid"], "title": x.get("title", ""), "up": x.get("author", ""),
                 "length": x.get("duration", ""), "zone": x.get("typename", "")}
                for x in (data or {}).get("result") or [] if x.get("type") == "video" and x.get("bvid")]

    def video(self, bvid: str) -> dict:
        d = self._json("GET", VIEW, params={"bvid": bvid})
        return {"bvid": d["bvid"], "aid": d["aid"], "cid": d["cid"], "title": d.get("title", ""),
                "desc": d.get("desc", ""), "seconds": d.get("duration") or 0, "zone": d.get("tname", ""),
                "up": (d.get("owner") or {}).get("name", ""), "mid": (d.get("owner") or {}).get("mid") or 0,
                "pubdate": d.get("pubdate") or 0,
                "views": (d.get("stat") or {}).get("view", 0), "replies": (d.get("stat") or {}).get("reply", 0)}

    def subtitle(self, aid: int, cid: int) -> str | None:
        """一条字幕的全文；没有字幕（或没登录，接口回空列表）是 None。"""
        data = self._json("GET", PLAYER, wbi=True, params={"aid": aid, "cid": cid})
        subs = ((data or {}).get("subtitle") or {}).get("subtitles") or []
        if not subs:
            return None
        pick = next((s for lang in SUBTITLE_LANGS for s in subs if s.get("lan") == lang), subs[0])
        url = str(pick.get("subtitle_url", ""))
        body = self._raw("GET", "https:" + url if url.startswith("//") else url, {})
        return "\n".join(str(x.get("content", "")) for x in body.get("body") or [])

    def comments(self, aid: int) -> list[dict]:
        data = self._json("GET", REPLY, params={"type": VIDEO_COMMENTS, "oid": aid, "sort": REPLY_BY_LIKES,
                                                "nohot": 1, "ps": REPLY_SIZE, "pn": 1})
        return [{"who": (r.get("member") or {}).get("uname", ""), "text": (r.get("content") or {}).get("message", ""),
                 "likes": r.get("like", 0), "replies": r.get("rcount", 0), "rpid": r.get("rpid") or 0}
                for r in (data or {}).get("replies") or []]

    def report(self, aid: int, cid: int, progress: int) -> None:
        """看到哪记进这个号的观看历史（推荐会跟着学）。没记上不影响看，只留日志。"""
        cookies = self._cookies()
        if not cookies.get("SESSDATA") or not cookies.get("bili_jct"):
            return
        try:
            self._json("POST", HISTORY_REPORT, cookies=cookies,
                       data={"aid": aid, "cid": cid, "progress": progress, "csrf": cookies["bili_jct"]})
        except BiliError as e:
            log.warning("观看历史没记上：%s", e)

    # ---- 动手 ----

    def like(self, aid: int, on: bool = True) -> str | None:
        """点赞（on=False 是取消）。B 站说本来就点过了，交回它这么说的那句话；否则 None。"""
        return self._write(LIKE, {"aid": aid, "like": ON if on else OFF}).get("already")

    def subscribe(self, mid: int, on: bool = True) -> str | None:
        """关注 UP 主（on=False 是取消）。B 站说本来就关注着，交回它这么说的那句话；否则 None。"""
        return self._write(RELATION, {"fid": mid, "act": ON if on else OFF, "re_src": FOLLOW_FROM_VIDEO}).get("already")

    def _write_login(self) -> tuple[str, str]:
        state = self.login_state
        cookies = self._cookies()
        if state != "in" or not cookies.get("bili_jct"):
            raise BiliError(_NOT_IN.get(state, RELOGIN))
        header = "; ".join(f"{k}={v}" for k, v in cookies.items() if v)
        return header, cookies["bili_jct"]

    def upload_picture(self, data: bytes, mime: str) -> dict:
        """先传图，哪怕没等到图床回音，也能确定评论还没发。"""
        header, csrf = self._write_login()
        try:
            r = self._http.post(UPLOAD_BFS, params={LOCALE_PARAM: LOCALE_JSON}, headers={"Cookie": header},
                                data={"category": UPLOAD_CATEGORY, "biz": UPLOAD_BIZ, "csrf": csrf},
                                files={"file_up": (f"picture.{_PICTURE_EXT[mime]}", data, mime)}, timeout=self._timeout())
        except httpx.HTTPError as e:
            raise BiliError(f"上传图片时连不上 B 站，评论没发：{type(e).__name__} {e}") from e
        if r.status_code == 412:
            raise BiliError(GUARDED)
        try:
            r.raise_for_status()
            body = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise BiliError(f"上传图片时 B 站回的看不懂，评论没发：{type(e).__name__} {e}") from e
        if not isinstance(body, dict) or type(body.get("code")) is not int:
            raise BiliError("上传图片时 B 站回的看不懂，评论没发")
        code = body["code"]
        if code in _REFUSED:
            raise BiliError(_REFUSED[code])
        if code != 0:
            raise BiliError(f"上传图片被 B 站拒了（{code} {body.get('message', '')}），评论没发")
        info = body.get("data")
        if not isinstance(info, dict):
            raise BiliError("上传图片没拿到地址或尺寸，评论没发")
        if "v_voucher" in info:
            raise BiliError(GUARDED)
        url, width, height = info.get("image_url"), info.get("image_width"), info.get("image_height")
        size = info.get("img_size", round(len(data) / 1024, 2))
        if (not isinstance(url, str) or not url.strip() or type(width) is not int or width <= 0
                or type(height) is not int or height <= 0 or type(size) not in (int, float)
                or size < 0 or not math.isfinite(size)):
            raise BiliError("上传图片没拿到地址或尺寸，评论没发")
        return {"img_src": url, "img_width": width, "img_height": height, "img_size": size}

    def comment(self, aid: int, text: str, to: int | None = None,
                pictures: list[tuple[bytes, str]] | None = None, *, root: int | None = None,
                subject_type: int = VIDEO_COMMENTS) -> dict:
        """在这个评论区发一条评论（to 是要回的那一条，root 是这串的主评）。交回 {"rpid", "toast"}。
        B 站说成了却没给编号，就不知道发出去没有。"""
        form = {"type": subject_type, "oid": aid, "message": text, "plat": WEB}
        if to is not None:
            form |= {"root": to if root is None else root, "parent": to}
        if pictures:
            uploaded = [self.upload_picture(raw, mime) for raw, mime in pictures]
            form["pictures"] = json.dumps(uploaded, ensure_ascii=False)
        data = self._write(REPLY_ADD, form)
        rpid = data.get("rpid")
        if isinstance(rpid, bool) or not isinstance(rpid, int) or rpid <= 0:
            raise Unsure("B 站说成了，却没给这条评论的编号：不确定发出去没有，先看评论区")
        return {"rpid": rpid, "toast": str(data.get("success_toast") or "")}

    def like_comment(self, subject_type: int, oid: int, rpid: int, on: bool) -> None:
        self._write(REPLY_LIKE, {"type": subject_type, "oid": oid, "rpid": rpid, "action": int(on)})

    def delete(self, aid: int, rpid: int) -> None:
        """删掉这个视频下面的一条评论（只该是她自己发的：身体那边核对过才会来删）。"""
        self._write(REPLY_DEL, {"type": VIDEO_COMMENTS, "oid": aid, "rpid": rpid})

    def _write(self, url: str, form: dict[str, Any]) -> dict:
        """带着她的登录 POST 一次（csrf 填 bili_jct），交回 data。没登着就不发。
        算成了的（已经点过赞、已经关注着）交回 {"already": 那句话}。发出去了却没等到回音、回的看不懂：说不准（Unsure）。"""
        header, csrf = self._write_login()
        try:
            r = self._http.post(url, params={LOCALE_PARAM: LOCALE_JSON}, data=form | {"csrf": csrf},
                                headers={"Cookie": header}, timeout=self._timeout())
        except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError) as e:
            raise Unsure(f"{MAYBE}（{type(e).__name__}）") from e
        except httpx.HTTPError as e:
            raise BiliError(f"连不上 B 站，这次没做：{type(e).__name__} {e}") from e
        if r.status_code == 412:
            raise BiliError(GUARDED)
        try:
            r.raise_for_status()
            body = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise Unsure(f"B 站回的看不懂，不确定做没做成：先看一眼（{type(e).__name__} {e}）") from e
        code = body.get("code") if isinstance(body, dict) else None
        if not _whole(code):
            raise Unsure("B 站没给操作结果，不确定做没做成，先看一眼再决定要不要重来")
        if code in _ALREADY and url in (LIKE, RELATION):
            return {"already": _ALREADY[code]}
        if code in _REFUSED:
            raise BiliError(_REFUSED[code])
        if code != 0:
            raise BiliError(f"B 站说：{code} {body.get('message', '')}")
        data = body.get("data")
        data = data if isinstance(data, dict) else {}
        if "v_voucher" in data:  # 风控：回"成功"，只给一张验证码凭据（10-25 真碰到过）
            raise BiliError(GUARDED)
        return data

    def frames(self, bvid: str, cid: int) -> dict | None:
        """打开视频时的进度预览拼成一张（plugins.video.preview_board 交回的样子）：沿时间线取 PREVIEW_BOARD_CELLS 格。
        没有预览图时是 None。
        10-25 实测：image 是雪碧图，时间在 pvdata（大端 uint16，单位秒），格子数可以比时间点多，多的是空的。
        """
        key = (bvid, cid)
        if self._shot is None or self._shot[0] != key:
            if short_of_time():  # 把时间留给页（plugins.video.PREVIEW_RESERVE_SECONDS）
                raise BiliError(NO_TIME)
            data = self._json("GET", VIDEOSHOT, params={"bvid": bvid, "cid": cid})
            plan = _shot_plan(data if isinstance(data, dict) else {}, self._bytes)
            self._plan, self._shot = plan, (key, None if plan is None else _sheets(plan, self._bytes))
        shot = self._shot[1]
        if shot is None:
            return None
        times, sheets = shot
        return preview_board(times, sheets)

    def streams(self, bvid: str, cid: int, fresh: bool = False) -> dict:
        """这个视频的两路流（_dash 交回的样子）。同一个视频取过就接着用，到了流地址里 B 站自己写的过期时间
        （deadline）就重新取；fresh：截失败了、地址里又没写过期时间，重新取一次（_Renewing）。"""
        key = (bvid, cid)
        cached = self._streams
        if fresh or cached is None or cached[0] != key or any(
                s is not None and (d := deadline(s["url"])) is not None and self._clock() >= d
                for s in cached[1].values()):
            data = self._json("GET", PLAYURL, wbi=True, params={"bvid": bvid, "cid": cid, "fnval": DASH})
            self._streams = (key, _dash(data if isinstance(data, dict) else {}))
        return self._streams[1]

    def shots(self, v: dict, at: list[int]) -> dict:
        """那几秒的真画面拼成一张（plugins.video.shots_board 交回的样子），从 DASH 的视频流现截。"""
        stream = self.streams(v["bvid"], v["cid"])["video"]
        if stream is None:
            raise BiliError("这个视频没取到能截画面的视频流，看不了真画面")
        return shots_board(self._renewing(v, "video"), stream, at, v["seconds"], BiliError)

    def sound(self, v: dict, start: int, end: int) -> bytes:
        """从第 start 秒到第 end 秒的声音（ogg），从 DASH 里码率最小的那路音频现截。"""
        stream = self.streams(v["bvid"], v["cid"])["audio"]
        if stream is None:
            raise BiliError("这个视频没取到能截声音的音频流，听不了")
        try:
            return self._renewing(v, "audio").sound(stream, start, end - start)
        except CutError as e:
            raise BiliError(str(e)) from e

    def _renewing(self, v: dict, kind: str) -> "_Renewing":
        return _Renewing(self._cut, lambda: self.streams(v["bvid"], v["cid"], fresh=True)[kind])

    def _bytes(self, url: str) -> bytes:
        """雪碧图和时间索引在图片域名上，不带登录 cookie。"""
        if url.startswith("//"):
            url = "https:" + url
        try:
            r = self._http.get(url, timeout=self._timeout())
            if r.status_code == 412:
                raise BiliError("被 B 站拦了（412，请求太频繁或者被当成机器）")
            r.raise_for_status()
            return r.content
        except httpx.HTTPError as e:
            raise BiliError(f"连不上 B 站：{type(e).__name__} {e}") from e



class _Renewing:
    """这一次细看、听用的现截（plugins.video.Cut）：流地址里没写过期时间的，截失败一次就重新取一次流、再截；
    这一次里只重取一次，之后几格都用重取到的那路。地址里写了过期时间的，到点由 Bili.streams 换新的，
    这里截失败照实说（不是地址过期了）。几格同时截（plugins.video.SHOTS_AT_ONCE）：重取那一下上锁，
    同时失败的几格只取一次，都用取到的那份再截。"""

    def __init__(self, cut: Cut, renew: Callable[[], dict | None]):
        self._cut = cut
        self._renew = renew
        self._fresh: dict | None = None
        self._renewed = False
        self._lock = threading.Lock()

    def shot(self, stream: dict, at: int) -> bytes:
        return self._again(stream, lambda s: self._cut.shot(s, at))

    def sound(self, stream: dict, start: int, length: int) -> bytes:
        return self._again(stream, lambda s: self._cut.sound(s, start, length))

    def _again(self, stream: dict, cut: Callable[[dict], bytes]) -> bytes:
        used = self._fresh or stream
        try:
            return cut(used)
        except CutError:
            if deadline(used["url"]) is not None:
                raise
            with self._lock:
                if not self._renewed:
                    self._renewed = True
                    log.info("流地址没写过期时间、截不成了：重新取一次流")
                    self._fresh = self._renew()
                fresh = self._fresh
            if fresh is None or fresh is used:  # 没取到，或者用的已经是重取的那份：照实说
                raise
            return cut(fresh)


def deadline(url: str) -> float | None:
    """B 站流地址里自己写的过期时间（deadline=秒，Unix 时间）；没写、看不懂为 None。"""
    got = parse_qs(urlsplit(url).query).get("deadline", [""])[0]
    return float(got) if got.isdigit() else None


def _dash(data: dict) -> dict:
    """playurl 的 DASH 里挑两路：{"video": 短边 STREAM_HEIGHT 以内、先挑 AVC 再挑最清楚的, "audio": 码率最小的}，
    没有的是 None。地址只收 https（主地址不是就看备用地址）；CDN 要带 Referer 和 UA。"""
    dash = data.get("dash") if isinstance(data.get("dash"), dict) else {}
    videos = [(f, url) for f in dash.get("video") or [] if isinstance(f, dict)
              for url in [_https(f)] if url and 0 < _short(f) <= STREAM_HEIGHT]
    audios = [(f, url) for f in dash.get("audio") or [] if isinstance(f, dict) for url in [_https(f)] if url]
    video = max(videos, key=lambda x: (x[0].get("codecid") == AVC, _short(x[0])), default=None)
    audio = min(audios, key=lambda x: _number(x[0].get("bandwidth")), default=None)
    headers = {"Referer": STREAM_REFERER, "User-Agent": USER_AGENT}
    return {"video": {"url": video[1], "headers": headers} if video else None,
            "audio": {"url": audio[1], "headers": headers} if audio else None}


def _https(f: dict) -> str:
    """一路流的 https 地址：主地址（baseUrl / base_url）不是 https 就挑备用地址里的。"""
    backups = f.get("backupUrl") or f.get("backup_url") or []
    for url in [f.get("baseUrl") or f.get("base_url"), *(backups if isinstance(backups, list) else [])]:
        if isinstance(url, str) and url.startswith("https://"):
            return url
    return ""


def _short(f: dict) -> int:
    return min(_number(f.get("width"), 0), _number(f.get("height"), 0))


def _number(v, missing=float("inf")):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else missing


def is_short(url: str) -> bool:
    """是不是 B 站的短链（b23.tv 这种）。"""
    host = (urlsplit(url if "://" in url else "https://" + url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in SHORT_HOSTS)


def sessdata_expiry(cookies: dict[str, str]) -> date | None:
    """凭证哪天到期：SESSDATA 解开是"一串,到期的秒,一串"（东京的日期）；看不出来是 None。"""
    parts = unquote(cookies.get("SESSDATA", "")).split(",")
    if len(parts) < 2 or not parts[1].isdigit():
        return None
    try:
        return datetime.fromtimestamp(int(parts[1]), TOKYO).date()
    except (OverflowError, OSError, ValueError):
        return None


def _shot(data: dict, fetch) -> tuple[list[int], Sheets] | None:
    """把 videoshot 的 data 收成每格的时间和大图。没有图就是 None。时间优先用 index，否则读 pvdata。"""
    plan = _shot_plan(data, fetch)
    return None if plan is None else _sheets(plan, fetch)


def _sheets(plan: dict, fetch) -> tuple[list[int], Sheets]:
    """照 _shot_plan 的那一份建出每格的时间和大图（大图用到哪张才下）。"""
    return plan["times"], Sheets(plan["urls"], plan["columns"], plan["width"], plan["height"], plan["per"],
                                 plan["count"], fetch, BiliError, size=tuple(plan["size"]))


def _shot_plan(data: dict, fetch) -> dict | None:
    """videoshot 的 data 里建大图要的那几样（能 json.dumps，存状态用的就是它）：每格的时间 times、大图地址 urls、
    每行几格 columns、每格 width×height、每张几格 per、一共几格 count、大图多大 size。没有图就是 None。"""
    urls = [str(u) for u in data.get("image") or [] if u]
    if not urls:
        return None
    try:
        x_len, y_len = int(data["img_x_len"]), int(data["img_y_len"])
        x_size, y_size = int(data["img_x_size"]), int(data["img_y_size"])
    except (KeyError, TypeError, ValueError) as e:
        raise BiliError("进度预览的尺寸对不上") from e
    if not 1 <= x_len <= _MAX_GRID or not 1 <= y_len <= _MAX_GRID \
            or not 1 <= x_size <= _MAX_CELL or not 1 <= y_size <= _MAX_CELL:
        raise BiliError("进度预览的尺寸对不上")
    per = x_len * y_len
    times = _times(data.get("index"))
    if times is None:
        url = str(data.get("pvdata") or "")
        if not url:
            return None
        raw = fetch(url)
        if len(raw) < 2 or len(raw) % 2:
            raise BiliError("进度预览的时间对不上")
        times = [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)]
    count = min(len(times), len(urls) * per)
    return {"times": times[:count], "urls": urls, "columns": x_len, "width": x_size, "height": y_size, "per": per,
            "count": count, "size": [x_len * x_size, y_len * y_size]}


# ---- 装回存下的状态时的核对（状态文件她改得到，可能是坏的）：看不懂的交回 None ----

def _whole(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _kept_wbi(v) -> tuple[date, str] | None:
    if not (isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], str) and v[1]):
        return None
    try:
        return date.fromisoformat(v[0]), v[1]
    except ValueError:
        return None


def _kept_nav(v) -> tuple[float, int | None] | None:
    if not (isinstance(v, list) and len(v) == 2 and isinstance(v[0], (int, float)) and not isinstance(v[0], bool)
            and (v[1] is None or _whole(v[1]))):
        return None
    return float(v[0]), v[1]


def _kept_key(v) -> tuple[str, int] | None:
    """是哪个视频的：（bvid, cid）。"""
    if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and v[0] and _whole(v[1]):
        return v[0], v[1]
    return None


def _kept_plan(v) -> dict | None:
    """_shot_plan 的那一份；尺寸的范围和 _shot_plan 里核对 B 站给的是同一套。"""
    if not isinstance(v, dict):
        return None
    times, urls, size = v.get("times"), v.get("urls"), v.get("size")
    numbers = [v.get(k) for k in ("columns", "width", "height", "per", "count")]
    if not (isinstance(times, list) and all(_whole(t) for t in times)
            and isinstance(urls, list) and urls and all(isinstance(u, str) and u for u in urls)
            and all(_whole(n) and n >= 1 for n in numbers)
            and isinstance(size, list) and len(size) == 2 and all(_whole(n) and n >= 1 for n in size)):
        return None
    columns, width, height, per, count = numbers
    if (columns > _MAX_GRID or per > _MAX_GRID * _MAX_GRID or width > _MAX_CELL or height > _MAX_CELL
            or count > len(times) or count > len(urls) * per):
        return None
    return {"times": times[:count], "urls": urls, "columns": columns, "width": width, "height": height, "per": per,
            "count": count, "size": size}


def _kept_dash(v) -> dict | None:
    """_dash 交回的那两路流：每路是 None 或 {"url": https 地址, "headers": {…}}。"""
    if not isinstance(v, dict) or set(v) != {"video", "audio"}:
        return None
    for s in v.values():
        if s is None:
            continue
        if not (isinstance(s, dict) and isinstance(s.get("url"), str) and s["url"].startswith("https://")
                and isinstance(s.get("headers"), dict)
                and all(isinstance(k, str) and isinstance(x, str) for k, x in s["headers"].items())):
            return None
    return {k: None if s is None else {"url": s["url"], "headers": dict(s["headers"])} for k, s in v.items()}


def _times(index: Any) -> list[int] | None:
    """index 非空才用。空的（10-25 实测就是空的）改读 pvdata。"""
    if not isinstance(index, list) or not index:
        return None
    out = []
    for x in index:
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            return None
        out.append(int(x))
    return out
