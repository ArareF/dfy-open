import ctypes
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import subprocess
import sys
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
WEB = ROOT / '画板'
BOARDS = ROOT / '架构'  # 一个 json 一份图，文件名就是图的名字
FIRST = '新架构'
EDGE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
NEW = WEB / '新图.json'
LOCK = threading.Lock()


class Pages:
    """开着几个页面。页面开着就一直连着 /api/alive，关了就断。

    不看 Edge 的进程：双击打开时 Edge 会自己重启一次，原来的进程马上就结束。
    """
    count = 0
    left_at = 0.0


def board_names():
    names = sorted(p.stem for p in BOARDS.glob('*.json') if p.stem != FIRST)
    return [FIRST, *names]


def page_stamp():
    """界面的文件、图的名单，哪个变了这个值就变，页面看到变了就自己刷新。"""
    files = [f'{p.name} {p.stat().st_mtime_ns}' for p in sorted(WEB.iterdir())]
    return hashlib.sha256('\n'.join(files + board_names()).encode('utf-8')).hexdigest()


def write_board(which, board):
    BOARDS.mkdir(parents=True, exist_ok=True)
    content = (json.dumps(board, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=BOARDS, delete=False) as f:
            name = f.name
            f.write(content)
        os.replace(name, BOARDS / f'{which}.json')
    finally:
        if name and os.path.exists(name):
            os.unlink(name)
    return content


def read_board(which):
    path = BOARDS / f'{which}.json'
    if not path.exists():
        write_board(which, json.loads(NEW.read_text(encoding='utf-8')))
    content = path.read_bytes()
    return hashlib.sha256(content).hexdigest(), json.loads(content)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB), **kwargs)

    def log_message(self, format, *args):
        if sys.stderr is not None:
            super().log_message(format, *args)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def allowed(self):
        host = self.headers.get('Host')
        origin = self.headers.get('Origin')
        if host not in ('127.0.0.1:8737', 'localhost:8737') or (origin and origin not in ('http://127.0.0.1:8737', 'http://localhost:8737')):
            self.send_error(403)
            return False
        return True

    def respond(self, code, value):
        body = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def which(self):
        """地址里点名要的是哪份图；没有这一份就回 404。"""
        name = parse_qs(urlsplit(self.path).query).get('name', [FIRST])[0]
        if name in board_names():
            return name
        self.send_error(404)

    def do_GET(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        if path == '/api/boards':
            self.respond(200, board_names())
        elif path == '/api/board':
            name = self.which()
            if name is None:
                return
            with LOCK:
                version, board = read_board(name)
            self.respond(200, {'version': version, 'board': board})
        elif path == '/api/alive':
            self.stay()
        else:
            super().do_GET()

    def stay(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        with LOCK:
            Pages.count += 1
        try:
            while True:
                self.wfile.write(f'data: {page_stamp()}\n\n'.encode())
                time.sleep(1)
        except OSError:
            pass
        finally:
            with LOCK:
                Pages.count -= 1
                Pages.left_at = time.monotonic()

    def do_PUT(self):
        if not self.allowed():
            return
        if urlsplit(self.path).path != '/api/board':
            self.send_error(404)
            return
        name = self.which()
        if name is None:
            return
        try:
            data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            with LOCK:
                version, _ = read_board(name)
                if data['version'] != version:
                    self.respond(409, {'version': version})
                    return
                content = write_board(name, data['board'])
            self.respond(200, {'version': hashlib.sha256(content).hexdigest()})
        except (ValueError, KeyError, TypeError):
            self.send_error(400)


class Server(ThreadingHTTPServer):
    # Windows 上默认的 True 会让两个程序占住同一个端口，再双击时就认不出已经开着
    allow_reuse_address = False


def show_window():
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, '画板')
    if hwnd:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        return
    # Edge 记得上回是不是最大化，但用 --app 打开时不照着来，所以每次都直接最大化
    subprocess.Popen([EDGE, '--app=http://127.0.0.1:8737/', '--user-data-dir=' + str(ROOT / '.画板窗口'), '--start-maximized', '--no-first-run', '--disable-background-mode', '--no-default-browser-check'])


def main():
    try:
        server = Server(('127.0.0.1', 8737), Handler)
    except OSError:
        if '--serve' not in sys.argv:
            show_window()
        return
    if '--serve' in sys.argv:
        server.serve_forever()
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Pages.left_at = time.monotonic() + 30  # 窗口第一次打开，多等一会儿
    show_window()
    while Pages.count or time.monotonic() - Pages.left_at < 5:
        time.sleep(0.5)


if __name__ == '__main__':
    main()
