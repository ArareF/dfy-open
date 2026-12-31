"""身体长时间不应答就退出，由 compose 重开。"""
import asyncio
import signal
import sys

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from dfy import config


async def responsive():
    async with connect(f"ws://127.0.0.1:{config.FACE_PORT}/ws", open_timeout=5, close_timeout=1) as socket:
        await asyncio.wait_for(await socket.ping(), 5)


async def main():
    process = await asyncio.create_subprocess_exec(sys.executable, "-m", "dfy")
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, process.terminate)
    async def watch():
        await asyncio.sleep(180)
        missed = 0
        while True:
            try:
                await responsive()
                missed = 0
            except (OSError, TimeoutError, WebSocketException):
                missed += 1
                if missed == 6:
                    process.kill()
                    return
            await asyncio.sleep(60)
    watcher = asyncio.create_task(watch())
    try:
        return await process.wait()
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
