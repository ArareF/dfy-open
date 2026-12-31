"""创作工具共用的出口和文件收发，作品在沙盒里留着。"""
import asyncio
import base64
import json
import mimetypes
import os
from pathlib import Path
import sys

import httpx

from sandbox.runtime import inside, result


def file_id(id):
    return base64.urlsafe_b64encode(id.encode()).decode().rstrip("=")


def chosen(root, call_args, context):
    """参数里挑中的原文或作品，把里面的文件拿出来。"""
    source = call_args.get("source", "")
    if not source:
        return []
    names = context["items"][source]["images"] if source in context["items"] else [context["works"][source]["file"]]
    return [{"name": Path(name).name, "path": name, "mime": mimetypes.guess_type(name)[0] or "application/octet-stream",
             "data": base64.b64encode(inside(root, name).read_bytes()).decode()} for name in names]


class Client:
    def __init__(self, root, post):
        self.root, self.post = Path(root), post

    def refs(self, call):
        return chosen(self.root, call["args"], call["context"])

    async def stop(self, call):
        """订阅那边还在做的也停下。"""
        catalog = await self.post("/creative", {})
        for provider in {p for kind in catalog["providers"].values() for p in kind if p.startswith("codex_")}:
            await self.post("/creative/stop", {"id": call["id"] + ":" + provider})
        return result("停下了，做好的部分还在。")

    def keep(self, call, media):
        suffix = {"image/webp": ".webp", "audio/opus": ".opus", "video/mp4": ".mp4"}[media["mime"]]
        path = inside(self.root / "works", file_id(call["id"]) + suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(media["data"], validate=True))
        return path.relative_to(self.root).as_posix()

    async def make(self, call, kind, params, catalog):
        last = result("还没接上，暂时做不了。", "failed")
        for provider in catalog["providers"][kind]:
            if kind == "draw" and provider == "codex_image" and call["args"].get("skip_codex"):
                continue
            # 有歌词必须交给会唱的；纯音乐优先用 Sound。
            if provider == "codex_sound" and params.get("lyrics"):
                continue
            got = await self.post("/paid", {"id": call["id"] + ":" + provider, "provider": provider, "params": params})
            if got["state"] == "uncertain" and provider.startswith("codex_"):
                recovered = await self.post("/creative/result", {"id": call["id"] + ":" + provider})
                got = {"state": "done", "data": recovered}
            if got["state"] == "question":
                return got
            if got["state"] == "done":
                got = got["data"]
            if got["state"] == "done":
                path = self.keep(call, got["media"])
                return result({"draw": "画好了。", "animate": "动起来了。", "music": "曲子写好了。", "sound": "声音做好了。"}[kind],
                    images=[path] if kind == "draw" else [], files=[{"path": path, "description": params["prompt"]}])
            last = got
        return result(last["text"], last["state"])


def run(action):
    async def main():
        async with httpx.AsyncClient(base_url=os.environ["EXIT_URL"],
                headers={"Authorization": "Bearer " + os.environ["EXIT_TOKEN"]}, timeout=None) as http:
            async def post(path, body):
                response = await http.post(path, json=body)
                response.raise_for_status()
                return response.json()
            try:
                client, call = Client(os.environ["SANDBOX_ROOT"], post), json.load(sys.stdin)
                got = await (client.stop(call) if call["action"] == "cancel" else action(client, call))
            except (httpx.HTTPError, OSError, ValueError, KeyError) as error:
                print(type(error).__name__, file=sys.stderr)
                got = result("做到一半卡住了，没做完，做好的部分还在。", "failed")
            print(json.dumps(got, ensure_ascii=False))
    asyncio.run(main())
