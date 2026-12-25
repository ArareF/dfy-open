"""DeepSeek 内容审核（HTTP 400 Content Exists Risk）自动剥离脱困测试。

覆盖：
1. session.apply_session 的 ev.FORGET indices 仅遮蔽 user/tool（去图、保 tool_call_id）、不动 assistant 且旧视图不可变
2. 单条触发审核的 stimulus 自动遮蔽并重试成功，不丢当前会话，且回放零分叉
3. 触发审核的 tool_result 自动遮蔽并保留 tool_call_id 配对，且回放零分叉
4. 线上积压多条失败 stimulus 场景：批量遮蔽未响应积压但保留最新一条用户消息，一次重试即恢复回复
5. 历史旧消息或 assistant 自身触发审核时：遮蔽未响应消息仍 400 则安全切段（SESSION_END why=content_risk）保活，且回放零分叉
6. 兜底保护：若全新会话（无任何 assistant 历史）自身即被拦，不陷入无限切段死循环
"""

import json
from datetime import timedelta

import httpx

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core.life import Core
from dfy.events import Event, EventLog
from dfy.inbox import Inbox
from dfy.llm import DeepSeek, Jev
from dfy.perception import JevPerceiver
from dfy.recorder import Recorder
from dfy.replay import replay
from dfy.session import BLOCKED_CONTENT, apply_session
from dfy.simworld import FakeClient, FakeWorld, echoes, fake_completion, local

from .conftest import DAY, seed_client
from .test_camera import give
from .test_core_loop import IDLE, QUIET, Script
from .test_eyes import BOTH, ref, scene
from .test_pet import HERE, PC, Body, _close_logs, at  # noqa: F401

RISK_WORD = "触发审核的词"


def _risk_response() -> httpx.Response:
    return httpx.Response(
        400,
        json={
            "error": {
                "message": "Content Exists Risk (request_id: test-risk-id)",
                "type": "invalid_request_error",
                "param": None,
                "code": "invalid_request_error",
            }
        },
    )


def _body_has_risk(body: dict, needle: str = RISK_WORD) -> bool:
    return needle in json.dumps(body.get("messages", ()), ensure_ascii=False)


class RiskScript(Script):
    """请求体里含指定风险词时返回 DeepSeek 400 Content Exists Risk，其余照脚本回。"""

    def __init__(self, turns, *, risk_fn=None):
        super().__init__(turns)
        self.risk_fn = risk_fn or _body_has_risk

    def __call__(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        if self.risk_fn(body):
            return _risk_response()
        content, calls = self.turns.pop(0) if self.turns else IDLE
        tool_calls = []
        for name, args in calls:
            self.n += 1
            tool_calls.append({
                "id": f"c{self.n}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            })
        msg = {"role": "assistant", "content": content, "reasoning_content": "嗯。"}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        return fake_completion(
            msg,
            {"prompt_tokens": 100, "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 100, "completion_tokens": 10},
        )


def test_session_forget_indices_masks_user_and_tool_only():
    """ev.FORGET 带 indices：只把指定下标的 user/tool 换成 BLOCKED_CONTENT 并去图，保留 tool_call_id，不动 assistant，旧视图不可变。"""
    t = at("10:00")
    call = {"id": "c1", "type": "function", "function": {"name": "web_fetch", "arguments": "{}"}}
    v = apply_session(None, Event(1, t, None, ev.SESSION_START, True, {"system": "sys"}))
    v = apply_session(v, Event(2, t, None, ev.STIMULUS, True, {"text": RISK_WORD, "images": [{"file": "a.jpg", "type": "image/jpeg"}]}))
    v = apply_session(v, Event(3, t, None, ev.TURN, True, {"content": "我去看看", "reasoning": "想一下", "tool_calls": [call]}))
    v = apply_session(v, Event(4, t, None, ev.TOOL_RESULT, True, {
        "call_id": "c1", "name": "web_fetch", "content": RISK_WORD,
        "images": [{"file": "b.jpg", "type": "image/jpeg"}],
    }))
    v = apply_session(v, Event(5, t, None, ev.STIMULUS, True, {"text": "正常消息"}))

    before = v
    v2 = apply_session(v, Event(6, t, None, ev.FORGET, True, {"indices": [0, 1, 2], "why": "content_risk"}))

    # 旧视图保持不变
    assert before.messages[0]["content"] == RISK_WORD and "images" in before.messages[0]
    assert before.messages[2]["content"] == RISK_WORD and "images" in before.messages[2]
    # user 被遮蔽且去图
    assert v2.messages[0] == {"role": "user", "content": BLOCKED_CONTENT}
    # assistant 绝不被改写
    assert v2.messages[1] == before.messages[1]
    # tool 被遮蔽且去图，但保留 tool_call_id
    assert v2.messages[2] == {"role": "tool", "tool_call_id": "c1", "content": BLOCKED_CONTENT}
    # 未点名的消息不动
    assert v2.messages[3] == {"role": "user", "content": "正常消息"}


def test_content_risk_masks_single_offending_stimulus_and_replays(tmp_path):
    """面对面画面/音频里带敏感词撞 400 Content Exists Risk：自动遮蔽该条 stimulus 并当场重试通过，不切段、后续消息正常回复，回放零分叉。"""
    t = at("10:00")
    sigs = HERE + [
        give("09:59", "screen", True, "connect"),
        scene("10:01", main=ref("risk.jpg"), notes=[{"ago": 5, "text": f"视频里说：{RISK_WORD}"}]),
    ]
    msgs = [(t + timedelta(minutes=2), "你还在吗", PC, {"heard": True})]

    clock = SimClock(at("10:00"))
    log = EventLog(":memory:")
    rec = Recorder(log, clock)
    script = RiskScript([BOTH, QUIET, ("还在呢。", [])])
    jev = FakeWorld(clock).transport()
    mock = httpx.MockTransport(lambda r: jev.handle_request(r) if str(r.url) == config.JEV_URL else script(r))
    inbox = Inbox()
    signals = sigs
    from dfy.devices import Signals
    from .test_pet import FakePet
    sig_box = Signals(inbox.wake)
    for s in signals:
        sig_box.deliver(s)
    pet = FakePet(sig_box, clock)
    for when, text, dev, extra in msgs:
        inbox.deliver(when, text, device=dev, **extra)

    core = Core(
        rec, DeepSeek("k", clock, rec.model_call, mock),
        perceiver=JevPerceiver(Jev("k", rec.model_call, mock)),
        inbox=inbox, persona=lambda: "我是它。", pet=pet, signals=sig_box, images_dir=tmp_path,
    )
    core.boot()
    core.run_until(at("10:04"))

    events = list(log.all())
    forgets = [e for e in events if e.kind == ev.FORGET and e.payload.get("why") == "content_risk"]
    assert len(forgets) == 1
    assert len([e for e in events if e.kind == ev.SESSION_START]) == 1  # 未切段
    assert any(e.kind == ev.TURN and e.payload.get("content") == "还在呢。" for e in events)
    assert not any("脑子卡了一下" in e.payload.get("text", "") for e in events if e.kind == ev.STIMULUS)

    r = replay(log, reason="测试单条内容审核自动遮蔽回放", persona=lambda: "我是它。", clock=clock, images_dir=tmp_path)
    log.close()
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_content_risk_masks_offending_tool_result_preserving_call_pairing():
    """工具返回内容触发 400 Content Exists Risk：自动遮蔽该 tool 消息并保留 tool_call_id 配对，重试通过且回放零分叉。"""
    t0 = local(DAY, "09:00")
    log = EventLog(":memory:")
    seed_client(log)
    # 档案里先有一条含风险词的历史消息，recall 搜出来后进 tool_result
    log.append(t0, ev.MESSAGE_IN, {"text": f"之前聊过一个词：{RISK_WORD}", "sender": "他", "arrived_at": t0.isoformat()})

    clock = SimClock(local(DAY, "10:00"))
    rec = Recorder(log, clock)
    script = RiskScript([
        ("", [("recall", {"query": "之前聊过"})]),
        ("刚才翻出来的那条没看成。", []),
    ])
    jev = FakeWorld(clock).transport()
    mock = httpx.MockTransport(lambda r: jev.handle_request(r) if str(r.url) == config.JEV_URL else script(r))
    inbox = Inbox()
    from dfy.devices import Signals
    signals = Signals(inbox.wake)
    core = Core(
        rec, DeepSeek("k", clock, rec.model_call, mock),
        perceiver=JevPerceiver(Jev("k", rec.model_call, mock)),
        inbox=inbox, persona=lambda: "我是它。",
        pet=FakeClient(echoes(signals, clock)), signals=signals,
    )
    core.boot()
    core.run_until(local(DAY, "10:05"))

    events = list(log.all())
    forgets = [e for e in events if e.kind == ev.FORGET and e.payload.get("why") == "content_risk"]
    assert len(forgets) == 1
    assert any(e.kind == ev.TURN and e.payload.get("content") == "刚才翻出来的那条没看成。" for e in events)
    # 确认重发给模型的消息里保留了合法的 tool role 与 tool_call_id
    ok_bodies = [b for b in script.bodies if not _body_has_risk(b)]
    tool_msgs = [m for m in ok_bodies[-1]["messages"] if m.get("role") == "tool"]
    assert len(tool_msgs) == 1 and tool_msgs[0]["content"] == BLOCKED_CONTENT and tool_msgs[0]["tool_call_id"]

    r = replay(log, reason="测试工具结果触发审核遮蔽回放", persona=lambda: "我是它。", clock=clock)
    log.close()
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_content_risk_backlog_batch_masks_old_failed_stimuli_preserving_latest_user_message():
    """复现线上积压场景：上一轮 assistant 之后积压了多条失败 stimulus（含敏感词），重启后新来一条用户消息，
    应整批遮蔽积压但保留最新这条用户消息，1 次重试即恢复并对新消息作出回复。"""
    t0 = local(DAY, "10:00")
    log = EventLog(":memory:")
    seed_client(log)
    # 预先写入一段历史会话：1 轮正常对话 + 6 条未响应积压（第 1 条带风险词）
    log.append(t0, ev.BOOT, {"body": config.CORE_BODY, "version": "test"})
    log.append(t0, ev.SESSION_START, {"kind": config.CORE_BODY, "system": "系统提示"})
    log.append(t0, ev.STIMULUS, {"text": "[10:00:00] 醒了。"})
    log.append(t0 + timedelta(seconds=5), ev.TURN, {"content": "早呀。", "reasoning": "嗯。", "tool_calls": []})
    for k in range(config.CONTENT_RISK_SINGLE_LIMIT + 3):
        txt = f"[10:0{k}:00] 画面转写：{RISK_WORD}" if k == 0 else f"[10:0{k}:00] 脑子卡了一下"
        log.append(t0 + timedelta(minutes=k + 1), ev.STIMULUS, {"text": txt})

    clock = SimClock(t0 + timedelta(minutes=10))
    rec = Recorder(log, clock)
    inbox = Inbox()
    from dfy.devices import Signals
    signals = Signals(inbox.wake)
    inbox.deliver(t0 + timedelta(minutes=10, seconds=5), "还活着吗", device="书房电脑", heard=True)

    script = RiskScript([QUIET, ("活着呢，刚缓过来。", [])])
    jev = FakeWorld(clock).transport()
    mock = httpx.MockTransport(lambda r: jev.handle_request(r) if str(r.url) == config.JEV_URL else script(r))
    core = Core(
        rec, DeepSeek("k", clock, rec.model_call, mock),
        perceiver=JevPerceiver(Jev("k", rec.model_call, mock)),
        inbox=inbox, persona=lambda: "我是它。",
        pet=FakeClient(echoes(signals, clock)), signals=signals,
    )
    core.boot()
    core.run_until(t0 + timedelta(minutes=12))

    events = list(log.all())
    forgets = [e for e in events if e.kind == ev.FORGET and e.payload.get("why") == "content_risk"]
    assert len(forgets) == 1
    assert len(forgets[0].payload["indices"]) == config.CONTENT_RISK_SINGLE_LIMIT + 3
    # 重启后的第一轮（10:10）整批遮蔽积压并保留重启状态；5 秒后用户消息「还活着吗」正常进上下文并回复
    ok_bodies = [b for b in script.bodies if not _body_has_risk(b)]
    assert len(ok_bodies) >= 2
    boot_json = json.dumps(ok_bodies[0]["messages"], ensure_ascii=False)
    reply_json = json.dumps(ok_bodies[1]["messages"], ensure_ascii=False)
    assert "早呀。" in boot_json and RISK_WORD not in boot_json
    assert "还活着吗" in reply_json and RISK_WORD not in reply_json
    assert any(e.kind == ev.TURN and e.payload.get("content") == "活着呢，刚缓过来。" for e in events)
    assert len([e for e in events if e.kind == ev.SESSION_START]) == 1  # 未切段，保留整段上下文
    log.close()


def test_content_risk_falls_back_to_new_session_when_older_history_poisoned():
    """若上一段已通过的历史消息（例如 assistant 自身发言）在新一轮触发 Content Exists Risk：
    遮蔽未响应消息仍 400 后自动切段（SESSION_END why=content_risk + 新 SESSION_START），下一轮恢复正常且回放零分叉。"""
    clock = SimClock(local(DAY, "10:00"))
    log = EventLog(":memory:")
    rec = Recorder(log, clock)
    seed_client(log)

    # 第一轮 assistant 自己说出了之后会被输入审核拦住的词；第二轮起输入里含该词就 400
    def risk_in_history(body):
        msgs = body.get("messages", ())
        return any(m.get("role") == "assistant" and RISK_WORD in str(m.get("content", "")) for m in msgs)

    script = RiskScript([
        (f"我刚才提到了{RISK_WORD}", []),
        ("切到新一段了，没事。", []),
    ], risk_fn=risk_in_history)
    jev = FakeWorld(clock).transport()
    mock = httpx.MockTransport(lambda r: jev.handle_request(r) if str(r.url) == config.JEV_URL else script(r))
    inbox = Inbox()
    from dfy.devices import Signals
    signals = Signals(inbox.wake)
    inbox.deliver(local(DAY, "10:02"), "继续聊", device="书房电脑", heard=True)

    core = Core(
        rec, DeepSeek("k", clock, rec.model_call, mock),
        perceiver=JevPerceiver(Jev("k", rec.model_call, mock)),
        inbox=inbox, persona=lambda: "我是它。",
        pet=FakeClient(echoes(signals, clock)), signals=signals,
    )
    core.boot()
    core.run_until(local(DAY, "10:05"))

    events = list(log.all())
    ends = [e for e in events if e.kind == ev.SESSION_END and e.payload.get("why") == "content_risk"]
    assert len(ends) == 1
    assert len([e for e in events if e.kind == ev.SESSION_START]) == 2
    assert any(e.kind == ev.TURN and e.payload.get("content") == "切到新一段了，没事。" for e in events)

    r = replay(log, reason="测试历史消息触发审核切段回放", persona=lambda: "我是它。", clock=clock)
    log.close()
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_content_risk_does_not_infinite_loop_if_system_prompt_itself_blocked():
    """若连系统提示词本身都被拦（全新空会话无任何 assistant 历史就 400），不能陷入无限切段死循环。"""
    clock = SimClock(local(DAY, "10:00"))
    log = EventLog(":memory:")
    rec = Recorder(log, clock)
    seed_client(log)

    script = RiskScript([], risk_fn=lambda _body: True)
    jev = FakeWorld(clock).transport()
    mock = httpx.MockTransport(lambda r: jev.handle_request(r) if str(r.url) == config.JEV_URL else script(r))
    inbox = Inbox()
    from dfy.devices import Signals
    signals = Signals(inbox.wake)

    core = Core(
        rec, DeepSeek("k", clock, rec.model_call, mock),
        perceiver=JevPerceiver(Jev("k", rec.model_call, mock)),
        inbox=inbox, persona=lambda: "我是它。",
        pet=FakeClient(echoes(signals, clock)), signals=signals,
    )
    core.boot()
    core.run_until(local(DAY, "10:02"))

    events = list(log.all())
    # 只开了 1 段初始会话，绝不无限 SESSION_END / SESSION_START
    assert len([e for e in events if e.kind == ev.SESSION_START]) == 1
    assert len([e for e in events if e.kind == ev.SESSION_END]) == 0
    assert len(script.bodies) <= 6
    log.close()
