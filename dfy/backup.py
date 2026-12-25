"""每日备份 data/（第 14 节）：事件表和记忆视图打成一个包，保留最近几份。

事件表用 SQLite 在线备份复制，身体正在写也能拿到一致的副本；只读打开，备份进程动不了原件。
事件表是 WAL 模式（dfy/events.py）：只读挂载的数据目录里，身体在跑（-wal、-shm 都在）照常能读；
身体好好关掉以后这两个文件没了，只读打开会失败，这时没有人在写，按不可变文件读主库（读完查一遍完整性）。
其余文件（他发来的图 images/ 等）原样打进包里；窥屏的图（images/peek/）、过眼的图（images/seen/）、转好等着重发的图（images/sent/）不打。副本先写在备份目录里（不占 /tmp 的内存），打完包就删。

双份（10-31）：包先打在主备份目录（服务器上是固态），再原样拷一份到镜像目录（DFY_BACKUP_MIRROR_DIR，机械盘），
两边各自只留最近几份。固态那份恢复快、挡误删和档案损坏；它和数据在同一块固态上，盘坏了靠机械盘那份。
镜像没拷成不影响主备份那份，日志里留着；恢复时先用主备份目录的包。

工作室的作品目录（10-29，DFY_BACKUP_STUDIO 不是 0 就备份，默认开）：另打一个 studio-*.tar.gz，保留 STUDIO_BACKUP_KEEP 份。
装依赖、缓存的目录（STUDIO_SKIP）不带，重装就有；符号链接照原样存成链接、不跟进去；
作品盘根下的已知私有资料和 pip 临时目录在遍历前排除，分别计数。其他读不了的条目单独告警。

    python -m dfy.backup          # 常驻：每天到点备份一次
    python -m dfy.backup --once   # 立刻备份一次就退出
"""

import argparse
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import threading
from contextlib import ExitStack, closing
from datetime import datetime, timedelta
from pathlib import Path

from . import config
from .clock import Clock, RealClock

log = logging.getLogger("dfy.backup")

_PREFIX = "dfy-"
STUDIO_PREFIX = "studio-"  # 工作室作品目录的包
_SUFFIX = ".tar.gz"
_PARTIAL = ".partial"  # 还没写完的
_TEMP = (_PARTIAL, ".tmp")
_ORIGINAL_STEM = re.compile(r"[0-9a-f]{64}")  # files.keep_original 的 SHA-256 文件名
# SQLite 的附属文件不单独打包：在线备份出来的副本已经包含了它们的内容
_SQLITE_SIDECARS = ("-journal", "-wal", "-shm")
# 这几个图片子目录不进备份，身体自己清：窥屏的（11-10 用户定，只留一天）、过眼的（11-29 他定，没人抓着、留一周）、
# 转好等着重发的（images/sent，从原图随时转得出来）
_SKIP_IMAGES = (config.PEEK_IMAGES, config.SEEN_IMAGES, config.SENT_IMAGES)


def _scan_failed(error: OSError) -> None:
    raise error


def make_backup(data_dir: Path, backup_dir: Path, now: datetime) -> Path:
    """把 data_dir 打成一个包放进 backup_dir，返回包的路径。"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    name = f"{_PREFIX}{now.astimezone(config.LIFE_TZ):%Y%m%d-%H%M}{_SUFFIX}"
    target = backup_dir / name
    partial = backup_dir / (name + _PARTIAL)
    copy = backup_dir / (name + ".db" + _PARTIAL)  # 数据库副本：打进包就删
    try:
        with tarfile.open(partial, "w:gz") as tar:
            # 先复制根目录的事件表，再枚举它引用的媒体。目录读失败不能拿空包替换旧备份。
            images = data_dir / config.IMAGES_DIR.name
            for folder, dirs, files in data_dir.walk(on_error=_scan_failed):
                if folder == images:
                    dirs[:] = [d for d in dirs if d not in _SKIP_IMAGES]
                for filename in sorted(files):
                    path = folder / filename
                    rel = path.relative_to(data_dir)
                    # keep_original 按「内容哈希.原后缀」保存，.db、.tmp、.partial 都可能是原件。
                    original = rel.parts[0] == images.name and _ORIGINAL_STEM.fullmatch(path.stem)
                    if not original and filename.endswith(_SQLITE_SIDECARS + _TEMP):
                        continue
                    if not original and path.suffix == ".db":
                        _sqlite_copy(path, copy)
                        tar.add(copy, arcname=str(rel))
                        copy.unlink()
                    elif path.is_file():
                        tar.add(path, arcname=str(rel))
        partial.replace(target)
    except BaseException:
        # 半截的包和副本不留：prune 只认完整的包，留着就永远没人删
        partial.unlink(missing_ok=True)
        copy.unlink(missing_ok=True)
        raise
    return target


def _sqlite_copy(src: Path, dst: Path) -> None:
    uri = f"{src.resolve().as_uri()}?mode=ro"
    with ExitStack() as stack:
        source = stack.enter_context(closing(sqlite3.connect(uri, uri=True)))
        try:
            source.execute("SELECT 1 FROM sqlite_master LIMIT 1")
            immutable = False
        except sqlite3.OperationalError:
            # 只读挂载 + WAL：身体好好关掉、-wal 和 -shm 都删了，就开不了。没有 -wal 说明没人在写，主库就是全部
            source.close()
            if Path(f"{src}-wal").exists():
                raise
            source = stack.enter_context(closing(sqlite3.connect(uri + "&immutable=1", uri=True)))
            immutable = True
        dst.unlink(missing_ok=True)
        dest = stack.enter_context(closing(sqlite3.connect(dst)))
        source.backup(dest)
        # 按不可变读的时候身体刚好启动、往主库里写了：副本可能是半截的，这次就不算备份成功
        if immutable and dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError(f"{src} 的副本不完整：备份时身体正在启动？")


def make_studio_backup(studio_dir: Path, backup_dir: Path, now: datetime) -> tuple[Path, int]:
    """把工作室的作品目录打成一个包。返回（包的路径，读不了跳过的文件数）。"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    name = f"{STUDIO_PREFIX}{now.astimezone(config.LIFE_TZ):%Y%m%d-%H%M}{_SUFFIX}"
    target = backup_dir / name
    partial = backup_dir / (name + _PARTIAL)
    skipped = 0
    private = pip_temp = 0

    def skip_unreadable(error: OSError) -> None:
        nonlocal skipped
        if Path(error.filename) == studio_dir or not isinstance(error, (PermissionError, FileNotFoundError)):
            raise error
        skipped += 1

    try:
        with tarfile.open(partial, "w:gz") as tar:
            for top, dirs, files in os.walk(studio_dir, onerror=skip_unreadable):
                here = Path(top)
                dirs[:] = sorted(d for d in dirs if d not in config.STUDIO_SKIP)
                # 遍历副本，排除的目录同时从 os.walk 的待访问列表移走，避免进入私有目录。
                for entry in [*dirs, *sorted(files)]:
                    path = here / entry
                    rel = path.relative_to(studio_dir).as_posix()
                    if rel in config.STUDIO_PRIVATE_PATHS:
                        private += 1
                        if entry in dirs:
                            dirs.remove(entry)
                        continue
                    if re.fullmatch(config.STUDIO_PIP_TEMP, rel) and entry in dirs:
                        pip_temp += 1
                        dirs.remove(entry)
                        continue
                    if entry.endswith(_TEMP) and (path.is_symlink() or not path.is_dir()):
                        continue
                    if not (path.is_symlink() or path.is_file() or path.is_dir()):
                        continue  # 管道、套接字之类不打包
                    try:
                        if path.is_file() and not path.is_symlink():
                            with open(path, "rb"):
                                pass  # 先试着打开：读不了的跳过，不让整个包失败
                    except (PermissionError, FileNotFoundError):
                        skipped += 1
                        continue
                    # 写包一旦开始，失败可能已经留下半截文件头，整包作废。
                    tar.add(path, arcname=rel, recursive=False)
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    log.info("工作室按规则排除：私有路径 %d 处，pip 临时目录 %d 个", private, pip_temp)
    if skipped:
        log.warning("工作室备份另有 %d 个条目无权读取或已消失", skipped)
    return target, skipped


def prune(backup_dir: Path, keep: int, prefix: str = _PREFIX) -> list[Path]:
    """只留最近 keep 份，返回删掉的。删的是备份副本，原件（档案）永不删。"""
    packs = sorted(backup_dir.glob(f"{prefix}*{_SUFFIX}"))
    old = packs[:-keep] if keep > 0 else packs
    for p in old:
        p.unlink()
    return old


def mirror(pack: Path, mirror_dir: Path) -> Path:
    """把打好的包原样拷进镜像目录：先写成 .partial，大小对上了再改名，半截的不留。"""
    mirror_dir.mkdir(parents=True, exist_ok=True)
    target = mirror_dir / pack.name
    partial = mirror_dir / (pack.name + _PARTIAL)
    try:
        shutil.copyfile(pack, partial)
        if partial.stat().st_size != pack.stat().st_size:
            raise OSError(f"拷到 {mirror_dir} 的 {pack.name} 大小对不上")
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return target


def _mirror_and_prune(pack: Path, mirror_dir: Path | None, keep: int, prefix: str) -> None:
    """镜像一份、按同样的份数清掉镜像目录里旧的。没拷成只记日志：主备份那份已经在了。"""
    if mirror_dir is None:
        return
    try:
        mirror(pack, mirror_dir)
        for p in prune(mirror_dir, keep, prefix):
            log.info("删掉镜像里的旧备份 %s", p.name)
        log.info("镜像完成 %s → %s", pack.name, mirror_dir)
    except Exception:
        log.exception("镜像到 %s 失败", mirror_dir)


def next_run(now: datetime, at: tuple[int, int] = config.BACKUP_AT) -> datetime:
    """下一次备份时间：生活时区的 at 点，今天已过就是明天。"""
    local = now.astimezone(config.LIFE_TZ)
    run = local.replace(hour=at[0], minute=at[1], second=0, microsecond=0)
    if run <= local:
        run = (run + timedelta(days=1)).replace(hour=at[0], minute=at[1])
    return run


def run_once(clock: Clock, data_dir: Path, backup_dir: Path, keep: int = config.BACKUP_KEEP,
             studio_dir: Path | None = None, mirror_dir: Path | None = None) -> Path:
    pack = make_backup(data_dir, backup_dir, clock.now())
    for p in prune(backup_dir, keep):
        log.info("删掉旧备份 %s", p.name)
    log.info("备份完成 %s", pack.name)
    _mirror_and_prune(pack, mirror_dir, keep, _PREFIX)
    if studio_dir is not None:
        try:
            run_studio_once(clock, studio_dir, backup_dir, mirror_dir=mirror_dir)
        except Exception:
            # 工作室的包没打成不影响档案的那份；日志里留着
            log.exception("工作室备份失败")
    return pack


def run_studio_once(clock: Clock, studio_dir: Path, backup_dir: Path,
                    keep: int = config.STUDIO_BACKUP_KEEP, mirror_dir: Path | None = None) -> Path | None:
    if not studio_dir.is_dir():
        log.warning("工作室作品目录 %s 不在，这次没备份", studio_dir)
        return None
    pack, skipped = make_studio_backup(studio_dir, backup_dir, clock.now())
    for p in prune(backup_dir, keep, STUDIO_PREFIX):
        log.info("删掉旧的工作室备份 %s", p.name)
    log.info("工作室备份完成 %s，意外跳过 %d 个条目", pack.name, skipped)
    _mirror_and_prune(pack, mirror_dir, keep, STUDIO_PREFIX)
    return pack


def studio_dir_from_env() -> Path | None:
    """DFY_BACKUP_STUDIO 是 0 / false / no / off 就不备份工作室；作品目录挂在 DFY_BACKUP_STUDIO_DIR（compose.yaml）。"""
    if os.environ.get("DFY_BACKUP_STUDIO", "1").strip().lower() in ("0", "false", "no", "off", ""):
        return None
    folder = os.environ.get("DFY_BACKUP_STUDIO_DIR")
    return Path(folder) if folder else None


def mirror_dir_from_env() -> Path | None:
    """镜像目录挂在 DFY_BACKUP_MIRROR_DIR（compose.yaml：宿主机设了才有值）；没设就只存一份。"""
    folder = os.environ.get("DFY_BACKUP_MIRROR_DIR", "").strip()
    return Path(folder) if folder else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="立刻备份一次就退出")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    backup_dir = Path(os.environ.get("DFY_BACKUP_DIR", config.BACKUP_DIR))
    studio_dir = studio_dir_from_env()
    mirror_dir = mirror_dir_from_env()
    clock = RealClock()

    def daily() -> None:
        # 数据盘挂载异常时目录可能仍在，不能让空目录打出的包逐日挤掉两块盘上的好备份。
        if not config.DB_PATH.is_file():
            raise FileNotFoundError(f"事件表不在，停止本次备份：{config.DB_PATH}")
        run_once(clock, config.DATA_DIR, backup_dir, studio_dir=studio_dir, mirror_dir=mirror_dir)

    if args.once:
        daily()
        return
    never = threading.Event()
    while True:
        t = next_run(clock.now())
        log.info("下一次备份 %s", t.isoformat())
        clock.wait_until(t, never)
        try:
            daily()
        except Exception:
            # 一次失败不退出，明天照常；日志里留着，监视器以后读这里
            log.exception("备份失败")


if __name__ == "__main__":
    main()
