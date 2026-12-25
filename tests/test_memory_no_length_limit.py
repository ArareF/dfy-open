"""新身体的记忆不因固定字数上限拒绝写入。"""

from dfy import memdoc
from dfy import events as ev
from dfy.simworld import local

from .conftest import DAY
from .hands import Hands

# 取消字数上限之前的值
FORMER_TODAY, FORMER_LONGTERM, FORMER_LEARNED = 3000, 6000, 4000
FORMER_DIARY, FORMER_AGREEMENT = 2000, 200


def test_memory_and_diary_can_exceed_former_limits():
    h = Hands(local(DAY, "23:30"))
    h.seed(local(DAY, "23:29"), ev.NIGHT, {"op": "start", "asleep_until": local(DAY, "07:30", 1).isoformat(), "since_seq": 0})
    for name, doc, size in (("revise", "长期记忆", FORMER_LONGTERM),
                            ("revise", "学到的", FORMER_LEARNED),
                            ("write_diary", "", FORMER_DIARY)):
        text = "字" * (size + 1)
        args = {"text": text} if name == "write_diary" else {"doc": doc, "add": [{"text": text}]}
        assert "没做" not in h.call(name, night=True, **args)
    assert len(memdoc.plain(h.state.longterm)) == FORMER_LONGTERM + 1
    assert len(memdoc.plain(h.state.learned)) == FORMER_LEARNED + 1
    assert len(h.state.diaries[-1].text) == FORMER_DIARY + 1
    h.log.close()


def test_agreement_can_exceed_former_limit():
    h = Hands(local(DAY, "10:00"))
    text = "约" * (FORMER_AGREEMENT + 1)
    assert "记下了约定" in h.call("ledger", op="add", text=text, due="2026-10-25")
    assert h.state.agreements[-1].text == text
    result = "果" * (FORMER_AGREEMENT + 1)
    assert "有结果了" in h.call("ledger", op="done", which="约约约", result=result)
    assert h.state.settled[-1][2] == result
    h.log.close()


def test_today_can_exceed_former_limit():
    h = Hands(local(DAY, "10:00"))
    h.seed(local(DAY, "09:59"), ev.ACT, {"act": "tidy", "why": "self"})  # 今日已经发生在整理时记
    text = "字" * (FORMER_TODAY + 1)
    assert "写好了" in h.call("write_today", add=[text])
    assert h.state.today[0].text == text
    h.log.close()
