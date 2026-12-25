"""碰到相关的事想起以前记过的（dfy/dejavu.py）：只看话里重合了多少少见的字，不看那条多久以前记的。"""

from datetime import date

from dfy import config, dejavu, memdoc
from dfy.simworld import local
from dfy.state import Diary

from .conftest import DAY


def _one(text: str, care: int, iso: str = "2026-11-20", i: int = 1) -> memdoc.Item:
    return memdoc.Item(i, "## 走街", text, at=iso[5:], at_iso=iso, care=care)


def test_cross_year_dejavu_ignores_age_and_filters_light_noise():
    deep = (
        memdoc.Item(10, "## 走街", "函馆朝市门口挂着蓝布帘的那家海胆盖饭特别鲜", at="08-14", at_iso="2023-08-14", care=3),
        memdoc.Item(11, "## 日常", "群里路人发的奇怪游戏充值广告截图海胆图标", at="08-15", at_iso="2023-08-15", care=1),
        memdoc.Item(12, "## 音频", "HRTF 脚步声距离衰减别叠低通滤波", at="11-20", at_iso="2026-11-20", care=2),
    )
    hits = dejavu.awaken("今天刷到函馆朝市的海胆盖饭视频好馋", deep, diaries=())
    assert [h.key for h in hits] == ["learned:10"]
    assert hits[0].item_id == 10 and hits[0].when == "2023-08-14"


def test_score_does_not_depend_on_age():
    text = "函馆朝市门口挂着蓝布帘的那家海胆盖饭特别鲜"
    old = dejavu.awaken("函馆朝市的海胆盖饭", (_one(text, 2, "2023-08-14"),))
    new = dejavu.awaken("函馆朝市的海胆盖饭", (_one(text, 2, "2026-12-09"),))
    assert old and new and old[0].score == new[0].score


def test_threshold_follows_care():
    text = "函馆朝市的海胆盖饭"
    fired = {q: [care for care in (1, 2, 3) if dejavu.awaken(q, (_one(text, care),))]
             for q in ("想去函馆朝市的", "函馆朝市的海胆", "函馆朝市的海胆盖饭")}
    assert config.DEJAVU_HEAVY_MIN_SCORE < config.DEJAVU_MIN_SCORE < config.DEJAVU_LIGHT_MIN_SCORE
    assert fired == {"想去函馆朝市的": [3], "函馆朝市的海胆": [2, 3], "函馆朝市的海胆盖饭": [1, 2, 3]}


def test_score_stays_stable_as_pool_grows():
    mine = _one("函馆朝市的海胆盖饭", 3)
    said = "函馆朝市的海胆盖饭"  # 八处

    def score(size: int) -> float:
        others = tuple(_one(f"第{i}天在屋里看书喝茶", 2, i=i) for i in range(2, size + 1))
        [hit] = dejavu.awaken(said, (mine, *others))
        return hit.score

    assert score(3) == score(3000) == 8.0
    # 常见的词不到 1 分，池子再大也不超过 1 分
    common = tuple(_one(said, 3, i=i) for i in range(1, 3001))
    assert all(0 < s <= n for _, s, n in dejavu.BigramIdfMatcher().score(said, dejavu._pool(common, ())))


def test_one_shared_piece_is_not_enough():
    deep = (_one("函馆的海胆", 3),)
    assert dejavu.awaken("今天吃了海胆寿司", deep) == []  # 只撞上「海胆」一处


def test_session_dedup_and_short_query_skip():
    deep = (
        memdoc.Item(12, "## 音频", "HRTF 脚步声距离衰减别叠低通滤波 9000/(1+d/1.2)", at="11-20", at_iso="2026-11-20", care=2),
    )
    assert dejavu.awaken("嗯嗯", deep, diaries=()) == []
    first = dejavu.awaken("我又在调 HRTF 脚步声的低通滤波参数了", deep, diaries=())
    assert len(first) == 1
    second = dejavu.awaken("我又在调 HRTF 脚步声的低通滤波参数了", deep, diaries=(), seen={h.key for h in first})
    assert second == []


def test_at_most_max_items_strongest_first():
    deep = tuple(_one(f"函馆朝市的海胆盖饭{'特别鲜' * k}", 2, i=i) for i, k in ((1, 0), (2, 1), (3, 2)))
    hits = dejavu.awaken("函馆朝市的海胆盖饭特别鲜", deep)
    assert len(hits) == config.DEJAVU_MAX_ITEMS
    assert hits[0].score >= hits[1].score


def test_old_diary_lines_can_come_back():
    diaries = (Diary(date(2024, 3, 2), "早上下雨。\n在小樽运河边看到一只橘猫趴在煤气灯底下打盹。", local(DAY, "23:00"), 1),)
    hits = dejavu.awaken("刚刷到小樽运河边煤气灯的夜景", (), diaries=diaries)
    assert [(h.key, h.item_id, h.when, h.text) for h in hits] == [
        ("diary:2024-03-02", None, "2024-03-02", "在小樽运河边看到一只橘猫趴在煤气灯底下打盹。")]


def test_long_diary_paragraph_comes_back_as_one_sentence():
    filler = "今天一整天都在屋里待着，看看书喝喝茶，没什么特别的事情发生。" * 30
    key = "傍晚路过商店街，那只三花猫又趴在旧书店门口的纸箱里，冲我眨了下眼睛。"
    diaries = (Diary(date(2024, 3, 2), filler + key + filler, local(DAY, "23:00"), 1),)
    hits = dejavu.awaken("刚才在商店街又看见一只三花猫趴在旧书店门口", (), diaries=diaries)
    assert [(h.key, h.text) for h in hits] == [("diary:2024-03-02", key)]


def test_list_marker_is_not_doubled():
    deep = (_one("- 函馆朝市门口挂着蓝布帘的那家海胆盖饭", 2),)
    hits = dejavu.awaken("函馆朝市的海胆盖饭", deep)
    assert dejavu.format_echoes(hits) == "顺带想起以前记过的：\n- 2026-11-20：函馆朝市门口挂着蓝布帘的那家海胆盖饭"


def test_sentence_by_sentence_prevents_cross_sentence_noise():
    """多句长话与多句学到的逐句比、取最高分：零散分散在不同句子里的词不能拼在一起凑分。"""
    deep = (_one("函馆朝市门口挂着蓝布帘。那家海胆盖饭味道特别鲜。老板养了一只三花猫。", 2),)
    # 每句各自只撞上 2 处，跨句拼在一起才够 6 处：逐句比不应误命中
    scattered = "听说函馆朝市挺热闹的。今天中午吃了海胆盖饭。路边有只三花猫晒太阳。"
    assert dejavu.awaken(scattered, deep) == []
    # 单句真正撞上其中一句，命中并返回整条学到的文本
    focused = "真想去吃那家海胆盖饭味道特别鲜的店。"
    hits = dejavu.awaken(focused, deep)
    assert [h.key for h in hits] == ["learned:1"]
    assert "函馆朝市" in hits[0].text and "三花猫" in hits[0].text


def test_format_echoes():
    echoes = [dejavu.Echo("learned:10", 10, "函馆朝市那家海胆盖饭", "2023-08-14", 9.0),
              dejavu.Echo("learned:3", 3, "没日期的旧条目", "", 7.0)]
    assert dejavu.format_echoes(echoes) == "顺带想起以前记过的：\n- 2023-08-14：函馆朝市那家海胆盖饭\n- 没日期的旧条目"
    assert dejavu.format_echoes([]) == ""


class _Always:
    """换一种比法：每条都算很像。"""

    def score(self, query, pool):
        return [(c, 100.0, 100) for c in pool]


def test_matcher_is_pluggable():
    deep = (_one("完全不相干", 1),)
    hits = dejavu.awaken("今天去函馆朝市吃海胆", deep, matcher=_Always())
    assert [h.key for h in hits] == ["learned:1"]
