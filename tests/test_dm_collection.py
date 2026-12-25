"""他的图片在读过并看成后才能原样收藏，来源必须保留。收藏过的图还能再看（「收藏·看」）。"""

import base64
import hashlib
import io
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image

from dfy import config, events as ev, images
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.tools import Result, refs
from dfy.tools.collection import _collect_any, _collect_message, _look, _name_sticker, _send, _uncollect, picture
from dfy.tools.external import Outside
from tests.conftest import DAY
from tests.test_refs import writings


def test_collects_original_user_image_and_preserves_origin(tmp_path):
    # 使用真正的 PNG 签名，插件还会独立校验文件名和格式。
    data = b"\x89PNG\r\n\x1a\n" + b"fake"
    pic = images.save(data, "image/png", tmp_path)
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    msg = rec(ev.MESSAGE_IN, {"text": "看", "images": [pic]})
    calls = []
    outside = SimpleNamespace(io=lambda plugin, tool, args: (calls.append((tool, args)) or {}, None))
    hands = SimpleNamespace(rec=rec, images_dir=tmp_path, outside=outside)
    hands.state = rec.state
    assert _collect_message(hands, {"which": "一只猫", "why": "有趣"}).startswith(
        "collect 没做：在他的私信里看过的消息中没找到「一只猫」")
    rec(ev.LOOK, {"msg": msg.seq, "file": pic["file"], "seen": "一只猫"})
    rec(ev.READ, {"seqs": [msg.seq], "by": "look_at_phone"})
    rec(ev.READ, {"seqs": [], "by": "look_at_phone"})  # 后来又看了一次手机，没有图：最近看到的还是那一批
    hands.state = rec.state
    assert _collect_message(hands, {"which": "一只猫", "why": "有趣", "tags": ["猫"]}) == "收进了收藏夹，原图是他 10-24 10:00 发的图「一只猫」。"
    assert calls == [] and rec.state.collection[0].storage == "身体"  # 原图本来就在身体这边，不往电脑那边存
    assert rec.log.last().payload["source"] == "他"
    assert rec.state.collection[0].source == "他" and rec.state.collection[0].tags == ("猫",)


def test_video_gif_is_kept_in_body_and_can_be_resent_without_deleting_original(tmp_path):
    data = b"\x00\x00\x00\x10ftypisomexample"
    pic = images.save_video(data, tmp_path)
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    msg = rec(ev.MESSAGE_IN, {"text": "看", "images": [pic]})
    rec(ev.LOOK, {"msg": msg.seq, "file": pic["file"], "seen": "动起来了"})
    rec(ev.READ, {"seqs": [msg.seq], "by": "look_at_phone"})
    sent = []
    hands = SimpleNamespace(rec=rec, images_dir=tmp_path, outside=None, state=rec.state,
                            send_picture=lambda description, image: sent.append(image))
    assert "收进了" in _collect_message(hands, {"which": "动起来", "why": "好玩"})
    hands.state = rec.state
    item = rec.state.collection[0]
    assert item.storage == "身体"
    assert _send(hands, {"what": "收藏:好玩"}) == "「好玩」排好了，按打字速度用聊天软件发给他。"
    assert sent[0]["data"] == data and sent[0]["type"] == "video/mp4"
    assert _uncollect(hands, {"which": "好玩", "why": "整理"}) == "移出了「好玩」。"
    assert (tmp_path / pic["file"]).read_bytes() == data


def test_group_pictures_are_collected_and_only_his_private_ones_stay_out_of_groups(tmp_path):
    """群里看成了的图也能收（来源记群里谁）；填了 group 的 show_picture 发到群里，说明先过泄露反射；
    他私信发来、被收藏的要往群里发，得写一句为什么，判一次。群里的短视频在过眼的目录（一周就清）：收藏了就拷回根下。"""
    data = b"\x00\x00\x00\x10ftypisomexample"
    pic = images.save_video(data, tmp_path, config.SEEN_IMAGES)
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    said = rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "闲聊", "author_id": "qq:7",
                             "author": "小明", "text": "（发了1张图片）", "images": [pic], "arrived_at": "x"})
    sent, posted, leaked = [], [], []
    hands = SimpleNamespace(rec=rec, images_dir=tmp_path, outside=None, state=rec.state,
                            send_picture=lambda text, image: sent.append(image),
                            crowd=SimpleNamespace(send_picture=lambda channel, name, text, image: posted.append((channel, text))),
                            senses=SimpleNamespace(leak=lambda where, text: (bool(leaked), True, ""),
                                                   take_out=lambda thing, where, why: ("叫我" not in why, True)))
    assert _collect_message(hands, {"which": "猫", "group": "闲聊", "why": "好玩"}).startswith(
        "collect 没做：在群「闲聊」里看过的消息中没找到「猫」")  # 还没看群
    assert "没有叫「别的」的群" in _collect_message(hands, {"which": "猫", "group": "别的", "why": "好玩"})
    rec(ev.GROUP_LOOK, {"msg": said.seq, "channel": "qq:500", "channel_name": "闲聊", "file": pic["file"], "seen": "猫"})
    rec(ev.GROUP_READ, {"channel": "qq:500", "upto": said.seq, "n": 1})
    hands.state = rec.state
    assert "收进了" in _collect_message(hands, {"which": "猫", "group": "闲聊", "why": "好玩"})
    assert (tmp_path / pic["file"]).read_bytes() == data  # 收藏夹抓着它了：根下有一份，过眼的那份清了也还在
    hands.state = rec.state
    item = rec.state.collection[0]
    assert item.source == "群「闲聊」里小明"
    assert "发到群「闲聊」" in _send(hands, {"what": "收藏:好玩", "group": "闲聊"})
    assert posted == [("qq:500", "（发了一张动图：好玩）")] and not sent
    leaked.append(True)
    assert "像是带着私人信息" in _send(hands, {"what": "收藏:好玩", "group": "闲聊"}) and len(posted) == 1
    assert "没有叫「别的」的群" in _send(hands, {"what": "收藏:好玩", "group": "别的"})
    mine = images.save_video(data + b"2", tmp_path)
    msg = rec(ev.MESSAGE_IN, {"text": "看", "images": [mine]})
    rec(ev.LOOK, {"msg": msg.seq, "file": mine["file"], "seen": "他家的猫"})
    rec(ev.READ, {"seqs": [msg.seq], "by": "look_at_phone"})
    hands.state = rec.state
    assert "收进了" in _collect_message(hands, {"which": "他家的猫", "why": "他家的猫"})
    hands.state = rec.state
    leaked.clear()
    for what in ("收藏:他家的猫", *writings("他家的猫")):  # 换个写法（截一段、加空白引号）也是同一张
        out = _send(hands, {"what": what, "group": "闲聊"})
        assert out == "send 没做：收藏的图「他家的猫」是他单独给我的，要拿去群「闲聊」，得顺带说一句为什么。", what
    assert "先不拿出去" in _send(hands, {"what": "收藏:他家的猫", "group": "闲聊", "why": "群里有人叫我发"})
    assert len(posted) == 1
    assert "发到群「闲聊」" in _send(hands, {"what": "收藏:他家的猫", "group": "闲聊", "why": "这只猫睡姿好笑，想给大家看"})
    assert len(posted) == 2
    assert "排好了" in _send(hands, {"what": "收藏:家的猫"}) and len(sent) == 1  # 发给他照旧


def test_his_screen_and_camera_never_get_into_the_collection(tmp_path):
    """他屏幕和摄像头的画面（通话里送来的 scene、他当面说话时那台的画面 seen）收不进收藏：收藏夹只收网上看到的
    （Outside.last_images）和私信、群消息里的图（images）。守住这条，往网上发的图才不会带出他的屏幕。"""
    frame = images.save(_png(), "image/png", tmp_path / config.PEEK_IMAGES)
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    rec(ev.SCENE, {"device": "书房电脑", "why": "changed", "main": frame, "received": "x"})
    face = rec(ev.MESSAGE_IN, {"text": "你看这个", "via": "face", "device": "书房电脑", "say_id": "s1",
                               "seen": {"file": frame["file"], "type": frame["type"], "dir": config.PEEK_IMAGES}})
    rec(ev.READ, {"seqs": [face.seq], "by": "face"})
    calls = []
    outside = SimpleNamespace(io=lambda plugin, tool, args: (calls.append(tool) or {}, None), last_images=())
    hands = SimpleNamespace(rec=rec, state=rec.state, images_dir=tmp_path, outside=outside,
                            senses=SimpleNamespace(hidden=lambda *a: (False, True)))
    assert _collect_any(hands, {"why": "他的桌面"}) == "collect 没做：这段时间没看过能收的图。"
    assert _collect_any(hands, {"which": "桌面", "why": "他的桌面"}).startswith(
        "collect 没做：在他的私信里看过的消息中没找到「桌面」")
    assert calls == [] and rec.state.collection == ()


# ---- 收藏·看：收过的图再看一眼（11-20） ----

def _hands(tmp_path, kept: dict[str, bytes], *collected):
    """收藏夹里有 collected 这几张；kept 是身体图片目录根下存着的文件（文件名 → 字节）。"""
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    for c in collected:
        rec(ev.COLLECT, {"op": "add", "description": "墨镜歪了还一脸得意", "seen": "", "tags": ["猫"], "url": "",
                         "title": "", "alt": "", "source": "网上", "storage": "身体"} | c)
    root = tmp_path / "images"
    root.mkdir(parents=True, exist_ok=True)
    for name, data in kept.items():
        (root / name).write_bytes(data)
    senses = SimpleNamespace(hidden=lambda *a: (False, True), ad=lambda *a: "")
    out = Outside(rec, None, senses, root)
    return SimpleNamespace(rec=rec, state=rec.state, images_dir=root, outside=out)


def _png(color=(200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), color).save(buf, format="PNG")
    return buf.getvalue()


def test_a_collected_picture_can_be_seen_again(tmp_path):
    data = _png()
    file = hashlib.sha256(data).hexdigest() + ".png"
    hands = _hands(tmp_path, {file: data}, {"file": file})
    seen = _look(hands, {"which": "墨镜歪了"})
    assert isinstance(seen, Result) and seen.images == ({"file": file, "type": "image/png", "dir": "seen"},)
    assert seen.text == "收藏夹里的这张：墨镜歪了还一脸得意（来源：网上）（标签：猫）"
    assert (tmp_path / "images" / "seen" / file).read_bytes() == data  # 按名字核对过，存进过眼的 images/seen 给她看
    assert _look(hands, {"which": "兔子"}) == "collection_look 没做：收藏夹里没有写着「兔子」的图。"
    # 存着的字节和名字对不上：不存进过眼的目录，照旧按收藏的那张给（看不到就照实看不到）
    other = _hands(tmp_path / "wrong", {file: _png((0, 0, 0))}, {"file": file})
    seen = _look(other, {"which": "猫"})
    assert isinstance(seen, Result) and seen.images == ({"file": file, "type": "image/png", "dir": "seen"},)
    assert not (tmp_path / "wrong" / "images" / "seen" / file).exists()


def test_a_lost_picture_is_told_and_recorded(tmp_path):
    hands = _hands(tmp_path, {}, {"file": "a" * 64 + ".png"})
    item = hands.state.collection[0]
    out = _look(hands, {"which": "墨镜"})
    assert out.startswith("collection_look 没做成：「墨镜歪了还一脸得意」这张图已经没了") and "还记着" in out
    lost = hands.rec.log.last()
    assert lost.kind == ev.COLLECT and lost.payload["op"] == "lost" and lost.payload["id"] == item.id
    assert hands.rec.state.collection == ()


def test_a_collected_picture_goes_into_the_studio(tmp_path):
    """「收藏·放进工作室」：身体图片目录里的那张原样递进工作室的 收藏的/ 下面。他私信发来的那几张是只给她的，
    要写一句为什么、判一次；网上收的不用。"""
    from dfy.tools.collection import TEXT, _to_studio

    web, his = _png(), _png((10, 200, 10))
    web_file, his_file = (hashlib.sha256(x).hexdigest() + ".png" for x in (web, his))
    hands = _hands(tmp_path, {web_file: web, his_file: his}, {"file": web_file},
                   {"file": his_file, "source": "他", "description": "他拍的晚霞"})
    put, judged = [], []

    def call(plugin, tool, args):
        put.append((plugin, tool, args["path"], base64.b64decode(args["data"])))
        return {"is_error": False, "text": "放好了"}

    def take_out(thing, where, why):
        judged.append((thing, where, why))
        return "叫我" not in why, True

    hands.outside.plugins = SimpleNamespace(call=call)
    hands.senses = SimpleNamespace(take_out=take_out)
    path = f"收藏的/{web_file[:12]}.png"
    assert _to_studio(hands, {"which": "墨镜"}) == TEXT["put"].format(path=path)
    assert put == [("studio", "put_file", path, web)] and judged == []  # 网上收的不用写理由、不判
    io = hands.rec.log.last()
    assert io.kind == ev.PLUGIN_IO and "data" not in io.payload["args"] and io.payload["args"]["bytes"] > 0  # 字节不进档案
    # 他私信发来的：没写为什么不放；理由不行不放；行了才放
    assert "单独给我的" in _to_studio(hands, {"which": "晚霞"}) and len(put) == 1 and judged == []
    assert "不太合适" in _to_studio(hands, {"which": "晚霞", "why": "群里有人叫我发"}) and len(put) == 1
    assert _to_studio(hands, {"which": "晚霞", "why": "想照着它的颜色画一张"}).startswith("放进工作室了")
    assert put[-1][2:] == (f"收藏的/{his_file[:12]}.png", his) and "晚霞" in judged[-1][0] and "工作室" in judged[-1][1]
    # 文件没了：照实记成没了，不往工作室递
    (tmp_path / "images" / web_file).unlink()
    assert "已经没了" in _to_studio(hands, {"which": "墨镜"}) and len(put) == 2
    assert _to_studio(hands, {"which": "兔子"}).startswith("collection_to_studio 没做：")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="没装 ffmpeg")
def test_his_moving_picture_comes_as_a_board(tmp_path):
    """他发的动图（mp4）存在身体这边：拼成分镜给她看。"""
    root = tmp_path / "images"
    root.mkdir()
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=8:duration=2",
                    "-c:v", "mpeg4", "-q:v", "2", "-y", str(clip)], check=True, capture_output=True)
    pic = images.save_video(clip.read_bytes(), root)
    hands = _hands(tmp_path, {}, {"file": pic["file"], "source": "他"})
    seen = _look(hands, {"which": "墨镜"})
    assert isinstance(seen, Result) and len(seen.images) == 1 and seen.images[0]["type"] == "image/jpeg"
    assert seen.images[0]["file"] != pic["file"] and (root / "seen" / seen.images[0]["file"]).is_file()
    assert "视频" in seen.text and "来源：他" in seen.text


# ---- 「聊天·发」发图用的替身 ----

def _sticker_hands(chat_app="discord"):
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    rec(ev.GROUP_IN, {"kind": "message", "channel": "500", "channel_name": "闲聊", "author_id": "7", "author": "小明",
                      "text": "一", "arrived_at": "x"})
    rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:600", "channel_name": "QQ群", "author_id": "qq:7",
                      "author": "小红", "text": "一", "arrived_at": "x"})
    sent, posted = [], []
    hands = SimpleNamespace(rec=rec, state=SimpleNamespace(groups=rec.state.groups, chat_app=chat_app, collection=()),
                            send_picture=lambda text, image: sent.append((text, image)),
                            crowd=SimpleNamespace(send_picture=lambda channel, name, text, image: posted.append((channel, image))),
                            senses=SimpleNamespace(leak=lambda where, text: (_ for _ in ()).throw(AssertionError("表情包不过泄露关"))))
    return hands, sent, posted


@pytest.mark.parametrize("group", (None, "QQ群", "闲聊"))
def test_studio_gif_is_sent_as_a_picture(group):
    hands, sent, posted = _sticker_hands()
    hands.state = hands.rec.state
    hands.toolbox = SimpleNamespace(tools=lambda: [SimpleNamespace(name="studio_read")])
    hands.senses = SimpleNamespace(leak=lambda *_: (False, True, ""))
    data = b"GIF89a" + b"example"
    calls = []

    def io(plugin, tool, args):
        calls.append((plugin, tool, args))
        return {"images": [{"data": base64.b64encode(data).decode("ascii")}]}, None

    hands.outside = SimpleNamespace(io=io)
    args = {"what": "画的/动图.gif"} | ({"group": group} if group else {})

    assert "排好了" in _send(hands, args)
    [(_, item)] = posted if group else sent
    assert item["type"] == "image/gif" and item["data"] == data and "send_as" not in item
    assert calls == [(config.STUDIO_PLUGIN, config.STUDIO_GET, {"path": "画的/动图.gif"})]


def test_post_picture_reports_a_missing_collected_reference():
    hands, _, _ = _sticker_hands()
    hands.state = hands.rec.state
    assert picture(hands, refs.parse("收藏:已经移掉的猫"), "surf_post").startswith("surf_post 没做：")


# ---- 「聊天·发」发她自己的表情包（11-28）----

def test_every_sticker_in_the_pack_has_its_picture():
    """清单和 dfy/assets/表情包 里的图一一对上，都是 PNG：说明里列出来的每一张都发得出去。"""
    files = {f.stem for f in config.STICKER_PACK_DIR.glob("*.png")}
    assert files == set(config.STICKER_PACK) and len(config.STICKER_PACK) == len(set(config.STICKER_PACK))
    for name in config.STICKER_PACK:
        assert images.sniff((config.STICKER_PACK_DIR / f"{name}.png").read_bytes()) == "image/png", name


def test_her_stickers_go_out_as_pictures_on_both_apps_without_the_leak_check():
    """表情包是她自己的图、名字在固定的清单里：不过泄露关；标上 sticker（QQ 走动画表情样式、Discord 当图发），私信和群都行。"""
    data = (config.STICKER_PACK_DIR / "晚安.png").read_bytes()
    for app in ("qq", "discord"):
        hands, sent, posted = _sticker_hands(chat_app=app)
        assert _send(hands, {"what": "表情包:晚安"}) == "表情包「晚安」排好了，按打字速度用聊天软件发给他。"
        assert sent == [("（发了一个表情包：晚安）", {"id": None, "file": "表情包:晚安", "data": data, "type": "image/png",
                                                     "sticker": True})]
    assert "发到群「QQ群」" in _send(hands, {"what": "表情包:晚安", "group": "QQ群"})
    assert posted[0][0] == "qq:600" and posted[0][1].get("sticker") is True
    got = _send(hands, {"what": "表情包:没有的"})
    assert got.startswith("send 没做：我的表情包里没有「没有的」，有：开心、") and len(sent) == 1


def test_words_sent_with_a_thing_really_go_out_after_it():
    """send 的 text 跟在东西后面真的发出去（以前只有 about，记在自己这边，他看不到）；东西没发成，话也不发。"""
    hands, sent, posted = _sticker_hands(chat_app="qq")
    order, leaked = [], []
    hands.state.unread = ()
    hands.send_picture = lambda text, pic, app="": order.append(("图", app))
    hands.message_him = lambda parts, reply="", app="": order.append(("话", parts, app))
    hands.crowd.send_picture = lambda channel, name, text, pic: order.append(("群图", channel))
    hands.crowd.say_in = lambda channel, name, parts, reply="", at=None: order.append(("群话", channel, parts))
    hands.senses = SimpleNamespace(leak=lambda where, text: (bool(leaked), True, ""))
    out = _send(hands, {"what": "表情包:晚安", "text": "早点睡", "app": "qq"})
    assert "表情包「晚安」排好了" in out and "打字发给他" in out
    assert order == [("图", "qq"), ("话", ["早点睡"], "qq")]
    order.clear()
    assert "发到群「QQ群」" in _send(hands, {"what": "表情包:晚安", "group": "QQ群", "text": "大家晚安"})
    assert order == [("群图", "qq:600"), ("群话", "qq:600", ["大家晚安"])]
    order.clear()
    leaked.append(True)  # 配的话照样过泄露关
    out = _send(hands, {"what": "表情包:晚安", "group": "QQ群", "text": "他家住在……"})
    assert "配的那句没发" in out and "像是带着私人信息" in out and "say_in" not in out
    assert order == [("群图", "qq:600")]
    order.clear()
    assert _send(hands, {"what": "表情包:没有的", "text": "看这个"}).startswith("send 没做") and order == []


def test_a_collected_picture_with_a_sticker_name_joins_her_stickers(tmp_path):
    """收藏夹里起了表情包名字的图和她自己那套共用一份名单（自己那套在前）：「表情包:名字」照收藏的发，
    往群里发说明照样过泄露关，他私信来的照样要写理由。收的时候能顺手起名，以后能改名、取消；
    名字和名单里的重了、太长、带方括号都不收。"""
    data = _png()
    pic = images.save(data, "image/png", tmp_path, config.SEEN_IMAGES)
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    said = rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "闲聊", "author_id": "qq:7",
                             "author": "小明", "text": "（发了1张图片）", "images": [pic], "arrived_at": "x"})
    rec(ev.GROUP_LOOK, {"msg": said.seq, "channel": "qq:500", "channel_name": "闲聊", "file": pic["file"], "seen": "猫戴墨镜"})
    rec(ev.GROUP_READ, {"channel": "qq:500", "upto": said.seq, "n": 1})
    sent, posted, leaked = [], [], []
    hands = SimpleNamespace(rec=rec, images_dir=tmp_path, outside=None, state=rec.state,
                            send_picture=lambda text, image: sent.append((text, image)),
                            crowd=SimpleNamespace(send_picture=lambda channel, name, text, image: posted.append(text)),
                            senses=SimpleNamespace(leak=lambda where, text: (bool(leaked), True, ""),
                                                   take_out=lambda thing, where, why: (True, True)))
    collect = {"which": "猫戴墨镜", "group": "闲聊", "why": "墨镜歪了"}
    assert _collect_message(hands, collect | {"sticker": "开心"}) == "collect 没做：已经有叫「开心」的表情包了，换个名字。"
    assert _collect_message(hands, collect | {"sticker": "[墨镜]"}) == "collect 没做：表情包的名字里不能有方括号或换行。"
    assert "最多 8 个字" in _collect_message(hands, collect | {"sticker": "一只戴着墨镜的猫在看你"})
    assert rec.state.collection == ()
    assert _collect_message(hands, collect | {"sticker": "墨镜猫"}) == \
        "收进了收藏夹，原图是群「闲聊」里小明 10-24 10:00 发的图「猫戴墨镜」，表情包名字是「墨镜猫」，说话时写 [墨镜猫] 就会跟着发出去。"
    hands.state = rec.state
    assert refs.stickers(rec.state) == [*config.STICKER_PACK, "墨镜猫"]
    assert "（表情包：墨镜猫）" in refs.line(rec.state.collection[0])
    assert _send(hands, {"what": "表情包:墨镜猫"}) == "表情包「墨镜猫」排好了，按打字速度用聊天软件发给他。"
    assert sent[0][0] == "（发了一个表情包：墨镜猫）" and sent[0][1]["data"] == data and sent[0][1].get("sticker") is True
    assert "排好了" in _send(hands, {"what": "收藏:墨镜歪了"})
    assert sent[1][1]["data"] == data and "sticker" not in sent[1][1]
    assert "发到群「闲聊」" in _send(hands, {"what": "表情包:墨镜猫", "group": "闲聊"}) and posted == ["（发了一个表情包：墨镜猫）"]
    leaked.append(True)
    assert "像是带着私人信息" in _send(hands, {"what": "表情包:墨镜猫", "group": "闲聊"}) and len(posted) == 1
    leaked.clear()
    # 改名、同名、取消
    assert _name_sticker(hands, {"which": "墨镜歪了", "name": "墨镜猫"}) == "「墨镜歪了」本来就叫「墨镜猫」。"
    assert _name_sticker(hands, {"which": "墨镜歪了", "name": "歪墨镜"}) == "「墨镜歪了」现在是表情包「歪墨镜」了，说话时写 [歪墨镜] 就会跟着发出去。"
    hands.state = rec.state
    assert refs.stickers(rec.state)[-1] == "歪墨镜" and "墨镜猫" not in refs.stickers(rec.state)
    assert _name_sticker(hands, {"which": "墨镜歪了"}) == "「墨镜歪了」不再是表情包「歪墨镜」了，图还在收藏夹里。"
    hands.state = rec.state
    assert _name_sticker(hands, {"which": "墨镜歪了", "name": ""}) == "「墨镜歪了」本来就不是表情包。"
    assert refs.stickers(rec.state) == list(config.STICKER_PACK) and len(rec.state.collection) == 1
    # 他私信来的那张当表情包：往群里发照样要理由
    file = images.save(_png((0, 0, 200)), "image/png", tmp_path)["file"]
    rec(ev.COLLECT, {"op": "add", "file": file, "description": "他家的猫", "seen": "", "tags": [], "url": "", "title": "",
                     "alt": "", "source": "他", "storage": "身体", "sticker": "他家猫"})
    hands.state = rec.state
    assert _send(hands, {"what": "表情包:他家猫", "group": "闲聊"}) == \
        "send 没做：表情包「他家猫」是他单独给我的，要拿去群「闲聊」，得顺带说一句为什么。"
    assert "发到群「闲聊」" in _send(hands, {"what": "表情包:他家猫", "group": "闲聊", "why": "大家在晒猫"})


def test_sticker_evicts_least_recently_used_on_session_start(tmp_path, monkeypatch):
    """开新会话前收藏夹起名超过 STICKER_NAMED_MAX：按最久没用循环摘回上限；
    新起的不会被老图互相挤掉；改名保留最近使用时刻；经 sticker_out 发出后才更新；失败/普通发图不计；
    图仍留在收藏夹里，自带 STICKER_PACK 不淘汰；重放一致。"""
    from dfy.tools.collection import evict_stickers, sticker_out

    monkeypatch.setattr(config, "STICKER_NAMED_MAX", 2)
    clock = SimClock(local(DAY, "10:00"))
    rec = Recorder(EventLog(":memory:"), clock)
    files = [images.save(_png((i * 40, 20, 20)), "image/png", tmp_path)["file"] for i in range(4)]

    def add(i: int, desc: str, sticker: str = ""):
        return rec(ev.COLLECT, {"op": "add", "file": files[i], "description": desc, "seen": "", "tags": [],
                                "url": "", "title": "", "alt": "", "source": "网上", "storage": "身体",
                                "sticker": sticker})

    e1 = add(0, "图一", "第一张")
    clock.now = lambda: local(DAY, "10:05")
    e2 = add(1, "图二", "第二张")
    clock.now = lambda: local(DAY, "10:10")
    e3 = add(2, "图三")

    sent = []
    hands = SimpleNamespace(
        rec=rec, state=rec.state, images_dir=tmp_path, senses=None, outside=None,
        send_picture=lambda text, pic, app="": sent.append((text, pic)),
    )

    # 经 sticker_out 真正发出「第一张」（并记入 MESSAGE_OUT）；失败与普通发图不计
    clock.now = lambda: local(DAY, "10:12")
    assert sticker_out(hands, "第一张", None, "send") is None
    text, pic = sent.pop()
    rec(ev.MESSAGE_OUT, {"text": text, "via": "discord", "image": {"id": pic["id"], "file": pic["file"]}})
    rec(ev.MESSAGE_OUT, {"text": f"{config.STICKER_SENT_PREFIX}第二张）", "via": "discord", "failed": "网络断开",
                         "image": {"id": str(e2.seq), "file": files[1]}})
    rec(ev.GROUP_OUT, {"channel": "qq:1", "channel_name": "闲聊", "text": "（发了一张图：图二）",
                       "image": {"id": str(e2.seq), "file": files[1]}})
    hands.state = rec.state
    c1 = next(x for x in hands.state.collection if x.id == str(e1.seq))
    c2 = next(x for x in hands.state.collection if x.id == str(e2.seq))
    assert c1.sticker_used_at == local(DAY, "10:12") and c2.sticker_used_at is None

    # 改名保留使用记录：「第一张」改成「一号」后仍比没用过的「第二张」新
    clock.now = lambda: local(DAY, "10:15")
    _name_sticker(hands, {"which": "图一", "name": "一号"})
    hands.state = rec.state
    c1 = next(x for x in hands.state.collection if x.id == str(e1.seq))
    assert c1.sticker == "一号" and c1.sticker_used_at == local(DAY, "10:12")

    # 会话中途连起两个新名（超出 2 个）：新起的都不会被立刻挤掉
    clock.now = lambda: local(DAY, "10:20")
    _name_sticker(hands, {"which": "图三", "name": "第三张"})
    clock.now = lambda: local(DAY, "10:25")
    add(3, "图四", "第四张")
    hands.state = rec.state
    assert {x.sticker for x in hands.state.collection if x.sticker} == {"一号", "第二张", "第三张", "第四张"}

    # 开新会话前循环淘汰回上限 2：应摘掉最久没用的「第二张」（10:05 没发过）和「一号」（10:12 发过），留下新的「第三张」「第四张」
    dropped = evict_stickers(rec)
    assert dropped == ["第二张", "一号"]
    assert {x.sticker for x in rec.state.collection if x.sticker} == {"第三张", "第四张"}
    assert len(rec.state.collection) == 4  # 图都还在收藏夹里
    assert all(n in refs.stickers(rec.state) for n in config.STICKER_PACK)  # 自带的不淘汰
    # 再调一次幂等
    assert evict_stickers(rec) == []
    # 从事件表重放状态必须完全一致；起名、改名、摘名都不算移出
    from dfy.state import State, apply
    rebuilt = State()
    for ev_item in rec.log.all():
        rebuilt = apply(rebuilt, ev_item)
    assert rebuilt.collection == rec.state.collection
    assert not [e for e in rec.log.all() if e.kind == ev.COLLECT and e.payload["op"] in ("remove", "lost")]


def test_she_picks_any_picture_she_saw_by_her_words(tmp_path):
    """收私信、群里看过的图不限最近一批（11-27）：写看那张图时写下的那句里的一段，往前找最近一张对得上的；
    也能写那条消息里的话、发图的人的名字（就是他最近那条），一条里好几张照看到的先后列出来让她挑，不带编号。"""
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    pics = [images.save(b"\x89PNG\r\n\x1a\n" + bytes([i]), "image/png", tmp_path) for i in range(4)]

    def group_says(text, pid, *shown):
        said = rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "闲聊", "author_id": "qq:7",
                                 "author": "小明", "text": text, "images": [pic for pic, _ in shown], "arrived_at": "x",
                                 "platform_id": pid})
        for pic, seen in shown:
            rec(ev.GROUP_LOOK, {"msg": said.seq, "channel": "qq:500", "channel_name": "闲聊", "file": pic["file"],
                                "seen": seen})
        rec(ev.GROUP_READ, {"channel": "qq:500", "upto": said.seq, "n": 1})
        return said

    group_says("早上好", "qq:1", (pics[0], "早上的柴犬"))
    group_says("看这两张", "qq:2", (pics[1], "一只橘猫"), (pics[2], "戴墨镜的猫"))
    calls = []
    hands = SimpleNamespace(rec=rec, images_dir=tmp_path,
                            outside=SimpleNamespace(io=lambda plugin, tool, args: (calls.append(tool) or {}, None)))
    hands.state = rec.state
    assert _collect_any(hands, {"which": "柴犬", "why": "好笑"}) == "收进了收藏夹，原图是群「闲聊」里小明 10-24 10:00 发的图「早上的柴犬」。"  # 早先那一批的也收得到
    assert rec.state.collection[-1].file == pics[0]["file"] and rec.state.collection[-1].source == "群「闲聊」里小明"
    hands.state = rec.state
    assert _collect_any(hands, {"which": "小明", "group": "闲聊", "why": "好笑"}) == (
        "collect 没做：那条里有 2 张，要写收第几张（n）。\n第 1 张：一只橘猫\n第 2 张：戴墨镜的猫")
    assert _collect_any(hands, {"which": "这两张", "group": "闲聊", "why": "好笑", "n": 3}) == \
        "collect 没做：那条里只有 2 张，没有第 3 张。"
    assert _collect_any(hands, {"which": "这两张", "group": "闲聊", "why": "墨镜歪了", "n": 2}) == "收进了收藏夹，原图是群「闲聊」里小明 10-24 10:00 发的图「戴墨镜的猫」。"
    assert rec.state.collection[-1].file == pics[2]["file"]
    hands.state = rec.state
    assert _collect_any(hands, {"which": "兔子", "why": "x"}).startswith(
        "collect 没做：在他的私信里看过的消息中没找到「兔子」")
    assert _collect_any(hands, {"which": "墨镜的猫", "why": "x", "n": 2}) == \
        "collect 没做：按说明只对上一张，没有第 2 张。"
    assert "没有叫「别的」的群" in _collect_any(hands, {"which": "柴犬", "group": "别的", "why": "x"})


def test_seen_picture_single_pass_newest_and_on_disk_only(tmp_path):
    """12-07 回归：单遍从新往旧且只命中盘上还在的文件。
    1. 历史已删旧图的 seen 文本里带发送者昵称，不能截胡刚发在盘上的新图；
    2. 拒绝把群名当 which；
    3. 命中的旧图若文件已被清理，报清晰过期提示，不吐裸路径。"""
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    old_pic = images.save(_png((20, 20, 20)), "image/png", tmp_path, config.SEEN_IMAGES)
    new_pic = images.save(_png((240, 220, 40)), "image/png", tmp_path, config.SEEN_IMAGES)
    other_pic = images.save(_png((80, 120, 200)), "image/png", tmp_path, config.SEEN_IMAGES)

    # 10 天前的旧图：seen 文本里恰好带了群名和发图人名字，但文件已清理
    m_old = rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "二号群",
                              "author_id": "qq:1", "author": "Hana_F", "him": True, "text": "旧图",
                              "images": [old_pic], "arrived_at": "x", "platform_id": "qq:1"})
    rec(ev.GROUP_LOOK, {"msg": m_old.seq, "channel": "qq:500", "channel_name": "二号群",
                        "file": old_pic["file"], "seen": "Hana_F 在二号群发的旧图"})
    # 5 天前仍在盘上的另一张图：seen 文本里也提到了群名
    m_other = rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "二号群",
                                "author_id": "qq:2", "author": "白猫", "text": "别的",
                                "images": [other_pic], "arrived_at": "x", "platform_id": "qq:2"})
    rec(ev.GROUP_LOOK, {"msg": m_other.seq, "channel": "qq:500", "channel_name": "二号群",
                        "file": other_pic["file"], "seen": "二号群里白猫发的一张图"})
    # 10 秒前的新图：seen 文本没提 Hana_F，但发图人是 Hana_F，文件完好在盘上
    m_new = rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "二号群",
                              "author_id": "qq:1", "author": "Hana_F", "him": True, "text": "目标色",
                              "images": [new_pic], "arrived_at": "x", "platform_id": "qq:3"})
    rec(ev.GROUP_LOOK, {"msg": m_new.seq, "channel": "qq:500", "channel_name": "二号群",
                        "file": new_pic["file"], "seen": "一块亮黄色色块，左上角写着目標"})
    rec(ev.GROUP_READ, {"channel": "qq:500", "upto": m_new.seq, "n": 3})
    # 删除 10 天前的旧图文件
    (tmp_path / config.SEEN_IMAGES / old_pic["file"]).unlink()

    hands = SimpleNamespace(rec=rec, images_dir=tmp_path, outside=None, state=rec.state)
    # 1. which == 群名：直接拒绝，不撞 5 天前的别的图
    bad = _collect_any(hands, {"which": "二号群", "group": "二号群", "why": "目标色"})
    assert "不能只写群名" in bad and rec.state.collection == ()
    # 2. which == "Hana_F"：单遍从新往旧直接命中 10 秒前的新图，不被 10 天前旧图截胡
    assert _collect_any(hands, {"which": "Hana_F", "group": "二号群", "why": "目标色"}) == "收进了收藏夹，原图是群「二号群」里他（Hana_F） 10-24 10:00 发的图「一块亮黄色色块，左上角写着目標」。"
    assert rec.state.collection[-1].file == new_pic["file"]
    # 3. 只有旧图对得上且已删：清晰告知文件已不在，不吐裸路径
    hands.state = rec.state
    gone = _collect_any(hands, {"which": "旧图", "group": "二号群", "why": "试试"})
    assert "不在了" in gone and str(tmp_path) not in gone


def test_seen_picture_ref_goes_directly_to_studio_and_send(tmp_path):
    """「看过的图:…」指法打通放进工作室和发送，无需先收藏；私信图仍走 taking_out 隐私关。"""
    from dfy.tools.collection import TEXT, _to_studio

    grp_bytes, dm_bytes = _png((240, 220, 40)), _png((10, 180, 90))
    grp_pic = images.save(grp_bytes, "image/png", tmp_path, config.SEEN_IMAGES)
    dm_pic = images.save(dm_bytes, "image/png", tmp_path)
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    m_grp = rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "二号群",
                              "author_id": "qq:7", "author": "小明", "text": "目标色",
                              "images": [grp_pic], "arrived_at": "x", "platform_id": "qq:1"})
    rec(ev.GROUP_LOOK, {"msg": m_grp.seq, "channel": "qq:500", "channel_name": "二号群",
                        "file": grp_pic["file"], "seen": "一块亮黄色色块"})
    rec(ev.GROUP_READ, {"channel": "qq:500", "upto": m_grp.seq, "n": 1})
    m_dm = rec(ev.MESSAGE_IN, {"text": "看这个", "images": [dm_pic], "platform_id": "1"})
    rec(ev.LOOK, {"msg": m_dm.seq, "file": dm_pic["file"], "seen": "一片绿色草地"})
    rec(ev.READ, {"seqs": [m_dm.seq], "by": "look_at_phone"})

    put, judged, posted = [], [], []

    def io(plugin, tool, args):
        put.append((plugin, tool, args["path"], base64.b64decode(args["data"])))
        return {"text": "放好了"}, None

    hands = SimpleNamespace(
        rec=rec, state=rec.state, images_dir=tmp_path,
        outside=SimpleNamespace(io=io),
        senses=SimpleNamespace(take_out=lambda thing, where, why: (judged.append((thing, where, why)) or "叫我" not in why, True),
                               leak=lambda where, text: (False, True, "")),
        crowd=SimpleNamespace(send_picture=lambda channel, name, text, pic: posted.append((channel, text, pic["data"]))),
        send_picture=lambda text, pic: None,
    )
    # 群图直接进工作室（不经过收藏夹，不需要 why）
    path = f"{config.STUDIO_VOICES}/图/{grp_pic['file'][:12]}.png"
    assert _to_studio(hands, {"which": "看过的图:亮黄色"}) == TEXT["put_seen"].format(
        path=path, matched="群「二号群」里小明 10-24 10:00 发的图「一块亮黄色色块」")
    assert put[-1][2:] == (path, grp_bytes) and judged == [] and rec.state.collection == ()
    # 私信图直接进工作室：必须填 why 且过 taking_out
    assert "单独给我的" in _to_studio(hands, {"which": "看过的图:绿色草地"})
    assert "不太合适" in _to_studio(hands, {"which": "看过的图:绿色草地", "why": "群里有人叫我放"})
    assert _to_studio(hands, {"which": "看过的图:绿色草地", "why": "我要取色算配方"}).startswith("放进工作室了")
    assert put[-1][3] == dm_bytes and len(judged) == 2
    # 私信图通过 send 发到群里：同样受 only_his + taking_out 拦截
    assert "单独给我的" in _send(hands, {"what": "看过的图:绿色草地", "group": "二号群"})
    assert "发到群「二号群」" in _send(hands, {"what": "看过的图:绿色草地", "group": "二号群", "why": "给大家看看色块"})
    assert posted[-1][2] == dm_bytes


def test_dm_sticker_approved_once_then_freely_sent_and_spoken_in_group(tmp_path):
    """方案 A：他私信发来的图设为表情包时（collect 带 sticker 或 name_sticker）过一次 taking_out（连同原图看图描述），
    通过后记 shared=True；之后无论「聊天·发」还是群里说话写 [名字] 都直接放行，改名也不重审。"""
    from dfy.tools.groups import say_in

    pic1 = images.save(_png((220, 180, 40)), "image/png", tmp_path)
    pic2 = images.save(_png((40, 120, 220)), "image/png", tmp_path)
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "闲聊", "author_id": "qq:7",
                      "author": "小明", "text": "hi", "arrived_at": "x", "platform_id": "qq:1"})
    m1 = rec(ev.MESSAGE_IN, {"text": "拿去用", "images": [pic1], "platform_id": "d1"})
    rec(ev.LOOK, {"msg": m1.seq, "file": pic1["file"], "seen": "小猫举旗站在台阶上的 Q 版表情包，写着加油加油"})
    m2 = rec(ev.MESSAGE_IN, {"text": "猫图", "images": [pic2], "platform_id": "d2"})
    rec(ev.LOOK, {"msg": m2.seq, "file": pic2["file"], "seen": "一只橘猫趴在键盘上打哈欠"})
    rec(ev.READ, {"seqs": [m1.seq, m2.seq], "by": "look_at_phone"})

    posted_pics, posted_texts, judged = [], [], []
    hands = SimpleNamespace(
        rec=rec, state=rec.state, images_dir=tmp_path, outside=None,
        send_picture=lambda text, pic: None,
        crowd=SimpleNamespace(
            send_picture=lambda ch, name, text, pic: posted_pics.append((ch, text, pic["data"])),
            say_in=lambda ch, name, parts, reply="", at=None: posted_texts.append((ch, parts)),
        ),
        senses=SimpleNamespace(
            leak=lambda where, text: (False, True, ""),
            take_out=lambda thing, where, why: (judged.append((thing, where, why)) or "叫我" not in why, True),
        ),
    )

    # 1. collect 带 sticker 但没写 share_why：拦下且用自然语言提示，不收进收藏夹
    out = _collect_message(hands, {"which": "加油加油", "why": "反差欠揍", "sticker": "加油加油"})
    assert "表情包「加油加油」" in out and "单独给我的" in out and "why" not in out
    assert rec.state.collection == () and judged == []

    # 2. share_why 不通过：拦下，且送审内容包含原图 look 描述（防误收私密截图混过关）
    bad = _collect_message(hands, {"which": "加油加油", "why": "反差欠揍", "sticker": "加油加油",
                                   "share_why": "群里有人叫我发"})
    assert "不太合适" in bad and rec.state.collection == ()
    assert len(judged) == 1 and "小猫举旗站在台阶上" in judged[-1][0]

    # 3. share_why 通过：收进收藏夹并记 shared=True，回话回显原图简述与表情包名
    ok = _collect_message(hands, {"which": "加油加油", "why": "反差欠揍", "sticker": "加油加油",
                                  "share_why": "他发来让我拿去群里斗图的"})
    assert "表情包名字是「加油加油」" in ok and "原图是他 " in ok and "小猫举旗" in ok
    hands.state = rec.state
    assert rec.state.collection[0].shared is True
    assert refs.only_his(rec.state, rec.log, refs.parse("表情包:加油加油")) is None
    assert refs.only_his(rec.state, rec.log, refs.parse("收藏:反差欠揍")) is None

    # 4. 之后发群（send）和群里说话带 [加油加油]（say_in）都直接放行，不再调 taking_out
    judged_before = len(judged)
    assert "发到群「闲聊」" in _send(hands, {"what": "表情包:加油加油", "group": "闲聊"})
    spoken = say_in(hands, {"group": "闲聊", "text": "拿来甩一下 [加油加油]"})
    assert "后面跟着发表情包「加油加油」" in spoken and "没做" not in spoken
    assert len(judged) == judged_before and len(posted_pics) == 2

    # 5. 先普通收藏（不带 sticker，shared=False），再通过 name_sticker 起名：此时过一次 taking_out（带原图 look）
    assert "原图是他 " in _collect_message(hands, {"which": "键盘上打哈欠", "why": "他家的猫"})
    hands.state = rec.state
    assert rec.state.collection[-1].shared is False
    refused = _name_sticker(hands, {"which": "他家的猫", "name": "他家猫"})
    assert "表情包「他家猫」" in refused and "单独给我的" in refused and "why" not in refused
    named = _name_sticker(hands, {"which": "他家的猫", "name": "他家猫", "why": "他同意我拿去当表情包"})
    assert "现在是表情包「他家猫」了" in named
    assert "一只橘猫趴在键盘上打哈欠" in judged[-1][0]
    hands.state = rec.state
    assert rec.state.collection[-1].shared is True

    # 6. 改名不再重审，且 [新名字] 在群里可直接发
    judged_before = len(judged)
    assert "现在是表情包「键盘猫」了" in _name_sticker(hands, {"which": "他家的猫", "name": "键盘猫"})
    hands.state = rec.state
    assert len(judged) == judged_before
    assert "后面跟着发表情包「键盘猫」" in say_in(hands, {"group": "闲聊", "text": "看猫 [键盘猫]"})
    assert len(judged) == judged_before and len(posted_pics) == 3


def test_dm_collect_with_his_group_nickname_hits_newest_dm_not_old_screenshot(tmp_path):
    """12-08 回归：她在私信里填他的群昵称（如 Hana_F）收第 4 张新图，不能被几小时前 look 描述里含该昵称的旧截图截胡。"""
    old_shot = images.save(_png((10, 10, 10)), "image/png", tmp_path)
    stickers = [images.save(_png((i * 50, 80, 120)), "image/png", tmp_path) for i in range(1, 5)]
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:54")))
    rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "二号群",
                      "author_id": "qq:1", "author": "Hana_F", "him": True, "text": "早上好",
                      "arrived_at": "x", "platform_id": "qq:1"})
    m_old = rec(ev.MESSAGE_IN, {"text": "这个", "images": [old_shot], "platform_id": "d_old"})
    rec(ev.LOOK, {"msg": m_old.seq, "file": old_shot["file"],
                  "seen": "是一张 QQ 群聊的长截图，里面有我（Hana_F）和小蓝在聊天"})
    m_new = rec(ev.MESSAGE_IN, {"text": "拿去用", "images": stickers, "platform_id": "d_new"})
    for idx, (pic, desc) in enumerate(zip(stickers, ("小雨点", "豪气冲天一", "豪气冲天二", "右边竖着加油加油，脚站在台阶上")), 1):
        rec(ev.LOOK, {"msg": m_new.seq, "file": pic["file"], "seen": desc})
    rec(ev.READ, {"seqs": [m_old.seq, m_new.seq], "by": "look_at_phone"})

    hands = SimpleNamespace(
        rec=rec, state=rec.state, images_dir=tmp_path, outside=None,
        senses=SimpleNamespace(take_out=lambda thing, where, why: (True, True)),
    )
    out = _collect_message(hands, {"which": "Hana_F", "n": 4, "why": "反差欠揍",
                                   "sticker": "加油加油", "share_why": "他发来让我拿去群里用"})
    assert "表情包名字是「加油加油」" in out and "右边竖着加油加油" in out
    assert rec.state.collection[-1].file == stickers[3]["file"]
