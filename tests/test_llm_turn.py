"""会话里的一轮：请求带工具、思考开着，响应解析成 Turn。不出网。"""

import json
from datetime import datetime, timezone

import httpx
import pytest

from dfy import config
from dfy.llm import DeepSeek, LLMError
from dfy.simworld import fake_completion

# 2026-10-24 是周六：低峰价
NOW = datetime(2026, 10, 24, 3, 0, tzinfo=timezone.utc)
TOOLS = [{"type": "function", "function": {"name": "wait", "description": "我能等一会儿",
                                           "parameters": {"type": "object", "properties": {}}}}]
HISTORY = [{"role": "user", "content": "[14:32] 醒了。"},
           {"role": "assistant", "content": "", "reasoning_content": "先看看手机。",
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "wait", "arguments": "{}"}}]},
           {"role": "tool", "tool_call_id": "c1", "content": "等够了"}]


def _ds(message: dict | None = None, finish=None, status=200, usage=None):
    """finish 不给就照真接口：带 tool_calls 的是 tool_calls，否则 stop（simworld.fake_completion）。"""
    bodies, calls = [], []

    def handler(request):
        bodies.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, text="boom")
        return fake_completion(message, usage or {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 900,
                                                  "prompt_cache_miss_tokens": 100, "completion_tokens": 50},
                               model="deepseek-flash", finish=finish)

    clock = type("C", (), {"now": lambda self: NOW})()
    return DeepSeek("k", clock, calls.append, httpx.MockTransport(handler)), bodies, calls


def _turn(ds):
    return ds.turn("awake", "deepseek-flash", "我是它。", HISTORY, TOOLS, effort="low", max_tokens=4000)


def test_request_has_system_first_tools_and_thinking():
    ds, bodies, _ = _ds({"role": "assistant", "content": "嗯。"})
    _turn(ds)
    body = bodies[0]
    assert body["messages"][0] == {"role": "system", "content": "我是它。"}
    assert body["messages"][1:] == HISTORY  # 历史原样发出去，reasoning_content 也在
    assert body["tools"] == TOOLS
    assert body["thinking"] == {"type": "enabled"} and body["reasoning_effort"] == "low"
    assert "response_format" not in body and "tool_choice" not in body


def test_parses_tool_calls_and_fills_missing_fields():
    ds, _, calls = _ds({"role": "assistant", "content": None, "reasoning_content": "去等一会儿。",
                        "tool_calls": [{"function": {"name": "wait", "arguments": {"minutes": 5}}}]})
    t = _turn(ds)
    assert t.content == "" and t.reasoning == "去等一会儿。" and t.finish == "tool_calls"
    assert t.tool_calls == ({"id": "call_0", "type": "function",
                             "function": {"name": "wait", "arguments": '{"minutes": 5}'}},)
    assert t.prompt_tokens == 1000
    assert calls[0]["ok"] and calls[0]["role"] == "awake"


def test_content_only_is_fine():
    ds, _, _ = _ds({"role": "assistant", "content": "就光白饭？"})
    t = _turn(ds)
    assert t.content == "就光白饭？" and t.tool_calls == () and t.reasoning == ""


def test_truncated_tool_arguments_are_an_error():
    ds, _, calls = _ds({"role": "assistant", "content": "",
                        "tool_calls": [{"id": "c", "type": "function",
                                        "function": {"name": "wait", "arguments": '{"minu'}}]}, finish="length")
    with pytest.raises(LLMError):
        _turn(ds)
    assert not calls[0]["ok"] and "截断" in calls[0]["error"]


def test_empty_turn_is_an_error():
    ds, _, _ = _ds({"role": "assistant", "content": "  "})
    with pytest.raises(LLMError):
        _turn(ds)


def test_a_quiet_turn_is_a_turn_only_when_asked_and_thought_through():
    """quiet（醒着时）：想过了、正文空着、什么都没调是安静的一轮；连思考都没有、想到一半被截断的照旧算没想成。"""
    def quiet(message, finish=None):
        ds, _, _ = _ds(message, finish=finish)
        return ds.turn("awake", "deepseek-flash", "我是它。", HISTORY, TOOLS, effort="low", max_tokens=4000, quiet=True)

    t = quiet({"role": "assistant", "content": "", "reasoning_content": "看着就好。"})
    assert (t.content, t.reasoning, t.tool_calls) == ("", "看着就好。", ())
    for message, finish in [({"role": "assistant", "content": ""}, None),
                            ({"role": "assistant", "content": "", "reasoning_content": "看着"}, "length")]:
        with pytest.raises(LLMError):
            quiet(message, finish)


def test_http_error_is_recorded():
    ds, _, calls = _ds(status=500)
    with pytest.raises(LLMError):
        _turn(ds)
    assert calls[0]["ok"] is False and "io" in calls[0]


def test_cost_counts_cache_hits_offpeak():
    ds, _, calls = _ds({"role": "assistant", "content": "嗯。"})
    _turn(ds)
    p = config.DEEPSEEK_PRICES_PEAK["deepseek-flash"]
    expected = (900 * p["hit"] + 100 * p["miss"] + 50 * p["out"]) / 1e6 * config.DEEPSEEK_OFFPEAK_FACTOR
    assert calls[0]["cost"] == pytest.approx(expected)
    assert calls[0]["cache_hit_tokens"] == 900
