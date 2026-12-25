"""监视器看 core 的档案（dfy/monitor.py、dfy/vitals.py）：在场（做事、歇、睡、整理、病了）、三根指针和最近几次到头、
等着她的、上次大睡；时间轴上身体让的、病着的、指针的走势和到头的那几下。"""

import json

import pytest

from dfy import config
from dfy import events as ev
from dfy.core import feel
from dfy.events import EventLog
from dfy.monitor import PAGE, Vitals
from dfy.simworld import local
from dfy.tools.external import PUBLIC

from .conftest import DAY

BOOT = {"downtime_seconds": None, "activity": None, "body": config.CORE_BODY}
SESSION = {"kind": "core", "system": "…", "tools": "", "tool_names": []}


@pytest.fixture
def written(tmp_path):
    """手写一段 core 的档案：write(*(时间, 类型, payload)) 追加进去，交回看它的 Vitals（同一个，接着折）。"""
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


def at(hhmm, days=0):
    return local(DAY, hhmm, days)


def started(hhmm, action, label):
    return at(hhmm), ev.ACTION_START, {"action": action, "label": label, "params": {}, "until": None}


def test_face_during_quiet_and_the_boundaries_of_being_together(written):
    """同一台前才算面对面。跨日、切工具、短暂停机、离开都不能靠上一段猜。"""
    v = written((at("23:50"), ev.BOOT, BOOT), started("23:50", "rest", "歇着"),
                (at("23:51"), ev.DEVICE, {"name": "电脑", "on": True}),
                (at("23:52"), ev.PRESENCE, {"device": "电脑", "on": True}))
    assert v.report(at("23:53"))["activity"]["label"] == "歇着"
    written((at("23:55"), ev.MOVE, {"to": "电脑"}))
    assert v.report(at("23:55"))["activity"]["label"] == "面对面"
    assert v.report(at("00:01", 1))["activity"]["for"] == "6分钟"
    written((at("00:02", 1), ev.ACTION_START, {"action": "studio_open", "label": "打开", "block": "社交收件箱"}),
            (at("00:03", 1), ev.ACTION_END, {"action": "studio_open"}),
            (at("00:04", 1), ev.SHUTDOWN, {}),
            (at("00:05", 1), ev.BOOT, BOOT),
            (at("00:06", 1), ev.MESSAGE_OUT, {"via": "face", "text": "当面"}),
            (at("00:07", 1), ev.PRESENCE, {"device": "电脑", "on": False}))
    now = at("00:07", 1)
    assert v.report(now)["activity"]["label"] == "没在干什么"
    before, after = v.history(now.date(), 2, at("00:09", 1))["days"]
    assert [(x["from"], x["to"], x["kind"]) for x in before["segments"]] == [
        (1430, 1435, "rest"), (1435, 1440, "face")]
    assert [(x["from"], x["to"], x["kind"]) for x in after["segments"]] == [
        (0, 2, "face"), (2, 3, "browser"), (3, 4, "face"), (5, 7, "face"), (7, 9, "none")]
    assert after["out"] == [6]


def test_private_chat_and_forced_rest_during_face(written):
    v = written((at("09:00"), ev.BOOT, BOOT), started("09:00", "rest", "歇着"),
                (at("09:01"), ev.MESSAGE_IN, {"text": "私信"}),
                (at("09:02"), ev.MESSAGE_OUT, {"text": "回复"}))
    assert v.report(at("09:02"))["activity"]["label"] == "和他聊"
    assert v.report(at("09:04"))["activity"]["label"] == "歇着"
    written((at("09:05"), ev.DEVICE, {"name": "电脑", "on": True}),
            (at("09:05"), ev.PRESENCE, {"device": "电脑", "on": True}),
            (at("09:05"), ev.MOVE, {"to": "电脑"}),
            (at("09:06"), ev.ACT, {"act": "rest", "minutes": 30, "why": "forced"}),
            started("09:06", "rest", "歇着"))
    r = v.report(at("09:10"))
    assert r["activity"]["label"] == "歇着" and r["pet"]["facing"]
    assert [(s["kind"], s["to"] - s["from"]) for s in r["today"]["segments"]] == [
        ("rest", 1), ("chat", 3), ("rest", 1), ("face", 1), ("rest", 4)]
    assert r["today"]["segments"][-1]["forced"]


def test_background_jobs_and_failed_messages_are_independent(written):
    v = written((at("08:00"), ev.BOOT, BOOT), (at("08:01"), ev.MEDIA_TASK, {"op": "start", "kind": "draw"}),
                (at("08:02"), ev.HELPER, {"op": "start", "task": "不展示任务正文"}),
                (at("08:03"), ev.MESSAGE_OUT, {"via": "qq", "failed": "失败", "text": "私信"}),
                (at("08:04"), ev.MESSAGE_OUT, {"via": "discord", "text": "发出"}))
    r = v.report(at("08:05"))
    assert r["waiting"]["running"] == {"draw": 1, "helper": 1}
    assert r["faults"]["send_failures"] == {"qq": "08:03"}
    written((at("08:06"), ev.MEDIA_TASK, {"op": "broken", "kind": "draw", "id": 2}),
            (at("08:07"), ev.HELPER, {"op": "done", "id": 3, "ok": True}),
            (at("08:08"), ev.MESSAGE_OUT, {"via": "qq", "text": "发出"}))
    r = v.report(at("08:09"))
    assert not r["waiting"]["running"] and not r["faults"]["send_failures"]


def test_monitor_page_includes_animation_summary_and_provider_style():
    page = PAGE.read_text(encoding="utf-8")
    assert '.p-xai{' in page
    assert 'animate: "动图"' in page
    assert 'n("animate")' in page


def test_working_shows_the_needles_and_the_heart(written):
    vitals = written((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION),
                     (at("08:05"), ev.TURN, {"content": "", "tool_calls": [], "prompt_tokens": 320_000}))
    r = vitals.report(at("08:10"))
    assert r["session"]["state"] == "awake" and r["session"]["next"] == "08:35"  # 心跳：最近一次有动静 + HEART_GAP
    f = r["feel"]
    assert f["stages"][2] == "有点乱" and f["margin"] == pytest.approx(36) and f["ends"] == [] and f["sick"] is None
    assert f["energy"] < 50  # 醒着精力自己往下走：推到了现在
    assert r["context"]["tone"] == "warn" and r["boot"]["kernel"] == "core"

    written((at("08:05"), ev.ACTION_START, {"action": "idle", "label": "发呆", "until": at("09:05").isoformat()}))
    sess = vitals.report(at("08:40"))["session"]
    assert sess["next"] == sess["until"] == "09:05" and not sess["late"]


def test_a_forced_rest_is_marked_and_counted(written):
    vitals = written((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION),
                     (at("08:20"), ev.ACT, {"act": "rest", "minutes": 30, "why": "forced"}),
                     started("08:20", "rest", "歇着"))
    r = vitals.report(at("08:25"))
    s = r["session"]
    assert s["state"] == "resting" and s["forced"] and s["until"] == s["next"] == "08:50"
    assert r["feel"]["ends"][0] | {"over": None} == {"at": "08:20", "what": "rest", "vigor": 50, "energy": r["feel"]["ends"][0]["energy"],
                                                     "over": None, "over_vigor": None, "over_energy": None}
    t = r["today"]
    seg = t["segments"][-1]
    assert (seg["label"], seg["kind"], seg.get("forced")) == ("歇着", "rest", True)
    assert t["ends"] == [{"at": 500.0, "what": "rest"}] and t["counts"]["forced:rest"] == 1
    # 歇完起来：那次到头记下结束时的数；接着她自己歇的那段不算身体让的
    written((at("08:50"), ev.ACT, {"act": "up", "why": "done"}), (at("08:50"), ev.ACTION_END, {"action": "rest", "why": "up"}),
            (at("09:00"), ev.ACT, {"act": "rest", "why": "quiet"}), started("09:00", "rest", "歇着"))
    r = vitals.report(at("09:05"))
    assert r["feel"]["ends"][0]["over"] == "08:50" and r["feel"]["ends"][0]["over_vigor"] > 50
    rests = [s.get("forced", False) for s in r["today"]["segments"] if s["kind"] == "rest"]
    assert not r["session"]["forced"] and rests == [True, False]


def test_sick_comes_after_the_tidy_and_ends_when_he_lets_her_go(written):
    """整理时判成病了：身体先让她整理完（dfy/core/life.py 的 doing），整理完才停着；他放开以后回到做事。"""
    vitals = written((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION),
                     (at("08:30"), ev.SICK, {"op": "start", "what": "脑子满了，身体要你整理"}),
                     (at("08:30"), ev.ACT, {"act": "tidy", "why": "forced"}))
    r = vitals.report(at("08:35"))
    assert r["session"]["state"] == "tidy" and r["session"]["tidy"] == "forced"
    written((at("08:40"), ev.SESSION_END, {"why": "tidy", "tidy": "forced"}), (at("08:40"), ev.SESSION_START, SESSION))
    r = vitals.report(at("08:45"))
    assert r["session"]["state"] == "sick" and r["session"]["next"] is None
    assert r["feel"]["sick"] == {"since": "08:30", "for": "十来分钟", "what": "脑子满了，身体要你整理"}
    assert r["feel"]["ends"][0]["what"] == "tidy" and r["feel"]["ends"][0]["over"] == "08:40"  # 整理完开了新一段，那次到头算结束
    assert r["today"]["sick"] == [[510.0, 525.0]] and r["today"]["counts"]["sick"] == 1  # 病着画到现在
    # 他放开（别的进程写的，真的时间在 at）
    written((at("08:45"), ev.SICK, {"op": "end", "who": "他", "reason": "看过了", "at": at("09:00").isoformat()}))
    r = vitals.report(at("09:05"))
    assert r["session"]["state"] == "awake" and r["feel"]["sick"] is None
    assert r["today"]["sick"] == [[510.0, 540.0]]


def test_a_big_sleep_counts_only_when_its_tidy_is_done(written):
    vitals = written((at("07:00"), ev.BOOT, BOOT), (at("07:00"), ev.SESSION_START, SESSION),
                     (at("23:00"), ev.ACT, {"act": "sleep", "minutes": 480, "why": "self"}),
                     (at("03:00", 1), ev.ACT, {"act": "up", "why": "crisis"}))  # 睡够了三小时，被危机叫醒
    r = vitals.report(at("03:05", 1))
    assert r["night"]["big"] is None and r["night"]["missed"] == "03:00"  # 还没睡过大觉（钟拨在启动那一刻，不算）
    written((at("04:00", 1), ev.ACT, {"act": "sleep", "minutes": 480, "why": "self"}),
            (at("07:10", 1), ev.ACT, {"act": "tidy", "why": "big"}),
            (at("08:20", 1), ev.MEMORY_TIDY, {"since_seq": 0, "by": "tidy"}),
            (at("08:20", 1), ev.ACT, {"act": "up", "why": "done"}))
    r = vitals.report(at("09:30", 1))
    # 睡了多久算到大睡那次整理开始（04:00–07:10），整理的那一个多小时不算
    assert r["night"] == {"big": "08:20", "slept": "三个多小时", "awake_for": "一个来小时", "missed": None}


def test_spending_and_the_judge_are_counted(written):
    """花的钱推着精力掉（睡着时花的不算，同 dfy/core/feel.py）；判断接口判了几次、几次没判成（按"否"走了）。"""
    def spend(hhmm, usd, days=0):
        return at(hhmm, days), ev.MODEL_CALL, {"role": "awake", "provider": "deepseek", "model": "x", "ok": True, "cost": usd}

    vitals = written((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION), spend("08:10", 1.0),
                     (at("08:20"), ev.SENSE, {"layer": "judge", "question": "finished", "by": "jev", "yes": True}),
                     (at("08:20"), ev.SENSE, {"layer": "judge", "question": "crisis_read", "by": None, "must_reply": True}),
                     (at("08:21"), ev.SENSE, {"layer": "judge", "question": "crisis", "by": None, "yes": False, "error": "超时"}),
                     (at("22:00"), ev.ACT, {"act": "sleep", "minutes": 480, "why": "self"}), spend("22:30", 2.0))
    r = vitals.report(at("22:40"))
    assert r["spend"] == {"today": 3.0, "energy": feel.Rates().energy_per_usd}  # 这条 boot 没记率：照开始记之前的那一套
    c = r["today"]["counts"]
    assert (c["judge"], c["judge_failed"], c["judge_failed:crisis"], c["judge:finished"]) == (2, 1, 1, 1)
    assert "judge:crisis_read" not in c  # 危机读完了是身体记的记号，不是一次判断
    # 精力快到底了还在花：推着掉了多少按指针真的掉了多少算，到 0 就不再掉
    written((at("06:00", 1), ev.ACT, {"act": "up", "why": "done"}), spend("06:10", 30.0, 1), spend("06:20", 30.0, 1))
    assert vitals.report(at("06:30", 1))["spend"]["energy"] <= 100
    now = at("06:30", 1)
    yesterday, today = vitals.history(now.date(), 2, now)["days"]
    assert (yesterday["spend_total"], yesterday["energy_spent"]) == (r["spend"]["today"], r["spend"]["energy"])
    assert yesterday["api"] == r["today"]["api"] and today["spend_total"] == 60.0


def test_voice_usage_keeps_paid_failures_without_billing_local_transcription(written):
    vitals = written(
        (at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION),
        (at("08:10"), ev.MESSAGE_IN, {"text": "语音", "voices": [
            {"heard_by": "gemini-old", "cost": 0.001},
            {"heard_by": "whisper", "ear_error": "返回格式不对", "cost": 0.003},
            {"heard_by": "whisper"}, {"heard_by": "whisper", "ear_error": "解不开这段声音"},
        ]}),
        (at("09:10"), ev.GROUP_HEAR, {"error": "没听成", "voice": {"error": "听写失败", "cost": 0.002}}),
        (at("09:11"), ev.GROUP_HEAR, {"text": "语音", "voice": {"heard_by": config.EAR_MODEL, "cost": 0.001}}),
        (at("09:12"), ev.GROUP_HEAR, {"error": "没下载下来"}),
        (at("09:13"), ev.WATCH_SOUND, {"device": "pc", "text": "", "sound": "", "cost": 0.005}),
    )
    r = vitals.report(at("09:20"))
    day = r["today"]
    assert {(a["role"], a["model"]): (a["calls"], a["failed"], a["cost"]) for a in day["api"]} == {
        ("hear", "gemini-old"): (1, 0, 0.001), ("hear", config.EAR_MODEL): (3, 2, 0.006),
        ("relay", config.EAR_OLD_MODEL): (1, 0, 0.005),
    }
    assert day["spend_by_hour"][8:10] == day["spend_api"]["google"][8:10] == [0.004, 0.008]
    assert sum(day["spend_by_hour"]) == pytest.approx(r["spend"]["today"])


def test_writing_sounds_for_the_client_is_billed_by_its_calls(written):
    """替客户端写声音：照调用记录记到哪家；本地听出没人说话的（by 是 vad）没花钱、不记；
    12-11 以前的耳朵没交调用记录、也不记 by，按这一条的花费记在 Gemini 头上。"""
    def relayed(hhmm, **p):
        return at(hhmm), ev.RELAY, {"device": "pc", "what": "write_sound", "text": "", "sound": "", "tokens": 0} | p

    vitals = written((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION),
                     relayed("08:10", by=config.EAR_CHEAP_MODEL, cost=0.0001, tokens=2690, calls=[
                         {"provider": "openrouter", "model": config.EAR_CHEAP_MODEL, "ok": True, "cost": 0.0001,
                          "input_tokens": 2345, "output_tokens": 345}]),
                     relayed("08:11", by="vad", cost=0.0, calls=[]),
                     relayed("08:12", cost=0.0005, calls=[]))
    api = {(a["provider"], a["model"]): (a["calls"], a["cost"], a["tokens_in"], a["tokens_out"])
           for a in vitals.report(at("08:20"))["today"]["api"] if a["role"] == "relay"}
    assert api == {("openrouter", config.EAR_CHEAP_MODEL): (1, 0.0001, 2345, 345),
                   ("google", config.EAR_OLD_MODEL): (1, 0.0005, 0, 0)}


def test_the_needles_are_drawn_through_the_day(written):
    turns = [(at(f"08:{m:02d}"), ev.TURN, {"content": "", "tool_calls": [], "prompt_tokens": 1000}) for m in range(0, 30, 2)]
    vitals = written((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION), *turns)
    line = vitals.report(at("09:00"))["today"]["feel"]
    minutes = [p[0] for p in line]
    assert minutes[0] == 480.0 and minutes[-1] == 540.0  # 画到现在
    assert all(b - a >= 5 for a, b in zip(minutes, minutes[1:-1]))  # 隔 5 分钟留一个点，不是每条事件一个


def test_released_rest_is_not_late_until_the_body_has_had_a_look(written):
    """病着时强制歇的点早就过了；他放开以后，身体最迟隔一个 CORE_TICK 才看到、起来：这之前不标晚。"""
    vitals = written((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION),
                     (at("08:20"), ev.SICK, {"op": "start", "what": "体力到头了，身体要你歇"}),
                     (at("08:20"), ev.ACT, {"act": "rest", "minutes": 30, "why": "forced"}),
                     started("08:20", "rest", "歇着"),
                     (at("08:20"), ev.SICK, {"op": "end", "who": "他", "reason": "好了", "at": at("10:00").isoformat()}))
    s = vitals.report(at("10:03"))["session"]
    assert s["state"] == "resting" and not s["late"] and s["next"] == "10:05"
    assert vitals.report(at("10:08"))["session"]["late"]  # 过了还没起来，照样标


def test_a_forced_rest_keeps_its_hatching_across_a_clean_restart(written):
    vitals = written((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION),
                     (at("08:20"), ev.ACT, {"act": "rest", "minutes": 30, "why": "forced"}), started("08:20", "rest", "歇着"),
                     (at("08:25"), ev.SHUTDOWN, {"why": "deploy", "unsent": []}),
                     (at("08:26"), ev.BOOT, BOOT | {"downtime_seconds": 60}))
    segs = [s for s in vitals.report(at("08:30"))["today"]["segments"] if s["kind"] == "rest"]
    assert [s.get("forced") for s in segs] == [True, True] and segs[-1]["label"] == "歇着"


def test_a_night_across_midnight_keeps_its_line(written):
    """睡着时没有事件：跨零点那一觉，前一天画到 24 点、这一天从 0 点画起；零点以后还没有事件时也从 0 点画。"""
    vitals = written((at("22:00"), ev.BOOT, BOOT), (at("22:00"), ev.SESSION_START, SESSION),
                     (at("23:00"), ev.ACT, {"act": "sleep", "minutes": 480, "why": "self"}))
    today = vitals.report(at("06:00", 1))["today"]["feel"]
    assert today[0][0] == 0.0 and today[-1][0] == 360.0 and today[-1][2] > today[0][2]  # 睡着精力往上回
    written((at("07:00", 1), ev.ACT, {"act": "up", "why": "done"}))
    r = vitals.history(local(DAY, "00:00", 1).date(), 2, at("07:30", 1))
    yesterday, today = r["days"][0]["feel"], vitals.report(at("07:30", 1))["today"]["feel"]
    assert yesterday[-1][0] == 1440.0 and today[0][0] == 0.0 and yesterday[-1][1:] == today[0][1:]


def test_waiting_lists_what_she_has_not_got_to(written):
    vitals = written((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION),
                     (at("08:10"), ev.MESSAGE_IN, {"text": "在吗", "id": "1"}),
                     (at("08:10"), ev.PENDING, {"text": "[08:10] 回执", "level": "along"}),
                     (at("08:11"), ev.PENDING, {"text": "[08:11] 手机震了", "level": "plain", "kind": "buzz"}),
                     (at("08:12"), ev.PENDING, {"text": "[08:12] 他敲门了", "level": "plain", "kind": "knock", "held": True}))
    w = vitals.report(at("08:20"))["waiting"]
    assert w | {"oldest": None} == {"unread": 1, "oldest": None, "groups": [], "queued": 1, "held": 1, "unheard": 0,
                                    "tool_waits": [], "running": {}, "unanswered": None}
    assert "在吗" not in str(w)


def test_hands_on_the_web_are_counted_without_content(written):
    """往网上动手：做成的按做法数（web_out:<做法>），没做成、没等到回音的一起数成 web_out_failed；
    泄露关拦下往网上发的另成一类（leak:web）。报告里只有次数，她写的字、链接都不出。"""
    said = "周五了今天的云很好看"
    out = {"plugin": "bili", "site": "B站", "args": {}, "on": "https://www.bilibili.com/video/BV1xx411c7mD"}
    vitals = written(
        (at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION),
        (at("08:10"), ev.WEB_OUT, out | {"verb": "like"}),
        (at("08:11"), ev.WEB_OUT, out | {"verb": "comment", "args": {"text": said}, "url": "https://b.test/r1"}),
        (at("08:12"), ev.WEB_OUT, out | {"verb": "like", "error": "B 站说：-352"}),
        (at("08:13"), ev.WEB_OUT, out | {"verb": "subscribe", "error": "等了很久", "unsure": True}),
        (at("08:14"), ev.SENSE, {"layer": "reflex", "question": "leak", "where": f"X（{PUBLIC}）",
                                 "blocked": True, "checked": True}))
    r = vitals.report(at("08:20"))
    c = r["today"]["counts"]
    assert (c["web_out:like"], c["web_out:comment"], c["web_out_failed"]) == (1, 1, 2)
    assert "web_out:subscribe" not in c
    assert (c["leak"], c["leak:web"]) == (1, 1) and "leak:studio" not in c
    page = json.dumps(r, ensure_ascii=False)
    assert said not in page and "b.test" not in page


def test_tool_choice_none_turn_does_not_dip_context_trend(written):
    """tool_choice='none' 那一轮的 prompt_tokens 缩水不进上下文走势、不拉低脑子余量。"""
    vitals = written(
        (at("08:00"), ev.BOOT, BOOT),
        (at("08:00"), ev.SESSION_START, SESSION),
        (at("08:05"), ev.TURN, {"content": "", "tool_calls": [], "prompt_tokens": 75_000}),
        (at("08:06"), ev.TURN, {"content": "嗯。", "tool_calls": [], "prompt_tokens": 63_000, "tool_choice": "none"}),
    )
    r = vitals.report(at("08:07"))
    assert r["context"]["tokens"] == 75_000
    assert r["context"]["detail"]["trend"] == [["08:05", 75_000]]
    assert r["feel"]["margin"] == pytest.approx(feel.margin(75_000))

    written((at("08:08"), ev.TURN, {"content": "", "tool_calls": [], "prompt_tokens": 76_500}))
    r = vitals.report(at("08:09"))
    assert r["context"]["tokens"] == 76_500
    assert r["context"]["detail"]["trend"] == [["08:05", 75_000], ["08:08", 76_500]]


def test_margin_trail_uses_the_value_one_hour_ago_across_sessions_and_midnight(written):
    vitals = written(
        (at("23:00"), ev.BOOT, BOOT), (at("23:00"), ev.SESSION_START, SESSION),
        (at("23:10"), ev.TURN, {"content": "", "tool_calls": [], "prompt_tokens": config.CTX_FORCE // 4,
                                "image_bytes": config.CTX_FORCE_BYTES * 3 // 4}),
        (at("23:30"), ev.FORGET, {"images_before": 1, "why": "images"}),
        (at("23:45"), ev.SESSION_END, {"why": "tidy"}), (at("23:45"), ev.SESSION_START, SESSION),
    )
    assert vitals.report(at("23:59"))["feel"]["margin_hour_ago"] is None
    assert vitals.report(at("00:10", 1))["feel"]["margin_hour_ago"] == 25
    written((at("00:35", 1), ev.TURN, {"content": "", "tool_calls": [], "prompt_tokens": config.CTX_FORCE // 2}))
    assert vitals.report(at("00:40", 1))["feel"]["margin_hour_ago"] == 75
    assert vitals.report(at("00:45", 1))["feel"]["margin_hour_ago"] == 100
    assert vitals.report(at("02:00", 1))["feel"]["margin_hour_ago"] == 50


def test_monitor_tracks_context_bytes_forgets_and_rest_warmup(written):
    """脑子抽屉带图片字节与卸图/撞审次数，体力抽屉带体态简报与自主歇 3 分钟起效状态。"""
    boot = BOOT | {"feel": {"vigor_rest_warmup_minutes": 3.0}}
    vitals = written(
        (at("08:00"), ev.BOOT, boot),
        (at("08:00"), ev.SESSION_START, SESSION),
        (at("08:01"), ev.STIMULUS, {"text": "看图", "images": [{"file": "a.webp"}], "recalled": [3, 7]}),
        (at("08:02"), ev.TURN, {"content": "", "tool_calls": [], "prompt_tokens": 50_000, "image_bytes": 15_000_000}),
        (at("08:03"), ev.FORGET, {"images_before": 1, "why": "images"}),
        (at("08:04"), ev.FORGET, {"indices": [0], "why": "content_risk"}),
        (at("08:04"), ev.TURN, {"content": "", "tool_calls": [], "prompt_tokens": 52_000, "image_bytes": 6_000_000}),
        (at("08:05"), ev.ACT, {"act": "rest", "why": "quiet"}),
    )
    r = vitals.report(at("08:06"))
    ctx = r["context"]
    assert ctx["bytes"] == 6_000_000 and ctx["force_bytes"] == config.CTX_FORCE_BYTES
    assert ctx["trim_bytes"] == config.CTX_IMAGE_TRIM_BYTES
    assert ctx["detail"]["images_now"] == 0
    assert ctx["detail"]["image_trims"] == 1 and ctx["detail"]["content_risks"] == 1
    assert r["feel"]["rest_warmup"] == {"total": 3.0, "active": False, "left": "2分钟"}
    r_after = vitals.report(at("08:09"))
    assert r_after["feel"]["rest_warmup"] == {"total": 3.0, "active": True, "left": None}


def test_monitor_surfaces_face_studio_blocks_and_tool_waits(written):
    """监视器展示面对面专注度与音画状态、工具等待、工作室块分布。"""
    listing = {"studio": {"ok": True, "tools": [
        {"name": "my_surf_open", "input_schema": {"type": "object", "properties": {}},
         "meta": {"dfy": {"block": "逛", "label": "打开", "level": "read"}}},
        {"name": "ls", "input_schema": {"type": "object", "properties": {}},
         "meta": {"dfy": {"label": "看作品", "level": "read"}}},
    ]}}
    vitals = written(
        (at("08:00"), ev.BOOT, BOOT),
        (at("08:00"), ev.SESSION_START, SESSION),
        (at("08:00"), ev.PLUGIN_IO, {"op": "list", "result": listing}),
        (at("08:01"), ev.DEVICE, {"name": "书房电脑", "on": True}),
        (at("08:01"), ev.PRESENCE, {"device": "书房电脑", "on": True}),
        (at("08:01"), ev.MOVE, {"to": "书房电脑"}),
        (at("08:02"), ev.GIVE, {"device": "书房电脑", "image": "screen", "sound": True, "computer": True, "voice": False}),
        (at("08:02"), ev.ACT, {"act": "face", "voice": "语音", "see": True, "hear": True, "focus": "盯着"}),
        (at("08:02"), ev.CALL, {"device": "书房电脑", "on": True, "see": True, "hear": True, "pace": [15, 120]}),
        (at("08:03"), ev.TOOL_WAIT, {"tool": "studio_my_game", "text": "轮到你下棋"}),
        (at("08:03"), ev.GROUP_IN, {"kind": "message", "channel": "g1", "channel_name": "测试群", "text": "hi"}),
        (at("08:03"), ev.GROUP_MUTE, {"channel": "g1", "channel_name": "测试群", "on": True}),
    )
    r = vitals.report(at("08:10"))
    assert r["computer"]["blocks"] == [{"name": "逛", "count": 1}, {"name": "工作室", "count": 1}]
    assert r["waiting"]["tool_waits"] == [{"tool": "studio_my_game", "what": "轮到你下棋"}]
    assert r["waiting"]["groups"] == [{"name": "测试群", "waiting": 1, "muted": True}]
    pet = r["pet"]
    assert pet["focus"] == "盯着" and pet["speak_mode"] == "语音" and pet["see"] and pet["hear"]
    assert pet["call"] == {"device": "书房电脑", "see": True, "hear": True, "pace": [15, 120]}
    assert pet["gives"] == [{"device": "书房电脑", "image": "screen", "mic": True, "computer": True, "muted": True}]
