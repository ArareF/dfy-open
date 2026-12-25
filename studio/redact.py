"""凭证打码（第 5 节）：工作室里放着它自己账号的凭证（只读挂进来的 secrets 目录，作品进程读得到）。
工具结果交回身体之前，把凭证原文换成"［凭证已打码］"，免得它们进会话、进事件表。

只能尽量：对 secrets 目录里每个文件的内容做精确匹配——每一行（# 开头的注释不算）、`键=值` / `键: 值` 的值、
JSON 里的字符串、按 Tab 分列的行（油管的 cookies.txt）的最后一列。多行的凭证（比如私钥）一行一行地换。
另外点名的几个文件（她账号那块盘里 B 站、油管的凭证）同样处理：那块盘里还有浏览器的整个用户目录，不整个去扫。
这几个文件里除了登录凭证还有界面语言这类短的设置（zh-Hans），照 MIN_CHARS 打会把网址里同样的字也打掉，
所以只打够长的（MIN_NAMED_CHARS）：登录凭证都是长串。
改了写法（base64、拆开、大小写）的认不出来；太短的（不到 MIN_CHARS）不换，免得把常见的字也打掉。
"""

import json
import logging
import threading
import time
from pathlib import Path

from .localpath import open_regular

log = logging.getLogger(__name__)

MASK = "［凭证已打码］"
MIN_CHARS = 6
MIN_NAMED_CHARS = 20  # 点名的凭证文件里的值至少这么长才打码
MAX_FILE_BYTES = 64 * 1024  # 凭证文件不会很大；更大的只看开头这么多
MAX_FILES = 200
REFRESH_SECONDS = 10  # 凭证文件多久重新读一次（用户放了新的，不用重启工作室）


class Redactor:
    def __init__(self, secrets_dir: Path | None, files: tuple[Path, ...] = ()):
        self.dir = secrets_dir
        self.files = tuple(files)  # 另外点名的凭证文件（不在 secrets 目录里）
        self._lock = threading.Lock()
        self._values: tuple[str, ...] = ()
        self._loaded = float("-inf")

    def values(self) -> tuple[str, ...]:
        if self.dir is None and not self.files:
            return ()
        with self._lock:
            if time.monotonic() - self._loaded >= REFRESH_SECONDS:
                fresh = _collect(self.dir, self.files)
                if fresh is None:
                    # 凭证目录这会儿读不了：沿用上一次读到的，不把打码整个关掉（11-13 复盘第 35 条）
                    log.warning("凭证目录读不了，打码沿用上一次读到的 %s 项", len(self._values))
                else:
                    self._values = fresh
                self._loaded = time.monotonic()
            return self._values

    def __call__(self, text: str) -> str:
        for value in self.values():
            if value in text:
                text = text.replace(value, MASK)
        return text


def _collect(root: Path | None, named: tuple[Path, ...] = ()) -> tuple[str, ...] | None:
    """凭证目录里、点名的那几个文件里要打码的那些值；目录读不了是 None（和"里面没有凭证"不是一回事）。"""
    found: set[str] = set()
    try:
        files = [] if root is None else sorted(
            p for p in root.rglob("*") if p.is_file() and not p.is_symlink())[:MAX_FILES]
    except OSError:
        return None
    named = [p for p in named if p.is_file() and not p.is_symlink()]
    for path in files + named:
        try:
            with open_regular(path.parent, path) as f:
                text = f.read(MAX_FILE_BYTES).decode("utf-8", errors="ignore")
        except OSError:
            log.warning("凭证文件 %s 读不了，它里面的值这一轮不打码", path.name)
            continue
        found |= {v for v in _pieces(text) if len(v) >= MIN_NAMED_CHARS} if path in named else _pieces(text)
    # 长的先换：一个凭证包含另一个时，不让短的先把长的拆坏
    return tuple(sorted((v for v in found if len(v) >= MIN_CHARS), key=len, reverse=True))


def _pieces(text: str) -> set[str]:
    out = set()
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#HttpOnly_"):
            line = line.removeprefix("#HttpOnly_")  # cookies.txt 里这样开头的是一条真的 cookie，不是注释
        elif line.startswith("#"):
            continue  # 注释是自己写的说明，不是凭证
        out.add(line)
        if "\t" in line:
            out.add(line.rsplit("\t", 1)[1].strip())  # 按 Tab 分列的（cookies.txt）：值在最后一列
        for sep in ("=", ":"):
            if sep in line:
                out.add(line.split(sep, 1)[1].strip().strip("'\""))
    try:
        data = json.loads(text)
    except ValueError:
        return out
    stack = [data]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            out.add(item.strip())
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return out
