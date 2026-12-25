"""对外能力测试共用的假外界：一个进程内的工作室（MCP），声明照 plugins/tools.toml，逛、新闻不起进程，
在测试进程里跑 plugins/run.py 的 Kit（每次调用照样新建那一家、状态存进文件再装回）。网站、浏览器、下载都是假的，不出网。
现截视频的画面、声音也是假的（FakeCut），不跑 ffmpeg。"""

import io
import json
import shutil
from pathlib import Path

import httpx
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from dfy.plugins import McpPlugins, PluginError
from plugins.browser.pictures import Store
from plugins.browser.server import build_server as browser_server
from plugins.feeds.server import build_server as feeds_server
from plugins.run import Kit
from plugins.video import CutError
from studio import owntools
from studio.server import build_server as studio_server
from studio.workspace import Workspace

FEED_URL = "https://example.test/feed"
FEEDS = {"rss": {"少数派": {"url": FEED_URL}}}
RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>深海鱼为什么长得丑</title><link>https://example.test/1</link><description>压力和黑暗。</description></item>
<item><title>围棋 AI 新进展</title><link>https://example.test/2</link><description>又赢了。</description></item>
</channel></rss>"""

FISH = "https://example.test/fish"
DEEP = "https://example.test/deep"
CAT = "https://example.test/cat.png"
PNG = b"\x89PNG\r\n\x1a\n" + b"cat" * 50
SEARCH_JUMP = "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.test%2Ffish&rut=a"
PAGES = {
    FISH: {"title": "深海鱼为什么长得丑", "text": "压力和黑暗。", "links": [{"text": "更多深海", "url": DEEP}],
           "images": []},
    # 正文两段，有一张图
    DEEP: {"title": "深海", "text": "很深。\n" + "真的很深。" * 500, "links": [],
           "images": [{"url": CAT, "alt": "戴墨镜的猫"}]},
}


def _web(request: httpx.Request) -> httpx.Response:
    if str(request.url) == FEED_URL:
        return httpx.Response(200, text=RSS)
    return httpx.Response(503)


class Tab:
    def __init__(self):
        self.history: list[str] = []

    def goto(self, url: str) -> None:
        self.history.append(url)

    def back(self) -> None:
        if len(self.history) < 2:
            raise ToolError("已经退到头了")
        self.history.pop()

    def read(self) -> dict:
        url = self.history[-1]
        if url.startswith("https://html.duckduckgo.com/"):
            return {"title": "深海鱼 at DuckDuckGo", "url": url, "text": "深海鱼为什么长得丑",
                    "links": [{"text": "深海鱼为什么长得丑", "url": SEARCH_JUMP}]}
        return {"url": url} | PAGES[url]

    def scroll(self) -> dict:
        return self.read() | {"moved": False}  # 往下读到底了：这些页都滚不动


def fetch(url: str) -> bytes:
    if url != CAT:
        raise ToolError("不认识")
    return PNG


class Flaky:
    """包一层：down 时调用连不上（白天插件挂了）；silent 里的插件列清单时没答上来（正在重启、电脑还在起）；
    gone 里的插件拿掉了，清单里没有它（下一段会话少了它）。gone 只从清单里拿掉，names 里还在（真的插件两边总是一样）。"""

    def __init__(self, inner: McpPlugins):
        self.inner = inner
        self.names = inner.names
        self.down = False
        self.silent: set[str] = set()
        self.gone: set[str] = set()
        self.listed = 0

    def list_tools(self) -> dict:
        self.listed += 1
        out = self.inner.list_tools()
        for name in self.silent:
            out[name] = {"ok": False, "error": "ConnectError: 连不上"}
        for name in self.gone:
            out.pop(name, None)
        return out

    def call(self, plugin: str, tool: str, args: dict) -> dict:
        if self.down:
            raise PluginError("ConnectError: 连不上")
        return self.inner.call(plugin, tool, args)


CUT_W, CUT_H = 48, 27  # FakeCut 截下的一帧多大


def color_at(at: int) -> tuple[int, int, int]:
    """FakeCut 截的第 at 秒是哪种颜色：一秒一种，相邻几秒差得远。"""
    return ((at * 53) % 200 + 30, (at * 97) % 200 + 30, (at * 31) % 200 + 30)


class FakeCut:
    """假的现截（plugins.video.Cut）：第几秒的画面是一格 color_at(秒) 的纯色 JPEG，声音是写着截了哪一段的假 ogg。
    failing 里的秒截画面时报错；sound_error 给了就截声音时报这个错。shots、sounds 记下每次截了什么。"""

    def __init__(self, failing: tuple[int, ...] = (), sound_error: str = ""):
        self.failing = failing
        self.sound_error = sound_error
        self.shots: list[tuple[dict, int]] = []
        self.sounds: list[tuple[dict, int, int]] = []

    def shot(self, stream: dict, at: int) -> bytes:
        self.shots.append((stream, at))
        if at in self.failing:
            raise CutError("截画面超时了（等了 15 秒）")
        buf = io.BytesIO()
        Image.new("RGB", (CUT_W, CUT_H), color_at(at)).save(buf, format="JPEG", quality=95)
        return buf.getvalue()

    def sound(self, stream: dict, start: int, length: int) -> bytes:
        self.sounds.append((stream, start, length))
        if self.sound_error:
            raise CutError(self.sound_error)
        return sound_bytes(start, length)


def sound_bytes(start: int, length: int) -> bytes:
    """FakeCut 截的那一段声音的字节。"""
    return b"OggS" + f"{start}+{length}".encode() + b"\x00" * 32


STARTER = Path(__file__).resolve().parent.parent / "plugins" / "tools.toml"  # 逛、新闻的声明（新手装备）


def local_studio(root: Path, builders: dict):
    """进程内的工作室：作品目录在 root，tools.toml 是新手装备那一份；自制工具不起进程，照声明的命令在这个进程里
    跑 Kit（builders：哪一家 → 每次调用新建它的服务）。交回（MCP 服务，Kit）。"""
    ws = Workspace(root, worker_uid=None)
    root.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(STARTER, root / owntools.DECLARATION)
    kit = Kit(root / "工具", builders)
    srv = studio_server(ws)

    def run(tool, arguments, seconds):
        owntools.check_args(tool, arguments)
        block, do = tool.command.split()[-2:]
        try:
            out = kit.run(block, do, dict(arguments))
        except Exception as e:  # noqa: BLE001  同 plugins/run.py 的 main
            out = {"error": f"这份工具代码自己出错了，原因是 {type(e).__name__}: {e}"}
        return "退出状态：0\n" + json.dumps(out, ensure_ascii=False)

    srv._run = run
    return srv, kit


def outside(tmp_path, tab=None, studio=True, **more) -> tuple[Flaky, Kit | None]:
    """接着假工作室的插件，和它里面的 Kit。逛只有网页那一家（假浏览器），新闻是假订阅；more：另加的几家
    （bili、youtube → 每次调用新建它的服务）。studio=False：什么都没接（要自己另接一个工作室的测试用）。"""
    if not studio:
        return Flaky(McpPlugins({})), None
    tab = tab or Tab()
    root = tmp_path / "studio"

    def browser():
        store = Store(root / "工具")
        store.cache = root / "工具" / "缓存"
        return browser_server(tab, store, fetch)

    srv, kit = local_studio(root, {"browser": browser,
                                   "feeds": lambda: feeds_server(FEEDS, transport=httpx.MockTransport(_web))} | more)
    return Flaky(McpPlugins({"studio": srv})), kit
