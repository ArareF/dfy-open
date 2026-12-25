"""工作室的作品目录、执行和上限（设计文档第 5 节，10-29 改）。

- 作品目录是一块持久的盘（compose.yaml 的 studio_works 卷，或 DFY_STUDIO_DIR 指的宿主机目录），归作品用户，
  重启不丢，不再存快照。旧版存下的快照（/snapshots/workspace.tar）第一次启动时解进来，原件改名留着。
- 容量上限（STUDIO_QUOTA_GB，默认 40）按 du 查：超了照实说，拒绝新写入、新的后台任务和定时任务，
  停掉在跑的后台任务（studio/jobs.py）；不删东西，删什么由它自己定（run 里 rm 照样能用）。
- 作品进程一律以 WORK_UID 跑，每次经一个看管人（studio/reaper.py）：一次 run 跑完只清它自己那棵进程树，
  不碰后台任务。看管人之外的作品进程（看管人被杀了留下的）由 sweep 扫掉。
- 服务自己的记录（后台任务、定时任务、留言读到哪、日志）在作品目录的 .studio/ 里，归 root，作品进程只能读。
- 读写路径照旧防穿越：符号链接可以有（venv、npm 都会造），但解析出来要还在作品目录里。
"""

import logging
import os
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .localpath import NOFOLLOW, open_regular, parent_fd
from .reaper import parent_of
from .redact import Redactor

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 8 * 1024 * 1024  # 看图、读文件一次最大
# 一次请求的请求体最大（put_file 的文件转成 base64 要大三分之一）。比 MAX_FILE_BYTES 宽得多：
# 这样太大的文件由 put 照实说"文件太大"，不是在 HTTP 这层被 413 拦下
MAX_REQUEST_BYTES = 32 * 1024 * 1024
MAX_TEXT_BYTES = 100_000  # 直接写入、读成文字的一次最多这么多
OUTPUT_BYTES = 30_000  # 运行的输出只交回前这么多
CUT_NOTE = "（输出过长，后面截断）"  # 输出超了上限时附在最后的一行（自制工具找最后一行 JSON 时要跳过它）
RUN_SECONDS = 25  # 一次 run 最多跑多久：它是"跑一下看结果"，要一直跑的用后台任务
# run 跑到时限时第一行的后半句：照实说被停了、长的活该放哪（server.own_result 靠它认出这次没跑完）
STOPPED = "被停了（一次最多跑这么久）。长的活放进后台任务（job_start），之后用 jobs 看它跑完没有。"
WORK_UID = 10003
QUOTA_GB = 40  # 作品目录默认上限（STUDIO_QUOTA_GB 改）
DU_SECONDS = 30  # 用量多久重新算一次
LIST_ENTRIES = 1000  # 列文件最多列这么多行
STOP_SECONDS = 5  # 叫看管人停下以后等多久，还不退就直接杀
STATE_DIR = ".studio"  # 服务自己的记录，归 root
# 装依赖、缓存的目录：列文件时不展开（里面成千上万个文件），备份也不带（dfy/backup.py 的 STUDIO_SKIP）
DEPENDENCY_DIRS = frozenset({".venv", "venv", "node_modules", "__pycache__", ".cache", ".local", ".npm", ".git"})
ARCHIVE_NAME = "workspace.tar"  # 旧版的快照
MIGRATED_NAME = "workspace.tar.migrated"  # 解进作品目录以后，原件改成这个名字留着
BAD_ARCHIVE_NAME = "workspace.tar.bad"  # 解不开的快照挪到这里
REAPER = Path(__file__).resolve().with_name("reaper.py")
GB = 1024 ** 3


class StudioError(ValueError):
    """可以向它如实说明的工作室错误。"""


def stopped(seconds: float) -> str:
    """run 跑到时限被停了时交回的第一行。"""
    return f"跑了 {seconds:g} 秒{STOPPED}"


def size_text(n: int) -> str:
    if n >= GB:
        return f"{n / GB:.1f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{max(n, 0) // 1024} KB"


class Workspace:
    def __init__(self, root: Path, *, worker_uid: int | None = WORK_UID, quota_bytes: int = QUOTA_GB * GB,
                 secrets_dir: Path | None = None, proxy: str = "", accounts_dir: Path | None = None,
                 worker_env: dict[str, str] | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.root = root.resolve()
        self.worker_uid = worker_uid  # None：测试里不降权，以当前用户跑（也就不扫"别人的"进程）
        self.quota = quota_bytes
        self.secrets_dir = secrets_dir
        self.proxy = proxy.strip()
        self.clock = clock
        self.accounts_dir = accounts_dir  # 她的账号那块盘（浏览器的用户目录、B 站和油管的凭证）；没挂为 None
        self.worker_env = dict(worker_env or {})  # 另给作品进程的环境变量（账号在哪、浏览器的调试端口）
        self.redact = Redactor(secrets_dir, cookie_files(accounts_dir))
        self.lock = threading.RLock()  # 文件和记录的改动；跑程序时不拿着它
        self.notice: str | None = None  # 下一次列文件时要照实说的事（比如旧快照搬进来了）
        self._procs = threading.Lock()  # 看管人的登记：sweep 和 spawn 不能交错
        self._reapers: set[int] = set()
        self._usage_lock = threading.Lock()
        self._usage: tuple[int, float] | None = None  # （字节，什么时候算的）
        self.root.mkdir(parents=True, exist_ok=True)
        self.state = self.root / STATE_DIR

    # ---- 路径 ----

    def path(self, name: str) -> Path:
        if not name or "\x00" in name:
            raise StudioError("文件名为空或不合法")
        path = (self.root / name).resolve()
        if path == self.root or not path.is_relative_to(self.root):
            raise StudioError("只能使用工作室里的文件")
        return path

    def _writable(self, name: str) -> Path:
        path = self.path(name)
        if path == self.state or path.is_relative_to(self.state):
            raise StudioError(f"{STATE_DIR}/ 是工作室服务自己的记录，只能读，不能直接写")
        return path

    def prepare(self, snapshots: Path | None = None, starter: Path | None = None) -> None:
        """启动时：作品目录交给作品用户，建好服务自己的记录目录，搬旧快照；全新的作品目录放进例子。"""
        fresh = not any(p.name != STATE_DIR for p in self.root.iterdir())
        if self.worker_uid is not None:
            # 服务的 root 没有 FOWNER，改不了别人名下文件的权限：先收回来改好，再交给作品用户
            if stat.S_IMODE(self.root.stat().st_mode) != 0o755:
                os.chown(self.root, 0, 0)
                self.root.chmod(0o755)
            os.chown(self.root, self.worker_uid, self.worker_uid)
        self.state_dir()
        migrated = self.migrate(snapshots) if snapshots is not None else False
        if fresh and not migrated and starter is not None and (starter / "examples").is_dir():
            shutil.copytree(starter / "examples", self.root / "examples", dirs_exist_ok=True)
            for path in [self.root / "examples", *(self.root / "examples").rglob("*")]:
                self._make_accessible(path)

    def state_dir(self, *parts: str) -> Path:
        """服务自己的记录目录（.studio/ 下面），归 root、作品只能读。被作品挪走、换成了符号链接或别人的目录，
        就把那个挪开、重新建一个：服务只往自己建的目录里写。"""
        path = self.state
        self._own_dir(path)
        for part in parts:
            path = path / part
            self._own_dir(path)
        return path

    def _own_dir(self, path: Path) -> None:
        try:
            info = path.lstat()
        except FileNotFoundError:
            path.mkdir(mode=0o755)
            return
        if stat.S_ISDIR(info.st_mode) and (self.worker_uid is None or info.st_uid == os.geteuid()):
            return
        moved = path.with_name(f"{path.name}.moved-{int(time.time())}")
        log.warning("工作室的记录目录 %s 不是服务自己建的（被挪走、换掉了），挪到 %s，重新建一个", path, moved.name)
        path.rename(moved)
        path.mkdir(mode=0o755)

    def _make_accessible(self, path: Path) -> None:
        """服务以 root 写出来的文件交给作品用户（连同上面几层目录，到作品目录为止）。"""
        if self.worker_uid is None or os.name != "posix":
            return
        for item in [path, *path.parents]:
            if item == self.root.parent:
                break
            os.chown(item, self.worker_uid, self.worker_uid, follow_symlinks=False)

    def own(self, folder: Path) -> None:
        """作品目录外面的一块盘（她的账号）交给作品用户：新挂的盘、从别处搬进来的文件都归 root，浏览器写不进去。
        顶上那一层已经是作品用户的就不再往里走（里面是浏览器的整个用户目录，文件很多）。"""
        if self.worker_uid is None or os.name != "posix":
            return
        if folder.stat().st_uid == self.worker_uid:
            return
        folder.chmod(0o700)  # 先改权限再交出去：服务的 root 没有 FOWNER，交出去以后就改不了了
        for top, dirs, files in os.walk(folder):
            for name in dirs + files:
                os.chown(os.path.join(top, name), self.worker_uid, self.worker_uid, follow_symlinks=False)
        os.chown(folder, self.worker_uid, self.worker_uid)

    # ---- 文件 ----

    def _write_file(self, path: Path, data: bytes) -> None:
        if not NOFOLLOW:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            self._make_accessible(path)
            return
        try:
            with parent_fd(self.root, path, create=True, uid=self.worker_uid) as parent:
                try:
                    prior = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    prior = None
                if prior is not None and not stat.S_ISREG(prior.st_mode):
                    raise StudioError("只能写普通文件")
                pending = f".{uuid4().hex}.partial"
                fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=parent)
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(data)
                        if prior is not None:
                            os.fchmod(fd, prior.st_mode & 0o777)
                        if self.worker_uid is not None:
                            os.fchown(fd, self.worker_uid, self.worker_uid)
                    os.replace(pending, path.name, src_dir_fd=parent, dst_dir_fd=parent)
                finally:
                    try:
                        os.unlink(pending, dir_fd=parent)
                    except FileNotFoundError:
                        pass
        except OSError as e:
            raise StudioError(f"写不了文件路径（{e.strerror}）") from e

    def _read_file(self, path: Path, limit: int, absent: str, oversized: str,
                   *, started: int | None = None) -> bytes:
        try:
            with open_regular(self.root, path) as stream:
                info = os.fstat(stream.fileno())
                if started is not None and info.st_mtime_ns < started:
                    raise StudioError("文件在这次运行前就有了，没有更新")
                if info.st_size > limit:
                    raise StudioError(oversized)
                data = stream.read(limit + 1)
        except OSError as e:
            raise StudioError(absent) from e
        if len(data) > limit:
            raise StudioError(oversized)
        return data

    def _read_text(self, path: Path, oversized: str) -> str:
        data = self._read_file(path, MAX_TEXT_BYTES, "文件不存在或读不了", oversized)
        try:
            return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeError as e:
            raise StudioError("这个文件不是 UTF-8 文字") from e

    def write(self, name: str, content: str) -> str:
        data = content.encode("utf-8")
        if len(data) > MAX_TEXT_BYTES:
            raise StudioError("文字太长，请拆成较小的文件")
        self.refuse_if_full()
        with self.lock:
            self._write_file(self._writable(name), data)
        return f"写好了：{name}（{len(data)} 字节）"

    def edit(self, name: str, old: str, new: str) -> str:
        """把文件里的一段换成另一段：old 要在文件里一字不差、只出现一次。长文件不用整份重写。"""
        if not old:
            raise StudioError("要写上被换掉的那一段（old）")
        with self.lock:
            path = self._writable(name)
            text = self._read_text(path, "文件太大，不能这样改；可以用 run 里的程序改")
            found = text.count(old)
            if not found:
                raise StudioError("文件里没有这一段：要和文件里的一字不差（空格、换行也算），先 read 看看现在的样子")
            if found > 1:
                raise StudioError(f"这一段在文件里出现了 {found} 次：多带上前后几行，让它只对得上一处")
            data = text.replace(old, new).encode("utf-8")
            if len(data) > MAX_TEXT_BYTES:
                raise StudioError("改完太长了，请拆成较小的文件")
            self.refuse_if_full()
            self._write_file(path, data)
        return f"改好了：{name}（现在 {len(data)} 字节）"

    def take(self, name: str, *, started: int | None = None) -> bytes:
        """身体要发出去的一个文件（「聊天·发」，dfy/tools/collection.py 的 send）。"""
        return self._take(self.path(name), started)

    def take_image(self, name: str, formats: dict[str, str], *, started: int | None = None) -> tuple[bytes, str]:
        path = self.path(name)
        mime = formats.get(path.suffix.lower())
        if not mime:
            raise StudioError("图片格式不支持")
        return self._take(path, started), mime

    def _take(self, path: Path, started: int | None = None) -> bytes:
        """原样交回文件，带凭证原文的不交，二进制文件不能直接打码。"""
        message = f"文件不存在或太大（最大 {MAX_FILE_BYTES // 1024 // 1024}MB）"
        data = self._read_file(path, MAX_FILE_BYTES, message, message, started=started)
        if any(value.encode() in data for value in self.redact.values()):
            raise StudioError("这个文件里有凭证原文，不能发出去")
        return data

    def put(self, name: str, data: bytes) -> str:
        """身体递进来的文件（他发的语音，dfy/tools/voice.py）：原样写下，同名的换掉。"""
        if len(data) > MAX_FILE_BYTES:
            raise StudioError("文件太大")
        self.refuse_if_full()
        with self.lock:
            self._write_file(self._writable(name), data)
        return f"放好了：{name}（{len(data)} 字节）"

    def read(self, name: str) -> str:
        with self.lock:
            text = self._read_text(self.path(name), "文件太大，不能直接读成文字；可以用 run 分段看（比如 head、tail、sed -n）")
        return self.redact(text)

    def listing(self, header: list[str] = (), sub: str = "") -> str:
        """列文件。sub：只列这个子目录下面的（路径照旧从作品目录写起）。"""
        with self.lock:
            top = self.path(sub) if sub.strip(" /.") else self.root
            if not top.is_dir():
                raise StudioError(f"没有 {sub} 这个目录")
            notice, self.notice = self.notice, None
            entries = [x for x in (notice, *header) if x]
            count = 0
            for path, folded in self._walk(top):
                rel = str(path.relative_to(self.root))
                if folded:
                    entries.append(f"{rel}/（装依赖、缓存用的，没展开）")
                elif path.is_symlink():
                    entries.append(f"{rel} -> {os.readlink(path)}")
                elif path.is_file():
                    entries.append(rel)
                else:
                    continue
                count += 1
                if count >= LIST_ENTRIES:
                    entries.append(f"（只列了前 {LIST_ENTRIES} 个）")
                    break
            if not count:
                entries.append("（工作室里还没有文件）" if top == self.root else f"（{sub} 里没有文件）")
            return "\n".join(entries)

    def _walk(self, top: Path):
        """按名字排好的（路径，是不是没展开的依赖目录）。不跟着符号链接进目录，服务自己的记录不列。"""
        try:
            items = sorted(top.iterdir())
        except OSError:
            return
        for path in items:
            if top == self.root and path.name == STATE_DIR:
                continue
            if path.is_dir() and not path.is_symlink():
                if path.name in DEPENDENCY_DIRS:
                    yield path, True
                    continue
                yield from self._walk(path)
            else:
                yield path, False

    # ---- 容量 ----

    def usage(self) -> int:
        """作品目录占了多少字节（按占的块算，du）。DU_SECONDS 之内算过就用上次的。"""
        with self._usage_lock:
            if self._usage is None or time.monotonic() - self._usage[1] >= DU_SECONDS:
                self._usage = (_du(self.root), time.monotonic())
            return self._usage[0]

    def full(self) -> bool:
        return self.usage() > self.quota

    def usage_text(self) -> str:
        return f"作品目录用了 {size_text(self.usage())}，上限 {size_text(self.quota)}"

    def refuse_if_full(self) -> None:
        if self.full():
            raise StudioError(f"{self.usage_text()}，超了：先删掉一些东西（可以用 run 里的 rm），再写新的")

    # ---- 旧快照 ----

    def migrate(self, snapshots: Path) -> bool:
        """作品以前存在快照里（10-29 之前）：第一次启动时解进作品目录，原件改名留着。已经有的文件不覆盖。
        返回搬了没有。解不开就挪开留档，照实说，不让服务起不来。"""
        archive = snapshots / ARCHIVE_NAME
        if not archive.is_file():
            return False
        try:
            moved, kept, odd = self._extract(archive)
        except (StudioError, tarfile.TarError, OSError) as exc:
            archive.replace(snapshots / BAD_ARCHIVE_NAME)
            self.notice = f"（以前存下的作品快照解不开：{exc}。原件另存为 {BAD_ARCHIVE_NAME}。）"
            return False
        archive.replace(snapshots / MIGRATED_NAME)
        extra = "".join([f"，{kept} 个作品目录里已经有了、没覆盖" if kept else "",
                         f"，{odd} 个不是普通文件、没搬" if odd else ""])
        self.notice = (f"（作品目录换成了一块真盘，重启不丢了：以前快照里的 {moved} 个文件搬了过来{extra}。"
                       "快照原件留在工作室服务那边，没删。）")
        return True

    def _extract(self, archive_path: Path) -> tuple[int, int, int]:
        moved = kept = odd = 0
        with self.lock, tarfile.open(archive_path, "r") as archive:
            for item in archive:
                target = self.path(item.name)  # 穿越作品目录的：整个快照算坏的
                if not item.isfile() or target == self.state or target.is_relative_to(self.state):
                    odd += not item.isdir()
                    continue
                if target.exists() or target.is_symlink():
                    kept += 1
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(item)
                if source is None:
                    raise StudioError("保存的作品无法读取")
                with source, target.open("xb") as out:
                    shutil.copyfileobj(source, out)
                target.chmod(item.mode & 0o777)
                self._make_accessible(target)
                moved += 1
        return moved, kept, odd

    # ---- 运行 ----

    def env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        """作品进程的环境。作品目录里的 .venv、~/.local 排在 PATH 最前面：装进去的依赖重启不丢。"""
        root = str(self.root)
        env = {"PATH": f"{root}/.venv/bin:{root}/.local/bin:/opt/venv/bin:/usr/local/bin:/usr/bin:/bin",
               "HOME": root, "PYTHONUSERBASE": f"{root}/.local", "TMPDIR": "/tmp",
               "XDG_CONFIG_HOME": f"{root}/.config", "XDG_CACHE_HOME": f"{root}/.cache",
               "PIP_DISABLE_PIP_VERSION_CHECK": "1", "LANG": "C.UTF-8"}
        if self.secrets_dir is not None:
            env["STUDIO_SECRETS"] = str(self.secrets_dir)
        if self.proxy:
            # 设了代理（.env 的 DFY_STUDIO_PROXY）：大写小写都给，常见的程序和库各认一种；本机不走代理
            for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
                env[key] = env[key.lower()] = self.proxy
            env["NO_PROXY"] = env["no_proxy"] = "localhost,127.0.0.1,::1"
        return env | self.worker_env | (extra or {})

    def spawn(self, command: str, extra_env: dict[str, str] | None = None,
              stdin: int = subprocess.DEVNULL) -> subprocess.Popen:
        """经一个看管人在作品目录里跑一条 shell 命令（输出和错误合在 stdout 上）。登记了看管人，sweep 才认得它。"""
        if not command.strip() or len(command) > MAX_TEXT_BYTES:
            raise StudioError("命令为空或太长")
        if os.name != "posix":
            raise StudioError("当前环境不能安全地运行工作室程序")
        args = [sys.executable, "-I", str(REAPER)]
        if self.worker_uid is not None:
            args += ["--uid", str(self.worker_uid)]
        args += ["--", "/bin/sh", "-c", command]
        with self._procs:
            process = subprocess.Popen(args, cwd=self.root, env=self.env(extra_env), stdin=stdin,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
            self._reapers.add(process.pid)
        return process

    def stop(self, process: subprocess.Popen) -> None:
        """叫看管人停下（它把自己那棵树清掉）；不听就直接杀，留下的由 sweep 扫。"""
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                self.sweep()
        self.forget(process)

    def forget(self, process: subprocess.Popen) -> None:
        with self._procs:
            self._reapers.discard(process.pid)

    def run(self, command: str, *, seconds: float = RUN_SECONDS, stdin: bytes | None = None,
            extra_env: dict[str, str] | None = None) -> str:
        """跑一下看结果：最多 seconds 秒，交回退出状态和输出的开头。跑完这次的进程一个不留，后台任务不碰。"""
        process = self.spawn(command, extra_env, subprocess.PIPE if stdin is not None else subprocess.DEVNULL)
        kept = bytearray()

        def drain():
            # 输出走管道，只留前 OUTPUT_BYTES，后面的读掉扔了：输出再多也不占盘
            while chunk := process.stdout.read1(65536):
                if len(kept) <= OUTPUT_BYTES:
                    kept.extend(chunk[:OUTPUT_BYTES + 1 - len(kept)])

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        if stdin is not None:
            threading.Thread(target=_feed, args=(process.stdin, stdin), daemon=True).start()
        timed_out = False
        try:
            process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            self.stop(process)  # 主命令退出时看管人已经清过树；超时就叫它现在清
        reader.join(timeout=5)
        if not reader.is_alive():
            process.stdout.close()
        text = self.redact(bytes(kept[:OUTPUT_BYTES]).decode("utf-8", errors="replace"))
        if len(kept) > OUTPUT_BYTES:
            text += "\n" + CUT_NOTE
        status = stopped(seconds) if timed_out else f"退出状态：{process.returncode}"
        note = f"\n（{self.usage_text()}，超了：先删掉一些东西）" if self.full() else ""
        return f"{status}\n{text or '（没有输出）'}{note}"

    def sweep(self) -> int:
        """作品用户的进程不在任何一个登记过的看管人下面的（看管人被杀了留下的），一律杀掉，返回杀了几个。
        从容器外 docker exec 进来的手动命令（顶层父进程号为 0）放过；测试里不降权（worker_uid 为 None）不扫。"""
        if self.worker_uid is None:
            return 0
        killed = 0
        with self._procs:
            for pid in _pids_of(self.worker_uid):
                if not _under(pid, self._reapers):
                    try:
                        os.kill(pid, signal.SIGKILL)
                        killed += 1
                    except ProcessLookupError:
                        pass
        return killed


def cookie_files(accounts_dir: Path | None) -> tuple[Path, ...]:
    """账号那块盘里要打码的两个凭证文件（B 站、油管）。浏览器自己存的 cookie 在它的数据库里，打码认不出来。"""
    if accounts_dir is None:
        return ()
    return (accounts_dir / "bili" / "cookies.json", accounts_dir / "youtube" / "cookies.txt")


def _feed(pipe, data: bytes) -> None:
    try:
        pipe.write(data)
    except (BrokenPipeError, OSError):
        pass  # 程序没读完就退了：照常
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def _pids_of(uid: int) -> list[int]:
    out = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/status", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("Uid:"):
                        if int(line.split()[1]) == uid:
                            out.append(int(entry))
                        break
        except (OSError, ValueError, IndexError):
            continue
    return out


def _under(pid: int, reapers: set[int]) -> bool:
    seen = 0
    while pid > 1 and seen < 4096:
        ppid = parent_of(pid)
        if ppid is None:
            return False
        # docker exec 进来的进程在容器 PID namespace 里顶层父进程号是 0；孤儿进程会被 PID 1 收养
        if ppid == 0 or ppid in reapers:
            return True
        pid = ppid
        seen += 1
    return False


def _du(root: Path) -> int:
    """优先用 GNU du。自己数时不跟符号链接，硬链接只算一次，Windows 没有块数就按文件大小计。"""
    try:
        out = subprocess.run(["du", "-s", "-x", "-B1", str(root)], capture_output=True, text=True, timeout=300)
        if out.stdout.split():
            return int(out.stdout.split()[0])
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    total, seen = 0, set()
    for top, dirs, files in os.walk(root):
        for name in dirs + files:
            try:
                info = os.lstat(os.path.join(top, name))
            except OSError:
                continue
            if (info.st_dev, info.st_ino) in seen:
                continue
            seen.add((info.st_dev, info.st_ino))
            total += info.st_size if os.name == "nt" else info.st_blocks * 512
    return total
