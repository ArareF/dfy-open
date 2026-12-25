"""里层的核心工具：看手机（经用工具「聊天·看手机」调到）。身体那一侧用一只假手代替。
歇、睡、多想一会儿、等由她手上那张表接管了（rest / sleep 的测试在 tests/test_core_loop.py、tests/test_core_life.py）。"""

import pytest

from dfy import events as ev
from dfy.core.life import default_toolbox
from dfy.clock import SimClock
from dfy.events import EventLog
from dfy.llm import LLMError
from dfy.recorder import Recorder
from dfy.simworld import local
from dfy.tools.phone import NOTHING

from .conftest import DAY


class Eyes:
    def __init__(self, broken=False):
        self.broken = broken
        self.looked = []

    def look(self, image, *, deadline=None):
        self.looked.append(image["file"])
        if self.broken:
            raise LLMError("看图超时")
        return "一只橘猫"


class Hands:
    def __init__(self, eyes=None, at="14:32"):
        self.clock = SimClock(local(DAY, at))
        self.log = EventLog(":memory:")
        self.rec = Recorder(self.log, self.clock)
        self.eyes = eyes
        self.did = []

    @property
    def state(self):
        return self.rec.state

    def persona(self):
        return "我是它。"

    def pull(self):
        self.did.append("pull")

    def message(self, text, images=()):
        self.rec(ev.MESSAGE_IN, {"text": text, "sender": "他", "images": list(images)})


BOX = default_toolbox()


def call(hands, name, args="{}"):
    return BOX.call(hands, name, args, night=False)


def test_tools_fixed_and_first_person():
    names = [s["function"]["name"] for s in BOX.schemas()]
    assert names == ["look_at_phone", "react_to_message", "message_him", "unsend", "poke", "write_today",
                     "write_diary", "recall", "read_day", "ledger", "revise",
                     "web_search", "web_fetch", "more"]
    # 记忆工具直接给出写法，其他工具用第一人称说明能力。
    writing = {"write_today": "把上次整理", "write_diary": "写今天的日记",
               "ledger": "记下和查看我的约定", "revise": "一条条增删修改我带着的记忆"}
    for tool in BOX.tools():
        assert tool.describe.startswith(writing.get(tool.name, "我能"))


def test_look_nothing():
    h = Hands()
    assert call(h, "look_at_phone") == NOTHING
    assert h.did == ["pull"]  # 先把收件箱里已经到了的收进未读
    assert not [e for e in h.log.all() if e.kind == ev.READ]


def test_look_reads_all_and_marks_read():
    h = Hands()
    h.message("今晚吃什么")
    h.message("在吗\n第二行")
    out = call(h, "look_at_phone")
    seqs = [e.seq for e in h.log.all() if e.kind == ev.MESSAGE_IN]
    assert out == "14:32 他：今晚吃什么\n14:32 他：在吗\n第二行"  # 不带编号（11-27）
    read = [e for e in h.log.all() if e.kind == ev.READ]
    assert read[0].payload == {"seqs": seqs, "by": "look_at_phone"}
    assert h.state.unread == ()


def test_look_sees_pictures():
    eyes = Eyes()
    h = Hands(eyes)
    h.message("（发了2张图片）", [{"file": "a.png", "type": "image/png"}, {"type": "image/png"}])
    out = call(h, "look_at_phone")
    assert "（图里是：一只橘猫）" in out and "（这张图没下载下来，看不到）" in out
    looks = [e.payload for e in h.log.all() if e.kind == ev.LOOK]
    assert looks[0]["seen"] == "一只橘猫" and looks[1]["fact"] == "这张图没下载下来，看不到"
    assert eyes.looked == ["a.png"]


@pytest.mark.parametrize("eyes, fact", [(None, "这张图看不到"), (Eyes(broken=True), "想看这张图，没看成")])
def test_look_pictures_told_honestly(eyes, fact):
    h = Hands(eyes)
    h.message("看", [{"file": "a.png", "type": "image/png"}])
    assert f"（{fact}）" in call(h, "look_at_phone")
    if eyes is not None:
        assert any(e.kind == ev.ERROR and e.payload["where"] == "look" for e in h.log.all())


def test_awake_tools_refused_at_night():
    h = Hands()
    assert "整理完再做" in BOX.call(h, "look_at_phone", "", night=True)
