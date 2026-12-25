"""替客户端问：客户端挑画面、挑声音时要的判断和写字
经身体转（dfy/relay.py）。在通道的线程里问、不写档案；答案当场回给客户端，结果和花费作为一条信号交给主线程记（RELAY），
花费算进今天的钱，回放照这一条喂回去。不出网（通道只连本机，模型都是假的）。"""

import base64
import io
import json
import threading
from contextlib import ExitStack

import httpx
import pytest
from PIL import Image
from websockets.sync.client import connect

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.devices import Signal, Signals, received, replayed
from dfy.ear import EarError
from dfy.inbox import Inbox
from dfy.llm import GeminiDecision, LLMError
from dfy.perception import Answer, GeminiPerceiver
from dfy.pet import PetChannel
from dfy.relay import Calls, Relay
from dfy.replay import replay
from dfy.state import fold

from .test_pet import NOTHING, PC, TOKEN, Body, _close_logs, at, hello, recv  # noqa: F401  夹具


def png(color=(255, 0, 0)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(out, "PNG")
    return out.getvalue()


def shot(color=(255, 0, 0)) -> dict:
    return {"format": "png", "image": base64.b64encode(png(color)).decode("ascii")}


class Seer:
    """假的判断者：照 says 答；每问一次交一条调用记录给 calls（像模型客户端的 on_call）。"""

    def __init__(self, calls, name="gemini-decision", says=True, fails=None, cost=0.001):
        self.calls, self.name, self.says, self.fails, self.cost = calls, name, says, fails, cost
        self.asked = []

    def ask(self, state, questions):
        self.asked.append((state, questions))
        self.calls({"provider": self.name, "model": "m", "ok": self.fails is None, "cost": self.cost}
                   | ({"error": self.fails} if self.fails else {}))
        if self.fails:
            raise LLMError(self.fails)
        return {k: Answer(self.says, 0.9) for k in questions}


class Ear:
    """假的耳朵：照 says 写；每写一次交一条调用记录给 calls（同真耳朵接了 on_call）。fails 设了就抛 EarError，
    cost 是这次请求花了的（没成也可能花了）。"""

    def __init__(self, calls, provider="google", says="你在干嘛", fails=None, cost=0.0005, tokens=None):
        self.calls, self.provider, self.says, self.fails, self.cost, self.tokens = (
            calls, provider, says, fails, cost, tokens)
        self.got = []

    def write_sound(self, wav, recent="", screen=""):
        self.got.append(("sound", wav, recent, screen))
        self.calls({"provider": self.provider, "model": "m", "ok": self.fails is None, "cost": self.cost}
                   | ({"input_tokens": self.tokens[0], "output_tokens": self.tokens[1]} if self.tokens else {})
                   | ({"error": self.fails} if self.fails else {}))
        if self.fails:
            raise EarError(self.fails, self.cost)
        return {"text": self.says, "sound": "一个人在说话", "seconds": 2.0, "cut": False, "cost": self.cost}

    def write_picture(self, now, before=None):
        self.got.append(("picture", now, before))
        if self.fails:
            raise EarError(self.fails)
        return {"text": "他在写代码。", "cost": 0.0002, "usage": {}}


class Writer:
    """假的 Claude（写画面）：照 says 写；fails 设了就抛 LLMError。每写一次交一条调用记录给 calls。"""

    def __init__(self, calls, says="他在写代码。", fails=None, cost=0.0004):
        self.calls, self.says, self.fails, self.cost = calls, says, fails, cost
        self.got = []

    def describe(self, role, model, system, parts, *, effort, max_tokens, cut_note=""):
        self.got.append((role, model, parts, effort))
        self.calls({"provider": "anthropic", "model": model, "ok": self.fails is None, "cost": self.cost}
                   | ({"error": self.fails} if self.fails else {}))
        if self.fails:
            raise LLMError(self.fails)
        return self.says


class Flash:
    """假的 DeepSeek（写画面的退路）：同 Writer，走 chat。"""

    def __init__(self, calls, says="屏幕上开着编辑器。", fails=None, cost=0.0002):
        self.calls, self.says, self.fails, self.cost = calls, says, fails, cost
        self.got = []

    def chat(self, role, model, messages, *, thinking, max_tokens, effort=None, json_mode=False, cut_note=""):
        self.got.append((role, model, messages, thinking))
        self.calls({"provider": "deepseek", "model": model, "ok": self.fails is None, "cost": self.cost}
                   | ({"error": self.fails} if self.fails else {}))
        if self.fails:
            raise LLMError(self.fails)
        return self.says


def relay(**over):
    calls = Calls()
    parts = {"seer": Seer(calls), "jev": Seer(calls, "jev"), "backup": Seer(calls, "deepseek"), "ear": Ear(calls),
             "writer": Writer(calls), "flash": Flash(calls)}
    # 模型那几样给的是"拿 calls 造一个"的函数（vad 本身就是函数，照原样交）
    parts |= {k: (v(calls) if k != "vad" and callable(v) and not isinstance(v, (Seer, Ear, Writer, Flash)) else v)
              for k, v in over.items()}
    return Relay(SimClock(at("10:00")), calls, **parts), parts


PICS = {"before": ("image/png", png((0, 0, 0))), "now": ("image/png", png()), "recent": "他：看这个"}


# ---- 判断 ----

def test_important_uses_decision_two():
    def respond(request):
        body = json.loads(request.content)
        assert str(request.url) == config.GEMINI_DECISION_URL
        assert request.headers["x-goog-api-key"] == "test"
        assert body["model"] == "gemini-decision-2"
        assert body["questions"]["important"]["type"] == "noul"
        assert [b["type"] for b in body["input"]] == ["text", "image", "image"]
        return httpx.Response(200, json={"answers": {"important": {"type": "noul", "noul": 0.9, "confidence": 0.9}},
                                         "usage": {"total_input_tokens": 1000}})

    r, _ = relay(seer=lambda calls: GeminiPerceiver(GeminiDecision("test", calls, httpx.MockTransport(respond))))
    answer, detail = r.ask("important", PICS)
    assert answer == {"yes": True}
    assert detail["cost"] == pytest.approx(0.0001)


def test_important_asks_the_seer_with_both_pictures_and_the_recent_lines():
    r, parts = relay()
    answer, detail = r.ask("important", PICS)
    assert answer == {"yes": True}
    [(blocks, questions)] = parts["seer"].asked
    assert list(questions) == ["important"]
    assert blocks[0] == {"type": "text", "text": "最近几句对话：\n他：看这个"}
    assert [b["type"] for b in blocks[1:]] == ["image", "image"]
    assert base64.b64decode(blocks[2]["data"]) == png()
    assert detail == {"question": "important", "by": "gemini-decision", "yes": True, "value": True,
                      "confidence": 0.9, "what": "important", "cost": 0.001, "tokens": 0,
                      "calls": [{"provider": "gemini-decision", "model": "m", "ok": True, "cost": 0.001}]}


def test_a_hung_up_seer_is_no_and_says_why():
    r, _ = relay(seer=lambda calls: Seer(calls, fails="超时了"))
    answer, detail = r.ask("important", PICS)
    assert answer == {"yes": False, "error": "超时了"}
    assert detail["yes"] is False and detail["error"] == "超时了"
    assert detail["calls"] == [{"provider": "gemini-decision", "model": "m", "ok": False, "cost": 0.001,
                                "error": "超时了"}]


def test_without_a_seer_it_is_no():
    r, _ = relay(seer=None)
    assert r.ask("important", PICS)[0] == {"yes": False, "error": "没接"}


def test_to_her_goes_to_gemini_then_jev_then_backup():
    r, parts = relay(
        seer=lambda calls: Seer(calls, "gemini-decision", fails="HTTP 503"),
        jev=lambda calls: Seer(calls, "jev", fails="HTTP 500"),
    )
    answer, detail = r.ask("to_her", {"text": "你在干嘛", "sound": "", "recent": ""})
    assert answer == {"yes": True}
    assert detail["by"] == "deepseek"
    assert detail["switched"] == [
        {"from": "gemini-decision", "to": "jev", "error": "HTTP 503"},
        {"from": "jev", "to": "deepseek", "error": "HTTP 500"},
    ]
    assert detail["cost"] == 0.003  # 三次调用都花了钱
    [(state, _)] = parts["backup"].asked
    assert state == {"听写": "你在干嘛", "听起来": "（没有）", "最近几句对话": "（没有）"}


def test_each_question_has_the_threshold_it_was_measured_with():
    """画面那题的门槛照 WATCH_NEW 比出来的（真有新内容 0.66 起）：0.6 算"是"；对她说的吗照 11-23 两天的真记录比出来的：
    答"是"就算，把握只有一半多一点也算；答"不是"才不算。"""
    r, parts = relay()
    parts["seer"].ask = lambda state, qs: {k: Answer(True, 0.6) for k in qs}
    r._seer._inner = parts["seer"]
    assert r.ask("important", PICS)[0] == {"yes": True}
    parts["seer"].ask = lambda state, qs: {k: Answer(True, 0.51) for k in qs}
    assert r.ask("to_her", {"text": "嗯", "sound": "", "recent": ""})[0] == {"yes": True}
    parts["seer"].ask = lambda state, qs: {k: Answer(False, 0.51) for k in qs}
    assert r.ask("to_her", {"text": "嗯", "sound": "", "recent": ""})[0] == {"yes": False}


def test_the_recent_lines_keep_the_latest():
    """最近几句对话太长时留后面的：她刚说的那句最要紧。"""
    r, parts = relay()
    recent = "他：" + "很长" * 500 + "\n她：你说什么？"
    r.ask("to_her", {"text": "嗯", "sound": "", "recent": recent})
    state = parts["seer"].asked[-1][0]
    assert state["最近几句对话"].endswith("她：你说什么？")



# ---- 写字 ----

def test_writing_a_sound_with_the_ear_and_a_picture_with_haiku():
    r, parts = relay()
    answer, detail = r.ask("write_sound", {"wav": b"RIFF"})
    assert answer == {"text": "你在干嘛", "sound": "一个人在说话"}
    assert detail == {"text": "你在干嘛", "sound": "一个人在说话", "by": config.EAR_MODEL, "what": "write_sound",
                      "cost": 0.0005, "tokens": 0, "calls": [{"provider": "google", "model": "m", "ok": True,
                                                              "cost": 0.0005}]}
    answer, detail = r.ask("write_picture", {"now": PICS["now"]})
    assert answer == {"text": "他在写代码。"}
    assert detail == {"text": "他在写代码。", "by": config.WRITE_PICTURE_CLAUDE_MODEL, "what": "write_picture",
                      "cost": 0.0004, "tokens": 0, "calls": [{"provider": "anthropic", "model": config.WRITE_PICTURE_CLAUDE_MODEL,
                                                 "ok": True, "cost": 0.0004}]}
    role, model, sent, effort = parts["writer"].got[-1]
    assert (role, model, effort) == ("relay", config.WRITE_PICTURE_CLAUDE_MODEL, config.WRITE_PICTURE_CLAUDE_EFFORT)
    assert [p["type"] for p in sent] == ["text", "image_url"] and "之前" not in sent[0]["text"]
    r.ask("write_picture", PICS)  # 带了之前那张：先之前、再现在，问法里说明哪张是哪张
    sent = parts["writer"].got[-1][2]
    assert [p["type"] for p in sent] == ["text", "image_url", "image_url"] and "第一张是之前的画面" in sent[0]["text"]
    urls = [p["image_url"]["url"] for p in sent[1:]]
    assert [base64.b64decode(u.split(",", 1)[1]) for u in urls] == [PICS["before"][1], PICS["now"][1]]
    assert not parts["flash"].got and not parts["ear"].got[1:]  # 画面不再交给耳朵


def test_a_sound_is_written_knowing_what_came_before():
    """听写时把最近几句对话、那台的画面写成的那一句一起交给耳朵（分辨同音字、行话）；对话太长只留最后那一截。"""
    r, parts = relay()
    r.ask("write_sound", {"wav": b"RIFF", "recent": "她：这把你想做什么牌？", "screen": "屏幕上是麻将对局。"})
    assert parts["ear"].got[-1] == ("sound", b"RIFF", "她：这把你想做什么牌？", "屏幕上是麻将对局。")
    r.ask("write_sound", {"wav": b"RIFF", "recent": "字" * (config.JUDGE_CLIP + 50)})
    assert parts["ear"].got[-1][2] == "…" + "字" * (config.JUDGE_CLIP - 1) and parts["ear"].got[-1][3] == ""


def test_a_picture_falls_back_to_flash():
    """Claude 额度用完、没成、没接：交给 DeepSeek flash 写（不思考）；Haiku 没成的原因记一笔，两次的钱都照记。"""
    r, parts = relay()
    r.claude_allowed = lambda: False
    answer, detail = r.ask("write_picture", {"now": PICS["now"]})
    assert answer == {"text": "屏幕上开着编辑器。"} and detail["by"] == config.LOOK_MODEL and not parts["writer"].got
    assert parts["flash"].got[-1][1] == config.LOOK_MODEL and parts["flash"].got[-1][3] is False
    r, parts = relay(writer=lambda calls: Writer(calls, fails="拒答了"))
    answer, detail = r.ask("write_picture", {"now": PICS["now"]})
    assert answer == {"text": "屏幕上开着编辑器。"} and detail["claude_error"] == "拒答了"
    assert detail["cost"] == pytest.approx(0.0006) and [c["provider"] for c in detail["calls"]] == ["anthropic", "deepseek"]
    r, _ = relay(writer=None)
    assert r.ask("write_picture", {"now": PICS["now"]})[1]["by"] == config.LOOK_MODEL
    r, _ = relay(writer=lambda calls: Writer(calls, fails="拒答了"), flash=lambda calls: Flash(calls, fails="超时了"))
    answer, detail = r.ask("write_picture", {"now": PICS["now"]})
    assert answer == {"error": "超时了"} and detail["claude_error"] == "拒答了"
    r, _ = relay(writer=None, flash=None)
    assert r.ask("write_picture", {"now": PICS["now"]})[0] == {"error": "没接写画面的"}


def test_a_failed_write_says_why_and_without_an_ear_it_cannot_write():
    r, _ = relay(ear=lambda calls: Ear(calls, fails="谷歌报错", cost=0.0))
    assert r.ask("write_sound", {"wav": b"RIFF"}) == ({"error": "谷歌报错"},
                                                      {"error": "谷歌报错", "what": "write_sound", "cost": 0.0,
                                                       "tokens": 0, "calls": [{"provider": "google", "model": "m",
                                                                               "ok": False, "cost": 0.0,
                                                                               "error": "谷歌报错"}]})
    r, _ = relay(ear=lambda calls: Ear(calls, fails="它什么都没写回来", cost=0.0003))
    assert r.ask("write_sound", {"wav": b"RIFF"})[1]["cost"] == 0.0003  # 已经花了的钱照记，只记一次
    r, _ = relay(ear=None)
    assert r.ask("write_sound", {"wav": b"RIFF"})[0] == {"error": "没接耳朵"}


SOUND = {"wav": b"RIFF", "pcm": b"\x01\x00" * 100, "recent": "她：在看什么？", "screen": "屏幕上是科普视频。"}


def heard_by(said):
    """假的人声检测：记下听过哪几段，照 said 答。"""
    heard = []
    return heard, lambda pcm: heard.append(pcm) or said


def test_a_sound_from_the_mic_with_nobody_talking_is_not_handed_to_the_ear():
    """麦克风录的先在本地听：没人说话就交回空的，不交给耳朵、不花钱；有人说话交给 Gemini。"""
    heard, vad = heard_by(False)
    r, parts = relay(vad=vad)
    assert r.ask("write_sound", SOUND | {"from": "room"}) == (
        {"text": "", "sound": ""},
        {"text": "", "sound": "", "by": "vad", "from": "room", "what": "write_sound", "cost": 0.0, "tokens": 0,
         "calls": []})
    assert heard == [SOUND["pcm"]] and not parts["ear"].got
    heard, vad = heard_by(True)
    r, parts = relay(vad=vad)
    answer, detail = r.ask("write_sound", SOUND | {"from": "room"})
    assert answer == {"text": "你在干嘛", "sound": "一个人在说话"} and (detail["by"], detail["from"]) == (config.EAR_MODEL, "room")
    assert parts["ear"].got == [("sound", b"RIFF", "她：在看什么？", "屏幕上是科普视频。")]


def test_a_sound_from_the_computer_or_from_an_old_client_is_never_held_back():
    """电脑里放出来的、旧客户端没说哪一路的：不听有没有人声（放着歌、游戏声也该写成字），都交给耳朵。"""
    heard, vad = heard_by(False)
    r, parts = relay(vad=vad, cheap_ear=lambda calls: Ear(calls, "openrouter"))
    assert r.ask("write_sound", SOUND | {"from": "computer"})[0]["text"] == "你在干嘛"
    assert r.ask("write_sound", SOUND)[1]["by"] == config.EAR_MODEL and "from" not in r.ask("write_sound", SOUND)[1]
    assert heard == [] and len(parts["cheap_ear"].got) == 1 and len(parts["ear"].got) == 2


def test_a_sound_from_the_computer_goes_to_the_cheap_ear_first():
    """电脑里和麦克风（过了人声检测）两路都先请便宜的那只（同样的问法、同样的情景），花费照它的调用记录记；没接便宜的那只交给 Gemini。"""
    r, parts = relay(cheap_ear=lambda calls: Ear(calls, "openrouter", says="（电视或视频里）吸积盘", cost=0.0001))
    answer, detail = r.ask("write_sound", SOUND | {"from": "computer"})
    assert answer == {"text": "（电视或视频里）吸积盘", "sound": "一个人在说话"}
    assert (detail["by"], detail["from"], detail["cost"]) == (config.EAR_CHEAP_MODEL, "computer", 0.0001)
    assert [c["provider"] for c in detail["calls"]] == ["openrouter"] and not parts["ear"].got
    assert parts["cheap_ear"].got == [("sound", b"RIFF", "她：在看什么？", "屏幕上是科普视频。")]
    # 麦克风路过了 VAD 后同样先请便宜的那只
    heard, vad = heard_by(True)
    r, parts = relay(vad=vad, cheap_ear=lambda calls: Ear(calls, "openrouter", says="晚上吃啥", cost=0.0001))
    answer, detail = r.ask("write_sound", SOUND | {"from": "room"})
    assert answer == {"text": "晚上吃啥", "sound": "一个人在说话"}
    assert (detail["by"], detail["from"], detail["cost"]) == (config.EAR_CHEAP_MODEL, "room", 0.0001)
    assert heard == [SOUND["pcm"]] and not parts["ear"].got
    r, parts = relay(cheap_ear=None)  # 没接便宜的那只：交给 Gemini
    assert r.ask("write_sound", SOUND | {"from": "computer"})[1]["by"] == config.EAR_MODEL
    assert r.ask("write_sound", SOUND | {"from": "room"})[1]["by"] == config.EAR_MODEL


def test_the_cheap_ear_failing_hands_the_sound_to_gemini_and_both_costs_count():
    r, parts = relay(cheap_ear=lambda calls: Ear(calls, "openrouter", fails="OpenRouter HTTP 502", cost=0.0001))
    answer, detail = r.ask("write_sound", SOUND | {"from": "computer"})
    assert answer == {"text": "你在干嘛", "sound": "一个人在说话"}
    assert (detail["by"], detail["cheap_error"]) == (config.EAR_MODEL, "OpenRouter HTTP 502")
    assert detail["cost"] == pytest.approx(0.0006) and [c["provider"] for c in detail["calls"]] == ["openrouter", "google"]
    r, _ = relay(cheap_ear=lambda calls: Ear(calls, "openrouter", fails="超时了", cost=0.0),
                 ear=lambda calls: Ear(calls, fails="谷歌报错", cost=0.0))
    answer, detail = r.ask("write_sound", SOUND | {"from": "computer"})
    assert answer == {"error": "谷歌报错"} and detail["cheap_error"] == "超时了" and detail["from"] == "computer"


def test_tokens_spent_seeing_and_hearing_are_recorded():
    """替她看、替她听用了多少 token 记在 tokens 里（只记着，体力不照它掉）：调用记录的进出相加。"""
    class Counted(Writer):
        def describe(self, role, model, system, parts, *, effort, max_tokens, cut_note=""):
            self.calls({"provider": "anthropic", "model": model, "ok": True, "cost": self.cost,
                        "input_tokens": 1500, "output_tokens": 40})
            return self.says

    r, _ = relay(writer=Counted)
    assert r.ask("write_picture", {"now": PICS["now"]})[1]["tokens"] == 1540
    r, _ = relay(ear=lambda calls: Ear(calls, tokens=(300, 100)))
    assert r.ask("write_sound", {"wav": b"RIFF"})[1]["tokens"] == 400


def test_threads_keep_their_own_calls():
    """几个线程同时问：每一次只收自己的调用记录。"""
    r, _ = relay()
    got = {}

    def ask(k):
        got[k] = r.ask("important", PICS)[1]["calls"]

    threads = [threading.Thread(target=ask, args=(k,)) for k in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(len(calls) == 1 for calls in got.values())


# ---- 通道：真的 WebSocket，只连本机 ----

class Held:
    """假的 relay：照 answer 答；hold 设了就等它放开（测同时在问的上限）。"""

    def __init__(self, hold=None):
        self.hold = hold
        self.asked = []

    def ask(self, what, material):
        self.asked.append((what, material))
        if self.hold is not None:
            self.hold.wait(5)
        if what.startswith("write"):
            return {"text": "写好了"}, {"text": "写好了", "what": what, "cost": 0.0003, "calls": []}
        return {"yes": True}, {"question": what, "by": "jev", "yes": True, "what": what, "cost": 0.0001, "calls": []}


@pytest.fixture
def chan():
    made = []

    def make(relay=None, history=()):
        clock = SimClock(at("10:00"))
        inbox = Inbox()
        signals = Signals(inbox.wake)
        pet = PetChannel(TOKEN, inbox, signals, clock, host="127.0.0.1", port=0, relay=relay)
        pet.serve_history(lambda: list(history))
        pet.start()
        stack = ExitStack()
        made.append((pet, stack))
        ws = stack.enter_context(connect(f"ws://127.0.0.1:{pet.port}", open_timeout=5,
                                         additional_headers={"Authorization": f"Bearer {TOKEN}"}))
        ws.send(json.dumps(hello(PC)))
        assert recv(ws) == {"type": "here", "on": False}
        return pet, signals, ws

    yield make
    for pet, stack in made:
        stack.close()
        pet.stop()


def answer_to(ws):
    while True:
        got = recv(ws)
        if got["type"] == "answer":
            return got


def wait_signals(signals, n):
    for _ in range(100):
        if len(signals._items) >= n:
            return signals.take(at("23:59"))
        signals.wake.wait(0.05)
        signals.wake.clear()
    raise AssertionError("信号没到")


def test_an_ask_is_answered_and_handed_to_the_main_thread(chan):
    held = Held()
    pet, signals, ws = chan(held, history=[{"who": "him", "text": "看这个"}, {"who": "her", "text": "嗯？"}])
    ws.send(json.dumps({"type": "ask", "req": "r1", "what": "important", "before": shot((0, 0, 0)), "now": shot()}))
    assert answer_to(ws) == {"type": "answer", "req": "r1", "yes": True}
    [sig] = wait_signals(signals, 1)
    assert (sig.kind, sig.device, sig.why) == (ev.RELAY, PC, "important")
    assert sig.detail == {"req": "r1", "asked": received(at("10:00")), "question": "important", "by": "jev",
                          "yes": True, "what": "important", "cost": 0.0001, "calls": []}
    [(what, material)] = held.asked
    assert material["recent"] == "他：看这个\n她：嗯？"  # 最近几句对话身体自己填
    assert material["now"] == ("image/png", png())


def test_a_write_cut_short_keeps_its_unfinished_mark(chan):
    """写成的字太长：截到上限，末尾标"没写完"，连标一起不超过上限（客户端原样带回来时不会再被截掉）。"""
    class Long(Held):
        def ask(self, what, material):
            text = "字" * (config.PET_SOUND_TEXT_MAX_CHARS + 50)
            return {"text": text}, {"text": text, "what": what, "cost": 0.0, "calls": []}

    pet, signals, ws = chan(Long())
    ws.send(json.dumps({"type": "ask", "req": "r9", "what": "write_picture", "now": shot()}))
    got = answer_to(ws)["text"]
    assert len(got) == config.PET_SOUND_TEXT_MAX_CHARS and got.endswith("……（没写完）")
    [sig] = wait_signals(signals, 1)
    assert sig.detail["text"] == got


def test_a_sound_to_write_is_checked_like_the_sound_message(chan):
    held = Held()
    pet, signals, ws = chan(held)
    pcm = base64.b64encode(b"\x00\x00" * config.PET_SOUND_RATE).decode("ascii")
    ws.send(json.dumps({"type": "ask", "req": "r2", "what": "write_sound", "pcm": pcm}))
    assert answer_to(ws) == {"type": "answer", "req": "r2", "text": "写好了"}
    assert held.asked[0][1]["wav"][:4] == b"RIFF" and held.asked[0][1]["pcm"] == b"\x00\x00" * config.PET_SOUND_RATE
    assert "from" not in held.asked[0][1]  # 旧客户端不说哪一路
    ws.send(json.dumps({"type": "ask", "req": "r3", "what": "write_sound", "pcm": "不是 base64"}))
    assert "error" in answer_to(ws)
    for req, source in (("r4", "room"), ("r5", "computer")):
        ws.send(json.dumps({"type": "ask", "req": req, "what": "write_sound", "pcm": pcm, "from": source}))
        answer_to(ws)
        assert held.asked[-1][1]["from"] == source
    ws.send(json.dumps({"type": "ask", "req": "r6", "what": "write_sound", "pcm": pcm, "from": "phone"}))
    assert answer_to(ws)["error"] == "from 只能是 room、computer" and len(held.asked) == 3


def test_a_sound_to_write_carries_the_talk_and_what_is_on_that_screen(chan):
    """听写的情景身体自己填：最近几句对话，加这台最近一张画面写成的那一句。那一句只在画面那一路通着时作数：
    她不看这台了、他换了给的画面，就清掉。"""
    held = Held()
    pet, signals, ws = chan(held, history=[{"who": "her", "text": "这把你想做什么牌？"}])
    pcm = base64.b64encode(b"\x00\x00" * config.PET_SOUND_RATE).decode("ascii")

    def sound_material(req):
        ws.send(json.dumps({"type": "ask", "req": req, "what": "write_sound", "pcm": pcm}))
        answer_to(ws)
        return {k: held.asked[-1][1][k] for k in ("recent", "screen")}

    def picture(req):
        ws.send(json.dumps({"type": "ask", "req": req, "what": "write_picture", "now": shot()}))
        answer_to(ws)

    picture("p0")  # 通话没开：写成的不留
    assert sound_material("s0") == {"recent": "她：这把你想做什么牌？", "screen": ""}
    ws.send(json.dumps({"type": "give", "image": "screen", "sound": True}))
    pet.call(PC, True, True)
    picture("p1")
    assert sound_material("s1")["screen"] == "写好了"
    pet.call(PC, False, True)  # 她只听不看了
    assert sound_material("s2")["screen"] == ""
    pet.call(PC, True, True)
    picture("p2")
    ws.send(json.dumps({"type": "give", "image": "", "sound": True}))  # 他不给画面了
    assert sound_material("s3")["screen"] == ""


@pytest.mark.parametrize("msg, why", [
    ({"what": "important", "now": shot()}, "important 要带 before 和 now"),
    ({"what": "important", "before": shot(), "now": {"image": "AAAA"}}, "now：认不出是图"),
    ({"what": "to_her", "text": "   "}, "to_her 要带 text"),
    ({"what": "to_her", "text": "\u0000\u0001"}, "to_her 要带 text"),
    ({"what": "猜猜"}, "what 只能是"),
])
def test_bad_asks_are_answered_with_the_reason(chan, msg, why):
    held = Held()
    pet, signals, ws = chan(held)
    ws.send(json.dumps({"type": "ask", "req": "x"} | msg))
    got = answer_to(ws)
    assert got["req"] == "x" and got["error"].startswith(why)
    assert held.asked == []


def test_without_a_relay_or_with_a_bad_req(chan):
    pet, signals, ws = chan(None)
    ws.send(json.dumps({"type": "ask", "req": "r", "what": "write_picture", "now": shot()}))
    assert answer_to(ws) == {"type": "answer", "req": "r", "error": "身体没接这一层"}
    ws.send(json.dumps({"type": "ask", "req": 5, "what": "write_picture"}))
    assert recv(ws)["type"] == "rejected"


def test_too_many_at_once_is_too_fast(chan, monkeypatch):
    monkeypatch.setattr(config, "PET_ASK_BUSY_MAX", 1)
    hold = threading.Event()
    pet, signals, ws = chan(Held(hold))
    ws.send(json.dumps({"type": "ask", "req": "a", "what": "write_picture", "now": shot()}))
    ws.send(json.dumps({"type": "ask", "req": "b", "what": "write_picture", "now": shot()}))
    assert answer_to(ws) == {"type": "answer", "req": "b", "error": "太快了", "busy": True}
    hold.set()
    assert answer_to(ws)["req"] == "a"


def test_too_many_in_a_minute_is_too_fast(chan, monkeypatch):
    monkeypatch.setattr(config, "PET_ASK_PER_MINUTE", 2)
    pet, signals, ws = chan(Held())
    for req in ("a", "b"):
        ws.send(json.dumps({"type": "ask", "req": req, "what": "write_picture", "now": shot()}))
        assert answer_to(ws)["req"] == req
    ws.send(json.dumps({"type": "ask", "req": "c", "what": "write_picture", "now": shot()}))
    assert answer_to(ws) == {"type": "answer", "req": "c", "error": "太快了", "busy": True}


# ---- 主线程：记下、花费算进今天、回放 ----

RELAYED = Signal(at("10:01"), ev.RELAY, PC, True, "write_sound",
                 {"req": "r1", "text": "你在干嘛", "sound": "一个人在说话", "what": "write_sound", "cost": 0.0005,
                  "calls": []})


def test_haiku_writing_a_picture_counts_against_the_claude_month():
    """写画面用 Claude Haiku 的那几次：算进今天的钱，也算进 Claude 的当月额度（看图同一本账）；flash 那次不算。"""
    picture = Signal(at("10:01"), ev.RELAY, PC, True, "write_picture",
                     {"req": "r2", "text": "他在写代码。", "by": "deepseek-flash", "what": "write_picture", "cost": 0.0006,
                      "calls": [{"provider": "anthropic", "model": "claude-haiku-5-5", "ok": False, "cost": 0.0004},
                                {"provider": "deepseek", "model": "deepseek-flash", "ok": True, "cost": 0.0002}]})
    b = Body([NOTHING], [picture]).run("10:05")
    [e] = b.events(ev.RELAY)
    before, after = fold([x for x in b.events() if x.seq < e.seq]), fold([x for x in b.events() if x.seq <= e.seq])
    assert after.spent_today == pytest.approx(before.spent_today + 0.0006)
    assert after.claude_month_spent == pytest.approx(before.claude_month_spent + 0.0004)


def test_the_body_tells_the_relay_whether_claude_is_still_affordable(monkeypatch):
    """身体接上 relay 的 claude_allowed（同看图的当月额度）：还有额度时能用 Haiku，花超了就不能（退 flash）。"""
    from . import test_pet
    r, _ = relay()
    monkeypatch.setattr(test_pet.FakePet, "relay", r, raising=False)
    Body([NOTHING])
    assert r.claude_allowed() is True
    over = Signal(at("10:01"), ev.RELAY, PC, True, "write_picture",
                  {"req": "r3", "text": "x", "by": "claude-haiku-5-5", "what": "write_picture", "cost": 200.0,
                   "calls": [{"provider": "anthropic", "model": "claude-haiku-5-5", "ok": True, "cost": 200.0}]})
    Body([NOTHING], [over]).run("10:05")
    assert r.claude_allowed() is False


def test_the_main_thread_records_it_and_the_money_counts():
    b = Body([NOTHING], [RELAYED]).run("10:05")
    [e] = b.events(ev.RELAY)
    assert e.payload == {"device": PC, "received": received(RELAYED.at)} | RELAYED.detail
    before = fold([x for x in b.events() if x.seq < e.seq]).spent_today
    assert fold([x for x in b.events() if x.seq <= e.seq]).spent_today == pytest.approx(before + 0.0005)


def test_replay_feeds_it_back_from_the_event():
    b = Body([NOTHING], [RELAYED]).run("10:05")
    [sig] = replayed(b.events(ev.RELAY))
    assert (sig.at, sig.kind, sig.device, sig.why) == (RELAYED.at, ev.RELAY, PC, "write_sound")
    assert sig.detail == RELAYED.detail
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
