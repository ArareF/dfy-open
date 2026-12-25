"""监视器折好的结果存着、重启接上（dfy/monitor_keep.py）。"""

import pytest

from dfy import config, monitor_keep
from dfy import events as ev
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.monitor_keep import Keep
from dfy.simworld import local
from dfy.vitals import Vitals

from .conftest import DAY
from .test_monitor_core import BOOT, SESSION, at, started


@pytest.fixture
def house(tmp_path):
    """档案、它的 Keep 工厂，和从头折了几条（folded：每个 Vitals 折到的条数加起来）。"""
    db = tmp_path / "events.db"
    folded = []

    class Counted(Vitals):
        def _fold(self, e):
            folded.append(e.seq)
            super()._fold(e)

    def write(*events):
        log = EventLog(db)
        for t, kind, payload in events:
            log.append(t, kind, payload)
        log.close()

    def keep(hhmm="10:00", days=0):
        return Keep(lambda: Counted(db, tmp_path / "body-alive", tmp_path), SimClock(local(DAY, hhmm, days)),
                    tmp_path / "cache" / "fold.pickle")

    write((at("08:00"), ev.BOOT, BOOT), (at("08:00"), ev.SESSION_START, SESSION), started("08:01", "rest", "歇着"),
          (at("08:30"), ev.STIMULUS, {"text": "早"}),
          (at("08:31"), ev.TURN, {"content": "嗯", "reasoning": "", "tool_calls": [], "prompt_tokens": 900}),
          (at("08:31"), ev.MODEL_CALL, {"provider": "deepseek", "role": "awake", "model": "m", "ok": True, "cost": 0.02}),
          (at("08:40"), ev.GROUP_IN, {"kind": "message", "channel": "1", "channel_name": "群", "text": "喂",
                                      "user": "2", "name": "甲", "id": "3"}))
    return write, keep, folded


def test_restart_picks_up_and_reads_only_what_is_new(house, tmp_path):
    write, keep, folded = house
    first = keep()
    first._load()
    first.step()
    write((at("09:00"), ev.ACTION_END, {"action": "rest"}), started("09:00", "studio_open", "打开"))
    folded.clear()
    again = keep()
    again._load()
    again.step()
    assert folded == [8, 9]  # 只补读新的两条
    whole = Vitals(tmp_path / "events.db", tmp_path / "body-alive", tmp_path)
    now = at("10:00")
    assert again.report(now) == whole.report(now)
    assert again.history(DAY.date(), 7, now) == whole.history(DAY.date(), 7, now)


def test_changed_code_serves_the_old_one_while_folding_again(house, monkeypatch):
    write, keep, folded = house
    keep().step()
    monkeypatch.setattr(monitor_keep, "code", lambda: "改过的代码")
    k = keep()
    folded.clear()
    k._load()
    old = k._current
    assert k.report(at("10:00"))["archive"] and folded == []  # 后台还没折，页面已经有数
    k.step()
    assert k._current is not old and folded == [1, 2, 3, 4, 5, 6, 7]
    again = keep()  # 新折的也存下了
    again._load()
    assert again._fresh


def test_page_says_it_is_reading_when_nothing_can_be_picked_up(house, tmp_path):
    write, keep, folded = house
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "fold.pickle").write_bytes(b"broken")
    k = keep()
    k._load()
    r = k.report(at("10:00"))
    assert not r["archive"] and r["reading"] == 0 and r["refresh"] == config.MONITOR_READING_SECONDS
    with pytest.raises(FileNotFoundError):
        k.history(DAY.date(), 7, at("10:00"))
    k.step()
    assert k.report(at("10:00"))["archive"]


def test_another_archive_is_not_picked_up(house, tmp_path):
    write, keep, folded = house
    k = keep()
    k.step()
    k._current.close()
    (tmp_path / "events.db").unlink()
    write((at("07:00"), ev.BOOT, BOOT))
    k = keep()
    k._load()
    assert k._current is None
