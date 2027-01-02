"""电脑端的采集和传输进程。stdin 是控制 JSON；stdout 是长度头、JSON、二进制声音。"""
import asyncio
import contextlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import time
from uuid import uuid4
import zipfile

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from media import EchoCanceller, Pictures, Segmenter, SpeechDetector
from outbox import Outbox
import update
import windows

HERE = Path(__file__).resolve().parent
C = json.loads((HERE / "config.json").read_text(encoding="utf-8"))


@dataclass
class Pause:
    # 和排队中的停顿段共用，编码时又开口也能在实际发出后补通知。
    at: float = 0.0
    sent: bool = False


def emit(message, data=b""):
    encoded = json.dumps(message, ensure_ascii=False).encode()
    sys.stdout.buffer.write(struct.pack("<I", len(encoded)) + encoded + struct.pack("<I", len(data)) + data)
    sys.stdout.buffer.flush()


class Desktop:
    def __init__(self, parent, directory):
        self.parent, self.directory = parent, directory
        self.outbox = Outbox(directory / "pending.sqlite")
        self.settings = {}
        self.state = {"watching": False, "listening": False, "here": False}
        self.present, self.connected, self.sound, self.blocked_sound = True, False, False, False
        self.blocked_until = 0.0
        self.echo = self.speech = None
        self.mic_quiet_until = 0.0
        self.headphones = False
        self.key_changed = asyncio.Event()
        self.utterance = ""
        self.mic_segments = asyncio.Queue()
        self.screen = [0, 0, 1920, 1080]
        self.seen_screen = self.screen[:]
        self.view = 0
        self.request = ""
        self.have = set()
        self.lock = asyncio.Lock()
        self.changed = asyncio.Event()
        self.configured = asyncio.Event()
        self.stop = asyncio.Event()
        self.looking = asyncio.Lock()
        self.hidden = asyncio.Event()  # 她的窗口已经从截图里藏好了
        self.asked = asyncio.Event()  # 他点了检查更新
        self.capture_epoch = {"mic": 0, "sound": 0}
        self.faults = {"mic": 0, "sound": 0, "picture": 0}  # 连着几次没录到、没截到
        self.upgrade = {}
        self.pictures = Pictures(C)

    def renew_view(self):
        # 观看变化、换屏和重连都让上一轮正在采集的画面失效。
        self.view += 1
        self.request = ""
        self.pictures = Pictures(C)

    def sharing(self):
        """六个开关，和开着但坏了的那几样。自己重试一次就好的不算坏。"""
        return {"switches": self.settings["switches"], "broken": [k for k, n in self.faults.items() if n >= C["broken_after"]]}

    async def tried(self, kind, worked):
        before = self.sharing()
        self.faults[kind] = 0 if worked else self.faults[kind] + 1
        if self.sharing() != before:
            await self.outgoing({"type": "switches"} | self.sharing())

    async def send(self, message, audio=b"", picture=b"", screen=None):
        socket, view = self.socket, self.view
        async with self.lock:
            if socket is not self.socket or self.settings["switches"]["private"] and message["type"] not in ("hello", "switches", "here"):
                return
            if message["type"] == "audio" and not self.allowed(message["from"]):
                if "id" in message:
                    self.outbox.ack(message["id"])
                return
            if message["type"] == "speaking" and (not self.allowed("mic") or message["utterance"] != self.utterance):
                return
            if message["type"] == "picture" or picture:
                if view == self.view and self.allowed("picture"):
                    message = message | {"view": view}
                elif message["type"] == "picture":
                    return
                else:
                    picture = b""
                    message = message | {"picture": False}
            await socket.send(json.dumps(message, ensure_ascii=False))
            if audio:
                await socket.send(audio)
            if picture:
                await socket.send(picture)
            if screen is not None and (picture or message["type"] == "picture"):
                self.seen_screen = screen
            return True

    async def outgoing(self, message, audio=b"", picture=b"", screen=None):
        if self.settings["switches"]["private"] and message["type"] not in ("switches", "here"):
            return
        if picture and not self.allowed("picture"):
            picture = b""
            message = message | {"picture": False}
        if "id" in message:
            self.outbox.put(message, audio, picture)
        if self.connected:
            try:
                return await self.send(message, audio, picture, screen)
            except ConnectionClosed:
                self.connected = False
        if message["type"] == "history" and not self.connected:
            emit({"type": "history_failed"})

    async def replay(self):
        server = self.settings["server"]

        async def send(message, audio, picture):
            if message.get("from") == "mic" and not self.allowed("mic"):
                self.outbox.ack(message["id"])
                return
            if server == self.settings["server"]:
                await self.outgoing(message, audio, picture)

        await self.outbox.replay(send)

    async def network(self):
        attempt = 0
        while not self.stop.is_set():
            await self.changed.wait()
            self.changed.clear()
            while self.settings["server"] and not self.stop.is_set():
                endpoint = self.settings["server"], self.settings["token"]
                try:
                    async with connect(self.settings["server"], max_size=C["frame_bytes"], open_timeout=10) as socket:
                        self.socket = socket
                        if endpoint != (self.settings["server"], self.settings["token"]):
                            continue
                        played = [m["say"] for m, _, _ in self.outbox.items() if m["type"] == "played"]
                        await self.send({"type": "hello", "hush": True, "token": self.settings["token"], "device": self.settings["device"],
                                         "name": self.settings["name"], "kind": "desktop", "now": time.time(),
                                         "present": self.present, "have": list(self.have) + played} | self.sharing())
                        first = json.loads(await socket.recv())
                        if endpoint != (self.settings["server"], self.settings["token"]):
                            continue
                        if first["type"] != "state":
                            raise ValueError("服务器没有交回状态")
                        self.connected, attempt = True, 0
                        self.reset_capture()
                        self.renew_view()
                        self.accept_state(first)
                        emit({"type": "connection", "online": True})
                        await self.replay()
                        async for packet in socket:
                            message = json.loads(packet)
                            kind = message["type"]
                            if kind == "ack":
                                self.outbox.ack(message["id"])
                                emit(message)
                            elif kind == "state":
                                self.accept_state(message)
                            elif kind == "say":
                                data = await socket.recv() if message["audio"] else b""
                                if not self.settings["switches"]["private"] and self.present and message["id"] not in self.have:
                                    self.have.add(message["id"])
                                    emit(message, data)
                            elif kind == "hush":
                                self.have.intersection_update([message["keep"]])
                                emit(message)
                            elif kind == "frame_seen":
                                if message["view"] == self.view:
                                    self.pictures.waiting = False
                            elif kind == "pick" and message["view"] == self.view and self.allowed("picture"):
                                action, at = message["action"], message["at"]
                                if action == "defer":
                                    self.pictures.defer(at, message["previous"])
                                    continue
                                image = self.pictures.picked(action, at)
                                if image is not None:
                                    await self.frame(image, self.screen[:], at, action)
                            elif kind == "look" and self.allowed("picture"):
                                self.request = message["request"]
                            elif kind == "point":
                                if message.get("view") == self.view and self.allowed("picture"):
                                    emit(message | {"screen": self.seen_screen})
                            else:
                                emit(message)
                    detail = ""
                except (OSError, ConnectionClosed, InvalidHandshake, ValueError, KeyError) as error:
                    detail = str(error)
                self.connected = False
                self.reset_capture()
                emit({"type": "connection", "online": False, "detail": detail})
                if self.changed.is_set():
                    self.changed.clear()
                    continue
                try:
                    await asyncio.wait_for(self.changed.wait(), C["retry"][min(attempt, len(C["retry"]) - 1)])
                    self.changed.clear()
                except TimeoutError:
                    pass
                attempt += 1

    def reset_capture(self, kinds=("mic", "sound")):
        for kind in kinds:
            self.capture_epoch[kind] += 1
        if "mic" in kinds:
            self.utterance = ""
            while not self.mic_segments.empty():
                self.mic_segments.get_nowait()

    def accept_state(self, message):
        previous = self.state
        if any(previous.get(k) != message.get(k) for k in ("here", "watching", "online", "asleep")):
            self.renew_view()
        self.state = message
        if any(previous.get(k) != message.get(k) for k in ("here", "listening", "online", "asleep")):
            self.reset_capture(("sound",))
        if previous["here"] and not message["here"]:
            self.have.clear()
        emit(message)

    def allowed(self, kind):
        if not self.settings or not self.connected or not self.present or not self.settings["present"]:
            return False
        switches = self.settings["switches"]
        if switches["private"] or not switches[kind]:
            return False
        # 麦克风是他的语音输入。只有共享画面和内放需要她在场并主动看、听。
        if kind == "mic":
            return True
        return (self.state["here"] and self.state.get("online", True) and not self.state.get("asleep")
                and self.state["watching" if kind == "picture" else "listening"])

    async def snapshot(self):
        # 先让她的窗口从截图里消失，截完就放回来，他平时自己截得到她
        epoch = self.view
        async with self.looking:
            self.hidden.clear()
            emit({"type": "hide", "on": True})
            try:
                await self.hidden.wait()
                await asyncio.sleep(C["hide_settle"])
                screen, blocked = self.screen[:], self.settings["blocked"][:]
                image, masks = await asyncio.to_thread(windows.capture, blocked, screen)
                if epoch != self.view or screen != self.screen or blocked != self.settings["blocked"] or not self.allowed("picture"):
                    raise OSError("采集条件已经改变")
            finally:
                emit({"type": "hide", "on": False})
        return self.pictures.prepare(image, masks), screen

    async def cells(self, at):
        pictures = self.pictures
        while pictures is self.pictures and pictures.cells and pictures.cells[0][0] < at and self.allowed("picture"):
            when, cell = pictures.cells.popleft()
            await self.outgoing({"type": "picture", "at": when, "stage": "cell"}, pictures.encode(cell))

    async def frame(self, image, screen, at, stage, request=""):
        pictures = self.pictures
        if stage in ("main", "full"):
            await self.cells(at)
        data = await asyncio.to_thread(pictures.part, image, stage)
        if pictures is self.pictures and self.allowed("picture"):
            await self.outgoing({"type": "picture", "stage": stage, "at": at, "request": request}, data, screen=screen)

    async def eyes(self):
        due = 0
        epoch = -1
        while True:
            if self.allowed("picture") and (self.request or time.monotonic() >= due or epoch != self.view):
                epoch = self.view
                request, self.request = self.request, ""
                try:
                    image, screen = await self.snapshot()
                    await self.tried("picture", True)
                    if epoch == self.view and self.allowed("picture"):
                        at = time.time()
                        stage = self.pictures.choose(image, at, self.state["cadence"], bool(request))
                        if stage:
                            await self.frame(image, screen, at, stage, request)
                except PermissionError:
                    if request and epoch == self.view:
                        await self.outgoing({"type": "missed", "request": request})
                    if epoch == self.view:
                        self.renew_view()
                except OSError as error:
                    if epoch != self.view:
                        continue
                    if request:
                        await self.outgoing({"type": "missed", "request": request})
                    emit({"type": "error", "text": "画面没能送出去。", "detail": str(error)})
                    await self.tried("picture", False)
                due = time.monotonic() + self.state["cadence"]["look"]
            await asyncio.sleep(C["poll"])

    async def opus(self, pcm):
        ffmpeg = str(HERE / "ffmpeg.exe") if (HERE / "ffmpeg.exe").exists() else shutil.which("ffmpeg")
        process = await asyncio.create_subprocess_exec(ffmpeg, "-v", "error", "-f", "s16le", "-ar", str(C["rate"]),
            "-ac", "1", "-i", "pipe:0", "-c:a", "libopus", "-b:a", C["opus_bitrate"], "-f", "ogg", "pipe:1",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=0x08000000)
        audio, error = await process.communicate(pcm)
        if process.returncode:
            raise OSError(error.decode(errors="replace"))
        return audio

    def playback(self, message):
        # 先关采集入口，再准许 Godot 出声。停止、切设备和正常播完都留出尾音。
        if message["on"]:
            self.mic_quiet_until = float("inf")
            emit({"type": "voice_ready", "id": message["id"]})
        else:
            self.mic_quiet_until = time.monotonic() + C["voice_tail"]

    async def send_mic(self):
        # 截屏、编码、网络等待不能堵住录音管道，否则播放期间的积压会在恢复收音后读出来。
        while True:
            segment, epoch, more, utterance, pause = await self.mic_segments.get()
            if epoch == self.capture_epoch["mic"] and self.allowed("mic"):
                try:
                    start, end, raw = segment
                    accepted = bool(raw) and await asyncio.to_thread(self.speech.accepts, raw, self.echo.last_echo_at >= start)
                    if epoch != self.capture_epoch["mic"] or not self.allowed("mic"):
                        continue
                    if not accepted:
                        if self.utterance != utterance or more:
                            continue
                        # 上一段已经发过 more。只用静音收尾，避免把被拒的声音发出去或丢掉前半句。
                        segment = end, end, b""
                    sent = await self.transmit_segment("mic", segment, epoch, more, utterance, pause is not None)
                    if pause is not None and sent:
                        pause.sent = True
                        await self.speaking(utterance, pause, epoch)
                except OSError as error:
                    emit({"type": "capture", "phase": "failed"})
                    emit({"type": "error", "text": "这段录音没能送出。", "detail": str(error)})

    async def speaking(self, utterance, pause, epoch):
        if pause.sent and pause.at and epoch == self.capture_epoch["mic"] and self.allowed("mic"):
            at, pause.at = pause.at, 0.0
            await self.outgoing({"type": "speaking", "utterance": utterance, "at": at})

    async def samples(self, stream, kind):
        size = C["block"] * 2 * (2 if kind == "mic" else 1)
        while True:
            data = await asyncio.wait_for(stream.readexactly(size), C["ears_retry"])
            at = time.time()
            if kind == "sound":
                yield data, at, False
            else:
                blocked = not self.headphones and time.monotonic() < self.mic_quiet_until
                for frame in self.echo.feed(data, at, blocked):
                    yield frame

    async def record(self, kind):
        # 消回声状态跨开关保留，录音和本地播放参照只在开麦时一起取。
        if kind == "mic" and self.echo is None:
            self.speech = await asyncio.to_thread(SpeechDetector, C)
            self.echo = await asyncio.to_thread(EchoCanceller, C)
        mode = "mic_ref" if kind == "mic" else kind
        process = await asyncio.create_subprocess_exec(str(HERE / "native.exe"), mode, str(self.parent), str(C["rate"]),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, creationflags=0x08000000)
        cutter, epoch = Segmenter(C, pause=kind == "mic"), self.capture_epoch[kind]
        utterance, pause = "", None
        meter_at = 0.0
        try:
            async for pcm, end, blocked in self.samples(process.stdout, kind):
                if epoch != self.capture_epoch[kind]:
                    return
                await self.tried(kind, True)
                if kind == "sound" and self.blocked_sound:
                    cutter = Segmenter(C)
                    continue
                active = bool(cutter.parts) or cutter.continuing
                if blocked and active:
                    # 她开口时结束上一句，避免把播放前后的两次说话接起来。
                    segment = cutter.finish()
                    began = False
                else:
                    # 保持分段时钟，让他之前说的半句正常收尾，回声也进不了预录。
                    began, segment = cutter.feed(bytes(len(pcm)) if blocked else pcm, end)
                if kind == "mic" and (active and not cutter.parts and not cutter.continuing or segment and cutter.paused):
                    emit({"type": "capture", "phase": "idle"})
                if began and kind == "mic":
                    if not utterance:
                        utterance = uuid4().hex
                    emit({"type": "capture", "phase": "recording"})
                    if pause is not None:
                        pause.at = end - len(pcm) / (2 * C["rate"])
                        await self.speaking(utterance, pause, epoch)
                        pause = None
                if kind == "mic" and cutter.parts and time.monotonic() >= meter_at:
                    meter_at = time.monotonic() + C["meter_period"]
                    emit({"type": "capture", "phase": "level", "level": min(1.0, cutter.level / C["meter_peak"])})
                if segment and kind == "mic":
                    if cutter.paused:
                        pause = Pause()
                    self.mic_segments.put_nowait((segment, epoch, cutter.more, utterance, pause if cutter.paused else None))
                elif segment:
                    await self.transmit_segment(kind, segment, epoch, cutter.more)
                if not cutter.parts and not cutter.continuing:
                    utterance, pause = "", None
        except asyncio.CancelledError:
            if kind == "sound" and cutter.parts and not self.stop.is_set() and self.allowed(kind) and epoch == self.capture_epoch[kind]:
                tail = cutter.finish()
                if tail:
                    await self.transmit_segment(kind, tail, epoch)
            raise
        except asyncio.IncompleteReadError:
            raise OSError((await process.stderr.read()).decode(errors="replace"))
        except TimeoutError as error:
            raise OSError("录音设备没有继续交数据") from error
        finally:
            if kind == "mic":
                if utterance and self.allowed(kind) and epoch == self.capture_epoch[kind]:
                    tail = cutter.finish()
                    if tail:
                        self.mic_segments.put_nowait((tail, epoch, False, utterance, None))
                self.echo.reset()
                emit({"type": "capture", "phase": "idle"})
            if process.returncode is None:
                process.kill()
            await process.wait()

    async def transmit_segment(self, kind, segment, epoch, more=False, utterance="", paused=False):
        start, end, raw = segment
        silent = kind == "mic" and not raw
        if silent:
            start = end - C["mic_tail"]
            raw = bytes(round(C["rate"] * C["mic_tail"]) * 2)
        audio = await self.opus(raw)
        picture = b""
        screen = None
        if kind == "mic" and not silent and self.allowed("picture"):
            with contextlib.suppress(OSError):  # 截不到图，话还是要送到
                image, screen = await self.snapshot()
                picture = self.pictures.encode(image)
        if epoch != self.capture_epoch[kind] or not self.allowed(kind) or kind == "sound" and self.blocked_sound:
            return
        message = {"type": "audio", "from": kind, "start": start, "end": end, "picture": bool(picture)}
        if kind == "mic":
            message["id"] = uuid4().hex
            message["utterance"] = utterance
            self.utterance = message["utterance"] if more else ""
            if more:
                message["more"] = True
            if paused:
                message["paused"] = True
            if not silent:
                emit({"type": "capture", "phase": "waiting", "id": message["id"], "utterance": utterance})
        return await self.outgoing(message, audio, picture, screen)

    async def ears(self, kind):
        """该录就录着。录不了就说一声，隔几秒再试，比如他换了耳机。"""
        task, failed, again = None, False, 0.0
        while True:
            on = self.allowed(kind)
            if on and kind == "sound":
                cadence = self.state["cadence"]
                on = cadence["every"] == 0 or time.monotonic() % cadence["every"] < cadence["listen"]
            if on and task is None and time.monotonic() >= again:
                task = asyncio.create_task(self.record(kind))
            if task is not None and task.done():
                try:
                    task.result()
                except OSError as error:
                    if not failed:
                        emit({"type": "error", "text": "麦克风没能打开。" if kind == "mic" else "电脑里的声音没能录到。", "detail": str(error)})
                    if kind == "mic":
                        emit({"type": "capture", "phase": "failed"})
                    failed, again = True, time.monotonic() + C["ears_retry"]
                    await self.tried(kind, False)
                task = None
            if not on:
                failed = False
                if task is not None:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    task = None
            try:
                await asyncio.sleep(C["poll"])
            except asyncio.CancelledError:
                if task is not None:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                raise

    async def activity(self):
        """看谁在出声。换了声音设备会断一下，接着再看；断着的时候说不准，填了不听的软件就先不听。"""
        while True:
            with contextlib.suppress(OSError):
                await self.playback_status()
            self.headphones = False
            self.sound, self.blocked_sound = False, bool(self.settings and self.settings["blocked"])
            await asyncio.sleep(C["ears_retry"])

    async def playback_status(self):
        process = await asyncio.create_subprocess_exec(str(HERE / "native.exe"), "status", str(self.parent),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, creationflags=0x08000000)
        names = {}
        try:
            while line := await process.stdout.readline():
                status = json.loads(line)
                pids = status["pids"]
                self.headphones = status.get("headphones", False)
                self.sound = any(pid != self.parent for pid in pids)
                if self.settings:
                    if self.settings["blocked"] and not set(pids) <= names.keys():
                        names = windows.process_names()  # 有新的在出声才重读，读一次不快
                    if self.settings["blocked"] and any(pid not in names or names[pid] in self.settings["blocked"] for pid in pids):
                        self.blocked_until = time.monotonic() + C["blocked_tail"]
                    self.blocked_sound = time.monotonic() < self.blocked_until
            raise OSError((await process.stderr.read()).decode(errors="replace"))
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()

    async def presence(self):
        if not windows.register_hotkey(C["hotkey"]):
            emit({"type": "error", "text": f"快捷键 {C['hotkey']} 被别的软件占用了。"})
        activity = windows.Presence(C["idle"])
        while True:
            if self.settings:
                idle, fullscreen = windows.activity()
                on = activity.sample(time.monotonic(), idle, fullscreen, self.sound) and self.settings["present"]
                emit({"type": "desktop", "fullscreen": fullscreen, "left": windows.left_pressed(), "at": time.time()})
                if on != self.present:
                    self.present = on
                    self.renew_view()
                    self.reset_capture()
                    self.drop_mic()
                    await self.outgoing({"type": "here", "present": on})
                    emit({"type": "presence", "present": on})
                key = windows.hotkey()
                if key:
                    emit({"type": "mute" if key == 1 else "input"})
            await asyncio.sleep(C["poll"])

    def drop_mic(self):
        self.reset_capture(("mic",))
        for pending, _, _ in self.outbox.items():
            if pending.get("from") == "mic":
                self.outbox.ack(pending["id"])
        emit({"type": "capture", "phase": "stopped"})

    async def configure(self, settings):
        settings["blocked"] = [windows.normal(name) for name in settings["blocked"] if name.strip()]
        previous = self.settings
        reconnect = not previous or any(previous[k] != settings[k] for k in ("server", "token", "device", "name"))
        self.outbox.belong(settings["server"], settings["token"])
        if reconnect or previous["present"] != settings["present"] or previous["switches"]["private"] != settings["switches"]["private"]:
            self.reset_capture()
        else:
            self.reset_capture([k for k in ("mic", "sound") if previous["switches"][k] != settings["switches"][k]])
        if reconnect or previous["present"] != settings["present"] or any(previous["switches"][k] != settings["switches"][k] for k in ("picture", "private")):
            self.renew_view()
        if previous and previous.get("input_key") != settings.get("input_key"):
            self.key_changed.set()
        self.settings = settings
        for kind in self.faults:
            if settings["switches"]["private"] or not settings["switches"][kind]:
                self.faults[kind] = 0
        if settings["switches"]["private"] or not settings["switches"]["mic"] or not settings["present"]:
            self.drop_mic()
        self.configured.set()
        if not previous or previous["present"] != settings["present"]:
            self.present = settings["present"]
        if not previous or previous["blocked"] != settings["blocked"]:
            self.blocked_sound = bool(settings["blocked"])
        if settings["switches"]["private"] or not self.present:
            self.have.clear()
        if reconnect:
            self.have.clear()
            self.changed.set()
            if self.connected:
                self.connected = False
                await self.socket.close()
        else:
            await self.outgoing({"type": "switches"} | self.sharing())
            await self.outgoing({"type": "here", "present": self.present})
            if previous["switches"]["private"] and not settings["switches"]["private"] and self.connected:
                await self.replay()

    async def text(self, message, endpoint):
        if endpoint != (self.settings["server"], self.settings["token"]):
            return
        picture = b""
        screen = None
        if self.allowed("picture"):
            with contextlib.suppress(OSError):
                image, screen = await self.snapshot()
                at = time.time()
                pictures = self.pictures
                await self.cells(at)
                if pictures is self.pictures and self.allowed("picture"):
                    pictures.main(image, at)
                    picture = pictures.encode(image)
        if endpoint == (self.settings["server"], self.settings["token"]):
            await self.outgoing(message | {"picture": bool(picture)}, picture=picture, screen=screen)

    async def keys(self):
        await self.configured.wait()
        while True:
            key = self.settings.get("input_key", "Ctrl")
            self.key_changed.clear()
            if "+" in key:
                registered = windows.register_hotkey(key, 2)
                if not registered:
                    emit({"type": "error", "text": f"快捷键 {key} 已被占用。"})
                try:
                    await self.key_changed.wait()
                finally:
                    if registered:
                        windows.unregister_input()
                continue
            process = await asyncio.create_subprocess_exec(str(HERE / "native.exe"), "keys", str(self.parent), key,
                stdout=asyncio.subprocess.PIPE, creationflags=0x08000000)
            async def watch():
                while await process.stdout.readline():
                    emit({"type": "input"})
                if not self.stop.is_set():
                    emit({"type": "error", "text": "呼出快捷键已断开。"})
            task = asyncio.create_task(watch())
            try:
                await self.key_changed.wait()
            finally:
                if process.returncode is None:
                    process.kill()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await process.wait()

    async def upgrades(self):
        await self.configured.wait()
        while True:
            asked, words = self.asked.is_set(), "已经是最新的"
            self.asked.clear()
            if self.settings["server"] and not self.upgrade and C["version"] != "开发":
                try:
                    self.upgrade = await update.download("http" + self.settings["server"].removeprefix("ws"), C["version"], self.directory)
                    if self.upgrade:
                        emit({"type": "update", "version": self.upgrade["version"]})
                except (httpx.HTTPError, OSError, ValueError, zipfile.BadZipFile):
                    words = "没查成，等会儿再试"
            if asked:
                emit({"type": "checked", "text": "新版下好了" if self.upgrade else words})
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.asked.wait(), C["update_seconds"])

    async def controls(self):
        while line := await asyncio.to_thread(sys.stdin.buffer.readline):
            message = json.loads(line)
            kind = message["type"]
            if kind == "configure":
                await self.configure(message["settings"])
            elif kind == "screen":
                self.screen = message["rect"]
                self.renew_view()
            elif kind == "hidden":
                self.hidden.set()
            elif kind == "voice_playback":
                self.playback(message)
            elif kind == "check":
                self.asked.set()
            elif kind == "text":
                if not self.settings["switches"]["private"]:
                    self.outbox.put(message)
                    self.texts.put_nowait((message, (self.settings["server"], self.settings["token"])))
            elif kind == "discard":
                self.have.difference_update(message["ids"])
            elif kind == "quit":
                break
            elif kind == "install":
                update.install(self.upgrade, message["directory"], self.parent, os.getpid())
                emit({"type": "quit"})
                break
            else:
                if kind == "played":
                    self.have.discard(message["say"])
                    message["id"] = "played:" + message["say"]
                await self.outgoing(message)
        self.stop.set()

    async def typing(self):
        while True:
            await self.text(*await self.texts.get())

    async def activation(self):
        while True:
            if self.instance.wake():
                emit({"type": "activate"})
            await asyncio.sleep(C["poll"])

    async def run(self):
        self.texts = asyncio.Queue()
        self.instance = windows.Instance("Local\\dfy." + os.environ["USERNAME"]) if "--review" not in sys.argv else None
        if self.instance and not self.instance.first:
            emit({"type": "quit"})
            self.instance.close()
            self.outbox.close()
            return
        emit({"type": "ready", "config": C})
        work = [self.network(), self.controls(), self.typing()]
        if "--review" not in sys.argv:
            work += [self.activation(), self.eyes(), self.ears("mic"), self.send_mic(), self.ears("sound"), self.activity(), self.presence(), self.keys(), self.upgrades()]
        tasks = [asyncio.create_task(job) for job in work]
        stop = asyncio.create_task(self.stop.wait())
        done, _ = await asyncio.wait([*tasks, stop], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
        if self.connected:
            await self.socket.close()
        for task in [*tasks, stop]:
            task.cancel()
        await asyncio.gather(*tasks, stop, return_exceptions=True)
        self.outbox.close()
        if self.instance:
            self.instance.close()


if __name__ == "__main__":
    directory = Path(sys.argv[2])
    directory.mkdir(parents=True, exist_ok=True)
    asyncio.run(Desktop(int(sys.argv[1]), directory).run())
