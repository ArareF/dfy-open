#!/bin/bash
set -euo pipefail
export HOME=/state
x11vnc -display "$DISPLAY" -localhost -nopw -forever -shared -rfbport 5900 &
websockify --web=/usr/share/novnc 6080 localhost:5900 &
# Chromium 的调试口留在回环；只有宿主防火墙放行的 her 能连转发口。
socat TCP-LISTEN:9222,bind=0.0.0.0,reuseaddr,fork TCP:127.0.0.1:9223 &
python - <<'PY' &
import asyncio
from playwright.async_api import Error, async_playwright

async def main():
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            "/state/profile", headless=False,
            args=["--remote-debugging-port=9223", "--mute-audio"])
        probe = await context.new_page()
        missed = 0
        while True:
            await asyncio.sleep(30)
            try:
                async with asyncio.timeout(5):
                    await probe.evaluate("1")
                missed = 0
            except (TimeoutError, Error):
                missed += 1
                if missed == 3:
                    import os
                    os._exit(1)

asyncio.run(main())
PY
wait -n
exit 1
