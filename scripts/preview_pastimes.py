"""只用本机示例页，静音、无界面检查棋盘、走街和作品，并留下 WebP 截图。"""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from io import BytesIO
import json
from math import cos, radians, sin
import re
from pathlib import Path
import tempfile
from time import perf_counter
import wave
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from aiohttp import web
from PIL import Image, ImageDraw
from playwright.async_api import async_playwright

from dfy import config
from dfy.clock import FakeClock
from dfy.exit import Exit
from dfy.exit.browser import Browser
from dfy.exit.remote import Remote
from dfy.fake import Fake, KEYS, say
from dfy.face.sound import music
from dfy.hands import Hands
from dfy.hands.work import Call
from dfy.llm import Models
from dfy.pastimes import Pastimes
from dfy.seeing import Seeing
from dfy.store import Store
from sandbox.runtime import Runtime
from sandbox.service import application
from sandbox.tools import install
from sandbox.tools.street.current.archive import Archive, Places

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / ".pytest_tmp/棋和街"
SCENE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>雪见路 - Google マップ</title>
<style>body{margin:0;background:#dce9e0;font-family:'Microsoft YaHei';color:#34463d}header{position:absolute;top:24px;left:24px;background:#fffaf0;padding:18px 24px;border-radius:8px}small{display:block;color:#7e8d80;margin-top:6px}svg,canvas{position:absolute;inset:0;width:100vw;height:100vh}</style>
<svg viewBox="0 0 1200 800" preserveAspectRatio="xMidYMid slice"><rect width="1200" height="800" fill="#dce9e0"/><path d="M0 280L400 370 500 800H0Z" fill="#b8c8ad"/><path d="M1200 270L800 370 680 800H1200Z" fill="#9bb89e"/><path d="M530 400L660 400 1000 800H200Z" fill="#b6b7a7"/><path d="M596 420L607 420 640 800H560Z" fill="#eee5c8"/><path d="M30 310L320 340 340 590 30 650Z" fill="#f1e8cf"/><path d="M30 310L180 240 320 340Z" fill="#9f6954"/><path d="M860 330L1150 270 1150 610 820 550Z" fill="#d7d7bd"/><g fill="#647e70"><path d="M80 370L140 375 140 460 80 465Z"/><path d="M210 390L270 396 270 470 210 475Z"/><path d="M900 370L960 360 960 440 900 445Z"/></g><g fill="#698d70"><circle cx="420" cy="340" r="85"/><circle cx="760" cy="340" r="70"/></g><g stroke="#6d7961" stroke-width="12"><path d="M420 365V570"/><path d="M760 365V545"/></g></svg>
<div id="view" tabindex="0"><canvas width="1200" height="800"></canvas></div>
<header><strong id="street">雪见路</strong><small>本机街景示例 · 非真实街景</small></header>
<script>const viewpoint=new URLSearchParams(location.search).get('viewpoint');
const parts=(viewpoint||location.pathname.split('@')[1]).split(',');let lat=Number(parts[0]),lon=Number(parts[1]),heading=viewpoint?90:parseFloat(parts[4]);
// 学真街景的脾气：用坐标打开的不出图；键要落在画面上；转身要按住
const drawn=document.querySelector('svg');drawn.remove();drawn.setAttribute('width',1200);drawn.setAttribute('height',800);
if(!viewpoint){const art=new Image();art.onload=()=>document.querySelector('canvas').getContext('2d').drawImage(art,0,0);art.src='data:image/svg+xml,'+encodeURIComponent(new XMLSerializer().serializeToString(drawn))}
const pano=()=>`!1s${lat.toFixed(5)}_${lon.toFixed(5)}`;let down=0;
if(viewpoint)setTimeout(()=>history.replaceState(null,'',`/maps/@${lat},${lon},15a,90y,90h,90t/data=!3m7!1e1${pano()}`),500);
view.addEventListener('keydown',e=>{if(!e.repeat)down=e.timeStamp});
const street=lon>134.0497?'小春街':'雪见路';document.title=street+' - Google マップ';document.getElementById('street').textContent=street;
if(!viewpoint)fetch('/maps/photometa/v1?pano='+location.href.match(/!1s([^!]+)/)[1]);
view.addEventListener('keyup',e=>{const held=e.timeStamp-down>400;if(held&&e.key==='ArrowLeft')heading-=45;if(held&&e.key==='ArrowRight')heading+=45;
history.replaceState(null,'',`/maps/@${lat.toFixed(7)},${lon},4a,75y,${heading}h,90t/data=!3m7!1e1${pano()}`)});</script></html>"""


@asynccontextmanager
async def serve(app):
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    try:
        yield f"http://127.0.0.1:{runner.addresses[0][1]}"
    finally:
        await runner.cleanup()


async def main(folder):
    clock, store = FakeClock(1000), Store(folder / "main.sqlite3")
    files = folder / "files"
    files.mkdir()

    async def think(messages):
        return say()

    async def allowed(*args):
        return SimpleNamespace(allowed=True, reason="")

    async def changed():
        pass

    fake = Fake(think, lambda parts, questions: {key: 0 for key in questions})
    models = Models(clock, store.record_call, KEYS, files, fake.transport)
    seeing = Seeing(store, clock, models, files, lambda: .5)
    seeing.store_arrival, seeing.poke = store.add, lambda: None
    hands = Hands(store, clock, models, changed)
    seeing.hands = hands
    await sample_works(files, hands.ledger)
    hands.arrive = store.add
    exit = Exit({"SANDBOX_URL": "http://unused", "SANDBOX_TOKEN": "sandbox", "EXIT_TOKEN": "exit"},
                store, clock, models, allowed, allowed, {}, seeing.pictures, hands, changed)

    async def scene(route):
        address = urlsplit(route.request.url)
        if address.path != "/maps/photometa/v1":
            return await route.fulfill(body=SCENE, content_type="text/html")
        pano = address.query.removeprefix("pano=")
        lat, lon = map(float, pano.split("_"))
        around = {angle: (lat + .0002 * cos(radians(angle)), lon + .0002 * sin(radians(angle))) for angle in range(0, 360, 45)}
        places = [[[2, f"{y:.5f}_{x:.5f}"], None, [[None, None, y, x]]] for y, x in ((lat, lon), *around.values())]
        links = [[i, [None, None, None, angle]] for i, angle in enumerate(around, 1)]
        await route.fulfill(content_type="application/json", body=")]}'\n" + json.dumps(
            [None, [[None, [2, pano], None, None, None, [[None, None, None, [places], None, None, links]]]]]))

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="msedge", headless=True, args=["--mute-audio"])
        context = await browser.new_context(viewport={"width": 1200, "height": 800})

        async def local(route):
            host = urlsplit(route.request.url).hostname
            if host == "www.google.com":
                await scene(route)
            elif host != "127.0.0.1":
                await route.abort()
            else:
                await route.continue_()

        await context.route("**/*", local)
        exit.browser = Browser(context, exit.gate, seeing.pictures, {}, "http://127.0.0.1")
        async with serve(exit.application()) as exit_url:
            install(folder / "sandbox")
            box = Runtime(folder / "sandbox", clock, {"EXIT_URL": exit_url, "EXIT_TOKEN": "exit"})
            sample = box.root / "sites/窗边的画"
            sample.mkdir()
            (sample / "index.html").write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                                              '<title>窗边的画</title><meta name="description" content="九张画，按月份整理。">'
                                              '<meta property="og:image" content="cover.webp">'
                                              '<style>body{background:#fffdf7;color:#4a2f1d;font-family:sans-serif}img{max-width:100%}</style>'
                                              '<h1>窗边的画</h1><img src="cover.webp" alt="窗边的花"></html>', encoding="utf-8")
            (sample / "cover.webp").write_bytes((files / "作品/0.webp").read_bytes())
            async with serve(application(box, "sandbox")) as sandbox_url:
                remote = Remote(sandbox_url, "sandbox", store, clock, seeing.pictures, hands, changed)
                pastimes = Pastimes(remote.call, remote.file, store, clock, seeing, changed, "小林", "", "player", "127.0.0.1",
                                    hands.ledger, files, remote.sites, remote.site, "")
                pastimes.connect(SimpleNamespace(arrive=seeing.arrive))
                remote.opened.append(seeing.focus)
                remote.completed.append(pastimes.completed)
                await remote.refresh()

                async def call(name, action, args):
                    got = await remote.call(name, action, Call(uuid4().hex, "试试看", "", {}, {}), args)
                    assert got.state == "done", got
                    return got

                game = json.loads((await call("chess", "new", {
                    "kind": "gomoku", "name": "五子棋", "mode": "一起", "color": "黑"})).note)
                for row, column in ((8, 8), (8, 9), (7, 8), (9, 8), (6, 9)):
                    game = json.loads((await call("chess", "move", {
                        "game": game["id"], "revision": game["revision"], "row": row, "column": column,
                        "actor": "我" if game["turn"] == 1 else "他"})).note)
                seen = await call("street", "open", {"url": "https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=34.3464,134.0494"})
                await call("street", "note", {"visit": json.loads(seen.note)["visit"], "text": "路上没人。"})
                await call("street", "route", {"steps": ["前进", "前进", "左转", "前进"]})
                for _ in range(4):
                    seen = await call("street", "next", {})
                await call("street", "keep", {"visit": json.loads(seen.note)["visit"]})
                await call("street", "note", {"visit": json.loads(seen.note)["visit"], "text": "拐过来有家面包店。"})
                assert not exit.browser.pages
                sample_walks(box.root)
                async with serve(pastimes.application()) as url, serve(pastimes.sites_application()) as sites_url:
                    pastimes.base, pastimes.sites_base = url, sites_url
                    await pastimes.refresh("chess", "walks", "sites")
                    page = await context.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    await page.goto(url + "/chess/" + pastimes.game + "#player")
                    await page.get_by_text("轮到你了。", exact=True).wait_for()
                    await capture(page, "chess-desktop")
                    await page.set_viewport_size({"width": 390, "height": 844})
                    await capture(page, "chess-phone")
                    await page.get_by_role("button", name="放大棋盘", exact=True).click()
                    assert await page.locator("#board").evaluate("e => e.clientWidth") == 720
                    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    await page.get_by_role("button", name="看整盘棋", exact=True).click()
                    await page.get_by_role("button", name="第8行第7列，空位", exact=True).click()
                    await page.get_by_text("轮到dfy了。", exact=True).wait_for()
                    assert all(g.mode == "original" for g in await seeing.select())
                    await clock.advance(config.FOCUS_SECONDS + 1)
                    assert all(g.mode == "notice" for g in await seeing.select())
                    await call("chess", "new", {"kind": "reversi", "name": "黑白棋", "mode": "一起", "color": "白"})
                    await page.goto(url + "/chess/" + pastimes.game + "#player")
                    await page.get_by_text("轮到你了。", exact=True).wait_for()
                    await capture(page, "reversi-phone")
                    await page.set_viewport_size({"width": 1200, "height": 800})
                    await capture(page, "reversi-desktop")
                    await page.get_by_role("button", name="第3行第4列，空位", exact=True).click()
                    await page.get_by_text("轮到dfy了。", exact=True).wait_for()
                    await preview_walks(page, url)
                    await page.locator('#images-tab').click()
                    await page.set_viewport_size({"width": 1200, "height": 800})
                    await preview_works(page)
                    await page.goto(url + "/walk#player")
                    await page.locator('.trip').first.wait_for()
                    before = len(json.loads((await call("chess", "list", {})).note)["games"])
                    await page.goto(url + "/chess/new/gomoku#player")
                    await page.wait_for_url(re.compile(r"/chess/[a-f0-9]{32}$"))
                    await page.get_by_text("轮到你了。", exact=True).wait_for()
                    human_url = page.url
                    assert await page.locator('#side').text_content() == "你下黑子"
                    await capture(page, "chess-new-human", full_page=False)
                    await page.reload()
                    await page.get_by_text("轮到你了。", exact=True).wait_for()
                    await page.go_back()
                    await page.locator('.trip').first.wait_for()
                    await page.go_forward()
                    await page.get_by_text("轮到你了。", exact=True).wait_for()
                    assert page.url == human_url
                    assert len(json.loads((await call("chess", "list", {})).note)["games"]) == before + 1
                    assert any("他摆了一盘五子棋，在等我" in item.text for item in store.pending())
                    assert not errors, errors
                    async with httpx.AsyncClient(base_url=url) as http:
                        assert (await http.get("/api/chess/" + game["id"])).status_code == 401
                    await page.close()
                returned = await call("street", "back", {"visit": json.loads((await call("street", "history", {"street": "雪见"})).note)[0]["id"]})
                assert returned.images and "我在雪见路" in returned.text
                assert not exit.browser.pages
                await remote.http.aclose()
        await exit.close()
        await browser.close()
    await models.close()
    store.db.close()
    print("走通了，截图在", ART)


def sample_walks(root):
    """四百多趟样例和二十万行均匀地点表，只放在这次的临时沙盒。"""
    archive = Archive(root)
    image = (archive.folder / archive.db.execute("SELECT image FROM visits LIMIT 1").fetchone()[0]).read_bytes()
    places = [("东京 · 丸之内", 35.6812, 139.7671), ("大阪 · 中之岛", 34.6937, 135.5023), ("香川 · 高松", 34.3428, 134.0466),
              ("河内 · 旧街", 21.0285, 105.8542), ("台北 · 信义路", 25.033, 121.5654), ("首尔 · 小巷", 37.5665, 126.978),
              ("香港 · 街口", 22.3193, 114.1694), ("布拉格 · 河边", 50.0755, 14.4378), ("里斯本 · 坡道", 38.7223, -9.1393)]
    newest = datetime(2026, 12, 28, tzinfo=timezone.utc).timestamp()
    rows = []
    for i in range(480):
        street, lat, lon = places[i % len(places)]
        for step in range(3):
            id = uuid4().hex
            name = f"images/{id}.webp"
            (archive.folder / name).write_bytes(image)
            rows.append((id, f"trip-{i}", newest - i * 43200 + step, street, lat + step * .0001, lon,
                         "", "路口有家面包店。" if i % 9 == 2 else "沿着街边走了一段。", int(i % 4 == 0), name))
    with archive.db:
        archive.db.executemany("INSERT INTO visits VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    archive.publish()
    archive.db.close()
    table = root / "raw/places-benchmark.tsv"
    with table.open("w", encoding="utf-8", newline="\n") as target:
        for i in range(200000):
            target.write(f"{-60 + (i // 1000) * .6:.4f}\t{-179.9 + (i % 1000) * .36:.4f}\tJP\t東京都\n")
    started = perf_counter()
    index = Places(table)
    for row in rows[:1400]:
        index.nearest(row[4], row[5])
    print(f"二十万行地点表加载并归类 1400 站：{perf_counter() - started:.2f} 秒", flush=True)


async def preview_walks(page, url):
    await page.set_viewport_size({"width": 1200, "height": 900})
    await page.goto(url + "/walk#player")
    await page.wait_for_function("document.querySelectorAll('.trip').length===481")
    await page.locator('.trip img').first.evaluate("img=>img.decode()")
    assert await page.evaluate("files.size>0 && files.size<30")
    await capture(page, "street-covers", full_page=False)
    await page.locator('#country').select_option('JP')
    await page.locator('#prefecture').select_option('香川県')
    await page.locator('#month').select_option('2026-12')
    await page.locator('#kept').check()
    await page.locator('#q').fill('面包店')
    await page.locator('.trip img').first.evaluate("img=>img.decode()")
    assert await page.locator('.trip').count() > 0
    filtered_url = page.url
    await page.reload()
    await page.locator('.trip').first.wait_for()
    assert page.url == filtered_url and await page.locator('#q').input_value() == '面包店'
    assert await page.locator('#prefecture').input_value() == '香川県' and await page.locator('#kept').is_checked()
    await capture(page, "street-filtered", full_page=False)
    await page.locator('#clear').click()
    card = page.locator('.trip').nth(18)
    await card.scroll_into_view_if_needed()
    scroll = await page.evaluate('scrollY')
    await card.click()
    await page.locator('#strip button').nth(1).click()
    await page.locator('#photo').evaluate("img=>img.decode()")
    opened = page.url
    await page.reload()
    await page.locator('#photo').wait_for(state='visible')
    assert page.url == opened
    await capture(page, "street-open", full_page=False)
    await page.locator('#next').click()
    assert page.url != opened
    await page.locator('#previous').click()
    await page.locator('#back').click()
    await page.locator('#filters').wait_for(state='visible')
    await page.wait_for_function('expected=>Math.abs(scrollY-expected)<5', arg=scroll)
    await page.go_forward()
    await page.locator('#detail').wait_for(state='visible')
    await page.go_back()
    await page.locator('#filters').wait_for(state='visible')
    await page.locator('#q').fill('没有这条街')
    await page.locator('#empty').wait_for(state='visible')
    await page.locator('#clear').click()
    await page.set_viewport_size({"width": 390, "height": 844})
    await page.evaluate('scrollTo(0,0)')
    await capture(page, "street-phone", full_page=False)
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")


async def sample_works(files, ledger):
    folder = files / "作品"
    folder.mkdir()
    descriptions = ["窗边的花\n花瓶旁边留了一点空白。", "海边\n天和水分开画了两层。", "夜里的小屋\n窗户亮着。",
                    "沙丘\n远处的颜色浅一些。", "两只杯子\n一高一矮。", "冬日的树\n枝头还有没落下来的雪。",
                    "远山\n山脚下留了一条路。", "灯\n用了暖黄色。", "纸船\n水面是浅蓝色。"]
    for i, description in enumerate(descriptions):
        size = [(480, 720), (800, 480), (600, 600)][i % 3]
        image = Image.new("RGB", size, "#fffdf7")
        draw = ImageDraw.Draw(image)
        w, h = size
        draw.rectangle((0, h * .6, w, h), fill="#f3e6cc")
        draw.ellipse((w * .12, h * .08, w * .55, h * .4), fill="#fdc85a", outline="#6b452c", width=5)
        draw.polygon([(w * .18, h * .82), (w * .5, h * .3), (w * .87, h * .82)], fill="#cfe6ff", outline="#6b452c", width=5)
        image.save(folder / f"{i}.webp", "WEBP", quality=90)
        ledger.put("work", {"id": f"picture-{i}", "file": f"作品/{i}.webp", "description": description,
                            "wanted": "画一张", "at": datetime(2026, 12 - i // 3, 20 - i, tzinfo=timezone.utc).timestamp(), "complete": True})
    for i, seconds in enumerate((6, 9)):
        output = BytesIO()
        with wave.open(output, "wb") as silence:
            silence.setparams((1, 2, 24000, 0, "NONE", ""))
            silence.writeframes(b"\0\0" * 24000 * seconds)
        (folder / f"silent-{i}.opus").write_bytes(await music(output.getvalue()))
        ledger.put("work", {"id": f"sound-{i}", "file": f"作品/silent-{i}.opus", "description": [
            "午后的声音\n第一段，留了几秒空白。\n<b>这行也是原样的字。</b>", "窗边\n第二段，比前一段稍长。"][i],
            "wanted": "做一段声音", "at": datetime(2026, 12 - i, 18, tzinfo=timezone.utc).timestamp(), "complete": True})


async def preview_works(page):
    await page.locator('#images-count').get_by_text('9', exact=True).wait_for()
    await page.wait_for_function("document.querySelector('#images .preview img').naturalWidth>0 && [...document.querySelectorAll('#images .preview img')].filter(i=>i.src).every(i=>i.complete&&i.naturalWidth)")
    assert await page.evaluate("files.size>0 && files.size<pictures.length && !files.has('/api/works/sound-0') && !files.has('/api/works/sound-1')")
    await page.locator('#images .picture').last.scroll_into_view_if_needed()
    await page.locator('#images .picture').last.locator('img[src]').wait_for()
    await page.locator('#images .picture').last.locator('img').evaluate("img=>img.decode()")
    await page.evaluate('scrollTo(0,0)')
    await capture(page, "works-images")
    await page.locator('#q').fill('两层')
    await page.locator('#month').select_option('2026-12')
    assert await page.locator('#images .picture').count() == 1
    await page.locator('#month').select_option('2026-11')
    await page.locator('#empty').wait_for(state='visible')
    await page.go_back()
    await page.locator('#images .picture').wait_for()
    assert await page.locator('#q').input_value() == '两层'
    await page.locator('#clear').click()
    await page.get_by_role("button", name="看大图：窗边的花", exact=True).click()
    await page.locator('#large-image[src]').wait_for()
    await page.locator('#large-image').evaluate("img=>img.decode()")
    assert await page.locator('#description').evaluate("p=>getComputedStyle(p).whiteSpace") == "pre-wrap"
    await capture(page, "works-large", full_page=False)
    await page.keyboard.press("ArrowRight")
    assert await page.locator('#description').text_content() == "海边\n天和水分开画了两层。"
    await page.keyboard.press("ArrowLeft")
    await page.keyboard.press("Escape")
    assert not await page.locator('#viewer').is_visible()
    await page.get_by_role("button", name="看大图：窗边的花", exact=True).click()
    await page.locator('#viewer').click(position={"x": 2, "y": 2})
    assert not await page.locator('#viewer').is_visible()
    await page.locator('#sounds-tab').click()
    await page.locator('#q').fill('第二段')
    await page.locator('#month').select_option('2026-11')
    assert await page.locator('.sound').count() == 1
    await page.locator('#clear').click()
    await page.locator('.sound summary').first.click()
    assert await page.locator('.sound details p').first.text_content() == "午后的声音\n第一段，留了几秒空白。\n<b>这行也是原样的字。</b>"
    assert await page.evaluate("audio.paused && !audio.src")
    await page.get_by_role('button', name='播放：午后的声音', exact=True).click()
    await page.wait_for_function("!audio.paused && audio.duration>0")
    await page.locator('.transport input').first.fill('2')
    assert await page.evaluate('audio.currentTime>=2')
    await page.get_by_role('button', name='播放：窗边', exact=True).click()
    await page.wait_for_function("!audio.paused && audio.duration>8")
    assert await page.get_by_role('button', name='播放：午后的声音', exact=True).is_visible()
    await page.get_by_role('button', name='暂停：窗边', exact=True).click()
    await page.locator('#q').fill('第二段')
    await page.get_by_role('button', name='播放：窗边', exact=True).click()
    await page.locator('.transport input:not([disabled])').wait_for(state='visible')
    await page.get_by_role('button', name='暂停：窗边', exact=True).click()
    await page.locator('#clear').click()
    await capture(page, "works-sounds")
    await page.goto(page.url.split('?')[0] + '?tab=sites#player')
    await page.locator('#sites-tab[aria-current=page]').wait_for()
    await page.locator('#q').fill('九张')
    await page.locator('#month').select_option(await page.evaluate('monthKey(sites[0].at)'))
    await page.reload()
    await page.locator('.site').wait_for()
    assert await page.locator('#q').input_value() == '九张'
    await page.locator('#clear').click()
    await page.locator('.site img').evaluate("img=>img.decode()")
    await capture(page, "works-sites")
    async with page.expect_popup() as opened:
        await page.get_by_role('link', name='窗边的画').click()
    site = await opened.value
    await site.wait_for_load_state()
    assert await site.title() == "窗边的画"
    assert await site.evaluate("sessionStorage.getItem('play-token')") is None
    await site.close()
    await page.set_viewport_size({"width": 375, "height": 812})
    await capture(page, "works-sites-phone")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator('#images-tab').click()
    await page.set_viewport_size({"width": 375, "height": 812})
    await capture(page, "works-phone")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")


async def capture(page, name, full_page=True):
    await page.wait_for_function("""[...document.images].filter(img=>{
        const rect=(img.closest('.preview,.thumb')||img).getBoundingClientRect();return rect.width&&rect.height&&rect.top<innerHeight&&rect.bottom>0
    }).every(img=>img.complete&&img.naturalWidth>0)""")
    await page.locator('img[src]').evaluate_all("images=>Promise.all(images.map(img=>img.decode()))")
    Image.open(BytesIO(await page.screenshot(full_page=full_page))).convert("RGB").save(ART / f"{name}.webp", "WEBP", quality=90)


if __name__ == "__main__":
    ART.mkdir(parents=True, exist_ok=True)
    (ROOT / ".pytest_tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / ".pytest_tmp") as folder:
        asyncio.run(main(Path(folder)))
