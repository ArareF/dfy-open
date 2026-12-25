"""工作室 MCP 工具（设计文档第 5 节）。会让作品程序跑起来的（run、preview、开后台任务、加定时任务、自制工具）
是对公网有写能力的工具：用户允许工作室程序访问公网并发送数据（dfy/config.py 的 PLUGIN_WRITE_ALLOWED）。

自制工具（studio/owntools.py）不在这里登记：每次列工具时从作品目录的 tools.toml 读，合法的加在后面，名字前面是 my_。
留言（messages）、各家推荐（picks）是给身体取的，声明成 part_of，身体不把它交给它当工具（dfy/tools/external.py 的 tools_from）。
收文件（put_file）也是：身体把他发的语音递进来（dfy/tools/voice.py）。
"""

import base64
import hashlib
import json
import shlex
import time
from pathlib import Path
from typing import Any

import anyio.to_thread
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, ImageContent, TextContent
from mcp_types import Tool as MCPTool

from plugins.common import meta

from . import owntools, picks
from .jobs import JOB_LIMIT, SCHEDULE_LIMIT, SCHEDULE_MIN_MINUTES, Jobs
from .own_result import FILE_MIME, IMAGE_MIME, own_result, printed_media
from .workspace import RUN_SECONDS, StudioError, Workspace

PREVIEW_FILE = ".studio-preview.png"
MANUAL = Path(__file__).resolve().with_name("手册.md")  # 最新的手册跟着工作室服务走；作品目录里那份是以前抄的
LABEL = "在工作室"


def _media_output(tool: owntools.OwnTool) -> bool:
    return tool.output == "text" and (tool.alias not in ("", "walked", "ytread")
                                      or (not tool.block and tool.name == "pair"))


def _can_listen(tool: owntools.OwnTool) -> bool:
    return (bool(tool.alias) and tool.block in ("视频", "声音") and tool.name != "ytread"
            and "listen" not in tool.schema["properties"])


def _can_watch(tool: owntools.OwnTool, own: dict) -> bool:
    look = own.get("my_surf_look")
    return (tool.name == "surf_listen" and look is not None and tool.block == look.block == "逛"
            and tool.output == look.output == "json" and tool.on_page and look.on_page
            and "watch" not in tool.schema["properties"] and "at" in look.schema["properties"])


def _schema(tool: owntools.OwnTool, own: dict) -> dict:
    if _can_listen(tool):
        key, hint = "listen", "我想听这次交回的音频时填 true。只看画面或原来的文字时不用填。"
    elif _can_watch(tool, own):
        key, hint = "watch", "我想边听边看时填 true，附上这一段开头、中间和末尾的画面。"
    else:
        return tool.schema
    return tool.schema | {"properties": tool.schema["properties"] | {key: {"type": "boolean", "description": hint}}}


class StudioServer(MCPServer):
    """列工具、调工具时把 tools.toml 里的自制工具接上。"""

    def __init__(self, workspace: Workspace, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace = workspace

    def _own(self) -> dict[str, owntools.OwnTool]:
        builtin = {t.name for t in self._tool_manager.list_tools()}
        tools, _ = owntools.load(self.workspace.root)
        return {t.tool_name: t for t in tools if t.tool_name not in builtin}

    async def list_tools(self) -> list[MCPTool]:
        tools = await super().list_tools()
        own = await anyio.to_thread.run_sync(self._own)
        return tools + [MCPTool(name=name, description=f"工作室里自己做的工具 {t.name}（声明在 tools.toml）。",
                                input_schema=_schema(t, own),
                                _meta=meta(label=t.label, level="write", describe=owntools.describe(t), **t.placed))
                        for name, t in own.items()]

    def _tool_input_schema(self, name: str) -> dict[str, Any] | None:
        if self._tool_manager.get_tool(name) is None and name.startswith(owntools.PREFIX):
            own = self._own()
            return None if name not in own else _schema(own[name], own)
        return super()._tool_input_schema(name)

    async def call_tool(self, name: str, arguments: dict[str, Any], context=None):
        if self._tool_manager.get_tool(name) is not None or not name.startswith(owntools.PREFIX):
            return await super().call_tool(name, arguments, context)
        return await anyio.to_thread.run_sync(self._call_own, name, arguments)

    def _call_own(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        own = self._own()
        tool = own.get(name)
        if tool is None:
            raise ToolError(f"现在的 tools.toml 里没有 {name.removeprefix(owntools.PREFIX)} 这个工具了"
                            "（声明删了、改了名字或写错了，用 tools_check 看）")
        try:
            # 服务补的开关只在这里消费，不传给她的旧脚本，也不改她自己声明的同名参数。
            args = dict(arguments)
            listen = args.pop("listen", False) if _can_listen(tool) else False
            watch = args.pop("watch", False) if _can_watch(tool, own) else False
            if not isinstance(listen, bool) or not isinstance(watch, bool):
                raise ValueError("影音开关要填 true 或 false")
            started = time.time_ns()
            deadline = time.monotonic() + owntools.MAX_SECONDS
            out = self._run(tool, args, tool.seconds)
            if tool.output == "json":
                result = own_result(self.workspace, out, receipt=tool.receipt)
                if watch and (result.structured_content or {}).get("clip"):
                    self._watch(result, own["my_surf_look"], deadline)
                return result
            if _media_output(tool):
                return printed_media(self.workspace, out, started, listen)
            return CallToolResult(content=[TextContent(type="text", text=out)])
        except (StudioError, ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    def _run(self, tool: owntools.OwnTool, args: dict, seconds: float) -> str:
        owntools.check_args(tool, args)
        stdin = json.dumps(args, ensure_ascii=False).encode() if tool.input == "stdin" else None
        return self.workspace.run(tool.command, seconds=seconds, stdin=stdin, extra_env=owntools.environment(tool, args))

    def _watch(self, result: CallToolResult, look: owntools.OwnTool, deadline: float) -> None:
        """从实际截到的片段取样，复用已安装的细看。两个动作合计不超过一次自制工具的时限。"""
        data = result.structured_content
        clip = data["clip"]
        start, end = clip["start"], clip["end"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            return
        times = sorted({start, (start + end) // 2, end - 1})
        data["watch"] = True
        try:
            left = min(look.seconds, deadline - time.monotonic())
            if left <= 0:
                raise StudioError("这次没剩下取画面的时间")
            out = self._run(look, {"at": ",".join(map(str, times))}, left)
            seen = own_result(self.workspace, out)
            frames = (seen.structured_content or {}).get("frames")
            if not frames or (seen.structured_content or {}).get("clip"):
                raise StudioError(seen.content[0].text or "没有画面")
            data["frames"] = frames
            result.content.extend(seen.content[1:])
            result.content[0].text = seen.content[0].text
        except (StudioError, ValueError, OSError) as exc:
            result.content[0].text = f"这一段的画面没取到（{exc}），声音还在。"


def build_server(workspace: Workspace, jobs: Jobs | None = None) -> MCPServer:
    jobs = jobs or Jobs(workspace)
    srv = StudioServer(workspace, "studio", instructions="独立工作室：作品程序可以访问公网并发送数据。")
    # 和别的插件一样：description 写中性的说明，第一人称放在 describe 里（第 5 节）

    def read_meta(describe: str, **params: str) -> dict:
        return meta(label=LABEL, level="read", describe=describe, params=params)

    def write_meta(describe: str, **params: str) -> dict:
        return meta(label=LABEL, level="write", describe=describe, params=params)

    def checked(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (StudioError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    def header() -> list[str]:
        """列文件时先照实说几件事：手册更新了没有、自制工具几个能用、用了多少盘、几个后台任务在跑。"""
        lines = []
        copy = workspace.root / "手册.md"
        try:
            stale = copy.is_file() and copy.read_bytes() != MANUAL.read_bytes()
        except OSError:
            stale = False
        if stale:
            lines.append("（手册更新了：最新的用 manual 读。作品目录里的 手册.md 是以前抄下的一份，留不留随我。）")
        own, errors = owntools.load(workspace.root)
        if own or errors:
            bad = f"，{len(errors)} 处写得不对" if errors else ""
            lines.append(f"（tools.toml 里 {len(own)} 个自制工具能用{bad}；用 tools_check 看。）")
        lines.append(f"（{workspace.usage_text()}。）")
        return lines

    @srv.tool(description="列出工作室里的文件。", meta=read_meta(
        "我能列出工作室作品目录里的文件（装依赖的 .venv 之类不展开），顺带看用了多少盘；"
        "最新的中文手册用 manual 读。", dir="只看这个子目录下面的；不填就是整个作品目录"))
    def files(dir: str = "") -> str:
        return checked(workspace.listing, header(), dir)

    @srv.tool(description="读工作室的中文手册（最新版）。", meta=read_meta(
        "我能读工作室最新的中文手册：怎么跑程序、开后台任务和定时任务、做自己的工具、装依赖、放网页给他看、用账号凭证。"))
    def manual() -> str:
        return checked(lambda: MANUAL.read_text(encoding="utf-8").strip())

    @srv.tool(description="读工作室里的一个 UTF-8 文字文件。", meta=read_meta(
        "我能读工作室里的 UTF-8 文字文件。", path="作品目录里的文件路径"))
    def read(path: str) -> str:
        return checked(workspace.read, path)

    # 写文件只落在工作室里、不出网，所以是 read 级别（第 5 节：文件可读写）；出网的是会让程序跑起来的那几个
    @srv.tool(description="在工作室写入或替换一个 UTF-8 文字文件。", meta=read_meta(
        "我能在工作室写入或替换 UTF-8 文字文件，做代码、网页或笔记。", path="作品目录里的文件路径", text="整个文件的内容"))
    def write(path: str, text: str) -> str:
        return checked(workspace.write, path, text)

    @srv.tool(description="把工作室里一个文字文件的一段换成另一段。", meta=read_meta(
        "我能改工作室里一个文字文件的一处：把 old 那一段换成 new，别的不动。old 要和文件里的一字不差、只对得上一处；"
        "长文件不用整份重写。", path="作品目录里的文件路径", old="被换掉的那一段，照文件里的原样", new="换成什么"))
    def edit(path: str, old: str, new: str) -> str:
        return checked(workspace.edit, path, old, new)

    @srv.tool(description=f"在工作室运行一条 shell 命令，最多 {RUN_SECONDS} 秒；程序可以访问公网和发送数据。",
              meta=write_meta(f"我能在工作室运行一条 shell 命令，跑一下看结果；程序可以访问公网和发送数据。每次最多 "
                              f"{RUN_SECONDS} 秒，跑完会停掉这次留在后台的进程（不碰后台任务）；要一直跑的用 job_start。",
                              command="要运行的 shell 命令"))
    def run(command: str) -> str:
        return checked(workspace.run, command)

    # 开任务一个工具、看和停一个工具（11-13 合并：原来是 job_start / job_stop / jobs / job_log / schedule_add / schedule_remove）。
    # 开是 write 级别（程序会跑起来、能出网），看和停是 read
    @srv.tool(description=f"在工作室开一个后台任务（同时最多 {JOB_LIMIT} 个），或者加、改一个定时任务（最多 {SCHEDULE_LIMIT} 个）。",
              meta=write_meta(
        f"我能在工作室开一个一直跑的后台任务（同时最多 {JOB_LIMIT} 个），输出进日志；程序可以访问公网和发送数据。"
        f"填了 every_minutes 或 at 就是定时任务（最多 {SCHEDULE_LIMIT} 个）：每隔几分钟（最短 {SCHEDULE_MIN_MINUTES} 分钟）"
        "或每天几个时刻（东京时间）跑一次这条命令，同名的就是改。看它们、读日志、停下用 jobs。",
        name="任务名：文字、数字、_ 和 -，最长 40", command="要跑的 shell 命令",
        every_minutes="定时：每隔几分钟跑一次；和 at 二选一",
        at="定时：每天几点跑，东京时间，比如 08:30 或 08:30,20:00；和 every_minutes 二选一",
        resident="本来要一直跑的任务标成常驻，意外退出会提醒我，由我决定要不要再开",
        max_minutes="一直跑的：最长跑多少分钟就停，0 是一直跑；定时的：每次最多跑多少分钟，0 是默认 10 分钟"))
    def job_start(name: str, command: str, every_minutes: int = 0, at: str = "", resident: bool = False,
                  max_minutes: int = 0) -> str:
        if every_minutes or at.strip():
            return checked(jobs.add_schedule, name, command, every_minutes or None, at or None, max_minutes or None)
        return checked(jobs.start_job, name, command, resident, max_minutes or None)

    @srv.tool(name="jobs", description="看工作室的后台任务和定时任务，读其中一个的日志，或者停下一个。", meta=read_meta(
        "我能看工作室的后台任务和定时任务：什么都不填是列出来（在不在跑、什么时候开始、退出状态、下一次什么时候跑）；"
        "填 name 是读它的输出日志（最新的一段）；name 加 stop 填 true 是停下这个后台任务（连同它留在后台的进程），"
        "是定时任务就删掉它（正在跑的那一次也停下）。",
        name="任务名", stop="true：停下这个后台任务，或者删掉这个定时任务",
        part="读日志的第几段，从 1 开始，越往后越新；0 是最新的一段"))
    def jobs_tool(name: str = "", stop: bool = False, part: int = 0) -> str:
        if not name:
            return checked(jobs.listing)
        if stop:
            return checked(jobs.stop, name)
        return checked(jobs.read_log, name, part or None)

    @srv.tool(description="检查工作室 tools.toml 里自制工具的声明。", meta=read_meta(
        "我能检查作品目录里 tools.toml 声明的自制工具：哪些能用、哪些写错了、错在哪。改了声明，下一段会话才上我的名片。"))
    def tools_check() -> str:
        return checked(owntools.check_text, workspace.root)

    @srv.tool(description="看工作室里的一张 PNG、JPEG 或 WebP 图片。", meta=read_meta(
        "我能查看工作室里的 PNG、JPEG 或 WebP 图片。", path="作品目录里的图片路径"))
    def view(path: str) -> CallToolResult:
        return checked(picture, path, f"看工作室里的图片：{path}")

    def picture(path: str, said: str) -> CallToolResult:
        data, mime = workspace.take_image(path, IMAGE_MIME)
        ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[mime]
        name = f"{hashlib.sha256(data).hexdigest()}.{ext}"
        return CallToolResult(content=[TextContent(type="text", text=said),
                                       ImageContent(type="image", data=base64.b64encode(data).decode(), mime_type=mime)],
                              structured_content={"frames": [{"file": name, "type": mime}]})

    @srv.tool(description=f"用浏览器打开工作室里的 HTML 或 SVG，截图存成 {PREVIEW_FILE}。", meta=write_meta(
        f"我能用浏览器打开工作室里的 HTML 或 SVG 截一张图，直接给我看（也存成 {PREVIEW_FILE}）。",
        path="作品目录里的 HTML 或 SVG 文件路径"))
    def preview(path: str) -> CallToolResult:
        def render():
            target = workspace.path(path)
            if not target.is_file() or target.suffix.lower() not in (".html", ".htm", ".svg"):
                raise StudioError("请指定工作室里的 HTML 或 SVG 文件")
            url = target.as_uri()
            (workspace.root / PREVIEW_FILE).unlink(missing_ok=True)
            # 浏览器的用户目录在内存盘里（/tmp 只有 512M，算进容器内存）：每次截图前清掉，不让缓存越攒越多（11-13 复盘第 34 条）
            cmd = ("rm -rf /tmp/studio-chromium; chromium --headless --no-sandbox --disable-gpu --no-first-run "
                   "--disable-dev-shm-usage --user-data-dir=/tmp/studio-chromium --window-size=1000,700 "
                   f"--screenshot={shlex.quote(PREVIEW_FILE)} {shlex.quote(url)}")
            status = workspace.run(cmd)
            if not (workspace.root / PREVIEW_FILE).is_file():
                return CallToolResult(content=[TextContent(type="text", text=f"没有生成预览。{status}")])
            # 截图直接交回，不用再 view 一次；浏览器自己打的那一大段日志不带（以前带着，有用的那句排在最后被截掉）
            return picture(PREVIEW_FILE, f"预览了 {path}，截图在下面，也存成了 {PREVIEW_FILE}。")
        return checked(render)

    @srv.tool(description="把身体递来的一个文件原样放进工作室（给身体用）。",
              meta=meta(label=LABEL, level="read", part_of="收文件",
                        describe="身体把他发的语音之类递进工作室，不直接给它当工具。"))
    def put_file(path: str, data: str) -> str:
        def put():
            try:
                raw = base64.b64decode(data, validate=True)
            except ValueError as exc:
                raise StudioError("文件内容不是合法的 base64") from exc
            return workspace.put(path, raw)
        return checked(put)

    @srv.tool(description="把工作室里的一个文件原样交给身体（给身体用）。",
              meta=meta(label=LABEL, level="read", part_of="发文件",
                        describe="身体取一个文件（「聊天·发」「工作室·听」用），不直接给它当工具。"))
    def get_file(path: str) -> CallToolResult:
        def take():
            # 字节走图那条路（ImageContent）：不进事件表，回放有占位，不用再开一条
            data = base64.b64encode(workspace.take(path)).decode()
            return CallToolResult(content=[TextContent(type="text", text=f"取了文件：{path}"),
                                           ImageContent(type="image", data=data, mime_type=FILE_MIME)])
        return checked(take)

    @srv.tool(description="他在一个工具的页面上操作了：照那个工具声明的 door 跑一次（给身体用）。",
              meta=meta(label=LABEL, level="read", part_of="他的门",
                        describe="他在页面上的操作经身体的门转来，不直接给它当工具。"))
    def door(tool: str, path: str, body: dict) -> CallToolResult:
        def go():
            own = {t.name: t for t in owntools.load(workspace.root)[0]}
            t = own.get(tool)
            if t is None or not t.door:
                raise StudioError(f"tools.toml 里没有给页面操作的 {tool}（要写 page 和 door）")
            args = {"path": path, "body": body}
            out = workspace.run(t.door, seconds=t.seconds,
                                extra_env={"STUDIO_TOOL": t.name, "ARGS_JSON": json.dumps(args, ensure_ascii=False)})
            return own_result(workspace, out)
        return checked(go)

    @srv.tool(description="取走工作室程序新写的留言（给身体用）。",
              meta=meta(label=LABEL, level="read", part_of="留言",
                        describe="身体取走工作室程序新写的留言，不直接给它当工具。"))
    def messages(interruptions_only: bool = False) -> CallToolResult:
        got = checked(jobs.messages, interruptions_only=interruptions_only)
        return CallToolResult(content=[TextContent(type="text", text=got.pop("text"))], structured_content=got)

    @srv.tool(name="picks", description="取走各家首页上新出现的标题（给身体用）。",
              meta=meta(label=LABEL, level="read", part_of="各家推荐",
                        describe="身体心跳时取走各家首页上新出现的标题，不直接给它当工具。"))
    def take_picks() -> CallToolResult:
        fresh = checked(picks.take, workspace)
        return CallToolResult(content=[TextContent(type="text", text=fresh or "（没有新的）")],
                              structured_content={"fresh": fresh})

    return srv
