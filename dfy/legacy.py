"""旧身体（v2 心跳，10-29 删了代码）留在档案里的那一片状态：印象、梗、待说、心情、笔记本、长期愿望、两本账、
"晚点回"欠着的回复、对话窗口占了多少。

新身体不再写这些事件，也不读这一片；留着是为了三件事：旧档案第一次接上新身体时的迁移（dfy/migrate.py、
dfy/layers.py）、监视器看旧档案时的身体信号（dfy/body.py 的
signals(awake=False)）。状态里只占一个字段 State.old。
"""

from dataclasses import dataclass, replace
from datetime import date, datetime

from . import config
from . import events as ev
from .notebook import Page, apply_note

OWED_ID = "owed"  # 承诺账里"欠着的回复"那一条的 id


@dataclass(frozen=True)
class Wish:
    """一条长期愿望（第 5、10 节）：不按时间过期，只能它自己放弃。进度以实际做成的为准。"""
    id: str
    text: str
    since: datetime
    progress: str = ""
    next: str = ""
    last_try: str = ""


@dataclass(frozen=True)
class Promise:
    """承诺账里还没兑现的一条：它说过要做的事。欠着的回复不在这里，见 Old.owed。"""
    id: str
    text: str
    made_at: datetime
    due: date | None = None  # 说好哪天（生活时区）。旧身体记的没有


@dataclass(frozen=True)
class Prediction:
    """预测账里还没核对的一条：它的一个判断 + 哪天见分晓（生活时区的日期）。"""
    id: str
    text: str
    due: date
    made_at: datetime


@dataclass(frozen=True)
class Impression:
    """印象层的一条（第 9 节）：经历过、细节模糊的事。来源：他 / 网上 / 我。"""
    id: str
    text: str
    source: str
    keep: bool  # 我们之间的梗这类，标了要留着
    since: datetime


@dataclass(frozen=True)
class Meme:
    """梗库的一条（第 9 节）：网上的梗，或我们之间的梗。他接没接住只是关于他的事实，不决定以后用不用。"""
    id: str
    text: str
    meaning: str
    origin: str
    usage: str
    source: str  # "网上" / "我们"
    since: datetime
    last_used: datetime | None = None
    caught: str = ""  # 最近一次用了之后他的反应：yes / no / unclear


@dataclass(frozen=True)
class Share:
    """待说池的一条：想跟他说、还没说的见闻。"""
    id: str
    text: str
    made_at: datetime


@dataclass(frozen=True)
class Old:
    owed: int = 0  # 欠着的回复（嘴选了"晚点回"）
    owed_tick: int | None = None  # 最近一次欠下回复的那一跳；之前就排队的话发出去不算补上
    # 上下文占用（第 7 节）：嘴和想只看最近 RECENT_DIALOGUE_TURNS 句（照着说的那两句身体信号 11-18 删了，这里照样折叠）
    chat_run: int = 0  # 当前这段连着的聊天有几句（相邻两句隔不到 CHAT_GAP）
    chat_last_at: datetime | None = None  # 这段聊天最后一句的时间
    talk_since_tidy: int = 0  # 上次睡觉整理以后的对话句数
    # 愿望层与两本账（第 5、10 节）
    wishes: tuple[Wish, ...] = ()  # 还在的长期愿望
    promises: tuple[Promise, ...] = ()  # 还没兑现的承诺
    predictions: tuple[Prediction, ...] = ()  # 还没核对的预测
    checked: tuple[tuple[str, str], ...] = ()  # 最近核对过的预测：（判断，结果）
    night_reviewed_at: datetime | None = None  # 上一次睡前审
    # 记忆层（第 9 节）
    impressions: tuple[Impression, ...] = ()
    memes: tuple[Meme, ...] = ()  # 梗库
    to_share: tuple[Share, ...] = ()  # 待说池（含过期的；过没过期看的时候按时间算）
    mood: str | None = None  # 情绪（第 7 节）：最新一版
    mood_seq: int = 0
    notebook: tuple[Page, ...] = ()  # 笔记本（dfy/notebook.py）：按第一次写下的顺序


def apply(o: Old, e: ev.Event) -> Old:
    """一条事件过后旧身体那一片成了什么样；和它无关的事件原样交回（同一个对象）。"""
    p = e.payload
    match e.kind:
        case ev.MESSAGE_IN:
            # 按他发出的时间算：停机时发的、连上后才补进来的，记录时间晚，发出时间早
            return _talk(o, datetime.fromisoformat(p["sent_at"]) if p.get("sent_at") else e.ts)
        case ev.LOOK:
            return _talk(o, e.ts)
        case ev.MESSAGE_OUT if not p.get("failed"):
            # 欠下之后才决定说的话，欠着的回复就算补上了
            paid = o.owed_tick is None or (e.tick is not None and e.tick > o.owed_tick)
            return replace(_talk(o, e.ts), owed=0 if paid else o.owed, owed_tick=None if paid else o.owed_tick)
        case ev.DECISION if p.get("who") == "mouth" and p.get("choice") == "later":
            return replace(o, owed=o.owed + 1, owed_tick=e.tick)
        case ev.ERROR if p.get("owe"):
            return replace(o, owed=o.owed + 1, owed_tick=e.tick)
        case ev.MEMORY_TIDY:
            return replace(o, talk_since_tidy=0) if o.talk_since_tidy else o
        case ev.PERSONA if p.get("why") == "cold_start" and p.get("unfinished"):
            # 旧档案的冷启动：自传里没做完的事就是它最初的长期愿望（第 11 节），id 是"这条的 seq.第几条"。
            # 新档案的冷启动紧接着把它们写进长期记忆（memory，by cold_start），到那条就撤掉，不算愿望
            return replace(o, wishes=o.wishes + tuple(
                Wish(f"{e.seq}.{i}", str(u), e.ts) for i, u in enumerate(p["unfinished"])))
        case ev.MEMORY if p.get("part") == ev.LONGTERM and p.get("by") == "cold_start" and o.wishes:
            return replace(o, wishes=tuple(w for w in o.wishes if "." not in w.id))
        case ev.WISH:
            return _wish(o, e)
        case ev.PROMISE:
            return _promise(o, e)
        case ev.PREDICTION:
            return _prediction(o, e)
        case ev.NIGHT_REVIEW:
            return replace(o, night_reviewed_at=e.ts)
        case ev.IMPRESSION if p["op"] == "add":
            return replace(o, impressions=o.impressions + (
                Impression(str(e.seq), p["text"], p["source"], bool(p.get("keep")), e.ts),))
        case ev.IMPRESSION:
            return replace(o, impressions=tuple(x for x in o.impressions if x.id != p["id"]))
        case ev.MEME:
            return _meme(o, e)
        case ev.SHARE if p["op"] == "add":
            return replace(o, to_share=o.to_share + (Share(str(e.seq), p["text"], e.ts),))
        case ev.SHARE:
            return replace(o, to_share=tuple(x for x in o.to_share if x.id != p["id"]))
        case ev.MOOD:
            return replace(o, mood=p["text"], mood_seq=e.seq)
        case ev.NOTE:
            return replace(o, notebook=apply_note(o.notebook, e))
    return o


def _talk(o: Old, ts: datetime) -> Old:
    """对话里多了一句（他说的、我说出口的、我看他发的图）：和对话窗口里的是同一批句子。"""
    joined = o.chat_last_at is not None and ts - o.chat_last_at <= config.CHAT_GAP
    # 停机时他发的、连上才补进来的，发出时间可能比上一句早
    last = max(ts, o.chat_last_at) if joined else ts
    return replace(o, chat_run=o.chat_run + 1 if joined else 1, chat_last_at=last,
                   talk_since_tidy=o.talk_since_tidy + 1)


def _wish(o: Old, e: ev.Event) -> Old:
    p = e.payload
    if p["op"] == "add":
        return replace(o, wishes=o.wishes + (Wish(str(e.seq), p["text"], e.ts),))
    if p["op"] == "drop":
        return replace(o, wishes=tuple(w for w in o.wishes if w.id != p["id"]))
    fields = {k: p[k] for k in ("progress", "next", "last_try") if p.get(k)}
    return replace(o, wishes=tuple(replace(w, **fields) if w.id == p["id"] else w for w in o.wishes))


def _meme(o: Old, e: ev.Event) -> Old:
    p = e.payload
    match p["op"]:
        case "add":
            return replace(o, memes=o.memes + (Meme(str(e.seq), p["text"], p.get("meaning", ""), p.get("origin", ""),
                                                    p.get("usage", ""), p["source"], e.ts),))
        case "used":
            return replace(o, memes=tuple(replace(x, last_used=e.ts) if x.id == p["id"] else x for x in o.memes))
        case "caught":
            return replace(o, memes=tuple(replace(x, caught=p["caught"]) if x.id == p["id"] else x for x in o.memes))
        case "fade" | "drop":
            return replace(o, memes=tuple(x for x in o.memes if x.id != p["id"]))
    return o


def _promise(o: Old, e: ev.Event) -> Old:
    p = e.payload
    match p["op"]:
        case "add":
            due = date.fromisoformat(p["due"]) if p.get("due") else None
            return replace(o, promises=o.promises + (Promise(str(e.seq), p["text"], e.ts, due),))
        case "drop" if p["id"] == OWED_ID:
            # 欠着的回复写理由放下了：不再算欠着
            return replace(o, owed=0, owed_tick=None)
        case "kept" | "drop":
            return replace(o, promises=tuple(x for x in o.promises if x.id != p["id"]))
    return o


def _prediction(o: Old, e: ev.Event) -> Old:
    p = e.payload
    if p["op"] == "add":
        return replace(o, predictions=o.predictions + (
            Prediction(str(e.seq), p["text"], date.fromisoformat(p["due"]), e.ts),))
    done = next((x for x in o.predictions if x.id == p["id"]), None)
    if done is None:
        return o
    return replace(o, predictions=tuple(x for x in o.predictions if x.id != p["id"]),
                   checked=(o.checked + ((done.text, p["op"]),))[-config.RECENT_CHECKED:])
