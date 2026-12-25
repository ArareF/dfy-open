"""推给她的事排成的那条队列（dfy/kernel/stimuli.py）。在场那张表的测试在 tests/test_core_presence.py。"""

import pytest

from dfy import events as ev
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.kernel.stimuli import Level, Pending, pended
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.state import fold

from .conftest import DAY


@pytest.fixture
def rec():
    log = EventLog(":memory:")
    yield Recorder(log, SimClock(local(DAY, "10:00")))
    log.close()


def give(rec, q):
    """照身体想一轮时那样给她：记一条 stimulus，took 是给了哪几条。返回给的那几行字。"""
    out = q.ready()
    if out:
        rec(ev.STIMULUS, {"text": "\n".join(x.text for x in out), "took": [x.id for x in out]})
    return [x.text for x in out]


def test_along_rides_with_the_next_one_and_never_calls_her(rec):
    q = Pending(rec)
    q.add("回执", Level.ALONG)
    assert not q.waiting() and q.notes() == ["回执"]
    q.add("手机震了", Level.PLAIN, "buzz")
    q.add("身体：累了", Level.ALONG)
    assert q.waiting()
    assert give(rec, q) == ["回执", "身体：累了", "手机震了"]  # 附带的在前，各自按先后
    assert give(rec, q) == [] and not q.waiting() and rec.state.pending == ()


def test_old_ring_and_jolt_levels_read_as_plain(rec):
    """旧档案里的叫醒级（"ring"）和危机级（"jolt"）都折叠成普通的；新记的只有附带和普通两级。"""
    ring = rec(ev.PENDING, {"text": "他敲门了", "level": "ring", "kind": "knock"})
    jolt = rec(ev.PENDING, {"text": "老危机", "level": "jolt", "kind": "buzz"})
    assert pended((), ring)[0].level is Level.PLAIN
    assert pended((), jolt)[0].level is Level.PLAIN
    assert Level.RING is Level.PLAIN and Level.JOLT is Level.PLAIN
    assert [x.name for x in Level] == ["ALONG", "PLAIN"]


def test_held_ones_stay_out_until_released(rec):
    q = Pending(rec)
    q.add("群里有人 @ 你", Level.PLAIN, "buzz", group=("闲聊", "500"), held=True)
    q.add("开始整理了")
    assert q.held() == ["群里有人 @ 你"] and q.stims() == ["开始整理了"]
    assert give(rec, q) == ["开始整理了"]  # 攒着的不给
    q.add("整理完了")
    q.release()
    assert q.held() == [] and q.waiting()
    out = q.ready()
    assert [x.text for x in out] == ["整理完了", "群里有人 @ 你"]  # 放回来的排在后面
    assert out[1].group == ("闲聊", "500")
    q.release()  # 没有攒着的：什么也不记
    assert [e.payload.get("op", "add") for e in rec.log.all() if e.kind == ev.PENDING] == ["add", "add", "add",
                                                                                           "release"]


def test_the_queue_is_in_the_archive_and_survives_a_restart(rec):
    """队列是事件表的折叠：身体断了再起来，从头折一遍，还没给她的都还在。"""
    q = Pending(rec)
    q.add("回执", Level.ALONG)
    q.add("手机震了，正看着屏幕，直接看到了：\n#12 10:05 他：在吗", Level.RING, "buzz")
    q.add("攒着的", Level.RING, "knock", held=True)
    again = fold(rec.log.all())
    assert again.pending == rec.state.pending and len(again.pending) == 3
    assert [(x.level, x.kind, x.held) for x in again.pending] == [(Level.ALONG, "", False), (Level.PLAIN, "buzz", False),
                                                                (Level.PLAIN, "knock", True)]
    assert all(x.id == e.seq for x, e in zip(again.pending, rec.log.all()))


def test_an_empty_share_is_dropped(rec):
    """这一份一个字都没有就不给了，记 drop；没有要清的什么也不记。"""
    q = Pending(rec)
    q.add("", Level.PLAIN)
    q.drop([x.id for x in rec.state.pending], "empty")
    assert rec.state.pending == ()
    q.drop([], "empty")
    assert sum(e.kind == ev.PENDING and e.payload.get("op") == "drop" for e in rec.log.all()) == 1


def test_each_one_keeps_its_own_pictures(rec):
    """每一条记着自己的图：引用只记 file、type、dir，字节不进事件表；给哪一条就带哪一条的。"""
    q = Pending(rec)
    q.add("通话那边送来一份", Level.PLAIN, images=[{"file": "a.jpg", "type": "image/jpeg", "dir": "peek", "data": b"x"}])
    q.add("他说了一句")
    first, second = rec.state.pending
    assert first.images == ({"file": "a.jpg", "type": "image/jpeg", "dir": "peek"},) and second.images == ()
    assert [e.payload.get("images") for e in rec.log.all() if e.kind == ev.PENDING] == [
        [{"file": "a.jpg", "type": "image/jpeg", "dir": "peek"}], None]
    assert fold(rec.log.all()).pending[0].images == first.images  # 重启照样在
