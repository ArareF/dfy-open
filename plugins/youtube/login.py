"""登录它的油管（谷歌）号：把 cookies.txt 存进账号那块盘，油管那一家每次调用都带上（10-30）。

谷歌的应用专用密码只能收发邮件，登不了网页；服务器上拿密码登谷歌也会被风控拦。所以和 B 站的 --paste 一样：
他在自己电脑浏览器的无痕窗口里登录它的号、打开 https://www.youtube.com ，用扩展导出 youtube.com 的
cookies.txt（Netscape 格式），关掉无痕窗口（别点退出登录，退出会让这批 cookie 作废），再经 ssh 喂进来：

  Get-Content -Raw youtube-cookies.txt | ssh user@服务器 "cd ~/dfy && docker compose exec -T -u 10003 -w /opt/dfy studio /opt/venv/bin/python -m plugins.youtube.login"

只留油管和谷歌的 cookie；先拿它看一次首页推荐，看得到才存（存进 COOKIE_FILE，只有作品用户读得到）。
文件只经过他的电脑和这条管道，不落在服务器的盘上。不打印 cookie 的值。
"""

import sys
import tempfile
from pathlib import Path

from plugins.common import save_private

from .api import COOKIE_FILE, LOGIN_COOKIES, YouTube, YouTubeError

HEADER = "# Netscape HTTP Cookie File\n"
_SITES = ("youtube.com", "google.com")


def keep(text: str) -> list[str]:
    """油管和谷歌的那几行（Netscape 格式，HttpOnly 的行以 #HttpOnly_ 开头）。"""
    out = []
    for line in text.splitlines():
        fields = line.removeprefix("#HttpOnly_").split("\t")
        host = fields[0].removeprefix(".").lower()
        if len(fields) == 7 and any(host == site or host.endswith("." + site) for site in _SITES):
            out.append(line)
    return out


def save(lines: list[str], path: Path = COOKIE_FILE) -> None:
    save_private(path, HEADER + "\n".join(lines) + "\n")


def main() -> int:
    if sys.stdin.isatty():
        print("把 cookies.txt 经管道喂进来，见这个文件开头的说明", file=sys.stderr)
        return 2
    lines = keep(sys.stdin.read())
    if not any(f"\t{name}\t" in line for line in lines for name in LOGIN_COOKIES):
        print("文件里没有登录了谷歌账号的 cookie（要在登录状态下导出 youtube.com 的）", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as d:
        trial = Path(d) / "cookies.txt"
        save(lines, trial)
        try:
            n = len(YouTube(cookie_file=trial).recommend())
        except YouTubeError as e:
            print(f"拿这批 cookie 看首页推荐没成功，没存：{e}", file=sys.stderr)
            return 1
        save(keep(trial.read_text(encoding="utf-8")))  # yt-dlp 用完会写回刷新过的
    print(f"登录上了：首页推荐看得到 {n} 个视频。存好了，不用重启插件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
