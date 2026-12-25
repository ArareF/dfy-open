"""帮手：子代理 ask_helper、当月额度、看图换 Sonnet、切到别家。"""

import base64
import json
from datetime import timedelta

import httpx
import pytest

from dfy import config, helper
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core import feel as feelmod
from dfy.events import EventLog
from dfy.helper import Helper
from dfy.llm import Claude, LLMError, OpenAICompat, ToolAnswer, _claude_usage
from dfy.look import Eyes
from dfy.recorder import Recorder
from dfy.replay import replay
from dfy.simworld import FakeWorld, local
from dfy.state import State, fold
from dfy.wiring import _assist_from_env, build_awake

from .conftest import DAY

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"cat" * 50).decode()
USAGE = {"input_tokens": 100, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 5000, "output_tokens": 200}
COST = (100 * 4 + 1000 * 5 + 5000 * 0.2 + 200 * 20) / 1e6


class Studio:
    """假工作室：read 给帮手看；write、run 帮手拿不到（它只写计划书，不动手）；messages 也不给。
    put_file 是身体把计划书存进来的那一下，存的东西记在 put 里。"""
    names = ("studio",)

    def __init__(self):
        self.calls = []
        self.put = {}

    def list_tools(self):
        return {"studio": {"ok": True, "tools": [
            {"name": "read", "description": "读文件", "meta": {"dfy": {"level": "read", "label": "读"}},
             "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "text": {"type": "string"}},
                              "required": ["path", "text"]}},
            {"name": "write", "description": "写文件", "meta": {"dfy": {"level": "read", "label": "写"}},
             "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}},
            {"name": "run", "description": "跑命令", "meta": {"dfy": {"level": "write", "label": "跑"}},
             "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}}},
            {"name": "messages", "description": "留言", "input_schema": {"type": "object", "properties": {}},
             "meta": {"dfy": {"level": "read", "label": "留言", "part_of": "留言"}}},
        ]}}

    def call(self, plugin, tool, args):
        self.calls.append((plugin, tool, args))
        if tool == "messages":
            return {"is_error": False, "structured": {"messages": []}, "text": ""}
        if tool == "put_file":
            self.put[args["path"]] = base64.b64decode(args["data"]).decode()
            return {"is_error": False, "structured": None, "text": "放好了"}
        return {"is_error": False, "structured": None, "text": "写好了", "images": [{"data": PNG, "mime": "image/png"}]}


def anthropic(script):
    """假的 Claude：按 script 一条条回，记下请求。"""
    seen = []

    def handle(request):
        body = json.loads(request.content)
        seen.append(json.loads(json.dumps(body)))
        reply = script[min(len(seen) - 1, len(script) - 1)]
        if isinstance(reply, int):
            return httpx.Response(reply, json={"error": {"message": "x"}})
        return httpx.Response(200, json={"id": "m", "type": "message", "role": "assistant", "model": body["model"],
                                         "usage": USAGE} | reply)

    return httpx.MockTransport(handle), seen


WRITES = {"stop_reason": "tool_use", "content": [
    {"type": "thinking", "thinking": "", "signature": "s"},
    {"type": "tool_use", "id": "t1", "name": "read", "input": {"path": "a.py", "text": "x"}}]}
REPORT = {"stop_reason": "end_turn", "content": [{"type": "text", "text": "做好了，在 a.py"}]}


def rig_with(awake_at, script, **kw):
    studio = Studio()
    rig = awake_at("09:00", plugins=studio)
    transport, seen = anthropic(script)
    h = Helper(lambda hook: Claude("k", hook, transport), studio, rig.clock, spawn=lambda f: f(), **kw)
    rig.awake.helper, h.wake = h, rig.inbox.wake
    rig.awake.boot()
    return rig, studio, seen


def ask(rig, task="做个小工具"):
    return rig.awake.toolbox.call(rig.awake, "ask_helper", json.dumps({"task": task}, ensure_ascii=False), night=False)


def ops(rig):
    return [e.payload["op"] for e in rig.events(ev.HELPER)]


def test_claude_usage_prices_the_cache_and_searches():
    assert _claude_usage("claude-opus-5-5", USAGE) == {
        "cost": COST, "input_tokens": 6100, "output_tokens": 200, "cache_hit_tokens": 5000}
    got = _claude_usage("claude-sonnet-5-5", {"input_tokens": 1000, "output_tokens": 100,
                                              "server_tool_use": {"web_search_requests": 2}})
    assert got["cost"] == pytest.approx((1000 * 2 + 100 * 10) / 1e6 + 0.02) and got["searches"] == 2
    # 窥屏读字的 Haiku 5.5（2026-11 的价）：输入 0.10、写缓存 0.125、读缓存 0.01、输出 0.50
    haiku = _claude_usage("claude-haiku-5-5", {"input_tokens": 2000, "cache_creation_input_tokens": 1000,
                                                   "cache_read_input_tokens": 4000, "output_tokens": 300})
    assert haiku == {"cost": pytest.approx((2000 * 0.10 + 1000 * 0.125 + 4000 * 0.01 + 300 * 0.50) / 1e6),
                     "input_tokens": 7000, "output_tokens": 300, "cache_hit_tokens": 4000}


def test_a_task_runs_and_the_report_comes_back(awake_at):
    rig, studio, seen = rig_with(awake_at, [WRITES, REPORT])
    said = ask(rig)
    assert "交给它了" in said
    assert ops(rig) == ["start"]
    rig.awake.aide.sense(rig.clock.now())
    assert ops(rig) == ["start", "step", "step", "done", "told"]
    # 请求：缓存开着，有工作室的工具和搜索抓取，不给 part_of 的；第二轮把整段回复和工具结果（带图）带回去
    first, second = seen
    assert first["cache_control"] == {"type": "ephemeral"} and first["model"] == config.HELPER_MODEL
    names = [t["name"] for t in first["tools"]]
    assert names == ["read", "web_search", "web_fetch"]  # 只给看的：write、run 不在里面
    assert second["messages"][1]["content"][0]["type"] == "thinking"
    result = second["messages"][2]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "t1"
    assert result["content"][0]["text"] == "写好了" and result["content"][1]["type"] == "image"
    assert ("studio", "read", {"path": "a.py", "text": "x"}) in studio.calls
    # 账进了今天的钱和当月额度；报告作为刺激给它，写明不是他说的
    s = rig.awake.state
    assert s.helper_running is None and not s.helper_reports
    assert s.claude_month_spent == pytest.approx(COST * 2) and s.claude_day_spent == pytest.approx(COST * 2)
    assert s.spent_today >= COST * 2
    stim = "\n".join(rig.awake._q.stims())
    # 计划书存进了工作室，告诉她放在哪、开头是什么
    [(path, plan)] = studio.put.items()
    assert path.startswith(f"{config.HELPER_PLAN_DIR}/") and path.endswith(".md") and plan == "做好了，在 a.py"
    assert f"计划书写好了，放在工作室的 {path}" in stim and "开头：\n做好了，在 a.py" in stim
    assert fold(rig.log.all()) == s


@pytest.mark.parametrize("offline", [True, False])
def test_read_plan_when_delivery_fails_or_file_is_too_large(awake_at, offline):
    from studio.workspace import MAX_TEXT_BYTES

    assert config.STUDIO_TEXT_BYTES == MAX_TEXT_BYTES
    plan = "甲" * (config.TOOL_RESULT_CHARS if offline else MAX_TEXT_BYTES // 3 + 1) + "最后一步"
    rig, studio, seen = rig_with(awake_at, [{"stop_reason": "end_turn", "content": [{"type": "text", "text": plan}]}])
    ask(rig)
    number = rig.awake.state.helper_running
    if offline:
        rig.awake.outside = None
    rig.awake.aide.sense(rig.clock.now())
    assert bool(studio.put) == (not offline)
    assert f"#{number}" in "\n".join(rig.awake._q.stims())
    # 工作室和帮手都断了，重启后仍能读到上次获准的那份，不再发起请求。
    rig.plugins = None
    rig.awake = rig.build()
    rig.awake.boot()
    a = rig.awake
    assert a.toolbox.get("ask_helper") is None
    args = {"block": "托帮手", "do": "读计划", "on": f"#{number}"}
    name, page = a.cards.call(a, args, night=False, shape=a._windowed)
    assert name == "read_plan" and plan[:config.TOOL_RESULT_CHARS] in page
    assert a._rest == plan[config.TOOL_RESULT_CHARS:]
    a._result("read", "use", page)
    assert a.toolbox.call(a, "more", "{}", night=False) == plan[config.TOOL_RESULT_CHARS:]
    assert len(seen) == 1


def test_read_plan_only_returns_reviewed_undelivered_reports(awake_at, monkeypatch):
    rig, _, _ = rig_with(awake_at, [REPORT])
    a = rig.awake
    for review in ((False, True), (True, True), (False, False)):
        ask(rig)
        number = a.state.helper_running
        monkeypatch.setattr(a.senses, "plan_hidden", lambda task, plan, answer=review: answer)
        if review != (False, True):
            a.outside = None
        a.aide.sense(rig.clock.now())
        assert "没做" in a.toolbox.call(a, "read_plan", json.dumps({"id": number}), night=False)
    assert all("做好了" not in a.toolbox.call(a, "read_plan", json.dumps({"id": e.seq}), night=False)
               for e in rig.events(ev.HELPER))


def test_one_at_a_time_and_empty_and_leak_refused(awake_at, monkeypatch):
    rig, _, seen = rig_with(awake_at, [WRITES, REPORT])
    assert "要写让它办什么" in ask(rig, "  ")
    assert "最多" in ask(rig, "长" * (config.HELPER_TASK_CHARS + 1))
    monkeypatch.setattr(rig.awake.senses, "leak", lambda where, content: (True, True, ""))
    assert "私人信息" in ask(rig)
    assert not seen and not rig.events(ev.HELPER)
    monkeypatch.undo()
    assert "交给它了" in ask(rig)  # 第一件在队列里还没记 done，还算在做
    assert "还在做上一件" in ask(rig)


def test_no_budget_left_today_means_no_new_task(awake_at):
    rig, _, seen = rig_with(awake_at, [REPORT])
    rig.awake.rec(ev.MODEL_CALL, {"role": "x", "provider": "anthropic", "model": "m", "ok": True,
                                  "cost": config.CLAUDE_MONTH_BUDGET_USD})
    assert "今天请不动" in ask(rig)
    assert not seen


def test_budget_is_spread_over_the_days_left():
    day = local(DAY, "12:00")  # 10-24 那一天，当月还有 8 天
    s = State(day=day.astimezone(config.LIFE_TZ).date(), claude_month=f"{day.astimezone(config.LIFE_TZ):%Y-%m}",
              claude_month_spent=15.0, claude_day_spent=1.0)
    assert helper.month_left(s, day) == 80.0
    assert helper.left_today(s, day) == pytest.approx(81 / 8 - 1)
    # 换月了：上个月花的不算
    assert helper.month_left(s, day + timedelta(days=10)) == config.CLAUDE_MONTH_BUDGET_USD


def test_a_task_stops_at_its_budget_with_what_it_had(awake_at, monkeypatch):
    monkeypatch.setattr(config, "HELPER_TASK_USD", COST / 2)
    monkeypatch.setattr(config, "HELPER_MIN_USD", 0.0)
    rig, _, seen = rig_with(awake_at, [{"stop_reason": "tool_use", "content": [
        {"type": "text", "text": "先写一半"},
        {"type": "tool_use", "id": "t1", "name": "read", "input": {"path": "a", "text": "b"}}]}])
    ask(rig)
    rig.awake.aide.sense(rig.clock.now())
    done = [e.payload for e in rig.events(ev.HELPER) if e.payload["op"] == "done"][0]
    assert len(seen) == 1 and not done["ok"] and "到上限" in done["report"] and "先写一半" in done["report"]


def test_nudged_near_the_budget(awake_at, monkeypatch):
    monkeypatch.setattr(config, "HELPER_MAX_STEPS", 3)
    rig, _, seen = rig_with(awake_at, [WRITES, REPORT])
    ask(rig)
    assert seen[1]["messages"][2]["content"][-1]["text"].startswith("快到这件事的上限")


def test_model_failure_and_bad_args_are_told(awake_at):
    bad = {"stop_reason": "tool_use", "content": [{"type": "tool_use", "id": "t1", "name": "read", "input": {"path": "a"}},
                                                  {"type": "tool_use", "id": "t2", "name": "nope", "input": {}}]}
    rig, studio, seen = rig_with(awake_at, [bad, 400])
    ask(rig)
    rig.awake.aide.sense(rig.clock.now())
    results = seen[1]["messages"][2]["content"]
    assert results[0]["is_error"] and "少了参数" in results[0]["content"][0]["text"]
    assert results[1]["is_error"] and "没有这个工具" in results[1]["content"][0]["text"]
    assert ("studio", "read", {"path": "a"}) not in studio.calls
    done = [e.payload for e in rig.events(ev.HELPER) if e.payload["op"] == "done"][0]
    assert not done["ok"] and "调模型没成" in done["report"]
    assert "计划书没写成" in "\n".join(rig.awake._q.stims())
    assert "没做" in rig.awake.toolbox.call(rig.awake, "read_plan", json.dumps({"id": done["id"]}), night=False)


def test_retries_when_overloaded(awake_at, monkeypatch):
    monkeypatch.setattr(config, "HELPER_RETRY_SECONDS", 0)
    rig, _, seen = rig_with(awake_at, [529, REPORT])
    ask(rig)
    rig.awake.aide.sense(rig.clock.now())
    assert len(seen) == 2 and ops(rig) == ["start", "step", "done", "told"]


def test_pause_turn_just_goes_on(awake_at):
    rig, _, seen = rig_with(awake_at, [{"stop_reason": "pause_turn", "content": [{"type": "text", "text": "搜着"}]}, REPORT])
    ask(rig)
    assert len(seen) == 2 and seen[1]["messages"][-1]["role"] == "assistant"


def test_report_waits_until_awake(awake_at):
    """睡着时 Claude 交回来的报告先留着（state.helper_reports），醒着再告诉她；重启了也还留着。"""
    rig, _, _ = rig_with(awake_at, [REPORT])
    ask(rig)
    rig.awake._act({"act": "sleep", "minutes": 20, "why": "self"})
    rig.awake.aide.sense(rig.clock.now())
    assert ops(rig) == ["start", "step", "done"] and rig.awake.state.helper_reports
    assert not any("做好了" in x.text for x in rig.awake.state.pending)  # 没排上，也没攒着
    rig.awake = rig.build()
    assert rig.awake.state.helper_reports


def test_the_report_wakes_her_from_a_rest(awake_at):
    """Claude 那边有结果了：歇着时把她叫起来（歇着本来就能被普通的事叫起来）。"""
    rig, _, _ = rig_with(awake_at, [REPORT])
    now = rig.clock.now()
    out = rig.awake._q.ready()  # 醒来那一条算给过了
    rig.awake.rec(ev.STIMULUS, {"text": "；".join(x.text for x in out), "took": [x.id for x in out]})
    ask(rig)
    rig.awake._act({"act": "rest", "minutes": 60, "why": "self"})
    assert rig.awake._rest_over(now, rig.awake._feel(now)) is None
    rig.awake.aide.sense(now)
    assert rig.awake._rest_over(now, rig.awake._feel(now)) == "woke"
    assert "做好了，在 a.py" in "\n".join(rig.awake._q.stims())


def test_restart_breaks_a_running_task(awake_at):
    rig, _, _ = rig_with(awake_at, [REPORT])
    rig.awake.rec(ev.HELPER, {"op": "start", "task": "长活", "budget": 1.0, "provider": "anthropic"})
    assert rig.awake.state.helper_running is not None
    rig.awake = rig.build()
    rig.awake.boot()
    done = [e.payload for e in rig.events(ev.HELPER) if e.payload["op"] == "done"][0]
    assert done["broken"] and not done["ok"] and "断了" in done["report"] and rig.awake.state.helper_running is None


@pytest.mark.parametrize("read_plans", [False, True])
def test_a_day_with_a_task_replays(awake_at, tmp_path, read_plans):
    studio = Studio()
    rig = awake_at("09:00", plugins=studio, db=tmp_path / "e.db", ask_helper_at=9)
    transport, _ = anthropic([WRITES, REPORT])
    h = Helper(lambda hook: Claude("k", hook, transport), studio, rig.clock, spawn=lambda f: f())
    rig.awake.helper, h.wake = h, rig.inbox.wake
    rig.awake.aide.read_plans = read_plans
    rig.awake.boot()
    assert bool(rig.awake.toolbox.get("read_plan")) == read_plans
    rig.awake.run_until(rig.clock.now() + timedelta(minutes=30))
    assert ops(rig)[:1] == ["start"] and "told" in ops(rig)
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock, images_dir=tmp_path / "images")
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


# ---- 看图 ----

@pytest.fixture
def picture(tmp_path):
    (tmp_path / "a.png").write_bytes(base64.b64decode(PNG))
    return {"file": "a.png", "type": "image/png"}, tmp_path


def eyes_with(clock, root, status=200):
    world = FakeWorld(clock)
    log = EventLog(":memory:")
    rec = Recorder(log, clock)
    from dfy.llm import DeepSeek
    claude = Claude("k", rec.model_call, world.transport())
    world.check_status = 200
    return Eyes(DeepSeek("d", clock, rec.model_call, world.transport()), root, claude,
                (config.LOOK_CLAUDE_MODEL, config.LOOK_CLAUDE_EFFORT)), world


def test_look_uses_sonnet_then_falls_back_to_flash(awake_at, picture):
    image, root = picture
    rig = awake_at("09:00")
    eyes, world = eyes_with(rig.clock, root)
    assert eyes.look(image) == world.look_says
    req = world.requests[-1]
    assert req["url"] == config.ANTHROPIC_URL and req["body"]["model"] == config.LOOK_CLAUDE_MODEL
    assert req["body"]["output_config"] == {"effort": config.LOOK_CLAUDE_EFFORT} and "system" not in req["body"]
    assert [c["type"] for c in req["body"]["messages"][0]["content"]] == ["text", "image"]
    # 额度不够：不问 Claude，直接 flash
    eyes.allowed = lambda: False
    eyes.look(image)
    assert world.requests[-1]["url"] == config.DEEPSEEK_URL
    # Claude 没成（额度真用完了、拒答）：照样看得到
    eyes.allowed = lambda: True
    eyes.seer = Claude("k", lambda r: None, httpx.MockTransport(lambda r: httpx.Response(400, json={"error": {}})))
    assert eyes.look(image)
    assert world.requests[-1]["url"] == config.DEEPSEEK_URL


# ---- 切到别家 ----

def test_gemini_decision_and_failed_assist_look_replay(awake_at, picture):
    """假世界接了判断接口，细看图接口回 404，退回 Flash。回放要区分这三种请求。"""
    image, root = picture
    rig = awake_at("09:00", images_dir=root)
    rig.inbox.deliver(local(DAY, "09:01"), "（发了1张图片）", images=(image,))
    core = build_awake(rig.log, rig.clock, deepseek_key="d", openrouter_key="o", gemini_key="g",
                       assist="gemini", assist_key="g", transport=rig.world.transport(),
                       inbox=rig.inbox, persona=rig.persona, images_dir=root)
    core.boot()
    boot = rig.events(ev.BOOT)[0].payload
    assert boot["capabilities_version"] == 1 and boot["decision"] and boot["jev"]
    assert boot["assist"] == "gemini" and not boot["night_check"]
    core.run_until(local(DAY, "09:30"))
    ios = [e.payload for e in rig.events(ev.MODEL_IO)]
    assert any(p["role"] == "perceive" and p["provider"] == "google" for p in ios)
    assert [(p["provider"], p["status"]) for p in ios if p["role"] == "look"] == [("gemini", 404), ("deepseek", 200)]
    r = replay(rig.log, persona=rig.persona, images_dir=root)
    assert r.ok and r.compared == r.total and not r.prompt_changes, r.divergence


def test_replay_keeps_unused_model_routes(awake_at):
    """只开判断和校对，没调过这两家也要能还原；不应连带打开画画、作曲或听音。"""
    rig = awake_at("09:00")
    core = build_awake(rig.log, rig.clock, deepseek_key="d", openrouter_key="", decision_key="test-decision",
                       assist="gemini", assist_key="test-assist", night_check=True,
                       transport=rig.world.transport(), persona=rig.persona)
    core.boot()
    boot = rig.events(ev.BOOT)[0].payload
    assert boot["decision"] and not boot["jev"] and boot["night_check"]
    assert {"draw", "compose", "listen"}.isdisjoint(boot)
    assert "test-decision" not in str(boot) and "test-assist" not in str(boot)
    r = replay(rig.log, persona=rig.persona)
    assert r.ok and r.compared == r.total, r.divergence


def deepseek_reply(message, finish="stop"):
    return httpx.Response(200, json={"model": "deepseek-flash", "choices": [{"message": message, "finish_reason": finish}],
                                     "usage": {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 800,
                                               "completion_tokens": 100}})


def test_openai_compat_talk_echoes_reasoning_and_answers(awake_at):
    rig = awake_at("09:00")
    seen, records = [], []

    def handle(request):
        seen.append(json.loads(request.content))
        return deepseek_reply({"role": "assistant", "content": "", "reasoning_content": "想想", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "write", "arguments": '{"path": "a"}'}}]}, "tool_calls") \
            if len(seen) == 1 else deepseek_reply({"role": "assistant", "content": "好了", "reasoning_content": "嗯"})

    brain = OpenAICompat("deepseek", "k", rig.clock, records.append, httpx.MockTransport(handle))
    talk = brain.talk("系统", "任务", [{"name": "write", "description": "写", "schema": {"type": "object"}}])
    step = talk.step("helper")
    assert step.stop == "tools" and step.calls == (("c1", "write", {"path": "a"}),)
    talk.answer([ToolAnswer("c1", "写好了", images=({"data": PNG, "mime": "image/png"},))], "收尾")
    step = talk.step("helper")
    assert step.stop == "done" and step.text == "好了"
    body = seen[1]
    assert body["model"] == "deepseek-flash" and body["reasoning_effort"] == "high"
    assert body["messages"][2]["reasoning_content"] == "想想"
    assert body["messages"][3]["role"] == "tool" and body["messages"][3]["content"][1]["type"] == "image_url"
    assert body["messages"][4] == {"role": "user", "content": "收尾"}
    assert records[0]["provider"] == "deepseek" and records[0]["cache_hit_tokens"] == 800 and records[0]["cost"] > 0


def test_openai_compat_checks_json(awake_at):
    rig = awake_at("09:00")
    brain = OpenAICompat("deepseek", "k", rig.clock, lambda r: None, httpx.MockTransport(
        lambda r: deepseek_reply({"role": "assistant", "content": '{"findings": []}'})))
    assert brain.ask_json("night_check", "看看", "材料", {"type": "object"}) == {"findings": []}
    cut = OpenAICompat("deepseek", "k", rig.clock, lambda r: None, httpx.MockTransport(
        lambda r: deepseek_reply({"role": "assistant", "content": '{"fin'}, "length")))
    with pytest.raises(LLMError):
        cut.ask_json("night_check", "看看", "材料", {"type": "object"})


def test_web_tools_only_when_the_brain_has_none(awake_at):
    rig = awake_at("09:00")
    studio = Studio()
    calls = []

    class Web:
        def search(self, query):
            calls.append(query)
            return {"results": []}

    def handle(request):
        return deepseek_reply({"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "web_search", "arguments": '{"query": "猫"}'}}]},
            "tool_calls") if not calls else deepseek_reply({"role": "assistant", "content": "搜到了"})

    h = Helper(lambda hook: OpenAICompat("deepseek", "k", rig.clock, hook, httpx.MockTransport(handle)), studio, rig.clock,
               Web(), spawn=lambda f: f())
    h.start(1, "查", 1.0)
    got = h.take(rig.clock.now())
    assert calls == ["猫"] and got[0]["cost"] > config.SEARCH_PRICE_USD and got[-1]["ok"] and got[-1]["report"] == "搜到了"


def wired(rig, **kw):
    return build_awake(rig.log, rig.clock, deepseek_key="d", openrouter_key="o", transport=rig.world.transport(),
                       plugins=Studio(), **kw)


def test_codex_read_only_plan(awake_at, monkeypatch):
    from dfy import codex
    rig = awake_at("09:00")
    studio = Studio()
    h = Helper(codex.Codex, studio, rig.clock, spawn=lambda work: work())
    replies = iter(['{"tool":"run","args":{"command":"ignored"}}',
                    '{"tool":"read","args":{"path":"a.py","text":"x"}}', '整理方案'])
    requests = []

    def exchange(data, timeout):
        requests.append(json.loads(data))
        return json.dumps({"text": next(replies), "usage": {}})

    monkeypatch.setattr(codex, "_exchange", exchange)
    h.start(1, "整理", 1)
    assert studio.calls == [("studio", "read", {"path": "a.py", "text": "x"})]
    assert "没有这个工具" in requests[1]["prompt"] and requests[2]["images"] == [PNG]
    assert h.take(rig.clock.now())[-1]["report"] == "整理方案"


def test_the_switch(awake_at):
    rig = awake_at("09:00")
    # 12-03 起：默认关闭大睡外部校对员（NIGHT_CHECK_ENABLED=False），细看图与子代理不受影响
    on = wired(rig, anthropic_key="a")
    assert on.checker is None and on.eyes.provider == "anthropic" and on.helper.provider == "anthropic"
    on_ck = wired(rig, anthropic_key="a", night_check=True)
    assert on_ck.checker.provider == "anthropic" and on_ck.eyes.provider == "anthropic" and on_ck.helper.provider == "anthropic"
    moved = wired(rig, anthropic_key="a", assist="deepseek", assist_key="d")
    assert moved.checker is None and moved.eyes.provider is None and moved.helper.provider == "deepseek"
    moved_ck = wired(rig, anthropic_key="a", assist="deepseek", assist_key="d", night_check=True)
    assert moved_ck.checker.provider == "deepseek" and moved_ck.eyes.provider is None and moved_ck.helper.provider == "deepseek"
    # 11-28 起：gemini 子代理用 Neon，细看图用 Helium；显式开 night_check 时校对员也走 Neon
    gem = wired(rig, anthropic_key="a", assist="gemini", assist_key="g")
    assert gem.checker is None and gem.eyes.provider == gem.helper.provider == "gemini"
    subscription = wired(rig, assist="gemini", assist_key="g", codex_helper=True, openai_key="old")
    assert subscription.helper.provider == "codex" and subscription.eyes.provider == "gemini"
    assert "GPT" in subscription.painter.names and not subscription.painter._codex
    gem_ck = wired(rig, anthropic_key="a", assist="gemini", assist_key="g", night_check=True)
    assert gem_ck.checker.provider == gem_ck.eyes.provider == gem_ck.helper.provider == "gemini"
    off = wired(rig, anthropic_key="a", assist="off", night_check=True)
    assert off.checker is None and off.eyes.provider is None and off.helper is None
    assert wired(rig).helper is None


def test_switch_from_env(monkeypatch):
    monkeypatch.delenv(config.ASSIST_ENV, raising=False)
    assert _assist_from_env() == {"assist": ""}
    monkeypatch.setenv(config.ASSIST_ENV, "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    assert _assist_from_env() == {"assist": "deepseek", "assist_key": "k"}
    monkeypatch.setenv(config.ASSIST_ENV, "typo")
    with pytest.raises(SystemExit):
        _assist_from_env()


def test_proofreader_skips_when_the_month_is_used_up():
    """大睡醒来前那次整理收尾时，校对员是 Claude、当月额度却用完了：不问它，照实记下，照常整理完、起来。"""
    from .test_core_loop import Script, body
    clock = SimClock(local(DAY, "10:00"))
    log = EventLog(":memory:")
    rec = Recorder(log, clock)
    rec(ev.MODEL_CALL, {"role": "x", "provider": "anthropic", "model": "m", "ok": True,
                        "cost": config.CLAUDE_MONTH_BUDGET_USD + 1})
    asked = []

    class Checker:
        provider = "anthropic"

        def ask_json(self, *args):
            asked.append(args)
            return {"findings": []}

    core = body(rec, clock, Script([("", [("sleep", {"minutes": 240})]), ("", [("tidy", {})])]), checker=Checker())
    core.boot()
    core.run_until(local(DAY, "14:30"))
    events = list(log.all())
    assert not asked
    assert [e.payload for e in events if e.kind == ev.NIGHT_CHECK][0]["error"].startswith("这个月")
    assert [e for e in events if e.kind == ev.MEMORY_TIDY]  # 整理完了：积压、今日已经发生照常清
    assert [e.payload["why"] for e in events if e.kind == ev.SESSION_END] == ["tidy"]
    assert core.state.feel.mode != feelmod.SLEEP and core.state.tidy is None  # 起来了
    log.close()


def test_gemini_looks_with_helium_and_counts_thinking(picture):
    """细看图交给 gemini（11-28）：兼容 OpenAI 的接口，模型是 Helium、思考挡 minimal，人格当系统提示；
    它的 completion_tokens 不含思考，写出来的按总数减输入算钱。不肯看（content_filter）退回 flash。"""
    image, root = picture
    seen, records = [], []

    def handle(request):
        body = json.loads(request.content)
        seen.append((str(request.url), body))
        return httpx.Response(200, json={"model": body["model"], "choices": [
            {"message": {"role": "assistant", "content": "一只橘猫"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1900}})

    gem = OpenAICompat("gemini", "g", SimClock(local(DAY, "10:00")), records.append, httpx.MockTransport(handle))
    eyes = Eyes(None, root, gem, gem.look)
    assert eyes.look(image) == "一只橘猫"
    url, body = seen[-1]
    assert url == config.ASSIST_PROVIDERS["gemini"]["url"]
    assert (body["model"], body["reasoning_effort"]) == ("gemini-helium", "minimal")
    assert [m["role"] for m in body["messages"]] == ["user"]
    assert [c["type"] for c in body["messages"][0]["content"]] == ["text", "image_url"]
    prices = config.ASSIST_PROVIDERS["gemini"]["prices"]["gemini-helium"]
    assert records[-1]["output_tokens"] == 900
    assert records[-1]["cost"] == pytest.approx((1000 * prices["miss"] + 900 * prices["out"]) / 1e6)


def test_a_plan_that_reads_wrong_stays_out_of_the_studio(awake_at, monkeypatch):
    """计划书是外面写的：夹着和她托的事无关的指令（或判不成）就不存进工作室，只告诉她读着不对劲。"""
    rig, studio, _ = rig_with(awake_at, [REPORT])
    monkeypatch.setattr(rig.awake.senses, "plan_hidden", lambda task, plan: (True, True))
    ask(rig)
    rig.awake.aide.sense(rig.clock.now())
    stim = "\n".join(rig.awake._q.stims())
    assert studio.put == {} and "读着不对劲，没细看，也没放进工作室" in stim and "做好了，在 a.py" not in stim


def test_a_long_plan_is_kept_whole_and_only_its_head_is_told(awake_at):
    """计划书可以很长：整份存进工作室，推给她的只有开头，剩下的她自己去读。"""
    long = "第一步。" + "细节" * 3000
    rig, studio, _ = rig_with(awake_at, [{"stop_reason": "end_turn", "content": [{"type": "text", "text": long}]}])
    ask(rig)
    rig.awake.aide.sense(rig.clock.now())
    [plan] = studio.put.values()
    stim = "\n".join(rig.awake._q.stims())
    assert plan == long and len(long) > config.HELPER_PLAN_HEAD_CHARS * 5
    assert "第一步。" in stim and long not in stim
