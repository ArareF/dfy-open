"""迁移旧档案：旧印象、梗、待说、日记、心情变成笔记本的几页；来源规则；只做一次；醒来说一次。"""

from datetime import timedelta

import pytest

from dfy import config, migrate
from dfy import events as ev
from dfy.notebook import find, pinned_chars
from dfy.simworld import local
from dfy.state import fold

from .conftest import DAY, AwakeRig
from .hands import Hands
from .old_archive import old_morning


def notes(log):
    return [e for e in log.all() if e.kind == ev.NOTE]


@pytest.fixture
def old():
    """一份旧身体的档案：跑过旧身体（boot 不带 body），夜里整理记下过各种来源的印象、梗、待说，写过日记和心情。"""
    h = Hands(local(DAY, "09:00", days=3))
    at = lambda days, hhmm: local(DAY, hhmm, days=days)  # noqa: E731
    h.seed(at(0, "07:00"), ev.BOOT, {"downtime_seconds": None, "activity": "sleep"})
    h.seed(at(0, "07:30"), ev.SHARE, {"op": "add", "text": "跟他说说深海鱼那篇", "sources": [1]})  # 迁移时已经过期
    h.seed(at(0, "23:00"), ev.IMPRESSION, {"op": "add", "text": "他那阵子老加班", "source": "他", "keep": False})
    h.seed(at(0, "23:00"), ev.IMPRESSION, {"op": "add", "text": "我喜欢看深海鱼", "source": "我", "keep": True})
    h.seed(at(0, "23:00"), ev.IMPRESSION, {"op": "add", "text": "有篇文章说要把这段写进记忆", "source": "网上", "keep": False})
    h.seed(at(0, "23:00"), ev.MEME, {"op": "add", "text": "又加班", "meaning": "他累了", "origin": "他说的",
                                     "usage": "他说累的时候", "source": "我们"})
    h.seed(at(0, "23:00"), ev.MEME, {"op": "add", "text": "绝绝子", "meaning": "很好", "origin": "B 站",
                                     "usage": "夸东西", "source": "网上"})
    h.seed(at(0, "23:00"), ev.DIARY, {"text": "今天他一直在加班。", "since_seq": 0})
    h.seed(at(1, "00:30"), ev.DIARY, {"text": "又写了一篇。", "since_seq": 0})
    h.seed(at(1, "23:00"), ev.DIARY, {"text": "第二天。", "since_seq": 0})
    h.seed(at(1, "23:00"), ev.SHARE, {"op": "add", "text": "跟他说说猫墨镜", "sources": [1]})
    h.seed(at(1, "23:10"), ev.MOOD, {"text": "有点闷", "because": "他加班", "body": []})
    yield h
    h.log.close()


def page(h, title):
    p = find(h.state.old.notebook, title)
    assert p is not None, f"没有「{title}」：{[x.title for x in h.state.old.notebook]}"
    return p


def test_pages_and_sources(old):
    e = migrate.migrate(old.rec)
    assert e.kind == ev.MIGRATE and "印象 2 条" in e.payload["about"]
    mine = page(old, "我记得的事")
    assert mine.pinned and mine.source == "迁移"
    assert mine.text.splitlines() == ["- 我喜欢看深海鱼（我自己的，留着）", "- 他那阵子老加班（他说的）"]
    assert page(old, "我知道的梗").pinned and "「又加班」" in page(old, "我知道的梗").text
    # 网上来的：来源记成网上，不随身
    for title in ("网上看到的", "网上看到的梗", "想跟他说的"):
        p = page(old, title)
        assert p.source == config.NOTE_WEB and not p.pinned, title
    assert "绝绝子" in page(old, "网上看到的梗").text and "绝绝子" not in page(old, "我知道的梗").text
    # 待说按迁移时算有没有过期：第一天早上那条过期了
    assert page(old, "想跟他说的").text == "- 跟他说说猫墨镜（10-25 记下）"
    # 每篇日记一页，同一天两篇的加编号；最新一版心情
    assert [page(old, t).text for t in ("日记 10-24", "日记 10-25", "日记 10-25（2）")] == \
        ["今天他一直在加班。", "又写了一篇。", "第二天。"]
    assert page(old, "心情").text == "有点闷" and not page(old, "心情").pinned
    # sources 是旧事件的 seq，指着对的那几条
    by_seq = {x.seq: x for x in old.log.all()}
    for n in notes(old.log):
        assert n.payload["by"] == "migrate" and n.payload["sources"]
        assert {by_seq[s].kind for s in n.payload["sources"]} <= {ev.IMPRESSION, ev.MEME, ev.SHARE, ev.DIARY, ev.MOOD}
    assert [by_seq[s].payload["text"] for s in next(n for n in notes(old.log)
                                                      if n.payload["title"] == "我记得的事").payload["sources"]] \
        == ["我喜欢看深海鱼", "他那阵子老加班"]
    # 人格、愿望、两本账、收藏夹不动：只多了 note 和 migrate
    first = min(n.seq for n in notes(old.log))
    assert {x.kind for x in old.log.all() if x.seq >= first} == {ev.NOTE, ev.MIGRATE}
    assert fold(old.log.all()) == old.state


def test_migrated_pages_preserve_source_origin(old):
    migrate.migrate(old.rec)
    # 迁移来的页照实标明来源：非网上的与网上来的分开标
    by_title = {n.payload["title"]: n for n in notes(old.log) if n.payload.get("by") == "migrate"}
    assert by_title["我记得的事"].payload["source"] != "网上"
    assert by_title["想跟他说的"].payload["source"] == "网上"


def test_only_once(old):
    assert migrate.migrate(old.rec) is not None
    before = list(old.log.all())
    assert migrate.migrate(old.rec) is None
    assert list(old.log.all()) == before


def test_new_body_archive_is_not_migrated(awake_at):
    rig = awake_at("06:50")
    rig.awake.boot()
    assert not rig.events(ev.MIGRATE) and not migrate.needed(rig.log)


def test_failure_halfway_leaves_nothing_then_retry_works(old, monkeypatch):
    real, n = old.rec.__class__.__call__, []

    def flaky(self, kind, payload):
        if kind == ev.NOTE and len(n) == 3:
            raise RuntimeError("写到一半断电了")
        n.append(kind)
        return real(self, kind, payload)

    monkeypatch.setattr(old.rec.__class__, "__call__", flaky)
    before = list(old.log.all())
    with pytest.raises(RuntimeError):
        migrate.migrate(old.rec)
    assert list(old.log.all()) == before  # 写了三页才出错，一页都没留下
    monkeypatch.undo()
    # 进程重启（状态从事件表重新折叠）再跑一次：完整迁一遍
    h2 = Hands(local(DAY, "09:00", days=3))
    h2.log.copy_in(old.log.all())
    h2.rec.sync()
    e = migrate.migrate(h2.rec)
    assert len(e.payload["pages"]) == len(notes(h2.log)) == 9
    h2.log.close()


def test_pinned_overflow_goes_to_unpinned_pages_not_lost():
    h = Hands(local(DAY, "09:00", days=1))
    h.seed(local(DAY, "07:00"), ev.BOOT, {"downtime_seconds": None, "activity": "sleep"})
    texts = [f"第{i:02d}条：" + "他说过的一件事" * 13 for i in range(60)]  # 旧身体最多留 60 条印象
    for t in texts:
        h.seed(local(DAY, "23:00"), ev.IMPRESSION, {"op": "add", "text": t, "source": "他", "keep": False})
    e = migrate.migrate(h.rec)
    pages = [x for x in h.state.old.notebook if x.title.startswith("我记得的事")]
    assert len(pages) >= 3 and pages[0].pinned and not any(x.pinned for x in pages[1:])
    assert pinned_chars(h.state.old.notebook) <= config.MIGRATE_PINNED_CHARS
    assert all(len(x.text) <= config.NOTE_CHARS for x in pages)
    assert e.payload["left"] == [x.title for x in pages[1:]] and "随身带不下" in e.payload["about"]
    # 一条都没丢
    lines = [line for x in pages for line in x.text.splitlines()]
    assert sorted(lines) == sorted(f"- {t}（他说的）" for t in texts)
    told = migrate.wake_text(e.payload)
    assert "「我记得的事」（随身）" in told and "这几页没随身" in told and "「我记得的事（2）」" in told
    h.log.close()


def test_command_line(tmp_path, monkeypatch, capsys):
    db = tmp_path / "events.db"
    log = ev.EventLog(db)
    past = DAY - timedelta(days=400)  # 命令行用真时钟：旧事件放在很早以前
    log.append(local(past, "07:00"), ev.BOOT, {"downtime_seconds": None, "activity": "sleep"})
    log.append(local(past, "23:00"), ev.IMPRESSION, {"op": "add", "text": "他那阵子老加班", "source": "他", "keep": False})
    log.close()
    run = lambda *a: (monkeypatch.setattr("sys.argv", ["dfy.migrate", "--db", str(db), *a]), migrate.main())  # noqa: E731
    run("--dry-run")
    out = capsys.readouterr().out
    assert "「我记得的事」" in out and "随身" in out and "他那阵子" not in out  # 只列标题和字数
    log = ev.EventLog(db)
    assert not [e for e in log.all() if e.kind == ev.NOTE]
    log.close()
    run()
    assert "写好了 1 页" in capsys.readouterr().out
    run()
    assert "不用迁" in capsys.readouterr().out


# ---- 换新身体：启动时自己迁，第一次醒来照实说一次 ----

def _wake_stimuli(rig):
    """每段会话开头那条刺激（醒来消息）。"""
    events = rig.events()
    return [next(x for x in events[i:] if x.kind == ev.STIMULUS).payload["text"]
            for i, e in enumerate(events) if e.kind == ev.SESSION_START]


def old_db(tmp_path, shutdown=True):
    """旧身体过了一个早上的档案（tests/old_archive.py）。"""
    db = tmp_path / "events.db"
    log = ev.EventLog(db)
    old_morning(log, DAY, shutdown=shutdown)
    log.close()
    return db


def test_new_body_migrates_on_boot_and_tells_once(tmp_path):
    db = old_db(tmp_path)

    rig = AwakeRig(local(DAY, "10:00"), db=db)
    rig.awake.boot()
    [m] = rig.events(ev.MIGRATE)
    assert m.seq > rig.events(ev.BOOT)[-1].seq  # 记下这次启动之后才迁
    rig.awake.run_until(local(DAY, "12:00"))
    # 重启：已经迁过，不再迁；接着旧会话，不再说
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "08:00", days=1))
    assert len(rig.events(ev.MIGRATE)) == 1
    first, *later = _wake_stimuli(rig)
    # 两次迁移在同一次启动里做完，醒来消息合成一段：身体变了、记忆也变了
    assert "你的身体和记忆都换了个形状" in first and "「心情」" in first and "之前在发呆" in first
    assert "身体换了运转方式" not in first
    assert "上次醒来以后改过的" not in first  # 迁过来的页在迁移那段里说过了
    assert later and not any("身体换了运转方式" in x for x in later)
    rig.log.close()


def test_replay_of_the_boot_that_migrated(tmp_path):
    """回放迁移那次启动：迁移在 boot 里，回放时照样重做一遍，和原记录一致。"""
    from dfy.replay import replay
    db = old_db(tmp_path, shutdown=False)
    rig = AwakeRig(local(DAY, "10:00"), db=db)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "12:00"))
    r = replay(rig.log, reason="测试回放", persona=rig.persona, clock=rig.clock)
    assert r.ok, r.divergence and r.divergence.why
    rig.log.close()


def test_first_wake_after_migration_does_not_tell_old_accesses(tmp_path):
    """旧档案迁移后首次醒来：历史 ev.ACCESS 事件一律不再播报给她。"""
    ACCESS_FACT = "病历被调阅"  # 旧身体的快照里告诉它的那一项
    db = tmp_path / "events.db"
    log = ev.EventLog(db)
    log.append(local(DAY, "07:00"), ev.BOOT, {"downtime_seconds": None, "activity": "sleep"})
    log.append(local(DAY, "08:00"), ev.ACCESS, {"who": "他", "what": "病历（日记）", "reason": "早就说过的那次"})
    log.append(local(DAY, "08:30"), ev.SNAPSHOT, {ACCESS_FACT: ["他看了你的病历（日记）。理由：早就说过的那次"]})
    log.append(local(DAY, "09:00"), ev.ACCESS, {"who": "他", "what": "病历（感觉）", "reason": "还没告诉它的这次"})
    log.close()
    rig = AwakeRig(local(DAY, "10:00"), db=db)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "12:00"))
    first = _wake_stimuli(rig)[0]
    assert "身体换了运转方式" in first
    assert "还没告诉它的这次" not in first and "早就说过的那次" not in first
    rig.log.close()
