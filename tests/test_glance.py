"""分镜（dfy/glance.py）：挑帧抓得到一闪而过和小地方的变化、只合并挨着的同样画面；拼图不超像素、说明条在格子上方不被截；
按输入命名、已经在的不重画。窥屏的全景：编号贴在窗口露出来的地方、焦点换色、鼠标画圈和环，不超像素，同样输入同名；
焦点图每格不比全景糊。"""

import io
import math
import random
import re
import struct
import threading
import zlib
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

from dfy import config, glance

FLASH = range(40, 45)  # 3 秒、每秒 20 帧，2.00～2.25 秒一闪而过的那几帧


def _clip():
    """合成的一段：灰底上一个黑块从左走到右，2.00～2.25 秒换成白底大黑叉。"""
    frames = []
    for i in range(60):
        if i in FLASH:
            img = Image.new("RGB", (64, 64), "white")
            draw = ImageDraw.Draw(img)
            draw.line((0, 0, 63, 63), fill="black", width=8)
            draw.line((0, 63, 63, 0), fill="black", width=8)
        else:
            img = Image.new("RGB", (64, 64), (128, 128, 128))
            x = round(i * 48 / 59)
            ImageDraw.Draw(img).rectangle((x, 24, x + 15, 39), fill="black")
        frames.append(img)
    return frames, [i * 50 for i in range(60)]


def _grays(levels):
    return [glance.thumb(Image.new("L", (16, 16), level)) for level in levels]


SKIN, PUPIL = (230, 190, 170), (40, 30, 30)
EYE = (620, 350, 659, 369)  # 1280×720 上 40×20，正好压在比画面的小块的交界上（最难量到的位置）


def _eye(opened: bool) -> Image.Image:
    img = Image.new("RGB", (1280, 720), SKIN)
    if opened:
        ImageDraw.Draw(img).rectangle(EYE, fill=PUPIL)
    return img


def _subtitle(text: str) -> Image.Image:
    img = Image.new("RGB", (1280, 720), (20, 30, 60))
    draw = ImageDraw.Draw(img)
    draw.ellipse((300, 100, 900, 500), fill=(90, 120, 60))
    draw.text((640, 660), text, fill="white", font=ImageFont.load_default(size=36), anchor="mm")
    return img


def _noisy(rng: random.Random) -> Image.Image:
    """1280×720 的灰，每个像素每个通道随机 ±2。"""
    bands = [Image.frombytes("L", (1280, 720), rng.randbytes(1280 * 720)).point(lambda v: v % 5) for _ in range(3)]
    return ImageChops.add(Image.new("RGB", (1280, 720), (126, 126, 126)), Image.merge("RGB", bands))


# ---- 挑帧 ----

def test_thumb_is_small_rgb_and_diff_is_zero_to_one():
    small = glance.thumb(Image.new("RGB", (300, 200), "red"))
    edge = config.GLANCE_THUMB_EDGE
    assert small.mode == "RGB" and small.size == (edge, edge)
    black, white = _grays([0, 255])
    assert glance.diff(black, black) == 0 and glance.diff(black, white) == pytest.approx(1)
    # 红和绿亮度一样（灰度小图分不出），彩色的分得出
    red, green = Image.new("RGB", (50, 50), (255, 0, 0)), Image.new("RGB", (50, 50), (0, 130, 0))
    assert red.convert("L").getpixel((0, 0)) == green.convert("L").getpixel((0, 0))
    assert glance.diff(glance.thumb(red), glance.thumb(green)) > config.ANIMATION_NEW_MIN


def test_diff_is_the_block_that_changed_most():
    blocks = config.GLANCE_DIFF_BLOCKS
    base = Image.new("RGB", (1280, 720), (128, 128, 128))
    spot = base.copy()
    ImageDraw.Draw(spot).rectangle((0, 0, 1280 // blocks - 1, 720 // blocks - 1), fill=(255, 255, 255))  # 正好一块
    a, b = glance.thumb(base), glance.thumb(spot)
    mean = sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3 / 255
    assert mean == pytest.approx(127 / 255 / blocks ** 2, rel=0.05)  # 整张平均：只有一块那么多
    assert glance.diff(a, b) == pytest.approx(127 / 255, abs=0.01)  # 按块取最大：整块的差


def test_thumb_of_big_transparent_frame(monkeypatch):
    monkeypatch.setattr(config, "BOARD_TRANSPARENT_FILL", (10, 200, 10))
    img = Image.new("RGBA", (4000, 4000), (0, 0, 0, 0))
    img.paste((200, 0, 0, 255), (2000, 0, 4000, 4000))  # 右半不透明的红，左半透明
    small = glance.thumb(img)
    edge = config.GLANCE_THUMB_EDGE
    assert small.mode == "RGB" and small.size == (edge, edge)
    assert small.getpixel((0, 0)) == (10, 200, 10) and small.getpixel((edge - 1, 0)) == (200, 0, 0)
    gif = Image.new("P", (300, 300), 0)
    gif.putpalette([0, 0, 0, 255, 0, 0] + [0] * 762)
    gif.info["transparency"] = 0  # 调色板图的透明色：缩之前先展开，不然只能取最近的点
    gif.paste(1, (150, 0, 300, 300))
    small = glance.thumb(gif)
    assert small.getpixel((0, 0)) == (10, 200, 10) and small.getpixel((edge - 1, 0)) == (255, 0, 0)


def test_flash_is_caught_and_timeline_is_kept():
    frames, times = _clip()
    picked = glance.pick([glance.thumb(f) for f in frames], 12, times)
    assert picked == sorted(set(picked)) and len(picked) == 12
    assert len([i for i in picked if i in FLASH]) == 1  # 一闪而过的抓到了，那几帧一模一样只占一格
    # 头尾和按时间均匀的那几格都在：连续走路不占满格子
    assert {0, 11, 23, 35, 47, 59} <= set(picked)


def test_only_neighbouring_same_pictures_merge():
    pictures = [0, 0, 0, 120, 120, 0, 0, 255, 255, 0]
    assert glance.pick(_grays(pictures), 12) == [0, 3, 5, 7, 9]  # 帧数不超过 n：挨着的一样合并，隔开的再出现
    smalls = _grays([0] * 10 + [120] * 10 + [255] * 10 + [0] * 10)
    picked = glance.pick(smalls, 12)
    assert picked == [0, 15, 23, 39]  # 头、按时间均匀落到的两种新画面、回到开头那样的结束状态
    assert glance.diff(smalls[0], smalls[39]) == 0
    assert all(glance.diff(smalls[a], smalls[b]) > 0 for a, b in zip(picked, picked[1:]))  # 挨着的两格不一样


def test_flicker_rhythm_is_kept():
    assert glance.pick(_grays([0, 0, 255, 255] * 3), 12) == [0, 2, 4, 6, 8, 10]


def test_tail_dropped_only_when_same_as_previous_pick():
    smalls = _grays([0] * 20)
    assert glance.pick(smalls, 12) == [0]  # 整段一动不动：一格
    assert glance.pick(smalls, 3) == [0]
    assert glance.pick(_grays([0] * 18 + [200, 200]), 3) == [0, 19]  # 尾帧和前面挑中的不一样：留
    # 中间亮了一点（算另一段，但不到 new_min，没补进来）又回去：尾帧和它前面最近一个挑中的（头帧）一样，不留
    smalls = _grays([100] * 10 + [104] * 5 + [100] * 10)
    assert config.GLANCE_SAME_MAX < glance.diff(smalls[0], smalls[10]) < config.ANIMATION_NEW_MIN
    assert glance.pick(smalls, 12, uniform=2) == [0]


def test_blink_is_caught():
    frames = [_eye(i not in (14, 15)) for i in range(30)]
    smalls = [glance.thumb(f) for f in frames]
    assert glance.diff(smalls[0], smalls[14]) >= config.ANIMATION_NEW_MIN
    picked = glance.pick(smalls, 12, [i * 40 for i in range(30)])
    assert picked == [0, 14, 29]  # 睁着、闭上（按新画面补进来的，不在均匀的时刻上）、又睁开


def test_subtitle_change_is_caught():
    texts = ["I will be there soon"] * 25 + ["Did you see that?"] * 7 + ["See you"] * 28
    smalls = [glance.thumb(_subtitle(t)) for t in texts]
    assert glance.diff(smalls[0], smalls[25]) >= config.ANIMATION_NEW_MIN
    picked = glance.pick(smalls, 12, [i * 100 for i in range(60)])
    assert picked == [0, 25, 59]  # 中间那句不在均匀的时刻上，是补挑进来的


def test_slight_noise_is_one_picture():
    rng = random.Random(7)
    smalls = [glance.thumb(_noisy(rng)) for _ in range(16)]
    assert max(glance.diff(smalls[0], s) for s in smalls) <= config.GLANCE_SAME_MAX
    assert glance.pick(smalls, 12) == [0]
    assert glance.pick(smalls[:8], 12) == [0]


def test_head_and_tail_are_kept():
    smalls = _grays(range(0, 200, 10))
    for n in (2, 3, 12):
        picked = glance.pick(smalls, n)
        assert picked[0] == 0 and picked[-1] == len(smalls) - 1 and len(picked) == n


def test_uniform_falls_in_the_frame_whose_time_it_is():
    smalls = _grays(range(0, 200, 20))
    assert glance.pick(smalls, 3) == [0, 4, 9]
    assert glance.pick(smalls, 3, [0, 1, 2, 3, 4, 5, 6, 7, 8, 1000]) == [0, 8, 9]  # 第 8 帧停了将近一秒
    # 目标 500 落在第 7 帧的时段（7～600）里，不是离它最近的起点（第 8 帧的 600）
    assert glance.pick(smalls, 3, [0, 1, 2, 3, 4, 5, 6, 7, 600, 1000]) == [0, 7, 9]
    with pytest.raises(ValueError):
        glance.pick(smalls, 3, list(range(9)))
    with pytest.raises(ValueError):
        glance.pick(smalls, 3, [0, 1, 2, 3, 4, 5, 6, 7, 7, 1000])  # 不严格递增
    with pytest.raises(ValueError):
        glance.pick(smalls, 3, [9, 1, 2, 3, 4, 5, 6, 7, 8, 1000])


def test_fill_spreads_out_when_everything_keeps_moving():
    """镜头一直在动（相邻帧张张都算新）：补挑不连着挑只差一两帧的，按时间打折后散开。"""
    smalls = _grays([(i * 37) % 256 for i in range(100)])  # 每帧都和前后差很多
    picked = glance.pick(smalls, 12, [i * 40 for i in range(100)])
    assert len(picked) == 12
    assert min(b - a for a, b in zip(picked, picked[1:])) >= 2


def test_a_flash_next_to_a_chosen_frame_is_still_caught_when_there_is_room():
    """一闪而过的那帧紧挨着均匀取的那格：打了折排在后面，但格子够就还是挑进来。"""
    values = [0] * 60
    values[21] = 255  # 均匀的时刻落在第 20 帧附近
    smalls = _grays(values)
    picked = glance.pick(smalls, 12, [i * 50 for i in range(60)])
    assert 21 in picked


def test_stops_when_nothing_new():
    smalls = _grays(range(60))  # 每帧亮一级：按时间均匀的取完，剩下的离最近那格都不到 new_min
    assert glance.pick(smalls, 12, [i * 50 for i in range(60)], new_min=0.05) == [0, 11, 23, 35, 47, 59]


def test_few_frames_one_frame_and_small_n():
    smalls = _grays([0, 60, 120, 180, 240])
    assert glance.pick(smalls, 12) == [0, 1, 2, 3, 4]
    assert glance.pick(smalls[:1], 12) == [0]
    assert glance.pick(smalls, 1) == [0]
    assert glance.pick(smalls, 0) == []
    assert glance.pick([], 12) == []


def test_at_label():
    assert glance.at_label(0) == "0.00s"
    assert glance.at_label(1250) == "1.25s"
    assert glance.at_label(1255) == "1.26s" and glance.at_label(1999) == "2.00s"
    assert glance.at_label(75_000) == "75.00s"
    with pytest.raises(TypeError):
        glance.at_label(1.5)
    with pytest.raises(TypeError):
        glance.at_label(True)
    with pytest.raises(ValueError):
        glance.at_label(-1)


# ---- 拼图 ----

COLORS = [(200, 30, 30), (30, 200, 30), (30, 30, 200), (200, 200, 30), (200, 30, 200), (30, 200, 200),
          (150, 90, 20), (20, 90, 150), (90, 20, 150), (150, 20, 90), (90, 150, 20), (20, 150, 90)]


def _box(img, color):
    """board 里纯 color 那块的范围，并核对这块里全是这个颜色（说明没压到画面上）。"""
    r, g, b = ImageChops.difference(img, Image.new("RGB", img.size, color)).split()
    box = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 * (v == 0)).getbbox()
    assert box, f"没找到颜色 {color}"
    assert img.crop(box).getcolors() == [((box[2] - box[0]) * (box[3] - box[1]), color)]
    return box


def _text_rows(img, box):
    """box 正上方一条说明条里有没有白字。"""
    strip = img.crop((box[0], box[1] - config.BOARD_LABEL_HEIGHT, box[2], box[1])).convert("L")
    return strip.getextrema()[1] > 200


def _strip(label, width):
    """照 board 的画法单独画一条说明，用来逐像素对。"""
    strip = Image.new("RGB", (width, config.BOARD_LABEL_HEIGHT), config.BOARD_BACKGROUND)
    font = ImageFont.load_default(size=config.BOARD_FONT_SIZE)
    ImageDraw.Draw(strip).text((config.BOARD_GAP, config.BOARD_LABEL_HEIGHT // 2), label,
                               fill=config.BOARD_TEXT_COLOR, font=font, anchor="lm")
    return strip


def _label_above(img, box, label, width):
    above = img.crop((box[0], box[1] - config.BOARD_LABEL_HEIGHT, box[0] + width, box[1]))
    return ImageChops.difference(above, _strip(label, width)).getbbox() is None


def _min_width(labels):
    font = ImageFont.load_default(size=config.BOARD_FONT_SIZE)
    return max(font.getlength(label) for label in labels) + 2 * config.BOARD_GAP


def test_board_labels_sit_above_cells():
    cells = [Image.new("RGB", (200, 120), color) for color in COLORS]
    labels = [f"{i * 0.25:.2f}s" for i in range(12)]
    out = glance.board(cells, labels)
    boxes = [_box(out, color) for color in COLORS]
    assert all(b[2] - b[0] == 200 and b[3] - b[1] == 120 for b in boxes)  # 没超上限就不缩
    for box in boxes:
        assert _text_rows(out, box)
    # 说明条和画面不重叠：每一格的画面里没有字（_box 已核对纯色），格子互不重叠
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
    cols = len({b[0] for b in boxes})
    assert cols == 3 and len({b[1] for b in boxes}) == 4  # 12 个 5:3 的格子：4 列连说明条宽过 16:9，排成 3 列 4 行
    low, high = config.BOARD_ASPECT_RANGE
    assert low <= out.width / out.height <= high


def test_board_labels_match_their_cells_in_order():
    cells = [Image.new("RGB", (200, 120), color) for color in COLORS]
    labels = [f"#{k} c{k * 7 % 12}" for k in range(12)]  # 每条字不一样
    out = glance.board(cells, labels)
    boxes = [_box(out, color) for color in COLORS]
    # 按位置读：从上到下、从左到右，正好是传进去的顺序
    assert sorted(range(12), key=lambda k: (boxes[k][1], boxes[k][0])) == list(range(12))
    for k, box in enumerate(boxes):
        assert _label_above(out, box, labels[k], 200)
        assert not _label_above(out, box, labels[(k + 1) % 12], 200)


def test_board_stays_within_pixels():
    cells = [Image.new("RGB", (1280, 720), color) for color in COLORS]
    labels = [f"#{i}" for i in range(12)]
    out = glance.board(cells, labels)
    assert out.width * out.height <= config.BOARD_MAX_PIXELS
    assert out.width * out.height > config.BOARD_MAX_PIXELS * 0.9  # 缩到正好，不白白缩太多
    boxes = [_box(out, color) for color in COLORS]
    for box, label in zip(boxes, labels):
        assert _label_above(out, box, label, box[2] - box[0])
    small = glance.board(cells[:3], ["a", "b", "c"], max_pixels=200_000)
    assert small.width * small.height <= 200_000
    assert len([_box(small, color) for color in COLORS[:3]]) == 3


def test_board_slot_is_wide_enough_for_its_label():
    labels = ["12345.67s", "1.00s", "2.00s"]
    width = math.ceil(_min_width(labels))
    wide = _strip(labels[0], 1000)  # 不截的样子：字全在最小格宽以内
    assert wide.crop((width, 0, 1000, config.BOARD_LABEL_HEIGHT)).getcolors() == [
        ((1000 - width) * config.BOARD_LABEL_HEIGHT, config.BOARD_BACKGROUND)]
    cells = [Image.new("RGB", (20, 60), color) for color in COLORS[:3]]  # 比说明窄得多
    out = glance.board(cells, labels)
    boxes = [_box(out, color) for color in COLORS[:3]]
    for box, label in zip(boxes, labels):
        assert box[2] - box[0] == 20  # 画面原样，格位右边补底色
        assert _label_above(out, box, label, width)
    xs = sorted(b[0] for b in boxes if b[1] == boxes[0][1])
    assert len(xs) > 1 and all(b - a >= width + config.BOARD_GAP for a, b in zip(xs, xs[1:]))  # 隔壁格从说明的右边以外开始
    # 要缩时只缩画面：说明条和最小格宽不缩
    big = [Image.new("RGB", (400, 400), color) for color in COLORS[:3]]
    shrunk = glance.board(big, labels, max_pixels=25_000)
    assert shrunk.width * shrunk.height <= 25_000
    for box, label in zip([_box(shrunk, c) for c in COLORS[:3]], labels):
        assert box[2] - box[0] < width and _label_above(shrunk, box, label, width)


def test_board_takes_cells_of_different_sizes():
    sizes = [(300, 100), (100, 300), (50, 50)]
    cells = [Image.new("RGB", size, color) for size, color in zip(sizes, COLORS)]
    out = glance.board(cells, ["w-1 12s", "w-1 18s", "w-2 27s"])
    for size, color in zip(sizes, COLORS):
        box = _box(out, color)
        assert (box[2] - box[0], box[3] - box[1]) == size  # 原样大小，贴在格位左上角
        assert _text_rows(out, box)
    shrunk = glance.board(cells, ["1", "2", "3"], max_pixels=60_000)
    assert shrunk.width * shrunk.height <= 60_000
    widths = [(_box(shrunk, c)[2] - _box(shrunk, c)[0]) for c in COLORS[:3]]
    assert widths[0] == pytest.approx(3 * widths[1], abs=2)  # 同一个比例缩，相对大小不变


def test_board_groups_start_new_rows_and_size_their_own_rows():
    sizes = [(600, 400), (600, 400), (100, 60), (100, 60), (100, 60)]
    cells = [Image.new("RGB", size, color) for size, color in zip(sizes, COLORS)]
    labels = ["w1 0.0s", "w1 1.0s", "w2 2.0s", "w2 3.0s", "w2 4.0s"]
    grouped = glance.board(cells, labels, max_pixels=400_000, groups=["w1", "w1", "w2", "w2", "w2"])
    plain = glance.board(cells, labels, max_pixels=400_000)
    assert grouped.width * grouped.height <= 400_000 and plain.width * plain.height <= 400_000
    g = [_box(grouped, c) for c in COLORS[:5]]
    p = [_box(plain, c) for c in COLORS[:5]]
    assert min(b[1] for b in g[2:]) >= max(b[3] for b in g[:2])  # 第二组从新的一行开始
    assert g[2][0] == config.BOARD_GAP  # 贴着左边
    # 小格那一行的格位按小格定：同样的上限下比所有格位一样大时缩得少
    assert g[2][2] - g[2][0] > p[2][2] - p[2][0]
    for box, label in zip(g, labels):
        assert _label_above(grouped, box, label, math.ceil(_min_width(labels)))
    four = [Image.new("RGB", (200, 120), color) for color in COLORS[:4]]
    split = [_box(glance.board(four, list("abcd"), groups=[0, 0, 0, 1]), c) for c in COLORS[:4]]
    assert split[3][1] > split[2][1] and split[3][0] == config.BOARD_GAP
    with pytest.raises(ValueError):
        glance.board(four, list("abcd"), groups=[0, 1, 0, 1])  # 同一组要挨着
    with pytest.raises(ValueError):
        glance.board(four, list("abcd"), groups=[0, 0, 1])


def test_board_with_groups_prefers_less_shrinking():
    """窥屏复核（11-10）：4+4 两组的焦点图排 3 列时每组第二行只有一格、画面只占一半；缩放比例算进打分后排 2 列。"""
    sizes = [(1200, 1000)] * 4 + [(1711, 987)] * 4
    labels = [f"#2 10:02:{k:02d}" for k in range(8)]
    rows, (s, width, height, _) = glance._plan(sizes, labels, None, [0] * 4 + [1] * 4)
    assert [len(r) for r in rows] == [2, 2, 2, 2]
    assert sum(int(w * s) * int(h * s) for w, h in sizes) / (width * height) > 0.75


@pytest.mark.parametrize("n, size, cols", [(12, (480, 270), 3), (12, (1920, 1080), 3), (8, (320, 320), 4),
                                           (5, (640, 360), 2), (6, (270, 480), 4), (3, (1280, 720), 2),
                                           (12, (900, 300), 3)])
def test_board_columns_without_groups_stay_as_before(n, size, cols):
    """动图分镜（不分组、格子一样大）：缩放比例加进打分以后列数和以前一样（改之前量过 108 种，一种没变）。"""
    rows, _ = glance._plan([size] * n, [f"{k}.00s" for k in range(n)], None, None)
    assert max(len(r) for r in rows) == cols


def test_board_refuses_when_too_small():
    cells = [Image.new("RGB", (200, 120), color) for color in COLORS[:4]]
    with pytest.raises(ValueError):
        glance.board(cells, list("abcd"), max_pixels=500)  # 连缝和说明条都装不下
    with pytest.raises(ValueError):
        glance.board([Image.new("RGB", (2000, 2), "red")], ["a"], max_pixels=10_000)  # 要缩到不到 1 像素高


def test_board_with_transparency_and_bad_labels(monkeypatch):
    monkeypatch.setattr(config, "BOARD_TRANSPARENT_FILL", (10, 200, 10))  # 别和白字混在一起
    clear = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    box = _box(glance.board([clear], ["0.00s"]), (10, 200, 10))
    assert (box[2] - box[0], box[3] - box[1]) == (40, 40)
    for bad in ["零秒", "a\nb", "a\tb"]:
        with pytest.raises(ValueError):
            glance.board([clear], [bad])
    with pytest.raises(ValueError):
        glance.board([clear, clear], ["0.00s"])
    with pytest.raises(ValueError):
        glance.board([], [])


def _jpeg(size, color) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, "JPEG", quality=95)
    return data.getvalue()


def test_board_drafts_lazy_jpeg():
    raw = _jpeg((2400, 1600), COLORS[0])
    lazy = Image.open(io.BytesIO(raw))
    out = glance.board([lazy], ["0.00s"], max_pixels=120_000)
    assert out.width * out.height <= 120_000
    assert lazy.size[0] < 2400  # 按 1/2～1/8 先解小了，没在原尺寸上解码
    with Image.open(io.BytesIO(raw)) as same:
        full = glance.board([same.convert("RGB")], ["0.00s"], max_pixels=120_000)
    assert full.size == out.size


def test_encode_uses_jpeg_quality(monkeypatch):
    img = Image.effect_noise((200, 200), 40).convert("RGB")
    monkeypatch.setattr(config, "BOARD_JPEG_QUALITY", 95)
    fine = glance.encode(img, "jpg")
    monkeypatch.setattr(config, "BOARD_JPEG_QUALITY", 20)
    rough = glance.encode(img, "jpg")
    assert len(rough) < len(fine)
    with Image.open(io.BytesIO(rough)) as im:
        assert im.format == "JPEG"
    with pytest.raises(ValueError):
        glance.encode(img, "bmp")


# ---- 命名和存盘 ----

def test_derived_name_follows_inputs(monkeypatch):
    inputs = {"source": "a" * 64 + ".gif", "frames": [0, 11, 23]}
    name = glance.derived_name("animation", inputs)
    assert re.fullmatch(r"[0-9a-f]{64}\.(png|jpg|webp|gif)", name) and name.endswith(".jpg")
    assert glance.derived_name("animation", {"frames": [0, 11, 23], "source": "a" * 64 + ".gif"}) == name
    assert glance.derived_name("animation", {**inputs, "frames": [0, 11, 24]}) != name
    assert glance.derived_name("peek_focus", inputs) != name
    assert glance.derived_name("animation", inputs, "png") == name[:-3] + "png"
    assert glance.derived_name("animation", {"title": "窗口"}) == glance.derived_name("animation", {"title": "窗口"})
    monkeypatch.setattr(config, "BOARD_LAYOUT_VERSION", config.BOARD_LAYOUT_VERSION + 1)
    assert glance.derived_name("animation", inputs) != name
    monkeypatch.undo()
    assert glance.derived_name("animation", inputs) == name
    with pytest.raises(ValueError):
        glance.derived_name("animation", inputs, "mp4")


@pytest.mark.parametrize("constant, value", [
    ("BOARD_GAP", 5), ("BOARD_LABEL_HEIGHT", 30), ("BOARD_FONT_SIZE", 20), ("BOARD_ASPECT_RANGE", (1.0, 2.0)),
    ("BOARD_BACKGROUND", (0, 0, 0)), ("BOARD_TEXT_COLOR", (250, 250, 250)), ("BOARD_TRANSPARENT_FILL", (0, 0, 0)),
    ("BOARD_JPEG_QUALITY", 90), ("GLANCE_THUMB_EDGE", 32), ("GLANCE_DIFF_BLOCKS", 8), ("GLANCE_SAME_MAX", 0.02),
    ("PEEK_MISSING_CELL", (300, 200)), ("PEEK_MISSING_TEXT", "missing"),  # 焦点图里打不开的那张换成的占位格
])
def test_derived_name_follows_look_constants(monkeypatch, constant, value):
    inputs = {"source": "x.gif"}
    name = glance.derived_name("animation", inputs)
    monkeypatch.setattr(config, constant, value)
    assert glance.derived_name("animation", inputs) != name  # 改了值就换名字，不用记得加版本号


def test_derived_name_wants_str_keys():
    with pytest.raises(TypeError):
        glance.derived_name("animation", {1: "a"})  # json 会把 1 和 "1" 写成同一个键
    with pytest.raises(TypeError):
        glance.derived_name("animation", {"marks": [{"w": 1, 2: "b"}]})
    with pytest.raises(ValueError):
        glance.derived_name("animation", {"at": float("nan")})
    assert glance.derived_name("animation", {"1": "a"})


def _cells_loader(calls, sizes=((200, 120), (200, 120))):
    def load():
        calls.append(1)
        return [Image.new("RGB", size, color) for size, color in zip(sizes, COLORS)]
    return load


def test_render_draws_once_and_reuses(tmp_path):
    root = tmp_path / "web"
    calls = []
    first = glance.render("animation", {"source": "x.gif"}, ["0.00s", "1.00s"], _cells_loader(calls), root)
    assert set(first) == {"file", "type"} and first["type"] == "image/jpeg"  # 不带字节数
    path = root / first["file"]
    assert path.stat().st_size > 0 and calls == [1]
    before = path.read_bytes()

    def boom():
        raise AssertionError("文件已经在，不该再解码")

    assert glance.render("animation", {"source": "x.gif"}, ["0.00s", "1.00s"], boom, root) == first
    assert path.read_bytes() == before
    path.write_bytes(b"")  # 写到一半断掉留下的空文件不算
    assert glance.render("animation", {"source": "x.gif"}, ["0.00s", "1.00s"], _cells_loader(calls), root) == first
    assert path.stat().st_size > 0 and calls == [1, 1]


def test_render_without_writing_only_names(tmp_path):
    root = tmp_path / "web"

    def boom():
        raise AssertionError("回放不调 load_cells")

    dry = glance.render("animation", {"source": "x.gif"}, ["0.00s", "1.00s"], boom, root, write=False)
    assert not root.exists()
    calls = []
    real = glance.render("animation", {"source": "x.gif"}, ["0.00s", "1.00s"], _cells_loader(calls), root)
    assert dry == real


def test_render_name_follows_labels_pixels_groups(tmp_path):
    def name(**kw):
        args = {"labels": ["0.00s", "1.00s"], **kw}
        labels = args.pop("labels")
        return glance.render("peek_focus", {"segs": ["a.png"]}, labels, None, tmp_path, write=False, **args)["file"]

    base = name()
    assert name(max_pixels=config.BOARD_MAX_PIXELS) == base  # 没给就是 BOARD_MAX_PIXELS 的值
    assert name(labels=["0.00s", "2.00s"]) != base
    assert name(max_pixels=500_000) != base
    assert name(groups=[0, 1]) != base and name(groups=[0, 0]) != base
    assert name(ext="png")[:64] == base[:64] and name(ext="png").endswith(".png")
    with pytest.raises(ValueError):
        name(labels=["零"])
    with pytest.raises(ValueError):
        name(groups=[0])


def test_render_closes_lazy_cells(tmp_path):
    opened = []

    def load():
        opened.extend(Image.open(io.BytesIO(_jpeg((640, 360), color))) for color in COLORS[:2])
        return opened

    glance.render("animation", {"source": "y.mp4"}, ["0.00s", "1.00s"], load, tmp_path)
    assert len(opened) == 2
    for im in opened:
        with pytest.raises(ValueError):
            im.getpixel((0, 0))  # 用完关掉了


def test_save_does_not_rewrite(tmp_path):
    name = glance.derived_name("animation", {"source": "x"})
    first = glance.save(Image.new("RGB", (40, 30), "red"), name, tmp_path / "web")
    path = tmp_path / "web" / name
    assert first == {"file": name, "type": "image/jpeg"}
    before = path.read_bytes()
    again = glance.save(Image.new("RGB", (80, 60), "blue"), name, tmp_path / "web")
    assert again == first and path.read_bytes() == before
    assert not list((tmp_path / "web").glob("*.partial"))
    with Image.open(path) as im:
        assert im.format == "JPEG" and im.size == (40, 30)
    path.write_bytes(b"")
    glance.save(Image.new("RGB", (80, 60), "blue"), name, tmp_path / "web")
    with Image.open(path) as im:
        assert im.size == (80, 60)  # 空文件不算存好了
    with pytest.raises(ValueError):
        glance.save(Image.new("RGB", (4, 4)), "../" + name, tmp_path)


@pytest.mark.parametrize("ext, mime, fmt", [
    ("jpg", "image/jpeg", "JPEG"), ("png", "image/png", "PNG"), ("webp", "image/webp", "WEBP"), ("gif", "image/gif", "GIF"),
])
def test_save_suffix_decides_format(tmp_path, ext, mime, fmt):
    name = glance.derived_name("animation", {"source": "x"}, ext)
    assert glance.save(Image.new("RGB", (40, 30), "red"), name, tmp_path) == {"file": name, "type": mime}
    with Image.open(tmp_path / name) as im:
        assert im.format == fmt and im.size == (40, 30)


def test_save_from_two_threads_at_once(tmp_path, monkeypatch):
    name = glance.derived_name("animation", {"source": "x"})
    gate = threading.Barrier(2)
    replace = Path.replace
    partials = []

    def together(self, target):
        partials.append(self.name)
        gate.wait(timeout=5)  # 两个线程都写好了自己的 .partial，再一起换名
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", together)
    errors, results = [], []

    def run():
        try:
            results.append(glance.save(Image.new("RGB", (40, 30), "red"), name, tmp_path))
        except Exception as e:  # 交给主线程断言
            errors.append(e)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(results) == 2
    assert len(set(partials)) == 2  # 各写各的 .partial，不互相盖
    with Image.open(tmp_path / name) as im:
        assert im.size == (40, 30)
    assert not list(tmp_path.glob("*.partial"))


def broken_png(width=64, height=64) -> bytes:
    """文件头读得出、第二个数据块的类型坏了的 PNG（看图、看群的测试用）：
    通道按文件头收下，Pillow 解的时候抛 SyntaxError，不是 OSError。"""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    raw = b"".join(b"\x00" + bytes([x % 256, 80, 120] * width) for x in range(height))
    comp = zlib.compress(raw)
    half = len(comp) // 2
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", comp[:half]) + struct.pack(">I", len(comp) - half) + b"\x00\x01\x02\x03" + comp[half:]
            + b"\x00\x00\x00\x00" + chunk(b"IEND", b""))
