"""手机上的客户端：说了能出她的话的手机（hello 的
speech）一连上就是一台能去的客户端，开着应用就算他在跟前；她自己过去（「面对面」的 at）以后正文从那台出，和别的客户端
一样走 face。看不看他给的画面（「面对面」的 see）不决定话走哪。图、文件、语音（「聊天·发」）只走聊天软件。
不出网（通道只连本机）。"""

import base64
import io
import json
import wave
from datetime import timedelta

from dfy import config, devices
from dfy import events as ev
from dfy.devices import Signal
from dfy.outbox import NO_CLIENT, Outgoing
from dfy.pet import check_hello
from dfy.replay import replay
from dfy.state import fold

from .test_pet import QUIET, Body, at, recv
from .test_pet import _close_logs as _close_logs, channel as channel  # 夹具

EYE = "安卓手机"
EYE_HELLO = {"type": "hello", "version": 2, "device": EYE, "camera": True}  # 只有摄像头、没有形象的手机
# 手机连着、能出她的话：一连上就是一台能去的客户端，他就在跟前（通道记 DEVICE，dfy/pet.py）；他给了摄像头的画面
SPEAKS = [Signal(at("09:59"), ev.DEVICE, EYE, True, "connect", {"speech": True, "present": True}),
          Signal(at("09:59"), ev.GIVE, EYE, True, "connect", {"image": "camera", "sound": True})]
# 旧的手机端：只有摄像头、没说能出话，不是能去的客户端（通道不记 DEVICE），它报的 give 照记
MUTE = [Signal(at("09:59"), ev.GIVE, EYE, True, "connect", {"image": "camera", "sound": False})]
GO_LOOK = ("", [("face", {"at": EYE, "see": True})])  # 去手机上，看他给的画面


def out(b):
    return [e.payload for e in b.events(ev.MESSAGE_OUT)]


# ---- 走哪条路 ----


def test_on_the_phone_her_words_come_out_there():
    """手机是她自己去的那台：看着画面时说的话也是正文，在那台出。"""
    b = Body([GO_LOOK, ("那个是白滝吧", [])], SPEAKS).run("10:05")
    assert b.placed == [EYE] and b.pet.bubbles == ["那个是白滝吧"]
    assert out(b)[-1]["via"] == devices.FACE and out(b)[-1]["device"] == EYE and "failed" not in out(b)[-1]
    s = fold(b.events())
    assert s.speakers == (EYE,) and s.present_at == (EYE,) and s.dialogue[-1].via == devices.FACE
    assert s.call == EYE and b.pet.calls == [(EYE, True, False)]  # 面对面、她开着看：和那台开着通话，只收画面


def test_a_phone_that_cannot_show_her_words_is_no_place_to_be():
    """旧的手机端（只有摄像头，没说能出话）不是能去的客户端：去不了，正文没说出去，照实记，不改走聊天软件。"""
    b = Body([GO_LOOK, ("看到了", [])], MUTE).run("10:05")
    assert not b.pet.bubbles and b.placed == [] and fold(b.events()).speakers == ()
    assert out(b)[-1]["via"] == devices.FACE and out(b)[-1]["failed"] == NO_CLIENT
    assert f"face 没做：没有能去的「{EYE}」" in b.told() and b.pet.calls == []


def test_the_receipt_says_her_words_came_out_on_that_phone():
    b = Body([GO_LOOK, ("那个是白滝吧", []), QUIET], SPEAKS).run("10:05")
    [line] = [x for x in b.told().splitlines() if "「那个是白滝吧」" in x]
    assert f"在「{EYE}」说了" in line


def test_words_on_the_phone_do_not_wait_for_typing():
    """客户端里说话不等打字。"""
    b = Body([GO_LOOK, ("这一句有十来个字那么长吧", [])], SPEAKS).run("10:05")
    turn = [e for e in b.events(ev.TURN) if e.payload["content"]][-1]
    assert b.events(ev.MESSAGE_OUT)[-1].ts - turn.ts < timedelta(seconds=1)


def test_stopping_looking_ends_the_call_and_she_stays():
    """不看了（「面对面」的 see 关掉）：通话停了；她还在手机上，话照样从那台出。"""
    b = Body([GO_LOOK, ("", [("face", {"see": False})]), ("不看了", [])], SPEAKS).run("10:06")
    s = fold(b.events())
    assert s.call is None and not s.see and [e.payload["on"] for e in b.events(ev.CALL)] == [True, False]
    assert b.pet.calls == [(EYE, True, False), (None,)]
    assert out(b)[-1]["via"] == devices.FACE and out(b)[-1]["device"] == EYE


def test_replay_takes_the_same_road():
    b = Body([GO_LOOK, ("那个是白滝吧", [])], SPEAKS).run("10:05")
    assert replay(b.log, reason="测试").divergence is None


# ---- 图、文件、语音 ----


def queued(b, image):
    """「聊天·发」排进去的一条（发给他的消息，chat=True）。"""
    return b.core.outbox.send(Outgoing(b.clock.now(), "（发了点东西）", 0, 1, True, image, chat=True))


def test_pictures_files_and_voice_go_by_chat_only():
    """在手机上面对面时发的图、文件、语音也只走聊天软件，不在那台放。"""
    b = Body([GO_LOOK, ("", [])], SPEAKS).run("10:02")
    picture = {"id": 3, "file": "a.png", "data": b"png", "type": "image/png"}
    file = {"id": None, "file": "a/b.txt", "data": b"abc", "type": "text/plain", "name": "b.txt", "send_as": "file"}
    voice = {"id": None, "file": "声/一.wav", "data": b"RIFF....", "type": "application/octet-stream", "name": "一.wav",
             "send_as": "voice"}
    sent = [queued(b, x) for x in (picture, file, voice)]
    assert [x["via"] for x in sent] == [config.CHAT_APP] * 3 and not any("device" in x for x in sent)
    assert sent[2]["image"] == {"id": None, "file": "声/一.wav", "send_as": "voice"}
    assert not b.pet.bubbles


# ---- 通道 ----


def test_hello_may_say_it_can_show_her_words():
    assert check_hello(EYE_HELLO | {"speech": True}) is None
    assert check_hello(EYE_HELLO | {"speech": "yes"}) == "speech 要是 true 或 false"


def a_wav():
    data = io.BytesIO()
    with wave.open(data, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x01" * 1600)
    return data.getvalue()


def test_the_channel_sends_her_words_and_voice_only_where_it_was_declared(channel):
    ws = channel.client()
    ws.send(json.dumps(EYE_HELLO | {"speech": True}))
    assert recv(ws) == {"type": "here", "on": False}
    ws.send(json.dumps({"type": "give", "image": "camera", "sound": True}))
    channel.wait_for(2)  # 能出她的话的手机一连上先记 DEVICE（他就在跟前），再是他给什么
    got = channel.signals.take(at("23:59"))
    assert [(s.kind, s.on) for s in got if s.kind == ev.DEVICE] == [(ev.DEVICE, True)]
    assert [s.detail for s in got if s.kind == ev.DEVICE] == [{"speech": True, "present": True}]
    assert [(s.why, s.detail) for s in got if s.kind == ev.GIVE] == [
        ("connect", {"image": "camera", "sound": True, "voice": True, "computer": False})]
    channel.pet.place(EYE)
    assert recv(ws) == {"type": "here", "on": True}
    channel.pet.bubble("在做什么菜？")
    assert recv(ws) == {"type": "bubble", "text": "在做什么菜？"}  # 只有字：不带表情、动作，也没有 typing
    wav = a_wav()
    channel.pet.bubble("こんにちは", voice=wav)  # 念好的声音（身体自己念），那台说了 speech 才带
    assert recv(ws) == {"type": "bubble", "text": "こんにちは",
                        "voice": {"format": "wav", "data": base64.b64encode(wav).decode("ascii")}}
    old = channel.client()
    old.send(json.dumps(EYE_HELLO | {"device": "旧手机"}))
    assert recv(old) == {"type": "here", "on": False}
    channel.pet.place("旧手机")
    assert recv(old) == {"type": "here", "on": True}
    channel.pet.bubble("こんにちは", voice=wav)
    assert recv(old) == {"type": "bubble", "text": "こんにちは"}  # 没说 speech 的那台只给字
