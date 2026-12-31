"""把她开起来：python -m dfy。密钥和名字在 .env，数据在 data/。"""
import asyncio
import logging
from pathlib import Path

from . import config
from .clock import Clock
from .env import read_env
from .face.wire import listen
from .world import World


async def main():
    env = read_env()
    world = World(Path(env.get("DATA", "data")), env, Clock())
    await world.start()
    try:
        async with listen(world.face, env["FACE_TOKEN"], env.get("HOST", "127.0.0.1"), config.FACE_PORT):
            await world.run()
    finally:
        await world.close()


logging.basicConfig(level=logging.WARNING)  # 库里出的错也写进日志，不然 Discord 那边坏了看不出来
asyncio.run(main())
