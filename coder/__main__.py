"""python -m coder 独立服务.env；登录目录只能挂给此服务，不能挂给沙盒。"""
import argparse
from pathlib import Path

from aiohttp import web
import httpx

from dfy import config
from sandbox.__main__ import Clock
from .service import Jobs, application, screenshot
from .worker import Worker


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("env")
    args = parser.parse_args()
    env = dict(line.split("=", 1) for line in Path(args.env).read_text(encoding="utf-8").splitlines()
               if "=" in line and not line.startswith("#"))
    worker = Worker(env["CODER_DATA"], env)
    async def post(path, body):
        async with httpx.AsyncClient(base_url=env["SANDBOX_URL"], headers={"Authorization": "Bearer " + env["SANDBOX_TOKEN"]},
                                     timeout=config.CREATIVE_SECONDS) as http:
            response = await http.get(path) if body is None else await http.post(path, json=body)
            response.raise_for_status()
            return response.content if body is None else response.json()
    async def shot(path):
        return await screenshot(env["SANDBOX_URL"] + "/" + path)
    jobs = Jobs(env["CODER_DATA"], Clock(), worker.run, post, shot)
    web.run_app(application(jobs, env["CODEX_TOKEN"]), host="0.0.0.0", port=config.CODER_PORT)


if __name__ == "__main__":
    main()
