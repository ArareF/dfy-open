"""监视器每日时间轴和计数。只保留活动说法、时刻、统计和故障，不保留对话和模型正文。"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from . import config, events as ev
from .core import feel as feelmod
from .core.labels import BURST_ACTION, CORE, NIGHT_ACTION, OLD, REST_ACTION
from .tools.external import PUBLIC, STAY, tools_from

_DAY_MINUTES = 24 * 60
# 时间轴上活动的分类（页面按它上色）：内在动作按名字；工作室的工具先看它声明在名片的哪一块（_BLOCK_KINDS），
# 再按名字的前缀（旧档案里的插件：旧身体 feeds.read、新身体 feeds_read）
_KINDS = frozenset({"sleep", "rest", "tidy", "idle", "chat", "feeds", "bili", "youtube", "browser", "studio"})
# 新身体的活动是工具名（或歇、睡、整理）：归到同几类上色。歇、整理各是一类（rest 是歇；清醒期旧档案里同名的连轴转
# 被迫歇、歇下来写今日已经发生也是歇着，夜里整理和整理是一类）。旧档案里的 wait 算发呆
_AWAKE_KINDS = {"wait": "idle", REST_ACTION: "rest", BURST_ACTION: "rest", NIGHT_ACTION: "tidy",
                "look_at_phone": "chat", "send": "chat", "show_picture": "chat", "show_studio_picture": "chat",
                "message_him": "chat", "react_to_message": "chat", "unsend": "chat",
                "web_search": "browser", "web_fetch": "browser"}
# 活动的说法：新身体的 action_start 自己带 label；没带的（旧身体的档案、重启后接着的那一项）按名字查这张表
# （和身体共用 dfy/core/labels.py），插件的工具再按它的声明补上（_names）。不认识的直接显示名字
_LABELS = {"chat": "找他聊"} | OLD | CORE
_NOTHING = "没在干什么"
# 醒着、手上没活动（一轮没调工具，等下一件事）：时间轴上画成淡淡一段，和停机的空白分开
_NONE_KIND = "none"
_ASLEEP = "sleep"  # 真睡着的活动名（夜里整理不算）：时间轴上长的这段会折起来
# 聊天不是工具：正文直接说、手机震时自动读，都不写 action_start（dfy/core/life.py）。按消息的时间补出"和他聊"
_CHAT_LABEL = "和他聊"
_FACE_LABEL = "面对面"
_QUIET = {None, "idle", "rest", REST_ACTION}
_CHAT_GAP = 5.0  # 分钟：两条消息隔得比这远，算两段聊天
_CHAT_LINGER = 2.0  # 分钟：最后一条消息之后再算这么久
# 在外面看着东西（插件的活动）时紧接着用这几个，还算在做那件事：11-14 以前看视频是打开以后按时长 wait，
# 等工作室的程序跑完也是。和身体判断"没离开这一页"用同一份（dfy/tools/external.py 的 STAY）。
# 做完一串以后的停顿不用借：它的活动名、说法就是刚做的那件事，接着画下去（同一个说法，"已经多久"从头一回算）
_OUTSIDE_KINDS = frozenset({"feeds", "bili", "youtube", "browser", "studio"})
# API 明细按"付钱给哪家"分：网页搜索 / 抓取走 DeepSeek 的工具 API（dfy/tools/web.py 记成这个插件名），算 DeepSeek 的
_WEB_PLUGIN = "deepseek"
# 群里别人说的话过遮挡时的来源（dfy/tools/groups.warn）：判出来是接一句提醒，不是遮掉
_GROUP_SOURCE = "里别人说的话"
_FEEL_EVERY = 5.0  # 分钟：时间轴上体力、精力的走势隔多久留一个点（到头、歇、睡、起来那一刻另留）


def _leak_where(where: str) -> str:
    """泄露反射拦在哪：往群里说 / 发图、往网上发（「逛」里的做法；旧记录里是带 PUBLIC 那句的）、画画的描述、
    工作室和别的对外工具（dfy/tools/groups、draw、external）。"""
    block = re.search(r"（([^·（）]+)·[^（）]*）$", where)
    if PUBLIC in where or (block and _BLOCK_KINDS.get(block.group(1)) == "browser"):
        return "web"
    if where.startswith("draw"):
        return "draw"
    if where.startswith("compose"):
        return "compose"
    if where.startswith("animate"):
        return "animate"
    return "group" if "群里的人都看得到" in where else "studio"


# 名片上的块（action_start 记的 block）画成哪一类：逛和以前的逛网页一个颜色，新闻和以前的看新闻一个颜色
_BLOCK_KINDS = {"逛": "browser", "新闻": "feeds", "社交收件箱": "browser"}


def _kind(name: str, block: str = "") -> str:
    if name in _AWAKE_KINDS:
        return _AWAKE_KINDS[name]
    if block in _BLOCK_KINDS:
        return _BLOCK_KINDS[block]
    head = re.split(r"[._]", name, maxsplit=1)[0]
    return head if head in _KINDS else "other"


def _names(listing: dict) -> dict[str, str]:
    """活动名 → 说法：上面那张表，加上插件清单里每个工具的 label（按新身体的声明转换，dfy/tools/external.py）。
    旧身体的活动名是"插件.工具"、新身体是"插件_工具"，两种都认。"""
    out = dict(_LABELS)
    for d in tools_from(listing)[0]:
        out[d.tool.name] = out[f"{d.plugin}.{d.name}"] = d.tool.label
    return out


def _label(names: dict[str, str], name: str | None) -> str:
    return names.get(name, name) if name else _NOTHING


def _merge(segments: list[dict]) -> list[dict]:
    """同一说法只合并相接的段，留出离开、停机等短暂空档。
    身体让歇的和她自己歇的不并（图上身体让的画斜纹）。"""
    out: list[dict] = []
    for seg in sorted(segments, key=lambda x: x["from"]):
        prev = out[-1] if out else None
        if (prev and prev["kind"] == seg["kind"] and prev["label"] == seg["label"]
                and prev.get("forced") == seg.get("forced") and seg["from"] <= prev["to"]):
            prev["to"] = max(prev["to"], seg["to"])
        else:
            out.append(seg)
    return out


def _local(t: datetime) -> datetime:
    return t.astimezone(config.LIFE_TZ)


def _when(t: datetime | None, now: datetime) -> str | None:
    """按生活时区写时间；不是今天的带上日期。"""
    if t is None:
        return None
    lt = _local(t)
    return f"{lt:%H:%M}" if lt.date() == _local(now).date() else f"{lt:%m-%d %H:%M}"


def _midnight(d: date) -> datetime:
    return datetime.combine(d, time(), config.LIFE_TZ)


def _minute(t: datetime, d: date) -> float:
    """t 是 d 这天（生活时区）零点起的第几分钟，落在这天外的夹到两头。"""
    return round(min(max((t - _midnight(d)).total_seconds() / 60, 0), _DAY_MINUTES), 1)


def _split(a: datetime, b: datetime):
    """把 a 到 b 这段按生活时区的零点切开：逐天给出 (那天, 起, 止)，单位是那天零点起的分钟。"""
    d = _local(a).date()
    while True:
        end = _midnight(d + timedelta(days=1))
        yield d, _minute(a, d), _minute(min(b, end), d)
        if b <= end:
            return
        a, d = end, d + timedelta(days=1)


def _chats(messages: list[tuple[float, bool]]) -> list[tuple[float, float]]:
    """把消息落点并成一段段聊天：隔得近的算同一段，最后一条之后再多算一会儿。单位是分钟。
    只有他发来、它没回的那段不算（睡着时手机震了、攒着没看，不是聊天）。"""
    bands: list[dict] = []
    for m, is_in in sorted(messages):
        end = m + _CHAT_LINGER  # 由活动边界截到现在；刚说出的那一刻也能判断正在聊
        if bands and m - bands[-1]["last"] <= _CHAT_GAP:
            b = bands[-1]
            b["last"], b["to"], b["spoke"] = m, max(b["to"], end), b["spoke"] or not is_in
        else:
            bands.append({"from": m, "last": m, "to": end, "spoke": not is_in})
    return [(b["from"], b["to"]) for b in bands if b["spoke"]]


def _uncovered(a: float, b: float, segments: list[dict]) -> list[tuple[float, float]]:
    """(a, b) 里没被活动块盖住的那几段。"""
    out = []
    for s in segments:
        if s["to"] <= a or s["from"] >= b:
            continue
        if s["from"] > a:
            out.append((a, min(s["from"], b)))
        a = max(a, s["to"])
        if a >= b:
            return out
    if a < b:
        out.append((a, b))
    return out


def _company(face: list[tuple[float, float]], chats: list[tuple[float, float]],
             sick: list[tuple[float, float]]) -> list[dict]:
    """在一起也能回体力。面对面优先于私聊，病着停下的时间不算陪伴。"""
    blocked = [{"from": a, "to": b} for a, b in sick]
    together = [{"from": a, "to": b, "kind": "face", "label": _FACE_LABEL}
                for start, end in face for a, b in _uncovered(start, end, blocked)]
    occupied = sorted(blocked + together, key=lambda x: x["from"])
    return _merge(together + [{"from": a, "to": b, "kind": "chat", "label": _CHAT_LABEL}
                              for start, end in chats for a, b in _uncovered(start, end, occupied)])


def _during_quiet(seg: dict, company: list[dict]):
    """只切正在运行的空闲段，既不占用睡觉、工具、强制休息，也不会把停机画成聊天。"""
    a, b = seg["from"], seg["to"]
    for band in company:
        if band["to"] <= a:
            continue
        if band["from"] >= b:
            break
        if a < band["from"]:
            yield seg | {"from": a, "to": band["from"]}
        yield band | {"from": max(a, band["from"]), "to": min(b, band["to"])}
        a = band["to"]
        if a >= b:
            return
    if a < b:
        yield seg | {"from": a}


@dataclass(slots=True)
class _Usage:
    """同一家、用途和模型当天的用量，最后一次调用时间用当地零点起的分钟数。"""

    calls: int = 0
    failed: int = 0
    cost: float = 0.0
    tokens_in: int = 0
    cache_hit: int = 0
    tokens_out: int = 0
    last: float = 0.0


def _hours() -> list[float]:
    return [0.0] * 24


class _Kept:
    """监视器存下来、重启接上的（dfy/monitor_keep.py）：先照 __init__ 摆好再盖上存的，
    以后多记一样，旧的那份里没有也有个空的。"""

    def __setstate__(self, kept: dict) -> None:
        self.__init__()
        vars(self).update(kept)


class _Day(_Kept):
    """一天的时间轴，只有时间、活动名、计数和故障的说法，不存内容。"""

    def __init__(self):
        # (起, 止, 活动名, 说法, 是不是身体让的)；旧身体没记说法
        self.segments: list[tuple[float, float, str | None, str | None, bool]] = []
        self.ticks: list[float] = []  # 旧身体的每一跳、新身体的每一轮调用
        self.feel: list[tuple[float, float, float]] = []  # (分钟, 体力, 精力)，隔 _FEEL_EVERY 分钟留一个点
        self.ends: list[dict] = []  # 到头了身体强制的那几下（分钟、强制了什么）
        self.sick: list[tuple[float, float]] = []  # 病着的时段（分钟）
        self.energy = 0.0  # 这天花的钱推着精力掉了多少（睡着时花的不算，同 dfy/core/feel.py）
        self.triggers: Counter[str] = Counter()
        self.said_in: list[float] = []
        self.said_out: list[float] = []
        self.chat: list[tuple[float, bool]] = []  # 私聊（分钟、是否收进来），当面说话不向离开之后延长
        self.face: list[tuple[float, float]] = []
        self.spend = _hours()
        self.errors: list[dict] = []
        self.api: defaultdict[tuple[str, str, str], _Usage] = defaultdict(_Usage)
        self.spend_api: defaultdict[str, list[float]] = defaultdict(_hours)
        self.plugins: dict[str, list[int]] = {}  # 外面的服务（工作室）→ [调了几次, 没成几次]
        self.counts: Counter[str] = Counter()  # 今天做了什么：只有次数（群、私信从哪来、画画、反射拦下、看图……）
        self.groups: defaultdict[str, Counter[str]] = defaultdict(Counter)  # 群（channel）→ 收到 / 说了 / 没发出去 / 看了 / 加提醒几条


class Days(_Kept):
    """把时间轴事件按天（生活时区）累起来：在做什么、哪几分钟跳过、他和它的消息落在哪（只有时间）、
    每小时花了多少、几点出过什么故障。翻到哪天都不用回头读档案。停机的时段什么都没有。"""

    def __init__(self):
        self._days: defaultdict[date, _Day] = defaultdict(_Day)
        # 还没记结束的活动：（起, 活动名, 说法, 是不是身体让的）；活动名是 None 的是醒着、手上没事
        self._open: tuple[datetime, str | None, str | None, bool] | None = None
        self.blocks: dict[str, str] = {}  # 活动名 → 它声明在名片的哪一块（action_start 记的 block）
        self._was: tuple[datetime, str | None, str | None, bool] | None = None  # 好好关掉时手上那件事（重启接着它）
        self._forced = False  # 刚记了一条身体强制的 act：紧接着的那项活动（歇、睡、整理）是身体让的
        self._sick_since: datetime | None = None  # 病着的话，从几点起
        self.face_since: datetime | None = None
        # 刚因为换事结束的插件活动：（活动名, 说法, 起, 止）。紧接着 wait 之类的，画成接着做它
        self._ended: tuple[str, str | None, datetime, datetime] | None = None
        # 现在这段是借来的：（实际的活动名, 这件事从几点做起）
        self._borrow: tuple[str, datetime] | None = None
        self._last: datetime | None = None  # 上一条记录的时间
        self.first: date | None = None  # 档案里第一条记录那天
        self._feel_at: feelmod.Feel | None = None  # 折完最近一条事件时的指针（零点还没有事件时，从它推到零点）
        self.group_names: dict[str, str | None] = {}  # 群（channel）→ 最近一次记下的名字

    def _day(self, t: datetime) -> tuple[_Day, float]:
        d = _local(t).date()
        return self._days[d], _minute(t, d)

    def fold(self, e: ev.Event, carry: str | None = None, *, facing: bool = False) -> None:
        """carry：BOOT 时状态里还记着的那项活动（重启接着原来的会话，boot 不带 activity，手上那件事照旧）。"""
        if self.first is None:
            self.first = _local(e.ts).date()
        if e.kind in (ev.DEVICE, ev.PRESENCE, ev.MOVE, ev.SHUTDOWN, ev.BOOT):
            if self.face_since and (not facing or e.kind in (ev.SHUTDOWN, ev.BOOT)):
                end = self._last if e.kind == ev.BOOT else e.ts
                for d, a, b in _split(self.face_since, end):
                    self._days[d].face.append((a, b))
                self.face_since = None
            if facing and not self.face_since and e.kind != ev.SHUTDOWN:
                self.face_since = e.ts
        self._timeline(e, carry)
        self._usage(e)
        self._count(e)
        self._last = e.ts

    def _timeline(self, e: ev.Event, carry: str | None) -> None:
        p = e.payload
        match e.kind:
            case ev.ACTION_START:
                if p.get("block"):
                    self.blocks[p["action"]] = str(p["block"])
                self._close(e.ts)
                ended, self._ended = self._ended, None
                forced, self._forced = self._forced, False
                if p["action"] in STAY and ended and e.ts - ended[3] < timedelta(minutes=1):
                    # 打开视频以后按时长等着、等程序跑完：还是在看 / 在工作室，不是发呆
                    self._open = (e.ts, ended[0], ended[1], False)
                    self._borrow = (p["action"], ended[2])
                else:
                    self._open = (e.ts, p["action"], p.get("label"), forced)
                    # 等完接着看同一处（同一个说法）：还是那一件事，"已经多久"从头一回打开算
                    goes_on = ended and ended[1] and ended[1] == p.get("label") and e.ts - ended[3] < timedelta(minutes=1)
                    self._borrow = (p["action"], ended[2]) if goes_on else None
            case ev.ACTION_END:
                if self._open and self._open[1] and p.get("why") == "switch" and _kind(self._open[1], self.blocks.get(self._open[1], "")) in _OUTSIDE_KINDS:
                    since = self._borrow[1] if self._borrow else self._open[0]
                    self._ended = (self._open[1], self._open[2], since, e.ts)
                self._close(e.ts)
                self._open, self._borrow = (e.ts, None, None, False), None  # 醒着、手上没事，到下一项活动为止
            case ev.SHUTDOWN:
                self._close(e.ts)
                self._was, self._open, self._ended, self._borrow = self._open, None, None, None
            case ev.BOOT:
                # 断片前没记结束的活动到这里为止。
                # 手上没事的那段只画到断之前的最后一条记录：突然断的没有 shutdown，不能把停机画成醒着
                # 重启后接着同一件事（睡着时重启）：起点还是原来那会儿，"已经多久"才说得对
                name = p.get("activity") or carry
                self._ended = None
                if name and self._open and (self._open[1] == name or self._borrow and self._borrow[0] == name):
                    return  # 延续同一段，不能再把重启前的部分记一次
                self._close(self._last if self._open and self._open[1] is None and self._last else e.ts)
                if name and self._was and self._was[1] == name:
                    self._open = (e.ts, name, self._was[2], self._was[3])  # 好好关掉的：从起来那一刻接着画，说法照旧
                    self._borrow = None
                else:
                    self._open = (e.ts, name, None, False)
                    self._borrow = None
                self._was = None
            case ev.ACT if p.get("why") == "forced":
                self._forced = True
                day, m = self._day(e.ts)
                day.ends.append({"at": m, "what": p.get("act")})
            case ev.SICK if p.get("op") == "start":
                self._sick_end(e.ts)
                self._sick_since = e.ts
            case ev.SICK:
                # 放开是别的进程写的（scripts/heal.py）：事件时间是表里最后一条的，真的时间在 at
                at = p.get("at")
                self._sick_end(datetime.fromisoformat(at) if at else e.ts)
            case ev.TICK:
                day, m = self._day(e.ts)
                day.ticks.append(m)
                day.triggers[p.get("trigger") or "?"] += 1
            case ev.TURN:
                day, m = self._day(e.ts)
                day.ticks.append(m)
                day.triggers["turn"] += 1
            case ev.MESSAGE_IN:
                day, m = self._day(e.ts)
                day.said_in.append(m)
                if p.get("via") != "face":
                    day.chat.append((m, True))
            case ev.MESSAGE_OUT if not p.get("failed"):
                day, m = self._day(e.ts)
                day.said_out.append(m)
                if p.get("via") != "face":
                    day.chat.append((m, False))
            case ev.ERROR:
                day, m = self._day(e.ts)
                day.errors.append({"at": m, "where": p.get("where", ""), "fact": p.get("fact", "")})

    def _voice_usage(self, e: ev.Event, voice: dict) -> None:
        """私信和群里的一条语音。听成记实际模型，改用本地听写或两边都没听成，已经花的钱也照记。"""
        by, cost = voice.get("heard_by"), voice.get("cost", 0.0)
        if by and by != "whisper":
            self._api(e, "google", "hear", by, True, cost)
        elif cost:  # 单有 ear_error 也可能是读文件、解码就失败了，还没问谷歌
            self._api(e, "google", "hear", config.EAR_MODEL, False, cost)

    def _usage(self, e: ev.Event) -> None:
        """对照各年代的调用记录统计用量。语音消息同时在时间轴上计数。"""
        p = e.payload
        match e.kind:
            case ev.MESSAGE_IN:
                for v in p.get("voices", ()):
                    self._voice_usage(e, v)
            case ev.GROUP_HEAR if p.get("voice"):
                self._voice_usage(e, p["voice"])
            case ev.WATCH_SOUND if "cost" in p:  # 旧档案里替客户端听的声音，后来改记在 RELAY
                self._api(e, "google", "relay", config.EAR_OLD_MODEL, "bad" not in p, p["cost"])
            case ev.HELPER if p.get("op") == "step":
                self._api(e, p.get("provider") or "other", "helper", p.get("model") or "", "error" not in p,
                          p.get("cost", 0.0), p.get("input_tokens"), p.get("cache_hit_tokens"), p.get("output_tokens"))
            case ev.RELAY:
                # 替客户端问（dfy/relay.py）：都照调用记录记。12-11 以前写声音的耳朵没交调用记录（那时的这一条
                # 也不记 by），按这一条的花费记在 Gemini 头上；之后的不会走到这里（本地听出没人说话的 by 是 vad，没花钱）
                for c in p.get("calls", ()):
                    self._api(e, c.get("provider") or "other", "relay", c.get("model") or "", c.get("ok", True),
                              c.get("cost", 0.0), c.get("input_tokens"), None, c.get("output_tokens"))
                if (not p.get("calls") and "by" not in p and p.get("what", "").startswith("write")
                        and (p.get("cost") or "error" not in p)):
                    self._api(e, "google", "relay", config.EAR_OLD_MODEL, "error" not in p, p.get("cost", 0.0))
            case ev.MODEL_CALL:
                self._api(e, p.get("provider") or "other", p.get("role") or "?", p.get("model") or "",
                          p.get("ok", True), p.get("cost", 0.0), p.get("input_tokens"), p.get("cache_hit_tokens"),
                          p.get("output_tokens"))
            case ev.PLUGIN_IO if p.get("op") == "call":
                failed = "error" in p or bool((p.get("result") or {}).get("is_error"))
                if p.get("plugin") == _WEB_PLUGIN or p.get("cost"):
                    # 搜索 / 抓取按次花钱，和模型调用记在一条花费上（别的插件记了花费的，钱算在那个插件名下）
                    self._api(e, p.get("plugin") or "other", f"web_{p.get('tool')}", "", not failed, p.get("cost", 0.0))
                if p.get("plugin") and p["plugin"] != _WEB_PLUGIN:
                    n = self._day(e.ts)[0].plugins.setdefault(p["plugin"], [0, 0])
                    n[0] += 1
                    n[1] += failed
            case ev.DRAW:
                usage = p.get("usage") or {}
                # 画画按谁画的（12-13 以前只有 GPT，没记 by）记在那家的花费上；描述、参考图不上页面
                by = p.get("by") or "GPT"
                painter = config.DRAW_PAINTERS.get(by) or {"bill": "other", "model": by}  # 表里拿掉了的那家
                self._api(e, painter["bill"], "draw", painter["model"], "error" not in p, p.get("cost", 0.0),
                          usage.get("input_tokens", usage.get("promptTokenCount")), None,
                          usage.get("output_tokens", usage.get("candidatesTokenCount")))
                day = self._day(e.ts)[0]
                day.counts["draw_failed" if "error" in p else "draw"] += 1
                if p.get("groups") and "error" not in p:
                    day.counts["draw_group"] += 1
            case ev.COMPOSE:
                model = p.get("model", config.COMPOSE_IMAGE_MODEL)
                self._api(e, "codex" if model == config.SOUND_MODEL else "google", "compose", model,
                          "error" not in p, p.get("cost", 0.0),
                          None, None, None)
                day = self._day(e.ts)[0]
                day.counts["compose_failed" if "error" in p else "compose"] += 1
                if p.get("groups") and "error" not in p:
                    day.counts["compose_group"] += 1
            case ev.ANIMATE:
                # 让图动起来（xAI）按接口回的花费记在这条上；描述、第一帧不上页面
                self._api(e, "xai", "animate", config.ANIMATE_MODEL, "error" not in p, p.get("cost", 0.0),
                          None, None, None)
                day = self._day(e.ts)[0]
                day.counts["animate_failed" if "error" in p else "animate"] += 1
                if p.get("groups") and "error" not in p:
                    day.counts["animate_group"] += 1
            case ev.LISTEN:
                # 替她听（谷歌）记在这条花费上；听到的、她想要的不上页面
                usage = p.get("usage") or [{}]
                self._api(e, "google", "listen", p.get("by", config.EAR_OLD_MODEL), "error" not in p, p.get("cost", 0.0),
                          sum(u.get("total_input_tokens", 0) for u in usage) or None, None,
                          sum(u.get("total_output_tokens", 0) + u.get("total_thought_tokens", 0) for u in usage) or None)
                day = self._day(e.ts)[0]
                day.counts["listen_failed" if "error" in p else "listen"] += 1

    def _api(self, e: ev.Event, provider: str, role: str, model: str, ok: bool, cost: float,
             tokens_in: int | None = None, cache_hit: int | None = None, tokens_out: int | None = None) -> None:
        # 帮手的调用记的是 ASSIST_PROVIDERS 里的名字（gemini），换成付钱的那家（google），和这家别的调用合成一行
        provider = config.ASSIST_PROVIDERS.get(provider, {}).get("bill", provider)
        day, m = self._day(e.ts)
        cost = cost or 0.0
        hour = _local(e.ts).hour
        day.spend[hour] += cost
        day.spend_api[provider][hour] += cost
        a = day.api[provider, role, model]
        a.calls += 1
        a.failed += not ok
        a.cost += cost
        a.tokens_in += tokens_in or 0
        a.cache_hit += cache_hit or 0
        a.tokens_out += tokens_out or 0
        a.last = m

    def _count(self, e: ev.Event) -> None:
        """今天做了什么的次数：群、私信从哪来往哪去、往网上动手、反射拦下、看图、形象。不存内容。"""
        p = e.payload
        match e.kind:
            case ev.MESSAGE_IN:
                key = "face" if p.get("via") == "face" else p.get("app") or config.CHAT_APP
                self._day(e.ts)[0].counts[f"in:{key}"] += 1
            case ev.MESSAGE_OUT if not p.get("failed"):
                self._day(e.ts)[0].counts[f"out:{p.get('via') or p.get('app') or config.CHAT_APP}"] += 1
            case ev.GROUP_IN if p.get("kind") == "message" and p.get("channel"):
                self.group_names[p["channel"]] = p.get("channel_name") or self.group_names.get(p["channel"])
                self._group(e, "in")
            case ev.GROUP_OUT if p.get("channel"):
                self.group_names[p["channel"]] = p.get("channel_name") or self.group_names.get(p["channel"])
                self._group(e, "failed" if p.get("failed") else "image" if p.get("image") else "out")
            case ev.WEB_OUT:  # 往网上动手：做成的按做法数，没做成、没等到回音的一起数；写的字、链接不上页面
                self._day(e.ts)[0].counts["web_out_failed" if "error" in p else f"web_out:{p.get('verb')}"] += 1
            case ev.GROUP_READ if p.get("channel"):
                if p.get("by") != "chatting":  # 正在群里聊、身体直接读给它的不算它去看了一眼
                    self._group(e, "read")
                if p.get("warned"):
                    self._group(e, "warned", int(p["warned"]))
            case ev.SENSE if p.get("question") == "leak" and p.get("blocked"):
                day = self._day(e.ts)[0]
                day.counts["leak"] += 1
                day.counts[f"leak:{_leak_where(p.get('where') or '')}"] += 1
                if not p.get("checked"):
                    day.counts["unchecked"] += 1
            case ev.SENSE if p.get("question") == "hidden" and p.get("hidden"):
                day = self._day(e.ts)[0]
                day.counts["warned" if str(p.get("source", "")).endswith(_GROUP_SOURCE) else "veiled"] += 1
                if not p.get("checked"):
                    day.counts["unchecked"] += 1
            case ev.LOOK:
                self._day(e.ts)[0].counts["look_failed" if "fact" in p else "look"] += 1
            case ev.GROUP_LOOK:
                self._day(e.ts)[0].counts["group_look_failed" if "fact" in p else "group_look"] += 1
            case ev.SCREEN:  # 旧档案里的截图
                self._day(e.ts)[0].counts["screen" if "file" in p else "screen_failed"] += 1
            case ev.SCENE if "main" in p or {"refused", "bad", "error"} & p.keys():  # 通话里送来的画面、没给成的（只听不看的不算）
                self._day(e.ts)[0].counts["screen" if "main" in p else "screen_failed"] += 1
            case ev.POSE:
                self._day(e.ts)[0].counts["pose_failed" if "error" in p else "pose"] += 1
            case ev.MOVE:
                self._day(e.ts)[0].counts["move"] += 1
            case ev.SENSE if p.get("layer") == "judge" and not p.get("must_reply"):
                # 判断接口：判了几次、几次没判成（没判成按"否"走了：危机也判不出来）、各题的次数。
                # "危机读完了，必须回"（must_reply）是身体记的记号，不是一次判断，不算
                day = self._day(e.ts)[0]
                day.counts["judge"] += 1
                day.counts[f"judge:{p.get('question')}"] += 1
                if p.get("error"):
                    day.counts["judge_failed"] += 1
                    day.counts[f"judge_failed:{p.get('question')}"] += 1
            case ev.ACT if p.get("why") == "forced":
                self._day(e.ts)[0].counts[f"forced:{p.get('act')}"] += 1
            case ev.SICK if p.get("op") == "start":
                self._day(e.ts)[0].counts["sick"] += 1

    def _group(self, e: ev.Event, what: str, n: int = 1) -> None:
        self._day(e.ts)[0].groups[e.payload["channel"]][what] += n

    def _close(self, at: datetime) -> None:
        if self._open is None:
            return
        for d, a, b in _split(self._open[0], at):
            self._days[d].segments.append((a, b, *self._open[1:]))

    def _sick_end(self, at: datetime) -> None:
        if self._sick_since is None:
            return
        for d, a, b in _split(self._sick_since, max(at, self._sick_since)):
            self._days[d].sick.append((a, b))
        self._sick_since = None

    def drain(self, e: ev.Event, by: float) -> None:
        if by > 0:
            self._day(e.ts)[0].energy += by

    def energy(self, d: date) -> float:
        day = self._days.get(d)
        return day.energy if day else 0.0

    def midnight(self, at: datetime, f: feelmod.Feel) -> None:
        """指针在 at（某天零点）的数：前一天画到 24 点，这一天从 0 点画起（睡着时没有事件，跨零点那一觉不断线）。"""
        d = _local(at).date()
        self._days[d - timedelta(days=1)].feel.append((float(_DAY_MINUTES), round(f.vigor, 1), round(f.energy, 1)))
        self._days[d].feel.append((0.0, round(f.vigor, 1), round(f.energy, 1)))

    def feel(self, e: ev.Event, f: feelmod.Feel) -> None:
        """这一刻体力、精力在哪（折完这条事件的）。隔 _FEEL_EVERY 分钟留一个点；歇、睡、起来、到头那一刻另留，
        线才拐在对的地方。睡着时没有事件，两头之间画成直线。"""
        self._feel_at = f
        if not f.on:
            return
        day, m = self._day(e.ts)
        turn = e.kind == ev.ACT
        if day.feel and not turn and m - day.feel[-1][0] < _FEEL_EVERY:
            return
        day.feel.append((m, round(f.vigor, 1), round(f.energy, 1)))

    def started(self, name: str) -> datetime | None:
        """现在这段活动的起点。重启后接着同一件事时，是重启前的起点；借着前一件事画的，是那件事的起点。"""
        if self._borrow and self._borrow[0] == name:
            return self._borrow[1]
        if self._open and self._open[1] == name:
            return self._open[0]
        return None

    def borrowed(self, name: str, names: dict[str, str]) -> str | None:
        """name 这会儿算在前一件事里的话，那件事的说法（"在干什么"跟时间轴说同一句）。"""
        if self._borrow and self._borrow[0] == name and self._open:
            return self._open[2] or _label(names, self._open[1])
        return None

    def _private_chats(self, d: date, cap: float) -> list[tuple[float, float]]:
        """把零点两侧仍在同一段的私聊接上。"""
        messages = []
        end = cap + _CHAT_GAP if cap == _DAY_MINUTES else cap
        for delta in (-1, 0, 1):
            day = self._days.get(d + timedelta(days=delta))
            if day:
                messages.extend((m + delta * _DAY_MINUTES, incoming) for m, incoming in day.chat
                                if -_CHAT_GAP <= m + delta * _DAY_MINUTES <= end)
        return _chats(messages)

    def company_now(self, now: datetime) -> tuple[str, datetime] | None:
        """首屏用事件当下的在场状态，不借用刚刚结束的上一格。"""
        if not self._open or self._open[1] not in _QUIET or self._open[3] or self._sick_since:
            return None
        if self.face_since:
            return _FACE_LABEL, self.face_since
        d = _local(now).date()
        m = _minute(now, d)
        chats = self._private_chats(d, m)
        if chats and chats[-1][0] <= m < chats[-1][1]:
            return _CHAT_LABEL, _midnight(d) + timedelta(minutes=chats[-1][0])
        return None

    def view(self, d: date, names: dict[str, str], now: datetime, feel_now: feelmod.Feel | None = None) -> dict:
        """d 这天的时间轴。今天的 now 是零点起的分钟，过去的天是 None。feel_now：推到现在的指针（今天的走势画到现在）。"""
        day = self._days.get(d) or _Day()
        raw = list(day.segments)
        if self._open:  # 还在做的活动画到现在；跨过零点的，过去那天画满
            raw += [(a, b, *self._open[1:])
                    for dd, a, b in _split(self._open[0], max(now, self._open[0])) if dd == d]
        sick = list(day.sick)
        if self._sick_since is not None:
            sick += [(a, b) for dd, a, b in _split(self._sick_since, max(now, self._sick_since)) if dd == d]
        face = list(day.face)
        if self.face_since is not None:
            face += [(a, b) for dd, a, b in _split(self.face_since, max(now, self.face_since)) if dd == d]
        company = _company(face, self._private_chats(d, _minute(now, d)), sick)
        segments = []
        for a, b, name, label, forced in raw:
            kind = _kind(name, self.blocks.get(name, "")) if name else _NONE_KIND
            seg = {"from": a, "to": b, "label": label or _label(names, name), "kind": kind}
            if name in _QUIET and not forced:
                segments.extend(_during_quiet(seg, company))
                continue
            if name == _ASLEEP:
                seg["asleep"] = True
            if forced:
                seg["forced"] = True
            segments.append(seg)
        segments = _merge(segments)
        is_today = d == _local(now).date()
        line = [list(x) for x in day.feel]
        if is_today and feel_now is not None and feel_now.on:
            # 零点以后还没有事件（还在睡）：从 0 点画起；今天的线画到现在
            if feel_now.at and (not line or line[0][0] > 0):
                last = self._feel_at
                if last is not None and last.on and last.at and last.at < _midnight(d):
                    f0 = feelmod.advance(last, _midnight(d))
                    line.insert(0, [0.0, round(f0.vigor, 1), round(f0.energy, 1)])
            line.append([_minute(now, d), round(feel_now.vigor, 1), round(feel_now.energy, 1)])
        return {"date": d.isoformat(), "now": _minute(now, d) if is_today else None,
                "segments": segments, "ticks": list(day.ticks), "triggers": dict(day.triggers),
                "feel": line, "ends": list(day.ends), "sick": [list(x) for x in sick],
                "in": list(day.said_in), "out": list(day.said_out),
                # 日账先合计再舍入，分项多保留几位，避免小额调用在按家汇总前就变成零。
                "spend_by_hour": [round(x, 8) for x in day.spend], "spend_total": round(sum(day.spend), 8),
                "energy_spent": round(day.energy, 1) if line else None,
                "errors": list(day.errors),
                # API 明细（哪家、用途、模型）：页面按家合起来，点开看用途；没有内容，只有次数、token 和钱
                "api": [{"provider": provider, "role": role, "model": model, "calls": a.calls, "failed": a.failed,
                         "cost": round(a.cost, 8), "tokens_in": a.tokens_in, "cache_hit": a.cache_hit,
                         "tokens_out": a.tokens_out, "last": a.last}
                        for (provider, role, model), a in sorted(day.api.items(), key=lambda x: -x[1].cost)],
                "spend_api": {k: [round(x, 8) for x in v] for k, v in day.spend_api.items()},
                "plugins": {k: {"calls": n[0], "failed": n[1]} for k, n in day.plugins.items()},
                "counts": dict(day.counts),
                "groups": [{"name": self.group_names.get(ch) or ch} | dict(c) for ch, c in day.groups.items()]}
