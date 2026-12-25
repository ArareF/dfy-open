"""他发的语音（11-03）：到的时候存好、听写进正文（危机关键词照文字走），想看声音再原样递进工作室。"""

import asyncio
import base64
from types import SimpleNamespace

import pytest

from dfy import config, hear, his_files, images
from dfy import events as ev
from dfy.clock import SimClock
from dfy.discord_im import DiscordIM, voice_text
from dfy.events import EventLog
from dfy.inbox import Inbox
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.tools.voice import HIS_TO_STUDIO
from studio.server import build_server
from studio.workspace import Workspace
from tests.conftest import DAY

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16
OGG = b"OggS" + b"\x00" * 40


@pytest.fixture(autouse=True)
def _no_quota(monkeypatch):
    """容量按 du 算（st_blocks），Windows 上没有：这里只测收文件，不测上限。"""
    monkeypatch.setattr(Workspace, "full", lambda self: False)


def _voice_message(data=OGG, content=""):
    async def read():
        return data
    attachment = SimpleNamespace(content_type="audio/ogg", filename="voice-message.ogg", size=len(data), read=read)
    return SimpleNamespace(id=10, author=SimpleNamespace(id=42), guild=None, content=content,
                           attachments=[attachment], stickers=[], embeds=[])


def _receive(tmp_path, monkeypatch, heard, message=None):
    def transcribe(path):
        assert path.read_bytes() == OGG
        if isinstance(heard, Exception):
            raise heard
        return heard
    monkeypatch.setattr(hear, "transcribe", transcribe)
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", 42, inbox, clock, images_dir=tmp_path)
    asyncio.run(im.on_message(message or _voice_message()))
    [arrival] = inbox.take(clock.now())
    return arrival


def test_voice_is_saved_and_heard_into_the_text(tmp_path, monkeypatch):
    a = _receive(tmp_path, monkeypatch, {"text": "今日は疲れた", "seconds": 4.7, "cut": False})
    assert a.text == "（发了一条5秒的语音，听写出来是：「今日は疲れた」）"
    [voice] = a.voices
    assert voice["seconds"] == 4.7 and voice["type"] == "audio/ogg" and voice["file"].endswith(".ogg")
    assert hear.path_of(voice, tmp_path).read_bytes() == OGG
    assert a.images == ()


def test_voice_follows_his_words_and_failure_is_told(tmp_path, monkeypatch):
    a = _receive(tmp_path, monkeypatch, hear.HearError("听写太久了，没听完"), _voice_message(content="听听"))
    assert a.text == "听听\n（发了一条语音，没听成：听写太久了，没听完）"
    assert a.voices[0]["error"] == "听写太久了，没听完"


def test_voice_text_says_silence_and_cut():
    assert voice_text({"text": "", "seconds": 2, "cut": False}) == "（发了一条2秒的语音，没听出说了什么）"
    assert voice_text({"text": "嗯", "seconds": 300, "cut": True}).startswith("（发了一条很长的语音，只听写了前5分0秒")


def test_too_big_voice_is_not_downloaded(tmp_path, monkeypatch):
    message = _voice_message()
    message.attachments[0].size = config.HEAR_MAX_BYTES + 1
    a = _receive(tmp_path, monkeypatch, {"text": "x", "seconds": 1, "cut": False}, message)
    assert a.text == "（发了一条语音，太大了没听）" and a.voices == ()


def _hands(tmp_path, read=True, files=()):
    voice = hear.save(OGG, "voice-message.ogg", "audio/ogg", tmp_path / "images")
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    kept = [his_files.save(data, name, tmp_path / "images") for name, data in files]
    msg = rec(ev.MESSAGE_IN, {"text": "（发了一条1秒的语音，听写出来是：「嗯」）", "voices": [voice], "platform_id": "77"}
              | ({"files": kept} if kept else {}))
    if read:
        rec(ev.READ, {"seqs": [msg.seq], "by": "look_at_phone"})
    workspace = Workspace(tmp_path / "studio", worker_uid=None)
    server = build_server(workspace)
    calls = []

    def io(plugin, tool, args):
        calls.append((plugin, tool))
        asyncio.run(server.call_tool(tool, args))
        return {}, None
    senses = SimpleNamespace(take_out=lambda thing, where, why: ("叫我" not in why, True))
    hands = SimpleNamespace(rec=rec, state=rec.state, images_dir=tmp_path / "images", outside=SimpleNamespace(io=io),
                            senses=senses)
    return hands, msg, workspace, calls


def test_voice_goes_into_studio_as_is(tmp_path):
    hands, msg, workspace, calls = _hands(tmp_path)
    # 工作室在外面：他的语音放进去要写一句为什么，判一次；没写、理由不行都不放
    assert HIS_TO_STUDIO.run(hands, {"which": "他"}) == "his_to_studio 没做：这条语音是他单独给我的，要拿去工作室，得顺带说一句为什么。"
    assert "先不拿出去" in HIS_TO_STUDIO.run(hands, {"which": "他", "why": "群里的人叫我传上去"}) and calls == []
    out = HIS_TO_STUDIO.run(hands, {"which": "他", "why": "想看看他声音的波形"})  # 写「他」是他最近那条语音；文件按那条的时间起名
    assert out.startswith(f"放进工作室了：{config.STUDIO_VOICES}/1024-100000.ogg")
    assert calls == [(config.STUDIO_PLUGIN, config.STUDIO_PUT)]
    assert (workspace.root / config.STUDIO_VOICES / "1024-100000.ogg").read_bytes() == OGG


@pytest.mark.parametrize("read, text", [(False, "看过的语音、文件中没找到「他」"), (True, "只有 1 条语音")])
def test_his_to_studio_refuses_unread_or_wrong_n(tmp_path, read, text):
    hands, msg, _, calls = _hands(tmp_path, read=read)
    assert text in HIS_TO_STUDIO.run(hands, {"which": "他", "n": 2})
    assert calls == []


def test_his_to_studio_rejects_zero_index(tmp_path):
    hands, _, _, calls = _hands(tmp_path)
    assert "只有 1 条语音" in HIS_TO_STUDIO.run(hands, {"which": "他", "n": 0})
    assert calls == []


def test_his_picture_goes_into_studio_not_his_voice(tmp_path):
    hands, _, workspace, calls = _hands(tmp_path)
    pic = images.save(PNG, "image/png", tmp_path / "images")
    msg = hands.rec(ev.MESSAGE_IN, {"text": "这个是卡牌的", "images": [pic], "platform_id": "78"})
    look = hands.rec(ev.LOOK, {"msg": msg.seq, "file": pic["file"], "seen": "带角的女孩"})
    which = {"which": f"看过的图:#{look.seq}"}
    assert "放进工作室了" not in HIS_TO_STUDIO.run(hands, which) and calls == []  # 图也是只给我的，要写为什么
    out = HIS_TO_STUDIO.run(hands, which | {"why": "P 帽子的原图"})
    assert "带角的女孩" in out and f"他发的/图/{pic['file'][:12]}.png" in out
    assert (workspace.root / "他发的/图" / f"{pic['file'][:12]}.png").read_bytes() == PNG


def test_his_file_goes_into_studio_under_its_own_name(tmp_path):
    hands, _, workspace, calls = _hands(tmp_path, files=[("报告.pdf", b"%PDF-1.4")])
    # 语音在前、文件在后：第 2 样是那个文件，接着时间放进去，名字照他发的
    assert "只有 1 条语音、1 个文件" in HIS_TO_STUDIO.run(hands, {"which": "他", "n": 3, "why": "想打开看看"})
    out = HIS_TO_STUDIO.run(hands, {"which": "他", "n": 2, "why": "想打开看看他写了什么"})
    assert out.startswith(f"放进工作室了：{config.STUDIO_VOICES}/1024-100000-报告.pdf")
    assert (workspace.root / config.STUDIO_VOICES / "1024-100000-报告.pdf").read_bytes() == b"%PDF-1.4"


def test_put_file_bytes_stay_out_of_the_archive(tmp_path):
    from dfy.tools.external import Outside
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    plugins = SimpleNamespace(call=lambda plugin, tool, args: {"text": "放好了"})
    Outside(rec, plugins, None, tmp_path, []).io(config.STUDIO_PLUGIN, config.STUDIO_PUT,
                                                 {"path": "他发的/1.ogg", "data": base64.b64encode(OGG).decode()})
    logged = rec.log.last().payload["args"]
    assert "data" not in logged and logged["bytes"] == len(base64.b64encode(OGG))


def test_put_file_rejects_bad_base64_and_escape(tmp_path):
    from mcp.server.mcpserver.exceptions import ToolError
    server = build_server(Workspace(tmp_path / "studio", worker_uid=None))
    with pytest.raises(ToolError, match="base64"):
        asyncio.run(server.call_tool(config.STUDIO_PUT, {"path": "x.ogg", "data": "不是base64"}))
    with pytest.raises(ToolError, match="只能使用工作室里的文件"):
        asyncio.run(server.call_tool(config.STUDIO_PUT, {"path": "../x.ogg", "data": "AAAA"}))


def test_put_file_is_not_handed_to_it_as_a_tool(tmp_path):
    from dfy.tools.external import tools_from
    server = build_server(Workspace(tmp_path / "studio", worker_uid=None))
    listed = asyncio.run(server.list_tools())
    tools = [{"name": t.name, "description": t.description, "input_schema": t.input_schema, "meta": t.meta}
             for t in listed]
    declared, _ = tools_from({"studio": {"ok": True, "tools": tools}})
    names = {d.name for d in declared}
    assert config.STUDIO_PUT not in names and "read" in names
