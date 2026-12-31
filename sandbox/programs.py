"""写代码：后台程序、定时程序，只留最近一小段输出。"""
import asyncio
import json

from . import process as task_process


class Programs:
    def __init__(self, runtime):
        self.runtime, self.tasks = runtime, {}

    def save(self, name, spec):
        with self.runtime.db:
            self.runtime.db.execute("INSERT INTO programs VALUES (?, ?, ?) ON CONFLICT(name) "
                "DO UPDATE SET raw=excluded.raw", (name, json.dumps(spec), b""))

    async def put(self, name, argv, path, at, every):
        await self.stop(name)
        self.runtime.editable(path)
        spec = {"argv": argv, "path": path, "at": at, "every": every, "enabled": True}
        self.save(name, spec)
        self.tasks[name] = asyncio.create_task(self.run(name, spec))

    async def run(self, name, spec):
        while spec["enabled"]:
            if spec["every"] and spec["at"] < self.runtime.clock.now():
                spec["at"] += int((self.runtime.clock.now() - spec["at"]) // spec["every"]) * spec["every"]
            await self.runtime.clock.until(spec["at"])
            try:
                process = await self.runtime.spawn(spec["argv"], self.runtime.editable(spec["path"]))
            except OSError as error:
                with self.runtime.db:
                    self.runtime.db.execute("UPDATE programs SET log=? WHERE name=?", (str(error).encode(), name))
                self.ended(name, spec, f"「{name}」没能启动。" if str(error) != "放不下了" else "放不下了")
                return
            process.stdin.close()

            async def output(stream):
                while chunk := await stream.read(self.runtime.limits["log_bytes"]):
                    old = self.runtime.db.execute("SELECT log FROM programs WHERE name=?", (name,)).fetchone()[0]
                    with self.runtime.db:
                        self.runtime.db.execute("UPDATE programs SET log=? WHERE name=?",
                            ((old + chunk)[-self.runtime.limits["log_bytes"]:], name))
            streams = asyncio.gather(output(process.stdout), output(process.stderr), task_process.wait(process))
            try:
                await streams
            finally:
                streams.cancel()
                await asyncio.gather(streams, return_exceptions=True)
                drains = asyncio.gather(*(task_process.drain(stream) for stream in (process.stdout, process.stderr)))
                await self.runtime.stop(process)
                await drains
                await asyncio.gather(streams, return_exceptions=True)
            spec["returncode"] = process.returncode
            if process.returncode or not spec["every"]:
                self.ended(name, spec, f"「{name}」停了。")
                return
            spec["at"] += (int((self.runtime.clock.now() - spec["at"]) // spec["every"]) + 1) * spec["every"]
            self.save(name, spec)

    def ended(self, name, spec, text):
        spec["enabled"] = False
        self.save(name, spec)
        with self.runtime.db:
            self.runtime.db.execute("INSERT INTO events(text) VALUES (?)", (text,))

    def start(self):
        for row in self.runtime.db.execute("SELECT name, raw FROM programs"):
            spec = json.loads(row["raw"])
            if spec["enabled"]:
                self.tasks[row["name"]] = asyncio.create_task(self.run(row["name"], spec))

    async def stop(self, name):
        if name in self.tasks:
            task = self.tasks.pop(name)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        with self.runtime.db:
            self.runtime.db.execute("UPDATE programs SET raw=json_set(raw, '$.enabled', json('false')) WHERE name=?", (name,))

    async def close(self):
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
