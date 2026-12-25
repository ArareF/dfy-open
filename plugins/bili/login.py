"""扫码登录它的 B 站号：只在工作室里跑，你在场，用 B 站 App 扫终端里的二维码。

  docker compose exec -u 10003 -w /opt/dfy studio /opt/venv/bin/python -m plugins.bili.login

在工作室里临时另开一个 chromium（全新的临时用户目录，开在工作室的虚拟屏幕上）打开海外版的登录页
（登完回到 https://www.bilibili.com/zh-Hans），二维码由
官方前端自己申请、自己轮询（10-25：直接调扫码接口，新号确认时被回 48007"当前账号暂不支持在本APP登录"；
11-01 查明是码申请成了国内版，这个号只认国际版的码，见 LOGIN_URL）。
这里只旁听页面的网络请求：截下二维码画到终端，照实报扫码进度；登录上以后取出 cookie，关掉这个 chromium、
删掉临时目录。不借用它日常逛网页的那个浏览器：那边每走一步都会关掉别的标签页（10-25 扫码时正撞上它在逛），
它的浏览器也就从来不沾 B 站的登录态。

扫码还是登录不了时，加 --paste：他在自己电脑的浏览器里打开
https://www.bilibili.com/zh-Hans 登录，抄下几个 cookie
按提示粘进来（隐藏输入），先验证登录上了再存。

只看现在登得怎样，加 --check（后面可以再跟一个有字幕的 BV 号）：登没登着、号的等级、绑没绑手机、凭证哪天到期、
B 站说要不要刷新、那个视频的字幕出不出得来。不打印任何凭证的值。

凭证写进账号那块盘里的 COOKIE_FILE（只有作品用户读得到），身体那边拿不到。大约半年过期，过期了再扫一次。
"""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Protocol

import httpx

from .api import (COOKIE_FILE, LOCALE_JSON, LOCALE_PARAM, NAV, REFERER, TIMEOUT_SECONDS, USER_AGENT, Bili, BiliError,
                  load_cookies, save_cookies, sessdata_expiry)

# 直接开海外版登录页，登完回到国际版首页。不带 site=OVERSEAS 时页面先按国内版（mobi_app web_cn）
# 申请一张码、再跳海外版申请第二张（11-01 实测），这里取的是第一张，这个号扫国内版的码被回 48007。
LOGIN_URL = ("https://passport.bilibili.com/login?goUrl=https%3A%2F%2Fwww.bilibili.com%2Fzh-Hans"
             "&site=OVERSEAS&lang=zh-Hans")
QR_GENERATE = "/x/passport-login/web/qrcode/generate"
QR_POLL = "/x/passport-login/web/qrcode/poll"
COOKIE_URLS = [
    "https://www.bilibili.com/", "https://www.bilibili.com/zh-Hans",
    "https://api.bilibili.com/", "https://passport.bilibili.com/",
]
CDP_PORT = 9333  # 只监听本机；和它日常的 chromium（9223）分开
DISPLAY = ":99"  # 工作室的虚拟屏幕（studio/browser.py）
WAIT_SECONDS = 200  # 二维码 180 秒失效，多等一点
SCANNED, WAITING, EXPIRED = 86090, 86101, 86038


class LoginFailed(RuntimeError):
    pass


class LoginPage(Protocol):
    """官方登录页。真的在下面的 ChromiumLoginPage；测试里换成假的。"""

    def watch(self, seconds: float) -> Iterator[tuple[str, dict]]:
        """打开登录页，依次交出页面收到的扫码接口响应：("generate" | "poll", 响应 json)。"""

    def cookies(self) -> dict[str, str]: ...

    def forget(self) -> None:
        """关掉登录用的浏览器，不留下任何登录态。"""


def print_qr(url: str) -> None:
    import segno

    segno.make(url, error="l").terminal(compact=True)
    print(f"\n用 B 站 App 扫上面的二维码（3 分钟内有效）。扫不出来就把这个地址转成二维码：\n{url}\n")


def login(page: LoginPage, cookie_file: Path = COOKIE_FILE, show: Callable[[str], None] = print_qr,
          say: Callable[[str], None] = print, transport: httpx.BaseTransport | None = None) -> str:
    """扫码登录，存下凭证。返回登录上的昵称。"""
    try:
        _wait(page, show, say)
        cookies = page.cookies()
    finally:
        page.forget()
    if not cookies.get("SESSDATA") or not cookies.get("bili_jct"):
        raise LoginFailed("登录成功了，但浏览器里没拿到凭证")
    # 扫码结果里的 refresh_token 不存：从来不用，存了就会被当成 cookie 发给每个接口
    return _keep(cookies, cookie_file, transport)


PASTE_FIELDS = (("SESSDATA", True), ("bili_jct", True), ("DedeUserID", False), ("buvid3", False))


def paste(ask: Callable[[str, bool], str], cookie_file: Path = COOKIE_FILE,
          transport: httpx.BaseTransport | None = None) -> str:
    """扫码登录不了时：他在自己电脑的浏览器里打开国际版
    https://www.bilibili.com/zh-Hans 登录，把几个 cookie 抄过来。
    ask(名字, 是否隐藏输入) 读一个值。先验证登录上了再存。返回昵称。"""
    cookies = {name: ask(name, secret).strip() for name, secret in PASTE_FIELDS}
    missing = [k for k, v in cookies.items() if not v and k != "buvid3"]
    if missing:
        raise LoginFailed(f"少了：{'、'.join(missing)}")
    odd = [k for k, v in cookies.items() if not v.isascii() or any(c in v for c in "; ")]
    if odd:
        raise LoginFailed(f"像是抄错了（有不该有的字符）：{'、'.join(odd)}")
    return _keep(cookies, cookie_file, transport)


def _keep(cookies: dict[str, str], cookie_file: Path, transport: httpx.BaseTransport | None) -> str:
    """问一次 B 站这些凭证登没登录上，登录上了才存。返回昵称。"""
    http = httpx.Client(transport=transport, timeout=TIMEOUT_SECONDS,
                        headers={"User-Agent": USER_AGENT, "Referer": REFERER})
    header = "; ".join(f"{k}={v}" for k, v in cookies.items() if v)
    try:
        body = http.get(NAV, headers={"Cookie": header}, params={LOCALE_PARAM: LOCALE_JSON}).json()
    except ValueError as e:
        raise LoginFailed("B 站回的东西看不懂，没存") from e
    me = (body.get("data") if isinstance(body, dict) else None) or {}
    if not me.get("isLogin"):
        raise LoginFailed("B 站说这些凭证没登录上，没存")
    save_cookies({k: v for k, v in cookies.items() if v}, cookie_file)
    return str(me.get("uname", ""))


def _wait(page: LoginPage, show: Callable[[str], None], say: Callable[[str], None]) -> dict:
    """看着官方页面一步步走：出码、扫到、确认。返回登录成功那次轮询的 data。"""
    shown = told = False
    for kind, body in page.watch(WAIT_SECONDS):
        data = body.get("data") or {}
        if body.get("code") != 0:
            raise LoginFailed(f"B 站说：{body.get('code')} {body.get('message', '')}")
        if kind == "generate":
            show(data["url"])
            shown, told = True, False
            continue
        code = data.get("code")
        if code == 0:
            return data
        if code == EXPIRED:
            raise LoginFailed("二维码过期了，重新跑一次")
        if code == SCANNED and not told:
            say("扫到了，在手机上点确认")
            told = True
        elif code not in (WAITING, SCANNED):
            raise LoginFailed(f"B 站说：{code} {data.get('message', '')}")
    raise LoginFailed("等太久了，重新跑一次" if shown else "登录页一直没出二维码")


class ChromiumLoginPage:
    """临时开一个 chromium，经 CDP 打开官方登录页，只旁听、不点不填。"""

    def __init__(self):
        self._endpoint = f"http://127.0.0.1:{CDP_PORT}"
        self._http = httpx.Client(timeout=TIMEOUT_SECONDS)
        self._profile: str | None = None
        self._proc: subprocess.Popen | None = None
        self._ws = None
        self._events: deque[dict] = deque()
        self._ids = iter(range(1, 1 << 30))

    def watch(self, seconds: float) -> Iterator[tuple[str, dict]]:
        from websockets.sync.client import connect

        self._profile = tempfile.mkdtemp(prefix="bili-login-")
        self._proc = subprocess.Popen(
            ["chromium", "--no-sandbox", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
             f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={self._profile}", "about:blank"],
            env=os.environ | {"DISPLAY": DISPLAY}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        tab = self._first_tab()
        self._ws = connect(tab["webSocketDebuggerUrl"], max_size=16 * 1024 * 1024)
        self._send("Network.enable", {})
        self._send("Page.navigate", {"url": LOGIN_URL})
        wanted: dict[str, str] = {}  # requestId → generate / poll
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            msg = self._next(deadline)
            if msg is None:
                break
            params = msg.get("params") or {}
            if msg.get("method") == "Network.responseReceived":
                url = params["response"]["url"]
                kind = "generate" if QR_GENERATE in url else "poll" if QR_POLL in url else None
                if kind:
                    wanted[params["requestId"]] = kind
            elif msg.get("method") == "Network.loadingFinished" and params.get("requestId") in wanted:
                rid = params["requestId"]
                r = self._send("Network.getResponseBody", {"requestId": rid})
                text = base64.b64decode(r["body"]).decode() if r.get("base64Encoded") else r["body"]
                yield wanted.pop(rid), json.loads(text)

    def cookies(self) -> dict[str, str]:
        cookies = self._send("Network.getCookies", {"urls": COOKIE_URLS})["cookies"]
        return {c["name"]: c["value"] for c in cookies if c["domain"].lstrip(".").endswith("bilibili.com")}

    def forget(self) -> None:
        if self._ws is not None:
            self._ws.close()
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()
        if self._profile is not None:
            shutil.rmtree(self._profile, ignore_errors=True)

    def _first_tab(self) -> dict:
        """等这个 chromium 的调试端口起来，拿到它开的那个标签页。"""
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            try:
                tabs = [t for t in self._http.get(f"{self._endpoint}/json/list").json() if t.get("type") == "page"]
                if tabs:
                    return tabs[0]
            except httpx.HTTPError:
                pass  # 还没起来
            time.sleep(0.3)
        raise LoginFailed("登录用的浏览器没起来")

    def _send(self, method: str, params: dict) -> dict:
        n = next(self._ids)
        self._ws.send(json.dumps({"id": n, "method": method, "params": params}))
        while True:
            msg = json.loads(self._ws.recv(timeout=TIMEOUT_SECONDS))
            if msg.get("id") == n:
                if "error" in msg:
                    raise LoginFailed(f"浏览器拒绝了 {method}：{msg['error'].get('message')}")
                return msg.get("result", {})
            if "method" in msg:
                self._events.append(msg)  # 等回复时到的事件先存着

    def _next(self, deadline: float) -> dict | None:
        if self._events:
            return self._events.popleft()
        try:
            return json.loads(self._ws.recv(timeout=max(0.1, deadline - time.monotonic())))
        except TimeoutError:
            return None


def check(bili: Bili, bvid: str | None = None, say: Callable[[str], None] = print) -> int:
    """说现在登得怎样（不打印凭证的值）。登着返回 0，没登着、掉了返回 1。"""
    state = bili.login_state
    if state == "out":
        say("没登录：凭证文件里没有登录的凭证，要他扫码登录。")
        return 1
    if state == "lost":
        say("登录掉了：凭证还在，B 站却说没登录。要他重新扫码登录（扫不了就 --paste）。")
        return 1
    me = bili.me
    say(f"登着：{me.get('uname') or '（没说昵称）'}，等级 {me.get('level') if me.get('level') is not None else '不知道'}，"
        f"{'绑了手机' if me.get('mobile') else '没绑手机'}")
    expiry = sessdata_expiry(load_cookies(bili.cookie_file))
    say(f"凭证到期：{expiry.isoformat() if expiry else '看不出来'}")
    refresh = bili.needs_refresh()
    say({True: "B 站说凭证要刷新了（这里不会自己刷，快到期时重新扫码）", False: "B 站说凭证还不用刷新",
         None: "问不出凭证要不要刷新"}[refresh])
    if bvid:
        try:
            v = bili.video(bvid)
            sub = bili.subtitle(v["aid"], v["cid"])
        except BiliError as e:
            say(f"字幕没取到：{e}")
        else:
            say(f"字幕出得来：{sub.strip().splitlines()[0][:60]}" if sub and sub.strip() else "这个视频没有字幕")
    return 0


def _ask(name: str, secret: bool) -> str:
    import getpass

    prompt = f"{name}（粘贴后回车{'，不显示' if secret else ''}{'；留空就现要一个' if name == 'buvid3' else ''}）："
    return getpass.getpass(prompt) if secret else input(prompt)


def main() -> None:
    args = sys.argv[1:]
    if "--check" in args:
        rest = [a for a in args if a != "--check"]
        try:
            sys.exit(check(Bili(), rest[0] if rest else None))
        except (BiliError, OSError) as e:
            print(f"没查成：{e}", file=sys.stderr)
            sys.exit(1)
    try:
        name = paste(_ask) if "--paste" in sys.argv[1:] else login(ChromiumLoginPage())
    except (LoginFailed, httpx.HTTPError, OSError) as e:
        print(f"没登录上：{e}", file=sys.stderr)
        sys.exit(1)
    print(f"登录好了：{name}。凭证在 {COOKIE_FILE}，插件下一次请求就会用上，不用重启。")


if __name__ == "__main__":
    main()
