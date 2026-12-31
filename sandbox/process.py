"""每件活带一个环境记号，结束时收掉继承记号的子孙。"""
import asyncio
import os
import signal
import shutil
from pathlib import Path
from uuid import uuid4

from . import LIMITS


def room(root, limits=LIMITS):
    if shutil.disk_usage(root).free < limits["disk_reserve"]:
        raise OSError("放不下了")


async def spawn(*argv, env, create=asyncio.create_subprocess_exec, **kwargs):
    marker = uuid4().hex
    process = await create(*argv, env=env | {"SANDBOX_JOB": marker}, **kwargs)
    process.marker = f"SANDBOX_JOB={marker}".encode()
    return process


async def wait(process):
    # wait() 会等继承管道的子孙也关掉输出，先等领头进程退出。
    while process.returncode is None:
        await asyncio.sleep(.05)
    await stop(process)


async def stop(process):
    if os.name == "nt":
        if process.returncode is None:
            killer = await asyncio.create_subprocess_exec("taskkill", "/PID", str(process.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await killer.wait()
    else:
        while True:
            found = False
            for path in Path("/proc").glob("[0-9]*/environ"):
                try:
                    if process.marker in path.read_bytes().split(b"\0"):
                        found = True
                        os.kill(int(path.parent.name), signal.SIGKILL)
                except (FileNotFoundError, ProcessLookupError, PermissionError):
                    pass  # 进程已退出，或者属于别的用户。
            if not found:
                break
            await asyncio.sleep(.01)
    await process.wait()


async def read(stream, limit):
    data = bytearray()
    while chunk := await stream.read(min(limit + 1, 65536)):
        if len(data) + len(chunk) > limit:
            raise ValueError("输出太多了。")
        data.extend(chunk)
    return bytes(data)


async def drain(stream):
    while await stream.read(65536):
        pass
