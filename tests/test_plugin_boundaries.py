"""插件边界（审查 B1、B6、B7、B17）：不可信的声明打不崩身体，工作室只认带令牌的请求，插件一步有总时限；
插件不 import dfy，和身体同名的拼图常量对得上。"""

import ast
import base64
import socket
import threading
import time
import types
from pathlib import Path

import pytest
import uvicorn
from mcp.server.mcpserver.exceptions import ToolError

from dfy import config
from dfy.plugins import BadParams, McpPlugins, PluginError, check_args
from dfy.tools.external import tools_from
from plugins import common
from plugins.browser.server import build_server as browser_server
from studio.server import build_server as studio_server
from studio import __main__ as studio_main
from studio.workspace import MAX_FILE_BYTES, MAX_REQUEST_BYTES, Workspace

from .outside import FISH, PAGES, Tab


# ---- check_args：电脑一侧给的 schema 不可信 ----

@pytest.mark.parametrize("schema", [
    {"properties": {"q": {"type": ["string", "null"]}}},
    {"properties": {"q": True}},
    {"properties": {"q": {"type": 3}}},
    {"properties": {"q": {"type": "array"}}},
    {"properties": {"q": {}}, "required": "q"},
])
def test_odd_schemas_are_skipped_not_crashed(schema):
    check_args(schema, {"q": "x"})


@pytest.mark.parametrize("schema, args", [
    ({"properties": {"q": {"type": ["string", "null"]}}}, {"q": 1}),
    ({"properties": {"q": {"type": "integer"}}}, {"q": True}),
    ({"properties": {"q": {"type": "number"}}}, {"q": False}),
    ({"properties": "坏的"}, {"q": "x"}),
    ({"properties": {}}, ["不是对象"]),
])
def test_wrong_args_are_bad_params(schema, args):
    with pytest.raises(BadParams):
        check_args(schema, args)


def test_list_types_accept_any_of_them():
    schema = {"properties": {"q": {"type": ["integer", "null"]}}, "required": ["q"]}
    check_args(schema, {"q": None})
    check_args(schema, {"q": 3})


def test_odd_declarations_are_skipped_not_crashed():
    tool = {"name": "rss", "input_schema": {"type": "object", "properties": {"q": True}},
            "meta": {"dfy": {"label": "看", "describe": "我能看。", "level": "read", "params": "坏"}}}
    declared, skipped = tools_from({"x": {"ok": True, "tools": [tool, {"name": "y", "input_schema": "坏",
                                                                       "meta": tool["meta"]}]}})
    assert [d.tool.name for d in declared] == ["x_rss"] and set(skipped) == {"x_y"}


# ---- 工作室的令牌（B1）：服务只认带着对的令牌来的请求 ----

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def studio_url(tmp_path):
    port = _free_port()
    app = common.http_app(studio_server(Workspace(tmp_path / "w", worker_uid=None)),
                          f"127.0.0.1:{port}", "body-only-secret", MAX_REQUEST_BYTES)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True
    thread.join(10)


def test_studio_answers_only_with_the_token(studio_url, monkeypatch):
    url = {"studio": studio_url}
    good = McpPlugins(url, timeout=10, tokens={"studio": "body-only-secret"})
    listing = good.list_tools()["studio"]
    assert listing["ok"] and {"files", "run"} <= {t["name"] for t in listing["tools"]}
    assert not good.call("studio", "files", {})["is_error"]
    for tokens in ({}, {"studio": "guessed"}):
        bad = McpPlugins(url, timeout=10, tokens=tokens)
        assert not bad.list_tools()["studio"]["ok"]
        with pytest.raises(PluginError):
            bad.call("studio", "files", {})
    # 不给 tokens 就按 config.PLUGIN_TOKEN_ENV 从环境变量取
    monkeypatch.setenv("DFY_STUDIO_TOKEN", "body-only-secret")
    assert McpPlugins(url, timeout=10).list_tools()["studio"]["ok"]


# 11-04 起超过约 3.1MB 的画放不进工作室：SDK 默认只收 4MB 的请求体，base64 又大三分之一
def test_put_file_takes_a_large_file_over_http(studio_url):
    p = McpPlugins({"studio": studio_url}, timeout=30, tokens={"studio": "body-only-secret"})
    data = base64.b64encode(b"x" * MAX_FILE_BYTES).decode("ascii")
    got = p.call("studio", "put_file", {"path": "画的/大图.png", "data": data})
    assert not got["is_error"]
    too_big = base64.b64encode(b"x" * (MAX_FILE_BYTES + 1)).decode("ascii")
    got = p.call("studio", "put_file", {"path": "画的/太大.png", "data": too_big})
    assert got["is_error"] and "文件太大" in str(got)


# 12-19 起慢工具超过 15 秒切到 SSE 后，交回超 1MB 的事件（如 2MB 图 base64 后约 2.7MB）会撞库默认 1MB 上限断开
def test_large_sse_response_over_http(monkeypatch):
    import asyncio
    from mcp.server import _streamable_http_modern as modern
    from mcp.server.mcpserver import MCPServer
    from mcp_types import CallToolResult, ImageContent

    monkeypatch.setattr(modern, "_SSE_PING_INTERVAL", 0.01)
    raw = b"\x89PNG\r\n\x1a\n" + b"a" * (2 * 1024 * 1024)
    srv = MCPServer("slow")

    @srv.tool()
    async def slow_pic() -> CallToolResult:
        await asyncio.sleep(0.05)  # 超过 _SSE_PING_INTERVAL，强制走 text/event-stream
        return CallToolResult(content=[ImageContent(type="image", data=base64.b64encode(raw).decode("ascii"), mime_type="image/png")])

    port = _free_port()
    app = common.http_app(srv, f"127.0.0.1:{port}", "body-only-secret", MAX_REQUEST_BYTES)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    try:
        p = McpPlugins({"slow": f"http://127.0.0.1:{port}/mcp"}, timeout=30, tokens={"slow": "body-only-secret"})
        got = p.call("slow", "slow_pic", {})
        assert not got["is_error"]
        assert base64.b64decode(got["images"][0]["data"]) == raw
        monkeypatch.setattr(config, "PLUGIN_SSE_MAX_BYTES", 1024 * 1024)
        with pytest.raises(PluginError, match="1048576"):
            p.call("slow", "slow_pic", {})
    finally:
        server.should_exit = True
        thread.join(10)


def test_studio_starts_with_the_larger_request_limit(monkeypatch):
    served = {}
    monkeypatch.setattr(studio_main, "Workspace", lambda *a, **k: types.SimpleNamespace(prepare=lambda *a: None))
    monkeypatch.setattr(studio_main, "Jobs", lambda w: types.SimpleNamespace(resume=list, start=lambda: None))
    monkeypatch.setattr(studio_main.starter, "install", lambda w, source: [])
    monkeypatch.setattr(studio_main, "build_server", lambda w, j: None)
    monkeypatch.setattr(studio_main, "serve", lambda *a, **k: served.update(k))
    studio_main.main()
    assert served["max_request_body"] == MAX_REQUEST_BYTES


def test_listing_asks_every_plugin_even_when_one_is_down(tmp_path):
    p = McpPlugins({"down": "http://127.0.0.1:9/mcp",
                    "studio": studio_server(Workspace(tmp_path / "w", worker_uid=None))}, timeout=3)
    listing = p.list_tools()
    assert not listing["down"]["ok"] and listing["studio"]["ok"]


# ---- 插件一步的总时限（B6）和跳转落点（B17） ----

SLOW = "https://example.test/slow"
LOCAL = "https://example.test/to-local"


class SlowTab(Tab):
    def read(self) -> dict:
        url = self.history[-1]
        if url == SLOW:
            time.sleep(0.5)
            return {"url": url, "title": "慢", "text": "慢", "links": [], "images": []}
        if url == LOCAL:
            return {"url": "http://127.0.0.1:8768/mcp", "title": "内网", "text": "", "links": [], "images": []}
        if url.startswith("https://example.com:8080"):
            return {"url": url, "title": "端口", "text": "有端口", "links": [], "images": []}
        return super().read()


def test_a_step_over_the_time_limit_leaves_the_page_unchanged(monkeypatch):
    monkeypatch.setattr(common, "CALL_SECONDS", 0.2)
    tab = SlowTab()
    p = McpPlugins({"browser": browser_server(tab)})
    assert not p.call("browser", "open", {"url": FISH})["is_error"]
    slow = p.call("browser", "open", {"url": SLOW})
    assert slow["is_error"] and "太久" in slow["text"]
    # 身体看到的还是上一页：第 1 个链接是那一页上的
    r = p.call("browser", "follow", {"n": 1})
    assert not r["is_error"] and r["structured"]["page"]["url"] == PAGES[FISH]["links"][0]["url"]


def test_landing_on_a_local_address_goes_back_and_ports_get_https():
    tab = SlowTab()
    p = McpPlugins({"browser": browser_server(tab)})
    p.call("browser", "open", {"url": FISH})
    r = p.call("browser", "open", {"url": LOCAL})
    assert r["is_error"] and "不开的地址" in r["text"] and tab.history[-1] == FISH
    r = p.call("browser", "open", {"url": "example.com:8080/x"})
    assert not r["is_error"] and r["structured"]["page"]["url"] == "https://example.com:8080/x"
    r = p.call("browser", "open", {"url": "http://studio:8768/mcp"})
    assert r["is_error"] and "不开" in r["text"]


# ---- 插件不依赖 dfy；和身体同名同义的常量对账 ----

def test_plugins_never_import_dfy():
    root = Path(__file__).resolve().parents[1] / "plugins"
    found = []
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            else:
                continue
            found += [f"{path.relative_to(root)}:{node.lineno} {n}" for n in names if n == "dfy" or n.startswith("dfy.")]
    assert len(list(root.rglob("*.py"))) > 5 and not found


def test_video_board_constants_match_the_body():
    """进度预览的拼图和身体的分镜是同一种样子（plugins/video.py 另拼一份，常量各写一份）。"""
    from dfy import config
    from plugins import video

    names = [n for n in vars(video) if n.startswith("BOARD_")]
    assert {"BOARD_MAX_PIXELS", "BOARD_JPEG_QUALITY", "BOARD_GAP", "BOARD_LABEL_HEIGHT", "BOARD_FONT_SIZE",
            "BOARD_BACKGROUND"} <= set(names)
    assert {n: getattr(video, n) for n in names} == {n: getattr(config, n) for n in names}


def test_page_list_limit_holds_every_link_and_control():
    from dfy import config
    from plugins.browser import server

    assert config.BROWSE_LINKS == server.MAX_LINKS + server.MAX_CONTROLS


def test_surf_frame_limit_matches_the_plugins():
    """surf_frame 的说明写着一次最多几个（身体的常量），插件那边按 FRAME_MAX_TIMES 拒：两边一样。"""
    from dfy import config
    from plugins import video

    assert config.SURF_FRAME_MAX_TIMES == video.FRAME_MAX_TIMES


def test_surf_listen_limit_matches_the_plugins():
    """surf_listen 的说明写着一次最多听多久、耳朵按这么长截（身体的常量），插件那边按 LISTEN_MAX_SECONDS 拒：两边一样。"""
    from dfy import config
    from plugins import video

    assert config.SURF_LISTEN_MAX_SECONDS == video.LISTEN_MAX_SECONDS


def test_bili_short_hosts_match_the_plugin():
    """打开时按短链的域名把它分给 B 站那一家（plugins/run.py 的 site_of），那一家按同样的域名解开：两边一样。"""
    from plugins import run
    from plugins.bili import api

    assert run._SHORT_HOSTS == api.SHORT_HOSTS


def test_remaining_is_capped_and_runs_out():
    assert common.remaining(5) == 5  # 不在时限里就照原样
    with common.budget(0.05):
        assert common.remaining(5) <= 0.05
        time.sleep(0.06)
        with pytest.raises(ToolError):
            common.remaining(5)


def test_studio_healthcheck_counts_any_answer(studio_url, monkeypatch):
    from studio import health

    port = studio_url.rsplit(":", 1)[1].split("/")[0]
    monkeypatch.setenv("STUDIO_PORT", port)
    monkeypatch.setenv("STUDIO_ALLOWED_HOST", f"127.0.0.1:{port}")
    assert health.main() == 0  # 没带令牌回 401，也算还活着
    monkeypatch.setenv("STUDIO_PORT", str(_free_port()))
    assert health.main() == 1
