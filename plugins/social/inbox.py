"""三个网站共用的提醒、未读和当前对话。只有显式的 act 才能动手。"""

import json
import os
import sqlite3
from datetime import timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from plugins.common import ToolError, budget, cut, split

from . import NAME, WAIT_FILE, PartialPoll

PAGE_SIZE = 12
PART_CHARS = 1800  # 给这一页的页码和做法留一些地方
POLL_SECONDS = 32  # 每站各有自己的时限。一站没收到，另外两站照常收
TOKYO = timezone(timedelta(hours=9))


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _short(text, limit):
    return cut(" ".join(text.split()), limit)


def _site(url):
    try:
        host = urlsplit(url).hostname or ""
    except ValueError as exc:
        raise ToolError("没看懂这个网址") from exc
    for site, domains in (("X", ("x.com", "twitter.com")), ("B站", ("bilibili.com",)),
                          ("YouTube", ("youtube.com", "youtu.be"))):
        if any(host == d or host.endswith("." + d) for d in domains):
            return site
    raise ToolError("要用 X、B 站或 YouTube 的原帖、视频或评论链接")


class Inbox:
    def __init__(self, db: sqlite3.Connection, messages: Path, sites: dict, clock):
        self.db, self.messages, self.sites, self.clock = db, messages, sites, clock
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS notices (
                n INTEGER PRIMARY KEY, site TEXT, account TEXT, origin TEXT, item TEXT,
                state TEXT DEFAULT '未读', UNIQUE(site, account, origin));
            CREATE INDEX IF NOT EXISTS unread ON notices(state, n);
            CREATE TABLE IF NOT EXISTS sync (site TEXT PRIMARY KEY, last_ok TEXT, error TEXT);
            CREATE TABLE IF NOT EXISTS current_page (site TEXT, item TEXT, page INTEGER, parts TEXT, more INTEGER);
            CREATE TABLE IF NOT EXISTS targets (n INTEGER PRIMARY KEY AUTOINCREMENT, target TEXT);
        """)

    def _counts(self):
        return dict(self.db.execute("SELECT site, count(*) FROM notices WHERE state='未读' GROUP BY site"))

    def _publish(self):
        """定时收件和她自己翻看是不同进程。只交出未读条数，不把站外原话塞进提醒。"""
        self.messages.mkdir(exist_ok=True)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            counts = self._counts()
            pending = "、".join(f"{s} {n} 条" for s, n in counts.items())
            tmp = self.messages / f"{WAIT_FILE}.{os.getpid()}.tmp"
            tmp.write_text(f"{NAME}还有未读，{pending}" if pending else "", encoding="utf-8")
            tmp.replace(self.messages / WAIT_FILE)

    def refresh(self, platform=None):
        """同站同号的同一提醒只收一次。每个站单独提交，断线重收不会把旧消息变回未读。"""
        updates = []
        for site in ([platform] if platform else self.sites):
            prev = self.db.execute("SELECT error FROM sync WHERE site=?", (site,)).fetchone()
            error = ""
            try:
                with budget(POLL_SECONDS):
                    items = self.sites[site].poll()
            except PartialPoll as exc:
                items, error = exc.items, _short(str(exc), 160)
            except ToolError as exc:
                items, error = [], _short(str(exc), 160)
            now = self.clock().astimezone(TOKYO).strftime("%m-%d %H:%M")
            with self.db:
                added = self.db.executemany(
                    "INSERT INTO notices(site,account,origin,item) VALUES (?,?,?,?) "
                    "ON CONFLICT(site,account,origin) DO NOTHING",
                    [(site, str(m["account"]), m["id"], _json(m)) for m in reversed(items)]).rowcount
                self.db.execute("INSERT INTO sync VALUES (?,?,?) ON CONFLICT(site) DO UPDATE SET "
                                "last_ok=coalesce(excluded.last_ok,sync.last_ok),error=excluded.error",
                                (site, None if error else now, error))
            if added:
                updates.append(f"{site} 新收 {added} 条")
            if error and (not prev or not prev[0]):
                updates.append(f"{site} 没收全，原因在收件箱里")
            elif not error and prev and prev[0] and not added:
                updates.append(f"{site} 又能收到了")
        self._publish()
        return "，".join(updates)

    def inbox(self, *, platform=None, refresh=False, before=None, all=False):
        if refresh:
            self.refresh(platform)
        # 她主动回到列表才离开对话。定时收件不能打断她正在读的那一页。
        with self.db:
            self._leave()
        counts = self._counts()
        status = {s: (ok, why) for s, ok, why in self.db.execute("SELECT * FROM sync")}
        lines = []
        for site in self.sites:
            ok, why = status.get(site, (None, None))
            checked = f"最近收取 {ok}" if ok else "还没收取成功"
            lines.append(f"{site} 未读 {counts.get(site, 0)} 条，{checked}" + (f"。这次没收全，{why}" if why else ""))
        rows = self.db.execute("""
            SELECT n, site, state, item FROM notices
            WHERE (? OR state='未读') AND (? IS NULL OR site=?) AND (? IS NULL OR n<?)
            ORDER BY n DESC LIMIT ?
        """, (all, platform, platform, before, before, PAGE_SIZE + 1)).fetchall()
        lines.append("提醒号 · 从新收到的看起")
        for n, site, state, raw in rows[:PAGE_SIZE]:
            item = json.loads(raw)
            lines.append(f"{n} · {site} · {state} · {item['kind']}  {_short(item['title'], 110)}")
        if not rows:
            lines.append("这里还没收到提醒，想现在收可以填 refresh。" if not status else "这一页没有符合的提醒。")
        if len(rows) > PAGE_SIZE:
            lines.append(f"还有更早的，往前翻填 before={rows[PAGE_SIZE-1][0]}。")
        return {"text": "\n".join(lines)}

    def _notice(self, n):
        row = self.db.execute("SELECT site,item FROM notices WHERE n=?", (n,)).fetchone()
        if not row:
            raise ToolError("没有这个提醒号，先看收件箱")
        return row[0], json.loads(row[1])

    def mark(self, notice, mark):
        self._notice(notice)
        state = "未读" if mark == "留待再看" else "略过"
        with self.db:
            self.db.execute("UPDATE notices SET state=? WHERE n=?", (state, notice))
        self._publish()
        return {"text": f"提醒 {notice} 已标为{state}。"}

    def _current(self):
        row = self.db.execute("SELECT * FROM current_page").fetchone()
        if not row:
            raise ToolError("先用提醒号或链接打开一串对话")
        site, item, page, parts, more = row
        return site, json.loads(item), page, json.loads(parts), more

    def _leave(self):
        self.db.execute("DELETE FROM current_page")
        self.db.execute("DELETE FROM targets")

    def _target(self, n):
        row = self.db.execute("SELECT target FROM targets WHERE n=?", (n,)).fetchone()
        if not row:
            raise ToolError("刚读的这一页没有这个编号，或已经用过了。先重新看一眼对话")
        return json.loads(row[0])

    def thread(self, *, notice=None, url=None, target=None, page=None, part=None):
        selected = sum(v is not None for v in (notice, url, target))
        if part is not None:
            if selected or page is not None:
                raise ToolError("接着读这一页只填段号")
            return self._show(part)
        if selected > 1 or not selected and page is None:
            raise ToolError("提醒号、网址和刚读到的编号选一个，或填页码接着看")
        if page is not None and page < 1:
            raise ToolError("页码从 1 开始")
        page = page or 1
        if notice is not None:
            site, item = self._notice(notice)
        elif url is not None:
            site = _site(url)
            item = self.sites[site].from_url(url)
        elif target is not None:
            chosen = self._target(target)
            site = self._current()[0]
            item = self.sites[site].from_url(chosen["url"]) | {"account": chosen["account"]}
        else:
            site, item, *_ = self._current()
        with budget():
            view = self.sites[site].thread(item, page)
        if view["targets"]:
            # 从裸链接打开时，后续翻页也只能沿用刚刚看到这串对话的账号。
            item = item | {"account": view["targets"][0]["account"]}
        parts = split(view["text"], PART_CHARS)
        with self.db:
            self._leave()
            self.db.execute("INSERT INTO current_page VALUES (?,?,?,?,?)",
                            (site, _json(item), page, _json(parts), view["more"]))
            self.db.executemany("INSERT INTO targets(target) VALUES (?)", [(_json(t),) for t in view["targets"]])
            if notice is not None and not view.get("unavailable"):
                self.db.execute("UPDATE notices SET state='已打开' WHERE n=?", (notice,))
            result = self._show(1)
        if notice is not None:
            self._publish()
        return result

    def _show(self, part):
        site, item, page, parts, more = self._current()
        if not 1 <= part <= len(parts):
            raise ToolError(f"这一页一共 {len(parts)} 段")
        links = [{"n": n, "text": _short(json.loads(data)["label"], 78)}
                 for n, data in self.db.execute("SELECT n,target FROM targets ORDER BY n")]
        guide = f"第 {page} 页。"
        if part < len(parts):
            guide += f"接着看填 part={part+1}。"
        elif more:
            guide += f"下一页填 page={page+1}。"
        if links:
            guide += "展开或互动，用下方链接的编号。"
        return {"page": {"title": f"{site} 的对话", "url": item["url"], "text": guide + "\n" + parts[part-1],
                         "links": links, "part": part, "parts": len(parts)}}

    def act(self, target, action, text=""):
        if action not in ("回复", "点赞", "取消赞"):
            raise ToolError("只能回复、点赞或取消赞")
        if action == "回复" and not text.strip():
            raise ToolError("回复要写我自己想说的话")
        if action != "回复" and text:
            raise ToolError("点赞和取消赞不用填回复的话")
        with self.db:
            # 先认领再动手。网络断开、回执不清或两个调用撞在一起，都不能重发同一次互动。
            self.db.execute("BEGIN IMMEDIATE")
            chosen = self._target(target)
            site = self._current()[0]
            self.db.execute("DELETE FROM targets WHERE n=?", (target,))
        with budget():
            return self.sites[site].act(chosen, action, text)
