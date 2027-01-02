"""她出声说的话：拆成短句，一句句念，送过去，等放完。对应「她说的话」「拆成短句」「说话的模型」「嘴巴」「直播模式」。"""
import asyncio
import re

import httpx

from .. import config
from ..seeing.typing import LINK, sentences
from ..store import dump
from ..things import Refused, Spoken, Unavailable
from .sound import duration, vorbis

FACES = ("平常", "开心", "惊讶", "不好意思", "不高兴")
MOVES = ("点头", "歪头", "摆手", "摇头", "招手", "凑近看", "讨摸摸", "移开视线", "低头垂耳", "认真听", "躲到角落",
         "主动示意", "探出来", "伸手邀请")
TONES = ("平常", "开心", "吐槽", "温柔", "困倦", "低落", "惊讶")
QUOTED = r'「[^」]*」|『[^』]*』|“[^”]*”|《[^》]*》|"[^"]*"'
ONLY_CHINESE = set("你她它呢吧啊哦那很")  # shift_jis 里有、日语几乎不用的；简体字 shift_jis 里没有，不用列

WORDLESS = "这里面没有我能念的字。"

# 会话一开始告诉她能标哪些
MARKS = f"""当面说话时，想带上表情、动作或语气，就在那句前面加括号写出来，比如（开心，招手）。不写就是平常的样子，只写括号就是不出声、只做动作。想保持动作可以写（歪头，3秒），最长{config.FACE_HOLD}秒。
表情有：{"、".join(FACES)}。
动作有：{"、".join(MOVES)}。
语气有：{"、".join(TONES)}。"""


def split(text):
    """交回一句句的（字, 表情, 动作, 语气, 保持秒数）。括号里认得的摘出来，不认得的扔掉。"""
    said = []
    for line in filter(None, map(str.strip, text.splitlines())):
        marks = []
        while match := re.match(r"[（(]([^）)]*)[）)]\s*", line):
            marks += re.split(r"[，,、\s]+", match[1])
            line = line[match.end():]
        face = next((m for m in marks if m in FACES), "平常")
        moves = [m for m in marks if m in MOVES]
        hold = min(config.FACE_HOLD, next((float(m[:-1]) for m in marks if re.fullmatch(r"\d{1,2}(?:\.\d+)?秒", m)), 0.0))
        tone = next((m for m in marks if m in TONES), "平常")
        for n, part in enumerate(sentences(line) if line else [""] if moves or face != "平常" else []):
            said.append((part, face, [] if n else moves, tone, hold if moves and not n else 0.0))
    return said


class Voice:
    """念日语和中文的服务。"""

    def __init__(self, url, transport=None):
        self.url = f"{url}/say"
        self.http = httpx.AsyncClient(transport=transport, timeout=config.VOICE_SECONDS)

    async def __call__(self, text, tone):
        text = re.sub(LINK, "", text)
        spoken = language(text)
        if not spoken:
            raise Refused(WORDLESS)
        try:
            response = await self.http.post(self.url, json={"text": text, "language": spoken, "tone": "平常" if tone == "开心" else tone})
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise Unavailable("念不出来") from error
        return await vorbis(response.content)


def language(text):
    """用哪种话念：哪种字多就算「日语」或「中文」，没字可念是空的。引用里的不算，除非整句都是引用。"""
    bare = re.sub(QUOTED, " ", text)
    if not re.search(r"[ぁ-ヺ一-龥]", bare):
        bare = text
    if not re.search(r"[ぁ-ヺ]", bare):
        return "中文" if re.search(r"[一-龥]", bare) else ""
    japanese, chinese = len(re.findall(r"[ぁ-ヺー]", bare)), 0
    # 汉字两边都用：连着的一段里有中文才写的字就整段算中文，否则紧挨着假名的算日语
    for run in re.finditer(r"[一-龥々]+", bare):
        shared = run[0].encode("shift_jis", "ignore").decode("shift_jis") == run[0] and not ONLY_CHINESE & set(run[0])
        if shared and re.search(r"[ぁ-ヺー]", bare[max(0, run.start() - 1):run.start()] + bare[run.end():run.end() + 1]):
            japanese += len(run[0])
        else:
            chinese += len(run[0])
    return "日语" if japanese >= chinese else "中文"


class Mouth:
    def __init__(self, face, voice, private):
        """voice(字, 语气) → Ogg Vorbis。private(整段) → 查过私事，Permission。"""
        self.face, self.voice, self.private = face, voice, private
        self.saying = {}  # 还没放完的：编号 → （哪台, 那条消息, 声音）
        self.deadlines = {}  # 编号 → （预计开始, 预计结束）
        self.changed = asyncio.Event()
        self.jobs = face.store.get("face_mouth", {})
        self.turns = asyncio.Lock()
        self.tasks = {}

    def _save(self, finished="", sent=1):
        with self.face.store.db as db:
            db.execute("INSERT OR REPLACE INTO state VALUES ('face_mouth', ?)", (dump(self.jobs),))
            if finished:
                db.execute("UPDATE outbox SET sent=? WHERE id=?", (sent, finished))

    def recover(self):
        for id in list(self.jobs):
            self.stop(id)

    async def ready(self):
        return not self.saying and not self.tasks

    async def accept(self, delivery):
        if delivery.id in self.jobs:
            return False
        # 依据她这一轮实际读到的最后一句。另一台晚到的消息不能截走这句。
        last = next((g.item for g in reversed(delivery.given) if g.item.place.id == "face" and g.item.who == self.face.him), None)
        device = self.face.answering(last) if last else self.face.speaking_to()
        origin = last.device if last else ""
        self.jobs[delivery.id] = {"parts": split(delivery.action.text), "done": [], "handed": [],
                                  "device": device.id if device else origin, "text": delivery.action.text, "checked": False}
        self._save()
        task = asyncio.create_task(self._say(delivery))
        self.tasks[delivery.id] = task
        task.add_done_callback(lambda task: self._said(delivery.id, task))
        return False  # 整段放完或收尾后，由嘴巴记交付完成

    def _said(self, id, task):
        self.tasks.pop(id, None)
        if not task.cancelled():
            task.result()
        self.face.poke()

    async def _say(self, delivery):
        async with self.turns:
            job = self.jobs[delivery.id]
            device = self.face.devices.get(job["device"]) if job["device"] else await self.face.reach()
            if not device or not self.face.available(device.id):
                self.stop(delivery.id)
                return
            job["device"] = device.id
            self._save()
            await self.face.send(device.id, {"type": "typing"})
            said = job["parts"]
            for n, (text, face, moves, tone, hold) in enumerate(said):
                audio = b""
                voiced = self.face.say == "语音" and language(text) != "" and self.face.where == device.id
                if voiced and device.switches["voice"]:
                    try:
                        audio = await self.voice(text, tone)
                    except Unavailable:
                        await self.face.note("她这会儿发不出声音，先看字幕。")
                if device.id in self.face.gone:
                    self.stop(delivery.id)
                    return
                message = {"type": "say", "id": f"{delivery.id}:{n}", "text": text, "face": "" if face == "平常" else face,
                           "moves": moves, "hold": hold, "muted": voiced and not device.switches["voice"], "more": n + 1 < len(said), "audio": bool(audio)}
                self.saying[message["id"]] = (device.id, message, audio)
                await self.face.send(device.id, message, audio)
                if delivery.id not in self.jobs:
                    return
            self._finish(delivery.id)

    async def allowed(self, id, device):
        """轮到这句发送时，再看此刻的开关。整段私事只查一次。"""
        job_id, _ = id.rsplit(":", 1)
        if id not in self.saying:
            return False
        job = self.jobs[job_id]
        if device.switches["live"] and not job["checked"]:
            permission = await self.private(job["text"])
            if id not in self.saying:
                return False
            if not permission.allowed:
                self.stop(job_id, f"「{job['text']}」没说出口，{permission.reason}。")
                return False
            job["checked"] = True
        if not self.face.available(device.id):
            self.stop(job_id)
            return False
        return True

    def handed(self, id, message, audio):
        job_id, n = id.rsplit(":", 1)
        job = self.jobs[job_id]
        self.saying[id] = (job["device"], message, audio)
        if id not in self.deadlines:
            start = max([self.face.clock.now()] + [end for key, (_, end) in self.deadlines.items()
                                                   if self.saying[key][0] == job["device"]])
            seconds = duration(audio) if audio else max(1.5, len(message["text"]) * .15) if message["text"] else 0
            self.deadlines[id] = (start, start + seconds)
            job["handed"].append(int(n))
            self._save()
            self.changed.set()

    async def watch(self):
        while True:
            self.changed.clear()
            for id, (start, end) in list(self.deadlines.items()):
                if end + config.GONE_SECONDS <= self.face.clock.now():
                    self.played(id, start, end)
            if self.deadlines:
                await self.face.clock.wait(self.changed, min(end for _, end in self.deadlines.values()) + config.GONE_SECONDS)
            else:
                await self.changed.wait()

    def _finish(self, id):
        if len(self.jobs[id]["done"]) == len(self.jobs[id]["parts"]):
            del self.jobs[id]
            self._save(id)
        else:
            self._save()

    def played(self, id, start, end):
        if id in self.saying:
            _, message, _ = self.saying.pop(id)
            self.deadlines.pop(id, None)
            job_id, n = id.rsplit(":", 1)
            self.jobs[job_id]["done"].append(int(n))
            if message["text"]:
                self.face.spoken(Spoken(message["text"], start, end))
            self._finish(job_id)
            self.changed.set()
            self.face.poke()

    async def resend(self, device, have):
        """重新连上，把那边没收到的再送一遍。"""
        for id, (to, message, audio) in list(self.saying.items()):
            if to == device and id not in have:
                await self.face.send(device, message, audio)

    def interrupt(self, device):
        """保留已开始的那一句，撤掉后面还没开口的部分。"""
        for id, job in list(self.jobs.items()):
            if job["device"] != device.id:
                continue
            if device.started not in self.saying or device.started.rsplit(":", 1)[0] != id:
                self.stop(id)
                continue
            end = int(device.started.rsplit(":", 1)[1]) + 1
            tail = job["parts"][end:]
            if not tail:
                continue
            if id in self.tasks:
                self.tasks[id].cancel()
            for n in range(end, len(job["parts"])):
                self.saying.pop(f"{id}:{n}", None)
                self.deadlines.pop(f"{id}:{n}", None)
            job["parts"] = job["parts"][:end]
            self.saying[device.started][1]["more"] = False
            self._unsaid(tail)
            self._save()
            self.changed.set()

    def _unsaid(self, parts):
        if text := "".join(part[0] for part in parts):  # 只剩表情、动作的，话已经说完了
            self.face.tell(f"刚才没说完，剩下的「{text}」没说出去。", False)

    def drop(self, device):
        """断线、隐私模式、离开面对面都在这里收掉剩下的话。"""
        for id, job in list(self.jobs.items()):
            if job["device"] == device:
                self.stop(id)

    def stop(self, id, reason=""):
        job = self.jobs.pop(id)
        if reason:
            self.face.tell(reason, True)
        else:
            self._unsaid([part for n, part in enumerate(job["parts"]) if n not in job["done"]])
        for n in range(len(job["parts"])):
            self.saying.pop(f"{id}:{n}", None)
            self.deadlines.pop(f"{id}:{n}", None)
        task = self.tasks.get(id)
        if task and task is not asyncio.current_task():
            task.cancel()
        self._save(id, sent=-1)
        self.changed.set()
        self.face.poke()
