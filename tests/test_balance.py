"""监视器上的余额（dfy/balance.py）：三家的接口换成假的（httpx.MockTransport），不出网。"""

import time
from threading import Event

import httpx

from dfy import config
from dfy.balance import Balances
from dfy.monitor import Vitals
from dfy.simworld import local

from .conftest import DAY

# 三家接口回话的样子，数字是编的
_DEEPSEEK = {"is_available": True, "balance_infos": [
    {"currency": "CNY", "total_balance": "20.5", "granted_balance": "0.00", "topped_up_balance": "20.5"},
    {"currency": "USD", "total_balance": "0.00", "granted_balance": "0.00", "topped_up_balance": "0.00"}]}
_OPENROUTER = {"data": {"total_credits": 5, "total_usage": 1.25}}
_XAI_WHO = {"teamId": "team-1", "acls": ["team-token:endpoint:BillingRead"]}
_XAI = {"coreInvoice": {"lines": [], "totalWithCorr": {"val": "200"}, "prepaidCredits": {"val": "-500"},
                         "prepaidCreditsUsed": {"val": "-200"}}, "billingCycle": {"year": 2026, "month": 11}}  # 控制台上是 $3.00


def _fake(asked: list[str], deepseek=_DEEPSEEK, status=200):
    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        assert request.headers["Authorization"].startswith("Bearer ")
        if request.url.host == "api.deepseek.com":
            return httpx.Response(status, json=deepseek)
        if request.url.path == "/auth/management-keys/validation":
            return httpx.Response(200, json=_XAI_WHO)
        if request.url.host == "management-api.x.ai":
            assert request.url.path == "/v1/billing/teams/team-1/postpaid/invoice/preview"
            return httpx.Response(200, json=_XAI)
        return httpx.Response(200, json=_OPENROUTER)
    return httpx.MockTransport(handle)


def _asked(b: Balances, now):
    """看一眼，等后台问完，再看。"""
    b.view(now)
    deadline = time.monotonic() + 5
    while b._refreshing:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    return b.view(now)


def test_all_balances_and_the_zero_currency_is_left_out():
    asked: list[str] = []
    b = Balances("ds", "or", "xai-mgmt", transport=_fake(asked))
    _, rows = _asked(b, local(DAY, "10:00"))
    assert rows == [{"who": "DeepSeek", "left": [{"currency": "CNY", "total": 20.5, "granted": 0.0}]},
                    {"who": "OpenRouter", "left": [{"currency": "USD", "total": 3.75, "granted": 0.0}]},
                    {"who": "xAI", "left": [{"currency": "USD", "total": 3.0, "granted": 0.0}]}]


def test_asks_again_only_after_a_while():
    asked: list[str] = []
    b = Balances("ds", "or", transport=_fake(asked))
    now = local(DAY, "10:00")
    _asked(b, now)
    _asked(b, now + config.MONITOR_BALANCE_EVERY / 2)
    assert len(asked) == 2  # 每家一次
    at, _ = _asked(b, now + config.MONITOR_BALANCE_EVERY)
    assert len(asked) == 4 and at == now + config.MONITOR_BALANCE_EVERY


def test_looking_never_waits_for_the_answer():
    started, release = Event(), Event()

    def respond(request):
        started.set()
        assert release.wait(5)
        return httpx.Response(200, json=_DEEPSEEK)

    b = Balances("ds", "", transport=httpx.MockTransport(respond))
    now = local(DAY, "10:00")
    assert b.view(now) == (None, [])  # 还没问到，先给手上有的
    assert started.wait(2)
    release.set()
    assert _asked(b, now)[0] == now


def test_missing_key_and_failed_answer_say_so():
    asked: list[str] = []
    b = Balances("ds", "", transport=_fake(asked, status=401))
    _, rows = _asked(b, local(DAY, "10:00"))
    assert rows == [{"who": "DeepSeek", "error": "查不到"}, {"who": "OpenRouter", "error": "没填 key"},
                    {"who": "xAI", "error": "没填 key"}]
    assert asked == ["api.deepseek.com"]  # 没填 key 的不去问


def test_monitor_report_carries_balance_even_before_the_body_ran(tmp_path):
    b = Balances("ds", "or", transport=_fake([]))
    _asked(b, local(DAY, "10:00"))
    r = Vitals(tmp_path / "events.db", tmp_path / "body-alive", tmp_path, balances=b).report(local(DAY, "10:00"))
    assert r["balance"]["checked"] == "10:00" and [row["who"] for row in r["balance"]["rows"]] == ["DeepSeek", "OpenRouter", "xAI"]
    assert Vitals(tmp_path / "events.db", tmp_path / "body-alive", tmp_path).report(local(DAY, "10:00"))["balance"] is None
