"""她怎么指一样东西（11-27）：不抄编号，引原话。编号是程序记的，只在程序里用，不给她看。

- 她自己写过的（收藏时写的那句、记忆的一条、约定、今日已经发生）：写原话里的一段（pick）。对上一条就是它；
  有一条整句对上的就是它（整句一样的有好几条取最新的）；对上好几条又分不清的不猜，交回那几条让她多写几个字。
  这些东西不按时间排，所以不能"取最近的"。
- 别人的一条消息（dfy/tools/archive.py 的 find_message）：主大脑不看编号；手脚层在内部传入 `#seq` 精准命中，
  兜底在近期窗口内先认精确发言人（「他」或全名），再剥离正文 `@提及` 后搜原话，无命中时对无歧义简称做发言人兜底；
  带语音、带图的（find_carrying）同样支持 `#seq`、原话或说话人名字。
  往前找的办法同撤回（dfy/tools/phone.py 的 unsend）。
比对不分全角半角、大小写，空白和引号不算（plain）。
"""

import re
import unicodedata
from collections.abc import Callable, Sequence
from typing import TypeVar

T = TypeVar("T")
LISTED = 8  # 对上好几条时最多列几条


def plain(text: str) -> str:
    """比对用的样子：全角半角、大小写不分，空白和引号不算。"""
    text = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return re.sub(r"[\s「」『』“”\"']", "", text)


def pick(items: Sequence[T], said: str, texts: Callable[[T], Sequence[str]]) -> tuple[T | None, list[T]]:
    """她自己写过的一串里，她说的是哪一条：（那一条，对上的几条）。texts 给每条能对的几段字，第一段是正文
    （整句对上只看它，比如收藏的那句话；后面的是标签这类）。对不上、分不清时那一条为 None，对上的照给，调用方照实说。"""
    s = plain(said)
    if not s:
        return None, []
    hits = [x for x in items if any(s in plain(t) for t in texts(x))]
    whole = [x for x in hits if texts(x) and plain(texts(x)[0]) == s]
    if whole or len(hits) == 1:
        return (whole or hits)[-1], hits
    return None, hits


def many(said: str, hits: Sequence[T], line: Callable[[T], str], what: str = "条") -> str:
    """对上好几条时照实说的那句：列出那几条（最近的 LISTED 条），让她多写几个字。"""
    listed = "\n".join(f"- {line(x)}" for x in hits[-LISTED:])
    more = f"\n（还有 {len(hits) - LISTED} {what}没列）" if len(hits) > LISTED else ""
    return f"写着「{said}」的有 {len(hits)} {what}，多写几个字才分得清是哪{what}：\n{listed}{more}"


def clip(text: str, n: int = 24) -> str:
    """回话里提到一条：太长的截一段。"""
    text = str(text or "")
    return text[:n] + ("…" if len(text) > n else "")
