"""自己做的工具（设计文档第 5 节，10-29）：作品目录里的 tools.toml 声明几个工具，工作室列工具时把合法的
加进去，名字前面加 my_（身体那边再加 studio_），调用时照声明跑那条命令，输出交回去。

声明写错了不影响别的工具：错的那条不列，错在哪由 tools_check 照实说。身体只在开新一段会话和重启时问一次有哪些
工具，改了声明要到那时才上名片（她手上那几样工具不变，缓存不断）；这一段里调用的是现在文件里写的命令。

    [[tool]]
    name = "weather"                      # 小写字母开头，字母、数字、_，最长 40
    describe = "我能查一个城市现在的天气。"  # 第一人称，一句话
    command = "python3 tools/weather.py"  # 在作品目录里跑的 shell 命令
    input = "env"                         # 参数怎么传：env（ARG_<参数名大写> 环境变量，默认）或 stdin（JSON）
    timeout = 30                          # 秒，默认 25，最多 120
    output = "json"                       # 可选：text（默认，输出原样交回）或 json（见下）
    label = "查天气"                       # 可选：监视器上"在干什么"的说法
    block = "天气"                         # 可选：名片上归进哪一块；几个工具写同一个 block 就是一块下面的几种做法
    do = "查"                              # 可选：这块里这种做法叫什么（写了 block 才用得上，不写是"用"）
    kind = "娱乐"                          # 可选：这块算哪一类，社交 / 娱乐 / 创作，不写是创作
    card = "想知道外面天气怎么样时"          # 可选：这块名片上那一句（什么时候会想用）；一块里谁先写用谁的
    on_page = true                        # 可选：这种做法做在这块正看着的那一页上（点链接、往下读、在那一页上动手）
    receipt = true                        # 对外互动，超时或丢了 JSON 回执时不能断定没发出去
    page = "工具/weather/page"             # 可选：给他看的页面在作品目录的哪个目录，经身体的门打开（只给这下面的文件）
    door = "python3 tools/weather.py door" # 可选：他在那个页面上操作时跑的命令（ARGS_JSON 是 {"path", "body"}），交回 JSON
    required = ["city"]

    [tool.params.city]
    type = "string"                       # string / integer / number / boolean
    description = "城市名"
    enum = ["东京", "大阪"]                 # 可选

不管哪种传法，ARGS_JSON 环境变量里都有整份参数（JSON）。退出状态不是 0 也照常交回输出，由它自己看。

output = "json"（11-01，工具契约）：输出的最后一行是一个 JSON 对象，工作室照它交回（studio/own_result.py 的 own_result）：
text（交给它看的话）、page（看了的一页 / 一条片子 / 一段路：title、url、text，身体照官方插件的页记见闻、过遮挡）
或 items（一批条目：title、url、summary、published，加 source，新的逐条记见闻）、images（作品目录里几张图的路径，
直接放进结果）、sound（一段声音：作品目录里的文件 path，加 title、url、start、end）、minutes（这段按真实时间要花多久，
身体照实告诉它）、error（没做成，原因）、him（他在页面上做了什么，身体推给她）。完整的见 studio/own_result.py 的 own_result。
"""

import json
import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

DECLARATION = "tools.toml"
PREFIX = "my_"
MAX_TOOLS = 20  # 显式分组和默认分组后的名片数量上限，名片都进提示词
MAX_ACTIONS = 60  # 工具一共最多几个（一块下面的每种做法是一个工具）
BLOCK_CHARS = 12  # 块名、做法名最长多少字
KINDS = ("社交", "娱乐", "创作")  # 同 dfy/core/cards.py 的 KINDS
MAX_PARAMS = 10
DEFAULT_SECONDS = 25
MAX_SECONDS = 120  # 身体那边等工作室最多 PLUGIN_TIMEOUTS["studio"] 秒（dfy/config.py），比这个长（tests/test_alive.py 对账）
DESCRIBE_CHARS = 600
PARAM_CHARS = 200
LABEL_CHARS = 20
ENUM_VALUES = 20
MAX_DECLARATION_BYTES = 100_000
DEFAULT_LABEL = "用自己做的工具"
# 只给还没自行分组的旧工具补名片。原命令和调用名都留在声明里，不回写作品目录。
DEFAULT_ACTIONS = {
    "walk": ("街景", "散步"), "walked": ("街景", "查走过没"),
    "route_walk": ("街景", "沿路线走"), "revisit": ("街景", "重访"),
    "bili_sheet": ("视频", "B站预览"), "bili_frames": ("视频", "B站整片"),
    "youtube_sheet": ("视频", "油管预览"), "ytread": ("视频", "读油管"), "livecam": ("视频", "看直播"),
    "hear": ("声音", "听人声"), "sound": ("声音", "看声谱"), "scene": ("声音", "听场景"),
}
DEFAULT_CARDS = {
    "街景": "我想沿着街道走走，或回到去过的地方时",
    "视频": "我想看视频预览、整片或直播时",
    "声音": "我想听清人声和周围的声音，或看看声谱时",
}
TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool}
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_TOOL_KEYS = {"name", "describe", "command", "input", "timeout", "label", "params", "required", "output",
              "block", "do", "kind", "card", "on_page", "page", "door", "receipt"}
_PARAM_KEYS = {"type", "description", "enum"}


@dataclass(frozen=True)
class OwnTool:
    name: str  # 声明里的名字，不带前缀
    describe: str
    label: str
    schema: dict  # JSON Schema（type: object）
    command: str
    input: str  # env / stdin
    seconds: int
    output: str = "text"  # text：输出原样交回；json：最后一行是 JSON 对象，按工具契约交回
    block: str = ""  # 名片上归进哪一块；空的是自己一块（块名就是 name）
    do: str = "用"  # 这块里这种做法叫什么
    kind: str = ""  # 这块算哪一类；空的由身体定（创作）
    card: str = ""  # 这块名片上那一句；空的用 describe 的第一句
    on_page: bool = False  # 做在这块正看着的那一页上：那一页读着不对劲时身体不让做
    page: str = ""  # 给他看的页面目录（作品目录里的相对路径）；空的是没有
    door: str = ""  # 他在页面上操作时跑的命令；空的是页面只能看
    receipt: bool = False  # 必须拿到明确的 JSON 回执才能确认做成没有
    alias: str = ""  # 只在加载时自动分组的工具上保留旧块名

    @property
    def tool_name(self) -> str:
        return PREFIX + self.name

    @property
    def placed(self) -> dict:
        """名片上怎么摆、是不是做在正看着的那一页上，交给身体的那几样（写了的才带）。"""
        out = {"block": self.block, "do": self.do, "kind": self.kind, "card": self.card, "alias": self.alias}
        return {k: v for k, v in out.items() if v and (k != "do" or self.block)} | (
            {"on_page": True} if self.on_page else {}) | ({"page": self.page} if self.page else {}) | (
            {"door": True} if self.page and self.door else {})


def _block(t: OwnTool) -> str:
    return t.block or DEFAULT_ACTIONS.get(t.name, (t.name, ""))[0]


def _group_defaults(tools: list[OwnTool]) -> list[OwnTool]:
    """先留出她写明的做法和名片，再给其余工具补位，和声明先后无关。"""
    used = {(t.block, t.do) for t in tools if t.block}
    cards = {_block(t) for t in tools if t.card}
    kinds = {_block(t) for t in tools if t.kind}
    for i, tool in enumerate(tools):
        if tool.block or tool.name not in DEFAULT_ACTIONS:
            continue
        block, verb = DEFAULT_ACTIONS[tool.name]
        do, n = verb, 1
        while (block, do) in used:
            n += 1
            do = f"{verb}{n}"
        used.add((block, do))
        tools[i] = replace(tool, block=block, do=do, alias=tool.name,
                           card=tool.card if block in cards else DEFAULT_CARDS[block],
                           kind=tool.kind if block in kinds else "娱乐")
    return tools


def load(root: Path) -> tuple[list[OwnTool], list[str]]:
    """读 tools.toml。返回（合法的工具，错在哪的说明）。没有这个文件就都是空的。"""
    path = root / DECLARATION
    try:
        if not path.resolve().is_relative_to(root.resolve()):
            return [], [f"{DECLARATION} 指到了作品目录外面"]
        if not path.is_file():
            return [], []
        if path.stat().st_size > MAX_DECLARATION_BYTES:
            return [], [f"{DECLARATION} 太大了（最多 {MAX_DECLARATION_BYTES} 字节）"]
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        return [], [f"{DECLARATION} 读不了：{exc}"]
    except tomllib.TOMLDecodeError as exc:
        return [], [f"{DECLARATION} 不是合法的 TOML：{exc}"]
    errors = [f"{DECLARATION}：不认识的 {k}（工具要写在 [[tool]] 里）" for k in data if k != "tool"]
    entries = data.get("tool", [])
    if not isinstance(entries, list):
        return [], errors + [f"{DECLARATION}：tool 要写成 [[tool]] 列表"]
    tools: list[OwnTool] = []
    for i, entry in enumerate(entries, 1):
        where = f"第 {i} 个工具" + (f"（{entry.get('name')}）" if isinstance(entry, dict) and entry.get("name") else "")
        try:
            tool = _one(entry)
        except ValueError as exc:
            errors.append(f"{where}：{exc}")
            continue
        except TypeError as exc:
            # 声明是她写的，什么形状都可能有：没料到的写法只丢这一个工具，不能让整份清单列不出来
            # （列不出来，下一段会话工作室的工具就全没了，她自己修不回来）
            errors.append(f"{where}：写法不对（{exc}）")
            continue
        blocks = {_block(t) for t in tools}
        if any(t.name == tool.name for t in tools):
            errors.append(f"{where}：和前面的重名了，没收")
        elif tool.block and any((t.block, t.do) == (tool.block, tool.do) for t in tools):
            errors.append(f"{where}：「{tool.block}」里已经有「{tool.do}」这种做法了，没收")
        elif _block(tool) not in blocks and len(blocks) >= MAX_TOOLS:
            errors.append(f"{where}：名片上最多 {MAX_TOOLS} 块，已经满了，没收")
        elif len(tools) >= MAX_ACTIONS:
            errors.append(f"{where}：工具一共最多 {MAX_ACTIONS} 个，已经满了，没收")
        else:
            tools.append(tool)
    return _group_defaults(tools), errors


def _one(entry) -> OwnTool:
    if not isinstance(entry, dict):
        raise ValueError("要是一张表")
    unknown = set(entry) - _TOOL_KEYS
    if unknown:
        raise ValueError(f"不认识的键：{'、'.join(sorted(unknown))}")
    name = entry.get("name")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError("name 要小写字母开头，只用小写字母、数字和 _，最长 40")
    describe = _text(entry.get("describe"), "describe", DESCRIBE_CHARS)
    command = entry.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command 要写要跑的命令")
    mode = entry.get("input", "env")
    if mode not in ("env", "stdin"):
        raise ValueError("input 只能是 env 或 stdin")
    seconds = entry.get("timeout", DEFAULT_SECONDS)
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 1 <= seconds <= MAX_SECONDS:
        raise ValueError(f"timeout 要是 1 到 {MAX_SECONDS} 的整数（秒）")
    output = entry.get("output", "text")
    if output not in ("text", "json"):
        raise ValueError("output 只能是 text 或 json")
    label = entry.get("label", DEFAULT_LABEL)
    label = _text(label, "label", LABEL_CHARS)
    params = entry.get("params", {})
    if not isinstance(params, dict):
        raise ValueError("params 要写成 [tool.params.参数名] 表")
    if len(params) > MAX_PARAMS:
        raise ValueError(f"参数最多 {MAX_PARAMS} 个")
    props = {}
    for key, spec in params.items():
        props[key] = _param(key, spec)
    required = entry.get("required", [])
    if not isinstance(required, list) or any(not isinstance(r, str) or r not in props for r in required):
        raise ValueError("required 要是参数名的列表，而且这些参数都在 params 里")
    schema = {"type": "object", "properties": props, "required": list(dict.fromkeys(required))}
    block = _short(entry.get("block", ""), "block")
    do = _short(entry.get("do", ""), "do")
    if do and not block:
        raise ValueError("do 要和 block 一起写")
    kind = entry.get("kind", "")
    if kind not in ("", *KINDS):
        raise ValueError(f"kind 只能是 {' / '.join(KINDS)}")
    card = _text(entry["card"], "card", DESCRIBE_CHARS) if "card" in entry else ""
    on_page = entry.get("on_page", False)
    if not isinstance(on_page, bool):
        raise ValueError("on_page 只能是 true 或 false")
    receipt = entry.get("receipt", False)
    if not isinstance(receipt, bool) or (receipt and output != "json"):
        raise ValueError('receipt 只能是 true 或 false，开启时要有 output = "json"')
    page = _folder(entry.get("page", ""))
    door = entry.get("door", "")
    if not isinstance(door, str) or (door and not door.strip()):
        raise ValueError("door 要写他在页面上操作时跑的命令")
    if door and not page:
        raise ValueError("door 要和 page 一起写")
    return OwnTool(name, describe, label, schema, command, mode, seconds, output, block, do or "用", kind, card,
                   on_page, page, door.strip(), receipt)


def _folder(value) -> str:
    """page：作品目录里的一个相对路径，不带 ..、不从根上写。没写是空的。"""
    if value == "":
        return ""
    if not isinstance(value, str):
        raise ValueError("page 要写作品目录里的一个目录，比如 工具/weather/page")
    parts = value.replace("\\", "/").strip("/").split("/")
    if value.startswith("/") or any(p in ("", ".", "..") for p in parts) or len(value) > PARAM_CHARS:
        raise ValueError("page 要写作品目录里的一个目录，比如 工具/weather/page，不带 ..")
    return "/".join(parts)


def _short(value, what: str) -> str:
    """块名、做法名：一小段字，中间不带空白。没写是空的。"""
    if value == "":
        return ""
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > BLOCK_CHARS or any(c.isspace() for c in value.strip()):
        raise ValueError(f"{what} 要是 1 到 {BLOCK_CHARS} 个字，中间不带空格")
    return value.strip()


def _param(key, spec) -> dict:
    if not isinstance(key, str) or not _NAME.fullmatch(key):
        raise ValueError(f"参数名 {key!r} 要小写字母开头，只用小写字母、数字和 _")
    if not isinstance(spec, dict):
        raise ValueError(f"参数 {key} 要写成一张表（type、description）")
    unknown = set(spec) - _PARAM_KEYS
    if unknown:
        raise ValueError(f"参数 {key} 有不认识的键：{'、'.join(sorted(unknown))}")
    kind = spec.get("type")
    if not isinstance(kind, str) or kind not in TYPES:
        raise ValueError(f"参数 {key} 的 type 只能是 {' / '.join(TYPES)}")
    out = {"type": kind, "description": _text(spec.get("description", ""), f"参数 {key} 的 description",
                                               PARAM_CHARS, empty=True)}
    if "enum" in spec:
        values = spec["enum"]
        if (not isinstance(values, list) or not values or len(values) > ENUM_VALUES
                or not all(_type_ok(kind, v) for v in values)):
            raise ValueError(f"参数 {key} 的 enum 要是 1 到 {ENUM_VALUES} 个 {kind}")
        out["enum"] = values
    return out


def _text(value, what: str, limit: int, empty: bool = False) -> str:
    if not isinstance(value, str) or (not value.strip() and not empty):
        raise ValueError(f"{what} 要写一句话")
    value = " ".join(value.split())
    if len(value) > limit:
        raise ValueError(f"{what} 最多 {limit} 个字")
    return value


def _type_ok(kind: str, value) -> bool:
    return isinstance(value, TYPES[kind]) and (kind == "boolean" or not isinstance(value, bool))


def check_args(tool: OwnTool, args: dict) -> None:
    """身体那边按会话开始时的声明查过一遍；声明之后可能改了，这里按现在的再查一遍。"""
    if not isinstance(args, dict):
        raise ValueError("参数要是一个 JSON 对象")
    props = tool.schema["properties"]
    unknown = set(args) - set(props)
    if unknown:
        raise ValueError(f"没有这些参数：{'、'.join(sorted(unknown))}（声明可能改过了，用 tools_check 看现在的）")
    missing = [k for k in tool.schema["required"] if k not in args]
    if missing:
        raise ValueError(f"少了参数：{'、'.join(missing)}")
    for key, value in args.items():
        spec = props[key]
        if not _type_ok(spec["type"], value):
            raise ValueError(f"参数 {key} 要是 {spec['type']}：{value!r}")
        if "enum" in spec and value not in spec["enum"]:
            raise ValueError(f"参数 {key} 只能是 {' / '.join(str(x) for x in spec['enum'])} 里的一个")


def environment(tool: OwnTool, args: dict) -> dict[str, str]:
    env = {"STUDIO_TOOL": tool.name, "ARGS_JSON": json.dumps(args, ensure_ascii=False)}
    if tool.input == "env":
        for key, value in args.items():
            env[f"ARG_{key.upper()}"] = value if isinstance(value, str) else json.dumps(value)
    return env


def describe(tool: OwnTool) -> str:
    """交给身体的第一人称描述：它写的那句，加上这是自己做的、跑多久、改了什么时候生效。
    归进一块的（写了 block）只给它写的那句：一块十几种做法，每种后面都挂这一段太长，这些事手册里写着。"""
    if tool.block:
        return tool.describe
    return (f"{tool.describe}（这是我在工作室里自己做的工具，声明在 tools.toml；每次最多跑 {tool.seconds} 秒。"
            "改了声明，下一段会话或身体重启以后才换成新的样子。）")


def check_text(root: Path) -> str:
    tools, errors = load(root)
    lines = []
    if tools:
        lines.append(f"能用的自制工具（{len(tools)} 个）：")
        for t in tools:
            args = "、".join(f"{k}（{v['type']}{'，必填' if k in t.schema['required'] else ''}）"
                            for k, v in t.schema["properties"].items()) or "没有参数"
            where = (f"在「{t.block}」这块，做法是「{t.do}」；" if t.block else "") + (
                f"他的页面在 {t.page}{"，他能在上面操作" if t.door else ""}；" if t.page else "")
            lines.append(f"- {t.tool_name}：{where}{t.describe} 参数：{args}；{t.input} 传参；{t.output} 交回；最多 {t.seconds} 秒；命令：{t.command}")
    elif not errors:
        lines.append(f"还没有自制工具：在作品目录写一份 {DECLARATION}（格式见 manual）。")
    if errors:
        lines.append(f"{DECLARATION} 里有 {len(errors)} 处不对，那几条没收：")
        lines += [f"- {e}" for e in errors]
    lines.append("身体只在开新的一段会话时（整理完、大睡醒来）和身体重启时重新问一次有哪些自制工具："
                 "改了声明，到那时才生效（歇完、小睡醒来不算）；这一段里调用的是现在文件里写的命令。")
    return "\n".join(lines)
