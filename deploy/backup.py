"""部署：在线备份数据库，只收灵魂、收藏、作品和沙盒的长期资料。"""
from contextlib import closing, ExitStack
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tarfile
import tempfile


def database(source, target):
    uri = source.resolve().as_uri() + "?mode=ro"
    with ExitStack() as stack:
        reader = stack.enter_context(closing(sqlite3.connect(uri, uri=True)))
        try:
            reader.execute("SELECT name FROM sqlite_master LIMIT 1")
        except sqlite3.OperationalError:
            reader.close()
            if Path(str(source) + "-wal").exists():
                raise
            reader = stack.enter_context(closing(sqlite3.connect(uri + "&immutable=1", uri=True)))
        with closing(sqlite3.connect(target)) as writer:
            reader.backup(writer)
            if writer.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("备份数据库没有通过完整性检查")


def copy(source, target):
    # 沙盒里的程序能自己放链接，跟着走会读到别处去
    if source.is_symlink():
        return
    if source.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        for child in source.iterdir():
            if child.name not in ("__pycache__", "node_modules", ".git"):
                copy(child, target / child.name)
    elif source.suffix == ".sqlite3":
        database(source, target)
    elif not source.name.endswith((".sqlite3-wal", ".sqlite3-shm", ".sqlite3-journal", ".pyc")):
        shutil.copyfile(source, target)


def main(root=Path("/source"), output=Path("/backup")):
    os.umask(0o077)
    for old in output.glob("pending-*"):
        shutil.rmtree(old)
    with tempfile.TemporaryDirectory(prefix="pending-", dir=output) as temporary:
        stage = Path(temporary)
        her = stage / "data"
        her.mkdir()
        database(root / "her/dfy.sqlite3", her / "dfy.sqlite3")
        copy(root / "her/soul", her / "soul")
        if (root / "her/私事.txt").exists():
            copy(root / "her/私事.txt", her / "私事.txt")
        (her / "files").mkdir()
        with closing(sqlite3.connect(her / "dfy.sqlite3")) as db:
            names = {r[0] for r in db.execute("SELECT file FROM pictures WHERE name!=''")}
            names.update(json.loads(r[0])["file"] for r in db.execute("SELECT raw FROM hands WHERE kind='work'"))
        for name in names:
            source = root / "her/files" / name
            if not source.exists():
                continue
            target = her / "files" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            copy(source, target)
        sandbox = her / "sandbox"
        sandbox.mkdir()
        for name in ("data", "tools", "works", "sites", "workspace", "runtime.sqlite3"):
            source = root / "sandbox" / name
            if source.exists():
                copy(source, sandbox / name)
        coder = stage / "coder"
        coder.mkdir()
        for name in ("jobs.sqlite3", "login/sessions", "login/archived_sessions"):
            source = root / "coder" / name
            if source.exists():
                target = coder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                copy(source, target)
        copy(root / "env/her.env", stage / ".env")
        (stage / "deploy").mkdir()
        for name in ("sandbox.env", "coder.env"):
            copy(root / "env" / name, stage / "deploy" / name)
        pending = output / "latest.tar.gz.part"
        with tarfile.open(pending, "w:gz") as archive:
            for path in stage.iterdir():
                archive.add(path, arcname=path.name)
        pending.chmod(0o600)
        pending.replace(output / "latest.tar.gz")


if __name__ == "__main__":
    main()
