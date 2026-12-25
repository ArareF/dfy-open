"""Claude 请求里的服务端换模型重跑（fallbacks）：支持的模型带上，Haiku 5.5 这类没有的不带（带了白占一个 beta 头）。"""

import json

import httpx
import pytest

from dfy import config
from dfy.llm import Claude, LLMError


def _claude(seen: list):
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.headers, json.loads(request.content)))
        return httpx.Response(200, json={"content": [{"type": "text", "text": "看到了"}], "stop_reason": "end_turn",
                                         "usage": {"input_tokens": 10, "output_tokens": 2}})
    return Claude("test-key", lambda record: None, transport=httpx.MockTransport(handle))


def _ask(model: str) -> tuple:
    seen: list = []
    assert _claude(seen).describe("look", model, "系统", [{"type": "text", "text": "看"}],
                                  effort="low", max_tokens=100) == "看到了"
    [(headers, body)] = seen
    return headers, body


def test_models_with_server_side_fallback_ask_for_it():
    headers, body = _ask(config.LOOK_CLAUDE_MODEL)
    assert body["fallbacks"] == "default" and headers["anthropic-beta"] == config.CLAUDE_FALLBACK_BETA


def test_a_refusal_mentions_the_retry_only_where_there_is_one():
    """拒答的报错：有服务端换模型重跑的说"换模型重跑也没成"，Haiku 这类没有的只说拒答了。"""
    def refusing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"content": [], "stop_reason": "refusal",
                                         "usage": {"input_tokens": 10, "output_tokens": 0}})

    claude = Claude("test-key", lambda record: None, transport=httpx.MockTransport(refusing))
    for model, said in ((config.LOOK_CLAUDE_MODEL, "Claude 拒答了（换模型重跑也没成）"),
                        ("claude-haiku-5-5", "Claude 拒答了")):
        with pytest.raises(LLMError) as e:
            claude.describe("look", model, "系统", [{"type": "text", "text": "看"}], effort="low", max_tokens=100)
        assert str(e.value) == said


def test_haiku_has_no_server_side_fallback_so_it_is_not_asked_for():
    assert "claude-haiku-5-5" in config.CLAUDE_NO_FALLBACK_MODELS
    headers, body = _ask("claude-haiku-5-5")
    assert "fallbacks" not in body and "anthropic-beta" not in headers
    assert body["model"] == "claude-haiku-5-5"
