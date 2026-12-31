"""监视器的网页：登一次记住，只能看。客户端的新版也从这儿发。"""
import hashlib
import hmac
import json
import math
import mimetypes
import os
import shutil
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .. import config
from .read import Reader
from .feed import midnight

STATIC = Path(__file__).parent / "static"


def publish(root, kind, version, source):
    """放上一个新版客户端，旧的删掉。kind 是 desktop 或 phone。"""
    root.mkdir(parents=True, exist_ok=True)
    new = root / f"{kind}-{version}{source.suffix}"
    shutil.copyfile(source, new.with_suffix(".part"))
    new.with_suffix(".part").replace(new)
    for old in root.glob(f"{kind}-*"):
        if old != new:
            old.unlink()


def busy():
    """这台机器忙不忙：最近一分钟平均几个核在忙，占百分之几。"""
    load, cores = float(Path("/proc/loadavg").read_text().split()[0]), Path("/proc/stat").read_text().count("\ncpu")
    return round(load / cores * 100)


def memory():
    values = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
    return {"memory_free": int(values["MemAvailable"].split()[0]) * 1024,
            "memory_total": int(values["MemTotal"].split()[0]) * 1024}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, data, token, clock, busy=busy, memory=memory):
        self.data, self.token, self.clock, self.busy = data, token.encode(), clock, busy
        self.memory = memory
        super().__init__(address, Handler)

    def sign(self, value):
        return hmac.new(self.token, value.encode(), hashlib.sha256).hexdigest()


class Handler(BaseHTTPRequestHandler):
    timeout = config.MONITOR_SOCKET_SECONDS

    def log_message(self, *args):
        pass  # 看过不留痕迹

    def begin_reply(self, status, length, mime, **headers):
        self.send_response(status)
        for name, value in ({"Content-Type": mime, "Content-Length": length, "Cache-Control": "no-store"} | headers).items():
            self.send_header(name.replace("_", "-"), str(value))
        self.end_headers()

    def reply(self, status, body=b"", mime="text/html; charset=utf-8", **headers):
        self.begin_reply(status, len(body), mime, **headers)
        self.wfile.write(body)

    def json(self, value):
        self.reply(200, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def known(self):
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("monitor")
        since, _, signature = cookie.value.partition(".") if cookie else ("", "", "")
        return hmac.compare_digest(signature.encode(), self.server.sign(since).encode()) and \
            self.server.clock.now() - int(since) < config.MONITOR_COOKIE_SECONDS

    def do_POST(self):
        length = min(int(self.headers.get("Content-Length", 0)), config.MONITOR_FORM_BYTES)
        token = parse_qs(self.rfile.read(length).decode(errors="replace")).get("token", [""])[0]
        if self.path != "/login" or not hmac.compare_digest(token.encode(), self.server.token):
            page = (STATIC / "login.html").read_text(encoding="utf-8")
            return self.reply(401, page.replace("<!--wrong-->", '<p role="alert">令牌不对</p>').encode())
        since = str(int(self.server.clock.now()))
        self.reply(303, Location="/", Set_Cookie=f"monitor={since}.{self.server.sign(since)}; Path=/; HttpOnly; "
                                                 f"SameSite=Strict; Max-Age={config.MONITOR_COOKIE_SECONDS}")

    def do_GET(self):
        url = urlsplit(self.path)
        folder, _, name = unquote(url.path).strip("/").partition("/")
        if folder == "client":
            self.client(name, parse_qs(url.query))
        elif folder == "static":
            self.file(STATIC, name)
        elif not self.known():
            self.file(STATIC, "login.html") if not folder else self.reply(401)
        elif not folder:
            self.file(STATIC, "index.html")
        elif url.path in ("/api/status", "/api/bill"):
            now = self.server.clock.now()
            reader = Reader(self.server.data / "dfy.sqlite3")
            try:
                selected = float(parse_qs(url.query).get("day", [midnight(now)])[0])
                if not math.isfinite(selected) or not 0 <= selected <= midnight(now) or midnight(selected) != selected:
                    raise ValueError
                if url.path == "/api/status" and selected < reader.earliest(now):
                    raise ValueError
            except ValueError:
                reader.close()
                return self.reply(400, "这一天没有记录。".encode())
            try:
                if url.path == "/api/bill":
                    return self.json(reader.bill(now, selected))
                disk = shutil.disk_usage(self.server.data)
                self.json(reader.snapshot(now, selected) | {
                    "host": {"cpu": self.server.busy(), "disk_free": disk.free, "disk_total": disk.total,
                             **self.server.memory()}})
            finally:
                reader.close()
        else:
            self.reply(404)

    def file(self, folder, name):
        path = (folder / name).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            return self.reply(404)
        # 分块写出，让套接字超时只限制单次写入，慢网下载整包可以超过十秒。
        with path.open("rb") as source:
            self.begin_reply(200, os.fstat(source.fileno()).st_size, mimetypes.guess_type(path)[0] or "application/octet-stream")
            shutil.copyfileobj(source, self.wfile)

    def client(self, name, query):
        folder = self.server.data / "client"
        if name != "latest.json":
            return self.file(folder, name)
        kind = query.get("kind", [""])[0]
        have = [p for p in folder.glob("*") if p.name.startswith(f"{kind}-") and p.suffix != ".part"]
        if not have:
            return self.reply(404)
        self.json({"version": have[0].stem.removeprefix(f"{kind}-"), "file": have[0].name})
