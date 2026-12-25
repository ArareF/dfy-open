"""她指一样东西的写法（dfy/tools/refs.py）：发东西、参考图、替她听都认同一种。"""

from types import SimpleNamespace

from dfy import events as ev, images
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.tools import refs

from .conftest import DAY


def _what(raw):
    got = refs.parse(raw)
    return got.kind, got.which


def test_one_way_to_point_at_a_thing():
    """写法解析成那一样东西：收藏写的是她的话，工作室的路径写成规范的样子。编号不再认（11-27）。"""
    assert _what("收藏:橘猫打滚") == _what("收藏： 橘猫打滚 ") == (refs.COLLECTED, "橘猫打滚")
    assert _what("我:完全体") == _what("我：完全体") == (refs.SELF, "完全体")
    for raw in ("工作室:画的/猫.png", "画的/猫.png", "./画的/猫.png", "画的//猫.png", "工作室：./画的/x/../猫.png"):
        assert _what(raw) == (refs.STUDIO, "画的/猫.png"), raw
    assert _what("#12")[0] == _what("12")[0] == refs.STUDIO  # 光写数字不是收藏
    assert _what(None) == (refs.STUDIO, "")
    assert _what("贴纸:晚安") == _what("贴纸： 晚安") == (refs.PACK, "晚安")  # 贴纸是表情包的旧叫法
    assert _what("表情包:晚安") == _what("表情包： 晚安") == (refs.PACK, "晚安")  # 她自己的表情包
    assert _what("看过的图:亮黄色") == _what("看过： 亮黄色 ") == (refs.SEEN, "亮黄色")
    assert refs.parse(" 收藏:橘猫 ").raw == "收藏:橘猫"  # 她原样写的留着，照实说时用


def _rec():
    return Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))


def _keep(rec, description, tags=(), source="网上", file=None):
    rec(ev.COLLECT, {"op": "add", "description": description, "seen": "", "tags": list(tags), "url": "", "title": "",
                     "alt": "", "source": source, "file": file or f"{len(rec.state.collection):064d}.png"})
    return rec.state.collection[-1]


def test_she_points_at_a_collected_picture_with_her_own_words():
    """她收它时写的话里的一段、或一个标签，对上一张就是它；全角半角、大小写、空白和引号不算。
    对上好几张不猜，列出那几张写的话（不带编号）；整句对上的优先，整句一样的取最新的；一张都没对上照实说。"""
    rec = _rec()
    cat = _keep(rec, "橘猫在键盘上打滚", ["猫", "Keyboard"])
    shades = _keep(rec, "戴墨镜的猫一脸得意", ["猫"])
    dog = _keep(rec, "柴犬")
    dog_too = _keep(rec, "柴犬又来了")
    s = rec.state
    for said in ("键盘上打滚", " 键盘 上 打滚 ", "「橘猫」", "keyboard", "ＫＥＹＢＯＡＲＤ"):
        assert refs.collected(s, refs.parse(f"收藏:{said}")) == (cat, ""), said
    assert refs.collected(s, refs.parse("收藏:墨镜"))[0] is shades
    item, why = refs.collected(s, refs.parse("收藏:猫"))
    assert item is None and "有 2 张" in why and "橘猫在键盘上打滚" in why and "戴墨镜的猫一脸得意" in why
    assert "#" not in why
    assert refs.collected(s, refs.parse("收藏:柴犬"))[0] is dog  # 整句对上的那张，不和「柴犬又来了」混
    again = _keep(rec, "柴犬")
    assert refs.collected(rec.state, refs.parse("收藏:柴犬"))[0] is again  # 整句一样的取最新的
    assert refs.collected(rec.state, refs.parse("收藏:又来了"))[0] is dog_too
    item, why = refs.collected(rec.state, refs.parse("收藏:兔子"))
    assert item is None and "没有写着「兔子」" in why
    assert refs.collected(rec.state, refs.parse("收藏:"))[0] is None
    assert refs.collected(rec.state, refs.parse("画的/猫.png")) == (None, "")


# ---- 只给他的：往群里发、往网上发、当参考图，都按这一处认 ----

HIS, WEB, GROUP = "他发的橘猫", "网上的墨镜猫", "群里的柴犬"


def _log():
    rec = _rec()
    _keep(rec, HIS, source="他")
    _keep(rec, WEB)
    _keep(rec, GROUP, source="群「闲聊」里小明")
    rec(ev.DRAW, {"prompt": "照他发的猫画", "refs": [f"收藏:{HIS}"], "path": "画的/his.png", "private": True})
    rec(ev.DRAW, {"prompt": "自己想画的", "refs": [], "path": "画的/mine.png", "private": False})
    rec(ev.COMPOSE, {"prompt": "照他发的照片写", "refs": [f"收藏:{HIS}"], "path": "作曲的/his.mp3", "private": True})
    return rec


def test_only_his_knows_one_kind():
    """只给他的只有一种：收藏里来源是"他"的。工作室里的都已经在外面了（「他发的/」下的放进去时写过理由），
    照他私信的东西做的画、作的曲是她的作品；群里别人发的、网上的、人设图、贴纸都不算。"""
    rec = _log()
    s, log = rec.state, rec.log
    for raw in (f"收藏:{HIS}", *writings(HIS)):
        assert refs.only_his(s, log, refs.parse(raw)), raw
    for raw in (f"收藏:{WEB}", f"收藏:{GROUP}", "收藏:兔子", "画的/mine.png", "画的/别的.png",
                "画的/his.png", "工作室:画的/his.png", "作曲的/his.mp3", "他发的/1.ogg", "工作室:他发的/猫.png",
                "我:完全体", "贴纸:晚安", "表情包:晚安", ""):
        assert refs.only_his(s, log, refs.parse(raw)) is None, raw
    # 判和找是同一样：只给他的那一张，换个写法找到的还是它
    for raw in writings(HIS):
        assert refs.collected(s, refs.parse(raw))[0].description == HIS, raw


def test_only_his_catches_dm_seen_pictures_and_allows_group_seen_pictures(tmp_path):
    """「看过的图:…」指法也走 only_his：他私信发来的图算只给他的，群里看过的图不算。"""
    from dfy import config
    dm_pic = images.save(b"\x89PNG\r\n\x1a\n" + b"dm", "image/png", tmp_path)
    grp_pic = images.save(b"\x89PNG\r\n\x1a\n" + b"grp", "image/png", tmp_path, config.SEEN_IMAGES)
    rec = _rec()
    m1 = rec(ev.MESSAGE_IN, {"text": "目标色", "images": [dm_pic], "platform_id": "1"})
    dm = rec(ev.LOOK, {"msg": m1.seq, "file": dm_pic["file"], "seen": "一块亮黄色色块"})
    rec(ev.READ, {"seqs": [m1.seq], "by": "look_at_phone"})
    m2 = rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "二号群",
                           "author_id": "qq:7", "author": "小明", "text": "看这个",
                           "images": [grp_pic], "arrived_at": "x", "platform_id": "qq:2"})
    group = rec(ev.GROUP_LOOK, {"msg": m2.seq, "channel": "qq:500", "channel_name": "二号群",
                                "file": grp_pic["file"], "seen": "八支颜料管"})
    rec(ev.GROUP_READ, {"channel": "qq:500", "upto": m2.seq, "n": 1})
    assert refs.only_his(rec.state, rec.log, refs.parse("看过的图:亮黄色"), tmp_path) == refs.HIS
    assert refs.only_his(rec.state, rec.log, refs.parse("看过的图:颜料管"), tmp_path) is None
    assert refs.only_his(rec.state, rec.log, refs.parse(f"看过的图:#{dm.seq}"), tmp_path) == refs.HIS
    assert refs.only_his(rec.state, rec.log, refs.parse(f"看过的图:#{group.seq}"), tmp_path) is None
    key = f"#{group.seq}"
    got, why = refs.find_seen(rec.log, tmp_path, key, group=SimpleNamespace(channel="qq:500"), n=1)
    assert not why and got.file == grp_pic["file"]
    assert "没找到" in refs.find_seen(rec.log, tmp_path, key, group=SimpleNamespace(channel="qq:501"))[1]
    assert "没找到" in refs.find_seen(rec.log, tmp_path, f"#{m2.seq}")[1]
    assert "没找到" in refs.find_seen(rec.log, tmp_path, "#999999")[1]
    assert "没有第 2 张" in refs.find_seen(rec.log, tmp_path, key, n=2)[1]
    (images.folder(grp_pic, tmp_path) / grp_pic["file"]).unlink()
    assert "文件已经不在了" in refs.find_seen(rec.log, tmp_path, key)[1]


def test_seen_number_selects_one_image_and_draw_does_not_suggest_n(tmp_path):
    rec = _rec()
    pics = [images.save(data, "image/png", tmp_path) for data in (b"cat", b"dog")]
    msg = rec(ev.MESSAGE_IN, {"text": "两只宠物", "images": pics, "platform_id": "1"})
    looks = [rec(ev.LOOK, {"msg": msg.seq, "file": p["file"], "seen": desc})
             for p, desc in zip(pics, ("猫", "狗"))]
    got, why = refs.find_seen(rec.log, tmp_path, f"#{looks[0].seq}", allow_n=False)
    assert not why and got.file == pics[0]["file"]
    assert "要写收第几张（n）" in refs.find_seen(rec.log, tmp_path, "他")[1]
    assert refs.find_seen(rec.log, tmp_path, "他", allow_n=False) == (
        None, "那条里有 2 张，分不清是哪一张，照下面写具体一点。\n第 1 张：猫\n第 2 张：狗")


def test_only_his_allows_shared_dm_sticker_and_blocks_unshared():
    """他私信发来并经审核标记 shared=True 的收藏项/表情包，only_his 放行；未标记的照旧拦。"""
    rec = _rec()
    rec(ev.COLLECT, {"op": "add", "description": "未审的猫", "seen": "", "tags": [], "url": "", "title": "",
                     "alt": "", "source": "他", "storage": "身体", "file": f"{1:064d}.png", "sticker": "未审猫"})
    rec(ev.COLLECT, {"op": "add", "description": "已审表情包", "seen": "", "tags": [], "url": "", "title": "",
                     "alt": "", "source": "他", "storage": "身体", "file": f"{2:064d}.png", "sticker": "加油加油",
                     "shared": True})
    s, log = rec.state, rec.log
    assert refs.only_his(s, log, refs.parse("表情包:未审猫")) == refs.HIS
    assert refs.only_his(s, log, refs.parse("收藏:未审的猫")) == refs.HIS
    assert refs.only_his(s, log, refs.parse("表情包:加油加油")) is None
    assert refs.only_his(s, log, refs.parse("收藏:已审表情包")) is None


def writings(said: str) -> tuple[str, ...]:
    """收藏夹里写着 said 的那张的几种别的写法：截一段、加空白和引号、全角（往群里发、往网上发的测试也用）。
    said 要至少三个字，截掉第一个字还能只对上它。"""
    wide = said.translate(str.maketrans("abcdefghijklmnopqrstuvwxyz", "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ"))
    return f"收藏:{said[1:]}", f"收藏： 「{said}」", f"收藏:{' '.join(said)}", f"收藏:{wide}"
