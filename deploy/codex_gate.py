"""仅转发 Codex 的 HTTPS 隧道，不解密、不记录请求。"""
import asyncio
import re

HOSTS = {b"chatgpt.com:443", b"auth.openai.com:443", b"api.openai.com:443"}
TUNNEL_TIMEOUT = 330  # 对齐画图 300 秒上限（dfy/config.py 的 DRAW_DEADLINE_SECONDS）并留余量


async def copy(reader, writer):
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()
    writer.write_eof()


async def tunnel(reader, writer):
    upstream = None
    try:
        async with asyncio.timeout(TUNNEL_TIMEOUT):
            first = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n", 1)[0].split()
            if len(first) != 3 or first[0] != b"CONNECT" or (
                first[1] not in HOSTS and not re.fullmatch(rb"sdmnt[a-z0-9]+[.]oaiusercontent[.]com:443", first[1])
            ):
                writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            remote, upstream = await asyncio.open_connection(first[1][:-4].decode(), 443)
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await asyncio.gather(copy(reader, upstream), copy(remote, writer))
    except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as e:
        print(type(e).__name__, flush=True)
    finally:
        writer.close()
        if upstream:
            upstream.close()


async def main():
    server = await asyncio.start_server(tunnel, "0.0.0.0", 8181)
    await server.serve_forever()


asyncio.run(main())
