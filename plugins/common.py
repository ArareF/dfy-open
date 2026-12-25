"""插件和工作室共用的样板：启动服务、能力声明、动手的回执、按段切正文、每次调用的总时限。

只用 mcp（连同它带的 mcp_types）和标准库（插件不依赖 dfy）；工作室随新手装备一起分发这份代码。
"""

import functools
import hmac
import logging
import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, TransportSecuritySettings
from mcp_types import CallToolResult, TextContent

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
# 一次工具调用最多做多久。比身体那边的 PLUGIN_TIMEOUT_SECONDS（60 秒）短：到点由插件自己报错、不改当前页，
# 不让身体先超时走开、插件线程却还在后面跑完把"当前页"换掉（同步工具跑在线程里，身体那边断开也停不下来）
CALL_SECONDS = 45

_deadline: ContextVar[float | None] = ContextVar("deadline", default=None)


def meta(**dfy: Any) -> dict:
    """第 5 节的能力声明，放在工具的 _meta.dfy 里。"""
    return {"dfy": dfy}


def acted(text: str, url: str = "") -> CallToolResult:
    """动手做成了：交回一句话；有链接（她发的那一条、点了赞的那一页）放在结构化结果的 url 里。
    没做成的不走这里：报 ToolError，原样写平台怎么说的；做没做成说不准的报 Unsure。"""
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content={"url": url} if url else {})


class Unsure(ToolError):
    """动手的那一下做没做成说不准：请求发出去了、按钮点了，没等到结果（平台没回音、回的看不懂、页面没变过来）。
    原样说怎么回事、接下来怎么办。动手的工具包上 outcome，交回身体时另标 unsure，身体照"可能做了、也可能没做"记，
    不说成没做成。"""


def outcome(fn):
    """动手的工具包一层（放在 @srv.tool 下面）：说不准的（Unsure）交回 is_error 的结果、结构化结果里标 unsure；
    做成了（acted）、没做成（ToolError）照旧。MCP 把报错一律写成 is_error 的一句话，分不出这一种。
    代码崩了（ToolError 以外的错）也算说不准：崩在点之前还是之后，插件自己也不知道。"""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Unsure as e:
            said = str(e)
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001  崩在哪一步都有可能
            log.exception("动手的 %s 出了没料到的错", fn.__name__)
            said = f"插件出了没料到的错（{type(e).__name__}: {e}），不知道做成没有：先看一眼再决定要不要重来"
        return CallToolResult(content=[TextContent(type="text", text=said)], structured_content={"unsure": True},
                              is_error=True)
    return run


# ---- 总时限 ----

class TimeUp(ToolError):
    """这一次调用的总时限到了（remaining 报的）。还没动手时就是没做；动手点下去以后碰上它不是没做完，
    接住的那边按说不准说（Unsure），见 plugins/browser/x.py、plugins/youtube/hands.py 的 _click_then。"""


@contextmanager
def budget(seconds: float | None = None) -> Iterator[None]:
    """这一次调用的总时限（默认 CALL_SECONDS）。里面的每一步用 remaining() 截短自己的超时；
    已经在时限里的，沿用外面那个。"""
    if _deadline.get() is not None:
        yield
        return
    token = _deadline.set(time.monotonic() + (CALL_SECONDS if seconds is None else seconds))
    try:
        yield
    finally:
        _deadline.reset(token)


def remaining(cap: float) -> float:
    """这一步最多还能等多久：不超过 cap，也不超过总时限剩下的。时限到了就报错。"""
    deadline = _deadline.get()
    if deadline is None:
        return cap
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeUp("这一步太久了，没做完，当前页没变")
    return min(cap, left)


CALL_WAIT_SECONDS = 15  # 上一步仍占着标签页时最多等多久，计入本次调用的总时限


@contextmanager
def locked_step(lock) -> Iterator[None]:
    """同一标签页的动作串行执行，超时或失败后释放占用。"""
    with budget():
        if not lock.acquire(timeout=remaining(CALL_WAIT_SECONDS)):
            raise ToolError("上一步还没做完，等一下再试")
        try:
            yield
        finally:
            lock.release()


def check_time() -> None:
    """改状态之前再看一眼：超了时限就不改，照实报错。"""
    remaining(1.0)


def save_private(path: Path, text: str) -> None:
    """凭证从创建临时文件起就只给当前用户读写。"""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".partial", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


# ---- 页 ----

def split(text: str, limit: int) -> list[str]:
    """按段落切成每段不超过 limit 字：放不下的段落挪到下一段；一个段落本身太长，就先填满这一段再硬切。"""
    if not text:
        return ["（这一页没有字）"]
    parts, cur = [], ""
    for para in text.split("\n"):
        piece = f"\n{para}" if cur else para
        while len(cur) + len(piece) > limit:
            if cur and len(para) <= limit:
                parts.append(cur)
                cur, piece = "", para
                continue
            room = limit - len(cur)
            parts.append(cur + piece[:room])
            cur, piece = "", piece[room:]
        cur += piece
    if cur:
        parts.append(cur)
    return parts


def cut(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[:limit] + "…"


# ---- 启动 ----

def serve(server: MCPServer, name: str, default_port: int, default_host: str,
          max_request_body: int = DEFAULT_MAX_REQUEST_BODY_SIZE) -> None:
    """监听所有网卡上的 {NAME}_PORT，只接受 Host 头是 {NAME}_ALLOWED_HOST 的请求（防 DNS 重绑定）。
    设了 {NAME}_TOKEN 的，还要带着 Authorization: Bearer <令牌> 来。请求体超过 max_request_body 回 413。"""
    import uvicorn

    prefix = name.upper()
    port = int(os.environ.get(f"{prefix}_PORT", default_port))
    app = http_app(server, os.environ.get(f"{prefix}_ALLOWED_HOST", f"{default_host}:{port}"),
                   os.environ.get(f"{prefix}_TOKEN", ""), max_request_body)
    uvicorn.run(app, host="0.0.0.0", port=port, log_level=server.settings.log_level.lower())


def http_app(server: MCPServer, allowed_host: str, token: str = "",
             max_request_body: int = DEFAULT_MAX_REQUEST_BODY_SIZE):
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=[allowed_host])
    app = server.streamable_http_app(transport_security=security, host="0.0.0.0",
                                     max_request_body_size=max_request_body)
    return require_token(app, token) if token else app


def require_token(app, token: str):
    """ASGI 外面包一层：HTTP 请求不带对的令牌就回 401，不进 MCP。生命周期等别的事件照常交进去。"""
    want = f"Bearer {token}".encode()

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            got = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(got, want):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
                await send({"type": "http.response.body", "body": "令牌不对".encode()})
                return
        await app(scope, receive, send)

    return guarded
