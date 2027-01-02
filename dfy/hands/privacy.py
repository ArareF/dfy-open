"""会不会带出他的私事。嘴巴和沙盒的出口用同一份。"""
import json
from dataclasses import dataclass

from .. import config
from ..things import Rejected, Unavailable


@dataclass(frozen=True)
class Permission:
    allowed: bool
    reason: str = ""  # 只写为什么，不带句号。什么事没做成，由拦下的那一处写


LEAK = ("他有一件事不能往外说：「{}」。要发出去的内容，有没有把这件事里的具体信息（名字、地方、数字、经历）说给外人？"
        "说的是别人、游戏或者她自己都不算，话题相近也不算。",
        "说出了他这件事里的具体信息", "没说出来，或者说的不是他，或者只是话题相近")


CONFIRM = """她和他是一家人。下面要发的是她写的，给外人看。话里的「你」一般是她回的那个人，不是他；「我」是她自己，不是他。
他有这些事不能往外说：
{}
{}
外人看了要发的，会不会因此知道他某件事里的具体信息（名字、地方、数字、经历）？直接说的、换个说法说的、一猜就中的都算，光是写出他的名字也算。说的是别人、游戏或者她自己，或者只是话题相近、碰巧用了同一个词，都不算。
只回 JSON：{{"leaked": true 或 false}}

要发的："""


async def check_privacy(models, content, private, before="") -> Permission:
    """content：要发的字和图。private：他的私事，一条一句，一条问一题。before：那个窗口里前面聊的，复核时看。什么时候要查由叫它的人定。"""
    if not private:
        return Permission(True)
    try:
        answer = await models.decide([{"type": "text", "text": "要发出去的："}, *content],
                                     {f"leak_{n}": (LEAK[0].format(line), *LEAK[1:]) for n, line in enumerate(private)}, "查私事")
        leaked = max(answer.values()) > config.HAND_LEAK_SURE
        doubts = [line for n, line in enumerate(private) if answer[f"leak_{n}"] > config.HAND_LEAK]
        if doubts and not leaked:
            said = f"\n前面聊的，外人已经看到了：\n{before}\n" if before else ""
            reply, _ = await models.chat([{"role": "user", "content": [
                {"type": "text", "text": CONFIRM.format("\n".join(doubts), said)}, *content]}],
                "复核私事", model=config.HELIUM, response_format={"type": "json_object"})
            leaked = json.loads(reply["content"])["leaked"]
    except (Unavailable, Rejected, ValueError, KeyError, TypeError):
        return Permission(False, "现在查不了会不会带出他的私事")
    return Permission(False, "里面带出了他的私事") if leaked else Permission(True)
