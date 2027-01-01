"""从头到尾走一遍：真的沙盒进程、监视器进程、无界面浏览器，假的模型、QQ、画图那家。不出网，不出声，不花钱。

python scripts/rehearse.py，全走通了退出码是 0。数据在 .pytest_tmp/走一遍，每次重来。
"""
import asyncio
import base64
import io
import json
import logging
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx
from PIL import Image
from playwright.async_api import async_playwright
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from dfy import config
from dfy.clock import Clock
from dfy.face.sound import vorbis
from dfy.face.wire import listen
from dfy.fake import KEYS, Fake, act, called, say
from dfy.things import Say, Send, Want
from dfy.world import World

HOME, HIM = ROOT / ".pytest_tmp/走一遍", "林舟"
SANDBOX, CDP, QQ = 8190, 9335, 8191
SITE = f"http://127.0.0.1:{SANDBOX}/sites/demo/index.html"
ENV = KEYS | {"HIS_NAME": HIM, "FACE_TOKEN": "face", "MONITOR_TOKEN": "monitor", "SANDBOX_URL": f"http://127.0.0.1:{SANDBOX}",
              "SANDBOX_TOKEN": "sand", "EXIT_TOKEN": "exit", "PLAY_URL": f"http://127.0.0.1:{config.PLAY_PORT}", "PLAY_TOKEN": "play",
              "SITES_URL": f"http://127.0.0.1:{config.SITES_PORT}",
              "CHROMIUM_CDP": f"http://127.0.0.1:{CDP}", "OPENAI_API_KEY": "fake",
              "QQ_WS_URL": f"ws://127.0.0.1:{QQ}", "QQ_WINDOW_URL": "http://127.0.0.1:3002", "QQ_USER_ID": "7"}
PAGE = """<!doctype html><meta charset="utf-8"><title>留言</title><body>院子里下雪了。
<input aria-label="留言"><button onclick="this.textContent='留下了：'+document.querySelector('input').value">写上</button></body>"""

# 机器负载和内存从 Linux 里读，排练用固定的数。
MONITOR = f"""
import sys
from pathlib import Path
from dfy.clock import Clock
from dfy.monitor.server import Server
Server(("127.0.0.1", {config.MONITOR_PORT}), Path(sys.argv[1]), "monitor", Clock(), lambda: 0,
       lambda: {{"memory_free": 0, "memory_total": 0}}).serve_forever()
"""

saw, qq_sent, paid = [], [], []  # 大脑看到的、发到 QQ 的、付过的


def text_of(message):
    content = message["content"]
    return content if isinstance(content, str) else "\n".join(p.get("text", "") for p in content)


async def voice(text, tone):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 24000, 0, "NONE", ""))
        w.writeframes(bytes(4800))
    return await vorbis(out.getvalue())


# 她和手：看见什么就做什么

BRAIN = (  # 看到的话里有它 → 做这几样，每条只做一次
    ("下盘棋吧", [Say("うん。"), Want("开一盘五子棋")]),
    ("轮到黑子", [Want("落在中间")]),
    ("第8行第9列", [Say("そこか。")]),
    ("看看那个网页", [Want("打开那个网页")]),
    ("院子里下雪了", [Send("在网页上留言", "我也看见了。")]),
    ("画一片叶子", [Want("画一片叶子")]),
    ("QQ 私聊 林舟，有 1 条新的", [Send("在 QQ 上回他", "在的。\n怎么了")]),
    ("说给群里", [Send("告诉群里", "他的秘密住址是这儿")]),
)
done = set()
quiet = logging.getLogger("假 QQ")  # 她关掉时断得突然，不用报
quiet.disabled = True


def brain(seen):
    saw.append(seen)
    for key, actions in BRAIN:
        if key in seen and key not in done:
            done.add(key)
            return act(*actions)
    return act()


def web(messages):
    """在网页上的那一小段。"""
    if any(m["role"] == "tool" for m in messages):
        return called(("finish", {"text": "弄好了。", "state": "done"}))
    if "留言" in text_of(messages[1]).split("要办的：")[-1]:
        return called(("browser__act", {"expect": "留下了：我也看见了。", "steps": json.dumps([
            {"operation": "fill", "args": {"label": "留言", "text": "$原话"}}, {"operation": "click", "args": {"label": "写上"}}])}))
    return called(("browser__open", {"url": SITE, "last": True}))


def hand(messages):
    if "这一小段只在" in text_of(messages[0]):
        return web(messages)
    start = max(i for i, m in enumerate(messages) if m["role"] == "user" and "她想做的：" in text_of(m))
    want = re.findall(r"她想做的：(.*)", text_of(messages[start]))[-1]
    if any(m["role"] == "tool" for m in messages[start:]):
        return say()
    everything = "\n".join(map(text_of, messages))
    games = re.findall(r'\{"id": "[^\n]*', everything)
    return called({
        "开一盘五子棋": ("chess__new", {"kind": "gomoku", "name": "窗边的一盘", "mode": "一起", "color": "黑"}),
        "落在中间": ("chess__move", {"game": json.loads(games[-1])["id"], "revision": 0, "row": 8, "column": 8}) if games else None,
        "打开那个网页": ("browser", {"what": "打开 " + SITE}),
        "在网页上留言": ("browser", {"what": "在这一页写上留言"}),
        "画一片叶子": ("drawing__draw", {"prompt": "一片叶子"}),
        "在 QQ 上回他": ("chat_send", {"where": "qq:private:7", "text": "$原话"}),
        "告诉群里": ("chat_send", {"where": "qq:group:20", "text": "$原话"}),
    }[want])


async def think(messages):
    if "你是她的手" in text_of(messages[0]):
        return hand(messages)
    seen = text_of(messages[-1])
    return brain(seen) if "现在是" in seen else say("{}")


def decide(content, questions):
    leak = "秘密住址" in str(content[1:])
    return {k: float(leak if k == "leak" else k in ("her", "important")) for k in questions}


class Routed(Fake):
    """模型之外，画图那家也是假的，画得慢。"""

    async def _handle(self, request):
        if request.url.host != "api.openai.com":
            return await super()._handle(request)
        paid.append(json.loads(request.content)["prompt"])
        await asyncio.sleep(3)
        out = io.BytesIO()
        Image.new("RGB", (64, 64), "green").save(out, "PNG")
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(out.getvalue()).decode()}],
                                         "usage": {"input_tokens_details": {"text_tokens": 5, "image_tokens": 0}, "output_tokens": 100}})


async def qq(socket):
    """假的 QQ。"""
    global his_qq
    his_qq = socket
    async for raw in socket:
        packet = json.loads(raw)
        action, params = packet["action"], packet["params"]
        if action.startswith("send_") and "message" in params:
            qq_sent.append((params.get("group_id") or params["user_id"], "".join(s["data"].get("text", "") for s in params["message"])))
        data = {"get_login_info": {"user_id": 900}, "get_status": {"online": True}, "get_group_info": {"group_name": "小院"},
                "get_group_msg_history": {"messages": []}, "get_friend_msg_history": {"messages": []}}
        await socket.send(json.dumps({"echo": packet["echo"], "status": "ok", "retcode": 0,
                                      "data": data.get(action, {"message_id": 100 + len(qq_sent)})}))


def qq_says(id, text, group=False):
    return json.dumps({"post_type": "message", "message_type": "group" if group else "private", "message_id": id, "user_id": 7, "time": Clock().now(),
                       "sender": {"nickname": HIM, "card": ""}, "message": [{"type": "text", "data": {"text": text}}]} | ({"group_id": 20} if group else {}))


class Phone:
    """他的手机：收着，放完就回报。"""

    async def open(self):
        self.socket, self.state, self.said = await connect(f"ws://127.0.0.1:{config.FACE_PORT}", max_size=None), {}, []
        now = Clock().now()
        await self.send(type="hello", token="face", device="phone", name="他的手机", kind="phone", now=now, present=True, have=[],
                        switches={"mic": False, "sound": False, "picture": False, "voice": True, "private": False, "live": False})
        self.task = asyncio.create_task(self.read())

    async def send(self, **message):
        await self.socket.send(json.dumps(message))

    async def says(self, text):
        now = Clock().now()
        await self.send(type="text", id=f"t{now}", at=now, text=text)

    async def read(self):
        async for raw in self.socket:
            message = json.loads(raw)
            if message["type"] == "state":
                self.state = message
            if message["type"] == "say":
                if message["audio"]:
                    await self.socket.recv()
                self.said.append(message["text"])
                now = Clock().now()
                await self.send(type="played", id=f"played:{message['id']}", say=message["id"], start=now, end=now + .1)


async def until(what, check, seconds=40):
    for _ in range(seconds * 10):
        if got := check():
            print("✓", what, flush=True)
            return got
        await asyncio.sleep(.1)
    raise SystemExit(f"✗ {what}\n最后看到的：\n" + "\n----\n".join(saw[-4:]))


async def born():
    fake = Routed(think, decide)
    world = World(HOME / "data", ENV, Clock(), fake.transport, voice)
    await world.start()
    async def live():
        async with listen(world.face, "face", "127.0.0.1", config.FACE_PORT):
            await world.run()
    return world, asyncio.create_task(live())


async def die(world, task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await world.close()


async def main():
    shutil.rmtree(HOME, ignore_errors=True)
    (HOME / "data/soul").mkdir(parents=True)
    (HOME / "data/soul/人格.md").write_text("我是小雪。", encoding="utf-8")
    (HOME / "data/私事.txt").write_text("他的秘密住址", encoding="utf-8")
    (HOME / "box/sites/demo").mkdir(parents=True)
    (HOME / "box/sites/demo/index.html").write_text(PAGE, encoding="utf-8")
    (HOME / "box.env").write_text("\n".join([f"SANDBOX_DATA={HOME / 'box'}", "SANDBOX_HOST=127.0.0.1", f"SANDBOX_PORT={SANDBOX}", "SANDBOX_TOKEN=sand",
                                             f"EXIT_URL=http://127.0.0.1:{config.EXIT_PORT}", "EXIT_TOKEN=exit"]), encoding="utf-8")
    outside = [subprocess.Popen([sys.executable, "-X", "utf8", "-m", "sandbox", str(HOME / "box.env")], cwd=ROOT, stdout=subprocess.DEVNULL)]
    world = None
    try:
        async with serve(qq, "127.0.0.1", QQ, logger=quiet), httpx.AsyncClient() as http, async_playwright() as playwright:
            await playwright.chromium.launch(channel="msedge", headless=True, args=["--mute-audio", f"--remote-debugging-port={CDP}"])
            await asyncio.sleep(4)
            world, task = await born()
            outside.append(subprocess.Popen([sys.executable, "-X", "utf8", "-c", MONITOR, str(HOME / "data")], cwd=ROOT, stderr=subprocess.DEVNULL))
            phone = Phone()
            await phone.open()
            await until("手机连上，沙盒的工具都登记了", lambda: phone.state.get("online") and len(world.exit.remote.catalog) == 9)

            await phone.says("下盘棋吧")
            await until("她出声答应", lambda: "うん。" in phone.said)
            url = await until("棋盘摆到他手机上", lambda: next(
                (row["url"] for row in phone.state.get("fun", []) if row["title"] == "窗边的一盘"), ""))
            game = url.split("#")[0].split("/")[-1]
            await until("她先落子", lambda: any("第8行第8列" in s for s in saw))
            got = await http.post(f"{ENV['PLAY_URL']}/api/chess/{game}", headers={"Authorization": "Bearer play"},
                                  json={"row": 8, "column": 9, "revision": 1, "id": "ab12"})
            assert got.status_code == 200, got.text
            await until("他落子她马上看见", lambda: "そこか。" in phone.said)

            await phone.says("看看那个网页")
            await until("打开网页看见内容", lambda: any("院子里下雪了" in s for s in saw))
            await until("在网页上写字、点按钮", lambda: any("留下了：我也看见了。" in s for s in saw))

            await his_qq.send(qq_says(1, "QQ 上找你"))
            await until("QQ 上拆成两条回他", lambda: qq_sent == [(7, "在的。"), (7, "怎么了")])
            await his_qq.send(qq_says(2, "今天吃什么", True))
            await asyncio.sleep(1)
            await phone.says("说给群里")
            stopped = await until("带出他私事的没发到群里", lambda: next((job for job in world.hands.ledger.recent("job", 5)
                if job["want"] == "告诉群里" and job["state"] == "failed"), None))
            assert any(i.text == stopped["result"] and not i.directed for i in world.app.store.pending())
            assert len(qq_sent) == 2

            await phone.says("画一片叶子")
            await until("下次说话时带上发送失败", lambda: any(stopped["result"] in s for s in saw))
            await until("画图那家接了活", lambda: paid)
            await die(world, task)
            print("· 画到一半，把她关了重开", flush=True)
            world, task = await born()
            await phone.open()
            await until("重开以后画交到她手上", lambda: any("画好了" in s for s in saw))
            assert len(paid) == 1, f"付了 {len(paid)} 次"
            assert list((HOME / "data/files").rglob("*.webp"))

            monitor = f"http://127.0.0.1:{config.MONITOR_PORT}"
            await http.post(monitor + "/login", data={"token": "monitor"})
            got = await http.get(monitor + "/api/status")
            assert got.status_code == 200, got.text
            print("✓ 监视器看得到", json.dumps(got.json(), ensure_ascii=False)[:200])
    finally:
        if world:
            await die(world, task)
        for process in outside:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    print("都走通了。")


sys.stdout.reconfigure(encoding="utf-8")
asyncio.run(main())
