"""出去之前查私事，花钱的记账。守在沙盒外面，她改不了。"""
import asyncio
import json
from collections import defaultdict
from dataclasses import dataclass
from email.parser import BytesParser
from email.policy import default
from typing import Awaitable, Callable
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx

from ..things import Refused, Unavailable


@dataclass(frozen=True)
class Provider:
    """一家要花钱的服务。"""
    key: str  # 密钥在 .env 里叫什么
    call: Callable[[dict, str, str], Awaitable[dict]]  # (参数, 密钥, 编号) → {result, cost}，cost 是美元
    content: Callable[[dict], tuple]  # 参数 → (会发出去的字, [(文件名, 内容)])
    model: Callable[[dict], str]  # 本次请求使用的型号；服务不公开就留空


class Gate:
    def __init__(self, private, check_file, store, clock, env):
        """private(字)、check_file(文件名, 内容) → Permission。"""
        self.private, self.check_file = private, check_file
        self.store, self.db, self.clock, self.env = store, store.db, clock, env
        self.providers, self.locks = {}, defaultdict(asyncio.Lock)
        self.db.execute("CREATE TABLE IF NOT EXISTS exit_paid (id TEXT PRIMARY KEY, at REAL, raw TEXT)")

    async def check(self, text):
        if text.strip():
            self._allowed(await self.private(text))

    async def file(self, name, data):
        self._allowed(await self.check_file(name, data))

    def _allowed(self, permission):
        if not permission.allowed:
            raise Refused(f"{permission.reason}，没说出去。")

    async def request(self, url, body, kind):
        """直接发给网站的，把里面的字和文件拆出来查。"""
        text, files, sort = unquote(urlsplit(url).query), [], kind.lower()
        if sort.startswith("multipart/form-data"):
            parts = BytesParser(policy=default).parsebytes(f"Content-Type: {kind}\r\n\r\n".encode() + body).iter_parts()
            for part in parts:
                data = part.get_payload(decode=True)
                if part.get_filename():
                    files.append((part.get_filename(), data))
                else:
                    text += "\n" + data.decode()
        elif sort.startswith("application/json"):
            text += "\n" + json.dumps(json.loads(body or b"{}"), ensure_ascii=False)
        elif sort.startswith("application/x-www-form-urlencoded"):
            text += "\n" + "\n".join(value for _, value in parse_qsl(body.decode()))
        else:
            text += "\n" + body.decode()
        await self.check(text)
        for name, data in files:
            await self.file(name, data)

    async def paid(self, id, provider, params):
        """同一个编号只付一次。没回音的不重付。"""
        async with self.locks[id]:
            row = self.db.execute("SELECT raw FROM exit_paid WHERE id=?", (id,)).fetchone()
            if row:
                return json.loads(row["raw"])
            adapter = self.providers[provider]
            text, files = adapter.content(params)
            await self.check(text)
            for name, data in files:
                await self.file(name, data)
            result = {"state": "uncertain", "text": "等了好久没回应，不知道做好没有。"}
            self._save(id, result)
            bill = {"at": self.clock.now(), "purpose": provider, "model": adapter.model(params), "provider": provider,
                    "read": 0, "written": 0}
            try:
                got = await adapter.call(params, self.env[adapter.key], id)
            except (Unavailable, TimeoutError, OSError, httpx.HTTPError):
                self.store.record_call(bill | {"cost": 0, "ok": False})
                return result
            state = got["result"].get("state", "done") if isinstance(got["result"], dict) else "done"
            self.store.record_call(bill | {"cost": got["cost"], "ok": state == "done"})
            result = {"state": "done", "text": "做好了。" if state == "done" else got["result"]["text"], "data": got["result"]}
            self._save(id, result)
            return result

    def _save(self, id, result):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO exit_paid VALUES (?, ?, ?)",
                            (id, self.clock.now(), json.dumps(result, ensure_ascii=False)))
