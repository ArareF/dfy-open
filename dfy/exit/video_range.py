"""截视频时临时借道本机，把文件请求拆成有首尾的小块。"""
import asyncio
import re
from urllib.parse import urlsplit

import httpx
from aiohttp import web

from .. import config


def direct(stream):
    parts = urlsplit(stream["url"])
    protocol = stream.get("protocol", "")
    return (parts.scheme in ("http", "https") and not stream["live"]
            and not any(kind in protocol for kind in ("m3u8", "dash", "ism"))
            and not parts.path.lower().endswith((".m3u8", ".mpd", ".ism", ".isml")))


class RangeRelay:
    def __init__(self, streams):
        self.streams = streams
        self.tasks = set()
        self.errors = []

    async def __aenter__(self):
        self.http = httpx.AsyncClient(timeout=config.EXIT_SECONDS, follow_redirects=True)
        app = web.Application()
        app.router.add_get("/{index}", self.serve)
        self.runner = web.AppRunner(app, access_log=None, handler_cancellation=True)
        try:
            await self.runner.setup()
            await web.TCPSite(self.runner, "127.0.0.1", 0).start()
        except BaseException:
            await self.runner.cleanup()
            await self.http.aclose()
            raise
        port = self.runner.addresses[0][1]
        self.urls = [f"http://127.0.0.1:{port}/{i}" if direct(s) else s["url"]
                     for i, s in enumerate(self.streams)]
        return self

    async def __aexit__(self, *_):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.runner.cleanup()
        await self.http.aclose()

    def check(self):
        if self.errors:
            raise OSError("\n".join(self.errors))

    async def serve(self, request):
        task = asyncio.current_task()
        transport = request.transport
        self.tasks.add(task)
        response = web.StreamResponse()
        try:
            stream = self.streams[int(request.match_info["index"])]
            try:
                wanted = request.http_range
            except ValueError:
                return web.Response(status=416)
            start, stop = wanted.start or 0, wanted.stop
            total = None
            # 后缀范围先用一个字节查全长，仍不向网站发开放结尾的请求。
            suffix = start < 0
            offset = 0 if suffix else start
            while total is None or offset < stop:
                end = offset if suffix else offset + config.WEB_VIDEO_CHUNK_BYTES - 1
                if stop is not None:
                    end = min(end, stop - 1)
                headers = httpx.Headers(stream["headers"])
                headers["Range"] = f"bytes={offset}-{end}"
                headers["Accept-Encoding"] = "identity"
                async with self.http.stream("GET", stream["url"], headers=headers) as upstream:
                    if upstream.status_code >= 400:
                        if not response.prepared:
                            if upstream.status_code != 416:  # 问到文件末尾之后，不算没取到
                                self.errors.append(f"HTTP {upstream.status_code}: {upstream.url}")
                            return web.Response(status=upstream.status_code, headers={
                                k: v for k, v in upstream.headers.items() if k == "content-range"})
                        raise OSError(f"HTTP {upstream.status_code}: {upstream.url}")
                    if upstream.status_code == 200 and not response.prepared:
                        # 不支持 Range 的源仍按 200 顺序传，不能把整份文件冒充请求的片段。
                        if "content-length" in upstream.headers:
                            response.content_length = int(upstream.headers["content-length"])
                        await response.prepare(request)
                        if request.method != "HEAD":
                            async for data in upstream.aiter_raw():
                                await response.write(data)
                        await response.write_eof()
                        return response
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", upstream.headers.get("content-range", ""))
                    if upstream.status_code != 206 or not match:
                        raise OSError(f"视频文件没有返回字节范围: {upstream.url}")
                    first, last, size = map(int, match.groups())
                    if first != offset or last != min(end, size - 1) or (total is not None and total != size):
                        raise OSError(f"视频文件返回的范围不完整: {upstream.url}")
                    total = size
                    if suffix:
                        offset = max(0, total + start)
                        start, stop, suffix = offset, total, False
                        continue
                    stop = min(stop, total) if stop is not None else total
                    if not response.prepared:
                        response.set_status(206 if "Range" in request.headers else 200)
                        response.headers["Accept-Ranges"] = "bytes"
                        response.content_length = stop - start
                        if response.status == 206:
                            response.headers["Content-Range"] = f"bytes {start}-{stop - 1}/{total}"
                        await response.prepare(request)
                        if request.method == "HEAD":
                            return response
                    received = 0
                    async for data in upstream.aiter_raw():
                        received += len(data)
                        if received > last - first + 1:
                            raise OSError(f"视频块超出声明范围: {upstream.url}")
                        await response.write(data)
                    if received != last - first + 1:
                        raise OSError(f"视频块没有取全: {upstream.url}")
                    offset = last + 1
            await response.write_eof()
            return response
        except ConnectionResetError:
            # ffmpeg 取够就断开，不能把这当成网站出错。
            return response
        except (httpx.HTTPError, OSError) as error:
            self.errors.append(str(error))
            if response.prepared:
                # 已发过响应头只能截断连接；保留未满足的 Content-Length，不能伪装正常结尾。
                transport.abort()
                return response
            return web.Response(status=502)
        finally:
            self.tasks.remove(task)
