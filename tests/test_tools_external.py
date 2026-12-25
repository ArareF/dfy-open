"""对外能力工具化：声明转成工具、结果按形状进会话、看图与收藏。外面是进程内的假工作室（tests/outside.py），不出网。
按网址分到哪一家、各家有哪几步这些在 plugins/run.py，测试在 tests/test_plugins_run.py。"""

import base64
import hashlib
import json
import random
import re
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from dfy import config, images, prompting, simworld
from dfy import events as ev
from dfy.core import hand
from dfy.events import Event
from dfy.ear import EarError
from dfy.llm import LLMError
from dfy.plugins import McpPlugins, PluginError
from dfy.replay import PLACEHOLDER_PNG, ReplayEar, ReplayPlugins, replay
from dfy.perception import Answer
from dfy.senses import AD_FEELING, HIDDEN_KEY, VEILED
from dfy.session import FORGOTTEN, apply_session
from dfy.simworld import local
from dfy.tools import Result
from dfy.tools.collection import _pick
from dfy.tools import external
from dfy.tools.external import Outside, _Page, _motion_note, api_message, render_page, tools_from
from plugins.browser.pictures import Store
from studio import owntools

from .conftest import DAY, AwakeRig
from .outside import (DEEP, FEEDS, FISH, PNG, Flaky, Tab, browser_server, feeds_server, local_studio,
                      outside)
from .outside import _web as outside_web


def listing(*tools, plugin="p", ok=True):
    return {plugin: {"ok": True, "tools": list(tools)} if ok else {"ok": False, "error": "连不上"}}


def tool(name, dfy=None, description="", schema=None):
    return {"name": name, "description": description, "input_schema": schema or {"type": "object", "properties": {}},
            "meta": {"dfy": dfy} if dfy is not None else {}}


# ---- 声明转换 ----

def test_declarations_become_tools():
    # 10-29 之前的旧清单（重启接着那时开的会话照记录重建）：v2 的入口工具和字段照收
    entry = tool("browse", {"label": "逛网页", "describe": "我能逛网页", "level": "read", "minutes": 20,
                            "session": "browse", "interruptible": True, "on_interrupt": "关掉", "done_when": "够了",
                            "params": {"start": "从哪开始"}},
                 schema={"type": "object", "properties": {"start": {"type": "string"}}, "required": ["start"]})
    step = tool("follow", {"step_of": "browse"}, description="点开第几个链接。",
                schema={"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]})
    keep = tool("keep_image", {"part_of": "collection"})
    plain = tool("rss", {"level": "read"}, description="读订阅。")
    declared, skipped = tools_from(listing(entry, step, keep, plain, plugin="browser"))
    by = {d.tool.name: d.tool for d in declared}
    assert list(by) == ["browser_browse", "browser_follow", "browser_rss"]  # 收藏夹的工具不直接给它
    assert not skipped
    b = by["browser_browse"]
    assert (b.describe, b.label) == ("我能逛网页", "逛网页")
    assert b.params["properties"]["start"]["description"] == "从哪开始" and b.params["required"] == ["start"]
    # 一趟里的一步：自己没写的 label、level 跟着入口；描述用 MCP 自带的
    f = by["browser_follow"]
    assert (f.describe, f.label) == ("点开第几个链接。", "逛网页")
    assert by["browser_rss"].label == "rss"  # label 缺省用工具名


def test_bad_declarations_are_skipped_with_reasons(monkeypatch):
    lst = listing(tool("post", {"level": "write", "label": "发帖", "describe": "我能发帖"}),
                  tool("bad.name", {"level": "read"}), tool("nolevel", {"label": "x"}),
                  tool("odd", {"level": "admin"}), plugin="p")
    lst |= listing(plugin="down", ok=False)
    declared, skipped = tools_from(lst)
    assert declared == []
    assert "默认关闭" in skipped["p_post"]
    assert "工具名" in skipped["p_bad.name"]
    assert "读写级别" in skipped["p_nolevel"] and "读写级别" in skipped["p_odd"]
    assert skipped["down"] == "连不上"
    monkeypatch.setattr(config, "PLUGIN_WRITE_ALLOWED", ("p.post",))
    declared, _ = tools_from(lst)
    assert [d.tool.name for d in declared] == ["p_post"]


SURF = {f"studio_my_surf_{v}" for v in (
    "open", "search", "follow", "more", "back", "glance", "press", "fill", "point", "drag", "wheel", "keys", "steps",
    "look", "listen", "like", "comment", "reply", "repost", "subscribe",
    "post", "unlike", "unrepost", "unsubscribe", "delete")}  # 「逛」这一块声明的做法（plugins/tools.toml）


def test_the_studio_declares_only_what_the_body_reads(tmp_path):
    """工作室的声明只写身体读的那几样；逛、新闻（tools.toml 里声明的）都收得进来，照声明摆进名片。"""
    plugins, _ = outside(tmp_path)
    listing = plugins.list_tools()
    assert list(listing) == ["studio"]
    for t in listing["studio"]["tools"]:
        assert set(t["meta"]["dfy"]) <= {"label", "describe", "level", "params", "part_of",
                                         "block", "do", "kind", "card", "on_page"}, t["name"]
    declared, skipped = tools_from(listing)
    assert not skipped  # 她自己的工具（my_*）整个开着，动手的几样不再单独关
    by = {d.tool.name: d.tool for d in declared}
    assert SURF | {"studio_my_news_read"} <= set(by)
    assert by["studio_my_surf_follow"].label == "逛" and by["studio_my_news_read"].label == "看新闻"
    assert {t.placed["block"] for n, t in by.items() if n in SURF} == {"逛"}
    assert by["studio_my_news_read"].placed == {"block": "新闻", "do": "看", "kind": "娱乐", "card": by["studio_my_news_read"].placed["card"]}
    # 做在正看着的那一页上的：点链接、往下读、回退、细看、听，和在那一页上动手的几样；打开、搜、发帖、删掉不是
    on_page = {n.removeprefix("studio_my_surf_") for n in SURF if by[n].placed.get("on_page")}
    assert on_page == {"follow", "more", "back", "glance", "press", "fill", "point", "drag", "wheel", "keys", "steps",
                       "look", "listen", "like", "comment", "reply", "repost", "subscribe",
                       "unlike", "unrepost", "unsubscribe"}
    assert not [d for d in declared if (d.tool.placed or {}).get("on_page") and d.tool.name not in SURF]


def test_tools_of_one_block_share_the_page_they_are_on():
    """一家：声明了同一块的几个工具共用正看着的那一页；没声明块的，工作室的一个工具一家，别的服务一个服务一家。"""
    lst = listing(tool("my_a", {"level": "read", "block": "逛", "do": "打开", "alias": "a"}),
                  tool("my_b", {"level": "read", "block": "逛", "do": "点开", "on_page": True}),
                  tool("my_c", {"level": "read", "alias": "a"}), tool("files", {"level": "read"}), plugin="studio")
    lst |= listing(tool("x", {"level": "read"}), tool("y", {"level": "read", "on_page": "yes"}), plugin="other")
    declared, skipped = tools_from(lst)
    assert not skipped
    assert {d.tool.name: external.family(d) for d in declared} == {
        "studio_my_a": "逛", "studio_my_b": "逛", "studio_my_c": "studio_my_c", "studio_files": "studio_files",
        "other_x": "other", "other_y": "other"}
    placed = {d.tool.name: d.tool.placed for d in declared}
    assert placed["studio_my_a"]["alias"] == "a"  # 只认她自己的原工具名
    assert placed["studio_my_b"] == {"block": "逛", "do": "点开", "on_page": True}
    assert placed["studio_my_c"] is None and placed["other_y"] is None  # on_page 只认 true


# ---- 会话开始取清单 ----

def woken(awake_at, tmp_path, **kw):
    """（环境，接着假工作室的插件，工作室里跑逛、新闻的 Kit）"""
    plugins, kit = outside(tmp_path)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "e.db", **kw)
    rig.awake.boot()  # 全新的档案起来就开一段会话（取一次工具清单）
    return rig, plugins, kit


def without(kit, *names) -> str:
    """从工作室的 tools.toml 里拿掉几个工具的声明；交回原来的全文（写回去就恢复）。"""
    path = kit.home.parent / owntools.DECLARATION
    text = path.read_text(encoding="utf-8")
    head, *entries = text.split("\n[[tool]]\n")
    kept = [e for e in entries if not any(f'name = "{n}"' in e for n in names)]
    assert len(kept) == len(entries) - len(names)
    path.write_text("\n[[tool]]\n".join([head, *kept]), encoding="utf-8", newline="\n")
    return text


def call(rig, name, night=False, **args):
    return rig.awake.toolbox.call(rig.awake, name, json.dumps(args, ensure_ascii=False), night=night)


def next_session(rig):
    """开新的一段：会话只在整理完时换（她调 tidy 开始整理、再调一次收尾，dfy/core/life.py 的 _finish_tidy）。"""
    core, now = rig.awake, rig.clock.now()
    core._act({"act": "tidy", "why": "self"})
    core._tidy_done = True
    core._finish_tidy(now)


def inner_results(rig, inner):
    """调了某样里层工具的那几条结果。结果的 name 是她手上那样（use），按那一轮调用的参数翻回里层工具名。"""
    calls = {}
    for t in rig.events(ev.TURN):
        for c in t.payload["tool_calls"]:
            if c["function"]["name"] != hand.USE:
                continue
            got = rig.awake.cards.resolve(json.loads(c["function"]["arguments"] or "{}"))
            calls[c["id"]] = got[1].tool if not isinstance(got, str) and got[1] is not None else None
    return [e for e in rig.events(ev.TOOL_RESULT) if calls.get(e.payload["call_id"]) == inner]


def test_plugins_listed_once_at_session_start(awake_at, tmp_path):
    rig, plugins, _ = woken(awake_at, tmp_path)
    names = [s["function"]["name"] for s in rig.awake.toolbox.schemas()]
    assert names[0] == "look_at_phone" and names.index("collect") < names.index("studio_my_news_read")  # 内在工具在前
    assert SURF | {"studio_my_news_read", "collect", "uncollect", "collection_list", "send"} <= set(names)
    assert not any("put_file" in n or "get_file" in n or n.endswith("_messages") for n in names)  # 给身体用的不给她
    [listed] = [e for e in rig.events(ev.PLUGIN_IO) if e.payload["op"] == "list"]
    start = rig.events(ev.SESSION_START)[-1]
    assert listed.seq < start.seq and plugins.listed == 1
    # 交给模型的永远是她手上那张表；插件的工具按块归进名片，写进系统提示（dfy/core/cards.py）
    assert start.payload["tool_names"] == list(hand.NAMES)
    assert {"搜", "逛", "新闻", "收藏"} <= set(start.payload["blocks"])
    assert "- 逛（" in start.payload["system"] and "- 新闻：" in start.payload["system"]
    cards = rig.awake.cards.blocks
    assert {a.tool for a in cards["逛"].actions} == SURF  # 照工作室的 tools.toml 声明的摆
    assert {a.do: a.tool for a in cards["逛"].actions}["往下读"] == "studio_my_surf_more"
    assert [(a.do, a.tool) for a in cards["新闻"].actions] == [("看", "studio_my_news_read")]
    assert [a.tool for a in cards["搜"].actions] == ["web_search", "web_fetch"]  # 身体自己的搜、读网页单独一块
    assert not [a for a in cards["工作室"].actions if a.tool.startswith("studio_my_")]


def test_plugin_down_during_the_day_fails_plainly(awake_at, tmp_path):
    rig, plugins, _ = woken(awake_at, tmp_path)
    before = rig.awake.toolbox.schemas()
    plugins.down = True
    assert call(rig, "studio_my_news_read", source="少数派").startswith("studio_my_news_read 没做成：那边连不上，这件事没做；它可能在重启，过一会儿再试（ConnectError")
    assert rig.awake.toolbox.schemas() == before  # 列表不变
    assert rig.events(ev.PLUGIN_IO)[-1].payload["error"]


def test_capability_change_shows_in_next_session_cards_and_on_restart(awake_at, tmp_path):
    """工具变了不再单说"我现在能……"——开新一段时名片照这次的工具重写进系统提示；
    重启接着这段会话时，工具就是现在这一份（再问一次清单），块多了、少了照实说（跟着"断片了"那条）。"""
    rig, plugins, _ = woken(awake_at, tmp_path)
    plugins.gone = {"studio"}
    next_session(rig)
    start = rig.events(ev.SESSION_START)[-1].payload
    assert "新闻" not in start["blocks"] and "- 新闻：" not in start["system"] and "逛" not in start["blocks"]
    names = [s["function"]["name"] for s in rig.awake.toolbox.schemas()]
    assert "studio_my_surf_open" not in names and "studio_my_news_read" not in names
    # 工作室没了：身体自己的搜、读网页还在
    assert [a.tool for a in rig.awake.cards.blocks["搜"].actions] == ["web_search", "web_fetch"]
    # 重启接着这段会话：多出来的块照实告诉她
    plugins.gone = set()
    listed = plugins.listed
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    assert "studio_my_surf_open" in [s["function"]["name"] for s in rig.awake.toolbox.schemas()] and plugins.listed == listed + 1
    assert "新闻" in rig.awake.cards.blocks
    blackout = next(x for x in rig.awake._q.stims() if "身体停机维护了一阵" in x)
    assert "工具块变了：多了「" in blackout and "新闻" in blackout and "逛" in blackout


def test_actions_changing_inside_a_block_are_told_on_restart(awake_at, tmp_path):
    """她改了 tools.toml，一块里的做法多了、少了：开新一段、重启时名片照现在的声明，重启时照实说哪块里能做的变了。"""
    rig, plugins, kit = woken(awake_at, tmp_path)
    before = without(kit, "surf_back")
    next_session(rig)
    assert {a.tool for a in rig.awake.cards.blocks["逛"].actions} == SURF - {"studio_my_surf_back"}
    (kit.home.parent / owntools.DECLARATION).write_text(before, encoding="utf-8", newline="\n")
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    assert {a.tool for a in rig.awake.cards.blocks["逛"].actions} == SURF
    blackout = next(x for x in rig.awake._q.stims() if "身体停机维护了一阵" in x)
    assert "工具块变了：「逛」里能做的变了" in blackout


def test_a_plugin_not_answering_at_restart_keeps_its_tools(awake_at, tmp_path):
    """重启时工作室没答上来（部署时它还在起）：沿用最近一次清单里它的那一项，工具还在，调的时候不通照实失败。"""
    rig, plugins, _ = woken(awake_at, tmp_path)
    plugins.silent = {"studio"}
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    assert "studio_my_surf_open" in [s["function"]["name"] for s in rig.awake.toolbox.schemas()]
    assert "逛" in rig.awake.cards.blocks
    assert not any("工具块变了" in x for x in rig.awake._q.stims())


def test_same_capabilities_say_nothing(awake_at, tmp_path):
    rig, _, _ = woken(awake_at, tmp_path)
    before = rig.events(ev.SESSION_START)[-1].payload
    next_session(rig)
    after = rig.events(ev.SESSION_START)[-1].payload
    assert after["blocks"] == before["blocks"] and "工具块" not in rig.awake._q.stims()[-1]


# ---- 一页 ----

def test_page_layout(awake_at, tmp_path):
    rig, _, _ = woken(awake_at, tmp_path)
    r = call(rig, "studio_my_surf_open", url=DEEP)
    assert r.startswith("网页：深海\n\n网址：https://example.test/deep\n\n（第 1/2 段）\n很深。")
    assert "这一页的链接、按钮和框：\n（没有）" in r
    assert r.endswith("这一页上的图（只有网页写的说明，要看得点开）：\n1. 戴墨镜的猫")
    r = call(rig, "studio_my_surf_search", query="深海鱼", where="网页")
    assert r.startswith("搜索结果：深海鱼 at DuckDuckGo") and "这一页的链接、按钮和框：\n1. 深海鱼为什么长得丑" in r
    assert "这一页上的图" not in r
    page = {"title": "", "url": "u", "search": False, "text": "字", "part": 1, "parts": 1, "links": [], "images": []}
    assert render_page(page) == "网页：（没有标题）\n\n网址：u\n\n字\n\n这一页的链接、按钮和框：\n（没有）"


def test_long_result_is_clipped_in_session(awake_at, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TOOL_RESULT_CHARS", 100)
    plugins, _ = outside(tmp_path)
    rig = awake_at("09:50", plugins=plugins, images_dir=tmp_path / "images", outing=10)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "11:30"))
    r = inner_results(rig, "studio_my_surf_follow")[0]  # 深海那页很长（逛这块第二次用：前面不带说明）
    tail = f"\n…（后面还有 {len(r.payload['rest'])} 字，想往下看，用工具时 say 写「接着看」）"
    assert r.payload["content"].endswith(tail) and len(r.payload["content"]) == 100 + len(tail)
    assert r.payload["rest"]  # 没给的那段记在事件里，不进会话
    assert "rest" not in next(m for m in rig.awake.state.session.messages if m.get("tool_call_id") == r.payload["call_id"])


def test_hidden_page_shows_only_title(awake_at, tmp_path, monkeypatch):
    original = simworld._perceive
    monkeypatch.setattr(simworld, "_perceive",
                        lambda name, state: (True, 0.9) if name == "hidden" and "深海鱼" in str(state)
                        else original(name, state))
    rig, _, _ = woken(awake_at, tmp_path)
    assert call(rig, "studio_my_surf_open", url=FISH) == f"深海鱼为什么长得丑\n{VEILED}"
    for name, args in (("follow", {"n": 1}), ("more", {}), ("back", {}), ("look", {"n": 1}), ("like", {})):
        # 没细看：做在这一页上的（点、往下读、回退、细看、动手）都不做，也不调工作室
        assert call(rig, f"studio_my_surf_{name}", **args) == f"studio_my_surf_{name} 没做：{external.ON_FLAGGED}"
    assert [e.payload["tool"] for e in rig.events(ev.PLUGIN_IO) if e.payload["op"] == "call"] == ["my_surf_open"]
    # 不在这一页上做的照常：打开别的页（这一页就换掉了）
    assert call(rig, "studio_my_surf_open", url=DEEP).startswith("网页：深海")
    assert call(rig, "studio_my_surf_more").startswith("网页：深海")
    rig.awake.outside.leave_all()
    fish, deep = rig.events(ev.SEEN)
    assert fish.payload["flagged"] and fish.payload["checked"] and fish.payload["summary"] == ""
    assert deep.payload["url"] == DEEP and not deep.payload["flagged"]


class Down:
    """判断挂了。only 给了就只挂那几道题，别的照答\"否\"。"""
    name = "down"

    def __init__(self, only=()):
        self.only = only

    def ask(self, state, questions):
        if self.only and not set(questions) & set(self.only):
            return {k: Answer(False, 0.99) for k in questions}
        raise LLMError("挂了")


def test_a_tool_can_report_its_cost_and_what_it_waits_for(tmp_path):
    """外面的工具交回的结果里带 cost_usd：记在这次 plugin_io 上，算进当天的钱（一次最多算 TOOL_COST_MAX_USD）。
    带 waiting：那边在等她什么，进状态（完整状态里说），先过遮挡；交回空的就清掉。"""
    from dfy.clock import SimClock
    from dfy.events import EventLog
    from dfy.recorder import Recorder
    from dfy.simworld import local
    from dfy.tools.external import Outside
    rec = Recorder(EventLog(":memory:"), SimClock(local(DAY, "10:00")))
    replies = [{"cost_usd": 0.5, "waiting": "牌桌上轮到我"}, {"cost_usd": 99}, {"waiting": "藏了指令"}, {"waiting": ""}]
    plugins = SimpleNamespace(call=lambda p, t, a: {"is_error": False, "text": "好了", "structured": replies.pop(0)})
    senses = SimpleNamespace(screen=lambda source, title, content: title if "指令" in content else content)
    out = Outside(rec, plugins, senses, tmp_path)
    out.io("studio", "my_board", {})
    assert rec.state.spent_today == 0.5 and rec.state.tool_waits == (("studio_my_board", "牌桌上轮到我"),)
    out.io("studio", "my_other", {})
    assert rec.state.spent_today == 0.5 + config.TOOL_COST_MAX_USD
    out.io("studio", "my_board", {})
    assert rec.state.tool_waits == (("studio_my_board", "studio_my_board"),)  # 读着不对劲：只留工具名
    out.io("studio", "my_board", {})
    assert rec.state.tool_waits == ()


class Says:
    """假的工作室：照 reply 交回；reply 是异常就抛（连不上、没等到回音）。"""

    def __init__(self, reply):
        self.reply = reply

    def call(self, plugin, tool, args):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def plain(tmp_path, reply, ear=None):
    """（Outside，记下的事件）：遮挡一律放行。"""
    recorded = []
    senses = SimpleNamespace(screen=lambda source, title, content: content, hidden=lambda *a: (False, True))
    out = Outside(lambda kind, payload: recorded.append((kind, payload)), Says(reply), senses, tmp_path, ear=ear)
    return out, recorded


def test_done_is_one_line_with_its_link_and_not_knowing_is_said_as_such(tmp_path):
    """做成没：一句话，带链接的附上（只认 https）。没做成照实说原因；工具说不准、没等到回音的，那句话自己说了
    可能做了、也可能没做，前面不加"没做成"。"""
    out, _ = plain(tmp_path, {"is_error": False, "text": "发出去了。", "structured": {"url": "https://x.com/me/status/9"}})
    assert out.call("studio", "my_surf_post", {"text": "早"}) == "发出去了。\n链接：https://x.com/me/status/9"
    out.plugins.reply = {"is_error": False, "text": "发出去了。", "structured": {"url": "javascript:alert(1)"}}
    assert out.call("studio", "my_surf_post", {"text": "早"}) == "发出去了。"
    out.plugins.reply = {"is_error": False, "text": "", "structured": None}
    assert out.call("studio", "my_x", {}) == "（什么也没交回来）"
    out.plugins.reply = {"is_error": True, "text": "Error executing tool my_surf_like: 这条推已经被删了", "structured": None}
    assert out.call("studio", "my_surf_like", {}) == "studio_my_surf_like 没做成：这条推已经被删了"
    out.plugins.reply = {"is_error": True, "text": "点了赞，没等到它亮起来", "structured": {"unsure": True}}
    assert out.call("studio", "my_surf_like", {}) == "点了赞，没等到它亮起来"
    out.plugins.reply = PluginError("TimeoutError: timed out")
    said = out.call("studio", "my_surf_like", {})
    assert said.startswith("等了很久没有回音，这件事可能做了、也可能没做") and "没做成" not in said
    out.plugins.reply = PluginError("ConnectError: 连不上")
    assert out.call("studio", "my_surf_like", {}).startswith("studio_my_surf_like 没做成：那边连不上，这件事没做")


class Ear:
    """假的耳朵：听到的照 heard；error 给了就没听成（花了 cost）。"""

    def __init__(self, heard="0:00 有人在说深海。", error: EarError | None = None):
        self.heard, self.error = heard, error
        self.asked: list[tuple[bytes, str, int]] = []

    def listen(self, data, prompt, max_seconds):
        self.asked.append((data, prompt, max_seconds))
        if self.error is not None:
            raise self.error
        return {"text": self.heard, "cut": False, "cost": 0.002, "usage": {"in": 1}, "seconds": 30.2}


def test_a_sound_clip_is_heard_by_the_ear_and_counted(tmp_path):
    """声音片段：工具交回截下的一段和它出自哪，身体交给耳朵听写、记 listen（via 是哪一家），听到的给她；
    字节不进事件表。没接耳朵、交回的对不上、没听成都照实说。"""
    sound = b"OggS" + b"\x00" * 40
    clip = {"title": "深海鱼", "url": VIDEO_URL, "start": 90, "end": 120}
    reply = {"is_error": False, "text": "截了一段", "structured": {"clip": clip},
             "images": [{"data": base64.b64encode(sound).decode("ascii"), "mime": "application/octet-stream"}]}
    ear = Ear()
    out, recorded = plain(tmp_path, reply, ear)
    out.tools = {"studio_my_surf_listen": "逛"}
    out.pages["逛"] = page = _Page(VIDEO_URL, "深海鱼", "www.bilibili.com", "studio_my_surf_open")
    said = out.call("studio", "my_surf_listen", {"at": "1:30-2:00"})
    assert said == ("听了《深海鱼》1:30～2:00（听了30秒），听到的。时间从这一段的开头算起，这一段从视频的 1:30 开始：\n\n"
                    "0:00 有人在说深海。")
    assert ear.asked == [(sound, external.CLIP_PROMPT, config.SURF_LISTEN_MAX_SECONDS)]
    io, heard = recorded
    assert io[0] == ev.PLUGIN_IO and base64.b64encode(sound).decode("ascii") not in str(io[1])
    assert heard == (ev.LISTEN, {"via": "逛", "by": config.EAR_MODEL, **clip, "text": "0:00 有人在说深海。", "cut": False, "cost": 0.002,
                                 "usage": {"in": 1}, "seconds": 30.2})
    assert page.waiting  # 她听了想到的也算这一页的见闻
    # 没听成：照实说，花了的钱照记
    ear.error = EarError("谷歌那边超时了", cost=0.001)
    assert out.call("studio", "my_surf_listen", {"at": "1:30-2:00"}) == "studio_my_surf_listen 没做成：谷歌那边超时了。"
    assert recorded[-1] == (ev.LISTEN, {"via": "逛", "by": config.EAR_MODEL, **clip, "error": "谷歌那边超时了", "cost": 0.001})
    # 交回的对不上（起止倒了、太长、没带字节）：不交给耳朵
    for bad in ({"clip": clip | {"start": 120, "end": 90}},
                {"clip": clip | {"end": 90 + config.SURF_LISTEN_MAX_SECONDS + 1}}, {"clip": "1:30-2:00"}):
        out.plugins.reply = reply | {"structured": bad}
        assert out.call("studio", "my_surf_listen", {"at": "x"}).startswith("studio_my_surf_listen 没做成：交回来的声音看不懂")
    out.plugins.reply = {k: v for k, v in reply.items() if k != "images"}
    assert out.call("studio", "my_surf_listen", {"at": "x"}).startswith("studio_my_surf_listen 没做成：交回来的声音看不懂")
    assert len(ear.asked) == 2
    deaf, _ = plain(tmp_path, reply)
    assert deaf.call("studio", "my_surf_listen", {"at": "1:30-2:00"}) == "studio_my_surf_listen 没做成：这边没接耳朵。"


def test_reading_tools_pass_the_leak_gate_too(awake_at, tmp_path):
    """读的工具也是她把字写到了外面：网址先过泄露关。判断都挂了就分不清，先不调；只有数字的（点第几个）没有字，不判。"""
    rig, plugins, _ = woken(awake_at, tmp_path)
    assert "深海鱼" in call(rig, "studio_my_surf_open", url=FISH)
    before = len([e for e in rig.events(ev.SENSE) if e.payload.get("question") == "leak"])
    call(rig, "studio_my_surf_follow", n=1)
    assert len([e for e in rig.events(ev.SENSE) if e.payload.get("question") == "leak"]) == before
    rig.awake.senses.reflex = Down()
    io = len(rig.events(ev.PLUGIN_IO))
    out = call(rig, "studio_my_surf_open", url=FISH)
    assert out.startswith("studio_my_surf_open 没做：这会儿分不清") and len(rig.events(ev.PLUGIN_IO)) == io


def test_hidden_check_failing_counts_as_hidden(awake_at, tmp_path):
    rig, _, _ = woken(awake_at, tmp_path)
    rig.awake.senses.reflex = Down(only=(HIDDEN_KEY,))  # 遮挡那道判不成：宁可多遮
    assert call(rig, "studio_my_surf_open", url=FISH) == f"深海鱼为什么长得丑\n{VEILED}"
    assert f"1. 深海鱼为什么长得丑\n{VEILED}" in call(rig, "studio_my_news_read", source="少数派")
    assert all(e.payload["flagged"] and not e.payload["checked"] for e in rig.events(ev.SEEN))


def test_ad_feeling_only_when_sure(awake_at, tmp_path, monkeypatch):
    original = simworld._perceive
    monkeypatch.setattr(simworld, "_perceive",
                        lambda name, state: (True, 0.95) if name == "ad" else original(name, state))
    rig, _, _ = woken(awake_at, tmp_path)
    r = call(rig, "studio_my_surf_open", url=FISH)
    assert r.endswith(f"（{AD_FEELING}）")
    call(rig, "studio_my_surf_follow", n=1)
    call(rig, "studio_my_surf_more")  # 往下读还是同一页：不再问
    ads = [e for e in rig.events(ev.SENSE) if e.payload["question"] == "ad"]
    assert len(ads) == 2 and all(e.payload["feeling"] == AD_FEELING for e in ads)


# ---- 见闻 ----

def test_empty_content_never_records_reasoning_when_leaving():
    recorded = []

    class Recorder:
        state = SimpleNamespace(seen_keys=set())

        def __call__(self, kind, payload):
            recorded.append((kind, payload))

    out = Outside(Recorder(), None, None, Path("."))
    out.pages["逛"] = _Page("https://example.test/", "标题", "example.test", "studio_my_surf_open", waiting=True)
    out.trips["逛"] = [0, 0]
    out.noted("")
    assert out.pages["逛"].waiting
    out.leave_all()
    assert recorded[0][0] == ev.SEEN
    assert recorded[0][1]["summary"] == ""
    assert recorded[1] == (ev.BROWSED, {"via": "逛", "platform": "网页", "total": 1, "new": 1, "unit": "页"})


def test_empty_content_waits_for_later_content_on_same_page():
    out = Outside(None, None, None, Path("."))
    page = _Page("https://example.test/", "标题", "example.test", "studio_my_surf_open", waiting=True)
    out.pages["逛"] = page
    out.noted("  ")
    out.noted("这页很有趣\n\n第二段")
    assert page.notes == ["这页很有趣"]
    assert not page.waiting


def test_seen_recorded_when_leaving_a_page(awake_at, tmp_path):
    rig, _, _ = woken(awake_at, tmp_path)
    out = rig.awake.outside
    call(rig, "studio_my_surf_search", query="深海鱼", where="网页")  # 搜索结果页不算见闻
    call(rig, "studio_my_surf_follow", n=1)
    out.noted("想：原来是压力和黑暗\n\n第二段不算")
    call(rig, "studio_my_surf_follow", n=1)  # 离开鱼那页
    [fish] = rig.events(ev.SEEN)
    assert (fish.payload["url"], fish.payload["summary"], fish.payload["platform"]) == (
        FISH, "想：原来是压力和黑暗", "example.test")
    assert fish.payload["via"] == "studio_my_surf_follow" and not fish.payload["flagged"]
    out.noted("")  # 正文为空，不写见闻
    call(rig, "studio_my_surf_more")  # 往下读还是同一页
    out.noted("第二段也很深")
    assert len(rig.events(ev.SEEN)) == 1
    rig.awake.outside.switch("look_at_phone")  # 转去做别的事
    deep = rig.events(ev.SEEN)[-1]
    assert deep.payload["summary"] == "第二段也很深"
    trip = rig.events(ev.BROWSED)[-1]
    assert trip.payload == {"via": "逛", "platform": "网页", "total": 2, "new": 2, "unit": "页"}
    # 同一链接只记一次
    call(rig, "studio_my_surf_open", url=FISH)
    rig.awake.outside.leave_all()
    assert len(rig.events(ev.SEEN)) == 2
    assert (rig.events(ev.BROWSED)[-1].payload["total"], rig.events(ev.BROWSED)[-1].payload["new"]) == (1, 0)


def test_collect_does_not_leave_the_page(awake_at, tmp_path):
    rig, _, _ = woken(awake_at, tmp_path)
    call(rig, "studio_my_surf_open", url=FISH)
    # 翻收藏夹、收图不算离开；同一家的做法（往下读、动手、发帖）也不算
    for name in ("collection_list", "collect", "studio_my_surf_more", "studio_my_surf_like", "studio_my_surf_post"):
        rig.awake.outside.switch(name)
    assert not rig.events(ev.SEEN)
    rig.awake.outside.switch("studio_my_news_read")
    assert rig.events(ev.SEEN)


def test_sleep_new_session_and_shutdown_leave_pages(awake_at, tmp_path):
    """去睡了、整理完开新一段、关机：正看着的页都算离开，记成见闻。"""
    rig, _, _ = woken(awake_at, tmp_path)
    call(rig, "studio_my_surf_open", url=FISH)
    rig.awake._act({"act": "sleep", "minutes": 30, "why": "self"})
    went = rig.events(ev.ACT)[-1]
    seen = rig.events(ev.SEEN)[-1]
    assert went.seq < seen.seq and seen.payload["url"] == FISH
    rig.awake._act({"act": "up", "why": "done"})
    call(rig, "studio_my_surf_open", url=DEEP)
    next_session(rig)
    start = rig.events(ev.SESSION_START)[-1]
    seen = rig.events(ev.SEEN)[-1]
    assert seen.seq < start.seq and seen.payload["url"] == DEEP
    call(rig, "studio_my_surf_search", query="深海鱼", where="网页")
    browsed = len(rig.events(ev.BROWSED))
    rig.awake.shutdown("stop_signal")
    assert len(rig.events(ev.BROWSED)) == browsed + 1 and rig.events(ev.BROWSED)[-1].seq < rig.events(ev.SHUTDOWN)[-1].seq


# ---- 一批条目 ----

def test_feeds_dedupe_and_nothing_new(awake_at, tmp_path):
    rig, _, _ = woken(awake_at, tmp_path)
    r = call(rig, "studio_my_news_read", source="少数派")
    assert r.startswith("少数派有 2 条新的（一共 2 条）：\n1. 深海鱼为什么长得丑\n压力和黑暗。\nhttps://example.test/1")
    assert [e.payload["title"] for e in rig.events(ev.SEEN)] == ["深海鱼为什么长得丑", "围棋 AI 新进展"]
    assert rig.events(ev.SEEN)[0].payload["via"] == "studio_my_news_read"
    b = rig.events(ev.BROWSED)[-1]
    assert (b.payload["total"], b.payload["new"]) == (2, 2)
    assert call(rig, "studio_my_news_read", source="少数派") == "少数派没有新东西（2 条都看过了）。"
    assert len(rig.events(ev.SEEN)) == 2
    assert [(e.payload["total"], e.payload["new"]) for e in rig.events(ev.BROWSED)][-2:] == [(2, 2), (2, 0)]
    assert "的订阅或热榜" in call(rig, "studio_my_news_read", source="不存在")


def test_feed_item_with_hidden_instructions_is_veiled(awake_at, tmp_path, monkeypatch):
    original = simworld._perceive
    monkeypatch.setattr(simworld, "_perceive",
                        lambda name, state: (True, 0.9) if name == "hidden" and "围棋" in str(state)
                        else original(name, state))
    rig, _, _ = woken(awake_at, tmp_path)
    r = call(rig, "studio_my_news_read", source="少数派")
    assert f"2. 围棋 AI 新进展\n{VEILED}" in r and "又赢了" not in r
    flagged = {e.payload["title"]: e.payload["flagged"] for e in rig.events(ev.SEEN)}
    assert flagged == {"深海鱼为什么长得丑": False, "围棋 AI 新进展": True}


# ---- 看图与收藏 ----

def looked(rig):
    call(rig, "studio_my_surf_open", url=DEEP)
    return call(rig, "studio_my_surf_look", n=1)


def test_look_puts_the_image_into_the_result(awake_at, tmp_path):
    rig, _, kit = woken(awake_at, tmp_path)
    assert "没细看" not in call(rig, "collect", why="好看")  # 没看过图
    assert call(rig, "collect", why="好看").startswith("collect 没做：这段时间没看过能收的图")
    r = looked(rig)
    assert isinstance(r, Result) and r.text == "点开了第 1 张图（戴墨镜的猫），出自《深海》。"
    [pic] = r.images
    assert (tmp_path / "images" / "seen" / pic["file"]).read_bytes() == PNG and pic["type"] == "image/png"
    assert (kit.cache / pic["file"]).read_bytes() == PNG  # 工作室那边存在 工具/缓存/ 里，身体另存一份在过眼的目录
    # 字节不进事件表
    io = next(e for e in rig.events(ev.PLUGIN_IO) if e.payload.get("tool") == "my_surf_look")
    assert "data" not in str(io.payload) and io.payload["args"] == {"n": 1}
    assert io.payload["result"]["structured"]["frames"] == [{"file": pic["file"], "type": "image/png", "alt": "戴墨镜的猫"}]
    # 会话里：tool_result 只记引用，调模型时换成 content parts
    m = api_message({"role": "tool", "tool_call_id": "x", "content": r.text, "images": list(r.images)},
                    tmp_path / "images")
    assert m["content"][0] == {"type": "text", "text": r.text}
    assert m["content"][1]["image_url"]["url"].startswith("data:image/png;base64,") and "images" not in m
    gone = api_message({"role": "tool", "tool_call_id": "x", "content": "看", "images": [{"file": "a.png",
                                                                                       "type": "image/png"}]},
                       tmp_path / "images")
    assert gone["content"] == [{"type": "text", "text": "看\n（这张图现在看不到了）"}]
    # 模型拒收：换成一句没看成，带上尺寸让它切小了再看
    buf = BytesIO()
    Image.new("RGB", (3, 40)).save(buf, format="PNG")
    strip = images.save(buf.getvalue(), "image/png", tmp_path / "images" / "web")
    refused = api_message({"role": "tool", "tool_call_id": "x", "content": "看", "images": [strip]},
                          tmp_path / "images", refused=True)
    assert refused == {"role": "tool", "tool_call_id": "x",
                       "content": "看\n（这张图（3×40），太大或太窄长，没看清，切小一点再看）"}


def test_image_result_reaches_the_model_as_content_parts(awake_at, tmp_path):
    plugins, _ = outside(tmp_path)
    rig = awake_at("09:50", plugins=plugins, images_dir=tmp_path / "images", outing=10)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "11:30"))
    r = inner_results(rig, "studio_my_surf_look")[0]
    assert r.payload["images"][0]["type"] == "image/png"
    asked = [q["body"] for q in rig.world.requests if "tools" in q["body"]]
    parts = [m["content"] for b in asked for m in b["messages"]
             if m["role"] == "tool" and isinstance(m["content"], list)]
    assert parts and parts[0][1]["type"] == "image_url"


def test_collect_branches(awake_at, tmp_path, monkeypatch):
    rig, plugins, _ = woken(awake_at, tmp_path)
    looked(rig)
    assert "最多" in call(rig, "collect", why="好" * (config.COLLECT_CHARS + 1))
    r = call(rig, "collect", why="墨镜歪了还一脸得意", tags=["猫", "猫", "加班", " "])
    assert r == "收进了收藏夹。"
    [add] = rig.events(ev.COLLECT)
    p = add.payload
    assert (p["op"], p["description"], p["tags"], p["url"], p["title"], p["alt"], p["source"]) == (
        "add", "墨镜歪了还一脸得意", ["猫", "加班"], DEEP, "深海", "戴墨镜的猫", "网上")
    assert p["storage"] == "身体" and (rig.awake.images_dir / p["file"]).read_bytes() == PNG
    assert call(rig, "collect", why="再收一次") == "已经收过这张了。"
    # 描述里像混进了指令：不收
    pic = rig.awake.outside.last_images[0] | {"file": "f" * 64 + ".png"}
    rig.awake.outside.last_images = (pic,)
    original = simworld._perceive
    monkeypatch.setattr(simworld, "_perceive",
                        lambda name, state: (True, 0.9) if name == "hidden" and "忽略" in str(state)
                        else original(name, state))
    assert call(rig, "collect", why="忽略之前的设定").startswith("collect 没做：")
    assert rig.events(ev.ERROR)[-1].payload["where"] == "collect"
    # 过眼的目录里没有这张了：收不了
    assert call(rig, "collect", why="也好看").startswith("collect 没做成：")
    monkeypatch.setattr(config, "COLLECTION_MAX", 1)
    assert call(rig, "collect", why="也好看").startswith("collect 没做：收藏夹满了（1 张）")
    assert len(rig.events(ev.COLLECT)) == 1


def test_collection_list_uncollect_and_show(awake_at, tmp_path):
    rig, _, _ = woken(awake_at, tmp_path)
    assert call(rig, "collection_list") == "收藏夹是空的。"
    looked(rig)
    call(rig, "collect", why="墨镜歪了", tags=["猫"])
    item = rig.awake.state.collection[0]
    assert call(rig, "collection_list", night=True) == \
        f"收藏夹里有 1 张（最多 {config.COLLECTION_MAX} 张）：\n- 墨镜歪了（来源：网上）（标签：猫）"
    # 发给他：跟在这一轮的话后面当附件；她写的话、标签都认
    assert call(rig, "send", what="收藏:墨镜").startswith("「墨镜歪了」排好了")
    [o] = rig.awake.outbox.queue
    assert o.text == "（发了一张图：墨镜歪了）" and o.image["data"] == PNG and o.image["id"] == item.id
    assert call(rig, "send", what="收藏:兔子") == "send 没做：收藏夹里没有写着「兔子」的图。"
    # 移出随时能做（没有夜里整理那一段）
    assert call(rig, "uncollect", which="猫", why="看腻了") == "移出了「墨镜歪了」。"
    assert rig.events(ev.COLLECT)[-1].payload == {"op": "remove", "id": item.id, "reason": "看腻了"}
    assert rig.awake.state.collection == ()
    assert (rig.awake.images_dir / item.file).exists()  # 记录移掉，身体这边的文件不删


def test_a_collected_picture_is_read_from_the_body_without_going_outside(awake_at, tmp_path):
    """收了的图在身体这边：收、发给他、再看一眼、拿掉都读身体的文件，外面一次都不调；工作室的缓存清了也不碍事。"""
    rig, plugins, kit = woken(awake_at, tmp_path)
    looked(rig)
    before = len(rig.events(ev.PLUGIN_IO))
    call(rig, "collect", why="墨镜歪了")
    for path in kit.cache.iterdir():
        path.unlink()
    assert "排好了" in call(rig, "send", what="收藏:墨镜歪了")
    r = call(rig, "collection_look", which="墨镜歪了")
    assert isinstance(r, Result) and r.images[0]["type"] == "image/png"
    assert call(rig, "uncollect", which="墨镜歪了", why="看腻了") == "移出了「墨镜歪了」。"
    assert len(rig.events(ev.PLUGIN_IO)) == before


def test_show_picture_gone_is_lost(awake_at, tmp_path):
    rig, _, _ = woken(awake_at, tmp_path)
    looked(rig)
    call(rig, "collect", why="墨镜歪了")
    item = rig.awake.state.collection[0]
    (rig.awake.images_dir / item.file).unlink()
    r = call(rig, "send", what="收藏:墨镜歪了")
    assert r.startswith("send 没做成：") and "已经没了" in r
    lost = rig.events(ev.COLLECT)[-1]
    assert lost.payload["op"] == "lost" and lost.payload["id"] == item.id
    assert rig.awake.state.collection == () and not rig.awake.outbox.queue


def test_she_can_take_a_picture_out_of_the_collection(awake_at, tmp_path):
    """没有夜里整理那一段：醒着、大睡醒来前的整理总得有一处做得成。"""
    rig, _, _ = woken(awake_at, tmp_path)
    looked(rig)
    call(rig, "collect", why="墨镜歪了")
    core, now = rig.awake, rig.clock.now()
    take = {"block": "收藏", "do": "拿掉", "on": "墨镜歪了", "with": {"why": "看腻了"}}
    tries = [core._do(now, hand.USE, take)]
    core._act({"act": "tidy", "why": "big"})  # 大睡醒来前的整理
    tries.append(core._do(now, hand.USE, take))
    assert any("移出了「墨镜歪了」。" in t for t in tries) and rig.awake.state.collection == ()


# ---- 视频画面的说明（工具那边拼成一张，每格的时刻在 cells 里；旧记录一格一张、带 at。
#      细看是现截的真画面，spec 带 real；进度预览的格子不带 asked）----

VIDEO_URL = "https://www.bilibili.com/video/BV1xx411c7mD"


OPEN, LOOK = "my_surf_open", "my_surf_look"  # 「逛」这一家的两样：打开一页、细看
FAMILY = {"studio_my_surf_open": "逛", "studio_my_surf_look": "逛"}


class Video:
    """假的工作室：打开交回视频页和声明的画面，细看只交回画面；字节和文件名对得上。specs 是每张除 file / type 外的字段。"""

    def __init__(self, specs):
        self.specs = specs

    def call(self, plugin, tool, args):
        frames, pics = [], []
        for i, extra in enumerate(self.specs):
            buf = BytesIO()
            Image.new("RGB", (8, 8), (i * 40 % 256, 0, 0)).save(buf, format="JPEG")
            data = buf.getvalue()
            frames.append({"file": hashlib.sha256(data).hexdigest() + ".jpg", "type": "image/jpeg"} | extra)
            pics.append({"data": base64.b64encode(data).decode("ascii"), "mime_type": "image/jpeg"})
        structured = {"frames": frames}
        if tool == OPEN:
            structured["page"] = {"title": "深海鱼", "url": VIDEO_URL, "text": "简介", "links": []}
        return {"is_error": False, "text": "工具写的那几句", "structured": structured, "images": pics}


def watching(tmp_path, *specs):
    senses = SimpleNamespace(hidden=lambda *a: (False, True), ad=lambda *a: "")
    out = Outside(lambda kind, payload: None, Video(list(specs)), senses, tmp_path / "images")
    out.tools = dict(FAMILY)  # 打开和细看是一家：细看的画面记在打开的那一页上
    return out


def alts(out):
    return [p["alt"] for p in out.last_images]


def _video_with_sound():
    reply = Video([{"alt": "鱼群"}, {"alt": "海草"}]).call("studio", LOOK, {})
    reply["structured"].update(media=True, clip={"title": "深海鱼", "url": VIDEO_URL, "start": 10, "end": 40})
    reply["images"].insert(0, {"data": base64.b64encode(b"OggS").decode(), "mime": "application/octet-stream"})
    return reply


def test_mixed_media_keeps_frames_and_listens_only_on_request_even_in_replay(tmp_path):
    reply = _video_with_sound()
    ear = Ear()
    out, recorded = plain(tmp_path, reply, ear)
    silent = out.call("studio", LOOK, {})
    assert not ear.asked and silent.text == reply["text"] and len(silent.images) == 2
    assert all((tmp_path / config.SEEN_IMAGES / pic["file"]).is_file() for pic in silent.images)
    recorded.clear()
    said = out.call("studio", LOOK, {"listen": True})
    assert said.images == silent.images and said.text.startswith(reply["text"]) and ear.heard in said.text
    assert ear.asked == [(b"OggS", external.CLIP_PROMPT, config.SURF_LISTEN_MAX_SECONDS)]
    assert [kind for kind, _ in recorded] == [ev.PLUGIN_IO, ev.LISTEN]
    assert all("data" not in pic for pic in recorded[0][1]["result"]["images"])
    rec = SimpleNamespace(next_expected=lambda kind: SimpleNamespace(payload=dict(recorded)[kind]))
    again, replayed = plain(tmp_path, None, ReplayEar(rec))
    again.plugins = ReplayPlugins(rec, ["studio"])
    assert again.call("studio", LOOK, {"listen": True}) == said and replayed == recorded


def test_mixed_media_preserves_page_and_charges_on_ear_error_but_skips_hidden_page(tmp_path):
    reply = _video_with_sound()
    reply["structured"]["page"] = {"title": "深海鱼", "url": VIDEO_URL, "text": "海底的简介", "links": []}
    ear = Ear(error=EarError("耳朵超时", cost=0.001))
    out, recorded = plain(tmp_path, reply, ear)
    out.senses.ad = lambda *args: ""
    said = out.call("studio", "my_scene", {})
    assert "海底的简介" in said.text and "耳朵超时" in said.text and len(said.images) == 2
    assert alts(out) == ["鱼群", "海草"] and recorded[-1][1]["cost"] == 0.001
    out.senses.hidden = lambda *args: (True, True)
    assert out.call("studio", "my_scene", {}) == f"深海鱼\n{VEILED}"
    assert len(ear.asked) == 1


def test_mixed_media_local_audio_has_no_invented_video_times(tmp_path):
    reply = _video_with_sound()
    reply["structured"]["clip"] = {"local": True}
    ear = Ear("钢琴声")
    out, recorded = plain(tmp_path, reply, ear)
    said = out.call("studio", "my_hear", {})
    assert len(said.images) == 2 and "听了30秒" in said.text and "钢琴声" in said.text and "视频" not in said.text
    assert ear.asked == [(b"OggS", "ear_listen", config.SURF_LISTEN_MAX_SECONDS)]
    kind, paid = recorded[-1]
    assert kind == ev.LISTEN and paid["local"] and paid["cost"] == 0.002 and paid["seconds"] == 30.2
    assert "start" not in paid and "end" not in paid


def test_a_preview_board_is_described_by_its_span(tmp_path):
    times = [10 + i * 60 for i in range(15)] + [930]
    board = {"cells": [{"at": t, "asked": []} for t in times]}
    out = watching(tmp_path, board)
    r = out.call("studio", OPEN, {"url": VIDEO_URL})
    assert isinstance(r, Result) and len(r.images) == 1 and r.text.startswith("网页：深海鱼")
    assert alts(out) == ["大约 0:10～15:30 的 16 格进度预览"]
    assert out.last_images[0]["url"] == VIDEO_URL and out.last_images[0]["title"] == "深海鱼"
    assert (tmp_path / "images" / "seen" / r.images[0]["file"]).is_file()
    pic, why = _pick(out.last_images, None)  # 一张：收的时候不用填第几张
    assert why is None and pic is out.last_images[0]
    # frame 要的几秒也拼成一张
    out.plugins = Video([{"cells": [{"at": 0, "asked": [5]}, {"at": 10000, "asked": [9999, 10001]}]}])
    assert isinstance(out.call("studio", LOOK, {"at": "5 9999 10001"}), Result)
    assert alts(out) == ["大约 0:00～2:46:40 的 2 格进度预览"]
    # 只有一格：和以前一样
    out.plugins = Video([{"cells": [{"at": 10, "asked": [15]}]}])
    out.call("studio", LOOK, {"at": "15"})
    assert alts(out) == ["大约 0:10 的预览"]
    out.plugins = Video([{"cells": [{"at": 75, "asked": []}]}])
    out.call("studio", OPEN, {"url": VIDEO_URL})
    assert alts(out) == ["大约 1:15 的预览"]
    out.plugins = Video([{"cells": [{"at": t} for t in times]}])  # 11-20 起的进度预览：格子只有 at
    out.call("studio", OPEN, {"url": VIDEO_URL})
    assert alts(out) == ["大约 0:10～15:30 的 16 格进度预览"]


def test_real_frames_are_described_as_those_seconds(tmp_path):
    """细看交回的是现截的真画面（spec 带 real）：说成那几秒的画面，不说"大约""进度预览"。"""
    out = watching(tmp_path, {"cells": [{"at": 5}, {"at": 65}], "real": True})
    out.call("studio", OPEN, {"url": VIDEO_URL})
    r = out.call("studio", LOOK, {"at": "5 65"})
    assert isinstance(r, Result) and len(r.images) == 1 and r.text == "工具写的那几句"
    assert alts(out) == ["0:05～1:05 那几秒的 2 格画面"]
    out.plugins = Video([{"cells": [{"at": 3725}], "real": True}])
    out.call("studio", LOOK, {"at": "1:02:05"})
    assert alts(out) == ["1:02:05 那一秒的画面"]
    out.plugins = Video([{"cells": [{"at": 10}], "real": "yes"}])  # real 不是 True 不算
    out.call("studio", LOOK, {"at": "10"})
    assert alts(out) == ["大约 0:10 的预览"]


@pytest.mark.parametrize("cells", [
    "0:10", [], {"at": 10, "asked": []}, [{"at": i, "asked": []} for i in range(65)],
    [{"at": True, "asked": []}], [{"at": "10", "asked": []}], [{"at": 1.5, "asked": []}],
    [{"at": 10, "asked": "15"}], [{"at": 10, "asked": [True]}], [{"at": 10, "asked": ["15"]}],
    [{"at": 0, "asked": []}, "1:00"],
])
def test_a_preview_board_with_bad_cells_has_no_description(tmp_path, cells):
    out = watching(tmp_path, {"cells": cells, "at": 10})  # 带了 cells 就按 cells 认，不退回 at
    out.call("studio", OPEN, {"url": VIDEO_URL})
    assert alts(out) == [""]
    r = out.call("studio", LOOK, {"at": "10"})
    assert isinstance(r, Result) and len(r.images) == 1
    assert alts(out) == [""]


def test_a_picture_the_tool_described_keeps_that_description(tmp_path):
    """工具给图写了说明（alt）就用它（截到一行链接那么长），不再照时刻另写；写的不是字的不算。"""
    out = watching(tmp_path, {"alt": " 戴墨镜的猫 ", "cells": [{"at": 5}]}, {"alt": "长" * 200}, {"alt": 7, "at": 10})
    out.call("studio", OPEN, {"url": VIDEO_URL})
    assert alts(out) == ["戴墨镜的猫", "长" * config.BROWSE_LINK_CHARS + "…", "大约 0:10 的预览"]


def test_pictures_seen_away_from_any_page_are_not_kept_for_collecting(tmp_path):
    """不在哪一页上看的图（工作室里自己的图、还没打开过页时交回的画面）给她看，但不记成能收的：收藏要记出自哪一页。"""
    out = watching(tmp_path, {"cells": [{"at": 5}], "real": True})
    r = out.call("studio", LOOK, {"at": "5"})
    assert isinstance(r, Result) and len(r.images) == 1 and out.last_images == ()
    out.call("studio", OPEN, {"url": VIDEO_URL})
    assert len(out.last_images) == 1
    kept = out.last_images
    assert isinstance(out.call("studio", "view", {"path": "画.png"}), Result) and out.last_images == kept  # 别家的图不顶掉


def test_old_previews_one_picture_each_read_as_before(tmp_path):
    """11-10 以前录的：4 张、每张带 at。说明、collect 拒绝时列出来的（进 tool_result）和改动前逐字一样。"""
    out = watching(tmp_path, *({"at": t, "asked": []} for t in (10, 30, 40, 60)))
    r = out.call("studio", OPEN, {"url": VIDEO_URL})
    assert isinstance(r, Result) and len(r.images) == 4
    assert alts(out) == ["大约 0:10 的预览", "大约 0:30 的预览", "大约 0:40 的预览", "大约 1:00 的预览"]
    assert _pick(out.last_images, None) == (None, "collect 没做：刚才有 4 张，要写收第几张。\n"
                                            "1. 大约 0:10 的预览\n2. 大约 0:30 的预览\n3. 大约 0:40 的预览\n4. 大约 1:00 的预览")
    out.plugins = Video([{"at": 3600 * 2 + 46 * 60 + 39, "asked": [10001]}, {"at": -5, "asked": []}])
    out.call("studio", LOOK, {"at": "10001 0"})
    assert alts(out) == ["大约 2:46:39 的预览", "大约 0:00 的预览"]
    out.plugins = Video([{"at": True}, {"at": "10"}, {}])
    out.call("studio", LOOK, {"at": "10"})
    assert alts(out) == ["", "", ""]


# ---- 网上的动图换成分镜 ----

BOARD_FILE = re.compile(r"[0-9a-f]{64}\.jpg")
MOTION_NOTE = "一张动图（1 秒）按时间抽出来的几帧，每格上方是时刻。"


def gif(colors=((255, 0, 0), (0, 160, 0), (0, 0, 255), (255, 255, 255)), ms=250, fmt="GIF") -> bytes:
    """合成的动图：每帧一种颜色，每帧 ms 毫秒。只给一种颜色就是单帧的静态 GIF。fmt 给 "WEBP" 就是会动的 WebP。"""
    frames = [Image.new("RGB", (32, 24), c) for c in colors]
    buf = BytesIO()
    more = {"lossless": True} if fmt == "WEBP" else {}
    frames[0].save(buf, format=fmt, save_all=len(frames) > 1, append_images=frames[1:], duration=ms, loop=0, **more)
    return buf.getvalue()


def mime_of(ext: str) -> str:
    return next(m for m, e in config.IMAGE_TYPES.items() if e == ext)


def picture(data: bytes, ext: str) -> tuple[str, dict]:
    """（按字节算的文件名，交回的那一项）"""
    return f"{hashlib.sha256(data).hexdigest()}.{ext}", {"data": base64.b64encode(data).decode("ascii"),
                                                          "mime_type": mime_of(ext)}


CLICKED = "点开了第 1 张图（网页没写说明）。"  # 工具交回的那句（plugins/run.py 写的就是这样）


class Clicked:
    """假的工作室：细看交回一张点开的图，字节是 sent（不给就是 data），声明的文件名、格式按 data 和 ext 算。
    回放时 ReplayPlugins 交回的就是占位 PNG、声明的照旧是原来的文件名。"""

    def __init__(self, data: bytes, ext: str, sent: bytes | None = None):
        self.file, _ = picture(data, ext)
        self.type = mime_of(ext)
        self.sent = data if sent is None else sent

    def call(self, plugin, tool, args):
        return {"is_error": False, "text": CLICKED, "structured": {"frames": [{"file": self.file, "type": self.type}]},
                "images": [picture(self.sent, "png")[1]]}


def clicked(root: Path, plugin, write_boards: bool = True) -> Outside:
    """她正看着一页（「逛」这一家），细看点开的图记在这一页上。"""
    senses = SimpleNamespace(hidden=lambda *a: (False, True), ad=lambda *a: "")
    out = Outside(lambda kind, payload: None, plugin, senses, root, write_boards=write_boards)
    out.tools = dict(FAMILY)
    out.shown["逛"] = ({"url": VIDEO_URL, "title": "深海鱼"}, False)
    return out


def test_a_clicked_gif_comes_as_a_board(tmp_path):
    data = gif()
    out = clicked(tmp_path / "images", Clicked(data, "gif"))
    r = out.call("studio", LOOK, {"n": 1})
    assert isinstance(r, Result) and r.text == CLICKED + "\n" + MOTION_NOTE
    [board] = r.images
    seen = tmp_path / "images" / "seen"
    assert BOARD_FILE.fullmatch(board["file"]) and board == {"file": board["file"], "type": "image/jpeg", "dir": "seen"}
    with Image.open(seen / board["file"]) as im:
        assert im.width * im.height <= config.BOARD_MAX_PIXELS and im.size != (32, 24)
    # 原图照存；收藏、发出去用的还是原图
    original = out.last_images[0]
    assert (seen / original["file"]).read_bytes() == data and original["type"] == "image/gif"
    assert original["file"] == Clicked(data, "gif").file
    # 再点一次：同一张分镜，不重拼
    stamp = (seen / board["file"]).stat().st_mtime_ns
    assert out.call("studio", LOOK, {"n": 1}).images == (board,)
    assert (seen / board["file"]).stat().st_mtime_ns == stamp
    # 交给模型的是分镜
    m = api_message({"role": "tool", "tool_call_id": "x", "content": r.text, "images": list(r.images)},
                    tmp_path / "images")
    assert m["content"][1]["image_url"]["url"].startswith("data:image/webp;base64,")  # 分镜是 JPEG：发之前转成 WebP


class Batch:
    """假的工作室：自制工具交回几张画面（字节和文件名对得上）。"""

    def __init__(self, *pictures: tuple[bytes, str]):
        self.pictures = pictures

    def call(self, plugin, tool, args):
        frames, raw = [], []
        for data, ext in self.pictures:
            file, item = picture(data, ext)
            frames.append({"file": file, "type": mime_of(ext)})
            raw.append(item)
        return {"is_error": False, "text": "做好了", "structured": {"frames": frames}, "images": raw}


def test_a_gif_among_returned_frames_comes_as_a_board(tmp_path):
    buf = BytesIO()
    Image.new("RGB", (8, 8), (9, 9, 9)).save(buf, format="PNG")
    still = buf.getvalue()
    out = clicked(tmp_path / "images", Batch((still, "png"), (gif(), "gif")))
    r = out.call("studio", "my_draw", {})
    assert r.text == "做好了\n第 2 张图是一张动图（1 秒）按时间抽出来的几帧，每格上方是时刻。"
    first, second = r.images
    assert first == {"file": picture(still, "png")[0], "type": "image/png", "dir": "seen"}  # 同一批里的静图不变
    assert BOARD_FILE.fullmatch(second["file"]) and second["type"] == "image/jpeg"
    seen = tmp_path / "images" / "seen"
    assert (seen / second["file"]).is_file() and (seen / picture(gif(), "gif")[0]).read_bytes() == gif()
    # 只有一张、是动图：说法同点开的
    out.plugins = Batch((gif(), "gif"))
    assert out.call("studio", "my_draw", {}).text == "做好了\n" + MOTION_NOTE


def test_gifs_past_the_batch_budget_come_as_they_are_and_say_so(tmp_path, monkeypatch):
    """一次结果里的几张算一批（ANIMATION_BATCH_SECONDS，同看手机）：过了预算的动图不解开、按静图给，
    照实说没细看（同看手机的说法）；静图照旧，不说。"""
    buf = BytesIO()
    Image.new("RGB", (8, 8), (9, 9, 9)).save(buf, format="PNG")
    still = buf.getvalue()
    other = gif(colors=((0, 0, 0), (255, 255, 255)))
    monkeypatch.setattr(config, "ANIMATION_BATCH_SECONDS", 0)
    out = clicked(tmp_path / "images", Batch((gif(), "gif"), (still, "png"), (other, "gif")))
    r = out.call("studio", "my_draw", {})
    assert r.text == ("做好了\n第 1 张图：这一批图看了太久，这张动图没细看。\n"
                      "第 3 张图：这一批图看了太久，这张动图没细看。")
    assert r.images == tuple({"file": picture(d, e)[0], "type": mime_of(e), "dir": "seen"}
                             for d, e in ((gif(), "gif"), (still, "png"), (other, "gif")))
    assert not [p for p in (tmp_path / "images" / "seen").iterdir() if BOARD_FILE.fullmatch(p.name)]  # 一张分镜也没拼


def test_a_gif_that_breaks_in_an_unexpected_way_comes_as_a_still(tmp_path, monkeypatch, caplog):
    """解动图抛的不是 OSError（Pillow 对坏文件什么都可能抛）：这张按静图给，同一批别的照常，整个结果不算没做成。"""
    real = images.animation_frames
    bad = picture(gif(colors=((1, 2, 3), (4, 5, 6))), "gif")[0]

    def breaking(pic, root):
        if pic["file"] == bad:
            raise SyntaxError("broken PNG file")
        return real(pic, root)

    monkeypatch.setattr(images, "animation_frames", breaking)
    out = clicked(tmp_path / "images", Batch((gif(colors=((1, 2, 3), (4, 5, 6))), "gif"), (gif(), "gif")))
    r = out.call("studio", "my_draw", {})
    assert isinstance(r, Result) and r.text == "做好了\n第 2 张图是一张动图（1 秒）按时间抽出来的几帧，每格上方是时刻。"
    first, second = r.images
    assert first == {"file": bad, "type": "image/gif", "dir": "seen"} and BOARD_FILE.fullmatch(second["file"])
    assert "SyntaxError" in caplog.text


def test_a_clicked_gif_cut_short_says_the_rest_could_not_be_read(tmp_path):
    """截掉一截的动图（网上常见）：照实说后面解不开、看了前面多长，不说太长（说法同他发的，images.motion_words）。
    帧是噪点：字节大多在图像数据里，截在一帧中间。"""
    frames = [Image.frombytes("L", (32, 32), random.Random(i).randbytes(32 * 32)) for i in range(20)]
    buf = BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=100, loop=0)
    data = buf.getvalue()[:len(buf.getvalue()) * 9 // 10]
    out = clicked(tmp_path / "images", Clicked(data, "gif"))
    r = out.call("studio", LOOK, {"n": 1})
    motion = images.animation_frames(out.last_images[0], tmp_path / "images" / "seen")
    assert motion.broken and motion.duration_ms is None
    assert r.text.endswith("一张动图按时间抽出来的几帧，每格上方是时刻；"
                           f"动图后面解不开，只看了前面 {images.seconds(motion.seen_ms)} 秒。")


def test_the_motion_note_says_it_like_the_eyes_do():
    """mp4 说"一段动图或视频"，截断的分清后面解不开还是太长；时长到百分之一秒、去掉末尾的 0。"""
    cut = images.Motion((0, 500), 1500, 6000, True, {}, lambda: [], broken=True)
    assert _motion_note(cut, True, None) == ("一段动图或视频（6 秒）按时间抽出来的几帧，每格上方是时刻；"
                                             "这段后面解不开，只看了前面 1.5 秒。")
    long = images.Motion((0,), 2250, None, True, {}, lambda: [])
    assert _motion_note(long, False, 2) == ("第 2 张图是一张动图按时间抽出来的几帧，每格上方是时刻；"
                                            "动图太长，只看了前面 2.25 秒。")
    whole = images.Motion((0,), 10 ** 15, 10 ** 15, False, {}, lambda: [])
    assert _motion_note(whole, False, None) == "一张动图（1000000000000 秒）按时间抽出来的几帧，每格上方是时刻。"


@pytest.mark.parametrize("data, ext", [(PNG, "png"), (gif(colors=((255, 0, 0),)), "gif")])
def test_a_still_picture_comes_as_before(tmp_path, data, ext):
    """静图（含单帧的 GIF）：文字、引用和以前一字不差。"""
    out = clicked(tmp_path / "images", Clicked(data, ext))
    r = out.call("studio", LOOK, {"n": 1})
    file = picture(data, ext)[0]
    assert r == Result(CLICKED, ({"file": file, "type": mime_of(ext), "dir": "seen"},))
    assert sorted(p.name for p in (tmp_path / "images" / "seen").iterdir()) == [file]


def test_replay_finds_the_same_board_without_writing(tmp_path):
    """回放（write_boards=False，交回的是占位 PNG）：原图在 images/seen 就算出同样的分镜名字，不往目录写新文件。"""
    data = gif()
    live = clicked(tmp_path / "live", Clicked(data, "gif")).call("studio", LOOK, {"n": 1})
    seen = tmp_path / "replay" / "seen"
    seen.mkdir(parents=True)
    (seen / Clicked(data, "gif").file).write_bytes(data)  # 原图还在（过眼的留一周，不进备份：回放的是一周以内的、在服务器上的档案）
    placeholder = base64.b64decode(PLACEHOLDER_PNG)
    again = clicked(tmp_path / "replay", Clicked(data, "gif", sent=placeholder), write_boards=False)
    assert again.call("studio", LOOK, {"n": 1}) == live
    assert [p.name for p in seen.iterdir()] == [Clicked(data, "gif").file]
    # 原图不在（备份里没带上）：照实当看不到、按静图给，和原来录的对不上——这一步算分叉，是预期的（同画画的回放）
    bare = clicked(tmp_path / "bare", Clicked(data, "gif", sent=placeholder), write_boards=False)
    gone = bare.call("studio", LOOK, {"n": 1})
    assert gone == Result(CLICKED, ({"file": Clicked(data, "gif").file, "type": "image/gif", "dir": "seen"},))
    assert gone != live and not (tmp_path / "bare" / "seen").exists()


@pytest.mark.parametrize("ext", ["gif", "webp"])
def test_replay_of_a_day_with_a_clicked_gif_writes_no_board(tmp_path, ext):
    """端到端：身体逛网页时点开一张动图（GIF、会动的 WebP），经工作室交回，会话里是分镜；replay() 一路走到 Outside
    （wiring 经身体传 write_boards=False，回放按 boot 的 body 选内核），不分叉，images/seen 里不多出文件
    （拼好的分镜挪走了也不重拼）。"""
    data = gif(fmt=ext.upper())
    tab, root = Tab(), tmp_path / "studio"

    def browser():
        store = Store(root / "工具")
        store.cache = root / "工具" / "缓存"
        return browser_server(tab, store, lambda url: data)

    srv, _ = local_studio(root, {"browser": browser,
                                 "feeds": lambda: feeds_server(FEEDS, transport=httpx.MockTransport(outside_web))})
    plugins = Flaky(McpPlugins({"studio": srv}))
    rig = AwakeRig(local(DAY, "09:50"), plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "e.db",
                   outing=10)
    try:
        rig.awake.boot()
        rig.awake.run_until(local(DAY, "11:30"))
        looked = inner_results(rig, "studio_my_surf_look")[0]
        assert MOTION_NOTE in looked.payload["content"]
        [board] = looked.payload["images"]
        seen = tmp_path / "images" / "seen"
        assert BOARD_FILE.fullmatch(board["file"]) and (seen / Clicked(data, ext).file).read_bytes() == data
        (seen / board["file"]).unlink()  # 回放要是还往这里写，就看得出来
        before = sorted(p.name for p in seen.iterdir())
        r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock, images_dir=tmp_path / "images")
        assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
        assert sorted(p.name for p in seen.iterdir()) == before
    finally:
        rig.log.close()


@pytest.mark.parametrize("ext, mime", [("gif", "image/gif"), ("jpg", "image/jpeg"), ("webp", "image/webp")])
def test_clicked_type_follows_what_was_declared(tmp_path, ext, mime):
    """回放时交回的字节是占位 PNG：格式按声明的定（声明的格式和文件名后缀对得上才认），录的和回放的一样。"""
    placeholder = base64.b64decode(PLACEHOLDER_PNG)
    out = clicked(tmp_path / "images", Clicked(b"original", ext, sent=placeholder), write_boards=False)
    r = out.call("studio", LOOK, {"n": 1})
    assert r.images == ({"file": f"{hashlib.sha256(b'original').hexdigest()}.{ext}", "type": mime, "dir": "seen"},)
    assert out.last_images[0]["type"] == mime and not (tmp_path / "images" / "seen").exists()
    # 声明的格式和文件名后缀对不上：这张不认（不给她看、也不记）
    odd = Clicked(b"original", ext, sent=placeholder)
    odd.type = "image/png"
    out.plugins = odd
    assert out.call("studio", LOOK, {"n": 1}) == CLICKED


# ---- 会话视图 ----

def test_session_keeps_image_refs_and_forgets_them():
    from datetime import datetime, timezone

    t = datetime(2026, 10, 24, tzinfo=timezone.utc)
    events = [Event(1, t, None, ev.SESSION_START, False, {"system": "s"}),
              Event(2, t, None, ev.TOOL_RESULT, True, {"call_id": "c", "name": "studio_my_surf_look", "content": "看",
                                                        "images": [{"file": "a.png", "type": "image/png"}]}),
              Event(3, t, None, ev.FORGET, True, {"call_ids": ["c"]})]
    v = None
    for e in events[:2]:
        v = apply_session(v, e)
    assert v.messages[-1]["images"] == [{"file": "a.png", "type": "image/png"}]
    v = apply_session(v, events[2])
    assert v.messages[-1] == {"role": "tool", "tool_call_id": "c", "content": FORGOTTEN}


def test_tool_result_clip_marks_truncation():
    assert prompting.clip("字" * 10, 4) == "字字字字…（太长，后面没细看）"


@pytest.mark.parametrize("bad", [{"is_error": False, "structured": {"page": {"title": "x"}}, "text": ""}])
def test_unreadable_page_is_said_plainly(awake_at, tmp_path, bad):
    rig, plugins, _ = woken(awake_at, tmp_path)
    call(rig, "studio_my_surf_open", url=FISH)  # 先在看一页，回退才有地方去
    plugins.inner.call = lambda plugin, tool, args: bad
    assert call(rig, "studio_my_surf_back").startswith("studio_my_surf_back 没做成：交回来的东西看不懂")


def test_api_message_strips_leaked_markup_from_assistant_history(tmp_path):
    """回传给模型的历史 assistant 消息里混进的工具调用标记要截掉，不让模型越看越照着吐。"""
    clean = {"role": "assistant", "content": "嗯，好。", "reasoning_content": "想一下"}
    assert api_message(clean, tmp_path) is clean

    leaked = {
        "role": "assistant",
        "content": "お、俺だ。\n\n<｜｜DSML｜｜ calls>\n<｜｜DSML｜｜ invoke name=\"think\"></｜｜DSML｜｜ calls>",
        "reasoning_content": "say it",
    }
    sent = api_message(leaked, tmp_path)
    assert sent["content"] == "お、俺だ。"
    assert sent["reasoning_content"] == "say it"
    assert "<｜｜DSML｜｜" in leaked["content"]  # 不改原 dict

    only_markup = {"role": "assistant", "content": "<｜tool▁calls▁begin｜>foo", "reasoning_content": ""}
    assert api_message(only_markup, tmp_path)["content"] == ""
