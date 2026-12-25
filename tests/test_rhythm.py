"""节奏（dfy/core/life.py）：没话说就什么都不写的一轮是歇、体力按新 token 掉、歇着时来的事叫得醒她、
有事还没看时不让歇。不出网。"""

import json
from datetime import timedelta

import httpx
import pytest

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core import hand
from dfy.core.life import SWITCHED, Core, default_toolbox
from dfy.events import EventLog
from dfy.inbox import Arrival, Inbox
from dfy.llm import DeepSeek
from dfy.perception import Answer
from dfy.recorder import Recorder
from dfy.simworld import fake_completion, local
from dfy.state import State, fold
from dfy.tools import Tool, Toolbox

from .conftest import DAY, said_all


def test_replay_state_keeps_only_live_runtime_fields():
    obsolete = {
        "tick", "strand", "chat_quiet_pending", "chat_quiet_until", "backlog", "cameras",
        "capabilities", "body_tools", "recent_browses", "night_calls", "wake_on_message",
    }
    assert not obsolete.intersection(State.__dataclass_fields__)


class Script:
    """一轮一个 (正文, [(工具名, 参数)]) 或 (正文, 调用, 思考)；用完以后是安静的一轮（想过了，什么都不写）。
    tokens：这一轮报的（prompt_tokens, completion_tokens），不写就是 (100, 10)。"""

    def __init__(self, turns):
        self.turns = list(turns)
        self.bodies = []
        self.n = 0

    def __call__(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        turn = self.turns.pop(0) if self.turns else ("", [])
        content, calls = turn[0], turn[1]
        thought = turn[2] if len(turn) > 2 else "嗯。"
        prompt, out = turn[3] if len(turn) > 3 else (100, 10)
        tool_calls = []
        for name, args in calls:
            self.n += 1
            tool_calls.append({"id": f"c{self.n}", "type": "function",
                               "function": {"name": name, "arguments": json.dumps(args)}})
        msg = {"role": "assistant", "content": content, "reasoning_content": thought}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        return fake_completion(msg, {"prompt_tokens": prompt, "prompt_cache_hit_tokens": 0,
                                     "prompt_cache_miss_tokens": prompt, "completion_tokens": out})


class Crisis:
    """判断接口的替身：新来的里有"活不下去"就是危机；他每一阵都说完了；别的题都答否（选择题选平常的那一项）。"""

    name = "fake"

    def ask(self, state, questions):
        out = {}
        for key, q in questions.items():
            if key == "crisis":
                out[key] = Answer("活不下去" in str(state.get("新来的")), 0.9)
            elif key == "finished":
                out[key] = Answer(True, 0.9)
            elif q.type == "choice":
                out[key] = Answer("plain" if "plain" in q.criteria else next(iter(q.criteria)), 0.9)
            else:
                out[key] = Answer(False, 0.9)
        return out


@pytest.fixture
def run():
    logs = []

    def make(turns, arrivals=(), until="11:30", start="10:00", judge=None, **kw):
        """judge：判断接口后面接的假判断者（不填就是没接）。别的参数原样给 Core。"""
        clock = SimClock(local(DAY, start))
        log = EventLog(":memory:")
        logs.append(log)
        rec = Recorder(log, clock)
        script = Script(turns)
        core = Core(rec, DeepSeek("k", clock, rec.model_call, httpx.MockTransport(script)), perceiver=judge,
                    inbox=Inbox(list(arrivals)), persona=lambda: "我是她。", **kw)
        said_all(core)  # 测的是节奏，不是等他说完
        core.boot()
        core.run_until(local(DAY, until))
        return core, script, list(log.all())

    yield make
    for log in logs:
        log.close()


def of(events, kind):
    return [e for e in events if e.kind == kind]


def told(events, after=0):
    return [e for e in events if e.kind == ev.STIMULUS and e.seq > after]


QUIET = ("", [])  # 想过了，没话说，什么都不调


# ---- 空轮 ----


def test_a_turn_with_nothing_to_say_is_idle_not_a_failure(run):
    """正文空着、什么都没调：不算脑子卡了，也不重试；手上没事了就歇，到心跳才再叫她。"""
    core, script, events = run([QUIET], until="10:20")
    turns = of(events, ev.TURN)
    assert len(turns) == 1 and turns[0].payload["content"] == "" and not turns[0].payload["tool_calls"]
    assert not of(events, ev.ERROR) and not of(events, ev.MESSAGE_OUT)
    assert any(e.payload.get("act") == "rest" for e in of(events, ev.ACT)) and core.state.activity == "rest"
    assert core.state.session is not None and len(script.bodies) == 1  # 没有重试，也没有别的事叫她


@pytest.mark.parametrize("thought, finish", [("", None), ("想到一半", "length")])
def test_empty_turn_without_a_finished_thought_is_still_a_failure(thought, finish):
    """连思考都没有、想到一半被截断的：照旧算没想成。"""
    clock = SimClock(local(DAY, "10:00"))
    log = EventLog(":memory:")
    rec = Recorder(log, clock)

    def reply(request):
        return fake_completion({"role": "assistant", "content": "", "reasoning_content": thought}, finish=finish)

    core = Core(rec, DeepSeek("k", clock, rec.model_call, httpx.MockTransport(reply)),
                inbox=Inbox([]), persona=lambda: "我是她。")
    said_all(core)
    core.boot()
    core.run_until(local(DAY, "10:01"))
    assert not of(log.all(), ev.TURN)
    assert [e.payload["where"] for e in of(log.all(), ev.ERROR)] == ["core"] * config.TURN_ATTEMPTS
    log.close()


# ---- 体力按新 token 掉 ----

NO_PARAMS = {"type": "object", "properties": {}}
TINKER = Tool("tinker", "我能鼓捣。", NO_PARAMS, "在工作室", run=lambda hands, args: "鼓捣好了", work=True)
TINKERING = ("use", {"block": "tinker", "do": "用"})  # 没归进哪块的身体工具自己成一块（dfy/core/cards.py）


def box():
    """内在工具，加一样算做事的（假的工作室）。"""
    return Toolbox(list(default_toolbox().tools()) + [TINKER])


def test_vigor_drops_by_what_came_before_her_eyes_plus_what_she_wrote(run):
    """新 token = 每一轮眼前新增的（这一轮的 prompt 比上一轮结束时眼前的多出来的）加她写的。会话的第一轮整段重读不算，
    眼前变少（图只在紧接着的那一轮看得见）不倒扣（dfy/core/feel.py 的 step）。"""
    turns = [("", [TINKERING], "嗯。", (50_000, 100)),   # 会话第一轮：系统提示和第一条是整段读的，只算她写的 100
             ("", [TINKERING], "嗯。", (50_600, 200)),   # 眼前多了 500（50600 - 50100），写了 200
             ("", [TINKERING], "嗯。", (40_000, 50)),    # 眼前反而少了：不倒扣，只算写的 50
             ("", [], "嗯。", (40_950, 150))]            # 多了 900（40950 - 40050），写了 150
    core, _, events = run(turns, until="10:01", toolbox=box())
    turn_seqs = [e.seq for e in of(events, ev.TURN)]
    assert len(turn_seqs) == 4 and all(e.ts == local(DAY, "10:00") for e in of(events, ev.TURN))  # 同一刻，不掺歇
    vigor = [fold(e for e in events if e.seq <= seq).feel.vigor for seq in turn_seqs]
    k = config.FEEL_VIGOR_PER_KTOKEN / 1000
    drops = [round(a - b, 9) for a, b in zip([50.0] + vigor, vigor)]  # 开机时 50；做事时体力不随时间变
    assert drops == [round(n * k, 9) for n in (100, 500 + 200, 50, 900 + 150)]
    assert [e.payload["output_tokens"] for e in of(events, ev.TURN)] == [100, 200, 50, 150]  # 数都在事件里
    assert fold(core.rec.log.all()) == core.state


# ---- 歇着时来的事 ----


def test_rest_does_not_start_over_a_buzz_she_has_not_seen(run):
    """做事时手机震了，做完以后先把新消息交给她。"""
    slow = {"n": 0}

    def tinker(hands, args):
        slow["n"] += 1
        hands.rec.clock.wait_until(hands.rec.clock.now() + timedelta(seconds=20), None)  # 这一下做了 20 秒
        return "鼓捣好了"

    tools = Toolbox(list(default_toolbox().tools())
                    + [Tool("tinker", "我能鼓捣。", NO_PARAMS, "在工作室", run=tinker, work=True)])
    turns = [("", [TINKERING]), QUIET]
    core, _, events = run(turns, [Arrival(local(DAY, "10:00") + timedelta(seconds=10), "在吗")], until="10:30",
                          toolbox=tools)
    worked = next(e for e in of(events, ev.TOOL_RESULT) if e.payload["name"] == "use")
    assert slow["n"] == 1
    got = told(events, after=worked.seq)[0]
    assert "手机震了。预览：「在吗」" in got.payload["text"] and got.ts == worked.ts


# ---- 第一次在旧档案上起来 ----


def test_an_old_session_with_wait_in_it_is_closed_on_the_switch():
    """清醒期的旧档案里正开着的会话：历史里有 wait 的调用，重启那一刻还正等着。第一次在旧档案上起来不接着那一段：
    结束它（switch），开新一段，第一条照实说身体换了；旧的等不接着等。她照旧习惯再调 wait，照实说手上没有。"""
    clock = SimClock(local(DAY, "10:10"))
    log = EventLog(":memory:")
    at = local(DAY, "09:00")
    names = [t.name for t in default_toolbox().tools()]
    log.append(at, ev.BOOT, {"body": "awake"})
    log.append(at, ev.CAPABILITIES, {"now": [], "body": sorted(names + ["wait"]), "added": [], "removed": [], "news": [],
                                     "skipped": {}})
    log.append(at, ev.SESSION_START, {"kind": "awake", "system": "世界", "tools": "", "tool_names": names + ["wait"]})
    log.append(at, ev.STIMULUS, {"text": "[09:00] 醒了。"})

    def call(n):
        return {"id": f"old{n}", "type": "function", "function": {"name": "wait", "arguments": '{"minutes": 30}'}}

    log.append(at, ev.TURN, {"content": "", "reasoning": "等等。", "tool_calls": [call(1)], "effort": "high",
                             "prompt_tokens": 900, "finish": "tool_calls"})
    log.append(at, ev.ACTION_START, {"action": "wait", "label": "发呆", "params": {"minutes": 30, "wake_on_message": True},
                                     "until": local(DAY, "09:30").isoformat(), "wait": {"wake_on_message": True}})
    log.append(local(DAY, "09:30"), ev.ACTION_END, {"action": "wait", "why": "done"})
    log.append(local(DAY, "09:30"), ev.TOOL_RESULT, {"call_id": "old1", "name": "wait", "content": "等够了 30 分钟"})
    log.append(local(DAY, "09:30"), ev.TURN, {"content": "", "reasoning": "再等等。", "tool_calls": [call(2)],
                                              "effort": "high", "prompt_tokens": 950, "finish": "tool_calls"})
    log.append(local(DAY, "09:30"), ev.ACTION_START, {
        "action": "wait", "label": "发呆", "params": {"minutes": 60, "wake_on_message": False},
        "until": local(DAY, "10:30").isoformat(), "wait": {"wake_on_message": False}})
    rec = Recorder(log, clock)
    assert rec.state.waiting_until == local(DAY, "10:30")  # 旧档案保留仍用于迁移的等待截止时间
    old = rec.state.session.seq
    script = Script([("", [("wait", {"minutes": 10})]), QUIET])
    core = Core(rec, DeepSeek("k", clock, rec.model_call, httpx.MockTransport(script)), inbox=Inbox(),
                persona=lambda: "我是她。")
    said_all(core)
    core.boot()
    assert [e.payload for e in of(log.all(), ev.SESSION_END)] == [{"why": "switch"}]
    new = core.state.session.seq
    assert new > old and core.doing().name == "WORK"  # 旧的等不接着等
    core.run_until(local(DAY, "10:20"))
    events = list(log.all())
    first = told(events, after=new)[0].payload["text"]
    assert SWITCHED in first
    # 模型看到的是新的一段：工具表是她手上那几样，旧的 wait 调用和结果都不在里面
    sent = script.bodies[0]
    assert [t["function"]["name"] for t in sent["tools"]] == list(hand.NAMES)
    assert not [c for m in sent["messages"] for c in m.get("tool_calls", ())]
    again = next(e for e in of(events, ev.TOOL_RESULT) if e.payload["call_id"] == "c1")
    assert again.payload["content"] == "手上没有叫 wait 的。"
    assert not of(events, ev.ERROR) and fold(log.all()) == rec.state
    log.close()


# ---- 哪些算做事 ----

def test_which_tools_count_as_work():
    """身体自带的工具里算做事的：搜网上、看网页、画画、作曲、听、托帮手办事、把语音放进工作室。别的都不算
    （沟通、想起来、下棋、去哪台、看他那边、歇和睡）。插件和工作室来的、逛的那一套都算。
    它只管监视器上那一项活动记不记 work（dfy/core/life.py 的 _doing）。"""
    from dfy.tools import collection, compose, devices, draw, external, groups, helper, listen, voice
    mine = (list(default_toolbox().tools()) + list(collection.TOOLS) + list(collection.STUDIO_TOOLS)
            + list(devices.TOOLS) + list(groups.TOOLS)
            + [draw.DRAW, compose.COMPOSE, listen.LISTEN, helper.ASK, voice.HIS_TO_STUDIO])
    by_name = {t.name: t for t in mine}
    assert {n for n, t in by_name.items() if t.work} == {
        "web_search", "web_fetch", "draw", "compose", "listen", "ask_helper", "his_to_studio",
        "collection_to_studio"}
    assert "wait" not in by_name
    # 算做事的和不算的不共用一个说法：身体按说法认"还是那件事"，共用了就可能漏记
    assert not {t.label for t in mine if t.work} & {t.label for t in mine if not t.work}
    read = {"dfy": {"level": "read", "label": "在工作室"}}
    listing = {"studio": {"ok": True, "tools": [
        {"name": "run", "description": "跑程序", "input_schema": NO_PARAMS, "meta": read},
        {"name": "my_walk", "description": "散步", "input_schema": NO_PARAMS, "meta": {"dfy": {"level": "read"}}}]},
        "browser": {"ok": True, "tools": [
            {"name": "open", "description": "开网页", "input_schema": {"type": "object", "properties": {"url": {"type": "string"}}},
             "meta": {"dfy": {"level": "read", "label": "逛网页"}}}]}}
    declared, skipped = external.tools_from(listing)
    assert not skipped and all(d.tool.work for d in declared) and len(declared) == 3


# ---- 正在聊 ----

def reads(events, by):
    return [e for e in events if e.kind == ev.READ and e.payload.get("by") == by]


def test_a_message_right_after_chatting_is_read_for_her_when_she_is_idle(run):
    """闲着、刚说过话，新消息身体直接读给她，马上叫她（歇着时也一样，见 test_core_life）。"""
    turns = [QUIET, ("", [("use", {"block": "聊天", "do": "看手机"})]), ("在呢", [])]
    arrivals = [Arrival(local(DAY, "10:01"), "在吗"), Arrival(local(DAY, "10:03"), "吃了吗")]
    _, _, events = run(turns, arrivals, until="10:30")
    [read] = reads(events, "chatting")
    got = next(e for e in told(events) if "吃了吗" in e.payload["text"])
    assert read.ts == got.ts == local(DAY, "10:03") and "正看着屏幕，直接看到了" in got.payload["text"]


# ---- 她看到的说法 ----

def test_what_the_prompts_tell_her():
    """手上没事就歇，quiet 或正文空着都可；歇着有事会叫她，睡着时新来的事攒着。"""
    from dfy import prompting
    from dfy.core.cards import Cards
    world = prompting.render("world_core")
    resting = next(line for line in world.splitlines() if line.startswith("- 歇："))
    quiet = hand.SPEC[hand.QUIET].describe
    assert "手上没事了就是在歇着" in resting and "越歇越快" in resting
    assert "调 `quiet` 待着或只是把正文空着都一样" in resting
    assert "来了事会马上知道" in quiet and "不用回" in quiet
    assert all("记" not in text and "今日已经发生" not in text for text in (quiet, resting))
    assert "睡着以后新来的事先攒着，醒来再看" in world and "危机" not in world
    speech = prompting.render("speech_core", style="")
    assert "想说却咽回去的话" in speech
    said = [world, speech, SWITCHED, Cards(default_toolbox()).card_text(), *(s.describe for s in hand.SPECS),
            prompting.studio_text()]
    for text in said:
        assert "wait" not in text and "停顿" not in text
    assert "wait" not in hand.NAMES
