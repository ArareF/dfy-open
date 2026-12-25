"""revise：改我带着的一份记忆：长期记忆、学到的、人格、说话方式、认识的人都用它，
语法一样（add / edit / drop），什么时候能改、要不要依据在这一处说。

她用记（note，what 写哪份）调到它。哪份怎么改，实现在原来的地方（dfy/tools/layers.py、self.py、groups.py）：
- 长期记忆、自传、我和他：只在大睡那次整理时真的改（night）。平时调了不拒，记成留到那时的（later），那时落定。
- 学到的、认识的人：整理时真的改（state.settling），平时调了同样记成留到大睡那次整理的。
- 说话方式：随时能改，下一段起生效（系统提示开会话时拼好）。
"""

from .. import memdoc
from . import ANY, Tool
from . import groups as grouptools
from . import layers as layertools
from . import self as selftools

MEMORY, LEARNED, SPEECH, PERSON = "长期记忆", "学到的", "说话方式", "认识的人"
DOCS = (MEMORY, LEARNED, *selftools.PARTS, SPEECH, PERSON)
_NIGHT_ONLY = (MEMORY, *selftools.PARTS)


def _doc(args: dict) -> str:
    return str(args.get("doc") or "").strip()


def _revise(hands, args: dict) -> str:
    doc = _doc(args)
    if doc == MEMORY:
        return layertools._revise_memory(hands, args)
    if doc == LEARNED:
        return layertools._revise_learned(hands, args)
    if doc in selftools.PARTS:
        return selftools._revise(hands, args | {"part": doc})
    if doc == SPEECH:
        return selftools._revise_speech(hands, args)
    if doc == PERSON:
        if not str(args.get("who") or "").strip():
            return "revise 没做：给谁记一页要写 who（这个人在群里的名字）。"
        return grouptools.revise_person(hands, args)
    return f"revise 没做：doc 要是{'、'.join(DOCS)}之一，收到的是 {args.get('doc')!r}"


def _later(hands, args: dict) -> str:
    """平时想改只在大睡那次整理时改的那几份：记成留到那时的。"""
    doc = _doc(args)
    if doc == MEMORY:
        return layertools._memory_later(hands, args)
    return selftools._self_later(hands, args | {"part": doc})


REVISE = Tool(
    "revise",
    "一条条增删修改我带着的记忆：长期记忆、学到的、自传、我和他、说话方式、认识的人（给群里某人记一页，另填 who）。" + memdoc.HOW +
    "长期记忆只留我们之间真正要紧的事，生活见闻、梗和喜好放进学到的（写代码踩的坑、工具排错备忘存回工作室文件里，干活时去翻）。"
    "生效时机：说话方式随时能改，下一段起照新的来；学到的和认识的人在整理时改；长期记忆、自传、我和他只在大睡整理时落定，"
    "平时想到可以先随手记下，留到大睡整理时再定。"
    "改或删哪条，引那条里的一段原话就行（不用抄末尾的日期标注）。改说话方式和人格不再强制交原话证据；"
    "自传和我和他里，删旧条和改顺现有措辞大睡时当场落定，首次新加的自我认定先沉淀到下次大睡（之前记过的念头直接落定）。"
    "认识的人只是我的印象，不是事实，他不在这层里。"
    "记「学到的」时想顺手标轻重，可以填 care（轻/常/重，不填就是常）；隔阵子没碰到的会自动沉到后面不占地方，碰到相关的事会自己浮出来。",
    {"type": "object", "properties": {
        "doc": {"type": "string", "enum": list(DOCS), "description": "改哪份"},
        "who": {"type": "string", "description": "记认识的人时：这个人在群里的名字（或用户 ID）"},
        **memdoc.SCHEMA,
        "sources": selftools._SOURCES,
    }, "required": ["doc"]},
    "整理", ANY, _revise, night_if=lambda args: _doc(args) in _NIGHT_ONLY, defer=_later)

TOOLS = (REVISE,)
