"""只读跟进档案，为生命体征和历史时间轴提供同一份增量状态。"""

import json
import os
import pickle
import re
import shutil
import sqlite3
import threading
from collections import Counter, deque
from datetime import date, datetime, timedelta
from pathlib import Path

from . import alive, body, config, events as ev
from .balance import Balances
from .core import feel as feelmod
from .core import heart
from .core.labels import BURST_ACTION, scene_of
from .devices import face_to_face
from .events import EventLog
from .kernel.stimuli import Level
from .monitor_days import Days, _CHAT_LABEL, _LABELS, _label, _local, _midnight, _names, _when as _t
from .state import State, apply, unread as group_unread
from .tools.external import tools_from

_CTX_POINTS = 240  # 上下文走势最多画几个点：一段会话几百轮，多了按段取最大的那轮
_TRAIL = timedelta(hours=1)  # 指针轨道上显示最近一小时的变化
_BIG_SLEEP = timedelta(minutes=config.FEEL_BIG_SLEEP_MINUTES)


# 不跟着折好的结果存的：路径、连接、锁、余额（kept / resume）
_OWN = frozenset({"_db_path", "_balances", "_alive_path", "_data_dir", "_qq_status_path", "_log", "_lock"})


def _due(base: datetime | None, due: datetime | None, now: datetime) -> dict:
    """"下一次"那几项：几点、还有多久、从 base 到 due 走了多少（页面画成进度条）、过了 MONITOR_LATE 还没动静没有。"""
    late = due is not None and now - due > config.MONITOR_LATE
    progress = min(max((now - base) / (due - base), 0), 1) if base and due and due > base else None
    return {"next": _t(due, now), "next_in": body.duration(due - now) if due and due > now else None,
            "progress": round(progress, 3) if progress is not None else None,
            "late": late, "late_by": body.duration(now - due) if late else None}


def _elapsed(since: datetime, now: datetime) -> str:
    """与时间轴对表，陪伴时长显示已过的整分钟。"""
    hours, minutes = divmod(max(0, (now - since) // timedelta(minutes=1)), 60)
    if hours:
        return f"{hours}小时{minutes}分钟" if minutes else f"{hours}小时"
    return f"{minutes}分钟" if minutes else "不到一分钟"


def studio_site() -> str | None:
    """作品展示页在他设备上的地址（.env 的 DFY_STUDIO_SITE_URL，compose 交给监视器）：页面上放个入口。只认 http(s)。"""
    url = os.environ.get("DFY_STUDIO_SITE_URL", "").strip()
    return url if re.match(r"https?://", url) else None


class Vitals:
    """把事件表增量折叠成状态，另记几样状态里没有的：上一跳、故障、插件连没连上。"""

    def __init__(self, db_path: Path, alive_path: Path = config.ALIVE_PATH, data_dir: Path = config.DATA_DIR,
                 balances: Balances | None = None, qq_status_path: Path | None = None):
        self._db_path = db_path
        self._balances = balances  # 各家的余额；没给（测试、本机预览）页面就不列
        self._alive_path = alive_path
        self._data_dir = data_dir
        self._qq_status_path = qq_status_path if qq_status_path is not None else data_dir / config.QQ_STATUS_PATH.name
        self._log: EventLog | None = None
        self._lock = threading.Lock()
        self.state = State()
        self._seq = 0
        self._last_tick: ev.Event | None = None
        self._boot: ev.Event | None = None
        self._errors: deque[ev.Event] = deque(maxlen=config.MONITOR_ERRORS)
        self._plugins: ev.Event | None = None  # 最近一次问插件有哪些能力
        self._said: tuple[int, dict[str, str]] = (-1, dict(_LABELS))  # 按哪次问插件（seq）算的活动说法
        self._switches: tuple[date | None, int, datetime | None] = (None, 0, None)  # 今天判断层退到替身几次
        self._send_failed: dict[str, datetime] = {}  # 每个渠道各自恢复，只记时间
        self._doing: str | None = None  # 新身体：手上这件事的说法（action_start 的 label）
        # 会话健康（新身体）
        self._session: ev.Event | None = None  # 最近一次 session_start
        self._turns = 0  # 这一段会话调了几轮
        self._last_turn: ev.Event | None = None
        self._last_prompt: ev.Event | None = None  # 最近一次带着 prompt_tokens 的一轮：上下文占窗口多少
        self._ctx_trend: list[tuple[datetime, int]] = []  # 这一段会话里每一轮的 prompt_tokens
        self._margins: deque[tuple[datetime, float]] = deque()
        self._awake_call: ev.Event | None = None  # 最近一次会话那一轮的模型调用（缓存命中多少）
        self._ended: ev.Event | None = None  # 最近一次 session_end：上一段怎么结束的
        self._stir: datetime | None = None  # 会话里最近一次有事（刺激、一轮、工具结果）：心跳从这儿算
        self._image_trims = 0  # 这一段会话自动卸过几次旧图
        self._content_risks = 0  # 这一段会话撞审遮蔽过几次
        # 清醒期（awake）的旧档案：今天连轴转被强制歇了几次、走神上限推了几次（各带最近一次）；现在的到头在时间轴的计数里
        self._rests: tuple[date | None, int, datetime | None] = (None, 0, None)
        self._drifts: tuple[date | None, int, datetime | None] = (None, 0, None)
        # 大睡：上次那觉睡了多久（大睡那次整理做完时算），之后哪一觉睡够了却没整理完（危机叫醒、整理被收尾）
        self._big_slept: timedelta | None = None
        self._big_missed: datetime | None = None
        self._big_tidy: datetime | None = None  # 大睡那次整理是几点开始的（睡了多久算到这儿）
        self._released: datetime | None = None  # 他最近一次放开她（sick op=end 的 at）
        self.days = Days()

    def sync(self) -> bool:
        """折进新事件。档案还不存在（身体还没跑过）返回 False。
        数据目录只读挂载（:ro）时，身体正常停机后会删掉 -wal/-shm，普通 mode=ro 打不开 WAL 库；
        这时没有人在写，改用 immutable=1 临时读一遍并立刻关掉，等身体重新拉起再切回 mode=ro 增量读。"""
        if not self._db_path.exists():
            return False
        try:
            if self._log is None:
                self._log = EventLog(self._db_path, readonly=True)
            for e in self._log.since(self._seq):
                self._fold(e)
            return True
        except sqlite3.OperationalError:
            if self._log is not None:
                self._log.close()
                self._log = None
            if Path(f"{self._db_path}-wal").exists():
                raise
            tmp = EventLog(self._db_path, readonly=True, immutable=True)
            try:
                for e in tmp.since(self._seq):
                    self._fold(e)
            finally:
                tmp.close()
            return True

    @property
    def seq(self) -> int:
        """折到第几条。"""
        return self._seq

    def follow(self) -> None:
        """跟到最新（dfy/monitor_keep.py 在后台调）。"""
        with self._lock:
            self.sync()

    def progress(self) -> int:
        """从头折到百分之几。另开一个连接看总数：折的那边正占着锁。"""
        last = self._peek(lambda events: events.last())
        return min(self._seq * 100 // last.seq, 99) if last else 0

    def kept(self) -> tuple[bytes, tuple[int, str, str]]:
        """折好的结果，和折到的那一条（接上时核对是不是同一份档案）。"""
        with self._lock:
            return pickle.dumps({k: v for k, v in vars(self).items() if k not in _OWN}), self._mark(self._seq)

    def resume(self, fold: bytes, last: tuple[int, str, str]) -> None:
        """接上存着的结果。档案里那一条对不上（换过库、恢复过备份）抛 ValueError。"""
        with self._lock:
            if not self._db_path.exists() or self._mark(last[0]) != last:
                raise ValueError("和现在的档案对不上")
            vars(self).update(pickle.loads(fold))

    def _mark(self, seq: int) -> tuple[int, str, str] | None:
        e = self._peek(lambda events: events.get(seq))
        return (e.seq, e.ts.isoformat(), e.kind) if e else None

    def _peek(self, look):
        """另开一个连接看一眼就关。身体停着时没有 -wal，照 sync 那样用 immutable。"""
        events = EventLog(self._db_path, readonly=True, immutable=not Path(f"{self._db_path}-wal").exists())
        try:
            return look(events)
        finally:
            events.close()

    def close(self) -> None:
        with self._lock:
            if self._log is not None:
                self._log.close()
                self._log = None

    def _fold(self, e: ev.Event) -> None:
        before = self.state
        self.state = apply(self.state, e)
        self._seq = e.seq
        self._big(before, e)
        match e.kind:
            case ev.TICK:
                self._last_tick = e
            case ev.BOOT:
                self._boot, self._doing = e, None
            case ev.ERROR:
                self._errors.append(e)
            case ev.PLUGIN_IO if e.payload.get("op") == "list":
                self._plugins = e
            case ev.PERCEIVER_SWITCH:
                self._switches = _count(self._switches, e.ts)
            case ev.MESSAGE_OUT if e.payload.get("via") != "face":  # 正文没说出去（不在客户端上、他不在跟前）不算聊天软件的故障
                app = e.payload.get("via") or e.payload.get("app") or config.CHAT_APP
                if e.payload.get("failed"):
                    self._send_failed[app] = e.ts
                else:
                    self._send_failed.pop(app, None)
            case ev.ACTION_START:
                self._doing = e.payload.get("label")
                if e.payload.get("action") == BURST_ACTION and not self._core():
                    self._rests = _count(self._rests, e.ts)  # 清醒期的旧档案：rest 这项活动就是连轴转被迫歇
            case ev.ACTION_END:
                self._doing = None
            case ev.SESSION_START:
                self._session, self._turns, self._stir = e, 0, e.ts
                self._ctx_trend = []
                self._image_trims, self._content_risks = 0, 0
            case ev.SESSION_END:
                self._ended = e
            case ev.FORGET:
                if e.payload.get("why") == "content_risk":
                    self._content_risks += 1
                elif e.payload.get("why") == "images" or e.payload.get("images_before"):
                    self._image_trims += 1
            case ev.MODEL_CALL if e.payload.get("role") == "awake":
                self._awake_call = e
            case ev.TURN:
                self._last_turn, self._turns, self._stir = e, self._turns + 1, e.ts
                if e.payload.get("prompt_tokens") is not None and e.payload.get("tool_choice") != "none":
                    self._last_prompt = e
                    self._ctx_trend.append((e.ts, int(e.payload["prompt_tokens"])))
            case ev.STIMULUS | ev.TOOL_RESULT:
                self._stir = e.ts
                if e.payload.get("drift"):
                    self._drifts = _count(self._drifts, e.ts)
        carry = self.state.activity if e.kind == ev.BOOT and self._core() else None
        self.days.fold(e, carry, facing=face_to_face(self.state))
        f, bf = self.state.feel, before.feel
        # 余量只随上下文变化，不在两轮之间插值。多留一小时前最后一个值，跨日和开新一段都接着画。
        if f.on and (not bf.on or before.ctx_tokens != self.state.ctx_tokens or before.ctx_bytes != self.state.ctx_bytes):
            cutoff = e.ts - _TRAIL
            while len(self._margins) > 1 and self._margins[1][0] <= cutoff:
                self._margins.popleft()
            self._margins.append((e.ts, round(feelmod.margin(self.state.ctx_tokens, self.state.ctx_bytes), 1)))
        if bf.on and bf.at and _local(bf.at).date() < _local(e.ts).date():
            d = _local(bf.at).date() + timedelta(days=1)
            while d <= _local(e.ts).date():  # 中间跨过的每个零点
                self.days.midnight(_midnight(d), feelmod.advance(bf, _midnight(d)))
                d += timedelta(days=1)
        self.days.feel(e, f)
        spent = self.state.spent_today - (before.spent_today if before.day == self.state.day else 0.0)
        if f.on and bf.on and feelmod.drains_energy(f.rates, e, spent) and f.mode != feelmod.SLEEP:
            self.days.drain(e, max(feelmod.advance(bf, e.ts).energy - f.energy, 0.0))  # 夹在 0 到 100 之间，同 feel.step

    def _big(self, before: State, e: ev.Event) -> None:
        """大睡那次整理做完（memory_tidy）记下那觉睡了多久；睡够了大睡的时长、整理却没做完的，记下是哪一觉。"""
        p, f = e.payload, before.feel
        if e.kind == ev.ACT and p.get("act") == "tidy" and p.get("why") == "big":
            self._big_tidy = e.ts
        elif e.kind == ev.MEMORY_TIDY and f.on:
            woke = self._big_tidy or e.ts
            self._big_slept = woke - f.mode_since if f.mode == feelmod.SLEEP and f.mode_since else None
            self._big_missed, self._big_tidy = None, None
        elif e.kind == ev.SICK and p.get("op") == "end":
            self._released = datetime.fromisoformat(p["at"]) if p.get("at") else e.ts
        elif e.kind == ev.SESSION_END and p.get("tidy") == "big" and p.get("cut"):
            self._big_missed = e.ts  # 整理到上限、身体替她收的尾
        elif e.kind == ev.ACT and p.get("act") == "up" and p.get("why") == "crisis" and f.on and (
                before.tidy == "big" or (f.mode == feelmod.SLEEP and f.mode_since and e.ts - f.mode_since >= _BIG_SLEEP)):
            self._big_missed = e.ts  # 睡够了被危机叫醒，或者大睡那次整理到一半被叫起来

    def report(self, now: datetime) -> dict:
        with self._lock:
            if self.sync():
                return self._report(now) | {"balance": self._balance(now)}
        return self.unread(now)

    def unread(self, now: datetime) -> dict:
        """不读档案也知道的那几样：还没有档案，或者正在从头折（dfy/monitor_keep.py）。"""
        return {"now": _t(now, now), "refresh": config.MONITOR_REFRESH_SECONDS, "archive": False,
                "alive": self._alive(now), "qq": self._qq(now), "machine": self._machine(), "balance": self._balance(now),
                "studio_site": studio_site()}

    def _balance(self, now: datetime) -> dict | None:
        if self._balances is None:
            return None
        at, rows = self._balances.view(now)
        return {"checked": _t(at, now), "rows": rows}

    def history(self, to: date, n: int, now: datetime) -> dict:
        """to 往前 n 天（含 to，最多 MONITOR_DAYS 天，不早于档案里第一天、不晚于今天）的时间轴，从早到晚。"""
        with self._lock:
            first = self.days.first if self.sync() else None
            if first is None:  # 还没有档案，或者建了表、一条事件还没写
                return {"first": None, "days": []}
            names = self._labels()
            end = min(to, _local(now).date())
            d = max(first, end - timedelta(days=min(max(n, 1), config.MONITOR_DAYS) - 1))
            out = []
            while d <= end:
                out.append(self.days.view(d, names, now))
                d += timedelta(days=1)
            return {"first": first.isoformat(), "days": out}

    @property
    def _listing(self) -> dict:
        return self._plugins.payload.get("result", {}) if self._plugins else {}

    def _labels(self) -> dict[str, str]:
        """活动的说法，插件清单换了才重算。"""
        seq = self._plugins.seq if self._plugins else -1
        if self._said[0] != seq:
            self._said = (seq, _names(self._listing))
        return self._said[1]

    @property
    def _awake(self) -> bool:
        """最近一次启动的是新身体（清醒期 awake，或 core；不是 v2 心跳）。"""
        return self._boot is not None and self._boot.payload.get("body") in ("awake", config.CORE_BODY)

    def _report(self, now: datetime) -> dict:
        s = self.state
        names = self._labels()
        today = _local(now).date()
        awake, core = self._awake, self._core()
        f = feelmod.advance(s.feel, now) if core else None
        today_view = self.days.view(today, names, now, f)
        failed_app = max(self._send_failed, key=self._send_failed.get, default=None)
        return {
            "now": _t(now, now),
            "refresh": config.MONITOR_REFRESH_SECONDS,
            "strip_days": config.MONITOR_DAYS,
            "archive": True,
            "studio_site": studio_site(),
            "born": s.persona is not None,
            "alive": self._alive(now),
            "qq": self._qq(now),
            "boot": self._boot_info(now),
            "activity": self._activity(s, names, now),
            "tick": None if awake else self._tick(s, now),
            "session": (self._core_health(s, now) if core else self._session_health(s, now)) if awake else None,
            "feel": self._feel(f, s, now) if core else None,
            "context": self._context(now),
            "waiting": self._waiting(s, now),
            # 今天花的钱（换了天还没有新事件时，状态里还是昨天的数）；另说推着精力掉了多少
            "spend": {"today": round(s.spent_today if s.day == today else 0.0, 4),
                      "energy": round(self.days.energy(today), 1) if core else None},
            # 上次大睡（那次整理做完才算）；旧档案：上次整理记忆、睡前审
            "night": ({"big": _t(s.feel.big_sleep_at, now) if self._big_slept is not None else None,
                       "slept": body.duration(self._big_slept) if self._big_slept else None,
                       "awake_for": body.duration(now - s.feel.big_sleep_at) if s.feel.big_sleep_at else None,
                       "missed": _t(self._big_missed, now)} if core else
                      {"tidied": _t(s.memory_tidied_at, now), "reviewed": None if awake else _t(s.old.night_reviewed_at, now)}),
            "computer": {"checked": _t(self._plugins.ts, now) if self._plugins else None,
                         "plugins": {name: entry.get("ok", False) for name, entry in self._listing.items()},
                         "blocks": self._studio_blocks()},
            # 形象（第 17 节）：能去的设备、他在哪几台前、它在哪台，以及面对面专注度与音画通道；从没有过设备为 None
            "pet": self._pet(s),
            "faults": {
                "perceiver_switches_today": _today(self._switches, today),
                "send_failed": _t(self._send_failed[failed_app], now) if failed_app else None,
                "send_failed_app": failed_app,
                "send_failures": {app: _t(ts, now) for app, ts in self._send_failed.items()},
                "errors": [{"at": _t(e.ts, now), "where": e.payload.get("where", ""), "fact": e.payload.get("fact", "")}
                           for e in reversed(self._errors)],
            },
            "today": today_view,
            "machine": self._machine(),
        }

    def _alive(self, now: datetime) -> dict:
        try:
            last = alive.last_beat(self._alive_path)
        except (OSError, ValueError):
            return {"ok": False, "last": None, "ago": None}
        return {"ok": now - last <= config.ALIVE_STALE, "last": _t(last, now), "ago": body.duration(now - last)}

    def _qq(self, now: datetime) -> dict | None:
        """读取 QQIM 写出的状态快照（data/qq-status.json）：没接 QQ 时文件不存在，返回 None。"""
        if not self._qq_status_path.exists():
            return None
        try:
            raw = json.loads(self._qq_status_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("不是对象")
            updated = datetime.fromisoformat(raw["updated"])
            online_at = raw.get("online_at", raw["updated"])  # 旧快照只记一个时间
            online_at = datetime.fromisoformat(online_at) if online_at is not None else None
            if updated.utcoffset() is None or (online_at is not None and online_at.utcoffset() is None):
                raise ValueError("状态快照的时间缺少时区")
        except (OSError, ValueError, KeyError, TypeError):
            return {"ok": False, "connected": False, "online": None, "stale": True,
                    "updated": None, "ago": None, "backend": "", "error": "状态文件读不出来"}
        age = max(now - updated, timedelta(0))
        stale = age > config.QQ_STATUS_STALE
        connected = bool(raw.get("connected"))
        login_stale = online_at is None or now - online_at > config.QQ_STATUS_STALE
        online = raw.get("online")
        online = online if isinstance(online, bool) and not (connected and login_stale) else None
        backend = " ".join(x for x in (str(raw.get("app_name") or "").strip(),
                                       str(raw.get("app_version") or "").strip()) if x)
        return {
            "ok": connected and not stale and not login_stale and online is not False,
            "connected": connected,
            "online": online,
            "stale": stale,
            "login_stale": login_stale,
            "updated": _t(updated, now),
            "ago": body.duration(age),
            "backend": backend,
            "error": str(raw.get("error") or ""),
        }

    def _boot_info(self, now: datetime) -> dict | None:
        if self._boot is None:
            return None
        s = self.state
        b = s.blackout
        body_ = self._boot.payload.get("body")
        return {"at": _t(self._boot.ts, now), "up": body.duration(now - self._boot.ts),
                "kernel": "core" if body_ == config.CORE_BODY else "awake" if body_ == "awake" else "v2",
                "version": self._boot.payload.get("version"),
                "downtime": body.duration(s.last_downtime) if s.last_downtime is not None else None,
                "clean": b.clean if b else None}

    def _activity(self, s: State, names: dict[str, str], now: datetime) -> dict:
        company = self.days.company_now(now)
        if company:
            label, since = company
            return {"label": label, "for": _elapsed(since, now), "until": None,
                    "scene": scene_of("chat" if label == _CHAT_LABEL else "idle"), "company": True}
        label = ((s.activity and (self.days.borrowed(s.activity, names) or self._doing))
                 or _label(names, s.activity))
        since = (self.days.started(s.activity) if s.activity else None) or s.activity_since
        for_ = body.duration(now - since) if s.activity and since else None
        scene = scene_of(s.activity, self.days.blocks.get(s.activity or "", ""))
        return {"label": label, "for": for_, "until": _t(s.activity_until, now), "scene": scene}

    def _tick(self, s: State, now: datetime) -> dict:
        """旧身体的心跳（看还没接过新身体的旧档案）：上一跳，和下一跳（活动到点就跳）。旧身体在正式档案里的活动
        （发呆、睡觉、插件的能力）都是到点算做完的。"""
        t = self._last_tick
        due = s.activity_until if s.activity else None
        return {"n": t.tick if t else None, "at": _t(t.ts, now) if t else None,
                "ago": body.duration(now - t.ts) if t else None,
                "trigger": t.payload.get("trigger") if t else None} | _due(t.ts if t else None, due, now)

    def _context(self, now: datetime) -> dict | None:
        """最近一次调用（那一轮）的 prompt_tokens 与携带图片字节：眼前装了多少。按 CTX_FORCE / CTX_FORCE_BYTES 算满
        （哪样更满算哪样），几条线是余量换档的地方（dfy/core/feel.py 的 margin_stage：有点乱、很乱、强制整理）。
        会话开始清零也不影响：问的是"最近一次调用"，不是这一段会话。"""
        t = self._last_prompt
        tokens = t.payload.get("prompt_tokens") if t else None
        if not tokens:
            return None
        force = config.CTX_FORCE
        ctx_bytes = int(self.state.ctx_bytes or 0)
        force_bytes = config.CTX_FORCE_BYTES
        lines = [{"at": round(force * (1 - m / 100)), "label": feelmod.margin_stage(m - 1)} for m in (40, 20)]
        lines.append({"at": force, "label": feelmod.MARGIN_STAGES[0]})
        margin = feelmod.margin(tokens, ctx_bytes)
        tone = "bad" if margin <= 0 else "warn" if margin < 40 else None
        return {"tokens": int(tokens), "force": force, "ratio": round(min(tokens / force, 1.0), 4),
                "bytes": ctx_bytes, "force_bytes": force_bytes, "trim_bytes": config.CTX_IMAGE_TRIM_BYTES,
                "bytes_ratio": round(min(ctx_bytes / force_bytes, 1.0), 4) if force_bytes else 0.0,
                "lines": lines, "tone": tone, "at": _t(t.ts, now), "detail": self._context_detail(now)}

    def _context_detail(self, now: datetime) -> dict | None:
        """这段会话的上下文：从几点起、几轮、上一段怎么结束的、每一轮的 prompt_tokens 走势、各部分有多少字、
        带着几张图、卸图/撞审次数、最近一次调用的缓存命中。只有字数和 token，不出现内容。没有会话时为 None。"""
        v = self.state.session
        if v is None or self._session is None:
            return None
        parts = Counter()
        n = Counter()
        images_now = 0
        for m in v.messages:
            images_now += len(m.get("images") or ())
            match m["role"]:
                case "user":
                    parts["stimulus"] += len(m.get("content") or "")
                case "assistant":
                    parts["said"] += len(m.get("content") or "")
                    parts["thought"] += len(m.get("reasoning_content") or "")
                    for c in m.get("tool_calls") or ():
                        parts["calls"] += len(str((c.get("function") or {}).get("arguments") or ""))
                case "tool":
                    parts["results"] += len(m.get("content") or "")
                    n["results"] += 1
                    n["images"] += len(m.get("images") or ())
        trend = self._ctx_trend
        if len(trend) > _CTX_POINTS:  # 按段取最大的那轮，峰值不丢
            k = len(trend) / _CTX_POINTS
            trend = [max(trend[int(i * k):int((i + 1) * k)], key=lambda x: x[1]) for i in range(_CTX_POINTS)]
        call = self._awake_call.payload if self._awake_call and self._awake_call.ts >= self._session.ts else {}
        end = self._ended.payload if self._ended and self._ended.ts <= self._session.ts else None
        return {"since": _t(self._session.ts, now), "turns": self._turns,
                # 上一段怎么结束的：why（现在是 tidy / switch / content_risk），整理是哪一种（big / forced / self）、身体替她收的尾（cut）
                "before": {k: end[k] for k in ("why", "tidy", "cut") if end.get(k)} if end else None,
                "trend": [[_t(at, now), x] for at, x in trend],
                "chars": {"system": len(v.system)} | dict(parts), "results": dict(n),
                "images_now": images_now, "image_trims": self._image_trims, "content_risks": self._content_risks,
                "cache": {"in": call.get("input_tokens") or 0, "hit": call.get("cache_hit_tokens") or 0} if call else None}

    def _session_health(self, s: State, now: datetime) -> dict:
        """清醒期（awake）旧档案的会话健康：醒着还是睡着、停到 / 歇到 / 睡到几点、上一轮调用、
        连轴转和走神。next 是身体下一次一定会动的时间，过了 MONITOR_LATE 还没动静就标出来。"""
        today = _local(now).date()
        base = self._stir
        if s.session is None:
            state, until, due, base = "asleep", s.asleep_until, s.asleep_until, None
        elif s.night:
            state, until, due = "night", s.night_until, None  # 整理时一轮接一轮地想，没有"下一次"
        elif s.waiting_until is not None:
            # 让出的一段时间：做完一串以后的停顿（pausing），或者歇着（waiting；11-14 以前 wait 工具的等也是它）
            state = "pausing" if "pace" in s.activity_params else "waiting"
            until, due = s.waiting_until, s.waiting_until
        elif s.activity == BURST_ACTION:
            state, until, due = "resting", s.activity_until, s.activity_until
        else:
            state, until = "awake", None
            due = self._stir + config.IDLE_DRIFT if self._stir else None
        t = self._last_turn
        return {"state": state, "since": _t(self._session.ts, now) if self._session else None,
                "turns": self._turns if s.session is not None else None,
                "until": _t(until, now),
                "last_turn": _t(t.ts, now) if t else None, "last_turn_ago": body.duration(now - t.ts) if t else None,
                "rests_today": _today(self._rests, today), "last_rest": _t(self._rests[2], now),
                "drifts_today": _today(self._drifts, today), "last_drift": _t(self._drifts[2], now),
                } | _due(base, due, now)

    def _core(self) -> bool:
        """最近一次启动的是 core（dfy/core）。"""
        return self._boot is not None and self._boot.payload.get("body") == config.CORE_BODY

    def _core_health(self, s: State, now: datetime) -> dict:
        """在场（照 dfy/core/life.py 的 doing：整理时判成病了也先整理完，病了排在睡、歇前面）。
        next 是身体下一次一定会动的时间：歇到、睡到几点；做事闲着、不定多久的歇是心跳（HEART_GAP）。
        整理、病着时没有"下一次"。欠着危机回复时身体让她先回完：这里不另算，照样写病了。"""
        f, base = s.feel, self._stir
        until, due, forced = None, None, False
        if s.tidy is not None:
            state = "tidy"  # 整理时一轮接一轮地想
        elif s.sick is not None:
            state, base = "sick", None  # 停着等他介入
        elif f.mode == feelmod.SLEEP:
            state, until, due, base, forced = "asleep", f.until, f.until, f.mode_since, f.forced
        elif f.mode == feelmod.REST:
            state, until, forced = "resting", f.until, f.forced
            due = heart.next_at(f.mode_since, until)
            base = f.mode_since
        else:
            state = "awake"
            # 体力接近满格时不进入休息，quiet 定的时间记在发呆活动上。
            if s.activity == "idle":
                until = s.activity_until
            due = heart.next_at(self._stir, until)
        if due is not None and self._released is not None:
            # 他刚放开她：病着时歇、睡定的点早过了，身体最迟隔一个 CORE_TICK 才看到放开、起来，这之前不算晚
            due = max(due, self._released + config.CORE_TICK)
        t = self._last_turn
        return {"state": state, "forced": forced, "since": _t(self._session.ts, now) if self._session else None,
                "turns": self._turns, "until": _t(until, now),
                "tidy": s.tidy, "tidy_turns": s.tidy_turns, "tidy_max": config.TIDY_MAX_TURNS,
                "last_turn": _t(t.ts, now) if t else None, "last_turn_ago": body.duration(now - t.ts) if t else None,
                } | _due(base, due, now)

    def _feel(self, f: feelmod.Feel, s: State, now: datetime) -> dict:
        """三根指针（推到现在）、体态简报、自主歇多久回到最快和最近几次到头；病了的话，从几点起、身体要强制什么。"""
        m = feelmod.margin(s.ctx_tokens, s.ctx_bytes)
        cutoff = now - _TRAIL
        earlier = next((value for ts, value in reversed(self._margins) if ts <= cutoff), None)
        sick = None
        if s.sick is not None:
            since = datetime.fromisoformat(s.sick["since"])
            sick = {"since": _t(since, now), "for": body.duration(now - since), "what": s.sick.get("what", "")}
        bs = feelmod.body_state(f)
        warmup = None
        minutes = f.rates.vigor_rest_warmup_minutes + f.rates.vigor_rest_ramp_minutes
        if f.mode == feelmod.REST and not f.forced and minutes > 0 and f.mode_since:
            ready_at = f.mode_since + timedelta(minutes=minutes)
            active = now >= ready_at
            warmup = {"total": minutes, "active": active,
                      "left": None if active else body.duration(ready_at - now)}
        return {"vigor": round(f.vigor, 1), "energy": round(f.energy, 1), "margin": round(m, 1),
                "margin_hour_ago": earlier,
                "stages": list(feelmod.stages(f, s.ctx_tokens, s.ctx_bytes)),
                "brief": feelmod.state_brief(f), "pace_slow": bs.low_level > 0, "rest_warmup": warmup,
                "sick": sick,
                "ends": [{"at": _t(x.at, now), "what": x.what, "vigor": round(x.vigor), "energy": round(x.energy),
                          "over": _t(x.over_at, now), "over_vigor": None if x.over_vigor is None else round(x.over_vigor),
                          "over_energy": None if x.over_energy is None else round(x.over_energy)}
                         for x in reversed(f.ends)]}

    def _studio_blocks(self) -> list[dict]:
        """按最近一次插件清单，把工作室暴露出来的工具按名片块归类计数（不含内容）。"""
        counts: Counter[str] = Counter()
        for d in tools_from(self._listing)[0]:
            block = (d.tool.placed or {}).get("block") or ("工作室" if d.plugin == "studio" else d.plugin)
            counts[str(block)] += 1
        return [{"name": k, "count": v} for k, v in counts.most_common()]

    def _pet(self, s: State) -> dict | None:
        if not (s.devices or s.at):
            return None
        gives = [{"device": dev, "image": img, "mic": mic, "computer": comp, "muted": dev in s.muted}
                 for dev, img, mic, comp in s.gives]
        call = ({"device": s.call, "see": s.call_see, "hear": s.call_hear,
                 "pace": list(s.call_pace) if s.call_pace else None} if s.call else None)
        return {"devices": list(s.devices), "present": list(s.present_at), "at": s.at,
                "facing": self.days.face_since is not None,
                "speak_mode": s.speak_mode, "see": s.see, "hear": s.hear, "focus": s.focus,
                "call": call, "gives": gives}

    def _waiting(self, s: State, now: datetime) -> dict:
        """等着她的：手机上没看的、群里攒的、队列里排着的（睡着、整理、病着时攒着的另算）、当面说了还没听到的、
        工具在等她的、他上一句她看了还没回。只有条数和多久。"""
        held = sum(1 for x in s.pending if x.held)
        queued = sum(1 for x in s.pending if not x.held and x.level >= Level.PLAIN)  # 附带的叫不醒她，不算排着
        unread = [m for m in s.unread if m.kind == "message"]  # 同身体：只数消息，回应和链接预览不算
        running = Counter(kind for kind, _ in s.media_running)
        if s.helper_running is not None:
            running["helper"] += 1
        return {"unread": len(unread), "oldest": body.duration(now - unread[0].ts) if unread else None,
                "groups": [{"name": g.name or g.channel, "waiting": group_unread(g, now)[0], "muted": g.muted}
                           for g in s.groups],
                "queued": queued, "held": held, "unheard": len(s.unheard),
                "running": dict(running),
                "tool_waits": [{"tool": tool, "what": what} for tool, what in s.tool_waits],
                "unanswered": body.duration(now - s.last_user_msg_at)
                if body.unanswered(s) and s.last_user_msg_at else None}

    def _machine(self) -> dict:
        out: dict = {"cpus": os.cpu_count()}
        try:
            out["load"] = [float(x) for x in Path("/proc/loadavg").read_text().split()[:3]]
            mem = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
            out["mem_total_mb"] = int(mem["MemTotal"].split()[0]) // 1024
            out["mem_available_mb"] = int(mem["MemAvailable"].split()[0]) // 1024
        except (OSError, KeyError, ValueError):
            pass  # 不是 Linux（本机预览）就没有这几项
        try:
            disk = shutil.disk_usage(self._data_dir)
            out["disk_total_gb"] = round(disk.total / 2**30, 1)
            out["disk_free_gb"] = round(disk.free / 2**30, 1)
        except OSError:
            pass
        return out


def _count(c: tuple[date | None, int, datetime | None], at: datetime) -> tuple[date, int, datetime]:
    """按天数次数（生活时区）：同一天加一，换了一天从一算起。"""
    day = _local(at).date()
    return day, (c[1] + 1 if c[0] == day else 1), at


def _today(c: tuple[date | None, int, datetime | None], today: date) -> int:
    return c[1] if c[0] == today else 0
