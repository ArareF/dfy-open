"""在隔离测试容器内验证工作室；不访问正式档案或正式作品。

会往作品区写 smoke.html、tools.toml，开后台任务，所以只对着单独起的测试工作室跑，不对着正式的 studio。
换一个 compose 项目名就是另一套容器、作品卷和网络（inner 的网段也要换开，不然和正式的撞）。
.env 里设了 DFY_STUDIO_DIR（作品目录 bind 到宿主机）或 DFY_STUDIO_SECRETS 的，这里一定要盖掉：
不然测试容器挂的是正式的作品目录和凭证（shell 里的变量比 .env 优先）。

    export DFY_INNER_SUBNET=10.251.0.0/24 DFY_STUDIO_SUBNET=10.251.1.0/24
    export DFY_STUDIO_DIR=studio_works DFY_STUDIO_SECRETS=$(mktemp -d)  # 测试项目自己的卷、空的凭证目录
    docker compose -p dfy-smoke up -d --build studio
    docker compose -p dfy-smoke exec -T -e DFY_STUDIO_SMOKE=1 -e DFY_INNER_SUBNET=$DFY_INNER_SUBNET \
        studio /opt/venv/bin/python - < scripts/smoke_studio.py
    docker compose -p dfy-smoke down -v

在工作室容器里跑（那里没有 dfy，只有 mcp）：服务只认 Host 是 studio:8768（防 DNS 重绑定，studio/__main__.py），
所以连的还是这个地址，只把 studio 解析到本机。设了令牌的服务只认带着 Authorization: Bearer <令牌> 的请求
（plugins/common.py 的 require_token）：令牌取 DFY_STUDIO_TOKEN（和身体那边同名，dfy/plugins.py），没传就用容器里
STUDIO_TOKEN（compose.yaml 由 DFY_STUDIO_TOKEN 给的），都没有就不带。没设 DFY_STUDIO_SMOKE=1 不跑。
"""

import asyncio
import ipaddress
import os
import socket
import sys
from contextlib import asynccontextmanager

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

URL = "http://studio:8768/mcp"  # 和 studio/__main__.py 的 allowed_hosts、dfy/config.py 的 PLUGIN_SERVERS 一致
PORT = 8768
_getaddrinfo = socket.getaddrinfo


def _local_studio(host, *args, **kwargs):
    return _getaddrinfo("127.0.0.1" if host in ("studio", b"studio") else host, *args, **kwargs)


def _inner_peer() -> str:
    """inner 网段里网关之后的头一个地址：工作室不该连得上。网段和 compose 的 DFY_INNER_SUBNET 一致。"""
    return str(ipaddress.ip_network(os.environ.get("DFY_INNER_SUBNET", "10.250.0.0/24")).network_address + 2)


def _token() -> str:
    return os.environ.get("DFY_STUDIO_TOKEN") or os.environ.get("STUDIO_TOKEN", "")


@asynccontextmanager
async def _client():
    """连工作室；设了令牌就带上（照 dfy/plugins.py 的 McpPlugins._client）。"""
    token = _token()
    if not token:
        async with Client(URL, read_timeout_seconds=55) as client:
            yield client
        return
    async with create_mcp_http_client(headers={"Authorization": f"Bearer {token}"}) as http:
        async with Client(streamable_http_client(URL, http_client=http), read_timeout_seconds=55) as client:
            yield client


def text_of(result) -> str:
    """一次工具调用交回的文字（图片等别的部分不算）。"""
    return " ".join(getattr(item, "text", "") for item in result.content)


async def main():
    async with _client() as client:
        tools = {item.name for item in (await client.list_tools()).tools}
        assert {"files", "read", "write", "run", "preview", "view", "manual", "job_start", "jobs",
                "tools_check", "messages"} <= tools

        async def call(name, args):
            result = await client.call_tool(name, args)
            assert not result.is_error, (name, result.content)
            return result

        async def run(command):
            return text_of(await call("run", {"command": command}))

        await call("write", {"path": "smoke.html", "text": "<html><body><h1>工作室测试</h1></body></html>"})
        text = await run("id -u; test ! -r /snapshots/workspace.tar && echo 快照不可读")
        assert "10003" in text and "快照不可读" in text and "退出状态：0" in text, text
        text = await run("grep CapEff /proc/self/status")
        assert "CapEff:\t0000000000000000" in text, text
        text = await run("python3 -c 'import socket; s=socket.socket(); s.settimeout(3); "
                         f"print(s.connect_ex((\"{_inner_peer()}\", 80)))'")
        assert "退出状态：0" in text and "\n0\n" not in text, text
        # 作品程序连不上工作室自己的服务（deploy/entrypoint.sh 在 lo 放行之前按 uid 拒绝）：不然能给自己再排一次 run。
        # 本机地址、服务名都试；服务名解析不出来也算连不上
        text = await run("python3 -c 'import socket\nfor h in (\"127.0.0.1\", \"studio\"):\n"
                         " s = socket.socket(); s.settimeout(3)\n"
                         " try: r = s.connect_ex((h, %d))\n"
                         " except OSError: r = -1\n"
                         " print(h, \"连上了\" if r == 0 else \"连不上\")'" % PORT)
        assert "退出状态：0" in text and text.count("连不上") == 2 and "连上了" not in text, text
        text = await run("python3 -c 'import PIL,httpx,socket; print(socket.getaddrinfo(\"example.com\",443)[0][4][0])'")
        assert "退出状态：0" in text, text
        await call("run", {"command": "setsid sleep 300 >/dev/null 2>&1 &"})
        text = await run("pgrep -f '^sleep 300$' >/dev/null && echo 残留 || echo 无残留")
        assert "无残留" in text, text
        # 作品目录是真盘、归 10003；服务自己的记录 .studio/ 归 root，作品只能读
        text = await run("stat -c %u . .studio; touch .studio/x 2>/dev/null && echo 能写 || echo 写不了; "
                         "test -w /secrets && echo 凭证能写 || echo 凭证只读; df -h . | tail -1")
        assert "10003\n0\n" in text and "写不了" in text and "凭证只读" in text, text
        # 后台任务：run 跑完不杀它，jobs 的 stop 才停（连它留下的进程）
        await call("job_start", {"name": "smoke-job", "command": "sleep 301 & sleep 302"})
        text = await run("sleep 1; pgrep -f '^sleep 30[12]$' | wc -l")
        assert "\n2\n" in text, text
        await call("jobs", {"name": "smoke-job", "stop": True})
        text = await run("pgrep -f '^sleep 30[12]$' >/dev/null && echo 残留 || echo 无残留")
        assert "无残留" in text, text
        assert "smoke-job：停了" in text_of(await call("jobs", {}))
        # 自制工具：tools.toml 里的声明列成 my_ 开头的工具
        await call("write", {"path": "tools.toml", "text": '[[tool]]\nname = "smoke"\ndescribe = "我能试跑。"\n'
                                                           'command = "echo 自制工具 $ARG_WORD"\n'
                                                           '[tool.params.word]\ntype = "string"\n'})
        assert "my_smoke" in {item.name for item in (await client.list_tools()).tools}
        assert "自制工具 通了" in text_of(await call("my_smoke", {"word": "通了"}))
        preview = await call("preview", {"path": "smoke.html"})
        saved = await call("view", {"path": ".studio-preview.png"})
        preview_images = [item.data for item in preview.content if item.type == "image"]
        saved_images = [item.data for item in saved.content if item.type == "image"]
        assert preview_images and preview_images == saved_images, (text_of(preview), text_of(saved))
        print("工具、文件、运行隔离、快照权限、内网阻断、连不回工作室、DNS、图像库、进程清理、作品目录和记录的归属、"
              "后台任务、自制工具、网页截图和图片返回：通过")


if __name__ == "__main__":
    if os.environ.get("DFY_STUDIO_SMOKE") != "1":
        sys.exit("会往作品区写文件、起进程：只在单独的测试容器里跑，确认了就设 DFY_STUDIO_SMOKE=1（见文件开头）")
    socket.getaddrinfo = _local_studio
    asyncio.run(main())
