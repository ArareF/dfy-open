"""上网：在一个网站上的一整趟，另开一小段会话去办，不占着手。只带回结果和最后停在的那一页。"""
from dataclasses import replace
from uuid import uuid4

import httpx

from .. import config
from ..hands import ORIGINAL, check
from ..hands.work import Call, Outcome, Tool
from ..llm import calls, function
from ..things import Rejected, Unavailable

OPENING = f"""你是她的手，这一小段只在{{site}}上把眼前这一件事办完，没说的不多做。
每一步叫一个工具，看了结果再叫下一个。上一趟停在的那一页会给你，能接着就接着，不用重开。
这一步做完、停在的那一页就是她要的，就在这一步填 last，不用再叫 finish。别的用 finish 带回一句结果，说真发生的事。
她最后看到的是你停在的那一页，路过的页她看不到。
要写的原话填 {ORIGINAL}，程序会换成她的原文。拿不准成没成，只查看，不重发。没做成就停下照实说。
"""
FINISH = Tool("finish", "带回结果", {
    "text": "一句结果", "state": {"type": "string", "enum": ["done", "failed", "question", "uncertain"]}}, None, ("text", "state"))
LAST = {"last": {"type": "boolean", "description": "做完这一步就办完了，填 true"}}


class Errand:
    def __init__(self, hands, store, trips, name, label, tools):
        """trips：哪一趟 → 发过东西没有、正在做的那一步。叫停时要用。"""
        self.hands, self.store, self.trips, self.name, self.label = hands, store, trips, name, label
        self.tools = {t.name: t for t in tools}

    def tool(self):
        can = "、".join(t.description for t in self.tools.values())
        return Tool(self.name, f"去{self.label}上办一件事，看完把那一页带给她。能做的：{can}。",
                    {"what": "要办什么，写全：网址、找什么、点哪一条、看到哪儿为止。接着刚才那页的就说接着",
                     "source": "要带去传上去的那条原文或作品，没有就不写"},
                    self.run, ("what",), slow=True, sends=True, awaited=True, lane=self.name, look=self.look, stop=self.stop)

    async def stop(self, call):
        if call.id not in self.trips:
            return  # 刚要出门，或者刚办完
        trip = self.trips.pop(call.id)
        if trip["step"]:
            tool, step = trip["step"]
            await tool.stop(step)
        return trip["sent"]

    async def look(self, call, args):
        return await self.run(call, args, looking=True)

    async def run(self, call, args, looking=False):
        trip = self.trips[call.id] = {"sent": looking, "step": None}
        got = await self._go(call, args, looking, trip)
        del self.trips[call.id]
        return got

    async def _go(self, call, args, looking, trip):
        tools = {name: t for name, t in self.tools.items() if not (looking and t.sends)}
        schemas = [function(t.name, t.description, t.parameters | LAST, t.required) for t in tools.values()]
        schemas.append(function(FINISH.name, FINISH.description, FINISH.parameters, FINISH.required))
        messages = [{"role": "system", "content": OPENING.format(site=self.label) + "\n".join(
            f"{t.name}：{t.usage}" for t in tools.values() if t.usage)}, {"role": "user", "content": self._task(call, args, looking)}]
        page, works = Outcome(""), []
        try:
            for _ in range(config.MOUSE_STEPS):
                answer, _ = await self.hands.models.chat(messages, "上网", schemas, config.HAND_MODEL)
                messages.append(answer)
                images = []
                for id, name, values in calls(answer):
                    last = values.pop("last", False)
                    wrong = self._wrong(call, tools | {"finish": FINISH}, name, values)
                    if name == "finish" and not wrong:
                        state = "failed" if values["state"] == "uncertain" and not trip["sent"] else values["state"]
                        return replace(page, text="\n".join(filter(None, (values["text"], page.text))), state=state, works=tuple(works))
                    got = Outcome(f"没做：{wrong}", "failed") if wrong else await self._step(call, tools[name], values, trip)
                    works += got.works
                    if got.state == "done" and got.note:  # 存图、关页这些不换页
                        page = replace(got, note="")
                        self.store.put("web:" + self.name, {"text": got.text, "note": got.note})
                    if got.state == "question" or last and got.state == "done":
                        return replace(got, note="", works=tuple(works))
                    messages.append({"role": "tool", "tool_call_id": id, "content": "\n".join(filter(None, (got.text, got.note)))})
                    images += got.images
                if not calls(answer):
                    break
                if images:
                    messages.append({"role": "user", "content": [{"type": "image", "file": f} for f in images]})
        except (Unavailable, Rejected, httpx.HTTPError):
            if trip["sent"]:
                raise
            return Outcome(f"{self.label}那边半路断了，没办成。", "failed", works=tuple(works))
        end = f"又去{self.label}看了一眼，还是拿不准刚才那下成没成。" if looking else f"在{self.label}上做到一半停下了。"
        return replace(page, text="\n".join(filter(None, (end, page.text))),
                       state="uncertain" if trip["sent"] else "failed", works=tuple(works))

    def _task(self, call, args, looking):
        before = self.store.get("web:" + self.name, {})
        return "\n".join(filter(None, (
            f"上一趟停在这一页：\n{before['text']}\n{before['note']}" if before else "",
            f"要办的：{args['what']}",
            f"要写的原话她写好了，开头是「{call.text[:config.HAND_PEEK]}」。" if call.text else "",
            f"要传上去的那件，source 填 {args['source']}" if args.get("source") else "",
            "这件上次做到一半断了。只看做成了没有，不动手。" if looking else "")))

    def _wrong(self, call, tools, name, values):
        """这一步填得哪儿不对，对的就是空的。"""
        if name not in tools:
            return f"没有 {name} 这个做法"
        if values.get("source") and values["source"] not in (*call.items, *call.works):
            return "没有带着这一件"
        try:
            check(tools[name], values)
        except ValueError as error:
            return str(error)

    async def _step(self, call, tool, values, trip):
        step = Call(uuid4().hex, call.want, call.text, call.items, call.works)
        # 按播放、翻页这些没发出去什么，手填 sending=false
        trip["step"], trip["sent"] = (tool, step), trip["sent"] or tool.sends and values.get("sending", True)
        got = await tool.run(step, values)
        trip["step"] = None
        return await self.hands.queue.check(got) if got.outside else got
