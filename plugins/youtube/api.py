"""油管：经 yt-dlp 取视频信息、字幕、进度预览和热门评论（10-30 本机对真油管实测）；细看时现截那几秒的真画面。

yt-dlp 只取信息，不下载视频；细看要的那几秒由 ffmpeg 直接从流地址截（plugins/video.py 的 Ffmpeg），
流是打开视频时从 formats 里挑的两路（_streams）。实测记下的几件事：
- 本机 IPv6 连不上时 yt-dlp 每次都要等它超时（一次搜索 35 秒）。工作室本来也只走 IPv4（deploy/entrypoint.sh），
  这里固定从 IPv4 出去。
- 油管要先跑一段 JavaScript 才给视频地址（没有 deno 时每次打开都失败）。yt-dlp 默认只用 deno，
  先找 venv 的 bin 再找 PATH，还要同版本的挑战脚本 yt-dlp-ejs：两样都由 yt-dlp[default,deno] 装进工作室镜像的 venv
  （pyproject.toml 的 studio 组）。deno 往 stderr 写任何东西 yt-dlp 都当失败，镜像里设了 DENO_NO_UPDATE_CHECK=1。
  不用 ignore_no_formats_error：它会把"私密视频""要确认年龄"这类原因吞掉。
- 字幕是 automatic_captions / subtitles 里 json3 格式的地址，用 httpx 另取；进度预览是 storyboard 格式
  （sb0 最大，320×180，一张图 3×3 格，每格 1/fps 秒）。
- 评论要 getcomments，max_comments 的第二个数是"顶层评论最多几条"，写 0 就一条都不给。

凭证在账号那块盘里：login.py 写进 COOKIE_FILE（Netscape 格式的 cookies.txt），每次调用都交给 yt-dlp，
yt-dlp 用完会把刷新过的 cookie 写回这个文件。没登录也能搜、看视频、看字幕和评论，只是没有首页推荐。
登录了的，打开视频时 yt-dlp 把它记进这个号的观看记录（和 B 站一样，推荐跟着它的口味走）。
"""

import json
import logging
import math
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from plugins.common import USER_AGENT, remaining
from plugins.video import STREAM_HEIGHT, Cut, CutError, Ffmpeg, Sheets, preview_board, shots_board

log = logging.getLogger(__name__)

COOKIE_FILE = Path(os.environ.get("YOUTUBE_HOME", Path.home() / "youtube")) / "cookies.txt"
TIMEOUT_SECONDS = 15
LIST_SIZE = 12
COMMENTS = 20
SUBTITLE_LANGS = ("zh-Hans", "zh-CN", "zh", "zh-Hant", "zh-TW", "zh-HK")  # 有人工的中文字幕先挑它
LOGIN_COOKIES = ("SAPISID", "__Secure-3PAPISID")  # cookies.txt 里有这几个之一才算登着谷歌账号
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_MAX_CELL = 1280
_MAX_GRID = 20
_BASE = {"quiet": True, "no_warnings": True, "skip_download": True, "noprogress": True,
         "source_address": "0.0.0.0", "extractor_retries": 0}

# (地址, 这一次另加的 yt-dlp 选项) → yt-dlp 的信息字典。测试里换成假的
Extract = Callable[[str, dict], dict]


class YouTubeError(RuntimeError):
    """油管那边没给（拦了、没这个视频、网断了）。原因原样交回身体。"""


def ytdlp_extract(url: str, opts: dict) -> dict:
    import yt_dlp

    try:
        with yt_dlp.YoutubeDL(_BASE | opts) as y:
            return y.sanitize_info(y.extract_info(url, download=False))
    except yt_dlp.utils.DownloadError as e:
        raise YouTubeError(_why(str(e))) from e


def _why(message: str) -> str:
    text = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?", "", message.strip())
    if "confirm you" in text and "bot" in text:
        return f"被油管当成机器人拦了（要登录确认）：{text[:200]}"
    return f"油管说：{text[:300]}"


class YouTube:
    def __init__(self, extract: Extract = ytdlp_extract, transport: httpx.BaseTransport | None = None,
                 cookie_file: Path = COOKIE_FILE, cut: Cut | None = None):
        self._extract = extract
        self._cut = cut or Ffmpeg()
        # 和 yt-dlp 一样只从 IPv4 出去
        self._http = httpx.Client(transport=transport or httpx.HTTPTransport(local_address="0.0.0.0"),
                                  timeout=TIMEOUT_SECONDS, follow_redirects=True,
                                  headers={"User-Agent": USER_AGENT})
        self._cookie_file = cookie_file
        self._sheets: tuple[str, Sheets | None] = ("", None)  # 最近一个视频的预览大图，指定时间不用再下

    @property
    def logged_in(self) -> bool:
        try:
            text = self._cookie_file.read_text(encoding="utf-8")
        except OSError:
            return False
        return any(f"\t{name}\t" in text for name in LOGIN_COOKIES)

    def _ask(self, url: str, **opts: Any) -> dict:
        opts["socket_timeout"] = self._timeout()
        if self.logged_in:
            opts["cookiefile"] = str(self._cookie_file)
        return self._extract(url, opts)

    def _timeout(self) -> float:
        """这一次请求最多等多久：截在这次工具调用的总时限里（时限到了就不再发请求）。"""
        try:
            return remaining(TIMEOUT_SECONDS)
        except ToolError as e:
            raise YouTubeError(str(e)) from e

    # ---- 列表 ----

    def recommend(self) -> list[dict]:
        if not self.logged_in:
            raise YouTubeError("没登录油管，看不了首页推荐；可以 search 搜一个词，或者打开一个视频")
        # yt-dlp 2026.11 里 :ytrec 配 extract_flat=True 只交回 _type=url（feed/recommended），不展开条目
        return _entries(self._ask(":ytrec", extract_flat="in_playlist", playlistend=LIST_SIZE))

    def subscriptions(self) -> list[dict]:
        """订阅的频道最近发的视频。一个都没订时油管给的是一串推荐的频道，_entries 不收，交回空的。"""
        if not self.logged_in:
            raise YouTubeError("没登录油管，看不了订阅的频道")
        return _entries(self._ask(":ytsubs", extract_flat="in_playlist", playlistend=LIST_SIZE))

    def search(self, query: str) -> list[dict]:
        return _entries(self._ask(f"ytsearch{LIST_SIZE}:{query}", extract_flat=True))

    def channel(self, url: str) -> dict:
        info = self._ask(url.rstrip("/") + "/videos", extract_flat=True, playlistend=LIST_SIZE)
        return {"title": str(info.get("channel") or info.get("uploader") or info.get("title") or ""),
                "url": url, "items": _entries(info)}

    # ---- 一个视频 ----

    def video(self, video_id: str) -> dict:
        info = self._ask(watch_url(video_id), mark_watched=self.logged_in)
        if not info.get("id"):
            raise YouTubeError("油管没给这个视频的信息")
        return {"id": str(info["id"]), "title": str(info.get("title") or ""),
                "channel": str(info.get("channel") or info.get("uploader") or ""),
                "channel_url": str(info.get("channel_url") or info.get("uploader_url") or ""),
                "seconds": int(info.get("duration") or 0), "views": info.get("view_count") or 0,
                "date": str(info.get("upload_date") or ""), "desc": str(info.get("description") or ""),
                "category": "、".join(info.get("categories") or []), "live": info.get("live_status") == "is_live",
                "comments": info.get("comment_count"),
                "captions": _pick_caption(info), "storyboard": _storyboard(info), "streams": _streams(info)}

    def subtitle(self, v: dict) -> tuple[str, str] | None:
        """（字幕全文，是哪一种字幕）；没有字幕是 None。"""
        pick = v["captions"]
        if pick is None:
            return None
        body = self._get(pick["url"])
        try:
            events = json.loads(body).get("events") or []
        except (ValueError, AttributeError) as e:
            raise YouTubeError("字幕读不出来") from e
        lines: list[str] = []
        for e in events:
            line = "".join(str(s.get("utf8", "")) for s in e.get("segs") or []).replace("\n", " ").strip()
            if line and (not lines or lines[-1] != line):
                lines.append(line)
        # 自动生成的一行只是屏幕上的一截（日文常常断在词中间），接成一段；人工字幕一句一行
        return (" " if pick["generated"] else "\n").join(lines), pick["label"]

    def comments(self, video_id: str) -> list[dict]:
        info = self._ask(watch_url(video_id), getcomments=True, extractor_args={
            "youtube": {"max_comments": [str(COMMENTS), str(COMMENTS), "0", "0"], "comment_sort": ["top"]}})
        return [{"who": str(c.get("author") or ""), "text": str(c.get("text") or ""),
                 "likes": c.get("like_count") or 0}
                for c in info.get("comments") or [] if c.get("parent", "root") == "root"][:COMMENTS]

    def frames(self, v: dict) -> dict | None:
        """打开视频时的进度预览拼成一张（plugins.video.preview_board 交回的样子）：沿时间线取 PREVIEW_BOARD_CELLS 格。
        没有预览图时是 None。"""
        sb = v["storyboard"]
        if sb is None:
            return None
        if self._sheets[0] != v["id"]:
            self._sheets = (v["id"], Sheets(sb["urls"], sb["columns"], sb["width"], sb["height"], sb["per"],
                                            len(sb["times"]), self._get, YouTubeError))
        return preview_board(sb["times"], self._sheets[1])

    def shots(self, v: dict, at: list[int]) -> dict:
        """那几秒的真画面拼成一张（plugins.video.shots_board 交回的样子），从打开视频时挑的那路视频流现截。"""
        stream = v["streams"]["video"]
        if stream is None:
            raise YouTubeError("这个视频没取到能截画面的视频流（直播、只有 HLS 的、加密的都截不了），看不了真画面")
        return shots_board(self._cut, stream, at, v["seconds"], YouTubeError)

    def sound(self, v: dict, start: int, end: int) -> bytes:
        """从第 start 秒到第 end 秒的声音（ogg），从打开视频时挑的那路音频流现截。"""
        stream = v["streams"]["audio"]
        if stream is None:
            raise YouTubeError("这个视频没取到能截声音的音频流（直播、只有 HLS 的、加密的都截不了），听不了")
        try:
            return self._cut.sound(stream, start, end - start)
        except CutError as e:
            raise YouTubeError(str(e)) from e

    def _get(self, url: str) -> bytes:
        """字幕和预览图不带登录 cookie。"""
        try:
            r = self._http.get(url, timeout=self._timeout())
            if r.status_code == 429:
                raise YouTubeError("被油管拦了（429，请求太频繁）")
            r.raise_for_status()
            return r.content
        except httpx.HTTPError as e:
            raise YouTubeError(f"连不上油管：{type(e).__name__} {e}") from e


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _entries(info: dict) -> list[dict]:
    """列表里的视频（频道、播放列表这类不是视频的不要）。"""
    out = []
    for e in info.get("entries") or []:
        vid = str((e or {}).get("id") or "")
        if not VIDEO_ID.fullmatch(vid) or (e.get("ie_key") or "Youtube") != "Youtube":
            continue
        out.append({"id": vid, "title": str(e.get("title") or ""),
                    "channel": str(e.get("channel") or e.get("uploader") or ""),
                    "seconds": int(e.get("duration") or 0), "views": e.get("view_count"),
                    "live": e.get("live_status") == "is_live"})
    return out


def _pick_caption(info: dict) -> dict | None:
    """挑一条字幕：人工的中文 → 人工的原语言 → 别的人工字幕 → 自动生成的原语言。
    自动翻译成中文的不挑：那是机器听写再机器翻译，错两遍；原语言它看得懂。"""
    manual = {k: v for k, v in (info.get("subtitles") or {}).items() if k != "live_chat"}
    auto = info.get("automatic_captions") or {}
    lang = str(info.get("language") or "")
    order = [(manual, k, False) for k in (*SUBTITLE_LANGS, lang, *manual) if k]
    order += [(auto, k, True) for k in (f"{lang}-orig", lang) if lang]
    order += [(auto, k, True) for k in auto if k.endswith("-orig")]
    for tracks, key, generated in order:
        for f in tracks.get(key) or []:
            if f.get("ext") == "json3" and f.get("url"):
                name = str(f.get("name") or key)
                return {"url": str(f["url"]), "label": f"{name}，自动生成" if generated else name,
                        "generated": generated}
    return None


def _streams(info: dict) -> dict:
    """细看、听从哪两路流截：{"video": 短边 STREAM_HEIGHT 以内最清楚的纯视频流（一样清楚先挑 avc1，解得最快），
    "audio": 原语言里最小的纯音频流}，没有的是 None。只收 https 直连、不加密的（HLS、DASH 清单、直播不收）。
    每一路是 {"url", "headers"}：headers 是 yt-dlp 给这一路的请求头，ffmpeg 读流时原样带上。"""
    plain = [f for f in info.get("formats") or [] if f.get("protocol") == "https" and not f.get("has_drm")
             and str(f.get("url") or "").startswith("https://")]
    videos = [f for f in plain if f.get("vcodec") not in (None, "none") and f.get("acodec") == "none"
              and 0 < _short(f) <= STREAM_HEIGHT]
    audios = [f for f in plain if f.get("acodec") not in (None, "none") and f.get("vcodec") == "none"]
    video = max(videos, key=lambda f: (_short(f), str(f.get("vcodec")).startswith("avc1")), default=None)
    # language_preference：原语言的那一路 yt-dlp 给 10，配音的给 -1
    audio = min(audios, key=lambda f: (-(f.get("language_preference") or 0),
                                       f.get("abr") or f.get("tbr") or math.inf), default=None)
    return {"video": _stream(video), "audio": _stream(audio)}


def _short(f: dict) -> int:
    """这一路画面的短边（竖屏的短视频按宽算）。"""
    try:
        return min(int(f.get("width") or 0), int(f.get("height") or 0))
    except (TypeError, ValueError):
        return 0


def _stream(f: dict | None) -> dict | None:
    if f is None:
        return None
    headers = f.get("http_headers") if isinstance(f.get("http_headers"), dict) else {}
    return {"url": str(f["url"]), "headers": {str(k): str(v) for k, v in headers.items()}}


def _storyboard(info: dict) -> dict | None:
    """最大的那一档进度预览：格子尺寸、每张大图几格、每格对应的秒。"""
    boards = [f for f in info.get("formats") or [] if f.get("format_note") == "storyboard" and f.get("fragments")]
    if not boards:
        return None
    f = max(boards, key=lambda b: b.get("width") or 0)
    try:
        width, height = int(f["width"]), int(f["height"])
        rows, columns, fps = int(f["rows"]), int(f["columns"]), float(f["fps"])
    except (KeyError, TypeError, ValueError):
        log.warning("进度预览的格式看不懂：%s", f.get("format_id"))
        return None
    if not (1 <= rows <= _MAX_GRID and 1 <= columns <= _MAX_GRID and 1 <= width <= _MAX_CELL
            and 1 <= height <= _MAX_CELL and fps > 0):
        return None
    urls = [str(x["url"]) for x in f["fragments"] if isinstance(x, dict) and x.get("url")]
    per = rows * columns
    count = len(urls) * per
    if info.get("duration"):
        count = min(count, math.ceil(float(info["duration"]) * fps))
    return {"urls": urls, "width": width, "height": height, "columns": columns, "per": per,
            "times": [round(i / fps) for i in range(count)]}
