"""键盘上的键：她写的名字（Enter、ArrowUp、w、Ctrl+A）换成 CDP 要的样子。"""

from mcp.server.mcpserver.exceptions import ToolError

_MODIFIERS = {"alt": 1, "ctrl": 2, "control": 2, "meta": 4, "shift": 8}
# 名字 → （code，键码，打出来的字）
_NAMED = {"Enter": ("Enter", 13, "\r"), "Escape": ("Escape", 27, ""), "Backspace": ("Backspace", 8, ""),
          "Tab": ("Tab", 9, ""), "Space": ("Space", 32, " "), "Delete": ("Delete", 46, ""), "Insert": ("Insert", 45, ""),
          "Home": ("Home", 36, ""), "End": ("End", 35, ""), "PageUp": ("PageUp", 33, ""), "PageDown": ("PageDown", 34, ""),
          "ArrowLeft": ("ArrowLeft", 37, ""), "ArrowUp": ("ArrowUp", 38, ""), "ArrowRight": ("ArrowRight", 39, ""),
          "ArrowDown": ("ArrowDown", 40, ""), "Shift": ("ShiftLeft", 16, ""), "Control": ("ControlLeft", 17, ""),
          "Alt": ("AltLeft", 18, "")} | {f"F{i}": (f"F{i}", 111 + i, "") for i in range(1, 13)}
_ALIASES = {"esc": "Escape", "return": "Enter", "del": "Delete", "ctrl": "Control", "left": "ArrowLeft", "up": "ArrowUp",
            "right": "ArrowRight", "down": "ArrowDown", "回车": "Enter", "空格": "Space", "退格": "Backspace",
            "左": "ArrowLeft", "上": "ArrowUp", "右": "ArrowRight", "下": "ArrowDown"}
_BY_LOWER = {name.lower(): name for name in _NAMED} | _ALIASES
# 标点键：不按 shift 的字、按着 shift 的字、code、键码（美式键盘）
_MARKS = [("-", "_", "Minus", 189), ("=", "+", "Equal", 187), ("[", "{", "BracketLeft", 219), ("]", "}", "BracketRight", 221),
          ("\\", "|", "Backslash", 220), (";", ":", "Semicolon", 186), ("'", '"', "Quote", 222), (",", "<", "Comma", 188),
          (".", ">", "Period", 190), ("/", "?", "Slash", 191), ("`", "~", "Backquote", 192)]
_CHARS = {c: (c, c.upper(), f"Key{c.upper()}", ord(c.upper())) for c in "abcdefghijklmnopqrstuvwxyz"}
_CHARS |= {c: (c, s, f"Digit{c}", ord(c)) for c, s in zip("1234567890", "!@#$%^&*()")}
_CHARS |= {m[0]: m for m in _MARKS}
_SHIFTED = {m[1]: m for m in _CHARS.values()}


def key(said: str) -> dict:
    """一个键（可以带 Ctrl+ 这类）按下时发给浏览器的样子；打得出字的带 text。不认得的照实报。"""
    if said.endswith("+"):  # 加号键自己：+、Ctrl++
        held, last = said[:-1].split("+")[:-1], "+"
    else:
        *held, last = said.split("+")
    mods = 0
    for name in held:
        if name.strip().lower() not in _MODIFIERS:
            raise ToolError(f"不认得「{said}」这个键，一个都没敲。")
        mods |= _MODIFIERS[name.strip().lower()]
    named = _BY_LOWER.get(last.strip().lower())
    if named:
        code, number, text = _NAMED[named]
        out = {"key": " " if named == "Space" else named, "code": code, "windowsVirtualKeyCode": number}
    elif last in _CHARS or last in _SHIFTED:
        if last in _SHIFTED and not mods & (1 | 2 | 4):
            mods |= 8
        plain, shifted, code, number = _CHARS.get(last) or _SHIFTED[last]
        text = shifted if mods & 8 else plain
        out = {"key": text, "code": code, "windowsVirtualKeyCode": number}
    else:
        raise ToolError(f"不认得「{said}」这个键，一个都没敲。")
    if text and not mods & (1 | 2 | 4):  # 按着 Ctrl、Alt 的打不出字，是快捷键
        out["text"] = text
    return out | ({"modifiers": mods} if mods else {})
