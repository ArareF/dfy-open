"""把它自己的号的 cookie 导进它逛网页的那个 chromium（10-30：给 X 用；谷歌等别的网站同样可以）。

他在自己电脑浏览器的无痕窗口里登录它的号，用扩展导出这个网站的 cookies.txt（Netscape 格式），
关掉无痕窗口（别点退出登录，退出会让这批 cookie 作废），然后在自己电脑上把文件经 ssh 喂进来：

  Get-Content -Raw x-cookies.txt | ssh user@服务器 "cd ~/dfy && docker compose exec -T -u 10003 -w /opt/dfy studio /opt/venv/bin/python -m plugins.browser.login"

文件只经过他的电脑和这条管道，不落在服务器的盘上；cookie 经 CDP 写进 chromium 的用户目录（账号那块盘），
和它日常逛网页的是同一个浏览器，导完马上生效，不用重启。只打印每个网站导了几个，不打印值。
导进来以后它打开这个网站就是登录后的样子。逛的几步照旧只跳转和读取；在 X 上动手的几样（点赞、回复、发帖这些，
server.py）默认关着，身体那边开了才会点按钮、打字、发。
"""

import json
import os
import sys
import time
from collections import Counter

import httpx
from websockets.sync.client import connect

ENDPOINT = os.environ.get("BROWSER_CDP", "http://127.0.0.1:9223")  # studio/browser.py 开的本机调试端口


def parse(text: str) -> list[dict]:
    """Netscape cookies.txt → CDP 的 cookie。过期了的不要。"""
    out, now = [], time.time()
    for raw in text.splitlines():
        line = raw.strip()
        http_only = line.startswith("#HttpOnly_")
        if http_only:
            line = line[len("#HttpOnly_"):]
        elif not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 7:
            raise ValueError("不是 Netscape 格式的 cookies.txt（每行应该是 7 列，用 Tab 分开）")
        domain, _, path, secure, expires, name, value = fields
        cookie = {"name": name, "value": value, "domain": domain, "path": path or "/",
                  "secure": secure.upper() == "TRUE", "httpOnly": http_only}
        if expires.strip() not in ("", "0"):
            cookie["expires"] = float(expires)
            if cookie["expires"] < now:
                continue
        out.append(cookie)
    return out


def load(cookies: list[dict], endpoint: str = ENDPOINT) -> None:
    """浏览器那一层的连接：不碰它正在看的标签页。"""
    ws_url = httpx.get(f"{endpoint}/json/version", timeout=10).json()["webSocketDebuggerUrl"]
    with connect(ws_url, open_timeout=10) as ws:
        ws.send(json.dumps({"id": 1, "method": "Storage.setCookies", "params": {"cookies": cookies}}))
        while True:
            msg = json.loads(ws.recv(timeout=10))
            if msg.get("id") == 1:
                if "error" in msg:
                    raise RuntimeError(f"浏览器没收下：{msg['error'].get('message')}")
                return


def main() -> int:
    if sys.stdin.isatty():
        print("把 cookies.txt 经管道喂进来，见这个文件开头的说明", file=sys.stderr)
        return 2
    try:
        cookies = parse(sys.stdin.read())
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    if not cookies:
        print("文件里没有没过期的 cookie", file=sys.stderr)
        return 1
    load(cookies)
    for site, n in sorted(Counter(c["domain"].lstrip(".") for c in cookies).items()):
        print(f"{site}：导进 {n} 个")
    return 0


if __name__ == "__main__":
    sys.exit(main())
