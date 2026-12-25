import sqlite3
import tarfile
from datetime import timedelta
from pathlib import Path

import pytest

from dfy import backup, config, his_files
from dfy import events as ev
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.simworld import local

from .conftest import DAY


def test_backup_packs_event_log_and_views(tmp_path):
    data = tmp_path / "data"
    log = EventLog(data / "events.db")
    log.append(local(DAY, "10:00"), ev.MESSAGE_IN, {"text": "hi"})
    (data / "人格.md").write_text("我是它。", encoding="utf-8")
    originals = [his_files.save(b"original", "a" + ext, data / config.IMAGES_DIR.name)
                 for ext in (".db", ".tmp", ".partial")]
    clock = SimClock(local(DAY, "04:30"))

    pack = backup.run_once(clock, data, tmp_path / "backups")
    log.close()

    assert pack.name == "dfy-20261024-0430.tar.gz"
    out = tmp_path / "out"
    with tarfile.open(pack) as tar:
        assert set(tar.getnames()) == {"events.db", "人格.md", *("images/files/" + f["file"] for f in originals)}
        tar.extractall(out, filter="data")
    copy = sqlite3.connect(out / "events.db")
    assert copy.execute("SELECT payload FROM events").fetchall() == [('{"text": "hi"}',)]
    copy.close()
    assert (out / "人格.md").read_text(encoding="utf-8") == "我是它。"
    for entry in originals:
        assert his_files.path_of(entry, out / config.IMAGES_DIR.name).read_bytes() == b"original"


def test_peek_pictures_are_not_backed_up(tmp_path):
    """窥屏的图（images/peek）只留一天、过眼的（images/seen，没人抓着）留一周，都不进备份；转好等着重发的那份
    （images/sent）从原图转得出来，也不进；别的图照旧打包。"""
    data = tmp_path / "data"
    log = EventLog(data / "events.db")
    log.close()
    for sub in ("web", config.PEEK_IMAGES, config.SEEN_IMAGES, config.SENT_IMAGES):
        (data / config.IMAGES_DIR.name / sub).mkdir(parents=True)
        (data / config.IMAGES_DIR.name / sub / "a.jpg").write_bytes(b"x")
    pack = backup.run_once(SimClock(local(DAY, "04:30")), data, tmp_path / "backups")
    with tarfile.open(pack) as tar:
        assert sorted(tar.getnames()) == ["events.db", "images/web/a.jpg"]


def test_prune_keeps_newest(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    clock = SimClock(local(DAY, "04:30"))
    for _ in range(5):
        backup.run_once(clock, data, tmp_path / "backups", keep=3)
        clock.wait_until(clock.now() + timedelta(days=1), None)
    names = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert names == ["dfy-20261026-0430.tar.gz", "dfy-20261027-0430.tar.gz", "dfy-20261028-0430.tar.gz"]


def test_next_run_is_in_life_timezone():
    assert backup.next_run(local(DAY, "03:00")) == local(DAY, "04:30")
    assert backup.next_run(local(DAY, "04:30")) == local(DAY + timedelta(days=1), "04:30")
    assert backup.next_run(local(DAY, "04:30")).tzinfo == config.LIFE_TZ


def test_failed_backup_leaves_nothing_behind(tmp_path, monkeypatch):
    data = tmp_path / "data"
    log = EventLog(data / "events.db")
    log.append(local(DAY, "10:00"), ev.MESSAGE_IN, {"text": "hi"})
    (data / "人格.md").write_text("我是它。", encoding="utf-8")
    real = tarfile.TarFile.add

    def full(self, name, arcname=None, **kw):
        if arcname == "人格.md":
            raise OSError("盘满了")
        return real(self, name, arcname, **kw)

    monkeypatch.setattr(tarfile.TarFile, "add", full)
    backups = tmp_path / "backups"
    with pytest.raises(OSError):
        backup.run_once(SimClock(local(DAY, "04:30")), data, backups)
    log.close()
    assert list(backups.iterdir()) == []  # 半截的包和数据库副本都删了，不会一天天攒在备份盘上


# ---- 工作室的作品目录（10-29）：另打一个包，装依赖的不带，读不了的跳过 ----

def studio_works(tmp_path):
    works = tmp_path / "studio"
    for rel, text in (("main.py", "print(1)"), ("site/index.html", "<h1>hi</h1>"), (".studio/jobs.json", "{}"),
                      (".venv/lib/x.py", "装的"), ("node_modules/a/index.js", "装的"), ("src/__pycache__/a.pyc", "缓存"),
                      (".local/lib/python3.13/site-packages/m.py", "装的"), (".local/bin/tool", "#!/bin/sh"),
                      (".pylib/PIL/__init__.py", "装的"), (".pylib_ov/openvino/__init__.py", "装的"),
                      (".git/HEAD", "ref: main")):
        (works / rel).parent.mkdir(parents=True, exist_ok=True)
        (works / rel).write_text(text, encoding="utf-8")
    (works / "link").symlink_to("/etc/passwd")
    return works


def test_studio_backup_skips_dependencies_and_keeps_links_as_links(tmp_path):
    works = studio_works(tmp_path)
    private = [".config/chromium/settings.dat", ".xprofile/Default/Preferences",
               ".local/share/pki/nssdb/key4.db", "starpost/cred.json"]
    pip = [f".tmp/pip-{kind}-a0b1_c2d/info" for kind in ("install", "metadata", "modern-metadata", "ephem-wheel-cache")]
    keep = [".tmp/草稿.txt", "作品/.config/主题", "作品/.tmp/pip-install-a0b1_c2d/info", "starpost/main.py"]
    for name in private + pip + keep:
        (works / name).parent.mkdir(parents=True, exist_ok=True)
        (works / name).write_text("示例", encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    backup.run_once(SimClock(local(DAY, "04:30")), data, tmp_path / "backups", studio_dir=works)
    pack = tmp_path / "backups" / "studio-20261024-0430.tar.gz"
    with tarfile.open(pack) as tar:
        names = set(tar.getnames())
        assert tar.getmember("link").issym() and tar.getmember("link").linkname == "/etc/passwd"
    assert {"main.py", "site/index.html", ".studio/jobs.json", ".local/bin/tool", ".git/HEAD"} <= names
    assert set(keep) <= names
    assert names.isdisjoint(private + pip)
    assert not [n for n in names if ".venv" in n or "node_modules" in n or "__pycache__" in n or "site-packages" in n
                or ".pylib" in n]
    assert (tmp_path / "backups" / "dfy-20261024-0430.tar.gz").exists()  # 档案那份照常


def test_studio_backups_are_pruned_on_their_own(tmp_path):
    works = studio_works(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    clock = SimClock(local(DAY, "04:30"))
    for _ in range(config.STUDIO_BACKUP_KEEP + 2):
        backup.run_once(clock, data, tmp_path / "backups", studio_dir=works)
        clock.wait_until(clock.now() + timedelta(days=1), None)
    packs = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert len([p for p in packs if p.startswith("studio-")]) == config.STUDIO_BACKUP_KEEP
    assert len([p for p in packs if p.startswith("dfy-")]) == config.STUDIO_BACKUP_KEEP + 2


def test_unreadable_studio_files_are_skipped_not_fatal(tmp_path, monkeypatch):
    works = studio_works(tmp_path)
    real_open = open

    def picky(path, *a, **kw):
        if str(path).endswith("main.py"):
            raise PermissionError("只有作品自己能读")
        return real_open(path, *a, **kw)

    monkeypatch.setattr("builtins.open", picky)
    pack, skipped = backup.make_studio_backup(works, tmp_path / "backups", local(DAY, "04:30"))
    monkeypatch.undo()
    with tarfile.open(pack) as tar:
        assert "main.py" not in tar.getnames() and "site/index.html" in tar.getnames()
    assert skipped == 1


def test_a_failed_studio_backup_does_not_spoil_the_archive_one(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()

    def broken(*_, **kw):
        raise OSError("盘满了")

    monkeypatch.setattr(tarfile.TarFile, "add", broken)
    pack = backup.run_once(SimClock(local(DAY, "04:30")), data, tmp_path / "backups", studio_dir=studio_works(tmp_path))
    assert list(pack.parent.iterdir()) == [pack]


def test_studio_backup_switch(monkeypatch):
    monkeypatch.setenv("DFY_BACKUP_STUDIO_DIR", "/studio")
    monkeypatch.delenv("DFY_BACKUP_STUDIO", raising=False)
    assert backup.studio_dir_from_env() == Path("/studio")  # 默认开
    for off in ("0", "false", "off"):
        monkeypatch.setenv("DFY_BACKUP_STUDIO", off)
        assert backup.studio_dir_from_env() is None
    monkeypatch.setenv("DFY_BACKUP_STUDIO", "1")
    monkeypatch.delenv("DFY_BACKUP_STUDIO_DIR")
    assert backup.studio_dir_from_env() is None  # 没挂作品目录就不备份


def test_mirror_keeps_a_second_copy_pruned_on_its_own(tmp_path):
    works = tmp_path / "works"
    (works / "site").mkdir(parents=True)
    (works / "site" / "index.html").write_text("<p>hi</p>", encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    (data / "人格.md").write_text("我是它。", encoding="utf-8")
    ssd, hdd = tmp_path / "ssd", tmp_path / "hdd"
    hdd.mkdir()
    (hdd / "dfy-20261001-0430.tar.gz").write_bytes(b"old")  # 切换前机械盘上的旧包照样按份数清
    clock = SimClock(local(DAY, "04:30"))
    for _ in range(4):
        backup.run_once(clock, data, ssd, keep=3, studio_dir=works, mirror_dir=hdd)
        clock.wait_until(clock.now() + timedelta(days=1), None)
    names = sorted(p.name for p in ssd.iterdir())
    assert sorted(p.name for p in hdd.iterdir()) == names  # 两边一样，没有半截的 .partial
    assert len([n for n in names if n.startswith("dfy-")]) == 3
    assert len([n for n in names if n.startswith("studio-")]) == config.STUDIO_BACKUP_KEEP
    for n in names:
        assert (ssd / n).read_bytes() == (hdd / n).read_bytes()


def test_a_failed_mirror_does_not_spoil_the_primary_backup(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()

    def broken(*_):
        raise OSError("机械盘没挂上")

    monkeypatch.setattr(backup.shutil, "copyfile", broken)
    pack = backup.run_once(SimClock(local(DAY, "04:30")), data, tmp_path / "ssd", mirror_dir=tmp_path / "hdd")
    assert pack.exists()
    assert list((tmp_path / "hdd").iterdir()) == []  # 半截的不留


def test_mirror_switch(monkeypatch):
    monkeypatch.delenv("DFY_BACKUP_MIRROR_DIR", raising=False)
    assert backup.mirror_dir_from_env() is None
    monkeypatch.setenv("DFY_BACKUP_MIRROR_DIR", "")
    assert backup.mirror_dir_from_env() is None  # compose 里宿主机没设就是空的
    monkeypatch.setenv("DFY_BACKUP_MIRROR_DIR", "/backups-mirror")
    assert backup.mirror_dir_from_env() == Path("/backups-mirror")
