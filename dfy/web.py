"""DeepSeek 的搜索和抓取（第 5、9 节）：身体自己出网，不经它的电脑。

Search / Fetch 是普通的 HTTP 接口（10-27 核实：不是会话里的内置工具），用身体的 key，按成功次数计费，
和 token 无关。这里只管发请求、把 JSON 交回来；遮挡、见闻、去重、记账由工具那层做（dfy/tools/web.py），
原始返回也在那儿记进事件表，回放时换成按记录作答的实现（dfy/replay.py 的 ReplayWeb）。
一次请求有墙钟总时限（config.WEB_DEADLINE_SECONDS，和 llm._post 一样边读边看表）：调用期间不写事件，
存活信号不刷新，不能比 ALIVE_STALE 还久。
"""

import json
import time

import httpx

from . import config


class WebError(RuntimeError):
    """连不上、超时、API 报错。内容里藏的指令不算，那是工具那层过遮挡的事。"""


class Web:
    def __init__(self, key: str, transport: httpx.BaseTransport | None = None,
                 deadline: float = config.WEB_DEADLINE_SECONDS):
        self._key = key
        self._deadline = deadline
        self._http = httpx.Client(transport=transport, timeout=None)  # 超时按每次请求给（_post）

    def search(self, query: str, count: int = config.SEARCH_COUNT) -> dict:
        """搜网页：{results: [...]}，一条都没有时 results 是空的。"""
        return self._post(config.DEEPSEEK_SEARCH_URL, {"query": query, "count": count})

    def fetch(self, url: str) -> dict:
        """取一页的正文：{title, content}，content 是 Markdown。"""
        return self._post(config.DEEPSEEK_FETCH_URL, {"url": url})

    def _post(self, url: str, body: dict) -> dict:
        """边读边看表（httpx 的超时只管每一步各自多久）。最坏是快到点时又卡住一次读超时，约两倍 deadline。"""
        budget = self._deadline
        deadline = time.monotonic() + budget
        timeout = httpx.Timeout(budget, connect=min(budget, config.LLM_CONNECT_SECONDS))
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        try:
            with self._http.stream("POST", url, json=body, headers=headers, timeout=timeout) as r:
                raw = bytearray()
                for chunk in r.iter_bytes():
                    raw += chunk
                    if time.monotonic() > deadline:
                        raise httpx.TimeoutException(f"超过 {budget:g} 秒还没回完", request=r.request)
                text = bytes(raw).decode(r.encoding or "utf-8", errors="replace")
        except httpx.HTTPError as e:
            raise WebError(f"{type(e).__name__}: {e}") from e
        if r.status_code != 200:
            raise WebError(_error(r.status_code, text))
        try:
            data = json.loads(text)
        except ValueError as e:
            raise WebError("交回来的不是 JSON") from e
        if not isinstance(data, dict):
            raise WebError("交回来的东西看不懂")
        return data


def _error(status: int, text: str) -> str:
    if status in (401, 403):
        return f"DeepSeek 说 HTTP {status}：鉴权失败"
    try:
        message = json.loads(text).get("error", {}).get("message")
    except (ValueError, AttributeError):
        message = None
    return f"DeepSeek 说 HTTP {status}：{message or text[:200]}"
