"""说出口（dfy/speech.py）：分段、插话停住（交给 dfy/core/gate.py 问判断接口）、回执。
正文在客户端里说（不等打字），发给他的消息（start_chat）经聊天软件、按打字速度等。"""

from datetime import timedelta

import pytest

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core.gate import Gate
from dfy.core.judge import Judge
from dfy.devices import SAID, Signal
from dfy.events import EventLog
from dfy.inbox import SendError
from dfy.outbox import NO_CLIENT, Outbox
from dfy.perception import Answer
from dfy.recorder import Recorder
from dfy.simworld import PET_DEVICE, FakeClient, local
from dfy.speech import Receipt, Speech, split
from dfy.state import PICTURE_WHO, dialogue_lines

from .conftest import DAY, seed_client


class EchoClient(FakeClient):
    """放完就回"说了"：回声先攒着，pump 时交给待发队列（同主循环取信号那一步）。"""

    def __init__(self):
        self.back = []
        super().__init__(echo=self.back.append)


class BrokenClient(FakeClient):
    """连着、却送不到的客户端：气泡发不出去。"""

    def bubble(self, text, image=None, look=None, voice=None, id=None, muted=False):
        raise SendError("那台没收到")


@pytest.fixture
def mk():
    logs = []

    def make(sender=None, client=EchoClient):
        """client：她所在的那台客户端（书房电脑，开机前就连着、她在上面）；None 是一台客户端都没有。"""
        clock = SimClock(local(DAY, "10:00"))
        log = EventLog(":memory:")
        logs.append(log)
        if client is not None:
            seed_client(log)
        rec = Recorder(log, clock)
        return Speech(rec, Outbox(rec, sender, face=client() if client is not None else None)), rec, clock

    yield make
    for log in logs:
        log.close()


def texts(receipt) -> list[str]:
    """回执里带好时刻的那几行（每条是（时刻，那一行））。"""
    return [t for _, t in receipt.notes]


def senses(rec, question):
    return [e.payload for e in rec.log.all() if e.kind == ev.SENSE and e.payload["question"] == question]


def pump(speech, clock):
    """发掉到点的，那台回的"说了"交回去，再交回执（主循环一步里也是这样：先发、取信号、再发一次）。"""
    speech.send_due(clock.now())
    back = getattr(speech.outbox.face, "back", [])
    for bid in back:
        speech.outbox.heard_back(Signal(clock.now(), SAID, PET_DEVICE, True, "spoken", {"id": bid}))
    back.clear()
    speech.send_due(clock.now())


def drain(speech, clock):
    pump(speech, clock)
    while speech.busy:
        clock.wait_until(speech.outbox.next_at(), None)
        pump(speech, clock)


def outs(rec):
    return [e.payload["text"] for e in rec.log.all() if e.kind == ev.MESSAGE_OUT]


def test_split_by_blank_lines():
    assert split("一\n\n二\n  \n三\n还是三\n\n\n") == ["一", "二", "三\n还是三"]
    assert split("   ") == [] and split("") == []


def test_tool_markup_in_body_is_cut_and_told(mk):
    """11-07：DeepSeek 把工具调用标记当成字写进话里，原样发出去了。从标记起截掉，回执里告诉它。"""
    speech, rec, clock = mk()
    leaked = "标题我写成英文\n\n<｜｜DSML｜｜ calls>\n<｜｜DSML｜｜ invoke name=\"wait\">\n4"
    assert speech.start(leaked) == ["标题我写成英文"]
    drain(speech, clock)
    assert outs(rec) == ["标题我写成英文"]
    notes = texts(speech.finish(clock.now()))
    assert any("工具调用的标记" in n for n in notes)
    assert speech.start("<｜tool▁calls▁begin｜>x") == []
    assert any("工具调用的标记" in n for n in texts(speech.finish(clock.now())))


def test_face_body_strips_known_sticker_tags_only(mk):
    """面对面暂不出表情包图：剥掉已知表情包 [名字] 并在回执里告知，避免气泡原样露出或无声消失；普通方括号照留。"""
    speech, rec, clock = mk()
    assert speech.start("好呀 [开心]\n\n[晚安]\n\n记一下 [TODO]") == ["好呀", "记一下 [TODO]"]
    drain(speech, clock)
    assert outs(rec) == ["好呀", "记一下 [TODO]"]
    assert any("当面发不了表情包" in n and "[开心][晚安]" in n for n in texts(speech.finish(clock.now())))
    assert speech.start("[晚安]") == []
    assert any("当面发不了表情包" in n and "[晚安]" in n for n in texts(speech.finish(clock.now())))


def test_body_sent_without_speaker_judgment(mk):
    speech, rec, clock = mk()
    parts = ["「阳台上的薄荷该怎么浇水？」", "这条适合刚开始种的人。"]
    assert speech.start("\n\n".join(parts)) == parts
    drain(speech, clock)
    assert outs(rec) == parts
    assert senses(rec, "speaker") == []


def test_body_in_the_client_does_not_wait_for_typing(mk):
    """正文在她所在的那台客户端里说：马上出，几段之间只停一下；回执写明在哪台说的。"""
    speech, rec, clock = mk()
    t0 = clock.now()
    speech.start("你好呀\n\n吃了吗")
    assert texts(speech.finish(clock.now())) == []  # 还没说完
    drain(speech, clock)
    sent = [e for e in rec.log.all() if e.kind == ev.MESSAGE_OUT]
    assert sent[0].ts == t0 and sent[1].ts - sent[0].ts == timedelta(seconds=config.TYPING_PAUSE_SECONDS)
    assert [(e.payload["via"], e.payload["device"]) for e in sent] == [("face", PET_DEVICE)] * 2
    receipt = speech.finish(clock.now())
    assert texts(receipt) == [f"[10:00:00] 在「{PET_DEVICE}」说了：「你好呀」", f"[10:00:01] 在「{PET_DEVICE}」说了：「吃了吗」"] and receipt.said


def test_typing_speed_and_receipt(mk):
    """发给他的消息（「聊天·说」）经聊天软件，按打字速度等；回执写明用哪个软件发的。"""
    speech, rec, clock = mk()
    t0 = clock.now()
    speech.start_chat(["你好呀", "吃了吗"])
    assert texts(speech.finish(clock.now())) == []  # 还没说完
    drain(speech, clock)
    sent = [e for e in rec.log.all() if e.kind == ev.MESSAGE_OUT]
    assert sent[0].ts == t0 + timedelta(seconds=3 * config.TYPING_SECONDS_PER_CHAR)
    assert sent[1].ts - sent[0].ts == timedelta(seconds=3 * config.TYPING_SECONDS_PER_CHAR
                                                + config.TYPING_PAUSE_SECONDS)
    assert [(e.payload["part"], e.payload["of"], e.payload["via"]) for e in sent] == [(0, 2, "discord"),
                                                                                    (1, 2, "discord")]
    receipt = speech.finish(clock.now())
    assert texts(receipt) == ["[10:00:01] 用 Discord 发了：「你好呀」", "[10:00:04] 用 Discord 发了：「吃了吗」"] and receipt.said
    assert speech.finish(clock.now()) == Receipt()  # 回执只给一次


def test_letters_are_typed_faster_than_characters(mk):
    """英文字母、网址按字母的速度算，汉字照旧；私信和群里一样。"""
    speech, rec, clock = mk()
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    want = timedelta(seconds=4 * config.TYPING_SECONDS_PER_CHAR + len(url) * config.TYPING_SECONDS_PER_LETTER)
    t0 = clock.now()
    speech.start_chat(["你看这个" + url])
    assert speech.outbox.queue[0].at - t0 == want
    speech.outbox.clear()
    speech.outbox.put_group("1", "闲聊", ["你看这个" + url])
    assert speech.outbox.queue[0].at - t0 == want


def test_late_send_pushes_the_rest_back(mk):
    """经聊天软件发的第一条卡了 30 秒：后面每条照样等够自己的打字时间，不挤成一堆。"""
    def sender(text):
        if text == "卡住了":
            clock.wait_until(clock.now() + timedelta(seconds=30), None)
    speech, rec, clock = mk(sender=sender)
    t0 = clock.now()
    speech.start_chat(["卡住了", "第二条", "第三条"])
    drain(speech, clock)
    sent = [e.ts for e in rec.log.all() if e.kind == ev.MESSAGE_OUT]
    gap = timedelta(seconds=3 * config.TYPING_SECONDS_PER_CHAR + config.TYPING_PAUSE_SECONDS)
    assert sent[0] == t0 + timedelta(seconds=3 * config.TYPING_SECONDS_PER_CHAR + 30)
    assert sent[1] - sent[0] == gap and sent[2] - sent[1] == gap


def test_picture_not_told_as_said(mk):
    """发的图（「聊天·发」）不算说出口的话：回执和对话里都和说的话分开，免得它学着在正文里写"（一张……的图）"。"""
    speech, rec, clock = mk(sender=lambda *a: None)
    speech.start("看这个")
    speech.start_chat(["（发了一张图：麻了的大肥鱼）"], {"id": "1", "file": "a.png", "data": b"x", "type": "image/png"})
    drain(speech, clock)
    receipt = speech.finish(clock.now())
    assert receipt.said and texts(receipt) == [
        f"[10:00:00] 在「{PET_DEVICE}」说了：「看这个」",
        "[10:00:01] 用 Discord 发了附件：（发了一张图：麻了的大肥鱼）"]
    lines = [line for _, line in dialogue_lines(rec.log.all())]
    assert {(x.who, x.text) for x in lines} == {("我", "看这个"), (PICTURE_WHO, "（发了一张图：麻了的大肥鱼）")}


def test_empty_body_no_receipt(mk):
    speech, rec, clock = mk()
    assert speech.start("   ") == []
    assert not speech.busy and speech.finish(clock.now()) == Receipt() and outs(rec) == []


class InterruptJudge:
    """假的判断者：只会被问"他是不是在明确打断她"（interrupt，dfy/core/judge.py）。"""
    name = "fake"

    def __init__(self, interrupt):
        self.interrupt = interrupt
        self.asked = []

    def ask(self, state, questions):
        self.asked.append(state)
        assert set(questions) == {"interrupt"}, questions
        return {"interrupt": Answer(self.interrupt, 0.9)}


def _cut_in(interrupt):
    """放出去：器官调 speech.heard，Speech 交给 Gate 问判断接口。先说出口第一句，他再插话。"""
    clock = SimClock(local(DAY, "10:00"))
    log = EventLog(":memory:")
    seed_client(log)
    rec = Recorder(log, clock)
    speech = Speech(rec, Outbox(rec, None, face=EchoClient()))
    Gate(rec, speech, Judge(rec, InterruptJudge(interrupt)))
    speech.start("一\n\n二二\n\n三三三")
    clock.wait_until(speech.outbox.next_at(), None)
    pump(speech, clock)
    return speech, rec, clock, speech.heard(["别说了"])


def test_cut_in_stop_holds_rest():
    speech, rec, clock, stopped = _cut_in(True)
    assert stopped and not speech.busy and outs(rec) == ["一"]
    held = [e.payload for e in rec.log.all() if e.kind == ev.HELD]
    assert held == [{"texts": ["二二", "三三三"], "by": "judge"}]
    [s] = senses(rec, "interrupt")
    assert s["layer"] == "judge" and s["yes"]
    assert texts(speech.finish(clock.now())) == [f"[10:00:00] 在「{PET_DEVICE}」说了：「一」",
                                                "[10:00:00] 他插话了，这几句还没说出口，先停住了：「二二」「三三三」"]
    rec.log.close()


def test_cut_in_continue_finishes():
    speech, rec, clock, stopped = _cut_in(False)
    assert not stopped
    drain(speech, clock)
    assert outs(rec) == ["一", "二二", "三三三"]
    [s] = senses(rec, "interrupt")
    assert not s["yes"]
    rec.log.close()


def test_heard_when_quiet_does_nothing():
    clock = SimClock(local(DAY, "10:00"))
    log = EventLog(":memory:")
    rec = Recorder(log, clock)
    speech = Speech(rec, Outbox(rec, None))
    judge = InterruptJudge(True)
    Gate(rec, speech, Judge(rec, judge))
    assert not speech.heard(["在吗"]) and judge.asked == [] and senses(rec, "interrupt") == []
    log.close()


def test_failed_send_told(mk):
    def sender(text):
        raise SendError("Discord 断了")
    speech, rec, clock = mk(sender=sender)
    speech.start_chat(["在吗"])
    drain(speech, clock)
    receipt = speech.finish(clock.now())
    assert texts(receipt) == ["[10:00:01] 没说出去（Discord 断了）：「在吗」"] and not receipt.said and receipt.failed


@pytest.mark.parametrize("client, why", [(None, NO_CLIENT), (BrokenClient, "那台没收到")])
def test_body_not_said_is_told_and_not_sent_by_chat(mk, client, why):
    """正文说不出去（一台客户端都没有、那台没送到）：照实说没说出去，不改走聊天软件。"""
    sent = []
    speech, rec, clock = mk(sender=lambda *a, **k: sent.append(a), client=client)
    speech.start("在吗\n\n人呢")
    drain(speech, clock)
    receipt = speech.finish(clock.now())
    assert texts(receipt) == [f"[10:00:01] 没说出去（{why}）：「在吗」「人呢」"] and not receipt.said and receipt.failed
    assert sent == [] and all(e.payload["via"] == "face" and e.payload["failed"] == why
                              for e in rec.log.all() if e.kind == ev.MESSAGE_OUT)


def test_clear_returns_unsent(mk):
    speech, _, _ = mk()
    speech.start("一\n\n二")
    assert speech.clear() == ["一", "二"] and not speech.busy


def test_a_reply_hangs_on_the_first_part_and_goes_by_that_app(mk):
    """「聊天·说」填了回哪一条：只有第一段挂引用；走那条所在的软件（不看他最近私信来的是哪个）；
    记下 reply_to。群里说的同样只有第一段挂。"""
    sent = []
    speech, rec, clock = mk(sender=lambda text, image=None, to=None, **more: sent.append((text, to, more)))
    speech.start_chat(["好", "我也想去"], reply="qq:5", app="qq")
    speech.start_group("qq:500", "闲聊", ["对", "就是"], reply="qq:9")
    drain(speech, clock)
    assert sent == [("好", None, {"app": "qq", "reply": "qq:5"}), ("我也想去", None, {"app": "qq"}),
                    ("对", "qq:500", {"reply": "qq:9"}), ("就是", "qq:500", {})]
    outs = [e.payload for e in rec.log.all() if e.kind in (ev.MESSAGE_OUT, ev.GROUP_OUT)]
    assert [p.get("reply_to") for p in outs] == ["qq:5", None, "qq:9", None]
    assert [p.get("via") for p in outs][:2] == ["qq", "qq"]


def test_core_speech_asks_the_breaker_wrapped_judge(awake_at):
    """被插话时问的是判断接口（Gate），和 Senses 共用同一层熔断、同一个替身：直觉那边连着没判成，
    停嘴这边也不再出网等它超时。"""
    rig = awake_at("10:00")
    core = rig.awake
    assert core.speech.gate is not None and core.speech.gate.judge is core.judge
    assert core.judge.perceiver is core.senses.reflex is not None
    primary = getattr(core.senses.reflex, "_primary", core.senses.reflex)  # 有替身时底下先问的是它
    assert primary is core.senses.jev is not None
