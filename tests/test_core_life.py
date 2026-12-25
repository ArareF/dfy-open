"""主循环（dfy/core/life.py）：按脚本一轮一轮地回，看身体怎么接。不出网。"""

import json
from datetime import timedelta

import httpx
import pytest
from PIL import Image

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core import feel as feelmod
from dfy.core import hand
from dfy.core.life import Core
from dfy.core.presence import Doing
from dfy.devices import Signals
from dfy.events import EventLog
from dfy.inbox import Arrival, Inbox
from dfy.llm import DeepSeek
from dfy.perception import Answer
from dfy.recorder import Recorder
from dfy.simworld import FakeClient, echoes, fake_completion, local

from .conftest import DAY, seed_client

QUIET = ("", [])  # 想过了，没话说，什么都不调：安静的一轮


class Script:
    """一轮一个 (正文, [(工具名, 参数)])，或者 (正文, 工具调用, prompt_tokens)。记下每次请求体。"""

    def __init__(self, turns):
        self.turns = list(turns)
        self.bodies = []
        self.n = 0

    def __call__(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        turn = self.turns.pop(0) if self.turns else QUIET
        content, calls = turn[0], turn[1]
        prompt = turn[2] if len(turn) > 2 else 1000
        tool_calls = []
        for name, args in calls:
            self.n += 1
            tool_calls.append({"id": f"c{self.n}", "type": "function",
                               "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}})
        msg = {"role": "assistant", "content": content, "reasoning_content": "嗯。"}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        return fake_completion(msg, {"prompt_tokens": prompt, "prompt_cache_hit_tokens": 0,
                                     "prompt_cache_miss_tokens": prompt, "completion_tokens": 10})


class Judge:
    """假的判断者：危机按给的答；他说完了没有，最后一条带"我跟你说"的算没说完；别的都答否。"""
    name = "fake"

    def __init__(self, crisis=False, sick=False):
        self.crisis = crisis
        self.sick = sick

    def ask(self, state, questions):
        def one(k):
            if k == "crisis":
                return self.crisis
            if k == "sick":
                return self.sick
            if k == "finished":
                return "我跟你说" not in str(state.get("他这阵发的")).splitlines()[-1]  # 看最后一条收没收住
            return False
        return {k: Answer(one(k), 0.9) for k in questions}


@pytest.fixture
def run():
    logs = []

    def make(turns, arrivals=(), until="11:00", start="10:00", judge=None, client=False, **kw):
        """client=True：接一台假客户端（书房电脑，他在前面、她在那台上），她的正文才说得出去。"""
        clock = SimClock(local(DAY, start))
        log = EventLog(":memory:")
        logs.append(log)
        rec = Recorder(log, clock)
        script = Script(turns)
        inbox = Inbox(list(arrivals))
        if client:
            seed_client(log)
            signals = Signals(inbox.wake)
            kw |= {"pet": FakeClient(echoes(signals, clock)), "signals": signals}
        core = Core(rec, DeepSeek("k", clock, rec.model_call, httpx.MockTransport(script)),
                    inbox=inbox, persona=lambda: "我是她。", perceiver=judge, **kw)
        core.boot()
        core.run_until(local(DAY, until))
        return core, script, list(log.all())

    yield make
    for log in logs:
        log.close()


def kinds(events, kind):
    return [e for e in events if e.kind == kind]


def stimuli(events):
    return [e.payload["text"] for e in kinds(events, ev.STIMULUS)]


def test_fresh_boot_opens_a_core_session(run):
    core, script, events = run([QUIET], until="10:01")
    start = kinds(events, ev.SESSION_START)[0].payload
    assert start["kind"] == config.CORE_BODY and start["tool_names"] == list(hand.NAMES)
    assert "# 世界" in start["system"] and "# 工具名片" in start["system"]
    assert [t["function"]["name"] for t in script.bodies[0]["tools"]] == list(hand.NAMES)
    first = stimuli(events)[0]
    assert "现在是" in first and "醒了" in first and "轻快顺手，正舒服（体力 50）" in first
    assert kinds(events, ev.BOOT)[0].payload["body"] == config.CORE_BODY


def test_heart_beats_only_after_quiet_gap(run):
    core, script, events = run([QUIET, QUIET], until="10:45")
    st = kinds(events, ev.STIMULUS)
    assert len(st) == 2
    assert st[1].ts - st[0].ts >= config.HEART_GAP
    assert "体力 " in st[1].payload["text"] and "客户端：没接。" in st[1].payload["text"]


def test_a_long_session_makes_her_want_to_tidy_only_when_idle(run):
    much, urge = config.TIDY_URGE_TOKENS + 1, "好好整理一番"
    _, _, events = run([("", [], much)], until="10:45")  # 安静满了 HEART_GAP
    assert urge in stimuli(events)[1] and not kinds(events, ev.SESSION_END)  # 只是想，不替她整理
    _, _, events = run([("", [], config.TIDY_URGE_TOKENS)], until="10:45")  # 攒得不多
    assert urge not in stimuli(events)[1]
    _, _, events = run([("", [("quiet", {"minutes": 10})], much)], until="10:20")  # 她自己定的点到了
    assert "到点了" in stimuli(events)[1] and urge not in stimuli(events)[1]


def test_rest_then_woken_by_a_message(run):
    core, script, events = run([("", [("quiet", {"minutes": 60})]), QUIET],
                               arrivals=[Arrival(local(DAY, "10:20"), "在吗")], until="10:40")
    acts = [e.payload for e in kinds(events, ev.ACT)]
    assert acts[0] == {"act": "rest", "minutes": 60, "why": "self"}
    assert acts[1]["act"] == "up" and acts[1]["why"] == "woke"
    second = stimuli(events)[1]
    assert "在吗" in second and "回过神来" not in second and "体力" not in second  # 来了事直接给那件事，不另报


def test_rest_ends_on_time_with_a_beat(run):
    core, script, events = run([("", [("quiet", {"minutes": 10})]), QUIET], until="10:20")
    up = [e for e in kinds(events, ev.ACT) if e.payload["act"] == "up"][0]
    assert up.payload["why"] == "done" and up.ts == local(DAY, "10:10")
    assert "到点了，抬头看一眼" in stimuli(events)[1]
    starts = [e.payload for e in kinds(events, ev.ACTION_START)]
    assert {"action": "rest", "label": "歇着"}.items() <= starts[0].items()  # 监视器看得到"歇着"
    assert [e.payload for e in kinds(events, ev.ACTION_END) if e.payload["action"] == "rest"] == [
        {"action": "rest", "why": "up"}]


def test_zero_vigor_forces_rest_between_frequent_messages(run, monkeypatch):
    # 每轮输出 10 个 token，耗尽体力；两条消息之间歇不到自主恢复的门槛。
    monkeypatch.setattr(config, "FEEL_VIGOR_PER_KTOKEN", feelmod.MID * 1000 / 10)
    arrivals = [Arrival(local(DAY, at), "在吗") for at in ("10:02", "10:04", "10:06")]
    core, _, events = run([("", [("quiet", {"minutes": 20})])], arrivals, until="10:07", judge=Judge())

    rests = [e.payload for e in kinds(events, ev.ACT) if e.payload["act"] == "rest"]
    assert rests == [{"act": "rest", "minutes": config.FORCED_REST_MINUTES, "why": "forced"}] * (len(arrivals) + 1)
    assert core.doing() is Doing.REST
    assert len(core.state.feel.ends) == len(rests)
    for end in core.state.feel.ends[:-1]:
        assert end.vigor == 0 and end.over_vigor > 0
        assert end.over_at - end.at < timedelta(minutes=config.FEEL_VIGOR_REST_RAMP_MINUTES)


def test_a_round_ends_once_before_she_rests(run, monkeypatch):
    finished = []
    original = Core._turn_done

    def turn_done(core):
        finished.append(core.doing())
        original(core)

    monkeypatch.setattr(Core, "_turn_done", turn_done)
    _, _, events = run([("我在这儿。", [("quiet", {"minutes": 10})]),
                        ("", [("quiet", {"minutes": 40})])], client=True, until="10:12")

    assert [e.payload["act"] for e in kinds(events, ev.ACT)] == ["rest", "up", "rest"]
    assert finished == [Doing.WORK, Doing.WORK]  # 说了话的等话说完、没说的当场，各告诉器官一次，再歇


def test_use_reads_manual_first_time(run):
    core, script, events = run([("", [("use", {"block": "聊天", "do": "看手机"})]),
                                ("", [("use", {"block": "聊天", "do": "看手机"})]), QUIET], until="10:02")
    res = [e.payload for e in kinds(events, ev.TOOL_RESULT)]
    assert res[0]["name"] == "use" and res[0]["content"].startswith("【聊天的说明】")
    assert not res[1]["content"].startswith("【聊天的说明】")


def test_big_sleep_tidies_before_getting_up(run):
    core, script, events = run([
        ("", [("sleep", {"minutes": 240})]),
        ("", [("note", {"what": "学到的", "with": {"add": [{"text": "猫会呼噜"}]}})]),
        ("", [("tidy", {})]),
        QUIET,
    ], until="14:30")
    acts = [e.payload["act"] for e in kinds(events, ev.ACT)]
    assert acts[:3] == ["sleep", "tidy", "up"]
    tidy_stim = [t for t in stimuli(events) if "睡了一大觉" in t]
    assert tidy_stim
    assert kinds(events, ev.MEMORY_TIDY) and kinds(events, ev.SESSION_END)[-1].payload["why"] == "tidy"
    assert any("睡醒了" in t for t in stimuli(events))
    assert core.state.feel.big_sleep_at is not None and core.state.feel.big_sleep_at > local(DAY, "13:00")


def test_nap_does_not_tidy(run):
    core, script, events = run([("", [("sleep", {"minutes": 30})]), QUIET], until="10:40")
    acts = [e.payload["act"] for e in kinds(events, ev.ACT)]
    assert acts[:2] == ["sleep", "up"]  # 醒来那一轮什么都没做，接着就是歇（11-18）
    assert not kinds(events, ev.MEMORY_TIDY) and len(kinds(events, ev.SESSION_START)) == 1
    assert "小睡了" in stimuli(events)[-1]


def test_tidy_only_allows_note_and_recall(run):
    core, script, events = run([("", [("tidy", {})]), ("", [("rest", {"minutes": 5})]), ("", [("tidy", {})]),
                                QUIET], until="10:05")
    res = [e.payload["content"] for e in kinds(events, ev.TOOL_RESULT)]
    assert res[0].startswith("先停下来整理一下：") and "只能记（note）、翻（recall）" in res[1]
    assert len(kinds(events, ev.SESSION_START)) == 2  # 整理完开了新的一段
    assert "刚整理过" in stimuli(events)[-1]


def test_paging_on_works_while_tidying(run):
    """整理时翻出来的一屏没看完：用工具 do 写「接着看」（不填块）照样往下翻，不按"整理时只能记和翻"拒。"""
    core, script, events = run([("", [("tidy", {})]), ("", [("use", {"do": "接着看"})]), ("", [("tidy", {})]),
                                QUIET], until="10:05")
    paged = [e.payload["content"] for e in kinds(events, ev.TOOL_RESULT)][1]
    # 走到了往下翻的那一步（这一段没有没看完的，翻页自己照实说）：没被参数表拦（以前要填块，"use 没做：少了参数：block"），
    # 也没按"整理时只能记和翻"拒
    assert paged == "接着看 没做：这一段里没有没看完的结果。"


def test_context_full_forces_tidy(run):
    core, script, events = run([("说两句", [], config.CTX_FORCE + 1), ("", [("tidy", {})]), QUIET], until="10:10")
    acts = [e.payload for e in kinds(events, ev.ACT)]
    assert acts[0] == {"act": "tidy", "why": "forced"}
    assert any("脑子装满了，转不动了，得先整理" in t for t in stimuli(events))


def test_sick_on_forced_tidy_stops_immediately(run):
    judge = Judge(sick=True)
    core, script, events = run([("说两句", [], config.CTX_FORCE + 1), ("", [("tidy", {})]), QUIET],
                               until="10:01", judge=judge)

    assert core.doing() is Doing.SICK and core.state.tidy is None
    assert len(script.bodies) == 1
    assert len(kinds(events, ev.SICK)) == 1
    assert not kinds(events, ev.ACT)
    core.run_until(local(DAY, "10:02"))
    assert len(script.bodies) == 1

    judge.sick = False
    _heal_script().heal(core.rec.log, core.clock.now(), "确认可以继续整理")
    core.run_until(local(DAY, "10:03"))
    assert core.state.sick is None
    assert len(script.bodies) > 1


def test_plain_message_does_not_wake_her_from_sleep(run):
    core, script, events = run([("", [("sleep", {"minutes": 480})])],
                               arrivals=[Arrival(local(DAY, "10:30"), "晚安")], until="11:00", judge=Judge())
    assert [e.payload["act"] for e in kinds(events, ev.ACT)] == ["sleep"]
    assert len(stimuli(events)) == 1


class Checker:
    """假的校对员：第一次看就有一条话。"""
    provider = "other"

    def ask_json(self, role, system, content, schema):
        return {"findings": [{"kind": "删得没道理的", "where": "学到的", "what": "那条删了没写清为什么", "evidence": "#1"}]}


def test_proofreader_looks_once_before_getting_up(run, monkeypatch):
    orig = Core.__init__

    def init(self, *a, **k):
        orig(self, *a, **k)
        self.checker = Checker()

    monkeypatch.setattr(Core, "__init__", init)
    core, script, events = run([
        ("", [("sleep", {"minutes": 240})]),
        ("", [("tidy", {})]),
        ("", [("tidy", {})]),
        QUIET,
    ], until="14:10")
    checks = kinds(events, ev.NIGHT_CHECK)
    assert len(checks) == 1 and checks[0].payload["findings"]
    assert any("校对员" in t for t in stimuli(events))
    assert kinds(events, ev.MEMORY_TIDY)  # 她再调一次 tidy 才整理完、起来
    assert len(kinds(events, ev.SESSION_START)) == 2


# ---- 边角情形 ----

def test_first_message_after_big_sleep_says_what_changed(run):
    core, script, events = run([
        ("", [("sleep", {"minutes": 240})]),
        ("", [("note", {"what": "学到的", "with": {"add": [{"text": "猫会呼噜"}]}})]),
        ("", [("tidy", {})]),
        QUIET,
    ], until="14:30")
    first = [t for t in stimuli(events) if "睡醒了" in t][0]
    assert "这次起作数" in first and "学到的" in first
    assert "4个多小时" in [t for t in stimuli(events) if "睡了一大觉" in t][0]


def test_note_writes_today_and_learned_during_any_tidy(run):
    core, script, events = run([
        ("", [("tidy", {})]),
        ("", [("note", {"what": "今日已经发生", "with": {"add": ["早上他说要加班"]}}),
              ("note", {"what": "学到的", "with": {"add": [{"text": "猫会呼噜"}]}})]),
        ("", [("tidy", {})]),
        QUIET,
    ], until="10:05")
    res = [e.payload["content"] for e in kinds(events, ev.TOOL_RESULT)]
    assert res[1].startswith("【记「今日已经发生」的写法】") and "写好了" in res[1]
    assert [x.text for x in core.state.today] == ["早上他说要加班"]
    assert [x.text for x in core.state.learned.items] == ["猫会呼噜"]  # 不是记成"留到大睡"
    assert "早上他说要加班" in kinds(events, ev.SESSION_START)[-1].payload["system"]


def test_tidy_with_a_quiet_round_is_cut_short(run):
    core, script, events = run([("", [("tidy", {})]), QUIET, QUIET], until="10:05")
    assert kinds(events, ev.SESSION_END)[-1].payload == {"why": "tidy", "tidy": "self", "cut": "dozed"}
    assert "没整理完" in stimuli(events)[-1]


def test_quiet_alongside_other_calls_does_not_hold_them(run):
    core, script, events = run([("", [("quiet", {"minutes": 10}), ("use", {"block": "聊天", "do": "看手机"})]), QUIET],
                               until="10:20")
    res = kinds(events, ev.TOOL_RESULT)
    assert res[1].payload["name"] == "use" and res[1].ts == local(DAY, "10:00")
    assert len(kinds(events, ev.TURN)) >= 2  # 别的调用照做，做完接着想一轮


def test_calls_after_sleep_are_not_done(run):
    core, script, events = run([("", [("sleep", {"minutes": 30}), ("use", {"block": "聊天", "do": "看手机"})])],
                               until="10:05")
    assert [e.payload["content"] for e in kinds(events, ev.TOOL_RESULT)][1] == "use 没做：已经睡下了。"


def test_what_came_while_she_settled_reaches_her_at_once(run):
    core, script, events = run([("", [("quiet", {"minutes": 30})]), QUIET],
                               arrivals=[Arrival(local(DAY, "10:00"), "在吗")], until="10:01", judge=Judge())
    assert "在吗" in stimuli(events)[1]


def test_bad_hand_args_are_refused_not_crashing(run):
    core, script, events = run([("", [("quiet", {"minutes": "半小时"})]), QUIET], until="10:01")
    assert [e.payload["content"] for e in kinds(events, ev.TOOL_RESULT)][0].startswith("quiet 没做：参数 minutes 的类型不对")


def test_heart_beats_after_a_turn_that_only_talked(run):
    core, script, events = run([("早呀", []), QUIET], until="10:45")
    st = kinds(events, ev.STIMULUS)
    assert len(st) == 2 and st[1].ts - st[0].ts >= config.HEART_GAP


def test_heart_beats_after_giving_up_on_errors(run, monkeypatch):
    core, script, events = run([], until="10:01")
    calls = []

    def broken(*a, **k):
        calls.append(1)
        from dfy.llm import LLMError
        raise LLMError("坏了")

    monkeypatch.setattr(core.ds, "turn", broken)
    core.run_until(local(DAY, "11:05"))  # 10:30 心跳那次连着没想成两次、放下；11:00 心跳照样补位
    assert len(calls) >= config.TURN_ATTEMPTS + 1  # 放下以后心跳又叫了她一次


@pytest.fixture
def life():
    """能重启的：同一张事件表上关掉、再起一个 Core（新的 Recorder 从档案折叠）。"""
    logs = []

    class Life:
        def __init__(self, start="10:00"):
            self.clock = SimClock(local(DAY, start))
            self.log = EventLog(":memory:")
            logs.append(self.log)
            self.core = None

        def boot(self, turns, arrivals=(), judge=None):
            if self.core is not None:
                self.core.shutdown("test")
            rec = Recorder(self.log, self.clock)
            self.script = Script(turns)
            self.core = Core(rec, DeepSeek("k", self.clock, rec.model_call, httpx.MockTransport(self.script)),
                             inbox=Inbox(list(arrivals)), persona=lambda: "我是她。", perceiver=judge)
            self.core.boot()
            return self.core

        def until(self, t):
            self.core.run_until(local(DAY, t))
            return list(self.log.all())

    yield Life
    for log in logs:
        log.close()


def test_restart_while_resting_keeps_resting(life):
    w = life()
    w.boot([("", [("quiet", {"minutes": 60})])])
    w.until("10:10")
    w.boot([QUIET])
    events = w.until("10:30")
    boot = [e for e in events if e.kind == ev.BOOT][-1]
    assert not [e for e in events if e.kind == ev.STIMULUS and e.seq > boot.seq]  # 断片那份不把她叫起来
    events = w.until("11:01")
    woke = [e.payload["text"] for e in events if e.kind == ev.STIMULUS and e.seq > boot.seq]
    assert woke and "身体停机维护了一阵" in woke[0] and "到点了，抬头看一眼" in woke[0]


def test_restart_recovers_block_read_when_work_result_has_a_prefix(life):
    w = life()
    core = w.boot([("", [("use", {"block": "搜", "do": "搜", "on": "天气"})])])
    core.rec(ev.MOVE, {"to": "书房电脑", "why": "test"})
    events = w.until("10:01")
    [result] = kinds(events, ev.TOOL_RESULT)
    assert result.payload["content"].startswith("从「书房电脑」回到了自己这边。\n【搜的说明】")

    assert "搜" in w.boot([QUIET]).cards.read
    assert result.payload["read_block"] == "搜"


def test_restart_tells_blackout_with_full_state(life):
    w = life()
    w.boot([QUIET])  # 什么都没做：歇着（不定多久）
    w.until("10:05")
    w.boot([QUIET])
    events = w.until("10:31")  # 歇着时重启接着歇；断片那份跟着 10:30 的心跳一起给
    boot = [e for e in events if e.kind == ev.BOOT][-1]
    text = [e.payload["text"] for e in events if e.kind == ev.STIMULUS and e.seq > boot.seq][0]
    assert "身体停机维护了一阵" in text and "体力" in text and "客户端：" in text


# ---- 他在聊天软件上连着发：等他说完再给她（11-18 他定，dfy/organs/phone.py） ----

def buzzes(events):
    return [e for e in kinds(events, ev.STIMULUS) if "预览" in e.payload["text"]]  # 震了给预览的那种（不算危机反射）


def test_dm_waits_until_he_has_finished(run):
    core, script, events = run([QUIET, QUIET], arrivals=[
        Arrival(local(DAY, "10:00"), "我跟你说"),
        Arrival(local(DAY, "10:00") + timedelta(seconds=10), "今天好累")], until="10:05", judge=Judge())
    b = buzzes(events)
    assert len(b) == 1 and b[0].ts == local(DAY, "10:00") + timedelta(seconds=10)
    assert "手机震了 2 下" in b[0].payload["text"] and "我跟你说" in b[0].payload["text"]
    assert len(kinds(events, ev.MESSAGE_IN)) == 2  # 未读照旧当场记


def test_dm_finished_is_given_at_once(run):
    core, script, events = run([QUIET, QUIET], arrivals=[Arrival(local(DAY, "10:00"), "在吗")],
                               until="10:05", judge=Judge())
    assert [e.ts for e in buzzes(events)] == [local(DAY, "10:00")]


def test_dm_waits_out_the_settle_when_judge_is_down(run):
    core, script, events = run([QUIET, QUIET], arrivals=[Arrival(local(DAY, "10:00"), "在吗")], until="10:05")
    assert [e.ts for e in buzzes(events)] == [local(DAY, "10:00") + config.DM_SETTLE]


def test_dm_she_already_read_is_not_given_again(run):
    core, script, events = run([("", [("use", {"block": "聊天", "do": "看手机"})]), QUIET, QUIET],
                               arrivals=[Arrival(local(DAY, "10:00"), "我跟你说")], until="10:05", judge=Judge())
    assert not buzzes(events)
    assert any("我跟你说" in e.payload["content"] for e in kinds(events, ev.TOOL_RESULT))


# ---- 手上没事就歇着（不另有 rest：一轮做完、话说完了就歇，回体力） ----

def test_a_quiet_round_rests_and_the_heart_still_beats(run):
    core, script, events = run([QUIET, QUIET], until="10:31")
    acts = [e.payload for e in kinds(events, ev.ACT)]
    assert acts[:2] == [{"act": "rest", "why": "self"}, {"act": "up", "why": "beat"}]
    beat = stimuli(events)[1]
    assert "歇了" in beat and "体力" in beat and core.state.feel.vigor > 50  # 安静待着就是歇着，回体力


def test_rest_without_minutes_lasts_until_something_comes(run):
    core, script, events = run([("", [("quiet", {})]), QUIET],
                               arrivals=[Arrival(local(DAY, "10:10"), "在吗")], until="10:12", judge=Judge())
    ups = [e for e in kinds(events, ev.ACT) if e.payload["act"] == "up"]
    assert ups[0].payload["why"] == "woke" and ups[0].ts == local(DAY, "10:10")


def test_while_chatting_his_reply_is_read_for_her_even_resting(run):
    # 接上客户端：她那句"好呀"要真说出去了才算正在聊
    core, script, events = run([("好呀", [("quiet", {})]), QUIET],
                               arrivals=[Arrival(local(DAY, "10:02"), "那你呢")], until="10:03", judge=Judge(),
                               client=True)
    told = [t for t in stimuli(events) if "那你呢" in t]
    assert told and "直接看到了" in told[0]  # 歇着也算人在：正在聊时身体直接读给她，不只给预览


def test_the_body_wakes_her_once_sleep_has_given_all_it_can(run, monkeypatch):
    # 睡觉最多把体力、精力送回 FEEL_SLEEP_CAP：两根都到了就是睡够了，她自己醒；不用睡前定睡多久（11-22 他定）
    monkeypatch.setattr(config, "FEEL_SLEEP_CAP", 52.0)  # 从 50 睡半个多小时两根就都到了：按小睡醒
    monkeypatch.setattr(config, "FEEL_ENERGY_SLEEP_PER_HOUR", 3.2)  # 半个多小时是照这个回法算的
    core, script, events = run([("", [("sleep", {})]), QUIET], until="12:00")
    acts = [e.payload for e in kinds(events, ev.ACT)]
    assert acts[:2] == [{"act": "sleep", "why": "self"}, {"act": "up", "why": "full"}]
    assert kinds(events, ev.TOOL_RESULT)[0].payload["content"] == "睡下了。"
    up = next(e for e in kinds(events, ev.ACT) if e.payload["act"] == "up")
    assert timedelta(minutes=30) < up.ts - kinds(events, ev.ACT)[0].ts < timedelta(minutes=45)
    woke = next(t for t in stimuli(events) if "小睡了" in t)
    assert "身体" not in woke.split("。")[1] and "不是你选的" not in woke  # 睡够了醒来是她自己的事：只说睡了多久


def test_a_long_sleep_ends_when_she_has_slept_enough_even_before_the_alarm(run):
    # 定了闹钟、没到点就睡够了：照样自己醒。睡满了三小时的走大睡那条路（先整理），那一份里只说睡了多久
    core, script, events = run([("", [("sleep", {"minutes": 600})]), QUIET], until="16:00")
    slept, tidy = [e for e in kinds(events, ev.ACT) if e.payload["act"] in ("sleep", "tidy")][:2]
    assert tidy.payload == {"act": "tidy", "why": "big"}
    assert timedelta(hours=3) < tidy.ts - slept.ts < timedelta(hours=6)  # 定的是 10 小时
    assert not any("不是你选的" in t or "叫醒" in t for t in stimuli(events))


def test_sleep_is_refused_when_both_needles_are_already_at_its_cap(run, monkeypatch):
    monkeypatch.setattr(config, "FEEL_SLEEP_CAP", 40.0)  # 一开始两根都是 50：已经在睡觉能回到的头上面
    core, script, events = run([("", [("sleep", {"minutes": 480})]), QUIET], until="10:10")
    assert not [e for e in kinds(events, ev.ACT) if e.payload["act"] == "sleep"]
    said = [e.payload["content"] for e in kinds(events, ev.TOOL_RESULT)]
    assert said == ["sleep 没做：不困也不累，睡不着。"]


def test_full_vigor_idles_instead_of_resting_again(run, monkeypatch):
    """体力满了：安静待着就是闲着，不每个 CORE_TICK 被叫起来又歇下。"""
    core, script, events = run([QUIET] * 60, until="23:00")  # 从 50 歇到满：越近满回得越慢，要大半天
    assert core.state.feel.vigor >= 99 and core.doing().name == "WORK"
    last_hour = [e for e in kinds(events, ev.TURN) if e.ts > local(DAY, "22:00")]
    assert len(last_hour) <= 2  # 歇满以后一小时只被心跳叫两次


def test_full_vigor_quiet_minutes_still_looks_up_on_time(run):
    """体力满了歇不下去：醒着安静待着，quiet 定的点照样叫她。"""
    core, script, _ = run([QUIET] * 60, until="23:00")
    assert core.state.feel.vigor >= 99
    script.turns[:] = [("", [("quiet", {"minutes": 5})])]
    core._q.add("[23:00:00] 叫她想一轮")
    core.run_until(local(DAY, "23:10"))
    events = list(core.rec.log.all())
    assert not [e for e in kinds(events, ev.ACT) if e.ts >= local(DAY, "23:00") and e.payload["act"] == "rest"]
    idles = [e for e in kinds(events, ev.ACTION_START) if e.payload["action"] == "idle" and e.payload["until"]]
    assert idles
    looked = [e for e in kinds(events, ev.STIMULUS) if "到点了，抬头看一眼" in e.payload["text"]]
    assert looked and looked[-1].ts == local(DAY, "23:05")



# ---- 病了、两个会一直转下去的地方（11-18） ----

def _heal_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("heal_script", config.ROOT / "scripts" / "heal.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sick_stops_her_until_he_lets_her_go(run):
    core, script, events = run([QUIET, QUIET, QUIET], arrivals=[Arrival(local(DAY, "10:05"), "在吗")],
                               until="10:01", judge=Judge(sick=True))
    core._force(local(DAY, "10:01"), feelmod.REST)  # 体力到头、判断接口判她拉不回正常：直接停下
    assert core.state.sick is not None and core.doing().name == "SICK"
    core.run_until(local(DAY, "10:40"))  # 病着的时候，普通私信只进未读
    turns = [e for e in core.rec.log.all() if e.kind == ev.TURN]
    assert len(turns) == 1 and core.state.sick is not None
    told = _heal_script().heal(core.rec.log, local(DAY, "10:40"), "看过了，是数调得太快", who="他")
    core.run_until(local(DAY, "10:41"))
    assert core.state.sick is None
    after = [e.payload["text"] for e in core.rec.log.all() if e.kind == ev.STIMULUS and e.ts >= local(DAY, "10:40")]
    assert after[0].startswith(told) and "他来看过了：看过了，是数调得太快" in told and "体力到头了" in told
    assert "手机上有 1 条他的消息还没看" in after[0]  # 病着时私信只进未读；放开那一条后面跟着完整状态，照实报


def test_failed_sends_do_not_keep_waking_her(run):
    from dfy.outbox import SendError

    def down(text, image=None):
        raise SendError("Discord 没连上")

    core, script, events = run([("早", []), ("早？", []), ("早！", [])], until="10:05", sender=down)
    turns = kinds(events, ev.TURN)
    assert len(turns) == 1  # 没发出去的回执附带着给，不另叫她：不会"说→发不出去→叫醒→再说"一直转


def test_a_new_session_clears_seen_pictures_nobody_touched_for_a_week(tmp_path):
    """过眼的图（群里的、工具交回的，11-29）开新一段时清：一周没碰过的删掉，这一周存过、看过的留着；别处的不动。"""
    import os
    import time

    from .test_pet import HERE, QUIET, Body

    seen = tmp_path / config.SEEN_IMAGES
    seen.mkdir(parents=True)
    old, fresh, his = seen / "old.png", seen / "fresh.png", tmp_path / "his.png"
    for path in (old, fresh, his):
        path.write_bytes(b"x")
    week = time.time() - config.SEEN_IMAGES_KEEP.total_seconds() - 60
    for path in (old, his):
        os.utime(path, (week, week))
    Body([QUIET], HERE, images_dir=tmp_path).run("10:05")
    assert not old.exists() and fresh.exists() and his.exists()


def test_each_stimulus_brings_its_own_pictures_when_given(tmp_path):
    """排着的两份各带一张图，一轮给一份：每一轮带的就是那一份自己的图，后一份的图不跟着前一轮走、也不丢。"""
    from dfy.kernel.stimuli import Level
    from dfy.speech import stamp

    from .test_pet import HERE, QUIET, Body, at

    (tmp_path / config.PEEK_IMAGES).mkdir(parents=True)
    for name in ("a.png", "b.png"):
        Image.new("RGB", (8, 8)).save(tmp_path / config.PEEK_IMAGES / name)
    b = Body([QUIET, QUIET, QUIET], HERE, images_dir=tmp_path)
    for name in ("a.png", "b.png"):
        b.core._offer(stamp(at("10:00"), f"送来一份 {name}"), Level.PLAIN,
                      images=[{"file": name, "type": "image/png", "dir": config.PEEK_IMAGES}])
    b.run("10:05")
    given = [(e.payload.get("images") or []) for e in b.events(ev.STIMULUS) if "送来一份" in e.payload["text"]]
    assert [[x["file"] for x in g] for g in given] == [["a.png"], ["b.png"]]
