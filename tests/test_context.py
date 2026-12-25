"""旧身体的"上下文占用"（第 7 节）在旧档案里照样折叠：一段聊天连着多少句、整理以后聊了多少句（state.old）。
照着它说的那两句身体信号 11-18 跟着旧的身体信号删了。"""

from datetime import timedelta

from dfy import events as ev
from dfy.simworld import local
from dfy.state import fold

from .conftest import DAY



def _talk(n, start, step=timedelta(minutes=1)):
    out = []
    for i in range(n):
        kind = ev.MESSAGE_IN if i % 2 == 0 else ev.MESSAGE_OUT
        out.append(ev.Event(i + 1, start + step * i, None, kind, False, {"text": f"第{i}句"}))
    return out


def test_gap_starts_a_new_chat_and_failed_sends_do_not_count():
    t = local(DAY, "20:00")
    events = _talk(3, t) + [
        ev.Event(4, t + timedelta(minutes=3), None, ev.MESSAGE_OUT, False, {"text": "没发出去", "failed": "断了"}),
        ev.Event(5, t + timedelta(hours=1), None, ev.MESSAGE_IN, False, {"text": "我回来了"}),
    ]
    s = fold(events)
    assert s.old.chat_run == 1 and s.old.talk_since_tidy == 4
