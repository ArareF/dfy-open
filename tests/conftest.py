from datetime import datetime

import pytest

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.devices import Signals, received
from dfy.events import EventLog
from dfy.groups import GroupBox
from dfy.inbox import Inbox
from dfy.simworld import PET_DEVICE, FakeAgent, FakeClient, FakeWorld, echoes, local
from dfy.wiring import build_awake

# 2026-10-24 是周六
DAY = datetime(2026, 10, 24, tzinfo=config.LIFE_TZ)
SEEDED = datetime(2026, 1, 1, tzinfo=config.LIFE_TZ)  # 模拟环境里客户端连上的那一刻（开机前很早就连着了）


def seed_client(log: EventLog, device: str = PET_DEVICE, there: bool = True) -> None:
    """她的正文只从客户端出：在空档案里记好"这台客户端连着、他在它前面、她在这台上"（记在很早以前的 SEEDED，
    有的测试会往档案里补比开始更早的事）。直接造 Core 的测试另给 pet=FakeClient()、signals=Signals(inbox.wake)。"""
    got = received(SEEDED)
    log.append(SEEDED, ev.DEVICE, {"name": device, "on": True, "why": "connect", "received": got})
    log.append(SEEDED, ev.PRESENCE, {"device": device, "on": True, "why": "signal", "received": got})
    if there:
        log.append(SEEDED, ev.MOVE, {"to": device, "why": "go_to"})


class AwakeRig:
    """一套模拟环境：模拟时钟 + 假模型（FakeAgent）+ 事件表 + 身体（清醒期，Awake）。agent 的参数原样给 FakeAgent。"""

    def __init__(self, start: datetime, arrivals=(), db=":memory:", sender=None, typing=None,
                 persona=lambda: "我是测试用的它。", jev_down=(), images_dir=config.IMAGES_DIR, plugins=None, groups=(),
                 checker=None, painter=None, composer=None, ear=None, animator=None, client=True, hearer=None,
                 there=True, media_async=True, **agent):
        self.clock = SimClock(start)
        self.agent = FakeAgent(self.clock, **agent)
        self.world = FakeWorld(self.clock, jev_down=list(jev_down), agent=self.agent)
        self.checker = checker  # 接夜里的校对员：给假校对员要说的几条 findings（空列表 = 接了但没话）；None = 不接
        if checker is not None:
            self.world.check_says = list(checker)
        self.log = EventLog(db)
        self.inbox = Inbox(list(arrivals))
        self.groups = GroupBox(self.inbox.wake, list(groups))
        self.persona = persona
        self.sender, self.typing = sender, typing
        self.images_dir = images_dir
        self.plugins = plugins
        self.media_async = media_async
        self.painter = painter  # 画画（dfy/paint.Painter，接假的 OpenAI）；None = 不接
        self.composer = composer  # 作曲（dfy/compose.Composer，接假的谷歌）；None = 不接
        self.ear = ear  # 耳朵（dfy/ear.Ear，接假的谷歌）；None = 不接
        self.animator = animator  # 让图动起来（dfy/animate.Animator 或替身）；None = 不接
        self.hearer = hearer  # 「群·听」经手机取群里的语音（替身）；None = 不接
        # 客户端（她的正文只从客户端出）：默认接一台假的「书房电脑」，他在电脑前、她在那台上（开机前就记好），
        # 正文在那台说出口，放完就回"说了"；client=False 是一台客户端都没有（正文说不出去）；
        # there=False 是她在自己这边（测做事的工具时用：在那台上去做事会回自己这边，回话开头多一句）
        self.signals = Signals(self.inbox.wake) if client else None
        self.client = FakeClient(echoes(self.signals, self.clock, PET_DEVICE)) if client else None
        if client and not self.log.last():
            seed_client(self.log, there=there)
        self.awake = self.build()

    def build(self):
        """在同一份事件表、同一个收件箱上接一个新身体（测重启）。"""
        return build_awake(self.log, self.clock, deepseek_key="test", openrouter_key="test",
                           transport=self.world.transport(), inbox=self.inbox, persona=self.persona,
                           sender=self.sender, typing=self.typing, images_dir=self.images_dir, plugins=self.plugins,
                           groups=self.groups, anthropic_key="test" if self.checker is not None else "",
                           night_check=self.checker is not None,
                           painter=self.painter, composer=self.composer, ear=self.ear, animator=self.animator,
                           media_async=self.media_async,
                           hearer=self.hearer,
                           signals=self.signals, pet=self.client)

    def events(self, kind=None):
        return [e for e in self.log.all() if kind is None or e.kind == kind]


@pytest.fixture(autouse=True)
def only_studio_writes(monkeypatch):
    """测试里对外写只开工作室那几样：线上给她开了哪几样动手的（config.PLUGIN_WRITE_ALLOWED）不影响测试，
    要开的测试自己开。"""
    monkeypatch.setattr(config, "PLUGIN_WRITE_ALLOWED",
                        tuple(p for p in config.PLUGIN_WRITE_ALLOWED if p.startswith("studio.")))


@pytest.fixture
def awake_at():
    rigs = []

    def make(hhmm="06:50", **kw):
        rig = AwakeRig(local(DAY, hhmm), **kw)
        rigs.append(rig)
        return rig

    yield make
    for r in rigs:
        r.log.close()


class SaidAll:
    """判断接口的替身：他每一阵都说完了（私信当场交给她；11-18 起私信先等他说完，dfy/organs/phone.py）。
    给不是在测"等他说完"的那些测试用，免得没接判断接口时私信都晚 config.DM_SETTLE。"""

    def finished(self, new, before=""):
        return True


def said_all(life):
    """只把判断接口的"他说完了吗"换成总是说完了（私信当场交给她），别的题照旧：判危机、旁白、思考里写好没说
    都走同一个判断接口（dfy/core/judge.py），整个换掉会少了那几题。返回 life。"""
    life.judge.finished = lambda new, before="": True
    return life
