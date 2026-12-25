"""他的门：他看她工具的页面（比如牌桌）都从这里进。身体里的一个线程，和桌宠通道同一个路子。

- 页面是她的代码：工作室 tools.toml 里一个工具声明了 page（目录），门就把 /<工具名>/ 下面的请求换成那个目录里的文件，
  经工作室现成的取文件那条路（get_file）拿。只给那个目录里的，路径里带 .. 的拒掉，只认几种常见的文件格式。
  取文件不起进程、不记事件：页面隔一会儿来取局面，不往档案里刷。
- 他在页面上的操作（POST /<工具名>/<做法>，JSON）：只收这个页面自己发的（同牌桌以前的规矩：要 application/json，
  再对一遍来源），投进设备信号的队列，主线程取出来交给工作室跑那个工具声明的 door（dfy/organs/door.py）。
  这里不查规矩：规矩是她的代码的事，不作数的由她的代码照实拒。
- GET /_her：她醒着、歇着还是睡着，页面拿来写一句。
- 声明了 page 的工具从哪来：开一段会话时列的工具清单（Core.doors），一段会话里不变，同工具名片。

端口只开在宿主机本机，他的设备经 tailscale serve 连，不另设令牌（同监视器）。页面是她写的：回页面时带上
Content-Security-Policy，页面只能连这扇门自己，拉不了别处的脚本、发不了别处的请求。
认得出"是从他那台设备上这个工具的页面来的"，认不出"是不是他亲手点的"：她的页面代码能自己发操作。
"""

import json
import logging
import re
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from . import config
from . import events as ev
from .clock import Clock
from .devices import Signal, Signals
from .plugins import PluginError, file_of
from .state import State

log = logging.getLogger(__name__)

HER = "/_her"
# 页面里能给的几种文件
KINDS = {".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8", ".txt": "text/plain; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
         ".gif": "image/gif", ".woff": "font/woff", ".woff2": "font/woff2"}
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_OP = re.compile(r"[a-z][a-z0-9_-]{0,39}")


class Refused(ValueError):
    """这次请求不给：原因回给页面。"""

    def __init__(self, status: int, why: str):
        super().__init__(why)
        self.status = status


def her_now(s: State) -> str:
    """她醒着（awake）、歇着（resting）还是睡着（asleep）：睡、整理，或者旧档案里没有会话、夜里整理算睡着。"""
    mode = s.feel.mode if s.feel.on else None
    if s.session is None or s.night or mode == "sleep" or s.tidy is not None:
        return "asleep"
    return "resting" if s.rest is not None or mode == "rest" else "awake"


class Door:
    def __init__(self, signals: Signals, clock: Clock, *, host: str = config.DOOR_HOST, port: int = config.DOOR_PORT):
        self._signals = signals
        self._clock = clock
        self._host, self._port = host, port
        self._state: Callable[[], State] | None = None
        self._doors: Callable[[], dict] = dict
        self._plugins = None
        self._server: ThreadingHTTPServer | None = None

    def watch(self, state: Callable[[], State], doors: Callable[[], dict], plugins) -> None:
        """她醒没醒从哪看（身体折叠出来的状态）、哪几个工具有页面（Core.doors）、文件从哪取（工作室）。"""
        self._state, self._doors, self._plugins = state, doors, plugins

    def start(self) -> None:
        """开始听。端口占着之类起不来就抛 OSError。"""
        self._server = _server(self, self._host, self._port)
        threading.Thread(target=self._server.serve_forever, name="door", daemon=True).start()
        log.info("他的门在听 %s:%s", self._host, self.port)

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    @property
    def port(self) -> int:
        """实际听着的端口（测试用 0 让系统挑）。"""
        return self._server.server_address[1] if self._server else self._port

    # ---- 页面 ----

    def her(self) -> dict:
        if self._state is None:
            raise Refused(503, "她这边还没起来，等一下")
        return {"her": her_now(self._state())}

    def names(self) -> list[str]:
        return sorted(self._doors())

    def page(self, name: str, rest: str) -> tuple[str, bytes]:
        """/<name>/<rest> 对应的那个文件：（格式，字节）。不给的抛 Refused。"""
        place = self._doors().get(name)
        if place is None:
            raise Refused(404, "没有这个页面")
        parts = [p for p in rest.split("/")]
        if parts and parts[-1] == "":
            parts[-1] = "index.html"
        if not parts or any(p in ("", ".", "..") or "\\" in p or "\x00" in p for p in parts):
            raise Refused(404, "没有这个文件")
        kind = KINDS.get(PurePosixPath(parts[-1]).suffix.lower())
        if kind is None:
            raise Refused(404, "没有这个文件")
        if self._plugins is None:
            raise Refused(503, "工作室没接上")
        try:
            got = self._plugins.call(config.STUDIO_PLUGIN, config.STUDIO_GET, {"path": "/".join([place["page"], *parts])})
        except PluginError as e:
            raise Refused(503, "工作室这会儿连不上") from e
        if got.get("is_error"):
            raise Refused(404, "没有这个文件")
        try:
            return kind, file_of(got)
        except ValueError as e:
            raise Refused(404, "没有这个文件") from e

    # ---- 他的操作 ----

    def act(self, name: str, op: str, body: dict) -> None:
        """他在页面上的一次操作：那个工具声明了 door 才收，投进队列交给主线程。"""
        place = self._doors().get(name)
        if place is None or not place.get("door"):
            raise Refused(404, "这个页面上不能操作")
        if not _OP.fullmatch(op):
            raise Refused(404, "没有这种操作")
        self._signals.deliver(Signal(self._clock.now(), ev.DOOR, name, True, op, {"body": body}))


def _server(door: Door, host: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        timeout = config.DOOR_TIMEOUT_SECONDS

        def do_GET(self):
            path = unquote(urlsplit(self.path).path)
            if path == HER:
                self._answer(door.her)
                return
            if path == "/":
                names = door.names()
                if len(names) == 1:
                    self._redirect(f"/{names[0]}/")
                else:
                    links = "".join(f'<li><a href="/{n}/">{n}</a></li>' for n in names) or "<li>还没有页面</li>"
                    self._send(200, "text/html; charset=utf-8", f"<!doctype html><meta charset=utf-8><ul>{links}</ul>".encode())
                return
            name, _, rest = path.lstrip("/").partition("/")
            if not _NAME.fullmatch(name):
                self._send(404, "text/plain; charset=utf-8", "没有这个页面".encode())
                return
            if "/" not in path.lstrip("/"):
                self._redirect(f"/{name}/")  # 页面里的地址是相对的：要带着结尾的斜杠
                return
            try:
                kind, data = door.page(name, rest)
            except Refused as e:
                self._send(e.status, "text/plain; charset=utf-8", str(e).encode())
                return
            except Exception:
                log.exception("他的门出错")
                self._send(500, "text/plain; charset=utf-8", "门这边出错了".encode())
                return
            self._send(200, kind, data, page=kind.startswith("text/html"))

        def do_POST(self):
            name, _, op = unquote(urlsplit(self.path).path).lstrip("/").partition("/")
            if not _NAME.fullmatch(name) or not op:
                self._send(404, "text/plain; charset=utf-8", "没有这个页面".encode())
                return
            if not self._same_origin():
                self._send_json(403, {"error": "只收页面自己发的"})
                return
            if self.headers.get_content_type() != "application/json":
                self._send_json(415, {"error": "要是 application/json"})
                return
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 <= size <= config.DOOR_MAX_BODY:
                    raise ValueError("请求太大")
                body = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("要是一个 JSON 对象")
            except ValueError as e:  # json 解析错也是 ValueError
                self._send_json(400, {"error": str(e)})
                return
            self._answer(lambda: door.act(name, op, body) or {"ok": True})

        def _same_origin(self) -> bool:
            """同监视器：带了 Sec-Fetch-Site 就看它；不带的看 Origin 和 Host（经 tailscale serve 转过来的也认
            X-Forwarded-Host）；两样都没有的不是浏览器发的（curl、测试），放行。"""
            site = self.headers.get("Sec-Fetch-Site")
            if site is not None:
                return site == "same-origin"
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            return urlsplit(origin).netloc in {self.headers.get("Host"), self.headers.get("X-Forwarded-Host")} - {None}

        def _answer(self, make: Callable[[], dict]) -> None:
            try:
                data = make()
            except Refused as e:
                self._send_json(e.status, {"error": str(e)})
                return
            except Exception:
                log.exception("他的门出错")
                self._send_json(500, {"error": "门这边出错了"})
                return
            self._send_json(200, data)

        def _redirect(self, to: str) -> None:
            self.send_response(302)
            self.send_header("Location", to)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send_json(self, status: int, data: dict) -> None:
            self._send(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode())

        def _send(self, status: int, kind: str, content: bytes, page: bool = False) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if page:
                self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, format, *args):
            pass  # 页面一直在取局面，不往日志里刷屏

    return ThreadingHTTPServer((host, port), Handler)
