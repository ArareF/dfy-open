"""DeepSeek 的搜索和抓取（dfy/web.py）出错时：一律变成 WebError，交给工具那层照实告诉它。"""

import time

import httpx
import pytest

from dfy import config
from dfy.web import Web, WebError


def web(respond) -> Web:
    """接在假接口上的 Web；respond(request) 交回 httpx.Response 或抛 httpx 的错。"""
    return Web("test", transport=httpx.MockTransport(respond))


def test_search_and_fetch_post_with_the_key():
    seen = []

    def respond(request):
        seen.append((str(request.url), request.headers["Authorization"]))
        return httpx.Response(200, json={"results": []})

    w = web(respond)
    assert w.search("深海鱼") == {"results": []} and w.fetch("https://a.test") == {"results": []}
    assert seen == [(config.DEEPSEEK_SEARCH_URL, "Bearer test"), (config.DEEPSEEK_FETCH_URL, "Bearer test")]


def test_api_error_says_what_deepseek_said():
    w = web(lambda r: httpx.Response(402, json={"error": {"message": "Insufficient Balance"}}))
    with pytest.raises(WebError, match="HTTP 402：Insufficient Balance"):
        w.search("深海鱼")


def test_api_error_without_json_quotes_the_body():
    w = web(lambda r: httpx.Response(502, text="Bad Gateway" + "x" * 500))
    with pytest.raises(WebError) as e:
        w.fetch("https://a.test")
    assert "HTTP 502：Bad Gateway" in str(e.value) and len(str(e.value)) < 260  # 正文只引前 200 字


@pytest.mark.parametrize("status", [401, 403])
def test_auth_error_excludes_upstream_body(status):
    w = web(lambda r: httpx.Response(status, json={"error": {"message": "测试凭据片段"}}))
    with pytest.raises(WebError, match=f"HTTP {status}") as caught:
        w.search("深海鱼")
    assert "测试凭据片段" not in str(caught.value)


@pytest.mark.parametrize("response,why", [
    (httpx.Response(200, text="<html>不是 JSON</html>"), "不是 JSON"),
    (httpx.Response(200, json=["一", "二"]), "看不懂"),
])
def test_bad_body_is_an_error(response, why):
    with pytest.raises(WebError, match=why):
        web(lambda r: response).search("深海鱼")


def test_network_error_is_an_error():
    def respond(request):
        raise httpx.ConnectTimeout("连不上", request=request)

    with pytest.raises(WebError, match="ConnectTimeout"):
        web(respond).fetch("https://a.test")


def test_slow_trickle_is_cut_at_the_deadline():
    """服务端一点一点地回（每一步都没超时）：按墙钟总时限截断，不让一次搜索拖过存活信号的过期时间。"""
    def trickle():
        for _ in range(20):
            time.sleep(0.05)
            yield b" "

    w = Web("test", transport=httpx.MockTransport(lambda r: httpx.Response(200, content=trickle())), deadline=0.2)
    started = time.monotonic()
    with pytest.raises(WebError, match="超过 0.2 秒还没回完"):
        w.search("深海鱼")
    assert time.monotonic() - started < 0.5
