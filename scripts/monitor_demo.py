"""一周的假数据。shot 静音截两页、两种宽度、夜晚和停住的样子。"""
import math
import sys
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dfy import config
from dfy.clock import FakeClock
from dfy.monitor.feed import Feed, midnight
from dfy.monitor.server import Server
from dfy.received import ZONE
from dfy.store import Store
from dfy.things import Arrived, Place, Spoken

NOW = datetime(2026, 12, 28, 16, 20, tzinfo=ZONE).timestamp()
DAY = ((7, '睡着了'), (9, '在聊天'), (11, '在逛逛'), (14, '在做东西'), (16, '歇着'), (24, '在做东西'))
SCENES = {'睡着了':'asleep', '在聊天':'phone', '在逛逛':'desk', '在做东西':'studio', '歇着':'rest'}


def seed(data):
    data.mkdir(parents=True, exist_ok=True)
    (data / 'dfy.sqlite3').unlink(missing_ok=True)
    store, clock = Store(data / 'dfy.sqlite3'), FakeClock(midnight(NOW) - 6 * 86400)
    frame = {}
    feed = Feed(store, clock, SimpleNamespace(keys={'QQ_USER_ID':'demo', 'DISCORD_USER_ID':'demo'}), lambda: frame)
    feed.balances = {'DeepSeek': {'amounts': [[20.0, 'USD'], [50.0, 'CNY']], 'at': NOW - 3600,
                                'checked': NOW, 'error': 'HTTP 503'},
                     'OpenRouter': {'amounts': [[10.0, 'USD']], 'at': NOW, 'checked': NOW, 'error': ''}}
    places = [Place('face', '', '当面', ''), Place('qq:private:demo', 'QQ', '私聊', '小林'),
              Place('discord:demo', 'Discord', '私聊', '小林')]
    store.put('chat_rooms', {place.id: {'place':asdict(place), 'peer':'demo', 'target':'demo'} for place in places[1:]})
    for day in range(7):
        start = midnight(NOW) - (6 - day) * 86400
        for minute in range(min(1440, int((NOW-start)/60)+1)):
            clock.time, hour = start + minute * 60, minute / 60
            kind = next(k for until, k in DAY if hour < until)
            if day != 6 and 10 < hour < 11 + day / 5:
                kind = '在聊天' if day % 2 else '歇着'
            frame = {'kind': kind, 'doing': '在做一首小曲' if kind == '在做东西' else kind,
                     'scene': SCENES[kind], 'feeling': '有点累，但一点不困，脑子还清楚。', 'online': True,
                     'troubles': [], 'levels': {'stamina': 70 + 15 * math.sin(hour / 2 + day / 4),
                                               'energy': min(100, 30 + hour * 9) if hour < 7 else 96 - (hour - 7) * 4,
                                               'clutter': max(0, hour - 7) * 3}, 'night': [22.4, 8.4],
                     'asks': ['QQ 掉线了，要扫码'], 'jobs': [
                         {'want': '做一首适合冬天的小曲', 'state': 'running', 'at': clock.time - 620},
                         {'want': '画一张雪地里的狐狸', 'state': 'queued', 'at': clock.time - 300},
                         {'want': '写一个小闹钟网页', 'state': 'done', 'at': clock.time - 3700}]}
            if 8 <= hour <= 23 and minute % 17 == 0:
                place = places[(minute // 17) % 3]
                store.add(Arrived(f'{day}:{minute}:him', f'{day}:{minute}:him', place, '小林', clock.time, clock.time, '回来啦'))
                if place.kind == '当面':
                    store.spoken(Spoken('回来啦', clock.time, clock.time))
                else:
                    store.add(Arrived(f'{day}:{minute}:her', f'{day}:{minute}:her', place, '我', clock.time, clock.time, '回来啦'))
            if not minute % 30:
                store.record_call({'at': clock.time, 'cost': .01, 'purpose': '手' if minute % 60 else '大脑', 'ok': True,
                                   'model': 'deepseek-flash', 'provider': 'openrouter.ai' if minute % 90 else 'api.deepseek.com'})
            feed.sample()
    return store, clock, feed


def shoot(data, clock, feed):
    from playwright.sync_api import sync_playwright
    frame = feed.look()
    clock.time = midnight(NOW) - 20 * 86400
    feed.sample()
    clock.time = NOW
    feed.store.record_call({'at': NOW - 100 * 86400, 'cost': .7, 'purpose': '画画', 'ok': True,
                            'model': '演示模型', 'provider': 'Google', 'read': 120, 'written': 80})
    feed.store.clean(NOW)
    feed.look = lambda: frame | {'troubles': [(NOW - 120, '发图片。QQ 连接已断开。')]}
    feed.sample()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True, args=['--mute-audio'])
        context = browser.new_context(reduced_motion='reduce')
        context.route('**/*', lambda route: route.continue_() if urlsplit(route.request.url).hostname == '127.0.0.1' else route.abort())
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(f'http://127.0.0.1:{config.MONITOR_PORT}')
        page.fill('[name="token"]', 'demo')
        page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
        page.keyboard.press('Enter')
        page.locator('#disk', has_text='GB').wait_for(state='attached')
        page.evaluate('document.fonts.ready')

        def capture(name, width):
            page.set_viewport_size({'width': width, 'height': 900})
            page.locator('#portrait').evaluate('img => img.decode()')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), name
            page.screenshot(path=data / f'{name}-{width}.png', full_page=True)

        assert page.locator('.hero.night, .hero.stale').count() == 0
        assert page.locator('#night-hours').inner_text() == '夜间 22:24 – 08:24'
        page.locator('#alert').click()
        assert page.locator('#issues li').count() == len(page.evaluate('data.issues'))
        page.locator('#alert').click()
        for width in (1440, 390):
            page.locator('#tab-her').click()
            capture('her', width)
            page.locator('#tab-machine').click()
            assert page.locator('.cost-day').first.evaluate('el => el.open')
            page.locator('.bill-item').first.wait_for()
            assert page.locator('.share').first.evaluate(
                'el => Math.abs([...el.children].reduce((n,b)=>n+b.getBoundingClientRect().width,0)-el.clientWidth)<1')
            capture('machine', width)
        page.locator('#tab-her').click()
        assert not page.locator('#week').is_visible()
        page.locator('#week-toggle').click()
        page.locator('.week-day').nth(2).focus()
        page.keyboard.press('Enter')
        page.wait_for_function('data.selected === data.days[3].start')
        page.locator('.segment').nth(2).hover()
        assert '在逛逛' in page.locator('#segment-detail').inner_text()
        lines = page.locator('.cursor').evaluate_all('els => els.map(el => el.style.left)')
        assert len(lines) == 2 and lines[0] == lines[1] and lines[0]
        page.locator('[data-plot="levels"]').focus()
        for plot in ('messages', 'cost'):
            page.keyboard.press('ArrowRight')
            assert page.locator(f'[data-plot="{plot}"][aria-selected="true"]').count() == 1
            assert page.locator('#chart rect').count()
            page.locator('#chart').hover()
            assert page.locator('#chart-value').inner_text()
        page.locator('#timeline').hover()
        page.keyboard.down('Control')
        page.mouse.wheel(0, -120)
        page.keyboard.up('Control')
        page.wait_for_function('!document.querySelector("#zoom-out").disabled')
        axis = page.locator('.hours').first
        initial = axis.inner_text()
        band = page.locator('#timeline').bounding_box()
        page.mouse.down()
        page.mouse.move(band['x'] + band['width'] * .7, band['y'] + 10, steps=4)
        page.mouse.up()
        assert initial != axis.inner_text() == page.locator('.hours').last.inner_text()
        page.locator('#zoom-out').click()
        page.locator('#zoom-in').click()
        assert page.locator('#zoom-out').is_enabled()
        page.locator('.segment').nth(2).focus()
        page.keyboard.press('Enter')
        selection = """({day:window.data.selected,cursor,focus:document.activeElement.dataset.focus,
                         scroll:scrollY,week:document.querySelector('#week').hidden,
                         plot:document.querySelector('[data-plot][aria-selected=true]').dataset.plot,
                         range:document.querySelector('.hours').innerText})"""
        before = page.evaluate(selection)
        assert before['focus'] and not before['week'] and before['plot'] == 'cost'
        page.evaluate('window.refresh()')
        assert before == page.evaluate(selection)
        page.locator('#zoom-out').click()
        page.locator('.reading').first.click()
        assert page.locator('#chart polyline').count() == 3
        page.locator('#week-toggle').click()
        page.locator('#tab-her').focus()
        page.keyboard.press('ArrowRight')
        assert page.locator('#machine').is_visible()
        page.keyboard.press('ArrowLeft')
        assert page.locator('#her').is_visible()
        page.locator('#back-today').click()
        page.wait_for_function('data.selected === data.days[0].start')
        page.locator('#day-picker').fill('2026-12-08')
        page.locator('#day-picker').dispatch_event('change')
        page.wait_for_function('data.selected === data.earliest')
        assert page.locator('#previous-day').is_disabled()
        capture('history', 390)
        page.locator('#back-today').click()
        page.wait_for_function('data.selected === data.today')
        page.locator('#tab-machine').click()
        page.locator('.cost-day summary').last.click()
        page.locator('.cost-day').last.locator('.bill-item').wait_for()
        page.evaluate('refresh()')
        assert page.locator('.cost-day[open]').count() == 2
        assert page.locator('#machine').is_visible()
        capture('archive', 390)
        for group in ('providers', 'purposes'):
            page.locator(f'[data-group="{group}"]').click()
            assert page.locator('#costs .bar').count()
        page.locator('#tab-her').click()
        current = feed.look().copy()
        # 用无法解码的图片触发真实的加载失败回退。
        page.route('**/missing.webp', lambda route: route.fulfill(content_type='image/webp', body=b''))
        for scene in ('idle', 'desk', 'phone', 'rest', 'asleep', 'draw', 'chess', 'studio', 'missing'):
            feed.look = lambda scene=scene: current | {'scene': scene}
            feed.sample()
            page.evaluate('refresh()')
            asset = 'asleep_day' if scene == 'asleep' else scene
            expected = asset if (ROOT / f'dfy/monitor/static/assets/{asset}.webp').exists() else 'idle'
            page.locator(f'#portrait[src$="/{expected}.webp"]').evaluate('img => img.decode()')
            assert page.locator('#portrait').get_attribute('src').endswith(f'/{expected}.webp')
            if scene == 'asleep':
                for width in (1440, 390):
                    capture('nap', width)
        clock.time = midnight(NOW) + 23 * 3600
        for scene in ('idle', 'desk', 'phone', 'rest', 'asleep', 'draw', 'chess', 'studio', 'missing'):
            feed.look = lambda scene=scene: current | {'scene': scene, 'doing': '睡着了' if scene == 'asleep' else '在写东西'}
            feed.sample()
            page.evaluate('refresh()')
            assert page.locator('.hero.night').count() == 1
            asset = 'asleep' if scene == 'asleep' else f'{scene}_night'
            expected = asset if (ROOT / f'dfy/monitor/static/assets/{asset}.webp').exists() else 'idle_night'
            page.locator(f'#portrait[src$="/{expected}.webp"]').evaluate('img => img.decode()')
            assert page.locator('#portrait').get_attribute('src').endswith(f'/{expected}.webp')
        feed.look = lambda: current | {'scene': 'desk', 'doing': '在写东西'}
        feed.sample()
        page.evaluate('refresh()')
        for width in (1440,390):
            capture('night', width)
        clock.time += 600
        page.evaluate('refresh()')
        assert page.locator('.hero.stale').count() == 1
        assert page.locator('#doing').inner_text() == '停住了'
        assert page.locator('#feeling').inner_text() == '没有新的记录'
        for width in (1440,390):
            capture('stale', width)
        assert not errors, errors
        browser.close()
    print('两页、两种宽度、夜晚、停住、场景回退、键盘、刷新保留选中均通过。截图：', data)


if __name__ == '__main__':
    data = ROOT / '.pytest_tmp/monitor-demo'
    store, clock, feed = seed(data)
    server = Server(('127.0.0.1', config.MONITOR_PORT), data, 'demo', clock, lambda: 12,
                    lambda: {'memory_free': 2 * 1024 ** 3, 'memory_total': 8 * 1024 ** 3})
    if 'shot' in sys.argv:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            shoot(data, clock, feed)
        finally:
            server.shutdown()
            store.close()
    else:
        store.close()
        server.serve_forever()
