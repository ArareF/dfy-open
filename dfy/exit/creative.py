"""想做的东西、画画、音乐和声音、写代码：在出口登记各家，秘密留在出口外。"""
import asyncio
import base64
from collections import defaultdict
from io import BytesIO
import mimetypes
from pathlib import Path

import httpx
from PIL import Image

from .. import config
from ..face.sound import music
from ..things import Unavailable
from .creative_api import APIs, NoPicture, payload
from .gate import Provider


def content(args):
    return "\n".join(args.get(k, "") for k in ("prompt", "lyrics")), [
        (r["name"], base64.b64decode(r["data"], validate=True)) for r in args.get("refs", [])]


async def compact(result):
    data = base64.b64decode(result["data"], validate=True)
    if result["mime"].startswith("image/"):
        out = BytesIO()
        Image.open(BytesIO(data)).save(out, "WEBP", quality=config.WORK_QUALITY)
        return payload(out.getvalue(), "image/webp")
    if result["mime"].startswith("audio/"):
        return payload(await music(data), "audio/opus")
    if result["mime"] != "video/mp4" or data[4:8] != b"ftyp":
        raise ValueError("交回来的不是视频。")
    return result


class Creative:
    def __init__(self, env, clock, transport=None):
        self.env, self.clock, self.transport = env, clock, transport
        self.api = APIs(clock, transport)
        self.locks = defaultdict(asyncio.Lock)
        self.names = {kind: [] for kind in ("draw", "animate", "music", "sound", "code")}

    def connect(self, gate):
        def add(name, kind, key, call, model):
            if self.env.get(key):
                gate.providers[name] = Provider(key, call, content, model)
                self.names[kind].append(name)
        for mode, kind in (("image", "draw"), ("sound", "sound"), ("code", "code")):
            add("codex_" + mode, kind, "CODEX_TOKEN", self.codex(mode),
                lambda args, mode=mode: config.CODER_MODELS["middle"] if mode == "code" else "")
        if self.env.get("CODEX_TOKEN"):
            self.names["music"].append("codex_sound")
        for kind, spec in config.CREATIVE_IMAGE_MODELS.items():
            add("draw_" + kind, "draw", spec["key"], self.adapter(kind), lambda args, spec=spec: spec["model"])
        add("animate_xai", "animate", "XAI_API_KEY", self.adapter("animate"), lambda args: config.CREATIVE_VIDEO_MODEL)
        add("music_lyria", "music", "GEMINI_API_KEY", self.adapter("music"),
            lambda args: config.CREATIVE_MUSIC_MODELS[bool(args["refs"])])

    def catalog(self, args):
        refs = []
        if args.get("self"):
            for name in config.CREATIVE_SELF_REFS:
                path = Path(name)
                refs.append(payload(path.read_bytes(), mimetypes.guess_type(path)[0]) | {"name": path.name})
        return {"providers": self.names, "refs": refs, "size": config.CREATIVE_IMAGE_SIZE,
                "ratio": config.CREATIVE_RATIO, "video_seconds": config.CREATIVE_VIDEO_SECONDS,
                "video_max": config.CREATIVE_VIDEO_MAX_SECONDS, "sound_seconds": config.CREATIVE_SOUND_SECONDS,
                "sound_max": config.CREATIVE_MAX_SOUND_SECONDS}

    def adapter(self, kind):
        async def call(args, key, id):
            async with self.locks[kind]:
                cost = 0
                try:
                    media, cost = await self.api.call(kind, args, key)
                    result = {"state": "done", "media": await compact(media)}
                except NoPicture as error:
                    cost = error.cost
                    result = {"state": "failed", "text": str(error)}
                except httpx.HTTPStatusError as error:
                    status = error.response.status_code
                    text = "额度用完了。" if status == 429 else "发过去被拒了，没做。"
                    result = {"state": "failed", "text": text}
                except (httpx.HTTPError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError, Unavailable):
                    result = {"state": "failed", "text": "中间出错了，没做出来。"}
                return {"result": result, "cost": cost}
        return call

    def codex(self, mode):
        async def call(args, key, id):
            try:
                async with self.client(key) as http:
                    response = await http.post("/jobs", json={"id": id, "mode": mode, "args": args})
                    response.raise_for_status()
                    got = await self.wait(http, id, response.json())
            except (ValueError, KeyError, TypeError, OSError, Unavailable):
                got = {"state": "failed", "text": "半路断了，没做出来。"}
            return {"result": got, "cost": 0}
        return call

    def client(self, key):
        return httpx.AsyncClient(base_url=self.env["CODEX_URL"], headers={"Authorization": "Bearer " + key},
                                 timeout=config.CREATIVE_API_SECONDS, transport=self.transport)

    async def wait(self, http, id, got):
        while got["state"] in ("queued", "running"):
            await self.clock.sleep(config.CREATIVE_POLL)
            response = await http.get("/jobs/" + id)
            response.raise_for_status()
            got = response.json()
        if got["state"] == "done" and "media" in got:
            got = {"state": "done", "media": await compact(got["media"])}
        return got

    async def result(self, args):
        async with self.client(self.env["CODEX_TOKEN"]) as http:
            response = await http.get("/jobs/" + args["id"])
            response.raise_for_status()
            return await self.wait(http, args["id"], response.json())

    async def stop(self, args):
        async with self.client(self.env["CODEX_TOKEN"]) as http:
            response = await http.post("/jobs/stop", json={"id": args["id"]})
            response.raise_for_status()
            return response.json()
