"""外围读写失败时的资源回收与同名文件并发写入。"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

from dfy import backup, cold_start, config, images
from dfy.clock import SimClock
from dfy.pet import PetChannel

from .test_pet import TOKEN, at


def test_media_writers_can_publish_the_same_image(tmp_path, monkeypatch):
    writing, written = Barrier(2), Barrier(2)
    write = Path.write_bytes
    staged_paths = []

    def staged(path, data):
        staged_paths.append(path)
        writing.wait(2)
        size = write(path, data)
        written.wait(2)
        return size

    monkeypatch.setattr(Path, "write_bytes", staged)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: images.save(b"pixels", "image/png", tmp_path), range(2)))
    assert results[0] == results[1]
    assert len(set(staged_paths)) == 2
    assert list(tmp_path.iterdir()) == [tmp_path / results[0]["file"]]


def test_backup_excludes_temporary_files(tmp_path):
    folder = tmp_path / "source"
    folder.mkdir()
    for name in ("done.png", "done.png.1.2.partial", "state.tmp"):
        (folder / name).write_bytes(b"pixels")
    target = tmp_path / "backups"
    body = backup.make_backup(folder, target, at("10:00"))
    studio, _ = backup.make_studio_backup(folder, target, at("10:00"))
    for path in (body, studio):
        with backup.tarfile.open(path) as archive:
            assert archive.getnames() == ["done.png"]


def test_cold_start_closes_event_log_on_failure(tmp_path, monkeypatch):
    closed = Event()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    monkeypatch.setattr("sys.argv", ["cold_start", "--db", str(tmp_path / "archive.db")])
    monkeypatch.setattr(cold_start, "EventLog", lambda _: SimpleNamespace(close=closed.set, since=lambda _: []))
    monkeypatch.setattr(cold_start, "load_dotenv", lambda _: None)
    monkeypatch.setattr(cold_start, "DeepSeek", lambda *args: None)
    monkeypatch.setattr(cold_start, "read_seeds", lambda _: [])

    def fail(*args):
        raise cold_start.ColdStartError("测试失败")

    monkeypatch.setattr(cold_start, "cold_start", fail)
    with pytest.raises(SystemExit, match="测试失败"):
        cold_start.main()
    assert closed.is_set()


def test_audio_only_scene_does_not_need_a_frame_directory():
    pet = PetChannel(TOKEN, None, None, SimClock(at("10:00")))
    assert pet._scene_detail("电脑", {"sound": [{"ago": 0, "text": "你好"}]})["sound"][0]["text"] == "你好"
