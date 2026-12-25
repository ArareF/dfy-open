"""翻档案的初筛（第 9 节，dfy/recall.py）：按词重合挑出最像的几句，带前后文。
recall 工具本身见 tests/test_night.py。"""

from dfy import config
from dfy import events as ev
from dfy.recall import Passage, archive_lines, candidates, grams
from dfy.simworld import local
from dfy.state import DRAFT_WHO, Line

from .conftest import DAY


def test_grams_split_chinese_into_pairs_and_keep_english_words():
    assert grams("加班吗") == {"加班", "班吗"}
    assert grams("看 HN 了") == {"hn"}
    assert grams("今天，加班") == {"今天", "加班"}


def test_candidates_favor_rare_overlap_and_carry_context(monkeypatch):
    monkeypatch.setattr(config, "RECALL_HITS", 1)
    monkeypatch.setattr(config, "RECALL_CONTEXT", 1)
    t = local(DAY, "10:00")
    texts = ["你吃了吗", "今天要加班", "好的", "你睡了吗", "你在吗", "嗯"]
    lines = [Passage(i, Line(t, "他", x)) for i, x in enumerate(texts, 1)]
    # "你""吗"到处都有，"加班"只有一句：挑中的是加班那句，连着前后各一句
    got = candidates(lines, "你还记得加班吗")
    assert [p.line.text for p in got] == ["你吃了吗", "今天要加班", "好的"]
    assert candidates(lines, "完全无关的话") == []
    assert candidates(lines, "加班", exclude=[2]) == []


def test_archive_lines_include_old_drafts_but_not_failed_sends():
    """旧身体的草稿（旧档案里的 draft）照样翻得到。"""
    t = local(DAY, "10:00")
    events = [ev.Event(1, t, None, ev.MESSAGE_IN, False, {"text": "早"}),
              ev.Event(2, t, None, ev.MESSAGE_OUT, False, {"text": "没发出去", "failed": "断了"}),
              ev.Event(3, t, None, ev.DRAFT, True, {"text": "聊了加班"})]
    assert [(p.seq, p.line.who) for p in archive_lines(events)] == [(1, "他"), (3, DRAFT_WHO)]
