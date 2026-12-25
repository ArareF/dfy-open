"""耳朵（11-07，dfy/ear.py）：他的语音、工作室里的音频交给 Gemini 听；没接、没听成，他的语音退回本地听写。"""

import asyncio
import base64
import io
import json
import math
import shutil
import struct
import wave
from types import SimpleNamespace

import httpx
import pytest

from dfy import config, ear, hear, prompting, tags
from dfy import events as ev
from dfy.clock import SimClock
from dfy.discord_im import DiscordIM, heard_entry, voice_text
from dfy.ear import Ear, EarError, cost
from dfy.inbox import Arrival, Inbox
from dfy.replay import replay
from dfy.senses import VEILED
from dfy.simworld import local
from studio.server import build_server
from studio.workspace import Workspace
from tests.conftest import DAY

from .outside import FakeCut, outside

OGG = b"OggS" + b"\x00" * 40
OPUS = b"OggS-opus"
PCM = b"\x01\x00" * 16000  # 一秒 16k 的 16 位 PCM
USAGE = {"total_input_tokens": 1000, "total_output_tokens": 200, "total_thought_tokens": 100}
HEARD = "像傍晚空掉的站台，低低的嗡声一直在。0:00–0:12 一个单音。"
COMPARE = "1:20 以后亮了起来，像有人戴着耳机走过，不像没人。"


@pytest.fixture(autouse=True)
def _no_ffmpeg(monkeypatch):
    """单测不跑 ffmpeg：clip 换成交回固定的 opus（真跑 ffmpeg 的在 test_clip_cuts_to_opus）。"""
    monkeypatch.setattr(ear, "clip", lambda data, max_seconds: (OPUS, PCM, 26.3, False))
    monkeypatch.setattr(Workspace, "full", lambda self: False)


class Gemini:
    """假的 interactions 接口：记下每次请求，按顺序回 replies 里的字（或照 reply 报错）。"""

    def __init__(self, *replies, reply=None):
        self.requests: list[httpx.Request] = []
        self.replies = list(replies)
        self.reply = reply

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.reply is not None:
            return self.reply
        text = self.replies.pop(0)
        return httpx.Response(200, json={"steps": [
            {"type": "thought", "content": [{"type": "text", "text": "想一想"}]},
            {"type": "model_output", "content": [{"type": "text", "text": text}]}], "usage": USAGE})

    def ear(self, tagger=None):
        return Ear("AIza-test", httpx.MockTransport(self), tagger=tagger)

    def body(self, n=0):
        return json.loads(self.requests[n].content)


def test_voice_is_transcribed_with_how_it_sounds_and_not_stored():
    api = Gemini(json.dumps({"transcript": "今日は疲れた", "sound": "声音很低，像刚睡醒"}, ensure_ascii=False))
    got = api.ear().voice(OGG)
    assert got["text"] == "今日は疲れた" and got["sound"] == "声音很低，像刚睡醒" and got["seconds"] == 26.3
    assert got["cost"] == cost(USAGE) > 0
    r = api.requests[0]
    assert str(r.url) == config.COMPOSE_URL and r.headers["x-goog-api-key"] == "AIza-test"
    body = api.body()
    assert body["model"] == config.EAR_MODEL and body["store"] is False
    assert body["generation_config"]["thinking_level"] == config.EAR_VOICE_THINKING
    assert body["response_format"]["mime_type"] == "application/json"
    assert body["input"][1] == {"type": "audio", "mime_type": "audio/ogg", "data": base64.b64encode(OPUS).decode()}


def test_a_sound_is_written_with_what_came_before_it():
    """替客户端写声音：给了最近几句对话、画面那一句就接在问法后面（有哪样带哪样），都没有就照原来的问。"""
    reply = json.dumps({"transcript": "他可能胡了", "sound": "一个人在说话"}, ensure_ascii=False)
    api = Gemini(reply, reply, reply)
    assert api.ear().write_sound(OGG, "她：这把你想做什么牌？", "屏幕上是麻将对局。")["text"] == "他可能胡了"
    asked = api.body(0)["input"][0]["text"]
    assert asked.startswith(prompting.render("ear_write").rstrip())
    assert asked.endswith("最近几句对话：\n她：这把你想做什么牌？\n\n他那边的画面：屏幕上是麻将对局。\n")
    assert "只用来帮你分辨同音字" in asked
    api.ear().write_sound(OGG, screen="屏幕上是麻将对局。")
    assert "最近几句对话" not in api.body(1)["input"][0]["text"] and "他那边的画面：屏幕上是麻将对局。" in api.body(1)["input"][0]["text"]
    api.ear().write_sound(OGG)
    assert api.body(2)["input"][0]["text"] == prompting.render("ear_write")


def test_an_ear_given_on_call_hands_in_each_request():
    """替客户端写声音的那只 Gemini 接 on_call：每次请求交一条调用记录（输出含思考），没成也交，带原因。"""
    got = []
    reply = json.dumps({"transcript": "嗯", "sound": ""}, ensure_ascii=False)
    the_ear = Ear("AIza-test", httpx.MockTransport(Gemini(reply)), on_call=got.append)
    the_ear.write_sound(OGG)
    assert got == [{"role": "relay", "provider": "google", "model": config.EAR_MODEL, "ok": True,
                    "cost": cost(USAGE), "input_tokens": 1000, "output_tokens": 300}]
    broken = Gemini(reply=httpx.Response(500, json={"error": {"message": "炸了"}}))
    the_ear = Ear("AIza-test", httpx.MockTransport(broken), on_call=got.append)
    with pytest.raises(EarError):
        the_ear.write_sound(OGG)
    assert got[1]["ok"] is False and got[1]["cost"] == 0.0 and "炸了" in got[1]["error"]


class Cheap:
    """假的 OpenRouter：记下请求，回 content（usage 里带 cost 就是 OpenRouter 报的花费）。"""

    def __init__(self, content="", usage=None, reply=None):
        self.requests: list[httpx.Request] = []
        self.content, self.reply = content, reply
        self.usage = {"prompt_tokens": 900, "completion_tokens": 60, "cost": 0.0002} if usage is None else usage

    def __call__(self, request):
        self.requests.append(request)
        if self.reply is not None:
            return self.reply
        return httpx.Response(200, json={"model": config.EAR_CHEAP_MODEL, "usage": self.usage,
                                         "choices": [{"message": {"content": self.content}}]})

    def ear(self, got):
        return ear.CheapEar("sk-or-test", got.append, httpx.MockTransport(self))


def test_the_cheap_ear_writes_a_sound_the_same_way_without_thinking_or_keeping_it():
    """面对面听写：保留原有情景，追加中日原文要求。不思考、不让那边留存、要它按格式交 JSON、
    交 ogg。花费照 OpenRouter 报的记，交一条调用记录。"""
    got = []
    api = Cheap(json.dumps({"transcript": "（电视或视频里）吸积盘", "sound": "视频里在解说"}, ensure_ascii=False))
    out = api.ear(got).write_sound(OGG, "她：在看什么？", "屏幕上是科普视频。")
    assert out == {"text": "（电视或视频里）吸积盘", "sound": "视频里在解说", "seconds": 26.3, "cut": False,
                   "cost": 0.0002}
    r = api.requests[0]
    assert str(r.url) == config.EAR_CHEAP_URL and r.headers["authorization"] == "Bearer sk-or-test"
    body = json.loads(r.content)
    assert body["model"] == config.EAR_CHEAP_MODEL and body["reasoning"] == {"effort": "none"}
    assert body["provider"] == {"data_collection": "deny"} and body["response_format"]["type"] == "json_schema"
    text, audio = body["messages"][0]["content"]
    assert text["text"].startswith(prompting.render("ear_write").rstrip())
    assert "最近几句对话：\n她：在看什么？\n\n他那边的画面：屏幕上是科普视频。\n" in text["text"]
    assert text["text"].endswith(prompting.render("ear_write_languages").strip())
    assert audio == {"type": "input_audio", "input_audio": {"data": base64.b64encode(OPUS).decode(), "format": "ogg"}}
    [record] = got
    assert (record["provider"], record["model"], record["ok"], record["cost"]) == (
        "openrouter", config.EAR_CHEAP_MODEL, True, 0.0002)
    assert (record["input_tokens"], record["output_tokens"]) == (900, 60)


def test_the_cheap_ear_reads_a_wrapped_answer_and_prices_it_itself_when_not_told():
    got = []
    wrapped = "```json\n" + json.dumps({"transcript": "嗯", "sound": "键盘声"}, ensure_ascii=False) + "\n```"
    out = Cheap(wrapped, usage={"prompt_tokens": 1000, "completion_tokens": 100}).ear(got).write_sound(OGG)
    price_in, price_out = config.EAR_CHEAP_PRICE
    assert (out["text"], out["sound"]) == ("嗯", "键盘声")
    assert out["cost"] == got[0]["cost"] == pytest.approx((1000 * price_in + 100 * price_out) / 1e6)


@pytest.mark.parametrize("api, says", [
    (Cheap(reply=httpx.Response(502, json={"error": {"message": "upstream"}})), "HTTP 502"),
    (Cheap("不是 JSON"), "听写看不懂"),
])
def test_the_cheap_ear_failing_is_an_ear_error_carrying_what_it_cost(api, says):
    got = []
    with pytest.raises(EarError, match=says) as e:
        api.ear(got).write_sound(OGG)
    assert e.value.cost == got[0]["cost"] and got[0]["ok"] is (says == "听写看不懂")


def test_thoughts_are_not_taken_as_the_answer():
    assert Gemini(HEARD).ear().listen(OGG)["text"] == HEARD


def test_price_counts_thinking_as_output():
    assert cost(USAGE) == pytest.approx((1000 * 1.5 + 300 * 7.5) / 1e6)


def test_listen_hears_blind_then_compares_with_what_she_wanted():
    api = Gemini(HEARD, COMPARE)
    got = api.ear().listen(OGG, "没人的地下车站")
    assert got["text"] == HEARD and got["compare"] == COMPARE and len(got["usage"]) == 2
    first, second = api.body(0)["input"][0]["text"], api.body(1)["input"][0]["text"]
    assert "没人的地下车站" not in first  # 第一遍不告诉它想要什么
    assert "没人的地下车站" in second and HEARD in second
    assert got["cost"] == pytest.approx(2 * cost(USAGE))
    assert len(Gemini(HEARD).ear().listen(OGG)["usage"]) == 1  # 没写想要什么只听一遍


def test_listen_takes_its_prompt_and_how_long_to_hear(monkeypatch):
    """逛·听用 ear_clip 的问法、按 SURF_LISTEN_MAX_SECONDS 截；工作室·听照旧（ear_listen、LISTEN_MAX_SECONDS）。"""

    asked = []
    monkeypatch.setattr(ear, "clip", lambda data, max_seconds: asked.append(max_seconds) or (OPUS, PCM, 26.3, False))
    api = Gemini(HEARD, HEARD)
    api.ear().listen(OGG, prompt="ear_clip", max_seconds=config.SURF_LISTEN_MAX_SECONDS)
    api.ear().listen(OGG)
    assert asked == [config.SURF_LISTEN_MAX_SECONDS, config.LISTEN_MAX_SECONDS]
    assert api.body(0)["input"][0]["text"] == prompting.render("ear_clip")
    assert api.body(1)["input"][0]["text"] == prompting.render("ear_listen")


class SecondFails(Gemini):
    """第一次照常答，第二次（对照那遍）报错。"""

    def __call__(self, request):
        if self.requests:
            self.requests.append(request)
            return httpx.Response(500, json={"error": {"message": "炸了"}})
        return super().__call__(request)


def test_compare_failing_keeps_what_was_heard():
    got = SecondFails(HEARD).ear().listen(OGG, "没人的地下车站")
    assert got["text"] == HEARD and got["compare"] == "" and "炸了" in got["compare_error"]


TAGS = [{"at": 0, "top": [["Hum", 0.5], ["Mains hum", 0.35]]}, {"at": 10, "top": [["Water", 0.2]]}]


def test_listen_carries_what_the_classifier_heard():
    given = []
    got = Gemini(HEARD).ear(tagger=lambda pcm: given.append(pcm) or TAGS).listen(OGG)
    assert got["tags"] == TAGS and given == [PCM]  # 认的是耳朵解好、截好的那份
    assert Gemini(HEARD).ear().listen(OGG)["tags"] == []  # 没装模型就没有读数


def test_classifier_failing_keeps_what_was_heard():
    def broken(pcm):
        raise tags.TagError("分类模型太久了，没认完")
    got = Gemini(HEARD, COMPARE).ear(tagger=broken).listen(OGG, "没人的地下车站")
    assert got["text"] == HEARD and got["compare"] == COMPARE and got["tags"] == []
    assert got["tags_error"] == "分类模型太久了，没认完"


@pytest.mark.parametrize("reply, says", [
    (httpx.Response(403, json={"error": {"message": "API key not valid. AIza-test"}}), "鉴权没过"),
    (httpx.Response(200, json={"steps": []}), "什么都没写回来"),
])
def test_ear_errors_are_said_plainly(reply, says):
    with pytest.raises(EarError) as e:
        Gemini(reply=reply).ear().listen(OGG)
    assert says in str(e.value) and "AIza-test" not in str(e.value)


def test_voice_answer_that_is_not_json_is_an_error():
    with pytest.raises(EarError, match="听写看不懂") as e:
        Gemini("不是 JSON").ear().voice(OGG)
    assert e.value.cost == cost(USAGE) > 0


def test_a_paid_answer_that_says_nothing_carries_its_cost():
    """请求已经付了钱、耳朵却什么都没写回来：EarError 带着这次花的钱，记的那边照实记。"""
    with pytest.raises(EarError, match="什么都没写回来") as e:
        Gemini("").ear().listen(OGG)
    assert e.value.cost == cost(USAGE) > 0


# ---- 他的语音：先耳朵，没成退回本地听写 ----

def test_hear_uses_the_ear_and_falls_back_to_whisper(tmp_path, monkeypatch):
    path = tmp_path / "v.ogg"
    path.write_bytes(OGG)
    monkeypatch.setattr(hear, "transcribe", lambda p: {"text": "本地听的", "seconds": 3.0, "cut": False})
    api = Gemini(json.dumps({"transcript": "耳朵听的", "sound": "笑着说"}, ensure_ascii=False))
    got = hear.hear(path, api.ear())
    assert got["text"] == "耳朵听的" and got["sound"] == "笑着说" and got["by"] == config.EAR_MODEL and got["cost"]
    broken = Gemini(reply=httpx.Response(500, json={"error": {"message": "炸了"}})).ear()
    got = hear.hear(path, broken)
    assert got["text"] == "本地听的" and got["by"] == "whisper" and "炸了" in got["ear_error"] and "cost" not in got
    assert hear.hear(path, None) == {"text": "本地听的", "seconds": 3.0, "cut": False, "by": "whisper"}
    # 耳朵收了钱、交回来的看不懂：退回本地听写，花的钱照记
    got = hear.hear(path, Gemini("不是 JSON").ear())
    assert got["by"] == "whisper" and got["cost"] == cost(USAGE) > 0
    # 本地也没听成：没听成的原因里带着耳朵花的钱
    def deaf(p):
        raise hear.HearError("听写没跑起来")
    monkeypatch.setattr(hear, "transcribe", deaf)
    with pytest.raises(hear.HearError, match="听写没跑起来") as e:
        hear.hear(path, Gemini("不是 JSON").ear())
    assert e.value.cost == cost(USAGE) > 0


def test_voice_text_carries_how_it_sounds():
    heard = {"text": "嗯", "sound": "很累", "seconds": 4.7, "cut": False, "by": config.EAR_MODEL, "cost": 0.001}
    assert voice_text(heard) == "（发了一条5秒的语音，听写出来是：「嗯」；听起来：很累）"
    assert voice_text(heard | {"text": ""}) == "（发了一条5秒的语音，没听出说了什么；听起来：很累）"
    assert heard_entry(heard) == {"seconds": 4.7, "heard_by": config.EAR_MODEL, "cost": 0.001}
    assert heard_entry({"seconds": 3, "by": "whisper", "ear_error": "炸了"}) == {
        "seconds": 3, "heard_by": "whisper", "ear_error": "炸了"}


def test_discord_voice_goes_to_the_ear(tmp_path):
    async def read():
        return OGG
    attachment = SimpleNamespace(content_type="audio/ogg", filename="voice-message.ogg", size=len(OGG), read=read)
    message = SimpleNamespace(id=10, author=SimpleNamespace(id=42), guild=None, content="",
                              attachments=[attachment], stickers=[], embeds=[])
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    api = Gemini(json.dumps({"transcript": "ただいま", "sound": "外面有雨声"}, ensure_ascii=False))
    im = DiscordIM("token", 42, inbox, clock, images_dir=tmp_path, ear=api.ear())
    asyncio.run(im.on_message(message))
    [a] = inbox.take(clock.now())
    assert a.text == "（发了一条26秒的语音，听写出来是：「ただいま」；听起来：外面有雨声）"
    assert a.voices[0]["heard_by"] == config.EAR_MODEL and a.voices[0]["cost"] > 0


def test_hearing_his_voice_counts_into_today(awake_at):
    paid = {"file": "a" * 64 + ".ogg", "type": "audio/ogg", "bytes": 1, "heard_by": config.EAR_MODEL, "cost": 0.002}
    rig = awake_at("09:00", arrivals=[Arrival(local(DAY, "09:05"), "（发了一条3秒的语音，听写出来是：「嗯」）",
                                              voices=(paid,))])
    rig.awake.boot()
    before = rig.awake.state.spent_today
    rig.awake.run_until(local(DAY, "09:06"))
    assert rig.awake.state.spent_today - before >= 0.002


# ---- listen：替她听工作室里的音频 ----

def rig_with(awake_at, tmp_path, the_ear, studio=True, **agent):
    plugins, _ = outside(tmp_path, studio=False)
    workspace = Workspace(tmp_path / "studio", worker_uid=None)
    if studio:
        plugins.inner._servers["studio"] = build_server(workspace)
        plugins.names += ("studio",)
    (workspace.root / "作曲的").mkdir(parents=True)
    (workspace.root / "作曲的" / "a.mp3").write_bytes(b"ID3" + b"\x00" * 64)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "events.db",
                   ear=the_ear, there=False, **agent)
    rig.awake.boot()  # 新档案：起来就开一段会话
    rig.awake.cards.read.add("工作室")  # 说明算读过了：结果开头就是听的那段话
    return rig, workspace


def listen(rig, **args):
    """她用工具听一段：工作室·听（on 是 path，其余放 with），里层是 listen。"""
    path = args.pop("path")
    use = {"block": "工作室", "do": "听", "on": path} | ({"with": args} if args else {})
    return rig.awake._do(rig.clock.now(), "use", use)


def test_listen_only_with_an_ear_and_the_studio(awake_at, tmp_path):
    def can_listen(rig):
        block = rig.awake.cards.blocks.get("工作室")
        return block is not None and any(a.do == "听" and a.tool == "listen" for a in block.actions)
    rig, _ = rig_with(awake_at, tmp_path / "a", Gemini().ear())
    assert can_listen(rig)
    assert rig.events(ev.BOOT)[0].payload["listen"] is True
    rig, _ = rig_with(awake_at, tmp_path / "b", None)
    assert not can_listen(rig) and "工作室" in rig.awake.cards.blocks  # 工作室照样在，只是没有"听"
    rig, _ = rig_with(awake_at, tmp_path / "c", Gemini().ear(), studio=False)
    assert not can_listen(rig)


def test_listen_tells_her_what_it_heard_and_counts_the_cost(awake_at, tmp_path):
    rig, _ = rig_with(awake_at, tmp_path, Gemini(HEARD, COMPARE).ear())
    spent = rig.awake.state.spent_today
    out = listen(rig, path="作曲的/a.mp3", want="没人的地下车站")
    assert out.startswith("听了 作曲的/a.mp3（听了26秒）") and "听到的" in out
    assert HEARD in out and f"对照想要的：\n{COMPARE}" in out
    [e] = rig.events(ev.LISTEN)
    p = e.payload
    assert p["path"] == "作曲的/a.mp3" and p["want"] == "没人的地下车站" and p["text"] == HEARD
    assert p["compare"] == COMPARE and p["seconds"] == 26.3 and p["cut"] is False and p["by"] == config.EAR_MODEL
    assert rig.awake.state.spent_today - spent >= p["cost"] > 0
    assert "tags" not in p and "分类模型" not in out  # 没装模型


def test_listen_shows_her_the_classifier_readings(awake_at, tmp_path):
    rig, _ = rig_with(awake_at, tmp_path, Gemini(HEARD).ear(tagger=lambda pcm: TAGS))
    out = listen(rig, path="作曲的/a.mp3")
    assert "分类模型" in out and "脚步" in out  # 照实说它认不出什么
    assert out.endswith("0:00–0:10 Hum 0.50、Mains hum 0.35\n0:10–0:26 Water 0.20")
    [e] = rig.events(ev.LISTEN)
    assert e.payload["tags"] == TAGS


def test_listen_says_when_the_classifier_failed(awake_at, tmp_path):
    def broken(pcm):
        raise tags.TagError("身体里没装分类模型")
    rig, _ = rig_with(awake_at, tmp_path, Gemini(HEARD).ear(tagger=broken))
    out = listen(rig, path="作曲的/a.mp3")
    assert HEARD in out and out.endswith("分类模型这次没认成：身体里没装分类模型。")
    [e] = rig.events(ev.LISTEN)
    assert e.payload["tags_error"] == "身体里没装分类模型" and "tags" not in e.payload


@pytest.mark.parametrize("args, says", [
    ({"path": " "}, "工作室·听 没做：要写工作室里音频的路径。"),
    ({"path": "作曲的/a.mp3", "want": "x" * (config.LISTEN_WANT_CHARS + 1)}, "工作室·听 没做：想要什么样的最多写"),
    ({"path": "没有.mp3"}, "工作室·听 没做成：文件没取出来"),
])
def test_listen_refuses_without_calling_google(awake_at, tmp_path, args, says):
    api = Gemini()
    rig, _ = rig_with(awake_at, tmp_path, api.ear())
    assert listen(rig, **args).startswith(says)
    assert not api.requests and not rig.events(ev.LISTEN)


def test_listen_want_does_not_go_through_the_leak_gate(awake_at, tmp_path, monkeypatch):
    """交给替她听的模型不算拿到外面：想要什么样的那句不过泄露那一关。"""
    api = Gemini()
    rig, _ = rig_with(awake_at, tmp_path, api.ear())
    monkeypatch.setattr(rig.awake.senses, "leak", lambda where, content: (True, True, ""))
    assert "私人信息" not in listen(rig, path="作曲的/a.mp3", want="他家门口的声音")
    assert api.requests


def test_google_failing_is_recorded_and_said(awake_at, tmp_path):
    rig, _ = rig_with(awake_at, tmp_path, Gemini(reply=httpx.Response(500, json={"error": {"message": "炸了"}})).ear())
    assert listen(rig, path="作曲的/a.mp3") == "工作室·听 没做成：谷歌 HTTP 500：炸了。"
    [e] = rig.events(ev.LISTEN)
    assert e.payload["error"] == "谷歌 HTTP 500：炸了"


def test_a_paid_listen_that_failed_still_counts_its_cost(awake_at, tmp_path):
    """耳朵收了钱却什么都没写回来：照实说没听成，listen 记下这次花的钱，算进今天；这样的一天回放不分叉。"""
    rig, _ = rig_with(awake_at, tmp_path, Gemini("").ear())
    spent = rig.awake.state.spent_today
    assert listen(rig, path="作曲的/a.mp3") == "工作室·听 没做成：它什么都没写回来。"
    [e] = rig.events(ev.LISTEN)
    assert e.payload["error"] == "它什么都没写回来" and e.payload["cost"] == cost(USAGE) > 0
    assert rig.awake.state.spent_today - spent >= e.payload["cost"]
    day, _ = rig_with(awake_at, tmp_path / "day", Gemini("").ear(), listen_at=9)
    day.awake.cards.read.discard("工作室")
    day.awake.run_until(day.clock.now() + config.ALIVE_STALE)
    assert day.events(ev.LISTEN)[0].payload["cost"] > 0
    r = replay(day.log, reason="测试回放", persona=day.persona, clock=day.clock, images_dir=tmp_path / "day" / "images")
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_a_day_with_listening_replays(awake_at, tmp_path):
    api = Gemini(HEARD, COMPARE)
    rig, _ = rig_with(awake_at, tmp_path, api.ear(tagger=lambda pcm: TAGS), listen_at=9)
    rig.awake.cards.read.discard("工作室")  # 照真的来：回放的身体也是第一次走进工作室
    rig.awake.run_until(rig.clock.now() + config.ALIVE_STALE)
    [e] = rig.events(ev.LISTEN)
    assert e.payload["compare"] == COMPARE and e.payload["tags"] == TAGS and len(api.requests) == 2
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock, images_dir=tmp_path / "images")
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


# ---- 逛·听：视频里的一段交给耳朵（11-20） ----

def video_rig(awake_at, tmp_path, the_ear, **agent):
    """接着 B 站（假的，现截也是假的）和耳朵的一天；「逛」的说明算读过了。"""
    from .test_bili import FakeBili, studio

    cut = FakeCut()
    rig = awake_at("09:00", plugins=studio(tmp_path, FakeBili(), cut=cut), images_dir=tmp_path / "images",
                   db=tmp_path / "events.db", ear=the_ear, there=False, **agent)
    rig.awake.boot()
    rig.awake.cards.read.add("逛")
    return rig, cut


def surf(rig, do, on=None, **args):
    use = {"block": "逛", "do": do} | ({"on": on} if on is not None else {}) | ({"with": args} if args else {})
    return rig.awake._do(rig.clock.now(), "use", use)


def test_surf_listen_needs_an_ear(awake_at, tmp_path):
    """「逛·听」是工作室里声明的做法，一直在名片上；截下的声音交给身体的耳朵，没接耳朵照实说。"""
    from .test_bili import BV

    rig, _ = video_rig(awake_at, tmp_path / "a", Gemini().ear())
    assert any(a.do == "听" and a.tool == "studio_my_surf_listen" and a.on == "at"
               for a in rig.awake.cards.blocks["逛"].actions)
    schemas = {s["function"]["name"]: s["function"] for s in rig.awake.toolbox.schemas()}
    assert f"最多 {config.SURF_LISTEN_MAX_SECONDS // 60} 分钟" in schemas["studio_my_surf_listen"]["description"]
    rig, _ = video_rig(awake_at, tmp_path / "b", None)
    surf(rig, "打开", BV)
    assert surf(rig, "听", "0:10-0:40") == "逛·听 没做成：这边没接耳朵。" and not rig.events(ev.LISTEN)


def test_surf_listen_hears_a_stretch_and_counts_the_cost(awake_at, tmp_path):
    from .test_bili import BV

    api = Gemini(HEARD)
    rig, cut = video_rig(awake_at, tmp_path, api.ear(tagger=lambda pcm: TAGS))
    assert surf(rig, "听", "0:10-0:40") == "逛·听 没做成：还没打开过视频"
    surf(rig, "打开", BV)
    spent = rig.awake.state.spent_today
    out = surf(rig, "听", "0:10-0:40")
    assert cut.sounds[0][1:] == (10, 30) and len(api.requests) == 1
    assert "从一个视频里截下的一段声音" in api.body()["input"][0]["text"]  # 用的是 ear_clip 的问法
    assert out.startswith("听了《深海鱼》0:10～0:40（听了26秒）") and "听到的" in out
    assert HEARD in out and "时间从这一段的开头算起" in out and "分类模型" in out
    [e] = rig.events(ev.LISTEN)
    p = e.payload
    assert (p["via"], p["start"], p["end"], p["title"]) == ("逛", 10, 40, "深海鱼") and BV in p["url"]
    assert p["text"] == HEARD and p["tags"] == TAGS and "path" not in p
    assert rig.awake.state.spent_today - spent >= p["cost"] > 0
    io = [x for x in rig.events(ev.PLUGIN_IO) if x.payload.get("tool") == "my_surf_listen"][-1]
    assert "data" not in io.payload["result"]["images"][0]  # 声音的字节不进档案


def test_watch_uses_the_heard_span_and_keeps_audio_if_frames_fail(awake_at, tmp_path):
    from .test_bili import BV

    api = Gemini(HEARD, HEARD)
    rig, cut = video_rig(awake_at, tmp_path, api.ear())
    surf(rig, "打开", BV)
    result = surf(rig, "听", "0:10-0:40", watch=True)
    assert len(result.images) == 1 and HEARD in result.text
    assert sorted(t for _, t in cut.shots) == [10, 25, 39]
    cut.failing = (10, 25, 39)
    result = surf(rig, "听", "0:10-0:40", watch=True)
    assert "画面没取到" in result and HEARD in result
    assert len(rig.events(ev.LISTEN)) == len(api.requests) == 2


def test_what_was_heard_is_screened(awake_at, tmp_path, monkeypatch):
    from .test_bili import BV

    rig, _ = video_rig(awake_at, tmp_path, Gemini(HEARD).ear())
    surf(rig, "打开", BV)
    monkeypatch.setattr(rig.awake.senses, "hidden", lambda source, title, content, group=False: (HEARD in content, True))
    out = surf(rig, "听", "0:10-0:40")
    assert HEARD not in out and VEILED in out
    [e] = rig.events(ev.LISTEN)
    assert e.payload["text"] == HEARD  # 档案里照实记着听到的，进会话的是遮挡后的


@pytest.mark.parametrize("span, says", [("一会儿", "要写从哪到哪"), ("20:00-21:00", "超过了视频长度"),
                                        ("0:00-6:00", "一次最多听")])
def test_a_wrong_span_does_not_call_google(awake_at, tmp_path, span, says):
    from .test_bili import BV

    api = Gemini()
    rig, cut = video_rig(awake_at, tmp_path, api.ear())
    surf(rig, "打开", BV)
    out = surf(rig, "听", span)
    assert out.startswith("逛·听 没做成") and says in out
    assert not api.requests and not rig.events(ev.LISTEN) and not cut.sounds


def test_google_failing_on_a_clip_is_recorded_and_said(awake_at, tmp_path):
    from .test_bili import BV

    rig, _ = video_rig(awake_at, tmp_path, Gemini(reply=httpx.Response(500, json={"error": {"message": "炸了"}})).ear())
    surf(rig, "打开", BV)
    assert surf(rig, "听", "0:10-0:40") == "逛·听 没做成：谷歌 HTTP 500：炸了。"
    [e] = rig.events(ev.LISTEN)
    assert e.payload["error"] == "谷歌 HTTP 500：炸了" and e.payload["start"] == 10


def test_a_paid_clip_that_failed_still_counts_its_cost(awake_at, tmp_path):
    """逛·听同样：耳朵收了钱却什么都没写回来，照实说没听成，listen 记下花的钱、算进今天。"""
    from .test_bili import BV

    rig, _ = video_rig(awake_at, tmp_path, Gemini("").ear())
    surf(rig, "打开", BV)
    spent = rig.awake.state.spent_today
    assert surf(rig, "听", "0:10-0:40") == "逛·听 没做成：它什么都没写回来。"
    [e] = rig.events(ev.LISTEN)
    assert e.payload["error"] == "它什么都没写回来" and e.payload["cost"] == cost(USAGE) > 0
    assert rig.awake.state.spent_today - spent >= e.payload["cost"]


def test_a_day_with_video_listening_replays(awake_at, tmp_path):
    api = Gemini(HEARD)
    rig, cut = video_rig(awake_at, tmp_path, api.ear(), video_listen_at=9)
    rig.awake.cards.read.discard("逛")  # 照真的来：回放的身体也是第一次走进「逛」
    rig.awake.run_until(rig.clock.now() + config.ALIVE_STALE)
    [e] = rig.events(ev.LISTEN)
    assert e.payload["text"] == HEARD and e.payload["via"] == "逛" and len(cut.sounds) == 1
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock, images_dir=tmp_path / "images")
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


# ---- 认是什么声音（dfy/tags.py） ----

def test_classifier_reads_every_ten_seconds():
    rate = config.EAR_SAMPLE_RATE
    names = ["Hum", "Water", "Walk, footsteps", "Fire"]
    seen = []

    def score(seg):
        seen.append(len(seg))
        return [0.6, 0.2, 0.05, 0.12] if len(seen) == 1 else [0.04, 0.03, 0.02, 0.01]
    samples = [0.0] * (rate * 20 + rate // 2)  # 20.5 秒：最后半秒太短，不认
    got = tags.windows(samples, score, names)
    assert seen == [rate * 10, rate * 10]
    assert got == [{"at": 0, "top": [["Hum", 0.6], ["Water", 0.2], ["Fire", 0.12]]},
                   {"at": 10, "top": [["Hum", 0.04]]}]  # 都不到下限，也列最高的那一类
    assert tags.windows([0.0] * (rate // 2), lambda seg: [0.3, 0, 0, 0], names) == [
        {"at": 0, "top": [["Hum", 0.3]]}]  # 整段不到一秒，也认这一段


def test_classifier_labels_are_the_full_audioset_names():
    names = tags.labels()
    assert len(names) == 527 and len(set(names)) == 527  # 模型自带的在逗号处截断了，有重名
    assert names[0] == "Speech" and names[53] == "Walk, footsteps" and names[506] == "Inside, small room"


def test_classifier_runs_in_its_own_process():
    """真起 python -m dfy.tags：本机没装模型就照实说；镜像里装了就真认一段三秒的正弦波。"""
    pcm = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(16000 * 3))
    if not tags.available():
        with pytest.raises(tags.TagError, match="没装分类模型"):
            tags.tag(pcm)
        return
    [w] = tags.tag(pcm)
    assert w["at"] == 0 and 1 <= len(w["top"]) <= config.TAGS_TOP and all(0 <= p <= 1 for _, p in w["top"])


# ---- 真跑 ffmpeg ----

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="没装 ffmpeg")
def test_clip_cuts_to_opus(monkeypatch):
    monkeypatch.undo()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"".join(struct.pack("<hh", s, s) for s in (
            int(8000 * math.sin(2 * math.pi * 440 * i / 44100)) for i in range(44100 * 3))))
    data, pcm, seconds, cut = ear.clip(buf.getvalue(), 2)
    assert data.startswith(b"OggS") and seconds == pytest.approx(2.0) and cut is True
    assert len(pcm) == 2 * config.EAR_SAMPLE_RATE * 2  # 截好的 16k 16 位 PCM，交给分类模型
    data, pcm, seconds, cut = ear.clip(buf.getvalue(), 10)
    assert seconds == pytest.approx(3.0, abs=0.05) and cut is False
    with pytest.raises(EarError, match="解不开"):
        ear.clip(b"not audio", 10)
