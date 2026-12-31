"""会不会带出他的私事。嘴巴和沙盒的出口用同一份。"""
from dataclasses import dataclass

from .. import config
from ..things import Rejected, Unavailable


@dataclass(frozen=True)
class Permission:
    allowed: bool
    reason: str = ""


async def check_privacy(models, content, private) -> Permission:
    """content：要发的字和图。private：他的私事，一条一句。什么时候要查由叫它的人定。"""
    try:
        answer = await models.decide(
            [{"type": "text", "text": "他的私事：\n" + "\n".join(private) + "\n\n要发出去的："}, *content],
            {"leak": ("要发出去的内容里，有没有说出他的私事，或者让人猜得出来？",
                      "带出来了", "没带出来，或者只是平常的话")}, "查私事")
    except (Unavailable, Rejected):
        return Permission(False, "现在查不了会不会带出他的私事，先没说。")
    if answer["leak"] > config.HAND_LEAK:
        return Permission(False, "里面带出了他的私事，没说出去。")
    return Permission(True)
