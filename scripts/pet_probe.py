"""桌宠通道的联调探针（docs/桌宠客户端交接.md「联调」）：一个最小的客户端，按固定顺序收发，每条收发都打出来。

    python scripts/pet_probe.py --local
        本机起真的桌宠端点（dfy/pet.py，真 WebSocket、真令牌校验），主循环换成脚本：他亮信号就过去、抬头，
        他说话就 typing on → 两条气泡 → typing off → 框出一块 → 要一份当下的。不调模型、不碰档案。另外跑几条
        边界检查，再报一次他给什么、开一次通话、送一份（图存进临时目录，跑完删掉）。
    python scripts/pet_probe.py --url ws://127.0.0.1:8082 --token <令牌> [--wait 120]
        连一个真身体（scripts/discord_trial.py --feeds-local）。它回不回、怎么回由它定，脚本只照协议收发、
        自动回 look（一份：一张小 JPEG），等 --wait 秒后断开重连、重发同一个 id 的 say。
"""

import argparse
import base64
import io
import json
import sys
import tempfile
import threading
import time
import warnings
from pathlib import Path

from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import ClientConnection, connect

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
warnings.filterwarnings("ignore", r"connect\(\) must be used as a context manager", DeprecationWarning)

DEVICE = "书房电脑"
HELLO = {"type": "hello", "version": 2, "device": DEVICE, "speech": True, "actions": {
    "expression": [{"name": "平常"}, {"name": "开心"}, {"name": "惊讶"}],
    "motion": [{"name": "点头"}, {"name": "歪头"}],
    "reaction": [{"name": "抬头"}, {"name": "愣一下"}],
    "pose": [{"name": "躲到角落", "about": "缩到屏幕角落里"}]}}
SAY_ID = "c-probe-0001"
T0 = time.monotonic()


def _short(x):
    """打出来的样子：图（image / data 里很长的 base64，哪一层都算）换成字符数。"""
    if isinstance(x, dict):
        return {k: f"<base64 {len(v)} 字符>" if k in ("image", "data") and isinstance(v, str) and len(v) > 40
                else _short(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_short(v) for v in x]
    return x


def log(arrow: str, msg) -> None:
    if isinstance(msg, dict):
        msg = json.dumps(_short(msg), ensure_ascii=False)
    print(f"{time.monotonic() - T0:7.2f}s {arrow} {msg}", flush=True)


def small_jpeg() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), (200, 180, 150)).save(buf, "JPEG")
    return buf.getvalue()


class Client:
    """照协议收发的最小客户端：look 自动回一份（screens 里按顺序取回什么），bubble 自动回 spoken，其余收到的都记下来。"""

    def __init__(self, url: str, token: str, screens: list | None = None):
        self.url, self.token = url, token
        self.screens = screens or []
        self.ws: ClientConnection | None = None
        self.got: list[dict] = []

    def open(self) -> None:
        self.ws = connect(self.url, additional_headers={"Authorization": f"Bearer {self.token}"},
                          max_size=None, open_timeout=5)
        log("··", f"连上 {self.url}")

    def send(self, msg: dict) -> None:
        log("→ ", msg)
        self.ws.send(json.dumps(msg, ensure_ascii=False))

    def pump(self, until=lambda m: False, timeout: float = 5.0) -> dict | None:
        """收到 until(m) 为真的那条为止（返回它），或者超时（返回 None）。look 当场回。"""
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            try:
                raw = self.ws.recv(timeout=left)
            except TimeoutError:
                return None
            msg = json.loads(raw)
            log("← ", msg)
            self.got.append(msg)
            if msg.get("type") == "look":
                self.answer_look(msg["req"])
            if msg.get("type") == "bubble" and msg.get("id"):
                self.send({"type": "spoken", "id": msg["id"]})  # 放完了（这里不放，收到就回）
            if until(msg):
                return msg
        return None

    def answer_look(self, req: str) -> None:
        kind = self.screens.pop(0) if self.screens else "small"
        if kind == "small":
            self.send({"type": "scene", "req": req, "main": {"format": "jpeg",
                                                             "image": base64.b64encode(small_jpeg()).decode("ascii")}})
        elif kind == "big":  # 解码前正好 8MB：只有开头是 PNG 的字节，身体按开头认格式
            data = b"\x89PNG\r\n\x1a\n" + bytes(8 * 1024 * 1024 - 8)
            self.send({"type": "scene", "req": req, "main": {"format": "png",
                                                             "image": base64.b64encode(data).decode("ascii")}})
        else:
            self.send({"type": "scene", "req": req, "refused": kind})

    def close(self) -> None:
        self.ws.close()
        log("··", "断开")


def is_(kind: str, **kv):
    return lambda m: m.get("type") == kind and all(m.get(k) == v for k, v in kv.items())


def path(c: Client, wait: float) -> None:
    """联调那一条路：连上 → hello → presence on → state → pose 抬头 → say/ack → typing on → 两条 bubble → typing off
    → look/scene → 断开重连 → 重发同一个 id 的 say 只得到 ack。"""
    print("== 第一次连接 ==")
    c.open()
    c.send(HELLO)
    c.pump(is_("here"))
    c.send({"type": "presence", "on": True})
    c.pump(is_("pose"), timeout=wait)
    c.send({"type": "say", "id": SAY_ID, "text": "你在看什么"})
    c.pump(is_("typing", on=False), timeout=wait)
    c.pump(is_("look"), timeout=12)  # look 在 typing off 之后（真身体不一定看）
    c.pump(timeout=1)
    c.close()

    print("== 重连，重发同一个 id ==")
    c.open()
    c.send(HELLO)
    c.pump(is_("here"))
    c.send({"type": "presence", "on": True})
    c.send({"type": "say", "id": SAY_ID, "text": "你在看什么"})
    c.pump(is_("ack"))
    rest = c.pump(timeout=3)
    log("··", "重发后 3 秒内没有别的消息" if rest is None and c.got[-1].get("type") == "ack" else "重发后还收到了别的")


# ---- --local：真端点 + 脚本代替主循环 ----

def local_body(pet, inbox, signals, clock, stop: threading.Event) -> None:
    """代替 dfy/core/life.py 的那几步：亮信号 → 过去（place 发 here on + state）→ 第一下反应；听见一句 → 说两句、框一块、要一份当下的。
    通话里送来的一份打出来。"""
    from dfy import events as ev

    present: set[str] = set()
    at = None
    pet.state(True, "发呆")  # 主循环每一步都推一次当前的待机样子；它还不在哪台，只记着
    while not stop.is_set():
        inbox.wake.wait(0.1)
        inbox.wake.clear()
        now = clock.now()
        for s in signals.take(now):
            log("身体", f"信号 {s.kind} {s.device} on={s.on} why={s.why}")
            if s.kind == ev.SCENE:
                log("身体", f"通话里的一份（通道校验过、图存好了）：{summary(s.detail)}")
            if s.kind == ev.PRESENCE and s.on and s.device not in present:
                present.add(s.device)
                if at != s.device:
                    at = s.device
                    pet.place(at)
                pet.react("抬头")
            elif s.kind == ev.PRESENCE and not s.on:
                present.discard(s.device)
        for a in inbox.take(now):
            log("身体", f"收件箱：{a.device}「{a.text}」 say_id={a.say_id}，记进档案")
            pet.recorded([a.say_id])  # 主循环记下 message_in 以后才回 ack
            pet.typing(True)
            time.sleep(0.3)
            pet.bubble("嗯？", look={"expression": "惊讶"}, id="1")
            time.sleep(0.3)
            pet.bubble("你在看什么好玩的", look={"motion": "歪头"}, id="2")
            pet.typing(False)
            pet.point([10, 20, 40, 50], 6)
            try:
                got = pet.look(a.device)
                log("身体", f"look 结果：{summary(got)}（存进了临时目录）")
            except Exception as e:  # noqa: BLE001  探针：照实打出来
                log("身体", f"look 没拿到：{e}")


def summary(got: dict) -> str:
    """交回来的一份：图只写存成了哪个文件、多大。"""
    shown = {k: (f"{v['file'][:12]}… {v['bytes']} 字节" if k in ("main", "board") else v) for k, v in got.items()}
    return json.dumps(shown, ensure_ascii=False)


def call_checks(pet, url: str, token: str) -> None:
    """通话：报他给什么（give）→ 没开时送一份被拒 → 开（脚本代替主循环调 pet.call，她看、听都开着）→ 送一份
    （主图、小图、攒的字、声音的字）→ 关了再送被拒。收下的那份、他给的由 local_body 打出来。"""
    print("-- 通话里的一份 --")
    c = Client(url, token)
    c.open()
    c.send(HELLO)
    c.pump(is_("here"))
    c.send({"type": "presence", "on": True})
    c.send({"type": "give", "image": "screen", "sound": True})
    c.pump(timeout=0.5)
    image = {"format": "jpeg", "image": base64.b64encode(small_jpeg()).decode("ascii")}
    one = {"type": "scene", "main": image, "board": image, "notes": [{"ago": 40, "text": "他切到了浏览器"}],
           "sound": [{"ago": 3, "text": "", "sound": "键盘声"}]}
    c.send(one)
    c.pump(is_("rejected", about="scene"))
    pet.call(DEVICE, True, True)
    c.pump(is_("call", on=True))
    c.send(one)
    c.pump(timeout=0.5)
    pet.call(None)
    c.pump(is_("call", on=False))
    c.send(one)
    c.pump(is_("rejected", about="scene"))
    c.close()


def edge_checks(pet, url: str, token: str) -> None:
    print("== 边界检查 ==")
    try:
        connect(url, additional_headers={"Authorization": "Bearer wrong"}, open_timeout=5)
        log("!!", "错的令牌居然连上了")
    except InvalidStatus as e:
        log("··", f"错的令牌：HTTP {e.response.status_code}")

    for name, hello in (("expression 6 个", HELLO | {"actions": HELLO["actions"] | {"expression": [
            {"name": n} for n in ("平常", "开心", "惊讶", "不好意思", "不高兴", "困")]}}),
                        ("第一条不是 hello", {"type": "presence", "on": True})):
        c = Client(url, token)
        c.open()
        c.send(hello)
        c.pump(is_("rejected"))
        try:
            c.ws.recv(timeout=2)
        except ConnectionClosed as e:
            log("··", f"{name}：关闭码 {e.rcvd.code if e.rcvd else None}")

    print("-- 没亮信号时 say、8MB 的主图、同一设备顶掉旧连接 --")
    c = Client(url, token, screens=["big"])
    c.open()
    c.send(HELLO)
    c.pump(is_("here"))
    c.send({"type": "presence", "on": False})
    c.send({"type": "say", "id": "c-probe-0002", "text": "熄着信号说话"})
    c.pump(is_("rejected"))
    c.send({"type": "presence", "on": True})
    c.pump(timeout=0.5)
    out = {}
    t = threading.Thread(target=lambda: out.update(got=pet.look(DEVICE)))
    t.start()
    c.pump(is_("look"))
    t.join(15)
    log("身体", f"8MB 的主图：{summary(out['got'])}")
    d = Client(url, token)
    d.open()
    d.send(HELLO)
    d.pump(is_("here"))
    try:
        c.ws.recv(timeout=3)
    except ConnectionClosed as e:
        log("··", f"旧连接被顶掉：关闭码 {e.rcvd.code if e.rcvd else None}「{e.rcvd.reason if e.rcvd else ''}」")
    d.close()


def run_local(wait: float) -> None:
    from dfy.clock import RealClock
    from dfy.devices import Signals
    from dfy.inbox import Inbox
    from dfy.pet import PetChannel

    token = "probe-token"
    clock, inbox = RealClock(), Inbox()
    signals = Signals(inbox.wake)
    frames = tempfile.TemporaryDirectory(prefix="pet_probe_")  # 通话、要的那一份的图存这儿，跑完删掉（不碰数据目录）
    pet = PetChannel(token, inbox, signals, clock, host="127.0.0.1", port=0, frames_dir=Path(frames.name))
    pet.start()
    stop = threading.Event()
    body = threading.Thread(target=local_body, args=(pet, inbox, signals, clock, stop), daemon=True)
    body.start()
    url = f"ws://127.0.0.1:{pet.port}"
    try:
        path(Client(url, token), wait)
        time.sleep(0.5)
        left = signals.next_at()
        log("身体", f"收件箱剩 {len(inbox.take(clock.now()))} 条；还挂着的断线信号："
                   f"{'没有（重连撤回了）' if left is None else left.isoformat()}")
        edge_checks(pet, url, token)
        call_checks(pet, url, token)
        time.sleep(0.3)
    finally:
        stop.set()
        pet.stop()
        body.join(2)
        frames.cleanup()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--local", action="store_true", help="本机起真端点，脚本代替主循环")
    ap.add_argument("--url", default="ws://127.0.0.1:8082")
    ap.add_argument("--token")
    ap.add_argument("--wait", type=float, default=120, help="等它回话最多几秒（连真身体时）")
    args = ap.parse_args()
    if args.local:
        run_local(wait=10)
    else:
        if not args.token:
            raise SystemExit("连真身体要 --token")
        path(Client(args.url, args.token), args.wait)


if __name__ == "__main__":
    main()
