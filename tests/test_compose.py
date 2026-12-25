"""作曲（compose，第 5 节，11-07）：Lyria 一次一首；器乐 / 照歌词唱、群里的冷却、放进工作室、记账、回放。"""

import base64
import json
import threading
from datetime import timedelta

import httpx
import pytest

from dfy import config
from dfy import events as ev
from dfy.compose import ComposeError, Composer, request_text
from dfy.replay import replay
from studio.server import build_server
from studio.workspace import Workspace

from .outside import PNG, outside

MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 64
SUNG = "[[A0]]\n[:] 夕方の影"


@pytest.fixture(autouse=True)
def _no_quota(monkeypatch):
    """容量按 du 算（st_blocks），Windows 上没有：这里只测收文件，不测上限。"""
    monkeypatch.setattr(Workspace, "full", lambda self: False)


class Lyria:
    """假的 Gemini interactions 接口：记下每次请求，回一首 MP3 和歌词结构（或照 reply 报错）。"""

    def __init__(self, reply=None, audio=MP3):
        self.requests: list[httpx.Request] = []
        self.reply = reply
        self.audio = audio

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.reply is not None:
            return self.reply
        content = [{"type": "text", "text": SUNG}]
        if self.audio is not None:
            content.append({"type": "audio", "data": base64.b64encode(self.audio).decode()})
        return httpx.Response(200, json={"steps": [{"type": "model_output", "content": content}]})

    def composer(self):
        return Composer("AIza-test", httpx.MockTransport(self))


def rig_with(awake_at, tmp_path, composer, studio=True, media_async=False, **agent):
    plugins, _ = outside(tmp_path, studio=False)
    workspace = Workspace(tmp_path / "studio", worker_uid=None)
    if studio:
        plugins.inner._servers["studio"] = build_server(workspace)
        plugins.names += ("studio",)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "events.db",
                   composer=composer, there=False, media_async=media_async, **agent)
    rig.awake.boot()  # 新档案：起来就开一段会话
    rig.awake.cards.read.add("作曲")  # 说明算读过了：结果开头就是作曲自己的话
    return rig, workspace


def later(rig, minutes):
    rig.clock.wait_until(rig.clock.now() + timedelta(minutes=minutes), threading.Event())


def compose(rig, **args):
    """她用工具写一首：作曲·写（on 是 prompt，其余放 with），里层是 compose。"""
    prompt = args.pop("prompt")
    use = {"block": "作曲", "do": "写", "on": prompt} | ({"with": args} if args else {})
    return rig.awake._do(rig.clock.now(), "use", use)


@pytest.mark.parametrize("action", ["音效", "Codex纯音乐"])
def test_sound_in_studio(awake_at, tmp_path, monkeypatch, action):
    from dfy import simworld

    composer = Composer("test", sound_enabled=True)
    rig, workspace = rig_with(awake_at, tmp_path, composer, compose_at=9, media_async=True)
    rig.awake.cards.read.discard("作曲")
    original = simworld._use

    def use(block, do, *args, **kwargs):
        if block == "作曲":
            return original(block, action, "窗外雨声" if action == "音效" else "轻柔的钢琴", seconds=2.5)
        return original(block, do, *args, **kwargs)

    monkeypatch.setattr(simworld, "_use", use)
    wav = b"RIFF1234WAVE"

    def request(mode, task, *args, **kwargs):
        assert mode == "sound"
        assert ("原创纯音乐" in task) == (action == "Codex纯音乐")
        return {"data": base64.b64encode(wav), "state": base64.b64encode(b"state")}

    monkeypatch.setattr("dfy.codex.request", request)
    rig.awake.run_until(rig.clock.now() + timedelta(minutes=1))
    if rig.awake.state.media_running:
        assert rig.inbox.wake.wait(5)
    rig.awake.run_until(rig.clock.now() + timedelta(minutes=30))
    [event] = rig.events(ev.COMPOSE)
    p = event.payload
    assert p["model"] == config.SOUND_MODEL and p["cost"] == 0 and p["seconds"] == 2.5
    assert (workspace.root / p["path"]).read_bytes() == wav
    assert (tmp_path / "images" / config.COMPOSED_IMAGES / p["file"]).with_suffix(".dat").read_bytes() == b"state"
    result = replay(rig.log, reason="音效回放", persona=rig.persona, clock=rig.clock, images_dir=tmp_path / "images")
    assert result.ok, result.divergence


def test_composer_sends_one_input_and_returns_the_song():
    api = Lyria()
    got = api.composer().compose("安静的城市流行", "[Verse]\n夕方の影")
    assert got == {"data": MP3, "type": "audio/mpeg", "text": SUNG}
    r = api.requests[0]
    assert str(r.url) == config.COMPOSE_URL
    assert r.headers["x-goog-api-key"] == "AIza-test" and r.headers["api-revision"] == config.COMPOSE_API_REVISION
    assert json.loads(r.content) == {"model": "lyria-4", "input": "安静的城市流行\n\nLyrics:\n[Verse]\n夕方の影"}
    assert request_text("钢琴", "").endswith("Instrumental only, no vocals.")


@pytest.mark.parametrize("reply, says", [
    (httpx.Response(400, json={"error": {"message": "API key not valid. AIza-test", "status": "INVALID_ARGUMENT"}}),
     "鉴权没过"),
    (httpx.Response(429, json={"error": {"message": "x", "status": "RESOURCE_EXHAUSTED"}}), "额度或频率到上限了"),
    (httpx.Response(500, json={"error": {"message": "炸了"}}), "谷歌 HTTP 500：炸了"),
])
def test_composer_errors_are_said_plainly(reply, says):
    with pytest.raises(ComposeError) as e:
        Lyria(reply).composer().compose("钢琴", "")
    assert says in str(e.value) and "AIza-test" not in str(e.value)


def test_no_audio_or_not_audio_is_an_error():
    with pytest.raises(ComposeError, match="没有音乐"):
        Lyria(audio=None).composer().compose("钢琴", "")
    with pytest.raises(ComposeError, match="不是能听的"):
        Lyria(audio=b"<html>").composer().compose("钢琴", "")


def test_compose_only_with_a_key_and_the_studio(awake_at, tmp_path):
    rig, _ = rig_with(awake_at, tmp_path / "a", Lyria().composer())
    assert "作曲" in rig.awake.cards.blocks and "- 作曲：" in rig.awake.cards.card_text()
    assert rig.events(ev.BOOT)[0].payload["compose"] is True
    rig, _ = rig_with(awake_at, tmp_path / "b", None)
    assert "作曲" not in rig.awake.cards.blocks
    rig, _ = rig_with(awake_at, tmp_path / "c", Lyria().composer(), studio=False)
    assert "作曲" not in rig.awake.cards.blocks


def test_a_song_lands_in_the_studio_and_costs_ten_cents(awake_at, tmp_path):
    api = Lyria()
    rig, workspace = rig_with(awake_at, tmp_path, api.composer())
    spent = rig.awake.state.spent_today
    out = compose(rig, prompt="安静的城市流行，女声", lyrics="[Verse]\n夕方の影")
    assert out.startswith("写好了，放进工作室了：作曲的/") and "用「聊天·发」" in out and SUNG in out
    [e] = rig.events(ev.COMPOSE)
    p = e.payload
    assert p["lyrics"] == "[Verse]\n夕方の影" and p["groups"] == [] and p["text"] == SUNG
    assert p["model"] == "lyria-4" and p["cost"] == 0.10 and p["type"] == "audio/mpeg" and p["path"].endswith(".mp3")
    assert (workspace.root / p["path"]).read_bytes() == MP3
    assert (tmp_path / "images" / config.COMPOSED_IMAGES / p["file"]).read_bytes() == MP3
    assert rig.awake.state.spent_today - spent >= 0.10  # 过泄露反射也花一点
    # 器乐：不给歌词，不回歌词结构
    out = compose(rig, prompt="钢琴独奏")
    assert out.startswith("写好了") and SUNG not in out
    assert json.loads(api.requests[1].content)["input"].endswith("Instrumental only, no vocals.")


def test_song_kept_when_studio_full_can_be_heard_by_explicit_request(awake_at, tmp_path, monkeypatch):
    heard = []

    class Ear:
        def listen(self, data, want):
            heard.append(data)
            return dict(text="钢琴", compare="", cut=False, seconds=2, cost=0.01, usage={})

    rig, workspace = rig_with(awake_at, tmp_path, Lyria().composer(), ear=Ear())
    monkeypatch.setattr(workspace, "full", lambda: True)
    monkeypatch.setattr(workspace, "usage", lambda: workspace.quota + 1)
    out = compose(rig, prompt="钢琴")
    path = rig.events(ev.COMPOSE)[0].payload["path"]
    assert "没放进工作室" in out and path in out and "original" in out
    rig.awake.cards.read.add("工作室")
    use = {"block": "工作室", "do": "听", "on": path}
    assert "没做成" in rig.awake._do(rig.clock.now(), "use", use)
    use["with"] = {"original": True}
    assert "原曲" in rig.awake._do(rig.clock.now(), "use", use)
    assert rig.events(ev.LISTEN)[0].payload["original"] is True
    assert "没做成" in rig.awake._do(rig.clock.now(), "use", use | {"on": "作曲的/别人的.mp3"})
    assert heard == [MP3]


@pytest.mark.parametrize("args, says", [
    ({"prompt": " "}, "作曲·写 没做：要写想要什么样的曲子。"),
    ({"prompt": "x" * 2001}, "作曲·写 没做：描述最多 2000 字。"),
    ({"prompt": "钢琴", "lyrics": "啦" * 3001}, "作曲·写 没做：歌词最多 3000 字。"),
])
def test_compose_refuses_bad_requests_without_calling_google(awake_at, tmp_path, args, says):
    api = Lyria()
    rig, _ = rig_with(awake_at, tmp_path, api.composer())
    assert compose(rig, **args) == says
    assert not api.requests and not rig.events(ev.COMPOSE)


def test_google_refusing_is_recorded_and_said(awake_at, tmp_path):
    api = Lyria(httpx.Response(400, json={"error": {"message": "blocked by safety"}}))
    rig, workspace = rig_with(awake_at, tmp_path, api.composer())
    assert compose(rig, prompt="钢琴") == "作曲·写 没做成：谷歌 HTTP 400：blocked by safety。"
    [e] = rig.events(ev.COMPOSE)
    assert e.payload["error"] and "cost" not in e.payload
    assert not (workspace.root / config.STUDIO_COMPOSED).exists()


def test_a_group_gets_two_songs_per_ten_minutes_but_she_is_free(awake_at, tmp_path):
    api = Lyria()
    rig, _ = rig_with(awake_at, tmp_path, api.composer())
    rig.awake.asking = (("c1", "闲聊"),)
    assert compose(rig, prompt="第 1 首").startswith("写好了")
    later(rig, 3)
    assert compose(rig, prompt="第 2 首").startswith("写好了")
    told = compose(rig, prompt="第 3 首")
    assert told.startswith("作曲·写 没做：这一轮是群「闲聊」里的话叫起来的，一个群 10 分钟内最多写 2 首")
    assert "还要等大约 7 分钟" in told and "你自己想写的不受这个限制" in told and len(api.requests) == 2
    rig.awake.asking = (("c2", "二群"),)  # 别的群不受影响
    assert compose(rig, prompt="二群的歌").startswith("写好了")
    rig.awake.asking = ()  # 她自己想写
    assert compose(rig, prompt="我自己想写").startswith("写好了")
    rig.awake.asking = (("c1", "闲聊"),)
    later(rig, 7)  # 第 1 首出了窗口，空出一首
    assert compose(rig, prompt="第 3 首").startswith("写好了")
    assert compose(rig, prompt="第 4 首").startswith("作曲·写 没做：")


@pytest.mark.parametrize("media_async", [False, True])
def test_a_day_with_a_song_replays(awake_at, tmp_path, media_async):
    api = Lyria()
    rig, _ = rig_with(awake_at, tmp_path, api.composer(), compose_at=9, media_async=media_async)
    rig.awake.cards.read.discard("作曲")  # 照真的来：回放的身体也是第一次走进作曲
    if media_async:
        rig.awake.run_until(rig.clock.now() + timedelta(minutes=1))
        if rig.awake.state.media_running:
            assert rig.inbox.wake.wait(5)
    rig.awake.run_until(rig.clock.now() + timedelta(minutes=30))
    [e] = rig.events(ev.COMPOSE)
    assert e.payload["lyrics"] == "[Verse]\n夕方の影" and "file" in e.payload and len(api.requests) == 1
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock, images_dir=tmp_path / "images")
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_composer_sends_refs_as_images():
    api = Lyria()
    api.composer().compose("照着这张写", "", [(PNG, "image/png")])
    assert json.loads(api.requests[0].content)["model"] == "lyria-3.5"
    given = json.loads(api.requests[0].content)["input"]
    assert given[0] == {"type": "text", "text": request_text("照着这张写", "")}
    assert given[1] == {"type": "image", "mime_type": "image/png", "data": base64.b64encode(PNG).decode()}


def test_a_song_from_her_sheet_and_a_studio_picture(awake_at, tmp_path):
    api = Lyria()
    rig, workspace = rig_with(awake_at, tmp_path, api.composer())
    (workspace.root / "yuyake").mkdir(parents=True)
    (workspace.root / "yuyake" / "a.png").write_bytes(PNG)
    out = compose(rig, prompt="照着傍晚写", refs=["我:Q版", "yuyake/a.png"])
    assert out.startswith("写好了") and "只给他听" not in out
    images = [b for b in json.loads(api.requests[0].content)["input"] if b["type"] == "image"]
    sheet = (config.SELF_SHEETS_DIR / config.SELF_SHEETS["Q版"]).read_bytes()
    assert [base64.b64decode(b["data"]) for b in images] == [sheet, PNG]
    [e] = rig.events(ev.COMPOSE)
    assert e.payload["model"] == "lyria-3.5" and e.payload["cost"] == 0.08
    assert e.payload["refs"] == ["我:Q版", "yuyake/a.png"] and "private" not in e.payload


@pytest.mark.parametrize("refs, says", [
    (["我:大人"], "作曲·写 没做：人设图只有"),
    (["没有.png"], "作曲·写 没做：参考图「没有.png」没取出来"),
    (["a.png"] * 11, "作曲·写 没做：参考图最多 10 张。"),
    ([" "], "作曲·写 没做：参考图有一项是空的。"),
])
def test_bad_refs_do_not_call_google(awake_at, tmp_path, refs, says):
    api = Lyria()
    rig, _ = rig_with(awake_at, tmp_path, api.composer())
    assert compose(rig, prompt="钢琴", refs=refs).startswith(says)
    assert not api.requests and not rig.events(ev.COMPOSE)


def test_songs_from_his_pictures_are_hers(awake_at, tmp_path):
    """照他私信发来的图画的画再拿来写曲：写成的是她的作品，不记只给他；描述、歌词不过泄露那一关。"""
    api = Lyria()
    rig, workspace = rig_with(awake_at, tmp_path, api.composer())
    rig.awake.rec(ev.DRAW, {"prompt": "照他发的猫画", "refs": ["#1"], "size": "1024x1024",
                            "path": "画的/his.png", "private": True, "groups": []})
    (workspace.root / "画的").mkdir(parents=True, exist_ok=True)
    (workspace.root / "画的" / "his.png").write_bytes(PNG)
    rig.awake.senses.leak = lambda where, content: (True, True, "")
    out = compose(rig, prompt="照着这只猫写", refs=["画的/his.png"])
    assert out.startswith("写好了") and "只给他" not in out
    [e] = rig.events(ev.COMPOSE)
    assert "private" not in e.payload
    from dfy.tools import refs
    assert refs.only_his(rig.awake.state, rig.log, refs.parse(e.payload["path"])) is None


