"""它自己的说话方式（revise 的说话方式，她用 note 调到；拼进开会话时的系统提示）和把工作室的图发给他，设计文档第 6 节。"""

import json


from dfy import events as ev
from dfy import memdoc, prompting
from dfy.core import brief
from studio.server import build_server
from studio.workspace import Workspace

from .outside import PNG, outside
from .test_look_at_phone import BOX, Hands


def revise(hands, night=False, text=None, **args):
    """text：加一条（11-03 起一条条加、改、删）。"""
    if text is not None:
        args["add"] = [{"text": text}]
    return BOX.call(hands, "revise", json.dumps({"doc": "说话方式"} | args, ensure_ascii=False), night=night)


def test_default_style_until_revised():
    h = Hands()
    text = brief.system(h.state, "")
    assert "分享东西就像随手甩给熟人" in text and "没看完的别说看完了" in text  # 钉死的那条在世界说明里
    assert "$style" not in text


def styles(h):
    return [e for e in h.log.all() if e.kind == ev.SPEECH_STYLE]


def seen(h, **p):
    return h.rec(ev.SEEN, {"source": "网上", "platform": "bilibili", "title": "评论区", "summary": "有人说：笑死，这也行",
                           "checked": True, "flagged": False} | p).seq


def test_revise_speech_freely_without_sources():
    """12-03 松绑：改说话方式不再要求交原话依据，随时按自己感受增删改；空内容仍照实拒。"""
    h = Hands()
    assert revise(h, text=" ") == "revise 没做：什么也没写。"
    assert not styles(h) and h.state.speech_style is None
    assert revise(h, text="- 随口说，不端架子").startswith("改好了")
    [e] = styles(h)
    assert e.payload["sources"] == [] and "随口说，不端架子" in e.payload["text"]


def test_revise_speech_takes_effect_next_turn_any_time():
    h = Hands()
    said = revise(h, edit=[{"which": "随手甩给熟人", "text": "- 甩链接，跟一句吐槽\n"}])
    assert said == "改好了说话方式：改了 1 条，现在一共 9 条。下一段起照新的说。"
    [e] = [e for e in h.log.all() if e.kind == ev.SPEECH_STYLE]
    assert e.payload["sources"] == [] and e.payload["ops"]["edit"][0]["text"] == "- 甩链接，跟一句吐槽"
    text = brief.system(h.state, "")
    assert "- 甩链接，跟一句吐槽" in text and "分享东西就像随手甩给熟人" not in text and "[4]" not in text  # 不带编号
    assert "记不清或说不准的，就照实说不知道" in text  # 钉死的两条在世界说明里，还在
    # 夜里也能改、删
    assert revise(h, night=True, drop=[{"which": "说过的话不用重头再讲", "why": "和甩链接那条说的是一件事"}]).startswith("改好了")
    assert [x.id for x in h.state.speech_style.items] == list(range(1, 9))


def test_adding_one_line_keeps_the_rest():
    h = Hands()
    revise(h, text="- 甩链接")
    text = memdoc.plain(h.state.speech_style)
    assert "分享东西就像随手甩给熟人" in text and text.endswith("\n- 甩链接")
    [e] = h.log.of_kinds(ev.SPEECH_STYLE)
    assert e.payload["text"] == text
    assert e.payload["ops"] == {"add": [{"id": 10, "section": "", "text": "- 甩链接"}]}


def studio_rig(awake_at, tmp_path):
    plugins, _ = outside(tmp_path, studio=False)
    workspace = Workspace(tmp_path / "studio", worker_uid=None)
    plugins.inner._servers["studio"] = build_server(workspace)
    plugins.names += ("studio",)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "events.db")
    rig.awake.boot()  # 全新的档案一起来就开了一段（工具在这时组好）
    return rig, workspace


def show(rig, **args):
    args = {"what": args.pop("path")} | args
    return rig.awake.toolbox.call(rig.awake, "send", json.dumps(args, ensure_ascii=False), night=False)


def test_show_studio_picture_sends_attachment(awake_at, tmp_path):
    rig, workspace = studio_rig(awake_at, tmp_path)
    (workspace.root / "sv").mkdir(parents=True, exist_ok=True)
    (workspace.root / "sv" / "s0_0.png").write_bytes(PNG)
    assert show(rig, path="sv/s0_0.png", about="海边的一座灯塔") == "「sv/s0_0.png」排好了，按打字速度用聊天软件发给他。"
    [o] = rig.awake.outbox.queue
    assert o.text == "（发了一张图：海边的一座灯塔）" and o.image["data"] == PNG and o.image["type"] == "image/png"
    assert not rig.awake.state.collection  # 不进收藏夹
    assert show(rig, path="sv/nope.png").startswith("send 没做成：图没取出来")
    assert len(rig.awake.outbox.queue) == 1


def test_show_studio_picture_only_with_studio(awake_at, tmp_path):
    plugins, _ = outside(tmp_path, studio=False)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "events.db")
    rig.awake.boot()
    out = rig.awake.toolbox.call(rig.awake, "send", json.dumps({"what": "sv/a.png"}), night=False)
    assert out.startswith("send 没做：现在没接着工作室")



def test_studio_text_gives_the_site_address_when_deployed(monkeypatch):
    monkeypatch.delenv("DFY_STUDIO_SITE_URL", raising=False)
    plain = prompting.studio_text()
    assert "放进 `site/` 的网页他能在浏览器里打开。" in plain and "$site" not in plain and "https://" not in plain
    monkeypatch.setenv("DFY_STUDIO_SITE_URL", "https://box.ts.net:8443")
    text = prompting.studio_text()
    assert "https://box.ts.net:8443/walks/" in text and "给完整的链接" in text


def send_file(rig, **args):
    args = {"what": args.pop("path")} | args
    return rig.awake.toolbox.call(rig.awake, "send", json.dumps(args, ensure_ascii=False), night=False)


def test_send_studio_file(awake_at, tmp_path):
    """工作室的文件、音频发给他：字节跟着排队、不进事件表；发出去记 send_as。"""
    rig, workspace = studio_rig(awake_at, tmp_path)
    (workspace.root / "歌").mkdir(parents=True, exist_ok=True)
    (workspace.root / "歌" / "一.mp3").write_bytes(b"\xff\xfbfake")
    assert send_file(rig, path="歌/一.mp3", about="第一首", voice=True) == "「歌/一.mp3」排好了，按打字速度用聊天软件发给他。"
    [o] = rig.awake.outbox.queue
    assert o.text == "（发了一段语音：第一首）" and o.image["data"] == b"\xff\xfbfake"
    assert o.image["send_as"] == "voice" and o.image["name"] == "一.mp3"
    payload = rig.awake.outbox.send(o)
    assert payload["image"] == {"id": None, "file": "歌/一.mp3", "send_as": "voice"}
    assert send_file(rig, path="歌/一.mp3").endswith("按打字速度用聊天软件发给他。")
    assert rig.awake.outbox.queue[-1].image["send_as"] == "file"
    assert send_file(rig, path="歌/没有.mp3").startswith("send 没做成：文件没取出来")
    (workspace.root / "歌" / "词.txt").write_bytes("词".encode())
    assert send_file(rig, path="歌/词.txt", voice=True).startswith("send 没做：.txt不能当语音发")
    assert send_file(rig, path="他发的/1.wav", group="没这个群").startswith("send 没做：没有叫")
