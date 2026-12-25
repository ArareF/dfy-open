"""身体进程的同目录原子写入；他发来的原文件（语音、文件）按内容存一份。"""

import hashlib
import os
import re
import threading
from pathlib import Path

_SUFFIX = re.compile(r"\.[a-z0-9]{1,8}")


def atomic_write(path: Path, data: bytes) -> None:
    pending = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.partial")
    try:
        pending.write_bytes(data)
        try:
            pending.replace(path)
        except PermissionError:
            # Windows 并发换名时可能拒绝第二个写入者。只有目标已完整写成相同内容才算成功。
            if os.name != "nt" or not path.is_file() or path.read_bytes() != data:
                raise
    finally:
        pending.unlink(missing_ok=True)


def keep_original(data: bytes, filename: str, folder: Path, fallback: str) -> str:
    """原样按内容的 sha256 存进 folder（同一份只存一次），后缀照原文件名，认不出用 fallback。返回存的文件名。"""
    suffix = Path(filename).suffix.lower()
    name = hashlib.sha256(data).hexdigest() + (suffix if _SUFFIX.fullmatch(suffix) else fallback)
    path = folder / name
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(path, data)
    return name


def original_path(entry: dict, folder: Path, what: str) -> Path:
    """keep_original 存的那份。只认纯文件名：引用来自事件表，不让它指到目录外面去。"""
    name = entry.get("file") or ""
    if Path(name).name != name or not name:
        raise OSError(f"{what}文件名不合法：{name!r}")
    return folder / name
