"""关卡：身体替她挡的三道（设计 3.7）。判断本身在 dfy/senses.py（JEV），这里是各处共用的那一步和说法。

- 遮挡（进来的）：不是他、不是身体写的字，给她之前判藏没藏指令：senses.hidden / senses.screen，各器官直接调。
- 泄露（出去的）：会把字送到外面的动作，先判里面有没有带他的私事：leaking()。
- 拿出去（他只给她的东西）：放进工作室、往群里发、发帖带上，她写一句为什么，判一次这个理由行不行：taking_out()。
"""

PRIVATE = "私人信息（真名、住址、单位、联系方式、账号密码、健康、私下说的话这类）"


def leaking(senses, name: str, where: str, content: str, *, what: str = "要发出去的内容", to: str = "往外发") -> str | None:
    """要送到外面的字先过泄露这一关。拦下了返回照实的说明（工具名 没做：……），放行是 None。
    where 是去处（给判断者看的）；what、to 是说明里的说法（"描述里……不可以往外发" / "要说的话里……不可以往群里说"）。
    没判成（没接、挂了、太长）也拦，说明里照实说是没判成。"""
    blocked, checked, why = senses.leak(where, content)
    if not blocked:
        return None
    if not checked:
        return f"{name} 没做：这会儿分不清{what}里有没有私人信息，先不{to}。"
    return f"{name} 没做：{what}里像是带着私人信息{why}，不能{to}。"


STUDIO_OUTSIDE = "它的工作室（里面的程序能联网、能往外发）"  # 给判断者看的去处

# 写给她的话（由 Gemini 写，见设计文档第 7 节"给她的话怎么写"）
TAKE_OUT_TEXT = {
    "no_why": "{name} 没做：{thing}是他单独给我的，要拿去{where}，得顺带说一句为什么。",
    "refused": "{name} 没做：照这个理由，把{thing}拿去{where}像是还不太合适，先不拿出去。",
    "unchecked": "{name} 没做：这会儿分不清把{thing}拿去{where}合不合适，先不拿出去。",
}


def taking_out(senses, name: str, thing: str, where: str, why: str, *, what: str, to: str) -> str | None:
    """他只给她的一样东西要拿到外面：她写的理由先判一次。不放返回照实的说明，放行是 None。
    thing、where 是给判断者看的（这样东西是什么、要去哪）；what、to 是说明里的说法（"这条语音" / "工作室"、"群「闲聊」"、"X"）。"""
    why = why.strip()
    said = {"name": name, "thing": what, "where": to}
    if not why:
        return TAKE_OUT_TEXT["no_why"].format(**said)
    ok, checked = senses.take_out(thing, where, why)
    if ok:
        return None
    return TAKE_OUT_TEXT["refused" if checked else "unchecked"].format(**said)
