"""后台任务、定时任务和程序的留言（设计文档第 5 节，10-29）。

- 后台任务：一条命令一直跑（不设短时限，可选最长运行时长），同时最多 JOB_LIMIT 个。输出进滚动的日志
  （.studio/logs/，每份最多 LOG_BYTES，只留上一份），分段读。常驻任务自己退出也算中断，重启不替她重开。
- 定时任务：按间隔（最短 1 分钟）或每天几个时刻（东京时间）重复跑一条命令，最多 SCHEDULE_LIMIT 个；
  上一次还没跑完就跳过这一次。存在 .studio/schedule.json，重启后接着按时跑；停机期间错过的不补。
- 都和 run 一样以作品用户、经看管人跑（studio/reaper.py）：停一个只清它自己的进程树。
- 作品目录超了上限：停掉在跑的后台任务，定时任务先不跑，新的开不了（照实说为什么）。
- 留言：后台任务、定时任务可以往 留言/<名字>.txt 写一行话给它（环境变量 STUDIO_SAY 就是这个文件）。
  身体在它下一次有刺激时取走新的几行（messages，不直接给它当工具），照实标明是它的程序写的、过遮挡。
- 记录都由服务写在 .studio/ 里（归 root，作品只能读）；作品改不了，也就绕不过上面这些上限。
"""

import json
import logging
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from plugins.social import WAIT_FILE

from .localpath import open_regular
from .workspace import MAX_TEXT_BYTES, StudioError, Workspace

log = logging.getLogger(__name__)

JOB_LIMIT = 5  # 同时跑的后台任务最多几个
SCHEDULE_LIMIT = 20  # 定时任务最多几个
SCHEDULE_MIN_MINUTES = 1  # 最短间隔
SCHEDULE_MAX_MINUTES = 7 * 24 * 60
SCHEDULE_RUN_MINUTES = 10  # 定时任务每次默认最多跑多久
RUN_MAX_MINUTES = 30 * 24 * 60  # 可选的最长运行时长最多填这么多
AT_TIMES = 24  # 每天的时刻最多几个
HISTORY = 20  # 停了的后台任务留几条记录（连同日志）
LOG_BYTES = 1_000_000  # 一份日志写到这么大就滚一次（改名成 .1，旧的 .1 丢掉）
LOG_PART_CHARS = 3000  # 读日志一段多少字：比身体那边单条结果的上限小
TICK_SECONDS = 1
SWEEP_SECONDS = 5
TOKYO = timezone(timedelta(hours=9))  # 它的生活时区；日本不用夏令时，固定 +9（工作室镜像里没有时区库）
MESSAGE_DIR = "留言"
MESSAGE_CHARS = 300  # 一句留言最多带多少字
MESSAGES_PER_POLL = 10  # 一次最多取几句
MESSAGE_READ_BYTES = 64 * 1024  # 一个留言文件一次最多读这么多
_NAME = re.compile(r"[\w-]{1,40}")
_AT = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")


def when(dt: datetime | None) -> str:
    return f"{dt.astimezone(TOKYO):%m-%d %H:%M}" if dt else "—"


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _time(s) -> datetime | None:
    try:
        return datetime.fromisoformat(s) if isinstance(s, str) else None
    except ValueError:
        return None


@dataclass
class _Running:
    process: subprocess.Popen
    writer: threading.Thread
    deadline: datetime | None


class Jobs:
    def __init__(self, workspace: Workspace):
        self.ws = workspace
        self.lock = threading.RLock()
        self.jobs: dict[str, dict] = {}
        self.schedules: dict[str, dict] = {}
        self._running: dict[str, _Running] = {}  # 后台任务名 → 进程
        self._firing: dict[str, _Running] = {}  # 定时任务名 → 这一次的进程
        self._thread: threading.Thread | None = None
        self._closed = threading.Event()
        self._swept = 0.0
        self._load()

    def now(self) -> datetime:
        return self.ws.clock()

    # ---- 记录 ----

    def _file(self, name: str) -> Path:
        return self.ws.state_dir() / name

    def _load(self) -> None:
        folder = self.ws.state_dir()
        for attr, name in (("jobs", "jobs.json"), ("schedules", "schedule.json")):
            path = folder / name
            try:
                data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() and not path.is_symlink() else {}
                if not isinstance(data, dict):
                    raise ValueError("不是一个对象")
            except (OSError, ValueError) as e:
                # 读不出来：只能当空的起，但原件留一份（.broken），不让下一次保存把它盖没了。以前是悄悄当空的，
                # 她的定时任务就这么全没了，日志里也看不出（11-13 复盘第 29 条）
                log.error("工作室的任务记录 %s 读不出来（%s），当空的起；原件留在 %s.broken", name, e, name)
                try:
                    path.replace(path.with_name(name + ".broken"))
                except OSError:
                    log.exception("原件也没留成")
                data = {}
            setattr(self, attr, {k: v for k, v in data.items() if isinstance(v, dict) and _NAME.fullmatch(k)})

    def _save(self) -> None:
        for name, data in (("jobs.json", self.jobs), ("schedule.json", self.schedules)):
            path = self._file(name)
            temp = path.with_name(name + ".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            temp.replace(path)

    def _log(self, name: str) -> Path:
        return self.ws.state_dir("logs") / f"{name}.log"

    # ---- 启停 ----

    def start(self) -> None:
        """常驻：每秒看一眼（谁退了、谁到了时长、哪个定时任务到点了、超没超上限），隔几秒扫一次漏网的作品进程。"""
        self._thread = threading.Thread(target=self._loop, name="studio-jobs", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """收好已经完成的，停下还在跑的。后者由下次启动标为中断。"""
        self._closed.set()
        with self.lock:
            self._reap()
            for run in [*self._running.values(), *self._firing.values()]:
                self.ws.stop(run.process)
                run.writer.join(timeout=5)
            self._running.clear()
            self._firing.clear()

    def _loop(self) -> None:
        while not self._closed.wait(TICK_SECONDS):
            try:
                self.tick()
            except Exception:  # 边界：一次没看成不让这条线程死掉，下一秒再看
                import logging
                logging.getLogger(__name__).exception("工作室看后台任务时出错")

    def resume(self) -> None:
        """重启前还在跑的只报中断。定时任务保留原排期，错过的不补，后台任务由她决定要不要重开。"""
        now = self.now()
        reason = "工作室重启前没收到退出状态"
        with self.lock:
            for name, job in self.jobs.items():
                if job.get("state") == "running":
                    self._finish(name, None, reason)
            for name, s in self.schedules.items():
                if s.get("last") and s["last"]["ended"] is None:
                    self._fired(name, None, reason)
                s["next"] = _iso(self._next(s, now))
            self._save()

    # ---- 后台任务 ----

    def start_job(self, name: str, command: str, resident: bool = False, max_minutes: int | None = None) -> str:
        _check_name(name)
        _check_command(command)
        if max_minutes is not None and not 1 <= max_minutes <= RUN_MAX_MINUTES:
            raise StudioError(f"最长运行时长要在 1 到 {RUN_MAX_MINUTES} 分钟之间；不填就是一直跑")
        now = self.now()
        with self.lock:
            self._reap()
            if name in self.schedules:
                raise StudioError(f"已经有一个叫 {name} 的定时任务，换个名字")
            if name in self._running:
                raise StudioError(f"{name} 已经在跑了；要重开先用 jobs 停下（name 加 stop）")
            if len(self._running) >= JOB_LIMIT:
                raise StudioError(f"已经有 {JOB_LIMIT} 个后台任务在跑（最多这么多）：先停掉一个")
            self.ws.refuse_if_full()
            job = {"command": command, "resident": bool(resident), "max_minutes": max_minutes}
            self._launch(name, job, now)
            self.jobs.pop(name, None)
            self.jobs[name] = job
            self._prune()
            self._save()
        extra = "常驻，自己退出也会提醒" if resident else "不是常驻"
        limit = f"，最多跑 {max_minutes} 分钟" if max_minutes else ""
        return f"开了后台任务 {name}（{extra}{limit}）。中断后不会自动重开。用 jobs 填它的名字看日志，停下再加 stop。"

    def _launch(self, name: str, job: dict, now: datetime) -> None:
        log = self._log(name)
        _append(log, f"—— {when(now)} 开始：{job['command']} ——\n".encode())
        process = self.ws.spawn(job["command"], self._env(name))
        writer = threading.Thread(target=self._write_log, args=(process, log), daemon=True)
        writer.start()
        minutes = job.get("max_minutes")
        self._running[name] = _Running(process, writer, now + timedelta(minutes=minutes) if minutes else None)
        job.update(state="running", started=_iso(now), ended=None, exit=None, why="")

    def stop(self, name: str) -> str:
        """按名字停：是后台任务就停下，是定时任务就删掉（她用的是 jobs 一个工具，11-13）。"""
        with self.lock:
            scheduled = name in self.schedules
        return self.remove_schedule(name) if scheduled else self.stop_job(name)

    def stop_job(self, name: str) -> str:
        with self.lock:
            self._reap()
            if name in self.schedules:
                raise StudioError(f"{name} 是定时任务，不是后台任务")
            if name not in self._running:
                if name in self.jobs:
                    return f"{name} 已经没在跑了（{self._job_line(name, self.jobs[name])}）。"
                raise StudioError(f"没有叫 {name} 的后台任务")
            self._halt(name, "用 jobs 停的", requested=True)
            self._save()
            return f"停了 {name}。"

    def _halt(self, name: str, why: str, *, requested: bool = False) -> None:
        run = self._running.pop(name)
        self.ws.stop(run.process)
        run.writer.join(timeout=5)
        self._finish(name, run.process.returncode, why, requested=requested)

    def _finish(self, name: str, code: int | None, why: str = "", *, requested: bool = False) -> None:
        job = self.jobs.get(name)
        if job is None:
            return
        now = self.now()
        job.update(state="stopped" if why else "exited", ended=_iso(now), exit=None if why else code, why=why)
        if not requested and (why or code or job.get("resident")):
            kind = "常驻任务" if job.get("resident") else "后台任务"
            reason = why or f"自行退出，退出状态 {code}"
            job["interruption"] = f"{when(now)} {kind}中断了，{reason}。没有自动重开。"
        _append(self._log(name), f"—— {when(now)} {'停了：' + why if why else f'退出了，退出状态 {code}'} ——\n".encode())

    def _reap(self) -> None:
        """已退出的任务立即记到盘上。后续操作可能提前返回，重启时不能把已完成的任务误报成中断。"""
        changed = False
        for name, run in list(self._running.items()):
            if run.process.poll() is not None:
                self._running.pop(name)
                self.ws.forget(run.process)
                run.writer.join(timeout=5)
                self._finish(name, run.process.returncode)
                changed = True
        for name, run in list(self._firing.items()):
            if run.process.poll() is not None:
                self._firing.pop(name)
                self.ws.forget(run.process)
                run.writer.join(timeout=5)
                self._fired(name, run.process.returncode)
                changed = True
        if changed:
            self._save()

    def _prune(self) -> None:
        """停了的后台任务只留最近 HISTORY 条记录；去掉的连日志一起删（那是服务自己写的，不是作品）。"""
        done = [n for n, j in self.jobs.items() if n not in self._running]
        for name in done[:max(0, len(done) - HISTORY)]:
            self.jobs.pop(name)
            for path in (self._log(name), self._log(name).with_suffix(".log.1")):
                path.unlink(missing_ok=True)

    # ---- 定时任务 ----

    def add_schedule(self, name: str, command: str, every_minutes: int | None = None, at: str | None = None,
                     max_minutes: int | None = None) -> str:
        _check_name(name)
        _check_command(command)
        if (every_minutes is None) == (at is None or not at.strip()):
            raise StudioError("every_minutes（每隔几分钟）和 at（每天几点，比如 08:30 或 08:30,20:00）要填一个，只填一个")
        times = None
        if every_minutes is not None and not SCHEDULE_MIN_MINUTES <= every_minutes <= SCHEDULE_MAX_MINUTES:
            raise StudioError(f"间隔要在 {SCHEDULE_MIN_MINUTES} 到 {SCHEDULE_MAX_MINUTES} 分钟之间")
        if every_minutes is None:
            times = _parse_at(at)
        minutes = SCHEDULE_RUN_MINUTES if max_minutes is None else max_minutes
        if not 1 <= minutes <= 24 * 60:
            raise StudioError("每次最长跑多久要在 1 到 1440 分钟之间")
        now = self.now()
        with self.lock:
            self._reap()
            if name in self.jobs:
                raise StudioError(f"已经有叫 {name} 的后台任务（停了的记录也算），换个名字")
            if name not in self.schedules and len(self.schedules) >= SCHEDULE_LIMIT:
                raise StudioError(f"已经有 {SCHEDULE_LIMIT} 个定时任务（最多这么多）：先删掉一个")
            self.ws.refuse_if_full()
            old = self.schedules.get(name)
            s = {"command": command, "every": every_minutes, "at": times, "max_minutes": minutes,
                 "added": _iso(now), "last": (old or {}).get("last"), "skipped": 0}
            s["next"] = _iso(self._next(s, now))
            self.schedules[name] = s
            self._save()
        rule = f"每 {every_minutes} 分钟" if every_minutes else f"每天 {'、'.join(times)}（东京时间）"
        verb = "改了" if old else "加了"
        return (f"{verb}定时任务 {name}：{rule}跑一次，每次最多 {minutes} 分钟；下一次 {when(_time(s['next']))}。"
                "输出进日志，用 jobs 填它的名字看。")

    def remove_schedule(self, name: str) -> str:
        with self.lock:
            if name not in self.schedules:
                raise StudioError(f"没有叫 {name} 的定时任务")
            run = self._firing.pop(name, None)
            if run is not None:
                self.ws.stop(run.process)
                run.writer.join(timeout=5)
            self.schedules.pop(name)
            for path in (self._log(name), self._log(name).with_suffix(".log.1")):
                path.unlink(missing_ok=True)
            self._save()
        return f"删了定时任务 {name}" + ("（正在跑的那一次也停了）。" if run is not None else "。")

    def _next(self, s: dict, now: datetime) -> datetime:
        if s.get("every"):
            step = timedelta(minutes=int(s["every"]))
            prev = _time(s.get("next"))
            if prev is None or prev > now + step:
                return now + step
            if prev > now:
                return prev
            return prev + step * ((now - prev) // step + 1)  # 停机期间错过的不补，接着原来的节拍
        local = now.astimezone(TOKYO)
        best = None
        for hhmm in s.get("at") or ():
            h, m = map(int, hhmm.split(":"))
            t = local.replace(hour=h, minute=m, second=0, microsecond=0)
            if t <= local:
                t += timedelta(days=1)
            best = t if best is None or t < best else best
        return (best or local + timedelta(days=1)).astimezone(timezone.utc)

    def _fire(self, name: str, s: dict, now: datetime) -> None:
        s["next"] = _iso(self._next(s, now))
        if name in self._firing:
            s["skipped"] = int(s.get("skipped") or 0) + 1
            _append(self._log(name), f"—— {when(now)} 到点了，上一次还没跑完，这次跳过 ——\n".encode())
            return
        log = self._log(name)
        _append(log, f"—— {when(now)} 开始：{s['command']} ——\n".encode())
        s["last"] = {"started": _iso(now), "ended": None, "exit": None, "why": ""}
        try:
            process = self.ws.spawn(s["command"], self._env(name))
        except (OSError, StudioError) as exc:
            self._fired(name, None, f"没能启动（{type(exc).__name__}）")
            return
        writer = threading.Thread(target=self._write_log, args=(process, log), daemon=True)
        writer.start()
        self._firing[name] = _Running(process, writer, now + timedelta(minutes=int(s["max_minutes"])))

    @staticmethod
    def _schedule_issue(s: dict, now: datetime, reason: str) -> None:
        """相同排期连续出错只报一次，成功跑完以后再出错才重新报。待取的提醒不因下次运行消失。"""
        if not s.get("failing"):
            s["failing"] = True
            s["interruption"] = f"{when(now)} 定时任务这一次中断了，{reason}。后续仍按原排期。"

    def _fired(self, name: str, code: int | None, why: str = "") -> None:
        s = self.schedules.get(name)
        if s is None:
            return
        now = self.now()
        last = s.get("last") or {}
        last.update(ended=_iso(now), exit=None if why else code, why=why)
        s["last"] = last
        if why or code:
            self._schedule_issue(s, now, why or f"退出状态 {code}")
        elif s.pop("failing", None) and s.get("interruption"):
            s["interruption"] += "后来一次已正常跑完。"
        _append(self._log(name), f"—— {when(now)} {'停了：' + why if why else f'跑完了，退出状态 {code}'} ——\n".encode())

    # ---- 每秒 ----

    def tick(self) -> None:
        now = self.now()
        # 量作品目录占了多少（du，目录大时要好一会儿）在锁外面做：以前在锁里，量的这段时间任务类的工具、取留言都跟着等，
        # 身体取留言只等 10 秒，等不到这一段会话就不再取了（11-13 复盘第 26 条）
        full = self.ws.full()
        with self.lock:
            if self._closed.is_set():
                return
            self._reap()
            changed = False
            for name, run in list(self._running.items()):
                if full:
                    self._halt(name, f"{self.ws.usage_text()}，超了，先停下")
                    changed = True
                elif run.deadline is not None and now >= run.deadline:
                    self._halt(name, "到了最长运行时长")
                    changed = True
            for name, run in list(self._firing.items()):
                if full or now >= run.deadline:
                    self._firing.pop(name)
                    self.ws.stop(run.process)
                    run.writer.join(timeout=5)
                    self._fired(name, run.process.returncode, "作品目录超了上限" if full else "到了这次最长能跑的时间")
                    changed = True
            for name, s in self.schedules.items():
                due = _time(s.get("next"))
                if due is None:
                    s["next"] = _iso(self._next(s, now))
                    changed = True
                elif now >= due:
                    if full:
                        s["next"] = _iso(self._next(s, now))
                        s["skipped"] = int(s.get("skipped") or 0) + 1
                        self._schedule_issue(s, now, "作品目录超了上限，这次没跑")
                        _append(self._log(name), f"—— {when(now)} 到点了，作品目录超了上限，这次没跑 ——\n".encode())
                    else:
                        self._fire(name, s, now)
                    changed = True
            if changed:
                self._save()
        if time.monotonic() - self._swept >= SWEEP_SECONDS:
            self._swept = time.monotonic()
            self.ws.sweep()

    # ---- 看 ----

    def listing(self) -> str:
        with self.lock:
            self._reap()
            lines = [f"后台任务（同时最多 {JOB_LIMIT} 个，现在 {len(self._running)} 个在跑）："]
            for name, job in reversed(list(self.jobs.items())):
                lines.append(f"- {name}：{self._job_line(name, job)}。命令：{job['command']}")
            if not self.jobs:
                lines.append("（没有）")
            lines.append(f"定时任务（最多 {SCHEDULE_LIMIT} 个，东京时间）：")
            for name, s in self.schedules.items():
                rule = f"每 {s['every']} 分钟" if s.get("every") else f"每天 {'、'.join(s.get('at') or ())}"
                lines.append(f"- {name}：{rule}，每次最多 {s['max_minutes']} 分钟；{self._last_line(name, s)}；"
                             f"下一次 {when(_time(s.get('next')))}。命令：{s['command']}")
            if not self.schedules:
                lines.append("（没有）")
            if self.ws.full():
                lines.append(f"（{self.ws.usage_text()}，超了：后台任务停了，定时任务先不跑，新的也开不了。）")
            lines.append("输出都在日志里，填 name 看。")
        return self.ws.redact("\n".join(lines))

    def _job_line(self, name: str, job: dict) -> str:
        resident = "常驻，" if job.get("resident") else ""
        restarted = (f"；工作室重启过 {job.get('restarts')} 次，最近一次 {when(_time(job.get('restarted')))} 按常驻重新开的"
                     if job.get("restarts") else "")
        started = when(_time(job.get("started")))
        if name in self._running:
            limit = self._running[name].deadline
            until = f"，最多跑到 {when(limit)}" if limit else ""
            return f"在跑（{resident}{started} 开始{until}{restarted}）"
        ended = when(_time(job.get("ended")))
        if job.get("state") == "exited":
            return f"自己退出了（{resident}{started} 开始，{ended} 退出，退出状态 {job.get('exit')}{restarted}）"
        return f"停了（{resident}{started} 开始，{ended} 停的：{job.get('why') or '不知道为什么'}{restarted}）"

    def _last_line(self, name: str, s: dict) -> str:
        last = s.get("last")
        skipped = f"，跳过了 {s['skipped']} 次" if s.get("skipped") else ""
        if not last:
            return f"还没跑过{skipped}"
        if name in self._firing:
            return f"{when(_time(last.get('started')))} 开始的这一次正在跑{skipped}"
        how = f"停了：{last['why']}" if last.get("why") else f"退出状态 {last.get('exit')}"
        return f"上一次 {when(_time(last.get('started')))} 开始，{how}{skipped}"

    def read_log(self, name: str, part: int | None = None) -> str:
        _check_name(name)  # 名字要拼进日志的路径：带 ../ 的不能放过去
        with self.lock:
            known = name in self.jobs or name in self.schedules
        log = self._log(name)
        chunks = []
        for path in (log.with_suffix(".log.1"), log):
            try:
                with open_regular(self.ws.root, path) as fh:
                    chunks.append(fh.read(LOG_BYTES + 65536))
            except FileNotFoundError:
                continue
        if not chunks:
            if known:
                return f"{name} 还没有输出。"
            raise StudioError(f"没有叫 {name} 的后台任务或定时任务")
        text = self.ws.redact(b"".join(chunks).decode("utf-8", errors="replace"))
        parts = [text[i:i + LOG_PART_CHARS] for i in range(0, len(text), LOG_PART_CHARS)] or [""]
        n = len(parts) if part is None else part
        if not 1 <= n <= len(parts):
            raise StudioError(f"{name} 的日志一共 {len(parts)} 段，part 要在 1 到 {len(parts)} 之间")
        return f"{name} 的日志，第 {n}/{len(parts)} 段（越往后越新，不填 part 就是最新的一段）：\n{parts[n - 1]}"

    # ---- 程序写日志、留言 ----

    def _env(self, name: str) -> dict[str, str]:
        say = self.ws.root / MESSAGE_DIR / f"{name}.txt"
        if not say.parent.exists():
            say.parent.mkdir()
            self.ws._make_accessible(say.parent)
        return {"STUDIO_JOB": name, "STUDIO_SAY": str(say)}

    def _write_log(self, process: subprocess.Popen, log: Path) -> None:
        """把程序的输出一行一行写进日志（先打码，凭证原文不落盘），写满 LOG_BYTES 滚一次。"""
        buf = b""
        while chunk := process.stdout.read1(65536):
            buf += chunk
            if b"\n" not in buf and len(buf) < 65536:
                continue
            cut = buf.rfind(b"\n") + 1 or len(buf)
            self._log_write(log, buf[:cut])
            buf = buf[cut:]
        if buf:
            self._log_write(log, buf)
        process.stdout.close()

    def _log_write(self, log: Path, data: bytes) -> None:
        data = self.ws.redact(data.decode("utf-8", errors="replace")).encode()
        try:
            if log.exists() and log.stat().st_size + len(data) > LOG_BYTES:
                log.replace(log.with_suffix(".log.1"))
            _append(log, data)
        except OSError:
            pass  # 写不进日志（盘满了）：输出丢掉，程序照跑

    def messages(self, *, interruptions_only: bool = False) -> dict:
        """中断随任务记录持久化，优先交付。单取中断时不碰程序留言的游标和社交未读。"""
        with self.lock:
            pending = [(name, task) for group in (self.jobs, self.schedules)
                       for name, task in group.items() if task.get("interruption")]
            batch = pending[:MESSAGES_PER_POLL]
            out = [{"from": self.ws.redact(name), "text": task["interruption"], "interrupted": True}
                   for name, task in batch]
            more, waiting = len(pending) > len(batch), {}
            if not interruptions_only:
                got, left, waiting = self._program_messages(MESSAGES_PER_POLL - len(out))
                out += got
                more |= left
            if batch:
                for _, task in batch:
                    del task["interruption"]
                self._save()
        text = "\n".join(f"{m['from']}：{m['text']}" for m in out) or "（没有新留言）"
        return {"messages": out, "more": more, "text": text, **waiting}

    def _program_messages(self, room: int) -> tuple[list[dict], bool, dict]:
        """留言/*.txt 里上次之后新写的整行，读到哪记在 .studio/messages.json。"""
        folder = self.ws.root / MESSAGE_DIR
        path = self.ws.state_dir() / "messages.json"
        try:
            seen = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except (OSError, ValueError):
            seen = {}
        seen = seen if isinstance(seen, dict) else {}
        before = json.dumps(seen, sort_keys=True)
        # 收件箱的未读和程序留言一起带回。只有变化才交 waiting，读空也要清掉旧数。
        waiting = {}
        try:
            with open_regular(self.ws.root, folder / WAIT_FILE) as stream:
                pending = self.ws.redact(stream.read(MESSAGE_READ_BYTES).decode("utf-8").strip())[:MESSAGE_CHARS]
        except FileNotFoundError:
            pending = ""
        except (OSError, UnicodeError) as exc:
            log.warning("收件箱未读数没读到，保留上一次的记录：%s", exc)
            pending = seen.get(WAIT_FILE, "")
        if pending != seen.get(WAIT_FILE, ""):
            seen[WAIT_FILE] = pending
            waiting["waiting"] = pending
        out: list[dict] = []
        more = False
        files = sorted(folder.glob("*.txt")) if folder.is_dir() and not folder.is_symlink() else []
        for file in files:
            if len(out) >= room:
                more = True
                break
            got, left = self._read_messages(file, seen, room - len(out))
            out += got
            more |= left
        if json.dumps(seen, sort_keys=True) != before:
            temp = path.with_name("messages.json.tmp")
            temp.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
            temp.replace(path)
        return out, more, waiting

    def _read_messages(self, path: Path, seen: dict, room: int) -> tuple[list[dict], bool]:
        """一个留言文件里新的几行。返回（留言，后面还有没有）。文件换了（inode 变了、变短了）从头读。"""
        try:
            stream = open_regular(self.ws.root, path)
        except OSError:
            return [], False
        with stream as fh:
            info = os.fstat(fh.fileno())
            mark = seen.get(path.name) if isinstance(seen.get(path.name), dict) else {}
            pos = mark.get("pos", 0)
            if mark.get("ino") != info.st_ino or not isinstance(pos, int) or not 0 <= pos <= info.st_size:
                pos = 0
            fh.seek(pos)
            data = fh.read(MESSAGE_READ_BYTES)
        lines = data.split(b"\n")
        lines = lines[:-1]  # 最后一截没有换行：还没写完，下次再取
        if not lines and len(data) == MESSAGE_READ_BYTES:
            lines = [data]  # 一行长得没边：当成一句，截断
        out = []
        for raw in lines[:room]:
            pos += min(len(raw) + 1, len(data))
            text = raw.decode("utf-8", errors="replace").strip()
            if text:
                text = text if len(text) <= MESSAGE_CHARS else text[:MESSAGE_CHARS] + "…"
                out.append({"from": path.stem, "text": self.ws.redact(text)})
        seen[path.name] = {"ino": info.st_ino, "pos": pos}
        left = len(lines) > room or (len(data) == MESSAGE_READ_BYTES and pos < info.st_size)
        return out, left


def _append(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def _check_name(name: str) -> None:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise StudioError("名字只能用文字、数字、_ 和 -，最长 40 个字")


def _check_command(command: str) -> None:
    if not isinstance(command, str) or not command.strip() or len(command.encode()) > MAX_TEXT_BYTES:
        raise StudioError("命令为空或太长")


def _parse_at(at: str) -> list[str]:
    times = []
    for piece in re.split(r"[,，、\s]+", at.strip()):
        m = _AT.fullmatch(piece)
        if m is None:
            raise StudioError(f"时刻要写成 HH:MM（东京时间），几个用逗号隔开：{piece!r} 看不懂")
        times.append(f"{int(m.group(1)):02d}:{m.group(2)}")
    times = sorted(set(times))
    if len(times) > AT_TIMES:
        raise StudioError(f"一天最多 {AT_TIMES} 个时刻")
    return times
