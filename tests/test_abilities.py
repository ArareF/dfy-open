"""身上有什么：工具名片（dfy/core/cards.py），写进系统提示的"# 工具名片"一节。
这里对账的是名片的块。"""

import importlib
import pkgutil

import dfy.tools
from dfy import events as ev
from dfy.core import cards
from dfy.simworld import local
from dfy.tools import NO_PARAMS, Tool, Toolbox

from .conftest import DAY
from .test_tools_external import next_session


def _tool(name: str, label: str = "变魔术") -> Tool:
    return Tool(name, "我能变魔术。", NO_PARAMS, label, run=lambda hands, args: "好了")


def _repo_tools() -> list[Tool]:
    found: dict[str, Tool] = {}
    for m in pkgutil.iter_modules(dfy.tools.__path__):
        for v in vars(importlib.import_module(f"dfy.tools.{m.name}")).values():
            for x in v if isinstance(v, (list, tuple)) else [v]:
                if isinstance(x, Tool):
                    found[x.name] = x
    return list(found.values())


def test_every_body_tool_has_a_block():
    """身体新加工具时记得给它归块（cards.BODY 里写一个做法），或者是她手上那几样接的（cards.HAND_INNER）；
    忘了也不会丢（自己成一块，名字就是工具名，tests/test_core_cards.py），只是名片上说法粗。"""
    acts = {a.tool for b in cards.BODY for a in b.actions}
    prefixes = tuple(b.prefix for b in cards.BODY if b.prefix) + (cards.OWN_PREFIX,)
    assert [t.name for t in _repo_tools()
            if t.name not in acts and t.name not in cards.HAND_INNER and not t.name.startswith(prefixes)] == []


def test_every_body_tool_has_a_scene():
    """身体新加工具时记得写它画成屋里的哪种样子（dfy/core/labels.py 的 _SCENE_OF，或者按插件前缀）：
    她不在他那台时客户端照这一份画（state 的 scene），监视器、手机以后也用。忘了就落到发呆那张，这里拦住。"""
    from dfy.core import labels

    prefixes = tuple(p + "_" for p in labels._SCENE_OF_PLUGIN)
    assert [t.name for t in _repo_tools() if t.name not in labels._SCENE_OF and not t.name.startswith(prefixes)] == []
    assert all(b.prefix.startswith(prefixes) for b in cards.BODY if b.prefix) and cards.OWN_PREFIX.startswith(prefixes)
    assert set(labels._SCENE_OF.values()) | set(labels._SCENE_OF_PLUGIN.values()) <= set(labels.SCENES)
    assert set(labels.CORE) <= set(labels._SCENE_OF)  # 歇、睡、整理、发呆
    assert [labels.scene_of(x) for x in (None, "", "sleep", "rest", "bili_open", "bili.open", "feeds_read", "studio_my_walk",
                                         "没见过的")] == ["idle", "idle", "asleep", "rest", "desk", "desk", "phone", "desk", "idle"]
    # 工作室里声明的工具先看它在名片的哪一块：新闻在手机上看，逛在电脑前
    assert labels.scene_of("studio_my_news_read", "新闻") == "phone" and labels.scene_of("studio_my_surf_open", "逛") == "desk"


def test_starter_tools_are_declared_the_way_the_runner_does_them(tmp_path):
    """逛、新闻的声明（plugins/tools.toml，新手装备）和跑它们的那份代码（plugins/run.py）对得上：声明都合法；
    每种做法都有她的说法、归在「逛」「新闻」两块里；做在正看着的那一页上的（on_page）就是 run.py 里去正看着的那一家、
    最近的视频那一家的那几样；命令跑的就是那个做法。"""
    import shutil

    from plugins import run
    from studio import owntools

    shutil.copyfile(run.HOME / "plugins" / "tools.toml", tmp_path / owntools.DECLARATION)
    tools, errors = owntools.load(tmp_path)
    assert errors == [] and {t.block for t in tools} == {"逛", "新闻"}
    assert all(t.do != "用" and not t.do.isascii() and t.output == "json" for t in tools)
    assert {t.kind for t in tools if t.card} == {"娱乐"}  # 每块都写了哪一类、名片上那一句
    surf = {t.name.removeprefix("surf_"): t for t in tools if t.block == "逛"}
    assert all(t.command.endswith(f"plugins.run surf {do}") for do, t in surf.items())
    assert {do for do, t in surf.items() if t.on_page} == (run.ON_PAGE - {"look_image"}) | {"look", "listen"}
    assert set(run.HANDS) <= set(surf) and {surf[v].do for v in run.HANDS} == set(run.HANDS.values())
    assert set(surf["search"].schema["properties"]["where"]["enum"]) == set(run.SITES)
    assert set(surf["post"].schema["properties"]["where"]["enum"]) == set(run.POST_SITES)


def test_in_frozen_system(awake_at):
    rig = awake_at("10:00")
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:01"))
    system = rig.events(ev.SESSION_START)[0].payload["system"]
    assert "# 工具名片" in system and "- 聊天（" in system
    assert "# 你身上有什么" not in system  # 旧的能力目录不再写进去
    assert "- 画画" not in system  # 没接 OpenAI 就没有这一块


def test_body_tool_change_shows_in_cards(awake_at):
    """不另说"我现在能……"：身体多了工具，下一段的名片照这次的工具写；
    重启接着这一段时少了哪块，跟着"断片了"那条照实说。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:01"))
    assert "magic" not in rig.events(ev.SESSION_START)[0].payload["blocks"]
    assert "我现在能" not in rig.events(ev.STIMULUS)[0].payload["text"]

    base = rig.awake._base
    rig.awake._base = Toolbox(list(base.tools()) + [_tool("magic")])
    next_session(rig)
    start = rig.events(ev.SESSION_START)[-1].payload
    assert "magic" in start["blocks"] and "- magic：我能变魔术。" in start["system"]  # 没归块的自己成一块

    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()  # 新的身体没有 magic
    rig.awake.boot()
    blackout = next(x for x in rig.awake._q.stims() if "身体停机维护了一阵" in x)
    assert "「magic」这会儿用不了" in blackout


def test_old_archive_gets_no_tool_news(awake_at):
    """旧档案（清醒期记过 capabilities）第一次接上：说身体换了，不把工具当成新多出来的。"""
    rig = awake_at("10:00")
    rig.log.append(rig.clock.now(), ev.BOOT, {"downtime_seconds": None, "body": "awake"})
    rig.log.append(rig.clock.now(), ev.CAPABILITIES, {"now": [], "added": [], "removed": [], "news": []})
    rig.awake.rec.sync()
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:01"))
    first = rig.events(ev.STIMULUS)[0].payload["text"]
    assert "你的身体换了一套" in first
    assert "我现在能" not in first and "工具块变了" not in first
