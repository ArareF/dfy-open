"""她的沙盒、写代码、用现成的：副本试用、逐次运行、只留上一版。"""
import asyncio
import base64
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tomllib

from . import LIMITS
from . import process as task_process

WORKED = ".worked"  # 换上以后做成过


def inside(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("不能到沙盒外面。")
    return path


def result(text, state="done", **more):
    return {"text": text, "state": state, "images": [], "sounds": [], "files": [], "cursor": "", **more}


class Runtime:
    def __init__(self, root, clock, exit_env, limits=LIMITS):
        self.root, self.clock, self.exit_env = Path(root).resolve(), clock, exit_env
        for name in ("tools", "sites", "raw", "works", "workspace"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        for previous in (self.root / "tools").glob("*/previous"):
            current = previous.with_name("current")
            if not current.exists():
                previous.rename(current)
        self.db = sqlite3.connect(self.root / "runtime.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS calls (id TEXT PRIMARY KEY, at REAL, result TEXT);
            CREATE TABLE IF NOT EXISTS programs (name TEXT PRIMARY KEY, raw TEXT, log BLOB);
            CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT);
        """)
        self.limits, self.locks, self.active = limits, {}, {}

    def tool(self, name, version="current"):
        if not name.isidentifier():
            raise ValueError("工具名字不对。")
        return inside(self.root / "tools", f"{name}/{version}")

    def manifest(self, folder):
        spec = tomllib.loads((folder / "tool.toml").read_text(encoding="utf-8"))
        for action in spec["actions"].values():
            for key in ("description", "parameters", "required", "slow", "sends", "usage"):
                action[key]
            if action["sends"]:
                spec["actions"][action["look"]]
        spec["command"], spec["smoke"]
        return spec

    def catalog(self):
        return {folder.parent.name: self.manifest(folder) for folder in sorted((self.root / "tools").glob("*/current"))}

    def environment(self):
        # 只有运行解释器需要的环境，以及出口的窄口令；不继承主进程的凭据。
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR") if k in os.environ}
        return env | self.exit_env | {"PYTHONIOENCODING": "utf-8", "HOME": str(self.root),
                                     "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
                                     "TEMP": str(self.root / "raw"), "TMP": str(self.root / "raw"),
                                     "SANDBOX_ROOT": str(self.root)}

    async def spawn(self, command, cwd):
        self.room()
        argv = [sys.executable if p == "python" and i == 0 else p for i, p in enumerate(command)]
        return await task_process.spawn(*argv, cwd=cwd, env=self.environment(),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=os.name != "nt")

    async def stop(self, process):
        await task_process.stop(process)

    def room(self):
        task_process.room(self.root, self.limits)

    async def command(self, command, cwd, payload, seconds):
        process = await self.spawn(command, cwd)
        readers = [asyncio.create_task(task_process.read(stream, self.limits["body_bytes"]))
                   for stream in (process.stdout, process.stderr)]
        done = asyncio.gather(*readers, task_process.wait(process))
        try:
            async with asyncio.timeout(seconds or None):  # 0 是不限
                process.stdin.write(json.dumps(payload, ensure_ascii=False).encode())
                await process.stdin.drain()
                process.stdin.close()
                output, errors, _ = await done
        finally:
            for reader in readers:
                reader.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
            drains = asyncio.gather(*(task_process.drain(stream) for stream in (process.stdout, process.stderr)))
            await self.stop(process)
            await drains
            await asyncio.gather(done, return_exceptions=True)
        if process.returncode:
            raise ChildProcessError((errors + output)[-self.limits["log_bytes"]:].decode(errors="replace"))
        return output

    async def draft(self, name):
        self.room()
        async with self.locks.setdefault(name, asyncio.Lock()):
            draft = self.tool(name, "draft")
            if draft.exists():
                raise FileExistsError("副本已经在了，接着改就好。")
            current = self.tool(name)
            if current.exists():
                shutil.copytree(current, draft)
            else:
                draft.mkdir(parents=True)
            return draft.relative_to(self.root).as_posix()

    async def install(self, name):
        async with self.locks.setdefault(name, asyncio.Lock()):
            draft, current, previous = (self.tool(name, v) for v in ("draft", "current", "previous"))
            spec = self.manifest(draft)
            await self.command(spec["smoke"], draft, {"usage": spec["actions"]}, self.limits["smoke_seconds"])
            if previous.exists():
                shutil.rmtree(previous)
            if current.exists():
                current.rename(previous)
            (draft / WORKED).unlink(missing_ok=True)
            draft.rename(current)
            return result("工具换好了。")

    def rollback(self, name):
        """刚换上还没成过一次就坏了，退回旧的。成过的只是这次没成。"""
        current, previous = self.tool(name), self.tool(name, "previous")
        if not previous.exists() or (current / WORKED).exists():
            return False
        shutil.rmtree(current)
        previous.rename(current)
        return True

    async def call(self, name, action, id, args, context):
        async with self.locks.setdefault(name, asyncio.Lock()):
            folder = self.tool(name)
            spec = self.manifest(folder)
            saved = self.db.execute("SELECT result FROM calls WHERE id=?", (id,)).fetchone()
            if saved and (json.loads(saved[0])["state"] != "uncertain" or not spec.get("recover")):
                return json.loads(saved[0])
            try:
                self.room()
            except OSError as error:
                return result(str(error), "failed")
            for file, data in context.pop("files", {}).items():
                target = inside(self.root / "raw/inbox", file)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(base64.b64decode(data, validate=True))
            for item in context.get("items", {}).values():
                item["images"] = [f"raw/inbox/{file}" for file in item["images"]]
            for work in context.get("works", {}).values():
                work["file"] = f"raw/inbox/{work['file']}"
            pending = result("刚才那下中断了，不知道成没成。", "uncertain")
            self.save(id, pending)
            self.active[id] = (asyncio.current_task(), name)
            try:
                raw = await self.command(spec["command"], folder,
                    {"id": id, "action": action, "args": args, "context": context}, spec.get("seconds", self.limits["seconds"]))
                got = json.loads(raw)
                if got["state"] not in ("done", "failed", "question", "uncertain"):
                    raise ValueError("工具回的话不完整。")
                got = result(got["text"], **{k: v for k, v in got.items() if k != "text"})
                for file in [*got["images"], *got["sounds"], *(f["path"] for f in got["files"])]:
                    inside(self.root, file).stat()
                if got["state"] == "done":
                    (folder / WORKED).touch()
            except (OSError, ValueError, KeyError, TypeError, TimeoutError) as error:
                got = pending if spec["actions"][action]["sends"] else result(
                    "放不下了" if str(error) == "放不下了" else "做到一半出了错，没做完。", "failed")
                got["diagnostic"] = str(error)[-self.limits["log_bytes"]:]
                if self.rollback(name):
                    got["reverted"] = True
            finally:
                self.active.pop(id, None)
            self.save(id, got)
            return got

    async def cancel(self, id, name):
        spec = self.manifest(self.tool(name))
        if id in self.active:
            task, _ = self.active[id]
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        got = result("停下了，做好的部分还在。", "failed")
        self.save(id, got)
        if "cancel" in spec:  # 活在别处做的，让那边也停
            await self.command(spec["cancel"], self.tool(name),
                {"id": id, "action": "cancel", "args": {}, "context": {}}, self.limits["smoke_seconds"])
        return got

    def save(self, id, got):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO calls VALUES (?, ?, ?)",
                            (id, self.clock.now(), json.dumps(got, ensure_ascii=False)))

    def editable(self, name):
        path = inside(self.root, name)
        parts = path.relative_to(self.root).parts
        if parts[0] not in ("sites", "workspace") and not (
                len(parts) >= 3 and parts[0] == "tools" and parts[2] == "draft"):
            raise ValueError("工具先改副本。")
        return path

    async def code(self, operation, args):
        if operation == "list":
            return [p.relative_to(self.root).as_posix() for p in inside(self.root, args["path"]).iterdir()]
        if operation == "read":
            return inside(self.root, args["path"]).read_text(encoding="utf-8")
        path = self.editable(args["path"])
        if operation == "write":
            self.room()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(args["text"], encoding="utf-8", newline="\n")
            return "写好了。"
        if operation == "command":
            return (await self.command(args["argv"], path, {}, self.limits["seconds"])).decode(errors="replace")
        raise ValueError("没有这个做法。")

    def clean(self):
        cutoff = self.clock.now() - self.limits["raw_seconds"]
        for path in (self.root / "raw").rglob("*"):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    inside(self.root / "raw", path.relative_to(self.root / "raw")).unlink()
            except FileNotFoundError:
                pass  # 工具自己的临时文件，刚被它删了
        with self.db:
            self.db.execute("DELETE FROM calls WHERE at < ?", (cutoff,))
