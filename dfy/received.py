"""收到的信息：把这一轮要给她的写成一段。只写谁干了什么。"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from . import config

ZONE = timezone(timedelta(hours=config.TIMEZONE_HOURS))


def local(when):
    return datetime.fromtimestamp(when, ZONE)


def clock(when, seconds=False):
    return local(when).strftime("%H:%M:%S" if seconds else "%H:%M")


def quoted(item, source):
    text = source.text[:config.RECALL_CHARS] + ("…" if len(source.text) > config.RECALL_CHARS else "")
    images = "（图）" if source.images else ""
    return replace(item, text=f"引用{source.who} {clock(source.started, True)}：{text}{images}\n{item.text}",
                   images=source.images + item.images)


def lasted(seconds):
    """过了多久，像人说的。"""
    minutes = round(seconds / 60)
    if seconds < 60:
        return f"{seconds:.0f}秒"
    if minutes < 60:
        return f"{minutes}分钟"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}小时{minutes}分钟" if minutes else f"{hours}小时"
    days, hours = divmod(hours, 24)
    return f"{days}天{hours}小时" if hours else f"{days}天"


async def message(entry, spoken):
    item = entry.item
    if entry.mode == "notice":
        return entry.notice
    start, end = clock(item.started, item.place.kind == "当面"), clock(item.ended, item.place.kind == "当面")
    when = start if start == end else f"{start}到{end}"
    who = item.place.label if item.who == item.place.name else f"{item.place.label}，{item.who}"
    late = ""
    if item.place.kind == "当面" and item.who:
        # 这一轮才给她的话，她上一轮开口时都还没听到。转字慢几秒，光看先后会以为她是在回这句
        after = [s.started for s in spoken if s.started > item.started]
        if any(s.started <= item.started < s.ended for s in spoken):
            late = "，我还没说完时说的"
        elif after:
            late = f"，我{clock(min(after), True)}开口时还没听到这句"
    return f"{when} {who}{late}：{item.text}"


class Received:
    """分三截：开头的状态和感受，中间的消息，末尾的通知。交回空的就不写。"""

    def __init__(self):
        self.head = []
        self.message = message
        self.tail = []

    async def render(self, given, now, last, offline, spoken):
        t = local(now)
        lines = [f"现在是{t:%Y年%m月%d日} 星期{'一二三四五六日'[t.weekday()]} {t:%H:%M}。离刚才过了{lasted(now - last)}。"]
        if offline:
            lines.append(f"刚才突然断片了，过了{lasted(now - offline)}才接上。")
        lines += [await provider() for provider in self.head]
        parts = []
        timeline = [(entry.item.started, await self.message(entry, spoken),
                     entry.item.images if entry.mode == "original" else ()) for entry in given]
        timeline += [(s.started, f"{clock(s.started, True)}到{clock(s.ended, True)} 我：{s.text}", ()) for s in spoken]
        day = t.date()
        for when, line, images in sorted(timeline, key=lambda row: row[0]):
            if local(when).date() != day:  # 不是今天的，先写是哪天
                day = local(when).date()
                lines.append("今天：" if day == t.date() else f"{day:%m月%d日}：")
            lines.append(line)
            if images:
                parts.append({"type": "text", "text": "\n".join(filter(None, lines))})
                parts += [{"type": "image", "file": f} for f in images]
                lines = []
        lines += [await provider() for provider in self.tail]
        parts.append({"type": "text", "text": "\n".join(filter(None, lines))})
        return {"role": "user", "content": [p for p in parts if p.get("text", True)]}
