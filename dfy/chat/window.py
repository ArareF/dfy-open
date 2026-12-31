"""在 QQ 窗口里做没有接口的事。对应「动键鼠」「QQ」。"""
from functools import partial

import httpx

from .. import config
from ..exit.mouse import Mouse
from ..hands import APPROVED, Outcome, Tool
from ..llm import function
from ..things import Refused, Unavailable

OPENING = """你是她的手，这一小段只在 QQ 窗口里把眼前这一件事办完。
看完整截图，动一下，再看新截图；每次只做一个动作，坐标用整张画面的像素，不换算比例。
她没说的不做。红包、转账、付钱不碰；要扫码、要验证、要登录就停下，说要等他来。
加好友、进群只在这件事已经先问过他时做；普通投票、接龙不顺带加人或进群。
要写的原话填 $原话，程序会换成她的原文。拿不准成没成，只查看，不重发。
办完用 finish 带回一句结果，说真发生的事。
"""
ACTION = function("window", "看一眼，或者动一下 QQ 窗口。", {
    "operation": {"type": "string", "enum": ["screenshot", "click", "double_click", "scroll", "press", "write"]},
    "args": {"type": "object", "description": "click、double_click 要 x、y；scroll 要 x、y、direction（up/down/left/right）、steps；"
                                              "press 要 key（如 Return、Escape、ctrl+a）；write 要 text；"
                                              "click、double_click、press 必填 sending：这一下会发给别人看的内容，只打开、关掉、翻页就写空字符串"}}, ("operation", "args"))


class Window:
    def __init__(self, qq, models, url, transport=None):
        self.qq, self.chat = qq, qq.chat
        self.http = httpx.AsyncClient(base_url=url, headers={"Authorization": f"Bearer {qq.token}"},
                                      timeout=config.CHAT_TIMEOUT, transport=transport)
        self.mouse = Mouse(models, self.act, partial(self.chat.public, ""), OPENING, ACTION, ("screenshot",))

    def register(self, hands):
        for name, description, parameters in (
            ("qq_window", "在 QQ 窗口里做投票、接龙这些没有现成工具的事。", {}),
            ("qq_add", "先问过他，再去 QQ 窗口加一个好友或进一个群。", APPROVED),
        ):
            hands.register(Tool(name, description, {"text": "要写的原话"} | parameters,
                                self.add if name == "qq_add" else self.run,
                                slow=True, sends=True, lane="qq_window", look=self.look))

    async def act(self, operation, args):
        async def move():
            try:
                response = await self.http.post("/", json={"operation": operation, "args": args})
                response.raise_for_status()
            except httpx.HTTPError as error:
                raise Unavailable("QQ 窗口没回音，刚才那一下说不准成没成。") from error
            file = self.chat.media.pictures.add(response.content)
            return {"state": "done", "text": "QQ 窗口。", "images": [file]}
        try:
            if operation == "write":
                return await self.chat.public("", args["text"], move)
            return await move()
        except Refused as error:
            return {"state": "question", "text": str(error)}

    async def run(self, call, args, looking=False, adding=False):
        if self.qq.frozen:
            return Outcome("QQ 号被冻结了，得等他去解封。", "question")
        opening = OPENING + ("\n他已经点头，这次只加这一个好友或进这一个群。" if adding else "\n这次不能加好友或进群。")
        return await self.mouse.follow(call, await self.act("screenshot", {}), self.act, looking, opening)

    async def add(self, call, args):
        return await self.run(call, args, adding=True)

    async def look(self, call, args):
        return await self.run(call, args, looking=True)

    async def close(self):
        await self.http.aclose()
