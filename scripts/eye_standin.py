"""顶替身体，给手机端（client/src/eye/）联调用（协议第 2 版）：不经过她，不调模型、不碰档案。

手机连上来以后，它像身体那样说"她到这台了"（here on、state），开通话（call，看和听都开）；
手机替她挑画面、声音时要问的判断和写字（ask）它都假装答（画面都算重要，声音写成一句固定的话、都算对她说的），
送来的一份（scene）、他的话（say，回 ack）、"说了" / "没放"（spoken / dropped）都打出来。
她说的话、她那头的动作由你从另一个终端塞进去：

    python scripts/eye_standin.py [--port 8082] serve [--token standin] [--clips 目录] [--keep 目录]
        起服务。--clips：他每说一句（打的字、对着麦克风说的），就从这个目录里按顺序回一条语音，试"一来一回"的节奏；
        --keep：把收到的主图（最新一张）和声音（wav）存进这个目录，好看她会看到、听到什么。
    python scripts/eye_standin.py text "在做什么菜？"
    python scripts/eye_standin.py voice 某句.wav [--text "文字版"]
    python scripts/eye_standin.py hush                      他插话了：还没放的别放
    python scripts/eye_standin.py here off [--activity "刷 B 站"]   她走开（通话跟着关）；here on 回来、开通话
    python scripts/eye_standin.py call on [--see] [--hear]   都不写是两样都开；call off 关
    python scripts/eye_standin.py point 30 20 70 60          框出一块（最近那张主图的百分比）
    python scripts/eye_standin.py look                       要一份当下的
    python scripts/eye_standin.py state --voice              她改成出声说（不写 --voice 是打字）

手机怎么连：USB 连着时 `adb reverse tcp:8082 tcp:8082`，手机的设置里地址填 ws://127.0.0.1:8082、令牌填 standin。
协议见 docs/桌宠客户端交接.md（第 2 版：here、state、call、ask / answer、scene、say、bubble 的 id、spoken / dropped、hush、point）。
"""

import argparse
import base64
import io
import itertools
import json
import sys
import threading
import time
import wave
from pathlib import Path

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect
from websockets.sync.server import ServerConnection, serve

CONTROL_PATH = "/control"
MAX_BYTES = 16 * 1024 * 1024
SOUND_RATE = 16000  # 手机送来的声音：16 位单声道（协议的 SOUND_RATE）
REPLY_DELAY = 1.0  # 他说了一句后隔多久回一条语音
HEARD = "（顶替的身体不听写，这是一句假的）"  # write_sound 的回答：手机会再问 to_her，答是，就当他说的话送来


def log(text: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {text}", flush=True)


def voice_message(path: Path, text: str | None) -> dict:
    """一条带语音的 bubble：wav 原样带上；文字版没给就读旁边同名的 .txt。"""
    data = path.read_bytes()
    if data[:4] != b"RIFF":
        raise ValueError(f"{path.name} 不是 wav")
    if text is None:
        side = path.with_suffix(".txt")
        text = side.read_text(encoding="utf-8").strip() if side.is_file() else ""
    return {"type": "bubble", "text": text, "voice": {"format": "wav", "data": base64.b64encode(data).decode("ascii")}}


def shorten(msg: dict) -> str:
    """打日志用：图和声音只写多大"""
    def cut(value):
        if isinstance(value, dict):
            return {k: cut(v) for k, v in value.items()}
        if isinstance(value, list):
            return [cut(v) for v in value]
        if isinstance(value, str) and len(value) > 200:
            return f"<{len(value) * 3 // 4 // 1024}KB>"
        return value
    return json.dumps(cut(msg), ensure_ascii=False)


class Standin:
    def __init__(self, token: str, clips: Path | None, keep: Path | None) -> None:
        self.token = token
        self.clips = sorted(clips.glob("*.wav")) if clips else []
        self.keep = keep
        self.phone: ServerConnection | None = None
        self.next_clip = 0
        self.bubble_ids = itertools.count(1)
        self.look_ids = itertools.count(1)
        self.lock = threading.Lock()

    def handle(self, ws: ServerConnection) -> None:
        if ws.request.path == CONTROL_PATH:
            self.control(ws)
        elif ws.request.headers.get("Authorization") != f"Bearer {self.token}":
            log("有连接令牌不对，关掉")
            ws.close(1008, "令牌不对")
        else:
            self.device(ws)

    def send(self, msg: dict) -> str:
        if msg.get("type") == "bubble" and "id" not in msg:
            msg = {"id": str(next(self.bubble_ids))} | msg
        if msg.get("type") == "look" and "req" not in msg:
            msg = msg | {"req": f"l-standin-{next(self.look_ids)}"}
        with self.lock:
            phone = self.phone
        if phone is None:
            return "手机没连着"
        try:
            phone.send(json.dumps(msg, ensure_ascii=False))
        except ConnectionClosed:
            return "手机断了"
        log(f"→ {shorten(msg)}")
        return "ok"

    def control(self, ws: ServerConnection) -> None:
        """另一个终端塞进来的一条：原样转给手机，回一句成没成。"""
        try:
            ws.send(self.send(json.loads(ws.recv())))
        except ConnectionClosed:
            pass

    def device(self, ws: ServerConnection) -> None:
        try:
            hello = json.loads(ws.recv(timeout=10))
        except (TimeoutError, ConnectionClosed, ValueError):
            return
        log(f"← {json.dumps(hello, ensure_ascii=False)}")
        if hello.get("type") != "hello" or hello.get("version") != 2 or not hello.get("speech"):
            log("这台不是第 2 版、没声明 speech（旧版手机端？），她到不了它")
        with self.lock:
            self.phone = ws
        self.arrive()
        try:
            for raw in ws:
                self.on_message(json.loads(raw))
        except ConnectionClosed:
            pass
        finally:
            with self.lock:
                if self.phone is ws:
                    self.phone = None
            log("手机断开了")

    def arrive(self) -> None:
        """她到这台：在做什么；她开着看和听，就开通话（真身体还要看他在不在跟前、她醒没醒）"""
        self.send({"type": "here", "on": True})
        self.send({"type": "state", "awake": True, "activity": "和他聊", "voice": False})
        self.send({"type": "call", "on": True, "see": True, "hear": True})

    def on_message(self, msg: dict) -> None:
        kind = msg.get("type")
        log(f"← {shorten(msg)}")
        if kind == "ask":
            self.answer(msg)
        elif kind == "scene":
            if self.keep and isinstance(msg.get("main"), dict):
                (self.keep / "main.jpg").write_bytes(base64.b64decode(msg["main"]["image"]))
            if "req" not in msg:
                self.send({"type": "saw"} | ({"id": msg["id"]} if "id" in msg else {}))  # 当她当场就看到了
        elif kind == "say":
            self.send({"type": "ack", "id": msg.get("id", "")})
            if self.clips:
                threading.Timer(REPLY_DELAY, self.reply).start()
        elif kind == "knock":  # 敲门就过来
            self.send({"type": "knock_result", "result": "came"})
            self.arrive()
        elif kind == "history":
            self.send({"type": "history", "lines": [
                {"who": "her", "text": "（顶替的身体）你回来啦", "via": "face"},
                {"who": "him", "text": "嗯", "via": "face"}]})

    def answer(self, ask: dict) -> None:
        """手机替她问的：画面都算重要、写成一句固定的话；声音写成一句假的听写，都算对她说的"""
        what = ask.get("what")
        reply: dict = {"type": "answer", "req": ask.get("req", "")}
        if what in ("important", "to_her"):
            reply["yes"] = True
        elif what == "write_picture":
            reply["text"] = "（顶替的身体没看图）"
        elif what == "write_sound":
            pcm = base64.b64decode(ask.get("pcm", ""))
            reply |= {"text": HEARD, "sound": f"{len(pcm) / (SOUND_RATE * 2):.1f} 秒的声音"}
            if self.keep:
                buf = io.BytesIO()
                with wave.open(buf, "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(SOUND_RATE)
                    w.writeframes(pcm)
                (self.keep / f"sound-{time.strftime('%H%M%S')}.wav").write_bytes(buf.getvalue())
        else:
            reply["error"] = f"不认识的 what：{what}"
        self.send(reply)

    def reply(self) -> None:
        clip = self.clips[self.next_clip % len(self.clips)]
        self.next_clip += 1
        self.send(voice_message(clip, None))


def control(port: int, msg: dict) -> None:
    with connect(f"ws://127.0.0.1:{port}{CONTROL_PATH}", max_size=MAX_BYTES) as ws:
        ws.send(json.dumps(msg, ensure_ascii=False))
        print(ws.recv())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8082)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--token", default="standin")
    s.add_argument("--clips", type=Path)
    s.add_argument("--keep", type=Path)
    t = sub.add_parser("text")
    t.add_argument("text")
    v = sub.add_parser("voice")
    v.add_argument("wav", type=Path)
    v.add_argument("--text")
    sub.add_parser("hush")
    h = sub.add_parser("here")
    h.add_argument("on", choices=["on", "off"])
    h.add_argument("--activity", default="刷 B 站")
    c = sub.add_parser("call")
    c.add_argument("on", choices=["on", "off"])
    c.add_argument("--see", action="store_true")
    c.add_argument("--hear", action="store_true")
    p = sub.add_parser("point")
    p.add_argument("box", type=float, nargs=4, metavar=("左", "上", "右", "下"))
    p.add_argument("--seconds", type=float, default=6)
    sub.add_parser("look")
    st = sub.add_parser("state")
    st.add_argument("--voice", action="store_true")
    st.add_argument("--activity", default="和他聊")
    args = ap.parse_args()
    match args.cmd:
        case "serve":
            if args.keep:
                args.keep.mkdir(parents=True, exist_ok=True)
            standin = Standin(args.token, args.clips, args.keep)
            log(f"听 127.0.0.1:{args.port}（手机经 adb reverse 连进来），回话的语音 {len(standin.clips)} 条")
            with serve(standin.handle, "127.0.0.1", args.port, max_size=MAX_BYTES) as server:
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
        case "text":
            control(args.port, {"type": "bubble", "text": args.text})
        case "voice":
            control(args.port, voice_message(args.wav, args.text))
        case "hush" | "look":
            control(args.port, {"type": args.cmd})
        case "here":
            control(args.port, {"type": "here", "on": args.on == "on"})
            if args.on == "on":
                control(args.port, {"type": "call", "on": True, "see": True, "hear": True})
            else:
                control(args.port, {"type": "call", "on": False, "see": False, "hear": False})
                control(args.port, {"type": "state", "awake": True, "activity": args.activity, "voice": False})
        case "call":
            both = not (args.see or args.hear)
            on = args.on == "on"
            control(args.port, {"type": "call", "on": on, "see": on and (both or args.see), "hear": on and (both or args.hear)})
        case "point":
            control(args.port, {"type": "point", "box": args.box, "seconds": args.seconds})
        case "state":
            control(args.port, {"type": "state", "awake": True, "activity": args.activity, "voice": args.voice})


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
