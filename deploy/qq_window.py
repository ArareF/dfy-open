"""QQ 桌面的截图和键鼠入口，只用容器里已有的程序。"""
import hmac
import json
import os
import re
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer

WIDTH, HEIGHT = 1920, 1080
PORT, BODY_BYTES, TIMEOUT = 3002, 65536, 30


def command(*args, data=None):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          check=True, timeout=TIMEOUT).stdout


def move(operation, args):
    if operation in ("click", "double_click", "scroll"):
        x, y = args["x"], args["y"]
        if not isinstance(x, int) or not isinstance(y, int) or not (0 <= x < WIDTH and 0 <= y < HEIGHT):
            raise ValueError("坐标不在画面里。")
        command("xdotool", "mousemove", "--sync", str(x), str(y))
        if operation == "scroll":
            button = {"up": "4", "down": "5", "left": "6", "right": "7"}[args["direction"]]
            steps = args["steps"]
            if not isinstance(steps, int) or not 1 <= steps <= 20:
                raise ValueError("滚动的次数不对。")
            command("xdotool", "click", "--repeat", str(steps), button)
        else:
            command("xdotool", "click", "--repeat", "2" if operation == "double_click" else "1", "1")
    elif operation == "press":
        key = args["key"]
        if not re.fullmatch(r"[A-Za-z0-9_+]+", key):
            raise ValueError("按键没认出来。")
        command("xdotool", "key", "--clearmodifiers", "--", key)
    elif operation == "write":
        # xclip 的子进程要留着供 QQ 读取，不能让它继承等待收完的输出管道。
        subprocess.run(["xclip", "-selection", "clipboard"], input=args["text"].encode("utf-8"),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=TIMEOUT)
        command("xdotool", "key", "--clearmodifiers", "ctrl+v")
    elif operation != "screenshot":
        raise ValueError("没有这个动作。")
    return command("ffmpeg", "-nostdin", "-v", "error", "-f", "x11grab", "-video_size", f"{WIDTH}x{HEIGHT}",
                   "-i", os.environ["DISPLAY"], "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1")


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= BODY_BYTES:
                raise ValueError("内容太长。")
            # 先收完有长度限制的请求体，拒绝时关闭连接才不会丢掉回包。
            raw = self.rfile.read(length)
            if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), self.server.authorization):
                self.send_error(401)
                return
            if self.path != "/":
                self.send_error(404)
                return
            body = json.loads(raw)
            image = move(body["operation"], body["args"])
        except (KeyError, ValueError, TypeError) as error:
            self.send_error(400, explain=str(error))
            return
        except (OSError, subprocess.SubprocessError) as error:
            self.send_error(503, explain=str(error))
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(image)))
        self.end_headers()
        self.wfile.write(image)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", PORT), Handler)
    server.authorization = f"Bearer {os.environ['QQ_ACCESS_TOKEN']}".encode()
    server.serve_forever()
