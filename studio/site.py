"""作品展示页（设计文档第 5、14 节）：把作品目录里 site/ 下的东西按静态文件给他的浏览器看。只读，只给他看。

compose.yaml 的 studio_site：以 nobody 跑、只读挂作品目录，不连 studio_inner、不挂身体数据；端口只开在服务器本机
（127.0.0.1:8081），他的设备经 Tailscale 看（服务器上执行一次 sudo tailscale serve --bg --https=8443 8081）。

只认 GET / HEAD。路径解析（连同符号链接）以后必须还在 site/ 里：../ 穿越、指到 site/ 外面的链接都当没有。
目录给 index.html，没有就给一张作品目录页（listing_page）：每个作品一张卡片，标题和一句话取自它的
index.html（<title>、<meta name="description">），封面是 og:image、cover.* 或里面的第一张图，新的在前。只用标准库。

作品目录里有 entries/、没有 index.html 时渲染成合集页（collection_page）：一条一个 entries/*.txt，新的在前（手册里有格式）。
样式和脚本在 studio/theme/，经 /_theme/<文件名> 给，优先于作品目录。

    python -m studio.site    # STUDIO_SITE_ROOT（默认 /works/site）、STUDIO_SITE_PORT（默认 8081）
"""

import html
import json
import math
import mimetypes
import os
import re
import shutil
import sys
from itertools import groupby
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .localpath import open_regular

ROOT = Path(os.environ.get("STUDIO_SITE_ROOT", "/works/site"))
THEME = Path(__file__).parent / "theme"
ENTRY_BYTES = 64 * 1024
MAX_ENTRIES = 2000
PORT = int(os.environ.get("STUDIO_SITE_PORT", "8081"))
TIMEOUT = 20  # 秒：一个连接卡住这么久就断开
CHUNK = 64 * 1024
HEAD_BYTES = 64 * 1024  # 作品的 index.html 只读开头这么多，找标题、一句话和封面
IMAGES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".avif")
# 海岸线底图的投影范围和地区经纬度框。
LON_MIN, LON_MAX, LAT_MIN, LAT_MAX = 113, 146, 21, 46
MAP_SCALE = 100
MAP_COS = math.cos(math.radians(34))
REGIONS = {"关东": (139.0, 140.5, 35.0, 36.2), "关西": (134.9, 136.3, 34.3, 35.4),
           "中国四国": (132.0, 134.9, 33.4, 35.3), "九州": (129.4, 132.1, 30.9, 34.1),
           "北海道": (139.3, 146.0, 41.3, 45.6), "台湾": (119.8, 122.2, 21.8, 25.4),
           "香港": (113.8, 114.5, 22.1, 22.6)}
MAP_MARGIN, MAP_MIN_WIDTH, PIN_RADIUS = 0.15, 300, 6
TZ = timezone(timedelta(hours=9))  # 它的生活时区

_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_META = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")


def resolve(root: Path, url_path: str) -> Path | None:
    """网址里的路径 → site/ 里的文件或目录；出了 site/（穿越、符号链接指到外面）、不存在都是 None。"""
    path = unquote(urlsplit(url_path).path)
    return None if "\x00" in path else inside(root, Path(path.lstrip("/")))


def _site_base(root: Path) -> Path:
    return root.parent.resolve() / root.name


def inside(root: Path, rel: Path) -> Path | None:
    try:
        base = _site_base(root)
        target = (base / rel).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if target != base and not target.is_relative_to(base):
        return None
    return target


def _meta(head: str, key: str) -> str:
    """<meta name|property=key content=...> 的 content。"""
    for tag in _META.findall(head):
        attrs = {m[0].lower(): m[1] or m[2] or m[3] for m in _ATTR.findall(tag)}
        if key in (attrs.get("name", "").lower(), attrs.get("property", "").lower()):
            return attrs.get("content", "")
    return ""


def _clean(text: str, limit: int) -> str:
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", "", text)).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _is_image(p: Path) -> bool:
    return p.suffix.lower() in IMAGES and p.is_file()


def _children(root: Path, folder: Path) -> list[Path]:
    """folder 里看得见的：不是点开头的、解析以后还在 site/ 里的（链到外面的不列）。"""
    base = root.resolve()
    try:
        names = sorted(folder.iterdir())
    except OSError:
        return []
    return [p for p in names if not p.name.startswith(".") and inside(root, p.relative_to(base)) is not None]


def _work(root: Path, d: Path) -> dict:
    """一个作品目录：标题、一句话、封面（相对 d 的路径）、最后改动的时间。"""
    index = inside(root, d.absolute() / "index.html")
    if (index is None or not index.is_file()) and _has_entries(root, d):
        info, entries = _collection(root, d)
        latest = entries[0] if entries else None
        return {"title": info.get("title") or d.name, "desc": info.get("lede", ""),
                "cover": latest["images"][0][0] if latest and latest["images"] else "",
                "mtime": latest["date"].timestamp() if latest else d.stat().st_mtime,  # 合集按最新一条走的时间，不按目录被动过
                "count": len(entries)}
    title = desc = cover = ""
    mtime = d.stat().st_mtime
    if index is not None and index.is_file():
        try:
            with open_regular(_site_base(root), index) as f:
                mtime = max(mtime, os.fstat(f.fileno()).st_mtime)
                head = f.read(HEAD_BYTES).decode("utf-8", errors="replace")
        except OSError:
            head = ""
        m = _TITLE.search(head)
        title = _clean(m.group(1), 60) if m else ""
        desc = _clean(_meta(head, "description") or _meta(head, "og:description"), 120)
        og = unquote(_meta(head, "og:image").strip())
        if og and "://" not in og and not og.startswith(("/", "data:")):
            target = inside(root, (d / og).relative_to(root.resolve()))
            if target is not None and _is_image(target):
                cover = og
    if not cover:
        kids = _children(root, d)
        first = [p for p in kids if p.stem.lower() == "cover" and _is_image(p)] or [p for p in kids if _is_image(p)]
        if not first:  # 图放在下一层（img/、photos/ 这样）的也认
            first = [q for p in kids if p.is_dir() for q in _children(root, p)[:200] if _is_image(q)][:1]
        if first:
            cover = first[0].relative_to(d).as_posix()
    return {"title": title or d.name, "desc": desc, "cover": cover, "mtime": mtime}


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%m-%d %H:%M")


def _read_entry(root: Path, path: Path) -> tuple[dict, str]:
    target = inside(root, path.absolute())
    if target is None:
        return {}, ""
    try:
        with open_regular(_site_base(root), target) as f:
            text = f.read(ENTRY_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return {}, ""
    lines = text.splitlines()
    headers = {}
    end = 0
    for end, line in enumerate(lines):
        if not line.strip():
            end += 1
            break
        match = re.match(r"^([^:：]+)[:：]\s*(.*)$", line)
        if match:
            key, value = match.group(1).strip().lower(), match.group(2).strip()
            headers.setdefault(key, []).append(value)
    else:
        end = len(lines)
    return headers, "\n".join(lines[end:]).strip()


def _refs(root: Path, folder: Path, headers: dict, key: str) -> list[tuple[str, str]]:
    """image / link 行 → [(路径, 说明)]：路径相对作品目录，出了 site/、不存在（image 不是图）的丢掉；link 还认外链。"""
    result = []
    for item in headers.get(key, []):
        name, _, label = item.partition("|")
        name, label = name.strip(), label.strip()
        if key == "link" and name.startswith(("http://", "https://")):
            result.append((name, label))
        elif name and "\x00" not in name and not Path(name).is_absolute():
            target = inside(root, folder.relative_to(root.resolve()) / name)
            if target is not None and (key != "image" or _is_image(target)):
                result.append((name, label))
    return result


def _has_entries(root: Path, folder: Path) -> bool:
    entries = inside(root, folder.absolute() / "entries")
    return entries is not None and entries.is_dir()


def _collection(root: Path, folder: Path) -> tuple[dict, list]:
    about, _ = _read_entry(root, folder / "about.txt")
    info = {key: values[-1] for key, values in about.items() if key in ("title", "lede")}
    info["links"] = _refs(root, folder, about, "link")  # 合集之外单独写的页（地图、长文），标题下一行入口
    entries = []
    entry_dir = inside(root, folder.absolute() / "entries")
    if entry_dir is None or not entry_dir.is_dir():
        return info, entries
    paths = [p for p in _children(root, entry_dir) if p.is_file() and p.suffix == ".txt"][-MAX_ENTRIES:]  # 文件名一般以日期开头，超了留新的
    for path in paths:
        headers, words = _read_entry(root, path)

        def value(key):
            return headers.get(key, [""])[-1]

        raw_date = value("date")
        has_time = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", raw_date))
        try:
            if not has_time and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
                raise ValueError
            date = datetime.strptime(raw_date, "%Y-%m-%d %H:%M" if has_time else "%Y-%m-%d").replace(tzinfo=TZ)
        except ValueError:
            date = datetime.fromtimestamp(path.stat().st_mtime, TZ)
            has_time = True
        points = []
        for item in headers.get("at", []):
            coords, _, label = item.partition("|")
            try:
                lat, lon = (float(part.strip()) for part in coords.split(","))
            except ValueError:
                continue
            if LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX:
                points.append((lat, lon, label.strip()))
        numbers = {}
        for key in ("meters", "frames"):
            try:
                numbers[key] = int(value(key))
            except ValueError:
                pass
        entries.append({"name": path.stem, "title": value("title") or path.stem, "where": value("where"),
                        "note": value("note"), "date": date, "has_time": has_time, "words": words,
                        "images": _refs(root, folder, headers, "image"), "links": _refs(root, folder, headers, "link"),
                        "at": points, "off": value("off") if "off" in headers else None, **numbers})
    entries.sort(key=lambda e: (e["date"], e["name"]), reverse=True)
    return info, entries


def _url(value: str) -> str:
    safe = "/:?#&=@+" if value.startswith(("http://", "https://")) else "/"
    return html.escape(quote(value, safe=safe))


def _document(title: str, kind: str, content: str) -> str:
    return ('<!doctype html><html lang="zh"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(title)}</title><link rel="stylesheet" href="/_theme/site.css">'
            f'</head><body class="{kind}">{content}<script src="/_theme/site.js" defer></script></body></html>')


def _card(href: str, title: str, desc: str, cover: str, mtime: float, count: int | None) -> str:
    pic = (f'<div class="cover"><img src="{_url(cover)}" alt="" loading="lazy"></div>' if cover
           else f'<div class="cover blank"><span>{html.escape(title[:1])}</span></div>')
    return (f'<a class="work" href="{_url(href)}">{pic}<div class="label"><h2>{html.escape(title)}</h2>'
            + (f'<p class="desc">{html.escape(desc)}</p>' if desc else "")
            + f'<p class="meta"><time>{_when(mtime)}</time>'
            + (f'<span class="n">{count} 条</span>' if count is not None else "") + '</p></div></a>')


def listing_page(root: Path, folder: Path, url: str) -> str:
    """没有 index.html 的目录：作品一张张卡片（子目录、图片），新的在前；别的文件列在后面。"""
    cards, files = [], []
    for p in _children(root, folder):
        if p.is_dir():
            w = _work(root, p)
            href = p.name + "/"
            cards.append((w["mtime"], href, w["title"], w["desc"], href + w["cover"] if w["cover"] else "", w.get("count")))
        elif _is_image(p):
            cards.append((p.stat().st_mtime, p.name, p.name, "", p.name, None))
        else:
            files.append(p.name)
    cards.sort(key=lambda c: -c[0])
    top = url.strip("/") == ""
    heading = "它的作品" if top else unquote(url).strip("/").split("/")[-1]
    up = "" if top else '<a class="up" href="../">← 上一层</a>'
    lede = '<p class="lede">它在工作室里做的东西，新的在前</p>' if top else ""
    body = ('<div class="works">' + "".join(_card(h, t, d, c, m, n) for m, h, t, d, c, n in cards) + "</div>") if cards else ""
    if files:
        body += '<h2 class="files-head">其他文件</h2><ul class="files">' + "".join(
            f'<li><a href="{_url(n)}">{html.escape(n)}</a></li>' for n in files) + "</ul>"
    body = body or '<p class="empty">这里还没有东西。</p>'
    return _document(heading, "index", f'<header class="masthead">{up}<h1>{html.escape(heading)}</h1>{lede}'
                     f'<p class="tally">{len(cards)} 件</p></header><main>{body}</main>')


def collection_page(root: Path, folder: Path, view: str = "time") -> str:
    info, entries = _collection(root, folder)
    title = info.get("title") or folder.name
    lede = f'<p class="lede">{html.escape(info["lede"])}</p>' if info.get("lede") else ""
    lede += ('<p class="also">' + "".join(f'<a href="{_url(p)}">{html.escape(label or p)}</a>' for p, label in info["links"])
             + "</p>") if info["links"] else ""
    tally = f'{len(entries)} 条'
    if entries:
        fmt = "%Y-%m-%d" if entries[0]["date"].year != entries[-1]["date"].year else "%m-%d"
        tally += f' · {entries[-1]["date"].strftime(fmt)} — {entries[0]["date"].strftime(fmt)}'
    points = [(e, lat, lon, label) for e in entries for lat, lon, label in e["at"]]
    current_time = ' aria-current="page"' if view != "map" else ''
    current_map = ' aria-current="page"' if view == "map" else ''
    views = (f'<nav class="views"><a href="./"{current_time}>按走的顺序</a>'
             f'<a href="./?view=map"{current_map}>按去过的地方</a></nav>') if points else ""
    stats = [(str(len(entries)), "条街")]
    for key, label in (("meters", "公里"), ("frames", "张格子")):
        values = [e[key] for e in entries if key in e]
        if values:
            total = sum(values)
            stats.append((f'{total / 1000:.1f}' if key == "meters" else str(total), label))
    stats.append((str(len({e["date"].date() for e in entries})), "天"))
    stats_html = '<dl class="stats">' + ''.join(f'<div><dd>{number}</dd><dt>{label}</dt></div>' for number, label in stats) + '</dl>'
    timeline = []
    for day, group in groupby(entries, key=lambda e: e["date"].date()):
        links = "".join(f'<li><a href="#e-{_url(e["name"])}">{html.escape(e["title"])}</a></li>' for e in group)
        timeline.append(f'<li class="day"><span class="date">{day.strftime("%m-%d")}</span><ol>{links}</ol></li>')
    articles = []
    for n, e in enumerate(entries):
        load = "eager" if n == 0 else "lazy"  # 首屏那条直接加载
        dt = e["date"].strftime("%Y-%m-%dT%H:%M")
        shown = e["date"].strftime("%m-%d %H:%M" if e["has_time"] else "%m-%d")
        shots = "".join(f'<a class="shot" href="{_url(p)}"><img src="{_url(p)}" alt="{html.escape(label)}" loading="{load}"></a>' for p, label in e["images"])
        where = html.escape(e["where"])
        note = f'<span class="note">{html.escape(e["note"])}</span>' if e["note"] else ""
        location = f'<p class="where">{where}{note}</p>' if where or note else ""
        paragraphs = re.split(r"\n\s*\n", e["words"]) if e["words"] else []
        words = '<div class="words">' + "".join('<p>' + '<br>'.join(html.escape(line) for line in p.split("\n")) + '</p>' for p in paragraphs) + '</div>' if paragraphs else ""
        links = '<p class="links">' + "".join(f'<a href="{_url(p)}">{html.escape(label or p)}</a>' for p, label in e["links"]) + '</p>' if e["links"] else ""
        off = (f'<p class="off">走歪了：{html.escape(e["off"])}</p>' if e["off"] else '<p class="off">走歪了</p>') if e["off"] is not None else ""
        off_attr = ' data-off' if e["off"] is not None else ""
        articles.append(f'<article class="entry" id="e-{_url(e["name"])}" data-date="{dt}"{off_attr}>'
                        f'<div class="shots" data-count="{len(e["images"])}">{shots}</div><div class="caption">'
                        f'<time datetime="{dt}">{shown}</time><h2>{html.escape(e["title"])}</h2>'
                        f'{location}{off}{words}{links}</div></article>')
    if view == "map":
        main = _atlas(entries, points)
    else:
        main = (f'<nav class="timeline" aria-label="按走的顺序"><ol>{"".join(timeline)}</ol></nav>'
                '<main class="entries">' + ("".join(articles) or '<p class="empty">这里还没有东西。</p>') + '</main>')
    content = (f'<header class="masthead"><a class="up" href="../">← 它的作品</a><h1>{html.escape(title)}</h1>'
               f'{lede}{views}{stats_html}<p class="tally">{tally}</p></header>{main}'
               '<footer class="colophon"><a href="../">← 它的作品</a></footer>')
    return _document(title, "journal map" if view == "map" else "journal", content)


def _atlas(entries: list, points: list) -> str:
    if not points:
        return '<main class="atlas-page"><p class="empty">还没有标上地方。</p></main>'
    def project(lat, lon):
        return (lon - LON_MIN) * MAP_COS * MAP_SCALE, (LAT_MAX - lat) * MAP_SCALE

    coords = [project(lat, lon) for _, lat, lon, _ in points]
    xs, ys = zip(*coords)
    width = max((max(xs) - min(xs)) * (1 + 2 * MAP_MARGIN), MAP_MIN_WIDTH)
    height = max((max(ys) - min(ys)) * (1 + 2 * MAP_MARGIN), MAP_MIN_WIDTH)
    regions = {"全部": [round((min(xs) + max(xs) - width) / 2, 1), round((min(ys) + max(ys) - height) / 2, 1), round(width, 1), round(height, 1)]}
    for name, (west, east, south, north) in REGIONS.items():
        if any(west <= lon <= east and south <= lat <= north for _, lat, lon, _ in points):
            x, y = project(north, west)
            x2, y2 = project(south, east)
            regions[name] = [round(x, 1), round(y, 1), round(x2 - x, 1), round(y2 - y, 1)]
    pins = []
    for (e, _, _, label), (x, y) in zip(points, coords):
        entry = 'e-' + _url(e["name"])
        off = ' data-off' if e["off"] is not None else ''
        title = html.escape(e["title"] + (f' · {label}' if label else ''))
        pins.append(f'<a class="pin" href="./#{entry}" data-entry="{entry}"{off}><circle cx="{x:.1f}" cy="{y:.1f}" r="{PIN_RADIUS}"/><title>{title}</title></a>')
    places = []
    for e in entries:
        if e["at"]:
            entry = 'e-' + _url(e["name"])
            off = ' data-off' if e["off"] is not None else ''
            places.append(f'<li data-entry="{entry}"{off}><a href="./#{entry}"><time>{e["date"].strftime("%m-%d")}</time><span class="t">{html.escape(e["title"])}</span></a><span class="where">{html.escape(e["where"])}</span><span class="note">{html.escape(e["at"][0][2])}</span></li>')
    data = html.escape(json.dumps(regions, ensure_ascii=False), quote=True)
    box = ' '.join(str(n) for n in regions["全部"])
    return (f'<main class="atlas-page"><figure class="atlas" data-regions="{data}"><svg viewBox="{box}" role="img" aria-label="走过的地方">'
            f'<use class="land" href="/_theme/coast.svg#land"/><g class="pins">{"".join(pins)}</g></svg></figure>'
            f'<ol class="places">{"".join(places)}</ol></main>')


class Handler(BaseHTTPRequestHandler):
    server_version = "studio-site"
    sys_version = ""
    timeout = TIMEOUT
    root = ROOT

    def do_HEAD(self):
        self._serve(body=False)

    def do_GET(self):
        self._serve(body=True)

    def _serve(self, body: bool) -> None:
        parsed = urlsplit(self.path)
        url = parsed.path
        view = "map" if "map" in parse_qs(parsed.query).get("view", []) else "time"
        decoded = unquote(url)
        if decoded == "/_theme" or decoded.startswith("/_theme/"):
            name = decoded[len("/_theme/"):]
            target = inside(THEME, Path(name)) if name and "\x00" not in name and not name.startswith(".") and "/" not in name and "\\" not in name else None
        else:
            target = resolve(self.root, url)
        if target is not None and target.is_dir():
            if not url.endswith("/"):
                self.send_response(HTTPStatus.MOVED_PERMANENTLY)
                self.send_header("Location", url + "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            index = resolve(self.root, url + "index.html")
            if index is None or not index.is_file():
                page = (collection_page(self.root, target, view) if _has_entries(self.root, target)
                        else listing_page(self.root, target, url))
                return self._send(HTTPStatus.OK, "text/html; charset=utf-8", page.encode(), body)
            target = index
        if target is None and url.endswith("/index.html"):  # 合集没有 index.html，旧页面里"回目录"的链接照样回到合集
            folder = resolve(self.root, url[:-len("index.html")])
            if folder is not None and _has_entries(self.root, folder):
                return self._send(HTTPStatus.OK, "text/html; charset=utf-8", collection_page(self.root, folder, view).encode(), body)
        if target is None or not target.is_file():
            return self._text(HTTPStatus.NOT_FOUND, "没有这一页。", body)
        try:
            root = THEME if decoded == "/_theme" or decoded.startswith("/_theme/") else self.root
            f = open_regular(_site_base(root), target)
        except OSError:
            return self._text(HTTPStatus.NOT_FOUND, "这一页读不了。", body)
        with f:
            size = os.fstat(f.fileno()).st_size
            kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if kind.startswith("text/") or kind in ("application/javascript", "application/json", "image/svg+xml"):
                kind += "; charset=utf-8"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(size))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if body:
                shutil.copyfileobj(f, self.wfile, CHUNK)

    def _text(self, status: HTTPStatus, text: str, body: bool) -> None:
        self._send(status, "text/plain; charset=utf-8", text.encode(), body)

    def _send(self, status: HTTPStatus, kind: str, data: bytes, body: bool) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if body:
            self.wfile.write(data)

    def log_message(self, format, *args):  # 访问记录只打到容器日志
        sys.stderr.write("%s %s\n" % (self.address_string(), format % args))


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    print(f"作品展示页：{ROOT} → :{PORT}", file=sys.stderr)
    server.serve_forever()


if __name__ == "__main__":
    main()
