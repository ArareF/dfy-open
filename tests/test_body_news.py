"""醒着时的身体信号（第 4、7 节）：开新的一段时报一次，之后哪根数换了档跟着下一条刺激推一次；历史/外部 access 事件绝不告知她。"""

from dfy import config
from dfy import events as ev
from dfy.inbox import Arrival
from dfy.simworld import local

from .conftest import DAY

def stimuli(rig, after=0):
    return [e for e in rig.events(ev.STIMULUS) if e.seq > after]


def test_a_stage_change_is_told_once_with_the_next_stimulus(awake_at, monkeypatch):
    """三根数（体力、精力、脑子的余量）有一根换了档，跟着下一份报一次，不单独叫醒她（dfy/core/life.py 的 _think）。
    顶替旧身体"今天还能深想几次"那句：钱的保险丝没了，花钱掉精力。"""
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:20"), "在吗")], idle_says="我在看书")
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:10"))
    assert "余量" not in stimuli(rig)[0].payload["text"]  # 脑子没乱：不提
    monkeypatch.setattr(config, "CTX_FORCE", int(rig.awake.state.ctx_tokens / 0.7))  # 余量剩三成：有点乱
    seen = rig.events()[-1].seq
    rig.awake.run_until(local(DAY, "10:25"))
    texts = [e.payload["text"] for e in stimuli(rig, seen)]
    assert "（体力 " in texts[0] and "（余量 30）。" in texts[0] and "手机震了" in texts[0]  # 跟着手机震一起给
    assert not any("（精力 " in t for t in texts[1:])  # 只报一次
    assert not [e for e in rig.events(ev.TURN) if local(DAY, "10:10") < e.ts < local(DAY, "10:20")]  # 没有单独叫醒她


def test_finer_vigor_change_is_told_once_alongside_the_next_message(awake_at):
    arrivals = [Arrival(local(DAY, time), "在吗") for time in ("10:10", "10:20", "10:25")]
    rig = awake_at("10:00", arrivals=arrivals, idle_says="我在看书")
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:05"))
    rig.awake.rec(ev.FEEL_SET, {"vigor": 35, "energy": 50})
    rig.awake.run_until(local(DAY, "10:15"))
    assert any("开始泛起一点累" in e.payload["text"] for e in stimuli(rig))
    rig.awake.rec(ev.FEEL_SET, {"vigor": 25})
    seen = rig.events()[-1].seq
    rig.awake.run_until(local(DAY, "10:28"))
    news = stimuli(rig, seen)
    assert news[0].ts >= local(DAY, "10:20")
    assert "手机震了" in news[0].payload["text"]
    assert news[0].payload["text"].count("累意明显上来了") == 1
    assert any("手机震了" in e.payload["text"] for e in news[1:])
    assert all("（体力 " not in e.payload["text"] for e in news[1:])


def test_access_events_are_never_told_while_awake_or_at_wake(awake_at):
    """即便事件表里存在历史或外部写入的 ev.ACCESS，醒着时与睡醒时都绝不向她播报。"""
    rig = awake_at("10:00", arrivals=[Arrival(local(DAY, "10:30"), "在吗")])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:20"))
    access = rig.log.append(rig.clock.now(), ev.ACCESS, {"who": "他", "what": "对话", "reason": "看看昨天聊了啥"})
    rig.awake.run_until(local(DAY, "10:35"))
    after_awake = stimuli(rig, access.seq)
    assert after_awake
    assert not any("看看昨天聊了啥" in e.payload["text"] or "accessed" in e.payload for e in after_awake)
    rig.awake.run_until(local(DAY, "01:00", days=1))
    assert rig.awake.state.feel.mode == "sleep"  # 睡着了
    night = rig.log.append(rig.clock.now(), ev.ACCESS, {"who": "他", "what": "日记", "reason": "半夜想看看"})
    rig.awake.run_until(local(DAY, "08:00", days=1))
    after_night = stimuli(rig, night.seq)
    assert after_night
    assert not any("半夜想看看" in e.payload["text"] or "看看昨天聊了啥" in e.payload["text"] or "accessed" in e.payload
                   for e in after_night)


def hhmm(e):
    return e.ts.astimezone(config.LIFE_TZ).strftime("%H:%M")
