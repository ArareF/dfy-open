"""原样存着：来信、会话、待交付动作和调用用量的唯一落盘处。"""
import json
import sqlite3
from dataclasses import asdict, replace
from uuid import uuid4

from . import config
from .monitor import billing
from .things import ACTIONS, Arrived, Delivery, Given, Place, Spoken


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def arrived(value):
    return Arrived(**(value | {"place": Place(**value["place"]), "images": tuple(value["images"])}))


class Store:
    def __init__(self, path):
        self.cleaned = []
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        billing.connect(self.db)
        # 写得快，监视器同时读也不会锁住
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=NORMAL;
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, last REAL, touched REAL, offline REAL);
            CREATE TABLE IF NOT EXISTS messages (session TEXT, raw TEXT);
            CREATE INDEX IF NOT EXISTS messages_session ON messages(session);
            CREATE TABLE IF NOT EXISTS arrivals (
                id TEXT PRIMARY KEY, place TEXT, source TEXT, raw TEXT, mark TEXT, blocked INTEGER, shown TEXT,
                UNIQUE(place, source));
            CREATE INDEX IF NOT EXISTS arrivals_place ON arrivals(place);
            CREATE INDEX IF NOT EXISTS arrivals_new ON arrivals(id) WHERE mark != 'seen' OR blocked;
            CREATE TABLE IF NOT EXISTS outbox (
                id TEXT PRIMARY KEY, session TEXT, kind TEXT, action TEXT, given TEXT, sent INTEGER);
            CREATE TABLE IF NOT EXISTS speech (ended REAL, raw TEXT);
            CREATE TABLE IF NOT EXISTS calls (raw TEXT);
            CREATE TABLE IF NOT EXISTS call_days (
                day REAL, provider TEXT, model TEXT, purpose TEXT, calls INTEGER, failed INTEGER,
                read INTEGER, written INTEGER, cost REAL, PRIMARY KEY (day, provider, model, purpose));
            CREATE INDEX IF NOT EXISTS arrivals_at ON arrivals(json_extract(raw, '$.started'));
            CREATE INDEX IF NOT EXISTS speech_at ON speech(json_extract(raw, '$.started'));
            CREATE INDEX IF NOT EXISTS speech_ended ON speech(ended);
            CREATE INDEX IF NOT EXISTS calls_at ON calls(json_extract(raw, '$.at'));
            CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, raw TEXT);
            CREATE TABLE IF NOT EXISTS chat_authors (id TEXT PRIMARY KEY, user TEXT);
        """)
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_speech'").fetchone():
            with self.db:
                self.db.execute("UPDATE arrivals SET raw=json_insert(raw, '$.speech', "
                                "(SELECT text FROM memory_speech WHERE memory_speech.id=arrivals.id)) "
                                "WHERE id IN (SELECT id FROM memory_speech)")
                self.db.execute("DROP TABLE memory_speech")

    def current(self) -> dict:
        """眼前这段会话。还没有就是空的。"""
        row = self.db.execute("SELECT * FROM sessions ORDER BY rowid DESC LIMIT 1").fetchone()
        if not row:
            return {}
        return dict(row) | {"messages": self.messages(row["id"])}

    def messages(self, session) -> list:
        return [json.loads(r["raw"]) for r in
                self.db.execute("SELECT raw FROM messages WHERE session=? ORDER BY rowid", (session,))]

    def sessions(self, since) -> list:
        """从这一段起，每段会话的编号和有几条，早的在前。"""
        return [tuple(r) for r in self.db.execute(
            "SELECT id, (SELECT COUNT(*) FROM messages WHERE session=id) FROM sessions "
            "WHERE rowid >= COALESCE((SELECT rowid FROM sessions WHERE id=?), 0) ORDER BY rowid", (since,))]

    def open(self, messages, last, now, offline) -> dict:
        id = uuid4().hex
        with self.db:
            self.db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (id, last, now, offline))
            self._append(id, messages)
        return self.current()

    def _append(self, session, messages):
        self.db.executemany("INSERT INTO messages VALUES (?, ?)", [(session, dump(m)) for m in messages])

    def trim_session(self, session, messages):
        """请求里退掉的旧图也存下来，重启后不装回去。"""
        rows = self.db.execute("SELECT rowid, raw FROM messages WHERE session=? ORDER BY rowid", (session,)).fetchall()
        with self.db:
            self.db.executemany("UPDATE messages SET raw=? WHERE rowid=?",
                                [(dump(m), r["rowid"]) for r, m in zip(rows, messages) if dump(m) != r["raw"]])

    def add(self, item: Arrived):
        with self.db:
            self.db.execute("INSERT INTO arrivals VALUES (?, ?, ?, ?, ?, ?, NULL) "
                            "ON CONFLICT DO NOTHING",
                            (item.id, item.place.id, item.source_id, dump(asdict(item)), item.mark, item.blocked))

    def pending(self) -> tuple[Arrived, ...]:
        """还没原样给过她的。"""
        return self._items("mark != 'seen' OR blocked ORDER BY rowid")

    def items(self, ids) -> tuple[Arrived, ...]:
        return self._items(f"id IN ({','.join('?' * len(ids))}) ORDER BY rowid", *ids)

    def page(self, place, before, count) -> tuple[Arrived, ...]:
        """一个地方的一段，before 那条往前数，空的就从最新的数。"""
        older = "AND rowid < (SELECT rowid FROM arrivals WHERE id=?)" if before else ""
        rows = self._items(f"place=? {older} ORDER BY rowid DESC LIMIT ?", place, *([before] if before else []), count)
        return rows[::-1]

    def names(self) -> dict:
        """聊天软件里每个号码用过的名字：qq:123 → {名字: 最近一次说话}。她自己的号不算。"""
        numbers = {}
        for number, name, at in self.db.execute("""
                SELECT substr(place, 1, instr(place, ':')) || user, json_extract(raw, '$.who'), MAX(json_extract(raw, '$.started'))
                FROM arrivals JOIN chat_authors USING (id) WHERE json_extract(raw, '$.who') NOT IN ('', '我') GROUP BY 1, 2"""):
            numbers.setdefault(number, {})[name] = at
        return numbers

    def _items(self, where, *args):
        items = []
        for r in self.db.execute(f"SELECT * FROM arrivals WHERE {where}", args):
            item = arrived(json.loads(r["raw"]) | {"mark": r["mark"], "blocked": bool(r["blocked"])})
            if item.blocked:
                item = replace(item, text="有一段看不了", images=())
            elif r["shown"] is not None:
                item = replace(item, text=r["shown"], checked=True)
            items.append(item)
        return tuple(items)

    def show(self, item, text):
        """查过指令了，以后给她、给手的都是这份。原话还留着。"""
        with self.db:
            self.db.execute("UPDATE arrivals SET shown=? WHERE id=? AND COALESCE(json_extract(raw, '$.revision'), 0)=?",
                            (text, item.id, item.revision))

    def skip(self, ids):
        """不用再给她了。"""
        with self.db:
            self.db.executemany("UPDATE arrivals SET mark='seen' WHERE id=?", [(id,) for id in ids])

    def block(self, id: str):
        with self.db:
            self.db.execute("UPDATE arrivals SET mark='seen', blocked=1 WHERE id=?", (id,))

    def touch(self, id, now, offline):
        with self.db:
            self.db.execute("UPDATE sessions SET touched=?, offline=? WHERE id=?", (now, offline, id))

    def finish(self, session, added, given, turn, started, finished):
        """想完一轮，一次存下：新添的几条、看过的记号、她要做的事。"""
        with self.db:
            self._append(session, added)
            self.db.execute("UPDATE sessions SET last=?, touched=?, offline=0 WHERE id=?",
                            (started, finished, session))
            for entry in given:
                self.db.execute("UPDATE arrivals SET mark=?, blocked=0 WHERE id=? "
                                "AND COALESCE(json_extract(raw, '$.revision'), 0)=?",
                                ("seen" if entry.mode == "original" else "notified", entry.item.id, entry.item.revision))
            for action in turn.actions:
                kind = next(name for name, cls in ACTIONS.items() if type(action) is cls)
                self.db.execute("INSERT INTO outbox VALUES (?, ?, ?, ?, ?, 0)",
                                (uuid4().hex, session, kind, dump(asdict(action)), dump([asdict(g) for g in given])))

    def deliveries(self) -> tuple[Delivery, ...]:
        return tuple(Delivery(r["id"], r["session"], ACTIONS[r["kind"]](**json.loads(r["action"])),
                              tuple(Given(arrived(g["item"]), g["mode"], g["notice"]) for g in json.loads(r["given"])))
                     for r in self.db.execute("SELECT * FROM outbox WHERE sent=0 ORDER BY rowid"))

    def sent(self, id):
        with self.db:
            self.db.execute("UPDATE outbox SET sent=1 WHERE id=?", (id,))

    def spoken(self, item: Spoken):
        with self.db:
            self.db.execute("INSERT INTO speech VALUES (?, ?)", (item.ended, dump(asdict(item))))

    def speech(self, since) -> tuple[Spoken, ...]:
        return tuple(Spoken(**json.loads(r[0]))
                     for r in self.db.execute("SELECT raw FROM speech WHERE ended > ?", (since,)))

    def record_call(self, usage):
        with self.db:
            self.db.execute("INSERT INTO calls VALUES (?)", (dump(billing.normalize(usage)),))

    def calls(self) -> tuple[dict, ...]:
        return tuple(json.loads(r[0]) for r in self.db.execute("SELECT raw FROM calls"))

    def talked(self, him, before, count, places):
        """和他聊过的一页：（几点, 谁, 说了什么, 软件），早的在前。places：跟他的是哪几个窗口。"""
        rows = self.db.execute(f"""
            SELECT * FROM (SELECT json_extract(raw, '$.started') AS at, json_extract(raw, '$.who') AS who,
                                  json_extract(raw, '$.text') AS text, json_extract(raw, '$.place.software') AS software
                FROM arrivals WHERE place IN ({",".join("?" * len(places))}) AND who IN (?, '我')
                AND json_extract(raw, '$.started') < ? ORDER BY json_extract(raw, '$.started') DESC LIMIT ?)
            UNION ALL SELECT * FROM (SELECT json_extract(raw, '$.started'), '我', json_extract(raw, '$.text'), ''
                FROM speech WHERE json_extract(raw, '$.started') < ? ORDER BY json_extract(raw, '$.started') DESC LIMIT ?)
            ORDER BY at DESC LIMIT ?""", (*places, him, before, count, before, count, count)).fetchall()
        return [tuple(r) for r in reversed(rows)]

    def clean(self, now):
        """清掉过了日子的。聊天的字一直留着，图和声音各自按日子删。"""
        old, spent = now - config.RAW_SECONDS, now - config.CALLS_SECONDS
        with self.db:
            # 不是谁说的话：网页、手的回话、眼前的画面
            self.db.execute("DELETE FROM arrivals WHERE mark='seen' AND json_extract(raw, '$.ended') < ? AND (json_extract(raw, '$.who')='' "
                            "OR json_extract(raw, '$.place.kind') NOT IN ('当面', '私聊', '群'))", (old,))
            # 周围的声音里有别人的话，当晚就删
            self.db.execute("DELETE FROM arrivals WHERE place='around'")
            self.db.execute("DELETE FROM sessions WHERE touched < ? AND rowid < (SELECT MAX(rowid) FROM sessions)", (old,))
            self.db.execute("DELETE FROM messages WHERE session NOT IN (SELECT id FROM sessions)")
            self.db.execute("DELETE FROM outbox WHERE sent AND session NOT IN (SELECT id FROM sessions)")
            self.db.execute("INSERT INTO call_days " + billing.DAILY + """
                ON CONFLICT(day, provider, model, purpose) DO UPDATE SET
                    calls=calls+excluded.calls, failed=failed+excluded.failed,
                    read=read+excluded.read, written=written+excluded.written, cost=cost+excluded.cost
            """, (spent,))
            self.db.execute("DELETE FROM calls WHERE json_extract(raw, '$.at') <= ?", (spent,))
        for clean in self.cleaned:
            clean(now)

    def spent(self, since):
        """从那时候起一共花了多少美元。"""
        return self.db.execute("""SELECT
            (SELECT TOTAL(json_extract(raw, '$.cost')) FROM calls WHERE json_extract(raw, '$.at') >= ?) +
            (SELECT TOTAL(cost) FROM call_days WHERE day >= ?)
        """, (since, since)).fetchone()[0]

    def get(self, name, default):
        """各块自己记的零碎状态。"""
        row = self.db.execute("SELECT raw FROM state WHERE name=?", (name,)).fetchone()
        return json.loads(row["raw"]) if row else default

    def put(self, name, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (name, dump(value)))

    def close(self):
        self.db.close()

    def revise(self, id, **changes):
        """改原记录，清掉旧内容的检查结果；返回修改前的原话和记号。"""
        row = self.db.execute("SELECT * FROM arrivals WHERE id=?", (id,)).fetchone()
        if row is None:
            return None
        old = arrived(json.loads(row["raw"]) | {"mark": row["mark"]})
        item = replace(old, **({"blocked": False, "checked": False, "revision": old.revision + 1} | changes))
        with self.db:
            self.db.execute("UPDATE arrivals SET raw=?, mark=?, blocked=0, shown=NULL WHERE id=?",
                            (dump(asdict(item)), item.mark, id))
        return old
