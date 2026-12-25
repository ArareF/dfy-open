"""more：接着看刚才没看完的那个结果（dfy/kernel/results.py）。醒着、歇着、夜里都能用。

没给她的那段记在 tool_result 事件的 rest 里。more 取这一段会话里最近一条还有没看完的结果，接着给一屏；
它自己的结果记 more_of（接的是哪一条），那一条就算接过了。文件、档案、群、日志、网页都靠它翻。
"""

from .. import events as ev
from . import ANY, NO_PARAMS, Tool

HEAD = "（接着刚才没看完的）\n"  # 身体加在这一屏前面，不占这一屏的字数


def unfinished(hands) -> ev.Event | None:
    """这一段会话里最近一条还没接着看过的、有剩下的结果。"""
    session = hands.state.session
    results = list(hands.rec.log.of_kinds(ev.TOOL_RESULT, since=session.seq if session is not None else 0))
    taken = {e.payload["more_of"] for e in results if e.payload.get("more_of")}
    return next((e for e in reversed(results) if e.payload.get("rest") and e.seq not in taken), None)


def _more(hands, args: dict) -> str:
    e = unfinished(hands)
    if e is None:
        return "more 没做：这一段里没有没看完的结果。"
    hands.more_of = e.seq  # 身体记这次结果时带上：那一条接过了
    return e.payload["rest"]


MORE = Tool("more", "我能接着看刚才没看完的那个结果：文件、档案、群里的话、日志、网页，一屏看不完的，结尾会写还有多少字，"
                    "调这个就接着往下给一屏。", NO_PARAMS, "", ANY, _more)

TOOLS = (MORE,)
