"""身体这边的插件客户端（第 5 节）。外面的工具是 MCP 服务：现在只有工作室，跑在单独的容器
（studio_inner 网络），都由身体单向调用。设了令牌的（config.PLUGIN_TOKEN_ENV），请求带上它。

电脑一侧不可信（它随便折腾的地方），所以插件交回来的一切——能力声明、工具结果——都在这里校验。
调用和结果由身体记进事件表（plugin_io，属于病历），插件自己不写事件表；离线回放时换成按记录作答的实现。
"""

import asyncio
import base64
import binascii
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Protocol

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from . import config, images

log = logging.getLogger(__name__)

_JSON_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool}


class PluginError(RuntimeError):
    """连不上插件、超时、协议出错。工具自己报的错不算，那是结果里的 is_error。"""


class BadParams(ValueError):
    """参数不合工具的 schema（check_args）：工具箱照实告诉它，不往主循环里漏。"""


class Plugins(Protocol):
    names: tuple[str, ...]

    def list_tools(self) -> dict:
        """{插件名: {"ok": True, "tools": [...]} 或 {"ok": False, "error": "..."}}"""

    def call(self, plugin: str, tool: str, args: dict) -> dict:
        """{"is_error": bool, "structured": ..., "text": "...", "images": [{"data": base64, "mime": ...}]}；
        连不上就抛 PluginError。images 只有交回了图的工具才有（收藏夹，第 9 节）。"""


class McpPlugins:
    def __init__(self, servers: dict[str, Any], timeout: float = config.PLUGIN_TIMEOUT_SECONDS,
                 tokens: dict[str, str] | None = None, list_timeout: float = config.PLUGIN_LIST_TIMEOUT_SECONDS,
                 timeouts: dict[str, float] | None = None):
        # 值是 URL；测试里也可以是进程内的 MCPServer。令牌不给就按 config.PLUGIN_TOKEN_ENV 从环境变量取。
        # timeouts：按"插件.工具"或插件另定的等待时长（config.PLUGIN_TIMEOUTS），没写的用 timeout
        self._servers = servers
        self._timeout = timeout
        self._timeouts = config.PLUGIN_TIMEOUTS if timeouts is None else timeouts
        self._list_timeout = list_timeout
        self._tokens = tokens if tokens is not None else {
            name: os.environ[env] for name, env in config.PLUGIN_TOKEN_ENV.items() if os.environ.get(env)}
        self.names = tuple(servers)

    def list_tools(self) -> dict:
        """几个服务一起问，每个最多等 list_timeout：电脑卡住时会话开始不用串着等好几个超时。"""
        names = list(self._servers)
        results = asyncio.run(self._list_all(names))
        out = {}
        for name, r in zip(names, results):
            if isinstance(r, BaseException):  # 边界：电脑没起来、网络不通、协议不对，都照实记下
                log.warning("插件 %s 列不出工具：%s", name, r)
                out[name] = {"ok": False, "error": _describe(r)}
            else:
                out[name] = {"ok": True, "tools": r}
        return out

    def call(self, plugin: str, tool: str, args: dict) -> dict:
        try:
            return asyncio.run(self._call(plugin, tool, args))
        except Exception as e:  # 边界：同上，交给身体记成事实
            log.warning("插件 %s.%s 调用失败：%s", plugin, tool, e)
            raise PluginError(_describe(e)) from e

    async def _list_all(self, names: list[str]) -> list:
        return await asyncio.gather(*(self._list(name) for name in names), return_exceptions=True)

    async def _list(self, name: str) -> list[dict]:
        async with asyncio.timeout(self._list_timeout), self._client(name, self._list_timeout) as c:
            result = await c.list_tools()
        return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema,
                 "meta": t.meta or {}} for t in result.tools]

    @asynccontextmanager
    async def _client(self, name: str, timeout: float):
        server = self._servers[name]
        if not isinstance(server, str):
            async with Client(server, read_timeout_seconds=timeout) as c:
                yield c
            return
        token = self._tokens.get(name)
        headers = {"Authorization": f"Bearer {token}"} if token else None
        async with create_mcp_http_client(headers=headers) as http:
            transport = streamable_http_client(server, http_client=http, max_sse_event_size=config.PLUGIN_SSE_MAX_BYTES)
            async with Client(transport, read_timeout_seconds=timeout) as c:
                yield c

    def timeout_of(self, plugin: str, tool: str) -> float:
        return self._timeouts.get(f"{plugin}.{tool}") or self._timeouts.get(plugin) or self._timeout

    async def _call(self, plugin: str, tool: str, args: dict) -> dict:
        async with self._client(plugin, self.timeout_of(plugin, tool)) as c:
            r = await c.call_tool(tool, args)
        text = "\n".join(getattr(b, "text", "") for b in r.content)
        out = {"is_error": bool(r.is_error), "structured": r.structured_content, "text": text}
        pics = [{"data": b.data, "mime": b.mime_type} for b in r.content if getattr(b, "type", "") == "image"]
        if pics:
            out["images"] = pics
        return out


def _describe(e: BaseException) -> str:
    """anyio 把底层错误包在 ExceptionGroup 里，拆出真正的原因再记。"""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return f"{type(e).__name__}: {e}"


# ---- 参数 ----

def check_args(schema: dict, args: dict) -> None:
    """它给的参数先在身体这边按工具的 schema 粗查一遍（第 13 节：程序层检查参数）。

    schema 来自不可信的电脑一侧：看不懂的部分（布尔 schema、列表或奇怪的 type、不是列表的 required）跳过不查，
    只抛 BadParams，不让别的异常漏到身体的主循环里。
    """
    if not isinstance(args, dict):
        raise BadParams("参数要是一个 JSON 对象")
    props = _props(schema)
    unknown = set(args) - set(props)
    if unknown:
        raise BadParams(f"没有这些参数：{'、'.join(sorted(unknown))}")
    required = schema.get("required") if isinstance(schema, dict) else None
    missing = [k for k in required if isinstance(k, str) and k not in args] if isinstance(required, list) else []
    if missing:
        raise BadParams(f"少了参数：{'、'.join(missing)}")
    for k, v in args.items():
        if not _type_ok(props[k], v):
            raise BadParams(f"参数 {k} 的类型不对：{v!r}")


def _props(schema: Any) -> dict:
    props = schema.get("properties") if isinstance(schema, dict) else None
    return props if isinstance(props, dict) else {}


def _type_ok(spec: Any, v: Any) -> bool:
    """type 可以是一个名字或几个名字的列表；有一个对上就行，有不认识的名字就不查。"""
    kind = spec.get("type") if isinstance(spec, dict) else None
    kinds = [kind] if isinstance(kind, str) else kind if isinstance(kind, list) else []
    if not kinds or any(not isinstance(k, str) or (k not in _JSON_TYPES and k != "null") for k in kinds):
        return True
    for k in kinds:
        if k == "null":
            if v is None:
                return True
            continue
        if isinstance(v, _JSON_TYPES[k]) and (k == "boolean" or not isinstance(v, bool)):  # bool 也是 int
            return True
    return False


# ---- 工具结果 → 见闻 ----

def seen_items(structured: Any) -> tuple[str, list[dict]]:
    """插件交回的条目在这里收窄成固定的几个字段并截断：来源平台、标题、摘要、链接、发布时间。"""
    if not isinstance(structured, dict) or not isinstance(structured.get("items"), list):
        raise ValueError("结果里没有 items 列表")
    source = _text(structured.get("source"), config.SEEN_TITLE_CHARS) or "网上"
    items = []
    for raw in structured["items"][:config.SEEN_MAX_ITEMS]:
        if not isinstance(raw, dict) or not _text(raw.get("title"), 1):
            continue
        items.append({
            "title": _text(raw.get("title"), config.SEEN_TITLE_CHARS),
            "summary": _text(raw.get("summary"), config.SEEN_SUMMARY_CHARS),
            "url": _text(raw.get("url"), 500),
            "published": _text(raw.get("published"), 64),
        })
    return source, items


def page_view(structured: Any) -> dict:
    """逛网页时交回的当前这一页，收窄成固定的几个字段并截断：标题、网址、是不是搜索结果、正文这一段、链接。"""
    page = structured.get("page") if isinstance(structured, dict) else None
    if not isinstance(page, dict) or not isinstance(page.get("links"), list):
        raise ValueError("结果里没有当前这一页")
    links = []
    for raw in page["links"][:config.BROWSE_LINKS]:
        if isinstance(raw, dict) and isinstance(raw.get("n"), int) and _text(raw.get("text"), 1):
            links.append({"n": raw["n"], "text": _text(raw.get("text"), config.BROWSE_LINK_CHARS)})
    part, parts = page.get("part"), page.get("parts")
    return {
        "title": _text(page.get("title"), config.SEEN_TITLE_CHARS),
        "url": _text(page.get("url"), 500),
        "search": page.get("kind") == "search",
        "text": _text(page.get("text"), config.BROWSE_PAGE_CHARS),
        "part": part if isinstance(part, int) else 1,
        "parts": parts if isinstance(parts, int) else 1,
        "links": links,
        "images": [{"n": x["n"], "alt": _text(x.get("alt"), config.BROWSE_LINK_CHARS)}
                   for x in (page.get("images") or [])[:config.PAGE_IMAGES]
                   if isinstance(x, dict) and isinstance(x.get("n"), int)],
    }


def image_of(result: dict) -> tuple[bytes, str]:
    """插件交回的第一张图。没有、解不开就抛 ValueError。"""
    pics = result.get("images") or []
    if not pics or not isinstance(pics[0], dict):
        raise ValueError("没交回图")
    return _one_image(pics[0])


def file_of(result: dict) -> bytes:
    """工作室 get_file 交回的文件（借 images 带着，字节不进事件表）。没有、解不开、太大就抛 ValueError。"""
    pics = result.get("images") or []
    if not pics or not isinstance(pics[0], dict):
        raise ValueError("没交回文件")
    try:
        data = base64.b64decode(str(pics[0].get("data", "")), validate=True)
    except (binascii.Error, ValueError) as e:
        raise ValueError("交回的文件解不开") from e
    if len(data) > config.SEND_FILE_MAX_BYTES:
        raise ValueError("交回的文件太大了")
    return data


def _one_image(pic: dict) -> tuple[bytes, str]:
    """电脑一侧不可信，按开头几个字节认格式、查大小（不信插件说的格式）。"""
    try:
        data = base64.b64decode(str(pic.get("data", "")), validate=True)
    except (binascii.Error, ValueError) as e:
        raise ValueError("交回的图解不开") from e
    if len(data) > config.IMAGE_MAX_BYTES:
        raise ValueError("交回的图太大了")
    mime = images.sniff(data)
    if mime is None:
        raise ValueError("交回的不是能看的图")
    return data, mime


def loggable(result: dict) -> dict:
    """记进事件表的样子：图的字节不进档案（网上的图不可信、也会撑大档案），只记指纹和大小。"""
    if "images" not in result:
        return result
    out = dict(result)
    # 回放时占位图带着原来记下的样子（replay.ReplayPlugins），照原样记
    out["images"] = [p["logged"] if "logged" in p else
                     {"sha256": images.digest(p.get("data", "")), "bytes": len(str(p.get("data", ""))) * 3 // 4}
                     for p in result["images"] if isinstance(p, dict)]
    return out


def _text(v: Any, limit: int) -> str:
    s = v.strip() if isinstance(v, str) else ""
    return s if len(s) <= limit else s[:limit] + "…"
