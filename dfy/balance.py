"""监视器上的余额：问 DeepSeek、OpenRouter、xAI 三家还剩多少钱。

DeepSeek、OpenRouter 用普通 key 就能问；xAI 要另一把管理 key（控制台建的，只给读账单、只许服务器的公网 IP 用），
先问这把 key 属于哪个团队，再问那个团队这个月的账单预览：预付的钱（prepaidCredits，美分、存成负数）里
这个月已经用掉的（prepaidCreditsUsed，也是负数）要减掉。预付余额那个接口只记到上个月月结（每月 12 号前后才把上个月的花费记上去），
单看它会多出这个月花的：11-28 它说 $5.00，控制台是 $3.00，差的 $2.00 正是预览里这个月的。
每月 1 号到上个月记上去之前，上个月的花费两边都不在，这几天会偏高。
OpenAI、Anthropic、Gemini 没有查余额的接口，不列。
查到的留 MONITOR_BALANCE_EVERY 这么久，页面刷新不会每次都去问；没查成的也留这么久，别一直敲。
只在监视器里用（compose.yaml 把这几把 key 交给 monitor），身体不调。
"""

import logging
import threading
from datetime import datetime

import httpx

from . import config

_DEEPSEEK = "https://api.deepseek.com/user/balance"
_OPENROUTER = "https://openrouter.ai/api/v1/credits"
_XAI_WHO = "https://management-api.x.ai/auth/management-keys/validation"  # 这把管理 key 属于哪个团队
_XAI = "https://management-api.x.ai/v1/billing/teams/{team}/postpaid/invoice/preview"  # 名字叫 postpaid，预付的团队也给
log = logging.getLogger(__name__)


class Balances:
    def __init__(self, deepseek_key: str, openrouter_key: str, xai_key: str = "",
                 transport: httpx.BaseTransport | None = None):
        self._keys = {"DeepSeek": deepseek_key, "OpenRouter": openrouter_key, "xAI": xai_key}
        self._http = httpx.Client(transport=transport, timeout=config.MONITOR_BALANCE_SECONDS)
        self._lock = threading.Lock()
        self._refreshing = False
        self._at: datetime | None = None
        self._rows: list[dict] = []

    def view(self, now: datetime) -> tuple[datetime | None, list[dict]]:
        """(上次问的时间, 每家一行)。一行是 {who, left: [{currency, total, granted}]}，没查成是 {who, error}。
        给的是手上有的；该再问了就在后台问，下次来看就是新的。"""
        with self._lock:
            if not self._refreshing and (self._at is None or now - self._at >= config.MONITOR_BALANCE_EVERY):
                self._refreshing = True
                threading.Thread(target=self._refresh, args=(now,), daemon=True).start()
            return self._at, self._rows

    def _refresh(self, now: datetime) -> None:
        try:
            rows = [self._ask(who, key) for who, key in self._keys.items()]
            with self._lock:
                self._at, self._rows = now, rows
        finally:
            with self._lock:
                self._refreshing = False

    def close(self) -> None:
        self._http.close()

    def _ask(self, who: str, key: str) -> dict:
        if not key:
            return {"who": who, "error": "没填 key"}
        try:
            if who == "xAI":
                return {"who": who, "left": _xai(self._get(_XAI.format(team=self._get(_XAI_WHO, key)["teamId"]), key))}
            body = self._get(_DEEPSEEK if who == "DeepSeek" else _OPENROUTER, key)
            return {"who": who, "left": _deepseek(body) if who == "DeepSeek" else _openrouter(body)}
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            log.warning("查不了 %s 的余额（%s）", who, type(e).__name__)
            return {"who": who, "error": "查不到"}

    def _get(self, url: str, key: str) -> dict:
        r = self._http.get(url, headers={"Authorization": f"Bearer {key}"})
        r.raise_for_status()
        return r.json()


def _deepseek(body: dict) -> list[dict]:
    """一个账户可能同时有人民币和美元两份余额；是零的那份不列（都是零就列第一份）。"""
    left = [{"currency": b["currency"], "total": float(b["total_balance"]), "granted": float(b["granted_balance"])}
            for b in body["balance_infos"]]
    return [b for b in left if b["total"]] or left[:1]


def _xai(body: dict) -> list[dict]:
    """账单预览里的两个数都是美分的字符串、都是负数：预付了多少、这个月用掉多少。"""
    bill = body["coreInvoice"]
    left = -int(bill["prepaidCredits"]["val"]) + int(bill["prepaidCreditsUsed"]["val"])
    return [{"currency": "USD", "total": left / 100, "granted": 0.0}]


def _openrouter(body: dict) -> list[dict]:
    d = body["data"]
    return [{"currency": "USD", "total": round(float(d["total_credits"]) - float(d["total_usage"]), 4), "granted": 0.0}]
