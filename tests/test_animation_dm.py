"""他发的动图、视频：扫一遍、挑出不同的画面拼成一张分镜交给看图模型，一闪而过的不漏；静图原样给。"""

import base64
import io
import random
import shutil
import struct
import subprocess
import time
import zlib

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageStat

from dfy import config, glance, images
from dfy.look import Eyes

FFMPEG = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="未安装动图视频解码器")
FLASH = (255, 0, 255)  # 一闪而过的那几帧整张是这个颜色
FORMATS = {"image/gif": "GIF", "image/webp": "WEBP", "image/png": "PNG"}  # GIF、动态 WebP、APNG
RGB = ((255, 0, 0), (0, 255, 0), (0, 0, 255))  # 依次红、绿、蓝


class Capture:
    def chat(self, *args, **kwargs):
        self.messages = args[2]
        return "看到了"


def _animation(frames, duration, mime="image/gif") -> bytes:
    buf = io.BytesIO()
    frames[0].save(buf, format=FORMATS[mime], save_all=True, append_images=frames[1:], duration=duration, loop=0)
    return buf.getvalue()


def _flash_clip(size=(64, 64)) -> list[Image.Image]:
    """3 秒、每秒 20 帧：灰底上一个黑块从左走到右，2.00～2.25 秒（第 40～44 帧）整张换成 FLASH。"""
    w, h = size
    frames = []
    for i in range(60):
        if 40 <= i < 45:
            frames.append(Image.new("RGB", size, FLASH))
            continue
        img = Image.new("RGB", size, (128, 128, 128))
        x = round(i * (w - w // 4) / 59)
        ImageDraw.Draw(img).rectangle((x, h // 3, x + w // 4 - 1, h // 3 + h // 4), fill="black")
        frames.append(img)
    return frames


def _look(tmp_path, pic) -> tuple[str, list[str]]:
    """看一眼：交给看图模型的文字和图（data URL）。"""
    capture = Capture()
    assert Eyes(capture, tmp_path).look(pic) == "看到了"
    parts = capture.messages[-1]["content"]
    return parts[0]["text"], [x["image_url"]["url"] for x in parts if x["type"] == "image_url"]


def _board(url: str) -> Image.Image:
    assert url.startswith("data:image/jpeg;base64,")
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))


def _mostly(img: Image.Image, color, slack=40) -> bool:
    """整张图的平均色接近 color（JPEG、视频编码都有误差）。"""
    return all(abs(a - b) <= slack for a, b in zip(ImageStat.Stat(img.convert("RGB")).mean, color))


def _flash_cell(motion, start_ms, end_ms) -> Image.Image:
    """挑中的格子里落在一闪那段时间的那一格。"""
    hits = [k for k, ms in enumerate(motion.at) if start_ms <= ms < end_ms]
    assert hits, f"挑中的时刻里没有 {start_ms}～{end_ms} 毫秒的：{motion.at}"
    cells = motion.cells()
    try:
        return cells[hits[0]].convert("RGB")
    finally:
        for cell in cells:
            cell.close()


def _cells(motion) -> list[Image.Image]:
    """挑中的几格，转成 RGB 拷出来（原来的关掉）。"""
    cells = motion.cells()
    try:
        return [cell.convert("RGB") for cell in cells]
    finally:
        for cell in cells:
            cell.close()


def _has(board: Image.Image, color, at_least: int, slack=40) -> bool:
    """拼出来的那张里，接近 color 的像素至少有这么多。"""
    near = [band.point(lambda v, c=c: 255 if abs(v - c) <= slack else 0) for band, c in zip(board.convert("RGB").split(), color)]
    return ImageChops.multiply(ImageChops.multiply(near[0], near[1]), near[2]).histogram()[255] >= at_least


def _mp4(tmp_path, source: str, *args: str, name="clip.mp4") -> dict:
    """lavfi 合成一段视频存好；args 是加在输出前面的（多一路输入、换编码器……），不给就是 mpeg4。"""
    path = tmp_path / name
    output = list(args) or ["-c:v", "mpeg4", "-q:v", "2"]
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, *output, "-y", str(path)],
                   check=True, capture_output=True)
    return images.save_video(path.read_bytes(), tmp_path)


# ---- 手拼 GIF 的块（复核员的 gifbomb.py 的做法）：GIF_PALETTE 第 0 色黑、第 1 色 FLASH ----

GIF_PALETTE = [0, 0, 0, *FLASH] + [0] * (254 * 3)
NETSCAPE = b"!\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"  # 循环播放


def _frame_block(size: int, color: int, local: bool = False) -> bytes:
    """Pillow 编的一帧 size×size（GIF_PALETTE 第 color 色），从图像描述符起到 LZW 数据完；local：改成带局部调色板。"""
    im = Image.new("P", (size, size), color)
    im.putpalette(GIF_PALETTE)
    buf = io.BytesIO()
    im.save(buf, "GIF", optimize=False)
    data = buf.getvalue()
    i = 13 + (3 * (2 << (data[10] & 7)) if data[10] & 0x80 else 0)
    while data[i:i + 1] == b"!":  # 跳过扩展块
        i += 2
        while data[i]:
            i += data[i] + 1
        i += 1
    block = data[i:-1]  # 图像描述符起、到结尾符之前
    if local:  # 描述符的标志（第 9 字节）加上 256 色的局部调色板，调色板紧跟在描述符后面
        block = block[:9] + bytes([block[9] | 0x87]) + bytes(GIF_PALETTE) + block[10:]
    return block


def _declared(width: int, height: int, x: int = 0, y: int = 0) -> bytes:
    """只声明 width×height（放在 x, y）的一帧，LZW 数据只有一个像素：不用真有那么多字节，Pillow seek 时照样按声明的范围申请内存。"""
    return b"," + struct.pack("<HHHH", x, y, width, height) + bytes([0, 2, 2, 0x4C, 1, 0])


def _gce(duration_cs: int = 10, dispose: int = 0) -> bytes:
    """图形控制扩展：这一帧多少个百分之一秒、清除方式（2 是还原成底色）。"""
    return b"!\xf9\x04" + bytes([dispose << 2]) + struct.pack("<H", duration_cs) + b"\x00\x00"


def _gif(blocks, screen=(1, 1), loop: bytes = NETSCAPE) -> bytes:
    """逻辑屏幕 screen、全局调色板 GIF_PALETTE，后面接 blocks，最后是结尾符。"""
    head = b"GIF89a" + struct.pack("<HH", *screen) + bytes([0xF7, 0, 0]) + bytes(GIF_PALETTE)
    return head + loop + b"".join(blocks) + b";"


def _growing_gif(size: int, frames: int, duration_cs: int = 10) -> bytes:
    """头里写画布 1×1、头一帧 1×1，后面每帧 size×size 的 GIF：Pillow 解到后面的帧时把画布撑大。"""
    return _gif([_gce(duration_cs) + _declared(1, 1)]
                + [_gce(duration_cs) + _frame_block(size, k % 2) for k in range(1, frames)])


def _no_pillow(*args, **kwargs):
    raise AssertionError("预扫就该挡住，不该交给 Pillow")


# ---- 动图 ----

def test_a_flash_in_a_gif_reaches_the_eyes_on_one_board(tmp_path):
    pic = images.save(_animation(_flash_clip(), 50), "image/gif", tmp_path)

    text, urls = _look(tmp_path, pic)

    assert len(urls) == 1  # 一张分镜，不再一帧一张
    assert "（3 秒）" in text and "每格上方写着时刻" in text and "动作可能发生在格子之间" in text
    assert "只看了前面" not in text and "声音" not in text
    board = _board(urls[0])
    assert board.width * board.height <= config.BOARD_MAX_PIXELS
    motion = images.animation_frames(pic, tmp_path)
    assert motion.at[0] == 0 and len(motion.at) <= config.ANIMATION_BOARD_FRAMES
    assert all(isinstance(ms, int) for ms in motion.at)
    assert _mostly(_flash_cell(motion, 2000, 2250), FLASH)  # 那一闪在格子里
    assert _has(board, FLASH, 64 * 64 * 0.8)  # 拼出来的那张里也真有一整格是那一闪的颜色


@pytest.mark.parametrize("mime", FORMATS)
def test_short_animations_keep_every_frame_in_order(tmp_path, mime):
    frames = [Image.new("RGB", (8, 8), color) for color in RGB]
    pic = images.save(_animation(frames, [100, 200, 300], mime), mime, tmp_path)

    motion = images.animation_frames(pic, tmp_path)

    assert motion.at == (0, 100, 300) and motion.duration_ms == motion.seen_ms == 600 and not motion.truncated
    assert [_mostly(cell, color, slack=8) for cell, color in zip(_cells(motion), RGB)] == [True] * 3  # 依次红、绿、蓝
    assert motion.params["scan"] == config.ANIMATION_SCAN_VERSION  # 按输入命名的分镜：扫法改了就换名
    _, urls = _look(tmp_path, pic)
    assert len(urls) == 1


def test_a_blink_keeps_its_rhythm(tmp_path):
    """眨眼、闪烁：A、B 来回 20 次，同样的画面隔着别的可以再出现，不止两格。"""
    a, b = Image.new("RGB", (32, 32), (230, 190, 170)), Image.new("RGB", (32, 32), (40, 30, 30))
    pic = images.save(_animation([a, b] * 10, 100), "image/gif", tmp_path)

    motion = images.animation_frames(pic, tmp_path)

    assert len(motion.at) > 2
    sides = {ms // 100 % 2 for ms in motion.at}  # 偶数帧是 A、奇数帧是 B
    assert sides == {0, 1}


def test_cells_follow_the_picture_size(monkeypatch):
    """格数随画面大小的规则（11-10 起 10 万像素一格、16 格正好放满，规则照留：调大每格像素时大图就少几格）。"""
    monkeypatch.setattr(config, "ANIMATION_CELL_MIN_PIXELS", 200_000)
    small = images.board_cells(240, 240)
    big = images.board_cells(1280, 720)
    assert small == config.ANIMATION_BOARD_FRAMES
    assert big == config.BOARD_MAX_PIXELS // config.ANIMATION_CELL_MIN_PIXELS < small
    assert images.board_cells(480, 270) >= images.board_cells(640, 360) >= big
    assert images.board_cells(16_000, 1_000) == big >= 1


def test_a_big_animation_gets_fewer_cells_and_stays_under_the_pixel_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ANIMATION_CELL_MIN_PIXELS", 200_000)
    frames = [Image.new("RGB", (1000, 800), (i * 8, 255 - i * 8, (i * 37) % 256)) for i in range(30)]
    pic = images.save(_animation(frames, 100), "image/gif", tmp_path)

    motion = images.animation_frames(pic, tmp_path)
    _, [url] = _look(tmp_path, pic)

    assert 1 < len(motion.at) <= images.board_cells(1000, 800) < config.ANIMATION_BOARD_FRAMES
    board = _board(url)
    assert board.width * board.height <= config.BOARD_MAX_PIXELS


def test_many_different_frames_are_capped(tmp_path):
    frames = [Image.new("RGB", (16, 16), (i * 6, 255 - i * 6, (i * 37) % 256)) for i in range(40)]
    pic = images.save(_animation(frames, 50), "image/gif", tmp_path)

    motion = images.animation_frames(pic, tmp_path)

    assert len(motion.at) == config.ANIMATION_BOARD_FRAMES
    assert motion.at[0] == 0 and motion.at[-1] == 39 * 50  # 头尾都在


def test_still_pictures_go_as_they_are(tmp_path):
    for mime, fmt in (("image/png", "PNG"), ("image/gif", "GIF")):
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(buf, format=fmt)
        pic = images.save(buf.getvalue(), mime, tmp_path)
        assert images.animation_board(pic, tmp_path) is None
        text, urls = _look(tmp_path, pic)
        assert urls == [images.data_url(pic, tmp_path)] and "这是一张动图" not in text


def test_broken_animation_is_reported_as_an_image_error(tmp_path):
    pic = images.save(b"GIF89a" + "坏掉了".encode(), "image/gif", tmp_path)
    with pytest.raises(OSError, match="动图解码失败"):
        Eyes(Capture(), tmp_path).look(pic)


def test_animation_scan_limit_is_disclosed(tmp_path, monkeypatch):
    frames = [Image.new("RGB", (8, 8), color) for color in ("red", "green", "blue")]
    monkeypatch.setattr(config, "ANIMATION_SCAN_FRAMES", 2)
    pic = images.save(_animation(frames, 100), "image/gif", tmp_path)

    text, urls = _look(tmp_path, pic)

    assert len(urls) == 1
    assert "只看了前面 0.2 秒" in text and "这是一张动图，" in text  # 后面没读，不知道整段多长
    motion = images.animation_frames(pic, tmp_path)
    assert motion.truncated and motion.duration_ms is None and motion.seen_ms == 200 and len(motion.at) <= 2


def test_animation_pixel_budget_limits_decoding(tmp_path, monkeypatch):
    frames = [Image.new("RGB", (8, 8), color) for color in ("red", "green", "blue")]
    monkeypatch.setattr(config, "ANIMATION_SCAN_PIXEL_BUDGET", 128)
    pic = images.save(_animation(frames, 100), "image/gif", tmp_path)

    motion = images.animation_frames(pic, tmp_path)

    assert motion.truncated and motion.seen_ms == 200 and motion.at == (0, 100)


# ---- 复核员打出来的（11-10）：坏的、炸弹样的、极端的动图 ----

@pytest.mark.parametrize("frames, canvas", [
    ([_declared(1, 1), _declared(400, 300), _declared(1, 1)], "400×300"),  # 头里写 1×1，第二帧声明得很大
    ([_declared(1, 1), _declared(1, 1, x=999, y=499)], "1000×500"),  # 帧本身很小，放得很远：画布按右下角撑大
    ([_declared(1, 1)] * 3 + [_declared(200, 200)], "200×200"),  # 前面几帧都正常，最后一帧才大
])
def test_a_gif_whose_frames_grow_the_canvas_too_much_is_refused_before_pillow(tmp_path, monkeypatch, frames, canvas):
    """清除方式 2 的帧：Pillow seek 到它时就按这一帧的范围申请内存（只受它自己约 1.79 亿像素的上限管），等不到我们 seek 之后查画布。
    交给 Pillow 之前按格式预扫每帧的范围，画布超了上限整张不解、照实说画面太大。"""
    monkeypatch.setattr(config, "ANIMATION_MAX_PIXELS", 150 * 150)
    pic = images.save(_gif([_gce(dispose=2) + frame for frame in frames]), "image/gif", tmp_path)
    monkeypatch.setattr(Image, "open", _no_pillow)

    with pytest.raises(OSError, match=f"动图画面太大，看不了：{canvas}"):
        images.animation_frames(pic, tmp_path)
    with pytest.raises(OSError, match="动图画面太大"):
        images.is_animation(pic, tmp_path)  # 过了一批的预算时问的也一样，不打开
    with pytest.raises(OSError, match="动图画面太大"):
        Eyes(Capture(), tmp_path).look(pic)


def test_a_gif_with_real_big_frames_later_is_refused_quickly(tmp_path, monkeypatch):
    """同上，后面的帧真有那么多像素：预扫只读字节、不解压，挡得快。"""
    monkeypatch.setattr(config, "ANIMATION_MAX_PIXELS", 150 * 150)
    pic = images.save(_growing_gif(200, 50), "image/gif", tmp_path)
    monkeypatch.setattr(Image, "open", _no_pillow)

    started = time.monotonic()
    with pytest.raises(OSError, match="动图画面太大，看不了：200×200"):
        images.animation_frames(pic, tmp_path)
    assert time.monotonic() - started < 1


def _rich_gif() -> bytes:
    """正常的 GIF，块多几种：注释块（两个子块）、纯文本扩展、别家的应用扩展（两个子块），第二帧带局部调色板，每帧前一个图形控制扩展。"""
    comment = b"!\xfe\x05hello\x03abc\x00"
    plain = b"!\x01\x0c" + bytes(12) + b"\x02hi\x00"
    xmp = b"!\xff\x0bXMP DataXMP\x04abcd\x02ef\x00"
    return _gif([comment + _gce() + _frame_block(8, 0), plain + _gce(20) + _frame_block(8, 1, local=True),
                 xmp + comment + _gce(30) + _frame_block(8, 0)], screen=(8, 8))


@pytest.mark.parametrize("data", [
    _rich_gif(),
    _gif([_gce() + _frame_block(8, 0), b"\x00\x00junk" + _gce() + _frame_block(8, 1)], (8, 8)),  # 块之间有杂字节：跳过
    # 图形控制扩展是空的（一上来就是块结尾）：Pillow 照样再往下跳子块，把下一帧的描述符当子块跳了；预扫跟它一样数
    _gif([_gce() + _frame_block(8, 0), b"!\xf9\x00" + _frame_block(8, 1)] + [_gce() + _frame_block(8, k % 2) for k in range(2)],
         (8, 8)),
    _gif([_gce() + _frame_block(8, 0), _gce() + _frame_block(8, 1)], (8, 8)) + _gce() + _frame_block(8, 0) + b";",  # 结尾符后面的不算
    _animation([Image.new("RGB", (8, 8), c) for c in RGB], 100),  # Pillow 自己存的
    _animation([Image.new("RGB", (8, 8), c) for c in RGB], 100) + b"\x00" * 7,  # 结尾符后面补了零
])
def test_the_gif_prescan_counts_frames_like_pillow(tmp_path, data):
    """预扫照 Pillow 的扫法数帧：它数到的每一帧都查过；正常的 GIF（局部调色板、几种扩展块、注释块）照常看。"""
    with Image.open(io.BytesIO(data)) as im:
        n = im.n_frames
    assert n > 1 and images._gif_frames(data) == n
    pic = images.save(data, "image/gif", tmp_path)
    assert images.is_animation(pic, tmp_path) and len(images.animation_frames(pic, tmp_path).at) >= 1


def test_the_rich_gif_is_seen_whole(tmp_path):
    pic = images.save(_rich_gif(), "image/gif", tmp_path)
    motion = images.animation_frames(pic, tmp_path)
    assert motion.at == (0, 100, 300) and motion.duration_ms == 600 and not motion.truncated
    assert [_mostly(cell, color, slack=8) for cell, color in zip(_cells(motion), ((0, 0, 0), FLASH, (0, 0, 0)))] == [True] * 3


def test_a_one_frame_gif_is_a_still_and_is_not_prescanned_for_size(tmp_path, monkeypatch):
    """只有一帧的 GIF 是静图：不按动图的上限查，也不交给 Pillow 去数帧，交给 data_url（同别的静图）。"""
    monkeypatch.setattr(config, "ANIMATION_MAX_PIXELS", 100)
    pic = images.save(_gif([_gce() + _frame_block(32, 1)], (32, 32)), "image/gif", tmp_path)
    monkeypatch.setattr(Image, "open", _no_pillow)
    assert images.animation_frames(pic, tmp_path) is None and not images.is_animation(pic, tmp_path)


def test_the_gif_prescan_has_limits_and_refuses_bad_files(tmp_path, monkeypatch):
    """预扫本身有上限（走几步、文件多大），超了、格式不对都照实当看不了；截断的照常数到截断处。"""
    data = _animation([Image.new("RGB", (8, 8), c) for c in RGB], 100)
    pic = images.save(data, "image/gif", tmp_path)
    monkeypatch.setattr(config, "ANIMATION_GIF_SCAN_STEPS", 3)
    with pytest.raises(OSError, match="动图解码失败.*块太多"):
        images.animation_frames(pic, tmp_path)
    monkeypatch.setattr(config, "ANIMATION_GIF_SCAN_STEPS", 10_000)
    monkeypatch.setattr(config, "ANIMATION_GIF_SCAN_BYTES", len(data) - 1)
    with pytest.raises(OSError, match="动图解码失败.*文件太大"):
        images.animation_frames(pic, tmp_path)
    monkeypatch.undo()
    for bad, why in ((_gif([]), "没有画面"), (b"GIF89a\x01", "不是认得的 GIF"), (_gif([b"!\xfe\x02hi\x00"]), "没有画面")):
        with pytest.raises(ValueError, match=why):
            images._gif_frames(bad)
    blocks = [_gce() + _frame_block(8, k % 2) for k in range(4)]
    whole = _gif(blocks, (8, 8))
    assert images._gif_frames(whole[:-1]) == 4  # 没有结尾符
    at = len(_gif(blocks[:3], (8, 8))) - 1 + len(_gce())  # 最后一帧的图像描述符从这里起（"," 加 9 字节，再是 LZW 最小码长）
    assert whole[at] == ord(",")
    assert images._gif_frames(whole[:at + 5]) == images._gif_frames(whole[:at + 10]) == 3  # 截在描述符中间、LZW 最小码长之前
    assert images._gif_frames(whole[:at + 11]) == 4


def test_the_pixel_budget_counts_what_is_really_decoded(tmp_path, monkeypatch):
    """预算按每帧实际解的画布累计，不按打开时的 1×1：撑大以后几帧就到预算。"""
    monkeypatch.setattr(config, "ANIMATION_SCAN_PIXEL_BUDGET", 3 * 100 * 100)
    pic = images.save(_growing_gif(100, 50), "image/gif", tmp_path)

    motion = images.animation_frames(pic, tmp_path)

    assert motion.truncated and not motion.broken and motion.seen_ms <= 4 * 100  # 1×1 那帧加至多 3 帧大的
    assert len({cell.size for cell in _cells(motion)}) == 1  # 1×1 那帧也贴进同一个框，格子一样大


def test_animation_scan_has_a_wall_clock_limit(tmp_path, monkeypatch):
    """到点用已读到的（头一帧总要读）、照实说只看了前面；挑中的那几帧再解一遍时也看表。"""
    frames = [Image.new("RGB", (8, 8), color) for color in RGB]
    pic = images.save(_animation(frames, 100), "image/gif", tmp_path)
    full = images.animation_frames(pic, tmp_path)
    monkeypatch.setattr(config, "ANIMATION_SCAN_SECONDS", -1)

    text, [url] = _look(tmp_path, pic)

    assert "动图太长，只看了前面 0.1 秒" in text
    motion = images.animation_frames(pic, tmp_path)
    assert motion.at == (0,) and motion.truncated and not motion.broken
    with pytest.raises(OSError, match="动图解码失败.*还没解完"):
        full.cells()  # 扫的时候没到点，拼图那一遍到点了


def test_a_gif_cut_short_shows_what_arrived(tmp_path):
    """网上截断的 GIF 很常见：截掉末尾 10%，能看前面的，照实说后面解不开。
    帧是噪点（字节大多在图像数据里，截在一帧中间；正好截在两帧之间的和读完了分不出来，那样也没什么可看的）。"""
    frames = [Image.frombytes("L", (32, 32), random.Random(i).randbytes(32 * 32)) for i in range(20)]
    data = _animation(frames, 100)
    pic = images.save(data[:len(data) * 9 // 10], "image/gif", tmp_path)

    text, [url] = _look(tmp_path, pic)

    motion = images.animation_frames(pic, tmp_path)
    assert motion.truncated and motion.broken and 0 < motion.seen_ms < 2000 and motion.duration_ms is None
    assert f"动图后面解不开，只看了前面 {images.seconds(motion.seen_ms)} 秒" in text


def test_an_apng_with_a_bad_frame_sequence_is_cut_or_reported(tmp_path):
    """第二个 fcTL 的序号错了：Pillow 抛 SyntaxError，不能漏出去（看图那里只接 OSError）。头一帧读到了就截断。"""
    frames = [Image.new("RGB", (8, 8), color) for color in RGB]
    data = bytearray(_animation(frames, 100, "image/png"))
    at = [i for i in range(len(data)) if data[i:i + 4] == b"fcTL"][1]
    length = struct.unpack(">I", data[at - 4:at])[0]
    data[at + 4:at + 8] = struct.pack(">I", 99)
    data[at + 4 + length:at + 8 + length] = struct.pack(">I", zlib.crc32(bytes(data[at:at + 4 + length])))
    pic = images.save(bytes(data), "image/png", tmp_path)

    text, [url] = _look(tmp_path, pic)

    motion = images.animation_frames(pic, tmp_path)
    assert motion.at == (0,) and motion.broken and "后面解不开" in text
    assert _mostly(_cells(motion)[0], RGB[0], slack=8)


def test_an_apng_hidden_default_image_is_not_a_frame(tmp_path):
    """APNG 的默认图（给不认 APNG 的看的）不在动画里：从动画的头一帧起。"""
    frames = [Image.new("RGB", (8, 8), color) for color in ((0, 0, 0), *RGB)]
    buf = io.BytesIO()
    frames[0].save(buf, "PNG", save_all=True, append_images=frames[1:], duration=[100, 200, 300], default_image=True)
    pic = images.save(buf.getvalue(), "image/png", tmp_path)

    motion = images.animation_frames(pic, tmp_path)

    assert motion.at == (0, 100, 300) and motion.duration_ms == 600 and not motion.truncated
    assert [_mostly(cell, color, slack=8) for cell, color in zip(_cells(motion), RGB)] == [True] * 3


@pytest.mark.parametrize("size", [(16000, 1), (1, 4000)])
def test_extremely_thin_animations_still_make_a_board(tmp_path, size):
    """16000×1、1×4000：直接拼时说明条一占、格子缩不到 1 像素，先补边到 ANIMATION_CELL_MAX_ASPECT 再拼。"""
    frames = [Image.new("RGB", size, (i * 20, 255 - i * 20, 0)) for i in range(12)]
    pic = images.save(_animation(frames, 100), "image/gif", tmp_path)

    _, [url] = _look(tmp_path, pic)

    board = _board(url)
    assert board.width * board.height <= config.BOARD_MAX_PIXELS
    w, h = _cells(images.animation_frames(pic, tmp_path))[0].size
    assert max(w, h) <= config.ANIMATION_CELL_MAX_ASPECT * (min(w, h) + 1)  # 缩的时候取整


@pytest.mark.parametrize("mime", ["image/gif", "image/webp"])
def test_a_big_still_gif_or_webp_is_shrunk_not_refused(tmp_path, monkeypatch, mime):
    """静图不管多大都不走分镜：交给 data_url 去缩。多帧的才按动图的上限查。"""
    monkeypatch.setattr(config, "ANIMATION_MAX_PIXELS", 100)
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), "red").save(buf, format=FORMATS[mime])
    still = images.save(buf.getvalue(), mime, tmp_path)
    assert images.animation_board(still, tmp_path) is None
    text, urls = _look(tmp_path, still)
    assert urls == [images.data_url(still, tmp_path)] and "这是一张动图" not in text

    moving = images.save(_animation([Image.new("RGB", (32, 32), c) for c in RGB], 100, mime), mime, tmp_path)
    with pytest.raises(OSError, match="动图画面太大"):
        images.animation_frames(moving, tmp_path)


def test_gif_frames_of_10ms_or_less_count_as_100ms(tmp_path):
    """浏览器的惯例：GIF 写 0、1 个百分之一秒的帧按 100 毫秒放；20 毫秒照旧。WebP 不这么算。"""
    frames = [Image.new("RGB", (8, 8), color) for color in RGB]
    fast = images.save(_animation(frames, 10), "image/gif", tmp_path)
    assert images.animation_frames(fast, tmp_path).at == (0, 100, 200)
    quick = images.save(_animation(frames, 20), "image/gif", tmp_path)
    assert images.animation_frames(quick, tmp_path).at == (0, 20, 40)
    webp = images.save(_animation(frames, 10, "image/webp"), "image/webp", tmp_path)
    assert images.animation_frames(webp, tmp_path).at == (0, 10, 20)


def test_seconds_are_rounded_like_the_board_labels():
    """和分镜上的时刻（glance.at_label）一样四舍五入到百分之一秒；极端的时长也不写成科学计数法。"""
    for ms in (0, 4, 5, 200, 1004, 1005, 2250, 3000, 59_995):
        assert float(images.seconds(ms)) == float(glance.at_label(ms).removesuffix("s"))
    assert [images.seconds(ms) for ms in (3000, 2250, 200, 1005, 0)] == ["3", "2.25", "0.2", "1.01", "0"]
    assert images.seconds(10 ** 15) == "1000000000000" and "e" not in images.seconds(10 ** 18)


def test_past_the_batch_deadline_animations_are_skipped_but_stills_are_looked_at(tmp_path):
    """读一批消息过了预算：动图不解开（返回 None，调用方照实记没细看），静图照旧看。"""
    gif = images.save(_animation([Image.new("RGB", (8, 8), c) for c in RGB], 100), "image/gif", tmp_path)
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format="PNG")
    png = images.save(buf.getvalue(), "image/png", tmp_path)
    past = time.monotonic() - 1
    eyes = Eyes(Capture(), tmp_path)
    assert eyes.look(gif, deadline=past) is None
    assert eyes.look(png, deadline=past) == "看到了"
    assert eyes.look(gif, deadline=time.monotonic() + 60) == "看到了"  # 没过：照看


# ---- 视频（Discord 把动图转成的 mp4、他发的短视频） ----

@FFMPEG
def test_video_reaches_the_eyes_on_one_board_without_sound(tmp_path):
    pic = _mp4(tmp_path, "testsrc=size=64x64:rate=4:duration=2")

    text, urls = _look(tmp_path, pic)

    assert len(urls) == 1 and "没有听到声音" in text and "每格上方写着时刻" in text and "只看了前面" not in text
    assert "这是一段动图或视频（2 秒）" in text and "一张动图" not in text  # 存的时候分不出是动图还是真视频
    motion = images.animation_frames(pic, tmp_path)
    assert not motion.truncated and motion.duration_ms == motion.seen_ms == 2000
    assert len(motion.at) >= 2 and all(ms % config.ANIMATION_VIDEO_STEP_MS == 0 for ms in motion.at)
    assert motion.params["scan"] == config.ANIMATION_SCAN_VERSION


@FFMPEG
def test_a_flash_in_a_video_is_picked(tmp_path):
    pic = _mp4(tmp_path, "testsrc=size=64x64:rate=20:duration=3,"
                         "drawbox=x=0:y=0:w=64:h=64:color=0xFF00FF:t=fill:enable='between(t,2,2.19)'")

    motion = images.animation_frames(pic, tmp_path)
    _, [url] = _look(tmp_path, pic)

    assert _mostly(_flash_cell(motion, 2000, 2200), FLASH)
    assert _has(_board(url), FLASH, 64 * 64 * 0.8)  # 分镜本身里也有一整格是那一闪


@FFMPEG
@pytest.mark.parametrize("codec", [["-c:v", "ffv1", "-pix_fmt", "yuv420p10le"],
                                   ["-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le"]],
                         ids=["ffv1-10bit", "prores-4444"])
def test_high_bit_depth_video_can_be_looked_at(tmp_path, codec):
    """10 位、带透明的（ProRes 4444）：ffmpeg 不统一成 8 位 RGB 的话 PPM 头写 65535，以前就看不成。"""
    pic = _mp4(tmp_path, "color=c=red:size=64x64:rate=4:duration=1", *codec, name="clip.mov")

    _, [url] = _look(tmp_path, pic)

    motion = images.animation_frames(pic, tmp_path)
    assert motion.duration_ms == motion.seen_ms == 1000 and _mostly(_cells(motion)[0], (255, 0, 0))


@FFMPEG
def test_only_the_first_video_stream_is_decoded(tmp_path):
    """两条视频流：ffmpeg 自己挑会挑分辨率高的那条。只解第一条（-map 0:V:0），和 ffprobe 查的是同一条。"""
    pic = _mp4(tmp_path, "color=c=red:size=64x64:rate=4:duration=1", "-f", "lavfi", "-i",
               "color=c=blue:size=128x128:rate=4:duration=1", "-map", "0", "-map", "1", "-c:v", "mpeg4", "-q:v", "2")

    motion = images.animation_frames(pic, tmp_path)

    assert {cell.size for cell in _cells(motion)} == {(64, 64)} and _mostly(_cells(motion)[0], (255, 0, 0))


@FFMPEG
def test_a_second_video_stream_over_the_pixel_cap_is_not_decoded(tmp_path, monkeypatch):
    """第一条小、第二条超了上限：解码器按 -max_pixels 拒收大的那条，看的是第一条。
    （h264 的话 ffprobe 打开解码器时就失败，照实当看不了；mpeg4 只记一句，照样探测得出第一条。）
    上限不能拍得太小：mpeg4 解码器的暂存区（(行宽 + 64) × 280）也按它查。"""
    pic = _mp4(tmp_path, "color=c=red:size=64x64:rate=4:duration=1", "-f", "lavfi", "-i",
               "color=c=blue:size=512x512:rate=4:duration=1", "-map", "0", "-map", "1", "-c:v", "mpeg4", "-q:v", "2")
    monkeypatch.setattr(config, "ANIMATION_MAX_PIXELS", 100_000)

    motion = images.animation_frames(pic, tmp_path)

    assert {cell.size for cell in _cells(motion)} == {(64, 64)} and _mostly(_cells(motion)[0], (255, 0, 0))


@FFMPEG
def test_a_single_frame_video_can_be_looked_at(tmp_path):
    """只有一帧、0.04 秒（短过一个取帧间隔）：fps 滤镜 eof_action=pass 才吐得出来。"""
    pic = _mp4(tmp_path, "color=c=red:size=64x64:rate=25:duration=0.04")

    text, [url] = _look(tmp_path, pic)

    motion = images.animation_frames(pic, tmp_path)
    assert motion.at == (0,) and motion.duration_ms == motion.seen_ms == 40 and not motion.truncated
    assert "（0.04 秒）" in text


@FFMPEG
def test_the_length_comes_from_the_picture_not_the_sound(tmp_path):
    """画面 2 秒、音轨 60 秒：容器的时长按音轨算，说的是画面的 2 秒，不说截断。"""
    pic = _mp4(tmp_path, "color=c=red:size=64x64:rate=4:duration=2", "-f", "lavfi", "-i", "sine=duration=60",
               "-c:v", "mpeg4", "-c:a", "aac")

    text, _ = _look(tmp_path, pic)

    motion = images.animation_frames(pic, tmp_path)
    assert motion.duration_ms == motion.seen_ms == 2000 and not motion.truncated
    assert "（2 秒）" in text and "只看了前面" not in text


@FFMPEG
def test_a_video_cut_short_says_how_much_was_seen(tmp_path):
    """文件截掉后一半（头里还写着 6 秒）：看了多长按实际读到的帧数算，照实说后面解不开。"""
    path = tmp_path / "whole.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=25:duration=6",
                    "-c:v", "mpeg4", "-q:v", "2", "-movflags", "+faststart", "-y", str(path)], check=True, capture_output=True)
    data = path.read_bytes()
    pic = images.save_video(data[:len(data) // 2], tmp_path)

    text, [url] = _look(tmp_path, pic)

    motion = images.animation_frames(pic, tmp_path)
    assert motion.truncated and motion.broken and motion.duration_ms == 6000 and 1000 < motion.seen_ms < 5000
    assert max(motion.at) < motion.seen_ms
    assert "（6 秒）" in text and f"这段后面解不开，只看了前面 {images.seconds(motion.seen_ms)} 秒" in text


def test_only_the_tail_of_what_ffmpeg_says_is_kept():
    """ffmpeg 的报错只留最后 keep 个字节（坏视频每帧报一行，扫满时限能攒很多）：报错里用的最后一行还在。"""
    out: list[bytes] = []
    said = b"".join(b"[mpeg4] error in frame %d\n" % k for k in range(20000)) + b"last line"
    images._keep_tail(io.BytesIO(said), 1024, out)
    assert len(out[0]) == 1024 and out[0].endswith(b"last line") and said.endswith(out[0])


@FFMPEG
def test_a_cut_short_video_keeps_only_the_tail_of_what_ffmpeg_says(tmp_path, monkeypatch):
    """截掉一半的视频 ffmpeg 会报好几行：扫的时候只留 ANIMATION_VIDEO_STDERR_KEEP_BYTES，照样看得了前面。"""
    monkeypatch.setattr(config, "ANIMATION_VIDEO_STDERR_KEEP_BYTES", 40)
    path = tmp_path / "whole.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=25:duration=6",
                    "-c:v", "mpeg4", "-q:v", "2", "-movflags", "+faststart", "-y", str(path)], check=True, capture_output=True)
    data = path.read_bytes()
    pic = images.save_video(data[:len(data) // 2], tmp_path)
    tail = images._keep_tail
    kept: list[bytes] = []

    def spy(pipe, keep, out):
        tail(pipe, keep, out)
        kept.extend(out)

    monkeypatch.setattr(images, "_keep_tail", spy)
    motion = images.animation_frames(pic, tmp_path)
    assert motion.broken and kept and 0 < len(kept[0]) <= 40


@FFMPEG
def test_a_still_video_keeps_one_picture_not_hundreds(tmp_path, monkeypatch):
    """静止的画面：和上一帧一字节不差的复用上一帧的 JPEG，30 秒 300 帧攒下的只有几张。
    用 mjpeg（每帧单独压，同样的画面解出来一样）；mpeg4 的预测帧解出来每帧差一点点，不是一字节不差。"""
    pic = _mp4(tmp_path, "smptebars=size=320x240:rate=10:duration=30", "-c:v", "mjpeg", "-q:v", "3")
    scan, kept = images._scan_video, []

    def spy(file, span):
        out = scan(file, span)
        kept.extend(out[0])
        return out

    monkeypatch.setattr(images, "_scan_video", spy)
    motion = images.animation_frames(pic, tmp_path)

    assert len(kept) >= 300 and len({id(data) for data in kept}) <= 3
    assert not motion.truncated and motion.duration_ms == motion.seen_ms == 30000


@FFMPEG
def test_kept_frames_have_a_byte_cap(tmp_path, monkeypatch):
    """攒的 JPEG 到了 ANIMATION_VIDEO_KEEP_MAX_BYTES 就停：用已读到的，照实说只看了前面（是到了上限，不是坏了）。"""
    pic = _mp4(tmp_path, "testsrc=size=160x120:rate=10:duration=5")
    monkeypatch.setattr(config, "ANIMATION_VIDEO_KEEP_MAX_BYTES", 20_000)

    text, [url] = _look(tmp_path, pic)

    motion = images.animation_frames(pic, tmp_path)
    assert motion.truncated and not motion.broken and 0 < motion.seen_ms < 5000 and motion.duration_ms == 5000
    assert f"这段太长，只看了前面 {images.seconds(motion.seen_ms)} 秒" in text


@FFMPEG
def test_a_long_video_is_only_looked_at_up_front_and_says_so(tmp_path, monkeypatch):
    pic = _mp4(tmp_path, "testsrc=size=64x64:rate=4:duration=2")
    monkeypatch.setattr(config, "ANIMATION_VIDEO_MAX_SECONDS", 1)

    text, urls = _look(tmp_path, pic)

    assert len(urls) == 1 and "（2 秒）" in text and "只看了前面 1 秒" in text
    motion = images.animation_frames(pic, tmp_path)
    assert motion.truncated and motion.seen_ms == 1000 and motion.duration_ms == 2000 and max(motion.at) <= 1000


@FFMPEG
def test_video_scan_has_a_time_limit(tmp_path, monkeypatch):
    """到点时一帧也没读到：照实报没看成。"""
    pic = _mp4(tmp_path, "testsrc=size=64x64:rate=4:duration=2")
    monkeypatch.setattr(config, "ANIMATION_VIDEO_SCAN_TIMEOUT_SECONDS", 0.001)
    with pytest.raises(OSError, match="动图视频解码失败.*一帧也没取出来"):
        images.animation_frames(pic, tmp_path)


def _long_video(tmp_path) -> dict:
    """30 秒、每帧 320×240（RGB 23 万字节，比管道的缓冲大得多，被杀时管道里只会剩半帧）。"""
    return _mp4(tmp_path, "testsrc=size=320x240:rate=10:duration=30")


@FFMPEG
def test_a_slow_scan_keeps_what_it_read_and_says_so(tmp_path, monkeypatch):
    """扫到时限不再整段作废：用已读到的，照实说只看了前面（和超过上限同一个说法）。"""
    pic = _long_video(tmp_path)
    thumb = glance.thumb

    def slow(img):
        time.sleep(0.02)  # 每帧慢一点：30 秒的扫不完 0.5 秒
        return thumb(img)

    monkeypatch.setattr(glance, "thumb", slow)
    monkeypatch.setattr(config, "ANIMATION_VIDEO_SCAN_TIMEOUT_SECONDS", 0.5)

    text, [url] = _look(tmp_path, pic)

    assert "（30 秒）" in text and "这段太长，只看了前面" in text


@FFMPEG
def test_killed_halfway_through_a_frame_keeps_the_frames_before(tmp_path, monkeypatch):
    """第 3 帧读完头、正读画面时到点被杀：只读到半帧，那帧不要，前两帧照用。"""
    pic = _long_video(tmp_path)
    monkeypatch.setattr(config, "ANIMATION_VIDEO_SCAN_TIMEOUT_SECONDS", 0.5)
    real, calls, halves = images._read_ppm, [], []

    class Stalled:
        """读完头再停住，等 ffmpeg 被杀了才读画面。"""
        def __init__(self, pipe):
            self.pipe = pipe

        def readline(self, size):
            return self.pipe.readline(size)

        def read(self, size):
            time.sleep(1.0)
            return self.pipe.read(size)

    def read(pipe, edge):
        calls.append(1)
        try:
            return real(Stalled(pipe) if len(calls) == 3 else pipe, edge)
        except ValueError as e:
            halves.append(str(e))
            raise

    monkeypatch.setattr(images, "_read_ppm", read)
    motion = images.animation_frames(pic, tmp_path)

    assert halves == ["画面没读完"]
    assert motion.truncated and not motion.broken and motion.seen_ms == 200 and motion.duration_ms == 30000
    assert set(motion.at) <= {0, 100} and len(_cells(motion)) == len(motion.at)


@FFMPEG
def test_the_timer_firing_right_after_the_last_frame_is_not_a_timeout(tmp_path, monkeypatch):
    """计时器竞态：读到最后（EOF）之后、取消计时器之前正好到点，被当成超时。截没截断按读到的帧数算，读全了就是读全了。"""
    pic = _mp4(tmp_path, "testsrc=size=64x64:rate=4:duration=2")
    fired = []

    class Timer:
        def __init__(self, seconds, fn):
            self.fn = fn

        def start(self):
            fired.append(self.fn)

        def cancel(self):
            pass

    real = images._read_ppm

    def read(pipe, edge):
        got = real(pipe, edge)
        if got is None:
            fired[0]()  # 正好在读完、还没取消时到点
        return got

    monkeypatch.setattr(images.threading, "Timer", Timer)
    monkeypatch.setattr(images, "_read_ppm", read)
    motion = images.animation_frames(pic, tmp_path)

    assert not motion.truncated and motion.duration_ms == motion.seen_ms == 2000


@FFMPEG
def test_broken_video_is_reported_as_an_image_error(tmp_path):
    pic = images.save_video(b"\0\0\0\x18ftypmp42" + b"\0" * 64, tmp_path)
    with pytest.raises(OSError, match="动图视频解码失败"):
        Eyes(Capture(), tmp_path).look(pic)
