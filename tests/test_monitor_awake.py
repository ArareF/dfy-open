"""监视器接新身体：在干什么是工具的说法，心跳换成会话健康；
旧身体迁过来的档案照样能看。"""

import json
from datetime import timedelta

import pytest

from dfy import config, memdoc
from dfy import events as ev
from dfy.events import EventLog
from dfy.inbox import Arrival
from dfy.monitor import Vitals
from dfy.simworld import local

from .conftest import DAY, AwakeRig
from .old_archive import MOOD, old_morning

HELLO = "早，今天要加班"


@pytest.fixture
def made(tmp_path):
    """真文件的事件表上接一个新身体（清醒期）。返回 make(到几点, **AwakeRig 的参数) → (rig, vitals)。"""
    opened = []

    def make(until, hhmm="06:50", **kw):
        db = tmp_path / f"events-{len(opened)}.db"
        rig = AwakeRig(local(DAY, hhmm), db=db, **kw)
        rig.awake.boot()
        rig.awake.run_until(until)
        vitals = Vitals(db, tmp_path / "body-alive", tmp_path)
        opened.append((rig, vitals))
        return rig, vitals

    yield make
    for rig, vitals in opened:
        vitals.close()
        rig.log.close()


@pytest.fixture
def written(tmp_path):
    """手写的档案：write(*(时间, 类型, payload)) 追加进去，交回看它的 Vitals。"""
    db = tmp_path / "events.db"
    opened = []

    def write(*events):
        log = EventLog(db)
        for at, kind, payload in events:
            log.append(at, kind, payload)
        log.close()
        if not opened:
            opened.append(Vitals(db, tmp_path / "body-alive", tmp_path))
        return opened[0]

    yield write
    for vitals in opened:
        vitals.close()


def _hhmm(t):
    return f"{t.astimezone(config.LIFE_TZ):%H:%M}"


def test_doing_is_the_tool_label_and_session_health_replaces_the_tick(made):
    rig, vitals = made(local(DAY, "08:20"), arrivals=[Arrival(local(DAY, "08:10"), HELLO)])
    r = vitals.report(local(DAY, "08:20"))
    assert r["tick"] is None and r["activity"]["label"] == "面对面"  # 双方还在电脑前，身体在歇
    sess = r["session"]
    assert sess["state"] == "resting" and sess["until"] is None
    turns = rig.events(ev.TURN)
    assert sess["turns"] == len(turns) and sess["last_turn"] == _hhmm(turns[-1].ts)
    assert not sess["late"]
    assert "reviewed" not in r["night"] and "big" in r["night"]  # 报上次大睡；睡前审是旧身体的
    assert r["feel"]["stages"] and r["feel"]["sick"] is None  # 三根指针
    # 时间轴照旧：活动按工具的说法、上色按类；心跳那一道是每一轮调用
    t = r["today"]
    assert {(s["label"], s["kind"]) for s in t["segments"]} >= {("看手机", "chat"), ("睡觉", "sleep")}
    assert len(t["ticks"]) == len(turns) and t["triggers"] == {"turn": len(turns)}
    # 不露内心记录：他说的、它说出口的、它想的都不出现
    text = json.dumps(r, ensure_ascii=False)
    for secret in (HELLO, "看到了", "嗯，我在", "回他一句"):
        assert secret not in text


# 会话健康（dfy/monitor.py 的 _session_health 是清醒期那一套：睡着看 session is None、歇着看 waiting_until、
# 下一次按走神上限 IDLE_DRIFT 算、连轴转按 action=rest 数）


def test_awake_next_is_when_the_heart_beats(made):
    """醒着闲着：会话健康的"最迟"是身体下一次一定会动的那一刻（心跳补位）。拿身体后来真动的那一刻对。"""
    rig, vitals = made(local(DAY, "08:20"), arrivals=[Arrival(local(DAY, "08:10"), HELLO)])
    sess = vitals.report(local(DAY, "08:20"))["session"]
    rig.awake.run_until(local(DAY, "10:00"))
    beat = next(e.ts for e in rig.events(ev.STIMULUS) if e.ts > local(DAY, "08:20"))
    assert sess["next"] == _hhmm(beat)


def test_rest_and_sleep_show_as_activities_until_when(made):
    """歇着、睡着：手上的活动是"歇着""睡觉"，到几点照实；大睡醒来前整理完开新一段，会话从醒来那一刻算。"""
    rig, vitals = made(local(DAY, "09:05"), hhmm="09:00", rest_at=9, rest_minutes=30, there=False)
    r = vitals.report(local(DAY, "09:05"))
    assert r["activity"]["label"] == "歇着" and r["activity"]["until"] == "09:30"
    assert r["session"]["until"] == r["session"]["next"] == "09:30"
    rig, vitals = made(local(DAY, "23:58"), idle_says="没什么事。")
    r = vitals.report(local(DAY, "23:58"))
    assert r["activity"]["label"] == "睡觉" and r["activity"]["until"] == "10-25 07:30"
    rig.awake.run_until(local(DAY, "07:40", days=1))
    sess = vitals.report(local(DAY, "07:40", days=1))["session"]
    # 体力和精力都恢复到上限时会早于闹钟醒来，会话起点要跟着实际醒来的时间。
    wake = next(e for e in rig.events(ev.ACT) if e.ts > local(DAY, "23:58") and e.payload["act"] == "up")
    assert wake.ts <= local(DAY, "07:30", days=1)
    assert sess["state"] == "awake" and sess["since"] == _hhmm(wake.ts)


def test_her_own_rest_is_not_a_forced_one(made):
    """歇着（rest）：在场是歇着，到几点照实；自己歇的不是身体让的，不算到头。"""
    rig, vitals = made(local(DAY, "09:05"), hhmm="09:00", rest_at=9, rest_minutes=30, there=False)
    r = vitals.report(local(DAY, "09:05"))
    sess = r["session"]
    assert sess["state"] == "resting" and not sess["forced"] and sess["next"] == sess["until"] == "09:30"
    assert "forced:rest" not in r["today"]["counts"]
    seg = next(s for s in r["today"]["segments"] if s["label"] == "歇着")
    assert seg["kind"] == "rest" and "forced" not in seg
    rig, vitals = made(local(DAY, "08:20"), arrivals=[Arrival(local(DAY, "08:10"), HELLO)])
    assert any(e.payload.get("act") == "rest" and e.payload.get("why") == "self" for e in rig.events(ev.ACT))
    assert "forced:rest" not in vitals.report(local(DAY, "08:20"))["today"]["counts"]


def test_a_pause_after_work_shows_the_work_and_until_when(written):
    """做完一串以后的停顿（11-14）：活动还是刚做的那件事，带着到几点；会话健康单独一种状态（pausing），下一次就是停完那一刻。
    时间轴上接着那件事画下去，"已经多久"从头一回算；停完就是手上没事。"""
    def start(name, label, hhmm, **kw):
        return (local(DAY, hhmm), ev.ACTION_START, {"action": name, "label": label, "params": {}} | kw)

    until = local(DAY, "09:07")
    pace = {"pace": {"did": ["在工作室"], "since": local(DAY, "09:00").isoformat(), "tokens": 5500}}
    vitals = written(
        (local(DAY, "08:59"), ev.BOOT, {"body": "awake"}),
        (local(DAY, "08:59"), ev.SESSION_START, {"kind": "awake", "system": "…", "tools": "…"}),
        start("studio_run", "在工作室", "09:00", work=True),
        (local(DAY, "09:02"), ev.ACTION_END, {"action": "studio_run", "why": "switch"}),
        start("studio_run", "在工作室", "09:02", params=pace, until=until.isoformat(), wait={"wake_on_message": True}))
    r = vitals.report(local(DAY, "09:05"))
    assert r["session"]["state"] == "pausing" and r["session"]["next"] == r["session"]["until"] == "09:07"
    assert r["activity"]["label"] == "在工作室" and r["activity"]["until"] == "09:07" and r["activity"]["for"] == "5分钟"
    segs = [x for x in r["today"]["segments"] if x["kind"] != "none"]
    assert [(s["from"], s["to"], s["label"], s["kind"]) for s in segs] == [(540, 545, "在工作室", "studio")]
    assert "tokens" not in json.dumps(r["activity"], ensure_ascii=False)
    written((until, ev.ACTION_END, {"action": "studio_run", "why": "done"}))
    r = vitals.report(local(DAY, "09:10"))
    assert r["session"]["state"] == "awake" and r["activity"]["label"] == "没在干什么"


def test_asleep_until_when(made):
    # 没事干只说一句，23 点以后去睡，睡到 07:30
    rig, vitals = made(local(DAY, "23:58"), idle_says="没什么事。")
    sess = vitals.report(local(DAY, "23:58"))["session"]
    assert sess["state"] == "asleep" and sess["until"] == sess["next"] == "10-25 07:30"
    assert not vitals.report(local(DAY, "03:00", days=1))["session"]["late"]


def test_an_old_chat_quiet_is_no_longer_a_deadline(written):
    """聊天安静的追问拿掉了（11-14）：旧档案里的 chat_quiet 照样折叠，但身体不会在那一刻动，监视器不拿它当"下一次"。"""
    at = local(DAY, "10:00")
    vitals = written((at, ev.BOOT, {"body": "awake"}),
                     (at, ev.SESSION_START, {"kind": "awake", "system": "…", "tools": "…"}),
                     (at, ev.STIMULUS, {"text": "醒了。"}),
                     (at, ev.CHAT_QUIET, {"until": (at + timedelta(minutes=3)).isoformat()}))
    sess = vitals.report(at + timedelta(minutes=1))["session"]
    assert sess["state"] == "awake" and sess["next"] == "11:00"  # 只剩走神上限


def test_monitor_never_writes_to_archive(made):
    rig, vitals = made(local(DAY, "09:00"), arrivals=[Arrival(local(DAY, "08:10"), HELLO)])
    before = [e.seq for e in rig.events()]
    now = local(DAY, "09:00")
    vitals.report(now)
    vitals.history(now.date(), 3, now)
    added = [e for e in rig.events() if e.seq not in before]
    assert added == []


def test_chatting_shows_as_an_activity_without_any_tool(written):
    """说话不是工具、手机震时自动读也不开活动（dfy/awake.py）：监视器按消息的时间补出"和他聊"。"""
    vitals = written(
        (local(DAY, "08:00"), ev.BOOT, {"activity": None}),
        (local(DAY, "08:00"), ev.SESSION_START, {"kind": "awake", "system": "…", "tools": "…"}),
        (local(DAY, "09:00"), ev.ACTION_START, {"action": "wait", "label": "发呆",
                                                "until": local(DAY, "10:00").isoformat()}),
        (local(DAY, "09:40"), ev.MESSAGE_IN, {"text": "在吗"}),
        (local(DAY, "09:40"), ev.ACTION_END, {"action": "wait", "why": "message"}),
        (local(DAY, "09:41"), ev.TURN, {"content": "在", "tool_calls": []}),
        (local(DAY, "09:42"), ev.MESSAGE_OUT, {"text": "在", "part": 0, "of": 1}),
        (local(DAY, "09:44"), ev.MESSAGE_IN, {"text": "嗯"}),
        (local(DAY, "09:45"), ev.MESSAGE_OUT, {"text": "嗯", "part": 0, "of": 1}))
    r = vitals.report(local(DAY, "09:44"))
    segs = [x for x in r["today"]["segments"] if x["kind"] != "none"]  # 手上没事的那几段另有测试（test_monitor.py）
    # 发呆在消息来的时候让位；没有工具的那几分钟是"和他聊"
    assert [(s["label"], s["kind"]) for s in segs] == [("发呆", "idle"), ("和他聊", "chat")]
    assert (segs[-1]["from"], segs[-1]["to"]) == (580.0, 584.0)
    assert r["activity"]["label"] == "和他聊" and r["activity"]["for"] == "4分钟"
    # 聊完安静下来就不再算聊天
    assert vitals.report(local(DAY, "09:48"))["activity"]["label"] == "没在干什么"


def test_his_messages_while_it_sleeps_are_not_chat(written):
    """睡着时手机震了、攒着没看：只有 message_in、没有回过，不算聊天。"""
    vitals = written((local(DAY, "23:00"), ev.ACTION_START, {"action": "sleep", "label": "睡觉",
                                                             "until": local(DAY, "07:00", 1).isoformat()}),
                     (local(DAY, "03:00", 1), ev.MESSAGE_IN, {"text": "睡了吗"}))
    r = vitals.report(local(DAY, "04:00", 1))
    assert [(s["label"], s["kind"]) for s in r["today"]["segments"]] == [("睡觉", "sleep")]
    assert r["activity"]["label"] == "睡觉"


def test_chat_fills_only_the_gaps(written):
    """工具的活动块优先：聊天只填两段活动之间、和活动之外的空档。"""
    def act(name, label, a, b):
        return [(local(DAY, a), ev.ACTION_START, {"action": name, "label": label}),
                (local(DAY, b), ev.ACTION_END, {"action": name, "why": "done"})]

    said = [(local(DAY, hhmm), kind, {"text": "…"}) for hhmm, kind in (
        ("10:12", ev.MESSAGE_IN), ("10:14", ev.MESSAGE_OUT), ("10:19", ev.MESSAGE_OUT), ("10:23", ev.MESSAGE_OUT),
        ("10:25", ev.MESSAGE_IN), ("11:00", ev.MESSAGE_IN), ("11:01", ev.MESSAGE_OUT))]
    events = act("wait", "发呆", "10:10", "10:20") + act("look_at_phone", "看手机", "10:25", "10:30") + said
    vitals = written(*sorted(events, key=lambda x: x[0]))
    segs = [x for x in vitals.report(local(DAY, "12:00"))["today"]["segments"] if x["kind"] != "none"]
    assert [(s["from"], s["to"], s["label"]) for s in segs] == [
        (610, 620, "发呆"), (620, 625, "和他聊"), (625, 630, "看手机"), (660, 663, "和他聊")]


def test_waiting_out_a_video_counts_as_watching_it(written):
    """（11-14 以前录的档案）打开视频以后按时长 wait（换事时身体先记 action_end switch）：还是在刷 B 站，不画成发呆；
    做完别的（这一轮没调工具）再 wait 的，照旧是发呆。现在没有 wait 了，做完一串以后的停顿见上面那条。"""
    def start(name, label, hhmm, **kw):
        return (local(DAY, hhmm), ev.ACTION_START, {"action": name, "label": label} | kw)

    def end(name, hhmm, why):
        return (local(DAY, hhmm), ev.ACTION_END, {"action": name, "why": why})

    vitals = written(
        start("bili_open", "刷 B 站", "09:00"), end("bili_open", "09:00", "switch"),
        start("wait", "发呆", "09:00", until=local(DAY, "09:08").isoformat()), end("wait", "09:08", "switch"),
        start("bili_comments", "刷 B 站", "09:08"), end("bili_comments", "09:08", "switch"),
        start("wait", "发呆", "09:08", until=local(DAY, "09:10").isoformat()))
    r = vitals.report(local(DAY, "09:09"))
    segs = [x for x in r["today"]["segments"] if x["kind"] != "none"]
    assert [(s["from"], s["to"], s["label"], s["kind"]) for s in segs] == [(540, 549, "刷 B 站", "bili")]
    assert r["activity"]["label"] == "刷 B 站" and r["activity"]["for"] == "9分钟"
    written(end("wait", "09:10", "done"),
            start("wait", "发呆", "09:15", until=local(DAY, "09:20").isoformat()))
    segs = [x for x in vitals.report(local(DAY, "09:20"))["today"]["segments"] if x["kind"] != "none"]
    assert [(s["label"], s["kind"]) for s in segs] == [("刷 B 站", "bili"), ("发呆", "idle")]


def test_activity_start_survives_a_restart_while_asleep(written):
    """睡着时重启：页面上的"已经多久"接着原来那会儿算，不从头开始。"""
    wake = local(DAY, "07:00", 1).isoformat()
    vitals = written(
        (local(DAY, "22:00"), ev.SESSION_START, {"kind": "awake", "system": "…", "tools": "…"}),
        (local(DAY, "23:00"), ev.ACTION_START, {"action": "sleep", "label": "睡觉", "until": wake}),
        (local(DAY, "23:00"), ev.SESSION_END, {"why": "done", "asleep_until": wake}),
        (local(DAY, "02:00", 1), ev.BOOT, {"activity": "sleep", "body": "awake", "downtime_seconds": 8}))
    r = vitals.report(local(DAY, "08:00", 1))
    assert r["activity"]["label"] == "睡觉" and r["activity"]["for"] == "9个多小时"
    assert [(s["from"], s["to"]) for s in r["today"]["segments"]] == [(0, 480)]  # 跨过重启还是连着的一段


def test_context_is_the_last_calls_prompt_share_of_the_window(written):
    """会话那一行给最近一次调用的上下文占窗口多少：开新会话也不清（问的是最近一次调用）。"""
    session = {"kind": "awake", "system": "…", "tools": "…"}
    vitals = written((local(DAY, "08:00"), ev.SESSION_START, session),
                     (local(DAY, "08:01"), ev.TURN, {"content": "…", "tool_calls": [], "prompt_tokens": 122_174}))
    ctx = vitals.report(local(DAY, "08:02"))["context"]
    assert ctx.items() >= {"tokens": 122_174, "force": config.CTX_FORCE, "ratio": round(122_174 / config.CTX_FORCE, 4),
                           "tone": None, "at": "08:01"}.items()
    # 几条线是脑子的余量换档的地方（dfy/core/feel.py）：余量到 40 有点乱、到 20 很乱、到 0 强制整理
    assert [(x["label"], x["at"]) for x in ctx["lines"]] == [
        ("有点乱", config.CTX_FORCE * 6 // 10), ("很乱", config.CTX_FORCE * 8 // 10), ("装满了", config.CTX_FORCE)]
    assert ctx["detail"]["trend"] == [["08:01", 122_174]] and ctx["detail"]["turns"] == 1
    # 歇完开新的一段会话：最近一次调用还是刚才那一轮；走势从这段重新画，记着上一段是歇下来的
    written((local(DAY, "08:03"), ev.SESSION_END, {"why": "rest"}),
            (local(DAY, "08:04"), ev.SESSION_START, session | {"after": "rest"}))
    ctx = vitals.report(local(DAY, "08:05"))["context"]
    assert ctx["tokens"] == 122_174
    assert ctx["detail"] | {"chars": None} == {"since": "08:04", "turns": 0, "before": {"why": "rest"}, "trend": [],
                                               "chars": None, "results": {}, "images_now": 0, "image_trims": 0,
                                               "content_risks": 0, "cache": None}
    # 余量不到 40（有点乱）黄、用光了（强制整理）红：和她身上那根数同一把尺子
    written((local(DAY, "08:10"), ev.TURN, {"content": "…", "tool_calls": [], "prompt_tokens": config.CTX_FORCE * 6 // 10 + 1}))
    assert vitals.report(local(DAY, "08:11"))["context"]["tone"] == "warn"
    written((local(DAY, "08:12"), ev.TURN, {"content": "…", "tool_calls": [], "prompt_tokens": config.CTX_FORCE}))
    assert vitals.report(local(DAY, "08:13"))["context"]["tone"] == "bad"


# 插件清单（plugin_io list）：feeds 的 rss 自己写了说法，bili 连不上
LISTING = {"feeds": {"ok": True, "tools": [{"name": "rss", "input_schema": {"type": "object", "properties": {}},
                                            "meta": {"dfy": {"label": "看订阅", "level": "read"}}}]},
           "bili": {"ok": False, "error": "连不上"}}


def test_activities_are_coloured_by_kind_and_named_from_the_plugin_listing(written):
    """时间轴按类上色；action_start 没带说法的（旧身体的"插件.工具"、新身体的"插件_工具"）按插件清单的声明起名。"""
    def act(name, a, b, label=None):
        start = {"action": name} | ({"label": label} if label else {})
        return [(local(DAY, a), ev.ACTION_START, start), (local(DAY, b), ev.ACTION_END, {"action": name})]

    vitals = written((local(DAY, "09:00"), ev.PLUGIN_IO, {"op": "list", "result": LISTING}),
                     *act("feeds.rss", "09:00", "09:10"), *act("feeds_rss", "09:10", "09:20"),
                     *act("bili_search", "09:30", "09:40", "刷 B 站"), *act("bili.open", "09:40", "09:50"),
                     *act("studio_run", "10:00", "10:10", "在工作室"),
                     *act("show_studio_picture", "10:10", "10:11", "给他看工作室的图"),
                     *act("settle", "10:20", "10:30", "歇着"), *act("rest", "10:30", "10:40", "歇着"))
    segs = [x for x in vitals.report(local(DAY, "11:00"))["today"]["segments"] if x["kind"] != "none"]
    assert [(s["label"], s["kind"]) for s in segs] == [
        ("看订阅", "feeds"), ("刷 B 站", "bili"), ("bili.open", "bili"), ("在工作室", "studio"),
        ("给他看工作室的图", "chat"), ("歇着", "rest")]


def test_faults_and_its_computer(written):
    """故障那一栏（第 15 节）：插件连不上、判断层退到替身、消息没发出去；搜索按次花的钱也记在花费上。"""
    vitals = written(
        (local(DAY, "09:00"), ev.BOOT, {"body": "awake"}),
        (local(DAY, "09:00"), ev.PLUGIN_IO, {"op": "list", "result": LISTING}),
        (local(DAY, "09:10"), ev.PERCEIVER_SWITCH, {"to": "fallback"}),
        (local(DAY, "09:20"), ev.PERCEIVER_SWITCH, {"to": "fallback"}),
        (local(DAY, "09:30"), ev.PLUGIN_IO, {"op": "call", "plugin": "web", "tool": "search", "cost": 0.004}),
        (local(DAY, "09:40"), ev.MESSAGE_OUT, {"text": "在吗", "failed": "Discord 断了"}))
    r = vitals.report(local(DAY, "10:00"))
    assert r["computer"] == {"checked": "09:00", "plugins": {"feeds": True, "bili": False},
                             "blocks": [{"name": "feeds", "count": 1}]}
    assert r["faults"]["perceiver_switches_today"] == 2 and r["faults"]["send_failed"] == "09:40"
    assert r["today"]["spend_by_hour"][9] == pytest.approx(0.004) and r["spend"]["today"] == pytest.approx(0.004)
    # 过了一天，退到替身的次数从零算起
    assert vitals.report(local(DAY, "10:00", 1))["faults"]["perceiver_switches_today"] == 0
    # 之后又发出去了一条：Discord 好了，提醒条不再挂着
    written((local(DAY, "09:50"), ev.MESSAGE_OUT, {"text": "在吗", "part": 0, "of": 1}))
    assert vitals.report(local(DAY, "10:00"))["faults"]["send_failed"] is None


def test_only_real_sleep_is_marked_for_folding(made):
    _, vitals = made(local(DAY, "08:20"), arrivals=[Arrival(local(DAY, "08:10"), HELLO)])
    segs = vitals.report(local(DAY, "08:20"))["today"]["segments"]
    assert [s["label"] for s in segs if s.get("asleep")] == ["睡觉"]
    assert all(s.get("asleep") for s in segs if s["label"] == "睡觉")


def test_a_night_leaves_new_layers_and_a_new_session(made):
    rig, vitals = made(local(DAY, "08:00", days=1), arrivals=[Arrival(local(DAY, "08:10"), HELLO)])
    vitals.report(local(DAY, "08:00", days=1))
    s = vitals.state
    assert memdoc.plain(s.longterm) == rig.agent.night_memory and memdoc.plain(s.learned) == rig.agent.night_learned
    assert [(x.text, f"{x.day:%m-%d}") for x in s.diaries] == [(rig.agent.diary, "10-24")]
    # 假大脑的"明天"按记的那一刻算：是大睡醒来前（10-25 早上）整理时记的
    assert [(x.text, f"{x.due:%m-%d}") for x in s.agreements] == [("明天问问他还累不累", "10-26")]
    # 两段会话：上一段是大睡醒来前整理完结束的
    [end] = rig.events(ev.SESSION_END)
    assert len(rig.events(ev.SESSION_START)) == 2 and end.payload["why"] == "tidy" and end.payload["tidy"] == "big"


def test_old_archive_after_migration(tmp_path):
    """旧身体跑过、换了新身体：旧的笔记本和心情还折得出来，搬进了新几层；旧身体那天的时间轴照旧。"""
    db = tmp_path / "events.db"
    log = EventLog(db)
    old_morning(log, DAY, shutdown=False)
    log.close()
    rig = AwakeRig(local(DAY, "10:00"), db=db)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:30"))
    vitals = Vitals(db, tmp_path / "body-alive", tmp_path)
    now = local(DAY, "10:30")
    r = vitals.report(now)
    assert r["tick"] is None and r["session"]["state"]
    old = vitals.state.old
    mood = next(x for x in old.notebook if x.title == "心情")
    assert mood.source == "迁移" and old.mood == mood.text
    longterm = memdoc.plain(vitals.state.longterm)
    assert "## 心情" in longterm and MOOD in longterm
    # 旧身体那一天的时间轴：旧活动名照旧的说法
    labels = {s["label"] for s in r["today"]["segments"]}
    assert {"发呆", "睡觉"} <= labels
    vitals.close()
    rig.log.close()


def test_api_breakdown_and_what_it_did_today(written):
    """API 明细按哪家、用途、模型分（搜索算 DeepSeek，画画是 OpenAI），每小时花费也按家分；今天做了什么只有次数，
    群里说了什么、画了什么不上页面。"""
    grp = {"kind": "message", "channel": "c1", "channel_name": "一般", "platform_id": "p1", "author_id": "a1",
           "author": "路人", "him": False, "text": "群里的秘密"}
    vitals = written(
        (local(DAY, "09:00"), ev.BOOT, {"body": "awake"}),
        (local(DAY, "09:00"), ev.PLUGIN_IO, {"op": "list", "result": LISTING}),
        (local(DAY, "09:05"), ev.MODEL_CALL, {"role": "awake", "provider": "deepseek", "model": "deepseek-flash",
                                              "ok": True, "cost": 0.01, "input_tokens": 1000, "cache_hit_tokens": 800,
                                              "output_tokens": 50}),
        (local(DAY, "09:06"), ev.MODEL_CALL, {"role": "perceive", "provider": "openrouter", "model": config.JEV_MODEL,
                                              "ok": False, "cost": 0.0}),
        (local(DAY, "09:07"), ev.PLUGIN_IO, {"op": "call", "plugin": "deepseek", "tool": "search", "args": {},
                                             "result": {}, "cost": 0.001}),
        # 帮手记的是 ASSIST_PROVIDERS 里的名字，花费算在付钱的那家
        (local(DAY, "09:07"), ev.MODEL_CALL, {"role": "look", "provider": "gemini", "model": "gemini-4-hydrogen",
                                              "ok": True, "cost": 0.002}),
        (local(DAY, "09:08"), ev.PLUGIN_IO, {"op": "call", "plugin": "feeds", "tool": "read", "args": {}, "error": "断了"}),
        (local(DAY, "10:10"), ev.DRAW, {"prompt": "一只狐狸", "groups": ["c1"], "usage": {"input_tokens": 9, "output_tokens": 90},
                                        "cost": 0.006}),
        (local(DAY, "10:10"), ev.DRAW, {"prompt": "一只猫", "groups": [], "by": "Nano Banana", "cost": 0.04,
                                        "usage": {"promptTokenCount": 12, "candidatesTokenCount": 1120}}),
        (local(DAY, "10:10"), ev.DRAW, {"prompt": "一只兔", "groups": [], "by": "Codex", "error": "Codex 正在处理另一件事"}),
        (local(DAY, "10:10"), ev.DRAW, {"prompt": "一只兔", "groups": [], "by": "Grok", "cost": 0.04,
                                        "usage": {"input_tokens": 20, "output_tokens": 100, "cost_in_usd_ticks": 400_000_000}}),
        (local(DAY, "10:11"), ev.GROUP_IN, grp),
        (local(DAY, "10:12"), ev.GROUP_READ, {"channel": "c1", "upto": 1, "n": 1, "warned": 1}),
        (local(DAY, "10:13"), ev.GROUP_OUT, {"channel": "c1", "channel_name": "一般", "text": "我说的", "part": 0, "of": 1}),
        (local(DAY, "10:14"), ev.SENSE, {"layer": "reflex", "question": "leak", "by": None, "where": "draw（描述要发给 OpenAI）",
                                         "blocked": True, "checked": False}),
        (local(DAY, "10:15"), ev.MESSAGE_IN, {"text": "在吗", "app": "qq"}))
    r = vitals.report(local(DAY, "11:00"))
    t = r["today"]
    api = {(a["provider"], a["role"]): a for a in t["api"]}
    assert set(api) == {("deepseek", "awake"), ("openrouter", "perceive"), ("deepseek", "web_search"), ("openai", "draw"),
                        ("google", "look"), ("google", "draw"), ("codex", "draw"), ("xai", "draw")}
    assert t["spend_api"]["google"][9] == pytest.approx(0.002) and "gemini" not in t["spend_api"]
    assert api["deepseek", "awake"].items() >= {"calls": 1, "failed": 0, "tokens_in": 1000, "cache_hit": 800, "tokens_out": 50,
                                             "model": "deepseek-flash", "last": 545.0}.items()
    assert api["openrouter", "perceive"]["failed"] == 1 and api["openai", "draw"]["model"] == "gpt-image-2.6-sunburst"
    assert api["google", "draw"].items() >= {"model": "gemini-nano-banana-3", "tokens_in": 12, "tokens_out": 1120}.items()
    assert api["codex", "draw"].items() >= {"model": "codex", "calls": 1, "failed": 1, "cost": 0.0}.items()
    assert api["xai", "draw"].items() >= {"model": "grok-imagine-image-2.0", "tokens_in": 20, "tokens_out": 100, "cost": 0.04}.items()
    assert sum(a["cost"] for a in t["api"]) == pytest.approx(sum(t["spend_by_hour"]))
    assert t["spend_api"]["deepseek"][9] == pytest.approx(0.011) and t["spend_api"]["openai"][10] == pytest.approx(0.006)
    # 它电脑里的插件今天调了几次；搜索算 DeepSeek 的 API，不算插件
    assert t["plugins"] == {"feeds": {"calls": 1, "failed": 1}}
    c = t["counts"]
    assert c["draw"] == 3 and c["draw_failed"] == 1 and c["draw_group"] == 1 and c["leak"] == c["leak:draw"] == c["unchecked"] == 1
    assert c["in:qq"] == 1
    assert t["groups"] == [{"name": "一般", "in": 1, "read": 1, "warned": 1, "out": 1}]
    text = json.dumps(r, ensure_ascii=False)
    for secret in ("群里的秘密", "我说的", "一只狐狸", "在吗"):
        assert secret not in text


def test_context_detail_counts_chars_of_each_part_without_content(written):
    """上下文点开：这段会话里系统提示、推给它的、它说的、它想的、调工具的参数、工具结果各多少字，最近一次缓存命中。"""
    call = {"id": "c1", "type": "function", "function": {"name": "web_search", "arguments": '{"q":"猫"}'}}
    vitals = written(
        (local(DAY, "08:00"), ev.SESSION_START, {"kind": "awake", "system": "系统提示五个", "tools": "…"}),
        (local(DAY, "08:01"), ev.STIMULUS, {"text": "他说了句秘密"}),
        (local(DAY, "08:02"), ev.MODEL_CALL, {"role": "awake", "provider": "deepseek", "model": "deepseek-flash", "ok": True,
                                              "cost": 0.0, "input_tokens": 1000, "cache_hit_tokens": 900}),
        (local(DAY, "08:02"), ev.TURN, {"content": "好", "reasoning": "想一想", "tool_calls": [call], "prompt_tokens": 1000}),
        (local(DAY, "08:03"), ev.TOOL_RESULT, {"call_id": "c1", "name": "web_search", "content": "结果十个字在这里了",
                                               "images": [{"file": "a.png"}]}))
    d = vitals.report(local(DAY, "08:05"))["context"]["detail"]
    assert d["chars"] == {"system": 6, "stimulus": 6, "said": 1, "thought": 3, "calls": 9, "results": 9}
    assert d["results"] == {"results": 1, "images": 1} and d["cache"] == {"in": 1000, "hit": 900}
    assert "秘密" not in json.dumps(d, ensure_ascii=False)
