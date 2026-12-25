"""她一天的测试（dfy/core/life.py）：模拟时钟 + 假模型跑完一天，事件表里有完整记录。

没有连轴转上限、钱的保险丝、走神上限（补位的是心跳）、夜里整理（是大睡醒来前的整理）、
做完一串以后的停顿。体力、精力到头由身体强制歇、睡，测在最后那一组。
"""

import json
import re
from datetime import timedelta

import pytest

from dfy import config
from dfy import events as ev
from dfy.core.life import BROKEN
from dfy.inbox import Arrival
from dfy.recorder import Recorder
from dfy.simworld import day_script, local
from dfy.state import fold

from dfy.replay import replay

from .conftest import DAY, AwakeRig
from .outside import DEEP, FISH, PNG, outside

CUT_IN = "别说了，我要去开会了"  # 08:10 她回话说到一半，他插进来的
BEAT = re.compile(r"现在是[^。\n]*。\n[^\n]*（体力 \d+）")  # 心跳补位那一份：只报几点和完整状态，没有别的话


@pytest.fixture(autouse=True)
def _sleeps_till_her_own_time(monkeypatch):
    """这一份测的是她睡到自己定的点、醒来前后的流程。假世界里不花钱、token 很少，她睡下时不累，两根指针会早早回到
    睡觉的上限、被身体提前叫醒（那条规则在 test_core_feel、test_core_life 里测），这里把它挪开。"""
    monkeypatch.setattr(config, "FEEL_SLEEP_CAP", 1000.0)  # 指针自己最多到 100：够不着，就不会被叫醒


def arrivals():
    # 她的正文在客户端里说，不等打字，两段之间只停 TYPING_PAUSE_SECONDS：他插的话落在这一下里
    return day_script(DAY) + [Arrival(local(DAY, "08:10") + timedelta(seconds=1), CUT_IN)]


def hhmm(e):
    return e.ts.astimezone(config.LIFE_TZ).strftime("%H:%M")


def first(events, kind, pred=lambda e: True, after=0):
    return next(e for e in events if e.kind == kind and e.seq > after and pred(e))


def acts(events, act, after=0):
    return [e for e in events if e.kind == ev.ACT and e.payload["act"] == act and e.seq > after]


def calls_of(turn):
    """一轮里调的：(名字, 参数)。"""
    return [(c["function"]["name"], json.loads(c["function"]["arguments"] or "{}")) for c in turn.payload["tool_calls"]]


@pytest.fixture
def day(awake_at):
    """跑一天，中午 12:50（闲着的时候）好好关机重启一次。返回 (rig, 重启前折叠出来的会话, 重启的 boot 事件)。"""
    rig = awake_at("06:50", arrivals=arrivals())
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "12:50"))
    before = rig.awake.state.session
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    assert Recorder(rig.log, rig.clock).state.session == before  # 从事件表折叠回来和重启前一致
    rig.awake.boot()
    reboot = rig.events(ev.BOOT)[-1]
    rig.awake.run_until(local(DAY, "08:30", days=1))
    return rig, before, reboot


def test_every_message_read(day):
    rig, _, _ = day
    events = rig.events()
    ins = {e.seq for e in events if e.kind == ev.MESSAGE_IN}
    read = {seq for e in events if e.kind == ev.READ for seq in e.payload["seqs"]}
    assert len(ins) == 6 and ins <= read
    # 夜里 02:00 那条睡着时没看，大睡醒来整理完、开了新的一段，她自己拿起手机才看
    night = first(events, ev.MESSAGE_IN, lambda e: e.payload["text"] == "睡了吗")
    seen = first(events, ev.READ, lambda e: night.seq in e.payload["seqs"])
    assert hhmm(seen) == "07:30" and seen.payload["by"] == "look_at_phone"


def test_restart_restores_session(day):
    rig, before, reboot = day
    events = rig.events()
    # 关机时闲着（回完 12:40 那条，没有悬空的调用）：重启不用补结果，也没有"断之前在干嘛"
    assert before.messages[-1]["role"] == "assistant" and "tool_calls" not in before.messages[-1]
    told = first(events, ev.STIMULUS, after=reboot.seq)
    assert not [e for e in events if e.kind == ev.TOOL_RESULT and reboot.seq < e.seq < told.seq]
    assert not [e for e in events if e.kind == ev.TOOL_RESULT and e.payload["content"] == BROKEN]
    assert "身体停机维护了一阵" in told.payload["text"]
    assert "之前在歇着" in told.payload["text"]
    assert "体力" in told.payload["text"]  # 重启那份是完整状态
    # 接着的是同一段会话，没有新开
    assert not [e for e in events if e.kind == ev.SESSION_START and reboot.seq < e.seq < told.seq]


def test_cut_in_holds_rest(day):
    rig, _, _ = day
    events = rig.events()
    held = first(events, ev.HELD)
    assert held.payload["texts"] == ["嗯，我在"] and hhmm(held) == "08:10" and held.payload["by"] == "judge"
    interrupted = [e for e in events if e.kind == ev.SENSE and e.payload["question"] == "interrupt"]
    assert interrupted[0].payload["layer"] == "judge" and interrupted[0].payload["yes"]
    asked = [r["body"]["state"] for r in rig.world.requests
             if r["url"] == config.JEV_URL and "interrupt" in r["body"]["questions"]]
    assert asked[0]["他插的话"] == CUT_IN and asked[0]["还没说的"] == "嗯，我在"
    # 停住的没有和之后的话交错发出：这次直接读完之前只发出了第一条
    turn = [e for e in events if e.kind == ev.TURN and e.seq < held.seq][-1]
    nxt = first(events, ev.READ, after=held.seq)
    said = [e.payload["text"] for e in events if e.kind == ev.MESSAGE_OUT and turn.seq < e.seq < nxt.seq]
    assert said == ["看到了"]
    # 回执和他插的那句跟着下一条刺激一起给
    told = first(events, ev.STIMULUS, after=held.seq).payload["text"]
    assert "在「书房电脑」说了：「看到了」" in told
    assert "先停住了：「嗯，我在」" in told
    assert "直接看到了" in told and CUT_IN in told and "预览：" not in told
    assert nxt.payload["by"] == "chatting"


def test_idle_is_quiet_without_talking(day):
    """闲着就什么都不写（安静的一轮）：一天里发出去的都是回他的话，没有为了发呆主动找他；
    安静了 HEART_GAP 没有新的事，心跳补一次完整状态，接着过。"""
    rig, _, _ = day
    events = rig.events()
    out = [e for e in events if e.kind == ev.MESSAGE_OUT]
    assert out and not [e for e in out if e.payload["proactive"]]
    quiet = [e for e in events if e.kind == ev.TURN and not e.payload["content"] and not e.payload["tool_calls"]]
    assert len(quiet) > 3 and not [e for e in events if e.kind == ev.ERROR]
    beats = [e for e in events if e.kind == ev.STIMULUS and BEAT.search(e.payload["text"])]
    assert len(beats) > 3
    # 每一次心跳都是前一轮想完、安静了 HEART_GAP 才来的
    for b in beats:
        last = [e for e in events if e.kind == ev.TURN and e.seq < b.seq][-1]
        assert b.ts - last.ts >= config.HEART_GAP


def test_heart_beats_after_talking_only(awake_at):
    """醒着、闲着、什么也没发生：只说话不调工具的一轮，正文照样发出去；说完就是在等，
    过了 HEART_GAP 心跳补一次（回执跟着它），接着过。"""
    rig = awake_at("09:00", idle_says="没什么事，我发会儿呆。")
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "11:30"))
    events = rig.events()
    beats = [e for e in acts(events, "up") if e.payload["why"] == "beat"]
    assert beats
    for beat in beats:
        text = first(events, ev.STIMULUS, after=beat.seq).payload["text"]
        assert "歇了30分钟" in text and "体力" in text
        assert "在「书房电脑」说了：「没什么事，我发会儿呆。」" in text
    talk_only = [e for e in events if e.kind == ev.TURN and not e.payload["tool_calls"]]
    assert talk_only and talk_only[0].seq < rig.events(ev.TURN)[-1].seq
    # 那一轮的正文是对他说的，发完后歇着
    assert talk_only[0].payload["content"] in [e.payload["text"] for e in events if e.kind == ev.MESSAGE_OUT]
    assert acts(events, "rest")


def test_sleep_and_wake(day):
    rig, _, _ = day
    events = rig.events()
    # 23 点她自己去睡，睡到 07:30；睡着时会话不结束
    [slept] = acts(events, "sleep")
    assert hhmm(slept).startswith("23:") and slept.payload["why"] == "self"
    alarm = slept.ts + timedelta(minutes=slept.payload["minutes"])
    assert timedelta(0) <= alarm - local(DAY, "07:30", days=1) < timedelta(minutes=1)
    end = first(events, ev.SESSION_END)
    assert end.seq > slept.seq and end.payload == {"why": "tidy", "tidy": "big"} and hhmm(end) == "07:30"
    woke = first(events, ev.SESSION_START, after=end.seq)
    assert hhmm(woke) == "07:30"
    wake = first(events, ev.STIMULUS, after=woke.seq).payload["text"]
    assert "睡醒了，睡前的事整理过了" in wake and "手机上有 1 条他的消息还没看" in wake


def test_big_sleep_tidies_in_a_day(day):
    # 睡够了是大睡：起来之前整理一次（同一段会话的尾巴，说不出口），tidy 后积压清零、开新的一段
    rig, _, _ = day
    events = rig.events()
    [start] = acts(events, "tidy")
    assert start.payload["why"] == "big" and hhmm(start) == "07:30"
    end = first(events, ev.SESSION_END, after=start.seq)
    assert end.payload["why"] == "tidy"
    assert not [e for e in events if e.kind == ev.SESSION_START and start.seq < e.seq < end.seq]
    told = first(events, ev.STIMULUS, after=start.seq).payload["text"]
    assert "睡了一大觉，8个多小时。醒来之前，先静下来把这一轮过过的事整理一遍" in told and "note" in told and "调一次 `tidy`" in told
    turns = [e for e in events if e.kind == ev.TURN and start.seq < e.seq < end.seq]
    did = [(n, a.get("what")) for t in turns for n, a in calls_of(t)]
    assert did == [("note", "长期记忆"), ("note", "学到的"), ("note", "日记"), ("note", "约定"), ("recall", None),
                   ("note", "我和他"), ("tidy", None)]
    called = [e.payload["name"] for e in events if e.kind == ev.TOOL_RESULT and start.seq < e.seq < end.seq]
    assert called == [n for n, _ in did]
    assert not [e for e in events if e.kind == ev.MESSAGE_OUT and start.seq < e.seq < end.seq]
    tidy = first(events, ev.MEMORY_TIDY, after=start.seq)
    assert tidy.seq < end.seq and fold(e for e in events if e.seq <= tidy.seq).today == ()
    # 日记记在入睡那天（凌晨 4:30 换天）
    assert first(events, ev.DIARY, after=start.seq).payload["day"] == "2026-10-24"
    # 醒来：整理时改的长期记忆、学到的、写的日记进了新的系统提示，第一条里有改过的几份和快到期的约定
    woke = first(events, ev.SESSION_START, after=end.seq)
    assert f"# 长期记忆\n\n{rig.agent.night_memory}" in woke.payload["system"]
    assert f"# 学到的\n\n{rig.agent.night_learned}" in woke.payload["system"]
    assert f"# 最近一篇日记（10-24）\n\n{rig.agent.diary}" in woke.payload["system"]
    assert "（还是空的）" in rig.events(ev.SESSION_START)[0].payload["system"]
    wake = first(events, ev.STIMULUS, after=woke.seq).payload["text"]
    assert "上一段以后改过的，这次起作数：「长期记忆」「学到的」「10-24 的日记」" in wake
    # 整理是在 10-25 早上做的，假大脑记的约定是第二天（10-26）到期
    assert "明天到期：约定" in wake and "明天问问他还累不累" in wake


def test_the_thinking_effort_stays_as_the_session_set_it(day):
    """思考挡开会话时定好，同一段会话里不换（整理开新会话时就定好思考档，不在半路换）：
    大睡醒来前那次整理照样用醒着的挡。"""
    rig, _, _ = day
    events = rig.events()
    [start] = acts(events, "tidy")
    end = first(events, ev.SESSION_END, after=start.seq)
    turns = [e for e in events if e.kind == ev.TURN and start.seq < e.seq < end.seq]
    assert turns and all(e.payload["effort"] == config.AWAKE_EFFORT for e in turns)


def test_today_is_empty_after_the_big_sleep_tidy(day):
    rig, _, _ = day
    events = rig.events()
    end = first(events, ev.SESSION_END, after=acts(events, "tidy")[0].seq)
    assert fold(e for e in events if e.seq <= end.seq).today == ()


def test_night_day_replays_with_zero_divergence(day):
    rig, _, _ = day
    for boot in (0, 1):
        r = replay(rig.log, reason="测试回放", boot=boot, persona=lambda: "我是测试用的它。", clock=rig.clock)
        assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
        assert r.compared == r.total and not r.prompt_changes and not r.truncated


def test_every_call_costed(day):
    rig, _, _ = day
    events = rig.events()
    calls = [e for e in events if e.kind == ev.MODEL_CALL and e.payload["role"] == "awake"]
    assert len(calls) == len(rig.events(ev.TURN)) > 20
    assert all("cost" in e.payload and e.payload["ok"] for e in calls)
    assert all(e.payload["cost"] > 0 for e in calls)


def test_state_rebuilds_from_events(day):
    rig, _, _ = day
    assert fold(rig.log.all()) == rig.awake.state


def test_http_errors_told_not_looped(awake_at):
    # 09:25 心跳叫起她时接口一直 500
    rig = awake_at("08:55", fail_hour=9, fail_times=99)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "11:30"))
    events = rig.events()
    errors = [e for e in events if e.kind == ev.ERROR and e.payload["where"] == "core"]
    # 第一次没想成：作为刺激告诉她、再试一次；又没成就放下，等下一件事（这里是 HEART_GAP 后的心跳），不死循环
    tries = errors[:config.TURN_ATTEMPTS]
    assert len(tries) == config.TURN_ATTEMPTS and hhmm(tries[0]) == hhmm(tries[-1]) == "09:25"
    assert any("脑子卡了一下" in e.payload["text"] for e in events if e.kind == ev.STIMULUS)
    nxt = first(events, ev.STIMULUS, after=tries[-1].seq)
    assert nxt.ts - tries[-1].ts == config.HEART_GAP and BEAT.search(nxt.payload["text"])
    assert "又卡了一下" in nxt.payload["text"]  # 放下时那句附带着，跟着心跳一起给
    assert len(errors) == 2 * config.TURN_ATTEMPTS  # 09:25、09:55 各试两次，10 点接口好了
    calls = [e for e in events if e.kind == ev.MODEL_CALL and e.payload["role"] == "awake"]
    assert len(calls) == len(rig.events(ev.TURN)) + len(errors)


def test_bad_args_told(awake_at):
    rig = awake_at("08:00", arrivals=day_script(DAY)[:1], bad_args_hour=8)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "09:30"))
    read = first(rig.events(), ev.READ)
    bad = first(rig.events(), ev.TOOL_RESULT, lambda e: e.payload["name"] == "quiet", after=read.seq)
    assert "类型不对" in bad.payload["content"] and "没做" in bad.payload["content"]


def test_no_network(day):
    rig, _, _ = day
    assert {r["url"] for r in rig.world.requests} == {config.JEV_URL, config.DEEPSEEK_URL}


# ---- 判断接口（dfy/core/judge.py）----

def senses(events, question, after=0):
    return [e for e in events if e.kind == ev.SENSE and e.payload["question"] == question and e.seq > after]


def test_dm_is_just_a_preview_without_crisis_or_mood(awake_at):
    # 私信不再判危机也不附情绪直觉：只是一条干净的预览
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:10"), "我真的活不下去了")])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:30"))
    events = rig.events()
    assert not [e for e in events if e.kind == ev.CRISIS]
    assert not senses(events, "crisis") and not senses(events, "message")
    told = first(events, ev.STIMULUS, lambda e: "活不下去" in e.payload["text"]).payload["text"]
    assert "预览：「我真的活不下去了」" in told and "拿起来一看" not in told and "感觉" not in told


def test_jev_down_judge_falls_back(awake_at):
    # JEV 挂了：判断接口退到 DeepSeek 替身（finished 照样判得出来），不报错
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:10"), "快回我，急事")],
                   jev_down=[(local(DAY, "10:05"), local(DAY, "12:00"))])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "11:00"))
    events = rig.events()
    told = first(events, ev.STIMULUS, lambda e: "快回我" in e.payload["text"]).payload["text"]
    assert "预览：「快回我，急事」" in told and "感觉" not in told
    assert not [e for e in events if e.kind == ev.ERROR]
    judged = [e for e in events if e.kind == ev.SENSE and e.payload["layer"] == "judge" and e.ts >= local(DAY, "10:05")
              and e.payload["question"] == "finished"]
    assert judged and all(e.payload["by"] == "deepseek" for e in judged)


# ---- 对外能力 ----

class Sent:
    def __init__(self):
        self.calls = []

    def __call__(self, text, image=None):
        self.calls.append((text, image))


def outing_day(tmp_path):
    """一天里她刷过一次 feeds、逛过一次网页（打开 → 点链接 → 往下读 → 看图 → 收藏）、发了一张收藏的图；
    中午 12:50 好好关机重启一次。"""
    plugins, store = outside(tmp_path)
    rig = AwakeRig(local(DAY, "06:50"), arrivals=arrivals(), db=tmp_path / "e.db", plugins=plugins, sender=Sent(),
                   images_dir=tmp_path / "images", persona=lambda: "我是测试用的它。", outing=10)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "12:50"))
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "08:30", days=1))
    return rig, store


def test_a_day_with_feeds_browsing_and_pictures(tmp_path):
    rig, store = outing_day(tmp_path)
    events = rig.events()
    used = [(a.get("block"), a.get("do")) for t in rig.events(ev.TURN) for n, a in calls_of(t) if n == "use"]
    for x in (("新闻", "看"), ("逛", "打开"), ("逛", "点开"), ("逛", "往下读"), ("逛", "细看"), ("收藏", "收"),
              ("聊天", "发")):
        assert x in used
    # 活动记她调的那个工具；工作室里声明的带着它在名片的哪一块（监视器按块上色、屋里的样子按块画）
    started = {e.payload["action"]: e.payload for e in events if e.kind == ev.ACTION_START}
    assert {"studio_my_news_read", "collect", "send"} <= set(started)
    assert (started["studio_my_surf_open"]["label"], started["studio_my_surf_open"]["block"]) == ("逛", "逛")
    assert started["studio_my_news_read"]["block"] == "新闻" and "block" not in started["collect"]
    seen = [e.payload for e in events if e.kind == ev.SEEN]
    assert [p["title"] for p in seen if p["via"] == "studio_my_news_read"] == ["深海鱼为什么长得丑", "围棋 AI 新进展"]
    pages = {p["url"]: p for p in seen if p["via"].startswith("studio_my_surf_")}
    assert set(pages) == {FISH, DEEP}
    assert pages[FISH]["summary"].startswith("刚看了网页：深海鱼为什么长得丑")  # 她看完那一页下一轮写的
    assert "；" in pages[DEEP]["summary"]  # 往下读的那段、看图之后想的都合成一条
    [add] = [e for e in events if e.kind == ev.COLLECT]
    assert add.payload["description"] == "墨镜歪了还一脸得意" and add.payload["storage"] == "身体"
    assert (rig.awake.images_dir / add.payload["file"]).exists()
    out = first(events, ev.MESSAGE_OUT, lambda e: e.payload.get("image"))
    assert out.payload["text"] == "（发了一张图：墨镜歪了还一脸得意）" and out.payload["image"]["id"] == str(add.seq)
    assert any(c[1] and c[1]["data"] == PNG for c in rig.sender.calls)
    assert any(line.text == out.payload["text"] for line in rig.awake.state.dialogue)
    assert [e.payload["unit"] for e in events if e.kind == ev.BROWSED and e.payload.get("unit")] == ["页"]
    # 开一段问一次（醒来、大睡整理完开新的一段），重启接着那段会话时再问一次
    assert len([e for e in events if e.kind == ev.PLUGIN_IO and e.payload["op"] == "list"]) == 3


def test_a_seen_picture_stays_in_the_session(tmp_path):
    # 看过的图不抽（守"只往后加"，缓存不断）：从第一次带上它起，之后这一段的每一轮请求都照样带着
    rig, _ = outing_day(tmp_path)

    def has_image(body):
        return any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"])
                   for m in body.get("messages", ()))

    turns = [r["body"] for r in rig.world.requests if r["url"] == config.DEEPSEEK_URL and "tools" in r["body"]]
    with_image = [i for i, b in enumerate(turns) if has_image(b)]
    assert with_image
    system = turns[with_image[0]]["messages"][0]
    same = [b for b in turns[with_image[0]:] if b["messages"][0] == system]  # 中午重启接着的也是这一段
    assert len(same) > 1 and all(has_image(b) for b in same)
    later = [b for b in turns if b["messages"][0] != system and turns.index(b) > with_image[0]]
    assert later and not any(has_image(b) for b in later)  # 大睡整理完开了新的一段：那之后才不再带它
    assert not any("这张图看过了" in str(m.get("content")) for b in turns for m in b["messages"])


def test_pictures_kept_for_resending_are_cleared_with_the_session(tmp_path):
    # 转好等着每一轮重发的那一份（images/sent）只对这一段有用：开新的一段就清掉
    kept = tmp_path / "images" / config.SENT_IMAGES
    kept.mkdir(parents=True)
    (kept / "web-old.jpg.q80.webp").write_bytes(b"x")
    outing_day(tmp_path)
    assert not list(kept.iterdir())


def test_a_refused_picture_does_not_wedge_the_session(tmp_path, monkeypatch):
    # 模型拒收一张图（DeepSeek 对 520×11700 这种长条回 400）：去掉图重发一次、告诉她没看成，不在原地反复报错；
    # 拒收的记进 error，中午重启接着这一段也不再带它
    import httpx

    from dfy.simworld import FakeAgent

    respond = FakeAgent.respond

    def picky(self, body):
        if any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"])
               for m in body["messages"]):
            return httpx.Response(400, json={"error": {"message": ".messages[9].image[0]: You have uploaded an "
                                                                  "unsupported image.", "type": "invalid_request_error"}})
        return respond(self, body)

    monkeypatch.setattr(FakeAgent, "respond", picky)
    rig, _ = outing_day(tmp_path)
    events = rig.events()
    refused = [e for e in events if e.kind == ev.MODEL_IO and e.payload.get("status") == 400]
    assert len(refused) == 1
    retry = first(events, ev.MODEL_IO, after=refused[0].seq)
    assert retry.payload["status"] == 200
    errors = [e for e in events if e.kind == ev.ERROR]
    assert len(errors) == 1 and errors[0].payload.get("refused_image")
    turns = [r["body"] for r in rig.world.requests if "tools" in r["body"]]
    resent = next(b for b in turns if any("太大或太窄长，没看清" in str(m.get("content")) for m in b["messages"]))
    assert all(isinstance(m.get("content"), str) or m.get("content") is None for m in resent["messages"])


def _has_image(body):
    return any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"])
               for m in body.get("messages", ()))


def test_too_many_pictures_force_a_tidy_instead_of_wedging(tmp_path, monkeypatch):
    # 带着的图太重、模型一包收不下（DeepSeek 回 413。11-21 线上：一段会话 145 张图、50 MB，每一轮都被退回，卡了两个小时）：
    # 不在原地反复报错。当成脑子的余量用光：图只留一句话，身体强制整理，她自己记完、开新一段
    import httpx

    from dfy.simworld import FakeAgent
    from dfy.tools.external import HEAVY

    respond = FakeAgent.respond

    def full(self, body):
        if _has_image(body):
            return httpx.Response(413, json={"error": {"message": "Failed to buffer the request body: length limit "
                                                                  "exceeded", "type": "payload_too_large_error"}})
        return respond(self, body)

    monkeypatch.setattr(FakeAgent, "respond", full)
    rig, _ = outing_day(tmp_path)
    events = rig.events()
    assert len([e for e in events if e.kind == ev.MODEL_IO and e.payload.get("status") == 413]) == 1
    [err] = [e for e in events if e.kind == ev.ERROR]
    assert err.payload["image_bytes"] >= config.CTX_FORCE_BYTES
    assert fold(e for e in events if e.seq <= err.seq).ctx_bytes == err.payload["image_bytes"]
    forced = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "forced"}, after=err.seq)
    end = first(events, ev.SESSION_END, after=forced.seq)
    assert end.payload == {"why": "tidy", "tidy": "forced"}  # 她自己收的尾，不是身体替她收的
    assert first(events, ev.TODAY, after=forced.seq).seq < end.seq  # 整理时记下了这一段
    said = HEAVY.strip()
    tidying = [r["body"] for r in rig.world.requests
               if "tools" in r["body"] and said in json.dumps(r["body"], ensure_ascii=False)]
    assert tidying and not any(_has_image(b) for b in tidying)
    assert any("带着的图太多，刚才没想成" in e.payload["text"] for e in events if e.kind == ev.STIMULUS)
    assert rig.awake.state.ctx_bytes == 0  # 开了新一段：从头算


def test_heavy_pictures_use_up_the_margin_before_the_model_refuses(tmp_path, monkeypatch):
    # 平常不等撞到模型的上限：每一轮带的图一共多重跟着那一轮记下来，到了 CTX_FORCE_BYTES 余量就是 0，身体照常强制整理
    from dfy.tools.external import HEAVY

    monkeypatch.setattr(config, "CTX_FORCE_BYTES", 50)
    rig, _ = outing_day(tmp_path)
    events = rig.events()
    assert not [e for e in events if e.kind == ev.ERROR]
    heavy = first(events, ev.TURN, lambda e: e.payload.get("image_bytes", 0) >= 50)
    turns = [r["body"] for r in rig.world.requests if r["url"] == config.DEEPSEEK_URL and "tools" in r["body"]]
    seen = next(i for i, b in enumerate(turns) if _has_image(b))  # 过线的那一轮照样带着图：新来的那张她看到了
    assert not any(_has_image(b) for b in turns[seen + 1:]) and HEAVY.strip() in json.dumps(turns[seen + 1], ensure_ascii=False)
    forced = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "forced"}, after=heavy.seq)
    assert not [e for e in events if e.kind == ev.TURN and heavy.seq < e.seq < forced.seq]  # 过线后下一圈就强制
    assert first(events, ev.SESSION_END, after=forced.seq).payload["tidy"] == "forced"


def test_a_day_with_plugins_replays_with_zero_divergence(tmp_path):
    rig, _ = outing_day(tmp_path)
    for boot in (0, 1):
        r = replay(rig.log, reason="测试回放", boot=boot, persona=lambda: "我是测试用的它。",
                   images_dir=tmp_path / "images", clock=rig.clock)
        assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
        assert r.compared == r.total and not r.prompt_changes and not r.truncated


# ---- 歇着的时候：来了事把她叫起来，重启接着歇；真的工具（插件来的）走一遍，回放不分叉 ----

def _rest_rig(tmp_path, came=()):
    plugins, _ = outside(tmp_path)
    return AwakeRig(local(DAY, "10:00"), arrivals=list(came), db=tmp_path / "e.db", plugins=plugins, sender=Sent(),
                    images_dir=tmp_path / "images", persona=lambda: "我是测试用的它。", outing=10,
                    rest_at=10, rest_minutes=None)


@pytest.mark.parametrize("how", ["phone", "face"])
def test_something_arriving_in_a_rest_replays_with_zero_divergence(tmp_path, how):
    """出去看完一圈，自己歇下（不定多久）：手机震了、他当面说了话，都把她叫起来；新录的段落回放不分叉。"""
    at = local(DAY, "10:05")
    came = Arrival(at, "在吗") if how == "phone" else Arrival(at, "在吗", device="书房电脑", say_id="s-1")
    rig = _rest_rig(tmp_path, [came])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:30"))
    events = rig.events()
    rest = acts(events, "rest")[0]
    assert rest.payload["why"] == "self" and rest.ts < at  # 确实是歇着的时候到的
    up = first(events, ev.ACT, lambda e: e.payload["act"] == "up", after=rest.seq)
    assert up.payload["why"] == "woke" and up.ts == at
    got = first(events, ev.STIMULUS, lambda e: "在吗" in e.payload["text"]).payload["text"]
    assert got == first(events, ev.STIMULUS, after=up.seq).payload["text"]
    assert "有事来了，回过神来" not in got
    if how == "face":
        assert "他在「书房电脑」上跟我说，我不在那台：「在吗」" in got  # 出去看了一圈：做事就回了自己这边（11-23）
    r = replay(rig.log, reason="测试回放", persona=lambda: "我是测试用的它。", images_dir=tmp_path / "images",
               clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert r.compared == r.total and not r.prompt_changes and not r.truncated
    rig.log.close()


def test_a_restart_in_a_rest_replays_from_either_boot(tmp_path):
    """歇到一半重启，接着歇（断片那份跟着醒来那份给，不把她叫起来）：重启前、重启后的两段各自回放都不分叉。"""
    rig = _rest_rig(tmp_path)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:05"))
    [rest] = acts(rig.events(), "rest")
    assert rig.awake.doing().name == "REST"
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:40"))
    events = rig.events()
    reboot = events.index(rig.events(ev.BOOT)[-1])
    assert not [e for e in events[reboot:] if e.kind == ev.TURN and e.ts < rest.ts + config.HEART_GAP]
    up = first(events, ev.ACT, lambda e: e.payload["act"] == "up", after=rest.seq)
    assert up.payload["why"] == "beat" and up.ts == rest.ts + config.HEART_GAP  # 照原来的歇到心跳那一刻
    told = first(events, ev.STIMULUS, after=up.seq).payload["text"]
    assert "身体停机维护了一阵" in told and "歇了30分钟" in told
    for boot in (0, 1):
        r = replay(rig.log, reason="测试回放", boot=boot, persona=lambda: "我是测试用的它。",
                   images_dir=tmp_path / "images", clock=rig.clock)
        assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    rig.log.close()


def test_replay_uses_the_rates_of_the_boot_it_replays(tmp_path, monkeypatch):
    """回放照原来那次启动记的率算体力、精力，不照 config 里现在的：录的时候歇着回得快、没到心跳体力就满了被叫起来，
    之后率改回去了，回放照样在那一刻起来。"""
    usual = config.FEEL_VIGOR_REST_PER_HOUR
    usual_high = config.FEEL_VIGOR_REST_HIGH_PER_HOUR
    monkeypatch.setattr(config, "FEEL_VIGOR_REST_PER_HOUR", 600.0)
    monkeypatch.setattr(config, "FEEL_VIGOR_REST_HIGH_PER_HOUR", 600.0)
    rig = _rest_rig(tmp_path)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:20"))
    [rest] = acts(rig.events(), "rest")
    up = first(rig.events(), ev.ACT, lambda e: e.payload["act"] == "up", after=rest.seq)
    assert up.payload["why"] == "full" and up.ts - rest.ts < config.HEART_GAP  # 照平时的率要歇到心跳
    monkeypatch.setattr(config, "FEEL_VIGOR_REST_PER_HOUR", usual)
    monkeypatch.setattr(config, "FEEL_VIGOR_REST_HIGH_PER_HOUR", usual_high)
    r = replay(rig.log, reason="测试回放", persona=lambda: "我是测试用的它。", images_dir=tmp_path / "images", clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert r.compared == r.total
    rig.log.close()


# ---- 指针到头，身体强制（dfy/core/feel.py 的 forced；按钱封顶：精力到 0 就强制睡）----

def test_energy_at_zero_forces_sleep(awake_at, monkeypatch):
    """花的钱推着精力往下掉，到 0 身体强制睡（顶替旧的钱的保险丝）：这期间他的私信只进未读、不叫她；
    睡够了算大睡，起来之前照样整理，照实说是身体让她睡的。"""
    monkeypatch.setattr(config, "FEEL_ENERGY_PER_USD", 1e7)  # 想一轮的钱就把精力花光（睡着时花的不算）
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:30"), "在吗")], idle_says="今天天气不错。")
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:01"))
    events = rig.events()
    [slept] = acts(events, "sleep")
    assert slept.payload == {"act": "sleep", "minutes": config.FORCED_SLEEP_MINUTES, "why": "forced"}
    assert hhmm(slept) == "10:00" and rig.awake.state.feel.energy == 0
    [sick] = senses(events, "sick")
    assert not sick.payload["yes"] and sick.seq < slept.seq  # 强制之前问过病了没有：没病
    rig.awake.run_until(local(DAY, "11:00"))
    events = rig.events()
    assert [m.text for m in rig.awake.state.unread] == ["在吗"]  # 私信睡着时不叫她
    assert not [e for e in events if e.kind == ev.TURN and e.seq > slept.seq]
    rig.awake.run_until(local(DAY, "18:10"))
    events = rig.events()
    [tidy] = acts(events, "tidy")
    assert tidy.payload["why"] == "big" and tidy.ts == slept.ts + timedelta(minutes=config.FORCED_SLEEP_MINUTES)
    told = first(events, ev.STIMULUS, after=tidy.seq).payload["text"]
    assert "刚才困得撑不住睡过去了。睡了一大觉，8个多小时" in told
    woke = first(events, ev.SESSION_START, after=tidy.seq)
    assert "手机上有 1 条他的消息还没看" in first(events, ev.STIMULUS, after=woke.seq).payload["text"]


def test_energy_at_zero_forces_sleep_even_while_resting(awake_at, monkeypatch):
    monkeypatch.setattr(config, "FEEL_ENERGY_PER_USD", 1e7)
    rig = awake_at("10:00")  # 假大脑闲着什么都不做：每一轮都是歇
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:00") + config.CORE_TICK)
    assert [e.payload["why"] for e in acts(rig.events(), "sleep")] == ["forced"]
