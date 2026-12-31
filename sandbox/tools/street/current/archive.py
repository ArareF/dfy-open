"""走街：路和字一直留，照片到期清掉，收藏的留下。"""
import json
from math import asin, cos, floor, pi, radians, sin, sqrt
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

IMAGE_SECONDS = 30 * 86400  # 没收藏的图留多久
HISTORY_COUNT = 50


class Places:
    """经纬度每一度一桶，先找附近，再查最近距离能覆盖到的格子。"""
    def __init__(self, path):
        self.buckets = {}
        with path.open(encoding="utf-8") as source:
            for line in source:
                lat, lon, country, prefecture = line.rstrip("\n").split("\t")
                lat, lon = float(lat), float(lon)
                self.buckets.setdefault((min(89, floor(lat)), floor(lon) % 360), []).append(
                    (radians(lat), radians(lon), country, prefecture))
        if not self.buckets:
            raise ValueError("地点表是空的。")

    def nearest(self, lat, lon):
        row, column = min(89, floor(lat)), floor(lon) % 360
        latitude, longitude = radians(lat), radians(lon)

        def distance(place):
            return sin((place[0] - latitude) / 2) ** 2 + cos(latitude) * cos(place[0]) * sin((place[1] - longitude) / 2) ** 2

        radius, nearby = 0, []
        while not nearby:
            for y in range(max(-90, row - radius), min(89, row + radius) + 1):
                for x in range(column - radius, column + radius + 1):
                    if radius == 0 or abs(y - row) == radius or abs(x - column) == radius:
                        nearby.extend(self.buckets.get((y, x % 360), ()))
            radius += 1
        best = min(nearby, key=distance)
        closest = distance(best)
        angle = 2 * asin(min(1, sqrt(closest)))
        reach = angle * 180 / pi
        width = 180 if abs(latitude) + angle >= pi / 2 else asin(min(1, sin(angle) / cos(latitude))) * 180 / pi
        for y in range(max(-90, floor(lat - reach)), min(89, floor(lat + reach)) + 1):
            for x in range(floor(lon - width), min(floor(lon - width) + 359, floor(lon + width)) + 1):
                for place in self.buckets.get((y, x % 360), ()):
                    candidate = distance(place)
                    if candidate < closest:
                        best, closest = place, candidate
        return {"country": best[2], "prefecture": best[3] if best[2] == "JP" else ""}


class Archive:
    def __init__(self, root, now=time.time):
        self.root, self.now = Path(root), now
        self.places = Places(Path(__file__).with_name("places.tsv"))
        self.folder = self.root / "data/street"
        (self.folder / "images").mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.folder / "walks.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS visits (
                id TEXT PRIMARY KEY, trip TEXT, at REAL, street TEXT, lat REAL, lon REAL,
                url TEXT, note TEXT, kept INTEGER, image TEXT);
            CREATE TABLE IF NOT EXISTS state (id TEXT PRIMARY KEY, raw TEXT);
        """)

    def state(self):
        row = self.db.execute("SELECT raw FROM state WHERE id='current'").fetchone()
        return json.loads(row[0]) if row else {"visit": "", "trip": "", "route": [], "step": 0}

    def save(self, state):
        self.db.execute("INSERT OR REPLACE INTO state VALUES ('current', ?)", (json.dumps(state),))

    def visit(self, id):
        row = self.db.execute("SELECT * FROM visits WHERE id=?", (id,)).fetchone()
        if not row:
            raise ValueError("还没有走到过那里。")
        return dict(row)

    def record(self, state, street, lat, lon, url, image):
        id = uuid4().hex
        name = f"images/{id}.webp"
        (self.folder / name).write_bytes(image)
        with self.db:
            self.db.execute("INSERT INTO visits VALUES (?, ?, ?, ?, ?, ?, ?, '', 0, ?)",
                            (id, state["trip"], self.now(), street, lat, lon, url, name))
            state["visit"] = id
            self.save(state)
        self.publish()
        return self.show(id)

    def show(self, id):
        visit = self.visit(id)
        images = [f"data/street/{visit['image']}"] if visit["image"] else []
        return {"state": "done", "text": f"我在{visit['street']}。" + (
                    "" if images else "那天的照片已经删了。") + visit["note"],
                "images": images, "cursor": json.dumps({"visit": id}, ensure_ascii=False),
                "focus": {"place": "street", "label": "走街"}}

    def history(self, street):
        rows = [dict(r) for r in self.db.execute(
            "SELECT id, street, at, note FROM visits WHERE instr(street, ?) > 0 ORDER BY at DESC, rowid DESC LIMIT ?",
            (street, HISTORY_COUNT))]
        text = "\n".join(dict.fromkeys(r["street"] for r in rows)) if rows else "这条街还没走过。"
        return {"state": "done", "text": text, "cursor": json.dumps(rows, ensure_ascii=False)}

    def edit(self, id, field, value):
        self.visit(id)
        with self.db:
            self.db.execute(f"UPDATE visits SET {field}=? WHERE id=?", (value, id))
        self.publish()
        return self.show(id)

    def clean(self):
        cutoff = self.now() - IMAGE_SECONDS
        with self.db:
            for row in self.db.execute("SELECT id, image FROM visits WHERE kept=0 AND at<=? AND image!=''", (cutoff,)):
                (self.folder / row["image"]).unlink(missing_ok=True)
                self.db.execute("UPDATE visits SET image='' WHERE id=?", (row["id"],))
        self.publish()

    def publish(self):
        # 放在带令牌的小网站里；不把行程和随手写的话公开给陌生人。
        visits = [dict(r) for r in self.db.execute("SELECT * FROM visits ORDER BY at, rowid")]
        for visit in visits:
            visit.update(self.places.nearest(visit["lat"], visit["lon"]))
        target = self.folder / "walks.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(visits, ensure_ascii=False), encoding="utf-8")
        temporary.replace(target)
