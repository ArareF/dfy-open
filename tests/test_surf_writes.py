"""「逛」里动手的几样：点赞、评论、回复、转发、关注、发帖，和撤回的取消赞、取消转发、取消关注、删掉。

它们是工作室 tools.toml 里声明的普通工具（plugins/tools.toml）：身体把这次的整份参数过一次泄露关，调工具，
交回的一句话过遮挡、带链接的附上；落到哪一家由 plugins/run.py 的 Kit 分。这里几家网站是假的（照插件那边的约定：
做成了交回一句话、结构化结果里有 url，没做成报错、文字是平台原话，说不准的报 Unsure），不出网，不连任何真平台。"""

import base64
import json
from io import BytesIO
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, TextContent
from PIL import Image

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core.cards import Cards
from dfy.events import EventLog
from dfy.plugins import McpPlugins, PluginError
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.tools import Toolbox
from dfy.tools.archive import deeds
from dfy.tools.external import ON_FLAGGED, Outside, tools_from
from plugins.common import Unsure, acted, meta, outcome
from plugins.run import HANDS

from .conftest import DAY
from .outside import local_studio

BILI_VIDEO = "https://www.bilibili.com/video/BV1xx411c7mD"
TWEET = "https://x.com/someone/status/1"
T = "studio_my_surf_"  # 她调的工具名的前半截
MINE = {"bili": BILI_VIDEO + "#reply{}", "browser": "https://x.com/dfy/status/{}"}  # 她发的那一条的链接长这样
# 每家有哪几样动手的（同真的那几家：B 站没有转发、发帖，网页那一家没有回复）
VERBS = dict(bili=("like", "comment", "reply", "subscribe", "unlike", "unsubscribe", "delete"),
             browser=("like", "comment", "repost", "subscribe", "post", "unlike", "unrepost", "unsubscribe", "delete"))


def png(color=(200, 30, 30)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (8, 8), color).save(buf, format="PNG")
    return buf.getvalue()


class _Kept:
    """假的那一家没有要记着的东西。"""

    def snapshot(self) -> dict:
        return {}

    def restore(self, data: dict) -> None:
        pass


class Site:
    """假的一家：open 交回一页；动手的做成了交回一句话，她发的（评论、回复、帖子）带链接。
    refuse 里的做法照平台原话报错；unsure 里的报说不准（点了没等到结果，plugins/common.py 的 Unsure）。
    calls 记下每次调了什么。Kit 每次调用都新建一个服务（server），记的东西留在这个对象上。"""

    def __init__(self, name: str):
        self.name = name
        self.calls: list[tuple[str, dict]] = []
        self.refuse: dict[str, str] = {}
        self.unsure: dict[str, str] = {}
        self.made = 0

    def did(self, verb: str, args: dict) -> CallToolResult:
        self.calls.append((verb, args))
        if verb in self.refuse:
            raise ToolError(self.refuse[verb])
        if verb in self.unsure:
            raise Unsure(self.unsure[verb])
        url = ""
        if verb in ("comment", "reply", "post"):
            self.made += 1
            url = MINE[self.name].format(self.made)
        return acted(f"{HANDS[verb]}好了。", url)

    def server(self) -> MCPServer:
        srv = MCPServer(self.name)
        srv.kept = _Kept()
        did, mine = self.did, VERBS[self.name]

        @srv.tool(description="打开")
        def open(url: str) -> dict[str, Any]:
            self.calls.append(("open", {"url": url}))
            return {"page": {"title": "一页", "url": url, "kind": "page", "text": "正文", "part": 1, "parts": 1,
                             "links": [{"n": 1, "text": "下一页"}], "images": []}}

        def plain(verb: str):
            def run() -> CallToolResult:
                return did(verb, {})
            srv.tool(name=verb, description=verb)(outcome(run))

        for verb in ("like", "repost", "subscribe", "unlike", "unrepost", "unsubscribe"):
            if verb in mine:
                plain(verb)

        if "comment" in mine:
            @srv.tool(description="评论")
            @outcome
            def comment(text: str) -> CallToolResult:
                return did("comment", {"text": text})

        if "reply" in mine:
            @srv.tool(description="回复")
            @outcome
            def reply(n: int, text: str) -> CallToolResult:
                return did("reply", {"n": n, "text": text})

        if "post" in mine:
            @srv.tool(description="发帖")
            @outcome
            def post(text: str, where: str = "X", picture: dict[str, str] | None = None) -> CallToolResult:
                return did("post", {"where": where, "text": text} | ({"picture": picture} if picture else {}))

        if "delete" in mine:
            @srv.tool(description="删掉")
            @outcome
            def delete(url: str) -> CallToolResult:
                return did("delete", {"url": url})

        return srv

    def hands(self) -> list[tuple[str, dict]]:
        """动手的那几次（打开的不算）。"""
        return [c for c in self.calls if c[0] in HANDS]


class Lossy:
    """包一层：lost 里的工具没回音（身体那边等到了时限）。"""

    def __init__(self, inner: McpPlugins):
        self.inner, self.names = inner, inner.names
        self.lost: set[str] = set()

    def list_tools(self) -> dict:
        return self.inner.list_tools()

    def call(self, plugin: str, tool: str, args: dict) -> dict:
        if tool in self.lost:
            raise PluginError("ReadTimeout: timed out")
        return self.inner.call(plugin, tool, args)


class Senses:
    """假的反射：hide 为真时页都判成藏了指令；leak 判的是她这次写的字，带着 secret 就拦。asked 记下泄露关判过什么。"""

    def __init__(self, hide=False, secret="他家的门牌号"):
        self.hide = hide
        self.secret = secret
        self.asked: list[tuple[str, str]] = []

    def hidden(self, source, title, content, group=False):
        return self.hide, True

    def screen(self, source, title, content):
        return content

    def ad(self, title, summary):
        return ""

    def leak(self, where, content):
        self.asked.append((where, content))
        return self.secret in content, True, "（像是住址）"


class Hands:
    def __init__(self, rec, outside, senses, images_dir):
        self.rec, self.outside, self.senses, self.images_dir = rec, outside, senses, images_dir

    @property
    def state(self):
        return self.rec.state


class World:
    """假工作室里的两家网站，和工作室的作品目录。"""

    def __init__(self, tmp_path):
        self.bili, self.web = Site("bili"), Site("browser")
        self.root = tmp_path / "studio"
        srv, self.kit = local_studio(self.root, {"bili": self.bili.server, "browser": self.web.server})
        self.plugins = Lossy(McpPlugins({"studio": srv}))

    def hands(self) -> list[tuple[str, str, dict]]:
        """两家被动过的手（哪家，做法，参数），各家按先后。"""
        return [(s.name, *c) for s in (self.bili, self.web) for c in s.hands()]


def rig(tmp_path, senses=None):
    """接着假工作室的一段：（手，假外界，这一段的工具）。"""
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    world, senses = World(tmp_path), senses or Senses()
    declared, skipped = tools_from(world.plugins.list_tools())
    assert not skipped
    out = Outside(rec, world.plugins, senses, tmp_path / "images", declared)
    return Hands(rec, out, senses, tmp_path / "images"), world, Toolbox([d.tool for d in declared])


def use(hands, box, name, **args):
    return box.call(hands, T + name, json.dumps(args, ensure_ascii=False), night=False)


def io(hands, tool) -> list[dict]:
    """调了工作室这个工具的那几次（plugin_io）。"""
    return [e.payload for e in hands.rec.log.of_kinds(ev.PLUGIN_IO)
            if e.payload.get("op") == "call" and e.payload["tool"] == f"my_surf_{tool}"]


# ---- 落到哪一家 ----

def test_a_hand_lands_on_the_page_she_is_looking_at(tmp_path):
    hands, w, box = rig(tmp_path)
    out = use(hands, box, "like")
    assert out.startswith(f"{T}like 没做成：") and "还没在看哪一页" in out
    use(hands, box, "open", url=BILI_VIDEO)
    assert use(hands, box, "like") == "点赞好了。"
    use(hands, box, "open", url=TWEET)
    use(hands, box, "like")
    use(hands, box, "open", url=BILI_VIDEO)
    use(hands, box, "reply", n=3, text="同感")
    assert w.bili.hands() == [("like", {}), ("reply", {"n": 3, "text": "同感"})]
    assert w.web.hands() == [("like", {})]


def test_a_site_that_cannot_do_it_says_so(tmp_path):
    """这家没有这一样：照实说这里做不了，那一家一次都不调。"""
    hands, w, box = rig(tmp_path)
    use(hands, box, "open", url=TWEET)
    assert use(hands, box, "reply", n=1, text="好") == f"{T}reply 没做成：正看着的是网页上的页，这里做不了「回复」"
    use(hands, box, "open", url=BILI_VIDEO)
    assert use(hands, box, "repost") == f"{T}repost 没做成：正看着的是B站上的页，这里做不了「转发」"
    assert w.hands() == []


def test_no_hands_on_a_page_that_reads_wrong(tmp_path):
    """读着不对劲（判为藏了指令）、没细看的页上，声明了做在这一页上的做法（on_page）照实拒：工作室一次都不调。
    发帖不在这一页上做，照样能发。"""
    hands, w, box = rig(tmp_path, senses=Senses(hide=True))
    use(hands, box, "open", url=BILI_VIDEO)
    for name, args in (("like", {}), ("comment", {"text": "好看"}), ("unlike", {}), ("follow", {"n": 1}), ("more", {})):
        assert use(hands, box, name, **args) == f"{T}{name} 没做：{ON_FLAGGED}"
        assert io(hands, name) == []
    assert w.hands() == []
    assert use(hands, box, "post", text="今天的云很好看").startswith("发帖好了。")


def test_posts_go_by_where_even_while_looking_elsewhere(tmp_path):
    """发帖不在正看着的那一页上：按 where 去那一家（眼下只有 X，可以不填）；看着 B 站也照样能发，那一页不动。"""
    hands, w, box = rig(tmp_path)
    use(hands, box, "open", url=BILI_VIDEO)
    assert use(hands, box, "post", text="今天的云很好看") == f"发帖好了。\n链接：{MINE['browser'].format(1)}"
    use(hands, box, "post", where="X", text="又一条")
    assert use(hands, box, "post", where="B站", text="发不了").startswith(f"{T}post 没做成：")  # where 只能填声明里那几样
    assert w.web.hands() == [("post", {"where": "X", "text": "今天的云很好看"}), ("post", {"where": "X", "text": "又一条"})]
    use(hands, box, "like")  # 正看着的那一页没变：还是落在 B 站
    assert w.bili.hands() == [("like", {})]


def test_delete_goes_by_the_link(tmp_path):
    """删掉按链接去那一家，不看正看着哪一页；删的是哪一条由那一家照链接认。"""
    hands, w, box = rig(tmp_path)
    mine = MINE["browser"].format(1)
    use(hands, box, "open", url=BILI_VIDEO)
    assert use(hands, box, "delete", url=mine) == "删掉好了。"
    w.web.refuse["delete"] = "X 说：Something went wrong"
    assert use(hands, box, "delete", url=mine) == f"{T}delete 没做成：X 说：Something went wrong"
    assert use(hands, box, "delete", url=f"{BILI_VIDEO}#reply2") == "删掉好了。"
    assert w.hands() == [("bili", "delete", {"url": f"{BILI_VIDEO}#reply2"}),
                         ("browser", "delete", {"url": mine}), ("browser", "delete", {"url": mine})]


def test_found_in_the_surf_manual(tmp_path):
    """动手的几样在「逛」那一块里，做法是声明里的说法；"对什么"填进那个唯一必填的参数。"""
    hands, w, box = rig(tmp_path)
    cards = Cards(box)
    overview = next(line for line in cards.card_text().splitlines() if line.startswith("- 逛（"))
    assert all(do in overview for do in HANDS.values())
    manual = cards.manual("逛")
    for verb, do in HANDS.items():
        assert f"do「{do}」（my_surf_{verb}）" in manual, do
    _, action, inner = cards.resolve({"block": "逛", "do": "评论", "on": "好看"})
    assert action.tool == f"{T}comment" and inner == {"text": "好看"}
    _, action, inner = cards.resolve({"block": "逛", "do": "删掉", "on": "https://x.com/me/status/9"})
    assert action.tool == f"{T}delete" and inner == {"url": "https://x.com/me/status/9"}
    _, action, inner = cards.resolve({"block": "逛", "do": "回复", "with": {"n": 2, "text": "同感"}})
    assert action.tool == f"{T}reply" and inner == {"n": 2, "text": "同感"}


# ---- 泄露关和回执 ----

def test_her_words_pass_the_leak_gate_first(tmp_path):
    """她这次写的字（整份参数）过一次泄露关，去处是工具名带着名片上的叫法（逛·评论）：拦下了工作室一次都不调。
    点赞、转发、关注和撤回的几样没有字，不判。"""
    hands, w, box = rig(tmp_path)
    use(hands, box, "open", url=BILI_VIDEO)
    out = use(hands, box, "comment", text="住在他家的门牌号旁边")
    assert out == f"{T}comment 没做：要发出去的内容里像是带着私人信息（像是住址），不能往外发。"
    assert w.hands() == [] and io(hands, "comment") == []
    # 打开那一页时网址也判过一次（读的也过泄露关）
    assert hands.senses.asked == [
        (f"{T}open（逛·打开）", json.dumps({"url": BILI_VIDEO})),
        (f"{T}comment（逛·评论）", json.dumps({"text": "住在他家的门牌号旁边"}, ensure_ascii=False))]
    use(hands, box, "reply", n=2, text="哈哈哈")
    assert hands.senses.asked[-1] == (f"{T}reply（逛·回复）", json.dumps({"n": 2, "text": "哈哈哈"}, ensure_ascii=False))
    asked = len(hands.senses.asked)
    for name in ("like", "subscribe", "unlike", "unsubscribe"):
        use(hands, box, name)
    use(hands, box, "open", url=TWEET)
    use(hands, box, "repost")
    use(hands, box, "unrepost")
    assert len(hands.senses.asked) == asked + 1 and hands.senses.asked[-1][0] == f"{T}open（逛·打开）"  # 只多了打开的那个网址
    assert len(w.hands()) == 7


def test_a_picture_is_a_file_in_the_studio_and_its_bytes_stay_out_of_the_archive(tmp_path):
    """发帖带的图是工作室里的一个文件（picture 写作品目录里的路径）：Kit 自己读出来交给那一家 {data, type}；
    档案里（plugin_io）只有路径，没有字节。没有这个文件、路径指到作品目录外面的不发。路径也是她写的字，一起过泄露关。"""
    hands, w, box = rig(tmp_path)
    data = png((0, 90, 200))
    (w.root / "画的").mkdir()
    (w.root / "画的" / "云.png").write_bytes(data)
    (tmp_path / "外面.png").write_bytes(png())
    out = use(hands, box, "post", text="画了云", picture="画的/云.png")
    assert out == f"发帖好了。\n链接：{MINE['browser'].format(1)}"
    [(_, sent)] = w.web.hands()
    assert sent == {"where": "X", "text": "画了云", "picture": {"data": base64.b64encode(data).decode("ascii"), "type": ""}}
    [call] = io(hands, "post")
    assert call["args"] == {"text": "画了云", "picture": "画的/云.png"}
    encoded = base64.b64encode(data).decode("ascii")
    assert not [e for e in hands.rec.log.since(0) if encoded in json.dumps(e.payload, ensure_ascii=False)]
    for path in ("画的/没有.png", "../外面.png"):
        assert use(hands, box, "post", text="没有", picture=path).startswith(f"{T}post 没做成：")
    assert len(w.web.hands()) == 1
    assert "像是带着私人信息" in use(hands, box, "post", text="周五了", picture="画的/他家的门牌号.png")
    assert len(io(hands, "post")) == 3 and len(w.web.hands()) == 1  # 拦下的那次没调工作室


def test_receipts_say_what_the_platform_said(tmp_path):
    """做成了：平台的话（过遮挡）附上链接；没做成：原样的原因；工作室没回音、工具说点了没等到结果：
    可能做了、也可能没做，不说成没做成。每次调用照实记在 plugin_io 上。"""
    hands, w, box = rig(tmp_path)
    use(hands, box, "open", url=BILI_VIDEO)
    assert use(hands, box, "comment", text="好看") == f"评论好了。\n链接：{BILI_VIDEO}#reply1"
    w.bili.refuse["like"] = "B 站说：-352 风控校验失败"
    assert use(hands, box, "like") == f"{T}like 没做成：B 站说：-352 风控校验失败"
    w.plugins.lost.add("my_surf_subscribe")
    lost = use(hands, box, "subscribe")
    assert lost.startswith("等了很久没有回音，这件事可能做了、也可能没做") and "没做成" not in lost
    maybe = "点了「赞」，8 秒里没等到结果（油管没给提示）：可能没发出去，也可能发了，先看一眼再决定要不要重来"
    w.bili.unsure["unlike"] = maybe
    assert use(hands, box, "unlike") == maybe
    [said] = io(hands, "comment")
    assert said["result"]["structured"]["url"] == f"{BILI_VIDEO}#reply1" and not said["result"]["is_error"]
    [refused] = io(hands, "like")
    assert refused["result"]["is_error"] and refused["result"]["text"] == "B 站说：-352 风控校验失败"
    assert io(hands, "subscribe") == [{"op": "call", "plugin": "studio", "tool": "my_surf_subscribe", "args": {},
                                       "error": "ReadTimeout: timed out"}]
    [unsure] = io(hands, "unlike")
    assert unsure["result"]["is_error"] and unsure["result"]["structured"] == {"unsure": True}
    assert not list(hands.rec.log.of_kinds(ev.WEB_OUT))  # 进了外面，身体不再另记一笔
    use(hands, box, "open", url=TWEET)
    assert use(hands, box, "like") == "点赞好了。"  # 点赞没有链接


def _mcp_site():
    """一个经 MCP 说话的假服务（不是工作室），照插件那边的约定：做成了交回一句话、structured_content 里有 url；
    没做成抛 ToolError，文字是平台原话。"""
    srv = MCPServer("bili")
    write = meta(level="write", label="刷 B 站", describe="B 站这边的说明")

    @srv.tool(description="打开", meta=meta(level="read", label="刷 B 站"))
    def open(url: str) -> dict[str, Any]:
        return {"page": {"title": "视频", "url": url, "text": "简介", "links": []}}

    @srv.tool(description="评论", meta=write)
    def comment(text: str) -> CallToolResult:
        return CallToolResult(content=[TextContent(type="text", text=f"评论发出去了：{text}")],
                              structured_content={"url": f"{BILI_VIDEO}#reply7"})

    @srv.tool(description="点赞", meta=write)
    def like() -> dict[str, Any]:
        raise ToolError("B 站说：-101 账号未登录")

    return srv


def test_the_contract_holds_for_any_mcp_service(tmp_path, monkeypatch):
    """不是工作室的服务也只按形状认：交回的一句话和 structured 里的 url 到得了她那里，报错去掉 SDK 加的英文前缀。"""
    monkeypatch.setattr(config, "PLUGIN_WRITE_ALLOWED", ("bili.comment", "bili.like"))
    plugins = McpPlugins({"bili": _mcp_site()})
    declared, skipped = tools_from(plugins.list_tools())
    assert not skipped
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    senses = Senses()
    hands = Hands(rec, Outside(rec, plugins, senses, tmp_path / "images", declared), senses, tmp_path / "images")
    box = Toolbox([d.tool for d in declared])

    def call(name, **args):
        return box.call(hands, name, json.dumps(args, ensure_ascii=False), night=False)

    call("bili_open", url=BILI_VIDEO)
    assert call("bili_comment", text="好看") == f"评论发出去了：好看\n链接：{BILI_VIDEO}#reply7"
    assert call("bili_like") == "bili_like 没做成：B 站说：-101 账号未登录"


# ---- 旧档案里的 web_out ----

def test_deeds_still_say_what_she_did_on_the_web_in_old_archives():
    """以前身体每次往网上动手另记一条 web_out，现在不记了；旧档案里的照样认：「翻以前的事」的做过的事、
    整理时的那一份（archive.deeds）里一样一行：在哪、做了什么、写的字、带的图的写法、链接（没有就是在哪一页上）；
    没做成照实写原因，说不准的写不知道做成没有、也带着原因。"""
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    posted, lost = MINE["browser"].format(1), "等了很久没有回音，这件事可能做了、也可能没做"
    for p in (
        {"plugin": "browser", "verb": "post", "site": "X",
         "args": {"where": "X", "text": "周五了", "picture": "收藏:墨镜歪了"}, "url": posted},
        {"plugin": "bili", "verb": "reply", "site": "B站", "args": {"n": 3, "text": "同感"}, "on": BILI_VIDEO,
         "url": f"{BILI_VIDEO}#reply2"},
        {"plugin": "bili", "verb": "like", "site": "B站", "args": {}, "on": BILI_VIDEO,
         "error": "B 站说：-352 风控校验失败"},
        {"plugin": "bili", "verb": "subscribe", "site": "B站", "args": {}, "on": BILI_VIDEO, "error": lost,
         "unsure": True},
        {"plugin": "browser", "verb": "delete", "site": "X", "args": {"url": posted}},
    ):
        rec(ev.WEB_OUT, p)
    lines = [line.split(" ", 1)[1] for line in deeds(rec.log.of_kinds(ev.WEB_OUT), lambda name: name)]
    assert lines == [
        f"在X上发帖：周五了（带的图：收藏:墨镜歪了）（{posted}）",
        f"在B站上回复第 3 条：同感（{BILI_VIDEO}#reply2）",
        f"在B站上点赞（{BILI_VIDEO}），没做成（B 站说：-352 风控校验失败）",
        f"在B站上关注（{BILI_VIDEO}），不知道做成没有（{lost}）",
        f"在X上删掉（{posted}）"]
