"""下棋：落子、接着下；每种棋只需在 rules 里加一个文件。"""
import importlib.util
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from uuid import uuid4

from board import PAINT, picture, words


def rules():
    found = {}
    for path in sorted((Path(__file__).parent / "rules").glob("*.py")):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        rule = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rule)
        found[path.stem] = rule
    return found


class Chess:
    def __init__(self, root, now=time.time):
        self.root, self.now, self.rules = Path(root), now, rules()
        (self.root / "data/chess").mkdir(parents=True, exist_ok=True)
        (self.root / "raw/chess").mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "data/chess.sqlite3")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS games (id TEXT PRIMARY KEY, raw TEXT);
            CREATE TABLE IF NOT EXISTS moves (call TEXT PRIMARY KEY, game TEXT, at REAL, raw TEXT);
        """)

    def get(self, id):
        row = self.db.execute("SELECT raw FROM games WHERE id=?", (id,)).fetchone()
        if not row:
            raise ValueError("没找到这盘棋。")
        return json.loads(row[0])

    def save(self, game):
        self.db.execute("INSERT OR REPLACE INTO games VALUES (?, ?)",
                        (game["id"], json.dumps(game, ensure_ascii=False)))

    def call(self, id, action, args):
        if action == "list":
            games = [json.loads(r[0]) for r in self.db.execute(
                "SELECT raw FROM games ORDER BY (SELECT MIN(rowid) FROM moves WHERE game=games.id) DESC")]
            return {"state": "done", "text": "\n".join(g["name"] for g in games) or "还没有开过棋局。",
                    "cursor": json.dumps({"games": [{k: g[k] for k in ("id", "name", "kind", "paired", "turn", "mine")} for g in games],
                                          "kinds": {k: r.NAME for k, r in self.rules.items()}})}
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            previous = self.db.execute("SELECT raw FROM moves WHERE call=?", (id,)).fetchone()
            if previous:
                game = json.loads(previous[0])
                if action == "new":
                    game = self.get(game["id"])
            elif action == "new":
                actor = args.get("actor", "我")
                if (args["kind"] not in self.rules or args["mode"] not in ("自己", "一起")
                        or args["color"] not in ("黑", "白") or actor not in ("我", "他")):
                    raise ValueError("这盘棋没开成。")
                rule = self.rules[args["kind"]]
                color = 1 if args["color"] == "黑" else 2
                name = f"{rule.NAME} · {datetime.fromtimestamp(self.now()):%Y-%m-%d}" if actor == "他" else args["name"]
                game = {"id": uuid4().hex, "name": name, "kind": args["kind"], "board": rule.start(), "turn": 1,
                        "mine": color if actor == "我" else 3 - color, "paired": args["mode"] == "一起",
                        "winner": 0, "note": "", "revision": 0, "actor": actor, "last": []}
                self.save(game)
            else:
                game = self.get(args["game"])
                if action == "move":
                    self.move(game, args)
                    self.save(game)
                elif action != "open":
                    raise ValueError("没有这个做法。")
            if action in ("new", "move") and not previous:
                self.db.execute("INSERT INTO moves VALUES (?, ?, ?, ?)",
                                (id, game["id"], self.now(), json.dumps(game, ensure_ascii=False)))
        result = self.view(game)
        if action == "new" and args.get("actor") == "他":
            result["text"] = f"他摆了一盘{self.rules[game['kind']].NAME}，在等我。\n" + result["text"]
        return result

    def move(self, game, args):
        actor = args.get("actor", "我")
        if args["revision"] != game["revision"]:
            raise ValueError("棋盘刚变了，刚才那步没落下去。")
        if not game["turn"]:
            raise ValueError("这盘已经下完了。")
        if actor not in ("我", "他") or (actor == "他" and not game["paired"]):
            raise ValueError("这盘是我自己在下。")
        color = game["mine"] if actor == "我" else 3 - game["mine"]
        if game["paired"] and color != game["turn"]:
            raise ValueError("还没轮到落子。")
        row, column = args["row"] - 1, args["column"] - 1
        rule = self.rules[game["kind"]]
        if (row, column) not in rule.legal(game["board"], game["turn"]):
            raise ValueError("这里不能落子。")
        game["turn"], game["winner"], game["note"] = rule.play(game["board"], game["turn"], row, column)
        game["revision"] += 1
        game["actor"], game["last"] = actor, [row, column]

    def view(self, game):
        rule = self.rules[game["kind"]]
        path = self.root / f"raw/chess/{uuid4().hex}.webp"
        picture(game, rule, path)
        cursor = game | {"legal": rule.legal(game["board"], game["turn"]) if game["turn"] else [],
                         "colors": PAINT, "surface": rule.SURFACE,
                         "placement": rule.PLACEMENT, "stars": rule.STARS}
        # 棋盘网页隔一会儿来读一次这份
        page = self.root / f"data/chess/{game['id']}.json"
        page.with_suffix(".new").write_text(json.dumps(cursor | {"text": words(game)}, ensure_ascii=False), encoding="utf-8")
        page.with_suffix(".new").replace(page)
        return {"state": "done", "text": words(game), "images": [path.relative_to(self.root).as_posix()],
                "cursor": json.dumps(cursor, ensure_ascii=False)}


if __name__ == "__main__":
    request = json.load(sys.stdin)
    chess = Chess(os.environ["SANDBOX_ROOT"])
    try:
        result = chess.call(request["id"], request["action"], request["args"])
    except ValueError as error:
        result = {"state": "failed", "text": str(error)}
    finally:
        chess.db.close()
    print(json.dumps(result, ensure_ascii=False))
