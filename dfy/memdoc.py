"""记忆分条（设计文档第 9 节）：长期记忆、学到的、说话方式、自传、"我和他"、
认识的人，每一份都是一串条目，它一条条加、改、删，删要写为什么。以前每次交全文，删掉的是重抄时漏的，不是判断过的。

- 条目 {id, section, text}：section 是所在小节的标题行原样（"## 词"、"# 我的自传"），没有标题为空。
  另有在意度 care（轻 1、常 2、重 3），写的时候定、以后能改，不随时间变。
- 编号每份文档自己数，从 1 起；改了不换号，删掉的号不再用（next 是下一个新号）。编号只在程序里用：
  她看到的正文不带编号（shown），改、删哪一条写那条里的一段原话（dfy/pointing.py 的 pick，11-27）。
- 旧的整段文本（11-03 以前的事件、冷启动、迁移写的）按固定规则切：以 # 开头的行是小节标题，其余非空行一行一条。
- 出成正文：小节按顺序，标题行、空一行、条目；小节之间空一行。自传、"我和他"是一段段的（prose），条目间空一行；
  别的是一行行的，条目间换行。带编号的正文（numbered）只给夜里的校对员看（它拿编号指出处）。
"""

from dataclasses import dataclass
import re

from . import pointing

# 系统提示里自动附在条目末尾的日期标注，如「（11-05 记，11-24 改）」，写入时若被原样抄回则剥离，防止越叠越厚
_TRAILING_DATED = re.compile(r"(?:\s*（\d{2}-\d{2}\s*[记改](?:[，,]\s*\d{2}-\d{2}\s*[记改])*）)+$")


def strip_dated(text: str) -> str:
    """剥离条目末尾被意外抄回的系统日期标注，保留正文内容。"""
    return _TRAILING_DATED.sub("", text.strip()).strip()


CARE_LIGHT, CARE_NORMAL, CARE_HEAVY = 1, 2, 3
_CARE_MAP = {"轻": CARE_LIGHT, "常": CARE_NORMAL, "重": CARE_HEAVY,
             CARE_LIGHT: CARE_LIGHT, CARE_NORMAL: CARE_NORMAL, CARE_HEAVY: CARE_HEAVY}


@dataclass(frozen=True)
class Item:
    id: int
    section: str
    text: str
    at: str = ""  # 哪天记的（MM-DD，身体从那条事件的时间标的；11-03 以前整段写的没有）
    ed: str = ""  # 哪天最后改的；没改过为空
    care: int = CARE_NORMAL
    at_iso: str = ""  # at、ed 带年份的写法（YYYY-MM-DD），跨年算天数用
    ed_iso: str = ""


@dataclass(frozen=True)
class Doc:
    sections: tuple[str, ...] = ()  # 小节标题行，按出现的顺序；没有标题的那段是 ""
    items: tuple[Item, ...] = ()
    next: int = 1  # 下一个新编号：删掉的号不再用


def parse(text: str | None) -> Doc:
    """旧的整段文本切成条目：# 开头的行是小节标题，其余非空行一行一条。"""
    sections, items, section = [], [], ""
    seen: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            key = _norm_section(line)
            if key and key in seen:  # 同一个标题写了两回：并成一个小节
                section = seen[key]
            else:
                section = line
                if key:
                    seen[key] = section
                if section not in sections:
                    sections.append(section)
            continue
        if section not in sections:
            sections.append(section)
        items.append(Item(len(items) + 1, section, line))
    return Doc(tuple(sections), tuple(items), len(items) + 1)


def _merge_sections(raw_sections: list[str]) -> tuple[tuple[str, ...], dict[str, str]]:
    """按 _norm_section 归并历史重名小节（如带反引号与不带反引号的两节），保留首次出现的标题写法。"""
    sections: list[str] = []
    by_key: dict[str, str] = {}
    remap: dict[str, str] = {}
    for s in raw_sections:
        key = _norm_section(s)
        if not key:
            if "" not in sections:
                sections.append("")
            remap[s] = ""
        elif key in by_key:
            remap[s] = by_key[key]
        else:
            by_key[key] = s
            sections.append(s)
            remap[s] = s
    return tuple(sections), remap


def of(p: dict, key: str = "text", prev: Doc | None = None, day: str = "", iso_day: str = "") -> Doc:
    """一条事件里的这份文档：新事件带 items，旧事件只有整段文本。
    prev、day：上一版和这条事件是哪天的。每条哪天记的、哪天最后改的从这里一版版折出来（这次加的标 day，
    这次改的标改于 day，别的照上一版），事件里不另记：她看得出哪条旧了（11-13）。"""
    if "items" not in p:
        return parse(p[key])
    ops = p.get("ops") or {}
    added = {x["id"] for x in ops.get("add", ())}
    # 只有正文真改过才刷新修改日；单挪小节或单改在意度不刷修改日，避免整理沉底条目时把旧条顶回眼前
    edited = {x["id"] for x in ops.get("edit", ()) if x.get("text") != x.get("was")}
    before = {x.id: x for x in prev.items} if prev is not None else {}
    sections, remap = _merge_sections(list(p["sections"]))

    def item(x: dict) -> Item:
        old = before.get(x["id"])
        at = day if x["id"] in added else old.at if old else ""
        ed = day if x["id"] in edited else old.ed if old else ""
        at_iso = iso_day if x["id"] in added else old.at_iso if old else ""
        ed_iso = iso_day if x["id"] in edited else old.ed_iso if old else ""
        sec = remap.get(x["section"], x["section"])
        # 事件里是整份条目，没写 care 的就是「常」
        return Item(x["id"], sec, x["text"], at, ed, x.get("care", CARE_NORMAL), at_iso, ed_iso)

    return Doc(sections, tuple(item(x) for x in p["items"]), p["next"])


def payload(doc: Doc) -> dict:
    """记进事件的条目（折叠时 of 读回来）。"""
    items = [{"id": x.id, "section": x.section, "text": x.text} | ({} if x.care == CARE_NORMAL else {"care": x.care})
             for x in doc.items]
    return {"sections": list(doc.sections), "items": items, "next": doc.next}


def plain(doc: Doc | None, prose: bool = False) -> str:
    """不带编号的正文：recall、事件里的 text 用它。"""
    return _render(doc, prose, lambda x: x.text)


def shown(doc: Doc | None, prose: bool = False) -> str:
    """给她看的正文：不带编号，每条后面标哪天记的、哪天改的。"""
    return _render(doc, prose, lambda x: x.text + dated(x))


def numbered(doc: Doc | None, prose: bool = False) -> str:
    """带编号的正文：给夜里的校对员看（它拿编号指出处）。"- " 开头的写成 "- [3] ……"。"""
    return _render(doc, prose, lambda x: (f"- [{x.id}] {x.text[2:]}" if x.text.startswith("- ")
                                          else f"[{x.id}] {x.text}") + dated(x))


def dated(x: Item) -> str:
    """这条哪天记的、哪天最后改的；都不知道为空。"""
    said = "，".join(s for s in (f"{x.at} 记" if x.at else "", f"{x.ed} 改" if x.ed else "") if s)
    return f"（{said}）" if said else ""


def _render(doc: Doc | None, prose: bool, line) -> str:
    if doc is None:
        return ""
    blocks = []
    for section in doc.sections:
        body = ("\n\n" if prose else "\n").join(line(x) for x in doc.items if x.section == section)
        blocks.append("\n\n".join(x for x in (section, body) if x))
    return "\n\n".join(x for x in blocks if x)


_CARE_SCHEMA = {"type": "string", "enum": ["轻", "常", "重"],
                "description": "这条自己有多在意（可以不填，默认是「常」；随手记一下的选「轻」，特别在意不想忘的选「重」）"}

# 几个工具共用的参数：都可以不写，至少有一样
SCHEMA = {
    "add": {"type": "array", "description": "加的新条目，一条一件事",
            "items": {"type": "object", "properties": {
                "section": {"type": "string", "description": "加在哪个小节末尾（标题的字）；没有这个小节就新建一个，不写放未分类区"},
                "text": {"type": "string"},
                "care": _CARE_SCHEMA,
            }, "required": ["text"]}},
    "edit": {"type": "array", "description": "改的条目：可改写法、改在意度或挪到别的小节",
             "items": {"type": "object", "properties": {
                 "which": {"type": "string", "description": "改哪一条：那条里的一段原话"},
                 "text": {"type": "string", "description": "这一条的新写法（只挪小节或改在意度可不填）"},
                 "section": {"type": "string", "description": "要挪去哪个小节（标题的字，不挪就不填；没有这个小节就新建一个）"},
                 "care": _CARE_SCHEMA,
             }, "required": ["which"]}},
    "drop": {"type": "array", "description": "放下的条目；几条想并成一条：删掉它们，再在 add 里写合起来的那条",
             "items": {"type": "object", "properties": {
                 "which": {"type": "string", "description": "删哪一条：那条里的一段原话"},
                 "why": {"type": "string", "description": "为什么放下（并进别的条目也写上）"},
             }, "required": ["which", "why"]}},
}
HOW = "寻常的、过时的可以放下（删要写为什么），几条说一件事的并成一条，要紧的改得更准。"


def _as_list(raw, what: str, problems: list[str], *, allow_str: bool = False) -> list:
    """把 add / edit / drop 规范成列表：传成单个字符串或对象时自动包成单元素列表，防止 Python 遍历字符串拆成单字碎片。"""
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    if allow_str and isinstance(raw, str):
        return [raw]
    if isinstance(raw, dict):
        return [raw]
    problems.append(f"{what} 要是一个列表")
    return []


def change(doc: Doc, args: dict, *, default_untitled: bool = False) -> tuple[Doc, dict] | list[str]:
    """按 add / edit / drop 改一份文档：改成了给（新文档, ops），不成给问题（一起报，整次不做）。
    add：[{section, text, care}]，加在这一小节末尾，没有这个小节就在文末新建（## 名字）；
      不写 section 时：default_untitled=True 放到文首无标题区（学到的、长期记忆等分栏文档），否则加在最后一个小节；
    edit：[{which, text, section, care}]，整条换掉、改在意度或挪到别的小节，编号不变；
    drop：[{which, why}]，删要写为什么。which 是那条里的一段原话
    （pointing.pick：对上一条就是它，分不清的照实列出来）。删空或挪空一个小节时，标题也一起拿掉。"""
    have = {x.id: x for x in doc.items}
    problems, edits, cares, moves, drops, named = [], {}, {}, {}, {}, set()

    def care_of(d: dict) -> int | None:
        """这一条写的在意度；没写给 None，写错了记一个问题。"""
        said = d.get("care")
        if said is None or said == "":
            return None
        if type(said) in (str, int) and said in _CARE_MAP:
            return _CARE_MAP[said]
        problems.append("care 只能填「轻」「常」「重」")
        return None

    def point(d, what: str) -> int | None:
        said = str(d.get("which") or "").strip() if isinstance(d, dict) else ""
        if not said:
            problems.append(f"{what}里有一条没写是哪一条（which：那条里的一段原话）")
            return None
        item, hits = pointing.pick(doc.items, said, lambda x: (x.text,))
        if item is None:
            problems.append(pointing.many(said, hits, lambda x: x.text) if hits else f"没有写着「{said}」的一条")
        elif item.id in named:
            problems.append(f"「{pointing.clip(item.text)}」那条点了两次")
        else:
            named.add(item.id)
            return item.id
        return None

    for d in _as_list(args.get("edit"), "edit", problems):
        if (n := point(d, "edit ")) is None:
            continue
        text = strip_dated(str(d.get("text") or ""))
        care = care_of(d)
        move = str(d.get("section") or "").strip()
        if care is not None:
            cares[n] = care
        if move:
            moves[n] = move
        if text or care is not None or move:
            edits[n] = text or have[n].text
        elif d.get("care") in (None, ""):
            problems.append(f"改「{pointing.clip(have[n].text)}」那条没写新的写法（不要了就用 drop）")
    for d in _as_list(args.get("drop"), "drop", problems):
        if (n := point(d, "drop ")) is None:
            continue
        why = str(d.get("why") or "").strip()
        if why:
            drops[n] = why
        else:
            problems.append(f"删「{pointing.clip(have[n].text)}」那条要写为什么")
    adds = []
    for a in _as_list(args.get("add"), "add", problems, allow_str=True):
        a = {"text": a} if isinstance(a, str) else a  # 只给了一句话也认
        text = strip_dated(str(a.get("text") or "")) if isinstance(a, dict) else ""
        if text:
            adds.append((str(a.get("section") or "").strip(), text, care_of(a) or CARE_NORMAL))
    if problems:
        return problems
    if not adds and not edits and not drops:
        return ["什么也没写"]

    sections = list(doc.sections)
    moved_to: dict[int, str] = {}
    for n, name in moves.items():
        target = _section(sections, name)
        if target not in sections:
            sections.append(target)
        moved_to[n] = target

    items = [Item(x.id, moved_to.get(x.id, x.section), edits.get(x.id, x.text), care=cares.get(x.id, x.care))
             for x in doc.items if x.id not in drops]
    touched_secs = {have[n].section for n in drops} | {have[n].section for n in moved_to}
    sections = [s for s in sections if s not in touched_secs or any(x.section == s for x in items)]
    added, n = [], doc.next
    for name, text, care in adds:
        if not name and default_untitled:
            section = ""
            if "" not in sections:
                sections.insert(0, "")
        else:
            section = _section(sections, name)
            if section not in sections:
                sections.append(section)
        items.append(Item(n, section, text, care=care))  # 出正文时按小节归拢，追加就是加在这一小节末尾
        added.append({"id": n, "section": section, "text": text})
        n += 1
    ops = {k: v for k, v in (
        ("add", added),
        ("edit", [{"id": i, "text": t, "was": have[i].text}
                  | ({"section": moved_to[i]} if i in moved_to else {}) for i, t in edits.items()]),
        ("drop", [{"id": i, "text": have[i].text, "why": w} for i, w in drops.items()]),
    ) if v}
    return Doc(tuple(sections), tuple(items), n), ops


LATER = "记下了，大睡那次整理时再定。"


def later(hands, tool: str, about: str, doc: Doc, args: dict, *, default_untitled: bool = False) -> str:
    """平时想改这份记忆：不改，记成"留到大睡那次整理的"（11-13 用户定：平时提出、整理时落定；长期记忆只在大睡那次整理时变）。
    找不到那一条、删了没写理由这类当场就说，不留到夜里。"""
    from . import events as ev
    tried = change(doc, args, default_untitled=default_untitled)
    if isinstance(tried, list):
        return f"{tool} 没做：" + "；".join(tried) + "。"
    hands.rec(ev.LATER, {"tool": tool, "about": about, "args": args})
    return LATER



def _norm_section(s: str) -> str:
    """认小节时不计较开头的 #、反引号、多余的空白和大小写。"""
    return " ".join(s.strip().lstrip("#").replace("`", "").split()).lower()


def _section(sections: list[str], name: str) -> str:
    """add 写的小节：认标题的字（不带 #）或标题行原样，对不上再按 _norm_section 认；
    没有这个小节就新建 "## 名字"；不写是最后一个小节。"""
    if not name:
        return sections[-1] if sections else ""
    exact = next((s for s in sections if name in (s, s.lstrip("#").strip())), None)
    if exact is not None:
        return exact
    key = _norm_section(name)
    return next((s for s in sections if key and _norm_section(s) == key), f"## {name.lstrip('#').strip()}")


def report(doc: Doc, ops: dict) -> str:
    """改成了照实说：加了、改了、删了几条，现在一共几条。"""
    said = [f"{verb} {len(ops[k])} 条" for k, verb in (("add", "加了"), ("edit", "改了"), ("drop", "删了")) if ops.get(k)]
    return "；".join(said) + f"，现在一共 {len(doc.items)} 条"
