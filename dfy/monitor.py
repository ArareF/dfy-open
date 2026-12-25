"""状态监视器（第 15 节）：网页，像病房里的生命体征仪。

    python -m dfy.monitor   # 监听 DFY_MONITOR_HOST（默认 127.0.0.1）的 MONITOR_PORT

生命体征只看它活着没、在干什么、身体出没出问题，不看它在想什么：那部分不上页面（决定理由、愿望、心情、
见闻、对话内容、会话里的思考和正文），只出现活动类型、时间、计数和故障的说法。
内核（boot 带 body=core）报在场（做事、歇、睡、整理、病了）、三根指针、最近几次到头和下一次心跳；
时间轴另画体力、精力的走势和到头的那几下。旧档案照样能看：清醒期（awake）按会话健康、旧身体（v2）按心跳和下一跳。
整个监视器对数据目录纯只读，不写事件表、不留痕、不告知她。

跑在单独的容器里（compose.yaml 的 monitor）：身体卡死或崩了，它还在，才能告诉你身体挂了。
"""

import json
import logging
import os
import re
import shutil
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import config
from .balance import Balances
from .clock import Clock, RealClock
from .monitor_days import Days as Days, _kind as _kind, _names as _names
from .monitor_keep import Keep
from .vitals import Vitals, studio_site as studio_site

PAGE = Path(__file__).resolve().parent / "monitor.html"
# 页面和手机摘要页上她的那一块（11-28）：屋里那几种样子各一张近景（<样子>_day / _night.webp，样子是 labels.SCENES），
# 联系不上、病了时是房子外面（house_day / house_night），外加头像。图在美术仓库的 recipes/ui/house_modern/nooks/ 出，
# 客户端不进镜像，所以放在这里。她在干什么画成哪种样子跟客户端的屋里同一份（labels.scene_of），随报告给（activity.scene）。
# 页面首屏的圆体字（rounded_bold / rounded_heavy.woff，资源圆体的常用字子集，美术仓库 tools/fonts/ 出）也放在这里
PET = Path(__file__).resolve().parent / "monitor_pet"
_PET_ROUTE = "/pet/"
_PET_FILE = re.compile(r"[a-z]+(_[a-z]+)?\.(webp|woff)")
_PET_KIND = {".webp": "image/webp", ".woff": "font/woff"}
_TIMEOUT = 10  # 秒：一个连接读写卡住这么久就断开，不让慢连接一直占着线程
_RELEASE_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")  # 发布目录里给的文件名：不带路径、不以点开头


def serve(vitals: Vitals | Keep, clock: Clock, host: str, port: int,
          releases: Path = config.CLIENT_RELEASE_DIR) -> ThreadingHTTPServer:
    page = PAGE.read_bytes()

    class Handler(BaseHTTPRequestHandler):
        timeout = _TIMEOUT

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/":
                self._send(200, "text/html; charset=utf-8", page)
            elif url.path == "/api/vitals":
                self._json(lambda: vitals.report(clock.now()), "拼生命体征时出错")
            elif url.path == "/api/days":
                # /api/days?to=2026-10-24&n=14：to 往前 n 天的时间轴
                q = parse_qs(url.query)
                try:
                    to = date.fromisoformat(q["to"][0])
                    n = int(q.get("n", [config.MONITOR_DAYS])[0])
                except (KeyError, ValueError):
                    self._send_json(400, {"error": "要 to=年-月-日，n 是天数"})
                    return
                self._json(lambda: vitals.history(to, n, clock.now()), "拼时间轴时出错")
            elif url.path.startswith(config.CLIENT_RELEASE_ROUTE):
                self._release(url.path[len(config.CLIENT_RELEASE_ROUTE):])
            elif url.path.startswith(_PET_ROUTE):
                self._pet(url.path[len(_PET_ROUTE):])
            else:
                self._send(404, "text/plain; charset=utf-8", "没有这个页面".encode())

        def _pet(self, name: str) -> None:
            """她的静帧和首屏的字体：只给目录里直接放着的 .webp、.woff；它们不会变，让浏览器留一天。"""
            path = PET / name
            if not _PET_FILE.fullmatch(name) or not path.is_file():
                self._send(404, "text/plain; charset=utf-8", "没有这个文件".encode())
                return
            content = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", _PET_KIND[path.suffix])
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(content)

        def _release(self, name: str) -> None:
            """桌宠客户端的发布目录：只给目录里直接放着的文件，原样流出去（安装包上百 MB，不整个读进内存）。"""
            path = releases / name
            if not _RELEASE_FILE.fullmatch(name) or not path.is_file():
                self._send(404, "text/plain; charset=utf-8", "没有这个文件".encode())
                return
            kind = "application/json; charset=utf-8" if name.endswith(".json") else "application/octet-stream"
            with path.open("rb") as f:
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(os.fstat(f.fileno()).st_size))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                shutil.copyfileobj(f, self.wfile)

        def _json(self, make, what: str) -> None:
            try:
                data = make()
            except FileNotFoundError as e:  # 正在从头折档案（dfy/monitor_keep.py）
                self._send_json(503, {"error": str(e)})
                return
            except Exception:
                logging.getLogger(__name__).exception(what)
                self._send_json(500, {"error": "monitor"})
                return
            self._send_json(200, data)

        def _send_json(self, status: int, data: dict) -> None:
            self._send(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode())

        def _send(self, status: int, kind: str, content: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, format, *args):
            pass  # 页面每 15 秒刷一次，不往日志里刷屏

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    host = os.environ.get("DFY_MONITOR_HOST", "127.0.0.1")
    balances = Balances(os.environ.get("DEEPSEEK_API_KEY", ""), os.environ.get("OPENROUTER_API_KEY", ""),
                        os.environ.get(config.XAI_MANAGEMENT_KEY_ENV, ""))
    clock, cache = RealClock(), os.environ.get("DFY_MONITOR_CACHE", "")
    keep = Keep(lambda: Vitals(config.DB_PATH, balances=balances), clock, Path(cache) / "fold.pickle" if cache else None)
    threading.Thread(target=keep.run, args=(threading.Event(),), daemon=True).start()
    server = serve(keep, clock, host, config.MONITOR_PORT)
    logging.getLogger(__name__).info("状态监视器在 http://%s:%s", host, config.MONITOR_PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
