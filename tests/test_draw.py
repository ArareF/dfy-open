"""画画（draw，第 5 节，11-03）：Codex → GPT → Nano Banana → Grok 四级自动顺延；参考图、群里冷却、照他的图画的。"""

import base64
import json
import threading
from datetime import timedelta

import httpx
import pytest

from dfy import config, images
from dfy import events as ev
from dfy.inbox import Arrival
from dfy.paint import PaintError, Painter
from dfy.replay import replay
from dfy.tools import Result
from dfy.tools import draw as drawtools
from studio.server import build_server
from studio.workspace import Workspace

from .outside import PNG, outside

USAGE = {"input_tokens": 1620, "input_tokens_details": {"image_tokens": 1536, "text_tokens": 84},
         "output_tokens": 196, "output_tokens_details": {"image_tokens": 196}}
COST = (84 * 5 + 1536 * 8 + 196 * 30) / 1e6


@pytest.fixture(autouse=True)
def _no_quota(monkeypatch):
    """容量按 du 算（st_blocks），Windows 上没有：这里只测收文件，不测上限。"""
    monkeypatch.setattr(Workspace, "full", lambda self: False)


class OpenAI:
    """假的 OpenAI 图像接口：记下每次请求，回一张 PNG（或照 reply 报错）。"""

    def __init__(self, reply=None):
        self.requests: list[httpx.Request] = []
        self.reply = reply

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.reply is not None:
            return self.reply
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(PNG).decode()}], "usage": USAGE})

    def painter(self):
        return Painter({config.OPENAI_KEY_ENV: "sk-test"}, httpx.MockTransport(self))


JPG = b"\xff\xd8\xff\xe0" + b"fox" * 50
GEMINI_USAGE = {"promptTokenCount": 12, "candidatesTokenCount": 1120, "thoughtsTokenCount": 850,
                "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1120}]}
GEMINI_COST = (12 * 1.5 + 1120 * 30 + 850 * 7.5) / 1e6
XAI_USAGE = {"input_tokens": 20, "output_tokens": 100, "cost_in_usd_ticks": 400_000_000}
XAI_COST = 0.04


class Studio:
    """假的三家 HTTP 接口：OpenAI、谷歌、xAI，按主机名分；各家可单独指定报错响应。"""

    def __init__(self, reply=None, *, openai_reply=None, xai_reply=None):
        self.openai = OpenAI(openai_reply)
        self.requests: list[httpx.Request] = []  # 发给谷歌的
        self.xai_requests: list[httpx.Request] = []  # 发给 xAI 的
        self.reply = reply
        self.xai_reply = xai_reply

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.openai.com":
            return self.openai(request)
        if request.url.host == "api.x.ai":
            self.xai_requests.append(request)
            if self.xai_reply is not None:
                return self.xai_reply
            return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(JPG).decode()}], "usage": XAI_USAGE})
        self.requests.append(request)
        if self.reply is not None:
            return self.reply
        return httpx.Response(200, json={
            "candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"text": "想了想", "thought": True},
                {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(JPG).decode()}}]}}],
            "usageMetadata": GEMINI_USAGE})

    def painter(self, openai=True, gemini=True, xai=False, codex_image=False):
        keys = (({config.OPENAI_KEY_ENV: "sk-test"} if openai else {})
                | ({config.GEMINI_KEY_ENV: "g-test"} if gemini else {})
                | ({config.XAI_KEY_ENV: "xai-test"} if xai else {}))
        return Painter(keys, httpx.MockTransport(self), codex_image=codex_image)


def rig_with(awake_at, tmp_path, painter, studio=True, media_async=False, **agent):
    plugins, _ = outside(tmp_path, studio=False)
    workspace = Workspace(tmp_path / "studio", worker_uid=None)
    if studio:
        plugins.inner._servers["studio"] = build_server(workspace)
        plugins.names += ("studio",)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "events.db",
                   painter=painter, there=False, media_async=media_async, **agent)
    rig.awake.boot()  # 新档案：起来就开一段会话
    rig.awake.cards.read.add("画画")  # 说明算读过了：结果开头就是画画自己的话（第一次带说明另测）
    return rig, workspace


def later(rig, minutes):
    rig.clock.wait_until(rig.clock.now() + timedelta(minutes=minutes), threading.Event())


def draw(rig, **args):
    """她用工具画一张：画画·画（on 是 prompt，其余放 with），里层是 draw。"""
    prompt = args.pop("prompt")
    use = {"block": "画画", "do": "画", "on": prompt} | ({"with": args} if args else {})
    return rig.awake._do(rig.clock.now(), "use", use)


def test_painter_uses_generations_without_refs_and_edits_with_them():
    api = OpenAI()
    got = api.painter().draw("GPT", "一只猫", "竖", [])
    assert got["data"] == PNG and got["usage"] == USAGE and got["cost"] == pytest.approx(COST)
    body = json.loads(api.requests[0].content)
    assert str(api.requests[0].url) == config.OPENAI_DRAW_URL
    assert body == {"model": "gpt-image-2.6-sunburst", "prompt": "一只猫", "quality": "auto", "size": "1024x1536"}
    assert api.requests[0].headers["authorization"] == "Bearer sk-test"
    api.painter().draw("GPT", "照着画", "方", [(b"RIFFxxxxWEBP", "image/webp"), (PNG, "image/png")])
    edit = api.requests[1]
    assert str(edit.url) == config.OPENAI_EDIT_URL
    raw = edit.read()
    assert raw.count(b'name="image[]"') == 2 and b'name="quality"\r\n\r\nauto' in raw and PNG in raw


@pytest.mark.parametrize("status, body, says", [
    (400, {"error": {"code": "moderation_blocked", "message": "x"}}, "按它的规定不能画"),
    (429, {"error": {"code": "insufficient_quota", "message": "x"}}, "余额用完了"),
    (401, {"error": {"message": "Incorrect API key provided: sk-test"}}, "鉴权没过"),
    (500, {"error": {"message": "炸了"}}, "OpenAI HTTP 500：炸了"),
])
def test_painter_errors_are_said_plainly(status, body, says):
    api = OpenAI(httpx.Response(status, json=body))
    with pytest.raises(PaintError) as e:
        api.painter().draw("GPT", "猫", "方", [])
    assert says in str(e.value) and "sk-test" not in str(e.value)


def test_banana_sends_prompt_refs_and_shape_to_gemini():
    api = Studio()
    got = api.painter().draw("Nano Banana", "照着画", "横", [(PNG, "image/png")])
    assert got["data"] == JPG and got["usage"] == GEMINI_USAGE and got["cost"] == pytest.approx(GEMINI_COST)
    [r] = api.requests
    assert str(r.url).endswith("/models/gemini-nano-banana-3:generateContent") and r.headers["x-goog-api-key"] == "g-test"
    body = json.loads(r.content)
    assert body["generationConfig"]["imageConfig"] == {"aspectRatio": "3:2", "imageSize": "1K"}
    [text, ref] = body["contents"][0]["parts"]
    assert text == {"text": "照着画"} and base64.b64decode(ref["inline_data"]["data"]) == PNG


@pytest.mark.parametrize("status, body, says", [
    (200, {"promptFeedback": {"blockReason": "SAFETY"}}, "谷歌判这段描述（或参考图）按它的规定不能画"),
    (200, {"candidates": [{"finishReason": "IMAGE_SAFETY", "content": {"parts": []}}]}, "按它的规定不能画"),
    (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "画不了"}]}}]},
     "交回来的没有图（它说：画不了）"),
    (429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "x"}}, "额度或频率到上限了"),
    (400, {"error": {"message": "API key not valid: g-test"}}, "鉴权没过"),
])
def test_banana_errors_are_said_plainly(status, body, says):
    api = Studio(httpx.Response(status, json=body))
    with pytest.raises(PaintError) as e:
        api.painter().draw("Nano Banana", "猫", "方", [])
    assert says in str(e.value) and "g-test" not in str(e.value)


def test_grok_uses_json_generations_and_single_or_multi_edits():
    api = Studio()
    painter = api.painter(openai=False, gemini=False, xai=True)
    assert painter.names == ("Grok",)
    got = painter.draw("Grok", "一只狐狸", "竖", [])
    assert got["data"] == JPG and got["usage"] == XAI_USAGE and got["cost"] == pytest.approx(XAI_COST)
    r0 = api.xai_requests[0]
    assert str(r0.url) == config.XAI_DRAW_URL and r0.headers["authorization"] == "Bearer xai-test"
    assert json.loads(r0.content) == {"model": "grok-imagine-image-2.0", "prompt": "一只狐狸", "aspect_ratio": "2:3",
                                      "resolution": "1k", "quality": "auto", "response_format": "b64_json"}
    # 单张参考图走 image，多张走 images（均用 JSON data URI）
    painter.draw("Grok", "改配色", "方", [(PNG, "image/png")])
    b1 = json.loads(api.xai_requests[1].content)
    assert str(api.xai_requests[1].url) == config.XAI_EDIT_URL
    assert "images" not in b1 and b1["image"] == {
        "url": f"data:image/png;base64,{base64.b64encode(PNG).decode()}", "type": "image_url"}
    painter.draw("Grok", "合成", "横", [(PNG, "image/png"), (JPG, "image/jpeg")])
    b2 = json.loads(api.xai_requests[2].content)
    assert "image" not in b2 and len(b2["images"]) == 2 and b2["aspect_ratio"] == "3:2"


@pytest.mark.parametrize("status, body, says", [
    (401, {"error": "Invalid API key: xai-test"}, "鉴权没过"),
    (429, {"error": {"code": "rate_limit", "message": "too many"}}, "额度或频率到上限了"),
    (400, {"error": {"code": "moderation_blocked", "message": "blocked"}}, "按它的规定不能画"),
    (500, {"error": "炸了"}, "xAI HTTP 500：炸了"),
])
def test_grok_errors_are_said_plainly(status, body, says):
    api = Studio(xai_reply=httpx.Response(status, json=body))
    with pytest.raises(PaintError) as e:
        api.painter(openai=False, gemini=False, xai=True).draw("Grok", "猫", "方", [])
    assert says in str(e.value) and "xai-test" not in str(e.value)


def test_draw_falls_back_in_fixed_order_without_exposing_painters(awake_at, tmp_path, monkeypatch):
    """不给她挑画师；四家全接上时按 Codex → GPT → Nano Banana → Grok 自动顺延，每次失败落盘，最后成图才回。"""
    from dfy import codex
    from dfy.llm import LLMError

    monkeypatch.setattr(codex, "draw", lambda *a: (_ for _ in ()).throw(LLMError("Codex 正在处理另一件事")))
    api = Studio(
        openai_reply=httpx.Response(400, json={"error": {"code": "moderation_blocked", "message": "no"}}),
        reply=httpx.Response(200, json={"candidates": [{"finishReason": "IMAGE_SAFETY", "content": {"parts": []}}],
                                        "usageMetadata": {"promptTokenCount": 12, "thoughtsTokenCount": 850}}),
    )
    rig, workspace = rig_with(awake_at, tmp_path, api.painter(openai=True, gemini=True, xai=True, codex_image=True))
    assert rig.events(ev.BOOT)[0].payload["painters"] == ["Codex", "GPT", "Nano Banana", "Grok"]
    assert "by" not in rig.awake.toolbox._tools["draw"].params["properties"]

    out = draw(rig, prompt="雨夜的狐狸", shape="竖")
    assert isinstance(out, Result)
    assert out.text.startswith("只照文字画好了竖图，没带参考图，放进工作室了：画的/")
    for secret in ("Codex", "GPT", "Nano Banana", "Grok"):
        assert secret not in out.text

    events = [e.payload for e in rig.events(ev.DRAW)]
    assert [e["by"] for e in events] == ["Codex", "GPT", "Nano Banana", "Grok"]
    assert events[0]["error"] == "Codex 正在处理另一件事"
    assert "按它的规定不能画" in events[1]["error"]
    assert "按它的规定不能画" in events[2]["error"]
    assert events[2]["cost"] == pytest.approx((12 * 1.5 + 850 * 7.5) / 1e6)
    ok = events[3]
    assert "error" not in ok and ok["size"] == "2:3" and ok["path"].endswith(".jpg")
    assert ok["cost"] == pytest.approx(XAI_COST) and (workspace.root / ok["path"]).read_bytes() == JPG
    assert len(api.openai.requests) == 1 and len(api.requests) == 1 and len(api.xai_requests) == 1


def test_draw_fallback_reports_when_every_painter_fails(awake_at, tmp_path):
    api = Studio(
        openai_reply=httpx.Response(500, json={"error": {"message": "崩了"}}),
        reply=httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED", "message": "limit"}}),
    )
    rig, workspace = rig_with(awake_at, tmp_path, api.painter(openai=True, gemini=True))
    out = draw(rig, prompt="猫")
    assert out == "画画·画 没做成：试了几次都没画成（最后一次：谷歌那边的额度或频率到上限了）。"
    assert [e.payload["by"] for e in rig.events(ev.DRAW)] == ["GPT", "Nano Banana"]
    assert not (workspace.root / config.STUDIO_DRAWN).exists()


def test_only_banana_draws_without_an_openai_key(awake_at, tmp_path):
    api = Studio()
    rig, _ = rig_with(awake_at, tmp_path, api.painter(openai=False))
    assert isinstance(draw(rig, prompt="猫"), Result)
    assert len(api.requests) == 1 and rig.events(ev.DRAW)[-1].payload["by"] == "Nano Banana"


def test_draw_only_with_a_key_and_the_studio(awake_at, tmp_path):
    rig, _ = rig_with(awake_at, tmp_path / "a", OpenAI().painter())
    assert "画画" in rig.awake.cards.blocks and "- 画画：" in rig.awake.cards.card_text()
    assert rig.events(ev.BOOT)[0].payload["draw"] is True
    rig, _ = rig_with(awake_at, tmp_path / "b", None)
    assert "画画" not in rig.awake.cards.blocks
    rig, _ = rig_with(awake_at, tmp_path / "c", OpenAI().painter(), studio=False)
    assert "画画" not in rig.awake.cards.blocks


def test_first_drawing_of_the_session_comes_with_the_manual(awake_at, tmp_path):
    """这一段第一次走进画画：结果前面带着这块的说明，再画就不带了。"""
    rig, _ = rig_with(awake_at, tmp_path, OpenAI().painter())
    rig.awake.cards.read.discard("画画")
    first = draw(rig, prompt="一只猫")
    assert first.text.startswith("【画画的说明】") and "只照文字画好了方图" in first.text
    assert draw(rig, prompt="又一只猫").text.startswith("只照文字画好了方图")


def test_draw_with_her_sheet_lands_in_the_studio_and_she_sees_it(awake_at, tmp_path):
    api = OpenAI()
    rig, workspace = rig_with(awake_at, tmp_path, api.painter())
    spent = rig.awake.state.spent_today
    out = draw(rig, prompt="Q版的我趴在键盘上睡着了", refs=["我:Q版"], shape="横")
    assert isinstance(out, Result) and out.text.startswith("照着我的Q版人设图画好了横图，放进工作室了：画的/")
    [shown] = out.images
    assert (tmp_path / "images" / "web" / shown["file"]).read_bytes() == PNG
    [e] = rig.events(ev.DRAW)
    p = e.payload
    assert p["refs"] == ["我:Q版"] and p["size"] == "1536x1024" and "private" not in p and p["groups"] == []
    assert p["cost"] == pytest.approx(COST) and p["usage"] == USAGE and p["file"] == shown["file"]
    assert (workspace.root / p["path"]).read_bytes() == PNG
    assert rig.awake.state.spent_today - spent >= COST  # 描述过泄露反射也花一点
    sheet = (config.SELF_SHEETS_DIR / config.SELF_SHEETS["Q版"]).read_bytes()
    assert sheet in api.requests[0].read()
    # 画过的接着改：工作室里的路径也能当参考
    again = draw(rig, prompt="把可可换成牛奶", refs=[p["path"]])
    assert isinstance(again, Result) and PNG in api.requests[1].read()
    # 她自己的表情包也能当参考（存在身体这边，同人设图）
    assert isinstance(draw(rig, prompt="换成冬天的衣服", refs=["表情包:晚安"]), Result)
    assert (config.STICKER_PACK_DIR / "晚安.png").read_bytes() in api.requests[2].read()


@pytest.mark.parametrize("args, says", [
    ({"prompt": " "}, "画画·画 没做：要写画什么。"),
    ({"prompt": "猫", "refs": ["我:大人"]}, "画画·画 没做：人设图只有「我:完全体」、「我:迷你」、「我:Q版」、「我:黑大衣」、「我:暖冬斗篷」。"),
    ({"prompt": "猫", "refs": ["收藏:兔子"]}, "画画·画 没做：收藏夹里没有写着「兔子」的图。"),
    ({"prompt": "猫", "refs": ["表情包:跳舞"]}, "画画·画 没做：我的表情包里没有「跳舞」，有：开心、"),
    ({"prompt": "猫", "refs": ["a.png"] * 5}, "画画·画 没做：参考图最多 4 张。"),
    ({"prompt": "猫", "refs": ["没有.png"]}, "画画·画 没做：参考图「没有.png」没取出来"),
    ({"prompt": "猫", "shape": "圆"}, "画画·画 没做：shape 只能是方、竖、横。"),
])
def test_draw_refuses_bad_requests_without_calling_openai(awake_at, tmp_path, args, says):
    api = OpenAI()
    rig, _ = rig_with(awake_at, tmp_path, api.painter())
    assert draw(rig, **args).startswith(says)
    assert not api.requests and not rig.events(ev.DRAW)


def test_openai_refusing_is_recorded_and_said(awake_at, tmp_path):
    api = OpenAI(httpx.Response(400, json={"error": {"code": "moderation_blocked"}}))
    rig, workspace = rig_with(awake_at, tmp_path, api.painter())
    assert draw(rig, prompt="猫") == "画画·画 没做成：OpenAI 判这段描述（或参考图）按它的规定不能画。"
    [e] = rig.events(ev.DRAW)
    assert e.payload["error"] and "cost" not in e.payload
    assert not (workspace.root / config.STUDIO_DRAWN).exists()


def test_a_group_gets_ten_drawings_per_five_minutes_but_she_is_free(awake_at, tmp_path):
    api = OpenAI()
    rig, _ = rig_with(awake_at, tmp_path, api.painter())
    rig.awake.asking = (("c1", "闲聊"),)
    assert isinstance(draw(rig, prompt="第 1 张"), Result)
    assert rig.events(ev.DRAW)[0].payload["groups"] == ["c1"]
    later(rig, 1)
    for i in range(2, 11):
        assert isinstance(draw(rig, prompt=f"第 {i} 张"), Result)
    told = draw(rig, prompt="第 11 张")
    assert told.startswith("画画·画 没做：这一轮是群「闲聊」里的话叫起来的，一个群 5 分钟内最多画 10 张")
    assert "还要等大约 4 分钟" in told and len(api.requests) == 10
    rig.awake.asking = (("c2", "二群"),)  # 别的群不受影响
    assert isinstance(draw(rig, prompt="二群的猫"), Result)
    rig.awake.asking = ()  # 她自己想画
    assert isinstance(draw(rig, prompt="我自己想画"), Result)
    rig.awake.asking = (("c1", "闲聊"),)
    later(rig, 4)  # 第 1 张出了窗口，空出一张
    assert isinstance(draw(rig, prompt="第 11 张"), Result)
    assert draw(rig, prompt="第 12 张").startswith("画画·画 没做：")


def test_asking_follows_the_latest_stimulus(tmp_path):
    from .test_groups import _awake_rig, _hit, GROUP

    rig = _awake_rig(tmp_path, [_hit("10:01", "@小雨あめ 画个猫", "101", at_me=True)])
    rig.awake.run_until(rig.clock.now().replace(minute=2))
    assert rig.awake.asking == ((str(GROUP), "闲聊"),)
    rig.inbox.deliver(rig.clock.now(), "在吗")
    rig.awake.run_until(rig.clock.now() + timedelta(minutes=2))
    assert rig.awake.asking == ()


def test_drawings_from_his_pictures_are_hers(awake_at, tmp_path):
    """交给替她画的模型不算拿到外面：照他私信发来的图画的是她的作品，不记只给他，往群里发也不拦；描述不过泄露那一关。
    以前记过 private 的旧画，现在一样看待。"""
    api = OpenAI()
    rig, workspace = rig_with(awake_at, tmp_path, api.painter())
    rig.awake.rec(ev.DRAW, {"prompt": "照他发的猫画", "refs": ["#1"], "size": "1024x1024",
                            "path": "画的/his.png", "private": True, "groups": []})
    (workspace.root / "画的").mkdir(parents=True, exist_ok=True)
    (workspace.root / "画的" / "his.png").write_bytes(PNG)
    rig.awake.senses.leak = lambda where, content: (True, True, "")  # 就算泄露关什么都拦，画画也不问它
    out = draw(rig, prompt="接着改", refs=["画的/his.png"])
    assert out.text.startswith("照着画的/his.png画好了方图")
    assert "只给他" not in out.text and "private" not in rig.events(ev.DRAW)[-1].payload
    from dfy.tools import refs
    for path in ("画的/his.png", rig.events(ev.DRAW)[-1].payload["path"]):
        assert refs.only_his(rig.awake.state, rig.log, refs.parse(path)) is None


def test_a_day_with_drawing_replays(awake_at, tmp_path):
    api = Studio(openai_reply=httpx.Response(200, json={"usage": USAGE, "data": [{"b64_json": "!"}]}))
    rig, _ = rig_with(awake_at, tmp_path, api.painter(openai=True, gemini=True), draw_at=9)
    rig.awake.cards.read.discard("画画")  # 照真的来：回放的身体也是第一次走进画画
    rig.awake.run_until(rig.clock.now() + timedelta(minutes=30))
    events = rig.events(ev.DRAW)
    assert [e.payload["by"] for e in events] == ["GPT", "Nano Banana"]
    assert "error" in events[0].payload and events[1].payload["refs"] == ["我:Q版"] and "file" in events[1].payload
    assert events[0].payload["usage"] == USAGE and events[0].payload["cost"] == pytest.approx(COST)
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock, images_dir=tmp_path / "images")
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_background_drawing_keeps_receiving_and_replays_in_order(awake_at, tmp_path, monkeypatch):
    """第一家没回时照收消息，主循环才准写账、换画师、交作品。回放不需要线程。"""
    first, second = threading.Event(), threading.Event()

    class SlowStudio(Studio):
        def __call__(self, request):
            assert (first if request.url.host == "api.openai.com" else second).wait(5)
            return super().__call__(request)

    api = SlowStudio(openai_reply=httpx.Response(200, json={"usage": USAGE, "data": [{"b64_json": "!"}]}))
    rig, workspace = rig_with(awake_at, tmp_path, api.painter(), media_async=True, draw_at=9)
    rig.awake.cards.read.discard("画画")
    start = rig.clock.now()
    rig.inbox.put(Arrival(start + timedelta(seconds=25), "在吗"))
    try:
        rig.awake.run_until(start + timedelta(minutes=1))
        [job] = rig.events(ev.MEDIA_TASK)
        [msg] = rig.events(ev.MESSAGE_IN)
        assert job.seq < msg.seq and not rig.events(ev.DRAW)
        # 同一圈先收私信，再拿到画师的结果。真实时钟在两者之间会前进，回放不能挪到下一圈。
        at, elapsed = rig.clock.now(), timedelta(microseconds=220)
        sense = rig.awake.creation.sense

        def after_phone(now):
            if now == at:
                rig.clock.wait_until(at + elapsed, threading.Event())
            sense(now)

        monkeypatch.setattr(rig.awake.creation, "sense", after_phone)
        rig.inbox.put(Arrival(at, "画好了吗"))
        for gate in (first, second):
            rig.inbox.wake.clear()
            gate.set()
            assert rig.inbox.wake.wait(5)
            rig.awake.run_until(rig.clock.now() + timedelta(minutes=1))
    finally:
        first.set()
        second.set()
    failed, made = rig.events(ev.DRAW)
    assert failed.ts == rig.events(ev.MESSAGE_IN)[-1].ts + elapsed
    assert failed.payload["cost"] == pytest.approx(COST)
    assert (workspace.root / made.payload["path"]).read_bytes() == JPG
    [told] = [e for e in rig.events(ev.PENDING) if e.payload.get("kind") == "result"]
    assert told.payload["images"][0]["file"] == made.payload["file"]
    assert not rig.awake.state.media_running
    report = replay(rig.log, persona=rig.persona, images_dir=tmp_path / "images")
    assert report.ok and report.compared == report.total, report.divergence
    missing = tmp_path / "no-originals"
    report = replay(rig.log, persona=rig.persona, images_dir=missing)
    assert "原件读不到" in report.divergence.why and not missing.exists()


def test_save_failure_keeps_the_charge_and_does_not_buy_another_picture(awake_at, tmp_path, monkeypatch):
    api = Studio()
    rig, _ = rig_with(awake_at, tmp_path, api.painter(), media_async=True, draw_at=9)
    rig.awake.cards.read.discard("画画")

    def denied(*args, **kwargs):
        raise PermissionError("本地只读")

    with monkeypatch.context() as patch:
        patch.setattr(images, "save", denied)
        rig.awake.run_until(rig.clock.now() + timedelta(minutes=1))
        if rig.awake.state.media_running:
            assert rig.inbox.wake.wait(5)
            rig.awake.run_until(rig.clock.now() + timedelta(minutes=1))
    [made] = rig.events(ev.DRAW)
    assert made.payload["save_error"] == "PermissionError" and "path" not in made.payload
    assert made.payload["cost"] == pytest.approx(COST) and made.payload["usage"] == USAGE
    assert not rig.awake.state.media_running and len(api.openai.requests) == 1 and not api.requests
    assert any("本地保存失败" in e.payload.get("text", "") for e in rig.events(ev.PENDING))
    report = replay(rig.log, persona=rig.persona, images_dir=tmp_path / "images")
    assert report.ok and report.compared == report.total, report.divergence


def test_restart_does_not_repeat_a_paid_request(awake_at, tmp_path):
    started, release = threading.Event(), threading.Event()

    class Busy(OpenAI):
        def __call__(self, request):
            started.set()
            assert release.wait(5)
            return super().__call__(request)

    api = Busy()
    rig, _ = rig_with(awake_at, tmp_path, api.painter(), media_async=True, draw_at=9)
    rig.awake.cards.read.discard("画画")
    try:
        rig.awake.run_until(rig.clock.now() + timedelta(minutes=1))
        assert started.wait(5)
        rig.awake.shutdown("测试重启")
        rig.inbox.wake.clear()
        again = rig.build()
        again.boot()
    finally:
        release.set()
    assert rig.inbox.wake.wait(5)
    again.creation.sense(rig.clock.now())
    assert len(api.requests) == 1 and not rig.events(ev.DRAW)
    assert [e.payload["op"] for e in rig.events(ev.MEDIA_TASK)] == ["start", "broken"]
    assert not again.state.media_running
    assert sum("没能确认结果" in s.text for s in again.state.pending) == 1
    for boot in (0, 1):
        report = replay(rig.log, boot=boot, persona=rig.persona, images_dir=tmp_path / "images")
        assert report.ok and report.compared == report.total, report.divergence


def test_draw_can_use_seen_picture_directly_as_reference(awake_at, tmp_path):
    """「看过的图:…」可直接作为画画参考图，不用先收进收藏夹。"""
    api = OpenAI()
    rig, _ = rig_with(awake_at, tmp_path, api.painter())
    pic = images.save(PNG, "image/png", tmp_path / "images", config.SEEN_IMAGES)
    m = rig.awake.rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:500", "channel_name": "二号群",
                                    "author_id": "qq:7", "author": "小明", "text": "配色",
                                    "images": [pic], "arrived_at": "x", "platform_id": "qq:1"})
    rig.awake.rec(ev.GROUP_LOOK, {"msg": m.seq, "channel": "qq:500", "channel_name": "二号群",
                                  "file": pic["file"], "seen": "一块亮黄色目标色块"})
    rig.awake.rec(ev.GROUP_READ, {"channel": "qq:500", "upto": m.seq, "n": 1})
    out = draw(rig, prompt="照这个色块画一张", refs=["看过的图:亮黄色"])
    assert isinstance(out, Result) and PNG in api.requests[-1].read()
    label = "群「二号群」里小明发的「一块亮黄色目标色块」"
    assert out.text.startswith(f"照着{label}画好了方图，放进工作室了：")
    path = rig.events(ev.DRAW)[-1].payload["path"]
    key = f"看过的图:#{rig.events(ev.GROUP_LOOK)[-1].seq}"
    two = draw(rig, prompt="改配色", refs=[path, key])
    assert two.text.startswith(f"照着{path}和{label}画好了方图，")
    three = draw(rig, prompt="换表情", refs=[key, "我:Q版", "表情包:晚安"])
    assert three.text.startswith(f"照着{label}、我的Q版人设图和表情包「晚安」画好了方图，")
    assert rig.awake.state.collection == ()


def test_draw_recovers_latest_successful_local_copy_when_studio_view_fails(awake_at, tmp_path):
    api = OpenAI()
    rig, _ = rig_with(awake_at, tmp_path, api.painter())
    path = "画的/未放入.png"
    record = {"path": path, "prompt": "猫", "groups": [], "refs": [], "size": "1024x1024"}
    for data in (PNG + b"old", PNG + b"latest"):
        saved = images.save(data, "image/png", tmp_path / "images" / "web")
        rig.awake.rec(ev.DRAW, record | saved)
    rig.awake.rec(ev.DRAW, record | {"error": "未画成"})
    out = draw(rig, prompt="接着改", refs=[path])
    assert out.text.startswith(f"照着{path}画好了方图，")
    assert PNG + b"latest" in api.requests[0].read()
