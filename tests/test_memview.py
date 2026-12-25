"""学到的分表层和深处（dfy/memview.py）：近因、在意度、一块里沉得多的折成一句；一条都不删。"""

from datetime import date

from dfy import config, memdoc, memview

AUDIO = "## 声音合成、音频设计与空间声景手艺"
LIFE = "## 日常"


def _item(i: int, sec: str, text: str, iso: str, care: int = memdoc.CARE_NORMAL) -> memdoc.Item:
    return memdoc.Item(i, sec, text, at=iso[5:], at_iso=iso, care=care)


def _ids(items) -> set[int]:
    return {x.id for x in items}


def _sample() -> memdoc.Doc:
    items = (
        # 5 条超过 7 天的音频老条目：沉下去，表层只剩一句
        _item(1, AUDIO, "HRTF 低通滤波 9000/(1+d/1.2) 切得太狠", "2026-11-20"),
        _item(2, AUDIO, "HRTF 脚步声尾巴 10ms 包络会听成混响", "2026-11-21"),
        _item(3, AUDIO, "HRTF 街景雨声高频 hp 3000 降到 0.22", "2026-11-22"),
        _item(4, AUDIO, "HRTF 卷帘门脉冲加抖动避免像倒车蜂鸣", "2026-11-23"),
        _item(5, AUDIO, "HRTF 脚步别挂 0.16 合成短混响", "2026-11-24"),
        # 昨天的：近因，留在表层
        _item(6, AUDIO, "昨天新调的车站广播底噪方案", "2026-12-09"),
        # 3 天前随手记的：过了 2 天就沉
        _item(7, LIFE, "群里路人发的一张奇怪广告图", "2026-12-07", care=memdoc.CARE_LIGHT),
        # 60 天前很在意的：一直在眼前
        _item(8, LIFE, "第一次把自己的走街手帐给朋友看", "2026-10-10", care=memdoc.CARE_HEAVY),
    )
    return memdoc.Doc((AUDIO, LIFE), items, 9)


def test_recency_salience_and_cluster_folding():
    doc = _sample()
    view = memview.partition(doc, date(2026, 12, 10))
    surface, deep = _ids(view.surface.items), _ids(view.deep)
    assert surface == {6, 8}
    assert deep == {1, 2, 3, 4, 5, 7}
    assert surface | deep == _ids(doc.items) and not surface & deep  # 一条都不删
    assert view.folded_by_section == {AUDIO: 5, LIFE: 1}
    text = memview.render_learned(view)
    assert "这一块还有 5 条早些时候记的沉在后面，聊到相关的事会自己冒出来，想翻也可以用 recall 找。" in text
    assert text.endswith("另外还有 1 条以前零散记下的沉在后面，平时不占眼前的地儿，碰到相关的事会自己想起来，随时也能用 recall 翻。")
    assert "广告图" not in text and "HRTF" not in text
    assert "昨天新调的车站广播底噪方案（12-09 记）" in text and "走街手帐" in text
    # 折叠那句跟在它那一块下面
    assert text.index(AUDIO) < text.index("昨天新调") < text.index("这一块还有 5 条") < text.index(LIFE)


def test_surface_edges_follow_config():
    today = date(2026, 12, 10)
    doc = memdoc.Doc(("",), (
        _item(1, "", "正好七天", "2026-12-03"),
        _item(2, "", "八天", "2026-12-02"),
        _item(3, "", "轻的两天", "2026-12-08", care=memdoc.CARE_LIGHT),
        _item(4, "", "三年前很在意的", "2023-12-10", care=memdoc.CARE_HEAVY),
    ), 5)
    assert config.MEMORY_SURFACE_DAYS == 7 and config.MEMORY_LIGHT_DAYS == 2
    view = memview.partition(doc, today)
    assert _ids(view.surface.items) == {1, 3, 4}
    assert _ids(view.deep) == {2}


def test_last_edit_counts_as_recent():
    doc = memdoc.Doc(("",), (memdoc.Item(1, "", "老条目刚改过", at="10-01", at_iso="2026-10-01",
                                         ed="12-09", ed_iso="2026-12-09"),), 2)
    assert _ids(memview.partition(doc, date(2026, 12, 10)).surface.items) == {1}


def test_legacy_month_day_resolves_to_the_past_across_new_year():
    today = date(2027, 1, 3)
    doc = memdoc.Doc(("",), (
        memdoc.Item(1, "", "年底记的", at="12-28"),  # 6 天前（去年），不是 359 天以后
        memdoc.Item(2, "", "去年一月的", at="01-05"),  # 363 天前
        memdoc.Item(3, "", "没有日期的旧条目"),
    ), 4)
    view = memview.partition(doc, today)
    assert _ids(view.surface.items) == {1}
    assert _ids(view.deep) == {2, 3}


def test_dense_old_section_caps_how_many_stay_open():
    today = date(2026, 12, 10)
    old = [_item(i, AUDIO, f"旧条目第{i}条", "2026-11-01") for i in range(1, 6)]
    fresh = [_item(10 + i, AUDIO, f"这周的第{i}条", f"2026-12-0{i}") for i in range(1, 8)]
    heavy = [_item(30, AUDIO, "很在意的那条", "2026-01-01", care=memdoc.CARE_HEAVY)]
    doc = memdoc.Doc((AUDIO,), tuple(old + fresh + heavy), 31)
    view = memview.partition(doc, today)
    surface = _ids(view.surface.items)
    # 沉得多的一块：近的只留最新几条，很在意的不算在里面、照样在
    assert 30 in surface
    assert surface - {30} == {14, 15, 16, 17}
    assert len(surface - {30}) == config.MEMORY_MAX_SURFACE_IN_SECTION
    assert surface | _ids(view.deep) == _ids(doc.items) and not surface & _ids(view.deep)
    assert view.folded_by_section == {AUDIO: 5 + 3}


def test_empty_and_none():
    assert memview.render_learned(memview.partition(memdoc.Doc(), date(2026, 12, 10))) == ""
    view = memview.partition(None, date(2026, 12, 10))
    assert view.deep == () and memview.render_learned(view) == ""
