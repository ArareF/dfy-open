"""子代理（设计文档第 5 节）：它把一件事交给 Claude（或 .env 切过去的别家），
自己接着过，做完身体推一条刺激告诉它。

- 跑在身体进程的后台线程里（不放工作室：作品程序读得到那里的文件，会偷走 key）。线程不碰事件表和状态，
  每轮的账和过程放进队列（take），主线程到点取了记 helper（dfy/organs/aide.py）。
- 手脚：工作室的全部工具（去掉 studio_ 前缀，part_of 的除外）、网页搜索和抓取（Claude 自带；别家用身体的 Web）。
  只在交任务时判一次泄露（dfy/tools/helper.py），不用每步都判。
  没有人格和记忆，不碰它的号、它的电脑，也不替它说话。
- 上限：同时一件；一件事 HELPER_TASK_USD 美元、HELPER_MAX_STEPS 轮、HELPER_MAX_MINUTES 分钟，快到了提醒收尾，到了就停。
- 重启：线程没了，下次 boot 记这件事断了（broken），照实告诉它；写进工作室的文件都还在。
- 回放不开线程：ReplayHelper 把记下的 step / done 按时间递回来（dfy/replay.py）。
"""

import calendar
import json
import logging
import threading
import time
from datetime import datetime
from typing import Any, Callable

from . import config, prompting
from .llm import LLMError, Step, ToolAnswer, _retryable
from .plugins import BadParams, PluginError, _one_image, check_args
from .state import State
from .tools import cut
from .web import Web, WebError

log = logging.getLogger(__name__)

STOPPED = "身体要关机了，先停在这儿。"


def month_left(s: State, now: datetime) -> float:
    """这个月 Claude 还能花多少。"""
    local = now.astimezone(config.LIFE_TZ)
    spent = s.claude_month_spent if s.claude_month == f"{local:%Y-%m}" else 0.0
    return config.CLAUDE_MONTH_BUDGET_USD - spent


def left_today(s: State, now: datetime) -> float:
    """今天 Claude 还能花多少：本月剩下的（不算今天花的）平摊到剩下的天数。额度当月过期，前面省下的自动留给后面。"""
    local = now.astimezone(config.LIFE_TZ)
    today = s.claude_day_spent if s.day == local.date() else 0.0
    days = calendar.monthrange(local.year, local.month)[1] - local.day + 1
    left = month_left(s, now)
    return min(left, (left + today) / days - today)


_WEB_TOOLS = (
    {"name": "web_search", "description": "搜网上，返回标题、链接和摘要。",
     "schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "web_fetch", "description": "抓一个网址的正文。",
     "schema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
)


class Helper:
    """brain_for：给它一个记账的钩子，返回 llm.Claude 或 llm.OpenAICompat。spawn：怎么开工（测试里当场做完）。"""

    def __init__(self, brain_for: Callable[[Callable[[dict], None]], Any], plugins, clock, web: Web | None = None,
                 spawn: Callable[[Callable[[], None]], None] | None = None):
        self._calls: list[dict] = []  # 这一轮模型调用的账（成败都算），只有工作线程碰
        self._brain = brain_for(self._calls.append)
        self.provider = self._brain.provider
        self._plugins = plugins
        self._clock = clock
        self._web = web
        self._spawn = spawn or (lambda f: threading.Thread(target=f, name="helper", daemon=True).start())
        self._items: list[tuple[datetime, dict]] = []
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self.wake = threading.Event()  # 身体接上自己的（收件箱的 wake）

    # ---- 主线程用 ----

    def start(self, task_id: int, task: str, budget: float) -> None:
        self._spawn(lambda: self._work(task_id, task, budget))

    def stop(self) -> None:
        self._stopped.set()

    def next_at(self) -> datetime | None:
        with self._lock:
            return self._items[0][0] if self._items else None

    def take(self, now: datetime) -> list[dict]:
        with self._lock:
            due = [p for at, p in self._items if at <= now]
            self._items = [x for x in self._items if x[0] > now]
            return due

    # ---- 工作线程 ----

    def _put(self, payload: dict) -> None:
        with self._lock:
            self._items.append((self._clock.now(), payload))
        self.wake.set()

    def _done(self, task_id: int, task: str, ok: bool, report: str) -> None:
        self._put({"op": "done", "id": task_id, "ok": ok, "task": cut(task, 200),
                   "report": cut(report, config.HELPER_REPORT_CHARS)})

    def _work(self, task_id: int, task: str, budget: float) -> None:
        try:
            self._run(task_id, task, budget)
        except Exception as e:  # 线程的边界：出什么错都不能让这件事没了下文
            log.exception("子代理出错")
            self._done(task_id, task, False, f"做到一半出错了：{e}")

    def _tools(self) -> list[dict]:
        listing = self._plugins.list_tools().get(config.STUDIO_PLUGIN) or {}
        if not listing.get("ok"):
            raise PluginError(f"工作室连不上：{listing.get('error', '')}")
        tools = []
        for t in listing.get("tools") or ():
            meta = t.get("meta") if isinstance(t.get("meta"), dict) else {}
            d = meta.get("dfy") if isinstance(meta.get("dfy"), dict) else {}
            if t.get("name") in config.HELPER_STUDIO_TOOLS and not d.get("part_of"):
                tools.append({"name": t["name"], "description": t.get("description") or t["name"],
                              "schema": t.get("input_schema") or {"type": "object", "properties": {}}})
        if not self._brain.searches and self._web is not None:
            tools += _WEB_TOOLS
        return tools

    def _run(self, task_id: int, task: str, budget: float) -> None:
        tools = self._tools()
        by_name = {t["name"]: t for t in tools}
        talk = self._brain.talk(prompting.render("helper_system").strip(), task, tools)
        began, spent, said, nudged = time.monotonic(), 0.0, "", False
        limit = config.HELPER_MAX_MINUTES * 60
        for n in range(1, config.HELPER_MAX_STEPS + 1):
            if self._stopped.is_set():
                self._done(task_id, task, False, STOPPED)
                return
            step, error = self._step(talk)
            cost, usage = self._settle()
            said = step.text if step is not None and step.text.strip() else said
            answers, calls = [], []
            if step is not None:
                for call_id, name, args in step.calls:
                    answer, paid = self._use(by_name, call_id, name, args)
                    answers.append(answer)
                    cost += paid
                    calls.append({"name": name, "args": cut(json.dumps(args, ensure_ascii=False), config.HELPER_LOG_CHARS),
                                  "result": cut(answer.text, config.HELPER_LOG_CHARS), "is_error": answer.is_error})
            spent += cost
            self._put({"op": "step", "id": task_id, "n": n, "provider": self.provider, "cost": cost} | usage
                      | ({"text": cut(step.text, config.HELPER_LOG_CHARS), "calls": calls, "stop": step.stop}
                         if step is not None else {"error": error}))
            if step is None:
                self._done(task_id, task, False, f"调模型没成：{error}" + (f"\n写到一半的：{said}" if said else ""))
                return
            if step.stop == "done":
                self._done(task_id, task, True, step.text or said or "（没写报告）")
                return
            if step.stop in ("cut", "refused"):
                why = "写满上限被截断了" if step.stop == "cut" else "它拒绝了这件事"
                self._done(task_id, task, False, f"{why}。" + (f"写到的：{said}" if said else ""))
                return
            elapsed = time.monotonic() - began
            if spent >= budget or elapsed >= limit:
                self._done(task_id, task, False, "到上限了，先停在这儿。" + (f"写到的：{said}" if said else ""))
                return
            if step.stop == "pause":
                continue
            note = ""
            near = (spent >= budget * config.HELPER_NUDGE_AT or elapsed >= limit * config.HELPER_NUDGE_AT
                    or n >= config.HELPER_MAX_STEPS - 3)
            if near and not nudged:
                nudged, note = True, "快到这件事的上限了。收个尾，然后写报告：做成了什么、文件在哪、没做完的是什么。"
            talk.answer(answers, note)
        self._done(task_id, task, False, "想了太多轮，先停在这儿。" + (f"写到的：{said}" if said else ""))

    def _step(self, talk) -> tuple[Step | None, str]:
        tries = config.HELPER_RETRIES
        while True:
            try:
                return talk.step("helper"), ""
            except LLMError as e:
                if tries <= 0 or not _retryable(e) or self._stopped.wait(config.HELPER_RETRY_SECONDS):
                    return None, str(e)
                tries -= 1

    def _settle(self) -> tuple[float, dict]:
        """这一轮模型调用的账（含重试）。"""
        calls, self._calls[:] = list(self._calls), []
        usage = {"model": next((c.get("model") for c in calls), None)}
        for k in ("input_tokens", "cache_hit_tokens", "output_tokens", "searches"):
            total = sum(c.get(k) or 0 for c in calls)
            if total:
                usage[k] = total
        return sum(c.get("cost") or 0.0 for c in calls), usage

    def _use(self, by_name: dict, call_id: str, name: str, args: Any) -> tuple[ToolAnswer, float]:
        """调一个工具。工具的错、参数的错都写成文字交回去，它自己看着办。返回（结果，花费）。"""
        tool = by_name.get(name)
        if tool is None:
            return ToolAnswer(call_id, f"没有这个工具：{name}", True), 0.0
        try:
            check_args(tool["schema"], args)
            if name in ("web_search", "web_fetch"):
                got = self._web.search(args["query"]) if name == "web_search" else self._web.fetch(args["url"])
                return (ToolAnswer(call_id, cut(json.dumps(got, ensure_ascii=False), config.HELPER_RESULT_CHARS)),
                        config.SEARCH_PRICE_USD)
            r = self._plugins.call(config.STUDIO_PLUGIN, name, args)
        except (BadParams, PluginError, WebError) as e:
            return ToolAnswer(call_id, f"{name} 没做成：{e}", True), 0.0
        pics, skipped = [], 0
        for p in r.get("images") or ():
            try:
                data, mime = _one_image(p if isinstance(p, dict) else {})
            except ValueError:
                skipped += 1
                continue
            if len(data) > config.HELPER_IMAGE_BYTES:
                skipped += 1
                continue
            pics.append({"data": p["data"], "mime": mime})
        text = cut(str(r.get("text") or ""), config.HELPER_RESULT_CHARS)
        if skipped:
            text += f"\n（有 {skipped} 张图太大或不是能看的图，没放进来）"
        return ToolAnswer(call_id, text, bool(r.get("is_error")), tuple(pics)), 0.0


class ReplayHelper:
    """回放：记下的 step / done 按当时的时间递回来，不开线程、不调模型。"""

    def __init__(self, provider: str, recorded: list[tuple[datetime, dict]]):
        self.provider = provider
        self._items = list(recorded)
        self._started: set[int] = set()  # 交出去了才递回来：同一刻做完的，不能排到交出去之前
        self.wake = threading.Event()

    def start(self, task_id: int, task: str, budget: float) -> None:
        self._started.add(task_id)

    def stop(self) -> None:
        pass

    def _ready(self) -> list[tuple[datetime, dict]]:
        return [x for x in self._items if x[1]["id"] in self._started]

    def next_at(self) -> datetime | None:
        ready = self._ready()
        return ready[0][0] if ready else None

    def take(self, now: datetime) -> list[dict]:
        due = [x for x in self._ready() if x[0] <= now]
        self._items = [x for x in self._items if x not in due]
        return [p for _, p in due]
