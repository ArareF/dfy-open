"""面对面：他的电脑、手机和她之间。

对应「面对面」「面对面做」「他在不在」「开关」「周围的声音」「攒着的声音」「他摸了摸她」「他用的」。
"""
import asyncio
from uuid import uuid4

from websockets.exceptions import ConnectionClosed

from .. import config
from ..hands import Outcome, Tool
from ..things import Arrived, Place, Say, Type, Want
from . import attachments
from .hearing import AROUND, Hearing
from .mouth import MARKS, Mouth
from .senses import Senses
from .vision import Vision
from .wire import Device, send, state

FACE = Place("face", "", "当面", "")
SWITCHES = {"mic": "麦克风", "sound": "电脑里的声音", "picture": "画面", "voice": "我的声音", "private": "隐私模式", "live": "直播模式"}
BROKEN, BROKE, FIXED = "开着但坏了", "他的{name}开着，但好像坏了，我这边收不到", "他的{name}又好了，我这边能收到了"


class Face:
    def __init__(self, store, clock, models, pictures, him, *, voice, private, stroke, status, asleep=lambda: False, knock=None,
                 his=lambda: (), chatting=lambda where: False, play=lambda: {"fun": [], "works": []}):
        """him：他的名字。voice(字, 语气) → Ogg Vorbis。private(整段) → Permission。stroke(摸了几秒) → 身上的感觉。
        status() → doing、feeling、spent、asks。asleep() → 睡着没。his() → 跟他的私聊是哪几个窗口，翻以前聊的要用。
        chatting(她写的窗口) → 是不是聊天窗口。"""
        self.store, self.clock, self.models, self.pictures, self.him = store, clock, models, pictures, him
        self.stroke, self.status, self.asleep, self.his = stroke, status, asleep, his
        self.chatting = chatting
        self.play = play  # play()：内存里的娱乐、作品集两张单子
        self.senses = Senses(models, self.recent)
        self.mouth = Mouth(self, voice, private)
        self.devices = {}
        self.gone = set()  # 断了一阵没连回来的
        self.joined = asyncio.Event()
        self.where = store.get("face_where", "")
        self.moved = 0  # 她几点到这台的
        self.knock = knock
        self.hear = store.get("face_hear", False)
        self.say = store.get("face_say", "文字")
        self.pace = 1
        self.see = store.get("face_see", False)
        self.cadence = store.get("face_cadence", "跟着")
        self.wrote = ""  # 他最近从哪台打字或发语音
        self.online = True
        self.error_at, self.error_detail = 0, ""
        self.media = None
        self.vision = Vision(self)
        self.hearing = Hearing(self)
        self.seen, self.continued = self.vision.seen, self.hearing.continued
        self.watching, self.listening = self.vision.watching, self.hearing.listening
        self._view_status = self.vision.status
        self._look, self._picture = self.vision.look, self.vision.picture
        self._hear, self._store_sound, self._again = self.hearing.hear, self.hearing.store_sound, self.hearing.again
        self.sound_files, self.clean_sounds = self.hearing.sound_files, self.hearing.clean_sounds
        self.recordings = self.sound_files

    def connect(self, app, hands):
        self.arrive, self.spoken, self.poke, self.tell = app.arrive, app.spoken, app.heart.poke, hands.tell
        self.mouth.recover()
        app.outlets[Say] = self.mouth.accept
        self.type, app.outlets[Type] = app.outlets[Type], self.typed
        self.hands = hands
        app.heart.ready.extend((self.mouth.ready, self._settle_knocks))
        app.received.head.append(self.situation)
        app.received.tail.append(self.hearing.unfinished)
        app.finished.append(self.finished)
        self.opening, app.opening = app.opening, self.with_marks
        self.select, app.select = app.select, self.hearing.with_around
        self.hearing.select = self.select
        focus = {"type": "string", "enum": list(config.CADENCE),
                 "description": "关注档位，从频繁到偶尔。调画面和手机收听频率，不开停看听，不影响电脑内放或他的语音输入。"}
        for tool in (
            Tool("go", "查面对面状态，决定去哪里、看不看、听不听、说话用什么、关注多勤。",
                 {"where": "设备名或自己这边。省略就留在原处。",
                  "see": {"type": "boolean", "description": "true 开看，false 停看"},
                  "now": {"type": "boolean", "description": "已经在看，想再确认此刻的画面时填 true"},
                  "hear": {"type": "boolean", "description": "控制设备内放和手机环境声，不影响他发语音"},
                  "say": {"type": "string", "enum": ["文字", "语音"]},
                  "focus": focus}, self._go,
                 usage="go() 只查状态。只过去陪他就只填 where。想看画面或听设备声音，分别填 see、hear。他的语音输入不需要开听。想出声填 say=语音。一起选关注档位填 focus，单独换档用 attend。省略的选择保持不变，换设备也保留。"),
            Tool("point", "在他屏幕上框出一块给他看。数是占整张画面的比例，0 到 1。",
                 {k: {"type": "number", "description": v} for k, v in
                  {"x": "左边", "y": "上边", "w": "宽", "h": "高"}.items()}, self._point, ("x", "y", "w", "h")),
            Tool("attend", "只换关注档位，开停观看、收听用 go。", {"how": focus}, self._attend, ("how",)),
            Tool("listen_again", "听到的哪句没听清，再仔细听一遍。",
                 {"source": "哪一条", "what": "想听清什么"}, self._again, ("source", "what"), awaited=True),
        ):
            hands.register(tool)

    async def with_marks(self):
        return f"{await self.opening()}\n\n{MARKS}"

    # 连上、断开

    async def join(self, hello, socket):
        device = Device(hello["device"], hello["name"], hello["kind"], socket, self.clock.now() - hello["now"],
                        hello["present"], hello["switches"], hush=hello.get("hush", False), ready=hello.get("face", True))
        device.broken = self._broken(hello)
        if device.id in self.devices:
            self.vision.reset(self.devices[device.id])
            attachments.discard(self.devices[device.id])
            self.devices[device.id].sender.cancel()
        self.devices[device.id] = device
        if not self.hearing.enabled(device, "mic"):
            self.hearing.reset(device)
        device.sender = asyncio.create_task(self._send(device))
        self.seen.pop(device.id, None)
        self.gone.discard(device.id)
        self.joined.set()
        if self.where == device.id and device.switches["private"]:
            self.where = ""
            self.store.put("face_where", "")
        if device.switches["private"] or not device.present:
            self.mouth.drop(device.id)
        await self.push()
        await self.mouth.resend(device.id, hello["have"])
        self.poke()
        return device

    async def leave(self, device):
        attachments.discard(device)
        if self.devices.get(device.id) is device:
            self.vision.reset(device)
            del self.devices[device.id]
            if device.sender is not asyncio.current_task():
                device.sender.cancel()
            await self.push()
            asyncio.create_task(self._gone(device.id))

    async def _gone(self, id):
        await self.clock.sleep(config.GONE_SECONDS)
        if id not in self.devices:
            self.gone.add(id)
            self.mouth.drop(id)
            if self.wrote == id:
                self.wrote = ""
            if self.where == id:
                await self._move("")

    async def send(self, id, message, data=b""):
        if id in self.devices:
            self.devices[id].outgoing.put_nowait((message, data))

    async def _send(self, device):
        """每台各发各的；一组文字和媒体发完才取下一条。"""
        while True:
            message, data = await device.outgoing.get()
            if message["type"] == "say":
                if not await self.mouth.allowed(message["id"], device):
                    continue
                if not device.switches["voice"] or self.where != device.id or self.say != "语音":
                    data, message = b"", message | {"audio": False, "muted": message["audio"] or message.get("muted", False)}
                self.mouth.handed(message["id"], message, data)
            try:
                async with asyncio.timeout(config.GONE_SECONDS):
                    await send(device.socket, message, data)
            except (TimeoutError, ConnectionClosed):
                device.socket.transport.abort()
                await self.leave(device)
                return

    async def note(self, text):
        """给他看的一句提示。"""
        for id in list(self.devices):
            await self.send(id, {"type": "note", "text": text})

    async def disconnected(self, text):
        self.error_at, self.error_detail = self.clock.now(), text
        self.online = False
        if self.where in self.devices:
            self.vision.reset(self.devices[self.where])
            self.hearing.reset_listening(self.devices[self.where])
        await self.push()

    async def sleep_changed(self, asleep):
        # 电脑仍能独立收语音，但睡前没交付的半句（包括已断线的设备）不跨夜。
        if asleep:
            for id in list(self.continued):
                self.hearing.forget_parts(id)
        for device in self.devices.values():
            self.vision.reset(device)
            self.hearing.reset_listening(device)
        await self.push()

    async def push(self):
        """把现在的样子告诉每一台。"""
        status = await self.status()
        if "levels" in status:
            low = min(status["levels"]["energy"], status["levels"]["stamina"])
            self.pace = config.FACE_PACE[max(0, 2 - int(low // 20))]
        for device in list(self.devices.values()):
            await self.send(device.id, state(self, device, status))

    # 她在哪

    def together(self, device):
        """他在这台前面，她也在这台，才算面对面。"""
        return self.where == device.id and device.ready and device.present and not device.switches["private"]

    def available(self, id):
        device = self.devices.get(id)
        if device and device.ready and device.present and not device.switches["private"]:
            return device

    def speaking_to(self):
        return self.available(self.where) or self.available(self.wrote)

    def answering(self, item):
        """他这句该回到哪台。"""
        return self.available(item.device) if item.device else self.speaking_to()

    async def reach(self):
        """话送到哪台。刚开机，等他那边连回来。"""
        if not self.speaking_to() and self.where:
            self.joined.clear()
            await self.clock.wait(self.joined, self.clock.now() + config.GONE_SECONDS)
        return self.speaking_to()

    async def situation(self):
        device = self.devices.get(self.where)
        if not device:
            text = "我在自己这边。"
        else:
            text = f"我在他{device.name}那边，他{'在' if device.present else '不在'}。"
            state = {k: BROKEN if k in device.broken else "开" if on else "关" for k, on in device.switches.items()}
            if device.kind == "phone":
                text += "这边看不到我的样子。"
            if not device.ready:
                text += "这台没进面对面。"
            if device.kind == "phone":
                text += f"他的摄像头{state['picture']}，麦克风{state['mic']}，声音{state['sound']}，我的声音{state['voice']}。"
            else:
                text += f"他的屏幕分享{state['picture']}，麦克风{state['mic']}，电脑声{state['sound']}，我的声音{state['voice']}。"
            text += f"我{'看' if self.see else '没看'}画面（{self.cadence}），{'听声音' if self.hear else '没听声音'}，用{self.say}。"
            text += self._view_status(device)

        lines = [text]
        for other in self.devices.values():
            if other is device or not other.present or other.switches["private"]:
                continue
            if not other.ready:
                lines.append(f"「{other.name}」那边检测到有人，没进面对面。")
                continue
            view = "摄像头" if other.kind == "phone" else "屏幕分享"
            source = "，刚才那句是从这儿发的" if other.id == self.wrote else ""
            lines.append(f"他在「{other.name}」前面{source}，{view}{'已开' if other.switches['picture'] else '已关'}。")
        return "\n".join(lines)

    async def _move(self, id):
        if self.where != id and self.where in self.devices:
            old = self.devices[self.where]
            self.vision.reset(old)
            self.hearing.reset_listening(old)
        self.where, self.moved = id, self.clock.now()
        self.store.put("face_where", id)
        self.seen.pop(id, None)
        if id in self.devices and self.devices[id].pending_knock:
            await self._knocked(self.devices[id], "came")
        await self.push()

    async def _go(self, call, args):
        where = args.get("where")
        target = self.where
        if where == "自己这边":
            target = ""
        elif where:
            places = [d for d in self.devices.values() if not d.switches["private"]]
            matches = [d for d in places if d.name == where]
            if not matches:
                return Outcome(f"去不了{where}。现在能去的：{'、'.join(d.name for d in places) or '一台也没有'}。", "failed")
            if len(matches) != 1:
                return Outcome(f"有多台叫{where}，先请他给设备改成不同名字。", "failed")
            target = matches[0].id

        changes = set()
        for key, attr in (("see", "see"), ("hear", "hear"), ("say", "say"), ("focus", "cadence")):
            if key in args and args[key] != getattr(self, attr):
                setattr(self, attr, args[key])
                self.store.put("face_" + attr, args[key])
                changes.add(key)
        if target != self.where:
            await self._move(target)
        elif changes:
            device = self.devices.get(target)
            if device and "see" in changes and not self.see:
                self.vision.reset(device)
            if device and "hear" in changes and not self.hear:
                self.hearing.reset_listening(device)
            await self.push()
        if args.get("now"):
            return await self.vision.request(target)
        return Outcome(await self.situation())

    async def _point(self, call, args):
        device = self.devices.get(self.where)
        if not device or not self.watching(device) or device.confirmed is None:
            return Outcome("还没看到这台的画面，不能框。", "failed")
        await self.send(self.where, {"type": "point", "view": device.lens} | args)
        return Outcome("框出来了。", seen=True)

    async def _attend(self, call, args):
        self.cadence = args["how"]
        self.store.put("face_cadence", self.cadence)
        await self.push()
        return Outcome(f"当前关注档位是「{self.cadence}」。", seen=True)

    async def typed(self, delivery):
        """写的是聊天窗口才打字，别的都是当面说话：「当面」、设备名、「电脑那边」，怎么写都算。"""
        where = delivery.action.where
        face = {FACE.label} | {d.name for d in self.devices.values()}
        return await (self.type if where not in face and self.chatting(where) else self.mouth.accept)(delivery)

    # 他那边来的

    async def receive(self, device, message, data):
        if self.devices.get(device.id) is not device:
            return
        kind = message["type"]
        if kind in ("picture", "missed"):
            return await self.vision.receive(device, message, data)
        if kind == "attachment":
            return await attachments.receive(self, device, message, data[0])
        if kind == "attachment_cancel":
            if device.upload and device.upload.id == message["id"]:
                attachments.discard(device)
            return
        if kind == "touch" and self.store.items((message["id"],)):
            await self.send(device.id, {"type": "ack", "id": message["id"]})
            return
        at = message.get("at", 0) + device.offset
        if kind == "here":
            device.present = message["present"]
            device.ready = message.get("face", True)
            if not device.present or not device.ready:
                attachments.discard(device)
                self.vision.reset(device)
                self.hearing.reset(device)
                self.mouth.drop(device.id)
            await self.push()
        elif kind == "switches":
            await self._switch(device, message["switches"], self._broken(message))
        elif kind == "knock":
            if not self.available(device.id):
                await self._knocked(device, "rejected")
            else:
                if self.asleep() and self.knock:
                    await self.knock()
                if self.asleep():
                    await self._knocked(device, "asleep")
                elif self.where == device.id:
                    await self._knocked(device, "came")
                elif not device.pending_knock:
                    device.pending_knock = uuid4().hex
                    self._came(device.pending_knock, f"他在「{device.name}」那边轻轻敲了敲门。", at, at, checked=True)
        elif kind == "text":
            if not device.switches["private"] and not self.store.items((message["id"],)):
                if device.ready and not device.present:
                    device.present = True
                    await self.push()
                self.vision.update_lens(device, message)
                await self.interrupt(device)
                self.wrote = device.id
                text, images = self.vision.attach(device, message["id"], message["text"], at, message.get("view"),
                                                  raw=data[0] if data else b"")
                self._came(message["id"], text, at, at, who=self.him, images=images,
                           checked=False, speech=message["text"], device=device.id)
        elif kind == "touch":
            if self.where == device.id:
                text = await self.stroke(message["seconds"]) if message["what"] == "head" else "他戳了戳我的脸。"
                self._came(message["id"], text, at - message["seconds"], at, checked=True, directed=not self.asleep())
        elif kind == "audio":
            self.vision.update_lens(device, message)
            return await self.hearing.receive(device, message, data)
        elif kind == "speaking":
            self.hearing.speaking[device.id] = at
        elif kind == "started":
            device.started = message["say"]
        elif kind == "played":
            if device.started == message["say"]:
                device.started = ""
            self.mouth.played(message["say"], message["start"] + device.offset, message["end"] + device.offset)
        elif kind == "history":
            items = self.history(message["before"] + device.offset)
            await self.send(device.id, {"type": "history", "items": [item | {"at": item["at"] - device.offset} for item in items]})
        if "id" in message:
            await self.send(device.id, {"type": "ack", "id": message["id"]})

    async def interrupt(self, device):
        if device.hush and any(job["device"] == device.id for job in self.mouth.jobs.values()):
            self.mouth.interrupt(device)
            await self.send(device.id, {"type": "hush", "keep": device.started})

    async def _settle_knocks(self):
        # 手空下来会唤醒心跳，即使没有下一轮对话也能回执。退避中的请求还没办完。
        for device in self.devices.values():
            if device.deciding and not self.hands.working and not self.hands.ledger.open("request"):
                await self._knocked(device, "stayed")
        return True

    async def _knocked(self, device, result):
        device.pending_knock = ""
        device.deciding = False
        await self.send(device.id, {"type": "knocked", "asleep": result == "asleep", "result": result})

    def _came(self, id, text, start, end, who="", images=(), place=FACE, directed=True, checked=False, speech="", device=""):
        self.arrive(Arrived(id, id, place, who, start, end, text, tuple(images), directed=directed, checked=checked, speech=speech, device=device))

    @staticmethod
    def _broken(message):
        """客户端报的，开着但坏了的那几样。旧客户端不报。"""
        return {k for k in message.get("broken", ()) if message["switches"][k]}

    async def _switch(self, device, switches, broken):
        names = SWITCHES | {"sound": "这里放的声音"} if device.kind == "phone" else SWITCHES
        changed = [f"他{'开' if on else '关'}了{names[k]}" for k, on in switches.items() if on != device.switches[k]]
        changed += [BROKE.format(name=names[k]) for k in SWITCHES if k in broken - device.broken]
        changed += [FIXED.format(name=names[k]) for k in SWITCHES if k in device.broken - broken and switches[k]]
        closed = [key for key in ("mic", "sound") if switches["private"] or device.switches[key] and not switches[key]]
        self.hearing.reset(device, closed)
        device.switches, device.broken = switches, broken
        if switches["private"]:
            attachments.discard(device)
        if switches["private"] or not switches["picture"]:
            self.vision.reset(device)
        if switches["private"]:
            self.mouth.drop(device.id)
        if self.where == device.id:
            if changed:
                now = self.clock.now()
                self._came(uuid4().hex, "，".join(changed) + "。", now, now, directed=False, checked=True)
            if switches["private"]:
                await self._move("")
        await self.push()

    async def finished(self, spent):
        heard = any(g.item.place == FACE and g.item.who == self.him for g in spent.given)
        for device in self.devices.values():
            if heard:  # 想的时候她可能换了台，每台都停
                await self.send(device.id, {"type": "typing_stop"})
            if device.pending_knock and (device.deciding or any(g.item.id == device.pending_knock for g in spent.given)):
                # 出门由手脚异步执行，go 落地前不能把「正要去」回成「没来」。
                said = any(isinstance(action, (Say, Type)) for action in spent.turn.actions)
                if not said and (device.deciding or any(isinstance(a, Want) for a in spent.turn.actions)):
                    device.deciding = True
                else:
                    await self._knocked(device, "came" if device.id == self.where else "said" if said else "stayed")
            await self.vision.finished(device, spent.given)
        self.vision.eyes.set()
        self.online = True
        await self.push()

    # 以前聊的

    def recent(self):
        return "\n".join(f"{'他' if i['who'] == '他' else '她'}：{i['text']}" for i in self.history(self.clock.now() + 1, config.RECENT_LINES))

    def history(self, before, count=None):
        """他和她说过的话，当面的、私聊的都在，早的在前。"""
        rows = self.store.talked(self.him, before, count or config.HISTORY_PAGE, ["face", *self.his()])
        return [{"who": "她" if who == "我" else "他", "text": text, "at": at} | ({"from": software} if software else {})
                for at, who, text, software in rows]

    async def run(self):
        try:
            async with asyncio.TaskGroup() as group:
                self.workers = group
                group.create_task(self.vision.watch())
                for queue in self.hearing.ears.values():
                    group.create_task(self.hearing.listen(queue))
                group.create_task(self.mouth.watch())
                while True:
                    await self.clock.sleep(config.PUSH_SECONDS)
                    await self.push()
        finally:
            tasks = list(self.mouth.tasks.values()) + [device.sender for device in self.devices.values()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
