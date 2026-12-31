"""Codex 专用 HTTPS 隧道；该进程能出网，Codex 所在网络只能到这里。"""
import asyncio
import re

from dfy import config

HOSTS = (b"chatgpt.com:443", b"auth.openai.com:443", b"api.openai.com:443")


async def copy(source, target):
    while data := await source.read(config.CODER_BYTES):
        target.write(data)
        await target.drain()
    target.write_eof()


async def connect(reader, writer):
    try:
        async with asyncio.timeout(config.CREATIVE_SECONDS):
            line = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")[0].split()
            if len(line) != 3 or line[0] != b"CONNECT" or not (
                    line[1] in HOSTS or re.fullmatch(rb"sdmnt[a-z0-9]+\.oaiusercontent\.com:443", line[1])):
                writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                await writer.drain()
                return
            remote, outgoing = await asyncio.open_connection(line[1][:-4].decode(), 443)
            try:
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await writer.drain()
                await asyncio.gather(copy(reader, outgoing), copy(remote, writer))
            finally:
                outgoing.close()
                await outgoing.wait_closed()
    except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass  # 隧道断开，CLI 会报告失败；不记录凭据和签名地址。
    finally:
        writer.close()
        await writer.wait_closed()


async def main():
    server = await asyncio.start_server(connect, "0.0.0.0", config.CODER_HTTP_PORT)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
