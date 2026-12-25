"""他发来的图（第 6、9 节）：到的时候下载，按内容的 sha256 存进数据目录，跟着每日备份走。
没人抓着的（群里的、工具交回的）存进过眼的子目录（config.SEEN_IMAGES），留一周、不进备份，引用带 "dir"（folder 按它找）。

事件表里只记文件名和大小（message_in 的 images），不记图本身；读消息时它看的、离线回放喂回去的，都是这里的同一份文件。
同一张图发两次只存一份。
动图和视频不一帧一张地给：扫一遍、用 dfy/glance.py 挑出不同的画面，拼成一张分镜（animation_board）。
"""

import base64
import hashlib
import io
import json
import logging
import math
import re
import struct
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pillow_heif
from PIL import Image, ImageOps

from . import config, glance
from .files import atomic_write

log = logging.getLogger(__name__)
pillow_heif.register_heif_opener()  # Pillow 认得 HEIF（iPhone 的 HEIC）；只在 receive 里按 RECEIVED_STILL_FORMATS 点名打开

_PPM_LINE = 32  # ffmpeg 吐出的 PPM 头一行最多读多少字节（"P6"、"宽 高"、"255" 都很短）
# 1x1 的透明 png（base64）：原图不在时（回放时网上的图、窥屏的裁图）占位。放在这里，常驻的身体用得到，不用加载 dfy/replay.py
PLACEHOLDER_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
# 解他发的、群里别人发的动图时 Pillow 对坏文件会抛的（截断的 GIF 抛 IndexError、struct.error，帧序号错的 APNG 抛 SyntaxError，
# 读不到下一帧抛 EOFError……）：文件不可信，一律照实当解不开（包成 OSError，或者读到过画面就按"后面解不开"截断）
_BAD = (OSError, ValueError, IndexError, KeyError, SyntaxError, EOFError, struct.error, Image.DecompressionBombError)
_LONG, _BROKEN = "long", "broken"  # 扫到一半停下的原因：到了上限（帧数、像素预算、时限、字节）/ 后面解不开


def receive(data: bytes, root: Path, sub: str | None = None) -> dict | None:
    """聊天软件上收到的一张图或一段视频：按字节认是什么（不信对方说的），存成看图那一套认得的样子，返回那一项；
    认不出返回 None（照实说格式看不了）。看图模型直接收的图、MP4 和 MOV 照存；WebM、MKV 转成 MP4；
    HEIC、AVIF、BMP、TIFF 转成 WebP。转不成的抛 OSError。会跑 ffmpeg，别在事件循环里直接调。sub 同 save。"""
    if (mime := sniff(data)) in config.IMAGE_TYPES:
        return save(data, mime, root, sub)
    if is_mp4(data):
        return save_video(data, root, sub)
    if data.startswith(_EBML):
        return save_video(_to_mp4(data), root, sub)
    if (still := _still(data)) is not None:
        return save(*still, root, sub)
    return None


_EBML = b"\x1a\x45\xdf\xa3"  # WebM、MKV 的开头


def _still(data: bytes) -> tuple[bytes, str] | None:
    """看图模型不收的图（RECEIVED_STILL_FORMATS）转成 WebP（透明的留着），照片按拍摄时的方向摆正，
    有一边超过 IMAGE_MAX_SIDE 的等比缩进来（模型也只收这么大，WebP 一边最多 16383）。
    只认点了名的格式，别的（含 Pillow 会去调外部程序的）一律不打开。动的只取第一帧。认不出、解不开返回 None。"""
    try:
        with Image.open(io.BytesIO(data), formats=config.RECEIVED_STILL_FORMATS) as picture:
            frame = ImageOps.exif_transpose(picture)
            frame.thumbnail((config.IMAGE_MAX_SIDE, config.IMAGE_MAX_SIDE))
            clear = frame.mode in ("RGBA", "LA", "PA") or "transparency" in frame.info
            out = io.BytesIO()
            frame.convert("RGBA" if clear else "RGB").save(out, "WEBP", quality=config.RECEIVED_STILL_QUALITY)
            return out.getvalue(), "image/webp"
    except _BAD as e:
        log.info("收到的图认不出：%s", e)
        return None


def _to_mp4(data: bytes) -> bytes:
    """WebM、MKV 转成 MP4（H.264 + AAC，只要第一条视频流和第一条音轨）：限时、限画面大小、不许走网络协议，
    格式点名 matroska（不让 ffmpeg 自己猜，猜出来的格式可能去读别的文件）。转不成抛 OSError。"""
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "in.mkv", Path(tmp) / "out.mp4"
        src.write_bytes(data)
        command = ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-f", "matroska",
                   "-max_pixels", str(config.ANIMATION_MAX_PIXELS), "-i", str(src),
                   "-map", "0:V:0", "-map", "0:a:0?", "-sn", "-dn",
                   "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",  # yuv420p 要偶数边长
                   "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                   "-movflags", "+faststart", "-y", str(out)]
        try:
            done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=config.RECEIVED_VIDEO_CONVERT_SECONDS)
        except subprocess.TimeoutExpired as e:
            raise OSError("视频转成 MP4 超时") from e
        if done.returncode:
            said = done.stderr.decode("utf-8", "replace").strip().splitlines()
            raise OSError(f"视频转成 MP4 没成（退出码 {done.returncode}）" + (f"：{said[-1]}" if said else ""))
        return out.read_bytes()


def save(data: bytes, mime: str, root: Path, sub: str | None = None, *, write: bool = True) -> dict:
    """存一张图（mime 是 config.IMAGE_TYPES 里的格式），返回记进 message_in 的那一项。
    sub 是 root 下的子目录（SUBDIRS 里的）：存进那里，返回的引用带 "dir"，读的时候按它找（folder）。
    回放时 write=False，只算引用，不落盘也不刷新文件时间。"""
    digest = hashlib.sha256(data).hexdigest()
    return _keep(data, f"{digest}.{config.IMAGE_TYPES[mime]}", root, sub, write) | {"type": mime, "bytes": len(data)}


def _keep(data: bytes, name: str, root: Path, sub: str | None, write: bool) -> dict:
    """按内容命名的文件写进 root（或 root/sub），返回引用里的 file（和 dir）。存过的再存一次刷新修改时间：
    窥屏、过眼的目录按修改时间清（prune_older），又看了一次的就不算没人碰过。"""
    ref = {"file": name} | ({"dir": sub} if sub else {})
    if not write:
        return ref
    where = root / sub if sub else root
    path = where / name
    if not path.exists():
        where.mkdir(parents=True, exist_ok=True)
        atomic_write(path, data)
    else:
        path.touch()
    return ref


# 引用里能带的 "dir"：窥屏的、过眼的。别的不认（引用来自事件表和插件，不让它指到别处去）
SUBDIRS = (config.PEEK_IMAGES, config.SEEN_IMAGES)


def folder(image: dict, images_dir: Path, default: str = "") -> Path:
    """一张图的引用在身体图片目录的哪个子目录：带 dir 的（窥屏、过眼）按它；没带的是 default——
    聊天软件上收到的在根下（""），工具交回的旧记录在 web/（dfy/tools/external.py 的 image_dir）。"""
    sub = image.get("dir")
    return images_dir / (sub if sub in SUBDIRS else default)


def prune_older(root: Path, age: timedelta) -> int:
    """删掉 root 里修改时间在 age 以前的文件，返回删了几个。文件的修改时间是真实的钟，这里也按真实的钟比
    （不用注入的钟：模拟时钟可能在任何一天，会把刚存的当成旧的）。删不掉的记日志、跳过。"""
    cutoff = time.time() - age.total_seconds()
    removed = 0
    try:
        entries = list(root.iterdir())
    except FileNotFoundError:
        return 0
    for path in entries:
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError as e:
            log.warning("清旧图没删成（%s）：%s", path.name, e)
    return removed


def sniff(data: bytes) -> str | None:
    """按开头几个字节认格式（不信对方说的）；认不出就不是能看的图。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _path(root: Path, name: str) -> Path:
    """图片目录里的一个文件。只认纯文件名：引用来自事件表和插件，不让它指到目录外面去。"""
    if not name or Path(name).name != name:
        raise OSError(f"图片文件名不合法：{name!r}")
    return root / name


def digest(b64: str) -> str:
    return hashlib.sha256(str(b64).encode("ascii", "replace")).hexdigest()


def bytes_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def data_url(image: dict, root: Path) -> str:
    """交给模型看的样子。文件没了（比如备份里没带上）就抛 OSError，由调用的地方照实记。"""
    data = _path(root, image["file"]).read_bytes()
    if len(data) > config.LOOK_IMAGE_MAX_BYTES:
        return bytes_url(_shrunk(data, config.LOOK_SHRINK_EDGE), "image/jpeg")
    if _too_long(data):
        return bytes_url(_shrunk(data, config.IMAGE_MAX_SIDE), "image/jpeg")
    return f"data:{image['type']};base64,{base64.b64encode(data).decode('ascii')}"


def _too_long(data: bytes) -> bool:
    """有一边超过 IMAGE_MAX_SIDE（字节不大的长条也会：走街拼的竖条）。只读文件头；认不出的照原来的给。"""
    try:
        with Image.open(io.BytesIO(data)) as im:
            return max(im.size) > config.IMAGE_MAX_SIDE
    except _BAD:
        return False


def judge_url(image: dict, root: Path) -> str:
    """交给判断接口（JEV）看的样子：动图、视频拼成分镜，都转成 JPEG（透明的垫白底，手机照片按 EXIF 摆正），
    每边缩放进 config.JUDGE_IMAGE_SIDES（JEV 不自己缩，超出整次不判；极扁的图短边撑够后长边超了，裁中间）。
    文件没了、解不开抛 OSError。"""
    board = animation_board(image, root)
    if board:
        raw = base64.b64decode(board[0].split(",", 1)[1])
    else:
        raw = _path(root, image["file"]).read_bytes()
    low, high = config.JUDGE_IMAGE_SIDES
    try:  # 图是不可信的：Pillow 对坏文件抛的一律算解不开（同 _BAD），交给调用的地方照实记
        with Image.open(io.BytesIO(raw)) as im:
            im.seek(0)
            im = ImageOps.exif_transpose(im).convert("RGBA")
    except _BAD as e:
        raise OSError(f"图解不开：{e}") from e
    flat = Image.new("RGB", im.size, (255, 255, 255))
    flat.paste(im, mask=im.split()[3])
    w, h = flat.size
    scale = min(high / max(w, h), 1.0)
    if min(w, h) * scale < low:
        scale = low / min(w, h)
    if scale != 1.0:
        flat = flat.resize((max(low, round(w * scale)), max(low, round(h * scale))), Image.LANCZOS)
    w, h = flat.size
    cw, ch = min(w, high), min(h, high)
    if (cw, ch) != (w, h):
        flat = flat.crop(((w - cw) // 2, (h - ch) // 2, (w + cw) // 2, (h + ch) // 2))
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=85)
    return bytes_url(out.getvalue(), "image/jpeg")


_TO_WEBP = frozenset({"image/jpeg", "image/png"})


def light_url(image: dict, root: Path, kept: Path | None = None) -> str:
    """她的会话里的图交给模型的样子（每一轮都要重发，所以要轻）：JPEG、PNG 转成 WebP，尺寸不变，手机照片按 EXIF 摆正；
    大过 LOOK_IMAGE_MAX_BYTES 的同 data_url 先缩到 LOOK_SHRINK_EDGE，有一边超过 IMAGE_MAX_SIDE 的缩进来。原文件不动。
    转一次存进 kept，以后每一轮读那一份：转一张要一百多毫秒、一段会话上百张；每一轮发出去的字节也就一样，缓存不断。
    kept 是 None（回放）就只转不存。别的格式、解不开的，照 data_url 给。存的那份和原文件都没了才抛 OSError。"""
    if image.get("type") not in _TO_WEBP:
        return data_url(image, root)
    path = _path(root, image["file"])
    name = f"{root.name}-{path.name}.q{config.SEND_WEBP_QUALITY}.webp"
    if kept is not None:
        try:
            return bytes_url((kept / name).read_bytes(), "image/webp")
        except OSError:
            pass
    data = path.read_bytes()
    try:
        with Image.open(io.BytesIO(data)) as im:
            if len(data) > config.LOOK_IMAGE_MAX_BYTES:
                im.thumbnail((config.LOOK_SHRINK_EDGE, config.LOOK_SHRINK_EDGE))
            im.thumbnail((config.IMAGE_MAX_SIDE, config.IMAGE_MAX_SIDE))
            im = ImageOps.exif_transpose(im)
            clear = im.mode in ("RGBA", "LA") or "transparency" in im.info
            out = io.BytesIO()
            im.convert("RGBA" if clear else "RGB").save(out, "WEBP", quality=config.SEND_WEBP_QUALITY)
    except _BAD:
        return data_url(image, root)  # 解不开、WebP 装不下（一边超过 16383）：照原来的给
    light = out.getvalue()
    if kept is not None:
        try:
            kept.mkdir(parents=True, exist_ok=True)
            atomic_write(kept / name, light)
        except OSError as e:
            log.warning("转好的图没存下（%s），下一轮再转：%s", name, e)
    return bytes_url(light, "image/webp")


def tokens(url: str) -> int:
    """交给她的模型的一张图（data_url、light_url 给的样子）在模型那边大约算多少 token：跟着像素走，到 BOARD_MAX_PIXELS
    封顶 IMAGE_TOKENS_MAX（再大模型自己缩）。接口只报一轮的总数，体力要把图和字分开算（dfy/core/feel.py）。
    认不出宽高的按封顶的数算。"""
    try:
        with Image.open(io.BytesIO(base64.b64decode(url.partition(",")[2]))) as im:
            pixels = im.width * im.height
    except _BAD:
        return config.IMAGE_TOKENS_MAX
    return round(config.IMAGE_TOKENS_MAX * min(1.0, pixels / config.BOARD_MAX_PIXELS))


def _shrunk(data: bytes, edge: int) -> bytes:
    """模型收不了的大图缩到最长边 edge 的 JPEG 再看，手机照片按 EXIF 摆正。原文件不动。缩不了抛 OSError，由调用的地方照实记。
    图是不可信的：Pillow 对坏文件抛的一律算缩不了（数据块坏了的 PNG 解的时候抛 SyntaxError，同 _BAD）。"""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.thumbnail((edge, edge))
            out = io.BytesIO()
            ImageOps.exif_transpose(im).convert("RGB").save(out, "JPEG", quality=config.LOOK_SHRINK_QUALITY)
    except _BAD as e:
        raise OSError(f"图太大，缩小没成：{type(e).__name__}: {e}") from e
    return out.getvalue()


def size_note(image: dict, root: Path) -> str:
    """"（宽×高）"，给它一个切图的依据；文件没了、认不出就不写。"""
    try:
        with Image.open(_path(root, image["file"])) as im:
            return f"（{im.width}×{im.height}）"
    except (OSError, Image.DecompressionBombError):
        return ""


@dataclass(frozen=True)
class Motion:
    """动图、视频里挑出来拼分镜的几格（animation_frames 交回的）。时刻一律整数毫秒。"""
    at: tuple[int, ...]  # 挑中的每一格从第几毫秒起，升序
    seen_ms: int  # 看了多长：截断时只是前面这一段
    duration_ms: int | None  # 整段多长；动图没扫完（到了上限、后面解不开）后面没读的不知道（None）
    truncated: bool  # 只看了前面一段
    # 影响格子里的画面、又不在时刻里的参数：分镜要存成文件时，和原图文件名一起放进 glance.render 的 inputs
    params: dict
    # 解出挑中的那几格（和 at 一样多、一样的顺序，一样大），用完关掉；正好当 glance.render 的 load_cells（分镜文件在就不解）
    cells: Callable[[], list[Image.Image]]
    broken: bool = False  # 截断是因为后面解不开（文件坏了、截掉了一截、后面的画面太大），不是太长


def seconds(ms: int) -> str:
    """整数毫秒写成几秒：和分镜上的时刻（glance.at_label）一样四舍五入到百分之一秒，去掉末尾的 0，不出科学计数法
    （3000 → "3"，2250 → "2.25"）。"""
    whole, centis = divmod((ms + 5) // 10, 100)
    return f"{whole}.{centis:02d}".rstrip("0").rstrip(".")


def motion_words(motion: Motion, video: bool) -> tuple[str, str]:
    """分镜补的那句话里，看他发的（dfy/look.py）和网上的（dfy/tools/external.py）共用的两段：
    （是什么、多长，如"一张动图（3 秒）"；截断了照实说为什么、看了多长，如"动图后面解不开，只看了前面 1.5 秒"，没截断为空）。
    video：是 mp4。存的时候分不出是 Discord 转的动图还是真视频，就说"一段动图或视频"；整段多长不知道（没扫完）就不写。"""
    total = "" if motion.duration_ms is None else f"（{seconds(motion.duration_ms)} 秒）"
    what = ("一段动图或视频" if video else "一张动图") + total
    if not motion.truncated:
        return what, ""
    why = "后面解不开" if motion.broken else "太长"
    return what, f"{'这段' if video else '动图'}{why}，只看了前面 {seconds(motion.seen_ms)} 秒"


# 一批图（读一批未读、看一次群、网页工具一次交回的几张）看过了 ANIMATION_BATCH_SECONDS，后面的动图不解开时照实说的
LOOKED_TOO_LONG = "这一批图看了太久，这张动图没细看"


def board_cells(width: int, height: int) -> int:
    """一格画面 width×height 时，一张分镜最多挑几格：小表情包多几格、大图少几格（规则见 config.ANIMATION_CELL_MIN_PIXELS）。"""
    area = max(1, min(width * height, config.ANIMATION_CELL_MIN_PIXELS))
    return max(1, min(config.ANIMATION_BOARD_FRAMES, config.BOARD_MAX_PIXELS // area))


def is_animation(image: dict, root: Path) -> bool:
    """会不会拼成分镜看（animation_frames 不返回 None）：mp4 一律算；GIF 按预扫数出的帧数（_gif_frames），
    WebP、APNG 打开看是不是多帧，不解帧。读一批消息（dfy/look.py）、网页工具一次交回的几张（dfy/tools/external.py）
    过了预算时用：动图不再细看，静图照旧。打不开抛 OSError。"""
    if image["type"] == "video/mp4":
        return True
    path = _path(root, image["file"])
    if not _may_move(image["type"], path):
        return False
    if image["type"] == "image/gif":
        return True
    try:
        with Image.open(path) as source:
            return bool(getattr(source, "is_animated", False))
    except _BAD as e:
        raise OSError(f"动图解码失败：{e}") from e


def _may_move(mime: str, path: Path) -> bool:
    """这种格式可能是动图：WebP 要打开才知道；PNG 只有带 APNG 动画控制块的才是（静态 PNG 不打开，原样看）；
    GIF 先预扫（_gif_frames），不止一帧才算，画面太大、格式不对抛 OSError（"动图解码失败"），不交给 Pillow。"""
    if mime == "image/png":
        return b"acTL" in path.read_bytes()
    if mime == "image/gif":
        with path.open("rb") as f:
            data = f.read(config.ANIMATION_GIF_SCAN_BYTES + 1)
        try:
            return _gif_frames(data) > 1
        except ValueError as e:
            raise OSError(f"动图解码失败：{e}") from e
    return mime == "image/webp"


_GIF_SCREEN = 13  # 签名 6 字节，逻辑屏幕的宽、高各 2 字节，标志、背景色、像素宽高比各 1 字节
_GIF_DESCRIPTOR = 9  # 图像描述符（","之后）：左、上、宽、高各 2 字节，标志 1 字节
_GIF_IMAGE, _GIF_EXTENSION, _GIF_TRAILER = 0x2C, 0x21, 0x3B  # ","、"!"、";"
_GIF_COMMENT, _GIF_APPLICATION = 0xFE, 0xFF  # 扩展块的标签：注释、应用（NETSCAPE2.0 是循环次数）
_GIF_KNOWN = re.compile(rb"[!,;]")  # 块与块之间认得的开头；别的字节 Pillow 一个个跳过


def _gif_frames(data: bytes) -> int:
    """GIF 交给 Pillow 之前自己按格式扫一遍块（只读字节、不解压），返回有几帧；不止一帧时查画面大小。
    为什么：Pillow seek 到一帧时（打开时就 seek 到头一帧）就按这一帧的范围申请内存——清除方式 2（还原成底色）、
    3（还原成上一帧）的底，画布撑大——只受它自己约 1.79 亿像素的上限管（最多约 700MB），_scan_animation 在 seek 之后的检查来不及。
    规则：按 Pillow 解到每一帧时的画布算——逻辑屏幕和到这一帧为止每帧的右下角（左 + 宽、上 + 高）取最大——
    不止一帧、画布超过 ANIMATION_MAX_PIXELS 就整张不解（"动图画面太大"）；每帧的范围、清除时申请的底都不比这画布大。
    只有一帧的是静图，不查大小（交给 data_url，同别的静图）。
    怎么扫照 Pillow 13 的 GifImagePlugin（它数到的每一帧这里都数到、都查）：一个图像描述符算一帧（描述符、局部调色板、
    LZW 最小码长都读得到才算；截在这中间的 Pillow 也解不到）；扩展块跳过它的数据子块（Pillow 几处多跳一个子块的地方照样多跳）；
    块之间不认得的字节跳过；遇到结尾符或文件完了就停（截断的 GIF 数到截断处，照常看前面的）。
    上限：文件超过 ANIMATION_GIF_SCAN_BYTES 字节、走了 ANIMATION_GIF_SCAN_STEPS 步还没扫完，抛 ValueError（当看不了）；
    签名不对、逻辑屏幕不全，或一帧也没有，也抛 ValueError。"""
    if len(data) > config.ANIMATION_GIF_SCAN_BYTES:
        raise ValueError(f"GIF 文件太大（超过 {config.ANIMATION_GIF_SCAN_BYTES} 字节），看不了")
    if len(data) < _GIF_SCREEN or not data.startswith((b"GIF87a", b"GIF89a")):
        raise ValueError("不是认得的 GIF")
    frames, (width, height) = _gif_walk(data)
    if not frames:
        raise ValueError("GIF 里没有画面")
    if frames > 1 and width * height > config.ANIMATION_MAX_PIXELS:
        raise ValueError(f"动图画面太大，看不了：{width}×{height}")
    return frames


def _gif_walk(data: bytes) -> tuple[int, tuple[int, int]]:
    """_gif_frames 的扫法：返回（几帧，Pillow 解完这几帧时的画布）。每一轮外层循环是 Pillow 的一次 _seek。"""
    end = len(data)
    width, height = struct.unpack_from("<HH", data, 6)
    flags = data[10]
    at = _GIF_SCREEN + ((3 << ((flags & 7) + 1)) if flags & 0x80 else 0)  # 跳过全局调色板
    frames = steps = 0

    def step() -> None:
        nonlocal steps
        steps += 1
        if steps > config.ANIMATION_GIF_SCAN_STEPS:
            raise ValueError(f"GIF 的块太多（扫了 {config.ANIMATION_GIF_SCAN_STEPS} 步还没完），看不了")

    def sub() -> bytes | None:
        """Pillow 的 data()：读一个数据子块；长度是 0（块结尾）或文件完了返回 None，文件完了的子块可能比说的短。"""
        nonlocal at
        step()
        if at >= end:
            return None
        n = data[at]
        at += 1
        if not n:
            return None
        at += n
        return data[at - n:at]

    while True:
        if frames:
            while sub():  # 上一帧的 LZW 数据子块
                pass
        s = None
        while True:
            if s is None:
                if at >= end:
                    return frames, (width, height)
                s = data[at]
                at += 1
            if s == _GIF_TRAILER:
                return frames, (width, height)
            step()
            if s == _GIF_EXTENSION:
                if at >= end:
                    return frames, (width, height)  # 标签读不到：Pillow 在这里出错，后面的帧它也解不到
                label = data[at]
                at += 1
                block = sub()
                if label == _GIF_COMMENT:
                    while block:
                        block = sub()
                    s = None
                    continue
                if label == _GIF_APPLICATION and frames == 0 and block is not None and block.startswith(b"NETSCAPE2.0"):
                    sub()  # 循环次数那个子块；Pillow 读完它不看是不是块结尾，下面照样往下跳
                while sub():  # Pillow 不管上一个读到的是不是块结尾，照样往下跳子块，这里也一样
                    pass
            elif s == _GIF_IMAGE:
                if end - at < _GIF_DESCRIPTOR:
                    return frames, (width, height)
                x0, y0, w, h, fl = struct.unpack_from("<HHHHB", data, at)
                at += _GIF_DESCRIPTOR
                width, height = max(width, x0 + w), max(height, y0 + h)
                if fl & 0x80:
                    at += 3 << ((fl & 7) + 1)  # 局部调色板
                if at >= end:
                    return frames, (width, height)  # LZW 最小码长读不到：Pillow 在这里出错
                at += 1
                frames += 1
                break
            else:
                found = _GIF_KNOWN.search(data, at)  # 不认得的字节：一下跳到下一个认得的开头
                if found is None:
                    return frames, (width, height)
                s = data[found.start()]
                at = found.end()
                continue
            s = None


def animation_board(image: dict, root: Path) -> tuple[str, Motion] | None:
    """他发的动图、视频拼成一张分镜给看图模型：返回（JPEG 的 data URL，挑出来的几格）；静图返回 None，原样看。
    每格上方写时刻（glance.at_label），整张不超过 BOARD_MAX_PIXELS。不存盘：看完写下的那段话就是她的记忆。
    解不开、拼不成抛 OSError，由调用的地方照实记。"""
    motion = animation_frames(image, root)
    if motion is None:
        return None
    cells = motion.cells()
    try:
        board = glance.board(cells, [glance.at_label(ms) for ms in motion.at], config.BOARD_MAX_PIXELS)
    except OSError:
        raise
    except _BAD as e:
        raise OSError(f"动图拼不成分镜：{e}") from e
    finally:
        for cell in cells:
            cell.close()
    return bytes_url(glance.encode(board, "jpg"), "image/jpeg"), motion


def animation_frames(image: dict, root: Path) -> Motion | None:
    """扫一遍动图（GIF、动态 WebP、APNG）或视频（mp4），用 glance.pick 挑出拼分镜的几格；静图（大的也是）返回 None，交给 data_url。
    动图（_scan_animation）：GIF 先预扫每帧的范围（_may_move、_gif_frames），画面太大的不交给 Pillow；
    每帧只留 glance.thumb 的小图、起始毫秒和画布大小；挑完才把挑中的几帧解成图
    （Motion.cells，重新打开原图按顺序 seek，同样的上限和时限；_animation_cells）。
    格数按画面大小定（board_cells，按 _cell_box 的框算）。解不开抛 OSError（"动图解码失败"），由调用的地方照实记；
    读到过画面以后才坏的，用已读到的、照实说截断（broken）。"""
    if image["type"] == "video/mp4":
        return video_frames(image, root)
    if image["type"] not in ("image/gif", "image/webp", "image/png"):
        return None
    path = _path(root, image["file"])
    if not _may_move(image["type"], path):
        return None
    try:
        with Image.open(path) as source:
            if not getattr(source, "is_animated", False):
                return None
            frames, smalls, starts, sizes, elapsed, cut = _scan_animation(source, image["type"] == "image/gif")
            box = _cell_box(sizes)
            n = board_cells(*box)
            picked = glance.pick(smalls, n, starts)
    except _BAD as e:
        raise OSError(f"动图解码失败：{e}") from e
    limit = config.BOARD_MAX_PIXELS // n  # 一格在分镜里不会比这大（n 格都要装进 BOARD_MAX_PIXELS）
    chosen = [frames[i] for i in picked]
    return Motion(tuple(starts[i] for i in picked), elapsed, None if cut else elapsed, cut is not None,
                  {"cell_pixels": limit, "aspect": config.ANIMATION_CELL_MAX_ASPECT,
                   "scan": config.ANIMATION_SCAN_VERSION},
                  lambda: _animation_cells(path, chosen, box, limit), broken=cut == _BROKEN)


def _scan_animation(source: Image.Image, gif: bool):
    """扫一遍打开的动图，返回（每帧在文件里是第几帧，每帧的 thumb，起始毫秒，画布大小，看了多长，停下的原因或 None）。
    - APNG 藏着的默认图（给不认 APNG 的看的，Pillow 的 default_image）不是动画的一帧，从下一帧起。
    - 每帧 seek 之后、解之前按这一帧的画布大小查：GIF 后面的帧可以把画布撑大（头里写 1×1、后面一帧 5000×5000），
      不能只按打开时的算。头一帧太大抛 ValueError；后面的太大按后面解不开截断。GIF 打开前已经预扫过每帧（_may_move），
      撑得太大的整张不解，到不了这里；这一道留给 WebP、APNG。
    - 解码像素预算（ANIMATION_SCAN_PIXEL_BUDGET）按实际解的每帧画布累计，帧数上限 ANIMATION_SCAN_FRAMES，
      墙钟时限 ANIMATION_SCAN_SECONDS（一帧解码打断不了，帧与帧之间看表）：到了就停，用已读到的。
    - 读到过画面以后再坏的（截断的 GIF、帧序号错的 APNG、WebP 头里说的帧数比解得出的多）用已读到的；头一帧就坏的抛出去。
    - 帧时长：没写、写 0 的按 ANIMATION_DEFAULT_FRAME_MS；GIF 不超过 ANIMATION_GIF_FAST_MS 的也按它（浏览器的惯例）。"""
    first = 1 if getattr(source, "default_image", False) else 0
    total = None if gif else source.n_frames  # WebP、APNG 的帧数写在头里；GIF 要从头数一遍，不问
    deadline = time.monotonic() + config.ANIMATION_SCAN_SECONDS
    frames, smalls, starts, sizes = [], [], [], []
    elapsed = spent = 0
    cut = None
    index = first
    while True:
        try:
            source.seek(index)
        except EOFError:
            if starts and total is not None and index < total:
                cut = _BROKEN  # 头里说还有，解不出来
            break
        except _BAD as e:
            if not starts:
                raise
            cut = _cut_broken(e, len(starts))
            break
        if starts and (len(starts) >= config.ANIMATION_SCAN_FRAMES or time.monotonic() > deadline):
            cut = _LONG
            break
        pixels = source.width * source.height
        if pixels > config.ANIMATION_MAX_PIXELS:
            if not starts:
                raise ValueError(f"动图画面太大，看不了：{source.width}×{source.height}")
            cut = _cut_broken(ValueError(f"第 {index} 帧的画面太大：{source.width}×{source.height}"), len(starts))
            break
        if starts and spent + pixels > config.ANIMATION_SCAN_PIXEL_BUDGET:
            cut = _LONG
            break
        try:
            source.load()
            small = glance.thumb(source)  # thumb 出的是新图，之后 seek 原地改 source 不影响它
        except _BAD as e:
            if not starts:
                raise
            cut = _cut_broken(e, len(starts))
            break
        spent += pixels
        frames.append(index)
        smalls.append(small)
        starts.append(elapsed)
        sizes.append(source.size)
        elapsed += _frame_ms(source.info.get("duration"), gif)
        index += 1
    return frames, smalls, starts, sizes, elapsed, cut


def _cut_broken(e: Exception, read: int) -> str:
    log.warning("动图读到第 %d 帧以后解不开，用前面的：%s", read, e)
    return _BROKEN


def _frame_ms(duration, gif: bool) -> int:
    """一帧多少毫秒（至少 1，起始时刻才严格递增）。"""
    ms = int(duration or 0)
    if ms <= 0 or (gif and ms <= config.ANIMATION_GIF_FAST_MS):
        return config.ANIMATION_DEFAULT_FRAME_MS
    return ms


def _cell_box(sizes: list[tuple[int, int]]) -> tuple[int, int]:
    """几格画面统一贴进的框：最宽 × 最高（GIF 的画布可以中途撑大，格子不一样大时小的会在分镜里缩没了），
    再补到宽高比不超过 ANIMATION_CELL_MAX_ASPECT（16000×1 这样的，直接拼时说明条一占，格子缩不到 1 像素就拼不成）。"""
    w, h = max(s[0] for s in sizes), max(s[1] for s in sizes)
    r = config.ANIMATION_CELL_MAX_ASPECT
    return max(w, math.ceil(h / r)), max(h, math.ceil(w / r))


def _boxed(frame: Image.Image, box: tuple[int, int], s: float) -> Image.Image:
    """画面按 s 缩（每边至少 1 像素），贴在框（box 按 s 缩）的左上角，其余是分镜的底色；本来就一样大就原样返回。"""
    size = (max(1, int(frame.width * s)), max(1, int(frame.height * s)))
    if size != frame.size:
        frame = frame.resize(size, Image.Resampling.LANCZOS)
    out = (max(1, int(box[0] * s)), max(1, int(box[1] * s)))
    if frame.size == out:
        return frame
    fill = config.BOARD_BACKGROUND + ((255,) if frame.mode == "RGBA" else ())
    canvas = Image.new(frame.mode, out, fill)
    canvas.paste(frame, (0, 0))
    return canvas


def _animation_cells(path: Path, frames: list[int], box: tuple[int, int], limit: int) -> list[Image.Image]:
    """重新打开动图，按顺序 seek 到挑中的几帧拷出来，统一贴进框（_cell_box），框比 limit 像素大就连画面一起等比缩，
    不在内存里攒几张大帧。和扫的时候同样查每帧画布大小、看墙钟（ANIMATION_SCAN_SECONDS）；挑中的都在扫过的范围里，
    解的不会比扫的多（GIF 不再预扫：扫之前预扫过，文件按内容命名，不会变）。解不开、超时抛 OSError。"""
    s = min(1.0, math.sqrt(limit / (box[0] * box[1])))
    deadline = time.monotonic() + config.ANIMATION_SCAN_SECONDS
    cells = []
    try:
        with Image.open(path) as source:
            for index in frames:
                if cells and time.monotonic() > deadline:  # 同扫的时候：头一帧总要解
                    raise TimeoutError(f"挑中的几帧解了 {config.ANIMATION_SCAN_SECONDS} 秒还没解完")
                source.seek(index)
                if source.width * source.height > config.ANIMATION_MAX_PIXELS:
                    raise ValueError(f"第 {index} 帧的画面太大：{source.width}×{source.height}")
                # seek 原地改同一个对象：每帧都拷出来（convert 出的是新图）；调色板图先展开，缩的时候才不是取最近的点
                frame = source.convert("RGBA" if source.has_transparency_data else "RGB")
                cells.append(_boxed(frame, box, s))
    except _BAD as e:
        for cell in cells:
            cell.close()
        raise OSError(f"动图解码失败：{e}") from e
    return cells


def save_video(data: bytes, root: Path, sub: str | None = None, *, write: bool = True) -> dict:
    """保存 Discord 以 MP4 提供的动图、QQ 的短视频，原始文件用于备份和回放。sub 同 save。"""
    if not is_mp4(data):
        raise ValueError("不是可识别的 MP4")
    ref = _keep(data, hashlib.sha256(data).hexdigest() + ".mp4", root, sub, write)
    return ref | {"type": "video/mp4", "bytes": len(data)}


def is_mp4(data: bytes) -> bool:
    """MP4、MOV（同一种盒子，看视频那一套都按 mov 读）。HEIC、AVIF 也是这种盒子，按主品牌认出来不算。"""
    return len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] not in _STILL_BRANDS


_STILL_BRANDS = frozenset({b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"avif", b"avis"})


def video_frames(image: dict, root: Path) -> Motion:
    """mp4（Discord 把动图转成的视频，也有他发的短视频）：探测和扫都有时限，不许解码器走网络协议。
    只看第一条视频流（V:0，大写 V 不算封面图），解码器按 ANIMATION_MAX_PIXELS 拒收大画面（流中途变大也挡得住）。
    整段多长先信视频流自己的时长（容器的时长常把音轨算进去），取不到才用容器的。最多看 ANIMATION_VIDEO_MAX_SECONDS 秒。
    看了多长按实际读到的帧数算（min(要看的这段, 帧数 × 取帧间隔)）：比整段短一个取帧间隔以上就是截断（truncated）——
    到了上限（时长、时限、攒帧字节）是"太长"，自己提前读完了（文件截掉一截、解码出错）是"后面解不开"（broken）。
    格数按扫出来的画面大小定（board_cells）。"""
    file = str(_path(root, image["file"]))
    step = config.ANIMATION_VIDEO_STEP_MS
    try:
        duration = _probe_video(file)
        span = min(duration, config.ANIMATION_VIDEO_MAX_SECONDS)
        kept, smalls, sizes, stopped = _scan_video(file, span)
        times = [k * step for k in range(len(smalls))]
        box = _cell_box(sizes)
        picked = glance.pick(smalls, board_cells(*box), times)
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as e:
        raise OSError(f"动图视频解码失败：{e}") from e
    span_ms, duration_ms = round(span * 1000), round(duration * 1000)
    seen = min(span_ms, len(kept) * step)
    truncated = duration_ms - seen > step
    broken = truncated and not stopped and span_ms - seen > step
    chosen = [(kept[i], sizes[i]) for i in picked]
    params = {"step_ms": step, "edge": config.ANIMATION_VIDEO_FRAME_EDGE, "quality": config.ANIMATION_VIDEO_KEEP_QUALITY,
              "aspect": config.ANIMATION_CELL_MAX_ASPECT, "scan": config.ANIMATION_SCAN_VERSION}
    return Motion(tuple(times[i] for i in picked), seen, duration_ms, truncated, params,
                  lambda: _video_cells(chosen, box), broken=broken)


def _probe_video(file: str) -> float:
    """ffprobe 看第一条视频流：画面不超过 ANIMATION_MAX_PIXELS，返回整段多少秒。哪条流超了上限 ffprobe 都会失败，照实当看不了。"""
    probe = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-f", "mov",
                            "-max_pixels", str(config.ANIMATION_MAX_PIXELS), "-select_streams", "V:0",
                            "-show_entries", "format=duration:stream=width,height,duration", "-of", "json", file],
                           capture_output=True, timeout=config.ANIMATION_DECODE_TIMEOUT_SECONDS)
    if probe.returncode:
        said = probe.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ValueError(f"ffprobe 没认出来（退出码 {probe.returncode}）" + (f"：{said[-1]}" if said else ""))
    metadata = json.loads(probe.stdout)
    streams = metadata.get("streams") or []
    if not streams:
        raise ValueError("没有视频画面")
    stream = streams[0]
    if int(stream["width"]) * int(stream["height"]) > config.ANIMATION_MAX_PIXELS:
        raise ValueError("视频画面太大")
    duration = _positive_seconds(stream.get("duration")) or _positive_seconds((metadata.get("format") or {}).get("duration"))
    if duration is None:
        raise ValueError("时长不可用")
    return duration


def _positive_seconds(value) -> float | None:
    """ffprobe 写的秒数（字符串，取不到是 "N/A" 或没有）：有限的正数才算。"""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def _video_cells(chosen: list[tuple[bytes, tuple[int, int]]], box: tuple[int, int]) -> list[Image.Image]:
    """挑中的几帧（攒下的 JPEG）解开。和框一样大的直接交给 glance.board（它按需要 draft 着解）；
    中途变了大小、宽高比太极端的贴进框（_cell_box，不超过 ANIMATION_VIDEO_FRAME_EDGE 见方，不用缩）。"""
    cells = []
    for data, size in chosen:
        if size == box:
            cells.append(Image.open(io.BytesIO(data)))
            continue
        with Image.open(io.BytesIO(data)) as frame:
            cells.append(_boxed(frame.convert("RGB"), box, 1.0))
    return cells


def _scan_video(file: str, span: float) -> tuple[list[bytes], list[Image.Image], list[tuple[int, int]], bool]:
    """ffmpeg 一遍按 ANIMATION_VIDEO_STEP_MS 吐出前 span 秒的画面（PPM，统一成 8 位 RGB，长边不超过 ANIMATION_VIDEO_FRAME_EDGE，
    小的不放大；fps 滤镜 eof_action=pass，只有一帧、短过一个取帧间隔的也吐得出来）。
    返回（每帧压成的 JPEG，每帧的 glance.thumb，每帧的大小，是不是我们提前停的）。
    小图由 glance.thumb 从这些帧算：ffmpeg 自己缩的和 Pillow 的不在一个尺度上，门槛就不通用了。
    帧本身压成 JPEG 攒在内存里，挑中的直接解开拼，不再二次 seek（可能差一帧，一闪而过的会漏）：
    和上一帧一字节不差（静止的画面）就复用上一帧的 JPEG 和小图，不再压；压出来的合计到了 ANIMATION_VIDEO_KEEP_MAX_BYTES 就停
    （噪点多的画面压了也大）。整段扫到 ANIMATION_VIDEO_SCAN_TIMEOUT_SECONDS 就杀掉 ffmpeg（读到一半的那帧不要）。
    提前停了（帧数够了、字节到了、到点）用已读到的，截没截断由调用方按帧数算。
    ffmpeg 出错退出：一帧也没读到才报错，读到过的用已读到的（照实记日志）。"""
    step, edge = config.ANIMATION_VIDEO_STEP_MS, config.ANIMATION_VIDEO_FRAME_EDGE
    most = math.ceil(span * 1000 / step) + 1  # 最多读几帧：片尾可能多出一帧，再多就不读了
    command = ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-f", "mov",
               "-max_pixels", str(config.ANIMATION_MAX_PIXELS), "-threads", "1", "-t", f"{span:.3f}", "-i", file,
               "-map", "0:V:0", "-an", "-sn", "-dn", "-vf",
               f"fps=1000/{step}:eof_action=pass,"
               f"scale='min({edge},iw)':'min({edge},ih)':force_original_aspect_ratio=decrease",
               "-pix_fmt", "rgb24", "-c:v", "ppm", "-f", "image2pipe", "pipe:1"]
    proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    lock = threading.Lock()
    late = threading.Event()  # 读完之前到了点、被我们杀掉的
    finished = False

    def kill() -> None:
        with lock:  # 读完了（哪怕还没来得及 cancel）再到点什么也不做
            if finished:
                return
            late.set()
        proc.kill()

    timer = threading.Timer(config.ANIMATION_VIDEO_SCAN_TIMEOUT_SECONDS, kill)
    errors: list[bytes] = []
    # 不读，满了会卡住 ffmpeg；只留最后 ANIMATION_VIDEO_STDERR_KEEP_BYTES（坏视频每帧报一行）
    reader = threading.Thread(target=_keep_tail, args=(proc.stderr, config.ANIMATION_VIDEO_STDERR_KEEP_BYTES, errors),
                              daemon=True)
    kept, smalls, sizes = [], [], []
    held, last, eof, full = 0, None, False, False
    timer.start()
    reader.start()
    try:
        while len(smalls) < most:
            try:
                got = _read_ppm(proc.stdout, edge)
            except ValueError:
                if not late.is_set():
                    raise
                break  # 到点被杀时读到半帧
            if got is None:
                eof = True
                break
            raw, size = got
            if raw == last:
                kept.append(kept[-1])
                smalls.append(smalls[-1])
            else:
                frame = Image.frombytes("RGB", size, raw)
                data = io.BytesIO()
                frame.save(data, "JPEG", quality=config.ANIMATION_VIDEO_KEEP_QUALITY)
                if kept and held + data.tell() > config.ANIMATION_VIDEO_KEEP_MAX_BYTES:
                    full = True
                    break
                held += data.tell()
                kept.append(data.getvalue())
                smalls.append(glance.thumb(frame))
            sizes.append(size)
            last = raw
    finally:
        with lock:
            finished = True
        timer.cancel()
        if not eof:
            proc.kill()
        proc.wait()
        reader.join()
        proc.stdout.close()
        proc.stderr.close()
    said = b"".join(errors).decode("utf-8", "replace").strip().splitlines()
    why = f"ffmpeg 没扫完（退出码 {proc.returncode}）" + (f"：{said[-1]}" if said else "")
    if not kept:
        if late.is_set():
            raise TimeoutError(f"扫了 {config.ANIMATION_VIDEO_SCAN_TIMEOUT_SECONDS} 秒，一帧也没取出来")
        raise ValueError(why if eof and proc.returncode else "没有取出画面")
    if eof and proc.returncode and not late.is_set():
        log.warning("动图视频读到第 %d 帧以后解不开，用前面的：%s", len(kept), why)
    return kept, smalls, sizes, late.is_set() or full or len(kept) >= most


_TAIL_CHUNK = 64 * 1024  # 读 ffmpeg 的 stderr 一次最多读多少


def _keep_tail(pipe, keep: int, out: list[bytes]) -> None:
    """一直读到 pipe 关掉，只留最后 keep 个字节，读完放进 out。"""
    tail = b""
    while chunk := pipe.read1(_TAIL_CHUNK):
        tail = (tail + chunk)[-keep:]
    out.append(tail)


def _read_ppm(pipe, edge: int) -> tuple[bytes, tuple[int, int]] | None:
    """从 ffmpeg 的管道读一帧 PPM（三行头 "P6"、"宽 高"、"255"，后面跟 RGB）：返回（RGB 字节，(宽, 高)）；读完了返回 None。"""
    magic = pipe.readline(_PPM_LINE)
    if not magic:
        return None
    dims, depth = pipe.readline(_PPM_LINE).split(), pipe.readline(_PPM_LINE)
    if magic != b"P6\n" or len(dims) != 2 or depth != b"255\n":
        raise ValueError("ffmpeg 吐出来的不是认得的画面")
    width, height = int(dims[0]), int(dims[1])
    if not (0 < width <= edge and 0 < height <= edge):
        raise ValueError(f"ffmpeg 吐出来的画面大小不对：{width}×{height}")
    data = pipe.read(width * height * 3)
    if len(data) != width * height * 3:
        raise ValueError("画面没读完")
    return data, (width, height)
