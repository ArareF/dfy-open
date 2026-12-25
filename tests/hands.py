"""直接调内在工具的测试用的"手"：一份事件表 + 模拟时钟 + Recorder，不接模型。"""

import json
from datetime import datetime

from dfy.core.life import default_toolbox
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.recorder import Recorder

BOX = default_toolbox()


class Hands:
    def __init__(self, now: datetime):
        self.log = EventLog(":memory:")
        self.clock = SimClock(now)
        self.rec = Recorder(self.log, self.clock)
        self.toolbox = BOX
        self.outside = None
        self.web = None  # 搜网上、看网页；测试里换成假的
        self.senses = None  # 外来内容过遮挡；测试里换成假的
        self.checker = None  # 夜里的校对员（dfy/nightcheck.py）：没接

    @property
    def state(self):
        return self.rec.state

    def label(self, name: str) -> str:
        return BOX.label(name)

    def seed(self, at: datetime, kind: str, payload: dict):
        """往事件表里补一条过去的事。"""
        e = self.log.append(at, kind, payload)
        self.rec.sync()
        return e

    def call(self, name: str, night: bool = False, **args) -> str:
        return BOX.call(self, name, json.dumps(args, ensure_ascii=False), night=night)
