"""手写的旧身体（v2 心跳）档案。旧身体的代码删了，它录下的档案还在：新代码要照样折叠、迁移、在监视器里看。

事件照旧身体当年写的样子：boot 不带 body，一跳一个 tick（事件带跳号），每跳一份快照，想和嘴各记一条决定，
活动用 action_start / action_end，想顺手写心情。
"""

from datetime import datetime

from dfy import events as ev
from dfy.events import EventLog
from dfy.simworld import local

HELLO = "早，今天要加班"
MOOD = "有点闷，他今天一直在加班"
VERSION = "0a1b2c3"  # 旧身体那次构建记下的代码版本


def old_morning(log: EventLog, day: datetime, shutdown: bool = True) -> None:
    """旧身体过的一个早上：07:00 启动（睡着），07:30 醒来发呆；08:10 他发消息，读完回了两句，写了心情，
    接着发呆；shutdown 的话 09:00 被好好关掉（关的时候在发呆）。"""
    at = lambda hhmm: local(day, hhmm)  # noqa: E731
    rows = [
        ("07:00", ev.BOOT, {"downtime_seconds": None, "activity": "sleep", "version": VERSION, "plugins": []}, None),
        ("07:00", ev.TICK, {"trigger": "boot"}, 1),
        ("07:00", ev.SNAPSHOT, {"现在": "周六早上 07:00", "在干嘛": "在睡觉，不到一分钟了"}, 1),
        ("07:30", ev.ACTION_END, {"action": "sleep"}, 2),
        ("07:30", ev.TICK, {"trigger": "scheduled"}, 2),
        ("07:30", ev.SNAPSHOT, {"现在": "周六早上 07:30", "在干嘛": "没在干什么"}, 2),
        ("07:30", ev.MODEL_CALL, {"role": "mind", "provider": "deepseek", "model": "deepseek-flash", "ok": True,
                                  "cost": 0.001}, 2),
        ("07:30", ev.DECISION, {"who": "mind", "choice": "idle", "reason": "先发会儿呆", "wishes": []}, 2),
        ("07:30", ev.ACTION_START, {"action": "idle", "params": {}, "until": at("07:40").isoformat()}, 2),
        ("07:40", ev.ACTION_END, {"action": "idle"}, 3),
        ("07:40", ev.TICK, {"trigger": "scheduled"}, 3),
        ("07:40", ev.ACTION_START, {"action": "idle", "params": {}, "until": at("08:20").isoformat()}, 3),
        ("08:10", ev.MESSAGE_IN, {"text": HELLO, "arrived_at": at("08:10").isoformat()}, None),
        ("08:10", ev.TICK, {"trigger": "message"}, 4),
        ("08:10", ev.SNAPSHOT, {"现在": "周六早上 08:10", "在干嘛": "在发呆，半小时了"}, 4),
        ("08:10", ev.READ, {}, 4),
        ("08:10", ev.DECISION, {"who": "mouth", "choice": "reply", "reason": "刚好闲着，想回",
                                "messages": ["看到了", "嗯，我在"]}, 4),
        ("08:10", ev.MESSAGE_OUT, {"text": "看到了", "part": 0, "of": 2, "proactive": False}, 4),
        ("08:10", ev.MESSAGE_OUT, {"text": "嗯，我在", "part": 1, "of": 2, "proactive": False}, 4),
        ("08:11", ev.MOOD, {"text": MOOD, "because": "他说要加班", "body": []}, 5),
        ("08:11", ev.ACTION_START, {"action": "idle", "params": {}, "until": at("08:21").isoformat()}, 5),
    ]
    if shutdown:
        rows.append(("09:00", ev.SHUTDOWN, {"why": "stop_signal", "unsent": []}, None))
    for hhmm, kind, payload, tick in rows:
        log.append(at(hhmm), kind, payload, tick)
