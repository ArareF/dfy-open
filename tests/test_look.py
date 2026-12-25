"""看图（第 6 节）：他发的图到的时候存好，读消息时它自己看，看到的接进对话。"""

import asyncio
import base64
import io
import json
import tarfile
from types import SimpleNamespace

import aiohttp
import pytest
from PIL import Image

from dfy import backup, config, images, recall
from dfy import events as ev
from dfy.clock import SimClock
from dfy.discord_im import DiscordIM, incoming_text
from dfy.inbox import Arrival, Inbox
from dfy.replay import replay
from dfy.simworld import local
from dfy.state import LOOK_WHO

from .conftest import DAY, AwakeRig

PNG = b"\x89PNG\r\n\x1a\n" + b"fake" * 10
HIM = 42


def _attachment(data=PNG, content_type="image/png", size=None, fail=False, filename="a.png"):
    async def read():
        if fail:
            raise aiohttp.ClientError("断了")
        return data
    return SimpleNamespace(content_type=content_type, filename=filename, size=len(data) if size is None else size,
                           read=read)


def _dm(content="", attachments=()):
    _dm.n = getattr(_dm, "n", 5000) + 1
    return SimpleNamespace(id=_dm.n, author=SimpleNamespace(id=HIM), content=content, guild=None,
                           attachments=list(attachments), stickers=[], created_at=None)


# ---- 存图 ----

def test_images_are_stored_by_content_once(tmp_path):
    a = images.save(PNG, "image/png", tmp_path)
    b = images.save(PNG, "image/png", tmp_path)
    assert a == b and a["file"].endswith(".png") and a["bytes"] == len(PNG)
    assert [p.name for p in tmp_path.iterdir()] == [a["file"]]
    assert images.data_url(a, tmp_path).startswith("data:image/png;base64,")


def test_pictures_nobody_holds_go_to_the_seen_folder_and_are_found_there(tmp_path):
    """群里的、工具交回的（11-29）：存进过眼的子目录，引用带 dir，读的时候按它找；再存一次刷新修改时间
    （一周没碰过才清）。引用里别的 dir 不认，不让它指到别处去。"""
    a = images.save(PNG, "image/png", tmp_path, config.SEEN_IMAGES)
    assert a["dir"] == config.SEEN_IMAGES and (tmp_path / config.SEEN_IMAGES / a["file"]).read_bytes() == PNG
    assert not (tmp_path / a["file"]).exists()
    assert images.folder(a, tmp_path) == tmp_path / config.SEEN_IMAGES
    assert images.data_url(a, images.folder(a, tmp_path)).startswith("data:image/png;base64,")
    assert images.folder({"file": a["file"]}, tmp_path) == tmp_path  # 他私信发的在根下
    assert images.folder({"file": a["file"], "dir": ".."}, tmp_path, "web") == tmp_path / "web"
    path = tmp_path / config.SEEN_IMAGES / a["file"]
    import os
    os.utime(path, (1, 1))
    images.save(PNG, "image/png", tmp_path, config.SEEN_IMAGES)
    assert path.stat().st_mtime > 1


def test_backup_carries_his_images(tmp_path):
    data = tmp_path / "data"
    images.save(PNG, "image/png", data / "images")
    pack = backup.make_backup(data, tmp_path / "backups", local(DAY, "04:30"))
    with tarfile.open(pack) as tar:
        assert any(n.startswith("images/") and n.endswith(".png") for n in tar.getnames())


# ---- 大图 ----

def test_big_static_image_is_shrunk_for_the_model_and_the_file_stays(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6  # 手机竖着拍：要顺时针转 90 度才是正的
    Image.effect_noise((3000, 1000), 80).convert("RGB").save(buffer, "JPEG", quality=95, exif=exif)
    data = buffer.getvalue()
    monkeypatch.setattr(config, "LOOK_IMAGE_MAX_BYTES", len(data) - 1)
    saved = images.save(data, "image/jpeg", tmp_path)

    url = images.data_url(saved, tmp_path)

    assert url.startswith("data:image/jpeg;base64,")
    shrunk = base64.b64decode(url.split(",", 1)[1])
    assert len(shrunk) < len(data)
    with Image.open(io.BytesIO(shrunk)) as im:
        assert max(im.size) == config.LOOK_SHRINK_EDGE and im.height > im.width
    assert (tmp_path / saved["file"]).read_bytes() == data


# ---- 她的会话里每一轮重发的那一份：转成 WebP ----

def _photo(size=(640, 480), fmt="JPEG", **kw):
    """像照片的一张：平缓的底色上有一点颗粒（纯噪点不像真图，转了 WebP 也不见小）。"""
    buffer = io.BytesIO()
    shade = Image.linear_gradient("L").resize(size)
    Image.blend(shade, Image.effect_noise(size, 40), 0.1).convert("RGB").save(buffer, fmt, **{"quality": 90} | kw)
    return buffer.getvalue()


def _sent(url):
    head, data = url.split(",", 1)
    return head, base64.b64decode(data)


@pytest.mark.parametrize("fmt, mime", [("JPEG", "image/jpeg"), ("PNG", "image/png")])
def test_session_pictures_go_out_as_webp_converted_once(tmp_path, fmt, mime):
    root, kept = tmp_path / "web", tmp_path / config.SENT_IMAGES
    data = _photo(fmt=fmt)
    saved = images.save(data, mime, root)

    head, light = _sent(images.light_url(saved, root, kept))

    assert head == "data:image/webp;base64" and len(light) < len(data)
    with Image.open(io.BytesIO(light)) as im:
        assert im.format == "WEBP" and im.size == (640, 480)  # 尺寸不变
    [stored] = list(kept.iterdir())
    assert stored.read_bytes() == light and (root / saved["file"]).read_bytes() == data  # 原文件不动
    # 以后每一轮读存下的那一份：字节一样（缓存不断），原图清掉了也照样给
    (root / saved["file"]).unlink()
    assert _sent(images.light_url(saved, root, kept))[1] == light


def test_session_pictures_are_not_stored_when_there_is_nowhere_to_keep_them(tmp_path):
    saved = images.save(_photo(), "image/jpeg", tmp_path / "web")
    assert images.light_url(saved, tmp_path / "web").startswith("data:image/webp;base64,")  # 回放：只转不存
    assert [p.name for p in tmp_path.iterdir()] == ["web"]


def test_session_pictures_already_webp_or_unreadable_go_out_as_they_are(tmp_path):
    root, kept = tmp_path / "web", tmp_path / config.SENT_IMAGES
    webp = _photo(fmt="WEBP", quality=50)
    for data, mime in ((webp, "image/webp"), (PNG, "image/png")):  # 第二张是解不开的假 PNG
        saved = images.save(data, mime, root)
        assert images.light_url(saved, root, kept) == images.bytes_url(data, mime)
    assert not kept.exists()
    with pytest.raises(OSError):
        images.light_url({"file": "gone.jpg", "type": "image/jpeg"}, root, kept)


def test_a_big_session_picture_is_shrunk_and_turned_upright(tmp_path, monkeypatch):
    exif = Image.Exif()
    exif[0x0112] = 6  # 手机竖着拍
    data = _photo((3000, 1000), quality=95, exif=exif)
    monkeypatch.setattr(config, "LOOK_IMAGE_MAX_BYTES", len(data) - 1)
    saved = images.save(data, "image/jpeg", tmp_path)
    with Image.open(io.BytesIO(_sent(images.light_url(saved, tmp_path))[1])) as im:
        assert im.format == "WEBP" and max(im.size) == config.LOOK_SHRINK_EDGE and im.height > im.width


@pytest.mark.parametrize("fmt, mime, out", [("WEBP", "image/webp", "JPEG"), ("PNG", "image/png", "WEBP")])
def test_a_long_strip_is_shrunk_to_the_side_the_model_takes(tmp_path, fmt, mime, out):
    """字节不大、一边很长的图（走街拼的竖条）：DeepSeek 每边超过 8192 整次退回，所以等比缩进 IMAGE_MAX_SIDE，不缩到 LOOK_SHRINK_EDGE。"""
    buffer = io.BytesIO()
    Image.new("RGB", (1024, 15872), (120, 140, 160)).save(buffer, fmt)
    data = buffer.getvalue()
    assert len(data) < config.LOOK_IMAGE_MAX_BYTES
    saved = images.save(data, mime, tmp_path)
    with Image.open(io.BytesIO(_sent(images.light_url(saved, tmp_path))[1])) as im:
        assert im.format == out and im.height == config.IMAGE_MAX_SIDE and 520 < im.width < 540
    assert (tmp_path / saved["file"]).read_bytes() == data


def test_a_picture_is_counted_in_tokens_by_its_pixels(tmp_path):
    """她的模型一张图算多少 token 是身体估的（体力把图和字分开算）：跟着像素走，大到模型自己缩的那条线就封顶。"""
    def sent(size):
        return images.light_url(images.save(_photo(size), "image/jpeg", tmp_path), tmp_path)

    assert images.tokens(sent((1920, 1080))) == config.IMAGE_TOKENS_MAX  # 主图：过了封顶的线
    small = images.tokens(sent((978, 544)))
    assert small == round(config.IMAGE_TOKENS_MAX * 978 * 544 / config.BOARD_MAX_PIXELS) and 250 < small < 400
    assert images.tokens(images.bytes_url(PNG, "image/png")) == config.IMAGE_TOKENS_MAX  # 认不出宽高的按封顶算


def test_small_image_goes_to_the_model_untouched(tmp_path):
    saved = images.save(PNG, "image/png", tmp_path)
    assert images.data_url(saved, tmp_path) == images.bytes_url(PNG, "image/png")


def test_big_file_that_cannot_be_opened_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOOK_IMAGE_MAX_BYTES", 1)
    saved = images.save(PNG, "image/png", tmp_path)
    with pytest.raises(OSError, match="缩小没成"):
        images.data_url(saved, tmp_path)


def test_a_big_png_with_a_broken_chunk_cannot_be_shrunk_and_says_so(tmp_path, monkeypatch):
    """文件头读得出、数据块坏了的 PNG：Pillow 缩的时候抛 SyntaxError，包成 OSError（看图、窥屏读字只接 OSError）。"""
    from .test_glance import broken_png
    data = broken_png(800, 600)
    monkeypatch.setattr(config, "LOOK_IMAGE_MAX_BYTES", len(data) - 1)
    saved = images.save(data, "image/png", tmp_path)
    with pytest.raises(OSError, match="缩小没成：SyntaxError") as e:
        images.data_url(saved, tmp_path)
    assert isinstance(e.value.__cause__, SyntaxError)


# ---- Discord 收图 ----

def test_discord_saves_images_on_arrival_and_says_what_it_cannot_look_at(tmp_path):
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", HIM, inbox, clock, images_dir=tmp_path)
    attachments = [_attachment(), _attachment(fail=True), _attachment(b"not a picture", content_type="image/heic"),
                   _attachment(size=config.RECEIVED_IMAGE_MAX_BYTES + 1),
                   _attachment(b"%PDF", content_type="application/pdf", filename="b.pdf")]
    asyncio.run(im.on_message(_dm("看这个", attachments)))
    [a] = inbox.take(clock.now())
    assert a.text == "看这个\n（发了2张图片）\n（还有一张图片，格式看不了）\n（还有一张图片，太大了没看）\n" \
                     "（发了一个文件「b.pdf」）"
    saved, failed = a.images
    assert (tmp_path / saved["file"]).read_bytes() == PNG
    assert "file" not in failed and "ClientError" in failed["error"]


def test_at_most_a_few_images_per_message(tmp_path):
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", HIM, inbox, clock, images_dir=tmp_path)
    asyncio.run(im.on_message(_dm(attachments=[_attachment(PNG + bytes([i])) for i in range(6)])))
    [a] = inbox.take(clock.now())
    assert len(a.images) == config.IMAGES_PER_MESSAGE
    assert a.text.count("太多了没看") == 6 - config.IMAGES_PER_MESSAGE


def test_incoming_text_without_images_is_unchanged():
    assert incoming_text(" 早 ") == "早"
    assert incoming_text("看这个", images=2) == "看这个\n（发了2张图片）"


# ---- 读消息时看 ----

def _rig(tmp_path, image=None, **kw):
    pic = image if image is not None else images.save(PNG, "image/png", tmp_path / "images")
    arrival = Arrival(local(DAY, "10:03"), "猫在干嘛\n（发了1张图片）", images=(pic,))
    return AwakeRig(local(DAY, "10:00"), arrivals=[arrival], db=tmp_path / "e.db", images_dir=tmp_path / "images",
                    **kw)


def _phone(r: AwakeRig) -> str:
    """看手机（用工具 聊天·看手机）那次的工具结果：会话里它读到的就是这段。"""
    calls = {c["id"] for t in r.events(ev.TURN) for c in t.payload["tool_calls"]
             if c["function"]["name"] == "use"
             and json.loads(c["function"]["arguments"]).items() >= {"block": "聊天", "do": "看手机"}.items()}
    return next(e.payload["content"] for e in r.events(ev.TOOL_RESULT) if e.payload["call_id"] in calls)


def test_it_looks_when_it_reads_and_everyone_downstream_knows(tmp_path):
    r = _rig(tmp_path)
    r.awake.boot()
    r.awake.run_until(local(DAY, "10:10"))

    [m] = r.events(ev.MESSAGE_IN)
    assert m.payload["images"][0]["file"].endswith(".png")
    [look] = r.events(ev.LOOK)
    assert look.inner and look.payload == {"msg": m.seq, "file": m.payload["images"][0]["file"],
                                           "seen": "一只橘猫趴在键盘上，像在帮他敲代码"}
    # 读的时候才看（不是消息一到就看）；看完了、读到的交出去了，才记已读（11-13：以前先记已读再看图，
    # 看图那几秒里断了，这条就再也到不了它眼前）
    [read] = r.events(ev.READ)
    assert m.seq < look.seq < read.seq
    # 交给模型的是存好的那张图，用的是 flash
    [req] = [q["body"] for q in r.world.requests
             if q["url"] == config.DEEPSEEK_URL and "tools" not in q["body"]
             and isinstance(q["body"]["messages"][-1]["content"], list)]
    assert req["model"] == config.LOOK_MODEL
    assert [m["role"] for m in req["messages"]] == ["user"]
    assert req["messages"][-1]["content"][1]["image_url"]["url"] == images.data_url(m.payload["images"][0],
                                                                                    tmp_path / "images")
    # 看手机时它读到的、回忆时翻得到的都是看到的这段
    assert "（图里是：一只橘猫趴在键盘上" in _phone(r)
    lines = recall.archive_lines(r.log.all())
    assert any(p.line.who == LOOK_WHO and "橘猫" in p.line.text for p in lines)


def test_an_image_that_did_not_download_is_told_plainly(tmp_path):
    r = _rig(tmp_path, image={"type": "image/png", "error": "ClientError: 断了"})
    r.awake.boot()
    r.awake.run_until(local(DAY, "10:10"))
    [look] = r.events(ev.LOOK)
    assert look.payload["fact"] == "这张图没下载下来，看不到" and "seen" not in look.payload
    assert "look" not in r.world.calls
    assert "（这张图没下载下来，看不到）" in _phone(r)


def test_a_missing_image_file_is_an_honest_failure(tmp_path):
    r = _rig(tmp_path, image={"file": "不在了.png", "type": "image/png", "bytes": 1})
    r.awake.boot()
    r.awake.run_until(local(DAY, "10:10"))
    [look] = r.events(ev.LOOK)
    assert look.payload["fact"] == "想看这张图，没看成"
    assert any(e.payload["where"] == "look" for e in r.events(ev.ERROR))


def test_animations_past_the_batch_budget_are_not_looked_at_closely(tmp_path, monkeypatch):
    """一批消息里看图过了预算（ANIMATION_BATCH_SECONDS）：后面的动图照实说没细看，不解开、不调看图模型；静图照旧看。"""
    monkeypatch.setattr(config, "ANIMATION_BATCH_SECONDS", 0)
    root = tmp_path / "images"
    buf = io.BytesIO()
    frames = [Image.new("RGB", (8, 8), color) for color in ("red", "green")]
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=100)
    gif = images.save(buf.getvalue(), "image/gif", root)
    arrival = Arrival(local(DAY, "10:03"), "看\n（发了2张图片）", images=(gif, images.save(PNG, "image/png", root)))
    r = AwakeRig(local(DAY, "10:00"), arrivals=[arrival], db=tmp_path / "e.db", images_dir=root)
    r.awake.boot()
    r.awake.run_until(local(DAY, "10:10"))

    moving, still = r.events(ev.LOOK)
    assert moving.payload["fact"] == "这一批图看了太久，这张动图没细看" and "seen" not in moving.payload
    assert still.payload["seen"] == "一只橘猫趴在键盘上，像在帮他敲代码"
    assert r.world.calls.count("look") == 1
    assert "（这一批图看了太久，这张动图没细看）" in _phone(r)


def test_replay_feeds_the_same_image_back(tmp_path):
    r = _rig(tmp_path)
    r.awake.boot()
    r.awake.run_until(local(DAY, "10:30"))
    assert r.events(ev.LOOK)
    report = replay(ev.EventLog(tmp_path / "e.db"), reason="测试回放看图", persona=r.persona,
                    images_dir=tmp_path / "images", clock=r.clock)
    assert report.ok, report.divergence and report.divergence.why
    assert report.compared == report.total
    assert not report.prompt_changes  # 同一张图，请求一模一样
    assert json.dumps(r.events(ev.LOOK)[0].payload, ensure_ascii=False)
