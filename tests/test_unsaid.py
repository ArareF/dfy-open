"""没说出口（第 8 节，11-05）：正文是空的就要去歇（rest；11-14 以前是 wait），思考里却打算对他说话，身体先照实告诉她一次。
问的是判断接口（dfy/core/judge.py 的 UNSAID），挂了、拿不准一律按"否"（不提醒）；材料截尾、拿不准按否在
tests/test_core_judge.py。"""

import json

from dfy import events as ev
from dfy.core import feel as feelmod
from dfy.core import hand, life
from dfy.llm import LLMError
from dfy.simworld import fake_completion

def rig_at(awake_at, **kw):
    rig = awake_at("09:00", **kw)
    rig.awake.boot()
    out = rig.awake._q.ready()  # 醒来那一条算给过了：还有没给她的事时歇不下去
    rig.awake.rec(ev.STIMULUS, {"text": "；".join(x.text for x in out), "took": [x.id for x in out]})
    return rig


class _Turns:
    """按轮返回 (正文, 思考, 工具调用列表)，同时记下每次发给模型的请求体。"""

    def __init__(self, steps):
        self.steps = list(steps)
        self.bodies = []
        self.n = 0

    def respond(self, body):
        self.bodies.append(body)
        content, reasoning, calls = self.steps.pop(0) if self.steps else ("", "嗯。", [])
        msg = {"role": "assistant", "content": content, "reasoning_content": reasoning}
        if calls:
            tcs = []
            for name, args in calls:
                self.n += 1
                tcs.append({"id": f"c{self.n}", "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}})
            msg["tool_calls"] = tcs
        return fake_completion(msg)


def rest(rig):
    rig.awake._quiet(rig.clock.now(), said=rig.awake._round.said)


def turn(rig, said, thought):
    """这一轮的正文有没有话、思考写了什么（主循环想完一轮时记下的那两样）。"""
    rig.awake._round = life.Round(said=said, thought=thought)


def up(rig):
    rig.awake._act({"act": "up", "why": "done"})


def resting(rig):
    return rig.awake.state.feel.mode == feelmod.REST


def senses(rig):
    return [e.payload for e in rig.events(ev.SENSE) if e.payload.get("question") == "unsaid"]


def test_told_once_then_really_rests(awake_at):
    rig = rig_at(awake_at)
    turn(rig, False, "【想说】知道了 qq那边我不出声")
    rest(rig)
    assert not resting(rig) and senses(rig)[0]["yes"] is True
    rig.awake.rec(ev.STIMULUS, {"text": life.UNSAID, "took": [x.id for x in rig.awake._q.ready()]})
    turn(rig, False, "【想说】知道了 qq那边我不出声")  # 听完了还是不说
    rest(rig)
    assert resting(rig) and len(senses(rig)) == 1


def test_not_asked_when_it_spoke_or_has_no_thought(awake_at):
    rig = rig_at(awake_at)
    turn(rig, True, "【想说】这就说")
    rest(rig)
    up(rig)
    turn(rig, False, "  ")
    rest(rig)
    assert not senses(rig)


def test_silence_on_purpose_is_left_alone(awake_at):
    rig = rig_at(awake_at)
    turn(rig, False, "他发了个表情，不用回。")
    rest(rig)
    assert resting(rig) and senses(rig)[0]["yes"] is False


def test_judge_down_never_blocks(awake_at, monkeypatch):
    rig = rig_at(awake_at)

    def down(state, questions):
        raise LLMError("挂了")

    monkeypatch.setattr(rig.awake.judge.perceiver, "ask", down)
    turn(rig, False, "【想说】知道了")
    rest(rig)
    assert resting(rig) and senses(rig)[0]["yes"] is False and "挂了" in senses(rig)[0]["error"]


def test_a_quiet_round_is_told_once_too(awake_at):
    """正文空着、什么都没调的一轮：先提醒一次；下一轮还是不说就歇着，不再反复问。"""
    rig = rig_at(awake_at)
    now = rig.clock.now()
    turn(rig, False, "【想说】好呀")
    rig.awake._quiet(now, said=False)
    assert not resting(rig) and any(life.UNSAID in x for x in rig.awake._q.stims())
    rig.awake.rec(ev.STIMULUS, {"text": life.UNSAID, "took": [x.id for x in rig.awake._q.ready()]})
    turn(rig, False, "【想说】好呀")
    rig.awake._quiet(now, said=False)
    assert resting(rig) and rig.awake.state.activity == "rest" and len(senses(rig)) == 1


def test_quiet_only_round_still_triggers_unsaid(awake_at):
    """调了「安静」（quiet）但正文空着、思考里却打算对他说话：兜底不再让路，照样提醒一次。"""
    rig = rig_at(awake_at)
    rig.world.agent = _Turns([("", "【想说】没歇，一直看着呢。", [(hand.QUIET, {})])])
    rig.awake._q.add("你在吗")
    rig.awake._think(rig.clock.now())
    assert rig.awake._told_unsaid is True
    assert any(life.UNSAID in x for x in rig.awake._q.stims())
    assert senses(rig)[0]["yes"] is True


def test_face_to_face_retry_disables_tools_once(awake_at):
    """面对面时，提醒有话没说后的那一轮带 tool_choice='none'（tools 照原样发）；说完下一轮恢复不带。"""
    rig = rig_at(awake_at, client=True, there=True)
    agent = _Turns([
        ("", "【想说】没歇，一直看着呢。", [(hand.QUIET, {})]),
        ("没歇，一直看着呢。", "直接说出口。", []),
        ("嗯。", "正常回一句。", []),
    ])
    rig.world.agent = agent
    now = rig.clock.now()
    rig.awake._q.add("你是不是进入休歇了")
    rig.awake._think(now)  # 第一轮：光想不说 → 触发 UNSAID
    rig.awake._think(now)  # 第二轮：面对面重说 → 带 tool_choice="none"
    rig.awake._q.add("听到了")
    rig.awake._think(now)  # 第三轮：恢复正常 → 不带 tool_choice
    assert "tool_choice" not in agent.bodies[0]
    assert agent.bodies[1].get("tool_choice") == "none"
    assert agent.bodies[1]["tools"] == hand.schemas()
    assert "tool_choice" not in agent.bodies[2]
    assert rig.awake._told_unsaid is False
    turns = rig.events(ev.TURN)
    assert "tool_choice" not in turns[0].payload
    assert turns[1].payload.get("tool_choice") == "none"
    assert "tool_choice" not in turns[2].payload


def test_retry_keeps_tools_when_not_face_to_face_or_tidying(awake_at):
    """不在面对面，或者正在整理时，即使刚提醒过也不带 tool_choice='none'。"""
    away = rig_at(awake_at, client=True, there=False)
    away.world.agent = away_agent = _Turns([("嗯。", "嗯。", [])])
    away.awake._told_unsaid = True
    away.awake._think(away.clock.now())
    assert "tool_choice" not in away_agent.bodies[0]

    tidying = rig_at(awake_at, client=True, there=True)
    tidying.world.agent = tidy_agent = _Turns([("", "整理。", [(hand.TIDY, {})])])
    tidying.awake._act({"act": "tidy", "why": "self"})
    tidying.awake._told_unsaid = True
    tidying.awake._think(tidying.clock.now())
    assert "tool_choice" not in tidy_agent.bodies[0]


def test_empty_retry_enters_idle_without_re_reminding(awake_at):
    """提醒后重说那一轮还是空的：歇着、清掉 _told_unsaid，不再反复提醒。"""
    rig = rig_at(awake_at, client=True, there=True)
    agent = _Turns([
        ("", "【想说】好呀", [(hand.QUIET, {})]),
        ("", "【想说】好呀", []),
    ])
    rig.world.agent = agent
    now = rig.clock.now()
    rig.awake._q.add("回我一句")
    rig.awake._think(now)
    assert rig.awake._told_unsaid is True and len(senses(rig)) == 1
    rig.awake._think(now)
    assert agent.bodies[1].get("tool_choice") == "none"
    assert rig.awake.state.activity == "rest"
    assert rig.awake._told_unsaid is False
    assert not any(life.UNSAID in x for x in rig.awake._q.stims())
    assert len(senses(rig)) == 1
