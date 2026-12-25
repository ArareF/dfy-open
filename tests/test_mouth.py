"""嘴：她的正文是面对面说的，只从客户端出：
出在她自己去的那台（「面对面」的 at），他得在那台前；她不在客户端上、他不在跟前都照实说没说出去，不改走聊天软件。
发给他的消息（「聊天·说」「聊天·发」）走聊天软件。危机从哪条路来都一样：发出去了才算回了。手机能出她的话，
一连上就算一台客户端、他就在跟前。说话用字还是出声是「面对面」的 say。不出网。"""

import io
import json
import time
import wave
from contextlib import ExitStack
from datetime import timedelta

import httpx
import pytest
from websockets.sync.client import connect

from dfy import config, devices
from dfy import events as ev
from dfy.clock import SimClock
from dfy.devices import Signal, Signals
from dfy.inbox import Inbox
from dfy.outbox import AWAY, DROPPED, GONE, LATE, NO_CLIENT
from dfy.pet import PetChannel
from dfy.replay import replay
from dfy.state import fold
from dfy.voice import Voice, VoiceError, speakable

from .test_pet import HERE, PC, QUIET, TOKEN, Body, _close_logs, at, presence, recv  # noqa: F401  夹具

PHONE = "安卓手机"
# 这几条测试自己声明的动作（不跟着别的测试文件里的动作清单变）
ACTS = {"expression": [{"name": "平常"}], "motion": [], "reaction": [], "pose": [{"name": "躲到角落", "about": "缩到屏幕角落里"}]}


def go(device=PC, **more):
    """她用「面对面」去一台（还可以顺手改说、看、听）：她不自己落到他那台，话要她先过去才出得来。"""
    return ("", [("face", {"at": device} | more)])


GO = go()


def outs(b):
    return [e.payload for e in b.events(ev.MESSAGE_OUT)]


# ---- 正文只从客户端出，要面对面 ----

def test_her_words_come_out_on_the_device_she_is_on():
    b = Body([GO, ("你好\n\n在吗", []), QUIET], HERE).run("10:05")
    assert [(p["text"], p["via"], p.get("device")) for p in outs(b)] == [("你好", "face", PC), ("在吗", "face", PC)]
    assert b.pet.bubbles == ["你好", "在吗"] and b.placed == [PC]
    first, second = b.events(ev.MESSAGE_OUT)
    assert second.ts - first.ts <= timedelta(seconds=config.TYPING_PAUSE_SECONDS)  # 客户端里不等打字
    told = b.told()  # 一句一条，各带那台放完的那一刻
    assert "在「书房电脑」说了：「你好」\n" in told and "在「书房电脑」说了：「在吗」" in told


def test_without_any_client_her_words_are_not_said_and_do_not_go_by_chat():
    b = Body([("你好", []), QUIET]).run("10:05")
    [p] = outs(b)
    assert p["via"] == "face" and p["failed"] == NO_CLIENT == "你不在客户端上" and "device" not in p
    assert b.pet.bubbles == []
    assert "没说出去（你不在客户端上）：「你好」" in b.told()


def test_she_does_not_land_on_his_device_by_herself():
    """他在书房电脑前，她没过去：身体只告诉她，不替她落过去，正文说不出去。"""
    b = Body([("你好", []), QUIET], HERE).run("10:05")
    assert b.placed == [] and fold(b.events()).at is None
    assert [(p["failed"], p.get("device")) for p in outs(b)] == [(NO_CLIENT, None)] and b.pet.bubbles == []
    assert f"「{PC}」连上了，他在那台前。" in b.told()


def test_on_a_device_he_is_not_at_her_words_are_not_said():
    """她在那台上、他不在那台前（没亮"我在"，或者走开了）：不面对面，正文照实说没说出去，不改走聊天软件。"""
    away = [Signal(at("09:59"), ev.DEVICE, PC, True, "connect")]  # 连着，他没亮信号
    b = Body([GO, ("你好", []), QUIET], away).run("10:05")
    [p] = outs(b)
    assert p["via"] == "face" and p["failed"] == AWAY.format(PC) == f"他不在「{PC}」前" and "device" not in p
    assert b.pet.bubbles == [] and b.placed == [PC]
    assert f"没说出去（他不在「{PC}」前）：「你好」" in b.told()
    left = Body([GO, ("你好", []), QUIET], HERE + [presence("10:00", PC, False)]).run("10:05")  # 他走开了
    assert [p["failed"] for p in outs(left)] == [AWAY.format(PC)] and left.pet.bubbles == []
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_a_bubble_that_cannot_go_out_is_told_as_not_said():
    b = Body([GO, ("你好", []), QUIET], HERE, broken="那台连不上").run("10:05")
    [p] = outs(b)
    assert p["failed"] == "那台连不上" and p["via"] == "face"
    assert "没说出去（那台连不上）：「你好」" in b.told()


# ---- 发给他的消息走聊天软件 ----

def test_message_him_goes_by_the_chat_app_at_typing_speed():
    b = Body([("", [("use", {"block": "聊天", "do": "说", "on": "在吗\n\n想你了"})]), QUIET], HERE).run("10:05")
    ps = outs(b)
    assert [(p["text"], p["via"]) for p in ps] == [("在吗", "discord"), ("想你了", "discord")]
    assert b.pet.bubbles == []  # 不进客户端
    first = b.events(ev.MESSAGE_OUT)[0]
    used = [e for e in b.events(ev.TOOL_RESULT) if e.payload.get("name") == "use"][0]
    assert first.ts - used.ts >= timedelta(seconds=len("在吗") * config.TYPING_SECONDS_PER_CHAR)
    told = b.told()
    assert "用 Discord 发了：「在吗」\n" in told and "用 Discord 发了：「想你了」" in told


def test_message_him_with_nothing_to_say():
    b = Body([("", [("use", {"block": "聊天", "do": "说", "on": "   "})]), QUIET], HERE).run("10:05")
    assert outs(b) == []
    assert "聊天·说 没做：没有要说的话。" in b.told()  # 里层的名字换成她手上的说法


# ---- 手机一连上就算一台客户端，他就在跟前 ----

@pytest.fixture
def channel():
    clock = SimClock(at("10:00"))
    inbox = Inbox()
    signals = Signals(inbox.wake)
    pet = PetChannel(TOKEN, inbox, signals, clock, host="127.0.0.1", port=0)
    pet.start()
    stack = ExitStack()
    yield pet, inbox, signals, stack
    stack.close()
    pet.stop()


def test_a_phone_that_can_show_her_words_is_a_client_and_takes_what_he_types(channel):
    pet, inbox, signals, stack = channel
    ws = stack.enter_context(connect(f"ws://127.0.0.1:{pet.port}", open_timeout=5,
                                     additional_headers={"Authorization": f"Bearer {TOKEN}"}))
    ws.send(json.dumps({"type": "hello", "version": 2, "device": PHONE, "camera": True, "speech": True}))
    assert recv(ws) == {"type": "here", "on": False}
    [sig] = signals.take(at("23:59"))
    assert (sig.kind, sig.device, sig.on, sig.why) == (ev.DEVICE, PHONE, True, "connect")
    assert sig.detail == {"speech": True, "present": True}  # 开着应用、登录连上就算他在跟前（11-19）
    ws.send(json.dumps({"type": "say", "id": "p-1", "text": "我到家了"}))
    for _ in range(100):
        if inbox.next_at() is not None:
            break
        inbox.wake.wait(0.05)
        inbox.wake.clear()
    [got] = inbox.take(at("23:59"))
    assert (got.text, got.device, got.say_id) == ("我到家了", PHONE, "p-1")


def test_a_phone_without_speech_is_still_only_a_camera(channel):
    pet, inbox, signals, stack = channel
    ws = stack.enter_context(connect(f"ws://127.0.0.1:{pet.port}", open_timeout=5,
                                     additional_headers={"Authorization": f"Bearer {TOKEN}"}))
    ws.send(json.dumps({"type": "hello", "version": 2, "device": PHONE, "camera": True}))
    assert recv(ws) == {"type": "here", "on": False}
    assert signals.take(at("23:59")) == []
    ws.send(json.dumps({"type": "say", "id": "p-1", "text": "我到家了"}))
    assert recv(ws)["type"] == "rejected"


# ---- 念（语音模式） ----

class FakeVoice:
    """假的念的服务：日语交回一段一秒半的"声音"；fails 给了就念不成。"""

    def __init__(self, fails=""):
        self.fails = fails
        self.said = []
        self.calls = []

    def can_say(self, text):
        return speakable(text)

    def say(self, text, *, tone=None, tts_text=None, style_caption=None):
        self.said.append(text)
        self.calls.append((text, tts_text, style_caption, tone))
        if self.fails:
            raise VoiceError(self.fails)
        return b"RIFF-" + text.encode("utf-8"), 1.5


# 能出声的手机连着（hello 说了 speech）：开着应用就算他在跟前
SPEAKS = [Signal(at("09:59"), ev.DEVICE, PHONE, True, "connect", {"speech": True, "present": True})]
VOICE_ON = go(PHONE, say="语音")  # 去手机上，说话出声（「面对面」的 say）


def test_in_voice_mode_japanese_is_spoken_aloud_and_chinese_is_typed():
    v = FakeVoice()
    b = Body([VOICE_ON, ("こんにちは\n\n你好", []), QUIET], SPEAKS, voice=v).run("10:05")
    assert v.said == ["こんにちは"]  # 只念日语
    assert b.pet.voices == [b"RIFF-" + "こんにちは".encode("utf-8"), None]
    first, second = outs(b)
    assert first["voice"] == 1.5 and "voice" not in second and "voice_failed" not in second
    assert f"在「{PHONE}」出声说了：「こんにちは」" in b.told() and f"在「{PHONE}」说了：「你好」" in b.told()
    [act] = [e.payload for e in b.events(ev.ACT) if e.payload["act"] in ("face", "voice")]
    assert act == {"act": "face", "voice": "语音"}  # 记的是改了的那一样
    assert fold(b.events()).speak_mode == "语音" and b.pet.voice is True  # 客户端的待机样子带着她出声说


def test_switching_back_to_text_types_again():
    v = FakeVoice()
    b = Body([VOICE_ON, ("", [("face", {"say": "文字"})]), ("こんにちは", []), QUIET], SPEAKS, voice=v).run("10:05")
    assert v.said == [] and b.pet.voices == [None] and fold(b.events()).speak_mode == "文字"
    assert [e.payload.get("voice") for e in b.events(ev.ACT) if e.payload["act"] == "face"] == ["语音", "文字"]


def test_a_device_that_cannot_speak_gets_text_and_nothing_is_read():
    v = FakeVoice()
    b = Body([go(PC, say="语音"), ("こんにちは", []), QUIET], HERE, voice=v).run("10:05")  # 书房电脑没说出得了声
    assert v.said == [] and b.pet.voices == [None] and b.pet.bubbles == ["こんにちは"]


def test_a_failed_reading_goes_out_as_text_and_says_so():
    b = Body([VOICE_ON, ("こんにちは", []), QUIET], SPEAKS, voice=FakeVoice(fails="念的服务 HTTP 500")).run("10:05")
    [p] = outs(b)
    assert p["voice_failed"] == "念的服务 HTTP 500" and "voice" not in p and not p.get("failed")
    assert b.pet.voices == [None]


def test_any_trouble_reading_goes_out_as_text_and_the_rest_keep_going():
    """念的服务出什么错（不只是 VoiceError）那一段都照文字出、照实记，主循环不跟着崩，后面的照常念、照常出。"""
    class Flaky(FakeVoice):
        def say(self, text, **kw):
            self.said.append(text)
            if len(self.said) == 1:
                raise ConnectionResetError("连接断了")
            return b"RIFF", 1.0

    v = Flaky()
    b = Body([VOICE_ON, ("こんにちは\n\nまたね", []), QUIET], SPEAKS, voice=v).run("10:05")
    first, second = outs(b)
    assert first["voice_failed"] == "连接断了" and second["voice"] == 1.0
    assert v.said == ["こんにちは", "またね"] and b.pet.voices == [None, b"RIFF"]


def test_voice_mode_replays_with_zero_divergence():
    b = Body([VOICE_ON, ("こんにちは\n\n你好", []), QUIET], SPEAKS, voice=FakeVoice()).run("10:10")
    assert [p.get("voice") for p in outs(b)] == [1.5, None]
    assert b.events(ev.BOOT)[0].payload["voice"] is True  # boot 记着接了念的服务：回放才按记录作答
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_the_voice_client_talks_to_the_service():
    def serve(request):
        assert request.url.path == "/say" and json.loads(request.content) == {"text": "こんにちは"}
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000), w.writeframes(b"\0\0" * 12000)
        return httpx.Response(200, content=out.getvalue())

    wav, secs = Voice("http://voice:8090", SimClock(at("10:00")), transport=httpx.MockTransport(serve)).say("こんにちは")
    assert secs == 1.5 and wav[:4] == b"RIFF"
    down = Voice("http://voice:8090", SimClock(at("10:00")),
                 transport=httpx.MockTransport(lambda r: httpx.Response(503, json={"error": "还没载入完"})))
    with pytest.raises(VoiceError, match="503：还没载入完"):
        down.say("こんにちは")


@pytest.mark.parametrize("broken", [None, "那台断了"])
def test_records_from_when_his_computer_lent_its_voice_still_replay(broken, monkeypatch):
    """借他电脑念的那些旧档：中文、夹着假名的中文也念，要念前记 voice_zh，念了的带 voice_by，开语音那句回话也不一样。"""
    from dfy.core import life

    class OldVoice(FakeVoice):
        lends = iter([True, False, True])  # 按念到的中文：借得到、断了、又连上
        last = None

        def can_say(self, text):
            if text == "こんにちは":
                return True
            now = next(self.lends)
            if now != self.last:
                self.last = now
                b.core.rec(ev.VOICE_ZH, {"available": now})
            return now

    monkeypatch.setattr(life, "VOICE_ON", "之后出声说。日语能念，借得到中文嗓子时中文也能念。那台出不了声时就打字。")
    b = Body([VOICE_ON, ("こんにちは\n\n右边那个小雨あめ是谁啊\n\n吃饭了吗\n\n晚安", []), QUIET], SPEAKS, voice=OldVoice(), broken=broken)
    b.run("10:10")
    monkeypatch.undo()
    assert b.core.outbox.voice.said == ["こんにちは", "右边那个小雨あめ是谁啊", "晚安"]
    assert [e.payload["available"] for e in b.events(ev.VOICE_ZH)] == [True, False, True]
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


# ---- 说了：那台放完回一声才算说出口 ----

def said_back(t, bid, played=True):
    """那台回的一声：放完了（spoken），或者插话后丢下没放（dropped）。气泡编号从 1 数。"""
    return Signal(t, devices.SAID, PC, played, "spoken" if played else "dropped", {"id": bid})


def receipt_at(b, words):
    """带着这句回执的那条刺激几点进的队列。"""
    return next(e.ts for e in b.events(ev.PENDING) if words in e.payload["text"])


def test_her_words_count_as_said_when_the_client_says_it_played():
    """交给那台只记 handed；那台回了"说了"才记 message_out（对话、危机都看它），回执也等这一声。回放一样。"""
    t = at("10:00")
    b = Body([GO, ("你好", []), QUIET], HERE + [said_back(t + timedelta(seconds=6), "1")], echo=False).run("10:05")
    [handed] = b.events(ev.HANDED)
    [out] = b.events(ev.MESSAGE_OUT)
    assert handed.ts == t and handed.payload["id"] == "1" and b.pet.ids == ["1"]
    assert out.ts == t + timedelta(seconds=6) and not out.payload.get("failed") and out.payload["received"]
    assert receipt_at(b, f"在「{PC}」说了：「你好」") == out.ts
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_no_word_back_by_the_deadline_is_told_as_unsure():
    """那台一直没回：等到截止（那台前面的放完、这一段的声音放完，再宽一会儿），照实说不确定，不算说过。"""
    b = Body([VOICE_ON, ("こんにちは\n\nまたね", []), QUIET], SPEAKS, voice=FakeVoice(), echo=False).run("10:05")
    first, second = b.events(ev.HANDED)
    grace = timedelta(seconds=config.PET_SPOKEN_GRACE_SECONDS)
    late = {e.payload["text"]: e for e in b.events(ev.MESSAGE_OUT)}
    assert late["こんにちは"].ts == first.ts + timedelta(seconds=1.5) + grace
    assert late["またね"].ts == max(second.ts, first.ts + timedelta(seconds=1.5)) + timedelta(seconds=1.5) + grace
    assert all(e.payload["unsure"] and e.payload["failed"] == LATE for e in late.values())
    assert f"交给「{PHONE}」了，可那台一直没回放完了，不确定他看到、听到没有：「こんにちは」「またね」" in b.told()
    assert not any(x.text in late for x in b.core.state.dialogue)  # 没确认的不算说过
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_cutting_in_hushes_the_client_and_what_it_dropped_is_held():
    """他插话、判成别接着说：排着的停住，交给那台还没放的叫它停（hush）；那台丢下的照实说停住了，排在没发的前面。"""
    t = at("10:00")
    back = [said_back(t + timedelta(seconds=1), "1"), said_back(t + timedelta(seconds=2.5), "2", played=False)]
    b = Body([GO, ("一\n\n二\n\n三", []), QUIET], HERE + back, echo=False,
             messages=[(t + timedelta(seconds=2), "别说了")]).run("10:05")
    assert b.pet.bubbles == ["一", "二"] and b.pet.hushes == [PC]
    assert [e.payload["texts"] for e in b.events(ev.HELD)] == [["三"]]
    said, dropped = b.events(ev.MESSAGE_OUT)
    assert said.payload["text"] == "一" and not said.payload.get("failed")
    assert dropped.payload["text"] == "二" and dropped.payload["held"] and dropped.payload["failed"] == DROPPED
    assert "他插话了，这几句还没说出口，先停住了：「二」「三」" in b.told()
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_the_channel_carries_the_bubble_id_back_and_forth(channel):
    """通道：气泡带编号；那台回 spoken / dropped 投进设备信号的队列；hush 叫那台停；不合规矩的回 rejected。"""
    pet, inbox, signals, stack = channel
    ws = stack.enter_context(connect(f"ws://127.0.0.1:{pet.port}", open_timeout=5,
                                     additional_headers={"Authorization": f"Bearer {TOKEN}"}))
    ws.send(json.dumps({"type": "hello", "version": 2, "device": PHONE, "camera": True, "speech": True}))
    assert recv(ws) == {"type": "here", "on": False}
    signals.take(at("23:59"))
    pet.place(PHONE)
    assert recv(ws) == {"type": "here", "on": True}
    for bid in ("7", "8", "9"):
        pet.bubble("在吗", id=bid)
        assert recv(ws) == {"type": "bubble", "id": bid, "text": "在吗"}
    pet.hush(PHONE)
    assert recv(ws) == {"type": "hush"}
    ws.send(json.dumps({"type": "spoken", "id": "7"}))
    ws.send(json.dumps({"type": "dropped", "ids": ["8", "9", "100"]}))  # 没交给这台的 100 不理
    ws.send(json.dumps({"type": "dropped", "ids": "8"}))
    assert recv(ws)["type"] == "rejected"
    got = signals.take(at("23:59"))
    assert [(s.kind, s.device, s.on, s.detail["id"]) for s in got] == [
        (devices.SAID, PHONE, True, "7"), (devices.SAID, PHONE, False, "8"), (devices.SAID, PHONE, False, "9")]


# ---- 动作跟着话 ----

def test_moves_wait_for_her_words():
    """这一轮的动作排在话后面：那台回了"说了"才做。"""
    t = at("10:00")
    b = Body([GO, ("我好开心", [("move", {"action": "躲到角落"})]), QUIET],
             HERE + [said_back(t + timedelta(seconds=5), "1")], echo=False, declared={PC: ACTS}).run("10:05")
    [pose] = b.events(ev.POSE)
    assert pose.ts == t + timedelta(seconds=5) and b.pet.poses == [("躲到角落", config.PET_POSE_SECONDS)]


MOVE_UNSAID = "move 没做：这一轮的话没全说出口，跟着话的动作也没做。"


def test_a_move_is_not_done_when_her_words_are_judged_stale():
    b = Body([GO, ("好呀", [("move", {"action": "躲到角落"})]), QUIET], HERE, declared={PC: ACTS})
    b.core.gate.stale = lambda content, since: content == "好呀"
    b.run("10:05")
    assert b.pet.bubbles == [] and b.pet.poses == [] and not b.events(ev.POSE) and MOVE_UNSAID in b.told()


def test_a_move_is_not_done_when_her_words_were_cut_off():
    """被插话停住了几句：跟着这一轮的话的动作也不做（话说了一半，动作接不上）。"""
    t = at("10:00")
    b = Body([GO, ("一\n\n二", [("move", {"action": "躲到角落"})]), QUIET], HERE, declared={PC: ACTS},
             messages=[(t + timedelta(seconds=1), "别说了")])
    b.run("10:05")
    assert b.pet.bubbles == ["一"] and b.pet.poses == [] and MOVE_UNSAID in b.told()


def test_a_message_that_did_not_go_out_does_not_cancel_her_move():
    """「聊天·说」没发出去（Discord 断着）不算正文没说出口：歇完接着做的 move 照做。"""
    from dfy.inbox import SendError

    def sender(*a, **k):
        raise SendError("Discord 断了")

    b = Body([GO, ("好的", [("use", {"block": "聊天", "do": "说", "on": "晚安"}), ("rest", {"minutes": 1}),
                            ("move", {"action": "躲到角落"})]), QUIET], HERE, declared={PC: ACTS})
    b.core.outbox.sender = sender
    b.run("10:05")
    assert [(p["text"], p.get("failed")) for p in outs(b)] == [("好的", None), ("晚安", "Discord 断了")]
    assert b.pet.poses == [("躲到角落", config.PET_POSE_SECONDS)] and MOVE_UNSAID not in b.told()


# ---- 审查挑出来的（11-19）：回声先取、叫停过的不再叫、断开当场了结、出声不看他给不给画面 ----

# 书房电脑出得了声，他在电脑前
SPEAKING_PC = [Signal(at("09:59"), ev.DEVICE, PC, True, "connect", {"speech": True, "present": True}), HERE[1]]
PC_VOICE = go(PC, say="语音")


class SlowVoice:
    """念一段要 20 秒（这 20 秒主循环停着），念出来 3 秒。"""

    def __init__(self):
        self.clock = None

    def can_say(self, text):
        return True

    def say(self, text, **_):
        self.clock.wait_until(self.clock.now() + timedelta(seconds=20), None)
        return b"RIFF", 3.0


def slow_echo(b, seconds):
    """那台收到气泡后过 seconds 秒回"说了"。"""
    b.pet.echo = lambda bid: b.core.signals.deliver(
        Signal(b.clock.now() + timedelta(seconds=seconds), devices.SAID, PC, True, "spoken", {"id": bid}))


def test_an_echo_that_came_while_she_was_reading_the_next_part_still_counts():
    """第一段（中文）3 秒就回了"说了"，主循环那时在念第二段（20 秒，过了第一段的截止）：照样算说出口，不记成不确定。"""
    v = SlowVoice()
    b = Body([PC_VOICE, ("你好\n\nこんにちは", []), QUIET], SPEAKING_PC, voice=v, echo=False)
    v.clock = b.clock
    slow_echo(b, 3)
    b.run("10:05")
    assert [(p["text"], p.get("failed")) for p in outs(b)] == [("你好", None), ("こんにちは", None)]
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_whats_already_played_is_not_counted_as_left_when_he_cuts_in():
    """他插话时问"接着说吗"：已经放完的算说过的，不算剩下的（主循环卡在念的时候回声早到了）。"""
    v = SlowVoice()
    t = at("10:00")
    b = Body([PC_VOICE, ("おはよう\n\nこんにちは\n\nまたね", []), QUIET], SPEAKING_PC, voice=v, echo=False,
             messages=[(t + timedelta(seconds=25), "嗯嗯")])
    v.clock = b.clock
    slow_echo(b, 2)
    asked = []
    check = b.core.judge.interrupt
    b.core.judge.interrupt = lambda rest, previews, said: asked.append((rest, said)) or check(rest, previews, said)
    b.run("10:05")
    assert asked and asked[0][1] == "おはよう" and "おはよう" not in asked[0][0]


def test_parts_already_hushed_are_not_asked_about_or_hushed_again():
    """叫停过的那几段等那台回"没放"：他再发一条，不再问一次、不再叫一次停，也不记空的停住。"""
    t = at("10:00")
    b = Body([GO, ("一\n\n二", []), QUIET], HERE, echo=False,
             messages=[(t + timedelta(seconds=2), "别说了"), (t + timedelta(seconds=3), "别说了，真的")])
    b.run("10:05")
    interrupted = [e for e in b.events(ev.SENSE) if e.payload.get("question") == "interrupt"]
    assert len(interrupted) == 1 and b.pet.hushes == [PC] and not b.events(ev.HELD)


def test_a_client_that_goes_away_settles_what_it_had_not_played_at_once():
    """交出去还没回，那台就断了：通道当场报（why gone），记成不确定，不等到截止。"""
    t = at("10:00")
    gone = Signal(t + timedelta(seconds=2), devices.SAID, PC, False, "gone", {"id": "1"})
    b = Body([GO, ("你好", []), QUIET], HERE + [gone], echo=False).run("10:05")
    [out] = outs(b)
    assert out["failed"] == GONE and out["unsure"] and out["received"]
    assert f"交给「{PC}」了，可那台断开了，不确定他看到、听到没有：「你好」" in b.told()
    assert b.events(ev.MESSAGE_OUT)[0].ts == t + timedelta(seconds=2)
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_him_giving_nothing_does_not_stop_her_voice():
    """出不出得了声只看连上时报的 speech：手机还连着、他关了画面和麦克风（give），她照样出声。"""
    sig = SPEAKS + [Signal(at("09:59"), ev.GIVE, PHONE, True, "connect", {"image": "camera", "sound": True}),
                    Signal(at("10:00"), ev.GIVE, PHONE, True, "switch", {"image": "", "sound": False})]
    v = FakeVoice()
    b = Body([VOICE_ON, ("こんにちは", []), QUIET], sig, voice=v).run("10:05")
    assert v.said == ["こんにちは"] and b.core.state.speakers == (PHONE,) and b.core.state.gives == ()


def test_a_reconnect_that_changes_speech_is_recorded():
    """宽限内重连、hello 里出不出得了声变了：再记一条 device（不再告诉她连上了）。"""
    sig = SPEAKS + [Signal(at("10:01"), ev.DEVICE, PHONE, True, "connect")]
    b = Body([QUIET], sig).run("10:05")
    assert [e.payload.get("speech") for e in b.events(ev.DEVICE)] == [True, None] and b.core.state.speakers == ()
    assert b.stimuli().count(f"「{PHONE}」连上了") == 1


def test_the_voice_service_rests_after_it_times_out():
    """念的服务超时一次，之后一阵子不再去念（每段都等满时限，主循环就一直停着）。"""
    calls, clock = [], SimClock(at("10:00"))

    def serve(request):
        calls.append(request)
        raise httpx.ReadTimeout("太慢了")

    v = Voice("http://voice:8090", clock, transport=httpx.MockTransport(serve))
    with pytest.raises(VoiceError, match="连不上念的服务"):
        v.say("こんにちは")
    with pytest.raises(VoiceError, match="先不念"):
        v.say("またね")
    clock.wait_until(clock.now() + timedelta(seconds=config.VOICE_COOLDOWN_SECONDS), None)
    with pytest.raises(VoiceError, match="连不上念的服务"):
        v.say("またね")
    assert len(calls) == 2


def test_the_channel_reports_what_a_closed_client_had_not_played(channel):
    """通道：那台断了，交给它还没回的当场报成 gone；回"没放"时按交出去的先后报，不按它列的。"""
    pet, inbox, signals, stack = channel
    ws = stack.enter_context(connect(f"ws://127.0.0.1:{pet.port}", open_timeout=5,
                                     additional_headers={"Authorization": f"Bearer {TOKEN}"}))
    ws.send(json.dumps({"type": "hello", "version": 2, "device": PHONE, "camera": True, "speech": True}))
    assert recv(ws) == {"type": "here", "on": False}
    pet.place(PHONE)
    assert recv(ws) == {"type": "here", "on": True}
    for bid in ("1", "2", "3", "4"):
        pet.bubble("在吗", id=bid)
        assert recv(ws)["id"] == bid
    ws.send(json.dumps({"type": "dropped", "ids": ["3", "2"]}))
    assert [(s.why, s.detail["id"]) for s in said_signals(signals, 2)] == [("dropped", "2"), ("dropped", "3")]
    ws.close()
    assert [(s.why, s.on, s.detail["id"]) for s in said_signals(signals, 2)] == [("gone", False, "1"),
                                                                                ("gone", False, "4")]


def said_signals(signals, n):
    """等通道那个线程投进 n 条"说了"一类的信号（最多 5 秒）。"""
    got, deadline = [], time.time() + 5
    while len(got) < n and time.time() < deadline:
        got += signals.take(at("23:59"), devices.SAID)
        time.sleep(0.02)
    return got


def test_when_he_turns_her_voice_off_she_is_typed_and_told():
    """他在那台关了"放她的声音"（give 的 voice 是 false）：两头都开着才通，她出声说的只出字、不念；他拨的那一下照实告诉她。"""
    v = FakeVoice()
    muted = Signal(at("09:59"), ev.GIVE, PHONE, True, "connect", {"image": "", "sound": False, "voice": False})
    b = Body([VOICE_ON, ("こんにちは", []), QUIET], SPEAKS + [muted], voice=v).run("10:10")
    assert v.said == [] and b.pet.voices == [None] and b.pet.muted == [True]  # 那台标出来：本来要念的
    assert fold(b.events()).muted == (PHONE,)
    assert f"在「{PHONE}」说了，他那边不放我的声音，只出了字：「こんにちは」" in b.told()
    assert "不放我的声音，我出声说的只出字" in b.told()  # 「面对面」那一行照实写着
    b.core.signals.deliver(Signal(at("10:11"), ev.GIVE, PHONE, True, "switch",
                                  {"image": "", "sound": False, "voice": True}))
    b.run("10:15")
    assert fold(b.events()).muted == () and f"他在「{PHONE}」那边又放我的声音了。" in b.told()


def test_voice_tone_is_chosen_by_cerebellum_without_polluting_bubble_or_look():
    """语音模式下小脑选语气：给念的服务传语气名、带标签的 tts_text 与 style_caption，气泡和 look 保持干净；回放零分叉。"""
    v = FakeVoice()
    # 假 JEV 的 _pet_choice 在话里见到档位名就选它，否则选第一项「平常」
    b = Body([VOICE_ON, ("こんにちは\n\n小声で言うね、ひみつだよ", []), QUIET], SPEAKS, voice=v).run("10:10")
    assert b.pet.bubbles == ["こんにちは", "小声で言うね、ひみつだよ"]  # 气泡不含英文标签
    assert all("tone" not in (lk or {}) for lk in b.pet.looks)  # 客户端 look 不混进 tone
    # 第一句默认「平常」，第二句选到「小声」
    assert v.calls[0][0] == "こんにちは"
    assert "[relaxed, conversational]こんにちは" == v.calls[0][1]
    assert v.calls[0][2] == config.VOICE_TONES["平常"][2]
    assert v.calls[1][0] == "小声で言うね、ひみつだよ"
    assert v.calls[1][1] == "<whisper>[hushed, intimate]小声で言うね、ひみつだよ</whisper>"
    assert v.calls[1][2] == config.VOICE_TONES["小声"][2]
    assert [c[3] for c in v.calls] == [None, "小声"]
    first, second = outs(b)
    assert "voice_tone" not in first and second["voice_tone"] == "小声"
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_voice_tone_still_runs_while_posed_without_overriding_pose():
    """刚摆过 pose 期间不盖掉她的表情小动作，但出声说仍要判语气。"""
    v = FakeVoice()
    b = Body([go(PC, say="语音"), ("", [("move", {"action": "躲到角落"})]),
              ("小声でひみつだよ", []), QUIET], SPEAKING_PC, voice=v, declared={PC: ACTS}).run("10:10")
    assert b.pet.looks == [None]  # pose 期间不发新表情/小动作
    assert v.calls[0][1] == "<whisper>[hushed, intimate]小声でひみつだよ</whisper>"
