"""用掉的、体力、精力、混乱度、生物钟、身体的感觉、门槛、间隔、昏睡、睡醒、摸头。"""
import asyncio
import math
from dataclasses import asdict, dataclass, replace
from typing import Literal

from . import config as c
from .things import Delivery, Sleep, Spent

Activity = Literal["busy", "rest", "sleep"]


@dataclass(frozen=True)
class Levels:
    stamina: float = c.BODY_FULL
    energy: float = c.BODY_FULL
    clutter: float = 0.0
    phase: float = 0.0


def local_hours(when: float) -> float:
    return when / c.BODY_HOUR + c.TIMEZONE_HOURS


def clock_distance(hours: float) -> float:
    hours %= c.BODY_DAY
    return hours if hours <= c.BODY_DAY / 2 else hours - c.BODY_DAY


def _rest(missing: float, elapsed: float, hours: float) -> tuple[float, float]:
    """返回剩余体力缺口、这段时间的缺口积分。按连续休息时长算，心跳切多细都一样。"""
    rate, ramp = c.BODY_REST_RATE, c.BODY_REST_RAMP
    area = 0.0
    if elapsed < ramp:
        # 预热期恢复速率从零线性上升，缺口随时间按 exp(-a²t²) 缩小。
        end = min(ramp, elapsed + hours)
        a = math.sqrt(rate / (2 * ramp))
        initial = missing * math.exp((a * elapsed) ** 2)
        area = initial * math.sqrt(math.pi) / (2 * a) * (math.erf(a * end) - math.erf(a * elapsed))
        missing = initial * math.exp(-(a * end) ** 2)
        hours -= end - elapsed
    recovered = -missing * math.expm1(-rate * hours)
    return missing - recovered, area + recovered / rate


def evolve(levels: Levels, start: float, end: float, activity: Activity,
           read_chars: int = 0, write_chars: int = 0, context_tokens: int = 0,
           *, elapsed: float = 0, awake: float = 0) -> Levels:
    """纯计算：这一段活动、时间和新增读写，交回四个数。"""
    hours = (end - start) / c.BODY_HOUR
    missing = c.BODY_FULL - levels.stamina
    if activity == "sleep":
        # 睡着时后台任务继续跑，完成多少都不向她收取读写消耗。
        stamina = c.BODY_FULL - missing * math.exp(-c.BODY_SLEEP_RATE * hours)
        gain = c.BODY_ENERGY_GAIN * hours * (1 + (elapsed + hours / 2) / c.BODY_SLEEP_RAMP)
        energy = min(c.BODY_FULL, levels.energy + gain)
    else:
        fatigue = missing * hours
        if activity == "rest":
            missing, fatigue = _rest(missing, elapsed, hours)
        drain = c.BODY_AWAKE_COST * hours * (1 + (awake + hours / 2) / c.BODY_AWAKE_RAMP)
        energy = max(0, levels.energy - drain - c.BODY_FATIGUE_COST * fatigue / c.BODY_FULL)
        # 先走完这一段时间，再按此刻的精力结算新收到的读写。
        effort = read_chars * c.BODY_READ_COST + write_chars * c.BODY_WRITE_COST
        extra = c.BODY_LOW_SURCHARGE * max(0, 1 - energy / c.BODY_LOW_ENERGY)
        spent = min(c.BODY_FULL - missing, effort * (1 + extra))
        stamina = c.BODY_FULL - missing - spent
        energy = max(0, energy - spent * c.BODY_EXERTION_COST)
    clutter = min(c.BODY_FULL, max(levels.clutter, context_tokens / c.BODY_CONTEXT_FULL * c.BODY_FULL))
    dawns = (math.floor((local_hours(end) - c.BODY_DAWN) / c.BODY_DAY)
             - math.floor((local_hours(start) - c.BODY_DAWN) / c.BODY_DAY))
    phase = clock_distance(levels.phase)
    phase -= math.copysign(min(abs(phase), dawns * c.BODY_DAWN_PULL), phase)
    return Levels(stamina, energy, clutter, phase)


def entrain(levels: Levels, slept: float, woke: float) -> Levels:
    """一觉的睡、醒时刻共同牵动作息；短暂补觉不参与。"""
    bedtime = clock_distance(local_hours(slept) - c.BODY_SLEEP_TARGET - levels.phase)
    morning = clock_distance(local_hours(woke) - c.BODY_WAKE_HOUR - levels.phase)
    shift = (bedtime + morning) / 2 * c.BODY_SHIFT_RATE
    return replace(levels, phase=clock_distance(levels.phase + max(-c.BODY_SHIFT_MAX, min(c.BODY_SHIFT_MAX, shift))))


def feelings(levels: Levels, now: float) -> tuple[float, float, float]:
    hour = (local_hours(now) - levels.phase) % c.BODY_DAY
    for (start, low), (end, high) in zip(c.BODY_NIGHT_CURVE, c.BODY_NIGHT_CURVE[1:]):
        if start <= hour < end:
            night = low + (high - low) * (hour - start) / (end - start)
            break
    sleepy = (1 - levels.energy / c.BODY_FULL) * (1 - c.BODY_CLOCK_WEIGHT) + night * c.BODY_CLOCK_WEIGHT
    return 1 - levels.stamina / c.BODY_FULL, sleepy, levels.clutter / c.BODY_FULL


# 从最厉害的往下找：累、困、脑子乱，到了哪一档是什么感觉
FEELS = (
    ("累得不行，一点力气都没了", "困得不行，眼睛都睁不开了", "脑子乱得不行，前面的事快记不住了"),
    ("很累，干什么都费劲", "很困，快撑不住了", "脑子很乱，想事情都慢了"),
    ("挺累的，有点使不上劲", "挺困的，老想打哈欠", "脑子里堆了不少前面的事，想找个空好好理一理"),
    ("有点累", "有点困", "脑子有点乱"),
)


def describe(values: tuple[float, float, float]) -> str:
    phrases = [next((row[n] for least, row in zip(c.BODY_FEEL, FEELS) if value >= least), "")
               for n, value in enumerate(values)]
    if not any(phrases):
        return "不累也不困，脑子清楚。"
    if phrases[0] and not phrases[1]:
        phrases[1] = "但一点不困"
    return "，".join(filter(None, [*phrases[:2], phrases[2] or "脑子还清楚"])) + "。"


class Body:
    def __init__(self, store, clock, cut, tidy, random, contacts, poke):
        """cut: () -> None，睡过一夜，前面的算作一天；tidy: async () -> bool；random: () -> [0, 1)；contacts: () -> 待看的 Arrived；poke: () -> None。"""
        self.store, self.clock = store, clock
        self.cut, self.tidy, self.random, self.contacts = cut, tidy, random, contacts
        self.poke = poke
        now = clock.now()
        self.state = store.get("body", {
            "levels": asdict(Levels()), "updated": now, "activity": "rest",
            "sleeping": False, "slept": now, "next_check": now,
            "tidy_due": False, "collapsed": False, "last_roll": now,
            "shift_day": math.floor(local_hours(now) / c.BODY_DAY) - 1,
            "sleep_delivery": "", "sleep_seen": [], "notice": "", "said": "", "saying": "",
            "told": list(feelings(Levels(), now)), "shown": list(feelings(Levels(), now)),
        })
        # 旧存档只记了入睡时间。已有睡眠从原起点接着算，已结算的数值保留。
        self.state.setdefault("rest_since", self.state["updated"])
        self.state.setdefault("awake_since", self.state["slept"] if self.sleeping else self.state["updated"])
        self.waking = asyncio.Lock()
        self.sleep_changed = []  # async (睡着了没有)

    @property
    def levels(self) -> Levels:
        return Levels(**self.state["levels"])

    @property
    def sleeping(self) -> bool:
        return self.state["sleeping"]

    def _save(self):
        self.store.put("body", self.state)

    def _advance(self, read_chars=0, write_chars=0, context_tokens=0):
        now = self.clock.now()
        start = self.state["updated"]
        since = self.state["slept"] if self.sleeping else self.state["rest_since"]
        before = self.levels
        after = evolve(before, start, now, self.state["activity"], read_chars, write_chars, context_tokens,
                       elapsed=(start - since) / c.BODY_HOUR, awake=(start - self.state["awake_since"]) / c.BODY_HOUR)
        self.state["levels"] = asdict(after)
        self.state["updated"] = now
        # 手或大脑刚把体力用完，下一刻歇着就会回升。见底时判定，等本轮交付完才睡。
        depleted = min(before.stamina, before.energy) > 0 and min(after.stamina, after.energy) == 0
        fell = depleted and (read_chars or write_chars) and self._collapse(now)
        if fell:
            self.state["collapse_pending"] = True
        self._save()
        if fell:
            self.poke()

    def activity(self, mode: Literal["busy", "rest"]):
        """活动切换时记下分界，时间不会在下一轮重复扣除。"""
        if self.sleeping or self.state["activity"] == mode:
            return
        self._advance()
        self.state["activity"] = mode
        if mode == "rest":
            self.state["rest_since"] = self.state["updated"]
        self._save()

    def hand_work(self, read_chars, write_chars):
        """手只结算自己的读写，按折扣和单步上限折算，不改变大脑的混乱度和上次告诉她的感受。"""
        read = round(min(read_chars, c.BODY_HAND_READ_CAP) * c.BODY_HAND_SCALE)
        write = round(write_chars * c.BODY_HAND_SCALE)
        self._advance(read, write)

    async def finished(self, spent: Spent):
        self._advance(spent.read_chars, spent.write_chars, spent.context_tokens)
        self.state["notice"] = ""
        self.state["told"], self.state["said"] = self.state["shown"], self.state["saying"]
        self._save()

    def full(self) -> bool:
        """脑子装满了，得先理一理。"""
        return self.levels.clutter >= c.BODY_FULL

    async def changed(self, session: str):
        self._advance()
        self.state["levels"]["clutter"] = 0.0
        self.state["said"] = ""
        self._save()

    async def head(self) -> str:
        self._advance()
        values = feelings(self.levels, self.clock.now())
        before = self.state["told"]
        change = ""
        if not self.state["notice"]:
            if before[0] - values[0] >= c.BODY_FEEL_CHANGE:
                change = "歇了一会儿，没那么累了。"
            elif values[0] - before[0] >= c.BODY_FEEL_CHANGE:
                change = "比刚才累了些。"
            elif values[1] - before[1] >= c.BODY_FEEL_CHANGE:
                change = "比刚才困了些。"
            elif before[1] - values[1] >= c.BODY_FEEL_CHANGE:
                change = "没刚才那么困了。"
            elif values[2] - before[2] >= c.BODY_FEEL_CHANGE:
                change = "脑子比刚才乱了。"
            elif before[2] - values[2] >= c.BODY_FEEL_CHANGE:
                change = "脑子清楚多了。"
        now = describe(values)
        # 没什么变化就不提，免得每次都念叨
        text = self.state["notice"] + change
        if text or now != self.state["said"]:
            text += now
        self.state["shown"], self.state["saying"] = list(values), now
        self._save()
        return text

    def threshold(self) -> float:
        self._advance()
        tired, sleepy, _ = feelings(self.levels, self.clock.now())
        burden = (tired + sleepy) / 2
        return c.BODY_IDLE_LOW + (c.BODY_IDLE_HIGH - c.BODY_IDLE_LOW) * burden

    def interval(self) -> float:
        self._advance()
        if self.sleeping:
            # 途中重启或有消息进来，仍按入睡时排好的检查时间等。
            return max(0, self.state["next_check"] - self.state["updated"])
        tired, sleepy, _ = feelings(self.levels, self.clock.now())
        return c.BODY_INTERVAL_LONG - (c.BODY_INTERVAL_LONG - c.BODY_INTERVAL_SHORT) * (tired + sleepy) / 2

    def _night(self, now: float) -> bool:
        hour = (local_hours(now) - self.levels.phase) % c.BODY_DAY
        return hour >= c.BODY_NIGHT_START or hour < c.BODY_WAKE_HOUR

    def _overnight(self, slept: float, woke: float) -> bool:
        """这一觉碰没碰到夜里。天没黑就睡下、一觉到早上的也算。"""
        hour = (local_hours(slept) - self.levels.phase) % c.BODY_DAY
        return self._night(slept) or hour + (woke - slept) / c.BODY_HOUR >= c.BODY_NIGHT_START

    async def _sleep(self, collapsed: bool):
        self._advance()
        now = self.state["updated"]
        self.state.update(sleeping=True, activity="sleep", knocks=[], slept=now, collapsed=collapsed, collapse_pending=False,
                          next_check=now + c.BODY_SLEEP_CHECK,
                          sleep_seen=[item.id for item in self.contacts()])
        self._save()
        for changed in self.sleep_changed:
            await changed(True)

    async def sleep(self, delivery: Delivery):
        if delivery.id == self.state["sleep_delivery"]:
            return
        self.state["sleep_delivery"] = delivery.id
        await self._sleep(False)

    def _collapse(self, now: float) -> bool:
        """两项都见底也只判一次，密集的心跳按间隔折算。"""
        elapsed = min(now - self.state["last_roll"], c.BODY_COLLAPSE_SPAN)
        self.state["last_roll"] = now
        levels = self.levels
        if levels.energy > 0 and levels.stamina > 0:
            return False
        chance = -math.expm1(-c.BODY_COLLAPSE_RATE * elapsed / c.BODY_HOUR)
        return chance > 0 and self.random() < chance

    async def before(self) -> bool:
        self._advance()
        if self.sleeping:
            return False
        collapsed = self._collapse(self.state["updated"])
        self._save()
        if collapsed:
            await self._sleep(True)
            return False
        return True

    async def ready(self) -> bool:
        if self.state.get("collapse_pending"):
            await self._sleep(True)
            return False
        self._advance()
        if not self.sleeping:
            return True
        now = self.clock.now()
        calls = [item for item in self.contacts() if item.directed and item.mark == "unseen"
                 and item.place.kind in ("当面", "私聊", "群")
                 and item.ended >= self.state["slept"] and item.id not in self.state["sleep_seen"]]
        if any(item.place.kind == "当面" for item in calls):
            await self.wake("被他叫醒了。")
        elif any(sum(other.who == item.who and now - other.ended <= c.BODY_CALL_WINDOW
                     for other in calls) >= c.BODY_CALL_COUNT for item in calls):
            await self.wake("有人连着找我，被吵醒了。")
        elif now >= self.state["next_check"]:
            self.state["next_check"] = now + c.BODY_SLEEP_CHECK
            self._save()
            sleepy = feelings(self.levels, now)[1]
            threshold = c.BODY_NIGHT_WAKE_BELOW if self._night(now) else c.BODY_WAKE_BELOW
            if sleepy < threshold:
                await self.wake("")
        return not self.sleeping

    async def wake(self, reason: str):
        """空 reason 是自然醒；非空是当面、连着找、记事本等叫醒，文字会原样给她。"""
        async with self.waking:
            if not self.sleeping:
                return
            self._advance()
            if self._overnight(self.state["slept"], self.state["updated"]):
                self.cut()
                self.state["tidy_due"] = True
            if not reason and self.state["tidy_due"]:
                self.state["tidy_due"] = not await self.tidy()
            self._advance()
            now = self.state["updated"]
            day = math.floor(local_hours(now) / c.BODY_DAY)
            duration = now - self.state["slept"]
            long_sleep = duration >= c.BODY_LONG_SLEEP * c.BODY_HOUR
            # 小睡只暂停清醒计时，长觉才重新起算。被叫醒不调整生物钟。
            self.state["awake_since"] = now if long_sleep else self.state["awake_since"] + duration
            if not reason and long_sleep and day != self.state["shift_day"]:
                self.state["levels"] = asdict(entrain(self.levels, self.state["slept"], now))
                self.state["shift_day"] = day
            notice = reason if reason else "睡了一觉，不困了。"
            if self.state["collapsed"]:
                notice = "刚才撑不住，睡过去了。" + notice
            self.state.update(sleeping=False, activity="rest", rest_since=now, last_roll=now, notice=notice)
            self._save()
            for changed in self.sleep_changed:
                await changed(False)
            self.poke()

    async def knock(self):
        """按这一觉的实际敲门时刻计数，昏睡保护期内的敲门不补算。"""
        now = self.clock.now()
        since = self.state["slept"]
        if self.state["collapsed"]:
            since += c.BODY_LONG_SLEEP * c.BODY_HOUR
        if now < since:
            return
        times = [t for t in self.state.get("knocks", []) if t >= max(since, now - c.KNOCK_WINDOW)]
        times.append(now)
        self.state["knocks"] = times
        self._save()
        if len(times) >= c.KNOCK_COUNT:
            await self.wake("被敲门声叫醒了。")

    async def awakened(self) -> bool:
        return bool(self.state["notice"])

    async def alarm(self):
        await self.wake("记着的事到点了，醒了。")

    def stroke(self, seconds: float) -> str:
        """通道在停手时传入一阵摸头的秒数，交回需要送给她的原文。"""
        self._advance()
        fraction = -math.expm1(-seconds / c.BODY_TOUCH_SCALE)
        before = self.levels
        after = replace(before, stamina=min(c.BODY_FULL, before.stamina + c.BODY_TOUCH_STAMINA * fraction),
                        energy=min(c.BODY_FULL, before.energy + c.BODY_TOUCH_ENERGY * fraction))
        self.state["levels"] = asdict(after)
        self._save()
        touched = "他摸了摸我的头" if seconds < c.BODY_TOUCH_SCALE else "他摸了摸我的头，摸了好一会儿"
        if after.stamina > before.stamina:
            return touched + "。身上松快了些。"
        if after.energy > before.energy:
            return touched + "。没刚才那么困了。"
        return touched + "。"

    def connect(self, app):
        app.heart.ready.append(self.ready)
        app.heart.conditions.insert(0, self.awakened)
        app.heart.before.insert(0, self.before)
        app.heart.interval = self.interval
        app.received.head.append(self.head)
        app.finished.append(self.finished)
        app.brain.changed.append(self.changed)
        app.outlets[Sleep] = self.sleep
