"""能力插件（第 5 节）与第一批信息源（第 12 节）。插件走进程内 MCP，网站用假 HTTP，不出网。
插件的工具在会话里怎么用见 tests/test_tools_external.py。"""

import httpx
import pytest

from dfy import config
from dfy.plugins import BadParams, McpPlugins, PluginError, check_args, seen_items
from plugins.common import ToolError
from plugins.feeds.server import HN_ITEM, HN_TOP, _bili_popular, _hacker_news, build_server, load_config


@pytest.mark.parametrize("read", [_hacker_news, _bili_popular])
def test_hotlists_report_invalid_json_as_a_tool_error(read):
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>"))) as http:
        with pytest.raises(ToolError, match="不是 JSON"):
            read(http, 10)

FEED_URL = "https://example.test/feed"
CONFIG = {"rss": {"少数派": {"url": FEED_URL, "about": "数码和效率"}}, "hotlist": {"Hacker News": "hn"}}
RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>深海鱼为什么长得丑</title><link>https://example.test/1</link>
<description>&lt;p&gt;压力、黑暗和&lt;b&gt;省能量&lt;/b&gt;。&lt;/p&gt;</description></item>
<item><title>围棋 AI 新进展</title><link>https://example.test/2</link><description>又赢了。</description></item>
</channel></rss>"""


def web(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url == FEED_URL:
        return httpx.Response(200, text=RSS)
    if url == HN_TOP:
        return httpx.Response(200, json=[1, 2])
    if url == HN_ITEM.format(id=1):
        return httpx.Response(200, json={"title": "Show HN: 一个小玩意", "score": 10, "descendants": 2})
    if url == HN_ITEM.format(id=2):
        return httpx.Response(200, json={"title": "SQLite 十二年", "score": 99, "url": "https://example.test/s"})
    return httpx.Response(503)


def feeds_plugins(handler=web) -> McpPlugins:
    return McpPlugins({"feeds": build_server(CONFIG, transport=httpx.MockTransport(handler))})


# ---- 插件本身 ----

def test_feeds_plugin_declares_and_reads():
    p = feeds_plugins()
    listing = p.list_tools()
    assert listing["feeds"]["ok"]
    tools = {t["name"]: t for t in listing["feeds"]["tools"]}
    assert set(tools) == {"read"}
    dfy = tools["read"]["meta"]["dfy"]
    assert dfy["level"] == "read" and "少数派（数码和效率）" in dfy["describe"]
    assert "少数派" in dfy["params"]["source"] and "数码和效率" not in dfy["params"]["source"]  # 填的是纯名字

    r = p.call("feeds", "read", {"source": "少数派"})
    assert not r["is_error"]
    [first, second] = r["structured"]["items"]
    assert first["summary"] == "压力、黑暗和 省能量 。"  # HTML 去掉了
    r = p.call("feeds", "read", {"source": "Hacker News", "limit": 2})
    assert [i["title"] for i in r["structured"]["items"]] == ["Show HN: 一个小玩意", "SQLite 十二年"]


def test_bilibili_popular_hotlist():
    def bili(request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.bilibili.com":
            return httpx.Response(503)
        return httpx.Response(200, json={"code": 0, "data": {"list": [
            {"title": "做了一碗白米饭", "desc": "-", "tname": "美食", "owner": {"name": "饭桶"}, "bvid": "BV1"},
            {"title": "猫", "desc": "睡觉的猫", "tname": "动物圈", "owner": {"name": "猫主"}, "bvid": "BV2"}]}})

    p = McpPlugins({"feeds": build_server({"hotlist": {"B站热门": "bili"}}, transport=httpx.MockTransport(bili))})
    items = p.call("feeds", "read", {"source": "B站热门", "limit": 2})["structured"]["items"]
    assert [(i["title"], i["summary"], i["url"]) for i in items] == [
        ("做了一碗白米饭", "美食区，饭桶 投的", "https://www.bilibili.com/zh-Hans/video/BV1"),
        ("猫", "动物圈区，猫主 投的。睡觉的猫", "https://www.bilibili.com/zh-Hans/video/BV2")]


def test_feeds_plugin_reports_expected_failures_plainly():
    p = feeds_plugins(lambda r: httpx.Response(503))
    r = p.call("feeds", "read", {"source": "少数派"})
    assert r["is_error"] and "读不到少数派" in r["text"]
    r = p.call("feeds", "read", {"source": "没有的"})
    assert r["is_error"] and "的订阅或热榜" in r["text"]


def test_real_feed_list_names_carry_no_notes():
    """订阅名里不能夹说明：它照着名字填，带括号就对不上（10-25 凌晨连撞三次）。"""
    feeds = load_config()["rss"]
    assert feeds and all(f["url"].startswith("https://") for f in feeds.values())
    assert not [n for n in feeds if "（" in n or "(" in n]


def test_unreachable_plugin_is_reported_not_raised_on_listing():
    p = McpPlugins({"feeds": "http://127.0.0.1:9/mcp"}, timeout=3)
    assert not p.list_tools()["feeds"]["ok"]
    with pytest.raises(PluginError):
        p.call("feeds", "read", {"source": "x"})


# ---- 身体这边的校验 ----

SCHEMA = {"properties": {"feed": {"type": "string"}}, "required": ["feed"]}


def test_args_are_checked_against_schema():
    check_args(SCHEMA, {"feed": "少数派"})
    for bad in ({}, {"feed": 1}, {"feed": "x", "evil": True}):
        with pytest.raises(BadParams):
            check_args(SCHEMA, bad)


def test_seen_items_are_narrowed_and_truncated():
    source, items = seen_items({"source": "少数派", "items": [
        {"title": "a" * 500, "summary": "b" * 900, "url": "u", "extra": "丢掉"}, {"title": ""}, "垃圾"]})
    assert source == "少数派" and len(items) == 1
    assert set(items[0]) == {"title", "summary", "url", "published"}
    assert len(items[0]["title"]) == config.SEEN_TITLE_CHARS + 1
    with pytest.raises(ValueError):
        seen_items({"no": "items"})
