"""仅在明确授权后用 pytest 显式点名执行。每项消耗订阅额度。"""
from io import BytesIO

from PIL import Image
from dfy import events as ev
from dfy.codex import Codex
from dfy.helper import Helper
from dfy.paint import Painter
from tests import test_draw as drawing
from tests import test_helper as helper


def test_plan(awake_at):
    studio = helper.Studio()
    rig = awake_at("09:00", plugins=studio)
    h = Helper(Codex, studio, rig.clock, spawn=lambda work: work())
    rig.awake.helper, h.wake = h, rig.inbox.wake
    rig.awake.boot()
    assert "交给它了" in helper.ask(rig, "纯文字题，无需访问文件或工具。写两步整理蓝色积木的计划，限60字。")
    rig.awake.aide.sense(rig.clock.now())
    assert studio.put, [e.payload.get("error") for e in rig.events(ev.HELPER)]
    assert "积木" in next(iter(studio.put.values()))


def test_image(awake_at, tmp_path):
    rig, studio = drawing.rig_with(awake_at, tmp_path, Painter({}, codex_image=True))
    drawing.draw(rig, prompt="白色背景正中一个蓝色实心圆，不要文字。")
    event = rig.events(ev.DRAW)[-1].payload
    assert "error" not in event, event["error"]
    path = event["path"]
    with Image.open(BytesIO((studio.root / path).read_bytes())) as im:
        print(im.format, im.size)
        im.load()
        assert im.format == "PNG" and im.width == im.height  # Codex 不按 1024 出，只认画幅
        r, g, b = im.convert("RGB").getpixel((im.width // 2, im.height // 2))
        assert b > r
    drawing.later(rig, 1)
    drawing.draw(rig, prompt="保持原图构图和白色背景，只把蓝色圆换成红色。", refs=[path])
    edited = rig.events(ev.DRAW)[-1].payload
    assert "error" not in edited, edited["error"]
    assert edited["refs"] == [path]
    with Image.open(studio.root / edited["path"]) as im:
        print(im.format, im.size)
        im.load()
        assert im.format == "PNG" and im.width == im.height
        r, g, b = im.convert("RGB").getpixel((im.width // 2, im.height // 2))
        assert r > b
