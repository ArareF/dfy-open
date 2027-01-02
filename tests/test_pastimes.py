"""走街、下棋、作品：只测规则和留着能接上，用假的钟，不出网。"""
import asyncio
import base64
import importlib.util
from io import BytesIO
import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
from PIL import Image
import pytest
from aiohttp.test_utils import TestClient, TestServer
from playwright.async_api import async_playwright
from yarl import URL

from dfy import config
from dfy.clock import FakeClock
from dfy.exit.browser import Browser
from dfy.exit.preview import Preview
from dfy.exit.remote import Remote
from dfy.hands.work import Ledger, Outcome, Work
from dfy.pastimes import Pastimes
from dfy.seeing import Seeing
from dfy.store import Store
from sandbox.runtime import Runtime
from sandbox.service import application

MONTH = 30 * 86400
TOOLS = Path(__file__).parents[1] / "sandbox/tools"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def chess(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(TOOLS / "chess/current"))
    module = load("chess_tool", TOOLS / "chess/current/main.py")
    game = module.Chess(tmp_path, FakeClock(1000).now)
    yield game
    game.db.close()


def start(chess, id="game", kind="gomoku", mode="一起"):
    return json.loads(chess.call(id, "new", {"kind": kind, "name": "窗边的一盘", "mode": mode, "color": "黑"})["cursor"])


def move(chess, game, row, column, actor="我"):
    return json.loads(chess.call(f"{game['id']}:{game['revision']}", "move", {
        "game": game["id"], "row": row, "column": column, "revision": game["revision"], "actor": actor})["cursor"])


def test_五子棋四个方向都能连成五子(chess):
    rule = chess.rules["gomoku"]
    for dr, dc in ((1, 0), (0, 1), (1, 1), (1, -1)):
        board = rule.start()
        for n in range(5):
            turn, winner, _ = rule.play(board, 1, 7 + n * dr, 7 + n * dc)
            assert (turn, winner) == ((0, 1) if n == 4 else (2, 0))


def test_轮次占位旧棋盘和结束后的落子由程序管(chess):
    game = start(chess)
    game = move(chess, game, 1, 1)
    for row, column, actor, revision in ((2, 1, "我", 1), (1, 1, "他", 1), (2, 1, "他", 0)):
        with pytest.raises(ValueError):
            chess.call("bad", "move", {"game": game["id"], "row": row, "column": column, "actor": actor, "revision": revision})
    assert chess.get(game["id"])["revision"] == 1
    for column in range(2, 6):
        game = move(chess, game, 3, column, "他")
        game = move(chess, game, 1, column)
    assert game["winner"] == 1 and game["turn"] == 0
    with pytest.raises(ValueError, match="下完"):
        move(chess, game, 4, 4, "他")


def test_黑白棋开局可下处和八向翻子(chess):
    rule = chess.rules["reversi"]
    assert set(rule.legal(rule.start(), 1)) == {(2, 3), (3, 2), (4, 5), (5, 4)}
    board = [[0] * rule.SIZE for _ in range(rule.SIZE)]
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr or dc:
                board[3 + dr][3 + dc], board[3 + 2 * dr][3 + 2 * dc] = 2, 1
    assert len(rule.flipped(board, 1, 3, 3)) == 8
    rule.play(board, 1, 3, 3)
    assert all(piece != 2 for row in board for piece in row)
    game = start(chess, kind="reversi")
    with pytest.raises(ValueError, match="不能落子"):
        move(chess, game, 1, 1)


def test_黑白棋无棋可下自动让过双方停下数子(chess):
    rule = chess.rules["reversi"]
    board = [[1] * rule.SIZE for _ in range(rule.SIZE)]
    board[-1] = [0, 2, 1, 0, 2, 1, 1, 1]
    turn, winner, note = rule.play(board, 1, 7, 0)
    assert turn == 1 and not winner and "没地方下" in note
    assert rule.play(board, 1, 7, 3)[:2] == (0, 1)
    board = [[1] * rule.SIZE for _ in range(4)] + [[2] * rule.SIZE for _ in range(4)]
    board[0][0], board[0][1] = 0, 2
    assert rule.play(board, 1, 0, 0) == (0, 0, "和棋了。")


def test_隔很久重开棋局接着下同一步重传不多落(chess):
    game = start(chess)
    game = move(chess, game, 8, 8)
    chess.db.close()
    clock = FakeClock(1000)
    asyncio.run(clock.advance(MONTH))
    resumed = type(chess)(chess.root, clock.now)
    args = {"game": game["id"], "row": 8, "column": 9, "revision": 1, "actor": "他"}
    first = resumed.call("his", "move", args)
    repeat = resumed.call("his", "move", args)
    assert first["cursor"] == repeat["cursor"]
    assert "第8行第8列" in first["text"] and "第8行第9列" in first["text"]
    assert resumed.get(game["id"])["revision"] == 2
    assert (resumed.root / first["images"][0]).read_bytes()[8:12] == b"WEBP"
    image = Image.open(resumed.root / first["images"][0])
    from board import MARGIN, PIXELS
    step = (PIXELS - 2 * MARGIN) / 15
    cross = round(MARGIN + 2.5 * step)
    inside = round(cross + step / 4)
    assert image.getpixel((cross, cross))[1] < image.getpixel((inside, inside))[1] - 30
    assert image.getpixel((MARGIN, cross))[1] > image.getpixel((cross, cross))[1] + 30
    page = json.loads((resumed.root / f"data/chess/{game['id']}.json").read_text(encoding="utf-8"))
    assert page["revision"] == 2 and page["text"] == first["text"]
    resumed.db.close()


def test_自己下两边和不同棋局各自留着(chess):
    first = start(chess, "first", mode="自己")
    first = move(chess, first, 8, 8)
    first = move(chess, first, 8, 9)
    second = start(chess, "second", kind="reversi")
    assert first["board"][7][8] == 2 and second["revision"] == 0
    assert chess.get(first["id"])["board"] == first["board"]
    assert len(json.loads(chess.call("list", "list", {})["cursor"])["games"]) == 2


def test_两张单子按棋种棋局和作品数量缓存(chess, tmp_path):
    async def scenario():
        store, clock = Store(tmp_path / "main.sqlite3"), FakeClock(1000)
        ledger, files = Ledger(store), tmp_path / "files"
        (files / "作品").mkdir(parents=True)
        for id, suffix in (("画", "webp"), ("声音", "opus")):
            (files / f"作品/{id}.{suffix}").write_bytes(b"sample")
            ledger.put("work", {"id": id, "file": f"作品/{id}.{suffix}", "at": 1, "description": id})
        old = start(chess, "old")
        start(chess, "alone", mode="自己")
        ended = start(chess, "ended")
        ended["turn"] = 0
        with chess.db:
            chess.save(ended)
        new = start(chess, "new", kind="reversi")
        move(chess, old, 8, 8)  # 旧棋刚落子，也排在新开的后面
        chess.rules["added"] = SimpleNamespace(NAME="新棋种")
        calls, pushes = [], []

        async def invoke(name, action, call, args):
            calls.append((name, action))
            return Outcome("", note=chess.call(call.id, action, args)["cursor"]) if name == "chess" else Outcome("")

        async def file(path):
            return b'[{"trip":"a"},{"trip":"a"},{"trip":"b"}]'

        async def sites():
            return [{"name": "a"}, {"name": "b"}]

        async def changed():
            pushes.append(play.links())

        play = Pastimes(invoke, file, store, clock, None, changed, "林舟", "https://play", "token", "", ledger, files, sites, None, "")
        assert play.links() == {"fun": [], "works": []}
        await play.refresh("chess", "walks", "sites")
        rows = play.links()
        assert [r["title"] for r in rows["fun"][:3]] == ["五子棋", "黑白棋", "新棋种"]
        assert rows["fun"][0] == {"title": "五子棋", "detail": "开一盘", "url": "https://play/chess/new/gomoku#token"}
        assert [r["url"].split("/")[-1].split("#")[0] for r in rows["fun"][3:]] == [new["id"], old["id"]]
        assert [r["detail"] for r in rows["fun"][3:]] == ["黑白棋，轮到她", "五子棋，轮到你"]
        assert [(r["title"], r["detail"]) for r in rows["works"]] == [("画", "1"), ("声音", "1"), ("网页", "2"), ("走过的街", "2")]
        before = len(calls)
        for _ in range(5):
            assert play.links() is rows
        assert len(calls) == before
        await play.refresh("chess", "walks", "sites")
        assert len(pushes) == 1

        async def offline(*args):
            raise httpx.ConnectError("没连上")

        play.invoke, play.sites = offline, offline
        await play.refresh("chess", "walks", "sites")
        assert play.links() == rows and len(pushes) == 1
        ledger.put("work", {"id": "第二张", "file": "作品/画.webp", "at": 2, "description": "第二张"})
        await play.finished({}, Outcome("画好了", works=(Work("作品/画.webp", "第二张"),)))
        assert play.links()["works"][0]["detail"] == "2"
        play.invoke = invoke
        async def no_sites():
            return []
        play.sites = no_sites
        await play.refresh("sites")
        assert "网页" not in [r["title"] for r in play.links()["works"]]
        store.db.close()
    asyncio.run(scenario())


def test_他开一盘她收到通知重复请求和刷新不重开(chess, tmp_path):
    async def scenario():
        clock, store = FakeClock(1000), Store(tmp_path / "main.sqlite3")
        files = tmp_path / "files"
        files.mkdir()
        seeing = Seeing(store, clock, None, files, lambda: .5)
        seeing.store_arrival, seeing.poke = store.add, lambda: None

        async def changed():
            pass

        async def file(path):
            return (tmp_path / path).read_bytes()

        async def invoke(name, action, call, args):
            got = chess.call(call.id, action, args)
            outcome = Outcome(got["text"], images=tuple(got.get("images", [])), note=got["cursor"])
            await play.completed(name, action, args, outcome)
            return outcome

        play = Pastimes(invoke, file, store, clock, seeing, changed, "林舟", "https://play", "token", "", Ledger(store), files, None, None, "")
        play.connect(SimpleNamespace(arrive=seeing.arrive))
        async with TestClient(TestServer(play.application())) as client:
            headers, payload = {"Authorization": "Bearer token"}, {"id": "a" * 32}
            for _ in range(2):
                response = await client.post("/api/chess/new/gomoku", headers=headers, json=payload)
                assert response.status == 200
                url = (await response.json())["url"]
            game = chess.get(url.rsplit("/", 1)[1])
            assert game["mine"] == 2 and game["turn"] == 1 and game["paired"] and game["actor"] == "他"
            assert "1970-01-01" in game["name"] and play.game == game["id"]
            assert store.get("chess_current", "") == game["id"]
            pending = store.pending()
            assert len(pending) == 1 and "他摆了一盘五子棋，在等我" in pending[0].text
            assert pending[0].place.id == "chess:" + game["id"] and pending[0].who == "林舟" and not pending[0].directed
            for _ in range(2):
                assert (await client.get("/api" + url, headers=headers)).status == 200
            assert chess.db.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 1
            response = await client.post("/api" + url, headers=headers, json={"id": "ab12", "row": 8, "column": 8, "revision": 0})
            assert response.status == 200 and chess.get(game["id"])["board"][7][7] == 1
            assert len(store.pending()) == 2 and play.links()["fun"][-1]["detail"] == "五子棋，轮到她"
            await client.post("/api/chess/new/gomoku", headers=headers, json=payload)
            board = await (await client.get("/api" + url, headers=headers)).json()
            assert board["revision"] == 1 and board["board"][7][7] == 1 and len(store.pending()) == 2
        store.db.close()
    asyncio.run(scenario())


def test_坐标分桶归类旧站也生成国家都道府县(tmp_path):
    module = load("walk_archive_places", TOOLS / "street/current/archive.py")
    archive = module.Archive(tmp_path)
    points = [(35.68, 139.77, "JP", "東京都"), (34.69, 135.50, "JP", "大阪府"), (34.35, 134.05, "JP", "香川県"),
              (21.03, 105.85, "VN", ""), (25.03, 121.56, "TW", ""), (37.57, 126.98, "KR", ""),
              (22.32, 114.17, "HK", ""), (50.08, 14.44, "CZ", ""), (38.72, -9.14, "PT", "")]
    with archive.db:
        archive.db.executemany("INSERT INTO visits VALUES (?, 'old', 0, '街', ?, ?, '', '', 0, '')",
                              [(str(i), lat, lon) for i, (lat, lon, _, _) in enumerate(points)])
    archive.publish()
    rows = json.loads((archive.folder / "walks.json").read_text(encoding="utf-8"))
    assert [(r["country"], r["prefecture"]) for r in rows] == [(country, prefecture) for _, _, country, prefecture in points]
    table = tmp_path / "places.tsv"
    table.write_text("0\t0.9\tJP\t東京都\n0\t1.01\tKR\t\n80\t179.9\tJP\t北海道\n80\t-170\tUS\t\n", encoding="utf-8")
    places = module.Places(table)
    assert places.nearest(0, .999)["country"] == "KR"  # 邻桶比同桶近
    assert places.nearest(80, -179.99)["country"] == "JP"  # 跨日期变更线
    archive.db.close()


def test_走过的路和字一直留收藏保留旧图清掉(tmp_path):
    Archive = load("walk_archive", TOOLS / "street/current/archive.py").Archive
    clock = FakeClock(1000)
    archive = Archive(tmp_path, clock.now)
    output = BytesIO()
    Image.new("RGB", (20, 20), "green").save(output, "WEBP")
    state = {"visit": "", "trip": "trip", "route": ["前进", "左转"], "step": 1}
    one = json.loads(archive.record(state, "雪见路", 35, 135, "街景网址", output.getvalue())["cursor"])["visit"]
    archive.edit(one, "note", "风很轻。")
    two = json.loads(archive.record(state, "小春街", 35.001, 135, "街景网址", output.getvalue())["cursor"])["visit"]
    archive.edit(two, "kept", 1)
    archive.db.close()
    asyncio.run(clock.advance(MONTH))
    archive = Archive(tmp_path, clock.now)
    archive.clean()
    assert archive.state()["step"] == 1 and archive.state()["route"] == ["前进", "左转"]
    assert archive.show(one)["images"] == [] and "风很轻" in archive.show(one)["text"]
    assert not archive.show(one)["images"]
    assert (tmp_path / archive.show(two)["images"][0]).exists()
    assert len(json.loads((archive.folder / "walks.json").read_text(encoding="utf-8"))) == 2
    assert len(list((archive.folder / "images").iterdir())) == 1
    assert "雪见路" in archive.history("雪见")["text"]
    with archive.db:
        archive.db.executemany("INSERT INTO visits VALUES (?, 'later', ?, '小春街', 35, 135, '', '', 0, '')",
                              [(f"later-{i}", clock.now() + i) for i in range(60)])
    recent = json.loads(archive.history("")["cursor"])
    assert len(recent) == 50 and recent[0]["id"] == "later-59" and recent[-1]["id"] == "later-10"
    assert json.loads(archive.history("雪见")["cursor"])[0]["id"] == one
    archive.db.close()


SCENE = """<!doctype html><meta charset="utf-8"><title>小路 - Google マップ</title>
<div id="view" tabindex="0"><canvas width="600" height="400"></canvas></div><script>
const c=document.querySelector('canvas').getContext('2d'),g=c.createLinearGradient(0,0,600,0);
g.addColorStop(0,'black');g.addColorStop(1,'white');c.fillStyle=g;c.fillRect(0,0,600,400);
fetch('/maps/photometa/v1?pano='+location.href.match(/!1s([^!]+)/)[1]);let down=0;
view.onkeydown=e=>{if(!e.repeat)down=e.timeStamp};
view.onkeyup=e=>{if(e.timeStamp-down>400)history.replaceState(null,'',location.href.replace(/,([\\d.]+)h,/,
  (_,h)=>`,${(+h+(e.key==='ArrowRight'?40:320))%360}h,`))};</script>"""


def test_走街顺着弯走没路当场说单张照片走不了(tmp_path, monkeypatch):
    # 一个弯：脸朝西南，路拐去东南
    spots = {"before": (34.6974655, 134.7657387, {"past": 22.03, "bend": 138.28}),
             "bend": (34.6973827, 134.7658434, {"before": 318.28, "after": 111.65}),
             "after": (34.6973500, 134.7659460, {"bend": 291.65}),
             "past": (34.6975652, 134.7657897, {"before": 202.03}),
             "photo": (34.6955219, 134.7590204, {"before": None})}
    monkeypatch.syspath_prepend(str(TOOLS / "street/current"))
    monkeypatch.setattr(config, "WEB_SETTLE_SECONDS", .05)
    module = load("street_tool", TOOLS / "street/current/main.py")

    def url(pano, heading):
        return f"https://www.google.com/maps/@{spots[pano][0]},{spots[pano][1]},3a,75y,{heading}h,90t/data=!3m4!1e1!3m2!1s{pano}!2e0"

    async def scenario():
        async with async_playwright() as playwright:
            chromium = await playwright.chromium.launch(channel="msedge", headless=True, args=["--mute-audio"])
            context = await chromium.new_context()

            async def route(request):
                address = URL(request.request.url)
                if address.path != "/maps/photometa/v1":
                    return await request.fulfill(content_type="text/html", body=SCENE)
                pano = address.query["pano"]
                names = [pano, *spots[pano][2]]
                places = [[[2, n], None, [[None, None, *spots[n][:2]]]] for n in names]
                links = [[i, [None, None, None, angle]] if angle else [i]
                         for i, angle in enumerate(spots[pano][2].values(), 1)]
                body = [None, [[None, [2, pano], None, None, None, [[None, None, None, [places], None, None, links]]]]]
                await request.fulfill(content_type="application/json", body=")]}'\n" + json.dumps(body))
            await context.route("**/*", route)
            browser = Browser(context, None, SimpleNamespace(add=lambda data: base64.b64encode(data).decode()), {})
            archive = module.Archive(tmp_path, FakeClock(1000).now)
            street = module.Street(archive, browser.act)

            def standing():
                seen = archive.visit(archive.state()["visit"])["url"]
                return module.PANO.search(seen)[1], street.heading(seen)
            await street.call("open", {"url": url("before", 211.58)})
            await street.call("move", {"direction": "前进"})
            assert standing() == ("bend", 138.28)
            await street.call("move", {"direction": "前进"})
            assert standing() == ("after", 111.65)
            with pytest.raises(ValueError, match="^前面没路了，身后还能走。$"):
                await street.call("move", {"direction": "前进"})
            await street.call("move", {"direction": "后退"})
            assert standing() == ("bend", 111.65)
            await street.call("open", {"url": url("bend", 211.58)})
            with pytest.raises(ValueError, match="^前面没路了，左边和右边还能走。$"):
                await street.call("move", {"direction": "前进"})
            assert standing() == ("bend", 211.58)
            await street.call("move", {"direction": "左转"})
            await street.call("move", {"direction": "前进"})
            assert standing() == ("after", 111.65)
            await street.call("open", {"url": url("photo", 0)})
            with pytest.raises(ValueError, match="^这里就一张照片，走不了。$"):
                await street.call("move", {"direction": "前进"})
            assert not browser.pages
            archive.db.close()
            await chromium.close()
    asyncio.run(scenario())


def test_作品凭令牌按编号取只给作品目录的图和声音(tmp_path):
    async def scenario():
        store = Store(tmp_path / "main.sqlite3")
        ledger = Ledger(store)
        files = tmp_path / "files"
        (files / "作品").mkdir(parents=True)
        output = BytesIO()
        Image.new("RGB", (20, 30), "white").save(output, "WEBP")
        entries = [("picture", "作品/画.webp", output.getvalue()), ("sound", "作品/声音.opus", b"OpusHead"),
                   ("outside", "../outside.webp", b"private"), ("other", "别的图.webp", b"private"),
                   ("text", "作品/字.txt", b"private")]
        for at, (id, file, content) in enumerate(entries):
            (files / file).write_bytes(content)
            ledger.put("work", {"id": id, "file": file, "description": "第一行\n第二行 <b>原样</b>",
                                "wanted": "做作品", "at": at, "complete": True})
        pastimes = Pastimes(None, None, store, FakeClock(1000), None, None, "小林", "", "player", "127.0.0.1", ledger, files,
                            None, None, "")
        async with TestClient(TestServer(pastimes.application())) as client:
            for path in ("/api/works", "/api/works/picture", "/api/works/sound"):
                assert (await client.get(path)).status == 401
            headers = {"Authorization": "Bearer player"}
            response = await client.get("/api/works", headers=headers)
            rows = await response.json()
            assert [row["id"] for row in rows] == ["sound", "picture"]
            assert rows[1]["description"] == "第一行\n第二行 <b>原样</b>" and "file" not in rows[1]
            for id, _, content in entries[:2]:
                response = await client.get("/api/works/" + id, headers=headers)
                assert response.status == 200 and await response.read() == content
            for id in ("outside", "other", "text", "missing", "作品%2F画.webp"):
                assert (await client.get("/api/works/" + id, headers=headers)).status == 404
        store.db.close()
    asyncio.run(scenario())


def test_她打开走街旧地址看照片再从作品集回来(tmp_path, monkeypatch):
    async def scenario():
        store = Store(tmp_path / "main.sqlite3")
        picture = BytesIO()
        Image.new("RGB", (40, 30), "green").save(picture, "WEBP")
        visit = dict(id="v", trip="a", at=1000, street="雪见路", image="images/aa.webp",
                     lat=35, lon=135, note="小巷", country="JP", prefecture="京都", kept=True)

        async def file(path):
            return {"tools/street/current/page.html": (TOOLS / "street/current/page.html").read_bytes(),
                    "data/street/walks.json": json.dumps([visit]).encode(),
                    "data/street/images/aa.webp": picture.getvalue()}[path]

        async def invoke(*args):
            assert args[:2] == ("street", "clean")
            await asyncio.sleep(.25)  # 超过网页判定安静的间隔，模拟足迹还没准备好
            return Outcome("")

        async def sites():
            return []

        env = dict(PLAY_URL="https://play.test", SITES_URL="https://sites.test", PLAY_TOKEN="only-for-client")
        play = Pastimes(invoke, file, store, FakeClock(1000), None, None, "小林", env["PLAY_URL"], env["PLAY_TOKEN"],
                        "127.0.0.1", Ledger(store), tmp_path, sites, None, env["SITES_URL"])
        async with TestServer(play.application()) as server, async_playwright() as pw:
            monkeypatch.setattr(config, "PLAY_PORT", server.port)
            monkeypatch.setattr(config, "WEB_SETTLE_SECONDS", .15)
            chrome = await pw.chromium.launch(channel="msedge", headless=True)
            browser = Browser(await chrome.new_context(), None, SimpleNamespace(add=len), {}, preview=Preview(env))
            opened = await browser.act("open", {"url": env["SITES_URL"] + "/walks/"})
            assert "1 趟" in opened["text"]
            args = {"page": opened["page"]}
            page = browser.pages[opened["page"]]
            screen = await browser.act("screen", args)
            assert "雪见路" in screen["text"] and screen["cursor"] == "https://play.test/walk"
            control = next(c["id"] for c in screen["controls"] if "雪见路" in c["text"])
            await browser.act("click", args | {"control": control})
            await page.wait_for_function("document.querySelector('#photo').naturalWidth === 40", timeout=3000)
            assert await page.evaluate("fetch('/api/chess/new/go',{method:'POST'}).then(r=>r.status)") == 403
            assert await page.evaluate("fetch('/api/chess/abc').then(r=>r.status)") == 404
            assert "作品集" in (await browser.act("navigate", args | {"url": "作品集"}))["text"]
            for url in ("走过的街", "https://play.test/walk?trip=a#only-for-client"):
                got = await browser.act("navigate", args | {"url": url})
                assert "雪见路" in got["text"] and env["PLAY_TOKEN"] not in str(got)
            assert not await page.evaluate("sessionStorage.getItem('play-token')")
            await browser.act("close", args)
            await chrome.close()
        store.db.close()
    asyncio.run(scenario())


def test_网页列出免令牌打开拖进度不越界并保留旧入口(tmp_path):
    async def scenario():
        clock, store = FakeClock(1000), Store(tmp_path / "main.sqlite3")
        box = Runtime(tmp_path / "sandbox", clock, {})
        root = box.root / "sites"
        for at, name in enumerate(("新网页", "fallback", "empty")):
            folder = root / name
            folder.mkdir()
            (folder / "index.html").write_text('<title>标题 &amp; 名字</title><meta name="description" content="一句话">'
                                               + ('<meta property="og:image" content="images/cover.webp">' if at == 0 else "")
                                               + " " * 65536 + '<meta name="description" content="读得太远">', encoding="utf-8")
            os.utime(folder / "index.html", (3000 - at, 3000 - at))
        (root / "unfinished").mkdir()
        (root / "fallback/images").mkdir()
        (root / "fallback/images/first.png").write_bytes(b"image")
        (root / "新网页/images").mkdir()
        (root / "新网页/images/cover.webp").write_bytes(b"cover")
        sound = b"0123456789" * 1000
        (root / "新网页/sound.opus").write_bytes(sound)
        (box.root / "private.txt").write_text("private", encoding="utf-8")
        async with TestServer(application(box, "sandbox")) as server:
            remote = Remote(str(server.make_url("/")), "sandbox", store, clock, None, None, None)
            pastimes = Pastimes(remote.call, remote.file, store, clock, None, None, "小林", "", "player", "127.0.0.1",
                                Ledger(store), tmp_path, remote.sites, remote.site, "")
            async with TestClient(TestServer(pastimes.application())) as play, TestClient(TestServer(pastimes.sites_application())) as sites:
                pastimes.base, pastimes.sites_base = str(play.make_url("/")).rstrip("/"), str(sites.make_url("/")).rstrip("/")
                assert (await remote.http.get("/sites", headers={"Authorization": ""})).status_code == 401
                assert (await play.get("/api/sites")).status == 401
                rows = await (await play.get("/api/sites", headers={"Authorization": "Bearer player"})).json()
                assert [row["name"] for row in rows] == ["新网页", "fallback", "empty"]
                assert rows[0]["title"] == "标题 & 名字" and rows[0]["description"] == "一句话" and rows[0]["at"] == 3000
                assert rows[0]["url"] == pastimes.sites_base + "/%E6%96%B0%E7%BD%91%E9%A1%B5/"
                assert rows[0]["cover"] == rows[0]["url"] + "images/cover.webp"
                assert rows[1]["cover"].endswith("/fallback/images/first.png") and not rows[2]["cover"]
                response = await sites.get("/新网页", allow_redirects=False)
                assert response.status == 302 and response.headers["Location"] == "/%E6%96%B0%E7%BD%91%E9%A1%B5/"
                response = await sites.get("/新网页/")
                assert response.status == 200 and response.content_type == "text/html"
                assert "标题 &amp; 名字" in await response.text()
                assert await (await sites.get("/新网页/images/cover.webp")).read() == b"cover"
                for value, expected, content_range in (("bytes=100-199", sound[100:200], "bytes 100-199/10000"),
                                                        ("bytes=-20", sound[-20:], "bytes 9980-9999/10000")):
                    response = await sites.get("/新网页/sound.opus", headers={"Range": value})
                    assert response.status == 206 and await response.read() == expected
                    assert response.headers["Content-Range"] == content_range
                    assert response.headers["Accept-Ranges"] == "bytes" and response.content_type == "audio/opus"
                response = await sites.get("/新网页/sound.opus", headers={"Range": "bytes=10000-"})
                assert response.status == 416 and response.headers["Content-Range"] == "bytes */10000"
                for path in ("/fallback/%2e%2e/%2e%2e/private.txt", "/%2e%2e/private.txt", "/fallback/%5c..%5c..%5cprivate.txt"):
                    assert (await sites.get(URL(path, encoded=True))).status == 404
                for path, target in (("/", pastimes.base + "/works?tab=sites#player"),
                                     ("/walks", pastimes.base + "/walk#player"), ("/walks/", pastimes.base + "/walk#player")):
                    response = await sites.get(path, allow_redirects=False)
                    assert response.status == 302 and response.headers["Location"] == target
                    assert response.headers["Cache-Control"] == "no-store"
            await remote.http.aclose()
        store.db.close()
    asyncio.run(scenario())
