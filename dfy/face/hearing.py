"""面对面的听写、续段、录音和周围的声音。"""
import asyncio
from dataclasses import replace
from uuid import uuid4

from .. import config
from ..hands import Outcome
from ..received import clock as hour
from ..things import Place, Rejected, Unavailable
from .senses import fits_recording

AROUND = Place("around", "", "周围", "")


class Hearing:
    def __init__(self, face):
        self.face = face
        self.store = store = face.store
        self.clock = face.clock
        self.sounds = face.pictures.files
        self.hearing = set()
        self.continued = store.get("face_mic", {})
        self.summary = ((), "")
        self.ears = {source: asyncio.Queue() for source in ("mic", "talk", "sound")}
        store.db.execute("CREATE TABLE IF NOT EXISTS face_sounds (id TEXT PRIMARY KEY, file TEXT, at REAL)")
        store.db.execute("CREATE TABLE IF NOT EXISTS face_heard (device TEXT, id TEXT, text TEXT, arrival TEXT, at REAL, "
                         "PRIMARY KEY(device, id))")
        if "at" not in {r["name"] for r in store.db.execute("PRAGMA table_info(face_heard)")}:
            # 旧库没有完成时间，从升级时起再保留一个重传窗口。
            with store.db as db:
                db.execute("ALTER TABLE face_heard ADD COLUMN at REAL")
                db.execute("UPDATE face_heard SET at=? WHERE text IS NOT NULL", (self.clock.now(),))

    def listening(self, device):
        return (self.face.hear and self.face.online and not self.face.asleep() and self.face.devices.get(device.id) is device
                and self.face.together(device))

    def enabled(self, device, source):
        if source == "mic" and device.kind == "desktop":
            return self.face.available(device.id) is device and device.switches["mic"]
        return self.listening(device) and device.switches[source]

    def reset_listening(self, device):
        # 她停听或离开，不能截断他正在说的输入。
        self.reset(device, ("sound",) if device.kind == "desktop" else ("mic", "sound"))

    def reset(self, device, sources=("mic", "sound")):
        for source in sources:
            device.audio[source] += 1
        if "mic" in sources:
            self.forget_parts(device.id)

    def forget_parts(self, id):
        if id in self.continued:
            for part in self.continued.pop(id):
                if part.get("file"):
                    self.face.pictures.drop(part["file"])
            self.store.put("face_mic", self.continued)

    async def receive(self, device, message, data):
        if "id" in message:
            key = (device.id, message["id"])
            row = self.store.db.execute("SELECT text FROM face_heard WHERE device=? AND id=?", key).fetchone()
            if row and row["text"] is not None:
                await self.heard(device, message, row["text"])
                return
            if key in self.hearing:
                return
            with self.store.db as db:
                db.execute("INSERT OR IGNORE INTO face_heard (device, id, text, arrival) VALUES (?, ?, NULL, '')", key)
            self.hearing.add(key)
        source = message["from"]
        if device.switches["private"] or source != "talk" and not self.enabled(device, source):
            if "id" in message:
                self.hearing.discard(key)
                with self.store.db as db:
                    db.execute("DELETE FROM face_heard WHERE device=? AND id=? AND text IS NULL", key)
                await self.heard(device, message, "")
            return
        await self.ears[source].put((device, message, data, device.audio[source], device.vision))

    async def listen(self, queue):
        while True:
            device, message, data, audio_epoch, vision = await queue.get()
            raw = data[1] if len(data) > 1 else b""
            delay = config.RETRY_FIRST
            while True:
                try:
                    _, heard = await self.hear(device, message, data[0], epoch=audio_epoch, vision=vision, raw=raw)
                    break
                except Rejected:
                    heard = ""
                    break
                except Unavailable:
                    if delay == config.RETRY_FIRST:
                        self.face.tell("这会儿听不见声音，先留着，好了再听。", True)
                        await self.face.note("她这会儿听不见声音，先留着，恢复后再听。")
                    await self.clock.sleep(delay)
                    delay = min(delay * config.RETRY_FACTOR, config.RETRY_MAX)
            if "id" in message:
                key = (device.id, message["id"])
                if message["from"] == "talk" and device.switches["private"]:
                    # 隐私打断了听写。客户端保留原编号，解除后再发，不确认成空白语音。
                    self.hearing.remove(key)
                    continue
                with self.store.db as db:
                    db.execute("UPDATE face_heard SET text=?, at=? WHERE device=? AND id=?",
                               (heard, self.clock.now(), *key))
                self.hearing.remove(key)
                await self.heard(device, message, heard)

    async def heard(self, device, message, text):
        if message["from"] in ("mic", "talk"):
            await self.face.send(device.id, {"type": "heard", "id": message["id"], "text": text})
        await self.face.send(device.id, {"type": "ack", "id": message["id"]})

    async def hear(self, device, message, audio, file="", epoch=None, vision=None, *, raw=b""):
        """交回图是否留下、给客户端显示的听写。"""
        talk = message["from"] == "talk"
        dictation = device.kind == "desktop" and message["from"] == "mic"
        direct = talk or dictation

        def allowed():
            if talk:
                return not device.switches["private"]
            return (epoch is None or epoch == device.audio[message["from"]]) and self.enabled(device, message["from"])
        if not allowed():
            return False, ""
        start, end = message["start"] + device.offset, message["end"] + device.offset
        words, sound = await self.face.senses.hear(audio)
        if words and not fits_recording(words, audio, end - start):
            # 按空段收尾，仍要确认收件、交付之前的有效续段和手打的配文。
            words, sound = "", ""
        if talk and message.get("caption"):
            words = (message["caption"][:config.FACE_TEXT_CHARS] + " " + words).strip()
        to_her, clean = await self.face.senses.to_her(words, sound, direct=direct) if words else (False, "")
        if not allowed():
            return False, ""
        id = message.get("id") or uuid4().hex
        if words and (direct or to_her and message["from"] == "mic"):
            await self.face.interrupt(device)
            if direct:
                self.face.wrote = device.id
        if (vision is not None and vision != device.vision) or not self.face.watching(device):
            file, raw = "", b""
        if message["from"] == "mic":
            parts = self.continued.get(device.id)
            if parts and parts[0].get("utterance") != message.get("utterance"):
                self.forget_parts(device.id)
        if message["from"] == "mic" and (message.get("more") or device.id in self.continued):
            parts = self.continued.setdefault(device.id, [])
            if to_her and clean:
                self.store_sound(id, audio, end)
                if raw:
                    file = self.face.vision.picture(raw)
                parts.append({"id": id, "utterance": message.get("utterance"), "words": clean, "speech": words, "sound": sound, "start": start, "end": end,
                              "file": file, "view": message.get("view")})
            heard = words if to_her else ""
            if not message.get("more"):
                if parts:
                    clean = "".join(p["words"] for p in parts)
                    sounds = "，".join(p["sound"] for p in parts if p["sound"])
                    text = f"{clean}（耳朵听到的{'，' * bool(sounds)}{sounds}）"
                    frames = [p for p in parts if p["file"]]
                    text, images = self.face.vision.attach(
                        device, id, text, end, frames[-1].get("view") if frames else None,
                        files=[p["file"] for p in frames], first_at=parts[0]["end"])
                    self.face._came(id, text, parts[0]["start"], end, self.face.him, images,
                                    checked=not images, device=device.id, speech="".join(p.get("speech", "") for p in parts))
                    with self.store.db as db:
                        db.executemany("UPDATE face_heard SET arrival=? WHERE device=? AND id=?",
                                       [(id, device.id, p["id"]) for p in parts])
                del self.continued[device.id]
            self.store.put("face_mic", self.continued)
            return bool(file and to_her and clean), heard
        if not words and (direct or not sound or self.face.asleep()):
            return False, ""
        self.store_sound(id, audio, end)
        text = f"{clean}（耳朵听到的{'，' * bool(sound)}{sound}）" if clean else sound
        if direct or to_her and message["from"] == "mic":
            text, images = self.face.vision.attach(device, id, text, end, message.get("view"),
                                                   raw=raw, files=(file,) if file else ())
            self.face._came(id, text, start, end, self.face.him, images, checked=bool(words) and not images,
                            speech=words, device=device.id)
            return bool(images), words
        if not self.face.asleep():
            self.face._came(id, text, start, end, place=AROUND, directed=False, checked=bool(words))
        return False, ""

    def store_sound(self, id, audio, at):
        """存下来，顺手清掉过了日子的，和那句话已经删了的。"""
        db, file = self.store.db, f"{uuid4().hex}.ogg"
        (self.sounds / file).write_bytes(audio)
        self.clean_sounds(at, id)
        with db:
            db.execute("INSERT OR REPLACE INTO face_sounds VALUES (?, ?, ?)", (id, file, at))

    def clean_sounds(self, at, id=""):
        db = self.store.db
        waiting = [p["id"] for parts in self.continued.values() for p in parts]
        cutoff = at - config.SOUND_SECONDS
        keep = f" AND id NOT IN ({','.join('?' * len(waiting))})" if waiting else ""
        old = db.execute("SELECT * FROM face_sounds WHERE at < ? OR id=? OR (id NOT IN (SELECT id FROM arrivals) "
                         "AND id NOT IN (SELECT id FROM face_heard WHERE arrival IN (SELECT id FROM arrivals))"
                         f"{keep})", (cutoff, id, *waiting)).fetchall()
        with db:
            for row in old:
                (self.sounds / row["file"]).unlink(missing_ok=True)
                db.execute("DELETE FROM face_sounds WHERE id=?", (row["id"],))
            db.execute("DELETE FROM face_heard WHERE at < ? AND text IS NOT NULL "
                       "AND id NOT IN (SELECT id FROM arrivals) AND arrival NOT IN (SELECT id FROM arrivals) "
                       "AND id NOT IN (SELECT id FROM face_sounds)" + keep, (cutoff, *waiting))

    async def with_around(self):
        """周围的声音，要跳了才写个大概。想看原话，点开「周围」。"""
        given = await self.select()
        for id in {g.item.device for g in given if g.item.device and g.item.who == self.face.him}:
            if self.face.available(id):
                await self.face.send(id, {"type": "typing"})
        new = [g for g in given if g.item.place == AROUND and g.mode == "notice"]
        if not new:
            return given
        ids = tuple(g.item.id for g in new)
        if self.summary[0] != ids:
            try:
                text = await self.face.senses.around([f"{hour(g.item.started)}到{hour(g.item.ended)} {g.item.text}" for g in new])
            except (Unavailable, Rejected):
                text = "有些动静，没听清。"
            self.summary = (ids, f"周围：{text}")
        return tuple(g if g not in new else replace(g, notice=self.summary[1] if g is new[0] else "") for g in given)

    def sound_files(self, source):
        return [self.sounds / r["file"] for r in self.store.db.execute(
            "SELECT file FROM face_sounds WHERE id=? OR id IN (SELECT id FROM face_heard WHERE arrival=?) ORDER BY at, rowid",
            (source, source))]

    async def again(self, call, args):
        files = self.face.recordings(args["source"])
        if not files:
            return Outcome("那段声音已经没了。", "failed")
        heard = [await self.face.senses.listen(file.read_bytes(), args["what"], call.items[args["source"]].text) for file in files]
        return Outcome("又仔细听了一遍：" + "\n".join(heard))
