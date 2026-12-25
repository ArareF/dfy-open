"""收藏夹（第 9 节）在 browser 插件那一侧：页上的图、点开看、收下、取出、移出；身体自己认图的字节。

browser 插件走进程内 MCP，浏览器换成假的标签页，下载换成假的，图存在临时目录里，不出网。
它在会话里怎么收、怎么发见 tests/test_tools_external.py、tests/test_core_day.py。
"""

import base64
import io
import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from dfy import images
from dfy import events as ev
from dfy.plugins import McpPlugins, image_of
from plugins.browser.pictures import Store
from plugins.browser.server import build_server

CAT_PAGE = "https://example.test/cat"
CAT = "https://example.test/cat.png"
PNG = b"\x89PNG\r\n\x1a\n" + b"cat" * 50


class PicTab:
    def __init__(self):
        self.history: list[str] = []

    def goto(self, url: str) -> None:
        self.history.append(url)

    def back(self) -> None:
        raise ToolError("已经退到头了")

    def read(self) -> dict:
        return {"url": self.history[-1], "title": "今天的猫", "text": "一只猫。", "links": [],
                "images": [{"url": CAT, "alt": "戴墨镜的猫"}, {"url": "http://10.0.0.1/x.png", "alt": "内网"}]}


def fetch(url: str) -> bytes:
    if url != CAT:
        raise ToolError("不认识")
    return PNG


def plugins(tmp_path, data=fetch) -> tuple[McpPlugins, Store]:
    store = Store(tmp_path / "pc")
    return McpPlugins({"browser": build_server(PicTab(), store, data)}), store


def test_plugin_lists_page_images_and_looks(tmp_path):
    p, store = plugins(tmp_path)
    page = p.call("browser", "open", {"url": CAT_PAGE})["structured"]["page"]
    assert page["images"] == [{"n": 1, "alt": "戴墨镜的猫"}]  # 内网地址的图不列
    r = p.call("browser", "look_image", {"n": 1})
    assert image_of(r) == (PNG, "image/png")
    name = r["structured"]["image"]["file"]
    assert (store.cache / name).read_bytes() == PNG  # 点开的图放在缓存里


def test_plugin_refuses_what_is_not_an_image(tmp_path):
    p, _ = plugins(tmp_path, data=lambda url: b"<html>not an image</html>")
    p.call("browser", "open", {"url": CAT_PAGE})
    r = p.call("browser", "look_image", {"n": 1})
    assert r["is_error"] and "不是能看的图" in r["text"]


def test_collect_asks_which_one_when_there_were_several(awake_at, tmp_path):
    """刚才的结果里有好几张（工作室交回好几张、旧记录里的几张进度预览）：不填第几张就拒绝并列出来，填了收那一张。"""
    p, store = plugins(tmp_path)
    rig = awake_at("09:00", plugins=p, images_dir=tmp_path / "images", db=tmp_path / "e.db")
    rig.awake.boot()
    out = rig.awake.outside
    pics = []
    for i, alt in enumerate(("红的那张", "蓝的那张")):
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), (200, 0, 0) if i == 0 else (0, 0, 200)).save(buf, format="PNG")
        pics.append(images.save(buf.getvalue(), "image/png", out.seen)
                    | {"url": f"https://example.test/{i}", "title": "两张图", "alt": alt})
    out.last_images = tuple(pics)

    def collect(**args):
        return rig.awake.toolbox.call(rig.awake, "collect", json.dumps(args, ensure_ascii=False), night=False)

    assert collect(why="好看") == "collect 没做：刚才有 2 张，要写收第几张。\n1. 红的那张\n2. 蓝的那张"
    assert collect(why="好看", n=3).startswith("collect 没做：没有第 3 张。")
    assert not rig.events(ev.COLLECT)
    assert collect(why="好看", n=2).startswith("收进了收藏夹")
    [add] = rig.events(ev.COLLECT)
    assert add.payload["file"] == pics[1]["file"] and add.payload["alt"] == "蓝的那张"
    # 收的那张从过眼的目录拷到了身体图片目录的根下（收藏夹抓着它），没收的那张没有
    root = rig.awake.images_dir
    assert (root / pics[1]["file"]).is_file() and not (root / pics[0]["file"]).exists()
    assert add.payload["storage"] == "身体"


def test_body_checks_bytes_itself():
    with pytest.raises(ValueError):
        image_of({"images": [{"data": base64.b64encode(b"MZ\x90\x00").decode(), "mime": "image/png"}]})
    with pytest.raises(ValueError):
        image_of({"images": [{"data": "不是 base64", "mime": "image/png"}]})
