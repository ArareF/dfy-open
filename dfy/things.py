"""信息卡：来源、原话、实际给过的、她说的话、打的字、想做的事、用掉的。"""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Place:
    id: str
    software: str
    kind: str
    name: str

    @property
    def label(self) -> str:
        """她看到的叫法。"""
        return " ".join(filter(None, (self.software, self.kind, self.name)))


@dataclass(frozen=True)
class Arrived:
    id: str
    source_id: str
    place: Place
    who: str
    started: float
    ended: float
    text: str
    images: tuple[str, ...] = ()  # data/files 里的文件名
    reply_to: str = ""
    directed: bool = True
    mark: Literal["unseen", "notified", "seen"] = "unseen"
    blocked: bool = False  # 模型不收，换成了“有一段看不了”
    checked: bool = False  # 查过有没有藏着指令，有的已经划掉
    speech: str = ""  # 人说的原话，不含画面、听感和状态描述
    device: str = ""  # 当面打字、按住说话来自哪台，回复和重启补发沿用这台。自动收音的空着，回到她在的那台
    revision: int = 0  # 编辑后递增，旧检查和旧一轮不能覆盖新内容


@dataclass(frozen=True)
class Given:
    item: Arrived
    mode: Literal["original", "notice"] = "original"
    notice: str = ""


@dataclass(frozen=True)
class Say:
    text: str


@dataclass(frozen=True)
class Type:
    where: str
    text: str


@dataclass(frozen=True)
class Want:
    want: str


@dataclass(frozen=True)
class Send:
    want: str
    text: str


@dataclass(frozen=True)
class Sleep:
    pass


@dataclass(frozen=True)
class Tidy:
    pass


Action = Say | Type | Want | Send | Sleep | Tidy
ACTIONS = {"say": Say, "type": Type, "do": Want, "send": Send, "sleep": Sleep, "tidy": Tidy}


@dataclass(frozen=True)
class Turn:
    actions: tuple[Action, ...] = ()


@dataclass(frozen=True)
class Spoken:
    text: str
    started: float
    ended: float


@dataclass(frozen=True)
class Delivery:
    id: str
    session: str
    action: Action
    given: tuple[Given, ...]


@dataclass(frozen=True)
class Spent:
    given: tuple[Given, ...]
    turn: Turn
    usage: dict
    read_chars: int
    write_chars: int
    elapsed: float
    context_tokens: int  # 眼前这段会话有多长


class Unavailable(Exception):
    """没连上，或者没回完整。"""


class Unreadable(Unavailable):
    """连上了，那边说送去的东西读不了，再送一遍也一样。"""


class Refused(Exception):
    """没发出去，里面写着为什么，直接给她看。"""


class Withheld(Refused):
    """查私事没让发。马上告诉她，好换个说法。"""


class Rejected(Exception):
    """模型明确不收内容。"""
