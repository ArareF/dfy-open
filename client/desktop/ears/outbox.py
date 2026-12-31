"""只存还没确认送到的输入；确认后立即删除，不保存聊天记录。"""
import hashlib
import json
import sqlite3


class Outbox:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.execute("CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, message TEXT, media BLOB, picture BLOB)")
        self.db.execute("CREATE TABLE IF NOT EXISTS owner (server TEXT)")

    def belong(self, server, token):
        identity = server + "#" + hashlib.blake2s(token.encode()).hexdigest()
        with self.db:
            previous = self.db.execute("SELECT server FROM owner").fetchone()
            if previous == (server,):
                self.db.execute("UPDATE owner SET server=?", (identity,))
            elif previous != (identity,):
                self.db.execute("DELETE FROM pending")
                self.db.execute("DELETE FROM owner")
                self.db.execute("INSERT INTO owner VALUES (?)", (identity,))

    def put(self, message, media=b"", picture=b""):
        message = message.copy()
        if "picture" in message:
            message["picture"] = False
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO pending VALUES (?, ?, ?, ?)",
                            (message["id"], json.dumps(message, ensure_ascii=False), media, b""))

    def ack(self, id):
        with self.db:
            self.db.execute("DELETE FROM pending WHERE id=?", (id,))

    def items(self):
        return [(json.loads(m), a, p) for m, a, p in self.db.execute("SELECT message, media, picture FROM pending ORDER BY rowid")]

    async def replay(self, send):
        for message, audio, picture in self.items():
            if "picture" in message:
                message["picture"] = False
            await send(message, audio, b"")

    def close(self):
        self.db.close()
