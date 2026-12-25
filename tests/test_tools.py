import logging

import pytest

from dfy.tools import Tool, Toolbox

REST_PARAMS = {
    "type": "object",
    "properties": {"minutes": {"type": "integer"}, "deep": {"type": "boolean"}},
    "required": ["minutes"],
}
NO_PARAMS = {"type": "object", "properties": {}}


def _rest(hands, args):
    hands.append(("rest", args))
    return f"歇够了 {args['minutes']} 分钟"


def _boom(hands, args):
    raise RuntimeError("插件没回话")


def _box():
    return Toolbox([
        Tool("rest", "我能歇一会儿。", REST_PARAMS, "歇着", run=_rest),
        Tool("look_at_phone", "我能看手机。", NO_PARAMS, "看手机", run=lambda h, a: "没有新消息"),
        Tool("done", "我能结束整理。", NO_PARAMS, "整理", when="night", run=lambda h, a: "整理完了"),
        Tool("recall", "我能翻以前的事。", NO_PARAMS, "翻以前的事", when="any",
             run=lambda h, a: "翻到了"),
        Tool("broken", "我能出错。", NO_PARAMS, "出错", run=_boom),
    ])


def test_call_runs_tool_with_parsed_args():
    hands = []
    assert _box().call(hands, "rest", '{"minutes": 30}', night=False) == "歇够了 30 分钟"
    assert hands == [("rest", {"minutes": 30})]


@pytest.mark.parametrize("raw", ["", None, "  "])
def test_empty_args_mean_no_params(raw):
    assert _box().call([], "look_at_phone", raw, night=False) == "没有新消息"


@pytest.mark.parametrize("raw, words", [
    ('{"minutes": 30', "JSON"),
    ("[30]", "对象"),
    ('"30"', "对象"),
    ("{}", "少了参数：minutes"),
    ('{"minutes": "半小时"}', "类型不对"),
    ('{"minutes": true}', "类型不对"),
    ('{"minutes": 30, "why": "累"}', "没有这些参数：why"),
])
def test_bad_args_explained_not_raised(raw, words):
    hands = []
    out = _box().call(hands, "rest", raw, night=False)
    assert words in out and "没做" in out
    assert hands == []


def test_unknown_tool():
    assert "fly" in _box().call([], "fly", "{}", night=False)


def test_night_tool_refused_while_awake():
    assert "只在大睡那次整理时做" in _box().call([], "done", "", night=False)
    assert _box().call([], "done", "", night=True) == "整理完了"


def test_awake_tool_refused_at_night():
    hands = []
    assert "整理完再做" in _box().call(hands, "rest", '{"minutes": 5}', night=True)
    assert hands == []


def test_any_tool_works_both_ways():
    box = _box()
    assert box.call([], "recall", "", night=False) == "翻到了"
    assert box.call([], "recall", "", night=True) == "翻到了"


def test_run_error_is_logged_and_told(caplog):
    with caplog.at_level(logging.WARNING, logger="dfy.tools"):
        out = _box().call([], "broken", "", night=False)
    assert "没做成" in out and "插件没回话" in out
    assert any("broken" in r.getMessage() for r in caplog.records)


def test_schemas_stable_and_in_order():
    box = _box()
    first = box.schemas()
    assert first == box.schemas() == _box().schemas()
    assert [s["function"]["name"] for s in first] == [
        "rest", "look_at_phone", "done", "recall", "broken"]
    assert first[0] == {"type": "function", "function": {
        "name": "rest", "description": "我能歇一会儿。", "parameters": REST_PARAMS}}


def test_labels():
    box = _box()
    assert box.label("look_at_phone") == "看手机"
    assert box.label("bili_search") == "bili_search"


@pytest.mark.parametrize("name", ["", "看手机", "look at", "a.b", "x" * 129])
def test_bad_name_rejected(name):
    with pytest.raises(ValueError):
        Tool(name, "我能……", NO_PARAMS, "x", run=lambda h, a: "")


def test_bad_definition_rejected():
    with pytest.raises(ValueError):
        Tool("x", "我能……", NO_PARAMS, "x", when="noon", run=lambda h, a: "")
    with pytest.raises(ValueError):
        Tool("x", "我能……", {"type": "string"}, "x", run=lambda h, a: "")
    with pytest.raises(ValueError):
        Tool("x", "我能……", NO_PARAMS, "x")


def test_duplicate_names_rejected():
    t = Tool("rest", "我能歇。", REST_PARAMS, "歇着", run=_rest)
    with pytest.raises(ValueError):
        Toolbox([t, t])


def test_refusal_checks_without_running():
    """先问做不做得了（身体记活动之前问，审查 B10）：说明和 call 拒绝时一样，做得了为 None，不执行。"""
    box, hands = _box(), []
    assert box.refusal("rest", '{"minutes": 30}', night=False) is None
    assert box.refusal("rest", '{"minutes": "半小时"}', night=False) == box.call(hands, "rest", '{"minutes": "半小时"}',
                                                                                 night=False)
    assert "fly" in box.refusal("fly", "{}", night=False)
    assert "只在大睡那次整理时做" in box.refusal("done", "", night=False)
    assert hands == []


def test_only_numbered_params_accept_strings():
    """编号参数写成 "#12" / "12" 也认；分钟数之类照 schema 严格查，不悄悄把字符串当数。"""
    got = []
    box = Toolbox([
        Tool("react", "我能回应。", {"type": "object", "properties": {"seq": {"type": "integer"}}}, "和他聊",
             run=lambda h, a: got.append(a) or "好", numbered=frozenset({"seq"})),
        Tool("rest", "我能歇一会儿。", REST_PARAMS, "歇着", run=_rest),
    ])
    assert box.call([], "react", '{"seq": "#12"}', night=False) == "好" and got == [{"seq": 12}]
    assert "类型不对" in box.call([], "rest", '{"minutes": "30"}', night=False)
    with pytest.raises(ValueError):
        Tool("bad", "我能。", REST_PARAMS, "", run=_rest, numbered=frozenset({"deep"}))
