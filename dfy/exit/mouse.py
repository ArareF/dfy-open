"""没有现成的就动键鼠：另开一小段会话，看一眼、点一下，最后只带回结果。"""
import json

from .. import config
from ..hands.work import Outcome, Tool
from ..llm import calls, function
from ..things import Refused

OPENING = """你是她的手，这一小段只把眼前这件事办完。看一眼，点一下，再看一眼。
照按钮编号点，读不出来的画布才看截图点。广告和弹窗自己关掉。
不填密码，不做人机验证，不付钱。要注册、要同意条款的，停下来说要先问他。
她没说的不做。要写的原话填 $原话，程序会换成她的原文。拿不准成没成，只查看，不重发。
办完用 finish 带回一句结果，说真发生的事。
"""
LOOKING = ("read", "screenshot", "scroll")
PAGE = function("page", "看一眼，或者动一下网页", {
        "operation": {"type": "string", "enum": ["read", "screenshot", "click", "fill", "scroll", "press", "point"]},
        "args": {"type": "object", "description": "click、fill 要 control，fill 还要 text，scroll 要 x、y，press 要 key，"
                                                  "point 要 canvas（第几块，从 0 数）、x、y；"
                                                  "click、press、point 必填 sending：这一下会发给别人看的内容，只打开、关掉、翻页就写空字符串"}}, ("operation", "args"))
FINISH = function("finish", "带回结果", {
    "text": "一句结果", "state": {"type": "string", "enum": ["done", "failed", "question", "uncertain"]}}, ("text", "state"))


class Mouse:
    def __init__(self, models, browse, public, opening=OPENING, action=PAGE, looking=LOOKING, read=None):
        self.models, self.browse = models, browse
        self.public = public
        self.read = read
        self.opening, self.schemas, self.looking = opening, [action, FINISH], looking

    def tool(self):
        return Tool("browser_mouse", "没有现成的工具时，打开网页一下一下点。", {"url": "从哪一页开始", "text": "要写的原话"},
                    self.run, ("url",), slow=True, sends=True, lane="browser", look=self.look)

    async def look(self, call, args):
        return await self.run(call, args, looking=True)

    async def run(self, call, args, looking=False):
        got = await self.browse("open", {"url": args["url"]})
        if "page" not in got:
            return Outcome(got["text"], got["state"])
        page = got["page"]
        async def act(operation, values):
            return await self.browse(operation, values | {"page": page})
        try:
            return await self.follow(call, got, act, looking)
        finally:
            await self.browse("release", {"page": page})

    async def follow(self, call, got, act, looking=False, opening=None):
        want = call.want + ("\n只看这件事做成了没有，不动手。" if looking else "")
        messages = [{"role": "system", "content": self.opening if opening is None else opening}, {"role": "user", "content": want}]
        sent = looking  # 有没有按过会发给别人看的那一下
        def unfinished(text):
            if looking:
                text = "又看了一眼，还是拿不准刚才那下成没成。"
            return Outcome(text, "uncertain" if sent else "failed")
        for _ in range(config.MOUSE_STEPS):
            if got["state"] == "question":
                return Outcome(got["text"], "question")
            seen = json.dumps({k: v for k, v in got.items() if k != "images"}, ensure_ascii=False)
            images = got.get("images", ())
            if self.read:
                seen, images, checked = await self.read(seen, images)
                if not checked:
                    return Outcome(seen, "question")
            messages.append({"role": "user", "content": [
                {"type": "text", "text": seen}, *({"type": "image", "file": f} for f in images)]})
            answer, _ = await self.models.chat(messages, "动键鼠", self.schemas, config.HAND_MODEL)
            messages.append(answer)
            steps = calls(answer)
            if len(steps) != 1:
                return unfinished("点到一半停下了，还没办完。")
            id, name, values = steps[0]
            if name == "finish":
                return Outcome(values["text"], values["state"], outside=True)
            sent = sent or bool(values["args"].get("sending"))
            got = await self.step(call, act, values["operation"], values["args"], looking)
            messages.append({"role": "tool", "tool_call_id": id, "content": got["state"]})
        return unfinished("点了好多下，还没办完。")

    async def step(self, call, act, operation, args, looking):
        if looking and operation not in self.looking:
            return {"state": "failed", "text": "这回只看，不动手。"}
        if "text" in args:
            args = args | {"text": args["text"].replace("$原话", call.text)}
        try:
            args = dict(args)
            sending = args.pop("sending") if operation in ("click", "double_click", "press", "point") else ""
            if not isinstance(sending, str):
                raise TypeError("sending 要写成文字")
            sending = sending.replace("$原话", call.text)
            async def move():
                return await act(operation, args)
            return await self.public(sending, move) if sending else await move()
        except Refused as error:
            return {"state": "question", "text": str(error)}
        except (KeyError, ValueError, TypeError) as error:
            return {"state": "failed", "text": f"参数不对：{error}"}
