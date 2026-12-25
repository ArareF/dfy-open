"""会话视图：事件表折叠成 API 格式的 messages。"""

from datetime import datetime, timedelta

from dfy import events as ev
from dfy.events import EventLog
from dfy.session import FORGOTTEN, apply_session, dangling
from dfy.state import State, apply, fold

T0 = datetime.fromisoformat("2026-10-25T09:00:00+09:00")


def _call(call_id: str, name: str = "look_at_phone", args: str = "{}") -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}}


def _log(*items: tuple[str, dict]) -> list[ev.Event]:
    log = EventLog(":memory:")
    return [log.append(T0 + timedelta(seconds=i), kind, payload) for i, (kind, payload) in enumerate(items)]


START = (ev.SESSION_START, {"kind": "awake", "system": "人格 + 世界说明", "persona_version": 3})
DAY = [
    START,
    (ev.STIMULUS, {"text": "[09:00] 醒了。"}),
    (ev.TURN, {"content": "", "reasoning": "先看看手机。", "tool_calls": [_call("c1")], "effort": "low",
               "prompt_tokens": 1200}),
    (ev.TOOL_RESULT, {"call_id": "c1", "name": "look_at_phone", "content": "#12 08:50 他：早"}),
    (ev.TURN, {"content": "早呀", "reasoning": "他在。", "tool_calls": [], "effort": "low", "prompt_tokens": 1500}),
]


def test_folds_in_order():
    s = fold(_log(*DAY))
    v = s.session
    assert v.system == "人格 + 世界说明"
    assert [m["role"] for m in v.messages] == ["user", "assistant", "tool", "assistant"]
    assert v.messages[0] == {"role": "user", "content": "[09:00] 醒了。"}
    assert v.messages[1]["tool_calls"] == [_call("c1")]
    assert v.messages[2] == {"role": "tool", "tool_call_id": "c1", "content": "#12 08:50 他：早"}
    assert "tool_calls" not in v.messages[3]  # 没调工具就不带这个键
    assert v.calls == {"c1": 2}
    assert s.ctx_tokens == 1500


def test_keeps_reasoning_content_verbatim():
    reasoning = "Let me check.\n\n  换行和空格都留着  "
    s = fold(_log(START, (ev.TURN, {"content": "嗯", "reasoning": reasoning, "tool_calls": [], "effort": "low"})))
    assert s.session.messages[0]["reasoning_content"] == reasoning


def test_forget_rewrites_only_named_results():
    events = _log(
        START,
        (ev.TURN, {"content": "", "reasoning": "", "tool_calls": [_call("a"), _call("b")], "effort": "low"}),
        (ev.TOOL_RESULT, {"call_id": "a", "name": "look_at_phone", "content": "A 的结果"}),
        (ev.TOOL_RESULT, {"call_id": "b", "name": "look_at_phone", "content": "B 的结果"}),
        (ev.FORGET, {"call_ids": ["a"]}),
    )
    before = fold(events[:-1]).session
    after = fold(events).session
    assert after.messages[1]["content"] == FORGOTTEN
    assert after.messages[2]["content"] == "B 的结果"
    assert after.messages[0] == before.messages[0]
    # 旧视图不受影响
    assert before.messages[1]["content"] == "A 的结果"


def test_session_end_clears():
    s = fold(_log(*DAY, (ev.SESSION_END, {"why": "done"})))
    assert s.session is None
    # 会话外的刺激不折
    assert fold(_log((ev.STIMULUS, {"text": "没开会话"}))).session is None


def test_apply_one_by_one_matches_fold():
    events = _log(*DAY, (ev.FORGET, {"call_ids": ["c1"]}), (ev.STIMULUS, {"text": "[10:00] 手机震了。"}))
    s, views = State(), []
    for e in events:
        s = apply(s, e)
        views.append(s.session)
    assert s == fold(events)
    # 每一步的视图都和只折到那一步的一致：后面的事件没改动前面的视图
    for i, v in enumerate(views):
        assert v == fold(events[:i + 1]).session


def test_payload_changes_do_not_leak_into_view():
    events = _log(*DAY[:3])
    v = fold(events).session
    events[2].payload["tool_calls"][0]["function"]["name"] = "改掉了"
    assert v.messages[1]["tool_calls"][0]["function"]["name"] == "look_at_phone"


def test_dangling_finds_calls_without_results():
    events = _log(
        START,
        (ev.TURN, {"content": "", "reasoning": "", "tool_calls": [_call("x"), _call("y", "wait")], "effort": "low"}),
        (ev.TOOL_RESULT, {"call_id": "x", "name": "look_at_phone", "content": "没有新消息"}),
    )
    v = fold(events).session
    assert dangling(v) == [_call("y", "wait")]
    assert dangling(fold(_log(*DAY)).session) == []
    assert dangling(fold(_log(START)).session) == []


def test_new_session_start_drops_previous():
    events = _log(*DAY, (ev.SESSION_START, {"kind": "awake", "system": "第二天", "persona_version": 4}))
    s = fold(events)
    assert s.session.seq == events[-1].seq
    assert s.session.system == "第二天"
    assert s.session.messages == ()
    assert s.session.calls == {}
    assert s.ctx_tokens == 0


def test_other_events_leave_view_alone():
    events = _log(*DAY)
    v = fold(events).session
    extra = _log((ev.MESSAGE_IN, {"text": "在吗", "sender": "他"}))[0]
    assert apply_session(v, extra) is v


def test_session_kinds_are_inner():
    for kind in (ev.SESSION_START, ev.STIMULUS, ev.TURN, ev.TOOL_RESULT, ev.FORGET, ev.SENSE, ev.NOTE):
        assert kind in ev.INNER_KINDS
    for kind in (ev.SESSION_END, ev.MIGRATE):
        assert kind not in ev.INNER_KINDS


def test_views_share_one_list_and_branches_stay_apart():
    """接一条不整份复制：前后几版共用一份，各自只看自己那段；在旧的一版上接（分了叉，比如回滚过）互不影响。"""
    events = _log(*DAY)
    views = []
    v = None
    for e in events:
        v = apply_session(v, e)
        views.append(v)
    assert views[-1]._shared is views[1]._shared  # 一路接下来没复制过
    old = views[2]  # 只到第一轮
    other = apply_session(old, _log((ev.STIMULUS, {"text": "另一条路"}))[0])
    assert [m["role"] for m in other.messages] == ["user", "assistant", "user"]
    assert views[-1] == fold(events).session and old == fold(events[:3]).session  # 两边都没被对方改动
    assert other.calls == {} and views[-1].calls == {"c1": 2}


def test_same_call_id_twice_keeps_each_version_right():
    """同一个调用编号来了两次（接口没给编号、身体补的 call_0 每轮都一样）：每一版都看到自己那时的最后一次。"""
    events = _log(
        START,
        (ev.TURN, {"content": "", "reasoning": "", "tool_calls": [_call("call_0")], "effort": "low"}),
        (ev.TOOL_RESULT, {"call_id": "call_0", "name": "look_at_phone", "content": "第一次"}),
        (ev.TURN, {"content": "", "reasoning": "", "tool_calls": [_call("call_0")], "effort": "low"}),
        (ev.TOOL_RESULT, {"call_id": "call_0", "name": "look_at_phone", "content": "第二次"}),
    )
    s, views = State(), []
    for e in events:
        s = apply(s, e)
        views.append(s.session)
    assert views[2].calls == {"call_0": 1} and views[3].calls == {"call_0": 1} and views[4].calls == {"call_0": 3}
    assert dangling(views[3]) == []  # 照原来的口径：编号见过结果就不算悬空
    for i, v in enumerate(views):
        assert v == fold(events[:i + 1]).session
