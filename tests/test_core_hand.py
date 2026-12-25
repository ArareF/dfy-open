"""她手上的那张工具表（dfy/core/hand.py）：永远是这几样、这个顺序，加工具不动它。"""

import json

from dfy.core import hand
from dfy.tools import Tool


def test_fixed_set_in_order():
    assert hand.NAMES == ("face", "quiet", "move", "sleep", "tidy", "recall", "note", "use")
    quiet = hand.SPEC[hand.QUIET]
    assert list(quiet.params["properties"]) == ["minutes"] and quiet.params["required"] == []


def test_schemas_are_stable_and_valid():
    a, b = hand.schemas(), hand.schemas()
    assert json.dumps(a, ensure_ascii=False) == json.dumps(b, ensure_ascii=False)  # 缓存要前缀一致
    for s in hand.SPECS:  # 照现有 Tool 的规矩查一遍：名字合法、参数是 object
        Tool(name=s.name, describe=s.describe, params=s.params, label=s.name, run=lambda h, a: "")


def test_use_shape():
    use = next(s for s in hand.SPECS if s.name == hand.USE)
    assert set(use.params["properties"]) == {"block", "say", "text"}
    assert use.params["required"] == ["say"]  # 「接着看」不用填块
