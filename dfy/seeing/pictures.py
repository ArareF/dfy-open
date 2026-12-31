"""收到的图：WebP 预览留一周，动图和长图另留原件，收藏了的不删。对应「原样存着」。"""
from io import BytesIO
from math import ceil
from uuid import uuid4

from PIL import Image, ImageDraw, ImageOps

from .. import config

EDGE = 2048
IMAGE_BYTES = 4 * 1024 * 1024


def board(frames):
    """按时间从左到右、从上到下排，格子上写秒数。"""
    width, height, columns = config.WEB_FRAME_WIDTH, config.WEB_FRAME_HEIGHT, config.WEB_FRAME_COLUMNS
    label = 20
    image = Image.new("RGB", (width * columns, (height + label) * ceil(len(frames) / columns)), "white")
    draw = ImageDraw.Draw(image)
    for n, (at, frame) in enumerate(frames):
        frame = ImageOps.contain(frame.convert("RGB"), (width, height))
        x, y = n % columns * width, n // columns * (height + label)
        draw.text((x, y), f"{at:.2f}s", fill="black")
        image.paste(frame, (x, y + label))
    return image


class Pictures:
    def __init__(self, store, files, clock):
        self.db, self.files, self.clock = store.db, files, clock
        self.db.execute("""CREATE TABLE IF NOT EXISTS pictures (
            file TEXT PRIMARY KEY, at REAL, size INTEGER, name TEXT, about TEXT)""")
        self.db.execute("CREATE TABLE IF NOT EXISTS picture_originals (file TEXT PRIMARY KEY, original TEXT)")

    def add(self, data: bytes) -> str:
        """存下来，交回文件名。"""
        with Image.open(BytesIO(data)) as image:
            if getattr(image, "is_animated", False):
                return self._animation(image, data)
            if image.format == "WEBP" and max(image.size) <= EDGE and len(data) <= IMAGE_BYTES:
                image.load()
                return self._store(data)
            return self._save(ImageOps.exif_transpose(image))

    def views(self, data):
        """聊天长图沿长边切开，每张保留能读清的大小。"""
        with Image.open(BytesIO(data)) as image:
            if getattr(image, "is_animated", False):
                return (self._animation(image, data),)
            format = image.format
            image = ImageOps.exif_transpose(image)
            width, height = image.size
            short, long = min(image.size), max(image.size)
            if long <= short * 3:
                return (self._save(image),)
            original = self._original(data, format)
            files = []
            step = max(short * 2, ceil(long / config.PICTURES_AT_ONCE))
            for start in range(0, long, step):
                box = (0, start, width, min(height, start + step)) if height > width else (
                    start, 0, min(width, start + step), height)
                files.append(self._save(image.crop(box), original))
            return tuple(files)

    def _original(self, data, format):
        file = uuid4().hex + "." + format.lower()
        (self.files / file).write_bytes(data)
        return file

    def _animation(self, image, data):
        first = int(getattr(image, "default_image", False))
        count = min(image.n_frames - first, config.WEB_VIDEO_FRAMES)
        indices = {first + round(n * (image.n_frames - first - 1) / max(count - 1, 1)) for n in range(count)}
        frames, elapsed = [], 0
        for n in range(first, image.n_frames):
            image.seek(n)
            image.load()
            if n in indices:
                frame = ImageOps.exif_transpose(image)
                frame.thumbnail((config.WEB_FRAME_WIDTH, config.WEB_FRAME_HEIGHT))
                frames.append((elapsed, frame))
            elapsed += image.info.get("duration", 100) / 1000
        return self._save(board(frames), self._original(data, image.format))

    def _save(self, image, original=""):
        image.thumbnail((EDGE, EDGE))
        image = image.convert("RGBA" if image.mode in ("RGBA", "LA") or "transparency" in image.info else "RGB")
        while True:
            out = BytesIO()
            image.save(out, "WEBP", quality=config.PICTURE_QUALITY)
            if out.tell() <= IMAGE_BYTES:
                break
            image.thumbnail((max(1, image.width * 3 // 4), max(1, image.height * 3 // 4)))
        return self._store(out.getvalue(), original)

    def _store(self, data, original=""):
        file = uuid4().hex + ".webp"
        (self.files / file).write_bytes(data)
        with self.db:
            self.db.execute("INSERT INTO pictures VALUES (?, ?, ?, '', '')",
                            (file, self.clock.now(), len(data)))
            if original:
                self.db.execute("INSERT INTO picture_originals VALUES (?, ?)", (file, original))
        self._prune()
        return file

    def _prune(self):
        old = self.clock.now() - config.PICTURE_SECONDS
        rows = self.db.execute("SELECT file, at, size FROM pictures WHERE name='' AND size>0 ORDER BY at DESC, rowid DESC").fetchall()
        total, originals = 0, set()
        for row in rows:
            total += row["size"]
            original = self.original(row["file"])
            if original.name != row["file"] and original not in originals and original.exists():
                total += original.stat().st_size
                originals.add(original)
            if row["at"] < old or total > config.PICTURES_BYTES:
                (self.files / row["file"]).unlink(missing_ok=True)
                self._drop_original(row["file"])
                self._set(row["file"], "size", 0)
        with self.db:
            self.db.execute("DELETE FROM pictures WHERE size=0 AND about=''")

    def drop(self, file):
        """用不上了，马上删。"""
        (self.files / file).unlink()
        self._drop_original(file)
        with self.db:
            self.db.execute("DELETE FROM pictures WHERE file=?", (file,))

    def original(self, file):
        row = self.db.execute("SELECT original FROM picture_originals WHERE file=?", (file,)).fetchone()
        return self.files / (row["original"] if row else file)

    def _drop_original(self, file):
        original = self.original(file)
        with self.db:
            self.db.execute("DELETE FROM picture_originals WHERE file=?", (file,))
        if original.name != file and not self.db.execute(
                "SELECT 1 FROM picture_originals WHERE original=?", (original.name,)).fetchone():
            original.unlink(missing_ok=True)

    def _set(self, file, column, value):
        with self.db:
            self.db.execute(f"UPDATE pictures SET {column}=? WHERE file=?", (value, file))

    def has(self, file):
        return (self.files / file).exists()

    def about(self, file):
        row = self.db.execute("SELECT about FROM pictures WHERE file=?", (file,)).fetchone()
        return row["about"] if row else ""

    def describe(self, file, text):
        self._set(file, "about", text)

    def keep(self, file, name):
        self._set(file, "name", name)

    def kept(self):
        """收藏的：名字 → 文件。"""
        return {r["name"]: self.original(r["file"]) for r in self.db.execute("SELECT * FROM pictures WHERE name!=''")}
