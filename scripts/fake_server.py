"""假的她，两个客户端联调用。不出网，不要钥匙，数据在 data/fake，每次重来。

python scripts/fake_server.py，客户端连 ws://127.0.0.1:8082，令牌写 test。
打字给她：“过来”“回去”去和回；“睡觉”“断线”看那两种样子；别的话她照着回，轮流换表情动作。
"""
import asyncio
import io
import json
import math
import shutil
import sys
import wave
from itertools import cycle
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx

from dfy import config
from dfy.clock import Clock
from dfy.face.mouth import FACES, MOVES
from dfy.face.sound import vorbis
from dfy.face.wire import listen
from dfy.fake import KEYS, Fake, act, say
from dfy.things import Say
from dfy.world import World

HIM = "林舟"
marks = cycle([*FACES[1:], *MOVES])
offline = False


async def voice(text, tone):
    """嘟嘟两声，长短跟着字数。"""
    out, rate = io.BytesIO(), 24000
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(b"".join(int(6000 * math.sin(i / 12) * (i // 2400 % 2)).to_bytes(2, "little", signed=True)
                               for i in range(int(rate * .15 * len(text)))))
    return await vorbis(out.getvalue())


async def think(messages):
    text = messages[-1]["content"]
    text = text if isinstance(text, str) else "\n".join(p.get("text", "") for p in text)
    if "把这段声音写下来" in text:
        return say(json.dumps({"words": "（假的耳朵）听到你说话了", "sound": ""}, ensure_ascii=False))
    if offline:
        return httpx.Response(503)
    said = [line.split(f"{HIM}：", 1)[1] for line in text.splitlines() if f"{HIM}：" in line]
    if said:
        return act(Say(f"（{next(marks)}）うん、聞こえたよ。\n你说的是「{said[-1]}」。\n（{next(marks)}）ちゃんとね。"))
    return act(Say(f"（{next(marks)}）")) if "当面：" in text else act()


async def main():
    global offline
    data = ROOT / "data/fake"
    shutil.rmtree(data, ignore_errors=True)
    (data / "soul").mkdir(parents=True)
    (data / "soul/人格.md").write_text("我是小雪。", encoding="utf-8")
    fake = Fake(think, lambda content, questions: {k: float(k in ("her", "important")) for k in questions})
    world = World(data, KEYS | {"HIS_NAME": HIM}, Clock(), fake.transport, voice)
    face, receive = world.face, world.face.receive

    async def watch(device, message, media):
        global offline
        print(message, [len(m) for m in media], flush=True)
        words = message.get("text", "")
        if words in ("过来", "回去"):
            await face._move(device.id if words == "过来" else "")
        if words == "睡觉":
            world.body._sleep(False)
            await face.push()
        if words == "断线":
            offline = not offline
        await receive(device, message, media)

    face.receive = watch
    world.asks["QQ"] = "QQ 掉线了，要扫码"
    await world.start()
    async with listen(face, "test", "0.0.0.0", config.FACE_PORT):
        await world.run()


sys.stdout.reconfigure(encoding="utf-8")
asyncio.run(main())
