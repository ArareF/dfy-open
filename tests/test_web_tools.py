"""四个上网工具：假回包、假钟；网页操作只用无界面浏览器里的假站点。"""
import asyncio
import base64
from copy import deepcopy
import importlib.util
from io import BytesIO
import json
from pathlib import Path

import pytest
import httpx
from PIL import Image
from playwright.async_api import async_playwright

from dfy import config
from dfy.clock import FakeClock
from dfy.exit.browser import Browser as ExitBrowser
from dfy.exit.remote import Remote
from dfy.exit.video import captions, segment
from dfy.things import Refused
from dfy.hands.work import Call
from dfy.store import Store
from sandbox.runtime import Runtime
from sandbox.tools import install
from sandbox.tools.web import COOLDOWN

SOURCE = Path(__file__).parents[1] / "sandbox/tools"


def load(name):
    spec = importlib.util.spec_from_file_location("web_" + name, SOURCE / name / "current/main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    cls = getattr(module, {"x": "Twitter", "youtube": "YouTube", "bili": "Bili", "browser": "Browser"}[name])
    fixture = json.loads((SOURCE / name / "current/fixture.json").read_text(encoding="utf-8"))
    return cls, fixture


class Replay:
    def __init__(self, screen):
        self.screen, self.calls, self.pages = deepcopy(screen), [], 0

    async def __call__(self, operation, args):
        self.calls.append((operation, args))
        if operation == "open":
            self.pages += 1
            return {"state": "done", "text": "", "page": str(self.pages)}
        if operation in ("close", "release"):
            return {"state": "done", "text": "网页关了。"}
        if operation == "position":
            return {"state": "done", "text": "", "url": self.screen["cursor"], "offset": 720}
        return deepcopy(self.screen)


def rig(name, root):
    cls, fixture = load(name)
    clock, replay = FakeClock(1000), Replay(fixture["screen"])
    return cls(name, root, root / "data", replay, clock.now), replay, clock, fixture


def test_x_search_screen_and_no_automatic_scroll(tmp_path):
    async def scenario():
        tool, replay, _, fixture = rig("x", tmp_path)
        got = await tool.run("search", {"query": "下雪"}, {})
        assert got["state"] == "done" and "青禾　12月28日 09:30" in got["text"]
        assert [op for op, _ in replay.calls] == ["open", "screen"]
        row = replay.screen["packets"][0]["body"]["data"]["entries"][0]
        author = row["core"]["user_results"]["result"]
        author["core"] = author.pop("legacy")
        replay.screen["packets"][0]["body"]["data"]["entries"].append({"__typename": "Tweet"})
        row["legacy"].update(id_str="102", full_text="地上白了一层。")
        replay.screen["text"] = "地上白了一层。"
        next_screen = await tool.run("next", {}, {})
        assert "青禾" in next_screen["text"] and "地上白了一层。" in next_screen["text"]
        assert fixture["expected"] not in next_screen["text"]
        assert replay.calls[-1][0] == "next"
        await tool.run("close", {}, {})
        assert not tool.get("page", "missing")
        tool.db.close()
    asyncio.run(scenario())


def test_x_notifications_survive_restart_and_changed_payload_fails(tmp_path):
    async def scenario():
        tool, replay, clock, _ = rig("x", tmp_path)
        first = await tool.run("news", {}, {})
        assert "窗外开始下雪了。" in first["text"]
        assert replay.calls[-1][0] == "release"
        tool.db.close()
        cls, _ = load("x")
        tool = cls("x", tmp_path, tmp_path / "data", replay, clock.now)
        assert (await tool.run("news", {}, {}))["text"] == first["text"]
        received = [row["id"] for row in json.loads(first["cursor"])["targets"]]
        assert (await tool.run("news", {}, {"received": received}))["text"] == ""
        assert "101" in (await tool.run("notifications", {}, {}))["cursor"]
        del replay.screen["packets"][0]["body"]["data"]["entries"][0]["legacy"]["full_text"]
        got = await tool.run("home", {}, {})
        assert got["state"] == "failed" and got["text"] == "这页的内容没读出来。"
        tool.db.close()
    asyncio.run(scenario())


def test_youtube_cards_and_reply_notice_keep_comment_link(tmp_path):
    async def scenario():
        tool, replay, _, fixture = rig("youtube", tmp_path)
        got = await tool.run("home", {}, {})
        assert "小桥　两小时前\n雪地里的一只猫" == got["text"]
        replay.screen["packets"] = [fixture["notification"], *fixture["screen"]["packets"]]
        notice = await tool.run("news", {}, {})
        assert "小桥回复了我" in notice["text"]
        assert "雪地里的一只猫" not in notice["text"]
        assert "lc=comment1" in notice["cursor"]
        assert "inbox" in [op for op, _ in replay.calls]
        received = [row["id"] for row in json.loads(notice["cursor"])["targets"]]
        assert (await tool.run("news", {}, {"received": received}))["text"] == ""
        tool.db.close()
    asyncio.run(scenario())


def test_bili_search_and_reply_context(tmp_path):
    async def scenario():
        tool, replay, _, fixture = rig("bili", tmp_path)
        got = await tool.run("search", {"query": "雪"}, {})
        assert got["text"] == "阿岚\n小巷里的雪"
        replay.screen["packets"] = [fixture["notification"]]
        notices = await tool.run("news", {}, {})
        assert notices["text"].count("明天一起去吧。") == 1
        assert "回复的是：这里真好看。" in notices["text"] and "reply88" in notices["cursor"]
        received = [row["id"] for row in json.loads(notices["cursor"])["targets"]]
        assert (await tool.run("news", {}, {"received": received}))["text"] == ""
        tool.db.close()
    asyncio.run(scenario())


def test_推特未读私信涨了才说头一回只记数(tmp_path):
    async def scenario():
        tool, replay, clock, _ = rig("x", tmp_path)

        async def news(dm, chat):
            await clock.advance(600)
            replay.screen["packets"] = [{"url": "https://x.com/i/api/graphql/a/ViewerBadgeCounts", "status": 200, "body": {"data": {
                "viewer_v2": {"user_results": {"result": {"__typename": "User", "badge_counts": {
                    "dm_unread_count": dm, "xchat_unread_count": chat}}}}}}}]
            got = json.loads((await tool.run("news", {}, {"received": news.received}))["cursor"])["targets"]
            news.received = [row["id"] for row in got]
            return [(row["who"], row["url"]) for row in got]
        news.received = []

        assert await news(2, 0) == []
        assert await news(2, 1) == [("私信", "https://x.com/messages")]
        assert await news(2, 1) == [] and await news(0, 0) == [] and len(await news(0, 1)) == 1
        tool.db.close()
    asyncio.run(scenario())


def test_B站新私信只报是谁旧的系统的自己发的都不报(tmp_path):
    async def scenario():
        tool, replay, _, _ = rig("bili", tmp_path)
        session = lambda uid, seq, **more: {"talker_id": uid, "unread_count": 1, "system_msg_type": 0,
            "last_msg": {"sender_uid": uid, "msg_seqno": seq, "timestamp": 1798416000, "content": "悄悄话"}} | more
        sessions, opened = [session(7, 1)], []

        async def browse(operation, args):
            if operation == "open":
                opened.append(args["url"])
                return {"state": "done", "text": "", "page": "1"}
            if operation == "release":
                return {"state": "done", "text": ""}
            data = {"items": []}
            if "get_sessions" in opened[-1]:
                data = {"session_list": sessions}
            elif "cards" in opened[-1]:
                data = [{"mid": 7, "name": "阿岚"}, {"mid": 8, "name": "小桥"}]
            return replay.screen | {"packets": [{"url": opened[-1], "status": 200, "body": {"code": 0, "data": data}}]}
        tool.browse = browse
        assert (await tool.run("news", {}, {}))["text"] == "" and not any("cards" in url for url in opened)
        sessions[:] = [session(7, 2), session(8, 1), session(9, 1, system_msg_type=7), session(10, 1, unread_count=0),
                       session(11, 1, last_msg={"sender_uid": 1, "msg_seqno": 1, "timestamp": 1})]
        got = await tool.run("news", {}, {})
        rows = json.loads(got["cursor"])["targets"]
        assert [row["who"] for row in rows] == ["阿岚的私信", "小桥的私信"] and "悄悄话" not in str(got)
        assert opened[-1].endswith("uids=7,8")
        assert (await tool.run("news", {}, {"received": [row["id"] for row in rows]}))["text"] == ""
        tool.db.close()
    asyncio.run(scenario())


def test_rate_limit_waits_on_fake_clock_and_keeps_seen(tmp_path):
    async def scenario():
        tool, replay, clock, fixture = rig("bili", tmp_path)
        replay.screen["packets"][0]["body"] = {"code": -412}
        assert (await tool.run("home", {}, {}))["state"] == "failed"
        count = len(replay.calls)
        assert (await tool.run("home", {}, {}))["text"] == "刚才被网页拦住了，得过一会儿才能看。"
        assert len(replay.calls) == count
        await clock.advance(COOLDOWN)
        replay.screen = deepcopy(fixture["screen"])
        assert (await tool.run("home", {}, {}))["state"] == "done"
        tool.db.close()
    asyncio.run(scenario())


def test_browser_bookmark_subscriptions_and_download(tmp_path):
    async def scenario():
        tool, replay, clock, fixture = rig("browser", tmp_path)
        assert (await tool.run("look", {}, {}))["state"] == "failed" and not replay.calls
        await tool.run("open", {"url": fixture["url"]}, {})
        await tool.run("bookmark", {"name": "雪夜"}, {})
        tool.db.close()
        cls, _ = load("browser")
        tool = cls("browser", tmp_path, tmp_path / "data", replay, clock.now)
        assert fixture["expected"] in (await tool.run("resume", {"name": "雪夜"}, {}))["text"]
        assert replay.calls[-1] == ("resume", {"page": "1", "offset": 720})
        await tool.run("subscribe", {"name": "早报", "url": "https://example.test/news"}, {})
        replay.screen["visible"] = [{"url": "https://example.test/snow", "text": "今天有雪", "image": False}]
        notice = await tool.run("news", {}, {})
        assert notice["text"] == "早报\n今天有雪"
        received = [row["id"] for row in json.loads(notice["cursor"])["targets"]]
        assert (await tool.run("news", {}, {"received": received}))["text"] == ""
        replay.screen["files"] = [{"name": "book.txt", "data": base64.b64encode(b"a story").decode()}]
        got = await tool.run("act", {"steps": "[]", "expect": fixture["expected"]}, {})
        assert (tmp_path / got["files"][0]["path"]).read_text() == "a story"
        assert replay.calls[-1][0] == "batch"
        tool.db.close()
    asyncio.run(scenario())


class Pictures:
    def __init__(self):
        self.saved = []

    def add(self, data):
        out = BytesIO()
        Image.open(BytesIO(data)).save(out, "WEBP")
        self.saved.append(out.getvalue())
        return str(len(self.saved)) + ".webp"


def test_headless_page_captures_response_and_checks_before_send(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WEB_SETTLE_SECONDS", .2)

    async def scenario():
        _, fixture = load("x")
        sent, checked, asks = [], [], {}
        class Gate:
            async def check(self, text):
                checked.append(text)
                if "秘密住址" in text:
                    raise Refused("里面带出了他的私事，没发。")

            async def file(self, name, data):
                checked.append(name)

        async with async_playwright() as playwright:
            chromium = await playwright.chromium.launch(channel="msedge", headless=True, args=["--mute-audio"])
            context = await chromium.new_context()
            async def route(request):
                url = request.request.url
                if "/i/api/" in url:
                    await request.fulfill(json=fixture["screen"]["packets"][0]["body"])
                elif url.endswith("/send"):
                    sent.append(request.request.post_data)
                    await request.fulfill(body="发好了。")
                elif url == "https://x.com/home":
                    await request.fulfill(content_type="text/html; charset=utf-8", body='''<body>窗外开始下雪了。
                    <a data-testid="AppTabBar_Profile_Link" href="/myself" hidden>我</a>
                    <script>setTimeout(()=>document.querySelector('a').hidden=false,2500);</script>
                    <input aria-label="留言"><button hidden onclick="fetch('/send',{method:'POST',body:document.querySelector('input').value}).then(()=>this.textContent='发好了。')">发送</button>
                    <script>document.querySelector('input').oninput=()=>setTimeout(()=>document.querySelector('button').hidden=false,100);</script>
                    <video></video><script>fetch('/i/api/graphql/replay/HomeTimeline');</script></body>''')
                else:
                    await request.abort()
            await context.route("**/*", route)
            browser = ExitBrowser(context, Gate(), Pictures(), asks)
            with pytest.raises(Refused):
                await browser.act("open", {"url": "http://127.0.0.1:9/"})
            opened = await browser.act("open", {"url": "https://x.com/home"})
            page = opened["page"]
            await browser.pages[page].wait_for_function("document.querySelector('video').muted")
            await asyncio.gather(*browser.web.tasks[page])
            screen = await browser.act("screen", {"page": page})
            assert screen["packets"][0]["body"] == fixture["screen"]["packets"][0]["body"]
            with pytest.raises(Refused):
                await browser.act("batch", {"page": page, "steps": [{"operation": "fill", "args": {"label": "留言", "text": "秘密住址"}}], "expect": ""})
            assert not sent
            got = await browser.act("batch", {"page": page, "steps": [
                {"operation": "fill", "args": {"label": "留言", "text": "晚上好。"}},
                {"operation": "click", "args": {"label": "发送"}}], "expect": "发好了。"})
            await browser.pages[page].wait_for_function("document.querySelector('button').textContent==='发好了。'")
            assert sent == ["晚上好。"] and "screen.png" in checked
            assert got["state"] in ("done", "uncertain")
            await browser.act("close", {"page": page})
            assert not browser.web.responses and not browser.pages
            youtube = "https://www.youtube.com/"
            await context.route(youtube, lambda route: route.fulfill(
                content_type="text/html", body="<script>window.ytcfg={get:()=>false}</script>"))
            lost = await browser.act("open", {"url": youtube})
            assert lost["state"] == "question" and "油管" in lost["text"]
            await browser.act("release", {"page": lost["page"]})
            await browser.waiting()
            assert (await browser.act("open", {"url": youtube}))["state"] == "question"
            assert len(browser.pages) == 1 and asks
            await browser.pages[lost["page"]].evaluate("window.ytcfg.get=()=>true")
            await browser.waiting()
            assert not browser.pages and not asks
            await context.route(youtube, lambda route: route.fulfill(
                content_type="text/html", body="<script>window.ytcfg={get:()=>true}</script>"))
            page = (await browser.act("open", {"url": youtube}))["page"]
            await browser.act("screen", {"page": page})  # 头像没出来也不算掉登录
            await browser.act("close", {"page": page})
            assert not asks
            feed = "https://api.bilibili.com/x/msgfeed/reply"
            reply = {"code": -101}
            await context.route(feed, lambda route: route.fulfill(json=reply))
            page = (await browser.act("open", {"url": feed}))["page"]
            with pytest.raises(Refused, match="B 站掉登录"):
                await browser.act("screen", {"page": page})
            await browser.act("release", {"page": page})
            await browser.waiting()
            assert "B 站" in asks and not browser.pages
            reply["code"] = 0
            page = (await browser.act("open", {"url": feed}))["page"]
            await browser.act("screen", {"page": page})
            assert not asks
            await browser.act("release", {"page": page})
            await chromium.close()
    asyncio.run(scenario())


def test_新流403只延后再读一次其他错误不重试(tmp_path, monkeypatch):
    from types import SimpleNamespace
    async def scenario():
        pauses, commands = [], []
        async def sleep(seconds):
            pauses.append(seconds)
        async def cookies(urls):
            return []
        async def command(argv):
            commands.append(argv)
            if len(commands) == 1:
                raise OSError("HTTP error 403 Forbidden")
            path = Path(argv[-1])
            if path.suffix == ".webp":
                Image.new("RGB", (4, 4)).save(path, "WEBP")
        monkeypatch.setattr("dfy.exit.video.asyncio.sleep", sleep)
        page = SimpleNamespace(url="https://www.youtube.com/watch?v=fake", context=SimpleNamespace(cookies=cookies))
        fetch = lambda *_: ([{"url": "https://stream.test", "headers": {}, "live": False, "vcodec": "h264", "acodec": "none"}], [], [])
        assert (await segment(page, Pictures(), {"start": 0, "seconds": 10}, fetch, command))["state"] == "done"
        assert pauses == [3] and commands[0] == commands[1]
        commands.clear()
        async def failed(argv):
            commands.append(argv)
            raise OSError("HTTP error 500")
        assert (await segment(page, Pictures(), {"start": 0, "seconds": 10}, fetch, failed))["state"] == "failed"
        assert len(commands) == 1
    asyncio.run(scenario())


def test_video_segment_subtitle_and_silent_audio_handoff(tmp_path):
    async def scenario():
        pictures, commands = Pictures(), []
        class Page:
            url = "https://www.youtube.com/watch?v=abcdefghijk"
            @property
            def context(self):
                return self
            async def cookies(self, urls):
                return []
        lines = captions("WEBVTT\n\n00:00:10.000 --> 00:00:12.000\n窗外有雪。\n\n00:00:40.000 --> 00:00:42.000\n下一段。")
        streams = [{"url": "https://media.test/video", "headers": {}, "vcodec": "h264", "acodec": "none", "live": False},
                   {"url": "https://media.test/audio", "headers": {}, "vcodec": "none", "acodec": "aac", "live": False}]
        async def command(argv):
            commands.append(argv)
            target = Path(argv[-1])
            if target.suffix == ".webp":
                Image.new("RGB", (48, 27), "white").save(target, "WEBP")
            else:
                target.write_bytes(b"test audio or clip")
        got = await segment(Page(), pictures, {"start": 0, "seconds": 30}, lambda *_: (streams, lines, [(3.0, "来了"), (40.0, "后面的")]), command)
        assert got["text"] == "窗外有雪。\n弹幕：来了" and "audio" not in got and got["position"] == 30
        assert commands[0][commands[0].index("-t") + 1] == "30.0"
        got = await segment(Page(), pictures, {"start": 30, "seconds": 30}, lambda *_: (streams, [], []), command)
        assert "audio" in got and all(c[0] == "ffmpeg" for c in commands)
        tool, replay, clock, _ = rig("youtube", tmp_path)
        async def browse(operation, args):
            assert operation == "video" and args["start"] == 0
            return got | {"images": [base64.b64encode(pictures.saved[-1]).decode()]}
        tool.browse = browse
        delivered = await tool.run("watch", {}, {})
        assert delivered["sounds"][0].endswith(".opus") and delivered["images"][0].endswith(".webp")
        assert (tmp_path / delivered["sounds"][0]).exists()
        assert not Path(commands[-1][-1]).exists()
        tool.db.close()
    asyncio.run(scenario())


def test_all_tools_smoke_in_sandbox_processes(tmp_path):
    async def scenario():
        install(tmp_path)
        runtime = Runtime(tmp_path, FakeClock(1000), {"EXIT_URL": "http://unused", "EXIT_TOKEN": "test"})
        catalog = runtime.catalog()
        assert {"x", "youtube", "bili", "browser", "drawing", "music", "coding", "chess", "street"} == set(catalog)
        await asyncio.gather(*(runtime.command(spec["smoke"], runtime.tool(name), {"usage": spec["actions"]}, 60)
                               for name, spec in catalog.items()))
        runtime.db.close()
    asyncio.run(scenario())


def test_remote_open_focus_and_private_cursor_are_separate(tmp_path):
    async def scenario():
        focused = []
        store = Store(tmp_path / "store.sqlite3")
        async def hear(data):
            raise AssertionError("这里没有声音")
        def handle(request):
            if request.url.path == "/tools":
                return httpx.Response(200, json={})
            assert request.url.path == "/call"
            return httpx.Response(200, json={"state": "done", "text": "小桥：雪地里的一只猫", "images": [],
                "sounds": [], "files": [], "cursor": "仅给手的按钮编号", "focus": {"place": "web:youtube", "label": "油管"}})
        remote = Remote("http://fake", "test", store, FakeClock(1000), Pictures(), object(), hear, httpx.MockTransport(handle))
        remote.opened.append(lambda place, label: focused.append((place, label)))
        got = await remote.call("youtube", "open", Call("open", "看看", "", {}, {}), {"url": "https://www.youtube.com/"})
        assert focused == [("web:youtube", "油管")]
        assert "编号" not in got.text and got.note == "仅给手的按钮编号"
        await remote.http.aclose()
        store.db.close()
    asyncio.run(scenario())


def test_x_reads_full_note_tweet_and_settle_ignores_unrelated_pings(tmp_path, monkeypatch):
    from sandbox.tools.x.current.main import Twitter

    tool = Twitter("x", tmp_path, tmp_path / "data", lambda *_: None)
    rows = tool.parse({"url": "https://x.com/i/api/graphql/x/TweetDetail", "status": 200, "body": {
        "__typename": "Tweet",
        "legacy": {"id_str": "202", "created_at": "Thu Dec 31 04:13:00 +0000 2026", "full_text": "short truncated..."},
        "note_tweet": {"note_tweet_results": {"result": {"text": "full long star party notice without truncation"}}},
        "core": {"user_results": {"result": {"core": {"name": "Star", "screen_name": "star_example"}}}},
    }})
    tool.db.close()
    assert len(rows) == 1 and rows[0]["body"] == "full long star party notice without truncation"

    # 验证抓到目标 API 回包后，即使页面持续有无关埋点请求，settle 也不会硬等满全部轮次。
    monkeypatch.setattr(config, "WEB_SETTLE_SECONDS", .05)
    monkeypatch.setattr(config, "WEB_SETTLE_TRIES", 10)
    from dfy.exit.webpage import WebPage

    async def run_settle():
        wp = WebPage(None)
        wp.responses["p"], wp.tasks["p"], wp.count["p"], wp.api_count["p"] = [], set(), 1, 1
        class DummyPage:
            url = "https://x.com/search?q=star"
        async def noise():
            for _ in range(30):
                wp.count["p"] += 1
                await asyncio.sleep(.02)
        bg = asyncio.create_task(noise())
        t0 = asyncio.get_running_loop().time()
        await wp.settle("p", DummyPage())
        elapsed = asyncio.get_running_loop().time() - t0
        bg.cancel()
        await asyncio.gather(bg, return_exceptions=True)
        assert elapsed < .25  # 1 轮（0.05s）即放行，而不是等满 10 轮（0.5s）
    asyncio.run(run_settle())
