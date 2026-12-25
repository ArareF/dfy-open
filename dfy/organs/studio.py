"""工作室中断提醒可以单独叫她，普通留言只跟着别的事交给她。"""

from datetime import datetime

from .. import config
from ..kernel.stimuli import Level
from ..speech import stamp
from . import Organ


class StudioMessages(Organ):
    name = "工作室消息"
    connected = interruptions = False
    due: datetime | None = None
    retry: datetime | None = None

    def connect(self, studio: dict) -> None:
        # 清单来自工作室或当时的回放。旧版只能取留言，不额外发起请求。
        tool = next((t for t in studio.get("tools") or () if isinstance(t, dict)
                     and t.get("name") == config.STUDIO_MESSAGES), None)
        self.connected = bool(studio.get("ok") and tool and self.core.toolbox.get(f"{config.STUDIO_PLUGIN}_read"))
        schema = tool.get("input_schema") if tool else None
        self.interruptions = isinstance(schema, dict) and "interruptions_only" in (schema.get("properties") or {})
        self.due = self.clock.now() + config.CORE_TICK
        self.retry = None

    def next_at(self) -> datetime | None:
        # 按上次取件的时刻定下次，不能因中途醒过而把检查一再往后推。
        if (self.connected and self.interruptions and self.here()
                and not self.queue.waiting() and not self.core.speech.busy):
            return self.retry or self.due
        return None

    def sense(self, now: datetime) -> None:
        due = self.next_at()
        if due is not None and now >= due:
            self.take(now, interruptions_only=True)

    def take(self, now: datetime, *, interruptions_only: bool = False) -> None:
        if (not self.connected or self.state.tidy is not None or self.core.outside is None
                or (self.retry is not None and now < self.retry)):
            return
        self.due = now + config.CORE_TICK
        args = {"interruptions_only": True} if interruptions_only else {}
        result, why = self.core.outside.io(config.STUDIO_PLUGIN, config.STUDIO_MESSAGES, args)
        if why is not None:
            self.retry = now + config.STUDIO_MESSAGES_RETRY
            return
        self.retry = None
        got = result.get("structured") if isinstance(result.get("structured"), dict) else {}
        messages = got.get("messages")
        for m in messages[:config.STUDIO_MESSAGES_MAX] if isinstance(messages, list) else ():
            if not isinstance(m, dict):
                continue
            who = " ".join(str(m.get("from") or "").split())[:40]
            text = str(m.get("text") or "").strip()[:config.STUDIO_MESSAGE_CHARS]
            if not who or not text:
                continue
            if m.get("interrupted") is True:
                notice = self.senses.screen("工作室任务", "", f"工作室任务「{who}」：{text}")
                self.queue.add(stamp(now, notice), Level.PLAIN, "result")
            elif not interruptions_only:
                text = self.senses.screen(f"工作室程序 {who}", "", text)
                self.queue.add(stamp(now, f"工作室的程序 {who} 留了条消息：{text}"), Level.ALONG)
        if got.get("more") is True and not interruptions_only:
            self.queue.add(stamp(now, "程序还有留言没带上，下次有事时接着给。"), Level.ALONG)
