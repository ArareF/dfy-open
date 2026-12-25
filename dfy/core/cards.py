"""工具的名片和说明，"用工具"怎么分到里层的程序（框架图"工具"一组）。

- 一块工具 = 名片（名字 + 什么时候会想用）+ 说明（走进去才读）+ 程序（现有 dfy/tools/、插件、工作室的工具，原样复用）。
- 她手上只有一个通用的"用工具"：哪块（block）· 做什么（do）· 对什么（on），其余参数放 with。
  这里把它翻成里层工具的名字和参数，交给现有的 Toolbox.call：闸门、编号转换、参数校验、出错兜底都照旧。
- 说明走进去才读：这一段会话里第一次走进某块，结果前面带上这块的说明（照"只往后加"，读进来就一直在，整理开新会话时放下）。
- 大脑里平时只有名片：card_text() 进系统提示，开会话时定下，一段会话里不变。
- 分三类：社交、娱乐、创作。

身体这边的工具在 BODY 表里一块块写死；工作室自带的那几样按名字前缀归进「工作室」，做法就是去掉前缀的那一截，认得的换成中文。
工作室 tools.toml 里声明的工具（逛、新闻、她自己做的）照声明摆（Tool.placed）：写了同一个 block 的归成一块。
工作室的回话和手册写的是它们自己的叫法（run、job_start），所以 do 写那个叫法也认（Block.bare）。
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from .. import config
from ..tools import Result, Tool, Toolbox

SOCIAL, PLAY, MAKE = "社交", "娱乐", "创作"
KINDS = (SOCIAL, PLAY, MAKE)
MORE = "接着看"  # 每块都有：上一个结果一屏没看完，往下翻（里层是 more）
STUDIO_PREFIX = "studio_"  # 工作室的工具名前缀（插件名 + _）


@dataclass(frozen=True)
class Action:
    do: str  # 做什么：她写的那个词，块里唯一
    tool: str  # 里层工具名
    on: str | None = None  # "对什么"填进里层的哪个参数；None 是不用填


@dataclass(frozen=True)
class Block:
    name: str  # 哪块工具
    kind: str  # 社交 / 娱乐 / 创作
    when: str  # 名片上那一句：什么时候会想用
    actions: tuple[Action, ...] = ()
    prefix: str = ""  # 插件、工作室按前缀自动归进来的（AUTO）
    words: dict = field(default_factory=dict)  # 自动归进来的做法：去掉前缀那一截 → 中文的说法

    def bare(self, a: Action) -> str:
        """做法背后那个程序自己的叫法：去掉块的前缀（studio_run → run）。身体自己的工具没有前缀，就是工具名。"""
        return a.tool[len(self.prefix):] if self.prefix and a.tool.startswith(self.prefix) else a.tool


# 身体这边的工具：一块块写死。块的先后就是名片的先后。
BODY: tuple[Block, ...] = (
    Block("聊天", SOCIAL, "手机上自带 Discord 和 QQ 两个聊天软件：想看他发来的私信、给他发字、回表情、在 QQ 上戳他，或者把收藏、看过的图、表情包、工作室里的图、文件和音频（可当语音气泡发）发给他或发到群里时（默认走他最近发消息的那个软件，也可以指定用 Discord 或 QQ），他发来的语音、文件想放进工作室打开时", (
        Action("看手机", "look_at_phone"),
        Action("说", "message_him", "text"),
        Action("回应", "react_to_message", "which"),
        Action("撤回", "unsend", "text"),
        Action("戳一戳", "poke"),
        Action("发", "send", "what"),
        Action("放进工作室", "his_to_studio", "which"),
    )),
    Block("画面", SOCIAL, "面对面之后，想翻回去看他给我看过的画面，或者挑几张留下时", (
        Action("翻", "review_frames"),
        Action("放进工作室", "frame_to_studio", "at"),
    )),
    Block("群", SOCIAL, "想看群里在说什么、在群里说话、看看谁的头像、戳人或给群设免打扰时", (
        Action("看", "look_at_group", "group"),
        Action("往前翻", "scroll_group", "group"),
        Action("说", "say_in", "group"),
        Action("回应", "react_in_group", "group"),
        Action("听", "listen_group_voice", "group"),
        Action("细看", "look_group_image", "group"),
        Action("看头像", "look_avatar", "group"),
        Action("撤回", "unsend_in_group", "group"),
        Action("戳一戳", "poke_in_group", "group"),
        Action("免打扰", "mute_group", "group"),
    )),
    Block("搜", PLAY, "想在网上搜点东西、或者直接读一个网页的正文时", (
        Action("搜", "web_search", "query"),
        Action("读网页", "web_fetch", "url"),
    )),
    Block("收藏", PLAY, "看到喜欢的图想收下、想翻翻收过的图、把收藏或看过的图放进工作室，或者想把收藏的图当表情包用时", (
        Action("收", "collect"),
        Action("翻", "collection_list"),
        Action("看", "collection_look", "which"),
        Action("拿掉", "uncollect", "which"),
        Action("起表情包名", "name_sticker", "which"),
        Action("放进工作室", "collection_to_studio", "which"),
    )),
    Block("画画", MAKE, "想画一张图、或者让一张图动起来时；画图可以带上我的人设图、私信或群里看过的图、收藏或工作室里的画当参考。"
          f"除了平时那身{config.USUAL_OUTFIT}，我还有别的衣服：{'、'.join(config.OUTFITS)}。"
          "画我穿这几身时只写是哪一身，样子照人设图；要改哪里才写哪里",
          (Action("画", "draw", "prompt"), Action("动", "animate", "what"))),
    Block("作曲", MAKE, "想写一首曲子、一首歌时",
          (Action("写", "compose", "prompt"), Action("音效", "sound", "prompt"),
           Action("Codex纯音乐", "instrumental", "prompt"))),
    Block("工作室", MAKE, "想写代码、做东西、跑程序、听工作室里的音频时", (
        Action("听", "listen", "path"),
    ), prefix=STUDIO_PREFIX, words={"files": "列文件", "read": "读", "write": "写", "edit": "改", "run": "跑",
                                "preview": "预览", "view": "看图", "manual": "手册", "job_start": "开任务", "jobs": "任务",
                                "tools_check": "查自制工具"}),
    Block("托帮手", MAKE, "有件事不知道怎么下手、想让人先帮我想清楚怎么做时", (
        Action("交出去", "ask_helper", "task"), Action("读计划", "read_plan", "id"))),
)
OWN_PREFIX = STUDIO_PREFIX + "my_"  # 工作室 tools.toml 里声明的工具：声明了 block 的几样归成一块，没声明的一样一块
# 她手上那几样接的里层工具，不进任何一块（dfy/core/hand.py）
HAND_INNER = frozenset({"write_today", "revise", "write_diary", "ledger",
                        "recall", "read_day", "more", "go_to", "pose"})


def chat_hint(chat_apps: tuple[str, ...]) -> str:
    """名片和重启后的提醒都按这次接入的聊天软件写。"""
    if not chat_apps:
        return "手机没接聊天软件，能看以前的消息，发不了私信和群消息。和他当面说话用正文。"
    if len(chat_apps) == 1:
        app = chat_apps[0]
        return f"手机只接了 {config.CHAT_APP_NAMES[app]}，给他发私信、发文件时可以指定 app={app}。"
    return "手机接了 Discord 和 QQ。"


class Cards:
    """这一段会话的工具块。按这一段的 Toolbox 组：块里一样工具都没接的不出现。
    工作室 tools.toml 里声明的工具照声明摆（Tool.placed）：写了同一个 block 的归成一块，各是一种做法（do）；
    哪一类（kind）、名片上那一句（card）也照声明，没写的算创作、用工具说明的第一句。块名撞了身体的，身体的优先，
    那几样各自成一块。"""

    def __init__(self, toolbox: Toolbox, extras: dict[str, str | Callable[[], str]] | None = None, *,
                 chat_apps: tuple[str, ...] = tuple(config.CHAT_APP_NAMES)):
        self.extras = extras or {}  # 块名 → 说明后面再附的一段（支持函数以实时读最新状态）
        have = {t.name: t for t in toolbox.tools()}
        # 双开沿用旧名片和说明，保证旧档案回放一致。其余只改这份，手脚层也读同一份说明。
        chat = chat_hint(chat_apps) if len(chat_apps) < len(config.CHAT_APP_NAMES) else ""
        if chat and "message_him" in have:
            desc = chat
            if chat_apps:
                desc += "默认走他最近私信来的软件，回某一条时走那条所在的。发不出去不换软件。空一行分成几条，正文只在客户端里说。"
            have["message_him"] = replace(have["message_him"], describe=desc)
            toolbox = Toolbox(have.values())
        self.toolbox = toolbox
        self._tools = have
        self.blocks: dict[str, Block] = {}
        taken: set[str] = set()
        # 照声明摆的：工作室 tools.toml 里声明的，和别的服务里自己写了归哪一块的（本机试跑时进程内的新闻）
        own = sorted(n for n in have if n.startswith(OWN_PREFIX) or (have[n].placed or {}).get("block"))
        taken.update(own)
        for b in BODY:
            acts = [a for a in b.actions if a.tool in have]
            if b.prefix:
                auto = sorted(n for n in have if n.startswith(b.prefix) and n not in taken)
                acts += [Action(b.words.get(n[len(b.prefix):], n[len(b.prefix):]), n, _sole(have[n])) for n in auto]
            acts = _unique(acts)
            if acts:
                when = chat if b.name == "聊天" and chat else b.when
                if b.name == "作曲" and "instrumental" in have:
                    when = "纯音乐我可以自己选「写」用 Lyria 4，或「Codex纯音乐」用 Sound。唱歌、带图用「写」，环境声用「音效」"
                elif b.name == "作曲" and "sound" in have:
                    when = "想写歌、作曲、做音效或环境声时"
                if b.name == "托帮手" and "ask_helper" not in have:
                    when = "我能按编号补读帮手写好的计划书"
                self.blocks[b.name] = Block(b.name, b.kind, when, tuple(acts), b.prefix, b.words)
                taken.update(a.tool for a in acts)
        grouped: dict[str, list[str]] = {}
        for n in own:
            placed = have[n].placed or {}
            name = placed.get("block")
            if name and name not in self.blocks:
                grouped.setdefault(name, []).append(n)
                continue
            t = have[n]
            name = n.removeprefix(OWN_PREFIX)
            self.blocks[name] = Block(name, _kind(placed), placed.get("card") or _first_line(t.describe),
                                      (Action("用", n, _sole(t)),), STUDIO_PREFIX)
        self._aliases: dict[str, Block] = {}
        for name, names in grouped.items():
            said = [have[n].placed for n in names]
            acts = _unique([Action(p.get("do") or "用", n, _sole(have[n])) for n, p in zip(names, said)])
            self.blocks[name] = Block(name, next((_kind(p) for p in said if p.get("kind") in KINDS), MAKE),
                                      next((p["card"] for p in said if p.get("card")), _first_line(have[names[0]].describe)),
                                      tuple(acts), STUDIO_PREFIX)
            # 旧会话还记着单独的入口。按旧名进来只给对应动作，不能误调同组别的工具。
            for action in acts:
                alias = have[action.tool].placed.get("alias")
                if alias:
                    self._aliases[alias] = replace(self.blocks[name], actions=(replace(action, do="用"),))
        # 接上了、却没归进任何一块的（新插件、新身体工具没登记）：不丢，各成一块，名字就是工具名
        for n, t in have.items():
            if n not in taken and n not in HAND_INNER and n not in own:
                self.blocks[n] = Block(n, MAKE, _first_line(t.describe), (Action("用", n, _sole(t)),))
        self.read: set[str] = set()  # 这一段会话里已经读过说明的块（开新会话时清掉；重启接着旧会话时由主循环补回）

    # ---- 名片和说明 ----

    def card_text(self) -> str:
        """系统提示里的名片：按社交、娱乐、创作分组，一块一行（多做法块顺带列明能力概览，不倾倒参数细节）。"""
        lines = []
        for kind in KINDS:
            mine = [b for b in self.blocks.values() if b.kind == kind]
            if mine:
                lines.append(f"{kind}：")
                for b in mine:
                    acts = "、".join(a.do for a in b.actions)
                    tag = f"（{acts}）" if len(b.actions) > 1 else ""
                    lines.append(f"- {b.name}{tag}：{b.when}")
        return "\n".join(lines)

    def extra(self, name: str) -> str:
        """这一块说明后面附的那一段；传入函数时实时求值（如会话中新收的表情包名单）。"""
        val = self.extras.get(name)
        return val() if callable(val) else (val or "")

    def manual(self, name: str) -> str:
        """一块工具的说明：每种做法写清楚做什么、对什么填什么、with 里还能填什么，后面附上里层程序自己的说明。"""
        b = self.blocks[name]
        out = [f"【{b.name}的说明】用法：用工具，block 写\"{b.name}\"，do 写下面的做法，on 写对什么，其余参数放 with。"]
        for a in b.actions:
            t = self._tools[a.tool]
            on, rest = _params(t, a.on)
            own = f"（{b.bare(a)}）" if b.prefix else ""  # 插件、工作室自己的叫法：它们的回话、手册里写的是这个
            out.append(f"- do「{a.do}」{own}" + (f"；on：{on}" if on else "") + (f"；with 里可填：{rest}" if rest else ""))
            out.append(_indented(t.describe))
        out.append(f"- do「{MORE}」：上一个结果一屏没看完，往下翻。")
        extra = self.extra(name)
        if extra:
            out.append(extra)
        return "\n".join(out)

    def note_manual(self, what: str, tool: str) -> str:
        """记（note）第一次记某一份时给的写法：with 里能填什么，后面附上里层程序自己的说明。没接上为空。"""
        t = self._tools.get(tool)
        if t is None:
            return ""
        _, rest = _params(t, "doc", skip=() if what == "认识的人" else ("who",))
        return f"【记「{what}」的写法】with 里可填：{rest or '（不用填）'}\n{_indented(t.describe)}"

    # ---- 用工具 ----

    def lookup(self, name: str) -> Block | None:
        return self.blocks.get(name) or self._aliases.get(name)

    def resolve(self, args: dict) -> tuple[Block | None, Action | None, dict] | str:
        """把用工具的参数翻成（块，做法，里层参数）。做法为 None 是"接着看"：哪块的结果都是往下翻同一个，块可以不填
        （翻出来的、整理时的结果也用它）。说不通的返回照实的说明。"""
        name = str(args.get("block") or "").strip()
        b = self.lookup(name)
        do = str(args.get("do") or "").strip()
        if do == MORE:
            return b, None, {}
        if b is None:
            return f"用工具 没做：没有叫\"{name}\"的工具块。现在有：{'、'.join(self.blocks)}。"
        a = next((x for x in b.actions if do in (x.do, x.tool, b.bare(x))), None)
        if a is None:
            return f"用工具 没做：{b.name}里没有\"{do}\"这个做法。能做的：{'、'.join(x.do for x in b.actions)}、{MORE}。"
        extra = args.get("with") or {}
        if not isinstance(extra, dict):
            return f"用工具 没做：with 要是一个对象，收到的是 {extra!r}。"
        inner = dict(extra)
        if args.get("on") not in (None, ""):
            if a.on is None:  # 不悄悄丢掉：照实说这个做法的参数都放 with
                return f"用工具 没做：「{b.name}·{a.do}」没有\"对什么\"，参数都放 with（照说明填）。"
            inner[a.on] = args["on"]
        return b, a, inner

    def run_inner(self, hands, b: Block | None, a: Action | None, inner: dict, *, night: bool,
                  on_start: Callable[[str, str], None] | None = None,
                  shape: Callable[[str, "str | Result"], "str | Result"] | None = None,
                  with_manual: bool = False) -> tuple[str | None, "str | Result"]:
        """执行已解析好的里层工具调用（cards.call 直通与 executor 手脚层共用唯一出口）。"""
        first = with_manual and a is not None and b is not None and b.name not in self.read
        if first:
            self.read.add(b.name)
        head = self.manual(b.name) + "\n\n" if first else ""
        if a is None:
            if "more" not in self._tools:
                return None, head + "接着看 没做：这会儿没有能往下翻的。"
            name = "more"
        else:
            name = a.tool
        label = f"{b.name}·{a.do if a else MORE}" if b is not None else MORE
        raw = json.dumps(inner, ensure_ascii=False)
        why = self.toolbox.refusal(name, raw, night=night)
        if why is not None:
            return None, head + _rename(why, name, label)
        if on_start is not None:
            on_start(name, raw)
        out = self.toolbox.call(hands, name, raw, night=night)
        if shape is not None:
            out = shape(name, out)  # 一屏截在结果上，说明另拼在前面
        if isinstance(out, Result):
            return name, Result(head + _rename(out.text, name, label), out.images)
        return name, head + _rename(out, name, label)

    def call(self, hands, args: dict, *, night: bool,
             on_start: Callable[[str, str], None] | None = None,
             shape: Callable[[str, "str | Result"], "str | Result"] | None = None) -> tuple[str | None, "str | Result"]:
        """直通执行一次用工具（旧格式 block/do/on/with 及历史回放走此路）。"""
        got = self.resolve(args)
        if isinstance(got, str):
            return None, got
        b, a, inner = got
        return self.run_inner(hands, b, a, inner, night=night, on_start=on_start, shape=shape, with_manual=True)


def _kind(placed: dict) -> str:
    return placed["kind"] if placed.get("kind") in KINDS else MAKE


def _params(t: Tool, on: str | None, skip: tuple[str, ...] = ()) -> tuple[str, str]:
    """一样工具的参数说明：（on 那个参数的说明，其余参数一条条）。skip：这里用不上、不列的参数。"""
    props = {k: v for k, v in (t.params.get("properties") or {}).items() if k not in skip}
    required = set(t.params.get("required") or ())
    on_text = ""
    if on is not None and on in props:
        on_text = _choices(props.pop(on)) or on
    rest = [f"{k}{'（必填）' if k in required else ''}：{_choices(v)}".rstrip("：") for k, v in props.items()]
    return on_text, "；".join(rest)


def _choices(spec: dict) -> str:
    """一个参数的说明；只能填那几样（enum）而说明里没写全的，补上能填什么（说明里只写得出 description）。"""
    text = str(spec.get("description", ""))
    enum = spec.get("enum")
    if not isinstance(enum, list) or not enum or all(str(x) in text for x in enum):
        return text
    options = "填 " + " / ".join(str(x) for x in enum)
    return f"{text}（{options}）" if text else options


def _indented(describe: str) -> str:
    """做法下面那段程序自己的说明：每一行都缩进（「逛」里动手的几样一家一行，插件的说明也可能有好几行），
    不然后面几行看着像另起的一条。"""
    return "\n".join(f"  {line}" for line in describe.splitlines() or [""])


def _rename(text: str, inner: str, label: str) -> str:
    """里层的"draw 没做："换成她认得的"画画·画 没做："。"""
    return text.replace(f"{inner} 没做", f"{label} 没做", 1)


def _sole(t: Tool) -> str | None:
    """自动归进来的做法，"对什么"填进哪个参数：那个程序只有一个必填参数就是它，不然没有（参数都放 with）。"""
    required = list(t.params.get("required") or ())
    return required[0] if len(required) == 1 else None


def _unique(acts: list[Action]) -> list[Action]:
    """同一个做法名只留第一个（插件自动归进来的撞了身体写死的，身体的优先）。"""
    seen, out = set(), []
    for a in acts:
        if a.do not in seen:
            seen.add(a.do)
            out.append(a)
    return out


def _first_line(text: str) -> str:
    return (text or "").strip().splitlines()[0] if (text or "").strip() else ""
