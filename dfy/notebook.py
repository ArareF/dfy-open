"""笔记本（第一步之前的那一层记忆，设计文档第 9 节）：note 事件的折叠。

新身体不再写笔记本（记忆分成了长期记忆、学到的、日记、约定），这个模块只服务两件事：
旧档案照样折叠出来（回放旧记录），以及一次性迁移（dfy/layers.py）把页搬进新几层。

一页 = 标题 + 正文 + 来源（他 / 网上 / 我 / 迁移）。来源是网上的页不能随身、不能拿来改人格（防注入）——
这是第一步之前身体守的规矩，迁移时照旧按它分：随身页和来源"他""我"的进长期记忆，网上的进学到的。
"""

from dataclasses import dataclass, replace
from datetime import datetime

from . import events as ev

MINE = "我"  # 它自己写的


@dataclass(frozen=True)
class Page:
    title: str
    text: str
    source: str  # 他 / 网上 / 我 / 迁移
    pinned: bool  # 随身：全文进系统提示
    edits: int  # 写下之后又改过几次（随身与否的切换也算）
    at: datetime  # 最后改的时间
    seq: int  # 最后改的那条 note 事件（工具结果里的 #编号，revise_self 引用它）


def apply_note(pages: tuple[Page, ...], e: ev.Event) -> tuple[Page, ...]:
    """note 事件折进笔记本。页的顺序是第一次写下的顺序，改写不挪位置。"""
    p = e.payload
    old = find(pages, p["title"])
    match p["op"]:
        case "write" if old is None:
            return pages + (Page(p["title"], p["text"], p["source"], bool(p.get("pinned")), 0, e.ts, e.seq),)
        case "write":
            new = replace(old, text=p["text"], source=p["source"], pinned=bool(p.get("pinned")),
                          edits=old.edits + 1, at=e.ts, seq=e.seq)
        case "pin" | "unpin" if old is not None:
            new = replace(old, pinned=p["op"] == "pin", edits=old.edits + 1, at=e.ts, seq=e.seq)
        case "delete" if old is not None:
            return tuple(x for x in pages if x is not old)
        case _:
            return pages
    return tuple(new if x is old else x for x in pages)


def find(pages: tuple[Page, ...], title: str) -> Page | None:
    return next((x for x in pages if x.title == title), None)


def pinned_chars(pages: tuple[Page, ...], skip: str | None = None) -> int:
    """随身的正文一共多少字；skip：不算这一页（迁移时算还能随身带多少）。"""
    return sum(len(x.text) for x in pages if x.pinned and x.title != skip)
