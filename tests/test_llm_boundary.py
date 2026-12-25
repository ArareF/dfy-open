"""模型层的边界（dfy/llm.py、dfy/perception.py）：响应形状不对一律 LLMError、总时限、鉴权报错不外传、
短调用遇到 429 / 5xx 再试一次、截断照实标出、JEV 熔断。不出网。"""

from datetime import timedelta

import httpx
import pytest

from dfy import config
from dfy import events as ev
from dfy import senses as S
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.llm import Claude, DeepSeek, Jev, LLMError
from dfy.perception import Answer, Breaker, FallbackPerceiver, JevPerceiver, Question, Tripped, _normalize
from dfy.recorder import Recorder
from dfy.simworld import local

from .conftest import DAY

Q = {"crisis": Question("noul", "危机？", {"true": "是", "false": "否"})}


def _ds(handler, clock=None):
    calls = []
    return DeepSeek("k", clock or SimClock(local(DAY, "10:00")), calls.append, httpx.MockTransport(handler)), calls


def _chat(ds, role="look", **kw):
    return ds.chat(role, "deepseek-flash", [{"role": "user", "content": "看"}], thinking=False, max_tokens=10, **kw)


def _ok(content="嗯", finish="stop", usage=None):
    return {"model": "deepseek-flash", "choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": usage if usage is not None else {"prompt_tokens": 10, "completion_tokens": 5}}


@pytest.mark.parametrize("body", [
    {"choices": []},
    {"choices": [{"message": "不是对象"}]},
    ["顶层是列表"],
    {"choices": [{"message": {"content": "嗯"}}], "usage": {"prompt_tokens": None}},
])
def test_bad_shapes_are_llm_errors(body):
    ds, calls = _ds(lambda r: httpx.Response(200, json=body))
    with pytest.raises(LLMError):
        _chat(ds, role="awake")
    with pytest.raises(LLMError):
        ds.turn("awake", "deepseek-flash", "我", [], [], effort="low", max_tokens=10)
    assert all(not c["ok"] and c["error"] for c in calls)


def test_null_usage_is_fine():
    ds, calls = _ds(lambda r: httpx.Response(200, json=_ok(usage={}) | {"usage": None}))
    assert _chat(ds) == "嗯"
    assert calls[0]["ok"] and calls[0]["cost"] == 0


def test_jev_bad_shapes_are_llm_errors():
    for body in (["列表"], {"answers": ["列表"]}, {"answers": {"crisis": {"noul": 80}}}):
        calls = []
        jev = Jev("k", calls.append, httpx.MockTransport(lambda r, b=body: httpx.Response(200, json=b)))
        with pytest.raises(LLMError):
            JevPerceiver(jev).ask({}, Q)


def test_empty_content_is_billed_but_not_ok():
    ds, calls = _ds(lambda r: httpx.Response(200, json=_ok(content="  ")))
    with pytest.raises(LLMError):
        _chat(ds, role="awake")
    assert not calls[0]["ok"] and calls[0]["output_tokens"] == 5


def test_auth_error_text_does_not_leak():
    ds, calls = _ds(lambda r: httpx.Response(401, text="invalid key sk-****abcd"))
    with pytest.raises(LLMError) as e:
        _chat(ds, role="awake")
    assert "abcd" not in str(e.value) and "abcd" not in calls[0]["error"]
    assert "abcd" in calls[0]["io"]["body"]  # 原始响应仍在病历里


def test_trickling_response_hits_the_deadline(monkeypatch):
    """服务端排队时一直回保活空行：读超时不会到，总时限会。"""
    now = [0.0]
    monkeypatch.setattr("dfy.llm.time.monotonic", lambda: now[0])

    class Trickle(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(1000):
                now[0] += 10
                yield b"\n"

    ds, calls = _ds(lambda r: httpx.Response(200, stream=Trickle()))
    with pytest.raises(LLMError, match="还没回完"):
        _chat(ds, role="awake")
    assert calls[0]["io"]["exc"] == "TimeoutException"
    assert now[0] <= config.LLM_DEADLINES["awake"] + 10


def test_short_calls_retry_once_on_overload_and_record_each_try():
    answers = iter([httpx.Response(529, text="busy"), httpx.Response(200, json=_ok())])
    clock = SimClock(local(DAY, "10:00"))
    ds, calls = _ds(lambda r: next(answers), clock)
    assert _chat(ds, role="look") == "嗯"
    assert [c["ok"] for c in calls] == [False, True]
    assert clock.now() == local(DAY, "10:00") + timedelta(seconds=config.LLM_RETRY_SECONDS)


def test_turns_and_client_errors_do_not_retry():
    ds, calls = _ds(lambda r: httpx.Response(500, text="boom"))
    with pytest.raises(LLMError):
        _chat(ds, role="awake")
    ds2, calls2 = _ds(lambda r: httpx.Response(400, text="bad"))
    with pytest.raises(LLMError):
        _chat(ds2, role="look")
    assert len(calls) == 1 and len(calls2) == 1


def test_cut_text_is_marked_and_cut_json_is_an_error():
    ds, calls = _ds(lambda r: httpx.Response(200, json=_ok(content="一只猫趴在", finish="length")))
    assert _chat(ds, cut_note="（没写完）") == "一只猫趴在（没写完）"
    assert calls[0]["finish"] == "length"
    with pytest.raises(LLMError):
        _chat(ds, json_mode=True)


def test_percent_probability_is_not_sure():
    with pytest.raises(LLMError):
        _normalize(Q["crisis"], {"p": 80}, choice_key="choice", p_key="p")
    with pytest.raises(LLMError):
        _normalize(Question("choice", "?", {"a": "", "b": ""}), {"choice": "a", "probabilities": []},
                   choice_key="choice", p_key="p")


class Flaky:
    name = "jev"

    def __init__(self):
        self.asked = 0
        self.broken = True

    def ask(self, state, questions):
        self.asked += 1
        if self.broken:
            raise LLMError("jev HTTP 503")
        return {"crisis": Answer(False, 0.9)}


class Backup:
    name = "deepseek"

    def ask(self, state, questions):
        return {"crisis": Answer(True, 0.9)}


def test_breaker_stops_asking_a_dead_jev_for_a_while():
    clock = SimClock(local(DAY, "10:00"))
    jev, switches = Flaky(), []
    p = FallbackPerceiver(Breaker(jev, clock), Backup(), lambda *a: switches.append(a))
    for _ in range(5):
        assert p.ask({}, Q)["crisis"].value is True and p.last_used == "deepseek"
    assert jev.asked == config.JEV_BREAKER_FAILURES
    assert len(switches) == config.JEV_BREAKER_FAILURES  # 熔断中不再一次次记"换了个方式想"
    jev.broken = False
    clock.wait_until(clock.now() + config.JEV_BREAKER_COOLDOWN, None)
    assert p.ask({}, Q)["crisis"].value is False and p.last_used == "jev"


def test_intuition_is_silent_while_jev_is_tripped():
    log = EventLog(":memory:")
    rec = Recorder(log, SimClock(local(DAY, "10:00")))
    jev = Flaky()
    senses = S.Senses(rec, jev=jev, backup=Backup())
    for _ in range(config.JEV_BREAKER_FAILURES):
        senses.hidden("example.com", "标题", "正文")
    asked = jev.asked
    assert senses.ad("标题", "摘要") is None
    assert jev.asked == asked  # 没出网
    [last] = [e.payload for e in log.all() if e.kind == ev.SENSE][-1:]
    assert last["layer"] == S.INTUITION and "先不问" in last["error"]
    with pytest.raises(Tripped):
        senses.jev.ask({}, Q)
    log.close()


@pytest.mark.parametrize("stop, said", [("refusal", "拒答"), ("max_tokens", "截断")])
def test_claude_refusal_or_cut_is_not_an_answer(stop, said):
    # 夜里的校对员（dfy/nightcheck.py）：拒答（换模型重跑也没成）、写满被截断，都算没成；花费照记
    seen, calls = [], []

    def handler(request):
        seen.append(request.headers)
        return httpx.Response(200, json={"model": config.CLAUDE_MODEL, "stop_reason": stop,
                                         "content": [{"type": "text", "text": "{\"findings\": ["}],
                                         "usage": {"input_tokens": 100, "output_tokens": 10}})

    claude = Claude("k", calls.append, httpx.MockTransport(handler))
    with pytest.raises(LLMError, match=said):
        claude.ask_json("night_check", "系统", "材料", {"type": "object"})
    assert seen[0]["x-api-key"] == "k" and "authorization" not in seen[0]
    assert seen[0]["anthropic-version"] == config.CLAUDE_API_VERSION
    assert calls[0]["provider"] == "anthropic" and not calls[0]["ok"] and calls[0]["cost"] > 0
