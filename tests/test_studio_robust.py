"""工作室重启后的任务记录、凭证读取异常。不起进程，本机也能跑。"""

from io import BytesIO
from types import SimpleNamespace

from studio import redact
from studio.jobs import Jobs
from studio.workspace import Workspace


def test_stopping_a_finished_resident_job_persists_its_exit(tmp_path, monkeypatch):
    """停下时才发现它已经退了。下一个 tick 没有新的变化，重启后也不能把它当成还在跑。"""
    workspace = Workspace(tmp_path, worker_uid=None)
    done = SimpleNamespace(pid=1, stdout=BytesIO(), poll=lambda: 0, returncode=0)
    monkeypatch.setattr(workspace, "spawn", lambda *_: done)
    monkeypatch.setattr("studio.jobs._append", lambda *_: None)
    jobs = Jobs(workspace)
    jobs.start_job("once", "true", resident=True)
    assert "已经没在跑了" in jobs.stop_job("once")
    jobs.tick()
    assert Jobs(workspace).jobs["once"]["state"] == "exited"


def test_unreadable_job_records_are_kept_aside_not_silently_emptied(tmp_path):
    """任务记录读不出来：当空的起，但原件留一份，不让下一次保存把定时任务全盖没了。"""
    (tmp_path / "schedule.json").write_text('{"news": {"command": "echo 1", "every": 5', encoding="utf-8")  # 写了一半
    (tmp_path / "jobs.json").write_text('{"ticker": {"command": "sleep 1"}}', encoding="utf-8")
    jobs = Jobs(SimpleNamespace(state_dir=lambda *a: tmp_path, clock=None))
    assert jobs.schedules == {} and list(jobs.jobs) == ["ticker"]
    assert (tmp_path / "schedule.json.broken").read_text(encoding="utf-8").startswith('{"news"')
    jobs._save()
    assert (tmp_path / "schedule.json.broken").exists()  # 保存不碰留下的那份


def test_masking_keeps_the_last_known_secrets_when_the_folder_cannot_be_read(tmp_path, monkeypatch):
    """凭证目录这会儿读不了：沿用上一次读到的，不把打码整个关掉。"""
    r = redact.Redactor(tmp_path)
    monkeypatch.setattr(redact, "_collect", lambda root, named=(): ("s3cret-token",))
    assert r("key=s3cret-token") == f"key={redact.MASK}"
    r._loaded = float("-inf")  # 到了该重新读的时候
    monkeypatch.setattr(redact, "_collect", lambda root, named=(): None)
    assert r("key=s3cret-token") == f"key={redact.MASK}"
