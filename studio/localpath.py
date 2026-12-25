"""从工作室根目录逐层打开已解析的路径。"""

import os
import stat
from contextlib import contextmanager
from pathlib import Path

NOFOLLOW = hasattr(os, "O_NOFOLLOW") and os.open in os.supports_dir_fd


@contextmanager
def parent_fd(root: Path, path: Path, *, create: bool = False, uid: int | None = None):
    """调用方已解析合法的链接。实际打开时，每一级都拒绝后来换上的链接。"""
    parts = path.relative_to(root).parts[:-1]
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in parts:
            made = False
            if create:
                try:
                    os.mkdir(part, dir_fd=fd)
                    made = True
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            if made and uid is not None:
                os.fchown(fd, uid, uid)
        yield fd
    finally:
        os.close(fd)


def open_regular(root: Path, path: Path):
    """打开普通文件。Linux 上先打开描述符再检查类型，管道也不会卡住。"""
    if not NOFOLLOW:
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(path)
        return path.open("rb")
    with parent_fd(root, path) as parent:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise FileNotFoundError(path)
            return os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
