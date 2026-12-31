"""排着做、写代码、作品：订阅共用一条队列，重启接着排，提问留会话。"""
import asyncio
import base64
import hmac
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3

from aiohttp import web
import httpx
from PIL import Image
from playwright.async_api import Error, async_playwright

from dfy import config


async def screenshot(url):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=["--mute-audio"])
        try:
            page = await browser.new_page(viewport=config.CODER_VIEWPORT)
            errors = []
            page.on("pageerror", errors.append)
            response = await page.goto(url, wait_until="networkidle", timeout=config.EXIT_SECONDS * 1000)
            if not response.ok or errors:
                raise ValueError("作品还没跑起来。")
            out = BytesIO()
            Image.open(BytesIO(await page.screenshot())).save(out, "WEBP", quality=config.WORK_QUALITY)
            return base64.b64encode(out.getvalue()).decode()
        finally:
            await browser.close()


class Jobs:
    def __init__(self, root, clock, run, post, shot):
        """run(job, remember)、post(沙盒路径, 参数)、shot(url) 都可换成假的。"""
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(root / "jobs.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, at REAL, spec TEXT, result TEXT)")
        self.clock, self.run, self.post, self.shot = clock, run, post, shot
        self.tasks, self.lock = {}, asyncio.Lock()

    def get(self, id):
        return json.loads(self.db.execute("SELECT result FROM jobs WHERE id=?", (id,)).fetchone()[0])

    def save(self, job, got):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO jobs VALUES (?, ?, ?, ?)",
                (job["id"], self.clock.now(), json.dumps(job), json.dumps(got)))

    def start(self, job):
        if not re.fullmatch(r"[\w:.-]+", job["id"]) or job["id"] in (".", ".."):
            raise ValueError("任务名字不对。")
        if job["mode"] not in ("image", "sound", "code"):
            raise ValueError("没有这个做法。")
        row = self.db.execute("SELECT result FROM jobs WHERE id=?", (job["id"],)).fetchone()
        if row:
            return json.loads(row[0])
        self.save(job, {"state": "queued", "text": "排着呢。"})
        self.tasks[job["id"]] = asyncio.create_task(self.execute(job))
        return self.get(job["id"])

    async def execute(self, job):
        args = job["args"]
        got = {"files": []}
        def remember(thread):
            args["thread"] = thread
            self.save(job, {"state": "running", "text": "还在做。", "thread": thread})
        try:
            async with self.lock:
                self.save(job, {"state": "running", "text": "还在做。"})
                if job["mode"] == "code":
                    project = args["project"]
                    if not re.fullmatch(r"[\w-]+", project):
                        raise ValueError("作品名字不对。")
                    await self.post("/code", {"operation": "write", "args": {
                        "path": f"workspace/{project}/request.txt", "text": args["prompt"]}})
                    if not args["thread"]:
                        previous = self.db.execute("SELECT result FROM jobs WHERE id != ? AND json_extract(spec, '$.args.project')=? ORDER BY at DESC LIMIT 1",
                                                   (job["id"], project)).fetchone()
                        if previous:
                            args["thread"] = json.loads(previous[0]).get("thread", "")
                got = await self.run(job, remember)
                if job["mode"] == "code" and got["state"] == "done":
                    got = await self.finish(args, got)
        except asyncio.CancelledError:
            self.save(job, {"state": "failed", "text": "停下了，做好的部分还在。", "thread": args.get("thread", "")})
            raise
        except (OSError, ValueError, KeyError, IndexError, TypeError, TimeoutError, httpx.HTTPError, Error) as error:
            got = got | {"state": "failed", "text": "放不下了" if str(error) == "放不下了" else "做到一半出错了，没做完，做好的部分还在。", "thread": args.get("thread", "")}
        finally:
            self.tasks.pop(job["id"], None)
        args["refs"] = []
        self.save(job, got)

    async def finish(self, args, got):
        if not got["check"] or not got["files"]:
            return got | {"state": "failed", "text": "还没试好，做好的部分留着。"}
        for work in got["files"]:
            path = PurePosixPath(work["path"])
            if path.parts[0] != "works" or ".." in path.parts or "\\" in work["path"]:
                raise ValueError("作品要放在作品里。")
            await self.post("/file/" + path.as_posix(), None)
        await self.post("/code", {"operation": "command", "args": {
            "path": "workspace/" + args["project"], "argv": got["check"]}})
        preview = PurePosixPath(got["preview"])
        if not got["preview"].startswith("sites/") or ".." in preview.parts or "\\" in got["preview"]:
            return got | {"state": "failed", "text": "还没跑出能看的样子，做好的部分留着。"}
        got["screenshot"] = await self.shot(preview.as_posix())
        if args["tool"]:
            try:
                await self.post("/tools/install", {"name": args["tool"]})
            except httpx.HTTPStatusError:
                return got | {"state": "failed", "text": "新改的那版没试通，还是先用原来的。"}
        return got

    async def stop(self, id):
        if id in self.tasks:
            task = self.tasks.pop(id)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            job = json.loads(self.db.execute("SELECT spec FROM jobs WHERE id=?", (id,)).fetchone()[0])
            self.save(job, {"state": "failed", "text": "停下了，做好的部分还在。", "thread": job["args"].get("thread", "")})
            return self.get(id)
        return {"state": "failed", "text": "没有在做这件事。"}

    def restore(self):
        for row in self.db.execute("SELECT spec, result FROM jobs").fetchall():
            job, got = json.loads(row["spec"]), json.loads(row["result"])
            if got["state"] in ("queued", "running"):
                if job["mode"] != "code" and got["state"] == "running":
                    self.save(job, {"state": "uncertain", "text": "刚才断了，不知道做好没有。"})
                else:
                    self.tasks[job["id"]] = asyncio.create_task(self.execute(job))

    def clean(self):
        with self.db:
            self.db.execute("UPDATE jobs SET result=json_remove(result, '$.screenshot') WHERE at < ?",
                            (self.clock.now() - config.RAW_SECONDS,))
            self.db.execute("UPDATE jobs SET result=json_set(json_remove(result, '$.media'), '$.state', 'failed', '$.text', ?) "
                            "WHERE at < ? AND json_type(result, '$.media') IS NOT NULL",
                            ("临时留的那份到期清掉了，作品还在。", self.clock.now() - config.RAW_SECONDS))

    async def close(self):
        """没做完的照原样记着，下次开起来由 restore 接着办。"""
        pending = self.db.execute("SELECT spec, result FROM jobs WHERE json_extract(result, '$.state') IN ('queued','running')").fetchall()
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for spec, got in pending:
            self.save(json.loads(spec), json.loads(got))
        self.db.close()


def application(jobs, token):
    @web.middleware
    async def guard(request, handler):
        if not hmac.compare_digest(request.headers.get("Authorization", ""), "Bearer " + token):
            raise web.HTTPUnauthorized()
        try:
            return web.json_response(await handler(request))
        except (ValueError, KeyError, TypeError) as error:
            return web.json_response({"state": "failed", "text": "这次没能接下。", "error": type(error).__name__}, status=400)
    app = web.Application(middlewares=[guard], client_max_size=config.CODER_BYTES)
    async def start(request):
        return jobs.start(await request.json())
    async def get(request):
        return jobs.get(request.match_info["id"])
    async def stop(request):
        return await jobs.stop((await request.json())["id"])
    async def life(app):
        jobs.restore()
        async def clean():
            while True:
                jobs.clean()
                await jobs.clock.sleep(config.SANDBOX_POLL_SECONDS)
        cleaner = asyncio.create_task(clean())
        yield
        cleaner.cancel()
        await asyncio.gather(cleaner, return_exceptions=True)
        await jobs.close()
    app.cleanup_ctx.append(life)
    app.add_routes([web.post("/jobs", start), web.post("/jobs/stop", stop), web.get("/jobs/{id}", get)])
    return app
