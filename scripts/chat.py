"""在终端里跟编出来的她聊，用假模型。数据在 data/demo。"""
import asyncio
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dfy import config
from dfy.clock import Clock
from dfy.fake import KEYS, Fake, act
from dfy.things import Arrived, Place, Say, Spoken
from dfy.wiring import Wiring

HIM = "林舟"


async def main():
    data = ROOT / "data/demo"
    soul = data / "soul"
    soul.mkdir(parents=True, exist_ok=True)
    (soul / "人格.md").write_text("我是小雪。我喜欢安静地陪着林舟。", encoding="utf-8")
    clock, thought = Clock(), asyncio.Event()

    async def think(messages):
        said = [line.split(f"{HIM}：", 1)[1] for m in messages if m["role"] == "user"
                for p in m["content"] for line in p["text"].splitlines() if f"{HIM}：" in line]
        if f"{HIM}：" not in messages[-1]["content"][-1]["text"]:
            return act()
        before = f"刚才那句「{said[-2]}」也记着。" if len(said) > 1 else ""
        return act(Say(f"嗯，「{said[-1]}」。{before}"))

    async def mouth(delivery):
        now = clock.now()
        print("小雪：" + delivery.action.text, flush=True)
        app.spoken(Spoken(delivery.action.text, now, now))

    async def done(spent):
        thought.set()

    async def status(text):
        print(text, flush=True)

    app = Wiring(data, soul, clock, KEYS, {Say: mouth}, lambda: config.IDLE_SECONDS, status, Fake(think).transport)
    app.finished.append(done)
    await app.start()
    heart = asyncio.create_task(app.heart.run())
    await thought.wait()
    while line := await asyncio.to_thread(sys.stdin.readline):
        thought.clear()
        now = clock.now()
        app.arrive(Arrived(uuid4().hex, uuid4().hex, Place("face", "", "当面", ""), HIM, now, now, line.strip()))
        await thought.wait()
    await asyncio.sleep(0.1)
    heart.cancel()
    await app.close()


sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
asyncio.run(main())
