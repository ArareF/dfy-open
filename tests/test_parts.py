import json
import sqlite3
from datetime import timedelta

import httpx
import pytest

from dfy import config
from dfy import events as ev
from dfy.events import EventLog
from dfy.llm import DeepSeek, Jev, LLMError, is_peak, parse_json
from dfy.perception import DeepSeekPerceiver, FallbackPerceiver, JevPerceiver, Question
from dfy.simworld import fake_completion, local

from .conftest import DAY

MOOD = Question("choice", "语气如何？", {"plain": "平常", "low": "低落", "joking": "开玩笑"})
CRISIS = Question("noul", "他是不是在说想伤害自己？", {"true": "可能是危机", "false": "不是危机"})  # 随便一道是非题

NOW = local(DAY, "10:00")


# ---- 事件表 ----

def test_event_log_is_append_only(tmp_path):
    log = EventLog(tmp_path / "e.db")
    log.append(NOW, ev.MESSAGE_IN, {"text": "hi"})
    with pytest.raises(sqlite3.IntegrityError):
        log._db.execute("UPDATE events SET payload = '{}'")
    with pytest.raises(sqlite3.IntegrityError):
        log._db.execute("DELETE FROM events")
    with pytest.raises(ValueError):
        log.append(NOW - timedelta(seconds=1), ev.MESSAGE_IN, {"text": "时间倒流"})
    log.close()
    reopened = EventLog(tmp_path / "e.db")
    [e] = list(reopened.all())
    assert e.payload == {"text": "hi"} and e.ts == NOW and not e.inner
    reopened.close()


def test_inner_records_are_marked():
    log = EventLog(":memory:")
    assert log.append(NOW, ev.DECISION, {"reason": "x"}).inner
    assert not log.append(NOW, ev.MODEL_CALL, {"cost": 0}).inner


def test_peak_hours():
    monday = local(DAY, "00:00", days=2)
    assert is_peak(monday.replace(hour=11))  # 东京 11:00 = UTC 02:00
    assert not is_peak(monday.replace(hour=14))  # 东京 14:00 = UTC 05:00，两段高峰之间
    assert is_peak(monday.replace(hour=15))  # 东京 15:00 = UTC 06:00
    assert not is_peak(local(DAY, "11:00"))  # 周六全天低峰


# ---- 感知 ----

def _jev_with(handler):
    calls = []
    return Jev("k", calls.append, httpx.MockTransport(handler)), calls


def test_jev_request_format_and_answers():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"model": "typesafe/jev-1.14-20261014", "answers": {
            "mood": {"type": "choice", "choice": "low", "confidence": 0.6,
                     "probabilities": {"plain": 0.3, "low": 0.6, "joking": 0.1}},
            "crisis": {"type": "noul", "noul": 0.02},
        }, "usage": {"input_tokens": 1000, "output_tokens": 0, "cost": 0.00005}})

    jev, calls = _jev_with(handler)
    answers = JevPerceiver(jev).ask({"预览": "x"}, {"mood": MOOD, "crisis": CRISIS})
    assert seen["url"] == config.JEV_URL and seen["auth"] == "Bearer k"
    assert seen["body"]["model"] == "typesafe/jev-1.14"
    assert seen["body"]["questions"]["mood"]["type"] == "choice"
    assert set(seen["body"]["questions"]["mood"]["criteria"]) == {"plain", "low", "joking"}
    assert seen["body"]["questions"]["crisis"]["criteria"].keys() == {"true", "false"}
    assert answers["mood"].value == "low" and not answers["mood"].sure  # 0.6 < 0.7
    assert answers["crisis"].value is False and answers["crisis"].confidence == pytest.approx(0.98)
    assert calls[0]["ok"] and calls[0]["cost"] == 0.00005
    assert calls[0]["model"] == "typesafe/jev-1.14" and calls[0]["served_model"] == "typesafe/jev-1.14-20261014"


def test_jev_unknown_option_is_an_error():
    jev, calls = _jev_with(lambda r: httpx.Response(200, json={"model": "m", "usage": {"input_tokens": 1,
                           "output_tokens": 0}, "answers": {"mood": {"type": "choice", "choice": "撒娇"}}}))
    with pytest.raises(LLMError):
        JevPerceiver(jev).ask({}, {"mood": MOOD})


def test_fallback_switches_to_deepseek_json():
    jev, jev_calls = _jev_with(lambda r: httpx.Response(529, json={"error": {"code": 529, "message": "overloaded"}}))
    ds_bodies = []

    def ds_handler(request):
        body_ = json.loads(request.content)
        ds_bodies.append(body_)
        content = json.dumps({"crisis": {"p": 0.9}})
        return fake_completion({"role": "assistant", "content": content}, {"prompt_tokens": 10, "completion_tokens": 5})

    ds_calls, switches = [], []
    ds = DeepSeek("k", type("C", (), {"now": lambda self: NOW})(), ds_calls.append, httpx.MockTransport(ds_handler))
    p = FallbackPerceiver(JevPerceiver(jev), DeepSeekPerceiver(ds), lambda *a: switches.append(a))
    q = {"crisis": Question("noul", "危机？", {"true": "是", "false": "否"})}
    answers = p.ask({"x": 1}, q)
    assert answers["crisis"].value is True and p.last_used == "deepseek"
    assert switches[0][:2] == ("jev", "deepseek")
    assert not jev_calls[0]["ok"] and ds_calls[0]["ok"]
    assert ds_bodies[0]["response_format"] == {"type": "json_object"}
    assert ds_bodies[0]["thinking"] == {"type": "enabled"}
    assert ds_bodies[0]["reasoning_effort"] == config.MIN_REASONING_EFFORT
    assert "json" in ds_bodies[0]["messages"][0]["content"]  # DeepSeek JSON 模式要求提示词里出现 json


def test_parse_json_tolerates_fullwidth_structure_but_keeps_text():
    raw = '{"wishes": ["我想发呆，再想想"]， "action"： "idle", "reason": "引号\\"里，也不动"}'
    data = parse_json(raw)
    assert data == {"wishes": ["我想发呆，再想想"], "action": "idle", "reason": "引号\"里，也不动"}
    with pytest.raises(LLMError):
        parse_json('{"a": 1')
