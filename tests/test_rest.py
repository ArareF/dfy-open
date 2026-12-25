"""今日已经发生和歇：整理（tidy）时一条条记（note what=今日已经发生），
再调一次 tidy 整理完，结束这段会话、带着它开新的一段；整理时正文不说出口，来了什么攒着、整理完再给；大睡醒来前那次整理
看今日已经发生加上它之后的事，整理完清空。歇（rest）不动会话：当面说的、手机上的都叫得醒她，危机照常反射。
回放一致；写下的今日已经发生带进下一段；write_today 的规矩照旧（一条条加、删要点名写理由、并进哪条要核对）。

整理是她自己调 tidy、脑子满了身体强制整理、
睡够了醒来前整理（tests/test_core_life.py）；整理想到上限、一轮什么都不调、重启时正在整理、危机打断整理在 tests/test_night.py。"""

import json
import threading
from datetime import timedelta
from pathlib import Path

import pytest

from dfy import config, prompting
from dfy import events as ev
from dfy.core import hand
from dfy.inbox import Arrival
from dfy.replay import replay
from dfy.simworld import fake_completion, local
from dfy.state import fold
from dfy.tools import night as nighttools, rest as resttools

from .conftest import DAY, AwakeRig
from .hands import Hands

TODAY = "早上他说今天要加班；下午他说累，我回了他。"  # 整理时记的一条
PERSONA = "我是测试用的它。"
PC = "书房电脑"
QUIET = ("", [])  # 想过了，没话说，什么都不调


class Turns:
    """替掉假大脑（rig.world.agent）：一轮一个 (正文, [(她手上的名字, 参数)])，用完了是安静的一轮。
    think：每轮想多久（模拟时钟往前走，测想的时候来了事）。bodies 记下每次请求体。"""

    def __init__(self, clock, turns, think=timedelta(0)):
        self.clock, self.turns, self.think = clock, list(turns), think
        self.bodies = []
        self.n = 0

    def respond(self, body):
        self.bodies.append(body)
        if self.think:
            self.clock.wait_until(self.clock.now() + self.think, threading.Event())
        content, calls = self.turns.pop(0) if self.turns else QUIET
        tool_calls = []
        for name, args in calls:
            self.n += 1
            tool_calls.append({"id": f"t{self.n}", "type": "function",
                               "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}})
        msg = {"role": "assistant", "content": content, "reasoning_content": "嗯。"}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        return fake_completion(msg)


def scripted(rig, turns, think=timedelta(0)) -> Turns:
    """这台身体接下来照 turns 想（危机、他说完没有照旧问假的判断接口，dfy/simworld.py 的 _perceive）。"""
    rig.world.agent = Turns(rig.clock, turns, think)
    return rig.world.agent


def core_hands(now):
    """直接调工具的手，档案里记着内核开过（state.feel.on）：工具按现在的处境说话。"""
    h = Hands(now)
    h.seed(local(DAY, "00:00"), ev.BOOT, {"downtime_seconds": None, "activity": None, "body": config.CORE_BODY})
    return h


def tidying(h, when, why="self"):
    """让手处在整理里（act tidy）：今日已经发生、学到的这会儿能记。"""
    return h.seed(when, ev.ACT, {"act": "tidy", "why": why})


def said(hhmm, text):
    """他在电脑前当面说的一句（不是手机上的消息）。"""
    return Arrival(local(DAY, hhmm), text, device=PC, say_id=f"s-{hhmm}")


def first(events, kind, pred=lambda e: True, after=0):
    return next(e for e in events if e.kind == kind and e.seq > after and pred(e))


def between(events, kind, a, b):
    return [e for e in events if e.kind == kind and a.seq < e.seq < b.seq]


def act(name):
    return lambda e: e.payload["act"] == name


NOTE_TODAY = ("note", {"what": "今日已经发生", "with": {"add": [TODAY]}})
TIDY = ("tidy", {})


# ---- 整理时记，整理完开新的一段 ----

def test_tidy_writes_today_and_the_new_session_carries_it(awake_at):
    rig = awake_at("09:00")
    scripted(rig, [("", [TIDY]), ("先把这段记下来。", [NOTE_TODAY]), ("", [TIDY])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "09:30"))
    events = rig.events()
    start = first(events, ev.ACT, act("tidy"))
    assert start.payload == {"act": "tidy", "why": "self"}
    told = first(events, ev.TOOL_RESULT, lambda e: e.payload["name"] == "tidy").payload["content"]
    assert told.startswith("先停下来整理一下：") and "现在的今日已经发生：\n还没有。" in told and "note" in told
    # 记成了：一条条加，编号从 1 数；覆盖到写下时最新的那条
    today = first(events, ev.TODAY)
    assert today.payload == {"add": [{"id": 1, "text": TODAY}], "drop": [], "upto": today.seq - 1}
    end = first(events, ev.SESSION_END, after=today.seq)
    assert end.payload == {"why": "tidy", "tidy": "self"}
    new = first(events, ev.SESSION_START, after=end.seq)
    assert new.ts == end.ts
    system = new.payload["system"]
    assert f"- 09:00 记：{TODAY}" in system and "[1]" not in system
    assert system.index("# 长期记忆") < system.index("# 学到的") < system.index("# 今日已经发生（10-24") \
        < system.index("# 世界")
    assert "# 今日已经发生" not in rig.events(ev.SESSION_START)[0].payload["system"]
    assert "刚整理过，眼前的细节放下了" in first(events, ev.STIMULUS, after=new.seq).payload["text"]
    assert not rig.events(ev.MESSAGE_OUT)  # 整理时的正文留在心里，不说出去
    s = rig.awake.state
    assert [x.text for x in s.today] == [TODAY] and s.today_upto == today.seq - 1 and s.tidy is None
    assert s.session.seq == new.seq
    assert fold(rig.log.all()) == s


def test_messages_while_tidying_wait_until_it_is_done(awake_at):
    """整理时他发来消息：先攒着，整理那几轮不混进来、身体也不替她读（整理不算在聊）；整理完开了新的一段才给她。"""
    rig = awake_at("09:00", arrivals=[Arrival(local(DAY, "09:03"), "吃了吗")])
    scripted(rig, [("", [TIDY]), ("", [NOTE_TODAY]), ("", [TIDY])], think=timedelta(minutes=2))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "09:20"))
    events = rig.events()
    start, today = first(events, ev.ACT, act("tidy")), first(events, ev.TODAY)
    end = first(events, ev.SESSION_END, after=today.seq)
    msg = first(events, ev.MESSAGE_IN)
    assert start.seq < msg.seq < today.seq
    assert not [e for e in between(events, ev.STIMULUS, start, end) if "吃了吗" in e.payload["text"]]
    assert not between(events, ev.READ, start, end)
    told = [e for e in events if e.kind == ev.STIMULUS and e.seq > end.seq and "预览：「吃了吗」" in e.payload["text"]]
    assert told and told[0].ts == end.ts


def test_first_message_of_the_new_session_is_the_full_state_even_with_things_held(awake_at):
    """整理完开新的一段：第一条是完整状态，整理时攒着的跟着它一起给。"""
    rig = awake_at("09:00", arrivals=[Arrival(local(DAY, "09:03"), "吃了吗")])
    scripted(rig, [("", [TIDY]), ("", [NOTE_TODAY]), ("", [TIDY])], think=timedelta(minutes=2))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "09:20"))
    events = rig.events()
    new = rig.events(ev.SESSION_START)[1]
    hello = first(events, ev.STIMULUS, after=new.seq).payload["text"]
    assert "刚整理过" in hello and "体力" in hello and "预览：「吃了吗」" in hello


# ---- 歇：不动会话，有事就叫得醒 ----

def test_a_word_face_to_face_wakes_her_from_a_rest(awake_at):
    rig = awake_at("09:00", rest_at=9, rest_minutes=30, arrivals=[said("09:15", "在吗")])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "09:17"))
    events = rig.events()
    rest = first(events, ev.ACT, act("rest"))
    assert rest.payload == {"act": "rest", "minutes": 30, "why": "self"}
    assert first(events, ev.TOOL_RESULT, lambda e: e.payload["name"] == "quiet").payload["content"] == "安静待着，30 分钟后再抬头看一眼。"
    up = first(events, ev.ACT, act("up"), after=rest.seq)
    assert up.payload["why"] == "woke" and up.ts == local(DAY, "09:15")
    told = first(events, ev.STIMULUS, after=up.seq).payload["text"]
    assert "回过神来" not in told and "「在吗」" in told
    # 歇不整理、不动会话：还是原来那一段
    assert not rig.events(ev.TODAY) and not rig.events(ev.SESSION_END) and len(rig.events(ev.SESSION_START)) == 1
    assert fold(rig.log.all()) == rig.awake.state


# ---- 大睡醒来前那次整理 ----

def test_big_tidy_reads_today_and_what_came_after_then_clears_it(awake_at):
    rig = awake_at("09:00", arrivals=[Arrival(local(DAY, "09:05"), "刚开完会")])
    scripted(rig, [("", [TIDY]), ("", [NOTE_TODAY]), ("", [TIDY]),
                   ("", [("rest", {"minutes": 60})]),  # 新的一段：歇着等他
                   ("", [("use", {"block": "聊天", "do": "看手机"})]),
                   ("辛苦了", [("sleep", {"minutes": 240})]),
                   ("", [TIDY])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "13:30"))
    events = rig.events()
    big = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    told = first(events, ev.STIMULUS, after=big.seq).payload["text"]
    assert "睡了一大觉" in told
    assert f"今日已经发生（整理时一条条记的）：\n- 09:00 记：{TODAY}" in told and "那之后做过的事" in told
    assert "上次整理以后做过的事" not in told and "白天删掉的" not in told  # 白天没删过
    after = told.split("那之后做过的事", 1)[1].split("到期的", 1)[0]
    assert "看手机" in after and "#" not in after  # 做过的事不带编号（11-27）
    assert "和他：他发来 1 条" in told  # 09:05 那条在今日已经发生之后
    # 整理完清空：起来以后新的一段系统提示里不再有
    tidy = first(events, ev.MEMORY_TIDY, after=big.seq)
    assert [x.text for x in fold(e for e in events if e.seq < tidy.seq).today] == [TODAY]
    assert fold(e for e in events if e.seq <= tidy.seq).today == ()
    morning = first(events, ev.SESSION_START, after=tidy.seq)
    assert "# 今日已经发生" not in morning.payload["system"]
    assert rig.awake.state.today == () and rig.awake.state.today_at is None


def test_big_tidy_without_today_lists_everything_since_the_last_tidy(awake_at):
    rig = awake_at("10:00")
    scripted(rig, [("", [("sleep", {"minutes": 240})])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "14:05"))
    big = first(rig.events(), ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    told = first(rig.events(), ev.STIMULUS, after=big.seq).payload["text"]
    assert "上次整理以后做过的事" in told and "今日已经发生（" not in told


# ---- 回放、下一段 ----

def test_a_day_with_a_rest_and_a_big_sleep_replays_with_zero_divergence(tmp_path):
    arrivals = [Arrival(local(DAY, "09:15"), "在吗"), Arrival(local(DAY, "12:00"), "刚开完会")]
    rig = AwakeRig(local(DAY, "09:00"), arrivals=arrivals, db=tmp_path / "e.db", persona=lambda: PERSONA,
                   rest_at=9, rest_minutes=30)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "08:00", days=1))
    acts = [e.payload for e in rig.events(ev.ACT)]
    assert {"act": "rest", "minutes": 30, "why": "self"} in acts and {"act": "tidy", "why": "big"} in acts
    assert rig.events(ev.MEMORY_TIDY)
    r = replay(rig.log, reason="测试回放", persona=lambda: PERSONA, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert r.compared == r.total and not r.prompt_changes and not r.truncated
    rig.log.close()


@pytest.mark.parametrize("how", ["face", "phone"])
def test_a_rest_with_a_message_replays_with_zero_divergence(tmp_path, how):
    """歇着时他当面说了话、或者手机上来了消息：都把她叫起来，回放都不分叉。"""
    came = said("09:03", "在吗") if how == "face" else Arrival(local(DAY, "09:03"), "在吗")
    rig = AwakeRig(local(DAY, "09:00"), arrivals=[came], db=tmp_path / "e.db",
                   persona=lambda: PERSONA, rest_at=9, rest_minutes=30)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:00"))
    ups = [e.payload for e in rig.events(ev.ACT) if e.payload["act"] == "up"]
    assert ups and ups[0]["why"] == "woke"
    r = replay(rig.log, reason="测试回放", persona=lambda: PERSONA, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert r.compared == r.total
    rig.log.close()


def test_what_she_noted_today_opens_the_next_session():
    rig = AwakeRig(local(DAY, "09:00"))
    scripted(rig, [("", [TIDY]), ("", [NOTE_TODAY]), ("", [TIDY])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "09:30"))
    [end] = rig.events(ev.SESSION_END)
    assert end.payload["why"] == "tidy" and end.payload["tidy"] == "self"
    [today] = rig.events(ev.TODAY)
    assert [(x["id"], x["text"]) for x in today.payload["add"]] == [(1, TODAY)] and today.payload["upto"] == today.seq - 1
    assert "# 今日已经发生" in rig.events(ev.SESSION_START)[-1].payload["system"]
    rig.log.close()


def test_today_is_said_as_noted_while_tidying():
    h = core_hands(local(DAY, "15:00"))
    tidying(h, local(DAY, "14:59"))
    h.call("write_today", add=["上午看了猫"])
    assert "歇下来" not in resttools.system_text(h.state)
    assert "歇下来" not in h.call("recall", query="看了猫")
    h.log.close()


# ---- write_today 的规矩（现在是 note what=今日已经发生，整理时才记） ----

def test_write_today_rules():
    h = core_hands(local(DAY, "10:00"))
    assert h.call("write_today", add=["今天"]) == "write_today 没做：今日已经发生在整理时记，这会儿不用记。"
    tidying(h, local(DAY, "09:59"))
    assert h.call("write_today", add=["  "]) == "write_today 没做：什么也没写。"
    assert h.call("write_today", text="整段") == "write_today 没做：没有这些参数：text"  # 旧的整段写法
    assert h.state.today == ()
    before = h.log.last().seq
    assert h.call("write_today", add=[" 上午看了猫。 ", "他给我起了名字"]) == "写好了，整理完眼前的细节就放下了。"
    assert [(x.id, x.text) for x in h.state.today] == [(1, "上午看了猫。"), (2, "他给我起了名字")]
    assert h.state.today_upto == before
    tidying(h, local(DAY, "10:01"), why="big")  # 大睡那次整理：整理完今日已经发生就清空了，不记
    assert h.call("write_today", night=True, add=["x"]) == (
        "write_today 没做：大睡那次整理完今日已经发生就清空了，这次不记；要留下的记进长期记忆、学到的这几份。")
    h.log.close()


def test_write_today_keeps_what_is_not_dropped_and_drop_needs_a_reason():
    # 10-30：早上记的名字下午整段重写时被漏掉。现在没点名的原样留着，删要写理由，删掉的大睡那次整理看得到
    h = core_hands(local(DAY, "15:00"))
    h.seed(local(DAY, "09:00"), ev.TODAY, {"add": [{"id": 1, "text": "他给我起了名字：小雨あめ"},
                                                  {"id": 2, "text": "早上走了河边"}], "drop": [], "upto": 1})
    tidying(h, local(DAY, "14:59"))
    # 删哪一条写那条里的一段原话（11-27 起不写编号）
    assert h.call("write_today", drop=[{"which": "河边"}]) == "write_today 没做：删「早上走了河边」那条要写为什么。"
    assert h.call("write_today", drop=[{"which": "尾道", "why": "x"}]) == "write_today 没做：没有写着「尾道」的一条。"
    assert len(h.state.today) == 2
    assert h.call("write_today", add=["下午看了尾道"], drop=[{"which": "河边", "why": "走路的事写进册子了", "into": 0}]) == \
        "写好了，整理完眼前的细节就放下了。"
    assert [(x.id, x.text) for x in h.state.today] == [(1, "他给我起了名字：小雨あめ"), (3, "下午看了尾道")]
    assert [(x.id, why) for x, why in h.state.today_dropped] == [(2, "走路的事写进册子了")]
    shown = resttools.system_text(h.state)
    assert "- 09:00 记：他给我起了名字：小雨あめ\n- 15:00 记：下午看了尾道" in shown
    told = nighttools.material(h, local(DAY, "23:30"), when="整理时")["today"]  # 大睡那次整理给的材料（dfy/core/life.py 的 _tidy_text）
    assert "- 09:00 记：他给我起了名字：小雨あめ" in told
    assert "白天删掉的（和当时写的理由）：\n- 09:00 记：早上走了河边——删掉：走路的事写进册子了" in told
    h.log.close()


def test_merging_must_name_the_item_it_goes_into():
    # 11-09：一次删了 30 条、理由都写"并进夜里那一条"，那条却没写，11-08 一整晚当面的事就这么丢了。
    # 现在每条删的都要说并进这次 add 的第几条（0 = 就此删掉），身体核对那条真写了，不然整次不收
    h = core_hands(local(DAY, "15:00"))
    h.seed(local(DAY, "09:00"), ev.TODAY, {"add": [{"id": 1, "text": "折纸船"}, {"id": 2, "text": "看他下棋"},
                                                  {"id": 3, "text": "早上走了河边"}], "drop": [], "upto": 1})
    tidying(h, local(DAY, "14:59"))
    assert h.call("write_today", add=["下午"], drop=[{"which": "纸船", "why": "并进夜里那一条"}]) == \
        "write_today 没做：删「折纸船」那条要写 into：并进这次 add 的第几条（从 1 数），不并进哪条、就此删掉写 0。"
    assert h.call("write_today", add=["下午", "  "], drop=[{"which": "纸船", "why": "并进夜里那一条", "into": 2}]) == \
        ("write_today 没做：「折纸船」那条说并进 add 的第 2 条，可这次 add 里没有第 2 条（只写了 1 条；已经记下的条目改不了，"
         "要并就把它也删了，在 add 里写一条合起来的）。")
    assert len(h.state.today) == 3
    assert h.call("write_today", add=["下午看了尾道", "晚上：折纸船、看他下棋"],
                  drop=[{"which": "折纸船", "why": "并进晚上", "into": 2}, {"which": "下棋", "why": "并进晚上", "into": 2},
                        {"which": "河边", "why": "用不上了", "into": 0}]) == "写好了，整理完眼前的细节就放下了。"
    assert [(x.id, x.text) for x in h.state.today] == [(4, "下午看了尾道"), (5, "晚上：折纸船、看他下棋")]
    [written] = [e for e in h.log.all() if e.kind == ev.TODAY][-1:]
    assert written.payload["drop"] == [{"id": 1, "why": "并进晚上", "into": 5}, {"id": 2, "why": "并进晚上", "into": 5},
                                       {"id": 3, "why": "用不上了"}]
    h.log.close()


def test_restore_puts_dropped_items_back_silently(tmp_path):
    # 误删的从"白天删掉的"挪回今日已经发生：原文、记下的时间、编号不变，按编号排；夜里不再当删掉的给它看；不写调阅留痕
    h = Hands(local(DAY, "15:00"))
    h.seed(local(DAY, "09:00"), ev.TODAY, {"add": [{"id": 1, "text": "折纸船"}, {"id": 2, "text": "看他下棋"},
                                                  {"id": 3, "text": "早上走了河边"}], "drop": [], "upto": 1})
    h.seed(local(DAY, "12:00"), ev.TODAY, {"add": [{"id": 4, "text": "中午"}],
                                           "drop": [{"id": 1, "why": "并进夜里"}, {"id": 3, "why": "用不上了"}], "upto": 2})
    upto = h.state.today_upto
    with pytest.raises(ValueError, match=r"\[2\]"):
        resttools.restore(h.log, local(DAY, "15:00"), [1, 2], "查")
    back = resttools.restore(h.log, local(DAY, "15:00"), [1], "删的时候说并进夜里，那条没写")
    assert [(x.id, x.text) for x in back] == [(1, "折纸船")]
    h.rec.sync()
    assert [(x.id, x.text, x.at) for x in h.state.today] == [(1, "折纸船", local(DAY, "09:00")), (2, "看他下棋", local(DAY, "09:00")),
                                                            (4, "中午", local(DAY, "12:00"))]
    assert [(x.id, why) for x, why in h.state.today_dropped] == [(3, "用不上了")]
    assert h.state.today_upto == upto
    assert h.log.last_of(ev.ACCESS) is None  # 静默恢复，不写 ev.ACCESS
    h.log.close()


def test_old_whole_today_folds_into_one_item():
    # 10-31 以前的档案：每次整段替换，折叠成一条，换掉之前的全部
    h = Hands(local(DAY, "15:00"))
    h.seed(local(DAY, "09:00"), ev.TODAY, {"text": "上午那版", "upto": 1})
    h.seed(local(DAY, "14:00"), ev.TODAY, {"text": "下午那版", "upto": 2})
    assert [(x.id, x.text) for x in h.state.today] == [(1, "下午那版")] and h.state.today_dropped == ()
    h.log.close()


def test_nothing_says_rest_in_order_to_write():
    # 11-06：它一天歇十几次，多半是为了记笔记。记东西是整理的事：歇的说法、世界说明里歇那一条都不提记
    quiet = hand.SPEC[hand.QUIET].describe
    world = (Path(prompting.__file__).parent / "prompts" / "world_core.md").read_text(encoding="utf-8")
    resting = next(line for line in world.splitlines() if line.startswith("- 歇："))
    for text in (quiet, resting):
        assert "记" not in text and "今日已经发生" not in text
    assert "今日已经发生" in hand.SPEC[hand.TIDY].describe


def test_tidying_shows_how_old_each_note_is(awake_at):
    # 时间观念：整理时每条标多久以前记的，新的留细节、旧的可以压；系统提示是冻结的，不标
    rig = awake_at("15:00")
    rig.log.append(local(DAY, "09:00"), ev.TODAY, {"add": [{"id": 1, "text": "早上走了河边"}], "drop": [], "upto": 1})
    rig.log.append(local(DAY, "14:50"), ev.TODAY, {"add": [{"id": 2, "text": "刚聊到猫"}], "drop": [], "upto": 2})
    rig.awake = rig.build()
    scripted(rig, [("", [TIDY])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "15:01"))
    told = first(rig.events(), ev.TOOL_RESULT, lambda e: e.payload["name"] == "tidy").payload["content"]
    assert "- 09:00 记（6个多小时前）：早上走了河边" in told and "- 14:50 记（十来分钟前）：刚聊到猫" in told
    assert "刚发生的这段别压缩" in told and "旧条目可以压一压" in told
    assert "- 09:00 记：早上走了河边" in resttools.system_text(rig.awake.state)
    rig.log.close()


def test_write_today_strips_copied_time_prefix(awake_at):
    rig = awake_at("16:00")
    note = ("note", {"what": "今日已经发生", "with": {
        "add": ["- 15:18 记（7个多小时前）：11-28 15:18 记：看他画画", "11-28 15:30 记：一起打牌"],
    }})
    scripted(rig, [("", [TIDY]), ("", [note]), ("", [TIDY])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "16:10"))
    today = first(rig.events(), ev.TODAY)
    assert [x["text"] for x in today.payload["add"]] == ["看他画画", "一起打牌"]
    rig.log.close()


def test_write_today_does_not_split_string_add_into_chars(awake_at):
    rig = awake_at("16:00")
    note = ("note", {"what": "今日已经发生", "with": {"add": "一整段今日记录不能被拆成单字"}})
    scripted(rig, [("", [TIDY]), ("", [note]), ("", [TIDY])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "16:10"))
    today = first(rig.events(), ev.TODAY)
    assert [x["text"] for x in today.payload["add"]] == ["一整段今日记录不能被拆成单字"]
    rig.log.close()
