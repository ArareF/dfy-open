"""三根指针（dfy/core/feel.py）：体力、精力是天平上的指针，余量是单向的条。"""

from dataclasses import asdict, replace
from datetime import timedelta

import pytest

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core import feel
from dfy.core.feel import ENERGY_STAGES, VIGOR_STAGES, advance, forced, stage
from dfy.events import EventLog
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.state import fold

from .conftest import DAY


@pytest.fixture
def rec():
    log = EventLog(":memory:")
    yield Recorder(log, SimClock(local(DAY, "08:00")))
    log.close()


def later(rec, **kw):
    rec.clock.wait_until(rec.clock.now() + timedelta(**kw), None)


def boot(rec, **rates):
    """照真的启动那样记：带着 config 里现在的率（rates 给的几个另算）。"""
    rec(ev.BOOT, {"downtime_seconds": None, "activity": None, "body": config.CORE_BODY,
                  "feel": asdict(replace(feel.now_rates(), **rates))})


def turn(rec, prompt, out, pics=None, **extra):
    rec(ev.TURN, {"content": "", "reasoning": "", "tool_calls": [], "prompt_tokens": prompt, "output_tokens": out}
        | ({} if pics is None else {"image_bytes": 0, "image_tokens": pics}) | extra)


def spend(rec, usd):
    rec(ev.MODEL_CALL, {"role": "awake", "provider": "deepseek", "model": "x", "ok": True, "cost": usd})


def test_old_archive_stays_off(rec):
    """旧档案里没开过：指针不动，也不强制。"""
    rec(ev.BOOT, {"downtime_seconds": None, "activity": None, "body": "awake"})
    turn(rec, 100_000, 5_000)
    spend(rec, 3.0)
    f = rec.state.feel
    assert not f.on and (f.vigor, f.energy) == (50, 50)
    assert forced(f, 10**9) is None


def test_core_boot_starts_comfortable(rec):
    boot(rec)
    f = rec.state.feel
    assert f.on and (f.vigor, f.energy) == (50, 50) and f.mode == feel.AWAKE
    assert f.big_sleep_at == rec.clock.now()


@pytest.mark.parametrize("restart", (True, False))
def test_context_reset_clears_text_and_image_counts(rec, restart):
    boot(rec)
    turn(rec, 40_000, 0, pics=3_000)
    if restart:
        boot(rec)
    else:
        rec(ev.SESSION_START, {"kind": "wake", "system": "", "tools": "", "tool_names": []})

    assert rec.state.feel.seen is None and rec.state.feel.seen_pics is None


@pytest.mark.parametrize(("kind", "payload"), (
    (ev.ACT, {"act": "up", "why": "woke"}),
    (ev.SESSION_START, {"kind": "core", "system": "", "tools": ""}),
    (ev.SESSION_END, {"why": "tidy"}),
))
def test_ending_a_tidy_clears_its_turn_count(rec, kind, payload):
    boot(rec)
    rec(ev.ACT, {"act": "tidy", "why": "self"})
    turn(rec, 1000, 0)
    assert rec.state.tidy_turns == 1

    rec(kind, payload)

    assert rec.state.tidy is None and rec.state.tidy_turns == 0


def test_vigor_drops_by_new_tokens(rec):
    boot(rec)
    rec(ev.SESSION_START, {"kind": "wake", "system": "", "tools": "", "tool_names": []})
    turn(rec, 40_000, 2_000)  # 会话第一轮：整段读进来的不算，只算她写的
    v1 = rec.state.feel.vigor
    assert v1 == pytest.approx(50 - 2 * config.FEEL_VIGOR_PER_KTOKEN)
    turn(rec, 52_000, 1_000)  # 眼前多了 52000 - 42000 = 10000，加她写的 1000
    assert rec.state.feel.vigor == pytest.approx(v1 - 11 * config.FEEL_VIGOR_PER_KTOKEN)


def test_big_tidy_while_asleep_does_not_drop_vigor(rec):
    """睡着时做的不掉体力，同精力（11-29 他定）：大睡那次整理在醒来前做，是睡的一部分；起来以后照常算。"""
    boot(rec)
    rec(ev.SESSION_START, {"kind": "wake", "system": "", "tools": "", "tool_names": []})
    turn(rec, 40_000, 0)
    rec(ev.ACT, {"act": "sleep", "minutes": 480, "why": "self"})
    rec(ev.ACT, {"act": "tidy", "why": "big"})
    turn(rec, 56_000, 2_000)
    assert rec.state.feel.vigor == 50
    rec(ev.ACT, {"act": "up", "why": "done"})
    turn(rec, 59_000, 1_000)  # 起来了：多了 59000 - 58000 = 1000，加她写的 1000
    assert rec.state.feel.vigor == pytest.approx(50 - 2 * config.FEEL_VIGOR_PER_KTOKEN)


def test_pictures_drop_vigor_at_their_own_rate(rec):
    """新读的里面图占的那部分按图的率算（11-23 他定）：图在模型那边是固定的数，一张主图和读一千五百字一个价，
    通话里每一轮都带图。图占多少是身体发给模型时估的，跟着这一轮记（image_tokens，眼前所有图的总数）。"""
    word, pic = config.FEEL_VIGOR_PER_KTOKEN / 1000, config.FEEL_VIGOR_PER_KTOKEN_IMAGE / 1000
    assert 0 <= pic < word
    boot(rec)
    rec(ev.SESSION_START, {"kind": "wake", "system": "", "tools": "", "tool_names": []})
    turn(rec, 40_000, 0, pics=3_000)  # 会话第一轮：整段读进来的不算，图也一样
    assert rec.state.feel.vigor == 50
    turn(rec, 41_100, 200, pics=4_000)  # 多了 1100：一张图 1000，字 100；她写了 200
    v1 = rec.state.feel.vigor
    assert v1 == pytest.approx(50 - 1000 * pic - 300 * word)
    turn(rec, 41_800, 0, pics=4_000)  # 没有新图：都按字算
    v2 = rec.state.feel.vigor
    assert v2 == pytest.approx(v1 - 500 * word)
    turn(rec, 42_000, 0, pics=5_000)  # 估的比这一轮新读的还多：最多把新读的都当图
    assert rec.state.feel.vigor == pytest.approx(v2 - 200 * pic)


def test_written_scenes_drop_vigor_like_pictures(rec):
    """面对面时替她写的画面和声音的字（stimulus 的 sensed，字数）照图的率算（11-28 他定）：下一轮新读的里面扣出来，
    折成 token 用 FEEL_SENSED_TOKENS_PER_CHAR；最多把新读的都当看见的；读过就清，不带到再下一轮。"""
    word, pic = config.FEEL_VIGOR_PER_KTOKEN / 1000, config.FEEL_VIGOR_PER_KTOKEN_IMAGE / 1000
    per_char = config.FEEL_SENSED_TOKENS_PER_CHAR
    boot(rec)
    rec(ev.SESSION_START, {"kind": "wake", "system": "", "tools": "", "tool_names": []})
    turn(rec, 40_000, 0, pics=0)
    rec(ev.STIMULUS, {"text": "画面", "took": [], "sensed": 1000})
    turn(rec, 41_000, 100, pics=0)  # 新读 1000，其中画面写的字约 650 token
    v1 = rec.state.feel.vigor
    seen = round(1000 * per_char)
    assert v1 == pytest.approx(50 - seen * pic - (1000 - seen + 100) * word)
    turn(rec, 41_600, 0, pics=0)  # 读过了：这一轮都按字算
    v2 = rec.state.feel.vigor
    assert v2 == pytest.approx(v1 - 500 * word)
    rec(ev.STIMULUS, {"text": "画面", "took": [], "sensed": 10_000})
    turn(rec, 41_900, 0, pics=0)  # 比新读的还多：最多都当看见的
    assert rec.state.feel.vigor == pytest.approx(v2 - 300 * pic)
    assert rec.state.feel.sensed == 0


def test_unmeasured_pictures_count_as_words(rec):
    """没量过图的那几轮（旧档案、图只留一句话时）全按字算；刚开始量的那一轮也是：之前带着多少图不知道。"""
    word = config.FEEL_VIGOR_PER_KTOKEN / 1000
    boot(rec)
    rec(ev.SESSION_START, {"kind": "wake", "system": "", "tools": "", "tool_names": []})
    turn(rec, 40_000, 0)
    turn(rec, 41_000, 0)
    turn(rec, 42_000, 0, pics=30_000)
    assert rec.state.feel.vigor == pytest.approx(50 - 2000 * word)
    turn(rec, 43_000, 0)  # 图只留一句话了：量不出来
    turn(rec, 44_000, 0, pics=1_000)
    assert rec.state.feel.vigor == pytest.approx(50 - 4000 * word)


def test_only_her_own_tokens_drop_vigor(rec):
    """体力只算她自己读和想的 token（11-22 他定）。身体替她看图、替她听声音、判叫不叫、写画面用的是别家模型，
    它们的 token 不算：和她的不是一个单位（同一张图 Sonnet 算一万个、她自己看算九百多个），写回来的字她读的时候已经算了。"""
    boot(rec)
    rec(ev.MODEL_CALL, {"role": "look", "provider": "anthropic", "model": "x", "ok": True, "cost": 0,
                        "input_tokens": 9_000, "output_tokens": 1_000})
    rec(ev.MODEL_CALL, {"role": "perceive", "provider": "google", "model": "x", "ok": True, "cost": 0,
                        "input_tokens": 9_000, "output_tokens": 1_000})
    for what in ("write_sound", "write_picture", "important", "to_her"):
        rec(ev.RELAY, {"what": what, "cost": 0, "tokens": 5_000, "calls": []})
    assert rec.state.feel.vigor == 50


def test_spending_lowers_energy_except_asleep(rec):
    boot(rec)
    spend(rec, 0.5)
    e1 = rec.state.feel.energy
    assert e1 == pytest.approx(50 - 0.5 * config.FEEL_ENERGY_PER_USD)
    rec(ev.ACT, {"act": "sleep", "minutes": 480, "why": "self"})
    spend(rec, 0.5)  # 睡着时整理花的钱不算（11-16 他定）
    assert rec.state.feel.energy == pytest.approx(e1)


def test_energy_brain_only_ignores_other_spending_and_keeps_old_boots(rec):
    """12-19：旧 boot 没记 energy_brain_only 时照旧全量扣精力；新 boot 只扣大脑（ev.MODEL_CALL 且 role=awake）。"""
    rec(ev.BOOT, {"downtime_seconds": None, "activity": None, "body": config.CORE_BODY,
                  "feel": {"energy_per_usd": 10.0}})
    rec(ev.DRAW, {"cost": 0.5})
    assert rec.state.feel.energy == pytest.approx(45.0)
    boot(rec, energy_per_usd=10.0, energy_brain_only=True)
    spent_before = rec.state.spent_today
    rec(ev.MODEL_CALL, {"role": "hand", "provider": "deepseek", "model": "x", "ok": True, "cost": 0.2})
    rec(ev.MODEL_CALL, {"role": "look", "provider": "gemini", "model": "x", "ok": True, "cost": 0.3})
    rec(ev.DRAW, {"cost": 0.5})
    rec(ev.COMPOSE, {"cost": 0.4})
    rec(ev.RELAY, {"what": "write_sound", "cost": 0.2, "calls": []})
    rec(ev.PLUGIN_IO, {"cost": 0.1})
    rec(ev.HELPER, {"op": "step", "cost": 0.2})
    rec(ev.LISTEN, {"cost": 0.1})
    rec(ev.WATCH_SOUND, {"cost": 0.1})
    assert rec.state.spent_today == pytest.approx(spent_before + 2.1)
    assert rec.state.feel.energy == pytest.approx(45.0)
    spend(rec, 0.5)
    assert rec.state.feel.energy == pytest.approx(40.0)
    assert fold(rec.log.all()) == rec.state


def test_a_changed_rate_only_counts_from_the_next_boot(rec):
    """率改了只往后算：每次启动把当时的率记进 boot，以前的日子照当时的率，不重算
    （11-28：每美元从 12 改成 21，重启时几天的钱都按 21 补扣，精力从 41 掉到 1）。"""
    boot(rec, energy_per_usd=2.0, vigor_rest_per_hour=10.0, vigor_rest_high_per_hour=None,
         vigor_rest_ramp_minutes=0.0, energy_rest_per_hour=0.0)
    spend(rec, 3.0)
    rec(ev.ACT, {"act": "rest", "minutes": 600, "why": "self"})
    later(rec, hours=1)
    boot(rec, energy_per_usd=5.0, vigor_rest_per_hour=20.0, vigor_rest_high_per_hour=None,
         vigor_rest_ramp_minutes=0.0, energy_rest_per_hour=0.0)
    f = rec.state.feel
    assert (f.vigor, f.energy) == pytest.approx((50 + 10, 50 - 3 * 2))  # 启动之前歇的那一小时照旧的率回
    later(rec, hours=1)
    rec(ev.ACT, {"act": "up", "why": "done"})
    spend(rec, 1.0)
    f = rec.state.feel
    assert (f.vigor, f.energy) == pytest.approx((60 + 20, 44 - 1 * 5))  # 之后的照新的；之前花的 3 美元不补扣
    assert fold(rec.log.all()) == rec.state


def test_pre_fast_charge_boot_keeps_constant_vigor_rates(rec):
    """12-07 之前记了旧 12 个率、没记 vigor_*_high_per_hour 的 boot 退化回原恒定线性恢复，历史零重算。"""
    old_12 = {
        "vigor_per_ktoken": 0.47, "vigor_per_ktoken_image": 0.0, "sensed_tokens_per_char": 0.65,
        "vigor_rest_per_hour": 15.0, "vigor_sleep_per_hour": 9.0, "sleep_cap": 75.0,
        "energy_per_usd": 21.0, "energy_drift_per_hour": 1.5, "energy_drift_ramp_hours": 12.0,
        "energy_sleep_per_hour": 2.3, "energy_sleep_ramp_hours": 3.0, "energy_rest_per_hour": 0.0,
    }
    rec(ev.BOOT, {"downtime_seconds": None, "activity": None, "body": config.CORE_BODY, "feel": old_12})
    rec(ev.FEEL_SET, {"vigor": 20.0, "who": "测试", "reason": "低体力起点"})
    rec(ev.ACT, {"act": "rest", "minutes": 60, "why": "self"})
    later(rec, hours=1)
    assert advance(rec.state.feel, rec.clock.now()).vigor == pytest.approx(35.0)
    rec(ev.ACT, {"act": "sleep", "minutes": 60, "why": "self"})
    later(rec, hours=1)
    assert advance(rec.state.feel, rec.clock.now()).vigor == pytest.approx(44.0)


def test_boots_from_before_rates_were_recorded_keep_the_old_set(rec, monkeypatch):
    """没记率的旧 boot 照开始记之前那一套算（feel.Rates 的默认值），config 改成什么都不影响它们。"""
    monkeypatch.setattr(config, "FEEL_ENERGY_PER_USD", 99.0)
    rec(ev.BOOT, {"downtime_seconds": None, "activity": None, "body": config.CORE_BODY})
    spend(rec, 2.0)
    old = feel.Rates().energy_per_usd
    assert rec.state.feel.rates == feel.Rates() and rec.state.feel.energy == pytest.approx(50 - 2 * old)
    boot(rec)  # 这次记了：从这儿起照 config 里现在的
    spend(rec, 0.1)
    assert rec.state.feel.energy == pytest.approx(50 - 2 * old - 0.1 * 99.0)


def test_every_rate_in_config_is_recorded():
    """config 的每个 FEEL_ 率都跟着 boot 记（FEEL_BIG_SLEEP_MINUTES 不是率：睡没睡够三小时是当场定的，结果记成事件）。"""
    names = {f"FEEL_{k.upper()}" for k in asdict(feel.Rates())}
    assert names == {k for k in vars(config) if k.startswith("FEEL_")} - {"FEEL_BIG_SLEEP_MINUTES"}


def test_energy_drifts_faster_the_longer_since_big_sleep(rec):
    boot(rec)
    f0 = rec.state.feel
    t0 = f0.at
    first = f0.energy - advance(f0, t0 + timedelta(hours=1)).energy
    tenth = advance(f0, t0 + timedelta(hours=9)).energy - advance(f0, t0 + timedelta(hours=10)).energy
    assert 0 < first < tenth


def test_sleep_brings_both_back_to_its_cap_and_no_further(rec):
    # 睡觉最多回到 FEEL_SLEEP_CAP（11-22 他定）：到了就不再涨；两根都到了就是睡够了，该醒了
    boot(rec)
    rec(ev.ACT, {"act": "sleep", "minutes": 900, "why": "self"})
    start = rec.state.feel
    night = advance(start, rec.clock.now() + timedelta(hours=8))
    assert night.energy == night.vigor == config.FEEL_SLEEP_CAP
    assert advance(start, rec.clock.now() + timedelta(hours=15)).energy == config.FEEL_SLEEP_CAP
    assert forced(night, 0) == "up"
    assert forced(replace(night, vigor=config.FEEL_SLEEP_CAP - 1), 0) is None  # 只到了一根：接着睡
    assert forced(replace(night, energy=config.FEEL_SLEEP_CAP - 1), 0) is None
    # 睡前已经高过上限的不往回拉；分几段推和一次推到是一样的
    high = replace(start, vigor=90.0, energy=80.0)
    later_ = advance(high, rec.clock.now() + timedelta(hours=3))
    assert (later_.vigor, later_.energy) == (90.0, 80.0)
    low = replace(start, vigor=10.0, energy=10.0)
    whole = advance(low, rec.clock.now() + timedelta(hours=2))
    parts = advance(advance(low, rec.clock.now() + timedelta(minutes=40)), rec.clock.now() + timedelta(hours=2))
    assert (whole.vigor, whole.energy) == pytest.approx((parts.vigor, parts.energy))
    assert whole.vigor == pytest.approx(feel.sleep_vigor(10.0, 2.0, low.rates))
    assert whole.vigor < config.FEEL_SLEEP_CAP
    six = advance(low, rec.clock.now() + timedelta(hours=6))
    assert six.vigor == config.FEEL_SLEEP_CAP and six.energy < config.FEEL_SLEEP_CAP


def test_rest_brings_vigor_back_until_forced_up(rec):
    boot(rec)
    rec(ev.ACT, {"act": "rest", "minutes": 600, "why": "self"})
    f = advance(rec.state.feel, rec.clock.now() + timedelta(minutes=30))
    eff = (30.0 - config.FEEL_VIGOR_REST_RAMP_MINUTES / 2) / 60.0  # 提速那段只顶一半
    assert f.vigor == pytest.approx(feel.rest_vigor(50.0, eff, f.rates))
    assert forced(f, 0) is None
    assert stage(advance(f, rec.clock.now() + timedelta(hours=1)).vigor, VIGOR_STAGES) == "歇够了"
    full = advance(rec.state.feel, rec.clock.now() + timedelta(hours=7))
    assert full.vigor == 100 and forced(full, 0) == "up"  # 体力回满：强制回神


def test_fast_charge_recovers_faster_at_low_vigor_and_sleep_beats_rest(rec):
    """体力按当前电量快充：越低回越快、越高越慢，任意切分零误差，且睡觉比歇着回得更快。"""
    boot(rec)
    r = rec.state.feel.rates
    t0 = rec.clock.now()
    rec(ev.ACT, {"act": "rest", "minutes": 180, "why": "self"})
    resting = rec.state.feel
    g_low = advance(replace(resting, vigor=15.0), t0 + timedelta(minutes=30)).vigor - 15.0
    g_mid = advance(replace(resting, vigor=50.0), t0 + timedelta(minutes=30)).vigor - 50.0
    g_high = advance(replace(resting, vigor=75.0), t0 + timedelta(minutes=30)).vigor - 75.0
    assert g_low > g_mid > g_high > 0
    # 任意切分与整段严格一致（天然防碎片刷快充）
    whole = advance(replace(resting, vigor=15.0), t0 + timedelta(hours=1)).vigor
    p1 = advance(replace(resting, vigor=15.0), t0 + timedelta(minutes=10))
    p2 = advance(p1, t0 + timedelta(minutes=30))
    p3 = advance(p2, t0 + timedelta(hours=1)).vigor
    assert whole == pytest.approx(p3)
    # 同样从低体力起，睡觉比歇着更解乏
    sleeping = replace(resting, mode=feel.SLEEP, vigor=15.0)
    g_sleep = advance(sleeping, t0 + timedelta(minutes=30)).vigor - 15.0
    assert g_sleep > g_low and g_sleep == pytest.approx(feel.sleep_vigor(15.0, 0.5, r) - 15.0)


def test_sleep_recovers_faster_the_longer_she_sleeps(rec):
    boot(rec)
    rec(ev.ACT, {"act": "sleep", "minutes": 480, "why": "self"})
    f0, t0 = rec.state.feel, rec.clock.now()
    first = advance(f0, t0 + timedelta(hours=1)).energy - f0.energy
    fourth = advance(f0, t0 + timedelta(hours=4)).energy - advance(f0, t0 + timedelta(hours=3)).energy
    assert 0 < first < fourth


def test_only_a_finished_big_tidy_resets_the_clock(rec):
    boot(rec)
    start = rec.state.feel.big_sleep_at
    later(rec, hours=6)
    rec(ev.ACT, {"act": "sleep", "minutes": 30, "why": "self"})
    later(rec, minutes=30)
    rec(ev.ACT, {"act": "up", "why": "done"})
    assert rec.state.feel.big_sleep_at == start  # 小睡不把它拨回去（11-16 他定）
    later(rec, hours=2)
    rec(ev.ACT, {"act": "sleep", "minutes": 480, "why": "self"})
    later(rec, minutes=config.FEEL_BIG_SLEEP_MINUTES + 60)
    rec(ev.ACT, {"act": "up", "why": "crisis"})
    assert rec.state.feel.big_sleep_at == start  # 睡够了却被危机叫醒、整理没做：也不拨回去（11-18 他定）
    later(rec, hours=1)
    rec(ev.ACT, {"act": "sleep", "minutes": 480, "why": "self"})
    later(rec, minutes=config.FEEL_BIG_SLEEP_MINUTES)
    rec(ev.ACT, {"act": "tidy", "why": "big"})
    later(rec, minutes=20)
    rec(ev.MEMORY_TIDY, {"since_seq": 0, "by": "tidy"})
    rec(ev.ACT, {"act": "up", "why": "done"})
    assert rec.state.feel.big_sleep_at == rec.clock.now()


def test_each_time_at_an_end_is_kept_with_its_numbers(rec):
    """身体每强制一次记一次到头：几点、强制了什么、那时的数；结束时（起来、又被强制、整理完开新一段）再记一次数。"""
    boot(rec)
    assert feel.recent_ends(rec.state.feel) == "之前没到过头。"
    rec(ev.ACT, {"act": "rest", "minutes": 30, "why": "forced"})
    later(rec, minutes=30)
    rec(ev.ACT, {"act": "up", "why": "done"})
    later(rec, hours=1)
    rec(ev.ACT, {"act": "sleep", "minutes": 480, "why": "forced"})
    later(rec, hours=1)
    rec(ev.ACT, {"act": "tidy", "why": "forced"})  # 没起来就又被强制：上一次算在这一刻结束
    rec(ev.SESSION_START, {"kind": "tidy", "system": "", "tools": "", "tool_names": []})
    rest, slept, tidy = rec.state.feel.ends
    r = rec.state.feel.rates
    v_rest = feel.rest_vigor(50.0, 0.5, r)
    v_sleep = min(config.FEEL_SLEEP_CAP, feel.sleep_vigor(v_rest, 1.0, r))
    assert (rest.what, rest.over_vigor) == ("rest", pytest.approx(v_rest))
    assert slept.over_at == tidy.at and tidy.over_at == tidy.at
    lines = feel.recent_ends(rec.state.feel).splitlines()
    assert " 10:30 脑子的余量用光了，身体强制整理（" in lines[0]  # 新的在前
    assert " 09:30 精力到头，身体强制睡（" in lines[1] and lines[1].endswith(
        f" 10:30 结束（体力 {round(v_sleep)}，"
        f"精力 {round(slept.energy + config.FEEL_ENERGY_SLEEP_PER_HOUR * (1 + 1 / (2 * config.FEEL_ENERGY_SLEEP_RAMP_HOURS)))}）")
    assert " 08:00 体力到头，身体强制歇（体力 50，精力 50），" in lines[2] and lines[2].endswith(
        f" 08:30 结束（体力 {round(v_rest)}，精力 50）")
    for _ in range(config.SICK_ENDS):
        rec(ev.ACT, {"act": "rest", "minutes": 30, "why": "forced"})
    assert len(rec.state.feel.ends) == config.SICK_ENDS and rec.state.feel.ends[-1].over_at is None
    assert feel.recent_ends(rec.state.feel).splitlines()[0].endswith("还没结束")


def test_forced_ends():
    on = feel.Feel(on=True, rates=feel.now_rates())
    assert forced(replace(on, energy=0, vigor=0), 0) == feel.SLEEP  # 困到头了先睡
    assert forced(replace(on, vigor=0), 0) == feel.REST
    assert forced(on, config.CTX_FORCE) == "tidy"
    assert forced(on, 0, config.CTX_FORCE_BYTES) == "tidy"  # 带着的图太重也是脑子满了
    assert forced(replace(on, mode=feel.SLEEP, energy=100, vigor=config.FEEL_SLEEP_CAP), 0) == "up"
    assert forced(replace(on, mode=feel.REST, vigor=100), 0) == "up"
    assert forced(on, 0) is None


@pytest.mark.parametrize("value, vigor, energy", [
    (0, "撑不住了", "睁不开眼了"), (10, "很累", "很困"), (30, "有点累", "有点困"), (50, "舒服", "舒服"),
    (70, "歇够了", "有点多"), (90, "待不住", "太多"), (100, "歇不住了", "睡不着了"),
])
def test_stage_lines(value, vigor, energy):
    assert stage(value, VIGOR_STAGES) == vigor and stage(value, ENERGY_STAGES) == energy


def test_senses_change_within_one_vigor_stage():
    before = feel.Feel(on=True, vigor=39, energy=50)
    after = replace(before, vigor=29)
    assert feel.stages(before, 0)[0] == feel.stages(after, 0)[0] == "有点累"
    for f, phrase in ((before, "开始泛起一点累，还能顺畅做事，只是不如刚才轻快"),
                      (after, "累意明显上来了，做事开始拖沓发沉，再忙一阵就快很累了")):
        assert feel.senses(f, 0) == (phrase, "精神稳当清亮，不困也不胀", "")
        assert feel.report(f, 0) == (f"{phrase}（体力 {f.vigor}）；精神稳当清亮，不困也不胀（精力 50）")


def test_report_and_margin():
    on = feel.Feel(on=True, vigor=38.4, energy=71)
    assert "脑子" not in feel.report(on, config.CTX_FORCE * 6 // 10)  # 没乱：不提脑子，也不报数
    line = feel.report(on, config.CTX_FORCE * 7 // 10)
    parts = line.split("；")
    assert len(parts) == 3
    assert parts[0].endswith("（体力 38）") and not parts[0].startswith("体力")
    assert parts[1].endswith("（精力 71）") and not parts[1].startswith("精力")
    assert parts[2].endswith("（余量 30）") and "脑子" in parts[2]
    # 同一 20 分粗档内也能区分轻重（感受更精细）
    assert feel.report(replace(on, vigor=23), 0).split("；")[0] != feel.report(replace(on, vigor=38), 0).split("；")[0]
    assert feel.report(replace(on, energy=42), 0).split("；")[1] != feel.report(replace(on, energy=52), 0).split("；")[1]
    # 判病接口用的客观摘要保持原报数加粗档格式
    assert feel.summary(on, config.CTX_FORCE // 2) == "体力 38，有点累；精力 71，有点多；脑子的余量 50，清醒"
    assert feel.margin_stage(feel.margin(int(config.CTX_FORCE * 0.9))) == "很乱"
    # 字和带着的图，哪样更满算哪样
    assert feel.margin(config.CTX_FORCE // 2, config.CTX_FORCE_BYTES * 9 // 10) == pytest.approx(10)
    assert feel.margin(config.CTX_FORCE // 2, config.CTX_FORCE_BYTES // 10) == pytest.approx(50)
    assert feel.report(on, 0, config.CTX_FORCE_BYTES).endswith("脑子装满了，一点都塞不进去了（余量 0）")
    assert feel.summary(on, 0, config.CTX_FORCE_BYTES).endswith("脑子的余量 0，装满了")


def test_fold_matches(rec):
    boot(rec)
    turn(rec, 10_000, 500)
    rec(ev.ACT, {"act": "rest", "minutes": 20, "why": "self"})
    later(rec, minutes=20)
    rec(ev.ACT, {"act": "up", "why": "done"})
    spend(rec, 0.5)
    assert fold(rec.log.all()) == rec.state


def _set_feel_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("set_feel_script", config.ROOT / "scripts" / "set_feel.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_he_can_set_her_feel_by_hand(rec):
    """调指针（11-28）：他手动改精力，折叠到这一条就照它的数、后面接着算；记一条 feel_set、往她的队列里放一句。"""
    boot(rec)
    spend(rec, 2.0)
    later(rec, minutes=10)
    told = _set_feel_script().set_feel(rec.log, rec.clock.now(), "看过了，是率改错了", energy=50)
    rec.sync()
    f = rec.state.feel
    assert f.energy == 50 and f.vigor < 51
    assert "精力从" in told and "调到了 50：看过了，是率改错了" in told
    assert rec.state.pending[-1].text == told
    spend(rec, 0.5)
    assert rec.state.feel.energy == pytest.approx(50 - 0.5 * config.FEEL_ENERGY_PER_USD, abs=0.5)  # 外来的那条记在上一条的时刻，中间醒着自己掉一点
    assert fold(rec.log.all()) == rec.state


def test_setting_her_feel_needs_a_number(rec):
    boot(rec)
    with pytest.raises(SystemExit):
        _set_feel_script().set_feel(rec.log, rec.clock.now(), "没给数")
    with pytest.raises(SystemExit):
        _set_feel_script().set_feel(rec.log, rec.clock.now(), "给过头了", vigor=120)
    assert not list(rec.log.of_kinds(ev.FEEL_SET))


def test_tool_choice_none_turn_does_not_pull_down_seen_or_ctx(rec):
    """tool_choice='none' 那一轮 DeepSeek 不拼工具定义和历史思考、prompt_tokens 骤降：
    不把 seen / seen_pics / sensed / ctx_tokens 往回拉，只按输出扣，下一轮恢复正常时顺延结算。"""
    word, pic = config.FEEL_VIGOR_PER_KTOKEN / 1000, config.FEEL_VIGOR_PER_KTOKEN_IMAGE / 1000
    boot(rec)
    rec(ev.SESSION_START, {"kind": "wake", "system": "", "tools": "", "tool_names": []})
    turn(rec, 75_000, 200, pics=4_000)
    v1 = rec.state.feel.vigor
    rec(ev.STIMULUS, {"text": "画面变了", "sensed": 100})
    turn(rec, 63_000, 100, pics=5_000, tool_choice="none")
    v2 = rec.state.feel.vigor
    assert v2 == pytest.approx(v1 - 100 * word)
    assert rec.state.feel.seen == 75_300
    assert rec.state.feel.seen_pics == 4_000
    assert rec.state.feel.sensed == 100
    assert rec.state.ctx_tokens == 75_000
    # 下一轮恢复正常：眼前多出 76_600 - 75_300 = 1_300，其中图占 1_000、听写占 65，新字 235 + 输出 200
    turn(rec, 76_600, 200, pics=5_000)
    sensed_tok = round(100 * config.FEEL_SENSED_TOKENS_PER_CHAR)
    looked = 1_000 + sensed_tok
    assert rec.state.feel.vigor == pytest.approx(v2 - (1_300 - looked + 200) * word - looked * pic)
    assert rec.state.ctx_tokens == 76_600
    assert fold(rec.log.all()) == rec.state


@pytest.mark.parametrize("other, expected", [
    (0, 1.5), (20, 1.25), (40, 1.0), (50, 1.0), (60, 1.0), (80, 0.9), (100, 0.8),
])
def test_cross_mult(other, expected):
    assert feel.cross_mult(other, 40, 60, 0.5, 0.2) == pytest.approx(expected)


@pytest.mark.parametrize("energy, mult", [(20, 1.25), (80, 0.9)])
@pytest.mark.parametrize("options, charged_k", [({}, 3), ({"tool_choice": "none"}, 1)])
def test_energy_scales_turn_cost(rec, energy, mult, options, charged_k):
    boot(rec, vigor_per_ktoken=1)
    turn(rec, 1000, 0)
    rec(ev.FEEL_SET, {"energy": energy})
    before = rec.state.feel.vigor
    turn(rec, 3000, 1000, **options)
    assert before - rec.state.feel.vigor == pytest.approx(charged_k * mult)


@pytest.mark.parametrize("vigor, mult", [(20, 1.25), (80, 0.85)])
def test_vigor_scales_awake_drift_but_not_spending(rec, vigor, mult):
    boot(rec, energy_drift_per_hour=2, energy_drift_ramp_hours=1, energy_per_usd=4)
    rec(ev.FEEL_SET, {"vigor": vigor})
    before = rec.state.feel.energy
    later(rec, hours=1)
    spend(rec, 1)
    # 第一小时速度从 2 线性升到 4，平均掉 3，花费另扣 4。
    assert before - rec.state.feel.energy == pytest.approx(3 * mult + 4)


@pytest.mark.parametrize("mode", [feel.SLEEP, feel.REST])
def test_recovery_ignores_cross_mult(rec, mode):
    boot(rec)
    f = replace(rec.state.feel, mode=mode, vigor=10, energy=10)
    neutral = replace(f.rates, vigor_from_low_energy=0, energy_from_low_vigor=0)
    until = f.at + timedelta(hours=1)
    actual = advance(f, until)
    expected = advance(replace(f, rates=neutral), until)
    assert actual.vigor > f.vigor
    assert actual.energy > f.energy if mode == feel.SLEEP else actual.energy == f.energy
    assert (actual.vigor, actual.energy) == (expected.vigor, expected.energy)


@pytest.mark.parametrize("level", [10, 90])
def test_boot_before_cross_rates_keeps_both_costs_unscaled(rec, level):
    rec(ev.BOOT, {"body": config.CORE_BODY, "downtime_seconds": None, "activity": None,
                  "feel": {"vigor_per_ktoken": 1, "energy_drift_per_hour": 2, "energy_drift_ramp_hours": 1}})
    rec(ev.FEEL_SET, {"vigor": level, "energy": level})
    later(rec, hours=1)
    turn(rec, 0, 1000)
    assert (rec.state.feel.vigor, rec.state.feel.energy) == (level - 1, level - 3)
    assert fold(rec.log.all()) == rec.state


@pytest.mark.parametrize("value, expected", [
    (0, -2), (19.9, -2), (20, -1), (39.9, -1), (40, 0), (59.9, 0),
    (60, 1), (79.9, 1), (80, 2), (100, 2),
])
def test_tier_boundaries(value, expected):
    assert feel.tier(value) == expected


@pytest.mark.parametrize("vigor, energy, tiers, levels, brief", [
    (40, 59.9, (0, 0), (0, 0), ""),
    (20, 50, (-1, 0), (1, 0), "体力有点累"),
    (50, 60, (0, 1), (0, 1), "精力有点多"),
    (80, 60, (2, 1), (0, 2), "体力待不住、精力有点多"),
    (0, 100, (-2, 2), (2, 0), "体力撑不住了、精力睡不着了"),
    (100, 20, (2, -1), (1, 0), "体力歇不住了、精力有点困"),
    (20, 0, (-1, -2), (2, 0), "体力有点累、精力睁不开眼了"),
])
def test_body_state_and_brief(vigor, energy, tiers, levels, brief):
    f = feel.Feel(on=True, vigor=vigor, energy=energy)
    state = feel.body_state(f)
    assert state == feel.BodyState(*tiers)
    assert (state.low_level, state.high_level) == levels
    assert feel.state_brief(f) == brief


def test_disabled_feel_is_neutral():
    f = feel.Feel(on=False, vigor=0, energy=100)
    assert feel.body_state(f) == feel.BodyState()
    assert feel.state_brief(f) == ""


def test_own_rest_speeds_up_then_recovers_at_full_speed(rec):
    """自主歇着：速度从 0 匀速提到最快，零碎停顿几乎不回，怎么切分都一样。"""
    boot(rec)
    t0, ramp = rec.clock.now(), config.FEEL_VIGOR_REST_RAMP_MINUTES
    rec(ev.ACT, {"act": "rest", "minutes": 60, "why": "self"})
    resting = replace(rec.state.feel, vigor=30.0)

    def rested(minutes):
        return advance(resting, t0 + timedelta(minutes=minutes)).vigor

    assert 30 < rested(0.75) < 30.05
    assert rested(ramp) == pytest.approx(feel.rest_vigor(30.0, ramp / 2 / 60, resting.rates))
    assert rested(ramp) - rested(ramp / 2) > rested(ramp / 2) - 30  # 后半段回得比前半段多
    assert rested(30) == pytest.approx(feel.rest_vigor(30.0, (30 - ramp / 2) / 60, resting.rates))
    f = resting
    for m in (0.5, ramp / 2, ramp + 3, 30):
        f = advance(f, t0 + timedelta(minutes=m))
    assert f.vigor == pytest.approx(rested(30))


def test_a_boot_with_the_old_dead_zone_still_waits(rec):
    boot(rec, vigor_rest_warmup_minutes=10.0, vigor_rest_ramp_minutes=0.0)
    t0 = rec.clock.now()
    rec(ev.ACT, {"act": "rest", "minutes": 60, "why": "self"})
    f = rec.state.feel
    assert advance(f, t0 + timedelta(minutes=10)).vigor == f.vigor
    assert advance(f, t0 + timedelta(minutes=30)).vigor == pytest.approx(feel.rest_vigor(f.vigor, 20 / 60, f.rates))


def test_spent_adds_up_by_what_she_was_doing_until_the_next_beat(rec):
    boot(rec, vigor_per_ktoken=1.0, vigor_per_ktoken_image=1.0)
    turn(rec, 1000, 0)
    assert feel.spent_line(rec.state.feel) == ""
    rec(ev.STIMULUS, {"text": "画面", "took": [], "sensed": 10})
    turn(rec, 4000, 0)
    rec(ev.ACTION_START, {"action": "group_read", "label": "看群", "params": {}, "until": None})
    for prompt in (4500, 5000):  # 连着用同一样工具，只记一次开始
        rec(ev.TOOL_RESULT, {"call_id": "a", "name": "use", "content": ""})
        turn(rec, prompt, 0)
    f = rec.state.feel
    assert dict(f.spent) == pytest.approx({feel.SENSED: 3.0, "看群": 1.0})
    assert sum(v for _, v in f.spent) == pytest.approx(50 - f.vigor)
    line = feel.spent_line(f)
    assert "一点" in line and line.endswith("大半是" + feel.SENSED)
    assert fold(rec.log.all()) == rec.state
    rec(ev.PENDING, {"text": "完整状态", "level": "plain", "kind": feel.BEAT})
    assert rec.state.feel.spent == ()
    turn(rec, 5500, 0)
    assert "没怎么" in feel.spent_line(rec.state.feel) and feel.spent_line(rec.state.feel, small=False) == ""
    rec(ev.ACT, {"act": "sleep", "why": "self"})
    assert rec.state.feel.spent == ()


def test_forced_rest_skips_warmup_and_recovers_immediately(rec):
    """体力到头触发的身体强制歇（why=forced）立即开始回体力，不受起效门槛限制。"""
    boot(rec)
    t0 = rec.clock.now()
    rec(ev.ACT, {"act": "rest", "minutes": 30, "why": "forced"})
    forced_rest = replace(rec.state.feel, vigor=0.0)
    two_min = advance(forced_rest, t0 + timedelta(minutes=2))
    assert two_min.vigor == pytest.approx(feel.rest_vigor(0.0, 2 / 60, forced_rest.rates))
    assert two_min.vigor > 0.0


def test_old_boot_without_warmup_defaults_to_zero_for_history_stability(rec):
    """旧 boot 未记录 vigor_rest_warmup_minutes 时默认为 0.0，历史折叠零重算。"""
    rec(ev.BOOT, {"body": config.CORE_BODY, "feel": {
        "vigor_rest_per_hour": 26.0, "vigor_rest_high_per_hour": 4.0,
    }})
    t0 = rec.clock.now()
    rec(ev.ACT, {"act": "rest", "minutes": 30, "why": "self"})
    resting = replace(rec.state.feel, vigor=30.0)
    one_min = advance(resting, t0 + timedelta(minutes=1))
    assert resting.rates.vigor_rest_warmup_minutes == 0.0
    assert one_min.vigor == pytest.approx(feel.rest_vigor(30.0, 1 / 60, resting.rates))
