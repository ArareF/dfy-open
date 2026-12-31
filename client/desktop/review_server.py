"""桌面截图用的假连接；只监听本机，不采集，不调用模型。"""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

from websockets.asyncio.server import serve

ROOT = Path(__file__).resolve().parent


async def main():
    audio = subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                            "anullsrc=r=24000:cl=mono", "-t", "3", "-c:a", "libvorbis", "-f", "ogg", "pipe:1"],
                           capture_output=True, check=True, creationflags=0x08000000).stdout
    state = {"type": "state", "here": False, "watching": False, "listening": False,
             "cadence": {"look": 5, "every": 30, "listen": 5}, "where": "", "asleep": False,
             "doing": "在看书", "scene": "desk", "feeling": "这会儿很舒服。",
             "levels": {"stamina": 67, "energy": 73, "clutter": 16}, "spent": 0.12,
             "asks": ["QQ 掉线了，要扫码"], "online": True,
             "fun": [{"title": "五子棋", "detail": "开一盘", "url": "https://example.com/game"},
                     {"title": "窗边的一盘", "detail": "五子棋，轮到你", "url": "https://example.com/game/1"}],
             "works": [{"title": title, "detail": count, "url": f"https://example.com/works/{i}"}
                       for i, (title, count) in enumerate([("画", "24"), ("声音", "8"), ("网页", "5"), ("走过的街", "36")])]}
    history = [{"who": "他" if i % 2 == 0 else "她", "text": words, "at": time.time() - 200 + i}
               for i, words in enumerate(["窗外还在下雨。", "听着雨声，屋里倒是很安静。", "我去泡杯茶。", "好呀，回来接着聊。"])]
    accepted = set()
    serial = 0

    async def session(socket):
        nonlocal serial
        async for packet in socket:
            message = json.loads(packet)
            kind = message["type"]
            print(json.dumps(message, ensure_ascii=False), flush=True)
            if "id" in message:
                if message.get("text") == "等一下":
                    await asyncio.sleep(1)
                await socket.send(json.dumps({"type": "ack", "id": message["id"]}))
                if message["id"] in accepted:
                    continue
                accepted.add(message["id"])
            if kind == "hello":
                await socket.send(json.dumps(state))
            elif kind == "history":
                items = [row for row in history if row["at"] < message["before"]][-6:]
                await socket.send(json.dumps({"type": "history", "items": items}))
            elif kind == "text":
                words = message["text"]
                history.append({"who": "他", "text": words, "at": message["at"]})
                if words in ("过来", "回去", "睡觉", "醒来", "断线", "连上"):
                    if words in ("过来", "回去"):
                        state["here"] = words == "过来"
                    elif words in ("睡觉", "醒来"):
                        state.update(asleep=words == "睡觉", scene="asleep" if words == "睡觉" else "idle",
                                     doing="睡着了" if words == "睡觉" else "在歇着")
                    else:
                        state["online"] = words == "连上"
                    await socket.send(json.dumps(state))
                elif words == "重连":
                    await socket.close()
                else:
                    for i, text in enumerate(["回来啦，外面是不是还在下雨？", "先把湿外套换下来吧，我在这儿等你。"]):
                        serial += 1
                        sentence = {"type": "say", "id": f"review:{serial}", "text": text,
                                    "face": "开心", "moves": ["点头"], "more": i == 0, "audio": True}
                        await socket.send(json.dumps(sentence))
                        await socket.send(audio)
                        history.append({"who": "她", "text": text, "at": time.time()})

    async with serve(session, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        Path(sys.argv[1]).write_text(str(port), encoding="utf-8")
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
