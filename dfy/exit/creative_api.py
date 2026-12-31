"""画画、音乐和声音：各家的请求与回包，字段照外部接口。"""
import asyncio
import base64

import httpx

from .. import config


def payload(data, mime):
    return {"data": base64.b64encode(data).decode(), "mime": mime}


def picture(ref):
    return f"data:{ref['mime']};base64,{ref['data']}"


class NoPicture(ValueError):
    def __init__(self, cost):
        super().__init__("没收到图片。")
        self.cost = cost


def image_result(data, cost):
    if not data:
        raise NoPicture(cost)
    return data, cost


class APIs:
    def __init__(self, clock, transport=None):
        self.clock, self.transport = clock, transport

    async def call(self, kind, args, key):
        async with httpx.AsyncClient(transport=self.transport, timeout=config.CREATIVE_API_SECONDS) as http:
            async with asyncio.timeout(config.CREATIVE_API_SECONDS):
                return await getattr(self, kind)(http, args, key)

    async def post(self, http, url, headers, **body):
        response = await http.post(url, headers=headers, **body)
        response.raise_for_status()
        return response.json()

    async def openai(self, http, args, key):
        spec = config.CREATIVE_IMAGE_MODELS["openai"]
        body = {"model": spec["model"], "prompt": args["prompt"], "size": args["size"], "quality": "auto"}
        headers = {"Authorization": "Bearer " + key}
        refs = args["refs"]
        if refs:
            files = [("image[]", (ref["name"], base64.b64decode(ref["data"], validate=True), ref["mime"])) for ref in refs]
            got = await self.post(http, config.CREATIVE_OPENAI + "edits", headers, data=body, files=files)
        else:
            got = await self.post(http, config.CREATIVE_OPENAI + "generations", headers, json=body)
        usage = got["usage"]
        details = usage["input_tokens_details"]
        prices = spec["price"]
        cost = (details["text_tokens"] * prices[0] + details["image_tokens"] * prices[1]
                + usage["output_tokens"] * prices[2]) / config.CREATIVE_MILLION
        images = got.get("data", [])
        return image_result({"data": images[0]["b64_json"], "mime": "image/png"} if images and images[0].get("b64_json") else None, cost)

    async def gemini(self, http, args, key):
        spec = config.CREATIVE_IMAGE_MODELS["gemini"]
        parts = [{"text": args["prompt"]}, *({"inline_data": {"mime_type": r["mime"], "data": r["data"]}} for r in args["refs"])]
        got = await self.post(http, config.CREATIVE_GEMINI.format(model=spec["model"]), {"x-goog-api-key": key}, json={
            "contents": [{"role": "user", "parts": parts}], "generationConfig": {
                "responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": args["ratio"], "imageSize": "1K"}}})
        usage, prices = got["usageMetadata"], spec["price"]
        images = sum(d["tokenCount"] for d in usage.get("candidatesTokensDetails", []) if d["modality"] == "IMAGE")
        text = usage.get("candidatesTokenCount", 0) - images + usage.get("thoughtsTokenCount", 0)
        cost = (usage["promptTokenCount"] * prices[0] + text * prices[1] + images * prices[2]) / config.CREATIVE_MILLION
        images = [p["inlineData"] for c in got.get("candidates", []) for p in c.get("content", {}).get("parts", [])
                  if "inlineData" in p and not p.get("thought") and p["inlineData"].get("data")]
        return image_result({"data": images[0]["data"], "mime": images[0]["mimeType"]} if images else None, cost)

    async def xai(self, http, args, key):
        body = {"model": config.CREATIVE_IMAGE_MODELS["xai"]["model"], "prompt": args["prompt"],
                "aspect_ratio": args["ratio"], "resolution": "1k", "quality": "auto", "response_format": "b64_json"}
        refs = [{"url": picture(r), "type": "image_url"} for r in args["refs"]]
        if refs:
            body["image" if len(refs) == 1 else "images"] = refs[0] if len(refs) == 1 else refs
        got = await self.post(http, config.CREATIVE_XAI + "images/" + ("edits" if refs else "generations"),
                              {"Authorization": "Bearer " + key}, json=body)
        cost = got["usage"]["cost_in_usd_ticks"] / config.CREATIVE_TICKS
        images = got.get("data", [])
        return image_result({"data": images[0]["b64_json"], "mime": "image/png"} if images and images[0].get("b64_json") else None, cost)

    async def animate(self, http, args, key):
        headers = {"Authorization": "Bearer " + key}
        got = await self.post(http, config.CREATIVE_XAI + "videos/generations", headers, json={
            "model": config.CREATIVE_VIDEO_MODEL, "prompt": args["prompt"], "duration": args["seconds"],
            "resolution": "720p", "generate_audio": False, "image": {"url": picture(args["refs"][0])}})
        task = got["request_id"]
        while True:
            await self.clock.sleep(config.CREATIVE_POLL)
            response = await http.get(config.CREATIVE_XAI + "videos/" + task, headers=headers)
            response.raise_for_status()
            got = response.json()
            if got["status"] == "done":
                break
            if got["status"] not in ("pending", "in_progress", "processing", "queued"):
                raise ValueError("动图没做成。")
        video = await http.get(got["video"]["url"])
        video.raise_for_status()
        cost = got.get("usage", {}).get("cost_in_usd_ticks", args["seconds"] * config.CREATIVE_VIDEO_PRICE * config.CREATIVE_TICKS)
        return payload(video.content, "video/mp4"), cost / config.CREATIVE_TICKS

    async def music(self, http, args, key):
        with_refs = bool(args["refs"])
        text = args["prompt"] + ("\n歌词：\n" + args["lyrics"] if args["lyrics"] else "\n只写纯音乐，没有人声。")
        given = [{"type": "text", "text": text}, *({"type": "image", "mime_type": r["mime"], "data": r["data"]} for r in args["refs"])]
        got = await self.post(http, config.CREATIVE_MUSIC_URL,
            {"x-goog-api-key": key, "Api-Revision": config.CREATIVE_MUSIC_REVISION}, json={
                "model": config.CREATIVE_MUSIC_MODELS[with_refs], "input": given if with_refs else text})
        block = [b for step in got["steps"] for b in step["content"] if b["type"] == "audio"][0]
        data = base64.b64decode(block["data"], validate=True)
        mime = "audio/wav" if data[:4] == b"RIFF" else "audio/mpeg"
        return payload(data, mime), config.CREATIVE_MUSIC_PRICES[with_refs]
