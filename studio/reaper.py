"""作品进程的看管人：以工作室服务的身份（root）跑，先把自己设成子孙进程的收养人（PR_SET_CHILD_SUBREAPER），
再降成作品用户去执行命令。一次 run、一个后台任务、一次定时任务、一次自制工具各有一个看管人（studio/workspace.py）。

作品程序往后台放（`&`、nohup、setsid、两次 fork 脱离父进程）也还在这棵树下面：孤儿只会被最近的收养人收走。
主命令结束（或收到 SIGTERM）就把整棵树杀干净再退出，退出码是主命令的（被信号杀的是 128 + 信号）。
结束一个看管人只清它自己这棵树，不碰别的：run 跑完不会杀掉后台任务。
看管人是 root，作品进程杀不掉、也 ptrace 不了它；它要是被 SIGKILL 了，留下的进程归 tini，由服务扫掉（Workspace.sweep）。

    python -I reaper.py [--uid 作品用户] -- 命令行...

用 -I 跑：不读 PYTHON* 环境变量、不加用户目录（作品能写的 ~/.local）进 sys.path，作品碰不到看管人的代码。
环境变量原样交给命令；里面的 PATH 是作品的（排在最前面的是作品目录里的 .venv），所以这里只用绝对路径。
"""

import ctypes
import os
import signal
import sys
import time

PR_SET_CHILD_SUBREAPER = 36
SETPRIV = "/usr/bin/setpriv"
KILL_ROUNDS = 100  # 一直 fork 的进程一遍扫不干净：扫到树上没有活的为止
STOPPED = 143  # 被要求停下（SIGTERM）时的退出码，和 shell 的约定一样


class Stop(Exception):
    """收到 SIGTERM：停下，把整棵树清掉。"""


def _stop(signum, frame):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # 清理的时候再来一次 SIGTERM 也不打断
    raise Stop(signum)


def parent_of(pid: int | str) -> int | None:
    """活着的进程的父进程号；进程没了或者是僵尸（已经死了，等收尸）为 None。"""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            stat = f.read()
    except OSError:
        return None
    # 第 2 列是带括号的进程名，里面可能有空格、括号：从最后一个右括号后面开始数
    fields = stat[stat.rfind(b")") + 2:].split()
    if len(fields) < 2 or fields[0] == b"Z":
        return None
    return int(fields[1])


def descendants(root: int) -> list[int]:
    """root 这棵树上还活着的进程（不含 root 自己）。"""
    children: dict[int, list[int]] = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit() and (ppid := parent_of(entry)) is not None:
            children.setdefault(ppid, []).append(int(entry))
    out, todo = [], [root]
    while todo:
        for pid in children.get(todo.pop(), ()):
            out.append(pid)
            todo.append(pid)
    return out


def _kill(pid: int, tree: set[int]) -> None:
    """杀掉树上的一个进程。先用 pidfd 钉住它，再确认它还挂在这棵树上：扫描之后它死了、进程号被别人重用了，
    就不会杀错（pid_max 小的机器上进程号转得快）。"""
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    except (AttributeError, OSError):
        if parent_of(pid) in tree:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        return
    try:
        if parent_of(pid) in tree:
            signal.pidfd_send_signal(fd, signal.SIGKILL)
    except ProcessLookupError:
        pass
    finally:
        os.close(fd)


def reap() -> None:
    """收掉已经死了的孩子（包括被收养来的孤儿），不等。"""
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def kill_tree(root: int) -> bool:
    """把 root 下面的进程都杀掉、收尸。返回清干净了没有。"""
    for _ in range(KILL_ROUNDS):
        pids = descendants(root)
        if not pids:
            reap()
            return True
        tree = {root, *pids}
        for pid in pids:
            _kill(pid, tree)
        reap()
        time.sleep(0.01)
    reap()
    return not descendants(root)


def _exit_code(status: int) -> int:
    code = os.waitstatus_to_exitcode(status)
    return 128 - code if code < 0 else code


def main(argv: list[str]) -> int:
    uid = None
    if argv[:1] == ["--uid"]:
        uid, argv = int(argv[1]), argv[2:]
    if argv[:1] == ["--"]:
        argv = argv[1:]
    if not argv:
        print("看管人：没有要执行的命令", file=sys.stderr)
        return 2
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        # 当不成收养人就保证不了跑完能清干净：不跑
        print(f"看管人：设不成收养人（errno {ctypes.get_errno()}），没有运行", file=sys.stderr)
        return 126
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # fork 前后先挡住 SIGTERM：刚开头就被叫停时，不能停在"孩子已经起来、清理还没接上"的那一下
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    pid = os.fork()
    if pid == 0:
        try:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})  # 挡着的信号会跟着 exec 带过去
            os.setsid()  # 作品自己一个会话、一个进程组
            if uid is None:
                os.execv(argv[0], argv)  # 测试里：不降权，以当前用户跑
            os.execv(SETPRIV, [SETPRIV, f"--reuid={uid}", f"--regid={uid}", "--clear-groups", "--inh-caps=-all",
                               "--bounding-set=-all", "--no-new-privs", "--", *argv])
        except BaseException as exc:  # 边界：exec 不成，照实写一句再退出，不让孩子跑回看管人的代码里
            os.write(2, f"看管人：执行不了 {argv[0]}：{exc}\n".encode())
        os._exit(127)
    code = STOPPED
    try:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
        while True:
            try:
                got, status = os.waitpid(-1, 0)
            except ChildProcessError:
                break
            if got == pid:
                code = _exit_code(status)
                break
    except Stop:
        code = STOPPED
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if not kill_tree(os.getpid()):
            print("看管人：有进程杀不干净", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
