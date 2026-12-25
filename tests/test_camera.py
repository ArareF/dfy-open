"""他那头给什么（交接文档 give 一节；替掉了摄像头的开关 camera）：面对面时画面给屏幕、摄像头还是不给，
开没开麦克风，由那台客户端报（dfy/pet.py 的 _give），身体和状态比、变了才记（dfy/organs/eyes.py 的 _give）。
手机开着应用、登录连上就是一台能去的客户端，他就在跟前。看、听本身在 tests/test_eyes.py。
不出网（通道只连本机）。"""

import json
from datetime import timedelta

from dfy import devices
from dfy import events as ev
from dfy.devices import Signal
from dfy.pet import check_hello
from dfy.state import fold

from .test_pet import HERE, PC, QUIET, Body, _close_logs as _close_logs, at, channel as channel, device, hello, recv  # noqa: F401  夹具

EYE = "安卓手机"
EYE_HELLO = {"type": "hello", "version": 2, "device": EYE, "camera": True, "speech": True}  # 现在的手机端
GO = ("", [("face", {"at": PC})])  # 她去书房电脑


def give(hhmm, image="screen", sound=False, why="switch", name=PC, seconds=0):
    """通道交给主线程的"他那头给什么"。"""
    return Signal(at(hhmm) + timedelta(seconds=seconds), ev.GIVE, name, True, why,
                  {"image": image, "sound": sound, "voice": True})


def gives(b):
    return [(e.payload["device"], e.payload["image"], e.payload["sound"], e.payload["why"]) for e in b.events(ev.GIVE)]


# ---- hello：手机连上就是一台客户端 ----

def test_a_phone_needs_no_actions_and_a_desktop_may_have_a_camera():
    assert check_hello(EYE_HELLO) is None
    assert check_hello(hello(camera=True)) is None  # 有形象的设备也可以有摄像头
    assert check_hello(EYE_HELLO | {"camera": False}) is None  # 没有摄像头的手机：说了 speech 就行
    assert check_hello(EYE_HELLO | {"camera": False, "speech": False}) == "actions 要是一个对象"
    assert check_hello(hello(camera="yes")) == "camera 要是 true 或 false"


def test_a_phone_with_the_app_open_is_a_place_to_go_and_he_is_in_front_of_it():
    """开着应用、登录连上（hello 里说了 speech）就算一台客户端，他就在跟前；她不自己落过去，去不去她定。"""
    b = Body([QUIET], [Signal(at("10:05"), ev.DEVICE, EYE, True, "connect", {"speech": True, "present": True})])
    b.run("10:30")
    s = fold(b.events())
    assert s.devices == (EYE,) and s.present_at == (EYE,) and s.at is None and not b.events(ev.MOVE)
    assert f"「{EYE}」连上了，他在那台前。" in b.stimuli()


# ---- 身体：和状态比，变了才记 ----

def test_what_he_gives_on_connecting_is_recorded_but_not_told():
    """连上时就是这样的（重连、重开应用）只记下，不告诉她；和档案里一样的不重复记。"""
    b = Body([GO, QUIET], HERE + [give("09:59", why="connect"), give("10:03", why="connect")]).run("10:10")
    assert gives(b) == [(PC, "screen", False, "connect")]
    assert "那边给了" not in b.told()
    assert devices.gives(fold(b.events()), PC) == ("screen", False)


def test_he_giving_more_where_she_is_calls_her_and_taking_back_comes_along():
    """他在她所在的那台拨了开关：多给了（给了画面、开了麦克风）叫她，收回去的跟着下一条给。"""
    b = Body([GO, QUIET, QUIET, QUIET], HERE + [give("10:03", "screen", True), give("10:06", "", True)]).run("10:10")
    assert gives(b) == [(PC, "screen", True, "switch"), (PC, "", True, "switch")]
    more = next(e for e in b.events(ev.STIMULUS) if f"他在「{PC}」那边给了屏幕、开了麦克风。" in e.payload["text"])
    assert more.ts == at("10:03")
    assert not any("关了画面" in e.payload["text"] for e in b.events(ev.STIMULUS))
    assert f"他在「{PC}」那边关了画面。" in b.told()


def test_a_switch_on_a_device_she_is_not_on_is_only_recorded():
    b = Body([QUIET, QUIET], HERE + [give("10:03", "screen", True)]).run("10:10")  # 她在自己这边
    assert gives(b) == [(PC, "screen", True, "switch")] and "那边给了" not in b.told()


def test_what_he_gave_goes_with_the_device_when_it_goes():
    b = Body([QUIET, QUIET], HERE + [give("10:01", "camera", True, "connect"), device("10:05", PC, False)]).run("10:10")
    assert fold(b.events()).gives == ()
    assert devices.gives(fold(b.events()), PC) == ("", False)


def test_her_state_line_says_what_both_ends_have_open():
    b = Body([("", [("face", {"at": PC, "say": "语音", "see": True})]), QUIET],
             HERE + [give("09:59", "screen", False, "connect")]).run("10:05")
    assert b.core._face_line() == f"面对面：「{PC}」，他在跟前，给了屏幕，没开麦克风；说话用语音，在看，没在听，专注度是「跟着」"
    away = Body([QUIET], HERE).run("10:05")
    assert away.core._face_line() == "这会儿没在面对面；说话用文字，没在看，没在听，专注度是「跟着」"


def test_a_computer_without_a_mic_can_still_let_her_hear_what_it_plays():
    """没有麦克风的电脑（11-26）：麦克风照实是没开，电脑里放的声音单独说给她；他拨了这一样也告诉她。"""
    sig = Signal(at("09:59"), ev.GIVE, PC, True, "connect", {"image": "", "sound": False, "voice": True, "computer": True})
    b = Body([("", [("face", {"at": PC, "hear": True})]), QUIET], HERE + [sig]).run("10:05")
    assert b.core._face_line().startswith(f"面对面：「{PC}」，他在跟前，没给画面，没开麦克风，电脑里放的声音也让我听；")
    assert devices.his_end(fold(b.events()), PC) == ("", False, True, True)
    assert devices.give_changed(PC, ("", False, True, False), ("", False, True, True)) == (
        f"他在「{PC}」那边让我听电脑里放的声音了。")


# ---- 通道 ----

def joined_eye(channel):
    ws = channel.client()
    ws.send(json.dumps(EYE_HELLO))
    assert recv(ws) == {"type": "here", "on": False}
    return ws


def gives_in(channel):
    return [(s.kind, s.device, s.why, s.detail) for s in channel.signals.take(at("23:59")) if s.kind == ev.GIVE]


def test_the_phone_connecting_is_a_device_with_him_in_front(channel):
    ws = joined_eye(channel)
    channel.wait_for(1)
    [sig] = channel.signals.take(at("23:59"))
    assert (sig.kind, sig.device, sig.on, sig.why, sig.detail) == (ev.DEVICE, EYE, True, "connect",
                                                                   {"speech": True, "present": True})
    assert channel.pet.actions() == {EYE: {}}  # 没有形象：记一份空的（她去了照实知道做不了动作）
    ws.close()


def test_what_he_gives_is_reported_first_as_connect_then_as_switch(channel):
    ws = joined_eye(channel)
    channel.wait_for(1)
    channel.pending()
    ws.send(json.dumps({"type": "give", "image": "camera", "sound": True}))
    channel.wait_for(1)
    ws.send(json.dumps({"type": "give", "image": "", "sound": False}))
    channel.wait_for(2)
    assert gives_in(channel) == [(ev.GIVE, EYE, "connect", {"image": "camera", "sound": True, "voice": True, "computer": False}),
                                 (ev.GIVE, EYE, "switch", {"image": "", "sound": False, "voice": True, "computer": False})]


def test_a_give_that_does_not_fit_is_rejected(channel):
    ws = channel.joined()  # 书房电脑：hello 里没说有摄像头
    ws.send(json.dumps({"type": "give", "image": "camera", "sound": False}))
    assert recv(ws) == {"type": "rejected", "about": "give", "reason": "hello 里没说这台有摄像头"}
    why = "image 要是 screen / camera 或空，sound、voice、computer 要是 true 或 false"
    ws.send(json.dumps({"type": "give", "image": "tv", "sound": False}))
    assert recv(ws)["reason"] == why
    ws.send(json.dumps({"type": "give", "image": "screen", "sound": "yes"}))
    assert recv(ws)["reason"] == why
    ws.send(json.dumps({"type": "give", "image": "screen", "sound": False, "voice": "no"}))
    assert recv(ws)["reason"] == why
    ws.send(json.dumps({"type": "give", "image": "screen", "sound": False, "voice": False}))
    channel.wait_for(1)
    assert gives_in(channel) == [(ev.GIVE, PC, "connect", {"image": "screen", "sound": False, "voice": False, "computer": False})]


def test_after_privacy_what_he_gives_counts_as_connecting_again(channel):
    ws = channel.joined()
    ws.send(json.dumps({"type": "give", "image": "screen", "sound": False}))
    channel.wait_for(1)
    channel.pending()
    ws.send(json.dumps({"type": "privacy", "on": True}))
    channel.wait_for(1)
    ws.send(json.dumps({"type": "give", "image": "screen", "sound": False}))
    assert recv(ws) == {"type": "rejected", "about": "give", "reason": "隐私模式开着，不收 give"}
    channel.pending()
    ws.send(json.dumps({"type": "privacy", "on": False}))
    ws.send(json.dumps({"type": "give", "image": "screen", "sound": True}))
    channel.wait_for(1)
    assert gives_in(channel) == [(ev.GIVE, PC, "connect", {"image": "screen", "sound": True, "voice": True, "computer": False})]


def test_the_phone_can_knock(channel):
    """手机连上就算他在跟前：敲门照收（同 say）。"""
    ws = joined_eye(channel)
    channel.wait_for(1)
    channel.pending()
    ws.send(json.dumps({"type": "knock"}))
    channel.wait_for(1)
    assert [(s.kind, s.device) for s in channel.signals.take(at("23:59"))] == [(ev.KNOCK, EYE)]
