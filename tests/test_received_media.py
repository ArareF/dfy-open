"""收到的图和视频按字节认（images.receive）：看图模型不收的图转成 WebP，不是 MP4 的视频转成 MP4。"""

import io
import shutil
import subprocess

import pillow_heif
import pytest
from PIL import Image

from dfy import config, images

RED = Image.new("RGB", (64, 48), (200, 30, 30))


def _bytes(picture, fmt):
    out = io.BytesIO()
    picture.save(out, fmt)
    return out.getvalue()


@pytest.mark.parametrize("fmt", ["BMP", "TIFF", "AVIF"])
def test_pictures_the_model_cannot_take_become_webp(tmp_path, fmt):
    got = images.receive(_bytes(RED, fmt), tmp_path)
    assert got["type"] == "image/webp" and got["file"].endswith(".webp")
    with Image.open(tmp_path / got["file"]) as saved:
        assert saved.size == (64, 48)


def test_heic_is_a_picture_not_a_video(tmp_path):
    out = io.BytesIO()
    pillow_heif.from_pillow(RED).save(out, format="HEIF")
    assert not images.is_mp4(out.getvalue())  # 同一种盒子，主品牌认出来是图
    assert images.receive(out.getvalue(), tmp_path)["type"] == "image/webp"


def test_see_through_stays_see_through_and_known_ones_are_kept_as_is(tmp_path):
    got = images.receive(_bytes(Image.new("RGBA", (8, 8), (0, 0, 255, 100)), "TIFF"), tmp_path)
    with Image.open(tmp_path / got["file"]) as saved:
        assert saved.mode == "RGBA" and saved.getpixel((0, 0))[3] < 255
    png = _bytes(RED, "PNG")
    got = images.receive(png, tmp_path)
    assert got["type"] == "image/png" and (tmp_path / got["file"]).read_bytes() == png


def test_huge_picture_is_shrunk_to_what_the_model_takes(tmp_path):
    got = images.receive(_bytes(Image.new("RGB", (20000, 10), (1, 2, 3)), "BMP"), tmp_path)  # WebP 一边最多 16383
    with Image.open(tmp_path / got["file"]) as saved:
        assert max(saved.size) == config.IMAGE_MAX_SIDE


def test_unknown_bytes_are_not_opened(tmp_path):
    assert images.receive(b"%PDF-1.4 hello", tmp_path) is None
    assert images.receive(_bytes(RED, "PCX"), tmp_path) is None  # Pillow 认得、没点名的格式也不打开


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="没装 ffmpeg")
@pytest.mark.parametrize("name, codec", [("a.webm", "libvpx-vp9"), ("a.mov", "mpeg4")])
def test_videos_end_up_as_mp4_the_board_can_read(tmp_path, name, codec):
    src = tmp_path / name
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=63x47:rate=10:duration=1",
                    "-c:v", codec, str(src)], check=True)  # 奇数边长：转 MP4 时要补成偶数
    got = images.receive(src.read_bytes(), tmp_path)
    assert got["type"] == "video/mp4" and images.is_mp4((tmp_path / got["file"]).read_bytes())
    assert images.video_frames(got, tmp_path).duration_ms == 1000
