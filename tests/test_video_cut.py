"""现截（plugins/video.py 的 Cut、Ffmpeg、shots_board）：细看、听都从流里只截她要的那几秒。
真跑 ffmpeg 的几条用 lavfi 在本地造一段片子，没装 ffmpeg 就跳过；别的用 FakeCut，不出网。"""

import base64
import io
import shutil
import subprocess

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from plugins import common, video
from plugins.video import CutError, Ffmpeg, shots_board, shots_line, spec

from .outside import CUT_H, CUT_W, FakeCut, color_at

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="没装 ffmpeg")
COLORS = {"red": (255, 0, 0), "green": (0, 128, 0), "blue": (0, 0, 255)}
STREAM = {"url": "https://cdn.example/v.mp4", "headers": {"Referer": "https://example/"}}


class Oops(RuntimeError):
    pass


@pytest.fixture
def clip(tmp_path):
    """一段 6 秒的片子：红、绿、蓝各 2 秒，带 440Hz 的声音。"""
    path = tmp_path / "clip.mp4"
    colors = [f"color={c}:s=160x90:d=2:r=10" for c in COLORS]
    args = ["ffmpeg", "-v", "error", "-y"]
    for c in colors:
        args += ["-f", "lavfi", "-i", c]
    args += ["-f", "lavfi", "-i", "sine=frequency=440:duration=6",
             "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]", "-map", "3:a",
             "-c:v", "mpeg4", "-g", "10", "-c:a", "aac", "-shortest", str(path)]
    subprocess.run(args, check=True, capture_output=True)
    return {"url": str(path), "headers": {}}


def _center(jpeg: bytes) -> tuple[int, int, int]:
    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    return img.getpixel((img.width // 2, img.height // 2))


def _near(got, want, tol: int = 40) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(got, want))


@needs_ffmpeg
def test_ffmpeg_cuts_the_frame_at_that_second(clip):
    cut = Ffmpeg(protocols="file")  # 本地造的片子走 file；真用时只许 https
    for at, color in ((1, "red"), (3, "green"), (5, "blue")):
        assert _near(_center(cut.shot(clip, at)), COLORS[color]), at
    with pytest.raises(CutError, match="没截到画面"):  # 过了结尾：截到的是空的
        cut.shot(clip, 99)


@needs_ffmpeg
def test_ffmpeg_cuts_a_stretch_of_sound(clip):
    data = Ffmpeg(protocols="file").sound(clip, 1, 2)
    assert data.startswith(b"OggS")
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
                         input=data, capture_output=True, check=True).stdout
    assert abs(len(pcm) / (16000 * 2) - 2) < 0.1  # 截的是 2 秒


@needs_ffmpeg
def test_ffmpeg_only_reads_https(clip):
    with pytest.raises(CutError, match="not on whitelist"):
        Ffmpeg().shot(clip, 1)


def test_ffmpeg_is_capped_by_the_steps_time_and_says_why(monkeypatch):
    runs = []

    def run(args, **kw):
        runs.append((args, kw))
        raise subprocess.TimeoutExpired(args, kw["timeout"])

    monkeypatch.setattr(video.subprocess, "run", run)
    with pytest.raises(CutError, match="截画面超时了"):
        Ffmpeg().shot(STREAM, 30)
    args, kw = runs[0]
    assert kw["timeout"] == video.SHOT_SECONDS
    # 只许 https、-ss 在 -i 前面、带上流要的请求头
    assert args[args.index("-protocol_whitelist") + 1] == "https,tls,tcp"
    assert args.index("-ss") < args.index("-i") and args[args.index("-ss") + 1] == "30"
    assert args[args.index("-headers") + 1] == "Referer: https://example/\r\n"
    assert args[args.index("-rw_timeout") + 1] == str(video.STREAM_IO_SECONDS * 1_000_000)
    with common.budget(0.001):
        import time
        time.sleep(0.01)
        with pytest.raises(CutError, match="太久了"):  # 这一步的时限已经到了：不再起 ffmpeg
            Ffmpeg().sound(STREAM, 0, 10)
    assert len(runs) == 1


def test_a_fresh_address_refused_with_403_is_tried_once_more(monkeypatch):
    """油管刚给的流地址头几秒有时回 403（11-20 真机：0 秒拒、3 秒能）：隔 FRESH_403_SECONDS 再试一次，只这一次；
    别的错不再试。"""
    answers, slept = [], []

    def run(args, **kw):
        return answers.pop(0)

    refused = subprocess.CompletedProcess([], 1, b"", b"Server returned 403 Forbidden (access denied)")
    monkeypatch.setattr(video.subprocess, "run", run)
    monkeypatch.setattr(video.time, "sleep", slept.append)
    answers[:] = [refused, subprocess.CompletedProcess([], 0, b"JPEG", b"")]
    assert Ffmpeg().shot(STREAM, 1) == b"JPEG" and slept == [video.FRESH_403_SECONDS]
    answers[:] = [refused, refused]
    with pytest.raises(CutError, match="403"):
        Ffmpeg().shot(STREAM, 1)
    assert len(slept) == 2 and not answers  # 第二次还拒就照实说，不再等
    answers[:] = [subprocess.CompletedProcess([], 1, b"", b"Invalid data found when processing input")]
    with pytest.raises(CutError, match="Invalid data"):
        Ffmpeg().shot(STREAM, 1)
    assert len(slept) == 2  # 不是 403 的不再试


def test_missing_ffmpeg_is_told(monkeypatch):
    def run(args, **kw):
        raise FileNotFoundError(args[0])

    monkeypatch.setattr(video.subprocess, "run", run)
    with pytest.raises(CutError, match="没有 ffmpeg"):
        Ffmpeg().shot(STREAM, 1)


def _cells(data: bytes, count: int) -> list[tuple[int, int, int]]:
    img = Image.open(io.BytesIO(data)).convert("RGB")
    columns, w, h = video._layout(count, CUT_W, CUT_H, video.BOARD_MAX_PIXELS)
    gap, bar = video.BOARD_GAP, video.BOARD_LABEL_HEIGHT
    return [img.getpixel((gap + (n % columns) * (w + gap) + w // 2, gap + (n // columns) * (bar + h + gap) + bar + h // 2))
            for n in range(count)]


def test_shots_board_cuts_each_second_once_in_order():
    cut = FakeCut()
    got = shots_board(cut, STREAM, [30, 10, 30, 20], 60, Oops)
    assert [at for _, at in cut.shots] == [10, 20, 30]  # 同一秒只截一次，按时间排
    assert all(stream is STREAM for stream, _ in cut.shots)
    assert got["cells"] == [{"at": 10}, {"at": 20}, {"at": 30}] and got["real"] is True
    assert all(_near(c, color_at(t), 12) for c, t in zip(_cells(got["jpeg"], 3), (10, 20, 30)))
    assert spec(got) == {"file": got["file"], "type": "image/jpeg", "real": True,
                         "cells": [{"at": 10}, {"at": 20}, {"at": 30}]}
    assert shots_line(got) == "3 格真画面拼成一张，按时间排，每格上方写着第几秒：0:10、0:20、0:30。这是那几秒的画面，不是看完这几段。"


def test_shots_past_the_end_are_not_cut_and_failures_are_told():
    cut = FakeCut(failing=(20,))
    got = shots_board(cut, STREAM, [10, 20, 90], 60, Oops)
    assert [at for _, at in cut.shots] == [10, 20]  # 90 秒超过了长度，不截
    assert got["cells"] == [{"at": 10}] and got["missed"] == [90]
    assert shots_line(got) == ("0:10 的真画面，上方写着第几秒。1:30 超过了视频长度（共 1:00），没截。"
                               "0:20 没截成：截画面超时了（等了 15 秒）。")
    with pytest.raises(Oops, match="超时了"):  # 一格都没截成才报错，带上原因
        shots_board(FakeCut(failing=(10, 20)), STREAM, [10, 20], 60, Oops)
    with pytest.raises(Oops, match="都超过了视频长度"):
        shots_board(FakeCut(), STREAM, [90], 60, Oops)
    live = FakeCut()
    assert shots_board(live, STREAM, [900], 0, Oops)["cells"] == [{"at": 900}]  # 不知道多长（直播）：照截


def test_a_shot_that_is_not_a_jpeg_counts_as_failed():
    class Broken(FakeCut):
        def shot(self, stream, at):
            return b"not a jpeg" if at == 10 else super().shot(stream, at)

    got = shots_board(Broken(), STREAM, [10, 20], 60, Oops)
    assert got["cells"] == [{"at": 20}] and got["failed"] == [{"at": 10, "why": "截下来的画面打不开"}]


def test_time_running_out_is_a_cut_error_not_a_tool_error():
    """时限到了也算这一格没截成（不让 ToolError 冲出 shots_board，前面截到的照样给）。"""
    class Late(FakeCut):
        def shot(self, stream, at):
            if at == 20:
                raise CutError(str(ToolError("这一步太久了，没做完，当前页没变")))
            return super().shot(stream, at)

    got = shots_board(Late(), STREAM, [10, 20], 60, Oops)
    assert got["cells"] == [{"at": 10}] and "太久了" in got["failed"][0]["why"]


def test_cells_cut_at_once_still_answer_to_the_steps_time_limit():
    """几格同时截（SHOTS_AT_ONCE）：每一格在自己的线程里，照样看得到这一步的时限（时限放在上下文里，新线程不会自己带过去）。"""
    seen = []

    class Clocked(FakeCut):
        def shot(self, stream, at):
            seen.append(common.remaining(video.SHOT_SECONDS))
            return super().shot(stream, at)

    with common.budget(5):
        got = shots_board(Clocked(), STREAM, [10, 20, 30, 40, 50, 60], 120, Oops)
    assert len(got["cells"]) == 6 and len(seen) == 6
    assert all(s <= 5 for s in seen)  # 每一格都被这一步的 5 秒截短了，不是各自的 SHOT_SECONDS


# ---- 听哪一段（parse_span）和交回身体的样子（sound_result） ----

@pytest.mark.parametrize("text, span", [
    ("1:30-2:00", (90, 120)), ("90-120", (90, 120)), (" 1:30 ～ 2:00 ", (90, 120)), ("0:10到0:40", (10, 40)),
    ("0:01:00-0:01:30", (60, 90)),
    ("9:00-12:00", (540, 600)),  # 超过视频长度（10:00）的截到结尾
])
def test_span_is_read_and_cut_to_the_end(text, span):
    assert video.parse_span(text, 600) == span


@pytest.mark.parametrize("text, why", [
    ("", "要写听哪一段"), ("1:30", "要写从哪到哪"), ("一会儿-两会儿", "时间看不懂"), ("2:00-1:30", "结束要比开始晚"),
    ("0:00-6:00", f"一次最多听 {video.LISTEN_MAX_SECONDS // 60} 分钟"), ("10:00-10:30", "超过了视频长度（共 10:00）"),
])
def test_a_wrong_span_is_told(text, why):
    with pytest.raises(ToolError, match=why):
        video.parse_span(text, 600)


def test_span_of_a_video_of_unknown_length_is_taken_as_written():
    assert video.parse_span("59:00-1:01:00", 0) == (3540, 3660)


def test_sound_rides_as_an_image_content_and_the_clip_is_structured():
    clip = {"title": "深海鱼", "url": "https://www.bilibili.com/zh-Hans/video/BV1xx411c7mD", "start": 90, "end": 120}
    r = video.sound_result(b"OggS-sound", clip)
    assert r.structured_content == {"clip": clip}
    [text, sound] = r.content
    assert "1:30～2:00" in text.text and sound.type == "image" and sound.mime_type == video.SOUND_MIME == "audio/ogg"
    assert base64.b64decode(sound.data) == b"OggS-sound"
