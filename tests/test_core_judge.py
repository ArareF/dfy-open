"""判断接口（dfy/core/judge.py）：只给是 / 否；挂了、没接、拿不准一律按"否"（11-17 他定）。"""

import pytest

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core import judge
from dfy.core.judge import Judge
from dfy.events import EventLog
from dfy.llm import LLMError
from dfy.perception import Answer
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.state import fold

from .conftest import DAY


@pytest.fixture
def rec():
    log = EventLog(":memory:")
    yield Recorder(log, SimClock(local(DAY, "10:00")))
    log.close()


class Fake:
    """按题名回一个定好的答案；raise_ 给了就抛它。记下每次收到的材料。"""

    name = "fake"

    def __init__(self, answers: dict | None = None, raise_: Exception | None = None):
        self.answers = answers or {}
        self.raise_ = raise_
        self.seen: list[dict] = []

    def ask(self, state, questions):
        self.seen.append(state)
        if self.raise_ is not None:
            raise self.raise_
        return {k: self.answers[k] for k in questions if k in self.answers}


def senses(rec):
    return [e.payload for e in rec.log.of_kinds(ev.SENSE)]


def test_yes_only_when_sure(rec):
    j = Judge(rec, Fake({"sick": Answer(True, 0.9)}))
    assert j.sick("精力 0", "") is True
    j = Judge(rec, Fake({"sick": Answer(True, 0.6)}))  # 拿不准
    assert j.sick("精力 0", "") is False
    j = Judge(rec, Fake({"sick": Answer(False, 0.95)}))
    assert j.sick("精力 50", "") is False
    got = senses(rec)
    assert [s["yes"] for s in got] == [True, False, False]
    assert all(s["layer"] == judge.LAYER and s["question"] == "sick" and s["by"] == "fake" for s in got)
    assert got[1]["confidence"] == 0.6
    assert not hasattr(judge, "CRISIS") and not hasattr(Judge, "crisis")


@pytest.mark.parametrize("perceiver, why", [
    (None, "没接"),
    (Fake(raise_=LLMError("超时")), "超时"),
    (Fake({}), "缺少回答"),
])
def test_down_means_no(rec, perceiver, why):
    """挂了、没接、没答这道题：都按"否"。"""
    j = Judge(rec, perceiver)
    assert j.sick("精力 0", "") is False
    for s in senses(rec):
        assert s["yes"] is False and why in s["error"]


def test_material_is_clipped(rec):
    f = Fake({"unsaid": Answer(True, 0.8), "reanswer": Answer(False, 0.9)})
    j = Judge(rec, f)
    long = "前" * 2000 + "末尾要说的话"
    j.unsaid(long)
    j.reanswer("好" * 2000, "他又发来一句")
    thought = f.seen[0]["她这一轮的思考"]
    assert len(thought) == config.JUDGE_CLIP and thought.endswith("末尾要说的话")  # 思考留后面那一截
    draft = f.seen[1]["要说的话"]
    assert len(draft) == config.JUDGE_CLIP + 1 and draft.endswith("…")


def test_no_is_the_cautious_side():
    """每道题都是是非题，"否"落在更保守的那一边（12-03 翻转：插话拿不准也让她自然说完）。"""
    cautious = [(judge.REANSWER, "照常说"), (judge.INTERRUPT, "接着说完"),
                (judge.UNSAID, "没打算说"), (judge.ASIDE, "是说给他听的"), (judge.SICK, "还能自己拉回来")]
    for ask, side in cautious:
        assert ask.question.type == "noul" and set(ask.question.criteria) == {"true", "false"}
        assert side in ask.question.criteria["false"]


def test_build_falls_back_and_records_switch(rec):
    primary = Fake(raise_=LLMError("JEV 挂了"))
    backup = Fake({"aside": Answer(True, 0.9)})
    backup.name = "deepseek"
    j = Judge.build(rec, rec.clock, primary, backup)
    assert j.aside("（先不回他）", "") is True
    assert [e.kind for e in rec.log.all()][-2:] == [ev.PERCEIVER_SWITCH, ev.SENSE]
    assert senses(rec)[-1]["by"] == "deepseek"


def test_fold_matches(rec):
    j = Judge(rec, Fake({"interrupt": Answer(False, 0.8)}))
    j.interrupt("后面还有两句", "嗯嗯")
    assert fold(rec.log.all()) == rec.state


def test_group_picture_with_gemini_sends_image_block_and_maps_input_blocked_to_spicy(rec):
    import httpx
    from dfy.llm import GeminiDecision
    from dfy.perception import Breaker, GeminiPerceiver

    calls = []
    seen_bodies = []
    mode = {"block": False}

    def respond(request: httpx.Request) -> httpx.Response:
        body = __import__("json").loads(request.content)
        seen_bodies.append(body)
        if mode["block"]:
            return httpx.Response(400, json={"error": {"message": "Input blocked: violates Generative AI Prohibited Use policy"}})
        return httpx.Response(200, json={
            "model": config.GEMINI_DECISION_MODEL,
            "answers": {"group_picture": {"choice": "emote", "confidence": 0.92}},
            "usage": {"total_input_tokens": 500},
        })

    seer = Breaker(GeminiPerceiver(GeminiDecision("test", calls.append, httpx.MockTransport(respond))), rec.clock)
    j = Judge(rec, None, seer=seer)
    data_url = "data:image/jpeg;base64,AAAA"

    assert j.group_picture("小明：哈哈", data_url) == judge.EMOTE
    assert seen_bodies[0]["input"] == [
        {"type": "text", "text": "小明：哈哈"},
        {"type": "image", "mime_type": "image/jpeg", "data": "AAAA", "resolution": config.WATCH_WORTH_RESOLUTION},
    ]

    # 连续多次安全拦截：按 SPICY 跳过，且绝不触发熔断
    mode["block"] = True
    for _ in range(config.JEV_BREAKER_FAILURES + 1):
        assert j.group_picture("小明：看这个", data_url) == judge.SPICY
    assert senses(rec)[-1]["value"] == judge.SPICY and "安全拦截" in senses(rec)[-1]["error"]

    # 下一张正常图依然能正常请求，说明没有被熔断
    mode["block"] = False
    assert j.group_picture("小明：表情", data_url) == judge.EMOTE
