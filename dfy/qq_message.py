"""OneBot 11 消息段与卡片的编解码。群名、表情目录和媒体由 QQIM 提供。"""

import html
import json
import logging
import re
from dataclasses import dataclass, field

from . import config
from .groups import at_pattern

log = logging.getLogger(__name__)

OTHER = {"video": "（发了一段视频，看不了）"}
FORWARDED = "（转发了一组聊天记录）"  # 正文里只说这一句，里面的话展开进上下文（_unfold）

_XML_TAGS = {k: re.compile(rf"<{k}\b[^>]*>(.*?)</{k}>", re.DOTALL) for k in ("title", "summary")}
_XML_ATTRS = {k: re.compile(rf'\b{k}="([^"]*)"') for k in ("brief", "url")}


def card_text(kind: str, data: dict) -> str:
    """一张卡片（json / xml 段）读成一句：标题、简介、链接。不按卡片种类一样样认字段：
    JSON 逐层往下找第一个标题、简介、带 url 的 http 链接；xml 用正则取再还原转义（内容不可信，不交给 XML 解析器）。
    段里的样子照 OneBot 11（data.data 是一串文本）。"""
    title, summary, url = (_json_card if kind == "json" else _xml_card)(data.get("data"))
    if not (title or summary or url):
        return "（发了一张卡片，读不出内容）"
    said = (f"「{title}」" if title else "") + summary[:config.QQ_REFERENCE_CHARS]
    return f"（发了一张卡片：{' '.join(x for x in (said, url) if x)}）"


def _json_card(raw) -> tuple[str, str, str]:
    try:
        layer = [json.loads(raw) if isinstance(raw, str) else raw]
    except ValueError:
        return "", "", ""
    found: dict[str, str] = {}
    while layer:  # 一层一层往下：同一层里先出现的算
        deeper = []
        for node in layer:
            pairs = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
            for k, v in pairs:
                if isinstance(v, (dict, list)):
                    deeper.append(v)
                elif isinstance(k, str) and isinstance(v, str) and v.strip():
                    key = k.lower()
                    slot = ("title" if key == "title" else "summary" if key in ("desc", "summary")
                            else "url" if "url" in key and v.startswith(("http://", "https://")) else None)
                    if slot:
                        found.setdefault(slot, v.strip())
        layer = deeper
    return found.get("title", ""), found.get("summary", ""), found.get("url", "")


def _xml_card(raw) -> tuple[str, str, str]:
    text = raw if isinstance(raw, str) else ""

    def first(pattern) -> str:
        m = pattern.search(text)
        return html.unescape(m.group(1)).strip() if m else ""

    return (first(_XML_TAGS["title"]) or first(_XML_ATTRS["brief"]), first(_XML_TAGS["summary"]),
            first(_XML_ATTRS["url"]))


def segments(text: str, at: dict[str, str] | None = None) -> list[dict]:
    """她要发的一段话切成 QQ 的段：at（名字 → QQ 号）里的 @名字 发成 @ 段（认法同认人，dfy/groups.py 的 at_pattern：
    整段对上才算），后面她写的空格照留（SnowLuma 不补：线上 get_msg 取回的是 @ 段紧跟着字）；别的照字发。"""
    pattern = at_pattern(at or {})
    out, pos = [], 0
    for m in re.finditer(pattern, text) if pattern else ():
        if m.start() > pos:
            out.append({"type": "text", "data": {"text": text[pos:m.start()]}})
        out.append({"type": "at", "data": {"qq": at[m.group("at")]}})
        pos = m.end()
    if pos < len(text) or not out:
        out.append({"type": "text", "data": {"text": text[pos:]}})
    return out


def forward_node(node: dict) -> tuple[str, list]:
    """转发里的一条：（谁说的，段）。认 OneBot 11 的 node 段（data 里 nickname、content），也认 NapCat 那样带 sender、
    message 的一条。"""
    data = (node.get("data") or {}) if node.get("type") == "node" else node
    sender = data.get("sender") or {}
    return (sender.get("card") or sender.get("nickname") or data.get("nickname") or "有人",
            data.get("message") or data.get("content") or [])


@dataclass
class Parts:
    """一条消息的段分拣好：能直接写成字的按原顺序在 text 里，图、短视频、语音、引用、文件、@ 了谁、打不开的另放，
    私信和群各自处理（私信下载图与短视频、听写语音；群里图和短视频也存好、语音由 QQ 转成文字）。"""
    text: list[str] = field(default_factory=list)
    images: list[dict] = field(default_factory=list)
    videos: list[dict] = field(default_factory=list)
    records: list[dict] = field(default_factory=list)
    replies: list = field(default_factory=list)
    files: list[dict] = field(default_factory=list)  # 文件段的 data：file 是文件名，私信的经 get_private_file_url 取
    ats: list[str] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)
    forwards: list = field(default_factory=list)  # 转发的聊天记录的编号（get_forward_msg 拿它取）


def parse(segments: list[dict], named: dict[str, str] | None = None, faces: dict[str, str] | None = None) -> Parts:
    """named：@ 到的 QQ 号叫什么（群里由 QQIM._at_names 取；@ 段不带名字）。faces：小黄脸编号对应的名字。"""
    got = Parts()
    for segment in segments:
        try:
            _segment(got, segment, named, faces)
        except (KeyError, TypeError, AttributeError):  # 形状和文档对不上的一段：只丢这一段，别的照收
            log.warning("QQ 消息里有一段读不出来：%r", segment)
            got.extras.append("（有一段内容读不出来）")
    return got


def _raw_face_name(data: dict) -> str:
    """某些 OneBot 11 端（如 LLBot / NapCat）在 face 段里自带名字：优先认它，省得依赖额外接口。"""
    raw = data.get("raw")
    if isinstance(raw, dict) and raw.get("faceText"):
        return str(raw["faceText"]).strip().lstrip("/")
    for key in ("name", "text"):
        if data.get(key):
            return str(data[key]).strip().lstrip("/")
    return ""


def _segment(got: Parts, segment: dict, named: dict[str, str] | None, faces: dict[str, str] | None) -> None:
    kind, data = segment["type"], segment["data"]
    if not isinstance(data, dict):
        raise TypeError("QQ 消息段的数据不是对象")
    if kind == "text":
        got.text.append(data["text"])
    elif kind == "face":
        name = _raw_face_name(data) or (faces or {}).get(str(data.get("id")), "")
        got.text.append(f"[{name or 'QQ表情'}]")
    elif kind == "mface":
        got.text.append(data["summary"])
    elif kind == "at":
        qq = str(data["qq"])
        got.text.append("@" + str(data.get("name") or (named or {}).get(qq) or qq))
        got.ats.append(qq)
    elif kind == "image":
        got.images.append(data)
    elif kind == "video":
        got.videos.append(data)
    elif kind == "record":
        if not isinstance(data["file"], str):
            raise TypeError("QQ 语音没有文件名")
        got.records.append(data)
    elif kind == "reply":
        got.replies.append(data["id"])
    elif kind == "file":
        if not isinstance(data["file"], str):
            raise TypeError("QQ 文件没有文件名")
        got.files.append(data)
    elif kind in ("json", "xml"):
        got.extras.append(card_text(kind, data))
    elif kind == "forward":
        got.forwards.append(data["id"])  # OneBot 11 的 id（SnowLuma 里是 resId）
        got.text.append(FORWARDED)
    else:
        got.extras.append(OTHER.get(kind, f"（发了一个 QQ 上的「{kind}」，打不开）"))
