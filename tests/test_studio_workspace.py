"""工作室作品目录、执行和上限的本机边界测试（10-29 改成真盘），不代替容器隔离测试。

测试里 worker_uid=None：不降权，以当前用户跑，但同样经看管人（studio/reaper.py），run 和后台任务都测得到。
"""

import io
import os
import tarfile
import time

import pytest

from studio import workspace as workspace_module
from studio.server import build_server
from studio.workspace import (ARCHIVE_NAME, BAD_ARCHIVE_NAME, MAX_TEXT_BYTES, MIGRATED_NAME, STATE_DIR, StudioError,
                              Workspace)


def alive(marker: str) -> list[int]:
    """命令行里带着 marker 的进程（看后台留没留下）。"""
    out = []
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                with open(f"/proc/{entry}/cmdline", "rb") as f:
                    if marker.encode() in f.read():
                        out.append(int(entry))
            except OSError:
                pass
    return out


def gone(marker: str, seconds: float = 3) -> bool:
    deadline = time.monotonic() + seconds
    while alive(marker) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not alive(marker)


def test_write_read_and_keep_on_the_disk(tmp_path):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    workspace.write("作品/hello.html", "你好，世界")
    assert workspace.read("作品/hello.html") == "你好，世界"
    # 作品目录就是盘：另一个工作室（重启后）直接看得到，不用恢复
    assert Workspace(tmp_path / "work", worker_uid=None).read("作品/hello.html") == "你好，世界"


def test_reject_outside_path_and_large_input(tmp_path):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    with pytest.raises(StudioError):
        workspace.write("../outside", "不应该写到这里")
    with pytest.raises(StudioError):
        workspace.write("large.txt", "x" * (MAX_TEXT_BYTES + 1))
    assert not (tmp_path / "outside").exists()


def test_symlinks_inside_are_fine_and_outside_are_refused(tmp_path):
    """符号链接可以有（venv、npm 都会造）；读写时解析出来要还在作品目录里。"""
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    workspace.write("real/a.txt", "里面的")
    (workspace.root / "link").symlink_to(workspace.root / "real")
    (tmp_path / "secret.txt").write_text("外面的")
    (workspace.root / "escape.txt").symlink_to(tmp_path / "secret.txt")
    assert workspace.read("link/a.txt") == "里面的"
    with pytest.raises(StudioError):
        workspace.read("escape.txt")
    with pytest.raises(StudioError):
        workspace.write("escape.txt", "改外面")
    assert (tmp_path / "secret.txt").read_text() == "外面的"
    listing = workspace.listing()
    assert "link -> " in listing and "real/a.txt" in listing


def test_the_service_records_are_read_only_through_write(tmp_path):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    workspace.state_dir()
    with pytest.raises(StudioError, match="只能读"):
        workspace.write(f"{STATE_DIR}/jobs.json", "{}")
    assert STATE_DIR not in workspace.listing()


@pytest.mark.skipif(os.name != "posix", reason="Linux 目录文件描述符")
@pytest.mark.parametrize("operation,args", [
    ("read", ()), ("take", ()), ("write", ("新文字",)), ("put", (b"new",)), ("edit", ("inside", "new")),
])
def test_a_changed_parent_directory_is_refused(tmp_path, monkeypatch, operation, args):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    name = "folder/a.txt"
    workspace.write(name, "inside")
    outside = tmp_path / "outside"
    outside.mkdir()
    other = outside / "a.txt"
    other.write_text("inside", encoding="utf-8")
    resolve = workspace.path
    changed = False

    def changed_parent(name):
        nonlocal changed
        path = resolve(name)
        if not changed:
            changed = True
            path.parent.rename(workspace.root / "saved")
            path.parent.symlink_to(outside, target_is_directory=True)
        return path

    monkeypatch.setattr(workspace, "path", changed_parent)
    with pytest.raises(StudioError, match="路径|文件"):
        getattr(workspace, operation)(name, *args)
    assert other.read_text(encoding="utf-8") == "inside"


def test_dependency_dirs_are_folded_in_the_listing(tmp_path):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    for i in range(30):
        (workspace.root / ".venv" / "lib").mkdir(parents=True, exist_ok=True)
        (workspace.root / ".venv" / "lib" / f"m{i}.py").write_text("x")
    workspace.write("main.py", "print(1)")
    listing = workspace.listing()
    assert ".venv/（装依赖、缓存用的，没展开）" in listing and "m3.py" not in listing and "main.py" in listing


def test_run_reports_status_and_output(tmp_path):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    out = workspace.run("echo 你好; echo $HOME; exit 3")
    assert out.startswith("退出状态：3") and "你好" in out and str(workspace.root) in out


def test_run_cleans_up_what_it_left_in_the_background(tmp_path):
    """run 跑完：这次放到后台的（&、nohup、setsid 两次 fork）一个不留（审查 B 那条保证照旧）。"""
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    out = workspace.run("sleep 7701 & nohup sleep 7702 >/dev/null 2>&1 & (setsid sh -c 'sleep 7703 &' &); echo 走了")
    assert "走了" in out
    for marker in ("sleep 7701", "sleep 7702", "sleep 7703"):
        assert gone(marker), marker


def test_run_times_out_and_stops(tmp_path, monkeypatch):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    started = time.monotonic()
    out = workspace.run("echo 开始; sleep 7704", seconds=0.5)
    assert out.startswith("跑了 0.5 秒被停了（一次最多跑这么久）。") and "开始" in out
    assert time.monotonic() - started < 5 and gone("sleep 7704")


def test_run_feeds_stdin_and_extra_env(tmp_path):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    out = workspace.run('cat; echo " $WHO"', stdin=b'{"a": 1}', extra_env={"WHO": "猫"})
    assert '{"a": 1} 猫' in out


def test_proxy_goes_to_the_programs(tmp_path):
    workspace = Workspace(tmp_path / "work", worker_uid=None, proxy="socks5h://10.0.0.5:1080")
    out = workspace.run('echo "$HTTPS_PROXY|$http_proxy|$ALL_PROXY|$NO_PROXY"')
    assert "socks5h://10.0.0.5:1080|socks5h://10.0.0.5:1080|socks5h://10.0.0.5:1080|localhost" in out
    direct = Workspace(tmp_path / "work2", worker_uid=None)
    assert "HTTPS_PROXY" not in direct.env() and "http_proxy" not in direct.env()


def test_dependencies_live_in_the_works_directory(tmp_path):
    """装依赖的地方在作品目录里（重启不丢）：.venv 和 ~/.local 排在 PATH 最前面，缓存也在作品目录。"""
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    env = workspace.env()
    root = str(workspace.root)
    assert env["PATH"].startswith(f"{root}/.venv/bin:{root}/.local/bin:")
    assert env["PYTHONUSERBASE"] == f"{root}/.local" and env["XDG_CACHE_HOME"] == f"{root}/.cache"
    (workspace.root / ".venv" / "bin").mkdir(parents=True)
    tool = workspace.root / ".venv" / "bin" / "hello-dep"
    tool.write_text("#!/bin/sh\necho 装好的\n")
    tool.chmod(0o755)
    assert "装好的" in workspace.run("hello-dep")


def test_secrets_are_masked_in_output_and_reads(tmp_path):
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "bili.env").write_text("# 它自己的号\nSESSDATA=abc123secretvalue\n")
    (secrets / "api.json").write_text('{"token": "sk-json-token-999"}')
    workspace = Workspace(tmp_path / "work", worker_uid=None, secrets_dir=secrets)
    out = workspace.run(f"cat {secrets}/bili.env; echo sk-json-token-999; echo $STUDIO_SECRETS")
    assert "abc123secretvalue" not in out and "sk-json-token-999" not in out
    assert "［凭证已打码］" in out and str(secrets) in out and "它自己的号" in out
    workspace.write("config.txt", "token=sk-json-token-999")
    assert workspace.read("config.txt") == "token=［凭证已打码］"


def test_quota_refuses_new_writes_but_keeps_files(tmp_path, monkeypatch):
    workspace = Workspace(tmp_path / "work", worker_uid=None, quota_bytes=1)
    (workspace.root / "big.bin").write_bytes(b"x" * 10000)
    with pytest.raises(StudioError, match="超了"):
        workspace.write("more.txt", "再写")
    assert (workspace.root / "big.bin").exists()
    # run 照样能跑（好删东西），照实附一句
    out = workspace.run("rm big.bin")
    assert out.startswith("退出状态：0") and "超了" in out
    assert not (workspace.root / "big.bin").exists()


def test_old_snapshot_moves_into_the_works_directory(tmp_path):
    """10-29 之前作品存在快照里：第一次启动解进作品目录，原件改名留着；第二次不再搬。"""
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    with tarfile.open(snapshots / ARCHIVE_NAME, "w") as archive:
        for name, data in (("手册.md", "旧手册".encode()), ("作品/a.txt", b"a"), ("kept.txt", b"old")):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o644
            archive.addfile(entry, io.BytesIO(data))
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    workspace.write("kept.txt", "新的")
    workspace.prepare(snapshots, None)
    assert workspace.read("手册.md") == "旧手册" and workspace.read("作品/a.txt") == "a"
    assert workspace.read("kept.txt") == "新的"  # 已经有的不覆盖
    assert (snapshots / MIGRATED_NAME).is_file() and not (snapshots / ARCHIVE_NAME).exists()
    listing = workspace.listing()
    assert "搬了过来" in listing and "1 个作品目录里已经有了" in listing
    workspace.prepare(snapshots, None)
    assert "搬了过来" not in workspace.listing()


def test_a_snapshot_that_cannot_be_migrated_is_set_aside(tmp_path):
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    (snapshots / ARCHIVE_NAME).write_bytes(b"not a tar")
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    workspace.prepare(snapshots, None)
    assert (snapshots / BAD_ARCHIVE_NAME).read_bytes() == b"not a tar"
    assert "解不开" in workspace.listing()


def test_snapshot_traversal_is_refused(tmp_path):
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    with tarfile.open(snapshots / ARCHIVE_NAME, "w") as archive:
        entry = tarfile.TarInfo("../outside")
        entry.size = 1
        archive.addfile(entry, io.BytesIO(b"x"))
    Workspace(tmp_path / "work", worker_uid=None).prepare(snapshots, None)
    assert not (tmp_path / "outside").exists() and (snapshots / BAD_ARCHIVE_NAME).exists()


def test_fresh_works_directory_gets_examples_not_the_manual(tmp_path):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    workspace.prepare(None, workspace_module.Path(__file__).resolve().parents[1] / "studio")
    assert (workspace.root / "examples" / "draw.py").is_file()
    assert not (workspace.root / "手册.md").exists()  # 最新的手册用 manual 读，不抄一份会变旧的


def test_mcp_tools_are_advertised(tmp_path):
    workspace = Workspace(tmp_path / "work", worker_uid=None)
    server = build_server(workspace)
    tools = {tool.name: tool for tool in server._tool_manager.list_tools()}
    assert {"files", "manual", "read", "write", "run", "view", "preview", "job_start", "jobs",
            "tools_check", "messages"} <= set(tools)
    assert not {"job_stop", "job_log", "schedule_add", "schedule_remove"} & set(tools)  # 11-13 并进了 job_start / jobs
    writes = {name for name, t in tools.items() if t.meta["dfy"]["level"] == "write"}
    assert writes == {"run", "preview", "job_start"}
    assert tools["messages"].meta["dfy"]["part_of"]  # 给身体取的，不给它当工具


def test_studio_tools_declare_like_the_other_plugins(tmp_path):
    tools = {t.name: t for t in build_server(Workspace(tmp_path / "w", worker_uid=None))._tool_manager.list_tools()}
    for tool in tools.values():
        if tool.meta["dfy"].get("part_of"):
            continue
        assert tool.meta["dfy"]["describe"].startswith("我能") and not tool.description.startswith("我")
        assert "studio_" not in tool.meta["dfy"]["describe"]


def test_manual_is_given_whole(tmp_path):
    """手册整份给（11-13）：一屏看不完由身体那边的 more 接着翻，不再自己分段。"""
    from studio.server import MANUAL
    tools = {t.name: t for t in build_server(Workspace(tmp_path / "w", worker_uid=None))._tool_manager.list_tools()}
    assert not tools["manual"].parameters.get("properties")
    assert "`jobs`" in MANUAL.read_text(encoding="utf-8")


def test_listing_says_the_manual_was_updated(tmp_path):
    import asyncio

    workspace = Workspace(tmp_path / "w", worker_uid=None)
    server = build_server(workspace)
    workspace.write("手册.md", "以前抄的旧手册")
    result = asyncio.run(server.call_tool("files", {}))
    text = result.content[0].text
    assert "手册更新了" in text and "manual" in text and "作品目录用了" in text


def test_take_refuses_secrets_and_outside(tmp_path):
    """要发出去的文件：原样交回；有凭证原文、在作品目录外、太大都不交。"""
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "key.txt").write_text("super-secret-value\n")
    workspace = Workspace(tmp_path / "works", worker_uid=None, secrets_dir=secrets)
    workspace.root.mkdir(parents=True, exist_ok=True)
    (workspace.root / "ok.bin").write_bytes(b"\x00\x01")
    assert workspace.take("ok.bin") == b"\x00\x01"
    (workspace.root / "bad.bin").write_bytes(b"\x00super-secret-value\x00")
    with pytest.raises(StudioError, match="凭证原文"):
        workspace.take("bad.bin")
    with pytest.raises(StudioError, match="只能使用工作室里的文件"):
        workspace.take("../secrets/key.txt")
    with pytest.raises(StudioError, match="不存在或太大"):
        workspace.take("nope.bin")


# ---- 局部改、看子目录 ----

def test_edit_changes_one_place_and_says_why_it_cannot(tmp_path):
    """长文件不用整份重写：把一段换成另一段。对不上、对得上好几处都照实说，文件不动。"""
    from studio.workspace import StudioError, Workspace
    w = Workspace(tmp_path / "w", worker_uid=None)
    w.write("a/x.py", "a = 1\nb = 2\na = 1\n")
    assert w.edit("a/x.py", "b = 2", "b = 3").startswith("改好了：a/x.py")
    assert w.read("a/x.py") == "a = 1\nb = 3\na = 1\n"
    for old, why in (("a = 1", "出现了 2 次"), ("zzz", "没有这一段"), ("", "要写上")):
        with pytest.raises(StudioError, match=why):
            w.edit("a/x.py", old, "c = 0")
    with pytest.raises(StudioError, match="文件不存在"):
        w.edit("a/none.py", "a", "b")
    assert w.read("a/x.py") == "a = 1\nb = 3\na = 1\n"


def test_listing_one_directory(tmp_path):
    from studio.workspace import StudioError, Workspace
    w = Workspace(tmp_path / "w", worker_uid=None)
    w.write("a/x.py", "1")
    w.write("b/y.py", "2")
    only = w.listing([], "a")
    assert "x.py" in only and "y.py" not in only
    with pytest.raises(StudioError, match="没有 nope 这个目录"):
        w.listing([], "nope")


def test_sweep_keeps_reaped_and_docker_exec_processes_but_kills_orphans(tmp_path, monkeypatch):
    """sweep 放过看管人树下和容器外 docker exec 进来（顶层 ppid=0）的进程，孤儿（ppid=1）照杀。"""
    parents = {
        10: 7, 11: 10,   # 看管人 7 树下的进程
        20: 0, 21: 20,   # docker exec 进来的进程及其子进程
        30: 1, 31: 30,   # 看管人被杀后挂在 PID 1 下的孤儿及其子进程
    }
    killed: list[int] = []
    monkeypatch.setattr(workspace_module, "parent_of", lambda pid: parents.get(pid))
    monkeypatch.setattr(workspace_module, "_pids_of", lambda uid: list(parents))
    monkeypatch.setattr(workspace_module.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(workspace_module.os, "kill", lambda pid, sig: killed.append(pid))

    w = Workspace(tmp_path / "w", worker_uid=10003)
    w._reapers.add(7)
    assert w.sweep() == 2 and killed == [30, 31]
