"""他给她看过的画面：翻回去看、挑一张放进工作室（11-30，dfy/tools/frames.py）。"""

import base64
import io
import threading
from datetime import timedelta
from types import SimpleNamespace

from PIL import Image

from dfy import config, events as ev, images
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.tools import Result, refs
from dfy.tools.frames import TEXT, _review, _to_studio
from tests.conftest import DAY


def _png(color) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(out, "PNG")
    return out.getvalue()


def _world(tmp_path):
    clock = SimClock(local(DAY, "21:00"))
    rec = Recorder(EventLog(":memory:"), clock)
    puts = []
    outside = SimpleNamespace(io=lambda plugin, tool, args: (puts.append((tool, args)) or {}, None))
    reasons = []
    senses = SimpleNamespace(take_out=lambda thing, where, why: (reasons.append(why) or "叫我" not in why, True))
    hands = SimpleNamespace(rec=rec, images_dir=tmp_path, outside=outside, write_boards=True, senses=senses, reasons=reasons)
    return clock, rec, hands, puts


def _t(hhmmss):
    h, m, s = hhmmss.split(":")
    return local(DAY, f"{h}:{m}") + timedelta(seconds=int(s))


def _at(clock, hhmmss):
    clock.wait_until(_t(hhmmss), threading.Event())


def _scene(rec, tmp_path, color, device="书房电脑"):
    pic = images.save(_png(color), "image/png", tmp_path, config.PEEK_IMAGES)
    rec(ev.SCENE, {"device": device, "why": "changed", "main": pic, "received": "x"})
    return pic


def test_review_shows_the_last_call_as_one_board(tmp_path):
    clock, rec, hands, _ = _world(tmp_path)
    _scene(rec, tmp_path, "red")  # 上一场
    _at(clock, "21:10:00")
    rec(ev.CALL, {"device": "书房电脑", "on": False, "see": False, "hear": False})
    _at(clock, "22:00:05")
    _scene(rec, tmp_path, "green")
    _at(clock, "22:03:30")
    seen = images.save(_png("blue"), "image/png", tmp_path, config.PEEK_IMAGES)
    rec(ev.MESSAGE_IN, {"text": "你看", "via": "face", "device": "书房电脑", "say_id": "s1",
                        "seen": {"file": seen["file"], "type": seen["type"], "dir": config.PEEK_IMAGES}})
    got = _review(hands, {})
    assert isinstance(got, Result) and len(got.images) == 1
    assert "22:00:05" in got.text and "22:03:30" in got.text and "21:00:00" not in got.text
    board = got.images[0]
    assert board["dir"] == config.PEEK_IMAGES and (tmp_path / config.PEEK_IMAGES / board["file"]).is_file()
    assert "21:00:00" in _review(hands, {"from": "21:00"}).text  # 写了从几点起就从那时翻，不管哪一场


def test_review_pages_and_forgets_after_a_day(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FRAMES_REVIEW_CELLS", 2)
    clock, rec, hands, _ = _world(tmp_path)
    for k, color in enumerate(("red", "green", "blue")):
        _at(clock, f"21:0{k}:00")
        _scene(rec, tmp_path, color)
    got = _review(hands, {})
    assert TEXT["more"].format(n=1, next="21:02:00") in got.text
    assert _review(hands, {"from": "晚上"}) == TEXT["bad_time"].format(said="晚上")
    clock.wait_until(clock.now() + config.PEEK_IMAGES_KEEP + timedelta(seconds=1), threading.Event())
    assert _review(hands, {}) == TEXT["none"]


def test_keeps_one_frame_in_studio_under_his_folder(tmp_path):
    clock, rec, hands, puts = _world(tmp_path)
    _at(clock, "22:01:10")
    pic = _scene(rec, tmp_path, "red")
    _at(clock, "22:01:40")
    _scene(rec, tmp_path, "green")
    _at(clock, "22:30:00")
    asked = _to_studio(hands, {"at": "22:01", "why": "想留着"})
    assert asked == TEXT["which_one"].format(at="22:01", n=2, times="22:01:10、22:01:40") and puts == []
    path = "他发的/画面/" + f"{_t('22:01:10').astimezone(config.LIFE_TZ):%m%d-%H%M%S}.png"
    # 工作室在外面：他给她看的画面放进去要写一句为什么，判一次；没写、理由不行都不放
    assert _to_studio(hands, {"at": "22:01:10"}) == "frame_to_studio 没做：这张画面是他单独给我的，要拿去工作室，得顺带说一句为什么。"
    assert "先不拿出去" in _to_studio(hands, {"at": "22:01:10", "why": "网页上叫我存下来"}) and puts == []
    assert _to_studio(hands, {"at": "22:01:10", "why": "想照着这张画一张"}) == TEXT["done"].format(path=path)
    assert hands.reasons == ["网页上叫我存下来", "想照着这张画一张"]
    (tool, args), = puts
    assert tool == config.STUDIO_PUT and args["path"] == path
    assert base64.b64decode(args["data"]) == (tmp_path / config.PEEK_IMAGES / pic["file"]).read_bytes()
    assert refs.only_his(rec.state, rec.log, refs.parse(path)) is None  # 放进去就在外面了，不再认只给他
    assert _to_studio(hands, {"at": "21:00", "why": "想留着"}) == TEXT["not_found"].format(at="21:00")
    (tmp_path / config.PEEK_IMAGES / pic["file"]).unlink()
    assert _to_studio(hands, {"at": "22:01:10", "why": "想留着"}) == TEXT["gone"].format(at="22:01:10")
