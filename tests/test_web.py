"""网上的搜索和抓取（第 5、9 节）：和订阅走同一套遮挡、见闻、去重、记账。"""

from datetime import timedelta
import threading

import pytest

from dfy import config
from dfy import events as ev
from dfy.replay import Divergence, ReplayWeb
from dfy.simworld import local
from dfy.web import WebError

from .conftest import DAY
from .hands import Hands

RESULTS = [
    {"title": "标题一", "url": "https://a.example/1", "summary": "摘要一",
     "date": "2026-04-23T16:00:00+00:00", "site_name": "站点甲"},
    {"title": "标题二", "url": "https://b.example/2", "summary": "摘要二", "date": None, "site_name": None},
]
PAGE = {"title": "一篇文章", "content": "正文" * 50}


class FakeWeb:
    def __init__(self, results=None, page=None, error=None):
        self.results, self.page, self.error = results or [], page or {}, error
        self.calls: list[tuple] = []

    def search(self, query, count):
        self.calls.append(("search", query, count))
        if self.error:
            raise WebError(self.error)
        return {"results": self.results}

    def fetch(self, url):
        self.calls.append(("fetch", url))
        if self.error:
            raise WebError(self.error)
        return self.page


class FakeSenses:
    """遮挡：answer 是 True 就一律判藏；也可以给一个函数按标题判。"""

    def __init__(self, answer=False, secret=""):
        self.answer = answer
        self.secret = secret
        self.asked: list[tuple] = []
        self.leaked: list[tuple] = []

    def hidden(self, source, title, content):
        self.asked.append((source, title, content))
        hidden = self.answer(title) if callable(self.answer) else self.answer
        return hidden, True

    def leak(self, where, content):
        """泄露关：要搜的话、网址里有 secret 就拦。"""
        self.leaked.append((where, content))
        return bool(self.secret) and self.secret in content, True, ""


def _hands(hidden=False, **web):
    h = Hands(local(DAY, "09:00"))
    h.web, h.senses = FakeWeb(**web), FakeSenses(hidden)
    return h


def _seen(h):
    return [e.payload for e in h.log.all() if e.kind == ev.SEEN]


def _io(h):
    return [e.payload for e in h.log.all() if e.kind == ev.PLUGIN_IO]


def test_search_records_seen_and_charges_once():
    h = _hands(results=RESULTS)
    out = h.call("web_search", query="秋天的树叶")
    assert "标题一" in out and "https://a.example/1" in out and "2026-04-23" in out and "站点甲" in out
    assert h.web.calls == [("search", "秋天的树叶", config.SEARCH_COUNT)]
    seen = _seen(h)
    assert [p["platform"] for p in seen] == ["搜索", "搜索"]
    assert all(p["source"] == "网上" and p["via"] == "web_search" and not p["flagged"] for p in seen)
    [call] = _io(h)
    assert (call["plugin"], call["tool"], call["op"]) == ("deepseek", "search", "call")
    assert call["cost"] == config.SEARCH_PRICE_USD and call["result"]["results"] == RESULTS
    assert h.state.spent_today == pytest.approx(config.SEARCH_PRICE_USD)
    assert [p["new"] for p in (e.payload for e in h.log.all() if e.kind == ev.BROWSED)] == [2]


def test_search_does_not_record_the_same_link_twice():
    h = _hands(results=RESULTS)
    h.call("web_search", query="第一次")
    out = h.call("web_search", query="第二次")
    assert "都看过了" in out
    assert len(_seen(h)) == 2  # 第二次一条新的也没有
    assert h.state.spent_today == pytest.approx(config.SEARCH_PRICE_USD * 2)  # 搜一次收一次钱


def test_flagged_results_only_show_the_title():
    h = _hands(results=RESULTS, hidden=True)
    out = h.call("web_search", query="x")
    assert "标题一" in out and "摘要一" not in out
    assert all(p["flagged"] for p in _seen(h))


def test_fetch_shows_content_when_clean_and_hides_it_when_flagged():
    clean = _hands(page=PAGE)
    out = clean.call("web_fetch", url="https://a.example/post")
    assert out.startswith("网页：一篇文章") and "https://a.example/post" in out and "正文正文" in out
    [seen] = _seen(clean)
    assert seen["platform"] == "a.example" and seen["via"] == "web_fetch" and not seen["flagged"]

    flagged = _hands(page=PAGE, hidden=True)
    out = flagged.call("web_fetch", url="https://a.example/post")
    assert "一篇文章" in out and "正文正文" not in out
    assert _seen(flagged)[0]["flagged"]


@pytest.mark.parametrize("url", ["", "ftp://a.example/x", "https:///nohost", "https://他:pw@a.example/x",
                                 "https://api.deepseek.com：", "https://a.example:8x/x"])
def test_fetch_refuses_bad_urls_without_calling(url):
    h = _hands(page=PAGE)
    out = h.call("web_fetch", url=url)
    assert out.startswith("web_fetch 没做：") and h.web.calls == []


def test_fetch_refuses_a_too_long_url():
    h = _hands(page=PAGE)
    out = h.call("web_fetch", url="https://a.example/" + "a" * config.FETCH_URL_CHARS)
    assert out.startswith("web_fetch 没做：") and h.web.calls == []


def test_search_error_is_recorded_without_charging():
    h = _hands(error="DeepSeek 说 HTTP 429：限流")
    out = h.call("web_search", query="x")
    assert "没做成" in out and "429" in out
    [call] = _io(h)
    assert "error" in call and "cost" not in call
    assert h.state.spent_today == 0


def test_search_without_web_is_told_so():
    h = Hands(local(DAY, "09:00"))
    assert "没接搜索" in h.call("web_search", query="x")


def test_replay_feeds_the_recorded_answer():
    exp = ev.Event(1, local(DAY, "09:00"), None, ev.PLUGIN_IO, True,
                   {"op": "call", "plugin": "deepseek", "tool": "search", "args": {"query": "x", "count": 3},
                    "result": {"results": RESULTS}, "cost": config.SEARCH_PRICE_USD})

    class Rec:
        def __init__(self, expected):
            self.expected = expected

        def next_expected(self, kind):
            assert kind == ev.PLUGIN_IO
            return self.expected

        def _halt(self, why):
            raise why

    assert ReplayWeb(Rec(exp)).search("x", 3) == {"results": RESULTS}
    with pytest.raises(Divergence):
        ReplayWeb(Rec(exp)).fetch("https://a.example/1")


def test_search_result_is_clipped_for_the_session():
    long = [{"title": "长" * 300, "url": "https://a.example/1", "summary": "摘要" * 600,
             "date": None, "site_name": None}]
    h = _hands(results=long)
    out = h.call("web_search", query="x")
    assert len(out) < 5000  # 一条结果照旧不超过进会话的上限附近


def test_days_old_results_are_not_deduped_by_time_but_by_link():
    """同一链接隔了几天再搜到，还是同一条见闻：去重只看链接。"""
    h = _hands(results=RESULTS)
    h.call("web_search", query="x")
    h.clock.wait_until(local(DAY + timedelta(days=3), "09:00"), threading.Event())
    out = h.call("web_search", query="x")
    assert "都看过了" in out


def test_search_is_its_own_block_beside_surfing(awake_at, tmp_path):
    """搜网上、读网页正文是身体自己的两样，单独成「搜」一块；「逛」是工作室里的，搜的是那一家里面。"""
    from .test_tools_external import call, woken
    rig, _, _ = woken(awake_at, tmp_path)
    rig.awake.web = FakeWeb(results=RESULTS, page=PAGE)
    names = {t.name for t in rig.awake.toolbox.tools()}
    assert {"web_search", "web_fetch", "studio_my_surf_search", "studio_my_surf_open"} <= names
    blocks = rig.awake.cards.blocks
    assert {a.do: a.tool for a in blocks["搜"].actions} == {"搜": "web_search", "读网页": "web_fetch"}
    surf = {a.do: a.tool for a in blocks["逛"].actions}
    assert surf["搜"] == "studio_my_surf_search" and surf["打开"] == "studio_my_surf_open"
    assert call(rig, "web_search", query="猫").startswith("搜到 2 条")
    assert rig.awake.web.calls == [("search", "猫", config.SEARCH_COUNT)]
    assert not call(rig, "web_fetch", url="https://a.example/x").startswith("web_fetch 没做")
    assert rig.awake.web.calls[-1] == ("fetch", "https://a.example/x")
    rig.awake.web.error = "超时"
    assert call(rig, "web_search", query="狗").startswith("web_search 没做成：超时")


def test_search_words_and_urls_pass_the_leak_gate_first():
    """搜的话、要取的网址是她写到外面的字：先过泄露关，拦下了不调接口、不记、不花钱。"""
    h = _hands(results=RESULTS, page=PAGE)
    h.senses = FakeSenses(secret="门牌号")
    out = h.call("web_search", query="他家门牌号 附近的店")
    assert out.startswith("web_search 没做：") and "私人信息" in out
    out = h.call("web_fetch", url="https://a.example/?q=门牌号")
    assert out.startswith("web_fetch 没做：") and "私人信息" in out
    assert h.web.calls == [] and _io(h) == [] and _seen(h) == []
    assert [w for w, _ in h.senses.leaked] == ["web_search（搜的话要发给搜索引擎）", "web_fetch（网址要发给取网页的服务）"]
    assert "标题一" in h.call("web_search", query="附近的店")
