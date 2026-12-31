"""python -m sandbox 沙盒自己的.env"""
import argparse
import asyncio
from pathlib import Path
import time

from aiohttp import web

from .runtime import Runtime
from .service import application
from .tools import install


class Clock:
    now = staticmethod(time.time)
    sleep = staticmethod(asyncio.sleep)

    async def until(self, at):
        await self.sleep(max(0, at - self.now()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("env")
    args = parser.parse_args()
    env = dict(line.split("=", 1) for line in Path(args.env).read_text(encoding="utf-8").splitlines()
               if "=" in line and not line.startswith("#"))
    runtime = Runtime(env["SANDBOX_DATA"], Clock(), {k: env[k] for k in ("EXIT_URL", "EXIT_TOKEN")})
    install(env["SANDBOX_DATA"])
    web.run_app(application(runtime, env["SANDBOX_TOKEN"]), host=env["SANDBOX_HOST"], port=int(env["SANDBOX_PORT"]))


if __name__ == "__main__":
    main()
