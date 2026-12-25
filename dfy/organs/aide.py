"""帮手：交给帮手办的事（子代理，dfy/helper.py）。帮手只写计划书，不替她动手。

她用 ask_helper（dfy/tools/helper.py）交出去就接着过；子代理在后台线程跑，账和过程到这里记下。
计划书写好了，她醒着时把它存进工作室的 config.HELPER_PLAN_DIR/，告诉她放在哪、开头是什么，剩下的她自己去读。
"""

import base64

from datetime import datetime

from .. import config
from .. import events as ev
from ..kernel.stimuli import Level
from ..speech import stamp
from ..tools import cut
from ..tools.helper import READ_PLAN
from . import Organ


class Aide(Organ):
    name = "帮手"
    read_plans = True

    def tools(self) -> tuple:
        """读已交付的计划不依赖帮手或工作室在线。没有帮手且没有计划可读时不添名片。"""
        if self.read_plans and (self.core.helper is not None or any(r["ok"] for r in self.state.helper_reports)
                                or any(e.payload.get("readable") for e in self.rec.log.latest(ev.HELPER))):
            return (READ_PLAN,)
        return ()

    def boot(self) -> None:
        """上次关机时子代理还在做：线程没了，照实记下来。"""
        if self.state.helper_running is not None:
            self.rec(ev.HELPER, {"op": "done", "id": self.state.helper_running, "ok": False, "broken": True,
                                 "task": cut(self.rec.log.get(self.state.helper_running).payload["task"], 200),
                                 "report": "刚才断片了，这件事做到一半断了。工作室里的文件都还在。"})

    def next_at(self) -> datetime | None:
        return self.core.helper.next_at() if self.core.helper is not None else None

    def shutdown(self, now: datetime) -> None:
        if self.core.helper is not None:
            self.core.helper.stop()
            for p in self.core.helper.take(now):
                self.rec(ev.HELPER, p)

    def sense(self, now: datetime) -> None:
        """子代理那边的账和过程到这儿记下；做完了的，她在（做事、歇着）时告诉它（睡着、整理、病着时先留着，state.helper_reports）。
        计划书是外面写的，先过遮挡（senses.plan_hidden：只问有没有夹着和她托的事无关的指令），没事才存进工作室。"""
        if self.core.helper is not None:
            for p in self.core.helper.take(now):
                self.rec(ev.HELPER, p)
        s = self.state
        if not self.here():
            return
        for r in s.helper_reports:
            message, readable = self._told(now, r)
            self.queue.add(stamp(now, message), Level.PLAIN, "result")
            told = {"op": "told", "id": r["id"]}
            if readable:
                told["readable"] = True
            self.rec(ev.HELPER, told)  # 先排上、再记告诉过了

    def _told(self, now: datetime, r: dict) -> tuple[str, bool]:
        """告诉她的那一句和能否按编号补读。只有审核通过、没能交付可直接读的文件才开放补读。"""
        task, plan = r["task"], r["report"]
        if not r["ok"]:
            message = TEXT["failed"].format(task=task, report=self.senses.screen("帮手交回的话", "读着不对劲，没细看。", plan))
            return message, False
        hidden, checked = self.senses.plan_hidden(task, plan)
        if hidden or not checked:
            return TEXT["veiled"].format(task=task), False
        head = cut(plan, config.HELPER_PLAN_HEAD_CHARS)
        path = f"{config.HELPER_PLAN_DIR}/{now.astimezone(config.LIFE_TZ):%m%d-%H%M}-{r['id']}.md"
        data = plan.encode()
        err = "工作室连不上"
        if self.core.outside is not None:
            _, err = self.core.outside.io(config.STUDIO_PLUGIN, config.STUDIO_PUT,
                                          {"path": path, "data": base64.b64encode(data).decode("ascii")})
        if self.read_plans and (err or len(data) > config.STUDIO_TEXT_BYTES):
            where = f"没放进工作室，{err}" if err else f"放在工作室的 {path}，文件太大，不能直接读"
            return TEXT["readable"].format(task=task, where=where, id=r["id"], head=head), True
        if err:
            return TEXT["not_put"].format(task=task, error=err, head=head), False
        return TEXT["ready"].format(task=task, path=path, head=head), False


# 写给她的话（由 Gemini 写，见设计文档第 7 节"给她的话怎么写"）
TEXT = {
    "readable": "交给帮手的事（{task}），计划书写好了。{where}。用「托帮手·读计划」读 #{id} 的全文。\n{head}",
    "ready": "交给帮手的事（{task}），计划书写好了，放在工作室的 {path}，剩下的用「工作室·读」看。开头：\n{head}",
    "veiled": "交给帮手的事（{task}），计划书写好了，但读着不对劲，没细看，也没放进工作室。",
    "not_put": "交给帮手的事（{task}），计划书写好了，但没放进工作室：{error}。开头：\n{head}",
    "failed": "交给帮手的事（{task}），计划书没写成。它交回的话：\n{report}",
}
