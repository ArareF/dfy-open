"""刷 B 站（第 5、12 节）：bili 插件走进程内 MCP，B 站换成假的（httpx.MockTransport），不出网。"""

import base64
import io
import json
import math
import struct
import time
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from urllib.parse import parse_qs, urlencode

import httpx
import pytest
from PIL import Image

from dfy import events as ev
from dfy.plugins import McpPlugins, page_view
from dfy.senses import VEILED
from dfy.tools import Result
from dfy.tools.external import ON_FLAGGED, api_message, tools_from
from plugins import video
from plugins.bili import api, login
from plugins.bili.api import Bili, mixin_key, save_cookies, sign
from plugins.bili.server import build_server
from plugins.video import CutError, pick_previews

from .outside import FakeCut, color_at, outside, sound_bytes

BV = "BV1xx411c7mD"
LONG_SUB = ["这条鱼在深海里。" * 40] * 20  # 切成好几段
CELL_W, CELL_H, SPRITE_COLS = 48, 27, 4  # 假雪碧图的格子
# 他分享来的短链 → 它指的地方（假的）
SHORTS = {"/AbCd123": f"https://www.bilibili.com/video/{BV}/?share_source=copy_web",
          "/space": "https://space.bilibili.com/123?share_source=copy_web", "/xyz": f"https://m.bilibili.com/video/{BV}"}
UPOS = "https://upos.bilivideo.test/"  # 假的 CDN：.test 不会真去解析
# 动手的接口（照 bilibili-API-collect 文档写，和插件里的常量各写各的，对得上才过）
LIKE, REPLY_ADD = "/x/web-interface/archive/like", "/x/v2/reply/add"
REPLY_DEL, RELATION = "/x/v2/reply/del", "/x/relation/modify"
UPLOAD = "/x/dynamic/feed/draw/upload_bfs"
WRITE_PATHS = (UPLOAD, LIKE, REPLY_ADD, REPLY_DEL, RELATION)
# 不登录时 playurl 的 DASH（fnval=16）：480 以内先挑 AVC（codecid 7），音频挑最小的，只收 https
DASH = {"video": [
    {"id": 64, "baseUrl": UPOS + "v720avc.m4s", "codecid": 7, "width": 1280, "height": 720, "bandwidth": 900000},
    {"id": 32, "baseUrl": UPOS + "v480hevc.m4s", "codecid": 12, "width": 852, "height": 480, "bandwidth": 300000},
    {"id": 32, "base_url": UPOS + "v480avc.m4s", "codecid": 7, "width": 852, "height": 480, "bandwidth": 400000},
    {"id": 16, "baseUrl": "http://upos.bilivideo.test/v360avc.m4s", "backupUrl": [UPOS + "v360avc.m4s"], "codecid": 7,
     "width": 640, "height": 360, "bandwidth": 200000},
], "audio": [
    {"id": 30280, "baseUrl": UPOS + "a192.m4s", "bandwidth": 192000},
    {"id": 30216, "baseUrl": "http://upos.bilivideo.test/a64.m4s", "backupUrl": [UPOS + "a64.m4s"], "bandwidth": 64000},
]}


class FakeBili:
    """假的 B 站：只认文档里的那几个接口。"""

    def __init__(self, rcmd_code: int = 0, shots: bool = False, broken_shot: bool = False,
                 inline_index: bool = False, times: list[int] | None = None,
                 colors: list[tuple[int, int, int]] | None = None, rows: int | None = None,
                 failing: tuple[int, ...] = (), on_sheet=None, playurl_code: int = 0, dash: dict | None = None,
                 expired: bool = False, refresh: bool = False, answers: dict[str, dict] | None = None,
                 hang: tuple[str, ...] = (), deadline: float | None = None, renew: bool = False):
        """rows：每张大图几行（每行 SPRITE_COLS 格），不给就全放进一张；failing：哪几张大图回 429；
        on_sheet(n)：第 n 张大图被下载时调一下；playurl_code：取流时回的 code；dash：取流时给的 DASH；
        expired：带着凭证也说没登录（登录掉了）；refresh：问凭证时说该刷新了；
        answers：动手的接口（路径 → B 站回的整个 JSON）照这个回；hang：动手的哪几个接口收下了却等不到回音；
        deadline：流地址里带上 B 站自己写的过期时间（deadline=秒）；带了它或 renew 时，每取一次流地址都不一样（gen=第几次）。"""
        self.deadline, self.renew = deadline, renew
        self.playurls = 0
        self.answers = answers or {}
        self.hang = hang
        self.posts: list[tuple[str, dict]] = []  # 动手的请求：（路径，表单）
        self.rpid = 9000  # 发出去的评论从这个编号往后排
        self.expired = expired
        self.refresh = refresh
        self.playurl_code = playurl_code
        self.dash = DASH if dash is None else dash
        self.reports: list[dict] = []
        self.requests: list[httpx.Request] = []
        self.rcmd_code = rcmd_code
        self.shots = shots
        self.broken_shot = broken_shot
        self.inline_index = inline_index
        self.times = [0, 10, 20, 30, 40, 50, 60, 70] if times is None else times
        self.colors = [(20 + i * 30, 40 + i * 25, 220 - i * 20) for i in range(len(self.times))] \
            if colors is None else colors
        self.rows = math.ceil(len(self.times) / SPRITE_COLS) if rows is None else rows
        per = SPRITE_COLS * self.rows
        self.sheets = [_sprite(self.colors[n:n + per], self.rows) for n in range(0, len(self.colors), per)] \
            if shots else []
        self.bin = struct.pack(">" + "H" * len(self.times), *self.times)
        self.failing = failing
        self.on_sheet = on_sheet

    def sheet_requests(self) -> list[int]:
        """下载过哪几张大图（按顺序）。"""
        return [int(r.url.path.removeprefix("/shot").removesuffix(".jpg")) for r in self.requests
                if r.url.host == "i0.hdslb.com" and r.url.path.startswith("/shot")]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, r: httpx.Request) -> httpx.Response:
        self.requests.append(r)
        cookie = r.headers.get("Cookie", "")
        logged_in = "SESSDATA=" in cookie and not self.expired
        q = {k: v[0] for k, v in parse_qs(r.url.query.decode()).items()}
        url = f"{r.url.scheme}://{r.url.host}{r.url.path}"
        if r.url.host in ("b23.tv", "bili2233.cn"):  # 短链：302 到它指的地方
            to = SHORTS.get(r.url.path)
            return httpx.Response(302, headers={"Location": to}) if to else httpx.Response(404)
        if r.url.host == "aisubtitle.hdslb.com":
            lines = LONG_SUB if r.url.path == "/zh.json" else ["This fish lives deep."]
            return httpx.Response(200, json={"body": [{"from": i, "to": i + 1, "content": t}
                                                      for i, t in enumerate(lines)]})
        wbi = url in (api.RCMD, api.SEARCH, api.PLAYER, api.PLAYURL)
        if wbi and not {"w_rid", "wts"} <= set(q):
            return ok(None, code=-403)
        match url:
            case api.NAV:
                return ok({"isLogin": logged_in, "uname": "它", "level_info": {"current_level": 2}, "mobile_verified": 1,
                           "wbi_img": {"img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
                                       "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png"}},
                          code=0 if logged_in else -101)
            case api.BUVID:
                return ok({"buvid": "FAKE-BUVID3infoc"})
            case api.COOKIE_INFO:
                if not logged_in or q.get("csrf") != "csrf-token":
                    return ok(None, code=-101)
                return ok({"refresh": self.refresh, "timestamp": 1795000000000})
            case api.RCMD:
                return ok({"item": [
                    {"goto": "av", "bvid": BV, "title": "深海鱼", "owner": {"name": "小绿"}, "duration": 600,
                     "business_info": None},
                    {"goto": "live", "bvid": "", "title": "直播", "owner": {"name": "主播"}},
                    {"goto": "av", "bvid": "BV1ad411c7mD", "title": "广告", "owner": {"name": "商家"},
                     "business_info": {"archive": {}}},
                ]}, code=self.rcmd_code)
            case api.SEARCH:
                if "buvid3=" not in cookie:
                    return ok(None, code=-412)
                if q["keyword"] == "风控":
                    return ok({"v_voucher": "voucher_abc"})
                if q["keyword"] == "太快":
                    return httpx.Response(412)
                return ok({"result": [{"type": "video", "bvid": BV, "author": "小绿", "duration": "10:00",
                                       "typename": "科普", "title": '<em class="keyword">深海</em>鱼 &amp; 别的'}]})
            case api.VIEW:
                return ok({"bvid": q["bvid"], "aid": 170001, "cid": 279786, "title": "深海鱼", "desc": "讲深海鱼",
                           "duration": 600, "tname": "科普", "owner": {"name": "小绿", "mid": 4242},
                           "pubdate": 1761350400,
                           "stat": {"view": 12345, "reply": 2}})
            case api.PLAYER:
                subs = [{"lan": "en-US", "subtitle_url": "//aisubtitle.hdslb.com/en.json"},
                        {"lan": "ai-zh", "subtitle_url": "//aisubtitle.hdslb.com/zh.json"}]
                return ok({"subtitle": {"subtitles": subs if logged_in else []}})
            case api.REPLY:
                return ok({"replies": [{"rpid": 777, "member": {"uname": "路人"}, "content": {"message": "好丑<br>但可爱"},
                                        "like": 99, "rcount": 3},
                                       {"rpid": 778, "member": {"uname": "老王"}, "content": {"message": "第二"},
                                        "like": 5, "rcount": 0}]})
            case api.PLAYURL:
                if q.get("fnval") != "16":
                    return ok(None, code=-400)
                self.playurls += 1
                return ok({"dash": self._stamped()}, code=self.playurl_code)
            case api.HISTORY_REPORT:
                self.reports.append({k: v[0] for k, v in parse_qs(r.content.decode()).items()})
                return ok(None)
            case api.VIDEOSHOT:
                if not self.shots:
                    return ok(None)
                data = {"pvdata": "" if self.inline_index else "//boss.hdslb.com/shot.bin",
                        "img_x_len": SPRITE_COLS, "img_y_len": self.rows,
                        "img_x_size": CELL_W, "img_y_size": CELL_H,
                        "image": [f"//i0.hdslb.com/shot{n}.jpg" for n in range(len(self.sheets))],
                        "index": self.times if self.inline_index else []}
                return ok(data)
        if r.method == "POST" and r.url.host == "api.bilibili.com" and r.url.path in WRITE_PATHS:
            return self.write(r, cookie)
        if r.url.host == "i0.hdslb.com" and r.url.path.startswith("/shot"):
            n = int(r.url.path.removeprefix("/shot").removesuffix(".jpg"))
            if self.on_sheet is not None:
                self.on_sheet(n)
            if n in self.failing:
                return httpx.Response(429)
            return httpx.Response(200, content=_sprite([(0, 0, 0)], 1) if self.broken_shot else self.sheets[n])
        if url == "https://boss.hdslb.com/shot.bin":
            return httpx.Response(200, content=self.bin)
        return httpx.Response(404)

    def _stamped(self) -> dict:
        """这一次交出去的 DASH：要带过期时间、要换地址的，每个地址后面接上 deadline、gen。"""
        if self.deadline is None and not self.renew:
            return self.dash
        q = urlencode(({"deadline": int(self.deadline)} if self.deadline is not None else {}) | {"gen": self.playurls})

        def stamp(f: dict) -> dict:
            return {k: (f"{v}?{q}" if k in ("baseUrl", "base_url") else [f"{u}?{q}" for u in v] if k == "backupUrl" else v)
                    for k, v in f.items()}
        return {kind: [stamp(f) for f in self.dash.get(kind) or []] for kind in ("video", "audio")}

    def write(self, r: httpx.Request, cookie: str) -> httpx.Response:
        """动手的接口（都是 POST 表单）：要带登录的 cookie 和 csrf（bili_jct）。"""
        if r.url.path == UPLOAD:
            assert r.url.params[api.LOCALE_PARAM] == api.LOCALE_JSON
            header = f"Content-Type: {r.headers['content-type']}\r\n\r\n".encode()
            parts = BytesParser(policy=policy.default).parsebytes(header + r.content)
            form = {}
            for part in parts.iter_parts():
                key = part.get_param("name", header="content-disposition")
                form[key] = (part.get_filename(), part.get_content_type(), part.get_payload(decode=True)) \
                    if key == "file_up" else part.get_content()
        else:
            form = {k: v[0] for k, v in parse_qs(r.content.decode(), keep_blank_values=True).items()}
        self.posts.append((r.url.path, form))
        if r.url.path in self.hang:
            raise httpx.ReadTimeout("read timed out", request=r)
        if r.url.path in self.answers:
            return httpx.Response(200, json=self.answers[r.url.path])
        if "SESSDATA=" not in cookie or self.expired:
            return ok(None, code=-101)
        if form.get("csrf") != "csrf-token":
            return ok(None, code=-111)
        if r.url.path == UPLOAD:
            return ok({"image_url": f"https://i0.hdslb.com/{len(self.posts)}", "image_width": 30,
                       "image_height": 20, "img_size": 1.5})
        if r.url.path == REPLY_ADD:
            self.rpid += 1
            return ok({"rpid": self.rpid, "rpid_str": str(self.rpid), "success_toast": "发送成功"})
        return ok(None)


def _sprite(colors: list[tuple[int, int, int]], rows: int) -> bytes:
    """一张 SPRITE_COLS 列、rows 行的小雪碧图（一格一种颜色，没排满的是黑的）。"""
    img = Image.new("RGB", (CELL_W * SPRITE_COLS, CELL_H * rows))
    for i, color in enumerate(colors):
        x, y = (i % SPRITE_COLS) * CELL_W, (i // SPRITE_COLS) * CELL_H
        img.paste(color, (x, y, x + CELL_W, y + CELL_H))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _board_colors(data: str, count: int, w: int = CELL_W, h: int = CELL_H) -> list[tuple[int, int, int]]:
    """拼图里每格中间的颜色（版式照 plugins.video.board）。"""
    img = Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")
    columns, w, h = video._layout(count, w, h, video.BOARD_MAX_PIXELS)
    gap, bar = video.BOARD_GAP, video.BOARD_LABEL_HEIGHT
    return [img.getpixel((gap + (n % columns) * (w + gap) + w // 2, gap + (n // columns) * (bar + h + gap) + bar + h // 2))
            for n in range(count)]


def _near(got, want, tol: int = 20) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(got, want))


def ok(data, code: int = 0) -> httpx.Response:
    return httpx.Response(200, json={"code": code, "message": "0" if code == 0 else "不行", "data": data})


def plugins(tmp_path, fake: FakeBili, logged_in: bool = True, cut: FakeCut | None = None, clock=time.time) -> McpPlugins:
    cookies = tmp_path / "bili" / "cookies.json"
    if logged_in:
        save_cookies({"SESSDATA": "s", "bili_jct": "csrf-token", "DedeUserID": "1", "buvid3": "B3"}, cookies)
    return McpPlugins({"bili": build_server(Bili(fake.transport(), cookie_file=cookies, cut=cut or FakeCut(),
                                                 clock=clock))})


def page(result: dict) -> dict:
    assert not result["is_error"], result["text"]
    page_view(result["structured"])  # 身体那边认得这一页
    return result["structured"]["page"]


def test_wbi_sign_matches_the_documented_example():
    key = mixin_key("7cd084941338484aae1ad9425b84077c", "4932caff0ff746eab6f01bf08b70ac45")
    assert key == "ea1db124af3c7062474693fa704f4ff8"
    assert sign({"foo": "114", "bar": "514", "zab": 1919810}, key, 1702204169)["w_rid"] == \
        "8f6f2b5b3d485fe1886cec6a0be8c5d4"


def test_home_video_comments_and_back(tmp_path):
    fake = FakeBili()
    p = plugins(tmp_path, fake)
    home = page(p.call("bili", "home", {}))
    assert home["kind"] == "search" and home["title"] == "B 站首页推荐"
    assert home["url"] == "https://www.bilibili.com/zh-Hans"
    rcmd = next(r for r in fake.requests if r.url.path.endswith("/index/top/feed/rcmd"))
    q = {k: v[0] for k, v in parse_qs(rcmd.url.query.decode()).items()}
    assert q["x-bili-locale-json"] == api.LOCALE_JSON and "w_rid" in q
    assert rcmd.headers["Referer"] == api.REFERER
    assert [x["text"] for x in home["links"]] == ["深海鱼（小绿，10:00）"]  # 直播和推广不列

    v = page(p.call("bili", "follow", {"n": 1}))
    assert (v["url"], v["kind"], v["part"]) == (f"https://www.bilibili.com/zh-Hans/video/{BV}", "page", 1)
    assert "UP 主：小绿 · 科普 · 10:00 · 播放 12345" in v["text"] and "简介：讲深海鱼" in v["text"]
    assert "这条鱼在深海里" in v["text"] and v["parts"] > 2  # 挑了中文字幕
    assert v["links"] == [{"n": 1, "text": "看热门评论（2 条）"}]
    # 看到哪记进观看历史：带 csrf，进度按读到第几段算
    assert fake.reports == [{"aid": "170001", "cid": "279786", "progress": str(600 // v["parts"]),
                             "csrf": "csrf-token"}]
    page(p.call("bili", "more", {}))
    assert fake.reports[-1]["progress"] == str(600 * 2 // v["parts"])

    c = page(p.call("bili", "follow", {"n": 1}))
    assert c["title"] == "《深海鱼》的热门评论" and "路人（99 赞，3 条回复）：好丑但可爱" in c["text"]
    assert page(p.call("bili", "back", {}))["part"] == 2  # 回到视频，还在刚才读到的那段
    assert page(p.call("bili", "back", {}))["title"] == "B 站首页推荐"
    r = p.call("bili", "back", {})
    assert r["is_error"] and "退到头" in r["text"]


def test_search_strips_highlight_and_gets_buvid_when_never_logged_in(tmp_path):
    fake = FakeBili()
    p = plugins(tmp_path, fake, logged_in=False)
    s = page(p.call("bili", "search", {"query": "深海鱼"}))
    assert s["title"] == "B 站搜索：深海鱼" and s["url"].startswith("https://search.bilibili.com/zh-Hans/all?keyword=")
    assert s["links"][0]["text"] == "深海鱼 & 别的（小绿，科普，10:00）"
    v = page(p.call("bili", "follow", {"n": 1}))
    assert "（没登录，看不到字幕）" in v["text"]
    assert fake.reports == []  # 没登录不记历史


def test_open_only_takes_bilibili_videos(tmp_path):
    p = plugins(tmp_path, FakeBili())
    for bad in ("https://example.com/video/" + BV, "深海鱼"):
        r = p.call("bili", "open", {"url": bad})
        assert r["is_error"] and "只开 B 站视频" in r["text"]
    assert page(p.call("bili", "open", {"url": f"https://www.bilibili.com/video/{BV}/?p=1"}))["title"] == "深海鱼"
    assert page(p.call("bili", "open", {"url": f"https://www.bilibili.com/zh-Hans/video/{BV}"}))["title"] == "深海鱼"
    assert page(p.call("bili", "open", {"url": BV}))["title"] == "深海鱼"


def test_short_links_are_followed_once_without_her_login(tmp_path):
    fake = FakeBili()
    p = plugins(tmp_path, fake)
    v = page(p.call("bili", "open", {"url": "https://b23.tv/AbCd123"}))
    assert v["title"] == "深海鱼" and v["url"] == f"https://www.bilibili.com/zh-Hans/video/{BV}"
    short = [r for r in fake.requests if r.url.host == "b23.tv"]
    assert len(short) == 1 and "Cookie" not in short[0].headers  # 只跟一次跳转，不带她的登录
    assert page(p.call("bili", "open", {"url": "bili2233.cn/xyz"}))["title"] == "深海鱼"
    r = p.call("bili", "open", {"url": "https://b23.tv/space"})
    assert r["is_error"] and "https://space.bilibili.com/123" in r["text"] and "当网页" in r["text"]
    r = p.call("bili", "open", {"url": "https://b23.tv/gone"})
    assert r["is_error"] and "短链没解开" in r["text"]


def test_bilibili_refusal_is_told_plainly(tmp_path):
    r = plugins(tmp_path, FakeBili(rcmd_code=-412)).call("bili", "home", {})
    assert r["is_error"] and "-412" in r["text"]
    p = plugins(tmp_path, FakeBili())
    # 风控回"成功"但只给验证码凭据：不能说成"没搜到"
    r = p.call("bili", "search", {"query": "风控"})
    assert r["is_error"] and "风控" in r["text"]
    r = p.call("bili", "search", {"query": "太快"})
    assert r["is_error"] and "被 B 站拦了（412" in r["text"]


def test_preview_times_spread_across_the_video():
    times = [0, 10, 20, 30, 40, 50, 60, 70]
    assert [times[i] for i in pick_previews(times, 4)] == [10, 30, 40, 60]
    assert pick_previews(times) == list(range(8))  # 时间点比格子少：全用上
    assert pick_previews([]) == []


def test_spread_takes_as_many_cells_as_it_can_for_any_number_of_times():
    # round() 是四舍六入五成双：17 个时间点取 16 格时一半落在 .5 上，只取到 9 格
    assert pick_previews(list(range(17))) == list(range(1, 17))
    for total in range(1, 300):
        for n in (1, 4, video.PREVIEW_BOARD_CELLS):
            got = pick_previews(list(range(total)), n)
            assert len(set(got)) == len(got) == min(n, total) and got == sorted(got), (total, n)
            assert 0 <= got[0] and got[-1] < total, (total, n)


def _gray(v: int) -> tuple[int, int, int]:
    return (v, v, v)


SHOT = 250  # 同一个镜头的灰度；别的格子的灰度都离它远


def _grays(count: int, shot=range(4, 8)) -> list[tuple[int, int, int]]:
    """一格一种灰度，相邻几格都差得远；shot 里的几格是同一个镜头。"""
    return [_gray(SHOT if i in shot else (i * 37) % 200 + 30) for i in range(count)]


def _sheets(colors: list[tuple[int, int, int]], per: int, fetched: list[int] | None = None) -> video.Sheets:
    """假的大图：每张一行 per 格，存无损 WebP（颜色不走样；大图只认 JPEG、WebP）；fetched 记下载过哪几张。"""
    def fetch(url: str) -> bytes:
        n = int(url)
        if fetched is not None:
            fetched.append(n)
        img = Image.new("RGB", (CELL_W * per, CELL_H))
        for k, c in enumerate(colors[n * per:(n + 1) * per]):
            img.paste(c, (k * CELL_W, 0, (k + 1) * CELL_W, CELL_H))
        buf = io.BytesIO()
        img.save(buf, format="WEBP", lossless=True)
        return buf.getvalue()

    return video.Sheets([str(n) for n in range(math.ceil(len(colors) / per))], per, CELL_W, CELL_H, per,
                        len(colors), fetch, api.BiliError)


def _one_sheet(data: bytes) -> video.Sheets:
    """一张 2×2 格、每格 CELL_W×CELL_H 的大图（不要求正好这么大，同油管）。"""
    return video.Sheets(["0"], 2, CELL_W, CELL_H, 4, 4, lambda url: data, api.BiliError)


def _saved(size, fmt, **kw) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (90, 90, 90)).save(buf, format=fmt, **kw)
    return buf.getvalue()


def test_sheets_are_only_opened_as_jpeg_or_webp():
    """大图只认 JPEG、WebP（Image.open 钉住解码器）：别的格式照实说打不开。"""
    for fmt in ("JPEG", "WEBP"):
        assert len(_one_sheet(_saved((2 * CELL_W, 2 * CELL_H), fmt)).cells(range(4))) == 4
    for fmt in ("PNG", "GIF", "BMP"):
        with pytest.raises(api.BiliError, match="打不开"):
            _one_sheet(_saved((2 * CELL_W, 2 * CELL_H), fmt)).cells([0])


def test_a_sheet_much_bigger_than_its_grid_is_not_decoded(monkeypatch):
    """大图比"每行格数 × 每格宽、行数 × 每格高"大出 SHEET_SIZE_SLACK 倍就不解；WebP 在打开之前按文件头查
    （Pillow 打开 WebP 时就按文件头写的画布申请整块内存），文件头只说了 13000×13000、几十个字节的也一样。"""
    tall = math.ceil(2 * CELL_H * video.SHEET_SIZE_SLACK) + 1
    with pytest.raises(api.BiliError, match="尺寸对不上"):
        _one_sheet(_saved((2 * CELL_W, tall), "JPEG")).cells([0])
    assert len(_one_sheet(_saved((2 * CELL_W, tall - 2), "JPEG")).cells([0])) == 1  # 余量以内照收
    size = (13000 - 1).to_bytes(3, "little")
    header = b"RIFF" + struct.pack("<I", 22) + b"WEBP" + b"VP8X" + struct.pack("<I", 10) + bytes(4) + size + size
    assert video._webp_size(header) == (13000, 13000)
    opened = []
    monkeypatch.setattr(video.Image, "open", lambda *a, **kw: opened.append(a) or Image.new("RGB", (1, 1)))
    with pytest.raises(api.BiliError, match="尺寸对不上"):
        _one_sheet(header).cells([0])
    assert opened == []  # 没交给 Pillow
    with pytest.raises(api.BiliError, match="尺寸对不上"):
        _one_sheet(b"RIFF" + bytes(4) + b"WEBP" + b"VP8?" + bytes(20)).cells([0])  # 读不出画布多大的也不打开
    assert opened == []
    for fmt, kw in (("WEBP", {}), ("WEBP", {"lossless": True})):  # 有损、无损的文件头都读得出
        assert video._webp_size(_saved((70, 50), fmt, **kw)) == (70, 50)


def test_same_shot_neighbours_are_swapped_only_within_downloaded_sheets():
    times = list(range(0, 400, 10))
    colors = _grays(len(times))
    spread = pick_previews(times)
    assert spread == [1, 4, 6, 9, 11, 13, 16, 18, 21, 23, 26, 28, 30, 33, 35, 38]
    fetched: list[int] = []
    got = video.preview_board(times, _sheets(colors, len(times), fetched))  # 一张大图装下全部
    # 第 6 格和第 4 格是同一个镜头：两边之间离它最近的 7、5 也是，换成 8；别的都不动
    assert [c["at"] for c in got["cells"]] == [10, 40, 80, 90, 110, 130, 160, 180, 210, 230, 260, 280, 300, 330,
                                               350, 380]
    assert all(set(c) == {"at"} for c in got["cells"]) and fetched == [0]
    assert got["file"] == sha256(got["jpeg"]).hexdigest() + ".jpg"

    fetched.clear()
    alone = video.preview_board(times, _sheets(colors, 1, fetched))  # 一格一张：5、7、8 都没下
    assert [c["at"] for c in alone["cells"]] == [i * 10 for i in spread]  # 不为换格子多下载，就不换
    assert fetched == spread


def test_a_swap_never_lands_on_the_next_cells_shot():
    """[10]×20 + [200]×20 + [10]×20：39 和 35 一样，换成 40 的话 (40, 42) 又是同一个镜头。前后都不一样的挑不到就不换。"""
    colors = [_gray(10)] * 20 + [_gray(200)] * 20 + [_gray(10)] * 20
    times = list(range(len(colors)))
    spread = pick_previews(times)
    assert 39 in spread and 42 in spread
    got = video.preview_board(times, _sheets(colors, len(colors)))
    assert [c["at"] for c in got["cells"]] == spread


def _strip(img: Image.Image, n: int, columns: int, w: int, h: int) -> Image.Image:
    """拼图里第 n 格上方的说明条。"""
    gap, bar = video.BOARD_GAP, video.BOARD_LABEL_HEIGHT
    x, y = gap + (n % columns) * (w + gap), gap + (n // columns) * (bar + h + gap)
    return img.crop((x, y, x + w, y + bar))


def _ink(strip: Image.Image):
    """说明条里字占的范围（亮字暗底）；没写字是 None。"""
    return strip.convert("L").point(lambda v: 255 if v > 128 else 0).getbbox()


def test_board_labels_every_cell_and_only_shrinks_the_pictures():
    gap, bar = video.BOARD_GAP, video.BOARD_LABEL_HEIGHT
    cells = [Image.new("RGB", (CELL_W, CELL_H), c) for c in _grays(4)]
    small = Image.open(io.BytesIO(video.board(cells, ["0:10", "0:20", "0:30", "1:00:00"])))
    columns, w, h = video._layout(4, CELL_W, CELL_H, video.BOARD_MAX_PIXELS)
    rows = math.ceil(4 / columns)
    assert (w, h) == (CELL_W, CELL_H)  # 没超上限就不缩
    assert small.size == (columns * w + (columns + 1) * gap, rows * (bar + h) + (rows + 1) * gap)  # 四周也留缝
    assert all(_ink(_strip(small, n, columns, w, h)) for n in range(4))  # 每格上方都写了字
    assert _near(small.getpixel((1, 1)), video.BOARD_BACKGROUND, 6)

    count = video.PREVIEW_BOARD_CELLS
    big = Image.open(io.BytesIO(video.board([Image.new("RGB", (480, 270), _gray(i * 15)) for i in range(count)],
                                            ["0:10"] * count)))
    big_columns, big_w, big_h = video._layout(count, 480, 270, video.BOARD_MAX_PIXELS)
    big_rows = math.ceil(count / big_columns)
    assert big.format == "JPEG" and big.width * big.height <= video.BOARD_MAX_PIXELS
    assert big_w < 480 and big.size == (big_columns * big_w + (big_columns + 1) * gap,
                                        big_rows * (bar + big_h) + (big_rows + 1) * gap)
    # 只缩画面：说明条还是那么高，字还是那么大
    one, many = _ink(_strip(small, 0, columns, w, h)), _ink(_strip(big, 0, big_columns, big_w, big_h))
    assert abs((one[3] - one[1]) - (many[3] - many[1])) <= 1 and abs((one[2] - one[0]) - (many[2] - many[0])) <= 1
    for n in range(count):  # 每格中间还是那一格的颜色
        x = gap + (n % big_columns) * (big_w + gap) + big_w // 2
        y = gap + (n // big_columns) * (bar + big_h + gap) + bar + big_h // 2
        assert _near(big.getpixel((x, y)), _gray(n * 15), 6)


def test_preview_note_for_one_cell_and_for_none():
    one = video.preview_note({"cells": [{"at": 75}]})
    assert one == ("进度预览（粗画面）：只有一格，上方写着大约第几秒（大约 1:15）。这是字幕全文和一张进度预览，不是把视频看完。"
                   f"想看某几秒的真画面，填秒数再看，一次最多 {video.FRAME_MAX_TIMES} 个。")
    assert video.preview_note(None) == "（这个视频没有进度预览画面）下面是字幕全文，不是把视频看完。"
    assert video.preview_note(None, why="被拦了") == "（进度预览没拿到：被拦了）下面是字幕全文，不是把视频看完。"


def test_opening_a_video_shows_one_board_and_frame_cuts_the_real_seconds(tmp_path):
    fake = FakeBili(shots=True)
    cut = FakeCut()
    p = plugins(tmp_path, fake, cut=cut)
    r = p.call("bili", "open", {"url": f"https://www.bilibili.com/video/{BV}"})
    v = page(r)
    assert "进度预览（粗画面）：8 格拼成一张，按时间排，每格上方写着大约第几秒（大约 0:00～1:10）" in v["text"]
    assert "不是把视频看完" in v["text"] and f"想看某几秒的真画面，填秒数再看，一次最多 {video.FRAME_MAX_TIMES} 个" in v["text"]
    assert "frame" not in v["text"]  # 她那边的工具名不是 frame
    colors = fake.colors
    assert len(r["images"]) == 1 and len(r["structured"]["frames"]) == 1
    assert all(_near(got, want) for got, want in zip(_board_colors(r["images"][0]["data"], 8), colors, strict=True))
    board = r["structured"]["frames"][0]
    assert set(board) == {"file", "type", "cells"}  # 进度预览不带 real
    assert board["type"] == "image/jpeg" and board["file"].endswith(".jpg") and len(board["file"]) == 68
    assert board["cells"] == [{"at": t} for t in fake.times]
    assert cut.shots == [] and not any(req.url.path == "/x/player/wbi/playurl" for req in fake.requests)

    asked = p.call("bili", "frame", {"at": "0:15"})
    assert not asked["is_error"] and asked["text"].strip() == "0:15 的真画面，上方写着第几秒。"
    assert len(asked["images"]) == 1 and _near(_board_colors(asked["images"][0]["data"], 1)[0], color_at(15))
    assert asked["structured"]["frames"][0] == {"file": asked["structured"]["frames"][0]["file"], "type": "image/jpeg",
                                               "cells": [{"at": 15}], "real": True}
    both = p.call("bili", "frame", {"at": "1:05, 0:05 0:05"})  # 重复的秒只截一次，按时间排
    assert both["text"].startswith("2 格真画面拼成一张，按时间排，每格上方写着第几秒：0:05、1:05。")
    assert [_near(c, color_at(t)) for c, t in zip(_board_colors(both["images"][0]["data"], 2), (5, 65))] == [True] * 2
    # 截的是 480 以内的 AVC，CDN 要带 Referer 和 UA
    stream = cut.shots[0][0]
    assert stream == {"url": UPOS + "v480avc.m4s",
                      "headers": {"Referer": "https://www.bilibili.com/", "User-Agent": api.USER_AGENT}}
    assert [at for _, at in cut.shots] == [15, 5, 65]
    playurl = [req for req in fake.requests if req.url.path == "/x/player/wbi/playurl"]
    assert len(playurl) == 1  # 同一个视频只取一次流
    q = {k: v[0] for k, v in parse_qs(playurl[0].url.query.decode()).items()}
    assert {"w_rid", "wts"} <= set(q) and q["bvid"] == BV and q["cid"] == "279786" and q["fnval"] == "16"
    far = p.call("bili", "frame", {"at": "9999"})  # 超出长度（10:00）的不截，照实说
    assert far["is_error"] and "都超过了视频长度（共 10:00）" in far["text"]
    for bad, why in (("一会儿", "看不懂"), ("1 2 3 4 5 6 7 8 9", "一次最多看 8 个"), ("", "要说看第几秒")):
        missed = p.call("bili", "frame", {"at": bad})
        assert missed["is_error"] and why in missed["text"]
    assert len(cut.shots) == 3


def test_dash_picks_480_avc_and_the_smallest_audio_over_https():
    got = api._dash({"dash": DASH})
    headers = {"Referer": "https://www.bilibili.com/", "User-Agent": api.USER_AGENT}
    assert got == {"video": {"url": UPOS + "v480avc.m4s", "headers": headers},
                   "audio": {"url": UPOS + "a64.m4s", "headers": headers}}  # 只收 https：退到备用地址
    hevc_only = api._dash({"dash": {"video": [DASH["video"][1], DASH["video"][3]], "audio": []}})
    assert hevc_only["video"]["url"] == UPOS + "v360avc.m4s" and hevc_only["audio"] is None  # 先挑 AVC
    assert api._dash({}) == {"video": None, "audio": None}  # 没给 DASH（比如只给了 durl）


def test_listen_cuts_that_stretch_from_the_smallest_audio(tmp_path):
    fake, cut = FakeBili(), FakeCut()
    p = plugins(tmp_path, fake, cut=cut)
    page(p.call("bili", "open", {"url": BV}))
    r = p.call("bili", "listen", {"at": "1:30-2:00"})
    assert not r["is_error"]
    headers = {"Referer": "https://www.bilibili.com/", "User-Agent": api.USER_AGENT}
    assert cut.sounds == [({"url": UPOS + "a64.m4s", "headers": headers}, 90, 30)]
    assert r["structured"]["clip"] == {"title": "深海鱼", "url": f"https://www.bilibili.com/zh-Hans/video/{BV}",
                                       "start": 90, "end": 120}
    assert base64.b64decode(r["images"][0]["data"]) == sound_bytes(90, 30)
    p.call("bili", "frame", {"at": "10"})  # 细看、听共用一次取到的流
    assert sum(1 for req in fake.requests if req.url.path == "/x/player/wbi/playurl") == 1
    far = p.call("bili", "listen", {"at": "20:00-21:00"})
    assert far["is_error"] and "超过了视频长度（共 10:00）" in far["text"] and len(cut.sounds) == 1
    mute = plugins(tmp_path, FakeBili(dash={"video": DASH["video"], "audio": []}))
    page(mute.call("bili", "open", {"url": BV}))
    r = mute.call("bili", "listen", {"at": "0:10-0:20"})
    assert r["is_error"] and "没取到能截声音的音频流" in r["text"]


class StaleCut(FakeCut):
    """流地址过期了的现截：stale 里的地址截不成（CDN 回 403）；broken 为真时什么地址都截不成。"""

    def __init__(self, broken: bool = False):
        super().__init__()
        self.stale: set[str] = set()
        self.broken = broken

    def shot(self, stream: dict, at: int) -> bytes:
        if self.broken or stream["url"] in self.stale:
            self.shots.append((stream, at))
            raise CutError("流读不到（HTTP 403 Forbidden）")
        return super().shot(stream, at)

    def sound(self, stream: dict, start: int, length: int) -> bytes:
        if self.broken or stream["url"] in self.stale:
            self.sounds.append((stream, start, length))
            raise CutError("流读不到（HTTP 403 Forbidden）")
        return super().sound(stream, start, length)


def test_streams_are_fetched_again_once_their_own_deadline_passes(tmp_path):
    """流地址里带着 B 站自己写的过期时间（deadline）：没到点就一直用取到的那路，到了点再细看、听就重新取。"""
    now = [1_800_000_000.0]
    fake, cut = FakeBili(deadline=now[0] + 7200), StaleCut()
    p = plugins(tmp_path, fake, cut=cut, clock=lambda: now[0])
    page(p.call("bili", "open", {"url": BV}))
    assert not p.call("bili", "frame", {"at": "10"})["is_error"]
    assert not p.call("bili", "listen", {"at": "0:10-0:20"})["is_error"]
    now[0] += 7199
    assert not p.call("bili", "frame", {"at": "20"})["is_error"]
    assert fake.playurls == 1
    first = cut.shots[-1][0]["url"]
    assert "deadline=" in first and "gen=1" in first
    now[0] += 1  # 到点了：重新取，截的是新的那路
    fake.deadline = now[0] + 7200
    assert not p.call("bili", "frame", {"at": "30"})["is_error"]
    assert fake.playurls == 2 and "gen=2" in cut.shots[-1][0]["url"]
    assert not p.call("bili", "listen", {"at": "0:30-0:40"})["is_error"] and "gen=2" in cut.sounds[-1][0]["url"]
    # 写了过期时间、没到点却截不成：不是地址过期，照实说，不重新取
    cut.stale.add(cut.shots[-1][0]["url"])
    r = p.call("bili", "frame", {"at": "40"})
    assert r["is_error"] and "403" in r["text"] and fake.playurls == 2


def test_streams_without_a_deadline_are_fetched_again_once_a_cut_fails(tmp_path):
    """流地址里没写过期时间：截失败一次就重新取一次流再截（一次细看、听里只重取一次）；重取以后还是截不成照实说。"""
    fake, cut = FakeBili(renew=True), StaleCut()
    p = plugins(tmp_path, fake, cut=cut)
    page(p.call("bili", "open", {"url": BV}))
    assert not p.call("bili", "frame", {"at": "10"})["is_error"]
    old = cut.shots[-1][0]["url"]
    assert "deadline=" not in old and "gen=1" in old
    cut.stale.add(old)  # 地址过期了（地址里看不出什么时候过期）
    r = p.call("bili", "frame", {"at": "20, 30"})
    assert not r["is_error"] and fake.playurls == 2
    # 几格同时截：哪一格先撞上过期说不准，但只重取一次，每一格最后都用重取到的那份截成
    assert {at for s, at in cut.shots if "gen=2" in s["url"]} == {20, 30}
    assert {at for s, at in cut.shots if s["url"] == old} >= {20}
    cut.stale.add(UPOS + "a64.m4s?gen=2")  # 听也一样：那一路声音的地址过期了
    sound = p.call("bili", "listen", {"at": "0:10-0:20"})
    assert not sound["is_error"] and fake.playurls == 3
    assert [x[0]["url"] for x in cut.sounds] == [UPOS + "a64.m4s?gen=2", UPOS + "a64.m4s?gen=3"]
    broken = StaleCut(broken=True)
    q = plugins(tmp_path / "b", FakeBili(renew=True), cut=broken)
    page(q.call("bili", "open", {"url": BV}))
    r = q.call("bili", "frame", {"at": "10"})
    assert r["is_error"] and "403" in r["text"]
    assert [s["url"].rsplit("gen=", 1)[1] for s, _ in broken.shots] == ["1", "2"]  # 只重取了一次


def test_a_region_locked_stream_is_told_plainly(tmp_path):
    p = plugins(tmp_path, FakeBili(playurl_code=-10403))
    page(p.call("bili", "open", {"url": BV}))
    r = p.call("bili", "frame", {"at": "10"})
    assert r["is_error"] and "-10403" in r["text"]
    empty = plugins(tmp_path, FakeBili(dash={"video": [], "audio": []}))
    page(empty.call("bili", "open", {"url": BV}))
    r = empty.call("bili", "frame", {"at": "10"})
    assert r["is_error"] and "没取到能截画面的视频流" in r["text"]


def test_opening_a_video_swaps_a_repeated_shot_for_its_neighbour(tmp_path):
    times = list(range(0, 400, 10))
    fake = FakeBili(shots=True, times=times, colors=_grays(len(times)))
    r = plugins(tmp_path, fake).call("bili", "open", {"url": BV})
    cells = r["structured"]["frames"][0]["cells"]
    assert len(r["images"]) == 1
    assert [c["at"] for c in cells] == [10, 40, 80, 90, 110, 130, 160, 180, 210, 230, 260, 280, 300, 330, 350,
                                        380]  # 60 和 40 是同一个镜头，换成了 80
    assert fake.sheet_requests() == [0]


LONG = list(range(0, 800, 10))  # 80 个时间点；每张大图一行 4 格，一共 20 张
LONG_SPREAD = [2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57, 62, 67, 72, 77]  # 挑中的格子，第 2、7、12、17 张大图上没有


def test_many_sheets_download_only_where_picked_cells_are(tmp_path):
    """换格只在已经下载的大图里换：第 8、31 格所在的大图没下，画面就算不一样也不拿来换。"""
    assert pick_previews(LONG) == LONG_SPREAD
    fake = FakeBili(shots=True, times=LONG, colors=_grays(len(LONG), shot={2, 3, 4, 5, 6, 7, 27, 32, 33}), rows=1)
    p = plugins(tmp_path, fake)
    r = p.call("bili", "open", {"url": BV})
    cells = r["structured"]["frames"][0]["cells"]
    # 7 和 2 是同一个镜头，已下载的 3～6 也是，没下载的 8 不算：不换；32 和 27 一样，已下载的 33 也一样，换成 34（31 没下载）
    assert [c["at"] for c in cells] == [i * 10 for i in (2, 7, 12, 17, 22, 27, 34, 37, 42, 47, 52, 57, 62, 67, 72, 77)]
    assert sorted(fake.sheet_requests()) == sorted({i // 4 for i in LONG_SPREAD})  # 每张只下一次，16 张
    assert not {2, 7, 12, 17} & set(fake.sheet_requests())


def test_a_failed_sheet_skips_its_cells_and_the_rest_are_still_shown(tmp_path):
    fake = FakeBili(shots=True, times=LONG, colors=_grays(len(LONG), shot=()), rows=1, failing=(1,))
    r = plugins(tmp_path, fake).call("bili", "open", {"url": BV})
    v = page(r)
    assert [c["at"] for c in r["structured"]["frames"][0]["cells"]] == [i * 10 for i in LONG_SPREAD if i != 7]
    assert "15 格拼成一张" in v["text"] and len(r["images"]) == 1
    assert 1 in fake.sheet_requests() and len(fake.sheet_requests()) == 16  # 别的照样下

    dead = FakeBili(shots=True, times=LONG, colors=_grays(len(LONG), shot=()), rows=1, failing=tuple(range(20)))
    p = plugins(tmp_path, dead)
    r = p.call("bili", "open", {"url": BV})
    v = page(r)
    assert "（进度预览没拿到：连不上 B 站：HTTPStatusError" in v["text"] and "429" in v["text"]
    assert "这条鱼在深海里" in v["text"] and not r.get("images")


def test_preview_stops_downloading_when_the_step_is_nearly_out_of_time(tmp_path, monkeypatch):
    def late(n):  # 下第一张时，这一步就剩不到余量了
        monkeypatch.setattr(video, "PREVIEW_RESERVE_SECONDS", 10 ** 6)

    fake = FakeBili(shots=True, times=LONG, colors=_grays(len(LONG), shot=()), rows=1, on_sheet=late)
    r = plugins(tmp_path, fake).call("bili", "open", {"url": BV})
    v = page(r)
    assert fake.sheet_requests() == [0] and len(r["images"]) == 1
    assert r["structured"]["frames"][0]["cells"] == [{"at": 20}]
    assert "进度预览（粗画面）：只有一格，上方写着大约第几秒（大约 0:20）" in v["text"] and "这条鱼在深海里" in v["text"]

    fresh = FakeBili(shots=True)  # 一开始就不够：连预览的接口都不问，页照常推上去
    p = plugins(tmp_path, fresh)
    r = p.call("bili", "open", {"url": BV})
    v = page(r)
    assert "（进度预览没拿到：这一步剩下的时间不够，没再下进度预览）" in v["text"] and "这条鱼在深海里" in v["text"]
    assert not r.get("images") and not any(req.url.path == "/x/player/videoshot" for req in fresh.requests)


def test_an_unexpected_preview_error_still_opens_the_video(tmp_path, monkeypatch, caplog):
    def broken(cells, labels):
        raise RuntimeError("拼坏了")

    monkeypatch.setattr(video, "board", broken)
    r = plugins(tmp_path, FakeBili(shots=True)).call("bili", "open", {"url": BV})
    v = page(r)
    assert "（进度预览没拿到：插件出了意外的错（RuntimeError））" in v["text"] and "这条鱼在深海里" in v["text"]
    assert not r.get("images") and "frames" not in r["structured"]
    assert "进度预览出错了" in caplog.text and "拼坏了" in caplog.text


def test_inline_index_is_used_and_a_missing_or_broken_preview_still_opens_the_video(tmp_path):
    fake = FakeBili(shots=True, inline_index=True)
    p = plugins(tmp_path, fake)
    v = page(p.call("bili", "open", {"url": BV}))
    assert "8 格拼成一张" in v["text"] and "大约 0:00～1:10" in v["text"]
    assert not any(req.url.path == "/shot.bin" for req in fake.requests)

    plain = page(plugins(tmp_path, FakeBili()).call("bili", "open", {"url": BV}))
    assert "（这个视频没有进度预览画面）" in plain["text"] and "这条鱼在深海里" in plain["text"]
    none = plugins(tmp_path, FakeBili()).call("bili", "frame", {"at": "10"})
    assert none["is_error"] and "先打开一个视频" in none["text"]
    opened = plugins(tmp_path, FakeBili())
    page(opened.call("bili", "open", {"url": BV}))
    real = opened.call("bili", "frame", {"at": "10"})  # 没有进度预览也截得到真画面
    assert not real["is_error"] and real["structured"]["frames"][0]["real"]

    broken = plugins(tmp_path, FakeBili(shots=True, broken_shot=True))
    still = page(broken.call("bili", "open", {"url": BV}))
    assert "（进度预览没拿到：进度预览的尺寸对不上）" in still["text"] and "字幕" in still["text"]  # 没拿到不是没有


def _tool(rig, name, **args):
    return rig.awake.toolbox.call(rig.awake, name, json.dumps(args, ensure_ascii=False), night=False)


def studio(tmp_path, fake: FakeBili, cut: FakeCut | None = None):
    """假工作室里的「逛」接着 B 站这一家（网页那一家是 tests/outside.py 的假浏览器）：每次调用新建一个，状态存文件再装回。"""
    cookies = tmp_path / "bili" / "cookies.json"
    save_cookies({"SESSDATA": "s", "bili_jct": "csrf-token", "DedeUserID": "1", "buvid3": "B3"}, cookies)
    got, _ = outside(tmp_path, bili=lambda: build_server(Bili(fake.transport(), cookie_file=cookies,
                                                              cut=cut or FakeCut())))
    return got


def test_preview_frames_reach_the_model_and_a_hidden_page_hides_them(awake_at, tmp_path, monkeypatch):
    fake = FakeBili(shots=True)
    rig = awake_at("09:00", plugins=studio(tmp_path, fake), images_dir=tmp_path / "images",
                   db=tmp_path / "e.db")
    rig.awake.boot()
    r = _tool(rig, "studio_my_surf_open", url=f"https://www.bilibili.com/video/{BV}")
    assert isinstance(r, Result) and "8 格拼成一张" in r.text and len(r.images) == 1
    assert (tmp_path / "images" / "seen" / r.images[0]["file"]).is_file()
    m = api_message({"role": "tool", "tool_call_id": "x", "content": r.text, "images": list(r.images)},
                    tmp_path / "images")
    assert m["content"][1]["type"] == "image_url" and m["content"][1]["image_url"]["url"].startswith("data:image/webp")
    io = next(e for e in rig.events(ev.PLUGIN_IO) if e.payload.get("tool") == "my_surf_open")
    assert "data" not in io.payload["result"]["images"][0]  # 字节不进档案
    asked = _tool(rig, "studio_my_surf_look", at="0:15")
    assert isinstance(asked, Result) and asked.text == "0:15 的真画面，上方写着第几秒。" and len(asked.images) == 1

    import dfy.simworld as simworld
    original = simworld._perceive
    monkeypatch.setattr(simworld, "_perceive",
                        lambda name, state: (True, 0.9) if name == "hidden" else original(name, state))
    hid = awake_at("09:10", plugins=studio(tmp_path / "h", FakeBili(shots=True)), images_dir=tmp_path / "hidden",
                   db=tmp_path / "h.db")
    hid.awake.boot()
    veiled = _tool(hid, "studio_my_surf_open", url=BV)
    assert veiled == f"深海鱼\n{VEILED}"
    # 读着不对劲的页：细看是做在这一页上的，照实拒，一次都不调工具
    before = len(hid.events(ev.PLUGIN_IO))
    assert _tool(hid, "studio_my_surf_look", at="10") == f"studio_my_surf_look 没做：{ON_FLAGGED}"
    assert len(hid.events(ev.PLUGIN_IO)) == before


def test_collect_after_a_video_keeps_the_board_not_an_older_picture(awake_at, tmp_path):
    """点开过网页图再看视频预览：收的是那一张进度预览拼图（只有一张，不用填第几张），不是更早那张。"""
    rig = awake_at("09:00", plugins=studio(tmp_path, FakeBili(shots=True)), images_dir=tmp_path / "images",
                   db=tmp_path / "e.db")
    rig.awake.boot()
    older = "a" * 64 + ".png"
    rig.awake.outside.last_images = ({"file": older, "type": "image/png", "url": "https://old.example/map",
                                      "title": "苏格兰", "alt": "地图"},)
    opened = _tool(rig, "studio_my_surf_open", url=f"https://www.bilibili.com/video/{BV}")
    assert isinstance(opened, Result) and len(opened.images) == 1
    assert [p["file"] for p in rig.awake.outside.last_images] == [p["file"] for p in opened.images]
    assert all(p["url"].endswith(BV) for p in rig.awake.outside.last_images)
    kept = _tool(rig, "collect", why="故宫")
    assert kept.startswith("收进了收藏夹")
    add = next(e for e in rig.events(ev.COLLECT) if e.payload.get("op") == "add")
    assert add.payload["file"] == opened.images[0]["file"] and add.payload["file"] != older
    assert BV in add.payload["url"] and add.payload["title"]
    assert (rig.awake.images_dir / add.payload["file"]).is_file()  # 收的图存在身体的图片目录根下
    # 收藏不出身体：除了打开视频那一次，没再调外面的工具
    assert [e.payload.get("tool") for e in rig.events(ev.PLUGIN_IO) if e.payload.get("op") == "call"] == ["my_surf_open"]


def test_real_frames_reach_her_and_are_collected_as_those_seconds(awake_at, tmp_path):
    """细看交回的真画面直接给她看；收进收藏夹时说成那几秒的画面，不是进度预览。"""
    rig = awake_at("09:00", plugins=studio(tmp_path, FakeBili(shots=True)), images_dir=tmp_path / "images",
                   db=tmp_path / "e.db")
    rig.awake.boot()
    schemas = {s["function"]["name"]: s["function"] for s in rig.awake.toolbox.schemas()}
    assert "真画面" in schemas["studio_my_surf_look"]["description"]
    assert "真画面" in schemas["studio_my_surf_open"]["description"]
    _tool(rig, "studio_my_surf_open", url=BV)
    seen = _tool(rig, "studio_my_surf_look", at="0:05 1:05")
    assert isinstance(seen, Result) and seen.text.startswith("2 格真画面拼成一张") and len(seen.images) == 1
    assert (tmp_path / "images" / "seen" / seen.images[0]["file"]).is_file()
    assert [p["alt"] for p in rig.awake.outside.last_images] == ["0:05～1:05 那几秒的 2 格画面"]
    assert _tool(rig, "collect", why="鱼在转身").startswith("收进了收藏夹")
    add = next(e for e in rig.events(ev.COLLECT) if e.payload.get("op") == "add")
    assert add.payload["alt"] == "0:05～1:05 那几秒的 2 格画面" and add.payload["file"] == seen.images[0]["file"]
    assert (rig.awake.images_dir / add.payload["file"]).is_file()  # 收的图存在身体的图片目录根下
    _tool(rig, "studio_my_surf_look", at="0:20")
    assert [p["alt"] for p in rig.awake.outside.last_images] == ["0:20 那一秒的画面"]


def test_surf_goes_where_the_page_is(awake_at, tmp_path):
    """「逛」：打开按网址分到哪一家，点链接 / 往下读 / 看图在正看着的那一页上，看某一秒去最近打开的那个视频。
    分到哪一家是工作室里那份代码的事（plugins/run.py），身体只照做。"""
    from .outside import FISH

    rig = awake_at("09:00", plugins=studio(tmp_path, FakeBili(shots=True)), images_dir=tmp_path / "images",
                   db=tmp_path / "e.db")
    rig.awake.boot()
    names = {s["function"]["name"] for s in rig.awake.toolbox.schemas()}
    assert {"studio_my_surf_open", "studio_my_surf_search", "studio_my_surf_look", "studio_my_surf_listen"} <= names
    assert not [n for n in names if n.startswith(("bili_", "browser_", "surf_"))]
    assert _tool(rig, "studio_my_surf_more").startswith("studio_my_surf_more 没做成：还没在看哪一页")
    assert _tool(rig, "studio_my_surf_look", at="10") == "studio_my_surf_look 没做成：还没打开过视频"
    assert isinstance(_tool(rig, "studio_my_surf_open", url=BV), Result)
    assert "没有能点开的图" in _tool(rig, "studio_my_surf_look", n=1)
    assert _tool(rig, "studio_my_surf_open", url=FISH).startswith("网页：深海鱼为什么长得丑")
    asked = _tool(rig, "studio_my_surf_look", at="0:15")  # 转去看网页了，看某一秒还是刚才那个 B 站视频
    assert isinstance(asked, Result) and "0:15 的真画面" in asked.text
    assert rig.awake.outside.label_of("studio_my_surf_open") == "逛"


# ---- 动手 ----

WRITES = ("like", "comment", "reply", "subscribe", "unlike", "unsubscribe", "delete")
VIDEO = f"https://www.bilibili.com/zh-Hans/video/{BV}"


def done(result: dict) -> tuple[str, str]:
    """做成了：交回的一句话，和结构化结果里的链接。"""
    assert not result["is_error"], result["text"]
    return result["text"], (result["structured"] or {}).get("url", "")


def test_writes_carry_her_login_and_land_on_the_video_being_watched(tmp_path):
    fake = FakeBili()
    p = plugins(tmp_path, fake)
    for verb, args in (("like", {}), ("comment", {"text": "好看"}), ("subscribe", {})):
        r = p.call("bili", verb, args)
        assert r["is_error"] and "先打开一个 B 站视频" in r["text"], verb
    page(p.call("bili", "home", {}))
    r = p.call("bili", "like", {})
    assert r["is_error"] and "先打开一个 B 站视频" in r["text"]  # 首页上没有"这个视频"
    assert fake.posts == []

    page(p.call("bili", "follow", {"n": 1}))
    assert done(p.call("bili", "like", {})) == ("给《深海鱼》点了赞", VIDEO)
    text, url = done(p.call("bili", "comment", {"text": "  深海鱼好可爱  "}))
    assert "《深海鱼》" in text and "发送成功" in text and url == VIDEO + "#reply9001"
    text, url = done(p.call("bili", "subscribe", {}))
    assert "小绿" in text and url == "https://space.bilibili.com/4242"
    assert "取消" in done(p.call("bili", "unlike", {}))[0]
    assert "取消" in done(p.call("bili", "unsubscribe", {}))[0]
    csrf = {"csrf": "csrf-token"}
    assert fake.posts == [
        (LIKE, {"aid": "170001", "like": "1"} | csrf),
        (REPLY_ADD, {"type": "1", "oid": "170001", "message": "深海鱼好可爱", "plat": "1"} | csrf),
        (RELATION, {"fid": "4242", "act": "1", "re_src": "14"} | csrf),
        (LIKE, {"aid": "170001", "like": "2"} | csrf),
        (RELATION, {"fid": "4242", "act": "2", "re_src": "14"} | csrf),
    ]
    r = p.call("bili", "comment", {"text": "  "})
    assert r["is_error"] and len(fake.posts) == 5  # 没写字不发


def _picture(raw: bytes) -> dict:
    return {"data": base64.b64encode(raw).decode(), "type": ""}


@pytest.mark.parametrize("verb, message, count", [("comment", "", 1), ("comment", "看", 3), ("reply", "同意", 2)])
def test_pictures_are_uploaded_in_order_before_comment_or_reply(tmp_path, verb, message, count):
    fake = FakeBili()
    p = plugins(tmp_path, fake)
    page(p.call("bili", "open", {"url": BV}))
    files = [("picture.png", "image/png", _saved((3, 2), "PNG")),
             ("picture.jpg", "image/jpeg", _saved((4, 3), "JPEG")),
             ("picture.gif", "image/gif", _saved((5, 4), "GIF"))][:count]
    args = {"text": message, "pictures": [_picture(raw) for _, _, raw in files]}
    if verb == "reply":
        page(p.call("bili", "follow", {"n": 1}))
        args["n"] = 2
    text, url = done(p.call("bili", verb, args))
    assert f"带了 {count} 张图" in text and "发送成功" in text and url == VIDEO + "#reply9001"
    assert fake.posts[:-1] == [(UPLOAD, {"category": "daily", "biz": "new_dyn", "csrf": "csrf-token",
                                        "file_up": file}) for file in files]
    path, form = fake.posts[-1]
    assert path == REPLY_ADD and form["message"] == message
    assert json.loads(form["pictures"]) == [
        {"img_src": f"https://i0.hdslb.com/{i}", "img_width": 30, "img_height": 20, "img_size": 1.5}
        for i in range(1, count + 1)]
    if verb == "reply":
        assert form["root"] == form["parent"] == "778" and "老王" in text


def test_invalid_pictures_stop_before_any_request(tmp_path, monkeypatch):
    fake = FakeBili()
    p = plugins(tmp_path, fake)
    page(p.call("bili", "open", {"url": BV}))
    fake.requests.clear()
    raw = _saved((3, 2), "PNG")
    monkeypatch.setattr("plugins.bili.server.MAX_PICTURE_BYTES", len(raw))
    pic = _picture(raw)
    for pictures, why in [([pic] * 10, "最多带 9 张"), ([pic, _picture(b"text")], "不是能发的图"),
                          ([{"data": "!!!"}], "读不出来"), ([_picture(raw + b"x")], "太大")]:
        r = p.call("bili", "comment", {"text": "看", "pictures": pictures})
        assert r["is_error"] and why in r["text"]
    assert fake.requests == []


@pytest.mark.parametrize("answer, why", [
    ({"code": -400, "message": "格式不对"}, "格式不对"),
    ({"code": -412}, "风控"),
    ({"code": 0, "data": {"v_voucher": "验证"}}, "风控"),
    ({"code": 0, "data": {"image_url": "图", "image_width": True, "image_height": 1}}, "尺寸"),
    (None, "评论没发"),
])
def test_failed_upload_never_submits_comment(tmp_path, answer, why):
    fake = FakeBili(answers={UPLOAD: answer}, hang=(UPLOAD,) if answer is None else ())
    p = plugins(tmp_path, fake)
    page(p.call("bili", "open", {"url": BV}))
    r = p.call("bili", "comment", {"text": "看", "pictures": [_picture(b"GIF89a")] * 2})
    assert r["is_error"] and why in r["text"]
    assert [path for path, _ in fake.posts] == [UPLOAD]


def test_comments_are_numbered_and_reply_answers_that_one(tmp_path):
    fake = FakeBili()
    p = plugins(tmp_path, fake)
    page(p.call("bili", "open", {"url": BV}))
    r = p.call("bili", "reply", {"n": 1, "text": "同意"})
    assert r["is_error"] and "评论区" in r["text"]  # 回复照评论区里的编号：先打开评论区
    c = page(p.call("bili", "follow", {"n": 1}))
    assert c["text"] == "1. 路人（99 赞，3 条回复）：好丑但可爱\n2. 老王（5 赞，0 条回复）：第二"
    text, url = done(p.call("bili", "reply", {"n": 2, "text": "同意"}))
    assert "第 2 条" in text and "老王" in text and url == VIDEO + "#reply9001"
    assert fake.posts[-1] == (REPLY_ADD, {"type": "1", "oid": "170001", "message": "同意", "plat": "1",
                                          "root": "778", "parent": "778", "csrf": "csrf-token"})
    r = p.call("bili", "reply", {"n": 3, "text": "同意"})
    assert r["is_error"] and "第 3 条" in r["text"] and len(fake.posts) == 1
    done(p.call("bili", "like", {}))  # 评论区里点赞，点的是这个视频
    assert fake.posts[-1] == (LIKE, {"aid": "170001", "like": "1", "csrf": "csrf-token"})
    page(p.call("bili", "back", {}))
    r = p.call("bili", "reply", {"n": 1, "text": "同意"})
    assert r["is_error"] and "评论区" in r["text"]


def test_delete_goes_by_the_link_of_her_comment(tmp_path):
    fake = FakeBili()
    p = plugins(tmp_path, fake)
    url = VIDEO + "#reply9001"
    assert done(p.call("bili", "delete", {"url": url}))[1] == url  # 不用先打开那个视频
    assert fake.posts == [(REPLY_DEL, {"type": "1", "oid": "170001", "rpid": "9001", "csrf": "csrf-token"})]
    for bad in (VIDEO, f"https://example.test/video/{BV}#reply9001", "#reply9001"):
        r = p.call("bili", "delete", {"url": bad})
        assert r["is_error"] and "#reply" in r["text"], bad
    assert len(fake.posts) == 1


@pytest.mark.parametrize("answer, said", [
    ({"code": -101, "message": "账号未登录"}, "登录失效了，这次没做：要他重新扫码登录 B 站"),
    ({"code": -111, "message": "csrf 校验失败"}, "登录失效了，这次没做：要他重新扫码登录 B 站"),
    ({"code": -352, "message": "风控校验失败", "data": {"v_voucher": "voucher_abc"}}, "被 B 站风控拦了，这次没做"),
    ({"code": -412, "message": "请求被拦截"}, "被 B 站风控拦了，这次没做"),
    ({"code": 0, "message": "0", "data": {"v_voucher": "voucher_abc"}}, "被 B 站风控拦了，这次没做"),
    ({"code": 12015, "message": "需要输入验证码"}, "B 站说：12015 需要输入验证码"),  # 没碰到过的码照原话说
    ({"code": 0, "message": "0", "data": {"success_toast": "发送成功"}}, "不确定发出去没有，先看评论区"),
])
def test_write_refusals_say_what_to_do_next(tmp_path, answer, said):
    p = plugins(tmp_path, FakeBili(answers={REPLY_ADD: answer}))
    page(p.call("bili", "open", {"url": BV}))
    r = p.call("bili", "comment", {"text": "好看"})
    assert r["is_error"] and said in r["text"]
    assert bool((r["structured"] or {}).get("unsure")) == ("不确定" in said)  # 说成了却没给编号：说不准


def test_already_liked_or_following_counts_as_done(tmp_path):
    fake = FakeBili(answers={LIKE: {"code": 65006, "message": "已赞过"},
                             RELATION: {"code": 22014, "message": "已经关注用户，无法重复关注"}})
    p = plugins(tmp_path, fake)
    page(p.call("bili", "open", {"url": BV}))
    text, url = done(p.call("bili", "like", {}))
    assert "已经点过赞" in text and url == VIDEO
    text, url = done(p.call("bili", "subscribe", {}))
    assert "已经关注着" in text and url == "https://space.bilibili.com/4242"


def test_writes_are_not_sent_without_her_login(tmp_path):
    fake = FakeBili()
    p = plugins(tmp_path / "out", fake, logged_in=False)
    page(p.call("bili", "open", {"url": BV}))
    r = p.call("bili", "like", {})
    assert r["is_error"] and "没登录 B 站" in r["text"] and "扫码" in r["text"]
    assert fake.posts == []
    fake = FakeBili(expired=True)
    p = plugins(tmp_path / "lost", fake)
    page(p.call("bili", "open", {"url": BV}))
    r = p.call("bili", "comment", {"text": "好看"})
    assert r["is_error"] and "重新扫码登录" in r["text"]
    assert fake.posts == []


def test_a_write_with_no_answer_may_have_been_done(tmp_path):
    fake = FakeBili(hang=(REPLY_ADD,))
    p = plugins(tmp_path, fake)
    page(p.call("bili", "open", {"url": BV}))
    r = p.call("bili", "comment", {"text": "好看"})
    assert r["is_error"] and "可能做了也可能没做" in r["text"] and "先看一眼" in r["text"]
    assert r["structured"] == {"unsure": True}  # 身体那边照"可能做了"记（plugins/common.py 的 Unsure）
    assert len(fake.posts) == 1


def test_writes_are_declared_write_and_off_by_default(tmp_path):
    listing = plugins(tmp_path, FakeBili()).list_tools()
    tools = {t["name"]: t["meta"]["dfy"] for t in listing["bili"]["tools"]}
    assert {n for n, d in tools.items() if d["level"] == "write"} == set(WRITES)
    assert "不点赞" not in tools["home"]["describe"] and "不投币" in tools["home"]["describe"]
    declared, skipped = tools_from(listing)
    assert set(skipped) == {f"bili_{w}" for w in WRITES} and all("默认关闭" in why for why in skipped.values())
    assert {d.name for d in declared} == {n for n, d in tools.items() if d["level"] == "read"}


# ---- 扫码登录 ----

QR = "https://account.bilibili.com/h5/account-h5/auth/scan-web?qrcode_key=k"


class FakeLoginPage:
    """官方登录页：先出码，再按给定的顺序回轮询结果；登录成功后浏览器里有 cookie。"""

    def __init__(self, polls: list[int], cookies: dict[str, str] | None = None):
        self.polls = polls
        self.jar = cookies if cookies is not None else {"SESSDATA": "s", "bili_jct": "j", "DedeUserID": "1",
                                                        "buvid3": "B3"}
        self.forgotten = False

    def watch(self, seconds):
        yield "generate", {"code": 0, "data": {"url": QR, "qrcode_key": "k"}}
        for code in self.polls:
            yield "poll", {"code": 0, "data": {"code": code, "message": "不行" if code == 48007 else "",
                                               "refresh_token": "rt" if code == 0 else ""}}

    def cookies(self):
        return dict(self.jar)

    def forget(self):
        self.forgotten = True


def nav_transport() -> httpx.MockTransport:
    return httpx.MockTransport(lambda r: ok({"isLogin": "SESSDATA=s" in r.headers.get("Cookie", ""), "uname": "它"}))


def test_login_saves_credentials_and_leaves_the_browser_logged_out(tmp_path):
    shown, said = [], []
    file = tmp_path / "bili" / "cookies.json"
    page = FakeLoginPage([login.WAITING, login.SCANNED, login.SCANNED, 0])
    name = login.login(page, file, show=shown.append, say=said.append, transport=nav_transport())
    assert name == "它" and shown == [QR] and said == ["扫到了，在手机上点确认"]
    # refresh_token 不存：从来不用，存了会被当成 cookie 发给每个接口
    assert json.loads(file.read_text(encoding="utf-8")) == {"SESSDATA": "s", "bili_jct": "j", "DedeUserID": "1",
                                                           "buvid3": "B3"}
    assert file.parent.stat().st_mode & 0o777 == 0o700 and file.stat().st_mode & 0o777 == 0o600
    assert page.forgotten  # 逛网页那边不登录


def test_refused_login_is_told_and_saves_nothing(tmp_path):
    file = tmp_path / "bili" / "cookies.json"
    for polls, why in (([login.WAITING, login.EXPIRED], "过期"), ([login.SCANNED, 48007], "48007 不行"),
                       ([login.WAITING], "等太久")):
        page = FakeLoginPage(polls)
        try:
            login.login(page, file, show=lambda u: None, say=lambda s: None, transport=nav_transport())
        except login.LoginFailed as e:
            assert why in str(e)
        else:
            raise AssertionError("没登录上还说登录上了")
        assert page.forgotten and not file.exists()


def test_pasted_cookies_are_checked_before_they_are_kept(tmp_path):
    file = tmp_path / "bili" / "cookies.json"
    asked = []

    def ask(values):
        def f(name, secret):
            asked.append((name, secret))
            return values[name]
        return f

    good = {"SESSDATA": " s\n", "bili_jct": "j", "DedeUserID": "1", "buvid3": ""}
    assert login.paste(ask(good), file, transport=nav_transport()) == "它"
    assert asked == [("SESSDATA", True), ("bili_jct", True), ("DedeUserID", False), ("buvid3", False)]
    assert json.loads(file.read_text(encoding="utf-8")) == {"SESSDATA": "s", "bili_jct": "j", "DedeUserID": "1"}

    file.unlink()
    for values, why in ((good | {"SESSDATA": "expired"}, "没登录上"), (good | {"bili_jct": ""}, "少了：bili_jct"),
                        (good | {"DedeUserID": "DedeUserID 1"}, "抄错了"), (good | {"bili_jct": "值"}, "抄错了")):
        try:
            login.paste(ask(values), file, transport=nav_transport())
        except login.LoginFailed as e:
            assert why in str(e)
        else:
            raise AssertionError("凭证不对还存下了")
        assert not file.exists()


def test_old_refresh_token_is_never_sent_and_a_broken_cookie_file_is_told(tmp_path):
    fake = FakeBili()
    cookies = tmp_path / "bili" / "cookies.json"
    cookies.parent.mkdir()
    cookies.write_text(json.dumps({"SESSDATA": "s", "bili_jct": "j", "buvid3": "B3", "refresh_token": "rt"}))
    p = McpPlugins({"bili": build_server(Bili(fake.transport(), cookie_file=cookies))})
    page(p.call("bili", "home", {}))
    assert fake.requests and not any("refresh_token" in r.headers.get("Cookie", "") for r in fake.requests)
    cookies.write_text("{坏了")
    r = p.call("bili", "home", {})
    assert r["is_error"] and "凭证文件读不出来" in r["text"]


def test_a_lost_login_is_told_apart_from_never_logged_in(tmp_path, caplog):
    """没字幕时分三种说：登着（这个视频没有字幕）、凭证还在却掉了（要他重新扫码）、从没登过。"""
    lost = plugins(tmp_path / "lost", FakeBili(expired=True))
    assert "要他重新扫码登录" in page(lost.call("bili", "open", {"url": BV}))["text"]
    never = plugins(tmp_path / "never", FakeBili(), logged_in=False)
    assert "（没登录，看不到字幕）" in page(never.call("bili", "open", {"url": BV}))["text"]

    # 凭证文件没变，B 站却突然说没登录了：记一条 warning
    fake, now = FakeBili(), [1_700_000_000.0]
    cookies = tmp_path / "drop" / "cookies.json"
    save_cookies({"SESSDATA": "s", "bili_jct": "csrf-token", "buvid3": "B3"}, cookies)
    bili = Bili(fake.transport(), cookie_file=cookies, clock=lambda: now[0], cut=FakeCut())
    assert bili.login_state == "in" and bili.me == {"uname": "它", "level": 2, "mobile": True}
    fake.expired = True
    now[0] += api.LOGIN_RECHECK_SECONDS + 1
    assert bili.login_state == "lost" and "登录掉了" in caplog.text


def test_login_check_says_how_the_login_is_without_printing_secrets(tmp_path):
    cookies = tmp_path / "bili" / "cookies.json"
    secret = "abc123%2C1798761600%2Cdef456"  # 第二段是到期时间（2027-01-01 东京时间）
    save_cookies({"SESSDATA": secret, "bili_jct": "csrf-token", "DedeUserID": "1", "buvid3": "B3"}, cookies)
    said = []
    bili = Bili(FakeBili(refresh=True).transport(), cookie_file=cookies, cut=FakeCut())
    assert login.check(bili, BV, say=said.append) == 0
    text = "\n".join(said)
    assert "登着：它，等级 2，绑了手机" in text and "凭证到期：2027-01-01" in text and "要刷新" in text
    assert "字幕出得来" in text and "这条鱼在深海里" in text
    assert secret not in text and "abc123" not in text and "csrf-token" not in text
    said.clear()
    lost = Bili(FakeBili(expired=True).transport(), cookie_file=cookies, cut=FakeCut())
    assert login.check(lost, None, say=said.append) == 1 and "掉了" in said[0] and "重新扫码" in said[0]
    said.clear()
    never = Bili(FakeBili().transport(), cookie_file=tmp_path / "none.json", cut=FakeCut())
    assert login.check(never, None, say=said.append) == 1 and said == ["没登录：凭证文件里没有登录的凭证，要他扫码登录。"]


def test_login_state_is_rechecked_when_the_cookie_file_changes(tmp_path):
    """白天粘贴登录以后，不用等到第二天才看得到字幕（审查 B10）。"""
    fake = FakeBili()
    cookies = tmp_path / "bili" / "cookies.json"
    p = McpPlugins({"bili": build_server(Bili(fake.transport(), cookie_file=cookies))})
    assert "（没登录，看不到字幕）" in page(p.call("bili", "open", {"url": BV}))["text"]
    save_cookies({"SESSDATA": "s", "bili_jct": "csrf-token", "buvid3": "B3"}, cookies)
    assert "这条鱼在深海里" in page(p.call("bili", "open", {"url": BV}))["text"]


def test_rejected_signature_refetches_the_key_once(tmp_path):
    fake = FakeBili()
    rejected = []

    def handle(r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("/index/top/feed/rcmd") and not rejected:
            rejected.append(r)
            return ok(None, code=-403)
        return fake.handle(r)

    cookies = tmp_path / "bili" / "cookies.json"
    save_cookies({"SESSDATA": "s", "bili_jct": "csrf-token", "buvid3": "B3"}, cookies)
    p = McpPlugins({"bili": build_server(Bili(httpx.MockTransport(handle), cookie_file=cookies))})
    assert page(p.call("bili", "home", {}))["title"] == "B 站首页推荐"
    assert len(rejected) == 1 and sum(1 for r in fake.requests if r.url.path.endswith("/nav")) == 2


def test_a_failed_subtitle_still_opens_the_video(tmp_path):
    fake = FakeBili()

    def handle(r: httpx.Request) -> httpx.Response:
        if r.url.host == "aisubtitle.hdslb.com":
            return httpx.Response(503)
        return fake.handle(r)

    cookies = tmp_path / "bili" / "cookies.json"
    save_cookies({"SESSDATA": "s", "bili_jct": "csrf-token", "buvid3": "B3"}, cookies)
    p = McpPlugins({"bili": build_server(Bili(httpx.MockTransport(handle), cookie_file=cookies))})
    v = page(p.call("bili", "open", {"url": BV}))
    assert "简介：讲深海鱼" in v["text"] and "字幕没拿到" in v["text"]


def test_back_pages_are_capped(tmp_path, monkeypatch):
    from plugins.bili import server as bili_server

    monkeypatch.setattr(bili_server, "MAX_PAGES", 3)
    p = plugins(tmp_path, FakeBili())
    page(p.call("bili", "home", {}))
    page(p.call("bili", "follow", {"n": 1}))
    for _ in range(3):
        page(p.call("bili", "open", {"url": BV}))
    for _ in range(2):
        page(p.call("bili", "back", {}))
    r = p.call("bili", "back", {})
    assert r["is_error"] and "退到头" in r["text"]


# ---- 两次调用之间留着的状态（srv.kept）：每次调用起一个新进程，先装回上一次存下的，做完再存 ----

class Reborn:
    """每调一步都像换了一个进程：新建一个 server，装回上一步存下的状态（JSON 来回一遍），做完再存。"""

    def __init__(self, tmp_path, fake: FakeBili, cut: FakeCut | None = None, clock=time.time, logged_in: bool = True):
        self.fake, self.cut, self.clock = fake, cut or FakeCut(), clock
        self.cookies = tmp_path / "bili" / "cookies.json"
        if logged_in:  # 只存一次：凭证文件一变，登没登录就要重新问
            save_cookies({"SESSDATA": "s", "bili_jct": "csrf-token", "DedeUserID": "1", "buvid3": "B3"}, self.cookies)
        self.kept: str | None = None

    def server(self):
        srv = build_server(Bili(self.fake.transport(), cookie_file=self.cookies, cut=self.cut, clock=self.clock))
        if self.kept is not None:
            srv.kept.restore(json.loads(self.kept))
        return srv

    def call(self, tool: str, **args) -> dict:
        srv = self.server()
        out = McpPlugins({"bili": srv}).call("bili", tool, args)
        self.kept = json.dumps(srv.kept.snapshot(), ensure_ascii=False)
        return out


def _asked(fake: FakeBili, path: str) -> int:
    return sum(1 for r in fake.requests if r.url.path.endswith(path))


def test_kept_state_carries_the_pages_from_one_process_to_the_next(tmp_path):
    """走过的几页、读到第几段、链接和评论的编号都跟着状态走：换了进程，每一步交回的和一直开着的那个一样。"""
    steady_fake, reborn_fake = FakeBili(), FakeBili()
    steady, reborn = plugins(tmp_path / "a", steady_fake), Reborn(tmp_path / "b", reborn_fake)
    steps = [("home", {}), ("follow", {"n": 1}), ("more", {}), ("more", {}), ("follow", {"n": 1}),
             ("reply", {"n": 2, "text": "同意"}), ("back", {}), ("more", {}), ("back", {}),
             ("search", {"query": "深海鱼"}), ("follow", {"n": 1}), ("comment", {"text": "好看"}),
             ("back", {}), ("back", {}), ("back", {}), ("follow", {"n": 9})]
    for tool, args in steps:
        a, b = steady.call("bili", tool, args), reborn.call(tool, **args)
        assert (b["is_error"], b["text"], b["structured"]) == (a["is_error"], a["text"], a["structured"]), tool
    assert a["is_error"] and "没有第 9 个链接" in a["text"]
    assert reborn_fake.reports == steady_fake.reports and len(reborn_fake.reports) == 5  # 看到哪照样记进观看历史
    assert reborn_fake.posts == steady_fake.posts and [form.get("root") for _, form in reborn_fake.posts] == ["778", None]


def test_kept_state_keeps_the_video_and_its_streams(tmp_path):
    """最近打开的视频、它的两路流、进度预览在哪都跟着状态走：换了进程细看、听的还是它，流没过期不重新取。"""
    now = [1_800_000_000.0]
    fake, cut = FakeBili(shots=True, deadline=now[0] + 7200), FakeCut()
    rb = Reborn(tmp_path, fake, cut=cut, clock=lambda: now[0])
    r = rb.call("frame", at="10")
    assert r["is_error"] and "先打开一个视频" in r["text"]
    opened = rb.call("open", url=BV)
    assert len(opened["images"]) == 1 and len(page(opened)["text"]) > 0
    assert not rb.call("frame", at="10")["is_error"]
    heard = rb.call("listen", at="0:10-0:20")
    assert heard["structured"]["clip"] == {"title": "深海鱼", "url": f"https://www.bilibili.com/zh-Hans/video/{BV}",
                                           "start": 10, "end": 20}
    assert not rb.call("frame", at="20, 30")["is_error"]
    assert fake.playurls == 1 and [at for _, at in cut.shots] == [10, 20, 30]
    assert all("gen=1" in s["url"] for s, *_ in cut.shots + cut.sounds)
    # 再打开同一个视频：进度预览在哪记着，不再问一遍（大图的字节不存，重新下）
    again = rb.call("open", url=BV)
    assert again["structured"]["frames"] == opened["structured"]["frames"] and _asked(fake, "/x/player/videoshot") == 1
    assert json.loads(rb.kept)["bili"]["shot"]["plan"]["times"] == fake.times
    # 流地址到了它自己写的过期时间：下一个进程里照样重新取
    now[0] += 7200
    fake.deadline = now[0] + 7200
    assert not rb.call("frame", at="40")["is_error"]
    assert fake.playurls == 2 and "gen=2" in cut.shots[-1][0]["url"]


def test_kept_state_keeps_the_wbi_key_and_the_login(tmp_path):
    """签名口令、登没登录、首页翻到第几刷、没登录时要来的 buvid 都跟着状态走：换了进程不重新问 B 站。"""
    fake = FakeBili()
    rb = Reborn(tmp_path, fake)
    page(rb.call("home"))
    page(rb.call("home"))
    rcmd = [r for r in fake.requests if r.url.path.endswith("/index/top/feed/rcmd")]
    assert [parse_qs(r.url.query.decode())["fresh_idx"][0] for r in rcmd] == ["1", "2"]
    page(rb.call("search", query="深海鱼"))
    assert "这条鱼在深海里" in page(rb.call("follow", n=1))["text"]  # 登着才有字幕
    assert not rb.call("like")["is_error"]  # 动手也认得还登着
    assert _asked(fake, "/nav") == 1
    kept = json.loads(rb.kept)["bili"]
    assert kept["logged_in"] is True and kept["wbi"][1] == "ea1db124af3c7062474693fa704f4ff8"
    assert "SESSDATA" not in rb.kept and "csrf-token" not in rb.kept  # 凭证不进状态
    # 凭证文件变了（他重新登录）：下一个进程里照样重新问
    save_cookies({"SESSDATA": "s2", "bili_jct": "csrf-token", "buvid3": "B3"}, rb.cookies)
    page(rb.call("home"))
    assert _asked(fake, "/nav") == 2

    never = FakeBili()
    out = Reborn(tmp_path / "out", never, logged_in=False)
    page(out.call("search", query="深海鱼"))
    page(out.call("search", query="深海鱼"))
    assert _asked(never, "/getbuvid") == 1 and _asked(never, "/nav") == 1


@pytest.mark.parametrize("bad", [
    None, [], "乱写的", 3, {}, {"view": 1, "bili": []},
    {"view": {"pages": [{"title": 1}], "watching": {}},
     "bili": {"wbi": ["不是日期", "k"], "nav": "x", "me": 3, "fresh": -1, "buvid": 7,
              "shot": {"key": [BV, 1], "plan": {"times": "x"}},
              "streams": {"key": [BV, 1], "dash": {"video": {"url": "http://不是 https"}, "audio": None}}}},
    {"view": {"pages": "不是列表"}, "bili": {"wbi": ["2026-12-01"], "nav": [1, 2, 3], "shot": [], "streams": 5}},
])
def test_broken_kept_state_starts_over_instead_of_failing(tmp_path, bad):
    """存下的状态她改得到：看不懂就当成空的重新开始，不报错。"""
    fake = FakeBili()
    rb = Reborn(tmp_path, fake)
    rb.kept = json.dumps(bad, ensure_ascii=False)
    r = rb.call("back")
    assert r["is_error"] and "退到头" in r["text"]
    rb.kept = json.dumps(bad, ensure_ascii=False)
    r = rb.call("frame", at="10")
    assert r["is_error"] and "先打开一个视频" in r["text"]
    rb.kept = json.dumps(bad, ensure_ascii=False)
    page(rb.call("home"))
    assert "这条鱼在深海里" in page(rb.call("follow", n=1))["text"]
    assert not rb.call("frame", at="10")["is_error"]


def test_one_broken_page_drops_the_pages_but_not_the_key(tmp_path):
    """走过的几页有一处看不懂：页整份不要（缺一页回退就对不上）；B 站那边的口令、流照样留着。"""
    fake = FakeBili()
    rb = Reborn(tmp_path, fake)
    page(rb.call("open", url=BV))
    assert not rb.call("frame", at="10")["is_error"]
    kept = json.loads(rb.kept)
    kept["view"]["pages"][0]["part"] = 99
    rb.kept = json.dumps(kept, ensure_ascii=False)
    r = rb.call("more")
    assert r["is_error"] and "读到底" in r["text"]
    r = rb.call("frame", at="20")
    assert r["is_error"] and "先打开一个视频" in r["text"]
    page(rb.call("open", url=BV))
    assert not rb.call("frame", at="20")["is_error"]
    assert _asked(fake, "/nav") == 1 and fake.playurls == 1
