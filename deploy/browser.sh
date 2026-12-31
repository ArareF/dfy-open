#!/bin/bash
set -euo pipefail
export HOME=/state
mkdir -p /state/profile /state/.config /state/.cache
rm -f /state/profile/SingletonLock /state/profile/SingletonSocket /state/profile/SingletonCookie

x11vnc -display "$DISPLAY" -localhost -nopw -forever -shared -skip_lockkeys -rfbport 5900 &
websockify --web=/usr/share/novnc 6080 localhost:5900 &
# Chrome 的调试口留在回环；只有宿主防火墙放行的 her 能连转发口。
socat TCP-LISTEN:9222,bind=0.0.0.0,reuseaddr,fork TCP:127.0.0.1:9223 &

# 直接启动官方正式版 Google Chrome，不经 Playwright 拉起，避免 --enable-automation 导致 Google 拒登。
google-chrome \
  --no-sandbox \
  --disable-dev-shm-usage \
  --no-first-run \
  --no-default-browser-check \
  --mute-audio \
  --window-position=0,0 \
  --window-size=1280,800 \
  --user-data-dir=/state/profile \
  --remote-debugging-port=9223 \
  --remote-debugging-address=127.0.0.1 \
  about:blank &
chrome_pid=$!

python - "$chrome_pid" <<'PY' &
import os
import sys
import time
import urllib.request

pid = int(sys.argv[1])
time.sleep(15)
missed = 0
while True:
    try:
        os.kill(pid, 0)
    except OSError:
        os._exit(1)
    try:
        with urllib.request.urlopen("http://127.0.0.1:9223/json/version", timeout=5) as r:
            missed = 0 if r.status == 200 else missed + 1
    except OSError:
        missed += 1
    if missed >= 3:
        os._exit(1)
    time.sleep(30)
PY
wait -n
exit 1
