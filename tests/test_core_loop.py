"""清醒时主循环的细节（dfy/core/life.py）：按脚本一轮一轮地回，看身体怎么接。不出网。"""

import json
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from dfy import config, prompting
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core import feel as feelmod
from dfy.core import brief, hand
from dfy.core.life import Core
from dfy.devices import Signals
from dfy.events import EventLog
from dfy.inbox import Arrival, Inbox
from dfy.llm import DeepSeek, Jev
from dfy.perception import JevPerceiver
from dfy.recorder import Recorder
from dfy.simworld import FakeClient, FakeWorld, echoes, fake_completion, local
from dfy.tools import Tool, Toolbox

from .conftest import DAY, seed_client

QUIET = ("", [])  # 想过了，没话说，什么都不调：就是歇（不定多久，有事来、或者心跳把她叫回来）
IDLE = QUIET  # 脚本用完以后
PHONE = ("use", {"block": "聊天", "do": "看手机"})
MORE = ("use", {"block": "聊天", "do": "接着看"})


class Script:
    """一轮一个 (正文, [(她手上的那一样, 参数)])。记下每次请求体。"""

    def __init__(self, turns):
        self.turns = list(turns)
        self.bodies = []
        self.n = 0

    def __call__(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        content, calls = self.turns.pop(0) if self.turns else IDLE
        tool_calls = []
        for name, args in calls:
            self.n += 1
            tool_calls.append({"id": f"c{self.n}", "type": "function",
                               "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}})
        msg = {"role": "assistant", "content": content, "reasoning_content": "嗯。"}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        return fake_completion(msg, {"prompt_tokens": 100, "prompt_cache_hit_tokens": 0,
                                     "prompt_cache_miss_tokens": 100, "completion_tokens": 10})


def body(rec, clock, script, **kw):
    """身体：她的话按脚本回，判断接口接假的 JEV（dfy/simworld.py 的 _perceive：危机看 CRISIS_HINTS，
    他说完了没有看话头，思考里写好没说看【想说】）。"""
    jev = FakeWorld(clock).transport()
    mock = httpx.MockTransport(lambda r: jev.handle_request(r) if str(r.url) == config.JEV_URL else script(r))
    return Core(rec, DeepSeek("k", clock, rec.model_call, mock), perceiver=JevPerceiver(Jev("k", rec.model_call, mock)),
                **({"inbox": Inbox(), "persona": lambda: "我是它。"} | kw))


@pytest.fixture
def run():
    logs = []

    def make(turns, arrivals=(), until="11:30", start="10:00", eyes=None, client=False):
        """client=True：接一台假客户端（书房电脑，他在前面、她在那台上），她的正文才说得出去。"""
        clock = SimClock(local(DAY, start))
        log = EventLog(":memory:")
        logs.append(log)
        rec = Recorder(log, clock)
        script = Script(turns)
        inbox = Inbox(list(arrivals))
        kw = {}
        if client:
            seed_client(log)
            signals = Signals(inbox.wake)
            kw = {"pet": FakeClient(echoes(signals, clock)), "signals": signals}
        awake = body(rec, clock, script, inbox=inbox, eyes=eyes, **kw)
        awake.boot()
        awake.run_until(local(DAY, until))
        return awake, script, [e for e in log.all()]

    yield make
    for log in logs:
        log.close()


def results(events, name=None):
    return [e for e in events if e.kind == ev.TOOL_RESULT and (name is None or e.payload["name"] == name)]


def hhmm(e):
    return e.ts.astimezone(config.LIFE_TZ).strftime("%H:%M")


def stimuli(events, after=0):
    return [e for e in events if e.kind == ev.STIMULUS and e.seq > after]


def test_system_and_first_stimulus(run):
    awake, script, events = run([], until="10:01")
    start = next(e for e in events if e.kind == ev.SESSION_START)
    # 人格从档案里折出来（还没写过就是那句"还没写下第一版自传"）
    assert start.payload["system"].startswith(
        prompting.NO_PERSONA + "\n\n# 长期记忆\n\n（还是空的）\n\n# 学到的\n\n（还是空的）\n\n")
    assert "# 世界" in start.payload["system"] and "# 工具名片" in start.payload["system"]
    first = script.bodies[0]
    # 说话方式并进系统提示，开会话时拼好就不再动（不再每轮追加）
    assert first["messages"][0] == {"role": "system", "content": start.payload["system"]}
    assert "分享东西就像随手甩给熟人" in first["messages"][0]["content"]  # 没改过：默认那份
    assert first["messages"][1]["content"].startswith("[10:00:00] 现在是")
    assert "醒了。" in first["messages"][1]["content"]  # 全新的档案就只是醒了
    assert [t["function"]["name"] for t in first["tools"]] == list(hand.NAMES)


def test_preview_marks_images_and_extra_lines(run):
    image = "吃哪个\n（发了1张图片）\n左边那个"
    _, _, events = run(
        [QUIET, QUIET],
        [Arrival(local(DAY, "10:12"), image, images=({"file": "a.png", "type": "image/png"},)),
         Arrival(local(DAY, "10:12"), "你好\n在吗\n吃了吗")],
        until="10:13")
    texts = [e.payload["text"] for e in events if e.kind == ev.STIMULUS]
    # 他一阵发了两条：合成一次手机震（11-18），每条一行预览
    assert any("手机震了 2 下。预览：「吃哪个（发了1张图片）（还有1行）」\n预览：「你好（还有2行）」" in t for t in texts)
    assert not [e for e in events if e.kind == ev.LOOK]


class _Eyes:
    seer = provider = None  # 没接细看图的那家

    def look(self, image, *, deadline=None):
        return "两盘菜"


def test_chatting_reads_the_picture(run):
    """刚看过手机又说话之后，文字加图当轮就读完并看图，read 记 chatting。"""
    _, _, events = run(
        [QUIET,
         ("", [PHONE]),
         ("在", [])],
        [Arrival(local(DAY, "10:02"), "早"),
         Arrival(local(DAY, "10:03"), "吃哪个\n（发了1张图片）",
                 images=({"file": "a.png", "type": "image/png"},))],
        until="10:05", eyes=_Eyes())
    reads = [e.payload["by"] for e in events if e.kind == ev.READ]
    assert reads == ["look_at_phone", "chatting"]
    looks = [e.payload for e in events if e.kind == ev.LOOK]
    assert looks and looks[0]["seen"] == "两盘菜" and looks[0]["file"] == "a.png"
    told = next(e.payload["text"] for e in events if e.kind == ev.STIMULUS and "直接看到了" in e.payload["text"])
    assert "吃哪个" in told and "（发了1张图片）" in told and "两盘菜" in told


def test_pictures_are_looked_at_however_much_was_spent(run, monkeypatch):
    _, _, events = run([("", [PHONE])], [Arrival(local(DAY, "10:00"), "吃哪个\n（发了1张图片）",
                                                 images=({"file": "a.png", "type": "image/png"},))],
                       until="10:01", eyes=_Eyes())
    assert "两盘菜" in results(events, "use")[0].payload["content"]


def test_a_message_calls_her_at_once_when_she_is_idle(run):
    """什么都没做的一轮是醒着安静待着（idle）：手机一震马上推给她想一轮，不记歇也不报回过神。"""
    _, _, events = run([QUIET], [Arrival(local(DAY, "10:12"), "在吗")])
    quiet = next(e for e in events if e.kind == ev.TURN)
    assert quiet.payload["content"] == "" and not quiet.payload["tool_calls"]
    told = next(e for e in events if e.kind == ev.STIMULUS and e.seq > quiet.seq)
    assert "[10:12:00] 手机震了。预览：「在吗」" in told.payload["text"] and hhmm(told) == "10:12"
    assert "回过神来" not in told.payload["text"]
    assert next(e for e in events if e.kind == ev.TURN and e.seq > told.seq).ts == told.ts  # 当场就想


def test_reaction_is_unread_without_counting_as_new_message_or_crisis(run):
    arrival = Arrival(local(DAY, "10:12"), "他给旧消息『我活不下去了』加了 👍", kind="reaction")
    awake, _, events = run([QUIET], [arrival], until="10:13")
    assert len([e for e in events if e.kind == ev.REACTION_IN]) == 1
    assert not [e for e in events if e.kind in (ev.MESSAGE_IN, ev.CRISIS)]
    assert awake.state.last_user_msg_at is None
    assert awake.state.unread[0].kind == "reaction"


def test_late_media_is_not_a_new_user_message_or_crisis(run):
    arrival = Arrival(local(DAY, "10:12"), "旧预览 我活不下去了", kind="media")
    awake, _, events = run([QUIET], [arrival], until="10:13")
    assert len([e for e in events if e.kind == ev.MEDIA_IN]) == 1
    assert not [e for e in events if e.kind in (ev.MESSAGE_IN, ev.CRISIS)]
    assert awake.state.last_user_msg_at is None
    assert awake.state.unread[0].kind == "media"


def test_calls_after_rest_run_after_it(run):
    _, _, events = run([("", [("quiet", {"minutes": 5}), PHONE])], until="10:06")
    quiet, look = results(events)[:2]
    assert quiet.payload["name"] == "quiet" and look.payload["name"] == "use"
    assert hhmm(look) == "10:00" and look.seq > quiet.seq


def test_finished_tool_activity_does_not_extend_into_idle(run):
    awake, _, events = run([("", [PHONE]), ("看完了。", [])], until="10:01")
    ends = [e for e in events if e.kind == ev.ACTION_END]
    assert ends[-1].payload == {"action": "look_at_phone", "why": "done"}  # 只说了话的一轮，上一项活动到这儿结束
    assert awake.state.activity == "rest"


def test_nothing_asks_her_after_a_chat_goes_quiet(run):
    """说完话他没再回：身体不追问"对话安静了"（11-14 拿掉）。之后只有心跳补位（刺激断了 HEART_GAP 才跳）。"""
    _, script, events = run(
        [QUIET, ("", [PHONE]), ("第一句。\n\n第二句。", []), QUIET],
        [Arrival(local(DAY, "10:01"), "你好")], until="11:30", client=True)
    sent = [e for e in events if e.kind == ev.MESSAGE_OUT and not e.payload.get("failed")]
    assert [e.payload["text"] for e in sent[:2]] == ["第一句。", "第二句。"]
    after = stimuli(events, sent[1].seq)
    assert not [e for e in events if e.kind == ev.CHAT_QUIET]
    assert not [e for e in after if "安静" in e.payload["text"] or e.payload.get("chat_quiet")]
    # 说出口的回执跟着下一条刺激给，不单独叫她；下一条就是 HEART_GAP 以后的心跳
    assert "在「书房电脑」说了" in after[0].payload["text"] and "体力" in after[0].payload["text"]
    assert after[0].ts - sent[1].ts >= config.HEART_GAP - timedelta(minutes=1)


def test_quiet_stays_silent_and_legacy_think_replays(run):
    """「安静」（quiet，12-03 替掉带参数的 think）：无参数，当场回「安静待着。」，不发、不念，也不为它多想一轮；
    只调 quiet 不说话的一轮记成歇。带了多余参数会照参数表拒掉；旧档案里的 think 仍兼容回放。"""
    STAY = ("quiet", {})
    BAD_STAY = ("quiet", {"text": "偷偷塞进去的话"})
    LEGACY_THINK = ("think", {"text": "旧档案里的念头"})
    awake, script, events = run(
        [QUIET, ("", [STAY]), ("你回来了。", [STAY]), ("", [BAD_STAY, LEGACY_THINK]), QUIET],
        [Arrival(local(DAY, "10:01"), "你好"), Arrival(local(DAY, "10:20"), "我回来了"),
         Arrival(local(DAY, "10:30"), "还在吗")], until="10:40", client=True)
    stayed = results(events, "quiet")
    assert [e.payload["content"] for e in stayed[:2]] == ["安静待着。"] * 2
    assert "没有这些参数：text" in stayed[2].payload["content"]
    kept = results(events, "think")
    assert [e.payload["content"] for e in kept] == ["记在心里了。"]
    # 那台收到的、聊天软件发出去的：只有正文
    assert [x[1] for x in awake._pet.log if x[0] == "bubble"] == ["你回来了。"]
    assert all("偷偷" not in str(x) and "旧档案" not in str(x) for x in awake._pet.log)
    assert not [e for e in events if e.kind == ev.MESSAGE_OUT and e.payload.get("via") != "face"]
    sent = [e.payload["text"] for e in events if e.kind in (ev.MESSAGE_OUT, ev.HANDED)]
    assert sent and all("偷偷" not in t and "旧档案" not in t for t in sent) and "你回来了。" in sent
    first = next(e for e in events if e.kind == ev.TURN and e.payload["tool_calls"])
    # 只调 quiet 不说话：歇着，也没有为这个结果再问一轮
    after = [e for e in events if e.seq > first.seq]
    assert next(e for e in after if e.kind == ev.ACT).payload == {"act": "rest", "why": "self"}
    assert next(e for e in after if e.kind in (ev.ACTION_START, ev.TURN)).payload["action"] == "rest"
    # 调用和回话都在下一轮记录里
    later = script.bodies[2]["messages"]
    assert any(m.get("tool_calls") and m["tool_calls"][0]["function"]["name"] == "quiet" for m in later)
    assert any(m["role"] == "tool" and m["content"] == "安静待着。" for m in later)


def test_chat_quiet_in_an_old_archive_still_folds():
    """旧档案里有 chat_quiet 事件、带 chat_quiet 的刺激：照样折叠；接上这份档案也不再追问。"""
    clock = SimClock(local(DAY, "10:02"))
    log = EventLog(":memory:")
    start = local(DAY, "10:00")
    log.append(start - timedelta(minutes=1), ev.BOOT, {"downtime_seconds": None, "activity": None})  # 清醒期起过
    log.append(start, ev.SESSION_START, {"kind": "awake", "system": "世界", "tools": ""})
    log.append(start, ev.MESSAGE_IN, {"text": "你好"})
    log.append(start, ev.READ, {"by": "chatting"})
    log.append(start, ev.MESSAGE_OUT, {"text": "你好", "part": 0, "of": 1})
    log.append(start, ev.CHAT_QUIET, {"until": (start + timedelta(minutes=3)).isoformat()})
    rec = Recorder(log, clock)
    awake = body(rec, clock, Script([QUIET]))
    awake.boot()
    awake.run_until(local(DAY, "10:30"))
    told = [e.payload["text"] for e in log.all() if e.kind == ev.STIMULUS]
    assert len(told) == 1 and "你的身体换了一套" in told[0] and "突然中断了一阵" in told[0] and "安静" not in told[0]
    log.append(clock.now(), ev.STIMULUS, {"text": "（旧档案）刚才的对话安静了 3 分钟", "chat_quiet": True})
    assert Recorder(log, clock).state.last_event_at == clock.now()
    log.close()


def test_activity_follows_labels(run):
    _, _, events = run([("", [PHONE, PHONE]), ("", [("quiet", {"minutes": 5})])], until="10:06")
    starts = [(e.payload["action"], e.payload.get("label")) for e in events if e.kind == ev.ACTION_START]
    # 看了两次手机只记一次；quiet 带着到几点
    assert starts[:2] == [("look_at_phone", "看手机"), ("rest", "歇着")]
    rest = next(e for e in events if e.kind == ev.ACTION_START and e.payload["action"] == "rest")
    assert datetime.fromisoformat(rest.payload["until"]) == local(DAY, "10:05")
    assert not [e for e in events if e.kind == ev.ACTION_START and e.payload.get("work")]  # 看手机、歇都不算做事


def test_sleep_keeps_the_session_and_skips_later_calls(run):
    """去睡：会话不结束（睡着时不开新的一段），同一轮后面的调用照实回没做。"""
    awake, _, events = run([("", [("sleep", {"minutes": 570}), PHONE])], start="22:00", until="22:01")
    assert results(events)[0].payload["content"].startswith("睡下了，闹钟定在 570 分钟后。")
    assert results(events)[1].payload["content"] == "use 没做：已经睡下了。"
    assert not [e for e in events if e.kind == ev.SESSION_END]
    assert awake.state.session is not None and awake.state.feel.mode == feelmod.SLEEP
    assert awake.state.feel.until == local(DAY, "07:30", days=1) and awake.state.activity == "sleep"


def test_refused_calls_are_not_activities(run):
    """手上没有的、整理时才用得上的、参数写坏的、块和做法说不通的：照实拒绝，不记成在干什么（审查 B10）。"""
    awake, _, events = run([("", [("fly", {}), ("done", {}), ("recall", {"query": 1}),
                                  ("use", {"block": "飞行", "do": "飞"}), ("use", {"block": "聊天", "do": "飞"}),
                                  PHONE])], until="10:01")
    told = [e.payload["content"] for e in results(events)]
    assert told[:2] == ["手上没有叫 fly 的。", "手上没有叫 done 的。"]
    assert "类型不对" in told[2] and "没有叫\"飞行\"的工具块" in told[3] and "没有\"飞\"这个做法" in told[4]
    started = [e.payload["action"] for e in events if e.kind == ev.ACTION_START]
    assert started[:1] == ["look_at_phone"] and "fly" not in started and "done" not in started  # 只有真做了的那件


def test_wait_is_gone(run):
    """wait 拿掉了（11-14）：旧习惯调了照实说手上没有；没什么要做就什么都不调，或者 rest。"""
    _, _, events = run([("", [("wait", {"minutes": 30})])], until="10:01")
    assert results(events)[0].payload["content"] == "手上没有叫 wait 的。"


def test_asleep_messages_wait_for_morning(run):
    """睡着时普通消息不叫醒她；睡满了是大睡，起来前先整理，整理完开新的一段，第一条照实报未读。"""
    awake, _, events = run([("", [("sleep", {"minutes": 570})]), ("", [("tidy", {})])],
                           [Arrival(local(DAY, "23:00"), "睡了吗")], start="22:00", until="23:30")
    assert [e.kind for e in events].count(ev.SESSION_START) == 1
    assert any(e.kind == ev.MESSAGE_IN for e in events) and len(stimuli(events)) == 1  # 没把她叫起来
    awake.run_until(local(DAY, "07:31", days=1))
    events = list(awake.rec.log.all())
    tidy = next(e for e in events if e.kind == ev.ACT and e.payload["act"] == "tidy")  # 到点或精力回满，先整理
    assert tidy.payload["why"] == "big" and "睡了一大觉" in stimuli(events, tidy.seq)[0].payload["text"]
    woke = next(e for e in events if e.kind == ev.SESSION_START and e.seq > tidy.seq)
    first = stimuli(events, woke.seq)[0].payload["text"]
    assert "睡醒了" in first and "手机上有 1 条他的消息还没看" in first and "手机震了" not in first


def test_long_result_clipped(run, monkeypatch):
    monkeypatch.setattr(config, "TOOL_RESULT_CHARS", 10)
    _, _, events = run([("", [PHONE])], [Arrival(local(DAY, "10:00"), "很" * 50)], until="10:01")
    r = results(events, "use")[0].payload
    assert r["content"].startswith("【聊天的说明】")  # 说明不占这一屏，拼在截好的结果前面
    assert r["content"].endswith("…（后面还有 %d 字，想往下看，用工具时 say 写「接着看」）" % len(r["rest"])) and r["rest"]


def test_more_goes_on_from_where_the_last_screen_stopped(run, monkeypatch):
    """一屏看不完的结果：没给的那段记在事件里，接着看一屏一屏接着给，给完了照实说没有了。"""
    monkeypatch.setattr(config, "TOOL_RESULT_CHARS", 30)
    said = "".join(f"第{i}句。" for i in range(1, 21))
    _, _, events = run([("", [PHONE])] + [("", [MORE])] * 12, [Arrival(local(DAY, "10:00"), said)], until="10:01")
    first, *more = results(events, "use")

    def screen(r, header=False):
        """这一屏真正给的字：去掉说明、"接着看"那一行和结尾"还有多少字"那一句。"""
        shown = r.payload["content"]
        if not header:
            shown = shown.split("\n\n", 1)[1] if shown.startswith("【") else shown
        else:
            head, shown = shown.split("\n", 1)
            assert head == "（接着刚才没看完的）"
        return shown.rsplit("\n…（后面还有", 1)[0] if r.payload.get("rest") else shown

    whole = screen(first) + first.payload["rest"]
    given = [r for r in more if r.payload.get("more_of")]
    assert said in whole and "".join([screen(first)] + [screen(r, True) for r in given]) == whole
    assert len(given) >= 3 and given[0].payload["more_of"] == first.seq and given[1].payload["more_of"] == given[0].seq
    assert "接着看 接着看" not in first.payload["content"]  # 尾注不重复
    assert more[-1].payload["content"] == "聊天·接着看 没做：这一段里没有没看完的结果。"


def test_a_program_output_keeps_its_head_and_tail():
    from dfy.kernel.results import window
    text = "开头" + "中" * 200 + "Traceback：结尾的报错"
    shown, rest = window(text, 40, tail=True)
    assert shown.startswith("开头") and shown.endswith("Traceback：结尾的报错") and "中间省了" in shown
    assert text == shown.split("\n…")[0] + rest + shown.rsplit("…\n", 1)[1]
    assert window("短的", 40) == ("短的", "") and window("短的", 40, tail=True) == ("短的", "")


def _restart(awake, at, turns=()):
    """突然断了（没有 shutdown），到 at 这一刻在同一份事件表上起一个新的身体。"""
    rec = Recorder(awake.rec.log, awake.clock)
    awake.clock.wait_until(at, None)
    again = body(rec, rec.clock, Script(list(turns)))
    again.boot()
    return again, rec


def test_crash_while_talking(run):
    """说到一半突然断了（没有 shutdown）：重启后断片说的是"突然断了"，悬空的调用补上结果。"""
    awake, _, events = run([("", [PHONE]), ("一二三四五六七八九十\n\n再说一句", [("rest", {"minutes": 5})])],
                           [Arrival(local(DAY, "10:00"), "在吗")], until="10:00")
    assert awake.speech.busy  # 还在打字
    again, rec = _restart(awake, local(DAY, "10:20"))
    again.run_until(local(DAY, "10:21"))  # 断片的刺激跟着下一轮记进会话
    events = list(rec.log.all())
    assert results(events, "rest")[-1].payload["content"] == "断片了，没做完"
    told = [e for e in events if e.kind == ev.STIMULUS][-1].payload["text"]
    assert "突然中断了一阵" in told and "意外断了" in told
    # 断片的刺激接在同一段会话后面
    tail = rec.state.session.messages[-3:]
    assert [m["role"] for m in tail] == ["tool", "user", "assistant"]
    assert tail[0]["content"] == "断片了，没做完" and tail[1]["content"] == told


LONG = "一二三四五六七八九十" * 6 + "\n\n再说一句"  # 第一段要打半分钟
# 用「聊天·说」回的私信：聊天软件那边按打字速度发（她的正文在客户端里说，不等打字）
TYPE_LONG = ("", [("use", {"block": "聊天", "do": "说", "on": LONG})])


def test_what_she_read_while_typing_survives_a_crash(run):
    """正在聊：他回的一句被身体直接读掉（记了已读），她还在打字、没来得及想就断了。重启后那句话还得到她眼前。
    11-13 前读到的只在内存里：已读了、不在未读里、也没进会话，她永远看不到。"""
    awake, _, _ = run([("", [PHONE]), TYPE_LONG],
                      [Arrival(local(DAY, "10:00"), "在吗"),
                       Arrival(local(DAY, "10:00") + timedelta(seconds=10), "你昨天说的那家店叫什么")], until="10:00")
    awake.run_until(local(DAY, "10:00") + timedelta(seconds=12))
    assert awake.speech.busy and awake.state.unread == ()  # 还在打字；那句已经读掉了
    assert not any("那家店" in e.payload["text"] for e in awake.rec.log.all() if e.kind == ev.STIMULUS)
    again, rec = _restart(awake, local(DAY, "10:20"))
    assert any("那家店" in x for x in again._q.stims())  # 队列在档案里：重启还在
    boot = [e for e in rec.log.all() if e.kind == ev.BOOT][-1]
    again.run_until(local(DAY, "10:21"))
    told = "\n".join(e.payload["text"] for e in stimuli(list(rec.log.all()), boot.seq))  # 一份一份给：分两轮
    assert "直接看到了" in told and "他：你昨天说的那家店叫什么" in told and "突然中断了一阵" in told
    assert not any("那家店" in x.text for x in rec.state.pending)  # 给过了就不在队列里了


def test_unread_she_never_saw_is_told_after_a_restart(run):
    """她睡着（小睡），他发了消息（睡着时普通消息不震，只进未读）；这时重启：断片那份不把她叫起来，跟着醒来那份给，
    醒来那份照实说手机上有几条没看（以前重启后未读还在，却没人告诉她）。"""
    awake, _, events = run([("", [("sleep", {"minutes": 60})])],
                           [Arrival(local(DAY, "10:05"), "在吗")], until="10:08")
    assert awake.state.unread and not awake._q.waiting()  # 还在睡；没叫她
    again, rec = _restart(awake, local(DAY, "10:20"))
    boot = [e for e in rec.log.all() if e.kind == ev.BOOT][-1]
    again.run_until(local(DAY, "10:30"))
    assert not stimuli(list(rec.log.all()), boot.seq)
    again.run_until(local(DAY, "11:01"))
    told = stimuli(list(rec.log.all()), boot.seq)[0].payload["text"]
    assert "突然中断了一阵" in told and "小睡了" in told and "手机上有 1 条他的消息还没看" in told
    assert told.index("突然中断了一阵") < told.index("小睡了")  # 断片那份先记下的，排在前面


def test_a_memory_change_wanted_by_day_is_settled_at_the_big_sleep(run):
    """白天提出、大睡那次落定（11-13 用户定）：醒着注意到一条长期记忆该添该改，当场记下不被拒，身体记成给大睡那次的；
    长期记忆仍然只在大睡那次变。整理的那条刺激把它摆出来，她照着落定；整理完就清掉。"""
    add = {"add": [{"text": "他换了工作，在开书店。"}]}
    note = ("note", {"what": "长期记忆", "with": add})
    awake, _, events = run([("", [note]), ("", [("sleep", {"minutes": 240})]), ("", [note]), ("", [("tidy", {})])],
                           until="14:10")
    first, second = results(events, "note")
    assert "大睡那次整理时再定" in first.payload["content"]
    [later] = [e for e in events if e.kind == ev.LATER]
    assert later.payload == {"tool": "revise", "about": "长期记忆", "args": add | {"doc": "长期记忆"}}
    asleep = next(e for e in events if e.kind == ev.ACT and e.payload["act"] == "sleep")
    assert not [e for e in events if e.kind == ev.MEMORY and e.seq < asleep.seq]  # 白天那次没改
    tidy = next(e.payload["text"] for e in events if e.kind == ev.STIMULUS and "睡了一大觉" in e.payload["text"])
    assert "白天想改、留到现在落定的" in tidy and "他换了工作" in tidy and "用 note 定下来" in tidy
    assert "改好了长期记忆：加了 1 条" in second.payload["content"]
    assert awake.state.tonight == () and "他换了工作" in awake.state.longterm.items[0].text


def test_the_first_boot_on_an_old_archive_switches_bodies():
    """第一次在清醒期的旧档案上起来：旧会话（名单里是旧工具）结束，开新的一段，工具就是她手上那张表和现在接上的块；
    第一条照实说身体换了、断片了。"""
    clock = SimClock(local(DAY, "10:00"))
    log = EventLog(":memory:")
    log.append(local(DAY, "08:59"), ev.BOOT, {"downtime_seconds": None, "activity": None, "version": "old"})
    log.append(local(DAY, "09:00"), ev.SESSION_START, {
        "kind": "awake", "system": "", "tools": "", "tool_names": ["look_at_phone", "wait", "revise_memory", "recall"]})
    rec = Recorder(log, clock)
    awake = body(rec, clock, Script([]))
    awake.boot()
    assert [e.payload["why"] for e in log.all() if e.kind == ev.SESSION_END] == ["switch"]
    start = [e for e in log.all() if e.kind == ev.SESSION_START][-1]
    assert start.payload["kind"] == config.CORE_BODY and start.payload["tool_names"] == list(hand.NAMES)
    names = {t.name for t in awake.toolbox.tools()}
    assert {"look_at_phone", "recall", "revise", "more"} <= names and not {"revise_memory", "wait"} & names
    first = awake._q.stims()[0]
    assert "你的身体换了一套" in first and "突然中断了一阵" in first
    log.close()


def test_spent_vigor_forces_a_rest(run):
    """体力到头（连着做事停不下来）：身体强制歇，歇完照实说不是她选的。"""
    awake, _, _ = run([("早", [])], until="10:01")
    awake._force(awake.rec.clock.now(), feelmod.REST)
    awake.run_until(local(DAY, "11:00"))
    events = list(awake.rec.log.all())
    acts = [e.payload for e in events if e.kind == ev.ACT]
    assert {"act": "rest", "minutes": config.FORCED_REST_MINUTES, "why": "forced"} in acts
    assert any("缓过来了。刚才累得撑不住，歇了" in e.payload["text"] and "刚才累得撑不住" in e.payload["text"]
               for e in stimuli(events))


def test_a_forced_rest_cut_short_still_says_it_was_forced(run):
    """强制歇被事情提前叫起来：直接交付来事，不再附带歇了多久。"""
    awake, _, _ = run([("早", [])], [Arrival(local(DAY, "10:10"), "在吗")], until="10:01")
    awake._force(awake.rec.clock.now(), feelmod.REST)
    awake.run_until(local(DAY, "10:20"))
    events = list(awake.rec.log.all())
    woke = next(e.payload["text"] for e in stimuli(events) if "在吗" in e.payload["text"])
    assert "回过神来" not in woke and "歇了" not in woke
    assert any(e.payload == {"act": "up", "why": "woke"} for e in events if e.kind == ev.ACT)


def test_restart_uses_the_tools_of_the_code_now_running(awake_at):
    """重启接着旧会话：代码换过了，工具就是现在这一份；多了哪块照实告诉她（跟着"断片了"说），还是那一段会话。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:01"))
    start = rig.events(ev.SESSION_START)[-1]
    before = [t.name for t in rig.awake.toolbox.tools()]
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    hum = Tool("hum", "我能哼歌。", {"type": "object", "properties": {}}, "哼歌", run=lambda hands, args: "哼了")
    rig.awake._base = rig.awake.toolbox = Toolbox(list(rig.awake._base.tools()) + [hum])
    rig.awake.boot()
    # 接了客户端时器官交的工具排在身体那份后面，多出来的那一样插在中间：只比有哪些
    assert sorted(t.name for t in rig.awake.toolbox.tools()) == sorted(before + ["hum"])
    assert "hum" in rig.awake.cards.blocks
    assert "工具块变了：多了「hum」" in next(x for x in rig.awake._q.stims() + rig.awake._q.notes() if "身体停机维护了一阵" in x)
    assert rig.events(ev.SESSION_START)[-1].seq == start.seq  # 还是那一段会话


HAKODATE = "- 函馆朝市门口挂着蓝布帘的那家海胆盖饭特别鲜"


@pytest.fixture
def with_old_learned():
    """档案里有一条一个月前记的学到的（沉在后面），再起身体。"""
    logs = []

    def make(turns, arrivals=(), until="11:30", start="10:00"):
        clock = SimClock(local(DAY, start))
        log = EventLog(":memory:")
        logs.append(log)
        log.append(local(DAY, "09:00", days=-30), ev.MEMORY, {
            "part": ev.LEARNED, "text": f"## 走街\n\n{HAKODATE}", "sections": ["## 走街"],
            "items": [{"id": 1, "section": "## 走街", "text": HAKODATE}], "next": 2, "ops": {"add": [{"id": 1}]}})
        rec = Recorder(log, clock)
        awake = body(rec, clock, Script(turns), inbox=Inbox(list(arrivals)))
        awake.boot()
        awake.run_until(local(DAY, until))
        return awake, list(log.all())

    yield make
    for log in logs:
        log.close()


def test_a_related_message_brings_back_a_sunk_learned_item_once(with_old_learned):
    """他说的话撞上沉在后面的那条：那一轮刺激末尾顺带想起，记下是哪条；同一段再撞上不再提；下一段它仍沉在后面（不因被动想起提回表层）。"""
    awake, events = with_old_learned(
        [QUIET, QUIET, QUIET],
        [Arrival(local(DAY, "10:12"), "今天刷到函馆朝市的海胆盖饭视频好馋"),
         Arrival(local(DAY, "10:20"), "函馆朝市的海胆盖饭真想再吃一次")], until="10:30")
    start = next(e for e in events if e.kind == ev.SESSION_START)
    assert "函馆朝市" not in start.payload["system"]  # 开这一段时沉在后面
    first = next(e for e in stimuli(events) if "今天刷到函馆" in e.payload["text"])
    assert "顺带想起以前记过的：\n- 2026-09-24：函馆朝市门口挂着蓝布帘的那家海胆盖饭特别鲜" in first.payload["text"]
    assert first.payload["recalled"] == [1]
    again = next(e for e in stimuli(events) if "真想再吃一次" in e.payload["text"])
    assert "顺带想起" not in again.payload["text"] and "recalled" not in again.payload
    assert awake.state.learned_recalled == ((1, "2026-10-24"),)
    nxt = brief.system(awake.state, "", now=local(DAY, "10:00", days=1))
    assert "函馆朝市" not in nxt.split("# 学到的")[1].split("# 怎么说话")[0]


def test_heartbeat_scene_and_tidy_do_not_bring_anything_back(with_old_learned, monkeypatch):
    awake, events = with_old_learned([], until="10:01")
    assert not any("顺带想起" in e.payload["text"] for e in stimuli(events))
    now = local(DAY, "10:01")
    # 没有 cue（心跳、画面描述、设备状态）：就算正文里撞词也不触发既视感
    beat = "[10:01:00] 现在是周六上午十点。\n今天刷到函馆朝市的海胆盖饭视频好馋"
    assert awake._echoes(beat, [SimpleNamespace(text=beat, cue="")], now) == (beat, [])
    # 同批混进短回复 + 心跳状态：只拿 cue（"好"）去比，不被状态里的词带偏
    mixed = beat + "\n[10:01:01] 他在「书房电脑」上跟我说：「好」"
    assert awake._echoes(mixed, [SimpleNamespace(text=beat, cue=""), SimpleNamespace(text="好", cue="好")], now) == (mixed, [])
    # 整理期不触发既视感
    said = "[10:01:00] 手机震了。预览：「今天刷到函馆朝市的海胆盖饭视频好馋」"
    cue = "今天刷到函馆朝市的海胆盖饭视频好馋"
    monkeypatch.setattr(Core, "state", property(lambda self: replace(self.rec.state, tidy="self")))
    assert awake._echoes(said, [SimpleNamespace(text=said, cue=cue)], now) == (said, [])
    monkeypatch.undo()
    text, recalled = awake._echoes(said, [SimpleNamespace(text=said, cue=cue)], now)
    assert "顺带想起" in text and recalled == [1]


def test_recall_still_finds_a_sunk_learned_item(with_old_learned):
    _, events = with_old_learned([("", [("recall", {"query": "函馆朝市的海胆盖饭"})])], until="10:02")
    assert "蓝布帘的那家海胆盖饭" in results(events, "recall")[0].payload["content"]


def test_cue_from_real_entries_respects_preview_around_and_restart(with_old_learned):
    """真实入口验证：
    1. 锁屏预览只用第一行作 cue（第二行没看的不提前触发）；
    2. 当面说话附带 around 画面描述时，cue 只留他的原话，画面描述不触发；
    3. pending.cue 落盘，折叠重启不丢。"""
    # 1. 锁屏预览：第一行普通问候，第二行含关键词，不应未看先想起
    _, events = with_old_learned(
        [QUIET],
        [Arrival(local(DAY, "10:12"), "早安啊今天挺冷\n今天刷到函馆朝市的海胆盖饭视频好馋")], until="10:20")
    p = next(e for e in events if e.kind == ev.PENDING and e.payload.get("kind") == "buzz")
    assert p.payload["cue"] == "早安啊今天挺冷"
    assert not any("顺带想起" in e.payload["text"] for e in stimuli(events))

    # 2. 当面说话带 around 画面描述：原话是普通短句，around 里含关键词，不应触发
    around = {"at": local(DAY, "10:12").isoformat(), "notes": [{"ago": 0, "text": "现在画面里是函馆朝市的海胆盖饭视频"}], "sound": []}
    _, events2 = with_old_learned(
        [QUIET],
        [Arrival(local(DAY, "10:12"), "你看这个", device="书房电脑", around=around)], until="10:20")
    p2 = next(e for e in events2 if e.kind == ev.PENDING and e.payload.get("kind") == "said")
    assert p2.payload["cue"] == "你看这个"
    assert not any("顺带想起" in e.payload["text"] for e in stimuli(events2))

    # 3. pending.cue 经 fold 折叠重启后不丢
    from dfy.state import fold
    log = EventLog(":memory:")
    try:
        log.append(local(DAY, "10:00"), ev.PENDING, {"text": "[10:00:00] 预览", "level": "plain", "kind": "buzz", "cue": "函馆朝市的海胆盖饭"})
        s = fold(log.all())
        assert s.pending[0].cue == "函馆朝市的海胆盖饭"
    finally:
        log.close()
