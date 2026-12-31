"""面对面的画面、拼图和看过的回执。"""
import asyncio
from collections import deque
from io import BytesIO
from uuid import uuid4

from PIL import Image

from .. import config
from ..hands import Outcome
from ..received import clock as hour
from ..seeing.pictures import board
from ..things import Rejected, Unavailable


class Vision:
    def __init__(self, face):
        self.face = face
        self.pictures = face.pictures
        self.clock = face.clock
        self.latest = {}  # 每台还没看的最新一张：（图, 几点, 取景窗编号, 阶段）
        self.seen = {}  # 每台她上次看到的：（文件, 几点）
        self.eyes = asyncio.Event()

    def watching(self, device):
        return (self.face.see and self.face.online and self.face.devices.get(device.id) is device and self.face.together(device)
                and device.switches["picture"] and not self.face.asleep())

    def status(self, device):
        if not self.watching(device):
            return ""
        if device.confirmed is not None:
            return f"最近一张画面是{hour(device.confirmed)}的。"
        return "刚请了画面，还没到。"

    async def request(self, target):
        device = self.face.devices.get(target)
        if not device or not self.watching(device):
            return Outcome("现在没法取这台的画面。" + await self.face.situation(), "failed")
        device.request = uuid4().hex
        await self.face.send(target, {"type": "look", "request": device.request})
        return Outcome("已请这台再送一张当下的画面。")

    def reset(self, device):
        device.vision += 1
        device.confirmed = None
        device.lost = 0
        device.owed = False
        device.request = ""
        device.awaiting = ""
        device.follow = ()
        if device.writing:
            device.writing.cancel()
            device.writing = None
        device.views.clear()
        device.notes.clear()
        device.frames.clear()
        self.seen.pop(device.id, None)
        self.latest.pop(device.id, None)
        if device.id in self.face.continued:
            for part in self.face.continued[device.id]:
                if part.get("file"):
                    self.pictures.drop(part["file"])
                    part["file"] = ""
            self.face.store.put("face_mic", self.face.continued)

    def update_lens(self, device, message):
        if "view" in message and self.watching(device) and device.lens != message["view"]:
            self.reset(device)
            device.lens = message["view"]

    async def receive(self, device, message, frames):
        requested = bool(device.request and message.get("request") == device.request)
        if message["type"] == "missed":
            if requested:
                device.request = ""
                device.lost += 1
                self.face._came(uuid4().hex, "刚才那张没取到。", self.clock.now(), self.clock.now(), checked=True, directed=False)
            return
        if message.get("stage") in ("write", "full", "cell") and message.get("view") != device.lens:
            return
        if not self.watching(device):
            return
        self.update_lens(device, message)
        at = message.get("at", 0) + device.offset
        data = frames[0]
        stage = message.get("stage", "")
        if requested:
            device.request = ""
        if stage == "cell":
            self.remember(device, data, at)
            return
        if stage in ("full", "write"):
            if device.follow != (stage, at, self.seen.get(device.id)):
                return
            device.follow = ()
            if stage == "write":
                self.write_picture(device, data, at)
                return
            requested = True
        if stage == "main" or requested:
            await self.look(device, data, at, message.get("view"), requested, stage)
            return
        if device.id in self.latest:
            raw, when, _, _ = self.latest[device.id]
            self.remember(device, raw, when)
        self.latest[device.id] = (data, at, message.get("view"), stage)
        self.eyes.set()

    def picture(self, data):
        """客户端的图先限大小、解码；坏图不影响同条消息里的字和声音。"""
        if len(data) > config.FACE_BYTES:
            return ""
        try:
            with Image.open(BytesIO(data), formats=("WEBP", "PNG", "JPEG")) as image:
                if image.width * image.height > 1920 * 1080:
                    return ""
                image.load()
        except (OSError, ValueError, Image.DecompressionBombError):
            return ""
        return self.pictures.add(data)

    def remember(self, device, data, at):
        try:
            with Image.open(BytesIO(data), formats=("WEBP", "PNG", "JPEG")) as image:
                if image.width * image.height <= 1920 * 1080:
                    image.thumbnail((config.WEB_FRAME_WIDTH, config.WEB_FRAME_HEIGHT))
                    # 客户端攒的小图可能晚于新一轮判断到达，按拍摄时间合并。
                    frames = dict(device.frames)
                    frames[at] = image.convert("RGB")
                    device.frames = deque(sorted(frames.items()), maxlen=config.FACE_CELLS)
        except (OSError, ValueError, Image.DecompressionBombError):
            return  # 坏帧不进入拼图

    def images(self, device, file, at):
        cells = [(when - at, frame) for when, frame in device.frames if when < at]
        device.frames = deque(((t, f) for t, f in device.frames if t > at), maxlen=config.FACE_CELLS)
        return [self.pictures._save(board(cells)), file] if cells else [file]

    def shown(self, device, file, at):
        if device.id not in self.seen or at >= self.seen[device.id][1]:
            self.seen[device.id] = (file, at)
            device.owed = False
            device.follow = ()

    def attach(self, device, id, text, at, view, *, raw=b"", files=(), first_at=None):
        """原图先校验。低清判断和续段已验过的文件直接复用，只在交付时消费拼图和摘要。"""
        if raw and self.watching(device):
            file = self.picture(raw)
            if file:
                files = (file,)
        if not files:
            return text, []
        self.shown(device, files[-1], at)
        if view is not None:
            device.views[id] = view
        images = self.images(device, files[0], at if first_at is None else first_at)
        images.extend(files[1:])
        return self.with_glimpses(device, text, at), images

    def may_ask(self, device):
        now = self.clock.now()
        while device.asks and now - device.asks[0] >= config.FACE_WINDOW:
            device.asks.popleft()
        if len(device.asks) >= config.FACE_ASKS:
            return False
        device.asks.append(now)
        return True

    def write_picture(self, device, data, at):
        # 忙时不排第二张。只有摘要可以和下一次低清判断并行。
        if device.writing and not device.writing.done():
            return
        if not self.may_ask(device):
            return
        before = self.seen[device.id]
        generation = device.vision

        async def write():
            if generation != device.vision or before != self.seen.get(device.id):
                return
            file = self.picture(data)
            if not file:
                device.lost += 1
                return
            try:
                note = await self.face.senses.glimpse(before[0], file)
                if generation == device.vision and before == self.seen.get(device.id) and self.watching(device):
                    device.notes.append((at, note[:config.FACE_NOTE_LENGTH]))
                    while len(device.notes) > config.FACE_NOTES or sum(len(n) for _, n in device.notes) > config.FACE_NOTE_TOTAL:
                        device.notes.pop(0)
                        device.lost += 1
            except (Unavailable, Rejected):
                if generation == device.vision:
                    device.lost += 1
            finally:
                self.pictures.drop(file)

        device.writing = self.face.workers.create_task(write())

    async def look(self, device, data, at, view=None, requested=False, stage=""):
        """首图或到点直接交主图。平时先问低清图，只向新客户端索取判定所需的那一版。"""
        generation = device.vision
        previous = self.seen.get(device.id)
        probe = stage == "probe"
        short, long = config.FACE_GAPS[self.face.cadence]
        gap = at - previous[1] if previous else 0
        waiting = device.awaiting and self.clock.now() - device.sent_at < config.FACE_WAIT
        ready = not waiting and gap >= short * self.face.pace
        due = not previous or ready and (device.owed or gap >= long * self.face.pace)

        async def reply(action):
            if probe:
                if action in ("full", "write"):
                    device.follow = (action, at, previous)
                await self.face.send(device.id, {"type": "pick", "view": view, "at": at - device.offset, "action": action})

        if not requested and not due and stage == "main":
            # 附在话里的画面也会推迟下一张主图，以服务端的上次交图时间为准。
            await self.face.send(device.id, {"type": "pick", "view": view, "at": at - device.offset,
                                             "action": "defer", "previous": previous[1] - device.offset})
            return
        if not requested and previous and gap < 0:
            await reply("skip")
            return
        if not requested and not due and device.owed:
            self.remember(device, data, at)
            await reply("owed")
            return
        file = self.picture(data)
        if not file:
            device.lost += 1
            await reply("retry")
            return
        try:
            if not requested and not due:
                self.remember(device, data, at)
                if not self.may_ask(device):
                    await reply("skip")
                    return
                try:
                    important = await self.face.senses.important(previous[0], file)
                except (Unavailable, Rejected):
                    if generation == device.vision:
                        device.lost += 1
                        await reply("retry")
                    return
                if generation != device.vision or not self.watching(device):
                    return
                if previous != self.seen.get(device.id):
                    await reply("skip")
                    return
                if not important:
                    if device.writing and not device.writing.done() or len(device.asks) >= config.FACE_ASKS:
                        await reply("skip")
                    elif probe:
                        await reply("write")
                    else:
                        self.write_picture(device, data, at)
                    return
                if not ready:
                    device.owed = True
                    await reply("owed")
                    return
            if probe:
                await reply("full")
                return
            id = uuid4().hex
            text, images = self.attach(device, id, "眼前", at, view, files=(file,))
            if not requested or stage == "full":
                device.awaiting, device.sent_at = id, self.clock.now()
            self.face._came(id, text, at, at, images=images)
            file = ""
        finally:
            if file:
                self.pictures.drop(file)

    def with_glimpses(self, device, text, at):
        lines = [f"{hour(when)} {note}" for when, note in device.notes if when <= at]
        device.notes = [(when, note) for when, note in device.notes if when > at]
        if device.lost:
            lines.append(f"漏看了{device.lost}张")
            device.lost = 0
        return text + (f"（刚才看到：{'；'.join(lines)}）" if lines else "")

    async def finished(self, device, given):
        # 收到字节或仅生成摘要都不算看过。原图交给她、这一轮结束后才回星标。
        if device.awaiting and any(g.item.id == device.awaiting and g.mode == "original" for g in given):
            device.awaiting = ""
        if not device.views:
            return
        for entry in given:
            view = device.views.pop(entry.item.id, None)
            if view is not None and entry.mode == "original" and entry.item.images and self.watching(device):
                device.confirmed = entry.item.ended
                await self.face.send(device.id, {"type": "frame_seen", "view": view})

    async def watch(self):
        while True:
            await self.eyes.wait()
            self.eyes.clear()
            for id, (data, at, view, stage) in list(self.latest.items()):
                del self.latest[id]
                device = self.face.devices.get(id)
                if device and self.watching(device):
                    await self.look(device, data, at, view, stage=stage)
