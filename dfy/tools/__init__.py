"""工具注册表：工具就是它的动作。

工具列表一段会话里固定（缓存要求前缀完全一致），所以时机不对的调用不从列表里拿掉，
而是由身体照实拒绝。模型给的参数是数据：坏 JSON、不合 schema、工具不存在，
都把事实写成文字交回会话，让它自己看着办（设计文档第 13 节"异常照实说"）。

工具一般返回进会话的文字；要让它直接看图的（点开网页上的一张图），返回 Result：文字 + 图的引用。
图的字节不进事件表：tool_result 只记引用（文件名、格式），字节存在身体这边的图片目录（images/web），
每次调模型时由身体按引用读出来、拼成 content parts（图放进工具结果它看得见）。

照实说的口吻：结果都是对它说的（"你"）。时机、参数不对写成"工具名 没做：原因"，外面（插件、网、Discord）
没做成写成"工具名 没做成：原因"。编号类参数（事件编号）一律是 integer，写成 "#12" / "12" 的字符串也认
（只认工具声明的 numbered 那几个：分钟数、第几张之类照 schema 严格查）。

时机对不对在 Toolbox.refusal 这一处判（审查 A4）：工具的 when（平时 / 大睡那次整理 / 都行）。歇、睡、整理时
能做什么是她手上那几样的事（dfy/core/life.py 的 _do、dfy/core/presence.py）。身体先问它，做得了才记成在干什么（审查 B10）。
"""

import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Iterable, Protocol

from ..plugins import BadParams, check_args

log = logging.getLogger(__name__)

AWAKE, NIGHT, ANY = "awake", "night", "any"
_WHENS = (AWAKE, NIGHT, ANY)
# DeepSeek / OpenAI 对函数名的要求
_NAME = re.compile(r"[a-zA-Z0-9_-]{1,128}")
NO_PARAMS = {"type": "object", "properties": {}}
_SEQ = re.compile(r"#?\s*(\d+)")



class Hands(Protocol):
    """执行工具时身体递过来的上下文，就是 dfy.core.life.Core 本身：工具只描述动作，
    牵涉身体状态的（收件箱、设备）交给身体去做。"""

    rec: Any  # Recorder：记事件、读折叠出来的状态
    eyes: Any  # dfy.look.Eyes；没接为 None
    web: Any  # dfy.web.Web：搜网上、看网页，用身体的 key；没接为 None
    senses: Any  # dfy.senses.Senses：外来内容过遮挡
    judge: Any  # dfy.core.judge.Judge：判断接口（群里的图先分类，11-28）

    @property
    def state(self) -> Any: ...

    def persona(self) -> str: ...  # 看图时用的人格前缀

    def pull(self) -> None: ...  # 把收件箱里已经到了的消息收进未读（不推手机震：正要看）

    def label(self, name: str) -> str: ...  # 一项活动的说法（列"做过的事"用）

    toolbox: Any  # 这一段会话的 Toolbox

    outside: Any  # dfy.tools.external.Outside：这一段会话里在插件上看到哪了（没接插件为 None）

    def send_picture(self, text: str, picture: dict, app: str = "") -> None: ...  # 收藏的图跟在这一轮的话后面当附件发

    # 「聊天·说」：经聊天软件发给他的几段；reply 是回的哪一条（聊天软件上的编号），app 是那条所在的软件
    def message_him(self, parts: list[str], reply: str = "", app: str = "") -> None: ...

    def diary_day(self) -> date: ...  # 当前日记归属的生活日

    crowd: Any  # dfy.organs.crowd.Crowd：群消息、群图片和认识的人
    helper: Any  # 子代理；未配置时为 None
    more_of: int | None  # 本次「接着读」取出的上一条结果

    images_dir: Any  # 身体的图片目录（他发的图在这里，网上的在 images/web）
    write_boards: bool  # 拼的图存不存盘：回放为 False，只算名字（glance.render 的 write）

    creation: Any  # 创作请求的调度和结果交付（dfy/organs/creation.py）
    painter: Any  # dfy.paint.Painter：画画（draw）；没接为 None

    composer: Any  # dfy.compose.Composer：作曲（compose）；没接为 None

    animator: Any  # dfy.animate.Animator：让一张图动起来（animate）；没接为 None

    ear: Any  # dfy.ear.Ear：替她听（listen）；没接为 None

    asking: tuple  # 这一轮是哪几个群里的话叫起来的：((channel, 名字), ...)，draw、compose、animate 按它算群里的冷却

    reactor: Any  # 给他的一条私信加表情回应：reactor(platform_id, emoji)，失败抛 SendError；没接为 None

    unsender: Any  # 撤回她自己发的一句：unsender(platform_ids, channel=群)，失败抛 SendError；没接为 None

    poker: Any  # 在 QQ 上戳一戳：poker(user_id=对方, channel=群)，私聊不传参；失败抛 SendError；没接为 None

    hearer: Any  # 「群·听」：hearer(群, 消息编号, 那条语音怎么取) → 听成了 {text, voice}，没听成 {error, voice（下载下来了才有）}，
    #   软件没连上、超时抛 SendError；没接为 None

    avatar: Any  # 「群·看头像」：avatar(用户 ID, 群) → 存好的那张图；取不到抛 SendError；没接为 None

    face: Any  # 当面那个器官（dfy/organs/face.py）：place 告诉各台她到了哪台、poses 那台认的动作、pose 做动作、point 框一块

    sight: Any  # 眼睛（dfy/organs/eyes.py）：can_point 她这会儿框不框得了一块（不能是原因）


@dataclass(frozen=True)
class Result:
    """带图的工具结果。images 每项是 {"file", "type"}：身体图片目录 images/web 里的文件名和格式。"""
    text: str
    images: tuple[dict, ...] = ()


@dataclass(frozen=True)
class Tool:
    name: str
    describe: str  # 第一人称："我能……"
    params: dict  # JSON Schema（type: object）
    label: str  # 监视器"在干什么"的说法
    when: str = AWAKE  # awake / night / any
    run: Callable[[Hands, dict], "str | Result"] | None = None  # 返回进会话的结果文字（带图的返回 Result）
    numbered: frozenset[str] = frozenset()  # 编号类参数（integer）：写成 "#12" / "12" 的字符串也认
    # 只在大睡那次整理时（night）能用的工具，平时调了怎么办：给了就不拒，交给它（改记忆的那几个：记成留到那时的，那时落定，11-13）
    defer: Callable[[Hands, dict], str] | None = None
    # 随时能调的工具里，哪些调用只在大睡那次整理时做（按参数看：revise 改长期记忆、人格）；平时照 defer 办，没有 defer 就拒
    night_if: Callable[[dict], bool] | None = None
    # 算不算做事：逛、工作室、画画、作曲、听、托帮手办事算；沟通（看手机、看群、说话、
    # 发东西）、想起来（翻档案、改记忆）、下棋、去哪台、歇和睡不算。算做事的记进 action_start 的 work
    work: bool = False
    # 外面的工具自己声明的、名片上怎么摆（她在 tools.toml 里写的）：block 归进哪一块、do 这种做法叫什么、
    # kind 哪一类、card 名片上那一句。没声明是 None，照名字自己成一块（dfy/core/cards.py）
    placed: dict | None = None

    def __post_init__(self):
        # 这些都是写代码时的错，构造时就炸，别等它调用时才发现
        if not _NAME.fullmatch(self.name):
            raise ValueError(f"工具名不合法：{self.name!r}")
        if self.when not in _WHENS:
            raise ValueError(f"工具 {self.name} 的 when 不认识：{self.when!r}")
        if self.params.get("type") != "object":
            raise ValueError(f"工具 {self.name} 的参数 schema 必须是 object")
        if self.run is None:
            raise ValueError(f"工具 {self.name} 没有 run")
        props = self.params.get("properties") or {}
        bad = [k for k in self.numbered if (props.get(k) or {}).get("type") != "integer"]
        if bad:
            raise ValueError(f"工具 {self.name} 的编号参数要是 integer：{bad}")


class Toolbox:
    def __init__(self, tools: Iterable[Tool]):
        self._tools: dict[str, Tool] = {}
        for t in tools:
            if t.name in self._tools:
                raise ValueError(f"工具重名：{t.name}")
            self._tools[t.name] = t

    def schemas(self) -> list[dict]:
        """按登记顺序给出 tools 列表；同一个 Toolbox 每次给的都一样（缓存要前缀一致）。"""
        return [
            {"type": "function",
             "function": {"name": t.name, "description": t.describe, "parameters": t.params}}
            for t in self._tools.values()
        ]

    def label(self, name: str) -> str:
        """监视器按工具名查说法；不认识的就直接显示名字。"""
        t = self._tools.get(name)
        return t.label if t else name

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def works(self, name: str) -> bool:
        """这个工具算不算做事；不认识的不算。"""
        t = self._tools.get(name)
        return t is not None and t.work

    def tools(self) -> tuple[Tool, ...]:
        """按登记顺序的全部工具（拼下一段会话的列表用）。"""
        return tuple(self._tools.values())

    def refusal(self, name: str, raw_args: str | None, *, night: bool) -> str | None:
        """这次调用做不做得了：做不了返回照实的说明（和 call 拒绝时一样），做得了为 None。不执行、不记事件。
        night：大睡那次整理（只在那时能做的工具这时才做）。"""
        return self._prepare(name, raw_args, night=night)[1]

    def _prepare(self, name: str, raw_args: str | None, *, night: bool) -> tuple[dict | None, str | None]:
        """（解析好的参数，做不了的说明）。先看工具在不在、时机对不对，再看参数。"""
        tool = self._tools.get(name)
        if tool is None:
            return None, f"没有叫 {name} 的工具。"
        if tool.when == NIGHT and not night and tool.defer is None:
            return None, f"{name} 没做：这个只在大睡那次整理时做。"
        if tool.when == AWAKE and night:
            return None, f"{name} 没做：正在做大睡那次整理，这个整理完再做。"
        try:
            args = json.loads(raw_args) if raw_args and raw_args.strip() else {}
        except json.JSONDecodeError as e:
            return None, f"{name} 没做：参数不是合法的 JSON（{e.msg}）：{raw_args!r}"
        if not isinstance(args, dict):
            return None, f"{name} 没做：参数应该是一个对象，收到的是 {raw_args!r}"
        args = _seqs_as_int(tool, args)
        try:
            check_args(tool.params, args)
        except BadParams as e:
            return None, f"{name} 没做：{e}"
        return args, None

    def call(self, hands: Any, name: str, raw_args: str | None, *, night: bool) -> "str | Result":
        """执行一次工具调用。它那边的错（名字、参数、时机、处境，见 refusal）都返回照实的说明，不抛异常。"""
        args, why = self._prepare(name, raw_args, night=night)
        if why is not None:
            return why
        tool = self._tools[name]
        try:
            if not night and (tool.when == NIGHT or (tool.night_if is not None and tool.night_if(args))):
                if tool.defer is None:
                    return f"{name} 没做：这个只在大睡那次整理时做。"
                return tool.defer(hands, args)  # 平时调了只在大睡那次整理时做的：记下来，那时落定
            return tool.run(hands, args)
        except Exception as e:
            # 系统边界：工具自己出错不能让身体跟着倒，但要留日志，并把事实告诉它
            log.warning("工具 %s 执行出错", name, exc_info=True)
            return f"{name} 没做成：{type(e).__name__}: {e}"


def _seqs_as_int(tool: Tool, args: dict) -> dict:
    """编号参数写成了 "#12" / "12"（看到的编号就是这么写的）：当成 12，不白白多拒一轮。只认 tool.numbered 那几个。"""
    out = dict(args)
    for k in tool.numbered:
        v = args.get(k)
        if isinstance(v, str) and (m := _SEQ.fullmatch(v.strip())):
            out[k] = int(m.group(1))
    return out


def cut(s: str, limit: int) -> str:
    """截到 limit 字，截了就接个省略号。"""
    return s if len(s) <= limit else s[:limit] + "…"


def seq_of(raw) -> int | None:
    """一个编号：12、"12"、"#12" 都认。认不出为 None。"""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    m = _SEQ.fullmatch(str(raw).strip())
    return int(m.group(1)) if m else None
