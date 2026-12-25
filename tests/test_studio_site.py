"""作品展示页（studio/site.py）：只读，只给 site/ 里的东西；穿越、符号链接跳出去的都当没有。"""

import http.client
import html
import json
import os
import re
import threading
import zoneinfo
from http.server import ThreadingHTTPServer
from importlib.util import module_from_spec, spec_from_file_location

import pytest

from studio import site


def test_site_shows_tokyo_time_without_zoneinfo(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(zoneinfo, "TZPATH", ())

        def no_zoneinfo(_):
            raise zoneinfo.ZoneInfoNotFoundError("no tzdata")

        patch.setattr(zoneinfo, "ZoneInfo", no_zoneinfo)
        spec = spec_from_file_location("studio.site_without_tzdata", site.__file__)
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
    assert module._when(0) == "01-01 09:00"


def test_gallery_does_not_read_titles_outside_the_site(tmp_path):
    root = tmp_path / "site"
    work = root / "work"
    work.mkdir(parents=True)
    outside = tmp_path / "other.html"
    outside.write_text("<title>目录外的标题</title>", encoding="utf-8")
    (work / "index.html").symlink_to(outside)
    assert "目录外的标题" not in site.listing_page(root, root, "/")


def test_collection_does_not_read_about_outside_the_site(tmp_path):
    root = tmp_path / "site"
    work = root / "work"
    (work / "entries").mkdir(parents=True)
    outside = tmp_path / "other.txt"
    outside.write_text("title: 目录外的说明\n", encoding="utf-8")
    (work / "about.txt").symlink_to(outside)
    assert "目录外的说明" not in site.collection_page(root, work)


def test_gallery_requires_collection_entries_inside_site(tmp_path):
    root = tmp_path / "site"
    work = root / "work"
    work.mkdir(parents=True)
    outside = tmp_path / "entries"
    outside.mkdir()
    (work / "entries").symlink_to(outside, target_is_directory=True)
    assert "count" not in site._work(root, work)


@pytest.fixture
def served(tmp_path):
    works = tmp_path / "works"
    (works / "site" / "game").mkdir(parents=True)
    (works / "site" / "index.html").write_text("<h1>首页</h1>", encoding="utf-8")
    (works / "site" / "game" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (works / "site" / "pics").mkdir()
    (works / "site" / "pics" / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (works / "secret.txt").write_text("site 外面的", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("作品目录外面的", encoding="utf-8")
    (works / "site" / "leak.txt").symlink_to(works / "secret.txt")
    (works / "site" / "far").symlink_to(tmp_path)
    (works / "site" / "same.js").symlink_to(works / "site" / "game" / "app.js")

    handler = type("H", (site.Handler,), {"root": works / "site"})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1], works
    server.shutdown()
    server.server_close()


def get(port, path, method="GET"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path)
    r = conn.getresponse()
    body = r.read()
    conn.close()
    return r.status, dict(r.getheaders()), body


def test_serves_files_and_indexes(served):
    port, _ = served
    status, headers, body = get(port, "/")
    assert status == 200 and body.decode() == "<h1>首页</h1>" and headers["Content-Type"].startswith("text/html")
    status, headers, body = get(port, "/game/app.js")
    assert status == 200 and body == b"console.log(1)" and "javascript" in headers["Content-Type"]
    assert get(port, "/game")[0] == 301 and get(port, "/game")[1]["Location"] == "/game/"
    status, _, body = get(port, "/pics/")
    assert status == 200 and b"a.png" in body  # 没有 index.html 就列一下
    status, headers, body = get(port, "/index.html", "HEAD")
    assert status == 200 and body == b"" and headers["Content-Length"] == str(len("<h1>首页</h1>".encode()))
    assert get(port, "/same.js")[2] == b"console.log(1)"  # 链到 site/ 里面的可以


@pytest.mark.parametrize("path", ["/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/game/../../secret.txt",
                                  "/leak.txt", "/far/outside.txt", "/nope.html", "/%00", "//etc/passwd"])
def test_nothing_outside_site_is_served(served, path):
    port, _ = served
    status, _, body = get(port, path)
    assert status == 404 and "外面" not in body.decode("utf-8", errors="replace")


def test_listing_hides_links_that_jump_out(served):
    port, _ = served
    (served[1] / "site" / "index.html").unlink()
    status, _, body = get(port, "/")
    text = body.decode()
    assert status == 200 and "game/" in text and "same.js" in text
    assert "leak.txt" not in text and "far" not in text


def test_only_reads(served):
    port, works = served
    assert get(port, "/index.html", "POST")[0] == 501
    assert get(port, "/index.html", "PUT")[0] == 501
    assert (works / "site" / "index.html").read_text(encoding="utf-8") == "<h1>首页</h1>"


def test_missing_site_folder_is_just_not_found(tmp_path):
    assert site.resolve(tmp_path / "nothing", "/") is None


def test_listing_is_a_gallery_of_works(tmp_path):
    """没有首页时给作品目录：标题、一句话取自作品的 index.html，封面是 og:image / cover.* / 里面第一张图，新的在前。"""
    root = tmp_path / "site"
    (root / "walks" / "img").mkdir(parents=True)
    (root / "walks" / "index.html").write_text(
        '<title>走过的街</title><meta name="description" content="一格一格截出来的 &amp; 街">', encoding="utf-8")
    (root / "walks" / "img" / "a.png").write_bytes(b"\x89PNG")
    (root / "clock").mkdir()
    (root / "clock" / "index.html").write_text(
        "<title>雨声时钟</title><meta property='og:image' content='shot.webp'>", encoding="utf-8")
    (root / "clock" / "shot.webp").write_bytes(b"RIFF")
    (root / "clock" / "cover.png").write_bytes(b"\x89PNG")
    (root / ".hidden").mkdir()
    (root / "draft.txt").write_text("x", encoding="utf-8")
    os.utime(root / "walks" / "index.html", (2_000_000_000, 2_000_000_000))  # walks 更新
    page = site.listing_page(root, root, "/")
    assert "<title>它的作品</title>" in page and "2 件" in page and ".hidden" not in page
    assert page.index("走过的街") < page.index("雨声时钟")
    assert "一格一格截出来的 &amp; 街" in page and 'src="walks/img/a.png"' in page
    assert 'src="clock/shot.webp"' in page  # og:image 优先于 cover.*
    assert "其他文件" in page and 'href="draft.txt"' in page
    sub = site.listing_page(root, root / "walks", "/walks/")
    assert "← 上一层" in sub and 'src="a.png"' not in sub and "img" in sub


def test_collection_entries_and_listing(tmp_path):
    root = tmp_path / "site"
    folder = root / "walks"
    entries = folder / "entries"
    entries.mkdir(parents=True)
    (folder / "about.txt").write_text(
        "title：走过的街\nlede: 横切面\nlink: map.html | 走到哪儿了\nlink: gone.html\n", encoding="utf-8")
    (folder / "map.html").write_text("地图", encoding="utf-8")
    (folder / "first.jpg").write_bytes(b"image")
    (folder / "second.png").write_bytes(b"image")
    (entries / "old.txt").write_text("date: 2020-01-01\n\n旧", encoding="utf-8")
    (entries / "new.txt").write_text(
        "TITLE：神戸\nwhere: 兵庫\nnote：27 站\ndate: 2026-11-01 11:40\n"
        "image: first.jpg | 三宮\nimage：second.png\nimage: ../../outside.jpg\n"
        "link: https://example.com/a | 外链\n\n第一行\n第二行\n\n<script>", encoding="utf-8")
    (entries / "fallback.txt").write_text("date: 某天\n", encoding="utf-8")
    os.utime(entries / "fallback.txt", (1_600_000_000, 1_600_000_000))
    info, parsed = site._collection(root, folder)
    assert info == {"title": "走过的街", "lede": "横切面", "links": [("map.html", "走到哪儿了")]}
    assert [e["name"] for e in parsed] == ["new", "fallback", "old"]
    assert parsed[1]["date"].timestamp() == 1_600_000_000
    assert parsed[0]["images"] == [("first.jpg", "三宮"), ("second.png", "")]
    page = site.collection_page(root, folder)
    assert '<p class="also"><a href="map.html">走到哪儿了</a></p>' in page
    assert '<body class="journal">' in page and 'data-count="2"' in page and "3 条 · 2020-01-01 — 2026-11-01" in page
    assert "第一行<br>第二行" in page and "&lt;script&gt;" in page and "../../outside.jpg" not in page
    listing = site.listing_page(root, root, "/")
    assert "走过的街" in listing and "横切面" in listing and "3 条" in listing
    assert 'src="walks/first.jpg"' in listing


def test_collection_index_takes_precedence(served):
    port, works = served
    folder = works / "site" / "game"
    (folder / "entries").mkdir()
    (folder / "index.html").write_text("自己的首页", encoding="utf-8")
    assert get(port, "/game/")[2].decode() == "自己的首页"
    (folder / "index.html").unlink()  # 合集没有 index.html：旧页面"回目录"的链接照样回到合集
    status, _, page = get(port, "/game/index.html")
    assert status == 200 and '<body class="journal">' in page.decode()
    assert get(port, "/pics/index.html")[0] == 404


def test_theme_route(served, tmp_path, monkeypatch):
    port, works = served
    theme = tmp_path / "theme"
    theme.mkdir()
    (theme / "site.css").write_text("body {}", encoding="utf-8")
    monkeypatch.setattr(site, "THEME", theme)
    (works / "site" / "_theme").mkdir()
    status, headers, body = get(port, "/_theme/site.css")
    assert status == 200 and body == b"body {}"
    assert headers["Content-Type"].startswith("text/css; charset=utf-8")
    assert headers["Cache-Control"] == "no-cache"
    for path in ("/_theme/../site.py", "/_theme/%2e%2e/site.py", "/_theme/.hidden", "/_theme/missing"):
        assert get(port, path)[0] == 404


def test_collection_at_off_numbers_parsing(tmp_path):
    folder = tmp_path / 'x'
    (folder / 'entries').mkdir(parents=True)
    (folder / 'entries' / 'a.txt').write_text(
        'at: 35.7101, 139.8107 | 木框\nat: 34.9671, 135.7727\nat: 坏值\nat: 47, 140\n'
        'off: 查地名\nmeters: 1030\nframes: 坏值\n', encoding='utf-8')
    entry = site._collection(tmp_path, folder)[1][0]
    assert entry['at'] == [(35.7101, 139.8107, '木框'), (34.9671, 135.7727, '')]
    assert entry['off'] == '查地名' and entry['meters'] == 1030 and 'frames' not in entry
    page = site.collection_page(tmp_path, folder)
    assert 'data-off' in page and '<p class="off">走歪了：查地名</p>' in page


def test_collection_stats(tmp_path):
    folder = tmp_path / 'x'
    entries = folder / 'entries'
    entries.mkdir(parents=True)
    (entries / 'a.txt').write_text('date: 2026-11-01\nmeters: 1030\nframes: 27\n', encoding='utf-8')
    (entries / 'b.txt').write_text('date: 2026-11-01\nmeters: 1000\n', encoding='utf-8')
    page = site.collection_page(tmp_path, folder)
    assert '<dd>2</dd><dt>条街</dt>' in page and '<dd>2.0</dd><dt>公里</dt>' in page
    assert '<dd>27</dd><dt>张格子</dt>' in page and '<dd>1</dd><dt>天</dt>' in page
    (entries / 'a.txt').write_text('date: 2026-11-01\n', encoding='utf-8')
    (entries / 'b.txt').write_text('date: 2026-11-01\n', encoding='utf-8')
    page = site.collection_page(tmp_path, folder)
    assert '公里' not in page and '张格子' not in page


def test_atlas_map_coordinates_and_regions(tmp_path):
    folder = tmp_path / 'x'
    (folder / 'entries').mkdir(parents=True)
    (folder / 'entries' / 'a.txt').write_text('title: 坂\nat: 35.7101, 139.8107 | 木框\noff:\n', encoding='utf-8')
    page = site.collection_page(tmp_path, folder, 'map')
    assert 'cx="2222.7" cy="1029.0"' in page
    regions = json.loads(html.unescape(re.search(r'data-regions="([^"]+)"', page).group(1)))
    assert list(regions) == ['全部', '关东']
    assert 'class="pin" href="./#e-a" data-entry="e-a" data-off' in page
    assert '<span class="note">木框</span>' in page and 'class="timeline"' not in page


def test_collection_without_at_has_no_views(tmp_path):
    folder = tmp_path / 'x'
    (folder / 'entries').mkdir(parents=True)
    assert 'class="views"' not in site.collection_page(tmp_path, folder)
    assert '还没有标上地方。' in site.collection_page(tmp_path, folder, 'map')


def test_collection_map_index_fallback(tmp_path):
    folder = tmp_path / 'x'
    (folder / 'entries').mkdir(parents=True)
    handler = type('H', (site.Handler,), {'root': tmp_path})
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, body = get(server.server_address[1], '/x/index.html?view=map')
        assert status == 200 and '<body class="journal map">' in body.decode()
    finally:
        server.shutdown()
        server.server_close()
