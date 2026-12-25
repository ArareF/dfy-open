"""刷视频的插件（bili、youtube）共用的几段：打开视频时的进度预览（大图怎么下、挑哪几格、拼成一张）、看懂"第几秒"、
细看时现截那几秒的真画面和一段声音（Cut、Ffmpeg、shots_board），把画面放进结果、交回当前这一页。
进度预览只在打开视频时用；她指定的秒一律现截真画面，不再对到最近的一格（11-20）。

只用 mcp、Pillow、标准库和 plugins.common（插件不依赖 dfy）。拼图的版式照身体的 dfy/glance.py，
她看到的分镜只有一种样子：下面几个 BOARD_* 和 dfy/config.py 的同名常量一样，tests/test_plugin_boundaries.py 对账。
"""

import base64
import contextvars
import io
import logging
import math
import re
import subprocess
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from typing import Any, Protocol

from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, ImageContent, TextContent
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

from plugins.common import remaining

log = logging.getLogger(__name__)

PREVIEW_BOARD_CELLS = 16  # 打开视频时沿时间线拼几格（先拍的数，量过再定）
FRAME_MAX_TIMES = 8  # frame 一次最多看几个时间点（现截几格）
# 打开视频时，这一步剩下的时间不到这么多秒就不再开新的预览下载，用已经下下来的格子拼：一张大图最长等 15 秒
# （两个插件的 TIMEOUT_SECONDS），再留 5 秒解码、拼图、把页推上去，简介和字幕不至于因为预览超时整页丢掉
PREVIEW_RESERVE_SECONDS = 20
NO_TIME = "这一步剩下的时间不够，没再下进度预览"
SAME_SHOT_DIFF = 8  # 两格缩成小灰度图后每个像素平均差不到这么多（0～255），算同一个镜头（先拍的数，量过再定）
_SMALL = (16, 9)  # 比两格像不像时缩成多大
# 进度预览的大图只认这几种（Image.open 按它钉住解码器）：B 站、油管给的地址都是 .jpg；WebP 也收（CDN 可能换格式），
# 真站上还没核对过
SHEET_FORMATS = ("JPEG", "WEBP")
# 大图的宽、高最多比"每行格数 × 每格宽、行数 × 每格高"大这么多倍，再大不解（防几 KB 的图声明上亿像素）
SHEET_SIZE_SLACK = 1.1
BOARD_MAX_PIXELS = 1_690_000  # 一张拼图最多多少像素，超了只缩格子里的画面（同 dfy/config.py 的 BOARD_MAX_PIXELS）
BOARD_JPEG_QUALITY = 85  # 拼图存 JPEG 的质量（同 dfy/config.py 的 BOARD_JPEG_QUALITY）
BOARD_GAP = 4  # 格子之间、四周留的缝，说明文字也往里缩这么多（同 dfy/config.py 的 BOARD_GAP）
BOARD_LABEL_HEIGHT = 24  # 每格上方说明条的高，不盖画面（同 dfy/config.py 的 BOARD_LABEL_HEIGHT）
BOARD_FONT_SIZE = 18  # 说明的字号，Pillow 自带的字体（同 dfy/config.py 的 BOARD_FONT_SIZE）
BOARD_ASPECT_RANGE = (1.0, 16 / 9)  # 列数让整张的宽高比尽量落在这一段（同 dfy/config.py 的 BOARD_ASPECT_RANGE）
BOARD_BACKGROUND = (24, 24, 24)  # 缝和说明条的底色（同 dfy/config.py 的 BOARD_BACKGROUND）
BOARD_TEXT_COLOR = (255, 255, 255)  # 说明的字色（同 dfy/config.py 的 BOARD_TEXT_COLOR）
_TIME = re.compile(r"(\d+):(\d{1,2})(?::(\d{1,2}))?")
# 现截（细看、听）：ffmpeg 直接读流地址，只取那一秒附近一小段（R2、R3 量过再定这几个数）
STREAM_HEIGHT = 480  # 细看取哪一路视频流：短边不超过这么多里最清楚的
SHOT_EDGE = 480  # 截下的一帧长边缩到这么大以内（拼图再按 BOARD_MAX_PIXELS 缩）
SHOT_SECONDS = 15  # 截一帧最多等多久（再截在这一步的总时限里）
SOUND_SECONDS = 40  # 截一段声音最多等多久
STREAM_IO_SECONDS = 10  # 读流时一次读写最多等多久（ffmpeg 的 -rw_timeout），连上了却不给数据就别干等
SHOTS_AT_ONCE = 4  # 细看几格同时截（11-20 真机：一格一格截，8 格要 24～36 秒，离一步的 45 秒太近；截一格多半在等网络）
FRESH_403_SECONDS = 3  # 油管刚给的流地址，头几秒有时回 403（11-20 真机：取完信息 0 秒拒、3 秒能）：隔这么久再试一次
FFMPEG_PROTOCOLS = "https,tls,tcp"  # ffmpeg 只许从 https 读：流地址是从平台拿来的，不让它读本地文件
SOUND_BITRATE = "24k"  # 截下的声音：16k 单声道 opus（耳朵那边还会再转一遍）
SOUND_RATE = 16000
SOUND_MIME = "audio/ogg"  # 截下的声音借 ImageContent 交回身体时写的格式
# listen 一次最多截多长（同 dfy/config.py 的 SURF_LISTEN_MAX_SECONDS，tests/test_plugin_boundaries.py 对账；R3 量过再定）
LISTEN_MAX_SECONDS = 300
_SPAN = re.compile(r"\s*(?:-|~|～|—|–|到)\s*")  # "1:30-2:00" 中间的那一截
_FFMPEG_NOISE = re.compile(r"^\[[^\]]*\]\s*")  # ffmpeg 报错前面的 [file @ 0x…]


def short_of_time() -> bool:
    """这一步剩下的时间不到 PREVIEW_RESERVE_SECONDS（不在时限里就不算）。"""
    try:
        return remaining(PREVIEW_RESERVE_SECONDS) < PREVIEW_RESERVE_SECONDS
    except ToolError:  # 时限已经到了
        return True


class Sheets:
    """一个视频的进度预览大图（一张大图排着好几格）：用到哪格才下它所在的那张。

    urls 是每张大图的地址；每张 per 格，每行 columns 格，每格 width×height；count 是一共几格（时间点数）。
    fetch(url) 下载一张，error 是这个插件的错误类型（原因原样交回身体）；size 给了就要求大图正好这么大（B 站），
    不给只要求这张里有时间点的格子都在图里（油管最后一张常常不满）。

    内存（11-10 复核）：解码后的大图很大（B 站一张 10×10 格、每格 480×270，约 39MB，一个视频十几张），
    不留整张，只留下载来的 JPEG 字节、和每格比像不像用的小灰度图；要画面时再解码，裁出要的格子就放掉，
    一次要的几格按大图归在一起，一张只解码一遍。
    """

    def __init__(self, urls: list[str], columns: int, width: int, height: int, per: int, count: int,
                 fetch: Callable[[str], bytes], error: type[Exception], size: tuple[int, int] | None = None):
        self._urls = urls
        self._columns, self._width, self._height, self._per, self._count = columns, width, height, per, count
        self._fetch = fetch
        self._error = error
        self._size = size
        self._jpegs: dict[int, bytes] = {}  # 下载下来、核对过的大图（第几张 → JPEG 字节）
        self._smalls: dict[int, Image.Image] = {}  # 这些大图里每格的小灰度图（第几格 → 小图）

    def small(self, index: int) -> Image.Image | None:
        """第 index 格比像不像用的小图；它所在的大图还没下载就是 None（换格时只在已下载的里挑）。"""
        return self._smalls.get(index)

    def cells(self, indices: Iterable[int]) -> dict[int, Image.Image]:
        """这几格的画面（第几格 → 图）。某张大图拿不到（429、超时、打不开）就跳过它的那几格；这一步剩下的时间不够
        （short_of_time）就不再下新的大图，已经下过的照用；一格都没拿到才报错，带上头一个原因。"""
        wanted: dict[int, list[int]] = {}
        for i in sorted(set(indices)):
            wanted.setdefault(i // self._per, []).append(i)
        out: dict[int, Image.Image] = {}
        why = ""
        for n, members in wanted.items():
            try:
                if n not in self._jpegs and short_of_time():
                    raise self._error(NO_TIME)
                sheet = self._sheet(n)
            except self._error as e:
                log.warning("进度预览第 %d 张大图没拿到，跳过它的 %d 格：%s", n + 1, len(members), e)
                why = why or str(e)
                continue
            for i in members:
                out[i] = self._crop(sheet, i)
        if wanted and not out:
            raise self._error(why)
        return out

    def _sheet(self, n: int) -> Image.Image:
        """第 n 张大图，解码成 RGB（调用方裁完就放掉）。头一次用时下载、核对尺寸，算好这张里每格的小图。"""
        if n >= len(self._urls):
            raise self._error("进度预览的尺寸对不上")
        data = self._jpegs.get(n)
        fresh = data is None
        if fresh:
            data = self._fetch(self._urls[n])
        first, end = n * self._per, min(self._count, (n + 1) * self._per)  # 这张里有时间点的格子
        try:
            # Pillow 打开 WebP 时就按文件头写的画布申请整块内存：打开之前先查（读不出画布多大的不打开）
            declared = _webp_size(data) if data[:4] == b"RIFF" else None
            if data[:4] == b"RIFF" and (declared is None or not self._not_too_big(*declared)):
                raise self._error("进度预览的尺寸对不上")
            image = Image.open(io.BytesIO(data), formats=SHEET_FORMATS)
            if self._size is not None:
                fits = image.size == self._size
            else:
                used = end - first
                fits = (image.width >= min(self._columns, used) * self._width
                        and image.height >= math.ceil(used / self._columns) * self._height)
            if not fits or not self._not_too_big(image.width, image.height):
                raise self._error("进度预览的尺寸对不上")  # 先看尺寸再解码：不对的不解
            image.load()
            image = image.convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError) as e:
            raise self._error("进度预览打不开") from e
        if fresh:
            self._jpegs[n] = data
            gray = image.convert("L")
            for i in range(first, end):
                self._smalls[i] = self._crop(gray, i).resize(_SMALL)
        return image

    def _crop(self, sheet: Image.Image, index: int) -> Image.Image:
        pos = index % self._per
        x, y = (pos % self._columns) * self._width, (pos // self._columns) * self._height
        return sheet.crop((x, y, x + self._width, y + self._height))

    def _not_too_big(self, width: int, height: int) -> bool:
        """大图不比排满一张（每行格数 × 每格宽、行数 × 每格高）大出 SHEET_SIZE_SLACK 倍。"""
        rows = math.ceil(self._per / self._columns)
        return (width <= self._columns * self._width * SHEET_SIZE_SLACK
                and height <= rows * self._height * SHEET_SIZE_SLACK)


_VP8_START = bytes((0x9D, 0x01, 0x2A))  # 有损 WebP 关键帧的起始码
_VP8L_SIGNATURE = 0x2F  # 无损 WebP 的签名字节


def _webp_size(data: bytes) -> tuple[int, int] | None:
    """WebP 文件头里写的画布多大（读法照 Pillow 13 的 WebPImagePlugin._get_size，不解码）；读不出是 None。"""
    if len(data) < 30 or data[8:12] != b"WEBP":
        return None
    chunk = data[12:16]
    if chunk == b"VP8 " and data[23:26] == _VP8_START:
        return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF
    if chunk == b"VP8X":
        return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    if chunk == b"VP8L" and data[20] == _VP8L_SIGNATURE:
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return None


def pick_previews(times: list[int], n: int = PREVIEW_BOARD_CELLS) -> list[int]:
    """打开视频时挑哪几格（时间点下标，按时间排）：沿时间线均匀取 min(n, 时间点数) 格，第 i 格取 (i + ½) / 格数 处、
    四舍五入到时间点，取得满、不重复。"""
    if not times:
        return []
    count = min(n, len(times))
    # 四舍五入用整数算：round() 是四舍六入五成双，正好落在一半时两格取到同一个（17 个时间点取 16 格只取到 9 格）
    return [((2 * i + 1) * (len(times) - 1) + count) // (2 * count) for i in range(count)]


def preview_board(times: list[int], sheets: Sheets) -> dict | None:
    """打开视频时的进度预览拼成一张。times 是每格对应的秒，sheets 是这个视频的大图。没有时间点就是 None。

    返回 {"cells": [{"at": 秒}], "jpeg": 拼图, "file": 内容的 sha256 + .jpg}。沿时间线取 PREVIEW_BOARD_CELLS 格，
    拿不到的跳过、一格都没拿到才报错（见 Sheets.cells）；相邻两格几乎一样就换格子（见 _apart）。
    """
    picked = pick_previews(times)
    if not picked:
        return None
    got = sheets.cells(picked)
    order = _apart(sorted(got), len(times), sheets.small)
    got |= sheets.cells(i for i in order if i not in got)  # 换上的格子在已经下载的大图里，不再下载
    jpeg = board([got[i] for i in order], [clock(times[i]) for i in order])
    return {"cells": [{"at": times[i]} for i in order], "jpeg": jpeg, "file": sha256(jpeg).hexdigest() + ".jpg"}


def _apart(chosen: list[int], total: int, small: Callable[[int], Image.Image | None]) -> list[int]:
    """相邻两格几乎一样（同一个镜头）：后面那格换成它前一格和后一格之间（最后一格就到视频末尾）、离它最近、
    和前后两格都不一样的格子；挑不到就不换。small(i) 是第 i 格比像不像用的小图，所在的大图没下载就是 None：
    只在已经下载的大图里换，不为这个多下载。chosen 里的格子都已经下载了。"""
    out = list(chosen)
    for k in range(1, len(out)):
        before, here = small(out[k - 1]), out[k]
        if _differ(before, small(here)):
            continue
        after = small(out[k + 1]) if k + 1 < len(out) else None
        end = out[k + 1] if k + 1 < len(out) else total
        near = sorted((j for j in range(out[k - 1] + 1, end) if j != here and small(j) is not None),
                      key=lambda j: (abs(j - here), -j))
        out[k] = next((j for j in near if _differ(before, small(j)) and (after is None or _differ(small(j), after))),
                      here)
    return out


def _differ(a: Image.Image, b: Image.Image) -> bool:
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0] >= SAME_SHOT_DIFF


def board(cells: list[Image.Image], labels: list[str], max_pixels: int = BOARD_MAX_PIXELS) -> bytes:
    """几格排成几行几列，每格上方一条写说明（不盖画面，字超出格宽就截掉）。交回 JPEG。

    版式照 dfy/glance.py 的 board：格子之间、四周留 BOARD_GAP 的缝；列数让整张的宽高比尽量落在 BOARD_ASPECT_RANGE；
    总像素超了只缩格子里的画面，说明条、缝和字不缩，整张正好不超。
    """
    columns, w, h = _layout(len(cells), max(c.width for c in cells), max(c.height for c in cells), max_pixels)
    rows = math.ceil(len(cells) / columns)
    gap, bar = BOARD_GAP, BOARD_LABEL_HEIGHT
    sheet = Image.new("RGB", (columns * w + (columns + 1) * gap, rows * (bar + h) + (rows + 1) * gap),
                      BOARD_BACKGROUND)
    font = ImageFont.load_default(size=BOARD_FONT_SIZE)
    for k, (cell, label) in enumerate(zip(cells, labels, strict=True)):
        row, col = divmod(k, columns)
        x, y = gap + col * (w + gap), gap + row * (bar + h + gap)
        strip = Image.new("RGB", (w, bar), BOARD_BACKGROUND)  # 先写在格宽的条上，字长了自然截掉，不压到隔壁
        ImageDraw.Draw(strip).text((gap, bar // 2), label, fill=BOARD_TEXT_COLOR, font=font, anchor="lm")
        sheet.paste(strip, (x, y))
        art = cell.convert("RGB")
        if art.size != (w, h):
            art = art.resize((w, h), Image.Resampling.LANCZOS)
        sheet.paste(art, (x, y + bar))
    buf = io.BytesIO()
    sheet.save(buf, format="JPEG", quality=BOARD_JPEG_QUALITY)
    return buf.getvalue()


def _layout(count: int, width: int, height: int, max_pixels: int) -> tuple[int, int, int]:
    """（列数，缩过的格宽，缩过的格高）：先按不缩时的大小挑列数，再按固定的说明条和缝算画面该缩多少。"""
    columns = _columns(count, width, height)
    rows = math.ceil(count / columns)
    s = _scale(columns * width, rows * height, (columns + 1) * BOARD_GAP,
               rows * BOARD_LABEL_HEIGHT + (rows + 1) * BOARD_GAP, max_pixels)
    return columns, max(1, int(width * s)), max(1, int(height * s))


def _columns(count: int, width: int, height: int) -> int:
    """得分是宽高比在 BOARD_ASPECT_RANGE 外的对数距离 + ½·log(格位数 / 格数)，取最小的，一样小取列少的。
    dfy/glance.py 挑列数在 _plan 里，复核后得分多了一项缩放比例（log(各种排法里最大的缩放比例 / 这种排法的)）；
    格子一样大时（这里总是）两边挑的列数一样，量过 108 种排法。"""
    low, high = BOARD_ASPECT_RANGE
    best = (math.inf, 1)
    for columns in range(1, count + 1):
        rows = math.ceil(count / columns)
        aspect = columns * (width + BOARD_GAP) / (rows * (height + BOARD_LABEL_HEIGHT + BOARD_GAP))
        score = max(0.0, math.log(low / aspect), math.log(aspect / high)) + math.log(rows * columns / count) / 2
        if score < best[0]:
            best = (score, columns)
    return best[1]


def _scale(art_w: int, art_h: int, fixed_w: int, fixed_h: int, max_pixels: int) -> float:
    """(art_w·s + fixed_w)(art_h·s + fixed_h) ≤ max_pixels 的最大 s，不超过 1（解二次方程；dfy/glance.py 的 _layout
    要顾及大小不一的格子和说明条的最窄宽度，改成了二分着找）。"""
    if (art_w + fixed_w) * (art_h + fixed_h) <= max_pixels:
        return 1.0
    a, b, c = art_w * art_h, art_w * fixed_h + art_h * fixed_w, fixed_w * fixed_h - max_pixels
    return (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a) * (1 - 1e-9)  # 留一点余量，浮点误差不让它刚好超


# ---- 现截：那几秒的真画面、一段声音 ----

class CutError(RuntimeError):
    """这一下没截成（流读不到、超时、ffmpeg 报错、截到的是空的）。原因原样交回。"""


class Cut(Protocol):
    """从一路流里截东西。stream 是 {"url": https 地址, "headers": 读它要带的请求头}。真的是下面的 Ffmpeg，测试里换成假的。"""

    def shot(self, stream: dict, at: int) -> bytes:
        """第 at 秒的一帧，JPEG。"""

    def sound(self, stream: dict, start: int, length: int) -> bytes:
        """从第 start 秒起 length 秒的声音，ogg（opus）。"""


class Ffmpeg:
    """真的截：ffmpeg 直接读流地址，-ss 放在 -i 前面，只按字节范围取那一秒附近一小段，不落盘
    （和 yt-dlp 的 download_ranges 底下的做法一样）。只许从 protocols 读（默认只有 https）；
    每次的时限截在这一步的总时限里（common.remaining）。"""

    def __init__(self, protocols: str = FFMPEG_PROTOCOLS, binary: str = "ffmpeg"):
        self._protocols = protocols
        self._binary = binary

    def shot(self, stream: dict, at: int) -> bytes:
        scale = f"scale='min({SHOT_EDGE},iw)':'min({SHOT_EDGE},ih)':force_original_aspect_ratio=decrease,format=yuvj420p"
        out = self._run(stream, at, ["-frames:v", "1", "-an", "-vf", scale, "-c:v", "mjpeg", "-q:v", "3",
                                     "-f", "image2pipe", "pipe:1"], SHOT_SECONDS, "画面")
        if not out:
            raise CutError(f"第 {clock(at)} 没截到画面（可能已经过了视频的结尾）")
        return out

    def sound(self, stream: dict, start: int, length: int) -> bytes:
        out = self._run(stream, start, ["-t", str(length), "-vn", "-ac", "1", "-ar", str(SOUND_RATE),
                                        "-c:a", "libopus", "-b:a", SOUND_BITRATE, "-f", "ogg", "pipe:1"],
                        SOUND_SECONDS, "声音")
        if not out:
            raise CutError(f"从 {clock(start)} 起没截到声音")
        return out

    def _run(self, stream: dict, at: int, output: list[str], cap: float, what: str) -> bytes:
        try:
            seconds = remaining(cap)
        except ToolError as e:
            raise CutError(str(e)) from e
        headers = "".join(f"{k}: {v}\r\n" for k, v in (stream.get("headers") or {}).items())
        args = [self._binary, "-v", "error", "-nostdin", "-threads", "1",
                "-protocol_whitelist", self._protocols, "-rw_timeout", str(STREAM_IO_SECONDS * 1_000_000),
                *(["-headers", headers] if headers else []), "-ss", str(max(0, int(at))), "-i", str(stream["url"]),
                *output]
        for tried in range(2):
            try:
                done = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=seconds)
            except FileNotFoundError as e:
                raise CutError("这里没有 ffmpeg，截不了") from e
            except subprocess.TimeoutExpired as e:
                raise CutError(f"截{what}超时了（等了 {seconds:.0f} 秒）") from e
            except OSError as e:
                raise CutError(f"截{what}没成：{type(e).__name__}") from e
            refused = done.returncode != 0 and b"403" in done.stderr
            if not refused or tried:
                break
            try:  # 刚给的地址被拒：时限还够就隔一会儿再试一次（只这一次）
                if remaining(cap) <= FRESH_403_SECONDS + 1:
                    break
                time.sleep(FRESH_403_SECONDS)
                seconds = remaining(cap)
            except ToolError:
                break
        if done.returncode != 0:
            lines = [_FFMPEG_NOISE.sub("", x).strip() for x in done.stderr.decode("utf-8", "replace").splitlines()]
            first = next((x for x in lines if x), "")
            raise CutError(f"截{what}没成" + (f"：ffmpeg 说 {first[:200]}" if first else ""))
        return done.stdout


def shots_board(cut: Cut, stream: dict, times: list[int], length: int, error: type[Exception]) -> dict:
    """她要的这几秒的真画面拼成一张（版式照进度预览的 board）。同一秒只截一次，按时间排；超过视频长度的不截，
    记进 missed（length 为 0 是不知道多长，都截）；哪一秒没截成照实记进 failed；一格都没截成才报错（error，带头一个原因）。

    返回 {"cells": [{"at": 秒}], "jpeg", "file": 内容的 sha256 + .jpg, "real": True, "length",
    "missed": [超过长度的秒], "failed": [{"at", "why"}]}。"""
    wanted = sorted(set(times))
    missed = [t for t in wanted if length and t > length]
    got: list[tuple[int, Image.Image]] = []
    failed: list[dict] = []

    def one(t: int) -> tuple[int, Image.Image | None, str]:
        try:
            image = Image.open(io.BytesIO(cut.shot(stream, t)), formats=("JPEG",))
            image.load()
            return t, image.convert("RGB"), ""
        except CutError as e:
            return t, None, str(e)
        except (OSError, ValueError, Image.DecompressionBombError):
            return t, None, "截下来的画面打不开"

    todo = [t for t in wanted if t not in missed]
    # 几格同时截；每一格带上这一步的上下文（时限在里面，新线程不会自己带过去）：在这里、开线程之前一格复制一份
    # （在线程里复制拿到的是线程自己那份空的；同一份上下文也不能在几个线程里同时用）。结果照时间先后收
    jobs = [(contextvars.copy_context(), t) for t in todo]
    with ThreadPoolExecutor(max_workers=max(1, min(SHOTS_AT_ONCE, len(todo)))) as pool:
        done = list(pool.map(lambda job: job[0].run(one, job[1]), jobs))
    for t, image, why in done:
        if image is not None:
            got.append((t, image))
        else:
            failed.append({"at": t, "why": why})
    if not got:
        if failed:
            raise error(failed[0]["why"])
        raise error(f"要看的时间都超过了视频长度（共 {clock(length)}）")
    jpeg = board([image for _, image in got], [clock(t) for t, _ in got])
    return {"cells": [{"at": t} for t, _ in got], "jpeg": jpeg, "file": sha256(jpeg).hexdigest() + ".jpg",
            "real": True, "length": length, "missed": missed, "failed": failed}


def shots_line(got: dict) -> str:
    """细看交回时的那一句：截到了哪几秒，哪几秒没截、为什么。"""
    cells = got["cells"]
    if len(cells) == 1:
        out = f"{clock(cells[0]['at'])} 的真画面，上方写着第几秒。"
    else:
        out = (f"{len(cells)} 格真画面拼成一张，按时间排，每格上方写着第几秒："
               f"{'、'.join(clock(c['at']) for c in cells)}。这是那几秒的画面，不是看完这几段。")
    if got.get("missed"):
        out += f"{'、'.join(clock(t) for t in got['missed'])} 超过了视频长度（共 {clock(got['length'])}），没截。"
    for f in got.get("failed") or ():
        out += f"{clock(f['at'])} 没截成：{f['why']}。"
    return out


def parse_span(text: str, length: int) -> tuple[int, int]:
    """听哪一段："1:30-2:00"（也认 90-120、1:30～2:00、1:30到2:00）→（开始的秒，结束的秒）。
    结束超过视频长度的截到结尾（length 为 0 是不知道多长，照写的算）；写法不对、开始就过了结尾、
    一次超过 LISTEN_MAX_SECONDS 的，照实说。"""
    text = text.strip()
    if not text:
        raise ToolError("要写听哪一段，比如 1:30-2:00")
    parts = _SPAN.split(text)
    if len(parts) != 2 or not all(parts):
        raise ToolError(f"要写从哪到哪，比如 1:30-2:00：{text[:40]}")
    start, end = (_one_time(p) for p in parts)
    if end <= start:
        raise ToolError("结束要比开始晚")
    if length and start >= length:
        raise ToolError(f"开始的时间超过了视频长度（共 {clock(length)}）")
    end = min(end, length) if length else end
    if end - start > LISTEN_MAX_SECONDS:
        raise ToolError(f"一次最多听 {LISTEN_MAX_SECONDS // 60} 分钟，长的分几段听")
    return start, end


def sound_result(data: bytes, clip: dict) -> CallToolResult:
    """截下的一段声音交回身体：字节借 ImageContent 带着（和工作室 get_file 同一个办法：不进事件表，回放有占位），
    截的是哪一段放在结构化结果的 clip 里（{"title", "url", "start", "end"}）。"""
    text = f"截了《{clip['title']}》{clock(clip['start'])}～{clock(clip['end'])} 的声音，交给耳朵听。"
    return CallToolResult(content=[TextContent(type="text", text=text),
                                   ImageContent(type="image", data=base64.b64encode(data).decode("ascii"),
                                                mime_type=SOUND_MIME)],
                          structured_content={"clip": clip})


def pictures(structured: dict[str, Any], got: dict, text: str) -> CallToolResult:
    """拼图的字节放在 MCP 的图片内容里（只有这一张），文件名（内容的 sha256）放在结构化结果里。"""
    content: list[Any] = [TextContent(type="text", text=text),
                          ImageContent(type="image", data=base64.b64encode(got["jpeg"]).decode("ascii"),
                                       mime_type="image/jpeg")]
    return CallToolResult(content=content, structured_content=structured)


def spec(got: dict) -> dict:
    """结构化结果 frames 里的那一项：拼图的文件名和类型，cells 是每格第几秒（按时间排；进度预览的是大约第几秒）。
    real：这是现截的真画面（shots_board），不是进度预览。"""
    return ({"file": got["file"], "type": "image/jpeg", "cells": [{"at": c["at"]} for c in got["cells"]]}
            | ({"real": True} if got.get("real") else {}))


def preview_note(got: dict | None, text: str = "字幕全文", why: str | None = None) -> str:
    """打开视频时说进度预览是什么。got 是 None：why 是没拿到的原因；没有原因就是这个视频没有预览。"""
    if got is None:
        missing = f"（进度预览没拿到：{why}）" if why else "（这个视频没有进度预览画面）"
        return f"{missing}下面是{text}，不是把视频看完。"
    cells = got["cells"]
    if len(cells) == 1:
        what, kind = f"只有一格，上方写着大约第几秒（大约 {clock(cells[0]['at'])}）", "一张进度预览"
    else:
        what = (f"{len(cells)} 格拼成一张，按时间排，每格上方写着大约第几秒"
                f"（大约 {clock(cells[0]['at'])}～{clock(cells[-1]['at'])}）")
        kind = "一张进度预览拼图"
    return (f"进度预览（粗画面）：{what}。这是{text}和{kind}，不是把视频看完。"
            f"想看某几秒的真画面，填秒数再看，一次最多 {FRAME_MAX_TIMES} 个。")


def parse_times(text: str) -> list[int]:
    parts = [p for p in re.split(r"[\s,，、]+", text.strip()) if p]
    if not parts:
        raise ToolError("要说看第几秒")
    if len(parts) > FRAME_MAX_TIMES:
        raise ToolError(f"一次最多看 {FRAME_MAX_TIMES} 个时间点")
    return [_one_time(p) for p in parts]


def _one_time(text: str) -> int:
    if re.fullmatch(r"\d+", text):
        return int(text)
    m = _TIME.fullmatch(text)
    if m is None:
        raise ToolError(f"时间看不懂：{text}")
    if m.group(3) is None:
        return int(m.group(1)) * 60 + int(m.group(2))
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def clock(seconds: int) -> str:
    h, rest = divmod(max(0, int(seconds)), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def show(p: dict[str, Any]) -> dict[str, Any]:
    return {"page": {
        "title": p["title"], "url": p["url"], "kind": p["kind"],
        "text": p["parts"][p["part"]], "part": p["part"] + 1, "parts": len(p["parts"]),
        "links": [{"n": i, "text": link["text"]} for i, link in enumerate(p["links"], 1)],
        "images": [],
    }}
