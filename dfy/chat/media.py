"""聊天里的图、声音、视频和文件。对应「原样存着」「发东西」。"""
import asyncio
import mimetypes
import os
import subprocess
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from PIL import Image

from .. import config
from ..things import Refused, Unavailable
from ..seeing.pictures import board


class Media:
    def __init__(self, store, clock, pictures, hear, pack, transport=None):
        self.db, self.clock, self.pictures = store.db, clock, pictures
        self.files, self.hear, self.pack = pictures.files, hear, pack
        self.http = httpx.AsyncClient(transport=transport, timeout=config.CHAT_TIMEOUT)
        self.db.execute("CREATE TABLE IF NOT EXISTS chat_files (source TEXT, file TEXT PRIMARY KEY, kind TEXT, at REAL)")
        if "name" not in {r["name"] for r in self.db.execute("PRAGMA table_info(chat_files)")}:
            self.db.execute("ALTER TABLE chat_files ADD COLUMN name TEXT NOT NULL DEFAULT ''")
        if "heard" not in {r["name"] for r in self.db.execute("PRAGMA table_info(chat_files)")}:
            self.db.execute("ALTER TABLE chat_files ADD COLUMN heard TEXT")

    async def download(self, url):
        host = urlsplit(url).hostname or ""
        if urlsplit(url).scheme not in ("http", "https") or not any(
                host == domain or host.endswith("." + domain) for domain in config.CHAT_MEDIA_HOSTS):
            raise Refused("附件的地址打不开。")
        async with self.http.stream("GET", url) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > config.CHAT_FILE_BYTES:
                    raise Refused("附件太大，没收下来。")
        return bytes(data)

    async def receive(self, source, kind, data, name="", voice_text=None, *, video_preview=None):
        if kind == "image":
            return "", self.pictures.views(data), ""
        suffix = Path(name).suffix if kind == "file" else ".opus" if kind == "voice" else ".mp4"
        if kind == "voice":
            data = await self.pack(data)
        file = uuid4().hex + suffix
        (self.files / file).write_bytes(data)
        with self.db:
            self.db.execute("INSERT INTO chat_files VALUES (?, ?, ?, ?, ?, ?)",
                            (source, file, kind, self.clock.now(), Path(name.replace('\\', '/')).name, voice_text))
        if kind == "voice":
            if voice_text is not None:
                return f"（语音）{voice_text}" if voice_text else "（发了一段语音，没转出字）", (), voice_text
            return "（一段语音）", (), ""
        if kind == "video":
            preview = video_preview if video_preview is not None else await self.video(self.files / file)
            return "（发了一段视频）", (self.pictures._save(preview, file),), ""
        return f"（发了一个文件：{self.name(self.files / file)}）", (), ""

    def keep(self, data, name):
        """下载来的文件，留在她电脑里。交回在哪。"""
        file = Path("下载") / Path(name).name
        (self.files / file.parent).mkdir(exist_ok=True)
        (self.files / file).write_bytes(data)
        return file.as_posix()

    def attachments(self, source):
        return [(r["kind"], self.files / r["file"]) for r in self.db.execute(
            "SELECT kind, file FROM chat_files WHERE source=? ORDER BY rowid", (source,))]

    def name(self, file):
        row = self.db.execute("SELECT name FROM chat_files WHERE file=?", (file.name,)).fetchone()
        return row["name"] if row and row["name"] else file.name

    def for_item(self, item):
        attachments = self.attachments(item.id)
        images = dict.fromkeys(self.pictures.original(file) for file in item.images)
        return [("image", file) for file in images if file not in {p for _, p in attachments}] + attachments

    def forget(self, source):
        with self.db:
            self.db.execute("UPDATE chat_files SET source='' WHERE source=?", (source,))

    async def check(self, private, kind, value):
        if kind == "text":
            return await private(value)
        if kind == "image":
            shown = self.pictures.views(Path(value).read_bytes())
            try:
                return await private("", shown)
            finally:
                for file in shown:
                    self.pictures.drop(file)
        if kind == "voice":
            words, sound = await self.hear(value.read_bytes())
            return await private(words + "\n" + sound)
        if kind == "file":
            try:
                text = value.read_text(encoding="utf-8")
            except (UnicodeError, OSError) as error:
                raise Refused("这个文件查不了会不会带出他的私事，先没发。") from error
            return await private(value.name + "\n" + text)
        # 视频：拼几帧成一张，声音听一遍
        frames = self.pictures._save(await self.video(value))
        try:
            sound = await self.pack(value.read_bytes())
        except Unavailable:
            sound = b""  # 没有声音
        try:
            words = " ".join(await self.hear(sound)) if sound else ""
            return await private(words, (frames,))
        finally:
            self.pictures.drop(frames)

    async def check_bytes(self, private, name, data):
        """还没存下来的一份东西，查完就扔。"""
        kind = (mimetypes.guess_type(name)[0] or "").split("/")[0]
        file = self.files / f"{uuid4().hex}-{Path(name).name}"
        file.write_bytes(await self.pack(data) if kind == "audio" else data)
        try:
            return await self.check(private, {"audio": "voice"}.get(kind, kind if kind in ("image", "video") else "file"), file)
        finally:
            file.unlink()

    async def ffmpeg(self, file, at, *args):
        """从视频里取一张图。"""
        process = await asyncio.create_subprocess_exec(
            "ffmpeg", "-v", "error", "-protocol_whitelist", "file", "-ss", str(at), "-i", str(file),
            *args, "-f", "image2pipe", "-vcodec", "png", "pipe:1",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
        image, _ = await _output(process)
        if process.returncode or not image:
            raise Refused("视频的画面看不了。")
        return image

    async def video(self, file):
        process = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1", str(file),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
        duration, _ = await _output(process)
        if process.returncode:
            raise Refused("视频的画面看不了。")
        duration = float(duration)
        frames = []
        for n in range(config.WEB_VIDEO_FRAMES):
            at = duration * n / config.WEB_VIDEO_FRAMES
            image = await self.ffmpeg(file, at, "-frames:v", "1", "-vf",
                                      f"scale={config.WEB_FRAME_WIDTH}:{config.WEB_FRAME_HEIGHT}:force_original_aspect_ratio=decrease")
            with Image.open(BytesIO(image)) as frame:
                frames.append((at, frame.copy()))
        return board(frames)

    def clean(self):
        old = self.clock.now() - config.PICTURE_SECONDS
        with self.db:
            for row in self.db.execute("SELECT file FROM chat_files WHERE at < ?", (old,)).fetchall():
                if not self.db.execute("SELECT 1 FROM picture_originals JOIN pictures USING(file) "
                                       "WHERE original=? AND name!=''", (row["file"],)).fetchone():
                    (self.files / row["file"]).unlink(missing_ok=True)
            self.db.execute("DELETE FROM chat_files WHERE at < ?", (old,))

    async def close(self):
        await self.http.aclose()


async def _output(process):
    try:
        return await process.communicate()
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()
        await process.communicate()
        raise
