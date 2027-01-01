"""冷记忆和关系网：在数据库里，只增不删。对应「冷记忆」「关系网」「想起来的」「要找的」。"""
import re
from collections import Counter
from contextlib import nullcontext

from .. import config
from ..store import dump


def sentences(text):
    return re.split(r"[。！？!?；;\n.]+", text)


def words(text):
    return {run[i:i + 3] for run in re.findall(r"\w+", text) for i in range(len(run) - 2)}


class Cold:
    def __init__(self, store):
        self.db = store.db
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY, source TEXT UNIQUE, text TEXT, day TEXT, people TEXT, depth TEXT,
                recalled TEXT, times INTEGER DEFAULT 0, wrong INTEGER DEFAULT 0, linked INTEGER DEFAULT 0);
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_words USING fts5(text, tokenize='trigram');
            CREATE TABLE IF NOT EXISTS memory_links (
                a INTEGER, b INTEGER, why TEXT, weight INTEGER DEFAULT 0, PRIMARY KEY (a, b));
            CREATE INDEX IF NOT EXISTS memory_links_b ON memory_links(b);
        """)

    def add(self, source, text, day, people, depth, today):
        """source：哪一次整理的第几条，重复交来只存一次。交回编号。"""
        with nullcontext() if self.db.in_transaction else self.db:
            new = self.db.execute(
                "INSERT OR IGNORE INTO memories(source, text, day, people, depth, recalled) VALUES (?, ?, ?, ?, ?, ?)",
                (source, text, day, dump(people), depth, today))
            if new.rowcount:
                self.db.execute("INSERT INTO memory_words(rowid, text) VALUES (?, ?)",
                                (new.lastrowid, f"{text}\n{' '.join(people)}"))
        return self.db.execute("SELECT id FROM memories WHERE source=?", (source,)).fetchone()["id"]

    def get(self, id):
        return self.db.execute("SELECT * FROM memories WHERE id=?", (id,)).fetchone()

    def of(self, day):
        """这一天已经记下的事，日记不算。"""
        return [r["text"] for r in self.db.execute(
            "SELECT text FROM memories WHERE day=? AND NOT wrong AND source NOT LIKE '%#日记%' ORDER BY id", (day,))]

    def wrong(self, id):
        with nullcontext() if self.db.in_transaction else self.db:
            self.db.execute("UPDATE memories SET wrong=1 WHERE id=?", (id,))

    def touch(self, ids, today, times=0):
        with self.db:
            self.db.executemany("UPDATE memories SET recalled=?, times=times+? WHERE id=?", [(today, times, i) for i in ids])

    def like(self, text, least, exclude=()):
        """两边都逐句比，取一对句子的最高分，不跨句凑词。"""
        queries = [words(s) for s in sentences(text[:config.RECALL_CHARS])]
        # 记得越多，常见的词越多
        common = max(config.RECALL_COMMON, self.db.execute("SELECT TOTAL(1) FROM memories").fetchone()[0] // 100)
        rare, candidates = set(), set()
        for word in set().union(*queries):
            found = self.db.execute("SELECT rowid FROM memory_words WHERE memory_words MATCH ? LIMIT ?",
                                    (f'"{word}"', common + 1)).fetchall()
            if len(found) <= common:
                rare.add(word)
                candidates.update(r["rowid"] for r in found)
        hits = Counter()
        for id in sorted(candidates - set(exclude)):
            indexed = self.db.execute("SELECT text FROM memory_words WHERE rowid=?", (id,)).fetchone()[0]
            hits[id] = max(len(q & words(s) & rare) for q in queries for s in sentences(indexed))
        rows = [self.get(id) for id, n in hits.most_common() if n >= least]
        return [r for r in rows if not r["wrong"]]

    def find(self, what):
        """她自己想找的：几个词都有的在前，近的在前。"""
        words = re.findall(r"[\w-]+", what)
        score = " + ".join(["(text || people || day LIKE ?)"] * len(words)) or "0"
        return self.db.execute(f"SELECT *, {score} AS hit FROM memories WHERE hit AND NOT wrong ORDER BY hit DESC, day DESC LIMIT ?",
                               (*(f"%{w}%" for w in words), config.FIND_COUNT)).fetchall()

    def beside(self, id, exclude=()):
        """顺着最粗的线带出来的一条。"""
        for row in self.db.execute("SELECT a + b - ? AS other FROM memory_links WHERE a=? OR b=? ORDER BY weight DESC", (id,) * 3):
            if row["other"] not in exclude and not self.get(row["other"])["wrong"]:
                return self.get(row["other"])

    def link(self, a, b, why=""):
        with nullcontext() if self.db.in_transaction else self.db:
            self.db.execute("INSERT INTO memory_links VALUES (?, ?, ?, 0) ON CONFLICT DO UPDATE SET weight=weight+1",
                            (min(a, b), max(a, b), why))

    def unlinked(self):
        return self.db.execute("SELECT * FROM memories WHERE NOT linked ORDER BY id").fetchall()

    def linked(self, id, words):
        with self.db:
            self.db.execute("UPDATE memories SET linked=1 WHERE id=?", (id,))
            self.db.execute("UPDATE memory_words SET text=text || ? WHERE rowid=?", ("\n" + "\n".join(words), id))
