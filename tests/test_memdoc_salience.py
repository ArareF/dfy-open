"""记忆条目的在意度 care、完整日期、小节标题归一化（dfy/memdoc.py）。"""

from datetime import datetime, timezone

import pytest

from dfy import events as ev
from dfy import memdoc
from dfy.state import fold


def _event(doc, ops):
    """照记忆工具写事件的样子：整份条目加这次的改动。"""
    return {"text": memdoc.plain(doc), **memdoc.payload(doc), "ops": ops}


def test_legacy_item_defaults_care_to_normal():
    doc = memdoc.of({"sections": [""], "items": [{"id": 1, "section": "", "text": "旧记忆"}], "next": 2}, day="12-03")
    assert doc.items[0].care == memdoc.CARE_NORMAL
    assert doc.items[0].at == "" and doc.items[0].at_iso == "" and doc.items[0].ed_iso == ""


def test_add_and_upgrade_care_without_losing_on_edit():
    doc, _ = memdoc.change(memdoc.Doc(), {"add": [
        {"section": "手艺", "text": "随手记的噪音", "care": "轻"},
        {"section": "手艺", "text": "普通笔记"},
        {"section": "手艺", "text": "特别在意的一件事", "care": "重"},
    ]})
    assert [x.care for x in doc.items] == [1, 2, 3]
    # 改正文不写 care，原来是几还是几
    doc2, _ = memdoc.change(doc, {"edit": [{"which": "普通笔记", "text": "普通笔记改写"},
                                           {"which": "特别在意", "text": "还是很在意的一件事"}]})
    assert [x.care for x in doc2.items] == [1, 2, 3]
    doc3, ops = memdoc.change(doc2, {"edit": [{"which": "普通笔记改写", "text": "普通笔记改写", "care": "重"}]})
    assert doc3.items[1].care == 3
    folded = memdoc.of(_event(doc3, ops), prev=doc2, day="12-10")
    assert [x.care for x in folded.items] == [1, 3, 3]


def test_edit_care_alone_keeps_text():
    doc, _ = memdoc.change(memdoc.Doc(), {"add": [{"text": "一件事"}]})
    doc2, ops = memdoc.change(doc, {"edit": [{"which": "一件事", "care": 3}]})
    assert (doc2.items[0].text, doc2.items[0].care) == ("一件事", memdoc.CARE_HEAVY)
    assert ops["edit"][0]["text"] == "一件事"


def test_care_back_to_normal_survives_folding():
    doc, _ = memdoc.change(memdoc.Doc(), {"add": [{"text": "一件事", "care": "重"}]})
    doc2, ops = memdoc.change(doc, {"edit": [{"which": "一件事", "care": "常"}]})
    assert memdoc.of(_event(doc2, ops), prev=doc, day="12-10").items[0].care == memdoc.CARE_NORMAL


@pytest.mark.parametrize("bad", ["很重", 4, True, ["重"]])
def test_bad_care_is_reported(bad):
    doc, _ = memdoc.change(memdoc.Doc(), {"add": [{"text": "一件事"}]})
    for args in ({"add": [{"text": "另一件", "care": bad}]}, {"edit": [{"which": "一件事", "care": bad}]}):
        assert memdoc.change(doc, args) == ["care 只能填「轻」「常」「重」"]


def test_edit_with_neither_text_nor_care_is_reported():
    doc, _ = memdoc.change(memdoc.Doc(), {"add": [{"text": "一件事"}]})
    assert memdoc.change(doc, {"edit": [{"which": "一件事"}]}) == ["改「一件事」那条没写新的写法（不要了就用 drop）"]


def test_payload_only_carries_non_default_care():
    doc, _ = memdoc.change(memdoc.Doc(), {"add": [{"text": "常的"}, {"text": "重的", "care": "重"}]})
    assert [x.get("care") for x in memdoc.payload(doc)["items"]] == [None, 3]
    assert "care" not in memdoc.payload(doc)["items"][0]


def test_schema_offers_care():
    said = "这条自己有多在意（可以不填，默认是「常」；随手记一下的选「轻」，特别在意不想忘的选「重」）"
    for k in ("add", "edit"):
        assert memdoc.SCHEMA[k]["items"]["properties"]["care"] == {
            "type": "string", "enum": ["轻", "常", "重"], "description": said}
    assert memdoc.SCHEMA["edit"]["items"]["required"] == ["which"]


def test_section_normalization_merges_backticks_and_spaces():
    doc = memdoc.parse("## 走街、街景与 `walks` 网站手艺\n\n第一条")
    doc2, _ = memdoc.change(doc, {"add": [{"section": "走街、街景与  walks 网站手艺", "text": "第二条"}]})
    assert len(doc2.sections) == 1
    assert doc2.items[1].section == doc2.items[0].section


def test_of_merges_legacy_duplicate_sections_without_mutating_events():
    p = {
        "sections": ["## 走街、街景与 `walks` 网站手艺", "## 走街、街景与 walks 网站手艺", "## 日常"],
        "items": [
            {"id": 1, "section": "## 走街、街景与 `walks` 网站手艺", "text": "旧条"},
            {"id": 2, "section": "## 走街、街景与 walks 网站手艺", "text": "新条"},
            {"id": 3, "section": "## 日常", "text": "日常条"},
        ],
        "next": 4,
    }
    doc = memdoc.of(p, day="12-22", iso_day="2026-12-22")
    assert doc.sections == ("## 走街、街景与 `walks` 网站手艺", "## 日常")
    assert doc.items[0].section == doc.items[1].section == "## 走街、街景与 `walks` 网站手艺"


def test_edit_can_move_item_to_another_section_and_prune_empty():
    doc = memdoc.parse("## 工具与设备\n\n成龙历险记阿福\n\n## 冷知识\n\n深海鱼很丑")
    doc2, ops = memdoc.change(doc, {"edit": [{"which": "阿福", "section": "冷知识"}]})
    assert doc2.sections == ("## 冷知识",)
    assert doc2.items[0].section == "## 冷知识" and doc2.items[0].text == "成龙历险记阿福"
    assert ops["edit"][0]["section"] == "## 冷知识"
    # 单挪小节不刷新修改日，避免整理沉底条目时把旧条顶回表层
    folded = memdoc.of(_event(doc2, ops), prev=doc, day="12-23", iso_day="2026-12-23")
    assert folded.items[0].ed == "" and folded.items[0].ed_iso == ""
    # 挪进不存在的小节时新建
    doc3, _ = memdoc.change(doc2, {"edit": [{"which": "阿福", "section": "动漫梗"}]})
    assert doc3.sections == ("## 冷知识", "## 动漫梗")
    assert doc3.items[0].section == "## 动漫梗"


def test_default_untitled_puts_sectionless_add_at_top():
    doc = memdoc.parse("## 工具与设备\n\n蓝牙耳机占用麦克风")
    # 默认行为（自传等）：接在最后一个小节
    appended, _ = memdoc.change(doc, {"add": [{"text": "顺着写的一段"}]})
    assert appended.items[-1].section == "## 工具与设备"
    # default_untitled=True（学到的、长期记忆）：放文首无标题区，不塞进最后一节
    untitled, _ = memdoc.change(doc, {"add": [{"text": "冰岛首都雷克雅未克"}]}, default_untitled=True)
    assert untitled.sections == ("", "## 工具与设备")
    assert untitled.items[-1].section == ""
    rendered = memdoc.plain(untitled)
    assert rendered.index("冰岛首都雷克雅未克") < rendered.index("## 工具与设备")


@pytest.mark.parametrize("part", [ev.LEARNED, ev.LONGTERM])
def test_fold_records_full_dates(part):
    doc, added = memdoc.change(memdoc.Doc(), {"add": [{"text": "一件事"}]})
    doc2, edited = memdoc.change(doc, {"edit": [{"which": "一件事", "text": "一件事改过"}]})
    # 东京时间已经是第二天
    events = [ev.Event(1, datetime(2026, 12, 31, 16, tzinfo=timezone.utc), None, ev.MEMORY, False, {"part": part, **_event(doc, added)}),
              ev.Event(2, datetime(2027, 1, 5, 3, tzinfo=timezone.utc), None, ev.MEMORY, False, {"part": part, **_event(doc2, edited)})]
    [item] = getattr(fold(events), part).items
    assert (item.at, item.at_iso, item.ed, item.ed_iso) == ("01-01", "2027-01-01", "01-05", "2027-01-05")


def test_fold_records_speech_style_iso_dates():
    doc, added = memdoc.change(memdoc.Doc(), {"add": [{"text": "少端着"}]})
    events = [ev.Event(1, datetime(2026, 12, 31, 16, tzinfo=timezone.utc), None, ev.SPEECH_STYLE, False, _event(doc, added))]
    [item] = fold(events).speech_style.items
    assert (item.at, item.at_iso) == ("01-01", "2027-01-01")
