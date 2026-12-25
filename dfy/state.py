"""当前状态 = 事件表的折叠（纯函数）。逐条 apply、从快照续读和从头 fold，三者结果必须一致。"""

from collections.abc import Iterator, Set
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Iterable

from . import config
from . import events as ev
from .memdoc import Doc, of as doc_of
from . import legacy
from .legacy import Old
from .kernel.stimuli import Stimulus, pended
from .core import feel as feelmod
from .core.feel import Feel
from .session import SessionView, apply_session


@dataclass(frozen=True)
class Message:
    seq: int
    ts: datetime
    text: str
    images: tuple[dict, ...] = ()  # 他发的图（message_in 的 images），读的时候看
    context: str = ""  # 引用的旧消息，不能当作新消息正文
    kind: str = "message"
    device: str = ""  # 当面说的（第 17 节）：在哪台说的
    app: str = ""  # 哪个聊天软件来的（事件的 app）；空的是默认的 Discord
    seen: dict | None = None  # 当面说的：那台当时的画面（file、type、dir，存在 images/peek）
    heard: bool = False  # 当面说的：对着麦克风说、听写出来的（不是打的字）
    reply_seq: int = 0  # 他引用的那条在档案里的编号（找到了才有）
    board: dict | None = None  # 当面说的：那台一起带来的之前变化大的几张拼的小图（同 seen）
    around: dict | None = None  # 当面说的：那台一起带来的攒着的字、声音写成的字（{at: 到的时刻, notes, sound}）


@dataclass(frozen=True)
class Group:
    """它进的一个群（Discord 频道或 QQ 群，第 6 节"群聊"；QQ 的 channel 带 qq: 前缀）。"""
    channel: str
    name: str
    last_id: str = ""  # 记下的最新一条消息的编号：连上时从它往后补
    # 没看的消息：（seq, 发出的时间, 冲不冲着她）。只留最近 GROUP_UNREAD_MAX 条，冲着她的（@、回她、叫名字）一直留到看过；
    # 还算几条没看由 unread() 按时间数（过了 GROUP_FRESH 的不算）
    unread: tuple[tuple[int, datetime, bool], ...] = ()
    muted: bool = False  # 她开了免打扰（GROUP_MUTE）：不报条数、不顺带告诉她攒了多少、闲着时不判；@、戳她照旧震
    last_seq: int = 0  # 最新一条群消息（group_in）的 seq
    seen_upto: int = 0  # 它看到了哪条（look_at_group 读到的 seq）
    judged_upto: int = 0  # 判"有没有人在跟它说话"判到哪条（硬规则震过、JEV 判过、它看过都算）
    judged_at: datetime | None = None  # 上一次判的时间
    pending_since: datetime | None = None  # 还没判的那几条里最早的到达时间；都判过为 None
    me: str = ""  # 它在这个群里的名字
    talk_at: datetime | None = None  # 正在群里聊从哪一刻算（chatting）：它最近一次在这个群说话（group_out）、自己看这个群
    # （group_read），或者正在聊时判出有人在跟它说话（sense group 有 feeling）。以前正在聊时身体直接读给它的（by chatting）不算：
    # 不然群里一直有人说话，它就一直出不来（11-27）


@dataclass(frozen=True)
class Person:
    """认识的人（第 9 节）：群里的一个人，它对这个人的印象。"""
    id: str  # 用户 ID（QQ 的带 qq: 前缀）
    name: str  # 写这一页时的名字
    doc: Doc  # 这一页，一条条的（dfy/memdoc.py）
    seq: int  # 这一版那条事件的 seq


@dataclass(frozen=True)
class Line:
    ts: datetime
    who: str  # "他" / "我"
    text: str
    # 走的哪条路：face 当面 / note 纸条 / discord / qq（11-07，桌宠的历史要标来源）；不参与比较
    via: str = field(default="", compare=False)
    seq: int = field(default=0, compare=False, repr=False)  # 档案中的先后，发生在同一刻的消息也能区分


class SeenKeys(Set):
    """看过的链接（State.seen_keys）：只增不减，用起来和 frozenset 一样（in、迭代、len、相等）。
    每来一条见闻都复制整个集合，从头折叠就是平方的：前后几版共用同一份，各自只记着自己看得见前几个；
    在旧的一版上再加（分了叉）才复制。旧的那版照样不变，apply 仍是纯函数。"""

    __slots__ = ("_keys", "_n")

    def __init__(self, keys: Iterable[str] = ()):
        self._keys: dict[str, int] = {}  # 键 → 第几个加进来的（前后几版共用）
        for k in keys:
            self._keys.setdefault(k, len(self._keys))
        self._n = len(self._keys)

    def with_key(self, key: str) -> "SeenKeys":
        if key in self:
            return self
        if self._n == len(self._keys):  # 这一版是最新的：接着往共用的那份里加
            new = object.__new__(SeenKeys)
            new._keys = self._keys
        else:
            new = SeenKeys(self)
        new._keys[key] = self._n
        new._n = self._n + 1
        return new

    def __contains__(self, key) -> bool:
        return self._keys.get(key, self._n) < self._n

    def __iter__(self) -> Iterator[str]:
        for k, i in self._keys.items():
            if i >= self._n:
                return
            yield k

    def __len__(self) -> int:
        return self._n

    def __repr__(self) -> str:
        return f"SeenKeys({list(self)!r})"


@dataclass(frozen=True)
class Blackout:
    """一次断片：从最后一条事件到这次启动，它没有意识（第 4 节）。"""
    since: datetime
    until: datetime
    clean: bool  # 是被好好关掉的（有 shutdown 事件）；否则是突然断的（卡死被杀、断电、崩溃）
    unsent: tuple[str, ...]  # 被关掉时还没说出去的话（突然断的不知道）
    was: str | None  # 断之前在干嘛


@dataclass(frozen=True)
class TodayItem:
    """今日已经发生的一条（10-31 起一条条记，见 _today）。id 从 1 数，夜里整理完重新数；at 是记下的那次歇下来的时间。"""
    id: int
    text: str
    at: datetime


@dataclass(frozen=True)
class Persona:
    """人格的一个版本：它自己写的自传 + 我和他（起初是他写的种子原文，第 11 节）。"""
    version: int
    autobiography: Doc  # 一条条的（dfy/memdoc.py）
    relationship: Doc


@dataclass(frozen=True)
class Collected:
    """收藏夹的一张图（第 9 节）："它喜欢过这张图"的记录；图片文件在身体的图片目录根下。
    storage 是它存在哪：以前收在电脑里的记着"电脑"，搬过来以后（collect 的 moved）是"身体"。"""
    id: str
    file: str
    description: str  # 它眼里哪里好笑 / 好在哪
    seen: str  # 看到了什么
    tags: tuple[str, ...]
    url: str  # 出自哪一页
    since: datetime
    source: str = config.NOTE_WEB
    storage: str = "电脑"
    sticker: str = ""  # 她给它起的表情包名字（collect 的 sticker / op sticker，12-05）：话里写 [名字] 就发它；空的不是表情包
    shared: bool = False  # 他私信发来的图设为表情包时已过 taking_out 审核（12-08）：之后往群里发、话里写 [名字] 直接放行
    sticker_since: datetime | None = None  # 起这个表情包名字的时刻（12-22 按最久没用淘汰）
    sticker_used_at: datetime | None = None  # 最近一次当表情包发出的时刻（12-22；改名保留）


@dataclass(frozen=True)
class Diary:
    """一篇日记（第 3、9 节）：一天一篇，day 是哪个生活日（东京时间）；同一天再写一次就换掉那天那篇。"""
    day: date
    text: str
    at: datetime
    seq: int


@dataclass(frozen=True)
class Agreement:
    """一条约定（第 5、10 节）：一件事 + 哪天见分晓。到期那天在醒来消息里提醒。"""
    id: str
    text: str
    due: date
    made_at: datetime


@dataclass(frozen=True)
class Rest:
    """休息中（rest start 到写成、没歇成或会话结束）：为什么歇、写完再歇多久、打盹的话睡到几点、想了几次。"""
    why: str  # rest 它自己歇 / nap 去睡但离上次整理不够久 / full 眼前装不下了，身体强制
    minutes: int = 0
    until: datetime | None = None  # 打盹：写完睡到几点
    calls: int = 0  # 休息中调了几次（上限 REST_MAX_CALLS）


@dataclass(frozen=True)
class Game:
    """旧档案里牌桌上的一局（牌桌在身体里的时候）。只搬事件里的数据，不过规则。"""
    id: int  # start 那条事件的 seq
    kind: str  # 下的什么：gomoku / othello
    her: str  # 她执哪边：black / white
    by: str  # 谁开的：him / her
    started: datetime
    moves: tuple[str, ...] = ()  # 每一步下在哪，按先后
    moved_at: datetime | None = None  # 最近一步的时间
    over: str = ""  # 下完了：win / draw / resign / dropped；还在下是空的
    winner: str | None = None  # 赢了的那边（win、resign 才有）


@dataclass(frozen=True)
class State:
    last_event_at: datetime | None = None
    # 在干嘛
    activity: str | None = None
    activity_params: dict = field(default_factory=dict)
    activity_since: datetime | None = None
    activity_until: datetime | None = None
    # 消息
    unread: tuple[Message, ...] = ()
    unheard: tuple[Message, ...] = ()  # 他当面说的、它还没听到的（睡着、歇着时攒着；不进手机，第 17 节）
    dialogue: tuple[Line, ...] = ()
    last_user_msg_at: datetime | None = None
    # 聊天安静的追问（11-14 拿掉了，身体不再看这两项；旧档案里的 chat_quiet 照样折叠）
    last_out_at: datetime | None = None
    last_read_at: datetime | None = None  # 上次读完未读（look_at_phone / 反射 / 聊天中直接读）
    # 今天（按它的生活时区）
    day: date | None = None
    spent_today: float = 0.0
    # Claude 的额度（每月 100 美元，当月过期，dfy/helper.py 按这几个算还能花多少）
    claude_month: str = ""  # 哪个月，2026-11
    claude_month_spent: float = 0.0
    claude_day_spent: float = 0.0
    helper_running: int | None = None  # 子代理正在做的那件事（start 事件的编号）
    media_running: tuple[tuple[str, int], ...] = ()  # 还没有交回的创作（种类、开始时的事件编号）
    helper_reports: tuple[dict, ...] = ()  # 做完了、还没告诉它的：id、ok、task、report
    # 身体
    last_boot_at: datetime | None = None
    last_downtime: timedelta | None = None  # 第一次醒来没有"停机"
    blackout: Blackout | None = None  # 最近一次断片；第一次醒来为 None
    shutdown_unsent: tuple[str, ...] | None = None  # 被好好关掉时没说出去的话；None = 上次启动后没被好好关过
    # 形象的设备（第 17 节）：开着隐私模式的不在里面
    devices: tuple[str, ...] = ()  # 能去的设备，按连上的先后
    present_at: tuple[str, ...] = ()  # 他在哪几台前
    at: str | None = None  # 它在哪台上；None 在自己那边
    peeking: str | None = None  # （旧档案里的，只折叠）它正在窥屏的那台（11-07）；None 没在看
    gives: tuple[tuple[str, str, bool, bool], ...] = ()  # 面对面时他那头给了什么（give 事件）：（设备, 画面 screen / camera / 空, 开没开麦克风, 电脑里的声音给不给听）；断开就没了
    muted: tuple[str, ...] = ()  # 他关了"放她的声音"的那几台（give 的 voice 是 false）：她在那台说的话不念、只出字；断开就没了
    watching: str | None = None  # （旧档案里的，只折叠）它正通过哪台的摄像头看（11-11）；None 没在看
    call: str | None = None  # 开着通话的那台（dfy/organs/eyes.py）：面对面、她开着看或听时就是她所在的那台；None 没在通话
    call_see: bool = False  # 通话里她那头收不收画面
    call_hear: bool = False  # 通话里她那头收不收声音
    call_pace: tuple[int, int] | None = None  # 通话里的节奏（两份之间最少、最多隔几秒）；12-12 以前记的没有
    speakers: tuple[str, ...] = ()  # 出得了她的声音的那几台（hello 的 speech）：连上时的 device 事件带着，11-14 起摄像头的 camera 事件也带着
    chat_app: str = config.CHAT_APP  # 他最近一条私信是哪个聊天软件来的：经聊天软件说的话走它（第 6 节"送到哪"）
    tool_waits: tuple[tuple[str, str], ...] = ()  # 外面的工具那边在等她什么（工具名，一句话），进完整状态的"谁在等谁"
    game: Game | None = None  # 旧档案：牌桌在身体里时最近的一局；牌桌搬进工作室以后不再变
    pending: tuple[Stimulus, ...] = ()  # 还没给它的刺激（dfy/kernel/stimuli.py）：重启以后还在
    tonight: tuple[dict, ...] = ()  # 白天想改记忆、留给今晚落定的（later 事件：seq、tool、args、about）；整理完清掉
    # 群聊（第 6 节）：按第一次有消息的先后
    groups: tuple[Group, ...] = ()
    met: tuple[tuple[str, str], ...] = ()  # 群里说过话的人（不含他）：（用户 ID，最近的名字）
    people: tuple[Person, ...] = ()  # 认识的人：它写过印象的那几个
    # 能力
    seen_keys: SeenKeys = field(default_factory=SeenKeys)  # 看过的链接（没有链接的按平台 + 标题），同一条只记一次
    # 人格（第 9、11 节）：冷启动前为 None
    persona: Persona | None = None
    collection: tuple[Collected, ...] = ()  # 收藏夹里还在的图
    memory_tidied_at: datetime | None = None  # 上一次睡觉整理
    memory_tidied_seq: int = 0  # 上一次睡觉整理那条事件的 seq；下一次整理它之后的事
    # 会话：进行中的那一段；没有会话（睡着、旧身体）为 None
    session: SessionView | None = None
    ctx_tokens: int = 0  # 上一轮调用的 prompt_tokens：脑容量按它算
    ctx_bytes: int = 0  # 这一段会话带着的图发给模型时有多重（字节）：脑容量也按它算，哪样更满算哪样（dfy/core/feel.py）
    feel: Feel = Feel()  # 三根指针里的体力、精力（dfy/core/feel.py）；旧档案一直是没开
    tidy: str | None = None  # 在整理（self 她自己 / forced 余量用光 / big 大睡醒来前 / hand 手上那张表换了），会话开、关时清掉
    tidy_turns: int = 0  # 这次整理想了几轮（到 config.TIDY_MAX_TURNS 身体替她收尾）
    sick: dict | None = None  # 病了（since、what），强制停下等他介入；scripts/heal.py 放开（sick op=end）
    speak_mode: str = "文字"  # 她在客户端说话的形式（语音 / 文字），她用「面对面」切（11-19 以前是 voice）
    see: bool = False  # 面对面时她看不看他给的画面（「面对面」的"看"，设一次一直这样）
    hear: bool = False  # 面对面时她听不听他那边的声音（「面对面」的"听"）
    focus: str = config.FACE_FOCUS_DEFAULT  # 面对面时她的专注度（「面对面」的 focus，config.FACE_FOCUS 的一档）：画面和声音送得多勤
    # 清醒期（v3）的旧档案：让出的一段时间由带 wait 的 action_start 开始、action_end 结束；睡到几点记在 session_end 里
    waiting_until: datetime | None = None  # 在歇（rest）、在停顿（做完一串以后）：到什么时候；11-14 以前还有 wait 工具
    asleep_until: datetime | None = None  # 睡着：定好的醒的时间（会话结束时它定的；新会话开始就清掉）
    night: bool = False  # 在夜里整理（同一段会话的尾巴）：night start 开始，被惊醒（night stop）或会话结束为止
    night_until: datetime | None = None  # 夜里：整理完定好几点醒（sleep 时定的）
    night_checked: bool = False  # 这次整理校对员看过了（night_check；整理完 memory_tidy 清掉），一次整理只看一次
    night_chats: int = 0  # 这次大睡整理向校对员商量了几轮（整理完 memory_tidy 清掉，硬上限 config.NIGHT_CHECK_MAX_CHATS）
    rest: Rest | None = None  # 休息中（同一段会话的一截）：rest start 开始，没歇成（rest stop）或会话结束为止
    # 今日已经发生（休息时一条条记的）：夜里整理完（memory_tidy）清空
    today: tuple[TodayItem, ...] = ()
    today_dropped: tuple[tuple[TodayItem, str], ...] = ()  # 白天删掉的条目和当时写的理由（夜里整理时给它看）
    today_upto: int = 0  # 最近一次记到哪条事件
    today_at: datetime | None = None  # 最近一次记下的时间
    # 记忆分成的几层（第 9 节）
    longterm: Doc | None = None  # 长期记忆：一条条的一份文档（dfy/memdoc.py），只在夜里改
    longterm_at: datetime | None = None
    learned: Doc | None = None  # 学到的：一条条的一份文档，休息和夜里都能改
    learned_at: datetime | None = None
    learned_recalled: tuple[tuple[int, str], ...] = ()  # 学到的哪几条被碰到的事唤醒过：（编号，最近一次的生活日 YYYY-MM-DD），按编号排
    speech_style: Doc | None = None  # 它自己的「怎么说话」（第 6 节）：一条条的，随时能改；没改过用默认那份
    speech_style_at: datetime | None = None
    diaries: tuple[Diary, ...] = ()  # 日记：一天一篇，按天排
    agreements: tuple[Agreement, ...] = ()  # 约定：还在的
    settled: tuple[tuple[str, str, str], ...] = ()  # 最近有结果的约定：（是什么，done / drop，结果）
    # 旧身体留在档案里的那一片（印象、梗、待说、心情、笔记本、愿望、两本账……，dfy/legacy.py）：新身体不写也不读，
    # 留给迁移和监视器看旧档案
    old: Old = Old()


def fold(events: Iterable[ev.Event]) -> State:
    s = State()
    for e in events:
        s = apply(s, e)
    return s


def _toggle(names: tuple[str, ...], name: str, on: bool) -> tuple[str, ...]:
    """按先后排的名字里加上 / 去掉一个（已经在的不重复加）。"""
    if on:
        return names if name in names else names + (name,)
    return tuple(n for n in names if n != name)


def apply(s: State, e: ev.Event) -> State:
    before = s
    # 每条都要改的几项合成一次：大部分事件（模型原始响应、工具结果、感觉……）到这里就完了
    changes: dict = {"last_event_at": e.ts}
    today = e.ts.astimezone(config.LIFE_TZ).date()
    if s.day != today:  # 按生活时区换了一天
        changes.update(day=today, spent_today=0.0, claude_day_spent=0.0)
        if s.claude_month != f"{today:%Y-%m}":
            changes.update(claude_month=f"{today:%Y-%m}", claude_month_spent=0.0)
    session = apply_session(s.session, e)
    if session is not s.session:
        changes["session"] = session
    pending = pended(s.pending, e)
    if pending is not s.pending:
        changes["pending"] = pending
    old = legacy.apply(s.old, e)
    if old is not s.old:
        changes["old"] = old
    s = _set(s, **changes)
    spent0 = s.spent_today
    p = e.payload
    match e.kind:
        case ev.BOOT:
            first = before.last_boot_at is None
            downtime = timedelta(seconds=p["downtime_seconds"]) \
                if p.get("downtime_seconds") is not None and not first else None
            blackout = None if first else Blackout(
                before.last_event_at, e.ts, before.shutdown_unsent is not None,
                before.shutdown_unsent or (), before.activity)
            s = _set(s, last_boot_at=e.ts, last_downtime=downtime, blackout=blackout, shutdown_unsent=None)
            if p.get("activity"):
                s = _start(s, e.ts, p["activity"], {}, None)
        case ev.SHUTDOWN:
            s = _set(s, shutdown_unsent=tuple(p.get("unsent", ())))
        case ev.STIMULUS if p.get("recalled"):  # 碰到相关的事想起了学到的几条（dfy/dejavu.py）：记下是哪天
            day = e.ts.astimezone(config.LIFE_TZ).date().isoformat()
            recalled = dict(s.learned_recalled) | {int(i): day for i in p["recalled"]}
            s = _set(s, learned_recalled=tuple(sorted(recalled.items())))
        case ev.SEEN:
            s = _set(s, seen_keys=s.seen_keys.with_key(seen_key(p["platform"], p)))
        case ev.PERSONA:
            s = _set(s, persona=_persona(s.persona, p, _md(e)))
        case ev.COLLECT if p["op"] == "add":
            name = p.get("sticker", "")
            s = _set(s, collection=s.collection + (
                Collected(str(e.seq), p["file"], p["description"], p.get("seen", ""), tuple(p.get("tags", ())),
                          p.get("url", ""), e.ts, p.get("source", config.NOTE_WEB), p.get("storage", "电脑"),
                          name, bool(p.get("shared", False)), e.ts if name else None),))
        case ev.COLLECT if p["op"] == "sticker":  # 起、改、取消表情包名字（name 为空是取消；改名保留使用记录）
            name = p["name"]
            s = _set(s, collection=tuple(
                replace(x, sticker=name, shared=x.shared or bool(p.get("shared", False)),
                        sticker_since=(x.sticker_since or e.ts if x.sticker else e.ts) if name else None,
                        sticker_used_at=(x.sticker_used_at if x.sticker else None) if name else None)
                if x.id == p["id"] else x
                for x in s.collection))
        case ev.COLLECT if p["op"] == "moved":  # 文件换了地方存（以前收在电脑里的搬到了身体这边）：记录不变
            s = _set(s, collection=tuple(replace(x, storage=p["storage"]) if x.id == p["id"] else x
                                         for x in s.collection))
        case ev.COLLECT:
            s = _set(s, collection=tuple(x for x in s.collection if x.id != p["id"]))
        case ev.LATER:
            entry = {"seq": e.seq, "tool": p["tool"], "args": p["args"], "about": p["about"]}
            if p.get("next_big"):
                entry["next_big"] = True
            s = _set(s, tonight=s.tonight + (entry,))
        case ev.MEMORY_TIDY:
            carried = tuple({k: v for k, v in x.items() if k != "next_big"} | {"ready": True}
                            for x in s.tonight if x.get("next_big"))
            s = _set(s, memory_tidied_at=e.ts, memory_tidied_seq=e.seq,
                     today=(), today_dropped=(), today_upto=0, today_at=None, night_checked=False, night_chats=0,
                     tonight=carried)
        case ev.NIGHT_CHECK:
            if "asked" in p:
                s = _set(s, night_chats=s.night_chats + 1)
            else:
                s = _set(s, night_checked=True)
        case ev.DIARY:
            # 一天一篇：同一个生活日再写一次就换掉那天那篇。旧身体记的没有 day，按事件时间算（它写完就睡）
            day = date.fromisoformat(p["day"]) if p.get("day") else e.ts.astimezone(config.LIFE_TZ).date()
            kept = tuple(x for x in s.diaries if x.day != day)
            s = _set(s, diaries=tuple(sorted(kept + (Diary(day, p["text"], e.ts, e.seq),), key=lambda x: x.day)))
        case ev.MEMORY if p["part"] == ev.LEARNED:
            s = _set(s, learned=doc_of(p, prev=s.learned, day=_md(e), iso_day=_iso(e)), learned_at=e.ts)
        case ev.MEMORY if p["part"] == ev.LONGTERM:
            s = _set(s, longterm=doc_of(p, prev=s.longterm, day=_md(e), iso_day=_iso(e)), longterm_at=e.ts)
        case ev.MEMORY:
            raise ValueError(f"记忆没有这一层：{p['part']}")
        case ev.SPEECH_STYLE:
            s = _set(s, speech_style=doc_of(p, prev=s.speech_style, day=_md(e), iso_day=_iso(e)), speech_style_at=e.ts)
        case ev.AGREEMENT if p["op"] == "add":
            s = _set(s, agreements=s.agreements + (
                Agreement(str(e.seq), p["text"], date.fromisoformat(p["due"]), e.ts),))
        case ev.AGREEMENT:
            done = next((x for x in s.agreements if x.id == p["id"]), None)
            if done is not None:
                s = _set(s, agreements=tuple(x for x in s.agreements if x.id != p["id"]),
                         settled=(s.settled + ((done.text, p["op"], p.get("result", "")),))[-config.RECENT_CHECKED:])
        case ev.GROUP_IN:
            s = _set(s, groups=_group(s.groups, p, e))
            if p.get("author_id") and not p.get("him") and p.get("kind", "message") == "message":
                s = _set(s, met=tuple(x for x in s.met if x[0] != p["author_id"]) + ((p["author_id"], p["author"]),))
        case ev.PERSON:
            was = next((x.doc for x in s.people if x.id == p["id"]), None)
            page = Person(p["id"], p["name"], doc_of(p, prev=was, day=_md(e)), e.seq)
            s = _set(s, people=tuple(x for x in s.people if x.id != page.id) + (page,))
        case ev.GROUP_READ:
            s = _set(s, groups=_group_read(s.groups, p, e.ts))
        case ev.GROUP_MUTE:
            s = _set(s, groups=_group_mute(s.groups, p))
        case ev.GROUP_HEAR if (p.get("voice") or {}).get("cost"):  # 「群·听」交给耳朵听（谷歌）：同私信的语音，算进今天的钱
            s = _set(s, spent_today=s.spent_today + p["voice"]["cost"])
        case ev.GROUP_OUT if not p.get("failed"):
            s = _set(s, groups=_group_talked(s.groups, p["channel"], e.ts),
                     collection=_sticker_used(s.collection, p, e.ts))
        case ev.SENSE if p.get("question") == "group" and p.get("channel"):
            s = _set(s, groups=_group_judged(s.groups, p["channel"], p["upto"], e.ts, bool(p.get("feeling"))))
        case ev.MESSAGE_IN:
            # 按他发出的时间算：停机时发的、连上后才补进来的，记录时间晚，发出时间早
            sent = datetime.fromisoformat(p["sent_at"]) if p.get("sent_at") else e.ts
            face = p.get("via") == "face"
            msg = Message(e.seq, sent, p["text"], tuple(p.get("images", ())), p.get("context", ""),
                          device=p.get("device", "") if face else "", app=p.get("app", ""),
                          seen=p.get("seen") if face else None, heard=bool(p.get("heard")) and face,
                          reply_seq=p.get("reply_seq", 0), board=p.get("board") if face else None,
                          around=p["around"] | {"at": p["arrived_at"]} if face and p.get("around") else None)
            # 他删掉了一条还没读的：从未读里拿掉，它只看到删了一条（第 6 节）
            kept = s.unread
            if removed := ev.retracted(p):
                kept = tuple(m for m in kept if m.seq not in removed)
            s = _set(
                s,
                unread=kept if face else kept + (msg,),
                unheard=s.unheard + (msg,) if face else s.unheard,
                last_user_msg_at=e.ts,
                dialogue=_push(s.dialogue, dialogue_line(e, sent_time=True)),
            )
            # 经聊天软件来的：回他走这个软件
            s = _set(s, chat_app=s.chat_app if face else p.get("app", config.CHAT_APP))
            heard = sum(v.get("cost", 0.0) for v in p.get("voices", ()))
            if heard:  # 他的语音交给耳朵听（谷歌，dfy/ear.py）：同样算进今天的钱
                s = _set(s, spent_today=s.spent_today + heard)
        case ev.REACTION_IN:
            msg = Message(e.seq, e.ts, p["text"], kind="reaction", app=p.get("app", ""))
            s = _set(s, unread=s.unread + (msg,))
        case ev.MEDIA_IN:
            msg = Message(e.seq, e.ts, p["text"], tuple(p.get("images", ())), kind="media", app=p.get("app", ""))
            s = _set(s, unread=s.unread + (msg,))
        case ev.DEVICE:
            name = p["name"]
            s = _set(s, devices=_toggle(s.devices, name, p["on"]))
            # 出不出得了声看连上时报的 speech（宽限内重连换了说法也再记一条），断开就不算了
            s = _set(s, speakers=_toggle(s.speakers, name, p["on"] and bool(p.get("speech"))))
            if not p["on"]:  # 断开了：他那头给的也就没了（连回来客户端再报）
                s = _set(s, gives=tuple(g for g in s.gives if g[0] != name), muted=_toggle(s.muted, name, False))
        case ev.PRESENCE:
            # 亮 / 熄都重新算那台的来路
            s = _set(s, present_at=_toggle(s.present_at, p["device"], p["on"]))
        case ev.MOVE:
            s = _set(s, at=p["to"])
        case ev.PEEK:
            s = _set(s, peeking=p["device"] if p["on"] else None)
            if p["on"] and p.get("speech"):  # 11-14 的档案只在这里记着出得了声；关摄像头不再把它去掉（现在看 device）
                s = _set(s, speakers=_toggle(s.speakers, p["device"], True))
        case ev.WATCH:
            s = _set(s, watching=p["device"] if p["on"] else None)
        case ev.WATCH_SOUND:
            if p.get("cost"):  # 摄像头那边的声音交给耳朵听（谷歌）：算进今天的钱
                s = _set(s, spent_today=s.spent_today + p["cost"])
        case ev.CALL:
            # see / hear 是她那头收着什么；11-19 改版以前记的是 what（screen / camera），那时画面声音都收
            on = p["on"]
            s = _set(s, call=p["device"] if on else None, call_see=on and p.get("see", "what" in p),
                     call_hear=on and p.get("hear", "what" in p),
                     call_pace=tuple(p["pace"]) if on and p.get("pace") else None)
        case ev.GIVE:
            s = _set(s, gives=tuple(g for g in s.gives if g[0] != p["device"])
                     + (((p["device"], p.get("image") or "", bool(p.get("sound")), bool(p.get("computer"))),)
                        if p.get("image") or p.get("sound") or p.get("computer") else ()),
                     muted=_toggle(s.muted, p["device"], p.get("voice") is False))
        case ev.RELAY:
            if p.get("cost"):  # 替客户端问判断、写字花的钱：算进今天的钱
                s = _set(s, spent_today=s.spent_today + p["cost"])
            claude = sum(c.get("cost") or 0.0 for c in p.get("calls", ()) if c.get("provider") == "anthropic")
            if claude:  # 写画面用 Claude Haiku 那几次（11-20）：也算进 Claude 的当月额度
                s = _claude_spent(s, claude)
        case ev.GAME:
            s = _set(s, game=_game(s.game, e))
        case ev.READ:
            # 听见当面说的（by face）不动手机未读；锁屏预览已看全文并回复（by preview）只消 seqs 里那几条；
            # 看手机、聊天中直接读把手机未读全清，并一并消掉 seqs 里的当面话
            seqs = set(p.get("seqs", ()))
            by = p.get("by")
            unread = (s.unread if by == "face"
                      else tuple(m for m in s.unread if m.seq not in seqs) if by == "preview"
                      else ())
            s = _set(s, unread=unread, last_read_at=e.ts,
                     unheard=tuple(m for m in s.unheard if m.seq not in seqs))
        case ev.LOOK:
            s = _set(s, dialogue=_push(s.dialogue, dialogue_line(e)))
        case ev.MESSAGE_OUT if not p.get("failed"):
            # 没发出去的不算说过：不进对话
            s = _set(s, last_out_at=e.ts, dialogue=_push(s.dialogue, dialogue_line(e)),
                     collection=_sticker_used(s.collection, p, e.ts))
        case ev.ACTION_START:
            until = datetime.fromisoformat(p["until"]) if p.get("until") else None
            s = _start(s, e.ts, p["action"], p.get("params", {}), until)
            if "wait" in p:
                s = _set(s, waiting_until=until)
        case ev.ACTION_END:
            s = _set(s, activity=None, activity_params={}, activity_since=None, activity_until=None,
                     waiting_until=None)
        case ev.MODEL_CALL:
            s = _set(s, spent_today=s.spent_today + p.get("cost", 0.0))
            if p.get("provider") == "anthropic":
                s = _claude_spent(s, p.get("cost", 0.0))
        case ev.MEDIA_TASK:
            if p["op"] == "start":
                s = _set(s, media_running=s.media_running + ((p["kind"], e.seq),))
            elif p["op"] in ("done", "broken"):
                s = _set(s, media_running=tuple(t for t in s.media_running if t[1] != p["id"]))
        case ev.HELPER:
            match p["op"]:
                case "start":
                    s = _set(s, helper_running=e.seq)
                case "step":
                    s = _set(s, spent_today=s.spent_today + p.get("cost", 0.0))
                    if p.get("provider") == "anthropic":
                        s = _claude_spent(s, p.get("cost", 0.0))
                case "done":
                    s = _set(s, helper_running=None, helper_reports=s.helper_reports + (
                        {k: p.get(k) for k in ("id", "ok", "task", "report")},))
                case "told":
                    s = _set(s, helper_reports=tuple(r for r in s.helper_reports if r["id"] != p["id"]))
        case ev.PLUGIN_IO if p.get("cost"):
            # 搜索 / 抓取按次花钱、外面的工具自己报的钱（和 token 无关，第 5 节）：也算进今天的钱
            s = _set(s, spent_today=s.spent_today + p["cost"])
        case ev.TOOL_WAIT:  # 这个工具那边在等她什么：记最近的一句，交回空的就清掉
            rest = tuple(w for w in s.tool_waits if w[0] != p["tool"])
            s = _set(s, tool_waits=rest + (((p["tool"], p["text"]),) if p["text"] else ()))
        case ev.DRAW if p.get("cost"):
            s = _set(s, spent_today=s.spent_today + p["cost"])  # 画画按 token 花钱（OpenAI），同样算进今天的钱
        case ev.COMPOSE if p.get("cost"):
            s = _set(s, spent_today=s.spent_today + p["cost"])  # 作曲按首花钱（谷歌），同样算进今天的钱
        case ev.ANIMATE if p.get("cost"):
            s = _set(s, spent_today=s.spent_today + p["cost"])  # 让图动起来按秒花钱（xAI），同样算进今天的钱
        case ev.LISTEN if p.get("cost"):
            s = _set(s, spent_today=s.spent_today + p["cost"])  # 替她听按 token 花钱（谷歌），同样算进今天的钱
        case ev.ACT if p["act"] == "tidy":
            s = _set(s, tidy=p.get("why") or "self", tidy_turns=0)
        case ev.ACT if p["act"] == "up":
            s = _set(s, tidy=None, tidy_turns=0)  # 回到醒着做事：整理到一半被叫起来的，也不再整理
        case ev.SICK if p.get("op") == "end":
            s = _set(s, sick=None)
        case ev.SICK:
            s = _set(s, sick={"since": e.ts.isoformat(), "what": p.get("what", "")})
        case ev.ACT if p["act"] == "voice":  # 11-19 以前她切说话形式用的 voice
            s = _set(s, speak_mode=p["mode"])
        case ev.ACT if p["act"] == "face":  # 「面对面」：说（语音 / 文字）、看、听、专注度，记的是改了的那几样
            s = _set(s, speak_mode=p.get("voice", s.speak_mode), see=p.get("see", s.see), hear=p.get("hear", s.hear),
                     focus=p.get("focus", s.focus))
        case ev.SESSION_START:
            # 新的一段从头算，上一段的脑容量不带过来；醒了就不再"睡到几点"
            s = _set(s, ctx_tokens=0, ctx_bytes=0, asleep_until=None, night=False, night_until=None, rest=None,
                     tidy=None, tidy_turns=0)
        case ev.SESSION_END:
            until = datetime.fromisoformat(p["asleep_until"]) if p.get("asleep_until") else None
            s = _set(s, asleep_until=until, waiting_until=None, night=False, night_until=None, rest=None,
                     tidy=None, tidy_turns=0)
        case ev.NIGHT if p["op"] == "start":
            s = _set(s, night=True, night_until=datetime.fromisoformat(p["asleep_until"]))
        case ev.NIGHT:
            s = _set(s, night=False, night_until=None)
        case ev.REST if p["op"] == "start":
            until = datetime.fromisoformat(p["asleep_until"]) if p.get("asleep_until") else None
            s = _set(s, rest=Rest(p["why"], p.get("minutes", 0), until))
        case ev.REST:
            s = _set(s, rest=None)
        case ev.TODAY:
            s = _today(s, e)
        case ev.RESTORE:
            # 误删的放回今日已经发生（原样、按编号排回去），夜里不再当成白天删掉的给它看
            back = set(p["ids"])
            s = _set(s, today=tuple(sorted(s.today + tuple(x for x, _ in s.today_dropped if x.id in back),
                                           key=lambda x: x.id)),
                     today_dropped=tuple(d for d in s.today_dropped if d[0].id not in back))
        case ev.FORGET if p.get("images_before"):
            s = _set(s, ctx_bytes=0)  # 刚分批卸过旧图，等下一轮 turn 重量；避免本轮报错重试时二次误卸
        case ev.ERROR if p.get("image_bytes") is not None:
            s = _set(s, ctx_bytes=p["image_bytes"])  # 这一包模型没收下：算带着的图已经到头（dfy/core/life.py 的 _think）
        case ev.TURN:
            if p.get("prompt_tokens") is not None and p.get("tool_choice") != "none":
                s = _set(s, ctx_tokens=p["prompt_tokens"])
            if p.get("image_bytes") is not None:
                s = _set(s, ctx_bytes=p["image_bytes"])
            if s.rest is not None:
                s = _set(s, rest=replace(s.rest, calls=s.rest.calls + 1))
            if s.tidy is not None:
                s = _set(s, tidy_turns=s.tidy_turns + 1)
    f = feelmod.step(s.feel, e, s.spent_today - spent0)
    if f is not s.feel:
        s = _set(s, feel=f)
    return s




LOOK_WHO = "我看他发的图"  # 对话里看图那一行的说话人：是它看到的，不是说出口的


def look_line(e: ev.Event) -> Line:
    """看图记成对话里单独的一行（第 6 节）：反射回复、翻档案读的都是这一行。"""
    p = e.payload
    return Line(e.ts, LOOK_WHO, p["seen"] if p.get("seen") else f"（{p['fact']}）", seq=e.seq)


DRAFT_WHO = "（我记的草稿）"  # 旧身体的草稿在回忆里那一行的说话人
PICTURE_WHO = "（我发的附件，不是打的字）"  # 我发出去的图、动图在对话里那一行的说话人
DIALOGUE_KINDS = (ev.MESSAGE_IN, ev.MESSAGE_OUT, ev.LOOK)  # 对话里的句子来自这几种事件（按类型查事件表用）
DIALOGUE_EXTRA_KINDS = DIALOGUE_KINDS + (ev.REACTION_IN, ev.MEDIA_IN, ev.DRAFT, ev.UNSENT, ev.POKED)  # extras 多收的


def app_tag(app: str | None) -> str:
    """他的消息旁边标是哪个聊天软件来的（dfy/phone.py）：默认的 Discord 不标，别的写成"（QQ）"。"""
    return "" if not app or app == config.CHAT_APP else f"（{config.CHAT_APP_NAMES[app]}）"


def quoted(context: str) -> str:
    """一条消息带的上下文（引用、转发）接在后面的样子：（引用原文）。没有为空。引用的是档案里哪条记在 reply_seq，
    只在程序里用，不写给她（11-27 起不出编号，引的原文本来就带着）。"""
    return f"（{context}）" if context else ""


def dialogue_line(e: ev.Event, *, sent_time: bool = False, extras: bool = False) -> Line | None:
    """一条事件在和他的对话里是哪一句：他说的、我说出口的（没发出去的不算）、我看他发的图；别的事件是 None。
    sent_time：他的消息按他发出的时间（停机时发的、连上才补进来的，到达晚、发出早），对话窗口这样算；默认按到达时间。
    extras：再收引用的旧消息（接在他那句后面）、他的回应、链接预览、我撤回了哪句和旧身体的草稿（翻档案回忆用）。"""
    p = e.payload
    match e.kind:
        case ev.MESSAGE_IN:
            at = datetime.fromisoformat(p["sent_at"]) if sent_time and p.get("sent_at") else e.ts
            context = quoted(p.get("context", "")) if extras else ""
            via = "face" if p.get("via") == "face" else p.get("app") or config.CHAT_APP
            return Line(at, "他", app_tag(p.get("app")) + p["text"] + context, via, seq=e.seq)
        case ev.MESSAGE_OUT if not p.get("failed"):
            # 发的图单独一个说话人：记成"我"它会以为那句括号是自己打的字，学着在正文里写旁白
            return Line(e.ts, PICTURE_WHO if p.get("image") else "我", p["text"], p.get("via") or config.CHAT_APP,
                        seq=e.seq)
        case ev.LOOK:
            return look_line(e)
        case ev.REACTION_IN if extras:
            return Line(e.ts, "回应", p["text"])
        case ev.MEDIA_IN if extras:
            return Line(e.ts, "预览", p["text"])
        case ev.DRAFT if extras:
            return Line(e.ts, DRAFT_WHO, p["text"])
        case ev.UNSENT if extras and not p.get("channel"):
            return Line(e.ts, "我", f"（撤回了「{p['text']}」）")
        case ev.POKED if extras and not p.get("channel"):
            return Line(e.ts, "我", f"（在 QQ 上戳了戳{p['target']}）")
    return None


def dialogue_lines(events: Iterable[ev.Event], *, sent_time: bool = False,
                   extras: bool = False) -> Iterator[tuple[int, Line]]:
    """事件里和他的对话，按事件顺序：（事件 seq，这一句）。口径见 dialogue_line。"""
    for e in events:
        line = dialogue_line(e, sent_time=sent_time, extras=extras)
        if line is not None:
            yield e.seq, line


def seen_key(platform: str, item: dict) -> str:
    """一条见闻的身份：有链接用链接，没有就用平台 + 标题。"""
    return item.get("url") or f"{platform}|{item.get('title', '')}"


def browsed_note(p: dict) -> str:
    unit = p.get("unit", "条")  # 逛网页按"页"数
    if not p["total"]:
        return f"刚看的{p['platform']}什么都没有"
    if not p["new"]:
        return f"刚看的{p['platform']}没有新东西（{p['total']} {unit}都看过了）"
    return f"刚看的{p['platform']}有 {p['new']} {unit}新的（一共 {p['total']} {unit}）"


def _today(s: State, e: ev.Event) -> State:
    """记一次今日已经发生。10-31 起一条条记：drop 点名删掉哪几条（带理由）、add 加在后面（id 由工具定好写进事件）；
    没点名的原样留着——删是一个写了理由的决定，不是整段重写时漏写。
    旧档案（10-31 以前）每次整段替换（text）：折叠成一条，换掉之前的全部。"""
    p = e.payload
    if "text" in p:
        return _set(s, today=(TodayItem(1, p["text"], e.ts),), today_upto=p["upto"], today_at=e.ts)
    gone = {d["id"]: d["why"] for d in p.get("drop", ())}
    dropped = tuple((x, gone[x.id]) for x in s.today if x.id in gone)
    added = tuple(TodayItem(a["id"], a["text"], e.ts) for a in p.get("add", ()))
    return _set(s, today=tuple(x for x in s.today if x.id not in gone) + added,
                today_dropped=s.today_dropped + dropped, today_upto=p["upto"], today_at=e.ts)


def _md(e: ev.Event) -> str:
    """这条事件是哪天的（生活时区，MM-DD）：记忆的条目按它标哪天记的、哪天改的。"""
    return f"{e.ts.astimezone(config.LIFE_TZ):%m-%d}"


def _iso(e: ev.Event) -> str:
    """同 _md，带年份。"""
    return e.ts.astimezone(config.LIFE_TZ).date().isoformat()


def _persona(old: Persona | None, p: dict, day: str = "") -> Persona:
    """人格的一版：它一条条改的（revise_self，带 part 和 items）只换那一部分，另一部分原样接着用（编号不变）；
    冷启动、旧档案、他改的只有两部分的全文，按行切。"""
    if "items" in p and old is not None:
        return replace(old, version=p["version"], **{p["part"]: doc_of(p, prev=getattr(old, p["part"]), day=day)})
    return Persona(p["version"], doc_of(p, "autobiography"), doc_of(p, "relationship"))


def _start(s: State, ts: datetime, action: str, params: dict, until: datetime | None) -> State:
    return _set(s, activity=action, activity_params=params, activity_since=ts, activity_until=until)


def _sticker_used(collection: tuple[Collected, ...], p: dict, at: datetime) -> tuple[Collected, ...]:
    """发出去了一条收藏夹里的表情包：记下最近使用时刻（供开新会话前按最久没用淘汰）。"""
    img = p.get("image")
    if not isinstance(img, dict) or not img.get("id") or not str(p.get("text") or "").startswith(config.STICKER_SENT_PREFIX):
        return collection
    target = str(img["id"])
    if not any(x.id == target and x.sticker for x in collection):
        return collection
    return tuple(replace(x, sticker_used_at=at)
                 if x.id == target and x.sticker else x for x in collection)


def _group(groups: tuple[Group, ...], p: dict, e: ev.Event) -> tuple[Group, ...]:
    """一条群消息记下了：名字跟着最新的，新消息算一条没看的、一条还没判的；改了、删了的是旧消息，不动编号和条数。"""
    g = next((g for g in groups if g.channel == p["channel"]), None) or Group(p["channel"], "")
    g = replace(g, name=p.get("channel_name") or g.name, me=p.get("me") or g.me, last_seq=e.seq)
    pid = p.get("platform_id", "")
    if p.get("kind", "message") == "message":
        newer = pid.isdigit() and (not g.last_id or int(pid) > int(g.last_id))
        to_me = bool(p.get("at_me") or p.get("reply_to_me") or p.get("called"))
        sent = datetime.fromisoformat(p["sent_at"]) if p.get("sent_at") else e.ts  # 补收的按发出的时间算新旧
        items = g.unread + ((e.seq, sent, to_me),)
        # 补收可能比实时消息晚到，过期的普通消息不能挤掉仍在窗口内的。
        ordinary = [seq for seq, at, aimed in items if not aimed and e.ts - at <= config.GROUP_FRESH]
        kept = set(ordinary[-config.GROUP_UNREAD_MAX:])
        g = replace(g, last_id=pid if newer else g.last_id, unread=tuple(x for x in items if x[2] or x[0] in kept),
                    pending_since=g.pending_since or e.ts)
    return _put_group(groups, g)


def unread(g: Group, now: datetime) -> tuple[int, int]:
    """一个群这会儿还算几条没看、其中几条冲着她：GROUP_FRESH 以内的（最多 GROUP_UNREAD_MAX 条），冲着她的不过期。"""
    live = [x for x in g.unread if x[2] or now - x[1] <= config.GROUP_FRESH]
    return len(live), sum(x[2] for x in live)


def _group_mute(groups: tuple[Group, ...], p: dict) -> tuple[Group, ...]:
    g = next((g for g in groups if g.channel == p["channel"]), None)
    return groups if g is None else _put_group(groups, replace(g, muted=bool(p["on"])))


def _group_read(groups: tuple[Group, ...], p: dict, at: datetime) -> tuple[Group, ...]:
    """它看了一个群：看到的不再算没看的；看过的也就不用再判了。"""
    g = next((g for g in groups if g.channel == p["channel"]), None)
    if g is None:
        return groups
    upto = max(g.seen_upto, p["upto"])
    # 正在聊时身体直接读给它的（by chatting）不把"正在聊"往后续，只有它自己说话、看群才续（11-27）
    talk = g.talk_at if p.get("by") == "chatting" else at
    g = replace(g, seen_upto=upto, unread=tuple(x for x in g.unread if x[0] > upto), talk_at=talk)
    return _put_group(groups, _judged(g, upto, g.judged_at))


def _group_talked(groups: tuple[Group, ...], channel: str, at: datetime) -> tuple[Group, ...]:
    g = next((g for g in groups if g.channel == channel), None)
    return groups if g is None else _put_group(groups, replace(g, talk_at=at))


def chatting(g: Group, at: datetime) -> bool:
    """她正在这个群里聊（talk_at 起 CHATTING_WITHIN 以内）：新消息走短防抖交给 JEV 判（organs/crowd.py）。"""
    return g.talk_at is not None and at - g.talk_at <= config.CHATTING_WITHIN


def _group_judged(groups: tuple[Group, ...], channel: str, upto: int, at: datetime, felt: bool) -> tuple[Group, ...]:
    """判过一次：判到哪条。正在这个群里聊时判出有人在跟她说话（JEV 或 @、回她、戳），"正在聊"续上。
    消息在两分钟窗口内到达、经短防抖在窗口刚过几秒时判出，同样续上（避免跨边界断开；睡醒隔很久的不续）。"""
    g = next((g for g in groups if g.channel == channel), None)
    if g is None:
        return groups
    in_chat = chatting(g, at) or (
        g.pending_since is not None and chatting(g, g.pending_since)
        and at - g.pending_since < config.GROUP_JUDGE_SETTLE
    )
    if felt and in_chat:
        g = replace(g, talk_at=at)
    return _put_group(groups, _judged(g, upto, at))


def _judged(g: Group, upto: int, at: datetime | None) -> Group:
    upto = max(g.judged_upto, upto)
    return replace(g, judged_upto=upto, judged_at=at, pending_since=None if upto >= g.last_seq else g.pending_since)


def _put_group(groups: tuple[Group, ...], g: Group) -> tuple[Group, ...]:
    """换掉同一个群的那项，位置不变；新群排在最后。"""
    rest = tuple(x for x in groups if x.channel != g.channel)
    i = next((i for i, x in enumerate(groups) if x.channel == g.channel), len(rest))
    return rest[:i] + (g,) + rest[i:]


def _game(g: Game | None, e: ev.Event) -> Game | None:
    """牌桌上的一局：开局换成新的一局；落子、结束只认当前这一局的（id 对不上的不动）。"""
    p = e.payload
    if p["op"] == "start":
        return Game(e.seq, p["game"], p["her"], p["by"], e.ts)
    if g is None or g.id != p.get("id"):
        return g
    if p["op"] == "move":
        return replace(g, moves=g.moves + (p["at"],), moved_at=e.ts, over=p.get("over", ""), winner=p.get("winner"))
    # end：认输的是 by 那一方，赢的是另一边；弃掉的没有输赢
    him = "white" if g.her == "black" else "black"
    winner = (him if p["by"] == "her" else g.her) if p["why"] == "resign" else None
    return replace(g, over=p["why"], winner=winner)


def _push(lines: tuple[Line, ...], line: Line) -> tuple[Line, ...]:
    return (lines + (line,))[-config.RECENT_DIALOGUE_TURNS:]


def settling(s: State) -> bool:
    """这会儿能把眼前的落定（今日已经发生、学到的、认识的人）：整理时（tidy；旧档案里的歇下来、夜里整理也算）。"""
    return s.night or s.rest is not None or s.tidy is not None


_FIELDS = frozenset(State.__dataclass_fields__)


def _claude_spent(s: State, cost: float) -> State:
    return _set(s, claude_month_spent=s.claude_month_spent + cost, claude_day_spent=s.claude_day_spent + cost)


def _set(s: State, **changes) -> State:
    """dataclasses.replace 的快路：State 八十来个字段，replace 每次都要整个过一遍 __init__（一次几十微秒，
    每条事件都要来几次）。这里直接抄一份 __dict__ 再改这几项，结果一样。"""
    if not changes.keys() <= _FIELDS:
        raise TypeError(f"State 没有这些字段：{set(changes) - _FIELDS}")
    new = object.__new__(State)
    new.__dict__.update(s.__dict__)
    new.__dict__.update(changes)
    return new
