"""网页上的图：在这边下载、放进缓存，交出字节给她看。

网上下载的图是不可信文件：只收公网地址上的 png / jpeg / webp / gif，按开头几个字节认格式（不信网站说的），
有大小上限，按内容的 sha256 起名（文件名不由网页决定）。只存、只交出字节，永不打开执行。
刚看过的放在缓存里；收不收藏是身体那边的事（收的那份存在身体的图片目录里）。
"""

import hashlib
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from plugins.common import remaining

MAX_BYTES = 8 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 20
MAX_REDIRECTS = 3
HOME = Path(os.environ.get("DFY_PICTURES_DIR", Path.home()))
CACHE_KEEP = 50  # 缓存里最多留几张刚看过、没收藏的
_NAME = re.compile(r"^[0-9a-f]{64}\.(png|jpg|webp|gif)$")
_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}


def sniff(data: bytes) -> str | None:
    """按开头几个字节认格式；认不出就不是我们收的图。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


# 拿一个地址上的图：返回字节。真的用 httpx；测试里换成假的
Fetch = Callable[[str], bytes]


def http_fetch(safe: Callable[[str], bool]) -> Fetch:
    def fetch(url: str) -> bytes:
        deadline = time.monotonic() + remaining(FETCH_TIMEOUT_SECONDS)

        def left() -> float:
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise ToolError("下载图超时")
            return seconds

        try:
            with httpx.Client(follow_redirects=False) as http:
                for _ in range(MAX_REDIRECTS + 1):
                    if not safe(url):
                        raise ToolError(f"这个地址不开：{url[:200]}")
                    with http.stream("GET", url, timeout=left(), headers={"Accept": "image/*"}) as r:
                        left()
                        if r.is_redirect:
                            url = urljoin(url, r.headers.get("location", ""))
                            continue
                        if r.status_code != 200:
                            raise ToolError(f"图没打开：HTTP {r.status_code}")
                        data = bytearray()
                        for chunk in r.iter_bytes():
                            left()
                            if len(data) + len(chunk) > MAX_BYTES:
                                raise ToolError("图太大了，没下载")
                            data += chunk
                        left()
                        return bytes(data)
        except httpx.HTTPError as e:
            raise ToolError(f"图没打开：{type(e).__name__}") from e
        raise ToolError("跳转太多次，没打开")

    return fetch


class Store:
    """缓存（刚看过的）。文件名就是内容的 sha256。"""

    def __init__(self, home: Path = HOME):
        self.cache = home / "picture-cache"

    def put(self, data: bytes) -> dict:
        mime = sniff(data)
        if mime is None:
            raise ToolError("这不是能看的图（只看 png / jpeg / webp / gif）")
        if len(data) > MAX_BYTES:
            raise ToolError("图太大了")
        name = f"{hashlib.sha256(data).hexdigest()}.{_EXT[mime]}"
        self.cache.mkdir(parents=True, exist_ok=True)
        path = self.cache / name
        if not path.exists():
            partial = path.with_name(f"{name}.{os.getpid()}.{threading.get_ident()}.partial")
            try:
                partial.write_bytes(data)
                partial.replace(path)
            finally:
                partial.unlink(missing_ok=True)
        self._trim_cache()
        return {"file": name, "type": mime, "bytes": len(data)}

    def _trim_cache(self) -> None:
        files = []
        for path in self.cache.iterdir():
            if not _NAME.fullmatch(path.name):
                continue
            try:
                files.append((path.stat().st_mtime, path))
            except FileNotFoundError:
                continue
        files.sort()
        for _, old in files[:max(0, len(files) - CACHE_KEEP)]:
            old.unlink(missing_ok=True)


def _checked(name: str) -> str:
    if not _NAME.match(name):
        raise ToolError("文件名不对")
    return name
