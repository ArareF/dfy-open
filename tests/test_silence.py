"""沉默交给直觉：她对他说完话、之后没动静，身体隔一阵问一次直觉，
话题结束了、或者该在意他没回了才告诉她一句；说不上就交给时间（之后只剩心跳）。还有什么都没说的一轮也过
"没说出口"那一关、正文里的旁白不发。跑在 dfy/core/life.py 上。不出网。"""

from datetime import timedelta

import httpx
import pytest

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core.gate import ASIDE_NOTE
from dfy.core.life import UNSAID, Core
from dfy.devices import Signals
from dfy.events import EventLog
from dfy.inbox import Arrival, Inbox
from dfy.llm import DeepSeek
from dfy.perception import Answer
from dfy.recorder import Recorder
from dfy.simworld import FakeClient, echoes, local
from dfy.tools import Tool, Toolbox

from .conftest import DAY, seed_client
from .test_rhythm import Script, of

LOOK_AT_PHONE = ("use", {"block": "聊天", "do": "看手机"})


class Feel:
    """假的直觉（也是判断接口后面那一个）：沉默的两题照 rule(题, 给它看的) 答；"思考里写好没说"看思考里有没有【想说】，
    旁白看那一段或思考里有没有【旁白】；他说完了没有都答说完了；别的题都答否（选择题选平常的那一项）。"""

    name = "jev"

    def __init__(self, rule=lambda key, state: (False, 0.8)):
        self.rule = rule
        self.shown = []  # 每次问沉默时给它看的
        self.asides = []  # 每次问旁白时给它看的那一段

    def ask(self, state, questions):
        if "over" in questions:
            self.shown.append(state)
        out = {}
        for key, q in questions.items():
            if key in ("over", "mind"):
                out[key] = Answer(*self.rule(key, state))
            elif key == "finished":  # 私信他说完了没有（11-18）：这里都当说完了，私信当场给她
                out[key] = Answer(True, 0.9)
            elif key == "unsaid":
                out[key] = Answer("【想说】" in state["她这一轮的思考"], 0.95)
            elif key == "aside":
                self.asides.append(state["这一段"])
                out[key] = Answer("【旁白】" in state["这一段"] or "【旁白】" in state["她这一轮的思考"], 0.95)
            elif q.type == "choice":
                out[key] = Answer("plain" if "plain" in q.criteria else next(iter(q.criteria)), 0.9)
            else:
                out[key] = Answer(False, 0.9)
        return out


@pytest.fixture
def run():
    logs = []

    def make(turns, arrivals=(), until="10:40", feel=None, **kw):
        """接一台假客户端（书房电脑，他在前面、她在那台上）：她的正文在那台说出口，身体才从那一句起留意他回没回。"""
        clock = SimClock(local(DAY, "10:00"))
        log = EventLog(":memory:")
        logs.append(log)
        rec = Recorder(log, clock)
        script = Script(turns)
        inbox = Inbox(list(arrivals))
        seed_client(log)
        signals = Signals(inbox.wake)
        core = Core(rec, DeepSeek("k", clock, rec.model_call, httpx.MockTransport(script)), perceiver=feel,
                    inbox=inbox, persona=lambda: "我是她。", pet=FakeClient(echoes(signals, clock)), signals=signals, **kw)
        core.boot()
        core.run_until(local(DAY, until))
        return core, script, list(log.all())

    yield make
    for log in logs:
        log.close()


def judged(events):
    return [e.payload for e in of(events, ev.SENSE) if e.payload.get("question") == "silence"]


def told(events, word):
    return [e for e in of(events, ev.STIMULUS) if word in e.payload["text"]]


def beats(events):
    """心跳叫她的那几条（安静了 HEART_GAP 以后身体补的完整状态；回执附带着排在前面）：不是沉默判断叫的。"""
    return [e for e in of(events, ev.STIMULUS) if "] 现在是" in e.payload["text"]][1:]  # 第一条是开新一段的


def test_a_closed_talk_is_told_once_and_then_left_alone(run):
    """明说了收尾：第一次问（30 秒）就判得出，告诉她一句"告一段落了"；她听完没再说，就不再问。"""
    feel = Feel(lambda key, state: (key == "over", 0.8))
    core, script, events = run([("嗯，你先忙", [])], feel=feel)
    assert [x["said"] for x in judged(events)] == ["over"]
    assert len(told(events, "和他的话告一段落了。")) == 1
    # 她的正文在客户端里说，他就在那台前：是当面说的
    assert feel.shown[0]["她最后一句之后过了"] == "30 秒" and feel.shown[0]["他们怎么说的话"] == "当面"
    assert feel.shown[0]["对话"][-1].endswith("她：嗯，你先忙")
    # 说话的那一轮、听完这句的一轮（什么都没说：歇着），之后只有心跳叫她
    assert len(of(events, ev.TURN)) == 2 + len(beats(events))


def test_a_question_left_unanswered_is_told_when_it_starts_to_matter(run):
    """问了问题：前几次直觉都说不上，什么都不做；到了该在意的时候才告诉她他还没回，说的是哪一句、过了多久。"""
    feel = Feel(lambda key, state: (key == "mind" and state["她最后一句之后过了"] == "15 分钟", 0.75))
    core, script, events = run([("哪条街？说个名字", [])], feel=feel)
    assert [x["said"] for x in judged(events)] == [None, None, None, "mind"]
    assert [x["她最后一句之后过了"] for x in feel.shown] == ["30 秒", "2 分钟", "5 分钟", "15 分钟"]
    spoke = of(events, ev.MESSAGE_OUT)[-1].ts.astimezone(config.LIFE_TZ)
    assert len(told(events, f"{spoke:%H:%M} 说的那句过了 15 分钟，他还没回。")) == 1
    assert not told(events, "告一段落")


def test_the_watch_goes_on_while_she_rests_after_speaking(run):
    """说完话后歇着等他：沉默判断照跑；判出该在意了，那一句是普通的事，
    把她从歇着里叫起来。"""
    feel = Feel(lambda key, state: (key == "mind" and state["她最后一句之后过了"] == "15 分钟", 0.75))
    core, script, events = run([("哪条街？说个名字", [])], feel=feel)
    rest = next(e for e in of(events, ev.ACT) if e.payload.get("act") == "rest")
    spoke = of(events, ev.MESSAGE_OUT)[-1]
    assert rest.ts >= spoke.ts  # 话发完了才歇下
    assert [x["said"] for x in judged(events)] == [None, None, None, "mind"]
    assert [x["她最后一句之后过了"] for x in feel.shown] == ["30 秒", "2 分钟", "5 分钟", "15 分钟"]
    [mind] = told(events, f"{spoke.ts.astimezone(config.LIFE_TZ):%H:%M} 说的那句过了 15 分钟，他还没回。")
    assert "有事来了，回过神来" not in mind.payload["text"]
    up = next(e for e in of(events, ev.ACT) if e.payload["act"] == "up")
    assert up.payload["why"] == "woke" and up.ts == mind.ts == spoke.ts + timedelta(minutes=15)


def test_over_is_looked_at_before_mind(run):
    """两题都"是"：先看话题结束了没有，结束了就不说他没回。"""
    core, script, events = run([("好", [])], feel=Feel(lambda key, state: (True, 0.9)))
    assert [x["said"] for x in judged(events)] == ["over"] and not told(events, "他还没回")


def test_when_intuition_cannot_tell_it_is_left_to_time(run):
    """五五开的：问完那几次都没把握，什么都不告诉她，也不再问；之后只剩心跳。"""
    feel = Feel(lambda key, state: (True, 0.55))
    core, script, events = run([("照我说的做了，感觉不坏", [])], feel=feel, until="10:50")
    assert [x["said"] for x in judged(events)] == [None] * len(config.SILENCE_CHECKS)
    assert not told(events, "告一段落") and not told(events, "他还没回")
    [beat] = beats(events)  # 说完 30 分钟，身体补一次心跳
    assert len(of(events, ev.TURN)) == 2 and beat.ts - of(events, ev.TURN)[0].ts >= config.HEART_GAP


def test_his_reply_ends_the_watch(run):
    """他回了：这段沉默就没了，不问直觉。她听完没再说话，之后也不问。"""
    feel = Feel(lambda key, state: (True, 0.9))
    arrivals = [Arrival(local(DAY, "10:00") + timedelta(seconds=15), "好")]
    core, script, events = run([("吃了吗", []), ("", [LOOK_AT_PHONE])], arrivals, feel=feel)
    assert of(events, ev.MESSAGE_IN) and not judged(events)


def test_nothing_is_asked_when_she_said_nothing(run):
    core, script, events = run([("", [])], feel=Feel(lambda key, state: (True, 0.9)))
    assert not judged(events)


def test_a_turn_spent_on_something_else_ends_the_watch(run):
    """说完接着去做了别的事（这一轮说了话、调了工具，下一轮没说）：不留意了。"""
    busy = Tool("busy", "我能忙一下。", {"type": "object", "properties": {}}, "忙", run=lambda hands, args: "忙完了")
    box = Toolbox([busy])
    core, script, events = run([("我去弄一下", [("use", {"block": "busy", "do": "用"})]), ("", [])],
                               feel=Feel(lambda key, state: (True, 0.9)), toolbox=box)
    assert of(events, ev.MESSAGE_OUT) and not judged(events)


def test_without_intuition_nothing_is_asked_or_told(run):
    core, script, events = run([("在吗", [])], feel=None)
    assert not judged(events) and not of(events, ev.ERROR)
    assert len(of(events, ev.TURN)) == 1 + len(beats(events))  # 说话的那一轮，之后只有心跳


def test_a_failed_judgment_is_recorded_and_tells_her_nothing(run, monkeypatch):
    class Down(Feel):
        def ask(self, state, questions):
            if "over" in questions:
                raise KeyError("answers")
            return super().ask(state, questions)

    core, script, events = run([("在吗", [])], feel=Down())
    assert judged(events) and all(x["said"] is None and x["error"] for x in judged(events))
    assert len(of(events, ev.TURN)) == 1 + len(beats(events))  # 说话的那一轮，之后只有心跳


# ---- 什么都没说的一轮也过"没说出口"那一关 ----


def unsaid(events):
    return [e.payload for e in of(events, ev.SENSE) if e.payload.get("question") == "unsaid"]


def test_an_empty_turn_that_meant_to_speak_is_told_once(run):
    """什么都没写、什么都没调，思考里却打算对他说：照实告诉她一次；她再空着就是真不说，不再问。"""
    turns = [("", [], "【想说】知道了，我不出声"), ("", [], "【想说】知道了，我不出声")]
    core, script, events = run(turns, feel=Feel(), until="10:20")
    assert [x["yes"] for x in unsaid(events)] == [True]
    assert len(told(events, UNSAID)) == 1 and len(of(events, ev.TURN)) == 2
    assert not of(events, ev.MESSAGE_OUT)
    assert any(e.payload == {"act": "rest", "why": "self"} for e in of(events, ev.ACT))
    assert core.state.activity == "rest"  # 第二回空着就是真不说，歇着


def test_she_speaks_after_being_told_and_the_next_empty_turn_is_asked_again(run):
    """被提醒以后她说出口了：提醒清掉，下一回空着的一轮照样问。"""
    turns = [("", [], "【想说】知道了"), ("知道了", []), ("", [], "【想说】还有一句")]
    core, script, events = run(turns, feel=Feel(lambda key, state: (key == "over", 0.8)), until="10:20")
    assert [e.payload["text"] for e in of(events, ev.MESSAGE_OUT)] == ["知道了"]
    assert [x["yes"] for x in unsaid(events)] == [True, True]  # 说了"告一段落"之后那一轮空着：又问了一次
    assert len(told(events, UNSAID)) == 2


def test_a_quiet_turn_on_purpose_is_left_alone(run):
    core, script, events = run([("", [], "他发了个表情，不用回。")], feel=Feel(), until="10:20")
    assert [x["yes"] for x in unsaid(events)] == [False]
    assert not told(events, UNSAID) and len(of(events, ev.TURN)) == 1


# ---- 正文里写给自己的旁白、思考里漏出来的半句不发（11-14） ----


def asides(events):
    return [e.payload["yes"] for e in of(events, ev.SENSE) if e.payload.get("question") == "aside"]


def test_an_aside_to_herself_is_not_sent(run):
    """11-14 线上："（等他回来，这轮先不动了）"发给了他。整条在括号里、判断接口判是写给自己的：不发，这一轮算没说话，
    不叫醒她，跟着下一件事顺手告诉她一句；他回了以后她看得到。"""
    line = "（【旁白】等他回来，这轮先不动了）"
    arrivals = [Arrival(local(DAY, "10:05"), "我回来了")]
    feel = Feel()
    core, script, events = run([(line, []), ("", [LOOK_AT_PHONE])], arrivals, feel=feel, until="10:20")
    assert not of(events, ev.MESSAGE_OUT)
    assert feel.asides == [line] and asides(events) == [True]
    assert not judged(events)  # 没说话：不留意他回没回
    note = ASIDE_NOTE.format(line)
    later = [e for e in of(events, ev.STIMULUS) if note in e.payload["text"]]
    assert len(later) == 1 and later[0].ts == local(DAY, "10:05")  # 没单独叫她一轮，跟着手机震给


def test_words_to_him_in_brackets_are_sent(run):
    core, script, events = run([("（到了跟我说一声）", [])], feel=Feel(), until="10:10")
    assert [e.payload["text"] for e in of(events, ev.MESSAGE_OUT)] == ["（到了跟我说一声）"]
    assert asides(events) == [False]


def test_a_leaked_paragraph_is_dropped_and_the_rest_is_sent(run):
    """11-14 线上："卡在哪？……"后面跟着一段"I'll send."。只拿掉漏出来的那段，问的时候带上同一轮的思考；
    正常的那段照发，这一轮还算说了话。"""
    feel = Feel()
    core, script, events = run([("卡在哪？按钮找不到还是说明看不懂？\n\nI'll send.", [], "问他。【旁白】")],
                               feel=feel, until="10:10")
    assert [e.payload["text"] for e in of(events, ev.MESSAGE_OUT)] == ["卡在哪？按钮找不到还是说明看不懂？"]
    assert feel.asides == ["I'll send."] and asides(events) == [True]  # 中文那段不问
    assert any(ASIDE_NOTE.format("I'll send.") in x.text for x in core.state.pending)  # 跟着下一件事给
    assert judged(events)  # 还算说了话：留意他回没回


def test_only_aside_shaped_paragraphs_are_asked(run):
    core, script, events = run([("好（笑）\n\n今天阴天", [])], feel=Feel(), until="10:10")
    assert [e.payload["text"] for e in of(events, ev.MESSAGE_OUT)] == ["好（笑）", "今天阴天"] and not asides(events)


def test_english_to_him_is_sent(run):
    core, script, events = run([("今天就到这吧。\n\nGood night!", [])], feel=Feel(), until="10:10")
    assert [e.payload["text"] for e in of(events, ev.MESSAGE_OUT)] == ["今天就到这吧。", "Good night!"]
    assert asides(events) == [False]


def test_without_intuition_the_line_is_sent(run):
    core, script, events = run([("（【旁白】先不吭声）", [])], feel=None, until="10:10")
    assert [e.payload["text"] for e in of(events, ev.MESSAGE_OUT)] == ["（【旁白】先不吭声）"]
