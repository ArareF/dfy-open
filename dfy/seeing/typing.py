"""在专注的窗口里打字：分成几条，挨个发，方括号里的换成表情包。对应「打的字」「拆成短句」。"""
import asyncio
import json
import re
from collections import defaultdict
from pathlib import Path

from .. import config
from ..store import dump
from ..things import Refused, Rejected, Unavailable, Withheld

FOXES = {p.stem: p for p in (Path(__file__).parents[1] / "assets/表情包").glob("*.png")}
LINK = r"https?://[!-~]+"
SENTENCE = re.compile(rf"(?:{LINK}|[^，。！？；,!?;])+[，。！？；,!?;]*|[，。！？；,!?;]+")  # 网址里的标点不拆
WHOLE = re.compile(rf"(?:{LINK}|[^。！？；!?;])+[。！？；!?;]*|[。！？；!?;]+")  # 一整句，逗号不算断


def typing_seconds(text):
    """打这些字要多久。英文按得快，网址是粘贴的。"""
    typed, links = re.subn(LINK, "", text)
    letters = sum(c.isascii() for c in typed)
    return (len(typed) - letters) * config.TYPE_SECONDS + letters * config.TYPE_LETTER_SECONDS + links * config.PASTE_SECONDS


def sentences(text, limit=None):
    """出声说的按换行、标点拆；平台出口按上限拆，保留每个字和空白。"""
    if limit is not None:
        while text:
            end = min(limit, len(text))
            if end < len(text):
                spaces = list(re.finditer(r"\s+", text[:end]))
                if spaces:
                    end = spaces[-1].end()
            yield text[:end]
            text = text[end:]
        return
    for line in filter(None, map(str.strip, text.splitlines())):
        yield from SENTENCE.findall(line) if len(line) > config.SENTENCE_CHARS else [line]


def messages(text):
    """聊天里分成几条发：按整句凑，凑到 SENTENCE_CHARS 为止；一句就超了的，才从逗号断。"""
    def fill(parts):
        out = []
        for part in parts:
            if out and len(out[-1]) + len(part) <= config.SENTENCE_CHARS:
                out[-1] += part
            else:
                out.append(part)
        return out
    for line in filter(None, map(str.strip, text.splitlines())):
        yield from fill(part for whole in WHOLE.findall(line)
                        for part in (fill(SENTENCE.findall(whole)) if len(whole) > config.SENTENCE_CHARS else [whole]))


def pieces(text):
    """字先发完，方括号里的图跟在后面。"""
    parts = re.split(r"\[([^\[\]\n]+)\]", text)
    yield from (("text", s) for s in messages("".join(parts[::2])))
    yield from (("sticker", want) for want in parts[1::2])


class Typing:
    """senders：软件名 → async (窗口, 哪种, 内容, 编号)。哪种是 text、sticker（图的路径）、typing（开始或停下）。
    没发出去就抛 Refused。同一个编号重复交来，只发一次。"""

    def __init__(self, store, clock, models, pictures, resolve, focus):
        self.db, self.clock, self.models, self.pictures = store.db, clock, models, pictures
        self.resolve, self.focus = resolve, focus
        self.senders, self.tasks = {}, {}
        self.troubles = []  # 没发出去的：（几点, 哪儿）
        self.active = set()  # 手也用同一条打字队列
        self.changed = lambda: None
        self.allow = None  # async (窗口, 整段字)：带出他的私事就抛 Withheld
        self.locks = defaultdict(asyncio.Lock)
        self.db.execute("""CREATE TABLE IF NOT EXISTS typing (
            id TEXT PRIMARY KEY, place TEXT, software TEXT, parts TEXT, at INTEGER)""")

    def start(self):
        """重启前没发完的接着发。"""
        for row in self.db.execute("SELECT * FROM typing WHERE at >= 0 ORDER BY rowid").fetchall():
            self._launch(row)

    def busy(self, place):
        return place in self.active or any(p == place for p, _ in self.tasks)

    async def accept(self, delivery):
        where, text = delivery.action.where, delivery.action.text
        place, name = self.resolve(where)
        if not place:
            self.tell(f"「{where}」没开着，「{text}」没发出去。")
            return
        self.focus(place, name)
        with self.db:
            self.db.execute("DELETE FROM typing WHERE at < 0 AND rowid < (SELECT MAX(rowid) FROM typing) - 50")
            self.db.execute("INSERT OR IGNORE INTO typing VALUES (?, ?, ?, ?, 0)",
                            (delivery.id, place, name.split()[0], dump(list(pieces(text)))))
        self._launch(self.db.execute("SELECT * FROM typing WHERE id=?", (delivery.id,)).fetchone())

    def _launch(self, row):
        key = (row["place"], row["id"])
        if key not in self.tasks and row["at"] >= 0:
            self.tasks[key] = asyncio.create_task(self._send(row))
            self.tasks[key].add_done_callback(lambda task: self._done(key))
            self.changed()

    def _done(self, key):
        self.tasks.pop(key)
        self.changed()

    async def _send(self, row):
        send, parts = self.senders[row["software"]], json.loads(row["parts"])

        async def emit(n, kind, value):
            if value:
                await send(row["place"], kind, value, f"{row['id']}:{n}")
            self._at(row, n + 1)
        async with self.locks[row["place"]]:
            text = "\n".join(value for kind, value in parts if kind == "text")
            try:
                await self.allow(row["place"], text)
                await self.type(send, row["place"], parts, emit, row["at"])
            except Refused as error:
                self.tell(f"「{text}」没发出去，{error}", isinstance(error, Withheld))
                self.troubles = [*self.troubles[-9:], (self.clock.now(), f"{row['software']} 有一条没发出去。")]
            self._at(row, -1)

    async def type(self, send, place, parts, emit, first=0):
        """一条条打出去，从第 first 条起。emit(第几条, 哪种, 内容) 真的发，挑不出表情包时内容是空的。"""
        await send(place, "typing", True, "")
        try:
            for n, (kind, value) in list(enumerate(parts))[first:]:
                if kind == "text":
                    await self.clock.sleep(typing_seconds(value))
                else:
                    value = await self._sticker(value)
                    if value and value not in FOXES.values():
                        kind = "image"
                await emit(n, kind, value)
        finally:
            await send(place, "typing", False, "")
            asyncio.get_running_loop().call_soon(self.changed)

    def _at(self, row, n):
        with self.db:
            self.db.execute("UPDATE typing SET at=? WHERE id=?", (n, row["id"]))

    async def _sticker(self, want):
        """她想发的那张。名字一样就是它，不一样挑一张最像的，都不像就不发。"""
        have = self.pictures.kept() | FOXES
        if want not in have:
            try:
                answer, _ = await self.models.chat([{"role": "user", "content":
                    f"想发一张「{want}」的表情包。从这些里挑意思最像的，只回名字，前面的优先。都不像就回：没有\n"
                    + "\n".join([*FOXES, *(k for k in have if k not in FOXES)])}], "挑表情包", model=config.DEEPSEEK_CHEAP)
                want = answer["content"].strip()
            except (Unavailable, Rejected):
                pass
        return have.get(want)

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
