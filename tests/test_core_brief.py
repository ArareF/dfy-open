"""大脑描述（dfy/core/brief.py）：系统提示的顺序，开新一段的第一条。"""

from datetime import date

from dfy.core import brief
from dfy.memdoc import Doc, Item, parse
from dfy.simworld import local
from dfy.state import Diary, Persona, State, TodayItem

from .conftest import DAY


def test_system_order_and_parts():
    s = State(persona=Persona(3, parse("我是她。"), parse("他做了我。")),
              longterm=parse("- 他怕冷"), learned=parse("- 猫会呼噜"),
              diaries=(Diary(date(2026, 11, 14), "前天的", local(DAY, "23:00"), 1), Diary(date(2026, 11, 16), "昨天的", local(DAY, "23:30"), 2)))
    text = brief.system(s, "社交：\n- 聊天：想看他发来的私信时")
    order = ["我是她", "# 长期记忆", "他怕冷", "# 学到的", "# 最近一篇日记（11-16）", "昨天的", "# 怎么说话",
             "# 世界", "# 工具名片", "- 聊天："]
    at = [text.index(x) for x in order]
    assert at == sorted(at)
    assert "前天的" not in text  # 只带最近一篇


def test_system_without_diary_or_today():
    text = brief.system(State(), "")
    assert "日记" not in text.split("# 怎么说话")[0]
    assert "今日已经发生（" not in text
    assert "（我还没写下第一版自传。）" in text and "（这一段没有接上的工具。）" in text


def test_today_goes_before_speech():
    s = State(today=(TodayItem(1, "下午和他下了一盘棋", local(DAY, "15:00")),), today_at=local(DAY, "16:00"))
    text = brief.system(s, "")
    assert text.index("下午和他下了一盘棋") < text.index("# 怎么说话")


def test_system_is_frozen_text():
    s = State(longterm=parse("- 他怕冷"))
    assert brief.system(s, "x") == brief.system(s, "x")  # 同样的状态拼出同样的字：缓存前缀一致


OLD_LEARNED = Doc(("## 走街",), (
    Item(1, "## 走街", "- 函馆朝市门口挂着蓝布帘的那家海胆盖饭特别鲜", at="09-01", at_iso="2026-09-01"),
    Item(2, "## 走街", "- 猫会呼噜", at="10-23", at_iso="2026-10-23")), 3)


def _learned_part(text: str) -> str:
    return text.split("# 学到的")[1].split("# 怎么说话")[0]


def test_system_with_now_sinks_old_learned_items():
    part = _learned_part(brief.system(State(learned=OLD_LEARNED), "", now=local(DAY, "10:00")))
    assert "猫会呼噜" in part and "函馆朝市" not in part
    assert "另外还有 1 条以前零散记下的沉在后面" in part


def test_system_with_now_does_not_promote_passively_recalled_items():
    """被动既视感召回不把沉底条目提回表层（只有她自己记、改才算近因）。"""
    s = State(learned=OLD_LEARNED, learned_recalled=((1, "2026-10-20"),))
    part = _learned_part(brief.system(s, "", now=local(DAY, "10:00")))
    assert "猫会呼噜" in part and "函馆朝市" not in part
    assert "另外还有 1 条以前零散记下的沉在后面" in part


def test_system_without_now_shows_everything():
    s = State(learned=OLD_LEARNED)
    part = _learned_part(brief.system(s, ""))
    assert "函馆朝市" in part and "猫会呼噜" in part and "沉在后面" not in part


def test_first_message():
    text = brief.first(local(DAY, "21:30"), why="刚整理过，眼前的细节放下了，照记忆接着做最近在做的事。",
                       feel="体力 40，有点累；精力 55，舒服；脑子的余量 100，清醒",
                       client="客户端：桌面在线。", waiting="他 20 分钟前发来的私信你还没回。",
                       notes=("断之前没说出去的：「晚安」",))
    lines = text.splitlines()
    assert lines[0].startswith("现在是") and "21:30" in lines[0] and lines[0].endswith("接着做最近在做的事。")
    assert lines[1] == "体力 40，有点累；精力 55，舒服；脑子的余量 100，清醒。"
    assert lines[2:] == ["客户端：桌面在线。", "他 20 分钟前发来的私信你还没回。", "断之前没说出去的：「晚安」"]
