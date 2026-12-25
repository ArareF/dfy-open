"""分镜：从一串画面里挑出不同的几张，拼成一张，每格上方一条写说明。不碰状态。

动图、视频（看消息、网页上点开的、插件交回的）都用这里拼（客户端的画面它自己拼好送来，不在这里拼）；插件不依赖 dfy，进度预览在 plugins/video.py 另拼。
动图里的时刻一律用整数毫秒。

挑帧：
- thumb(img) -> Image：比画面用的 RGB 小图（GLANCE_THUMB_EDGE 见方）。先缩小再统一成 RGB，带透明的缩完再垫 BOARD_TRANSPARENT_FILL，
  大帧不在原尺寸上垫。
- diff(a, b) -> float：两张小图差多少，0～1。小图每边分 GLANCE_DIFF_BLOCKS 块，每块算平均差（三个通道一起，/255），取变得最多的那块：
  眨眼、换字幕这种小地方变了也够得着门槛；红 (255,0,0) 和绿 (0,130,0) 亮度一样也分得出。
- pick(smalls, n, times=None, *, uniform=None, new_min=None) -> list[int]：挑中的下标，升序、不重复。
  - smalls 是同一段里每帧的 thumb；times 是每帧的起始时刻（任意单位、严格递增，动图用整数毫秒），不给就按下标算。
  - 先切静止段：一帧和它所在段的头一帧差不超过 GLANCE_SAME_MAX 就算同一个画面，挨着的算一段，每段最多挑一格。
    只合并时间上挨着的：中间隔着别的画面，同样的画面可以再出现（眨眼、闪烁、来回抖的节奏和结束状态留得下）。
  - 帧数比 n 多：头一帧；尾一帧；再按时间均匀取，连头尾共 uniform 个时刻（默认 ANIMATION_UNIFORM_FRAMES，不超过 n）——
    时刻落在哪一帧的时段里就取哪一帧，那一段挑过了就跳过；之后每次补"和已挑的里最近那张差得最多"的一帧（挑过的段不再挑），
    直到够 n 张，或者再没有差不小于 new_min（默认 ANIMATION_NEW_MIN）的帧。补挑时离已挑的那几帧时间上不到
    整段 ÷ (n × ANIMATION_PICK_SPACING) 的，差按距离打折再比（镜头、东西一直在动时相邻帧张张都算新，不打折会连着挑几张
    只差零点几秒的；11-10 拿真动图量的）；够不够新照旧按没打折的差算。最后尾帧和它前面最近一个挑中的是同一个画面就不留。
  - 帧数不超过 n：每段挑头一帧（尾帧自成一段才留下，和上一条一致）。
  - n < 1 或没有帧时返回空；n = 1 只要头一帧。
- at_label(ms) -> str：整数毫秒写成 "1.25s"（四舍五入到百分之一秒），动图分镜的说明用。

拼图：
- board(cells, labels, max_pixels=None, *, groups=None) -> Image：拼成一张 RGB 图。
  - cells 可以是 Image.open 出来还没解码的图：要缩小的 JPEG 先 draft 到不小于目标尺寸再解码（draft 会改那张图的 size，
    拼完别再拿它当原图用；render 里用完就关）。
  - 每格先缩、再垫成 RGB，贴在格位左上角，没盖到的地方是底色；格子之间、四周留 BOARD_GAP 的缝；
    每格上方一条 BOARD_LABEL_HEIGHT 高的说明条（不盖画面）。格位宽至少是最长那条说明的宽加两倍缝，字不会被截，不够宽就在格子右边补底色。
  - labels 和 cells 一样多，只能是可打印的 ASCII（Pillow 自带的字体没有中文），否则 ValueError。
  - groups 不给：所有格位一样大（最大那格的宽和高）。给了：和 cells 一样长，写每格属于哪一组，同一组的格子要挨着排（否则 ValueError）；
    每组从新的一行开始，每一行的格位按这一行最大的格子定，大小差很多的裁图不会被别组最大的那张拖着一起缩。
  - 总像素超过 max_pixels（默认 BOARD_MAX_PIXELS）时，所有画面按同一个比例缩，缝、说明条和说明要的最小格宽不缩，
    整张不超上限、尽量贴着上限；不放大。缩到哪个比例是在实际的整数尺寸上二分找的。
    max_pixels 小到连缝和说明条都装不下、或者要缩到有格子不到 1 像素时，ValueError，不出 1 像素的格子。
  - 列数：试遍 1～最大那组的格数，按缩完以后整张的宽高比打分，挑得分最小的，一样小取列少的。
    得分 = 宽高比在 BOARD_ASPECT_RANGE 这一段外的对数距离（在段内记 0）+ ½·log(格位数 / 格数)（空格位越多越亏）
    + log(各种排法里最大的缩放比例 / 这种排法的缩放比例)（画面缩得越多越亏，11-10 窥屏复核后加的：分组时每组另起一行，
    4+4 两组排 3 列空出一大块、画面只占 51%，排 2 列占 77%）。不分组、格子一样大时这一项几乎跟着空格位走，动图分镜的列数没变。
- encode(img, ext) -> bytes：按后缀编码（jpg 转 RGB、用 BOARD_JPEG_QUALITY），save 和看图时直接交给模型的都用它。

命名和存盘（回放要稳）：
- derived_name(kind, inputs, ext="jpg") -> str：64 位十六进制 + "." + ext。按输入命名，拼出来的字节不影响文件名：
  sha256(json.dumps({"kind", "layout": BOARD_LAYOUT_VERSION, "look": 影响画面的版式常量的值, "inputs"},
  sort_keys, ensure_ascii=True, 分隔符固定, 不收 NaN))。版式常量（缝、说明条、字号、颜色、宽高比范围、JPEG 质量、比画面的小图尺寸、
  块数、"同一个画面"的门槛，见 _LOOK）的值自动算进去，BOARD_LAYOUT_VERSION 只在画法代码改了时加一。
  inputs 要能转成 JSON，里面字典的键一律要是 str（不是就 TypeError：json 会把 1 和 "1" 写成同一个键）。
- render(kind, inputs, labels, load_cells, root, *, max_pixels=None, groups=None, ext="jpg", write=True) -> {"file", "type"}：
  拼一张存进 root。名字按 kind + inputs + labels + max_pixels（没给就是 BOARD_MAX_PIXELS 的值）+ groups + 版式常量算。
  inputs 只放原图文件名、挑帧用的参数这类不用解码就知道的东西，不放挑帧结果。
  文件已经在（是文件、大小 > 0）就直接返回，不调 load_cells、不解码；不在才调 load_cells() 拿格子图、拼、存，用完把它们关掉。
  write=False（回放用：回放不能往线上数据目录写图）只算名字，不写盘、也不调 load_cells。
  返回值不带字节数：分镜重画后字节数会变，记进事件会让回放分叉。
- save(img, name, root) -> {"file", "type"}：按文件名的后缀存（encode），先写 .partial（文件名带进程号和线程号，
  两个线程同时存同一个名字不互相踩）再换名；文件已经在（是文件、大小 > 0）就不重写。同样不返回字节数。

"""

import bisect
import hashlib
import io
import json
import logging
import math
import re
import stat
from collections.abc import Callable, Sequence
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from . import config
from .files import atomic_write

_MIME = {ext: mime for mime, ext in config.IMAGE_TYPES.items()}
_NAME = re.compile(r"[0-9a-f]{64}\.(" + "|".join(_MIME) + ")")  # 同 tools/external.py 的 _FILE
_RESIZABLE = ("L", "RGB", "RGBA", "LA")  # 能直接缩的模式；调色板图缩放只能取最近的点，先展开
_SCALE_STEPS = 50  # 二分找缩放比例的步数（2^-50，比一个像素细得多）
# 影响画面的版式常量，值自动算进分镜的文件名（改了值就换名字，不用加 BOARD_LAYOUT_VERSION）；
# 打不开的原图换成的占位格多大、写什么也算（以前窥屏的焦点图用；留着是为了已有分镜的名字不变）
_LOOK = ("BOARD_GAP", "BOARD_LABEL_HEIGHT", "BOARD_FONT_SIZE", "BOARD_ASPECT_RANGE", "BOARD_BACKGROUND",
         "BOARD_TEXT_COLOR", "BOARD_TRANSPARENT_FILL", "BOARD_JPEG_QUALITY",
         "GLANCE_THUMB_EDGE", "GLANCE_DIFF_BLOCKS", "GLANCE_SAME_MAX", "PEEK_MISSING_CELL", "PEEK_MISSING_TEXT")
log = logging.getLogger(__name__)


def _flat(img: Image.Image) -> Image.Image:
    """统一成 RGB；带透明的垫在 BOARD_TRANSPARENT_FILL 上（直接转会变成透明处原来存的颜色，常常是黑的）。"""
    if not img.has_transparency_data:
        return img.convert("RGB")
    rgba = img.convert("RGBA")
    base = Image.new("RGB", rgba.size, config.BOARD_TRANSPARENT_FILL)
    base.paste(rgba, mask=rgba.getchannel("A"))
    return base


def _shrink(img: Image.Image, size: tuple[int, int], resample: Image.Resampling, *, draft: bool = False) -> Image.Image:
    """缩到 size 再统一成 RGB：先缩后垫，带透明的大图不在原尺寸上垫（缩带透明的图 Pillow 按预乘透明度算，垫出来一样）。
    draft：还没解码的 JPEG 先按 1/2、1/4、1/8 解到不小于 size（会改 img 的 size），别的格式、已经解码的什么也不做。"""
    if img.size != size:
        if draft:
            img.draft(None, size)
        if img.mode not in _RESIZABLE or "transparency" in img.info:
            img = img.convert("RGBA" if img.has_transparency_data else "RGB")
        img = img.resize(size, resample)
    return _flat(img)


def thumb(img: Image.Image) -> Image.Image:
    edge = config.GLANCE_THUMB_EDGE
    return _shrink(img, (edge, edge), Image.Resampling.BOX)


def diff(a: Image.Image, b: Image.Image) -> float:
    edge, blocks = a.width, config.GLANCE_DIFF_BLOCKS
    # RGB 的字节是 r g b r g b……，当成 3 倍宽的单通道图，按块求平均正好是这一块三个通道一起的平均
    flat = Image.frombytes("L", (3 * edge, a.height), ImageChops.difference(a, b).tobytes())
    return flat.convert("F").resize((blocks, blocks), Image.Resampling.BOX).getextrema()[1] / 255


def _check_times(times: Sequence[float]) -> None:
    for a, b in pairwise(times):
        if not a < b:
            raise ValueError(f"times 要严格递增：{a!r} 之后是 {b!r}")


def pick(smalls: Sequence[Image.Image], n: int, times: Sequence[float] | None = None, *,
         uniform: int | None = None, new_min: float | None = None) -> list[int]:
    count = len(smalls)
    if times is None:
        times = range(count)
    elif len(times) != count:
        raise ValueError(f"times 有 {len(times)} 个，帧有 {count} 个")
    else:
        _check_times(times)
    if count == 0 or n < 1:
        return []
    uniform = config.ANIMATION_UNIFORM_FRAMES if uniform is None else uniform
    new_min = config.ANIMATION_NEW_MIN if new_min is None else new_min
    same = config.GLANCE_SAME_MAX
    starts = [0]  # 每个静止段的头一帧
    run = [0] * count  # 每帧属于第几段
    for i in range(1, count):
        if diff(smalls[starts[-1]], smalls[i]) > same:
            starts.append(i)
        run[i] = len(starts) - 1
    if count <= n:
        return starts
    ends = starts[1:] + [count]
    nearest = [math.inf] * count  # 每帧和已挑的里最近那张差多少；-inf 是它那一段挑过了，不再挑
    gap = [math.inf] * count  # 每帧离已挑的里时间上最近那张多远
    spacing = (times[-1] - times[0]) / (n * config.ANIMATION_PICK_SPACING)  # 补挑时离已挑的比这近就打折
    chosen = []

    def take(i: int) -> None:
        if nearest[i] == -math.inf:
            return
        chosen.append(i)
        r = run[i]
        for j in range(starts[r], ends[r]):
            nearest[j] = -math.inf
        for j in range(count):
            gap[j] = min(gap[j], abs(times[j] - times[i]))
            if nearest[j] != -math.inf:
                nearest[j] = min(nearest[j], diff(smalls[i], smalls[j]))

    def score(j: int) -> float:  # 补挑的分：新画面的差，离已挑的太近按距离打折（连续在动时相邻帧张张都"新"）
        return nearest[j] * min(1.0, gap[j] / spacing) if spacing > 0 else nearest[j]

    take(0)
    if n >= 2:
        take(count - 1)
        spots = max(2, min(uniform, n))
        start, end = times[0], times[-1]
        for k in range(1, spots - 1):  # 目标时刻不早于头一帧（times 严格递增已核对），下标不会是 -1
            take(bisect.bisect_right(times, start + (end - start) * k / (spots - 1)) - 1)
    while len(chosen) < n:
        fresh = [j for j in range(count) if nearest[j] >= new_min]  # 够不够新照旧按没打折的差算
        if not fresh:
            break
        take(max(fresh, key=score))  # 一样大取靠前的
    chosen.sort()
    if len(chosen) >= 2 and chosen[-1] == count - 1 and diff(smalls[chosen[-2]], smalls[-1]) <= same:
        chosen.pop()  # 尾帧和它前面最近一个挑中的是同一个画面
    return chosen


def at_label(ms: int) -> str:
    if isinstance(ms, bool) or not isinstance(ms, int):
        raise TypeError(f"时刻要是整数毫秒：{ms!r}")
    if ms < 0:
        raise ValueError(f"时刻不能是负的：{ms}")
    centis = (ms + 5) // 10
    return f"{centis // 100}.{centis % 100:02d}s"


def _check_labels(labels: Sequence[str]) -> None:
    for label in labels:
        if not (label.isascii() and label.isprintable()):
            raise ValueError(f"说明只能写可打印的 ASCII：{label!r}")


def _blocks(groups: Sequence | None, count: int) -> list[list[int]]:
    """按组分好的下标；同一组的格子要挨着。"""
    if groups is None:
        return [list(range(count))]
    if len(groups) != count:
        raise ValueError(f"groups 有 {len(groups)} 个，格子有 {count} 个")
    blocks, seen = [], set()
    for i, group in enumerate(groups):
        if blocks and groups[i - 1] == group:
            blocks[-1].append(i)
            continue
        if group in seen:
            raise ValueError(f"第 {i} 格的组 {group!r} 前面出现过：同一组的格子要挨着排")
        seen.add(group)
        blocks.append([i])
    return blocks


def _measure(rows: list[list[int]], sizes: list[tuple[int, int]], uniform: bool, min_w: int,
             s: float) -> tuple[int, int, list[tuple[int, int]]]:
    """画面按 s 缩以后整张多宽多高，和每一行的格位（宽, 高）。"""
    gap, bar = config.BOARD_GAP, config.BOARD_LABEL_HEIGHT
    if uniform:
        top = (max(w for w, _ in sizes), max(h for _, h in sizes))
    width, height, slots = 0, gap, []
    for row in rows:
        big_w, big_h = top if uniform else (max(sizes[i][0] for i in row), max(sizes[i][1] for i in row))
        slot = (max(int(big_w * s), min_w), int(big_h * s))
        slots.append(slot)
        width = max(width, len(row) * (slot[0] + gap) + gap)
        height += bar + slot[1] + gap
    return width, height, slots


def _layout(rows, sizes, uniform, min_w, max_pixels):
    """不超 max_pixels 的最大缩放比例（不超过 1）和对应的尺寸；装不下（缝和说明条都放不下、或有格子不到 1 像素）返回 None。"""
    def fits(s: float) -> bool:
        width, height, _ = _measure(rows, sizes, uniform, min_w, s)
        return width * height <= max_pixels

    if fits(1.0):
        s = 1.0
    elif not fits(0.0):
        return None
    else:
        low, high = 0.0, 1.0
        for _ in range(_SCALE_STEPS):
            mid = (low + high) / 2
            if fits(mid):
                low = mid
            else:
                high = mid
        s = low
        if min(min(int(w * s), int(h * s)) for w, h in sizes) < 1:
            return None
    return (s, *_measure(rows, sizes, uniform, min_w, s))


def _plan(sizes: list[tuple[int, int]], labels: list[str], max_pixels: int | None, groups: Sequence | None):
    """board 的排法：试遍列数，挑得分最小的（见模块说明）。返回（每一行的下标，(缩放比例, 宽, 高, 每一行的格位)）。"""
    if len(sizes) != len(labels):
        raise ValueError(f"说明有 {len(labels)} 条，格子有 {len(sizes)} 个")
    if not sizes:
        raise ValueError("没有格子")
    _check_labels(labels)
    blocks = _blocks(groups, len(sizes))
    max_pixels = config.BOARD_MAX_PIXELS if max_pixels is None else max_pixels
    font = ImageFont.load_default(size=config.BOARD_FONT_SIZE)
    min_w = math.ceil(max(font.getlength(label) for label in labels)) + 2 * config.BOARD_GAP
    options = []
    for cols in range(1, max(len(b) for b in blocks) + 1):
        rows = [b[k:k + cols] for b in blocks for k in range(0, len(b), cols)]
        layout = _layout(rows, sizes, groups is None, min_w, max_pixels)
        if layout is not None:
            options.append((cols, rows, layout))
    if not options:
        raise ValueError(f"max_pixels={max_pixels} 太小：{len(sizes)} 格连缝和说明条都装不下，或者要缩到有格子不到 1 像素")
    low, high = config.BOARD_ASPECT_RANGE
    widest = max(layout[0] for _, _, layout in options)
    best = None
    for cols, rows, layout in options:
        aspect = layout[1] / layout[2]
        score = (max(0.0, math.log(low / aspect), math.log(aspect / high))
                 + math.log(len(rows) * cols / len(sizes)) / 2 + math.log(widest / layout[0]))
        if best is None or score < best[0]:
            best = (score, rows, layout)
    return best[1], best[2]


def board(cells: Sequence[Image.Image], labels: Sequence[str], max_pixels: int | None = None, *,
          groups: Sequence | None = None) -> Image.Image:
    cells, labels = list(cells), list(labels)
    gap, bar = config.BOARD_GAP, config.BOARD_LABEL_HEIGHT
    font = ImageFont.load_default(size=config.BOARD_FONT_SIZE)
    sizes = [c.size for c in cells]  # 先记下原尺寸：draft 会改
    rows, (s, width, height, slots) = _plan(sizes, labels, max_pixels, groups)
    out = Image.new("RGB", (width, height), config.BOARD_BACKGROUND)
    y = gap
    for row, (slot_w, slot_h) in zip(rows, slots):
        x = gap
        for i in row:
            strip = Image.new("RGB", (slot_w, bar), config.BOARD_BACKGROUND)  # 写在格宽的条上，不压到隔壁
            ImageDraw.Draw(strip).text((gap, bar // 2), labels[i], fill=config.BOARD_TEXT_COLOR, font=font, anchor="lm")
            out.paste(strip, (x, y))
            w, h = sizes[i]
            size = (w, h) if s >= 1 else (int(w * s), int(h * s))
            out.paste(_shrink(cells[i], size, Image.Resampling.LANCZOS, draft=True), (x, y + bar))
            x += slot_w + gap
        y += bar + slot_h + gap
    return out


def encode(img: Image.Image, ext: str = "jpg") -> bytes:
    if ext not in _MIME:
        raise ValueError(f"不认得的后缀：{ext!r}")
    fmt = Image.registered_extensions()["." + ext]
    data = io.BytesIO()
    if fmt == "JPEG":
        img.convert("RGB").save(data, fmt, quality=config.BOARD_JPEG_QUALITY)
    else:
        img.save(data, fmt)
    return data.getvalue()


def _check_keys(value, where: str = "inputs") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{where} 里字典的键要是 str：{key!r}")
            _check_keys(item, f"{where}[{key!r}]")
    elif isinstance(value, (list, tuple)):
        for k, item in enumerate(value):
            _check_keys(item, f"{where}[{k}]")


def derived_name(kind: str, inputs, ext: str = "jpg") -> str:
    if ext not in _MIME:
        raise ValueError(f"不认得的后缀：{ext!r}")
    _check_keys(inputs)
    key = json.dumps({"kind": kind, "layout": config.BOARD_LAYOUT_VERSION,
                      "look": {name: getattr(config, name) for name in _LOOK}, "inputs": inputs},
                     sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return f"{hashlib.sha256(key.encode('ascii')).hexdigest()}.{ext}"


def _present(path: Path) -> bool:
    """已经存好了：是文件、大小 > 0（写到一半断掉留下的空文件不算）。"""
    try:
        st = path.stat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_size > 0


def render(kind: str, inputs, labels: Sequence[str], load_cells: Callable[[], Sequence[Image.Image]], root: Path, *,
           max_pixels: int | None = None, groups: Sequence | None = None, ext: str = "jpg", write: bool = True) -> dict:
    labels = list(labels)
    _check_labels(labels)
    if groups is not None:
        groups = list(groups)
        _blocks(groups, len(labels))
    max_pixels = config.BOARD_MAX_PIXELS if max_pixels is None else max_pixels
    name = derived_name(kind, {"inputs": inputs, "labels": labels, "max_pixels": max_pixels, "groups": groups}, ext)
    if not write or _present(root / name):
        return {"file": name, "type": _MIME[ext]}
    cells = list(load_cells())
    try:
        img = board(cells, labels, max_pixels, groups=groups)
    finally:
        for cell in cells:
            cell.close()
    return save(img, name, root)


# ---- 存盘 ----

def save(img: Image.Image, name: str, root: Path) -> dict:
    m = _NAME.fullmatch(name)
    if not m:
        raise ValueError(f"分镜文件名不合法：{name!r}")
    result = {"file": name, "type": _MIME[m.group(1)]}
    path = root / name
    if _present(path):
        return result
    data = encode(img, m.group(1))
    root.mkdir(parents=True, exist_ok=True)
    atomic_write(path, data)
    return result
