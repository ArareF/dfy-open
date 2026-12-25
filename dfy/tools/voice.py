"""他私信发来的语音、文件、图递进工作室：his_to_studio。

语音到的时候身体已经听写成字写进那条消息（dfy/hear.py，接了耳朵还写听起来怎样）；别的文件到的时候原样存下（dfy/his_files.py），
身体不打开。它想自己看看，就把原文件原样放进工作室的 config.STUDIO_VOICES/ 下，用自己的程序打开，语音也能用 listen 请耳朵再听一遍。
经工作室的 put_file（part_of，不直接给它）。只递读过的私信里存好的：写「他」是他最近那条带语音或文件的，写那条里的一段字也行
（archive.find_carrying）。语音按那条的时间起名，文件在时间后面接原来的文件名。工作室在外面（里面的程序能联网）：
他私信发的是只给她的，放进去要写一句为什么，判一次这个理由（dfy/kernel/gates.py 的 taking_out）；放进去以后就算在外面了。
图写成「看过的图:…」，和「收藏·放进工作室」走同一段（dfy/tools/collection.py 的 _to_studio）。
只在接了工作室时进工具表。
"""

import base64
from pathlib import Path

from .. import config, hear, his_files
from ..kernel.gates import STUDIO_OUTSIDE, taking_out
from . import AWAKE, Tool, refs
from .archive import find_carrying

NAME = "his_to_studio"


def _to_studio(hands, args: dict) -> str:
    if refs.parse(args["which"]).kind == refs.SEEN:
        from .collection import _to_studio as picture_to_studio  # collection 要引这里的工具，只能在用到时引
        return picture_to_studio(hands, args)
    message, missing = find_carrying(hands, args["which"], carrying=("voices", "files"))
    if message is None:
        return f"{NAME} 没做：{missing}"
    voices, files = tuple(message.payload.get("voices", ())), tuple(message.payload.get("files", ()))
    things = [("voice", v) for v in voices] + [("file", f) for f in files]
    n = args.get("n")
    if n is None:
        n = 1
    if n < 1 or n > len(things):
        return f"{NAME} 没做：这条消息里只有 {_count(voices, files)}。"
    kind, thing = things[n - 1]
    if hands.outside is None:
        return f"{NAME} 没做成：工作室连不上。"
    if kind == "voice":
        about, what = "他私信发来的一条语音", "这条语音"
    else:
        about, what = f"他私信发来的一个文件「{thing.get('name', '')}」", "这个文件"
    refused = taking_out(hands.senses, NAME, about, STUDIO_OUTSIDE, str(args.get("why") or ""), what=what, to="工作室")
    if refused:
        return refused
    try:
        path = (hear.path_of if kind == "voice" else his_files.path_of)(thing, hands.images_dir)
        data = path.read_bytes()
    except OSError as e:
        return f"{NAME} 没做成：{'语音' if kind == 'voice' else '文件'}读不到（{e}）。"
    when = f"{message.ts.astimezone(config.LIFE_TZ):%m%d-%H%M%S}"
    if kind == "voice":
        target = f"{config.STUDIO_VOICES}/{when}{f'-{n}' if len(voices) > 1 else ''}{path.suffix}"
    else:
        target = f"{config.STUDIO_VOICES}/{when}-{Path(thing.get('name') or path.name).name}"
    _, err = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_PUT,
                              {"path": target, "data": base64.b64encode(data).decode("ascii")})
    if err:
        return f"{NAME} 没做成：工作室那边没放上（{err}）。"
    return f"放进工作室了：{target}（{len(data)} 字节）。"


def _count(voices: tuple, files: tuple) -> str:
    parts = ([f"{len(voices)} 条语音"] if voices else []) + ([f"{len(files)} 个文件"] if files else [])
    return "、".join(parts)


HIS_TO_STUDIO = Tool(
    NAME,
    "我能把他私信发来、我已经看过的语音、文件或图原样放进工作室，用自己的程序打开、听听、看看。"
    "语音他说了什么，那条消息里已经听写好了。放进工作室要写一句为什么。",
    {"type": "object", "properties": {
        "which": {"type": "string", "description": "哪一条：语音、文件写「他」是他最近的那条，或者写那条里的一段字；图写「看过的图:」加图里看到的词或那条里的话"},
        "n": {"type": "integer", "description": "一条消息里有好几样时，第几样（语音在前、文件在后），从 1 开始；只有一样不用填"},
        "why": {"type": "string", "description": "为什么要把它放进工作室，一句话"},
    }, "required": ["which", "why"]}, "在工作室", AWAKE, _to_studio, work=True)
