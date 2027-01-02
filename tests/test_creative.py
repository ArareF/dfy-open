"""创作：假接口、假 Codex、假钟；只在本机无界面看成果，不播放声音。"""
import asyncio
import base64
from contextlib import asynccontextmanager
from io import BytesIO
import json
from pathlib import Path
import sys
import tomllib
import wave

from aiohttp import web
import httpx
from PIL import Image
from playwright.async_api import BrowserType

from dfy.clock import FakeClock
from dfy import config
from dfy.exit.creative import Creative
from dfy.exit.gate import Gate
from dfy.hands import Hands, Outcome, Tool
from dfy.hands.privacy import Permission
from dfy.store import Store
from coder.service import Jobs, screenshot
from coder.worker import Worker
from sandbox.runtime import Runtime
from sandbox.tools.coding.current.main import act as code
from sandbox.tools.drawing.current.main import act as draw
from sandbox.tools.music.current.main import act as compose
from sandbox.tools import install
from sandbox.tools.shared import Client


def picture():
    out = BytesIO()
    Image.new("RGB", (16, 12), "green").save(out, "PNG")
    return out.getvalue()


def sound():
    out = BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", ""))
        wav.writeframes(b"\0\0" * 2400)
    return out.getvalue()


def call(id, action, **args):
    return {"id": id, "action": action, "args": {"prompt": "一片叶子", **args},
            "context": {"items": {}, "works": {}}}


class Rig:
    def __init__(self, root, env, request):
        self.root, self.checked = root, []
        (root / "works").mkdir()
        (root / "workspace").mkdir()
        self.clock = FakeClock(1000)
        self.store = Store(root / "store.sqlite3")
        async def private(text):
            self.checked.append(text)
            return Permission(True, "")
        async def file(name, data):
            self.checked.append(data)
            return Permission(True, "")
        self.gate = Gate(private, file, self.store, self.clock, env)
        self.creative = Creative(env, self.clock, httpx.MockTransport(request))
        self.creative.connect(self.gate)
        async def post(path, body):
            if path == "/creative":
                return self.creative.catalog(body)
            return await self.gate.paid(**body)
        self.client = Client(root, post)


def test_原件改图顺延且同一笔不重付(tmp_path):
    async def scenario():
        requests = []
        def request(req):
            requests.append(req)
            if req.url.host == "api.openai.com":
                assert b"image[]" in req.content and b"ref.png" in req.content
                return httpx.Response(429)
            body = json.loads(req.content)
            assert body["contents"][0]["parts"][0]["text"] == "把叶子改蓝"
            assert base64.b64decode(body["contents"][0]["parts"][1]["inline_data"]["data"]) == picture()
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"inlineData": {
                "data": base64.b64encode(picture()).decode(), "mimeType": "image/png"}}]}}],
                "usageMetadata": {"candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 10}],
                                  "candidatesTokenCount": 10, "promptTokenCount": 4}})
        r = Rig(tmp_path, {"OPENAI_API_KEY": "fake", "GEMINI_API_KEY": "fake"}, request)
        (tmp_path / "ref.png").write_bytes(picture())
        job = call("edit", "edit", prompt="把叶子改蓝", source="old")
        job["context"]["works"] = {"old": {"file": "ref.png"}}
        got = await draw(r.client, job)
        again = await draw(r.client, job)
        assert got == again and got["text"] == "画好了。" and len(requests) == 2
        assert got["images"] == [got["files"][0]["path"]]
        assert Image.open(tmp_path / got["images"][0]).format == "WEBP"
        assert picture() in r.checked and len(r.gate.providers) == 3
        assert [c["model"] for c in r.store.calls()] == [config.CREATIVE_IMAGE_MODELS[k]["model"] for k in ("openai", "gemini")]
        assert (await draw(r.client, call("missing", "edit")))["state"] == "question"
        r.store.close()
    asyncio.run(scenario())


def test_画自己照选的那一身(tmp_path):
    async def scenario():
        sent = []
        def request(req):
            sent.append(json.loads(req.content)["contents"][0]["parts"][1:])
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"inlineData": {
                "data": base64.b64encode(picture()).decode(), "mimeType": "image/png"}}]}}],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 10,
                                  "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 10}]}})
        r = Rig(tmp_path, {"GEMINI_API_KEY": "fake"}, request)
        spec = tomllib.loads(Path("sandbox/tools/drawing/current/tool.toml").read_text(encoding="utf-8"))
        outfits = spec["actions"]["draw"]["parameters"]["self"]["enum"]
        assert set(outfits) == set(config.CREATIVE_SELF_REFS)
        for name in outfits:
            assert (await draw(r.client, call(name, "draw", self=name)))["state"] == "done"
            assert [base64.b64decode(p["inline_data"]["data"]) for p in sent[-1]] == [
                (Path("dfy/assets/她") / f"{name}.webp").read_bytes()]
        await draw(r.client, call("叶子", "draw"))
        assert sent[-1] == []
        r.store.close()
    asyncio.run(scenario())


def test_画图不等订阅时绕过排队顺延别家默认仍等(tmp_path):
    async def scenario():
        requests = []

        def request(req):
            requests.append(req)
            if req.url.host == "codex":
                if req.method == "POST":
                    return httpx.Response(200, json={"state": "queued"})
                return httpx.Response(200, json={"state": "done", "media": {
                    "data": base64.b64encode(picture()).decode(), "mime": "image/png"}})
            if req.url.host == "api.openai.com":
                return httpx.Response(429)
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"inlineData": {
                "data": base64.b64encode(picture()).decode(), "mimeType": "image/png"}}]}}],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 10,
                                  "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 10}]}})

        r = Rig(tmp_path, {"CODEX_URL": "http://codex", "CODEX_TOKEN": "fake",
                          "OPENAI_API_KEY": "fake", "GEMINI_API_KEY": "fake"}, request)
        hands = Hands(r.store, r.clock, None, None)
        hands.arrive = r.store.add
        (tmp_path / "ref.png").write_bytes(picture())
        hands.ledger.put("work", {"id": "ref", "file": "ref.png"})
        spec = tomllib.loads(Path("sandbox/tools/drawing/current/tool.toml").read_text(encoding="utf-8"))
        for action in ("draw", "edit"):
            async def run(one, args, action=action):
                job = call(one.id, action, **args)
                job["context"]["works"] = one.works
                got = await draw(r.client, job)
                return Outcome(got["text"], got["state"])
            method = spec["actions"][action]
            hands.register(Tool("drawing__" + action, method["description"], method["parameters"], run,
                                tuple(method["required"]), slow=True, awaited=True, lane="drawing"))
        wanted = {"id": "画图", "want": "画叶子", "text": ""}
        for id, action, args in (("等着", "draw", {}), ("后面", "draw", {}),
                                 ("先画", "draw", {"skip_codex": True}),
                                 ("先改", "edit", {"skip_codex": True, "source": "ref"})):
            await hands._act(wanted, id, "drawing__" + action, {"prompt": "一片叶子", **args})
        for _ in range(50):
            await asyncio.sleep(0)
        assert hands.ledger.get("job", "画图:等着")["state"] == "running"
        assert hands.ledger.get("job", "画图:后面")["state"] == "queued"
        assert hands.ledger.get("job", "画图:先画")["state"] == hands.ledger.get("job", "画图:先改")["state"] == "done"
        assert [req.url.host for req in requests] == ["codex", "api.openai.com", "generativelanguage.googleapis.com",
                                                     "api.openai.com", "generativelanguage.googleapis.com"]
        assert len(json.loads(requests[-1].content)["contents"][0]["parts"]) == 2
        for _ in range(2):
            await r.clock.advance(config.CREATIVE_POLL)
            for _ in range(50):
                await asyncio.sleep(0)
        assert not hands.queue.jobs
        assert len([req for req in requests if req.url.host == "codex" and req.method == "POST"]) == 2
        await hands.queue.close()
        r.store.close()
    asyncio.run(scenario())


def test_画图已收费但无图仍记失败账(tmp_path):
    async def scenario():
        count = 0
        def request(req):
            nonlocal count
            count += 1
            return httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}], "usageMetadata": {
                "promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 5}})
        r = Rig(tmp_path, {"GEMINI_API_KEY": "fake"}, request)
        args = {"prompt": "叶子", "refs": [], "ratio": "1:1"}
        provider = r.creative.names["draw"][0]
        first = await r.gate.paid("charged", provider, args)
        assert first["data"]["state"] == "failed"
        assert await r.gate.paid("charged", provider, args) == first and count == 1
        bill = json.loads(r.store.db.execute("SELECT raw FROM calls").fetchone()[0])
        assert bill["cost"] > 0 and bill["ok"] is False
        assert bill["model"] == config.CREATIVE_IMAGE_MODELS["gemini"]["model"]
        r.store.close()
    asyncio.run(scenario())


def test_歌词走作曲纯音乐音效走订阅并归档opus(tmp_path):
    async def scenario():
        requests = []
        def request(req):
            body = json.loads(req.content)
            requests.append(body)
            if req.url.host == "coder":
                assert body["mode"] == "sound"
                return httpx.Response(200, json={"state": "done", "media": {
                    "mime": "audio/wav", "data": base64.b64encode(sound()).decode()}})
            assert body["model"] == "lyria-4" and "树叶轻轻摇" in body["input"]
            return httpx.Response(200, json={"steps": [{"content": [{"type": "audio", "data": base64.b64encode(sound()).decode()}]}]})
        r = Rig(tmp_path, {"CODEX_TOKEN": "fake", "CODEX_URL": "http://coder", "GEMINI_API_KEY": "fake"}, request)
        for action, args in (("compose", {"lyrics": "树叶轻轻摇"}), ("compose", {}), ("sound", {})):
            got = await compose(r.client, call(str(len(requests)), action, **args))
            path = tmp_path / got["files"][0]["path"]
            assert got["state"] == "done" and path.suffix == ".opus" and path.read_bytes().startswith(b"OggS")
            assert got["sounds"] == []  # files 会借耳朵，不能再听第二遍。
        assert len(requests) == 3 and requests[1]["args"]["instrumental"] and not requests[2]["args"]["instrumental"]
        r.store.close()
    asyncio.run(scenario())


def test_动图按假钟等结果且不生成音轨(tmp_path):
    async def scenario():
        count = 0
        def request(req):
            nonlocal count
            if "/images/" in req.url.path:
                body = json.loads(req.content)
                assert len(body["images"]) == 2 and body["aspect_ratio"] == "1:1"
                return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(picture()).decode()}],
                                               "usage": {"cost_in_usd_ticks": 100}})
            if req.method == "POST":
                body = json.loads(req.content)
                assert body["duration"] == 4 and body["generate_audio"] is False
                return httpx.Response(200, json={"request_id": "clip"})
            if req.url.host == "files":
                return httpx.Response(200, content=b"\x00\x00\x00\x20ftypisom")
            count += 1
            return httpx.Response(200, json={"status": "pending"} if count == 1 else {
                "status": "done", "video": {"url": "https://files/clip"}, "usage": {"cost_in_usd_ticks": 100}})
        r = Rig(tmp_path, {"XAI_API_KEY": "fake"}, request)
        (tmp_path / "ref.png").write_bytes(picture())
        job = call("moving", "animate", source="ref")
        job["context"]["items"] = {"ref": {"images": ["ref.png"]}}
        task = asyncio.create_task(draw(r.client, job))
        while not task.done():
            await r.clock.advance(3)
        got = await task
        assert got["text"] == "动起来了。" and got["files"][0]["path"].endswith(".mp4") and count == 2
        job["id"], job["action"] = "drawing", "draw"
        job["context"]["items"]["ref"]["images"] *= 2
        assert (await draw(r.client, job))["state"] == "done"
        r.store.close()
    asyncio.run(scenario())


@asynccontextmanager
async def page():
    app = web.Application()
    async def html(request):
        return web.Response(text="<html><body><h1>小叶子</h1><button>开始</button></body></html>", content_type="text/html")
    app.router.add_get("/sites/demo/index.html", html)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    try:
        yield f"http://127.0.0.1:{runner.addresses[0][1]}"
    finally:
        await runner.cleanup()


def test_假codex提问续作验证截图再换工具(tmp_path, monkeypatch):
    async def scenario():
        launched, posts = [], []
        replies = [{"state": "question", "text": "叶子想用什么颜色？", "files": [], "preview": "", "check": []},
                   {"state": "done", "text": "做好了，打开玩玩看。", "files": [{"path": "works/demo.zip", "description": "叶子小游戏"}],
                    "preview": "sites/demo/index.html", "check": ["python", "check.py"]}]
        async def spawn(*argv, **kwargs):
            launched.append(argv)
            assert "shell_tool" in argv and "unified_exec" in argv and "--ignore-user-config" in argv
            assert "SANDBOX_TOKEN" not in kwargs["env"] and kwargs["env"]["CODEX_HOME"].endswith("login")
            reply = replies.pop(0)
            events = [{"type": "thread.started", "thread_id": "thread-one"},
                      {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(reply)}},
                      {"type": "turn.completed", "usage": {}}]
            script = "import sys; sys.stdin.read(); print(" + repr("\n".join(map(json.dumps, events))) + ")"
            return await asyncio.create_subprocess_exec(sys.executable, "-c", script, **kwargs)
        env = {"SANDBOX_URL": "http://sandbox", "SANDBOX_TOKEN": "private", "EXIT_URL": "http://exit", "EXIT_TOKEN": "narrow", "CODEX_PROXY": "http://gate"}
        worker = Worker(tmp_path / "coder", env, spawn)
        async def post(path, body):
            posts.append((path, body))
            return {"state": "done", "text": "工具换好了。"}
        launch = BrowserType.launch
        async def edge(self, **kwargs):
            assert kwargs["headless"] and "--mute-audio" in kwargs["args"]
            return await launch(self, channel="msedge", **kwargs)
        monkeypatch.setattr(BrowserType, "launch", edge)
        async with page() as url:
            async def shot(path):
                return await screenshot(url + "/" + path)
            jobs = Jobs(tmp_path / "queue", FakeClock(1000), worker.run, post, shot)
            (tmp_path / "workspace").mkdir()
            (tmp_path / "raw").mkdir()
            async def tool_post(path, body):
                if path == "/creative":
                    return {"providers": {"code": ["codex_code"]}}
                jobs.start({"id": body["id"], "mode": "code", "args": body["params"]})
                await jobs.tasks[body["id"]]
                return {"state": "done", "data": jobs.get(body["id"])}
            client = Client(tmp_path, tool_post)
            first = await code(client, call("request:one", "make", prompt="做个叶子游戏", tool="leaves"))
            assert first["state"] == "question" and first["text"] == "叶子想用什么颜色？"
            project = json.loads(first["cursor"])["project"]
            got = await code(client, call("request:two", "make", prompt="用绿色", project=project))
            assert got["state"] == "done" and "resume" in launched[1] and "thread-one" in launched[1]
            assert Image.open(tmp_path / got["images"][0]).size == (1280, 800)
            assert posts[-1] == ("/tools/install", {"name": "leaves"})
            await jobs.close()
    asyncio.run(scenario())


def test_订阅排队取消和重启接着会话(tmp_path):
    async def scenario():
        clock, started = FakeClock(1000), []
        async def run(job, remember):
            started.append(job["id"])
            remember("saved-thread")
            await clock.sleep(100)
            return {"state": "question", "text": "想做成什么颜色？", "thread": "saved-thread"}
        async def post(path, body):
            return {}
        jobs = Jobs(tmp_path, clock, run, post, post)
        args = {"prompt": "做叶子", "project": "demo", "thread": "", "tool": "", "refs": []}
        one = {"id": "one", "mode": "code", "args": args}
        jobs.start(one)
        jobs.start({"id": "two", "mode": "image", "args": {"refs": []}})
        await asyncio.sleep(0)
        assert started == ["one"] and jobs.start(one)["state"] == "running"
        assert (await jobs.stop("two"))["state"] == "failed" and started == ["one"]
        jobs.start({"id": "immediate", "mode": "sound", "args": {"refs": []}})
        assert (await jobs.stop("immediate"))["state"] == "failed"
        await jobs.close()
        restored = Jobs(tmp_path, clock, run, post, post)
        restored.restore()
        await asyncio.sleep(0)
        assert restored.get("one")["thread"] == "saved-thread"
        await restored.stop("one")
        assert restored.get("one")["text"] == "停下了，做好的部分还在。"
        await restored.close()
    asyncio.run(scenario())


def test_工具打包试用和取消钩子(tmp_path):
    async def scenario():
        install(tmp_path)
        box = Runtime(tmp_path, FakeClock(1000), {"EXIT_URL": "http://unused", "EXIT_TOKEN": "narrow"})
        for name in ("drawing", "music", "coding"):
            await box.draft(name)
            assert (await box.install(name))["text"] == "工具换好了。"
            assert box.tool(name, "previous").exists()
        entered = asyncio.Event()
        hooks = []
        async def command(argv, cwd, payload, seconds):
            if payload["action"] == "cancel":
                hooks.append(payload["id"])
                return b'{}'
            entered.set()
            await asyncio.Event().wait()
        box.command = command
        task = asyncio.create_task(box.call("coding", "make", "long", {"prompt": "做一片叶子"}, {}))
        await entered.wait()
        assert (await box.cancel("long", "coding"))["state"] == "failed"
        assert hooks == ["long"] and task.cancelled()
        box.save("restart", {"state": "uncertain", "text": "断了。"})
        async def recovered(*args):
            return json.dumps({"state": "question", "text": "想用什么颜色？"}).encode()
        box.command = recovered
        assert (await box.call("coding", "make", "restart", {"prompt": "接着做"}, {}))["state"] == "question"
        box.db.close()
    asyncio.run(scenario())
