"""换工具前按用法运行真实命令，出口换成本机假接口，不花钱。"""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import tomllib

from PIL import Image

def check():
    usage = json.load(sys.stdin)["usage"]
    spec = tomllib.loads(Path("tool.toml").read_text(encoding="utf-8"))
    out = BytesIO()
    Image.new("RGB", (8, 8), "white").save(out, "WEBP")
    image = base64.b64encode(out.getvalue()).decode()

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/creative":
                got = {"providers": {k: ["fake"] for k in ("draw", "animate", "music", "sound", "code")},
                       "refs": [], "size": "1024x1024", "ratio": "1:1", "video_seconds": 4, "video_max": 6, "sound_seconds": 1, "sound_max": 180}
            elif action == "make":
                got = {"state": "done", "data": {"state": "question", "text": "想用什么颜色？", "thread": "fake"}}
            else:
                mime = "video/mp4" if action == "animate" else "audio/opus" if action in ("compose", "sound") else "image/webp"
                got = {"state": "done", "data": {"state": "done", "media": {"data": image, "mime": mime}}}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(got).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "works").mkdir()
            (root / "workspace").mkdir()
            (root / "ref.webp").write_bytes(out.getvalue())
            for action, method in usage.items():
                assert method["usage"] and method["required"] == (["prompt", "source"] if action in ("edit", "animate") else ["prompt"])
                argv = [sys.executable if i == 0 and s == "python" else s for i, s in enumerate(spec["command"])]
                reply = subprocess.run(argv, input=json.dumps({"id": action, "action": action,
                    "args": {"prompt": "一片叶子", "source": "ref"},
                    "context": {"items": {"ref": {"images": ["ref.webp"]}}, "works": {}}}),
                    capture_output=True, check=True, text=True, encoding="utf-8", env=os.environ | {
                        "SANDBOX_ROOT": folder, "EXIT_URL": f"http://127.0.0.1:{server.server_port}", "EXIT_TOKEN": "fake"})
                got = json.loads(reply.stdout)
                assert got["state"] == ("question" if action == "make" else "done") and got["text"]
                for work in got["files"]:
                    assert (root / work["path"]).is_file()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
