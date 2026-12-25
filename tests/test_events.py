"""事件表和记录员：并发读写、先折叠再提交、按类型 / 时间查。"""

import threading
import time
from datetime import timedelta
from unittest.mock import patch

import pytest

from dfy import checkpoint, config, events as ev
from dfy.clock import SimClock
from dfy.events import EventLog, append_external
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.state import SeenKeys, State, apply, fold

from .conftest import DAY

T = local(DAY, "10:00")
MIN = timedelta(minutes=1)


def test_long_read_does_not_block_body_writes(tmp_path):
    # 监视器重启后全量折叠、回放、备份读得久：身体照样写得进去，不会等满了报 database is locked
    db = tmp_path / "events.db"
    body = EventLog(db)
    for i in range(500):
        body.append(T, ev.MODEL_CALL, {"cost": 0.0, "i": i})
    monitor = EventLog(db, readonly=True)
    reading = monitor.since(0)
    next(reading)  # 读到一半停着
    started = time.monotonic()
    body.append(T + MIN, ev.MESSAGE_IN, {"text": "在吗"})
    assert time.monotonic() - started < 1
    assert body._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert sum(1 for _ in reading) == 500  # 分批读：读的过程中新写的也读得到
    monitor.close()
    body.close()


def test_bad_event_is_not_written(tmp_path):
    # 先折叠、折得进去才提交：写入方漏了字段，异常在入档前就抛出来，档案不中毒
    db = tmp_path / "events.db"
    log = EventLog(db)
    rec = Recorder(log, SimClock(T))
    rec(ev.BOOT, {"downtime_seconds": None})
    with pytest.raises(KeyError):
        rec(ev.AGREEMENT, {"op": "add", "text": "周末一起看电影"})  # 漏了 due
    with pytest.raises(ValueError):
        rec(ev.MEMORY, {"part": "long_term", "text": "写错了 part 也不能把长期记忆换掉"})
    assert [e.kind for e in log.all()] == [ev.BOOT]
    rec(ev.MOOD, {"text": "有点困", "body": []})
    assert rec.state.old.mood == "有点困"  # 旧身体的心情折在 old 里（dfy/legacy.py）
    assert Recorder(log, SimClock(T)).state == rec.state  # 重启也折得起来
    log.close()


def test_payload_comes_back_as_from_the_table():
    # 运行时折进状态的和重启时从表里读出来的是同一样东西：tuple 也是 list，写入方事后改了 dict 也不影响
    log = EventLog(":memory:")
    rec = Recorder(log, SimClock(T))
    params = {"q": ("a", "b")}
    e = rec(ev.ACTION_START, {"action": "search", "params": params})
    params["q"] = "改了"
    assert e.payload["params"] == {"q": ["a", "b"]}
    assert rec.state.activity_params == {"q": ["a", "b"]}
    assert fold(log.all()) == rec.state
    log.close()


def test_recorder_atomic_rolls_back_state_too():
    log = EventLog(":memory:")
    rec = Recorder(log, SimClock(T))
    rec(ev.BOOT, {"downtime_seconds": None})
    before = rec.state
    with pytest.raises(RuntimeError):
        with rec.atomic():
            rec(ev.MEMORY, {"part": ev.LONGTERM, "text": "迁到一半"})
            raise RuntimeError("断电了")
    assert rec.state == before and rec.state.longterm is None
    assert [e.kind for e in log.all()] == [ev.BOOT]
    rec(ev.MEMORY, {"part": ev.LONGTERM, "text": "重来"})  # 之后照常写、照常折
    assert fold(log.all()) == rec.state
    log.close()


def test_checkpoint_restarts_at_last_committed_batch(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CHECKPOINT_EVENTS", 3)
    db = tmp_path / "events.db"
    log = EventLog(db)
    clock = SimClock(T)
    rec = Recorder(log, clock, checkpoints=True)
    with rec.atomic():
        rec(ev.SESSION_START, {"system": "接着昨天聊"})
        rec(ev.TOOL_RESULT, {"call_id": "a", "content": "看过了"})
        rec(ev.PENDING, {"text": "还没说完", "level": "plain", "group": ["群", "id"]})
        rec(ev.SEEN, {"platform": "rss", "url": "u"})
        rec(ev.AGREEMENT, {"op": "add", "due": "2026-11-22", "text": "周末见"})
        task = rec(ev.MEDIA_TASK, {"op": "start", "kind": "draw"})
        assert log.checkpoint() is None
    assert log.checkpoint()[0] == task.seq
    with pytest.raises(RuntimeError):
        with rec.atomic():
            for i in range(3):
                rec(ev.TOOL_RESULT, {"call_id": "a", "content": str(i)})
            raise RuntimeError("没提交")
    append_external(log, T, ev.MESSAGE_IN, {"text": "新消息"})
    log.close()

    log = EventLog(db)
    with patch.object(log, "since", wraps=log.since) as reads:
        rec = Recorder(log, clock, checkpoints=True)
        reads.assert_called_once_with(task.seq)
    assert rec.state == fold(log.all()) and rec.state.media_running == (("draw", task.seq),)
    rec(ev.FORGET, {"call_ids": ["a"]})  # 快照恢复的工具结果索引也能继续用
    rec(ev.MEDIA_TASK, {"op": "done", "kind": "draw", "id": task.seq})
    assert rec.state == fold(log.all()) and not rec.state.media_running
    log.close()


def test_checkpoint_is_disposable(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(config, "CHECKPOINT_EVENTS", 1)
    clock = SimClock(T)
    first = EventLog(tmp_path / "first.db")
    Recorder(first, clock, checkpoints=True)(ev.MESSAGE_IN, {"text": "另一本档案"})
    wrong = first.checkpoint()
    first.close()

    db = tmp_path / "events.db"
    log = EventLog(db)
    log.append(T, ev.MESSAGE_IN, {"text": "这一本"})
    log.save_checkpoint(*wrong)  # 时间、序号都相同
    assert Recorder(log, clock, checkpoints=True).state == fold(log.all())
    assert "与事件不符" in caplog.text
    monkeypatch.setattr(checkpoint, "VERSION", checkpoint.VERSION + 1)
    assert Recorder(log, clock, checkpoints=True).state == fold(log.all())
    assert "版本不符" in caplog.text
    log.close()

    reader = EventLog(db, readonly=True)
    with patch.object(reader, "save_checkpoint") as save:
        assert Recorder(reader, clock, checkpoints=True).state == fold(reader.all())
        save.assert_not_called()
    reader.close()


def test_copy_in_waits_for_the_batch():
    log = EventLog(":memory:")
    other = ev.Event(7, T, None, ev.ACCESS, False, {"who": "他", "what": "病历", "reason": "看看"})
    with pytest.raises(RuntimeError):
        with log.atomic():
            log.append(T, ev.BOOT, {})
            log.copy_in([other])
            raise RuntimeError("出错了")
    assert list(log.all()) == []  # 抄进来的那条也跟着回滚，没有提前提交
    log.close()


def test_external_write_never_runs_ahead_of_the_body(tmp_path):
    db = tmp_path / "events.db"
    body = EventLog(db)
    body.append(T, ev.BOOT, {})
    helper = EventLog(db)
    # 现实时间比档案晚：事件时间取档案里最新一条的，真实时间记在 at
    e = append_external(helper, T + 5 * MIN, ev.RESTORE, {"ids": [1], "about": "看看"})
    assert e.ts == T and e.payload["at"] == (T + 5 * MIN).isoformat()
    body.append(T + MIN, ev.MESSAGE_IN, {"text": "身体接着往后写"})
    # 现实时间比档案还早（时钟不准）：也照样写得进去
    e = append_external(helper, T - MIN, ev.RESTORE, {"ids": [2], "about": "再看看"})
    assert e.ts == T + MIN
    helper.close()
    body.close()


def test_external_and_body_write_do_not_race(tmp_path):
    db = tmp_path / "events.db"
    body = EventLog(db)
    body.append(T, ev.BOOT, {})
    errors = []

    def watch():
        log = EventLog(db)
        try:
            for i in range(100):
                append_external(log, T + 1000 * MIN, ev.RESTORE, {"ids": [i], "about": str(i)})
        except Exception as x:  # noqa: BLE001
            errors.append(x)
        log.close()

    t = threading.Thread(target=watch)
    t.start()
    for i in range(100):
        body.append(T + i * MIN, ev.MODEL_CALL, {"cost": 0.0})
    t.join()
    assert not errors
    ts = [e.ts for e in body.all()]
    assert ts == sorted(ts) and len(ts) == 201
    body.close()


def test_queries_by_kind_and_time():
    log = EventLog(":memory:")
    a = log.append(T, ev.BOOT, {"n": 1})
    b = log.append(T + MIN, ev.MESSAGE_IN, {"text": "早"})
    c = log.append(T + 2 * MIN, ev.MODEL_IO, {"body": "很长"})
    d = log.append(T + 2 * MIN, ev.MESSAGE_OUT, {"text": "早呀"})
    e = log.append(T + 3 * MIN, ev.BOOT, {"n": 2})
    seqs = lambda es: [x.seq for x in es]  # noqa: E731
    assert seqs(log.of_kinds(ev.BOOT)) == [a.seq, e.seq]
    assert seqs(log.of_kinds(ev.MESSAGE_OUT, ev.MESSAGE_IN)) == [b.seq, d.seq]  # 按 seq 排，不按给的顺序
    assert seqs(log.of_kinds(ev.BOOT, ev.MESSAGE_IN, since=b.seq)) == [e.seq]
    assert list(log.of_kinds(ev.LOOK)) == []
    assert log.exists(ev.LOOK, ev.MODEL_IO) and not log.exists(ev.LOOK)
    assert log.last_of(ev.MESSAGE_IN, ev.MESSAGE_OUT) == d and log.last_of(ev.LOOK) is None
    assert log.get(c.seq) == c and log.get(99) is None
    assert log.last_ts() == T + 3 * MIN
    assert seqs(log.between(T + MIN, T + 3 * MIN)) == [b.seq, c.seq, d.seq]  # 含头不含尾
    assert seqs(log.between(T + 2 * MIN)) == [c.seq, d.seq, e.seq]
    assert seqs(log.between(None, T + MIN)) == [a.seq]
    assert list(log.between(T + 4 * MIN)) == []
    # 按生活时区给的时间也一样：表里一律按 UTC 存
    assert seqs(log.between(T.astimezone(ev.timezone.utc) + MIN, T + 2 * MIN)) == [b.seq]
    # 只要几种、只看某条之前、从新往旧
    assert seqs(log.between(T, T + 3 * MIN, kinds=(ev.MESSAGE_OUT, ev.BOOT))) == [a.seq, d.seq]
    assert seqs(log.of_kinds(ev.BOOT, ev.MESSAGE_IN, before=e.seq)) == [a.seq, b.seq]
    assert log.last_of(ev.BOOT, before=e.seq) == a and log.last_of(ev.BOOT, before=a.seq) is None
    assert seqs(log.latest(ev.BOOT, ev.MESSAGE_OUT)) == [e.seq, d.seq, a.seq]
    log.close()


def test_since_reads_in_batches():
    log = EventLog(":memory:")
    for i in range(ev._BATCH * 2 + 3):
        log.append(T, ev.MODEL_CALL, {"i": i})
    assert [x.payload["i"] for x in log.since(5)] == list(range(5, ev._BATCH * 2 + 3))
    assert [x.payload["i"] for x in log.latest(ev.MODEL_CALL)] == list(range(ev._BATCH * 2 + 2, -1, -1))
    log.close()


def test_seen_keys_are_shared_but_versions_stay_put():
    a = SeenKeys()
    b = a.with_key("u1")
    c = b.with_key("u2")
    assert "u1" not in a and "u1" in b and "u2" not in b and set(c) == {"u1", "u2"}
    d = b.with_key("u3")  # 在旧的一版上分叉：各自独立
    assert set(d) == {"u1", "u3"} and set(c) == {"u1", "u2"} and set(b) == {"u1"}
    assert c.with_key("u1") is c and c == frozenset({"u1", "u2"}) and len(c) == 2


def test_seen_fold_matches_incremental_apply():
    events = [ev.Event(i + 1, T + i * MIN, None, ev.SEEN, True,
                       {"platform": "rss", "title": f"第 {i % 7} 条", "url": f"u{i % 7}"}) for i in range(30)]
    s = State()
    states = []
    for e in events:
        s = apply(s, e)
        states.append(s)
    assert fold(events) == s and len(s.seen_keys) == 7
    assert "u3" in states[3].seen_keys and "u4" not in states[3].seen_keys  # 早先那一版看不见后来的


