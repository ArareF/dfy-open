"""记忆分成几层：长期记忆、学到的、日记、约定。

覆盖：三个新工具的规矩（一条条加改删、删要写理由、什么时候能改）、旧的整段文本切成条目、系统提示的顺序与"只带最近那篇日记"
（dfy/core/brief.py）、开新的一段时提快到的约定、整理时能改学到的并开新的一段带着、大睡醒来前那次整理的材料、
一次性迁移（按页分、截断、只做一次、出错一条不留、第一次醒来说一次）、旧事件照样折叠。
"""

import threading
from datetime import date

import pytest

from dfy import config, layers, memdoc
from dfy import events as ev
from dfy.core import brief
from dfy.events import EventLog
from dfy.simworld import local
from dfy.state import fold
from dfy.tools import night as nighttools
from dfy.tools.time import life_day

from .conftest import DAY, AwakeRig
from .hands import Hands
from .test_rest import scripted


def first(events, kind, pred=lambda e: True, after=0):
    return next(e for e in events if e.kind == kind and e.seq > after and pred(e))


def night_start(h, when):
    """让它处在大睡醒来前那次整理里（act tidy why=big；工具按状态判断这会儿能不能改，调的时候填 night=True）。"""
    return h.seed(when, ev.ACT, {"act": "tidy", "why": "big"})


# ---- 三个工具 ----

def test_revise_memory_adds_edits_and_drops_with_reasons():
    # 一条条改：删要写为什么，编号不复用，记下这次做了什么
    h = Hands(local(DAY, "23:30"))
    assert "什么也没写" in h.call("revise", doc="长期记忆", night=True, add=[{"text": "  "}])
    # 醒着想到了：不改，记成给大睡那次的（11-13 白天提出、整理时落定）；找不到那一条这类当场就说
    assert h.call("revise", doc="长期记忆", add=[{"text": "他最近一直加班。"}]) == memdoc.LATER
    assert "没有写着「出差」的一条" in h.call("revise", doc="长期记忆", drop=[{"which": "出差", "why": "过时了"}])
    assert [(x["tool"], x["about"]) for x in h.state.tonight] == [("revise", "长期记忆")]
    assert h.state.longterm is None or not any("加班" in x.text for x in h.state.longterm.items)
    assert "白天想改、留到现在落定的" in nighttools.later_text(h.state.tonight) and "他最近一直加班" in nighttools.later_text(h.state.tonight)
    assert h.state.longterm is None
    said = h.call("revise", doc="长期记忆", night=True, add=[{"text": "他最近一直加班。"}, {"text": "他养了猫。"}])
    assert said == "改好了长期记忆：加了 2 条，现在一共 2 条。醒来后用这一版。"
    # 改、删哪一条写那条里的一段原话（11-27 起不写编号）：对上好几条不猜，列出来
    said = h.call("revise", doc="长期记忆", night=True, drop=[{"which": "他", "why": "过时了"}])
    assert said.startswith("revise 没做：写着「他」的有 2 条") and "- 他养了猫。" in said and "[" not in said
    said = h.call("revise", doc="长期记忆", night=True, drop=[{"which": "加班"}], edit=[{"which": "养了猫", "text": "他养了两只猫。"}])
    assert said == "revise 没做：删「他最近一直加班。」那条要写为什么。"
    h.call("revise", doc="长期记忆", night=True, drop=[{"which": "加班", "why": "换工作了，不加班了"}],
           edit=[{"which": "养了猫", "text": "他养了两只猫。"}], add=[{"text": "他换了个工作。"}])
    assert memdoc.plain(h.state.longterm) == "他养了两只猫。\n他换了个工作。"
    assert [x.id for x in h.state.longterm.items] == [2, 3]
    assert "没有写着「加班」的一条" in h.call("revise", doc="长期记忆", night=True, edit=[{"which": "加班", "text": "又加班了"}])
    last = [e for e in h.log.all() if e.kind == ev.MEMORY][-1].payload
    assert last["text"] == "他养了两只猫。\n他换了个工作。"
    assert last["ops"] == {"add": [{"id": 3, "section": "", "text": "他换了个工作。"}],
                           "edit": [{"id": 2, "text": "他养了两只猫。", "was": "他养了猫。"}],
                           "drop": [{"id": 1, "text": "他最近一直加班。", "why": "换工作了，不加班了"}]}
    assert fold(h.log.all()) == h.state
    h.log.close()


def test_old_whole_text_is_cut_into_items():
    # 11-03 以前整段替换的事件：折叠时按行切，# 开头的是小节；在上面接着改，编号接着往下数
    h = Hands(local(DAY, "23:30"))
    h.seed(local(DAY, "22:00"), ev.MEMORY, {"part": "learned", "text": "## 词\n\n- 鱼八股\n- 真假\n\n## 地方\n\n- 万世桥"})
    assert memdoc.numbered(h.state.learned) == "## 词\n\n- [1] 鱼八股\n- [2] 真假\n\n## 地方\n\n- [3] 万世桥"
    night_start(h, local(DAY, "23:29"))
    h.call("revise", doc="学到的", night=True, add=[{"section": "词", "text": "- 沙汰"}, {"section": "工具", "text": "- deno"}],
           drop=[{"which": "万世桥", "why": "走过了，没什么要记的"}])
    assert memdoc.plain(h.state.learned) == "## 词\n\n- 鱼八股\n- 真假\n- 沙汰\n\n## 工具\n\n- deno"
    assert [x.id for x in h.state.learned.items] == [1, 2, 4, 5]
    assert fold(h.log.all()) == h.state
    h.log.close()


def test_revise_learned_only_while_tidying():
    # 学到的：整理时（她自己调 tidy 那次、大睡醒来前那次都算）真的改，醒着调了记成给大睡那次的
    h = Hands(local(DAY, "10:00"))
    assert h.call("revise", doc="学到的", add=[{"text": "深海鱼很丑"}]) == memdoc.LATER and h.state.learned is None
    h.seed(local(DAY, "10:00"), ev.ACT, {"act": "tidy", "why": "self"})
    assert h.call("revise", doc="学到的") == "revise 没做：什么也没写。"
    assert h.call("revise", doc="学到的", add=[{"text": "深海里的水压很大。"}]).startswith("改好了学到的：加了 1 条")
    assert memdoc.plain(h.state.learned) == "深海里的水压很大。"
    h.log.close()
    n = Hands(local(DAY, "23:30"))
    night_start(n, local(DAY, "23:29"))
    assert "改好了学到的" in n.call("revise", doc="学到的", night=True, add=["梗"])  # 只给了一句话也认
    assert memdoc.plain(n.state.learned) == "梗"
    n.log.close()


def test_write_diary_is_one_per_day():
    h = Hands(local(DAY, "23:30"))
    night_start(h, local(DAY, "23:29"))
    assert "什么也没写" in h.call("write_diary", night=True, text=" ")
    assert h.call("write_diary", night=True, text="今天他一直在加班。") == "写好了 10-24 的日记（9 字）。"
    # 同一个生活日再写一次就是改写那天那篇：只留最新的一版
    assert h.call("write_diary", night=True, text="睡前又想了想。").startswith("重写了 10-24 的日记")
    assert [(x.day, x.text) for x in h.state.diaries] == [(date(2026, 10, 24), "睡前又想了想。")]
    # 换一天就是新的一篇
    h.clock.wait_until(local(DAY, "07:30", days=1), threading.Event())
    h.call("write_diary", night=True, text="新的一天。")
    assert [(x.day, x.text) for x in h.state.diaries] == [(date(2026, 10, 24), "睡前又想了想。"),
                                                          (date(2026, 10, 25), "新的一天。")]
    assert fold(h.log.all()) == h.state
    h.log.close()


# ---- 系统提示 ----

def test_system_prompt_carries_each_layer_and_only_the_latest_diary():
    # dfy/core/brief.py：人格、长期记忆、学到的、最近一篇日记（写了才有）、今日已经发生、说话方式、世界说明
    h = Hands(local(DAY, "10:00"))
    h.seed(local(DAY, "09:00"), ev.MEMORY, {"part": "longterm", "text": "他最近一直加班。"})
    h.seed(local(DAY, "09:01"), ev.MEMORY, {"part": "learned", "text": "深海鱼长得随便。"})
    h.seed(local(DAY, "09:02"), ev.DIARY, {"day": "2026-10-23", "text": "昨天他说要加班。"})
    h.seed(local(DAY, "09:03"), ev.DIARY, {"day": "2026-10-20", "text": "更早的一篇。"})
    text = brief.system(h.state, "")
    assert text.index("# 长期记忆") < text.index("# 学到的") < text.index("# 最近一篇日记（10-23）") < text.index("# 世界")
    assert "他最近一直加班。" in text and "深海鱼长得随便。" in text and "昨天他说要加班。" in text
    assert "更早的一篇。" not in text  # 只带最近那篇；更早的按日期翻
    assert layers.diary_on(h.state, date(2026, 10, 20)).text == "更早的一篇。"
    h.log.close()


def test_items_say_when_they_were_written_and_last_changed():
    """每条记忆标上哪天记的、哪天最后改的（11-13）：身体从事件的时间折出来，事件里不另记；她看得出哪条旧了。
    11-03 以前整段写的没有日期。"""
    h = Hands(local(DAY, "23:30"))
    h.seed(local(DAY, "22:00"), ev.MEMORY, {"part": "longterm", "text": "老的一条"})
    night_start(h, local(DAY, "23:29"))
    h.call("revise", doc="长期记忆", night=True, add=[{"text": "他换了工作"}])
    assert memdoc.shown(h.state.longterm) == "老的一条\n他换了工作（10-24 记）"  # 给她看的不带编号
    h.clock.wait_until(local(DAY, "23:40", days=1), None)
    h.call("revise", doc="长期记忆", night=True, edit=[{"which": "换了工作", "text": "他换了工作，在开书店"},
                                                       {"which": "老的一条", "text": "老的那条"}])
    assert memdoc.shown(h.state.longterm) == "老的那条（10-25 改）\n他换了工作，在开书店（10-24 记，10-25 改）"
    assert memdoc.numbered(h.state.longterm) == "[1] 老的那条（10-25 改）\n[2] 他换了工作，在开书店（10-24 记，10-25 改）"  # 校对员看的
    assert memdoc.plain(h.state.longterm) == "老的那条\n他换了工作，在开书店"  # 不带编号的正文里没有日期
    assert fold(h.log.all()) == h.state
    said = nighttools.carried(h.state, "10-25")
    assert said == "带着的：长期记忆 2 条，学到的 0 条。" and "今天加了 1 条" in nighttools.carried(h.state, "10-24")
    h.log.close()


def first_message(rig):
    """这台身体开的第一段会话的第一条（完整状态后面跟着到期的约定这些）。"""
    rig.awake = rig.build()  # 种下的事件折进来
    rig.awake.boot()
    rig.awake.run_until(rig.clock.now())
    return rig.events(ev.STIMULUS)[0].payload["text"]


def test_agreements_surface_only_when_they_are_near(awake_at):
    """约定临近了才浮现（11-13 用户定）：到期前两天起，开新的一段时提一句；更远的不提，不天天摆在眼前。"""
    rig = awake_at("10:00")
    for k, (text, due) in enumerate((("今天的事", "2026-10-24"), ("后天的事", "2026-10-26"), ("明天的事", "2026-10-25"),
                                     ("下个月的事", "2026-11-20"))):
        rig.log.append(local(DAY, f"09:0{k}"), ev.AGREEMENT, {"op": "add", "text": text, "due": due})
    today = date(2026, 10, 24)
    near = layers.coming(fold(rig.log.all()), today)
    assert [x[:4] for x in near] == ["明天到期", "后天到期"] and "明天的事" in near[0] and "后天的事" in near[1]
    hello = first_message(rig)
    assert "今天到期的：约定" in hello and "今天的事" in hello
    assert "快到的：明天到期：约定" in hello and "后天的事" in hello and "下个月的事" not in hello


def test_nothing_near_says_nothing(awake_at):
    rig = awake_at("10:00")
    rig.log.append(local(DAY, "09:00"), ev.AGREEMENT, {"op": "add", "text": "下个月的事", "due": "2026-11-20"})
    assert layers.coming(fold(rig.log.all()), date(2026, 10, 24)) == []
    assert "约定" not in first_message(rig)


def test_due_follows_the_life_day():
    """熬夜过了零点（日界线之前）还算前一天：开新的一段时"今天到期的"按生活日。"""
    rig = AwakeRig(local(DAY, "02:00", days=1))  # 10-25 凌晨两点：生活日还是 10-24
    rig.log.append(local(DAY, "09:01"), ev.AGREEMENT, {"op": "add", "text": "问问他累不累", "due": "2026-10-25"})
    hello = first_message(rig)
    assert "今天到期的" not in hello and "明天到期：约定" in hello
    assert layers.due(rig.awake.state, life_day(local(DAY, "07:30", days=1)))  # 早上起来那一段才是今天到期
    rig.log.close()


def test_empty_layers_are_said_as_empty():
    text = brief.system(fold([]), "")
    assert "# 长期记忆\n\n（还是空的）" in text and "# 学到的\n\n（还是空的）" in text
    assert "日记" not in text.split("# 世界", 1)[0].split("# 学到的", 1)[1]  # 没写过日记就不带那一节


def test_tidy_can_change_learned_and_the_new_session_carries_it(awake_at):
    # 她自己调 tidy 那次：学到的当场改，下一段带着；长期记忆只记成给大睡那次的
    rig = awake_at("09:00")
    scripted(rig, [("", [("tidy", {})]),
                   ("", [("note", {"what": "学到的", "with": {"add": [{"text": "深海里的水压很大，鱼长得随便。"}]}}),
                         ("note", {"what": "长期记忆", "with": {"add": [{"text": "他最近一直加班。"}]}})]),
                   ("", [("tidy", {})])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "09:30"))
    events = rig.events()
    start = first(events, ev.ACT, lambda e: e.payload["act"] == "tidy")
    told = first(events, ev.TOOL_RESULT, lambda e: e.payload["name"] == "tidy").payload["content"]
    assert "眼下能用的只有记（`note`）和翻（`recall`）" in told
    [learned] = [e for e in events if e.kind == ev.MEMORY]
    assert learned.payload["text"] == "深海里的水压很大，鱼长得随便。" and learned.payload["ops"]["add"] and learned.seq > start.seq
    assert [x["about"] for x in rig.awake.state.tonight] == ["长期记忆"]
    new = first(events, ev.SESSION_START, after=learned.seq)
    assert "# 学到的\n\n深海里的水压很大，鱼长得随便。" in new.payload["system"]
    assert "# 长期记忆\n\n（还是空的）" in new.payload["system"]  # 不是大睡那次，改不了长期记忆
    assert fold(rig.log.all()) == rig.awake.state
    rig.log.close()


def test_big_tidy_lists_due_agreements_and_how_to_note(awake_at):
    rig = awake_at("20:00")
    rig.log.append(local(DAY, "19:00"), ev.AGREEMENT, {"op": "add", "text": "问他累不累", "due": "2026-10-24"})
    rig.log.append(local(DAY, "19:01"), ev.AGREEMENT, {"op": "add", "text": "以后再说", "due": "2026-10-30"})
    rig.awake = rig.build()
    scripted(rig, [("", [("sleep", {"minutes": 240})])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "00:05", days=1))  # 10-25 零点醒来：生活日还是 10-24
    big = first(rig.events(), ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    told = first(rig.events(), ev.STIMULUS, after=big.seq).payload["text"]
    due = told.split("到期的约定：", 1)[1].split("带着的：", 1)[0]
    assert "问他累不累」（10-24 见分晓）" in due
    assert "以后再说" not in due  # 还没到那天
    assert "都用 `note`：记哪份填 `what`" in told and "日记" in told
    rig.log.close()


def test_big_tidy_looks_back_on_the_whole_day(awake_at):
    # 11-01：回看今天要有原材料：和他的全部对话（两边）、时间花在哪了
    rig = awake_at("23:20")
    a = rig.log.append
    a(local(DAY, "09:00"), ev.ACTION_START, {"action": "recall", "label": "翻档案"})
    a(local(DAY, "09:40"), ev.ACTION_END, {"action": "recall"})
    a(local(DAY, "10:00"), ev.ACTION_START, {"action": "recall", "label": "翻档案"})
    a(local(DAY, "10:20"), ev.ACTION_END, {"action": "recall"})
    a(local(DAY, "12:00"), ev.MESSAGE_OUT, {"text": "从高台寺往南走了八站", "part": 0, "of": 1, "proactive": True})
    got = a(local(DAY, "12:05"), ev.MESSAGE_IN, {"text": "哦哦", "sender": "他"})
    a(local(DAY, "12:06"), ev.READ, {"seqs": [got.seq], "by": "look_at_phone"})
    rig.awake = rig.build()
    scripted(rig, [("", [("sleep", {"minutes": 240})])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "03:25", days=1))
    big = first(rig.events(), ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    told = first(rig.events(), ev.STIMULUS, after=big.seq).payload["text"]
    assert "动手之前，先回看一遍睡前这些材料" in told
    talk = told.split("和他的对话：\n", 1)[1].split("\n\n", 1)[0]
    assert talk == "12:00 我：从高台寺往南走了八站\n12:05 他：哦哦"
    spent = told.split("时间花在哪了：\n", 1)[1].split("\n\n", 1)[0]
    assert f"- {rig.awake.label('recall')}：2 段，一共约 60 分钟" in spent.splitlines()
    rig.log.close()


# ---- 迁移 ----

def seed_old(log, *, diary_day="2026-10-24"):
    """一份第一步的身体留下的档案：旧身体的 boot、笔记本的页、长期愿望、两本账、日记页。"""
    a = log.append
    t = lambda days, hhmm: local(DAY, hhmm, days=days)  # noqa: E731
    a(t(0, "07:00"), ev.BOOT, {"downtime_seconds": None, "activity": "sleep"})
    a(t(0, "20:00"), ev.NOTE, {"op": "write", "title": "我记得的事", "text": "- 他喜欢猫", "pinned": True,
                               "source": "迁移", "sources": [1]})
    a(t(0, "20:01"), ev.NOTE, {"op": "write", "title": "我知道的梗", "text": "- 「又加班」：他累了", "pinned": True,
                               "source": "迁移"})
    a(t(0, "20:02"), ev.NOTE, {"op": "write", "title": "网上看到的", "text": "- 深海鱼很丑", "pinned": False,
                               "source": config.NOTE_WEB})
    a(t(0, "20:03"), ev.NOTE, {"op": "write", "title": "心情", "text": "有点闷", "pinned": False, "source": "迁移"})
    a(t(0, "20:04"), ev.NOTE, {"op": "write", "title": "想跟他说的", "text": "- 猫墨镜", "pinned": False,
                               "source": config.NOTE_WEB})
    diary = a(t(0, "23:00"), ev.DIARY, {"text": "今天他一直在加班。"})
    a(t(0, "23:05"), ev.NOTE, {"op": "write", "title": "日记 10-24", "text": "今天他一直在加班。", "pinned": False,
                               "source": "迁移", "sources": [diary.seq]})
    a(t(1, "22:00"), ev.WISH, {"op": "add", "text": "学会下围棋"})
    a(t(1, "22:10"), ev.PROMISE, {"op": "add", "text": "问他累不累"})  # 没写日子
    a(t(1, "22:20"), ev.PREDICTION, {"op": "add", "text": "他明天还加班", "due": "2026-10-26"})
    return diary


@pytest.fixture
def old():
    """10-26 那天用新代码打开这份旧档案（迁移时"今天"就是 10-26）。"""
    h = Hands(local(DAY, "09:00", days=2))
    seed_old(h.log)
    h.rec.sync()
    yield h
    h.log.close()


def test_migration_moves_pages_into_the_new_layers(old):
    e = layers.migrate(old.rec)
    assert e is not None and e.kind == ev.LAYERS and not e.inner  # 事件里只有说明和计数，正文在 memory / diary 里
    s = old.state
    longterm, learned = (first(old.log.all(), ev.MEMORY, lambda e, p=p: e.payload["part"] == p).payload["text"]
                         for p in ("longterm", "learned"))
    assert longterm.startswith("- 他喜欢猫")
    assert "## 我想做的事\n\n- 学会下围棋（还没开始）" in longterm
    assert "## 心情\n\n有点闷" in longterm and "## 想跟他说的\n\n- 猫墨镜" in longterm
    assert learned == "- 「又加班」：他累了\n\n- 深海鱼很丑"
    assert memdoc.plain(s.learned) == "- 「又加班」：他累了\n- 深海鱼很丑"  # 折叠时一行一条
    assert [(x.day, x.text) for x in s.diaries] == [(date(2026, 10, 24), "今天他一直在加班。")]
    # 没写日子的承诺先按第二天到期记；预测原样搬过来
    assert [(x.text, x.due) for x in s.agreements] == [("问他累不累", date(2026, 10, 27)),
                                                       ("他明天还加班", date(2026, 10, 26))]
    assert "1 条承诺原来没写日子" in e.payload["about"]
    assert e.payload["counts"] == {"pages": 6, "longterm": 1, "learned": 2, "diaries": 1, "appendix": 2,
                                   "wishes": 1, "agreements": 2}
    # 旧事件一条没动：页、愿望、两本账照样折叠在
    assert s.old.notebook and s.old.wishes and s.old.promises and s.old.predictions
    assert fold(old.log.all()) == s


def test_migration_keeps_old_events_and_is_done_once(old):
    before = list(old.log.all())
    assert layers.migrate(old.rec) is not None
    after = list(old.log.all())
    assert after[:len(before)] == before
    assert layers.migrate(old.rec) is None
    assert list(old.log.all()) == after
    # 不跑旧身体、也没有旧几层的档案：不用迁，也不留 layers 事件
    h = Hands(local(DAY, "09:00"))
    assert layers.migrate(h.rec) is None
    h.log.close()


def test_migration_keeps_the_later_diary_of_a_day():
    # 旧迁移同一天两篇日记会写成"日记 10-24"和"日记 10-24（2）"：搬到新的一层就只剩那天那篇（后写的）
    h = Hands(local(DAY, "09:00", days=1))
    a = h.log.append
    a(local(DAY, "07:00"), ev.BOOT, {"downtime_seconds": None, "activity": "sleep"})
    d1 = a(local(DAY, "23:00"), ev.DIARY, {"text": "第一版"})
    d2 = a(local(DAY, "23:30"), ev.DIARY, {"text": "第二版"})
    a(local(DAY, "23:40"), ev.NOTE, {"op": "write", "title": "日记 10-24", "text": "第一版", "pinned": False,
                                     "source": "迁移", "sources": [d1.seq]})
    a(local(DAY, "23:41"), ev.NOTE, {"op": "write", "title": "日记 10-24（2）", "text": "第二版", "pinned": False,
                                     "source": "迁移", "sources": [d2.seq]})
    h.rec.sync()
    layers.migrate(h.rec)
    assert [(x.day, x.text) for x in h.state.diaries] == [(date(2026, 10, 24), "第二版")]
    assert h.state.longterm is None  # 两页都是日记，没漏进长期记忆
    h.log.close()


def test_migration_is_one_transaction(old, monkeypatch):
    real, n = old.rec.__class__.__call__, []

    def flaky(self, kind, payload):
        if kind == ev.MEMORY and len(n) == 1:
            raise RuntimeError("写到一半断电了")
        n.append(kind)
        return real(self, kind, payload)

    monkeypatch.setattr(old.rec.__class__, "__call__", flaky)
    before = list(old.log.all())
    with pytest.raises(RuntimeError):
        layers.migrate(old.rec)
    assert list(old.log.all()) == before  # 写了两条才出错，一条都没留下
    monkeypatch.undo()
    # 进程重启（状态从事件表重新折叠）再跑一次：完整迁一遍
    h2 = Hands(local(DAY, "09:00", days=2))
    h2.log.copy_in(before)
    h2.rec.sync()
    e = layers.migrate(h2.rec)
    assert e is not None and h2.state.longterm and h2.state.diaries
    h2.log.close()


def test_migration_preserves_content_above_former_limit():
    h = Hands(local(DAY, "09:00", days=1))
    h.log.append(local(DAY, "07:00"), ev.BOOT, {"downtime_seconds": None, "activity": "sleep"})
    h.log.append(local(DAY, "22:00"), ev.WISH, {"op": "add", "text": "学会下围棋"})
    h.rec.sync()
    e = layers.migrate(h.rec)
    assert "学会下围棋" in memdoc.plain(h.state.longterm)
    assert e.payload["cut"] == []
    h.log.close()


def test_migration_wake_text_says_what_moved(old):
    e = layers.migrate(old.rec)
    text = layers.wake_text(e.payload)
    assert "你的记忆换了个形状" in text
    for where in ("长期记忆", "学到的", "日记", "约定"):
        assert where in text
    assert "「我记得的事」" in text and "大睡那次整理时可以自己重写" in text
    # 同一段里还有前一步的迁移（旧身体 → 新身体）：合成一段讲，不再分两段
    merged = layers.wake_text(e.payload, renewed=True)
    assert merged.startswith("你的身体和记忆都换了个形状") and "「我记得的事」" in merged
    assert "身体换了运转方式" not in merged
    assert layers.wake_text({"empty": True}) == ""  # 没搬东西就不说


def test_new_body_migrates_layers_on_boot_and_tells_once(tmp_path):
    db = tmp_path / "events.db"
    log = EventLog(db)
    seed_old(log)
    log.close()
    rig = AwakeRig(local(DAY, "10:00", days=2), db=db)
    rig.awake.boot()
    [m] = rig.events(ev.LAYERS)
    assert m.seq > rig.events(ev.BOOT)[-1].seq  # 这次启动之后才迁
    rig.awake.run_until(local(DAY, "12:00", days=2))
    told = first(rig.events(), ev.STIMULUS, after=m.seq).payload["text"]
    # 旧档案：前一步（身体换了）和这一步（记忆换了）合成一段讲；迁过来的不算"这次改过的"
    assert "你的身体和记忆都换了个形状" in told and "「我记得的事」" in told
    assert "你的身体换了一套" in told  # 第一次在旧档案上起来（dfy/core/life.py 的 SWITCHED）
    assert "改过的，这次起作数" not in told
    # 重启：已经迁过，不再迁，也不再讲一遍（重启接着那一段；第二天睡醒开了新的一段，也不讲）
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "08:00", days=3))
    assert len(rig.events(ev.LAYERS)) == 1
    reboot = rig.events(ev.BOOT)[-1]
    later = [e.payload["text"] for e in rig.events(ev.STIMULUS) if e.seq > reboot.seq]
    assert any("身体停机维护了一阵" in x for x in later) and any("睡醒了" in x for x in later)
    assert not any("换了个形状" in x for x in later)  # 只讲这一次
    rig.log.close()


def test_the_last_version_of_a_layer_is_the_one_that_counts():
    log = EventLog(":memory:")
    now = local(DAY, "10:05")
    log.append(now, ev.MEMORY, {"part": "longterm", "text": "第一版"})
    log.append(now, ev.MEMORY, {"part": "longterm", "text": "第二版"})
    log.append(now, ev.DIARY, {"day": "2026-10-23", "text": "昨天的日记"})
    log.append(now, ev.DIARY, {"day": "2026-10-23", "text": "昨天重写的日记"})
    agree = log.append(now, ev.AGREEMENT, {"op": "add", "text": "问他累不累", "due": "2026-10-25"})
    log.append(now, ev.AGREEMENT, {"op": "done", "id": str(agree.seq), "result": "他说还行"})
    s = fold(log.all())
    assert memdoc.plain(s.longterm) == "第二版" and [x.text for x in s.diaries] == ["昨天重写的日记"]
    assert s.agreements == () and s.settled == (("问他累不累", "done", "他说还行"),)


def test_memdoc_strips_copied_trailing_dates():
    doc = memdoc.parse("老的一条")
    res = memdoc.change(doc, {
        "edit": [{"which": "老的一条", "text": "改过的一条（11-05 记，11-24 改）（11-05 记，11-25 改）"}],
        "add": [{"text": "新的一条（括号说明保留）（11-28 记）"}],
    })
    assert not isinstance(res, list)
    new_doc, _ = res
    assert [x.text for x in new_doc.items] == ["改过的一条", "新的一条（括号说明保留）"]


def test_memdoc_does_not_split_string_add_into_chars():
    doc = memdoc.Doc()
    res = memdoc.change(doc, {"add": "这是一整段话，不应被拆成单字"})
    assert not isinstance(res, list)
    new_doc, _ = res
    assert [x.text for x in new_doc.items] == ["这是一整段话，不应被拆成单字"]
