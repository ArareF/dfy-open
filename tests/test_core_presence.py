"""在场表（dfy/core/presence.py）：在场状态 × 附带、普通。"""

import pytest

from dfy.core import presence
from dfy.core.presence import Doing, Fate, fate
from dfy.kernel.stimuli import Level


@pytest.mark.parametrize("doing, level, want", [
    (Doing.WORK, Level.PLAIN, Fate.QUEUE),
    (Doing.REST, Level.PLAIN, Fate.WAKE),  # 歇着能被打断
    (Doing.SLEEP, Level.PLAIN, Fate.QUEUE),  # 睡着了别的事叫不醒
    (Doing.TIDY, Level.PLAIN, Fate.QUEUE),
    (Doing.SICK, Level.PLAIN, Fate.QUEUE),
])
def test_table(doing, level, want):
    assert fate(doing, level) == want


@pytest.mark.parametrize("doing", list(Doing))
def test_along_never_wakes(doing):
    assert fate(doing, Level.ALONG) == Fate.ALONG


def test_old_ring_and_jolt_count_as_plain():
    assert fate(Doing.SLEEP, Level.RING) == Fate.QUEUE
    assert fate(Doing.SLEEP, Level.JOLT) == Fate.QUEUE
    assert not hasattr(presence, "blocked_by_crisis")


def test_here_and_away():
    """器官问的两样：在（做事、歇着）、不在（睡着、病着）；整理两样都不是。"""
    assert [d for d in Doing if d.here] == [Doing.WORK, Doing.REST]
    assert [d for d in Doing if d.away] == [Doing.SLEEP, Doing.SICK]
