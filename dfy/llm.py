"""叫模型只走这里：想、看图、听写，还有问 Decision。每叫一次记一笔账。

消息照 OpenAI 的样子写。图写成 {"type": "image", "file": 文件名}，发的时候才读进来；
声音写成 {"type": "audio", "data": Ogg Opus 的字节}，别的格式加上 "format"。
"""
import asyncio
import base64
import json
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from . import config
from .things import Rejected, Unavailable, Unreadable


GONE = {"type": "text", "text": "（图已经没了）"}
PICTURE = {"type": "text", "text": "有张图"}


def function(name, description, properties, required=()):
    """一个函数工具。properties：参数名 → 说明，或者整段 JSON schema。"""
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "required": list(required),
        "properties": {k: {"type": "string", "description": v} if isinstance(v, str) else v
                       for k, v in properties.items()}}}}


def calls(message):
    """一条回复里叫了哪些工具：（编号, 名字, 参数）。"""
    return [(c["id"], c["function"]["name"], json.loads(c["function"]["arguments"]))
            for c in message.get("tool_calls", ())]


class Models:
    def __init__(self, clock, record, keys, files, transport=None):
        self.clock, self.record, self.keys, self.files = clock, record, keys, files
        self.http = httpx.AsyncClient(transport=transport, timeout=config.MODEL_SECONDS)

    async def chat(self, messages, purpose, tools=(), model=config.DEEPSEEK, **extra):
        """接着这段会话想一轮，交回（她的回复, 用量）。"""
        body = {"model": model["id"], "messages": [self._outgoing(m) for m in messages],
                "max_tokens": config.MAX_TOKENS} | model["extra"] | extra
        if tools:
            body["tools"] = list(tools)
        self._fit(body, [(m["content"], out["content"]) for m, out in zip(messages, body["messages"])
                         if isinstance(m["content"], list)])

        def parse(data):
            choice = data["choices"][0]
            if choice["finish_reason"] == "content_filter":
                raise Rejected
            if choice["finish_reason"] not in ("stop", "tool_calls"):
                raise Unavailable(choice["finish_reason"])
            got = choice["message"]
            message = {"role": "assistant", "content": got.get("content") or ""}
            message |= {k: got[k] for k in ("reasoning_content", "tool_calls") if got.get(k)}
            calls(message)
            if not any(message.get(k) for k in ("content", "reasoning_content", "tool_calls")):
                raise Unavailable("空响应")
            return message

        return await self._post(model, {"Authorization": f"Bearer {self.keys[model['key']]}"}, body, purpose, parse)

    async def decide(self, content, questions, purpose):
        """问几道是非题，交回每道“是”的把握（0 到 1）。questions：名字 → （问什么, 什么算是, 什么算不是）。"""
        body = {"model": config.DECISION["id"], "input": [self._block(p) for p in content], "questions": {
            k: {"type": "noul", "instructions": ask, "criteria": {"true_description": yes, "false_description": no}}
            for k, (ask, yes, no) in questions.items()}}
        self._fit(body, [(content, body["input"])])
        answers, _ = await self._post(config.DECISION, {"x-goog-api-key": self.keys[config.DECISION["key"]]}, body,
                                      purpose, lambda data: {k: float(data["answers"][k]["noul"]) for k in questions})
        return answers

    async def _post(self, model, headers, body, purpose, parse):
        usage = {"purpose": purpose, "model": model["id"], "at": self.clock.now(), "read": 0, "written": 0, "cost": 0,
                 "provider": urlsplit(model["url"]).hostname, "ok": False, "stage": "request"}
        try:
            async with asyncio.timeout(config.MODEL_SECONDS):
                response = await self.http.post(model["url"], headers=headers, json=body)
            if response.status_code == 400 and any(
                    s in response.text for s in ("Content Exists Risk", "Input blocked", "Prohibited Use")):
                raise Rejected
            if response.status_code != 200:
                usage["stage"] = f"HTTP {response.status_code}"
                raise (Unreadable if response.status_code == 400 else Unavailable)(f"HTTP {response.status_code}")
            usage["stage"] = "response"
            data = response.json()
            usage |= self._spent(model, data["usage"], usage["at"])
            usage["stage"] = "parse"
            result = parse(data)
            usage["ok"] = True
            usage["stage"] = "done"
            return result, usage
        except (httpx.TransportError, TimeoutError, KeyError, IndexError, TypeError, ValueError) as error:
            raise Unavailable(repr(error)) from error
        finally:
            self.record(usage)

    def _spent(self, model, usage, at):
        read = usage.get("prompt_tokens", usage.get("total_input_tokens", 0))
        written = usage["total_tokens"] - read if "total_tokens" in usage else usage.get("completion_tokens", 0)
        if "price" not in model:
            return {"read": read, "written": written, "cost": usage["cost"]}
        hit = usage.get("prompt_cache_hit_tokens", usage.get("prompt_tokens_details", {}).get("cached_tokens", 0))
        a, b, c = model["price"]
        cost = (hit * a + (read - hit) * b + written * c) / 1e6
        utc = datetime.fromtimestamp(at, timezone.utc)
        peak = utc.weekday() < 5 and any(start <= utc.hour < end for start, end in config.PEAK_HOURS_UTC)
        if model["key"] == "DEEPSEEK_API_KEY" and not peak:
            cost *= config.OFFPEAK
        return {"read": read, "written": written, "cost": cost}

    def _fit(self, body, contents):
        """按实际请求大小成批退掉旧图，留下半包空间，避免每轮打断缓存。"""
        def size(value):
            return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())

        total = size(body)
        if total <= config.MODEL_BYTES:
            return
        pictures = [(source, output, n) for source, output in contents
                    for n, part in enumerate(source) if part["type"] == "image"]
        for index, (source, output, n) in enumerate(pictures):
            if total <= config.MODEL_BYTES // 2 or (index == len(pictures) - 1 and total <= config.MODEL_BYTES):
                break
            total -= size(output[n]) - size(PICTURE)
            source[n] = output[n] = PICTURE.copy()

    def _read(self, part):
        """图过了日子会删，删了的交回空的。"""
        if "webp" in part:
            return base64.b64encode(part["webp"]).decode("ascii")
        file = self.files / part["file"]
        return base64.b64encode(file.read_bytes()).decode() if file.exists() else ""

    def _outgoing(self, message):
        if isinstance(message["content"], str):
            return message
        return message | {"content": [self._part(p) for p in message["content"]]}

    def _part(self, part):
        if part["type"] == "image":
            data = self._read(part)
            return {"type": "image_url", "image_url": {"url": f"data:image/webp;base64,{data}"}} if data else GONE
        if part["type"] == "audio":
            return {"type": "input_audio", "input_audio": {"data": base64.b64encode(part["data"]).decode(),
                                                           "format": part.get("format", "ogg")}}
        return part

    def _block(self, part):
        if part["type"] == "image":
            data = self._read(part)
            if not data:
                return GONE
            block = {"type": "image", "mime_type": "image/webp", "data": data}
            if "resolution" in part:
                block["resolution"] = part["resolution"]
            return block
        return part

    async def close(self):
        await self.http.aclose()
