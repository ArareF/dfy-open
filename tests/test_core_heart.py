"""心跳（dfy/core/heart.py）：刺激断了才补位，递完整状态，自己没有话。"""

from dataclasses import replace
from datetime import timedelta

from dfy import config
from dfy.core import heart
from dfy.core.feel import Feel, report
from dfy.simworld import local

from .conftest import DAY

NOW = local(DAY, "15:00")


def test_beats_only_after_quiet_gap():
    assert not heart.due(NOW, None, None)  # 在做事：不跳
    assert not heart.due(NOW, NOW - config.HEART_GAP + timedelta(seconds=1), None)
    assert heart.due(NOW, NOW - config.HEART_GAP, None)
    assert heart.next_at(NOW, None) == NOW + config.HEART_GAP


def test_rest_until_wins():
    until = NOW + timedelta(minutes=10)
    assert not heart.due(NOW, NOW - timedelta(hours=2), until)  # 她定了歇到几点：按她定的
    assert heart.due(until, NOW, until)
    assert heart.next_at(NOW, until) == until


def test_beat_is_full_state_without_advice():
    text = heart.beat(NOW, feel="体力 50，舒服；精力 40，有点困；脑子的余量 80，清醒",
                      client="客户端：桌面在线。", senses="屏幕上开着一个文档。", why="歇到点了。")
    lines = text.splitlines()
    assert lines[0].startswith("[15:00:00] 现在是") and lines[0].endswith("歇到点了。")
    assert lines[1:] == ["体力 50，舒服；精力 40，有点困；脑子的余量 80，清醒。", "客户端：桌面在线。",
                         "屏幕上开着一个文档。"]


def test_vigor_report_and_sleep_cap():
    on = Feel(on=True)
    # 歇得够不够随体感一起报，不再由心跳额外说一次。
    for vigor, expected in ((55, "劲头充沛"), (65, "不太想继续闲着"), (90, "快歇不住了")):
        line = report(replace(on, vigor=vigor), 0).split("；")[0]
        assert expected in line and line.endswith(f"（体力 {vigor}）")
    assert heart.overslept(replace(on, energy=50)) == ""
    assert heart.overslept(replace(on, energy=config.FEEL_SLEEP_CAP - 1)) == ""  # 没到睡觉的上限：睡回来是应该的
    over = heart.overslept(replace(on, energy=config.FEEL_SLEEP_CAP))
    assert "再睡只回体力" in over and over.endswith(f"（精力 {round(config.FEEL_SLEEP_CAP)}）。") and not over.startswith("精力")
    assert heart.overslept(replace(on, energy=config.FEEL_SLEEP_CAP, vigor=config.FEEL_SLEEP_CAP)) == ""  # 两根都到了：睡够了，该醒了
