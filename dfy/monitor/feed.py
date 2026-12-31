"""每分钟记一行她的样子，监视器和他的客户端看的是同一份。"""
import asyncio
import tomllib
from pathlib import Path

import httpx

from .. import config
from ..received import local
from ..store import dump

BALANCES = {"DeepSeek": ("https://api.deepseek.com/user/balance", "DEEPSEEK_API_KEY",
                         lambda d: [[float(row["total_balance"]), row["currency"]] for row in d["balance_infos"]]),
            "OpenRouter": ("https://openrouter.ai/api/v1/credits", "OPENROUTER_API_KEY",
                           lambda d: [[d["data"]["total_credits"] - d["data"]["total_usage"], "USD"]])}


def midnight(at):
    return local(at).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


class Feed:
    def __init__(self, store, clock, models, look):
        """look() → 她现在的样子。"""
        self.store, self.clock, self.models, self.look = store, clock, models, look
        self.balances = {}
        store.db.execute("CREATE TABLE IF NOT EXISTS monitor (at REAL PRIMARY KEY, raw TEXT)")
        previous = store.get("monitor_run", {})
        version = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        self.runtime = {"started": clock.now(), "version": version,
                        "unexpected": not previous.get("stopped") if previous else None}
        store.put("monitor_run", self.runtime)

    async def __aenter__(self):
        return self

    async def __aexit__(self, kind, error, traceback):
        if kind in (None, asyncio.CancelledError):
            self.store.put("monitor_run", self.runtime | {"stopped": self.clock.now()})

    def sample(self):
        now = self.clock.now()
        start = midnight(now)
        owners = {software: self.models.keys[key] for software, key in (("QQ", "QQ_USER_ID"), ("Discord", "DISCORD_USER_ID"))
                  if key in self.models.keys}
        places = ["face", *(where for where, room in self.store.get("chat_rooms", {}).items()
                            if room["place"]["software"] in owners and room["peer"] == owners[room["place"]["software"]]
                            and room["place"]["kind"] == "私聊")]
        counts = {"him": 0, "her": 0}
        for who, count in self.store.db.execute(f"""
            SELECT json_extract(raw, '$.who') = '我', COUNT(*) FROM arrivals
            WHERE json_extract(raw, '$.started') >= ? AND json_extract(raw, '$.started') <= ?
              AND json_extract(raw, '$.who') != '' AND place IN ({','.join('?' * len(places))})
              AND source NOT LIKE 'delete:%' AND source NOT LIKE 'friend_recall:%'
              AND source NOT LIKE 'notify:%' AND source NOT LIKE 'reaction:%'
            GROUP BY json_extract(raw, '$.who') = '我'
        """, (start, now, *places)):
            counts["her" if who else "him"] = count
        counts["her"] += self.store.db.execute("""
            SELECT COUNT(*) FROM speech
            WHERE json_extract(raw, '$.started') >= ? AND json_extract(raw, '$.started') <= ?
        """, (start, now)).fetchone()[0]
        frame = self.look() | {"spent": round(self.store.spent(start), 3), "balances": self.balances,
                              "messages": counts, "runtime": self.runtime}
        with self.store.db:
            self.store.db.execute("INSERT OR REPLACE INTO monitor VALUES (?, ?)", (now, dump(frame)))
            self.store.db.execute("DELETE FROM monitor WHERE at < ?", (now - config.CALLS_SECONDS,))
        return frame

    async def run(self):
        """隔一阵查余额，失败时保留旧数和查到旧数的时间。"""
        while True:
            for name, (url, key, read) in BALANCES.items():
                at = self.clock.now()
                try:
                    response = await self.models.http.get(url, headers={"Authorization": f"Bearer {self.models.keys[key]}"})
                    self.balances[name] = {"amounts": read(response.raise_for_status().json()), "at": at,
                                           "checked": at, "error": ""}
                except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as error:
                    old = self.balances.get(name, {"amounts": [], "at": None})
                    reason = f"HTTP {error.response.status_code}" if isinstance(error, httpx.HTTPStatusError) else type(error).__name__
                    self.balances[name] = old | {"checked": at, "error": reason}
            await self.clock.sleep(config.BALANCE_SECONDS)
