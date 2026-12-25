"""工具的结果一次给她一屏，看不完能接着看。

以前所有结果只留开头 TOOL_RESULT_CHARS 个字，后面写一句"太长，后面没细看"就没了：线上十天 254 次，
文件清单一次也没看全过，翻档案的结果 17 次里 16 次被截，跑程序的报错在末尾、最先被切掉。
现在没给她的那段记在 tool_result 事件的 rest 里（不进会话），她用 more 接着看。
"""


def window(text: str, limit: int, tail: bool = False) -> tuple[str, str]:
    """（这一屏给她的，还没给的）。看得完就原样、后一项为空。
    tail：结尾比中间要紧的（跑程序的输出：退出状态、报错在最后），留开头和结尾，省掉中间，more 从省掉的地方接着看。"""
    if len(text) <= limit:
        return text, ""
    if not tail:
        rest = text[limit:]
        return f"{text[:limit]}\n…（后面还有 {len(rest)} 字，用 more 接着看）", rest
    head = limit * 3 // 8
    last = limit - head
    rest = text[head:-last]
    return f"{text[:head]}\n…（中间省了 {len(rest)} 字，用 more 从省掉的地方接着看）…\n{text[-last:]}", rest
