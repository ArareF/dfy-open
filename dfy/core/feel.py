"""感受：三根指针（框架图"感受"一组、"状态值"表、"阶段线"表）。

- 体力、精力是天平上的指针：50 最舒服，往哪头偏都开始不适，0 和 100 到头就由身体强制。不适有多强只看离 50 多远。
- 体力：做事往下掉，只按她自己读和想的 token 算，也就是每轮新增的那些（11-16 他定）。身体替她看图、替她听声音、
  判叫不叫、写画面用的是别家模型，它们的 token 不算（11-22 他定）：别家的 token 和她的不是一个单位，同样看一张图，
  她自己看约 940 个，Sonnet 替她看约一万个，照同一个率乘差出十一倍；看完、听完写回来的字，她读的时候已经算在新增里。
  新增的里面，图占的那部分另按一个低的率算（11-23 他定）：图不管她看得多细，在模型那边都是固定的数，一张主图
  和读一千五百字一个价，通话里每一轮都带图，照字的率算体力八成多是画面掉的。图占多少是身体发给模型时按像素估的
  （turn 的 image_tokens，dfy/images.py 的 tokens）；没量过的那几轮（旧档案、图只留一句话时）全按字算。
  面对面时替她写的画面和声音的字（通话那台送来的一份，队列里 kind 是 scene）也是看见、听见，照图的率算（11-28 他定：
  同一张画面给图不算、写成字却按读字全价算，面对面一半的体力花在这上面）。给她时记在 stimulus 的 sensed（字数），
  下一轮新增的里面按 FEEL_SENSED_TOKENS_PER_CHAR 折成 token 扣出来；心跳时顺带要的那一份写在完整状态里，不单算。
  睡着时做的不掉体力，同精力（11-29 他定：大睡那次整理在醒来前做，是睡的一部分；排在睡的最后，掉了没得补，
  她睡回 75、一醒只剩六十几）。歇为主往上回，睡的时候也回一些。
  自主歇着，回的速度在连续安静的头 FEEL_VIGOR_REST_RAMP_MINUTES 分钟里从 0 匀速提到最快，身体强制歇一上来就是最快。
- 这一阵费了多少体力（spent）：从上一份完整状态（心跳那种，pending 的 kind 是 beat）算起，按在做什么分开累计，
  跟着完整状态和体感换档报给她（spent_line）。去睡就清零。
- 精力：现在只算醒着时主脑的费用，旧档案照当时的 boot 算。醒着时自己也往下走，离上次大睡越久走得越快
  （小睡不算，11-16 他定；大睡只认那次整理做完了的：整理没做完，钟不拨回去，她会比平常早困，
  下一次睡够了接着整理，11-18 他定）。睡得越久回得越快，当前歇着只回体力。
- 睡觉最多把体力、精力送回 FEEL_SLEEP_CAP（11-22 他定）：睡是回到舒服偏上一点，不是越睡越多。两根都到了，
  她就睡够了、自己醒（这是她身体的事：醒来那条只说睡了多久，不另加话）。歇没有这个上限：歇着体力到 100 被叫起来是故意的。
- 到头的那几次（ends）：身体每强制一次，记下几点、强制了什么、那时的数，结束时再记一次数；判病了没有时给判断接口看
  （11-18 他定：病了是靠自己的歇、睡、整理，或几样搭着，已经拉不回正常）。
- 调指针（feel_set，11-28 他定）：他手动改体力、精力（scripts/set_feel.py），记一条；折叠到这一条就照它的数，后面接着算。
- 脑子的余量：单向的，按上一轮的 prompt_tokens 和带着的图有多重算（哪样更满算哪样）；用光了强制整理。
  它不在这里折叠（state.ctx_tokens、state.ctx_bytes）。

指针随时间一点点变：Feel 记着"算到了哪一刻、那时在干什么"，要用时推到现在（advance）。所以歇、睡中途被打断也算得清。
旧档案里没开过：一直是"没开"（on=False），指针不动；第一次以 body="core" boot 才从 50、50 开始。

数都在 config 里（FEEL_*），先给一个能跑的，跑起来再调。调了只往后算：每次启动把当时的率记进 boot，
折叠到那条 boot 才换用它，以前的日子照当时的率，不重算（Rates）。
"""

import math
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta

from .. import config
from .. import events as ev

AWAKE, REST, SLEEP = "awake", "rest", "sleep"
BEAT = "beat"  # 完整状态进队列时记的 kind：这一阵费的体力从它重新算
SENSED = "看他那边的画面、听声音"  # 面对面时他那头送来的画面和声音，记账时的说法
_HAND_SPENT = {"recall": "翻以前的事", "note": "记东西", "tidy": "整理"}  # 手上那几样费体力的，记账时的说法
MID = 50.0


@dataclass(frozen=True)
class Rates:
    """体力、精力怎么掉怎么回的那一组率，各自的意思写在 config 的 FEEL_* 上。
    状态是事件表从头折出来的，率要是折的时候现读 config，改一个数以前的日子就全照新数重算（11-28：每美元从 12 改成 21，
    重启时几天的钱都按 21 补扣，精力从 41 掉到 1）。所以每次启动把当时的率记进 boot（payload 的 feel），折到那条才换。
    这里的默认值是开始记之前（11-29）一直用的那一套：没记率的旧 boot 照它算，别改；平时调数改 config。
    vigor_*_high_per_hour 默认 None：12-07 之前没记这两项的旧 boot 退化为恒定线性恢复，历史零重算。
    vigor_rest_warmup_minutes 默认 0.0：12-14 之前没记此项的旧 boot 仍立即回体力，历史零重算。
    vigor_rest_ramp_minutes 默认 0.0：没记此项的旧 boot 不提速，历史零重算。"""
    vigor_per_ktoken: float = 0.47
    vigor_per_ktoken_image: float = 0.0
    sensed_tokens_per_char: float = 0.65
    vigor_rest_per_hour: float = 15.0
    vigor_rest_high_per_hour: float | None = None
    vigor_rest_warmup_minutes: float = 0.0
    vigor_rest_ramp_minutes: float = 0.0
    vigor_sleep_per_hour: float = 9.0
    vigor_sleep_high_per_hour: float | None = None
    sleep_cap: float = 75.0
    energy_per_usd: float = 12.0
    # 旧 boot 没记此项时仍按全量花费扣精力，历史零重算。
    energy_brain_only: bool = False
    energy_drift_per_hour: float = 1.5
    energy_drift_ramp_hours: float = 12.0
    energy_sleep_per_hour: float = 2.3
    energy_sleep_ramp_hours: float = 3.0
    energy_rest_per_hour: float = 0.0
    cross_low: float = 40.0
    cross_high: float = 60.0
    # 旧 boot 没记联动幅度，两边都按原速消耗。
    vigor_from_low_energy: float = 0.0
    vigor_from_high_energy: float = 0.0
    energy_from_low_vigor: float = 0.0
    energy_from_high_vigor: float = 0.0


def now_rates() -> Rates:
    """config 里现在的那一套：启动时记进 boot 的就是它。"""
    return Rates(**{x.name: getattr(config, f"FEEL_{x.name.upper()}") for x in fields(Rates)})


def boot_rates(payload: dict, before: Rates) -> Rates:
    """一条 boot 记着的率。没记的（旧 boot，或者那时还没有的某一个）接着用之前的。"""
    known = {x.name for x in fields(Rates)}
    return replace(before, **{k: v for k, v in (payload.get("feel") or {}).items() if k in known})


@dataclass(frozen=True)
class End:
    """一次到头：几点、身体强制了什么（rest / sleep / tidy）、那时的两根数；结束时（起来了、又被强制了、整理完开了新一段）再记一次。"""
    at: datetime
    what: str
    vigor: float
    energy: float
    over_at: datetime | None = None
    over_vigor: float | None = None
    over_energy: float | None = None


@dataclass(frozen=True)
class Feel:
    on: bool = False  # 开过没有：没开（旧档案）时什么都不算
    vigor: float = MID  # 体力
    energy: float = MID  # 精力
    at: datetime | None = None  # 两根指针算到了哪一刻
    mode: str = AWAKE  # 那时在干什么：醒着 / 歇 / 睡
    mode_since: datetime | None = None
    until: datetime | None = None  # 歇、睡：定到几点（没定为 None）
    forced: bool = False  # 这次歇、睡是身体强制的（醒来时照实说不是她选的）
    big_sleep_at: datetime | None = None  # 上次大睡那次整理做完的那一刻（精力醒着往下走，按离它多久算）
    seen: int | None = None  # 上一轮结束时眼前有多少 token（算新增；一段会话的第一轮之前为 None）
    seen_pics: int | None = None  # 上一轮眼前的图一共估成多少 token（算新增里图占多少；那一轮没量过为 None）
    sensed: int = 0  # 给了她、她还没读的画面和声音写成的字有多少（stimulus 的 sensed，下一轮照图算）
    act: str = ""  # 手上这项活动的说法（action_start 的 label）；连着用同一样工具只记一次开始，所以留着
    doing: str = ""  # 下一轮读的是哪件事的结果（活动的说法；SENSED 是他那边的画面和声音；空的是别的）
    spent: tuple[tuple[str, float], ...] = ()  # 这一阵各件事费了多少体力（做的事 → 掉了多少）
    ends: tuple[End, ...] = ()  # 最近几次到头（最多 config.SICK_ENDS 次，旧的在前）
    rates: Rates = Rates()  # 这会儿照哪一套率算（最近一次启动记的）


def drains_energy(r: Rates, e: ev.Event, spent: float) -> bool:
    """这条事件是否按花费扣精力（SSOT：feel.step 与监视器 drain 统计共用）。"""
    if spent <= 0:
        return False
    return not r.energy_brain_only or (e.kind == ev.MODEL_CALL and e.payload.get("role") == "awake")


def cross_mult(other: float, low: float, high: float, low_bonus: float, high_discount: float) -> float:
    if other < low and low > 0:
        return 1.0 + low_bonus * (low - other) / low
    if other > high and high < 100:
        return 1.0 - high_discount * (other - high) / (100.0 - high)
    return 1.0


def step(f: Feel, e: ev.Event, spent: float) -> Feel:
    """折叠一条事件。spent：这条事件让今天的花费多了多少（state.apply 算好给进来）。"""
    p = e.payload
    if e.kind == ev.BOOT and p.get("body") == config.CORE_BODY:
        rates = boot_rates(p, f.rates)
        if not f.on:  # 第一次开：从舒服的地方开始
            return Feel(on=True, at=e.ts, mode_since=e.ts, big_sleep_at=e.ts, rates=rates)
        return replace(advance(f, e.ts), seen=None, seen_pics=None, sensed=0, rates=rates)  # 启动之前那一段照旧的率推完再换
    if not f.on:
        return f
    f = advance(f, e.ts)
    r = f.rates
    if e.kind == ev.TURN:
        mult = 0.0 if f.mode == SLEEP else cross_mult(
            f.energy, r.cross_low, r.cross_high, r.vigor_from_low_energy, r.vigor_from_high_energy)
        prompt, out = p.get("prompt_tokens") or 0, p.get("output_tokens") or 0
        if p.get("tool_choice") == "none":
            # 面对面提醒后关工具那一轮，DeepSeek 换用无工具模板（不拼工具定义和历史思考），prompt_tokens 会大幅缩水：
            # 这轮只按输出扣，不把 seen / seen_pics / sensed 往回拉，等下一轮恢复正常时顺延结算（12-02）
            drop = out * r.vigor_per_ktoken * mult
            seen = f.seen + out if f.seen is not None else None
            f = replace(_spend(f, drop / 1000), seen=seen)
        else:
            fresh = max(0, prompt - f.seen) if f.seen is not None else 0  # 会话刚开始整段重读的不算，同 state._strand
            pics = p.get("image_tokens")
            looked = min(fresh, max(0, pics - f.seen_pics)) if pics is not None and f.seen_pics is not None else 0
            looked += min(fresh - looked, round(f.sensed * r.sensed_tokens_per_char))  # 写成字的画面、声音
            drop = (fresh - looked + out) * r.vigor_per_ktoken + looked * r.vigor_per_ktoken_image
            f = replace(_spend(f, drop * mult / 1000), seen=prompt + out, seen_pics=pics, sensed=0)
    elif e.kind == ev.STIMULUS:
        sensed = p.get("sensed") or 0
        f = replace(f, sensed=f.sensed + sensed, doing=f.doing or (SENSED if sensed else ""))
    elif e.kind == ev.ACTION_START:
        f = replace(f, act="" if p.get("action") in (REST, SLEEP) else p.get("label") or "")
    elif e.kind == ev.ACTION_END:
        f = replace(f, act="")
    elif e.kind == ev.TOOL_RESULT:  # 下一轮读的是它：外面的工具按活动的说法，手上那几样按 _HAND_SPENT，别的不改
        what = (f.act or "用工具") if p.get("name") == "use" else _HAND_SPENT.get(p.get("name"), "")
        f = replace(f, doing=what or f.doing)
    elif e.kind == ev.PENDING and p.get("kind") == BEAT:
        f = replace(f, spent=())  # 完整状态里报过了，从头算
    elif e.kind == ev.FEEL_SET:  # 他手动调的（scripts/set_feel.py）：照它的数，后面接着算
        f = replace(f, vigor=p.get("vigor", f.vigor), energy=p.get("energy", f.energy))
    elif e.kind == ev.SESSION_START:
        f = replace(_over(f, e.ts), seen=None, seen_pics=None, sensed=0)  # 强制整理完开了新一段：那次到头算结束
    elif e.kind == ev.MEMORY_TIDY:
        f = replace(f, big_sleep_at=e.ts)  # 大睡那次整理做完了，才算睡过一次大觉
    elif e.kind == ev.ACT:
        act = p["act"]
        if p.get("why") == "forced":
            f = _over(f, e.ts)
            f = replace(f, ends=(*f.ends, End(e.ts, act, f.vigor, f.energy))[-config.SICK_ENDS:])
        if act == SLEEP:
            f = replace(f, spent=())
        if act in (REST, SLEEP):
            minutes = p.get("minutes")
            f = replace(f, mode=act, mode_since=e.ts, until=e.ts + timedelta(minutes=minutes) if minutes else None,
                        forced=p.get("why") == "forced")
        elif act == "up":
            f = replace(_over(f, e.ts), mode=AWAKE, mode_since=e.ts, until=None, forced=False)
    if drains_energy(r, e, spent) and f.mode != SLEEP:
        f = replace(f, energy=f.energy - spent * r.energy_per_usd)
    return _clamp(f)


def _spend(f: Feel, drop: float) -> Feel:
    """一轮掉了这么多体力（最多掉到 0），记在正在做的那件事上。"""
    drop = min(drop, f.vigor)
    spent = dict(f.spent)
    if drop > 0:
        spent[f.doing] = spent.get(f.doing, 0.0) + drop
    return replace(f, vigor=f.vigor - drop, doing="", spent=tuple(spent.items()))


def _over(f: Feel, at: datetime) -> Feel:
    """最近那次到头还没结束的，记成在这一刻结束，带上这时的数。"""
    if not f.ends or f.ends[-1].over_at is not None:
        return f
    last = replace(f.ends[-1], over_at=at, over_vigor=f.vigor, over_energy=f.energy)
    return replace(f, ends=(*f.ends[:-1], last))


def advance(f: Feel, until: datetime) -> Feel:
    """把两根指针推到 until：这一段时间按当时在干什么，回或者掉。"""
    if not f.on or f.at is None or until <= f.at:
        return f
    hours = (until - f.at).total_seconds() / 3600
    vigor, energy, r = f.vigor, f.energy, f.rates
    if f.mode == REST:
        full = hours
        if not f.forced and f.mode_since is not None:
            full = _at_full(until - f.mode_since, r) - _at_full(f.at - f.mode_since, r)
        vigor = rest_vigor(vigor, full, r)
        energy += r.energy_rest_per_hour * hours
    elif f.mode == SLEEP:
        # 睡只把她送回 FEEL_SLEEP_CAP，到了就不再涨（睡前已经高过它的不往回拉）
        vigor = _slept(vigor, sleep_vigor(vigor, hours, r) - vigor, r.sleep_cap)
        # 睡得越久回得越快：速度 = 基数 ×（1 + 已经睡了多久 / 爬坡时长），按这一段积分
        slept = (f.at - f.mode_since).total_seconds() / 3600 if f.mode_since else 0.0
        energy = _slept(energy, _ramp(r.energy_sleep_per_hour, r.energy_sleep_ramp_hours, slept, hours), r.sleep_cap)
    else:
        # 醒着自己往下走：离上次大睡越久越快，同样按这一段积分
        awake = (f.at - f.big_sleep_at).total_seconds() / 3600 if f.big_sleep_at else 0.0
        mult = cross_mult(vigor, r.cross_low, r.cross_high, r.energy_from_low_vigor, r.energy_from_high_vigor)
        energy -= _ramp(r.energy_drift_per_hour, r.energy_drift_ramp_hours, awake, hours) * mult
    return _clamp(replace(f, vigor=vigor, energy=energy, at=until))


def _at_full(rested: timedelta, r: Rates) -> float:
    """自主歇了这么久，折成按最快的速度歇了几小时：先是死区，再从 0 匀速提到最快。两段相减，怎么切分都一样。"""
    m = max(0.0, rested.total_seconds() / 60 - r.vigor_rest_warmup_minutes)
    ramp = r.vigor_rest_ramp_minutes
    return (m * m / (2 * ramp) if m < ramp else m - ramp / 2) / 60


def rest_vigor(vigor: float, hours: float, r: Rates) -> float:
    """按最快的速度歇了 hours 小时后的体力（未夹紧到 100）：按当前体力快充，越低越快、越高越慢。"""
    return _charge(vigor, hours, r.vigor_rest_per_hour, r.vigor_rest_high_per_hour)


def sleep_vigor(vigor: float, hours: float, r: Rates) -> float:
    """睡着经过 hours 小时后的体力（未加 sleep_cap 封顶）：按当前体力快充，比歇着快一档。"""
    return _charge(vigor, hours, r.vigor_sleep_per_hour, r.vigor_sleep_high_per_hour)


def _charge(value: float, hours: float, low: float, high: float | None) -> float:
    """dv/dt = low - ((low - high) / 100) * v 的精确解析解：体力越低回得越快，事件任意切分零误差。
    high 为 None（旧 boot 未记）或等于 low 时退化为恒定线性恢复。"""
    if hours <= 0:
        return value
    if high is None or abs(low - high) < 1e-9:
        return value + low * hours
    b = (low - high) / 100.0
    v_star = low / b
    return v_star - (v_star - value) * math.exp(-b * hours)


def _slept(value: float, gain: float, cap: float) -> float:
    return max(value, min(cap, value + gain))


def _ramp(base: float, ramp: float, start: float, hours: float) -> float:
    """∫ base·(1 + t/ramp) dt，t 从 start 到 start + hours。"""
    return base * (hours + (start * hours + hours * hours / 2) / ramp)


def _clamp(f: Feel) -> Feel:
    return replace(f, vigor=min(100.0, max(0.0, f.vigor)), energy=min(100.0, max(0.0, f.energy)))


# ---- 阶段线（框架图"阶段线，先大体画一画"）----

VIGOR_STAGES = ("撑不住了", "很累", "有点累", "舒服", "歇够了", "待不住", "歇不住了")
ENERGY_STAGES = ("睁不开眼了", "很困", "有点困", "舒服", "有点多", "太多", "睡不着了")
MARGIN_STAGES = ("装满了", "很乱", "有点乱", "清醒")


def stage(value: float, names: tuple[str, ...]) -> str:
    """0 到头、0–20、20–40、40–60、60–80、80–100、100 到头（体力、精力）。"""
    if value <= 0:
        return names[0]
    if value >= 100:
        return names[6]
    return names[1 + min(4, int(value // 20))]


def tier(value: float) -> int:
    return max(0, min(4, int(value // 20))) - 2


@dataclass(frozen=True)
class BodyState:
    vigor_tier: int = 0
    energy_tier: int = 0

    @property
    def low_level(self) -> int:
        return max(0, -self.vigor_tier, -self.energy_tier)

    @property
    def high_level(self) -> int:
        return 0 if self.low_level else max(0, self.vigor_tier, self.energy_tier)


def body_state(f: Feel) -> BodyState:
    return BodyState(tier(f.vigor), tier(f.energy)) if f.on else BodyState()


def state_brief(f: Feel) -> str:
    state = body_state(f)
    parts = []
    if state.vigor_tier:
        parts.append("体力" + stage(f.vigor, VIGOR_STAGES))
    if state.energy_tier:
        parts.append("精力" + stage(f.energy, ENERGY_STAGES))
    return "、".join(parts)


def margin(ctx_tokens: int, ctx_bytes: int = 0) -> float:
    """脑子的余量（0 到 100）：上一轮眼前占了多少。字按 config.CTX_FORCE 算满，带着的图按 config.CTX_FORCE_BYTES 算满，
    哪样更满算哪样。"""
    return max(0.0, 100.0 * (1 - max(ctx_tokens / config.CTX_FORCE, ctx_bytes / config.CTX_FORCE_BYTES)))


def margin_stage(value: float) -> str:
    if value <= 0:
        return MARGIN_STAGES[0]
    if value < 20:
        return MARGIN_STAGES[1]
    if value < 40:
        return MARGIN_STAGES[2]
    return MARGIN_STAGES[3]


def forced(f: Feel, ctx_tokens: int, ctx_bytes: int = 0) -> str | None:
    """到头了身体强制什么：rest 强制歇、sleep 强制睡、up 强制回神或醒、tidy 强制整理。没有就是 None。
    精力到 0 比体力到 0 先：困到头了，先睡。"""
    if not f.on:
        return None
    if f.mode == AWAKE:
        if f.energy <= 0:
            return SLEEP
        if f.vigor <= 0:
            return REST
        if margin(ctx_tokens, ctx_bytes) <= 0:
            return "tidy"
    elif f.mode == REST and f.energy <= 0:
        return SLEEP  # 歇只回体力：歇着时精力到头，身体直接让她睡
    elif f.mode == REST and f.vigor >= 100:
        return "up"
    elif f.mode == SLEEP and slept_enough(f):
        return "up"  # 睡够了：两根都到了睡觉能回到的头
    return None


def slept_enough(f: Feel) -> bool:
    """体力、精力都到了睡觉能回到的头（FEEL_SLEEP_CAP）：再睡哪一根都不涨了：睡够了，睡着的话就醒。"""
    return f.vigor >= f.rates.sleep_cap and f.energy >= f.rates.sleep_cap


def stages(f: Feel, ctx_tokens: int, ctx_bytes: int = 0) -> tuple[str, str, str]:
    """监视器显示的三根指针粗档。"""
    return (stage(f.vigor, VIGOR_STAGES), stage(f.energy, ENERGY_STAGES), margin_stage(margin(ctx_tokens, ctx_bytes)))


_ENDED = {REST: "体力到头，身体强制歇", SLEEP: "精力到头，身体强制睡", "tidy": "脑子的余量用光了，身体强制整理"}


def recent_ends(f: Feel) -> str:
    """判病了没有用的材料：最近几次到头，新的在前；每次几点、那时的数，结束时的数。"""
    if not f.ends:
        return "之前没到过头。"
    lines = []
    for x in reversed(f.ends):
        line = f"{_when(x.at)} {_ENDED.get(x.what, x.what)}（体力 {round(x.vigor)}，精力 {round(x.energy)}）"
        if x.over_at is None:
            line += "，还没结束"
        else:
            line += f"，{_when(x.over_at)} 结束（体力 {round(x.over_vigor)}，精力 {round(x.over_energy)}）"
        lines.append(line)
    return "\n".join(lines)


def _when(t: datetime) -> str:
    return f"{t.astimezone(config.LIFE_TZ):%m-%d %H:%M}"


# ---- 报给她的细粒度感受（感受在前，数值作轻补充在后；严守不借器官、不定心情、不劝行动）----
# 每项是 (上限不含, 感受)；<= 0 用首项，>= 100 用末项，区间边界与 20 分大档严格对齐。

_VIGOR_ZERO = "累到头了，一点也撑不住了"
_VIGOR_FULL = "满到头了，彻底歇不住了"
_VIGOR_FEEL = (
    (10, "累得发空，念头都快拖不动，随时会撑不住"),
    (20, "已经很累了，做什么都有些费劲、发沉"),
    (30, "累意明显上来了，做事开始拖沓发沉，再忙一阵就快很累了"),
    (40, "开始泛起一点累，还能顺畅做事，只是不如刚才轻快"),
    (46, "还算轻快，只是隐隐带了一点消耗感"),
    (55, "轻快顺手，正舒服"),
    (60, "劲头充沛，舒服偏满，做事很有余力"),
    (70, "缓够了，手头轻快，不太想继续闲着"),
    (80, "养得很足，攒着不少劲，有点闲不住"),
    (90, "闲过头了，隐隐发紧，开始待不住"),
    (100, "满得发胀，快歇不住了"),
)

_ENERGY_ZERO = "困到头了，彻底睁不开眼了"
_ENERGY_FULL = "精神满到头了，彻底睡不着了"
_ENERGY_FEEL = (
    (10, "困意压得很重，几乎撑不住、随时要睡过去"),
    (20, "已经很困了，精神直往下坠，快顶不住了"),
    (30, "困意压上来一层，精神有点发钝，离很困不远了"),
    (40, "隐隐有了点困意，精神略微放慢，还能接着清醒"),
    (46, "精神还算稳，只是微微往下沉了一点"),
    (55, "精神稳当清亮，不困也不胀"),
    (60, "精神很足，清亮亮地偏满一点"),
    (70, "精神有点多，醒得很透，离困还早"),
    (80, "精神挺满，透亮得完全没有睡意"),
    (90, "精神太多了，浮着一层收不住的劲"),
    (100, "精神满得发紧，怎么都沉不下来"),
)

_TIDY_URGE = "脑子里已经堆了不少前面的事，好想趁这会儿闲着好好整理一番"
_MARGIN_ZERO = "脑子装满了，一点都塞不进去了"
_MARGIN_FEEL = (  # 余量掉到 40 以下、脑子开始乱了才有感觉；没乱就不提
    (10, "脑子挤得发沉，线头快理不清，马上就要装满了"),
    (20, "脑子已经很乱了，塞得很满，念头转得发滞"),
    (30, "脑子明显发乱了，眼前的细节越堆越多"),
    (40, "脑子开始有点发散，装的东西渐渐多了起来"),
    (101, ""),
)


def _sense(value: float, bands: tuple[tuple[int, str], ...], zero: str, full: str | None = None) -> str:
    if value <= 0:
        return zero
    if full is not None and value >= 100:
        return full
    for upper, text in bands:
        if value < upper:
            return text
    return bands[-1][1]


def summary(f: Feel, ctx_tokens: int, ctx_bytes: int = 0) -> str:
    """给判断接口（判病了没有）用的客观摘要：精确数加粗档，不混进报给她的体感写法。"""
    m = margin(ctx_tokens, ctx_bytes)
    return (f"体力 {round(f.vigor)}，{stage(f.vigor, VIGOR_STAGES)}；"
            f"精力 {round(f.energy)}，{stage(f.energy, ENERGY_STAGES)}；"
            f"脑子的余量 {round(m)}，{margin_stage(m)}")


def senses(f: Feel, ctx_tokens: int, ctx_bytes: int = 0) -> tuple[str, str, str]:
    """三段不带数值的体感，话术变化时随下一份刺激报一次。脑子没乱时第三段是空的。"""
    m = margin(ctx_tokens, ctx_bytes)
    v_text = _sense(f.vigor, _VIGOR_FEEL, _VIGOR_ZERO, _VIGOR_FULL)
    e_text = _sense(f.energy, _ENERGY_FEEL, _ENERGY_ZERO, _ENERGY_FULL)
    m_text = _sense(m, _MARGIN_FEEL, _MARGIN_ZERO)
    return v_text, e_text, m_text


def tidy_urge(ctx_tokens: int) -> str:
    """闲下来时想整理的感觉：这一段攒过了 config.TIDY_URGE_TOKENS 才有，没到就是空的。"""
    return _TIDY_URGE if ctx_tokens > config.TIDY_URGE_TOKENS else ""


def report(f: Feel, ctx_tokens: int, ctx_bytes: int = 0) -> str:
    """报给她的那一行：细粒度体感在前，数值作为轻补充在后。心情是她自己的，身体不替她定。"""
    m = margin(ctx_tokens, ctx_bytes)
    v_text, e_text, m_text = senses(f, ctx_tokens, ctx_bytes)
    line = f"{v_text}（体力 {round(f.vigor)}）；{e_text}（精力 {round(f.energy)}）"
    return line + (f"；{m_text}（余量 {round(m)}）" if m_text else "")


# 这一阵费了多少体力：（上限不含, 说法）
_SPENT = ((1, "这一阵没怎么费体力"), (5, "这一阵费了一点体力"), (10, "这一阵费了不少体力"), (math.inf, "这一阵费了很多体力"))
_SPENT_TALK = "想事情、说话"


def spent_line(f: Feel, *, small: bool = True) -> str:
    """这一阵费了多少体力、费得最多的是哪件事（占到六成才说大半：一轮里夹着几件事时整轮记在一件上，留点余地）。没费过是空的；small=False：不到第一档也不说。"""
    total = sum(v for _, v in f.spent)
    if total <= 0 or (not small and total < _SPENT[0][0]):
        return ""
    line = next(text for upper, text in _SPENT if total < upper)
    if total < _SPENT[0][0]:
        return line
    what, most = max(f.spent, key=lambda x: x[1])
    return f"{line}，{'大半' if most >= 0.6 * total else '最多的'}是{what or _SPENT_TALK}"
