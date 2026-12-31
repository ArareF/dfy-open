"""工具和网页沿用看消息的检查，执行模型只拿检查后的那份。"""
import json
from dataclasses import replace

from ..hands.work import UNREAD, Work, unread
from ..seeing import check
from ..things import Arrived, Place, Rejected

PLACE = Place("materials", "工具", "网页", "工具结果")


class Materials:
    def __init__(self, models, pictures):
        self.models, self.pictures = models, pictures

    async def read(self, text, images=()):
        item = Arrived("tool", "tool", PLACE, "", 0, 0, text, tuple(images))
        try:
            _, checked = await check(self.models, (item,), self.pictures, {})
        except Rejected:
            return UNREAD, (), False
        if item.id not in checked:
            return UNREAD, (), False
        clean = checked[item.id]
        return clean, item.images if clean == text else (), True

    async def outcome(self, got):
        raw = json.dumps({"text": got.text, "note": got.note,
                          "works": [work.description for work in got.works]}, ensure_ascii=False)
        text, images, checked = await self.read(raw, got.images)
        if checked:
            # 检查器在正文末尾写的说明不属于 JSON。
            try:
                content, end = json.JSONDecoder().raw_decode(text)
                return replace(got, text=content["text"] + text[end:], note=content["note"], images=images,
                               works=tuple(Work(work.file, description) for work, description in zip(got.works, content["works"])),
                               outside=False)
            except (ValueError, KeyError, TypeError):
                pass
        return await unread(got)
