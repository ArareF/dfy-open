"""在场：她此刻在干什么，这时候来的事怎么办（框架图"她能做的"一组）。

她只在四样里：做事、歇、睡、整理（还有一样不是她选的：病了）。来的事分两级（dfy/kernel/stimuli.py 的 Level）：
- 附带（ALONG）：回执、身体信号变了这些，自己不叫她，跟着下一份一起给。
- 普通（PLAIN）：私信、群里叫她、当面说的、工具的动静……
没有"叫醒级"和"危机级"：歇着本来就能被打断，睡着、整理、病着时普通的事攒着。旧档案里记成 ring / jolt 的读成普通的。

这个文件是唯一的地方：来了事怎么办问 fate()，器官问她在不在（Doing 的 here、away），别各自拼"睡着没有""在歇吗"。
"""

from enum import Enum

from ..kernel.stimuli import Level


class Doing(str, Enum):
    WORK = "做事"
    REST = "歇"
    SLEEP = "睡"
    TIDY = "整理"
    SICK = "病了"  # 不是她能选的：判断接口判出她靠自己已经拉不回正常的数，身体强制停下，等他介入（框架图"判断模型和病了"）

    @property
    def here(self) -> bool:
        """她在：做事（包括醒着安静待着）或歇着。他当面说的直接听见，正在聊时他的话直接读给她。"""
        return self in (Doing.WORK, Doing.REST)

    @property
    def away(self) -> bool:
        """她不在：睡着、病着。普通的事攒到她醒来、放开再给，手机不震，群里不判谁在跟她说话。"""
        return self in (Doing.SLEEP, Doing.SICK)


class Fate(str, Enum):
    WAKE = "wake"  # 把她叫起来（歇着），然后给
    QUEUE = "queue"  # 排着，按先后一份一份给；她回到做事时再给
    ALONG = "along"  # 不叫她，跟着下一份一起给


# 在场 × 级别。
TABLE: dict[Doing, dict[Level, Fate]] = {
    Doing.WORK: {Level.ALONG: Fate.ALONG, Level.PLAIN: Fate.QUEUE},
    Doing.REST: {Level.ALONG: Fate.ALONG, Level.PLAIN: Fate.WAKE},
    Doing.SLEEP: {Level.ALONG: Fate.ALONG, Level.PLAIN: Fate.QUEUE},
    Doing.TIDY: {Level.ALONG: Fate.ALONG, Level.PLAIN: Fate.QUEUE},
    Doing.SICK: {Level.ALONG: Fate.ALONG, Level.PLAIN: Fate.QUEUE},
}


def fate(doing: Doing, level: Level) -> Fate:
    """来了一件事怎么办。"""
    return TABLE[doing][level]
