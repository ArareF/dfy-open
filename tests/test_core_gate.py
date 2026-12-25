"""放出去（dfy/core/gate.py）：旁白拦下、被插话问要不要接着说、来了新的事问要不要重答。"""

import pytest

from dfy import events as ev
from dfy.clock import SimClock
from dfy.core.gate import Gate
from dfy.core.judge import Judge
from dfy.events import EventLog
from dfy.outbox import Outbox
from dfy.perception import Answer
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.speech import Speech

from .conftest import DAY


class Fake:
    name = "fake"

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.asked: list[str] = []

    def ask(self, state, questions):
        self.asked += list(questions)
        return {k: self.answers[k] for k in questions if k in self.answers}


@pytest.fixture
def mk():
    logs = []

    def make(answers=None, perceiver="fake"):
        log = EventLog(":memory:")
        logs.append(log)
        rec = Recorder(log, SimClock(local(DAY, "10:00")))
        p = Fake(answers) if perceiver == "fake" else None
        return Gate(rec, Speech(rec, Outbox(rec, None)), Judge(rec, p)), rec, p

    yield make
    for log in logs:
        log.close()


def test_asides_are_dropped_only_when_judged(mk):
    g, rec, p = mk({"aside": Answer(True, 0.9)})
    queued, dropped = g.say("好啊\n\n（先不回他，等他说完）", "想了想")
    assert queued == ["好啊"] and dropped == ["（先不回他，等他说完）"]
    assert "像是自言自语" in g.aside_note(dropped)
    assert p.asked == ["aside"]  # 平常的话不问


def test_aside_kept_when_judge_down(mk):
    g, rec, _ = mk(perceiver=None)
    queued, dropped = g.say("（摸摸头）", "")
    assert queued == ["（摸摸头）"] and dropped == []  # 没判成按"否"：照常发


def test_repeated_paragraphs_follow_their_own_aside_results(mk, monkeypatch):
    g, _, _ = mk()
    decisions = iter((True, False))
    monkeypatch.setattr(g.judge, "aside", lambda *_: next(decisions))

    queued, dropped = g.say("（看了看）\n\n别担心。\n\n（看了看）", "")

    assert queued == ["别担心。", "（看了看）"]
    assert dropped == ["（看了看）"]


def test_interrupted_keeps_talking_unless_judged_to_interrupt(mk):
    g, rec, _ = mk({"interrupt": Answer(True, 0.9)})
    g.say("第一句\n\n第二句\n\n第三句", "")
    held = g.heard(["等等，先别说了"])
    assert held == ["第一句", "第二句", "第三句"]
    assert [e.payload["by"] for e in rec.log.of_kinds(ev.HELD)] == ["judge"]

    g, rec, _ = mk({"interrupt": Answer(False, 0.9)})
    g.say("第一句\n\n第二句", "")
    assert g.heard(["嗯嗯"]) == []

    g, rec, _ = mk({"interrupt": Answer(True, 0.55)})  # 拿不准也不打断，让她说完
    g.say("第一句\n\n第二句", "")
    assert g.heard(["哦，来了"]) == []


def test_interrupted_keeps_talking_when_judge_down(mk):
    g, rec, _ = mk(perceiver=None)
    g.say("一\n\n二", "")
    assert g.heard(["喂"]) == []  # 挂了按"否"（不打断）：让她自然把话说完


def test_nothing_to_hold(mk):
    g, rec, p = mk({"interrupt": Answer(True, 0.9)})
    assert g.heard(["喂"]) == [] and p.asked == []


def test_stale_only_asks_when_something_new_came(mk):
    g, rec, p = mk({"reanswer": Answer(True, 0.9)})
    assert g.stale("好呀", []) is False and p.asked == []
    assert g.stale("", ["他又发来一句"]) is False
    assert g.stale("好呀，那就八点见", ["他：算了今天不去了"]) is True
    note = g.unsent_note("好呀\n\n那就八点见")
    assert note.startswith("[10:00:00] ") and "「好呀」「那就八点见」" in note


def test_organs_calling_speech_heard_go_through_the_gate():
    """器官调 speech.heard（dfy/organs/phone.py）：Speech 交给 Gate 问判断接口。"""
    log = EventLog(":memory:")
    rec = Recorder(log, SimClock(local(DAY, "10:00")))
    speech = Speech(rec, Outbox(rec, None))
    g = Gate(rec, speech, Judge(rec, Fake({"interrupt": Answer(True, 0.9)})))
    g.say("一\n\n二", "")
    assert speech.heard(["等等"]) is True
    assert [e.payload["texts"] for e in log.of_kinds(ev.HELD)] == [["一", "二"]]
    asked = [e.payload for e in log.of_kinds(ev.SENSE)]
    assert asked[-1]["question"] == "interrupt"
    log.close()
