"""QQ 和 Discord 共用的消息正文、分段和跨线程调用。无需导入任一平台的客户端。"""

import asyncio
import threading
from collections.abc import Coroutine

from . import config, his_files
from .ear import duration
from .outbox import SendError


def incoming_text(content: str, images: int = 0, files: tuple[tuple[str, str], ...] = (), stickers: tuple[str, ...] = (),
                  unseen: tuple[str, ...] = (), voices: tuple[str, ...] = ()) -> str | None:
    """把一条私信翻成进未读的文字。图读消息时才看，这里只说发了几张；看不了的东西照实说一句，不假装看到了。
    voices 是语音听写成的几句（voice_text），跟在文字后面。files 是（文件名，没收下的原因），收下了原因是空的。"""
    parts = [content.strip()] if content.strip() else []
    parts += list(voices)
    if images:
        parts.append(f"（发了{images}张图片）")
    parts += [f"（还有一张图片{why}）" for why in unseen]
    parts += [his_files.line(name, why) for name, why in files]
    parts += [f"（发了个贴纸「{name}」）" for name in stickers]
    return "\n".join(parts) or None


def voice_text(heard: dict) -> str:
    """一条语音听写成的那句。机器听写可能听错，照实写成"听写出来是"；耳朵听的（dfy/ear.py）再接上听起来怎样。"""
    if heard["cut"]:
        head = f"（发了一条很长的语音，只听写了前{duration(heard['seconds'])}"
    else:
        head = f"（发了一条{duration(heard['seconds'])}的语音"
    said = f"{head}，听写出来是：「{heard['text']}」" if heard["text"] else f"{head}，没听出说了什么"
    return f"{said}；听起来：{heard['sound']}）" if heard.get("sound") else f"{said}）"


def unheard(why: str) -> str:
    """一条语音没听成时写进正文的那句（why：没下载下来、太大了没听、没听成：原因）。QQ 同用。"""
    return f"（发了一条语音，{why}）"


def heard_entry(heard: dict) -> dict:
    """一条语音听成了，记进 message_in 的 voices 那一项多出的几样：多长、谁听的、花了多少、耳朵没听成的原因。"""
    return {"seconds": round(heard["seconds"], 1), "heard_by": heard["by"]} | {
        k: heard[k] for k in ("cost", "ear_error") if heard.get(k)}


def chunks(text: str, limit: int = config.DISCORD_MESSAGE_LIMIT) -> list[str]:
    """按平台单条消息上限切开发。QQ 调用时传入自己的上限。"""
    return [text[i:i + limit] for i in range(0, len(text), limit)] or [text]


def run_sync(platform: str, loop: asyncio.AbstractEventLoop | None, ready: threading.Event,
             coro: Coroutine, what: str, timed_out: str, timeout: float):
    """从身体的线程交给聊天连接的事件循环，统一按发件箱的 SendError 契约报告失败。"""
    if loop is None or not ready.is_set():
        coro.close()
        raise SendError(f"{platform} 没连上")
    try:
        future = asyncio.run_coroutine_threadsafe(coro, loop)
    except RuntimeError as e:  # 循环刚关掉，_ready 还没来得及清
        coro.close()
        raise SendError(f"{platform} 没连上") from e
    try:
        return future.result(timeout)
    except TimeoutError as e:
        future.cancel()
        raise SendError(timed_out) from e
    except (Exception, asyncio.CancelledError) as e:
        raise SendError(f"{platform} {what}失败：{e or type(e).__name__}") from e
