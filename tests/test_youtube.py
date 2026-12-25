"""刷油管（第 5、12 节）：youtube 插件走进程内 MCP，yt-dlp 和网络都换成假的，不出网。"""

import base64
import io
import json
import math
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from dfy.plugins import McpPlugins, page_view
from dfy.tools.external import tools_from
from plugins import video
from plugins.browser import login as browser_login
from plugins.youtube import hands, login
from plugins.youtube.api import YouTube
from plugins.youtube.server import _target, build_server

from .outside import FakeCut, color_at, sound_bytes

VID = "ABCdefGHI01"
CHANNEL = "https://www.youtube.com/channel/UCabc"
SUB_URL = "https://www.youtube.com/api/timedtext?lang=ja"
SHEET_URL = "https://i.ytimg.com/sb/ABCdefGHI01/M0.jpg"
COLORS = [(200, 30, 30), (30, 200, 30), (30, 30, 200), (200, 200, 30)]
LOGGED_IN = ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\tabc\n"
GV = "https://rr1.googlevideo.test/videoplayback?itag="  # 假的：.test 不会真去解析
UA = {"User-Agent": "Mozilla/5.0 yt", "Accept": "*/*"}


def _v(itag, width, height, vcodec="avc1.4d401f", **more):
    return {"format_id": itag, "url": GV + itag, "protocol": "https", "vcodec": vcodec, "acodec": "none",
            "width": width, "height": height, "http_headers": UA} | more


def _a(itag, abr, preference=10, **more):
    return {"format_id": itag, "url": GV + itag, "protocol": "https", "vcodec": "none", "acodec": "mp4a.40.2",
            "abr": abr, "language_preference": preference, "http_headers": UA} | more


# 打开视频时 yt-dlp 给的几路流：挑 480 以内最清楚的纯视频（一样清楚先挑 avc1）、原语言里最小的纯音频
STREAMS = [
    _v("134", 640, 360), _v("244", 854, 480, vcodec="vp9"), _v("135", 854, 480), _v("136", 1280, 720),
    _v("hls", 854, 480, protocol="m3u8_native"), _v("drm", 854, 480, has_drm=True),
    _v("plain", 854, 480, url="http://rr1.googlevideo.test/plain"),
    {"format_id": "18", "url": GV + "18", "protocol": "https", "vcodec": "avc1", "acodec": "mp4a.40.2",
     "width": 640, "height": 360},  # 音画合一的不收
    _a("139-dub", 40, preference=-1), _a("139", 48), _a("140", 129),
]


def _sheet() -> bytes:
    """2×2 格、每格 40×30 的预览大图，四格四种颜色。"""
    img = Image.new("RGB", (80, 60))
    for i, c in enumerate(COLORS):
        x, y = (i % 2) * 40, (i // 2) * 30
        img.paste(c, (x, y, x + 40, y + 30))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _video_info(**more) -> dict:
    return {"id": VID, "title": "深海の話", "channel": "VAIENCE", "channel_url": CHANNEL, "duration": 40,
            "view_count": 1234, "upload_date": "20260530", "description": "深海のことを話す", "categories": ["Education"],
            "comment_count": 2, "language": "ja",
            "automatic_captions": {"ja-orig": [{"ext": "vtt", "url": "x"}, {"ext": "json3", "url": SUB_URL,
                                                                            "name": "Japanese (Original)"}],
                                   "zh-Hans": [{"ext": "json3", "url": "https://zh"}]},
            "formats": [{"format_note": "storyboard", "format_id": "sb0", "width": 40, "height": 30, "rows": 2,
                         "columns": 2, "fps": 0.1, "fragments": [{"url": SHEET_URL, "duration": 40}]},
                        {"format_note": "storyboard", "format_id": "sb1", "width": 20, "height": 15, "rows": 2,
                         "columns": 2, "fps": 0.1, "fragments": [{"url": "https://small", "duration": 40}]},
                        *STREAMS]} | more


class FakeYouTube:
    def __init__(self, info: dict | None = None, sheets: dict[str, bytes] | None = None, failing: tuple[str, ...] = ()):
        """info 盖掉视频信息里的几项；sheets 是预览大图（地址 → 字节），不给就是默认那一张；failing 里的地址回 429。"""
        self.asked: list[tuple[str, dict]] = []
        self.info = {} if info is None else info
        self.sheets = {SHEET_URL: _sheet()} if sheets is None else sheets
        self.failing = failing
        self.fetched: list[str] = []  # 下载过哪几张大图

    def extract(self, url: str, opts: dict) -> dict:
        self.asked.append((url, opts))
        entries = [{"id": VID, "title": "深海の話", "channel": "VAIENCE", "duration": 2318},
                   {"id": "UCabcdefghijklmnopqrstuv", "title": "一个频道", "ie_key": "YoutubeTab"},
                   {"id": "PLshort1234", "title": "播放列表", "ie_key": "YoutubeTab"}]
        if url.startswith("ytsearch") or url == ":ytrec":
            return {"entries": entries}
        if url == CHANNEL + "/videos":
            return {"channel": "VAIENCE", "entries": entries}
        if opts.get("getcomments"):
            return {"comments": [{"author": "@a", "text": "おもしろい", "like_count": 9, "parent": "root"},
                                 {"author": "@b", "text": "返信", "like_count": 1, "parent": "xyz"}]}
        return _video_info(**self.info)

    def transport(self) -> httpx.MockTransport:
        def handle(r: httpx.Request) -> httpx.Response:
            if str(r.url) == SUB_URL:
                return httpx.Response(200, json={"events": [
                    {"segs": [{"utf8": "深海は"}, {"utf8": "暗い"}]}, {"segs": [{"utf8": "\n"}]},
                    {"segs": [{"utf8": "でも"}, {"utf8": "\n"}, {"utf8": "生き物がいる"}]}]})
            if str(r.url) in self.sheets:
                self.fetched.append(str(r.url))
                if str(r.url) in self.failing:
                    return httpx.Response(429)
                return httpx.Response(200, content=self.sheets[str(r.url)])
            return httpx.Response(404)
        return httpx.MockTransport(handle)


def _storyboard(colors: list[tuple[int, int, int]], sizes: dict[int, tuple[int, int]] | None = None,
                columns: int = 2, rows: int = 2) -> tuple[dict, dict[str, bytes]]:
    """好几张大图的进度预览（每格 40×30、10 秒）：盖掉视频信息的几项，和大图（地址 → 字节）。
    sizes 让第几张大图换成别的尺寸（油管最后一张常常不满）。"""
    per = columns * rows
    urls = [f"https://i.ytimg.com/sb/{VID}/M{n}.jpg" for n in range(math.ceil(len(colors) / per))]
    sheets = {}
    for n, url in enumerate(urls):
        img = Image.new("RGB", (sizes or {}).get(n, (40 * columns, 30 * rows)))
        for k, c in enumerate(colors[n * per:(n + 1) * per]):
            x, y = (k % columns) * 40, (k // columns) * 30
            img.paste(c, (x, y, x + 40, y + 30))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=95)
        sheets[url] = buf.getvalue()
    info = {"duration": len(colors) * 10, "formats": [
        {"format_note": "storyboard", "format_id": "sb0", "width": 40, "height": 30, "rows": rows, "columns": columns,
         "fps": 0.1, "fragments": [{"url": u, "duration": 10 * per} for u in urls]}]}
    return info, sheets


def plugins(tmp_path, fake: FakeYouTube, logged_in: bool = False, cut: FakeCut | None = None,
            site: "FakeYtSite | None" = None) -> McpPlugins:
    """site：浏览器里那个油管（动手用的），不给就没有动手的几样。"""
    cookies = tmp_path / "youtube" / "cookies.txt"
    if logged_in:
        login.save([LOGGED_IN.strip()], cookies)
    yt = YouTube(extract=fake.extract, transport=fake.transport(), cookie_file=cookies, cut=cut or FakeCut())
    return McpPlugins({"youtube": build_server(yt, hands=site.scratch if site else None)})


def page(result: dict) -> dict:
    assert not result["is_error"], result["text"]
    return page_view(result["structured"])


def test_search_lists_only_videos_and_follow_opens_one(tmp_path):
    fake = FakeYouTube()
    p = plugins(tmp_path, fake)
    s = page(p.call("youtube", "search", {"query": "深海"}))
    assert s["search"] and s["links"] == [{"n": 1, "text": "深海の話（VAIENCE，38:38）"}]
    assert fake.asked[0][0] == "ytsearch12:深海"
    v = p.call("youtube", "follow", {"n": 1})
    text = page(v)["text"]
    assert "频道：VAIENCE · Education · 0:40 · 播放 1234 · 2026-05-30 发布" in text
    # 自动生成的原语言字幕：屏幕上的一截一截接成一段
    assert "字幕（Japanese (Original)，自动生成）：\n深海は暗い でも 生き物がいる" in text
    assert [link["text"] for link in page(v)["links"]] == ["看热门评论（2 条）", "看频道「VAIENCE」最近的视频"]


def _board_colors(data: str, count: int, w: int = 40, h: int = 30) -> list[tuple[int, int, int]]:
    """拼图里每格中间的颜色（版式照 plugins.video.board）。"""
    img = Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")
    columns, w, h = video._layout(count, w, h, video.BOARD_MAX_PIXELS)
    gap, bar = video.BOARD_GAP, video.BOARD_LABEL_HEIGHT
    return [img.getpixel((gap + (n % columns) * (w + gap) + w // 2, gap + (n // columns) * (bar + h + gap) + bar + h // 2))
            for n in range(count)]


def _close(got, want) -> bool:
    return all(abs(a - b) < 40 for a, b in zip(got, want))


SHOT = 250  # 同一个镜头的灰度；别的格子的灰度都离它远


def _grays(count: int, shot=()) -> list[tuple[int, int, int]]:
    """一格一种灰度，相邻几格都差得远；shot 里的几格是同一个镜头。"""
    return [(v, v, v) for v in (SHOT if i in shot else (i * 37) % 200 + 30 for i in range(count))]


LONG_SPREAD = [2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57, 62, 67, 72, 77]  # 80 格里挑中的；每张大图 4 格


def test_open_gives_one_board_and_frame_cuts_the_real_seconds(tmp_path):
    cut = FakeCut()
    p = plugins(tmp_path, FakeYouTube(), cut=cut)
    v = p.call("youtube", "open", {"url": f"https://youtu.be/{VID}"})
    assert len(v["images"]) == 1 and len(v["structured"]["frames"]) == 1
    board = v["structured"]["frames"][0]
    assert board["cells"] == [{"at": t} for t in (0, 10, 20, 30)] and "real" not in board
    assert "4 格拼成一张" in page(v)["text"] and "大约 0:00～0:30" in page(v)["text"]
    assert "想看某几秒的真画面，填秒数再看" in page(v)["text"]
    assert all(_close(got, want) for got, want in zip(_board_colors(v["images"][0]["data"], 4), COLORS, strict=True))
    assert cut.shots == []  # 打开视频只拼进度预览，不截

    f = p.call("youtube", "frame", {"at": "0:19 0:01 19"})
    assert not f["is_error"] and len(f["images"]) == 1
    assert f["text"].startswith("2 格真画面拼成一张") and "0:01、0:19" in f["text"]
    assert f["structured"]["frames"][0]["cells"] == [{"at": 1}, {"at": 19}] and f["structured"]["frames"][0]["real"]
    # 挑的是 480 以内最清楚的纯视频流，一样清楚先挑 avc1；带着 yt-dlp 给的请求头
    assert [(s["url"], s["headers"], at) for s, at in cut.shots] == [(GV + "135", UA, 1), (GV + "135", UA, 19)]
    assert [_close(c, color_at(t)) for c, t in zip(_board_colors(f["images"][0]["data"], 2, 48, 27), (1, 19))] == [True] * 2
    far = p.call("youtube", "frame", {"at": "0:10 9:99"})  # 超过视频长度（0:40）的不截，照实说
    assert not far["is_error"] and "超过了视频长度（共 0:40）" in far["text"] and cut.shots[-1][1] == 10
    many = p.call("youtube", "frame", {"at": " ".join(str(i) for i in range(video.FRAME_MAX_TIMES + 1))})
    assert many["is_error"] and "一次最多" in many["text"] and len(cut.shots) == 3


def test_streams_pick_clear_video_and_the_smallest_original_audio():
    from plugins.youtube.api import _streams

    got = _streams(_video_info())
    assert got["video"] == {"url": GV + "135", "headers": UA}
    assert got["audio"] == {"url": GV + "139", "headers": UA}  # 配音的那路不挑，原语言里最小的
    only_vp9 = _streams(_video_info(formats=[_v("244", 854, 480, vcodec="vp9"), _v("134", 640, 360)]))
    assert only_vp9["video"]["url"] == GV + "244"  # 更清楚的先挑，一样清楚才看是不是 avc1
    shorts = _streams(_video_info(formats=[_v("135", 480, 854), _v("136", 720, 1280)]))
    assert shorts["video"]["url"] == GV + "135"  # 竖屏按短边算
    assert _streams(_video_info(formats=[])) == {"video": None, "audio": None}


def test_without_a_stream_frame_says_so(tmp_path):
    cut = FakeCut()
    p = plugins(tmp_path, FakeYouTube({"formats": [STREAMS[4]]}), cut=cut)  # 只有 HLS：不收
    page(p.call("youtube", "open", {"url": VID}))
    r = p.call("youtube", "frame", {"at": "10"})
    assert r["is_error"] and "没取到能截画面的视频流" in r["text"] and cut.shots == []
    failing = plugins(tmp_path, FakeYouTube(), cut=FakeCut(failing=(10,)))
    page(failing.call("youtube", "open", {"url": VID}))
    r = failing.call("youtube", "frame", {"at": "10"})
    assert r["is_error"] and "超时了" in r["text"]


def test_listen_cuts_that_stretch_from_the_audio_stream(tmp_path):
    cut = FakeCut()
    p = plugins(tmp_path, FakeYouTube(), cut=cut)
    r = p.call("youtube", "listen", {"at": "0:10-0:30"})
    assert r["is_error"] and "先打开一个视频" in r["text"]
    page(p.call("youtube", "open", {"url": VID}))
    r = p.call("youtube", "listen", {"at": "0:10-9:00"})  # 超过长度（0:40）的截到结尾
    assert not r["is_error"] and cut.sounds == [({"url": GV + "139", "headers": UA}, 10, 30)]
    assert r["structured"]["clip"] == {"title": "深海の話", "url": f"https://www.youtube.com/watch?v={VID}",
                                       "start": 10, "end": 40}
    assert base64.b64decode(r["images"][0]["data"]) == sound_bytes(10, 30) and r["images"][0]["mime"] == "audio/ogg"
    bad = p.call("youtube", "listen", {"at": "一会儿"})
    assert bad["is_error"] and "要写从哪到哪" in bad["text"] and len(cut.sounds) == 1
    broken = plugins(tmp_path, FakeYouTube(), cut=FakeCut(sound_error="截声音超时了（等了 40 秒）"))
    page(broken.call("youtube", "open", {"url": VID}))
    r = broken.call("youtube", "listen", {"at": "0:10-0:20"})
    assert r["is_error"] and "截声音超时了" in r["text"]
    silent = plugins(tmp_path, FakeYouTube({"formats": [STREAMS[2]]}), cut=FakeCut())  # 只有视频流
    page(silent.call("youtube", "open", {"url": VID}))
    r = silent.call("youtube", "listen", {"at": "0:10-0:20"})
    assert r["is_error"] and "没取到能截声音的音频流" in r["text"]


def test_many_sheets_download_only_where_picked_cells_are(tmp_path):
    """80 格、每张大图 2×2 格：只下挑中格子所在的那 16 张；换格只在已经下载的大图里换。"""
    assert video.pick_previews([i * 10 for i in range(80)]) == LONG_SPREAD
    colors = _grays(80, shot={2, 3, 4, 5, 6, 7, 27, 32, 33})
    info, sheets = _storyboard(colors)
    urls = list(sheets)
    fake = FakeYouTube(info, sheets)
    p = plugins(tmp_path, fake)
    v = p.call("youtube", "open", {"url": VID})
    cells = v["structured"]["frames"][0]["cells"]
    # 7 和 2 是同一个镜头，已下载的 3～6 也是，没下载的 8 不算：不换；32 和 27 一样，已下载的 33 也一样，换成 34（31 没下载）
    shown = [2, 7, 12, 17, 22, 27, 34, 37, 42, 47, 52, 57, 62, 67, 72, 77]
    assert [c["at"] for c in cells] == [i * 10 for i in shown] and "16 格拼成一张" in page(v)["text"]
    assert all(_close(got, colors[i]) for got, i in zip(_board_colors(v["images"][0]["data"], 16), shown, strict=True))
    assert fake.fetched == [urls[n] for n in sorted({i // 4 for i in LONG_SPREAD})]  # 每张只下一次，没有第 2、7、12、17 张


def test_a_failed_or_short_sheet_skips_its_cells(tmp_path):
    info, sheets = _storyboard(_grays(80))
    urls = list(sheets)
    fake = FakeYouTube(info, sheets, failing=(urls[1],))
    v = plugins(tmp_path, fake).call("youtube", "open", {"url": VID})
    assert [c["at"] for c in v["structured"]["frames"][0]["cells"]] == [i * 10 for i in LONG_SPREAD if i != 7]
    assert "15 格拼成一张" in page(v)["text"] and urls[1] in fake.fetched and len(fake.fetched) == 16

    p = plugins(tmp_path, FakeYouTube(info, sheets, failing=tuple(urls)))
    v = p.call("youtube", "open", {"url": VID})
    text = page(v)["text"]
    assert "（进度预览没拿到：被油管拦了（429，请求太频繁））" in text and text.count("进度预览没拿到") == 1
    assert "深海は暗い" in text and not v.get("images")

    # 最后一张只有一格、图也只有一格大：照用；比一格还小就是尺寸对不上，跳过它
    info, sheets = _storyboard(_grays(5), sizes={1: (40, 30)})
    v = plugins(tmp_path, FakeYouTube(info, sheets)).call("youtube", "open", {"url": VID})
    assert [c["at"] for c in v["structured"]["frames"][0]["cells"]] == [0, 10, 20, 30, 40]
    info, sheets = _storyboard(_grays(5), sizes={1: (30, 30)})
    p = plugins(tmp_path, FakeYouTube(info, sheets))
    v = p.call("youtube", "open", {"url": VID})
    assert [c["at"] for c in v["structured"]["frames"][0]["cells"]] == [0, 10, 20, 30]


def test_an_unexpected_preview_error_still_opens_the_video(tmp_path, monkeypatch):
    def broken(cells, labels):
        raise RuntimeError("拼坏了")

    monkeypatch.setattr(video, "board", broken)
    v = plugins(tmp_path, FakeYouTube()).call("youtube", "open", {"url": VID})
    text = page(v)["text"]
    assert "（进度预览没拿到：插件出了意外的错（RuntimeError））" in text and "深海は暗い" in text
    assert not v.get("images") and "frames" not in v["structured"]


def test_comments_and_channel_and_back(tmp_path):
    p = plugins(tmp_path, FakeYouTube())
    page(p.call("youtube", "open", {"url": VID}))
    c = page(p.call("youtube", "follow", {"n": 1}))
    assert c["title"] == "《深海の話》的热门评论" and c["text"] == "@a（9 赞）：おもしろい"
    assert page(p.call("youtube", "back", {}))["title"] == "深海の話"
    ch = page(p.call("youtube", "follow", {"n": 2}))
    assert ch["search"] and ch["title"] == "频道「VAIENCE」最近的视频" and len(ch["links"]) == 1


def test_home_needs_login_and_watching_is_recorded_only_when_logged_in(tmp_path):
    fake = FakeYouTube()
    p = plugins(tmp_path / "out", fake)
    r = p.call("youtube", "home", {})
    assert r["is_error"] and "没登录" in r["text"]
    page(p.call("youtube", "open", {"url": VID}))
    assert fake.asked[-1][1]["mark_watched"] is False and "cookiefile" not in fake.asked[-1][1]

    fake = FakeYouTube()
    p = plugins(tmp_path / "in", fake, logged_in=True)
    assert page(p.call("youtube", "home", {}))["links"][0]["text"].startswith("深海の話")
    assert fake.asked[0][0] == ":ytrec" and fake.asked[0][1]["extract_flat"] == "in_playlist"
    page(p.call("youtube", "open", {"url": VID}))
    assert fake.asked[-1][1]["mark_watched"] is True and fake.asked[-1][1]["cookiefile"].endswith("cookies.txt")


def test_subtitle_choice_prefers_human_chinese_then_original_language(tmp_path):
    from plugins.youtube.api import _pick_caption

    human = {"subtitles": {"en": [{"ext": "json3", "url": "en"}], "zh-Hant": [{"ext": "json3", "url": "zh"}]}}
    assert _pick_caption(_video_info(**human))["url"] == "zh"
    assert _pick_caption(_video_info(subtitles={"en": [{"ext": "json3", "url": "en"}]}))["url"] == "en"
    assert _pick_caption(_video_info())["url"] == SUB_URL  # 不挑自动翻译成中文的
    assert _pick_caption(_video_info(automatic_captions={})) is None


def test_open_only_takes_youtube_videos_and_channels():
    assert _target(VID) == (VID, None)
    assert _target(f"https://www.youtube.com/watch?v={VID}&t=30") == (VID, None)
    assert _target(f"m.youtube.com/shorts/{VID}") == (VID, None)
    assert _target("https://www.youtube.com/@TED/videos") == (None, "https://www.youtube.com/@TED")
    assert _target(CHANNEL) == (None, CHANNEL)
    assert _target(f"https://evil.example/watch?v={VID}") == (None, None)


@pytest.mark.parametrize("path", ["/@", "/@/", "/channel/", "/channel//videos"])
def test_empty_channel_links_are_refused(path):
    assert _target("https://www.youtube.com" + path) == (None, None)


def test_comment_confirmation_uses_the_whole_id(monkeypatch):
    from plugins.youtube import hands

    monkeypatch.setattr(hands, "_top_link", lambda page: "https://www.youtube.com/watch?v=video&lc=abcdef")
    assert not hands._top_is(None, "abc")
    assert hands._top_is(None, "abcdef")


def test_youtube_login_keeps_only_google_cookies(tmp_path):
    text = ("# Netscape HTTP Cookie File\n" + LOGGED_IN
            + "#HttpOnly_.google.com\tTRUE\t/\tTRUE\t1893456000\tSID\ts\n"
            + ".badgoogle.com\tTRUE\t/\tTRUE\t1893456000\tSID\ts\n"
            + ".x.com\tTRUE\t/\tTRUE\t1893456000\tauth_token\tt\n")
    lines = login.keep(text)
    assert len(lines) == 2 and not any("auth_token" in line for line in lines)
    file = tmp_path / "youtube" / "cookies.txt"
    login.save(lines, file)
    assert YouTube(extract=FakeYouTube().extract, cookie_file=file).logged_in
    assert file.read_text(encoding="utf-8").startswith("# Netscape HTTP Cookie File\n")


def test_browser_login_parses_cookies_txt_and_drops_expired():
    text = ("# Netscape HTTP Cookie File\n"
            "#HttpOnly_.x.com\tTRUE\t/\tTRUE\t1893456000\tauth_token\tt\n"
            ".x.com\tTRUE\t/\tTRUE\t1893456000\tct0\tc\n"
            ".x.com\tTRUE\t/\tFALSE\t0\tsession\ts\n"
            ".x.com\tTRUE\t/\tTRUE\t1000\told\to\n")
    cookies = browser_login.parse(text)
    assert [c["name"] for c in cookies] == ["auth_token", "ct0", "session"]
    assert cookies[0]["httpOnly"] and not cookies[1]["httpOnly"] and "expires" not in cookies[2]
    assert json.dumps(cookies)  # 原样交给 CDP


# ---- 动手：在浏览器另开的一页上点按钮、打字 ----

WATCH = f"https://www.youtube.com/watch?v={VID}"
MINE = "UgxMINE"  # 她以前发的那条评论


class FakeYtSite:
    """浏览器里的假油管：记着这个号赞没赞、订没订、评论区里有哪几条。scratch() 照 Chromium.scratch 另开一页交出去，做完关掉。
    respond=False：点了按钮油管不理（结果一直不出来）；garble：打进写字框的字丢最后一个；land：打开什么都落到这里。"""

    def __init__(self, logged_in: bool = True, liked: bool = False, subscribed: bool = False,
                 comments_off: bool = False, has_channel: bool = True, respond: bool = True, garble: bool = False,
                 land: str = "", notice: str = "", mine: bool = True):
        self.logged_in, self.liked, self.subscribed = logged_in, liked, subscribed
        self.comments_off, self.has_channel, self.respond, self.garble = comments_off, has_channel, respond, garble
        self.land, self.notice = land, notice
        # 评论区：（评论编号，字，是不是她发的）；最新的在最前
        self.comments: list[tuple[str, str, bool]] = [(MINE, "以前说的", mine), ("UgyOTHER", "おもしろい", False)]
        self.opened: list[str] = []
        self.clicks: list[str] = []
        self.open_pages = 0

    @contextmanager
    def scratch(self):
        self.open_pages += 1
        try:
            yield FakeYtPage(self)
        finally:
            self.open_pages -= 1


class FakeYtPage:
    """另开的那一页：只认 hands.py 里的那几个元素和那几段脚本，别的一律当页面上没有。"""

    def __init__(self, site: FakeYtSite):
        self.site = site
        self.at = ""
        self.scrolled = self.box_open = self.focused = False
        self.menu = ""  # 弹出的菜单是哪个：comment、subscribe
        self.hit = ""  # 用 mark_js 标上的那一项
        self.confirm = ""  # 弹出的确认对话框是确认什么
        self.typed = ""

    def goto(self, url: str) -> None:
        self.site.opened.append(url)
        self.at = self.site.land or url

    def url(self) -> str:
        return self.at

    def _query(self) -> dict:
        return {k: v[0] for k, v in parse_qs(urlsplit(self.at).query).items()}

    def _threads(self) -> list[tuple[str, str, bool]]:
        """评论区从上往下：链接带 lc 的那条顶到最上面。"""
        lc = self._query().get("lc")
        return sorted(self.site.comments, key=lambda c: c[0] != lc)

    def _dom(self) -> dict[str, str]:
        """这会儿页面上有的元素（选择器 → 字或链接）。"""
        site, parts, dom = self.site, urlsplit(self.at), {}
        if parts.hostname != "www.youtube.com":
            return dom
        dom[hands.AVATAR if site.logged_in else hands.SIGN_IN] = ""
        if parts.path == "/watch":
            dom[hands.LIKE] = "12K"
            if site.liked:
                dom[hands.LIKED] = "12K"
            if self.scrolled and site.comments_off:
                dom[hands.COMMENTS_OFF] = "Comments are turned off. Learn more"
            elif self.scrolled:
                dom[hands.COMMENT_OPEN] = "Add a comment..."
                if self.box_open and site.has_channel:
                    dom[hands.COMMENT_BOX] = self.typed
                    dom[hands.COMMENT_SEND] = "Comment"
                elif self.box_open:
                    dom[hands.CREATE_CHANNEL] = "Create a channel to comment"
                threads = self._threads()
                if threads:
                    dom[hands.THREAD_TEXT] = threads[0][1]
                    dom[hands.THREAD_LINK] = f"{WATCH}&lc={threads[0][0]}"
                    dom[hands.THREAD_MENU] = ""
        elif parts.path.startswith(("/@", "/channel/")):
            dom[hands.SUBSCRIBE] = "Subscribed" if site.subscribed else "Subscribe"
        if self.hit:
            dom[hands.HIT] = self.hit
        if self.confirm:
            dom[hands.CONFIRM] = self.confirm
        return dom

    def exists(self, sel: str) -> bool:
        return sel in self._dom()

    def text(self, sel: str) -> str:
        return self._dom()[sel]

    def href(self, sel: str) -> str:
        return self._dom()[sel]

    def click(self, sel: str) -> None:
        if sel not in self._dom():
            raise ToolError(f"页面上没有 {sel}")
        site = self.site
        site.clicks.append(sel)
        if sel == hands.LIKE and site.respond:
            site.liked = not site.liked
        elif sel == hands.SUBSCRIBE and site.subscribed:
            self.menu = "subscribe"
        elif sel == hands.SUBSCRIBE and site.respond:
            site.subscribed = True
        elif sel == hands.COMMENT_OPEN:
            self.box_open = True
        elif sel == hands.COMMENT_BOX:
            self.focused = True
        elif sel == hands.COMMENT_SEND and site.respond:
            site.comments.insert(0, ("UgzNEW", self.typed, True))
            self.typed, self.box_open = "", False
        elif sel == hands.THREAD_MENU:
            self.menu = "comment"
        elif sel == hands.HIT:
            self.confirm, self.menu, self.hit = self.hit, "", ""
        elif sel == hands.CONFIRM and site.respond:
            if self.confirm == "Unsubscribe":
                site.subscribed = False
            else:
                site.comments = [c for c in site.comments if c[0] != self._query().get("lc")]
            self.confirm = ""

    def type(self, text: str) -> None:
        if self.focused:
            self.typed += text[:-1] if self.site.garble else text

    def js(self, expr: str):
        if expr == hands.SCROLL_TO_COMMENTS:
            self.scrolled = True
            return None
        if expr == hands.NOTICE_JS:
            return self.site.notice
        if expr == hands.mark_js(hands.MENU_ITEMS, hands.DELETE_WORD):
            mine = self._threads()[0][2] if self.site.comments else False
            self.hit = "Delete" if self.menu == "comment" and mine else ""
            return bool(self.hit)
        if expr == hands.mark_js(hands.MENU_ITEMS, hands.UNSUBSCRIBE_WORD):
            self.hit = "Unsubscribe" if self.menu == "subscribe" else ""
            return bool(self.hit)
        raise AssertionError(f"没想到的脚本：{expr[:120]}")


def acted(result: dict) -> tuple[str, str]:
    assert not result["is_error"], result["text"]
    return result["text"], (result["structured"] or {}).get("url", "")


def test_like_looks_first_and_waits_for_the_button_to_light(tmp_path):
    site = FakeYtSite()
    p = plugins(tmp_path, FakeYouTube(), site=site)
    r = p.call("youtube", "like", {})
    assert r["is_error"] and "先打开一个油管视频" in r["text"] and site.opened == []
    page(p.call("youtube", "open", {"url": VID}))
    assert acted(p.call("youtube", "like", {})) == ("点了赞：《深海の話》", WATCH)
    assert site.liked and site.clicks == [hands.LIKE]
    assert site.opened == [WATCH + "&hl=en"] and site.open_pages == 0  # 另开一页、带 hl=en，做完关掉
    assert "本来就点过赞了" in acted(p.call("youtube", "like", {}))[0]  # 点过的不再点（再点就是取消了）
    assert site.clicks == [hands.LIKE]
    assert "取消了赞" in acted(p.call("youtube", "unlike", {}))[0] and not site.liked
    assert "本来就没点赞" in acted(p.call("youtube", "unlike", {}))[0]
    assert site.clicks == [hands.LIKE, hands.LIKE]
    page(p.call("youtube", "follow", {"n": 1}))  # 评论区里点赞，点的还是这个视频
    acted(p.call("youtube", "like", {}))
    assert site.liked and site.opened[-1] == WATCH + "&hl=en"


def test_comment_scrolls_to_the_box_types_checks_and_gives_its_link(tmp_path):
    site = FakeYtSite()
    p = plugins(tmp_path, FakeYouTube(), site=site)
    page(p.call("youtube", "open", {"url": VID}))
    text, url = acted(p.call("youtube", "comment", {"text": "  深海、好き  "}))
    assert "《深海の話》" in text and url == WATCH + "&lc=UgzNEW"
    assert site.comments[0] == ("UgzNEW", "深海、好き", True)
    assert site.clicks == [hands.COMMENT_OPEN, hands.COMMENT_BOX, hands.COMMENT_SEND]
    for kind, said in ((dict(comments_off=True), "评论区关了"), (dict(has_channel=False), "要先建"),
                       (dict(garble=True), "对不上")):
        site = FakeYtSite(**kind)
        p = plugins(tmp_path, FakeYouTube(), site=site)
        page(p.call("youtube", "open", {"url": VID}))
        r = p.call("youtube", "comment", {"text": "深海、好き"})
        assert r["is_error"] and said in r["text"] and "没发" in r["text"], kind
        assert hands.COMMENT_SEND not in site.clicks and len(site.comments) == 2


def test_no_result_in_time_may_or_may_not_have_gone_out(tmp_path, monkeypatch):
    monkeypatch.setattr(hands, "SETTLE_SECONDS", 0.05)
    site = FakeYtSite(respond=False, notice="Something went wrong. Try again")
    p = plugins(tmp_path, FakeYouTube(), site=site)
    page(p.call("youtube", "open", {"url": VID}))
    for verb in ("like", "comment"):
        r = p.call("youtube", verb, {"text": "深海、好き"} if verb == "comment" else {})
        assert r["is_error"] and "可能没发出去，也可能发了" in r["text"], verb
        assert r["structured"] == {"unsure": True}  # 身体那边照"可能做了"记（plugins/common.py 的 Unsure）
        assert "Something went wrong. Try again" in r["text"]  # 油管的提示原话
    assert site.clicks == [hands.LIKE, hands.COMMENT_OPEN, hands.COMMENT_BOX, hands.COMMENT_SEND]


def test_landing_away_from_youtube_or_logged_out_is_told(tmp_path):
    for site, said in ((FakeYtSite(land="https://accounts.google.com/v3/signin/challenge"), "谷歌要验证"),
                       (FakeYtSite(logged_in=False), "没登着")):
        p = plugins(tmp_path, FakeYouTube(), site=site)
        page(p.call("youtube", "open", {"url": VID}))
        r = p.call("youtube", "like", {})
        assert r["is_error"] and said in r["text"] and site.clicks == []
        assert said in str(pytest.raises(hands.HandsError, hands.Hands(site.scratch).check).value)
    assert hands.Hands(FakeYtSite().scratch).check() == "浏览器里登着油管"


def test_subscribe_goes_to_the_channel_page_and_unsubscribe_confirms(tmp_path):
    site = FakeYtSite()
    p = plugins(tmp_path, FakeYouTube(), site=site)
    page(p.call("youtube", "open", {"url": VID}))
    text, url = acted(p.call("youtube", "subscribe", {}))
    assert "订阅了" in text and "VAIENCE" in text and url == CHANNEL
    assert site.subscribed and site.opened == [CHANNEL + "?hl=en"]  # 一律到频道页去订
    assert "本来就订阅着" in acted(p.call("youtube", "subscribe", {}))[0]
    assert "取消了订阅" in acted(p.call("youtube", "unsubscribe", {}))[0] and not site.subscribed
    assert site.clicks == [hands.SUBSCRIBE, hands.SUBSCRIBE, hands.HIT, hands.CONFIRM]
    assert "本来就没订阅" in acted(p.call("youtube", "unsubscribe", {}))[0]
    page(p.call("youtube", "follow", {"n": 2}))  # 在频道页上也订得了
    acted(p.call("youtube", "subscribe", {}))
    assert site.subscribed and site.opened[-1] == CHANNEL + "?hl=en"


def test_delete_opens_her_lc_link_and_deletes_from_that_comments_menu(tmp_path, monkeypatch):
    monkeypatch.setattr(hands, "LOAD_SECONDS", 0.05)  # 找不到的那两次不用真等
    site = FakeYtSite()
    p = plugins(tmp_path, FakeYouTube(), site=site)
    link = f"{WATCH}&lc={MINE}"
    assert acted(p.call("youtube", "delete", {"url": link})) == ("删掉了我在油管发的那条评论", link)
    assert site.opened == [link + "&hl=en"] and [c[0] for c in site.comments] == ["UgyOTHER"]
    assert site.clicks == [hands.THREAD_MENU, hands.HIT, hands.CONFIRM]
    for bad in (WATCH, f"https://example.test/watch?v={VID}&lc={MINE}"):
        r = p.call("youtube", "delete", {"url": bad})
        assert r["is_error"] and "lc=" in r["text"], bad
    r = p.call("youtube", "delete", {"url": link})  # 已经删了
    assert r["is_error"] and "没找到那条评论" in r["text"]
    site = FakeYtSite(mine=False)
    r = plugins(tmp_path, FakeYouTube(), site=site).call("youtube", "delete", {"url": link})
    assert r["is_error"] and "菜单里没有删除" in r["text"] and hands.CONFIRM not in site.clicks


def test_hands_are_write_tools_and_only_there_with_a_browser(tmp_path):
    plain = plugins(tmp_path, FakeYouTube()).list_tools()["youtube"]["tools"]
    assert all(t["meta"]["dfy"]["level"] == "read" for t in plain)
    listing = plugins(tmp_path, FakeYouTube(), site=FakeYtSite()).list_tools()
    tools = {t["name"]: t["meta"]["dfy"] for t in listing["youtube"]["tools"]}
    writes = {"like", "comment", "subscribe", "unlike", "unsubscribe", "delete"}
    assert {n for n, d in tools.items() if d["level"] == "write"} == writes
    assert "不点赞" not in tools["home"]["describe"]
    declared, skipped = tools_from(listing)
    assert set(skipped) == {f"youtube_{w}" for w in writes} and all("默认关闭" in why for why in skipped.values())


# ---- 两次调用之间要留着的状态：每次调用另起一个进程，存成 JSON、下一次装回来（srv.kept） ----

LONG_DESC = "深海のことを話す。\n" * 900  # 视频页切成好几段


def _fresh(tmp_path, fake: FakeYouTube, cut: FakeCut | None = None, site: "FakeYtSite | None" = None):
    """（插件，它的 srv）：同一个假油管、同一份 cookie 上新建的一个服务，像另起的一个进程。"""
    yt = YouTube(extract=fake.extract, transport=fake.transport(), cookie_file=tmp_path / "youtube" / "cookies.txt",
                 cut=cut or FakeCut())
    srv = build_server(yt, hands=site.scratch if site else None)
    return McpPlugins({"youtube": srv}), srv


def _reborn(tmp_path, fake: FakeYouTube, srv, cut: FakeCut | None = None, site: "FakeYtSite | None" = None):
    """下一次调用：上一个服务的状态存成 JSON 读回来，装进新建的一个。"""
    saved = json.loads(json.dumps(srv.kept.snapshot(), ensure_ascii=False))
    p, new = _fresh(tmp_path, fake, cut, site)
    new.kept.restore(saved)
    return p, new


# 往下读、点开评论区、回退、点开频道、点开列表里的视频、连着回退、细看、听：每一步都要用到前面留下的
WALK = [("search", {"query": "深海"}), ("follow", {"n": 1}), ("more", {}), ("follow", {"n": 1}), ("back", {}),
        ("more", {}), ("follow", {"n": 2}), ("follow", {"n": 1}), ("back", {}), ("back", {}), ("more", {}),
        ("frame", {"at": "0:19 0:01"}), ("listen", {"at": "0:10-0:30"}), ("follow", {"n": 9})]


def test_kept_state_carries_every_step_into_a_new_process(tmp_path):
    """每一步都另起一个进程（状态经 JSON 装回），交回的和一直开着的那个服务一模一样。"""
    info = {"description": LONG_DESC}
    steady, _ = _fresh(tmp_path, FakeYouTube(info))
    want = [steady.call("youtube", tool, args) for tool, args in WALK]
    assert [r["is_error"] for r in want] == [False] * (len(WALK) - 1) + [True]  # 最后一步：这一页没有第 9 个链接
    assert page(want[1])["parts"] >= 4 and page(want[2])["part"] == 2  # 视频页有好几段，往下读到了第 2 段
    assert page(want[4])["part"] == 2 and page(want[5])["part"] == 3  # 回退回来还在第 2 段，接着读第 3 段
    assert page(want[10])["part"] == 4  # 连着退回视频页，还记着读到哪了

    fake, cut = FakeYouTube(info), FakeCut()
    p, srv = _fresh(tmp_path, fake, cut)
    got = []
    for tool, args in WALK:
        got.append(p.call("youtube", tool, args))
        p, srv = _reborn(tmp_path, fake, srv, cut)
    assert got == want


def test_kept_video_is_not_fetched_again_for_frame_and_listen(tmp_path):
    fake, cut = FakeYouTube(), FakeCut()
    p, srv = _fresh(tmp_path, fake, cut)
    page(p.call("youtube", "open", {"url": VID}))
    asked, fetched = len(fake.asked), list(fake.fetched)
    kept = srv.kept.snapshot()
    assert kept["watching"] == {"id": VID, "title": "深海の話", "seconds": 40,
                                "streams": {"video": {"url": GV + "135", "headers": UA},
                                            "audio": {"url": GV + "139", "headers": UA}}}

    p, srv = _reborn(tmp_path, fake, srv, cut)
    f = p.call("youtube", "frame", {"at": "5"})
    assert not f["is_error"] and [(s["url"], s["headers"], at) for s, at in cut.shots] == [(GV + "135", UA, 5)]
    p, srv = _reborn(tmp_path, fake, srv, cut)
    r = p.call("youtube", "listen", {"at": "0:10-9:00"})  # 视频多长也留着：超过的截到结尾
    assert not r["is_error"] and cut.sounds == [({"url": GV + "139", "headers": UA}, 10, 30)]
    assert r["structured"]["clip"] == {"title": "深海の話", "url": WATCH, "start": 10, "end": 40}
    assert len(fake.asked) == asked and fake.fetched == fetched  # 没再问 yt-dlp，也没再下预览大图

    # 之后打开列表，最近打开的视频还是它
    page(p.call("youtube", "search", {"query": "深海"}))
    p, srv = _reborn(tmp_path, fake, srv, cut)
    assert not p.call("youtube", "frame", {"at": "7"})["is_error"] and cut.shots[-1][1] == 7


def test_kept_page_is_where_hands_land_in_a_new_process(tmp_path):
    fake, site = FakeYouTube(), FakeYtSite()
    p, srv = _fresh(tmp_path, fake, site=site)
    page(p.call("youtube", "open", {"url": VID}))
    p, srv = _reborn(tmp_path, fake, srv, site=site)
    assert acted(p.call("youtube", "like", {})) == ("点了赞：《深海の話》", WATCH)
    page(p.call("youtube", "follow", {"n": 1}))  # 评论区
    p, srv = _reborn(tmp_path, fake, srv, site=site)
    text, url = acted(p.call("youtube", "comment", {"text": "深海、好き"}))
    assert "《深海の話》" in text and url == WATCH + "&lc=UgzNEW"
    page(p.call("youtube", "back", {}))
    page(p.call("youtube", "follow", {"n": 2}))  # 频道页
    p, srv = _reborn(tmp_path, fake, srv, site=site)
    text, url = acted(p.call("youtube", "subscribe", {}))
    assert "VAIENCE" in text and url == CHANNEL and site.subscribed
    page(p.call("youtube", "search", {"query": "深海"}))  # 列表页不是哪个视频：不动手
    p, srv = _reborn(tmp_path, fake, srv, site=site)
    r = p.call("youtube", "like", {})
    assert r["is_error"] and "先打开一个油管视频" in r["text"]


def test_snapshot_is_a_copy_and_plain_json(tmp_path):
    from plugins.youtube.server import MAX_PAGES

    p, srv = _fresh(tmp_path, FakeYouTube({"description": LONG_DESC}))
    assert srv.kept.snapshot() == {"pages": [], "watching": None}
    page(p.call("youtube", "open", {"url": VID}))
    before = srv.kept.snapshot()
    assert json.loads(json.dumps(before)) == before and before["pages"][0]["part"] == 0
    assert set(before["watching"]) == {"id", "title", "seconds", "streams"}  # 简介、字幕和预览的地址用完了，不留
    page(p.call("youtube", "more", {}))
    assert before["pages"][0]["part"] == 0 and srv.kept.snapshot()["pages"][0]["part"] == 1
    # 回退的那一摞最多留 MAX_PAGES 页，装回来的也一样
    srv.kept.restore({"pages": before["pages"] * (MAX_PAGES + 5), "watching": None})
    assert len(srv.kept.snapshot()["pages"]) == MAX_PAGES


def test_restore_takes_broken_state_as_empty(tmp_path):
    fake, cut = FakeYouTube(), FakeCut()
    p, srv = _fresh(tmp_path, fake, cut)
    page(p.call("youtube", "open", {"url": VID}))
    good = srv.kept.snapshot()
    one, watching = good["pages"][0], good["watching"]
    stream = watching["streams"]["video"]
    broken = [
        None, [], "坏了", 7, {}, {"pages": "x"}, {"pages": [[]]}, {"pages": [{}]}, {"watching": watching},
        {"pages": [one | {"part": 9}]}, {"pages": [one | {"part": True}]}, {"pages": [one | {"parts": []}]},
        {"pages": [one | {"parts": [1]}]}, {"pages": [one | {"kind": "别的"}]}, {"pages": [one | {"title": None}]},
        {"pages": [one | {"links": [{"text": "没写指到哪"}]}]}, {"pages": [one | {"links": [{"text": "x", "video": "短"}]}]},
        {"pages": [one | {"links": [{"text": "x", "comments": {"title": "没有 id"}}]}]},
        {"pages": [one | {"about": {"id": 5, "title": "x"}}]}, {"pages": [one | {"about": "x"}]},
        {"pages": [one], "watching": "x"}, {"pages": [one], "watching": {"id": VID}},
        {"pages": [one], "watching": watching | {"seconds": "40"}},
        {"pages": [one], "watching": watching | {"streams": {"video": None}}},
        {"pages": [one], "watching": watching | {"streams": {"video": stream | {"url": "file:///etc/passwd"}, "audio": None}}},
        {"pages": [one], "watching": watching | {"streams": {"video": stream | {"headers": {"a": 1}}, "audio": None}}},
    ]
    for bad in broken:
        srv.kept.restore(good)
        assert srv.kept.snapshot() == good
        srv.kept.restore(bad)  # 不抛
        assert srv.kept.snapshot() == {"pages": [], "watching": None}, bad
    for tool, args, said in (("more", {}, "读到底"), ("back", {}, "退到头"), ("follow", {"n": 1}, "没有第 1 个链接"),
                             ("frame", {"at": "5"}, "先打开一个视频"), ("listen", {"at": "1-2"}, "先打开一个视频")):
        r = p.call("youtube", tool, args)
        assert r["is_error"] and said in r["text"], tool
    assert cut.shots == [] and page(p.call("youtube", "open", {"url": VID}))["title"] == "深海の話"  # 重新开始照常用
    # 没有流的视频（只有 HLS 的）照样存得下、装得回，细看时照实说
    fake = FakeYouTube({"formats": [STREAMS[4]]})
    p, srv = _fresh(tmp_path, fake, cut)
    page(p.call("youtube", "open", {"url": VID}))
    assert srv.kept.snapshot()["watching"]["streams"] == {"video": None, "audio": None}
    p, srv = _reborn(tmp_path, fake, srv, cut)
    r = p.call("youtube", "frame", {"at": "10"})
    assert r["is_error"] and "没取到能截画面的视频流" in r["text"]
