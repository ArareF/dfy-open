"""假的模型：不出网，测试和终端演示用。"""
import json
from dataclasses import asdict
from uuid import uuid4

import httpx

from . import config
from .things import ACTIONS, Say


class Fake:
    """think(messages) 交回一条回复；decide(input, questions) 交回每道题的把握。发出去的都记在 requests 里。"""

    def __init__(self, think, decide=None):
        self.think, self.decide = think, decide
        self.requests = []
        self.transport = httpx.MockTransport(self._handle)

    async def _handle(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        if str(request.url) == config.DECISION["url"]:
            answers = self.decide(body["input"], body["questions"])
            return httpx.Response(200, json={"answers": {k: {"noul": v} for k, v in answers.items()}, "usage": {}})
        return await self.think(body["messages"])


KEYS = {"DEEPSEEK_API_KEY": "", "OPENROUTER_API_KEY": "", "GEMINI_API_KEY": ""}


def say(content="", **usage):
    """模型回了一段字。"""
    return called(content=content, **usage)


def called(*tools, content="", **usage):
    """模型叫了几个工具：每个是（名字, 参数）。"""
    message = {"role": "assistant", "content": content, "reasoning_content": "想好了。"}
    if tools:
        message["tool_calls"] = [{"id": uuid4().hex, "type": "function", "function": {
            "name": name, "arguments": json.dumps(args, ensure_ascii=False)}} for name, args in tools]
    return httpx.Response(200, json={
        "choices": [{"finish_reason": "tool_calls" if tools else "stop", "message": message}],
        "usage": {"prompt_tokens": 0, "total_tokens": 0, "cost": 0} | usage})


def act(*actions, **more):
    """大脑交出这几样。"""
    names = {cls: name for name, cls in ACTIONS.items()}
    lines = [a.text for a in actions if isinstance(a, Say)]
    if content := more.pop("content", ""):
        lines.append(content)
    tools = [(names[type(a)], asdict(a)) for a in actions if not isinstance(a, Say)]
    return called(*tools, content="\n".join(lines), **more)
