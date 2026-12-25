"""器官：身体的一样感官或手脚。

内核（dfy/core/life.py 的主循环）不认识具体的器官，只在固定的几步上问每一个：

    reset()        一段会话开始、结束：攒着的从头来
    boot()         启动：上次关机时开着的，照实记成停了
    tools()        这一段会话它交给她的工具（没接上、用不着的时候是空的）
    session()      新的一段会话开始：这一段里不变的东西定下来
    shutdown(now)  要关机了：手上的停下、还没记的落盘
    next_at()      它自己那条路上下一次有事的时间（信箱里下一条几点到）；没有是 None
    sense(now)     每一圈：它自己那条路上到了的记成事件，该告诉她的放进队列
    signal(now, sig)  通道报来的一个信号是不是它的；是就记事件、攒着，返回 True
    settle(now)    每一圈、她要想之前：她的处境变了（睡下、歇下、换了地方），该停的停
    view(now, taken)  她要想一轮了：taken 是这一轮真给到她的那几条；这一轮要回应的（她看到了的敲门）记下；
                   要给她的东西平时就放进队列（图跟着那一条，dfy/kernel/stimuli.py）
    turn_done(said)  这一轮做完了（said：正文有没有话）

器官要告诉她一件事就往队列里放（self.queue、self.tell、self.offer），要记事件用 self.rec；她的处境问 self.here()。
现在有手机（phone.py）、群（crowd.py）、眼睛（eyes.py）、帮手（aide.py）、他的门（door.py）、当面（face.py）、创作（creation.py）、工作室消息（studio.py）和各家推荐（picks.py）。
"""

from datetime import datetime


class Organ:
    name = ""

    def __init__(self, core):
        self.core = core  # 身体的主循环（dfy/core/life.py 的 Core）
        self.clock = core.clock
        self.images_dir = core.images_dir

    @property
    def rec(self):
        return self.core.rec

    @property
    def state(self):
        return self.core.rec.state

    @property
    def senses(self):
        return self.core.senses

    @property
    def queue(self):
        """推给她的事排成的那条队列（dfy/kernel/stimuli.py）。"""
        return self.core._q

    @property
    def pet(self):
        """桌宠通道；没接是 None。"""
        return self.core._pet

    def here(self) -> bool:
        """她在：做事或歇着（不在睡、不在整理、没病着）。"""
        return self.core.doing().here

    def away(self) -> bool:
        """她不在：睡着、病着。"""
        return self.core.doing().away

    def tell(self, now: datetime, text: str, wakes: bool, kind: str = "") -> None:
        """告诉她一件事：wakes 是叫她（歇着也叫起来），不然跟着下一条刺激给。睡着、整理时怎么办查在场那张表。"""
        self.core._tell(now, text, wakes, kind)

    def offer(self, text: str, level, kind: str = "", *, group: tuple[str, str] | None = None,
              images=(), cue: str = "") -> bool:
        """外面来的一件事交给队列，怎么办查在场那张表（dfy/core/presence.py）；返回排上没有。images 是跟着它的图。"""
        return self.core._offer(text, level, kind, group=group, images=images, cue=cue)

    def tools(self) -> tuple:
        return ()

    def reset(self) -> None:
        pass

    def boot(self) -> None:
        pass

    def session(self) -> None:
        pass

    def shutdown(self, now: datetime) -> None:
        pass

    def next_at(self) -> datetime | None:
        return None

    def sense(self, now: datetime) -> None:
        pass

    def turn_done(self, said: bool) -> None:
        pass

    def signal(self, now: datetime, sig) -> bool:
        return False

    def settle(self, now: datetime) -> None:
        pass

    def view(self, now: datetime, taken=()) -> None:
        pass
