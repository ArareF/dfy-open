"""工作室里那个登着她账号的 chromium：服务起来时开在虚拟屏幕（Xvfb）上，一直开着；退出了、不应答了就重新开。

「逛」（作品目录里的 工具/plugins/run.py）每次调用起一个进程，连它的调试端口（CDP，只听本机）。它和 Xvfb 都是作品用户的
进程，挂在一个看管人下面（Workspace.spawn 登记过）：清扫（Workspace.sweep）不会把它们当成没人管的杀掉。
账号都在浏览器的用户目录里（accounts 那块盘：不在作品目录里，不进每天的备份，展示页看不到）。
下载一律拒绝：镜像里写了托管策略（deploy/studio.Dockerfile），驾驶它的那一头每次连上也会再设一遍（plugins/browser/cdp.py）。
容器本身就是沙盒，chromium 自带的沙盒在容器里起不来，关掉。
"""

import logging
import shlex
import threading
import time
import urllib.request
from pathlib import Path

from .workspace import Workspace

log = logging.getLogger(__name__)

PORT = 9223  # chromium 的调试端口（只听本机）；工具那一头按环境变量 BROWSER_CDP 连
DISPLAY = ":99"
SCREEN = "1920x1080x24"
CACHE_BYTES = 300 * 1024 * 1024  # 浏览器缓存的上限：accounts 那块盘不在作品目录的上限里，这里单独限
RESTART_SECONDS = 5  # 退出以后隔多久重新开
PROBE_SECONDS = 60  # 多久问一次它还应答不
PROBE_MISSES = 3  # 连着几次不应答就杀掉重新开
BOOT_SECONDS = 60  # 刚开的这么久以内不应答不算


def command(profile: Path) -> str:
    """开 Xvfb 和 chromium 的那条 shell 命令。容器重启后上一次的进程没了、锁还留着，先清掉，不然两样都起不来。"""
    n = DISPLAY.lstrip(":")
    where = shlex.quote(str(profile))
    return (f"rm -f /tmp/.X{n}-lock /tmp/.X11-unix/X{n} {where}/SingletonLock {where}/SingletonSocket {where}/SingletonCookie; "
            f"mkdir -p /tmp/.X11-unix {where}; "
            f"Xvfb {DISPLAY} -screen 0 {SCREEN} -nolisten tcp & "
            f"for _ in $(seq 50); do [ -S /tmp/.X11-unix/X{n} ] && break; sleep 0.1; done; "
            f"DISPLAY={DISPLAY} exec chromium --no-sandbox --disable-gpu --no-first-run --no-default-browser-check "
            f"--disk-cache-size={CACHE_BYTES} --remote-debugging-port={PORT} --user-data-dir={where} about:blank")


def answering(port: int = PORT, timeout: float = 5.0) -> bool:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout).close()
    except OSError:
        return False
    return True


class Browser:
    """看着那个 chromium 的线程：开、读掉它的输出、等它退出、重新开；隔一会儿问一次，连着不应答就杀掉重来。"""

    def __init__(self, workspace: Workspace, profile: Path, probe=answering):
        self.workspace = workspace
        self.profile = profile
        self._probe = probe
        self._thread = threading.Thread(target=self._run, name="studio-browser", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                process = self.workspace.spawn(command(self.profile))
            except Exception:  # noqa: BLE001  起不来不该带垮服务：记下来，过一会儿再试
                log.exception("浏览器没开起来")
                time.sleep(RESTART_SECONDS)
                continue
            log.info("浏览器开了（看管人 %s）", process.pid)
            threading.Thread(target=self._watch, args=(process,), name="studio-browser-probe", daemon=True).start()
            for _ in process.stdout:  # chromium 往输出里写得多：读掉扔了，不让管道堵住
                pass
            process.wait()
            self.workspace.forget(process)
            log.warning("浏览器退出了（%s），%s 秒后重新开", process.returncode, RESTART_SECONDS)
            time.sleep(RESTART_SECONDS)

    def _watch(self, process) -> None:
        """这一个 chromium 活着的时候隔一会儿问一次；连着 PROBE_MISSES 次不应答就停掉它（_run 会重新开）。"""
        time.sleep(BOOT_SECONDS)
        missed = 0
        while process.poll() is None:
            missed = 0 if self._probe() else missed + 1
            if missed >= PROBE_MISSES:
                log.warning("浏览器连着 %s 次不应答，停掉重新开", missed)
                self.workspace.stop(process)
                return
            time.sleep(PROBE_SECONDS)
