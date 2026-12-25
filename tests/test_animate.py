"""让一张图动起来（animate，「画画·动」，第 5 节，11-28）：Grok Imagine Video 1.5 Lite；交任务、问、取视频、转 GIF，
工具这层的第一帧、冷却、照他的图做的、记账、回放。"""

import json
import shutil
import subprocess

import httpx
import pytest

from dfy import config
from dfy import events as ev
from dfy.animate import AnimateError, Animator, to_gif
from dfy.replay import ReplayAnimator
from dfy.tools import Result
from studio.workspace import Workspace

from .outside import PNG
from .test_draw import rig_with

FFMPEG = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="没装 ffmpeg")
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"x" * 40  # 认得出是 mp4（ftyp）就行：工具这层不解
GIF = b"GIF89a" + b"y" * 40
TICKS = 1_300_000_000  # 0.13 美元


@pytest.fixture(autouse=True)
def _no_quota(monkeypatch):
    monkeypatch.setattr(Workspace, "full", lambda self: False)


class XAI:
    """假的 xAI 视频接口：交任务回编号，第一次问说还在做，第二次说好了；取视频回 clip。"""

    def __init__(self, clip=MP4, done=None):
        self.requests: list[httpx.Request] = []
        self.clip = clip
        self.done = done or {"status": "done", "video": {"url": "https://vidgen.x.ai/v/r1.mp4", "duration": 4},
                             "usage": {"cost_in_usd_ticks": TICKS}}
        self.asked = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == config.ANIMATE_URL:
            return httpx.Response(200, json={"request_id": "r1"})
        if url == f"{config.ANIMATE_POLL_URL}/r1":
            self.asked += 1
            return httpx.Response(200, json={"status": "pending", "progress": 40} if self.asked == 1 else self.done)
        return httpx.Response(200, content=self.clip)

    def animator(self):
        return Animator("xai-test", httpx.MockTransport(self), pause=lambda s: None)


class Fake:
    """工具这层用的替身：不出网、不跑 ffmpeg，记下每次给的什么。"""

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def animate(self, prompt, image, seconds):
        self.calls.append((prompt, image, seconds))
        if self.error:
            raise AnimateError(self.error)
        return {"video": MP4, "gif": GIF, "cost": 0.13}


def mp4(tmp_path) -> bytes:
    path = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=24:duration=1",
                    "-c:v", "mpeg4", "-y", str(path)], check=True, capture_output=True)
    return path.read_bytes()


@FFMPEG
def test_animator_asks_waits_fetches_and_makes_a_gif(tmp_path):
    api = XAI(mp4(tmp_path))
    got = api.animator().animate("挥挥手", (PNG, "image/png"), 4)
    assert got["video"] == api.clip and got["gif"].startswith(b"GIF8") and got["cost"] == pytest.approx(0.13)
    first = api.requests[0]
    body = json.loads(first.content)
    assert body["model"] == "grok-imagine-video-1.5-lite" and body["duration"] == 4 and body["resolution"] == "720p"
    assert body["generate_audio"] is False and body["image"]["url"].startswith("data:image/png;base64,")
    assert first.headers["authorization"] == "Bearer xai-test"
    assert api.asked == 2
    fetch = api.requests[-1]
    assert fetch.url.host == "vidgen.x.ai" and "authorization" not in fetch.headers  # 取视频不带 key


@pytest.mark.parametrize("reply, says", [
    (httpx.Response(401, json={"error": "Incorrect API key provided: xai-test"}), "鉴权没过"),
    (httpx.Response(403, json={"code": "permission_denied", "error": "Your team has run out of credits."}), "余额用完了"),
])
def test_animator_errors_are_said_plainly(reply, says):
    api = Animator("xai-test", httpx.MockTransport(lambda r: reply), pause=lambda s: None)
    with pytest.raises(AnimateError) as e:
        api.animate("动", (PNG, "image/png"), 4)
    assert says in str(e.value) and "xai-test" not in str(e.value)


def test_a_failed_or_withheld_clip_is_said():
    failed = XAI(done={"status": "failed", "error": {"code": "invalid_argument", "message": "content moderated"}})
    with pytest.raises(AnimateError, match="按它的规定不能做"):
        failed.animator().animate("动", (PNG, "image/png"), 4)
    held = XAI(done={"status": "done", "video": {"url": "", "respect_moderation": False}})
    with pytest.raises(AnimateError, match="不能给"):
        held.animator().animate("动", (PNG, "image/png"), 4)


@pytest.mark.parametrize("status", ("in_progress", "processing", "queued"))
def test_animator_waits_for_in_progress_status(status, monkeypatch):
    api = XAI()

    def call(request):
        response = api(request)
        if request.url.path.endswith("/r1") and api.asked == 1:
            return httpx.Response(200, json={"status": status})
        return response

    monkeypatch.setattr("dfy.animate.to_gif", lambda _: GIF)
    animator = Animator("xai-test", httpx.MockTransport(call), pause=lambda _: None)

    assert animator.animate("动", (PNG, "image/png"), 4)["gif"] == GIF
    assert api.asked == 2


def test_animator_stops_reading_when_the_download_exceeds_the_limit(monkeypatch):
    class Video(httpx.SyncByteStream):
        def __iter__(self):
            yield b"1234"
            yield b"5678"
            pytest.fail("超过上限后还在读取视频")

    api = XAI()

    def call(request):
        if request.url.host == "vidgen.x.ai":
            return httpx.Response(200, stream=Video())
        return api(request)

    monkeypatch.setattr(config, "ANIMATE_MAX_BYTES", 6)
    animator = Animator("xai-test", httpx.MockTransport(call), pause=lambda _: None)
    with pytest.raises(AnimateError, match="视频没取回来"):
        animator.animate("动", (PNG, "image/png"), 4)


@pytest.mark.parametrize("error", (FileNotFoundError("ffmpeg"), subprocess.TimeoutExpired("ffmpeg", 1)))
def test_to_gif_converts_subprocess_errors(error, monkeypatch):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(AnimateError, match="转不成 GIF"):
        to_gif(MP4)


def animate(rig, what, **args):
    """她用工具：画画·动（on 是哪张图，其余放 with），里层是 animate。"""
    return rig.awake._do(rig.clock.now(), "use", {"block": "画画", "do": "动", "on": what, "with": args})


def test_background_clip_waits_for_wake_and_keeps_the_original_group(awake_at, tmp_path):
    fake = Fake()
    rig, _ = rig_with(awake_at, tmp_path, None, animator=fake, media_async=True)
    rig.awake.asking = (("group-1", "卡牌"),)
    rig.inbox.wake.clear()
    assert "开始" in animate(rig, "我:Q版", prompt="挥手")
    assert rig.inbox.wake.wait(5)
    assert "没另开" in animate(rig, "我:Q版", prompt="摇头")
    rig.awake.asking = ()
    rig.awake._act({"act": "sleep", "minutes": 30})
    rig.awake.creation.sense(rig.clock.now())
    [made] = rig.events(ev.ANIMATE)
    assert made.payload["groups"] == ["group-1"] and len(fake.calls) == 1
    [result] = [s for s in rig.awake.state.pending if s.kind == "result"]
    assert result.held and result.images and not rig.awake.state.media_running


def test_her_sheet_moves_and_the_gif_lands_in_the_studio(awake_at, tmp_path):
    fake = Fake()
    rig, workspace = rig_with(awake_at, tmp_path, None, animator=fake)
    spent = rig.awake.state.spent_today
    out = animate(rig, "我:Q版", prompt="挥挥手，尾巴晃一晃")
    assert isinstance(out, Result) and out.text.startswith("动起来了，放进工作室了：画的/")
    [(prompt, (data, mime), seconds)] = fake.calls
    assert prompt == "挥挥手，尾巴晃一晃" and seconds == config.ANIMATE_DEFAULT_SECONDS
    assert data == (config.SELF_SHEETS_DIR / config.SELF_SHEETS["Q版"]).read_bytes()
    [e] = rig.events(ev.ANIMATE)
    p = e.payload
    assert p["what"] == "我:Q版" and p["type"] == "video/mp4" and "private" not in p and p["cost"] == 0.13
    assert p["path"].endswith(".gif") and (workspace.root / p["path"]).read_bytes() == GIF
    web = tmp_path / "images" / "web"
    assert (web / p["file"]).read_bytes() == MP4 and (web / p["gif"]).read_bytes() == GIF
    assert rig.awake.state.spent_today - spent >= 0.13
    assert "画画" in rig.awake.cards.blocks and "动" in rig.awake.cards.card_text() + str(rig.awake.cards.blocks["画画"])


@pytest.mark.parametrize("what, args, says", [
    ("我:Q版", {"prompt": " "}, "画画·动 没做：要写怎么动。"),
    ("我:Q版", {"prompt": "动", "seconds": 7}, "画画·动 没做：一段 1 到 6 秒。"),
    ("我:Q版", {"prompt": "动", "seconds": 0}, "画画·动 没做：一段 1 到 6 秒。"),
    ("我:大人", {"prompt": "动"}, "画画·动 没做：人设图只有"),
    ("没有.png", {"prompt": "动"}, "画画·动 没做：参考图「没有.png」没取出来"),
])
def test_bad_requests_are_refused_without_calling_xai(awake_at, tmp_path, what, args, says):
    fake = Fake()
    rig, _ = rig_with(awake_at, tmp_path, None, animator=fake)
    assert animate(rig, what, **args).startswith(says)
    assert not fake.calls and not rig.events(ev.ANIMATE)


def test_xai_refusing_is_recorded_and_said(awake_at, tmp_path):
    rig, workspace = rig_with(awake_at, tmp_path, None, animator=Fake("xAI 那边的余额用完了"))
    assert animate(rig, "我:Q版", prompt="动") == "画画·动 没做成：xAI 那边的余额用完了。"
    [e] = rig.events(ev.ANIMATE)
    assert e.payload["error"] and "cost" not in e.payload


def test_a_bad_download_is_still_recorded_as_spent(awake_at, tmp_path):
    rig, _ = rig_with(awake_at, tmp_path, None, animator=XAI(clip=b"not an mp4").animator())

    assert "交回来的不是视频" in animate(rig, "我:Q版", prompt="动")
    [event] = rig.events(ev.ANIMATE)
    assert event.payload["cost"] == pytest.approx(0.13)
    assert "file" not in event.payload


def test_a_group_gets_two_clips_per_ten_minutes(awake_at, tmp_path):
    fake = Fake()
    rig, _ = rig_with(awake_at, tmp_path, None, animator=fake)
    rig.awake.asking = (("c1", "闲聊"),)
    assert isinstance(animate(rig, "我:Q版", prompt="一"), Result)
    assert isinstance(animate(rig, "我:Q版", prompt="二"), Result)
    assert animate(rig, "我:Q版", prompt="三").startswith("画画·动 没做：这一轮是群「闲聊」里的话叫起来的")
    rig.awake.asking = ()  # 她自己想做不限
    assert isinstance(animate(rig, "我:Q版", prompt="我自己想做"), Result)


def test_clips_from_his_pictures_are_hers(awake_at, tmp_path):
    """照他的图画的画再让它动起来：做成的是她的作品，不记只给他；怎么动那句不过泄露那一关。"""
    fake = Fake()
    rig, workspace = rig_with(awake_at, tmp_path, None, animator=fake)
    rig.awake.rec(ev.DRAW, {"prompt": "照他发的猫画", "refs": ["#1"], "size": "1024x1024",
                            "path": "画的/his.png", "private": True, "groups": []})
    (workspace.root / "画的").mkdir(parents=True, exist_ok=True)
    (workspace.root / "画的" / "his.png").write_bytes(PNG)
    rig.awake.senses.leak = lambda where, content: (True, True, "")
    out = animate(rig, "画的/his.png", prompt="动")
    assert out.text.startswith("动起来了") and "只给他" not in out.text
    assert "private" not in rig.events(ev.ANIMATE)[-1].payload
    from dfy.tools import refs
    assert refs.only_his(rig.awake.state, rig.log, refs.parse(rig.events(ev.ANIMATE)[-1].payload["path"])) is None


def test_no_key_no_moving(awake_at, tmp_path):
    rig, _ = rig_with(awake_at, tmp_path, None)
    assert "画画" not in rig.awake.cards.blocks


def test_replay_feeds_back_the_recorded_clip(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "a.mp4").write_bytes(MP4)
    (web / "a.gif").write_bytes(GIF)

    class Rec:
        def __init__(self, payloads):
            self.payloads = list(payloads)

        def next_expected(self, kind):
            assert kind == ev.ANIMATE
            return type("E", (), {"payload": self.payloads.pop(0)})()

    replay = ReplayAnimator(Rec([{"file": "a.mp4", "gif": "a.gif", "cost": 0.13},
                                 {"error": "炸了", "cost": 0.13}]), tmp_path)
    replay._dir = web
    assert replay.animate("动", (PNG, "image/png"), 4) == {"video": MP4, "gif": GIF, "cost": 0.13}
    with pytest.raises(AnimateError, match="炸了") as caught:
        replay.animate("动", (PNG, "image/png"), 4)
    assert caught.value.cost == pytest.approx(0.13)
