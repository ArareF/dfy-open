"""工作室的后台任务、定时任务和程序留言（设计文档第 5 节，10-29）。

worker_uid=None：不降权，以当前用户跑，照样经看管人；时间用可以拨的假钟，定时任务按它判断到没到点。
"""

import json
import time
from datetime import datetime, timedelta
from io import BytesIO
from types import SimpleNamespace

import pytest

from studio import jobs as jobs_module
from studio.jobs import JOB_LIMIT, MESSAGE_DIR, SCHEDULE_LIMIT, TOKYO, Jobs
from studio.workspace import StudioError, Workspace

from .test_studio_workspace import alive, gone


class Clock:
    def __init__(self, at: datetime):
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def pass_(self, **kw) -> None:
        self.at += timedelta(**kw)


@pytest.fixture
def rig(tmp_path):
    clock = Clock(datetime(2026, 10, 29, 8, 0, tzinfo=TOKYO))
    workspace = Workspace(tmp_path / "work", worker_uid=None, clock=clock)
    jobs = Jobs(workspace)
    yield workspace, jobs, clock
    jobs.close()


def wait_for(check, seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while not check() and time.monotonic() < deadline:
        time.sleep(0.05)
    return check()


def test_job_runs_logs_and_stops(rig):
    workspace, jobs, _ = rig
    said = jobs.start_job("ticker", "i=0; while true; do i=$((i+1)); echo tick $i; sleep 0.1; done # 7801")
    assert "开了后台任务 ticker" in said and "不是常驻" in said
    assert wait_for(lambda: "tick 3" in jobs.read_log("ticker"))
    assert "在跑" in jobs.listing()
    assert jobs.stop_job("ticker") == "停了 ticker。"
    assert gone("7801")
    listing = jobs.listing()
    assert "停了" in listing and "用 jobs 停的" in listing
    log = jobs.read_log("ticker")
    assert "开始" in log and "停了：用 jobs 停的" in log


def test_run_does_not_touch_background_jobs(rig):
    """run 跑完只清它自己那棵进程树：后台任务照跑（以前是 pkill -u 一次杀光）。"""
    workspace, jobs, _ = rig
    jobs.start_job("keeper", "sleep 7802")
    assert wait_for(lambda: alive("sleep 7802"))
    out = workspace.run("sleep 7803 & echo 跑完了")
    assert "跑完了" in out and gone("sleep 7803")
    assert alive("sleep 7802")
    jobs.tick()
    assert "keeper：在跑" in jobs.listing()


def test_job_limit_and_names(rig):
    _, jobs, _ = rig
    for i in range(JOB_LIMIT):
        jobs.start_job(f"j{i}", f"sleep 781{i}")
    with pytest.raises(StudioError, match=f"已经有 {JOB_LIMIT} 个后台任务"):
        jobs.start_job("one-more", "sleep 7899")
    with pytest.raises(StudioError, match="已经在跑了"):
        jobs.start_job("j0", "sleep 7898")
    with pytest.raises(StudioError, match="名字"):
        jobs.start_job("../evil", "true")
    with pytest.raises(StudioError, match="名字"):
        jobs.start_job("a" * 41, "true")
    jobs.stop_job("j0")
    jobs.start_job("one-more", "sleep 7897")  # 停掉一个就又能开了


def test_job_that_exits_is_recorded(rig):
    _, jobs, _ = rig
    jobs.start_job("short", "echo 做完了; exit 4")
    assert wait_for(lambda: (jobs.tick(), jobs.jobs["short"]["state"])[1] == "exited")
    assert jobs.jobs["short"]["exit"] == 4
    assert "自己退出了" in jobs.listing() and "退出状态 4" in jobs.listing()
    assert "做完了" in jobs.read_log("short")


def test_max_runtime_stops_the_job(rig):
    _, jobs, clock = rig
    jobs.start_job("capped", "sleep 7820", max_minutes=5)
    clock.pass_(minutes=4)
    jobs.tick()
    assert alive("sleep 7820")
    clock.pass_(minutes=2)
    jobs.tick()
    assert gone("sleep 7820") and "到了最长运行时长" in jobs.listing()
    with pytest.raises(StudioError, match="最长运行时长"):
        jobs.start_job("bad", "true", max_minutes=-1)


@pytest.fixture
def simulated(rig, monkeypatch):
    """只模拟进程，照常经过任务调度、状态文件和消息入口。"""
    workspace, _, _ = rig

    def spawn(*_):
        process = SimpleNamespace(pid=1, stdout=BytesIO(), returncode=None)
        process.poll = lambda: process.returncode
        return process

    monkeypatch.setattr(workspace, "spawn", spawn)
    monkeypatch.setattr(workspace, "stop", lambda p: setattr(p, "returncode", -15))
    monkeypatch.setattr(jobs_module, "_append", lambda *_: None)
    return rig


def test_interruptions_survive_restart_without_restarting_jobs(simulated):
    workspace, jobs, clock = simulated
    jobs.start_job("bot", "private-command", resident=True)
    jobs.start_job("once", "private-command")
    jobs.add_schedule("news", "private-command", every_minutes=5)
    clock.pass_(minutes=5)
    jobs.tick()
    jobs.close()
    clock.pass_(minutes=6)
    again = Jobs(workspace)
    again.resume()
    assert not again._running and not again._firing
    assert "bot：停了" in again.listing() and "once：停了" in again.listing()
    assert again.schedules["news"]["next"] == clock().replace(minute=15).isoformat()
    # 提醒还没取到时又重启了一次。单独取中断，不消耗程序留言和社交未读。
    messages = workspace.root / MESSAGE_DIR
    (messages / "normal.txt").write_text("普通留言\n", encoding="utf-8")
    (messages / jobs_module.WAIT_FILE).write_text("未读 1 条", encoding="utf-8")
    again = Jobs(workspace)
    again.resume()
    got = again.messages(interruptions_only=True)
    assert "waiting" not in got and "private-command" not in str(got)
    assert {m["from"] for m in got["messages"]} == {"bot", "once", "news"}
    assert all(m["interrupted"] and "重启" in m["text"] for m in got["messages"])
    got = Jobs(workspace).messages()
    assert got["messages"] == [{"from": "normal", "text": "普通留言"}] and got["waiting"] == "未读 1 条"


def test_interruptions_distinguish_expected_stops_and_continuous_failure(simulated):
    workspace, jobs, clock = simulated
    for name, code in (("bad", 4), ("ok", 0), ("resident", 0)):
        jobs.start_job(name, "private-command", resident=name == "resident")
        jobs._running[name].process.returncode = code
    jobs.start_job("stopped", "private-command", resident=True)
    jobs.stop("stopped")
    jobs.start_job("timeout", "private-command", max_minutes=1)
    jobs.add_schedule("cancel", "private-command", every_minutes=1)
    jobs.add_schedule("cron", "private-command", every_minutes=1)
    clock.pass_(minutes=1)
    jobs.tick()
    jobs.stop("cancel")
    got = jobs.messages()
    assert {m["from"] for m in got["messages"]} == {"bad", "resident", "timeout"}
    assert "private-command" not in str(got)
    for code, remind in ((1, True), (1, False), (0, False), (1, True)):
        jobs._firing["cron"].process.returncode = code
        clock.pass_(minutes=1)
        jobs.tick()
        assert bool(jobs.messages(interruptions_only=True)["messages"]) == remind
    jobs.start_job("disk", "private-command")
    workspace.quota, workspace._usage = 1, None
    jobs.tick()
    assert "disk" in jobs.messages()["text"]


def test_unread_interruptions_follow_the_task_that_failed(simulated):
    workspace, jobs, clock = simulated
    jobs.start_job("once", "false")
    jobs._running["once"].process.returncode = 1
    jobs.start_job("once", "true")
    jobs._running["once"].process.returncode = 0
    for name in ("keep", "cancel"):
        jobs.add_schedule(name, "private-command", every_minutes=1)
    clock.pass_(minutes=1)
    jobs.tick()
    for running in jobs._firing.values():
        running.process.returncode = 2
    jobs.tick()
    jobs.stop("cancel")
    clock.pass_(minutes=1)
    jobs.tick()
    jobs._firing["keep"].process.returncode = 0
    jobs.tick()
    [notice] = Jobs(workspace).messages(interruptions_only=True)["messages"]
    assert notice["from"] == "keep" and "退出状态 2" in notice["text"] and "正常跑完" in notice["text"]
    assert not Jobs(workspace).messages()["messages"]


def test_logs_roll_and_read_in_parts(rig, monkeypatch):
    _, jobs, _ = rig
    monkeypatch.setattr(jobs_module, "LOG_BYTES", 4000)
    jobs.start_job("chatty", "i=0; while [ $i -lt 400 ]; do i=$((i+1)); echo line-$i-xxxxxxxxxxxxxxxxxxxx; done")
    assert wait_for(lambda: (jobs.tick(), jobs.jobs["chatty"]["state"])[1] == "exited")
    log = jobs._log("chatty")
    assert log.with_suffix(".log.1").exists()
    assert log.stat().st_size <= 4000 + 65536 and log.with_suffix(".log.1").stat().st_size <= 4000 + 65536
    newest = jobs.read_log("chatty")
    assert "line-400-" in newest and "越往后越新" in newest
    first = jobs.read_log("chatty", 1)
    assert "第 1/" in first and "line-400-" not in first
    with pytest.raises(StudioError, match="part"):
        jobs.read_log("chatty", 999)
    with pytest.raises(StudioError, match="没有叫"):
        jobs.read_log("nobody")
    with pytest.raises(StudioError, match="名字"):
        jobs.read_log("../../../var/log/dpkg")  # 名字拼进路径：不能读到日志目录外面


def test_schedule_every_minutes_fires_and_persists(rig):
    workspace, jobs, clock = rig
    said = jobs.add_schedule("news", "echo 拉了一次新闻", every_minutes=30)
    assert "加了定时任务 news：每 30 分钟" in said and "下一次 10-29 08:30" in said
    jobs.tick()
    assert "news" not in jobs._firing
    clock.pass_(minutes=30)
    jobs.tick()
    assert "news" in jobs._firing
    assert wait_for(lambda: (jobs.tick(), "news" not in jobs._firing)[1])
    assert jobs.schedules["news"]["last"]["exit"] == 0
    assert "拉了一次新闻" in jobs.read_log("news")
    assert "上一次 10-29 08:30 开始，退出状态 0" in jobs.listing() and "下一次 10-29 09:00" in jobs.listing()
    # 存在作品目录的 .studio/schedule.json 里：工作室重启后接着按时跑，停机期间错过的不补
    saved = json.loads((workspace.root / ".studio" / "schedule.json").read_text(encoding="utf-8"))
    assert saved["news"]["every"] == 30
    clock.pass_(hours=2, minutes=5)
    again = Jobs(Workspace(workspace.root, worker_uid=None, clock=clock))
    again.resume()
    assert again.schedules["news"]["next"] == datetime(2026, 10, 29, 11, 0, tzinfo=TOKYO).isoformat()
    again.close()


def test_schedule_at_times_in_tokyo(rig):
    _, jobs, clock = rig
    said = jobs.add_schedule("morning", "true", at="20:00, 7:05，08:30")
    assert "每天 07:05、08:30、20:00（东京时间）" in said and "下一次 10-29 08:30" in said
    clock.at = datetime(2026, 10, 29, 21, 0, tzinfo=TOKYO)
    assert jobs._next(jobs.schedules["morning"], clock()) == datetime(2026, 10, 30, 7, 5, tzinfo=TOKYO)
    with pytest.raises(StudioError, match="HH:MM"):
        jobs.add_schedule("bad", "true", at="25:00")


def test_schedule_rules_and_limits(rig, monkeypatch):
    _, jobs, _ = rig
    with pytest.raises(StudioError, match="只填一个"):
        jobs.add_schedule("x", "true")
    with pytest.raises(StudioError, match="只填一个"):
        jobs.add_schedule("x", "true", every_minutes=5, at="08:00")
    with pytest.raises(StudioError, match="间隔"):
        jobs.add_schedule("x", "true", every_minutes=0)
    with pytest.raises(StudioError, match="每次最长"):
        jobs.add_schedule("x", "true", every_minutes=5, max_minutes=2000)
    for i in range(SCHEDULE_LIMIT):
        jobs.add_schedule(f"s{i}", "true", every_minutes=60)
    with pytest.raises(StudioError, match=f"已经有 {SCHEDULE_LIMIT} 个定时任务"):
        jobs.add_schedule("one-more", "true", every_minutes=60)
    assert jobs.add_schedule("s0", "echo 改了", every_minutes=5).startswith("改了定时任务 s0")
    jobs.start_job("busy", "sleep 7840")
    with pytest.raises(StudioError, match="后台任务"):
        jobs.add_schedule("busy", "true", every_minutes=5)
    with pytest.raises(StudioError, match="定时任务"):
        jobs.start_job("s1", "true")
    with pytest.raises(StudioError, match="不是后台任务"):
        jobs.stop_job("s1")
    assert jobs.stop("s1") == "删了定时任务 s1。"  # 她用的 jobs 按名字认：定时任务就删掉
    with pytest.raises(StudioError, match="没有叫"):
        jobs.remove_schedule("s1")


def test_schedule_skips_when_the_last_one_is_still_running(rig):
    _, jobs, clock = rig
    jobs.add_schedule("slow", "sleep 7850", every_minutes=1, max_minutes=3)
    clock.pass_(minutes=1)
    jobs.tick()
    clock.pass_(minutes=1)
    jobs.tick()
    assert jobs.schedules["slow"]["skipped"] == 1 and "跳过" in jobs.read_log("slow")
    first = alive("sleep 7850")
    clock.pass_(minutes=2)
    jobs.tick()  # 到了这次最长能跑的时间：停下，同一下又到点了，开新的一次
    assert "停了：到了这次最长能跑的时间" in jobs.read_log("slow")
    assert first and wait_for(lambda: not set(first) & set(alive("sleep 7850")))
    assert jobs.remove_schedule("slow") == "删了定时任务 slow（正在跑的那一次也停了）。"
    assert gone("sleep 7850")


def test_full_works_directory_stops_jobs_and_refuses_new_ones(rig):
    workspace, jobs, clock = rig
    jobs.start_job("writer", "sleep 7860")
    jobs.add_schedule("later", "true", every_minutes=1)
    workspace.quota = 1
    workspace._usage = None
    jobs.tick()
    assert gone("sleep 7860") and "超了，先停下" in jobs.listing()
    with pytest.raises(StudioError, match="超了"):
        jobs.start_job("again", "true")
    clock.pass_(minutes=1)
    jobs.tick()
    assert "later" not in jobs._firing and "作品目录超了上限，这次没跑" in jobs.read_log("later")


def test_programs_leave_messages_for_the_body(rig):
    workspace, jobs, _ = rig
    jobs.start_job("bot", 'echo "第一句" >> "$STUDIO_SAY"; printf "还没写完" >> "$STUDIO_SAY"; echo $STUDIO_JOB')
    assert wait_for(lambda: (jobs.tick(), jobs.jobs["bot"]["state"])[1] == "exited")
    assert "bot" in jobs.read_log("bot")
    got = jobs.messages()
    assert got["messages"] == [{"from": "bot", "text": "第一句"}] and not got["more"]
    assert jobs.messages()["messages"] == []  # 取走了不再给
    say = workspace.root / MESSAGE_DIR / "bot.txt"
    with say.open("a", encoding="utf-8") as f:
        f.write("，现在写完了\n")
        f.write("".join(f"第 {i} 句\n" for i in range(12)))
    got = jobs.messages()
    assert got["messages"][0]["text"] == "还没写完，现在写完了"
    assert len(got["messages"]) == jobs_module.MESSAGES_PER_POLL and got["more"]
    rest = jobs.messages()
    assert [m["text"] for m in rest["messages"]] == ["第 9 句", "第 10 句", "第 11 句"] and not rest["more"]
    say.write_text("换了个文件\n", encoding="utf-8")  # 程序重写了这个文件：从头读
    assert [m["text"] for m in jobs.messages()["messages"]] == ["换了个文件"]


def test_messages_are_masked_and_cut(tmp_path):
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "token").write_text("sk-message-secret\n")
    workspace = Workspace(tmp_path / "work", worker_uid=None, secrets_dir=secrets)
    jobs = Jobs(workspace)
    (workspace.root / MESSAGE_DIR).mkdir()
    (workspace.root / MESSAGE_DIR / "leak.txt").write_text("token 是 sk-message-secret\n" + "长" * 400 + "\n")
    got = jobs.messages()["messages"]
    assert got[0]["text"] == "token 是 ［凭证已打码］"
    assert got[1]["text"].endswith("…") and len(got[1]["text"]) == jobs_module.MESSAGE_CHARS + 1


def test_registry_written_by_programs_cannot_lift_the_limits(simulated):
    """上一轮留了许多运行中记录，重启不发起任何命令，提醒仍按每批上限取。"""
    workspace, _, _ = simulated
    count = jobs_module.MESSAGES_PER_POLL + 1
    fake = {f"r{i}": {"command": "unused", "resident": True, "state": "running"} for i in range(count)}
    (workspace.root / ".studio" / "jobs.json").write_text(json.dumps(fake), encoding="utf-8")
    again = Jobs(workspace)
    again.resume()
    assert not again._running
    first = again.messages(interruptions_only=True)
    assert first["more"] and len(first["messages"]) == jobs_module.MESSAGES_PER_POLL
    rest = Jobs(workspace).messages()
    assert not rest["more"] and len(rest["messages"]) == 1
