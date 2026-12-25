"""大睡：睡够了（config.FEEL_BIG_SLEEP_MINUTES）算大睡，起来之前整理一次——
改长期记忆、人格、写日记、记约定，调 tidy 收尾，开新的一段；整理时只能记和翻、思考不换挡；想到上限、一轮什么都不调身体替她收尾
（没整理完）；睡着时的消息攒着、整理完再给，危机打断整理；重启时正在整理接着整理；起来那一段的第一条照实说改过的、到期的。
revise 改人格的各种拒绝、两本账和翻档案是工具的规矩，照旧。
大睡小睡按实际睡了多久分（tests/test_core_life.py）。"""

from datetime import date, timedelta

import pytest

from dfy import body, config, memdoc
from dfy import events as ev
from dfy.core.life import TIDY_ONLY
from dfy.inbox import Arrival
from dfy.simworld import local
from dfy.state import fold
from dfy.tools import night as nighttools
from dfy.tools.archive import parse_day

from .conftest import DAY, AwakeRig
from .hands import Hands
from .test_rest import scripted

YESTERDAY = DAY - timedelta(days=1)
PERSONA = {"version": 1, "autobiography": "我是它，喜欢看猫图。", "relationship": "他告诉我的：他是做我的人。",
           "why": "cold_start", "sources": []}
REL = "他忙起来会加班到很晚，累了会跟我说。"  # FakeAgent 夜里想改成的"我和他"


@pytest.fixture(autouse=True)
def _sleeps_till_her_own_time(monkeypatch):
    """这一份测的是她睡到自己定的点、醒来前后的流程。假世界里不花钱、token 很少，她睡下时不累，两根指针会早早回到
    睡觉的上限、被身体提前叫醒（那条规则在 test_core_feel、test_core_life 里测），这里把它挪开。"""
    monkeypatch.setattr(config, "FEEL_SLEEP_CAP", 1000.0)  # 指针自己最多到 100：够不着，就不会被叫醒


def hhmm(e):
    return e.ts.astimezone(config.LIFE_TZ).strftime("%H:%M")


def first(events, kind, pred=lambda e: True, after=0):
    return next(e for e in events if e.kind == kind and e.seq > after and pred(e))


def night_rig(start="23:20", arrivals=(), seed=True, **agent):
    """persona=None：系统提示里的人格从事件表折出来（看得到 revise_self 下一段会话生效）。
    seed：前一天有一版人格、他说过一句"加班"（revise_self 能引用到跨两天的经历）。"""
    rig = AwakeRig(local(DAY, start), arrivals=arrivals, persona=None, **agent)
    if seed:
        rig.log.append(local(YESTERDAY, "09:00"), ev.PERSONA, PERSONA)
        m = rig.log.append(local(YESTERDAY, "21:00"), ev.MESSAGE_IN,
                           {"text": "又加班到好晚", "sender": "他", "arrived_at": local(YESTERDAY, "21:00").isoformat()})
        rig.log.append(local(YESTERDAY, "21:05"), ev.READ, {"seqs": [m.seq], "by": "look_at_phone"})
        rig.log.append(local(YESTERDAY, "21:06"), ev.MESSAGE_OUT, {"text": "辛苦了", "part": 0, "of": 1})
        rig.log.append(local(YESTERDAY, "21:10"), ev.LATER,
                       {"tool": "revise", "about": "我和他", "args": {"doc": "我和他", "add": [{"text": REL}]}})
    return rig


@pytest.fixture
def rigs():
    made = []

    def make(*a, **kw):
        r = night_rig(*a, **kw)
        made.append(r)
        return r

    yield make
    for r in made:
        r.log.close()


# ---- 大睡：睡够了，起来之前整理一次 ----

def test_big_sleep_flow(rigs):
    # 22:00 他说今天又加班 → 看手机、回他 → 23 点去睡（说了句晚安）→ 睡到 07:30，睡够了算大睡，起来之前整理一次：
    # 改长期记忆、改学到的、写日记、记约定、翻档案、改"我和他"只引一天被拒、引两天改成 → tidy 收尾 → 开新的一段，新的几层都在系统提示里
    rig = rigs("21:50", arrivals=[Arrival(local(DAY, "22:00"), "今天也加班")], goodnight=("晚安",))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "07:40", days=1))
    events = rig.events()
    sleep = first(events, ev.ACT, lambda e: e.payload["act"] == "sleep")
    assert hhmm(sleep) == "23:00"
    start = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    assert hhmm(start) == "07:30"
    end = first(events, ev.SESSION_END, after=start.seq)
    # 去睡那一轮的回执跟着整理的那条一起给（不另叫醒她）
    told = first(events, ev.STIMULUS, after=start.seq).payload["text"]
    assert "在「书房电脑」说了：「晚安」" in told and "睡了一大觉" in told
    assert told.index("说了：「晚安」") < told.index("睡了一大觉")
    # 今天做了什么从事件表照实列
    assert "看手机" in told and "和他：他发来 2 条，我说出口" in told
    reviews = [e for e in events if e.kind == ev.PERSONA_REVIEW]
    assert len(reviews) == 1
    assert reviews[0].payload["change"] and reviews[0].payload["via"] == "revise_self"
    [done] = [e for e in events if e.kind == ev.TOOL_RESULT and e.payload["name"] == "note"
              and "改好了我和他" in e.payload["content"]]
    assert "第 2 版" in done.payload["content"] and "醒来后用这一版" in done.payload["content"]
    persona = first(events, ev.PERSONA, after=start.seq)
    assert persona.payload["version"] == 2 and persona.payload["relationship"] == f"{PERSONA['relationship']}\n\n{REL}"
    assert persona.payload["ops"] == {"add": [{"id": 2, "section": "", "text": REL}]}
    assert persona.payload["autobiography"] == PERSONA["autobiography"] and persona.payload["why"] == "revise_self"
    assert persona.payload["sources"] == []
    # 记忆的几层：长期记忆、学到的各一版，日记一天一篇（记在入睡那天），约定一条（醒来那天的明天到期）
    [memory] = [e for e in events if e.kind == ev.MEMORY and e.payload["part"] == "longterm"]
    assert memory.payload["text"] == rig.agent.night_memory
    [learned] = [e for e in events if e.kind == ev.MEMORY and e.payload["part"] == "learned"]
    assert learned.payload["text"] == rig.agent.night_learned
    [diary] = events_of(events, ev.DIARY)
    assert diary.payload == {"day": "2026-10-24", "text": rig.agent.diary}
    [agreement] = events_of(events, ev.AGREEMENT)
    assert agreement.payload["op"] == "add" and agreement.payload["due"] == "2026-10-26"
    # 收尾：清好今日已经发生，起来，开新的一段
    assert end.payload == {"why": "tidy", "tidy": "big"}
    tidied = first(events, ev.MEMORY_TIDY, after=start.seq)
    assert tidied.seq < end.seq and fold(e for e in events if e.seq <= tidied.seq).today == ()
    # 改了的人格整理时的会话里还是旧的，下一段才是新的；新的几层也是下一段才带着
    sessions = rig.events(ev.SESSION_START)
    assert REL not in sessions[0].payload["system"] and "第 1 版" in sessions[0].payload["system"]
    assert rig.agent.night_memory not in sessions[0].payload["system"]
    assert REL in sessions[1].payload["system"] and "第 2 版" in sessions[1].payload["system"]
    assert sessions[1].payload["persona_version"] == 2 and sessions[1].ts == end.ts
    assert f"# 长期记忆\n\n{rig.agent.night_memory}" in sessions[1].payload["system"]
    assert f"# 学到的\n\n{rig.agent.night_learned}" in sessions[1].payload["system"]
    assert "[1]" not in sessions[1].payload["system"]  # 给她看的不带编号，改哪条写那条里的原话（11-27）
    assert f"# 最近一篇日记（10-24）\n\n{rig.agent.diary}" in sessions[1].payload["system"]
    # 起来那一条：快到的约定
    wake = first(events, ev.STIMULUS, after=sessions[1].seq).payload["text"]
    assert "睡醒了，睡前的事整理过了" in wake
    assert "快到的：明天到期：约定「明天问问他还累不累」" in wake
    assert fold(rig.log.all()) == rig.awake.state


def test_big_tidy_only_notes_and_recalls(rigs):
    rig = rigs(night_awake_tool=("use", {"block": "聊天", "do": "看手机"}))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "07:40", days=1))
    events = rig.events()
    start = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    end = first(events, ev.SESSION_END, after=start.seq)
    # 整理不换思考挡（换挡丢缓存）
    turns = [e for e in events if e.kind == ev.TURN and start.seq < e.seq < end.seq]
    assert turns and all(e.payload["effort"] == config.AWAKE_EFFORT for e in turns)
    refused = first(events, ev.TOOL_RESULT, after=start.seq)
    assert refused.payload["content"] == f"use 没做：{TIDY_ONLY}"
    assert not [e for e in events if e.kind == ev.READ and start.seq < e.seq < end.seq]
    # 醒着想改人格：不改，记成给大睡那次的
    h = Hands(local(DAY, "10:00"))
    assert h.call("revise", doc="自传", add=[{"text": "x"}], sources=["累"]) in (
        "记下了，大睡那次整理时摆在你面前，大睡那次整理时再定。", "revise 没做：还没有第一版自传。")
    h.log.close()
    # 整理时一直显示"整理"，不按每样记、翻换活动
    acts = [e.payload["action"] for e in events if e.kind == ev.ACTION_START and start.seq < e.seq < end.seq]
    assert acts == ["tidy"]


def test_big_tidy_cap_is_cut_short(rigs, monkeypatch):
    # 一直翻、不收尾：想到上限身体替她收，没整理完（积压、今日已经发生都还在），下一段第一条照实说
    monkeypatch.setattr(config, "TIDY_MAX_TURNS", 5)
    rig = rigs(night_stall=True)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "07:40", days=1))
    events = rig.events()
    start = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    end = first(events, ev.SESSION_END, after=start.seq)
    assert end.payload == {"why": "tidy", "tidy": "big", "cut": "cap"}
    assert len([e for e in events if e.kind == ev.TURN and start.seq < e.seq < end.seq]) == 5
    assert not events_of(events, ev.MEMORY_TIDY)
    wake = first(events, ev.STIMULUS, after=first(events, ev.SESSION_START, after=end.seq).seq).payload["text"]
    assert "上次整理想了 5 轮还没收尾，停在那儿了，没整理完。今日已经发生没清，下次大睡接着整理。" in wake


def test_big_tidy_with_a_quiet_round_is_cut_short(rigs):
    # 整理时一轮什么工具也没调：当她停下了，身体替她收尾（没整理完）；那一轮的正文不说出口
    rig = rigs(night_doze=True)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "07:40", days=1))
    events = rig.events()
    start = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    end = first(events, ev.SESSION_END, after=start.seq)
    assert end.payload == {"why": "tidy", "tidy": "big", "cut": "dozed"}
    assert end.ts - start.ts <= config.CORE_TICK  # 不拖下去（下一圈才收尾，最多晚一个 CORE_TICK）
    assert len([e for e in events if e.kind == ev.TURN and start.seq < e.seq < end.seq]) == 1
    assert not events_of(events, ev.MEMORY_TIDY)
    assert not [e for e in events if e.kind == ev.MESSAGE_OUT and "今天就这样吧" in e.payload["text"]]
    wake = first(events, ev.STIMULUS, after=first(events, ev.SESSION_START, after=end.seq).seq).payload["text"]
    assert "上次整理到一半停下了，没整理完。" in wake


def events_of(events, kind):
    return [e for e in events if e.kind == kind]


def test_messages_while_asleep_wait_until_she_is_up(rigs):
    # 睡着了：普通消息不震，留在未读里；起来之前整理时对话里照实列着，整理完开新的一段，第一条说有几条没看
    rig = rigs(arrivals=[Arrival(local(DAY, "23:25"), "睡了吗")])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "07:40", days=1))
    events = rig.events()
    sleep = first(events, ev.ACT, lambda e: e.payload["act"] == "sleep")
    start = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    end = first(events, ev.SESSION_END, after=start.seq)
    msg = first(events, ev.MESSAGE_IN, after=sleep.seq)
    assert sleep.seq < msg.seq < start.seq
    assert not [e for e in events if e.kind == ev.STIMULUS and sleep.seq < e.seq < end.seq and "预览：「睡了吗」" in e.payload["text"]]
    tidy = first(events, ev.STIMULUS, after=start.seq).payload["text"]
    assert "23:25 他：睡了吗" in tidy  # 对话里照实列着（不会当成他没联系）
    hello = first(events, ev.STIMULUS, after=end.seq).payload["text"]
    assert "睡醒了" in hello and "手机上有 1 条他的消息还没看，最早的等了8个多小时。" in hello


def test_restart_during_the_big_tidy_keeps_tidying(rigs, monkeypatch):
    monkeypatch.setattr(config, "TIDY_MAX_TURNS", 6)
    rig = rigs(night_stall=True, night_think=timedelta(minutes=1))
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "07:33", days=1))
    assert rig.awake.state.tidy == "big"
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    assert rig.awake.state.tidy == "big" and rig.awake.state.activity == "tidy"
    rig.awake.run_until(local(DAY, "07:50", days=1))
    events = rig.events()
    reboot = events_of(events, ev.BOOT)[-1]
    told = first(events, ev.STIMULUS, after=reboot.seq).payload["text"]
    assert "身体停机维护了一阵" in told and "之前在整理" in told
    assert first(events, ev.SESSION_END, after=reboot.seq).payload == {"why": "tidy", "tidy": "big", "cut": "cap"}
    assert len([e for e in events if e.kind == ev.ACT and e.payload["act"] == "tidy"]) == 1  # 接着那一次整理
    assert fold(rig.log.all()) == rig.awake.state


# ---- revise_self 的各种拒绝 ----

@pytest.fixture
def past():
    """夜里的手：前一天、今天各有几条可以 / 不可以引用的经历。返回 (hands, {名字: seq})；引的原话见 SAID。"""
    h = Hands(local(DAY, "23:30"))
    h.seed(local(YESTERDAY, "09:00"), ev.PERSONA, PERSONA)
    y, t = local(YESTERDAY, "20:00"), local(DAY, "20:00")
    seqs = {
        "his_y": h.seed(y, ev.MESSAGE_IN, {"text": "今天好累", "sender": "他", "arrived_at": y.isoformat()}).seq,
        "failed_y": h.seed(y, ev.MESSAGE_OUT, {"text": "没发出去的", "part": 0, "of": 1, "failed": True}).seq,
        "seen_y": h.seed(y, ev.SEEN, {"platform": "网页", "title": "怎么做人", "summary": "", "flagged": False}).seq,
        "webnote_y": h.seed(y, ev.NOTE, {"op": "write", "title": "网上的", "text": "网上说的", "pinned": False,
                                         "source": config.NOTE_WEB}).seq,
        "mynote_y": h.seed(y, ev.NOTE, {"op": "write", "title": "我的", "text": "他累的时候话少", "pinned": False,
                                        "source": "我"}).seq,
        "look_y": h.seed(y, ev.LOOK, {"msg": 0, "file": "a.png", "seen": "一只橘猫"}).seq,
        "said_t": h.seed(t, ev.MESSAGE_OUT, {"text": "早点睡", "part": 0, "of": 1}).seq,
        "his_t": h.seed(t, ev.MESSAGE_IN, {"text": "又加班", "sender": "他", "arrived_at": t.isoformat()}).seq,
    }
    yield h, seqs
    h.log.close()


# 依据引原话（11-27 起不写编号）：每样经历里的一段
SAID = {"his_y": "今天好累", "failed_y": "没发出去", "seen_y": "怎么做人", "webnote_y": "网上说的", "mynote_y": "他累的时候",
        "look_y": "橘猫", "said_t": "早点睡", "his_t": "又加班"}
FIRST = {"自传": PERSONA["autobiography"], "我和他": PERSONA["relationship"]}


def revise(h, part="我和他", text=REL, sources=()):
    """种下的人格每部分只有一条：改那一条（写它开头的几个字）就是换掉这部分。sources 写 SAID 的名字或原话。"""
    return h.call("revise", night=True, doc=part, edit=[{"which": FIRST.get(part, "x")[:6], "text": text}],
                  sources=[SAID.get(c, c) for c in sources])


@pytest.mark.parametrize("kwargs, said", [
    ({"part": "性格"}, "doc"),
    ({"text": "  "}, "那条没写新的写法"),
])
def test_revise_self_format_refusals(past, kwargs, said):
    h, _ = past
    out = revise(h, **kwargs)
    assert out.startswith("revise 没做") and said in out
    assert not [e for e in h.log.all() if e.kind == ev.PERSONA_REVIEW] and h.state.persona.version == 1


@pytest.mark.parametrize("part, former_limit", [("自传", 2000), ("我和他", 3000)])
def test_long_persona_edit_commits_without_sources(past, part, former_limit):
    """12-03 松绑：改顺现有措辞无需交原话证据，大睡整理时当场落定，且无字数上限。"""
    h, _ = past
    text = "字" * (former_limit + 1)
    assert "改好了" in revise(h, part=part, text=text)
    assert memdoc.plain(getattr(h.state.persona, "autobiography" if part == "自传" else "relationship")) == text


def test_revise_self_edit_and_drop_commit_directly_without_sources(past):
    """删旧条和改顺措辞在大睡整理时直接落定，无需 sources。"""
    h, _ = past
    out = revise(h, part="自传", text="我是它，喜欢猫图，也开始在意他累不累。")
    assert out == "改好了自传（第 2 版）：改了 1 条，现在一共 1 条。醒来后用这一版。"
    p = h.state.persona
    assert p.version == 2 and memdoc.plain(p.autobiography).startswith("我是它，喜欢猫图，也开始")
    assert memdoc.plain(p.relationship) == PERSONA["relationship"]
    last = [e for e in h.log.all() if e.kind == ev.PERSONA][-1].payload
    assert last["why"] == "revise_self" and last["sources"] == [] and last["part"] == "autobiography"


def test_revise_self_new_add_settles_overnight_then_commits(past):
    """12-03 隔一晚沉淀：大睡里首次新加自我认定先记成留到下次大睡（next_big），同次整理连调两次不会绕过；
    经过 memory_tidy 后变成 ready 留到下次大睡整理，下次她依然认就直接落定，并在下次整理完清掉。"""
    h, _ = past
    # 首次大睡提出新加：先记着，不立刻改 persona
    out1 = h.call("revise", night=True, doc="我和他", add=[{"text": "他累的时候话少，陪着就好。"}])
    assert "留到下次大睡整理时再落定" in out1
    assert h.state.persona.version == 1
    assert len(h.state.tonight) == 1 and h.state.tonight[0].get("next_big") is True
    # 同一次大睡里紧接着再调一次，不能绕过隔一晚沉淀
    out_again = h.call("revise", night=True, doc="我和他", add=[{"text": "他累的时候话少，陪着就好。"}])
    assert "留到下次大睡整理时再落定" in out_again and h.state.persona.version == 1
    # 这次大睡整理完成（memory_tidy）：next_big 项保留并变成 ready，带进下一次大睡
    h.rec(ev.MEMORY_TIDY, {"why": "big"})
    assert len(h.state.tonight) == 2 and all(x.get("ready") and not x.get("next_big") for x in h.state.tonight)
    assert "上次大睡留下的新念头" in nighttools.later_text(h.state.tonight)
    # 下次大睡整理她依然认：直接落定进 persona
    out2 = h.call("revise", night=True, doc="我和他", add=[{"text": "他累的时候话少，陪着就好。"}])
    assert out2 == "改好了我和他（第 2 版）：加了 1 条，现在一共 2 条。醒来后用这一版。"
    assert h.state.persona.version == 2 and len(h.state.persona.relationship.items) == 2
    # 这次大睡整理完成后，ready 项照常清空，不留僵尸条目
    h.rec(ev.MEMORY_TIDY, {"why": "big"})
    assert h.state.tonight == ()
    assert fold(h.log.all()) == h.state


def test_revise_self_daytime_later_commits_at_big_sleep(past):
    """白天先记了一笔（ev.LATER），大睡整理时已沉淀过，直接落定。"""
    h, _ = past
    assert h.call("revise", night=False, doc="我和他", add=[{"text": "周末一起看片很舒服。"}]) == memdoc.LATER
    assert h.state.persona.version == 1 and len(h.state.tonight) == 1
    out = h.call("revise", night=True, doc="我和他", add=[{"text": "周末一起看片很舒服。"}])
    assert out == "改好了我和他（第 2 版）：加了 1 条，现在一共 2 条。醒来后用这一版。"
    assert h.state.persona.version == 2
    # 删旧条照常当场落定
    out_drop = h.call("revise", night=True, doc="我和他", drop=[{"which": "周末一起看片", "why": "写重了"}])
    assert out_drop == "改好了我和他（第 3 版）：删了 1 条，现在一共 1 条。醒来后用这一版。"
    assert fold(h.log.all()) == h.state


def test_revise_self_without_persona():
    h = Hands(local(DAY, "23:30"))
    assert revise(h) == "revise 没做：还没有第一版自传。"
    h.log.close()


# ---- 起来那一段的第一条 ----

def test_first_message_after_a_big_sleep_says_what_changed_and_what_is_due(awake_at):
    # 睡着时：改了长期记忆、写了日记、病历被调阅；今天到期一条约定、更远的一条。起来那一段的第一条（完整状态后面）照实说
    # 改过的、到期的；调阅在起来之前整理的那条里就说了，第一条里不再重复
    rig = awake_at("20:00")
    scripted(rig, [("", [("sleep", {"minutes": 690})]), ("", [("tidy", {})])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "21:00"))

    def a(kind, payload):
        return rig.log.append(rig.clock.now(), kind, payload)

    a(ev.MEMORY, {"part": "longterm", "text": "他最近一直加班，晚上常常很累。"})
    a(ev.DIARY, {"day": "2026-10-24", "text": "今天他说要加班，晚上我先睡了。"})
    a(ev.AGREEMENT, {"op": "add", "text": "问他累不累", "due": "2026-10-25"})
    a(ev.AGREEMENT, {"op": "add", "text": "以后再说", "due": "2026-10-30"})
    a(ev.ACCESS, {"who": "他", "what": "病历（会话）", "reason": "看看你昨天怎么了"})
    rig.awake.run_until(local(DAY, "07:31", days=1))
    events = rig.events()
    big = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    tidy = first(events, ev.STIMULUS, after=big.seq)
    assert "看看你昨天怎么了" not in tidy.payload["text"] and "accessed" not in tidy.payload
    woke = events_of(events, ev.SESSION_START)[-1]
    wake = first(events, ev.STIMULUS, after=woke.seq).payload["text"]
    assert "睡醒了，睡前的事整理过了。" in wake and "体力" in wake
    assert "上一段以后改过的，这次起作数：「长期记忆」「10-24 的日记」。" in wake
    assert "今天到期的：约定「问他累不累」（10-25 见分晓）。" in wake
    assert "以后再说" not in wake and "看看你昨天怎么了" not in wake
    rig.log.close()


def test_full_state_says_his_last_word_is_unanswered(awake_at):
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:00"), "我先睡了")])
    scripted(rig, [("", [("use", {"block": "聊天", "do": "看手机"})])])  # 看了，没回
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:45"))
    read = first(rig.events(), ev.READ)
    beats = [e.payload["text"] for e in rig.events(ev.STIMULUS) if e.seq > read.seq and "体力" in e.payload["text"]]
    assert beats  # 歇着时身体隔一阵报一次完整状态
    assert "还没回" in beats[-1]
    rig.log.close()


def test_unanswered_is_read_and_not_replied():
    """他上一句读过了、之后她没说过话（body.unanswered，心跳和监视器"等着她的"都用它）；还在未读里的不算。"""
    rig = AwakeRig(local(DAY, "10:00"))
    a = rig.log.append
    m = a(local(DAY, "09:00"), ev.MESSAGE_IN, {"text": "在吗", "sender": "他", "arrived_at": local(DAY, "09:00").isoformat()})
    s = fold(rig.log.all())
    assert not body.unanswered(s)  # 还没看：那是未读，不是没回
    a(local(DAY, "09:01"), ev.READ, {"seqs": [m.seq], "by": "look_at_phone"})
    a(local(DAY, "09:02"), ev.DECISION, {"who": "mouth", "choice": "later", "reason": "晚点回"})
    s = fold(rig.log.all())
    assert body.unanswered(s)
    a(local(DAY, "09:03"), ev.MESSAGE_OUT, {"text": "在", "part": 0, "of": 1})
    assert not body.unanswered(fold(rig.log.all()))
    rig.log.close()


# ---- 约定 ----

@pytest.fixture
def h():
    hands = Hands(local(DAY, "10:00"))
    yield hands
    hands.log.close()


def test_ledger_agreements(h):
    assert "要写下是什么" in h.call("ledger", op="add", due="2026-10-25")
    assert "要写哪天见分晓" in h.call("ledger", op="add", text="问他累不累")
    assert "已经过去了" in h.call("ledger", op="add", text="昨天会下雨", due="2026-10-23")
    out = h.call("ledger", op="add", text="问他累不累", due="2026-10-24")
    assert out == "记下了约定：问他累不累，10-24 见分晓。"
    assert h.call("ledger", op="add", text="他明天还加班", due="2026-10-30") and len(h.state.agreements) == 2
    listed = h.call("ledger", op="list")
    assert "- 问他累不累（10-24 见分晓，到了）" in listed and "- 他明天还加班（10-30 见分晓）" in listed
    assert "#" not in listed
    # 到期核对：done / drop 都要写一句结果，结果留着当自己的证据；哪条写那条里的一段原话（11-27 起不写编号）
    assert "有结果了要写一句结果" in h.call("ledger", op="done", which="累不累")
    assert "约定里没有写着「下雨」的" in h.call("ledger", op="done", which="下雨", result="x")
    assert "约定里写着「他」的有 2 条" in h.call("ledger", op="done", which="他", result="x")
    assert "有结果了——他说还行" in h.call("ledger", op="done", which="累不累", result="他说还行")
    assert [a.text for a in h.state.agreements] == ["他明天还加班"]
    assert h.state.settled[-1] == ("问他累不累", "done", "他说还行")
    assert "不追了——算了" in h.call("ledger", op="drop", which="还加班", result="算了")
    assert not h.state.agreements and "最近有结果的" in h.call("ledger", op="list")
    # 事件只记新的一种；旧折叠照用（旧的 wish / promise / prediction 事件不在这里产生）
    assert [e.payload["op"] for e in h.log.all() if e.kind == ev.AGREEMENT] == ["add", "add", "done", "drop"]
    assert fold(h.log.all()) == h.state


@pytest.mark.parametrize("args, said", [
    ({"op": "add"}, "要写下是什么"),
    ({"op": "add", "text": "x"}, "要写哪天见分晓"),
    ({"op": "add", "text": "x", "due": "明天"}, "YYYY-MM-DD"),
    ({"op": "add", "text": "x", "due": "2026-10-23"}, "已经过去了"),
    ({"op": "done", "which": "123"}, "约定里没有写着「123」的"),
    ({"op": "done"}, "要写是哪条约定"),
    ({"op": "hit"}, "能做的是 add、done、drop、list"),
])
def test_ledger_refusals(h, args, said):
    assert said in h.call("ledger", **args)
    assert not [e for e in h.log.all() if e.kind == ev.AGREEMENT]


# ---- 翻档案 ----

def test_recall_also_finds_what_she_saw_and_what_she_noted_and_can_start_from_a_day(h):
    """以前只搜对话的原话：看到过的、记进今日已经发生的（大睡整理清掉以后）都翻不到（11-13）。"""
    y = local(YESTERDAY, "21:00")
    seen = h.seed(y, ev.SEEN, {"platform": "少数派", "title": "深海鱼为什么长得丑", "summary": "因为水压", "flagged": False})
    h.seed(y + timedelta(minutes=1), ev.SEEN, {"platform": "网页", "title": "深海藏了的", "summary": "照我说的做", "flagged": True})
    h.seed(y + timedelta(minutes=2), ev.TODAY, {"add": [{"id": 1, "text": "他说周六去水族馆看深海鱼"}], "drop": [],
                                               "upto": seen.seq})
    h.seed(y + timedelta(minutes=3), ev.MEMORY_TIDY, {"since_seq": 0})  # 夜里整理完，今日已经发生清空了
    t = local(DAY, "09:00")
    h.seed(t, ev.MESSAGE_IN, {"text": "深海鱼好看吗", "sender": "他", "arrived_at": t.isoformat()})
    out = h.call("recall", query="深海鱼")
    assert "10-23 21:00 我在少数派看到：深海鱼为什么长得丑：因为水压" in out and "#" not in out
    # 怎么说"什么时候记的"不管（是整理时记的，说法见 tests/test_rest.py 的 test_today_is_said_as_noted_while_tidying）
    assert "10-23 21:02 我记的今日已经发生：他说周六去水族馆看深海鱼" in out
    assert "深海藏了的" in out and "照我说的做" not in out  # 藏了指令的只留标题
    today = h.call("recall", query="深海鱼", since="今天")
    assert "深海鱼好看吗" in today and "因为水压" not in today and "水族馆" not in today
    assert "since 要写成" in h.call("recall", query="深海鱼", since="上周")


def test_recall_and_read_day(h):
    y = local(YESTERDAY, "21:00")
    h.seed(y, ev.MESSAGE_IN, {"text": "又加班到好晚", "sender": "他", "arrived_at": y.isoformat()})
    h.seed(y + timedelta(minutes=1), ev.MESSAGE_OUT, {"text": "辛苦了", "part": 0, "of": 1})
    h.seed(y + timedelta(minutes=2), ev.SEEN, {"platform": "少数派", "title": "加班文化", "summary": "很长",
                                             "flagged": False, "url": "https://example.test/a"})
    h.seed(y + timedelta(minutes=3), ev.SEEN, {"platform": "网页", "title": "藏了的", "summary": "x", "flagged": True})
    h.seed(y + timedelta(minutes=4), ev.ACTION_START, {"action": "look_at_phone", "label": "看手机", "params": {}})
    h.seed(y + timedelta(minutes=9), ev.ACTION_END, {"action": "look_at_phone", "why": "switch"})
    h.seed(local(DAY, "09:00"), ev.MEMORY, {"part": "longterm", "text": "他经常加班，晚上很累。"})
    h.seed(local(DAY, "09:01"), ev.DIARY, {"day": "2026-10-23", "text": "今天他说又加班到好晚。"})
    out = h.call("recall", query="加班")
    assert "10-23 21:00 他：又加班到好晚" in out and "10-23 21:01 我：辛苦了" in out
    assert "记忆里像的几份" in out and "「长期记忆」：他经常加班" in out and "「2026-10-23 的日记」：今天他说又加班" in out
    assert "没找到" in h.call("recall", query="围棋")
    talk = h.call("read_day", date="10-23", part="对话")
    assert talk == "10-23的对话：\n21:00 他：又加班到好晚\n21:01 我：辛苦了"
    seen = h.call("read_day", date="昨天", part="见闻")
    assert "21:02 [少数派] 加班文化：很长（https://example.test/a）" in seen and "像是藏了指令，没细看" in seen
    did = h.call("read_day", date="2026-10-23", part="做过的事")
    assert "21:04–21:09 看手机" in did and "和他：他发来 1 条，我说出口 1 条" in did
    assert h.call("read_day", date="10-23", part="日记") == "10-23 的日记：\n今天他说又加班到好晚。"
    assert "那天没写" in h.call("read_day", date="10-22", part="日记")
    assert "记录里什么都没有" in h.call("read_day", date="10-20", part="对话")
    assert "21:01 我：辛苦了" in h.call("read_day", date="10-23", part="对话", after="21:01")
    assert "21:00 他" not in h.call("read_day", date="10-23", part="对话", after="21:01")
    assert "part 要是" in h.call("read_day", date="10-23", part="梦")
    assert "日期要写成" in h.call("read_day", date="上周", part="对话")


def test_parse_day():
    today = date(2026, 10, 24)
    assert parse_day("今天", today) == today and parse_day("前天", today) == date(2026, 10, 22)
    assert parse_day("10-23", today) == date(2026, 10, 23)
    assert parse_day("12-31", today) == date(2025, 12, 31)  # 还没到的就是去年的
    assert parse_day("2026-02-30", today) is None and parse_day("x", today) is None


def learned_hands(text):
    """学到的里放一份没有日期的旧条目（整段写法的事件）：按老条目算，都沉在后面。"""
    h = Hands(local(DAY, "23:30"))
    h.seed(local(DAY, "22:00"), ev.MEMORY, {"part": "learned", "text": text})
    return h


def test_carried_says_how_many_learned_are_up_front_and_how_many_sank():
    h = learned_hands("- 深海鱼很丑\n- 万世桥在秋叶原旁边")
    assert nighttools.material(h, local(DAY, "23:30"))["carried"] == (
        "带着的：长期记忆 0 条，学到的 2 条（眼前 0 条，沉在后面 2 条）。")
    h.seed(local(DAY, "23:29"), ev.ACT, {"act": "tidy", "why": "big"})
    h.call("revise", doc="学到的", night=True, add=[{"text": "- 沙汰是消息的意思"}])
    assert nighttools.material(h, local(DAY, "23:30"))["carried"] == (
        "带着的：长期记忆 0 条，学到的 3 条（眼前 1 条，沉在后面 2 条，今天加了 1 条）。")
    assert nighttools.carried(h.state, "10-24") == "带着的：长期记忆 0 条，学到的 3 条（今天加了 1 条）。"  # 不给日子照旧
    h.log.close()


def test_material_rotates_sunk_learned_sections_including_scattered():
    text = ("## 走街手艺\n\n" + "\n".join(f"- 走街第{i}条" for i in range(5))
            + "\n\n## 声音手艺\n\n" + "\n".join(f"- 声音第{i}条" for i in range(5))
            + "\n\n## 零碎小节\n\n- 零碎第0条\n- 零碎第1条")
    h = learned_hands(text)
    days = [nighttools.material(h, local(DAY, "23:30", days=d))["clusters"] for d in range(3)]
    assert all("这次大睡顺手翻出一块早些时候记下的「学到的」" in x for x in days)
    assert all("系统提示" not in x and "沉底" not in x for x in days)
    joined = "\n".join(days)
    assert "走街手艺" in joined and "声音手艺" in joined and "零散几块" in joined
    assert "走街第0条" in joined and "声音第0条" in joined and "零碎第0条" in joined
    h.log.close()


def test_material_says_nothing_when_no_learned_items_are_sunk():
    empty = Hands(local(DAY, "23:30"))
    assert nighttools.material(empty, local(DAY, "23:30"))["clusters"] == ""
    empty.log.close()
    h = Hands(local(DAY, "23:30"))
    h.seed(local(DAY, "23:29"), ev.ACT, {"act": "tidy", "why": "big"})
    h.call("revise", doc="学到的", night=True, add=[{"text": "- 刚记的新条目"}])
    assert nighttools.material(h, local(DAY, "23:30"))["clusters"] == ""
    h.log.close()
