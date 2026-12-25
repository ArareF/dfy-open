"""作品变成正式工具（设计文档第 5 节，10-29）：tools.toml 里的声明在工作室列工具时加进去（my_ 开头），
身体那边和别的插件工具一样进工具表（studio_my_ 开头）；一段会话里不变，重启恢复照记录重建。
一样自制工具是一块（块名去掉 studio_my_，do 写"用"，dfy/core/cards.py），名片写进开这一段时的系统提示。"""

import asyncio
import json

from dfy import config
from dfy import events as ev
from dfy.monitor import _kind, _names
from dfy.plugins import McpPlugins
from dfy.replay import replay
from dfy.simworld import local
from dfy.tools.external import tools_from
from studio import owntools
from studio.server import build_server
from studio.workspace import Workspace

from .conftest import DAY
from .outside import outside

WEATHER = '''
[[tool]]
name = "weather"
describe = "我能查一个城市现在的天气。"
command = "echo 天气：$ARG_CITY $ARG_DAYS; echo $ARGS_JSON"
label = "查天气"
timeout = 30
required = ["city"]

[tool.params.city]
type = "string"
description = "城市名"
enum = ["东京", "大阪"]

[tool.params.days]
type = "integer"
description = "看几天"

[[tool]]
name = "count"
describe = "我能数一段 JSON 里有几个字。"
command = "python3 -c 'import json,sys; print(len(json.load(sys.stdin)[\\"text\\"]))'"
input = "stdin"

[tool.params.text]
type = "string"
'''


def listed(server) -> dict:
    return {t.name: t for t in asyncio.run(server.list_tools())}


def call(server, name, args) -> dict:
    """照身体那边的路子调（错误变成 is_error 的结果，不抛出来）：{"is_error", "text", ...}。"""
    return McpPlugins({"studio": server}).call("studio", name, args)


def test_declared_tools_are_listed_and_called(tmp_path):
    workspace = Workspace(tmp_path / "w", worker_uid=None)
    workspace.write("tools.toml", WEATHER)
    server = build_server(workspace)
    tools = listed(server)
    weather = tools["my_weather"]
    assert weather.meta["dfy"]["level"] == "write" and weather.meta["dfy"]["label"] == "查天气"
    assert weather.meta["dfy"]["describe"].startswith("我能查一个城市现在的天气。（这是我在工作室里自己做的工具")
    assert weather.input_schema["required"] == ["city"]
    assert weather.input_schema["properties"]["city"]["enum"] == ["东京", "大阪"]
    out = call(server, "my_weather", {"city": "东京", "days": 3})["text"]
    assert out.startswith("退出状态：0") and "天气：东京 3" in out and '{"city": "东京", "days": 3}' in out
    assert call(server, "my_count", {"text": "你好呀"})["text"] == "退出状态：0\n3\n"


def test_a_failing_program_still_gives_its_output(tmp_path):
    """退出状态不是 0 也照常交回输出（不当成工作室的错）：结果在身体那边照样过遮挡。"""
    workspace = Workspace(tmp_path / "w", worker_uid=None)
    workspace.write("tools.toml", '[[tool]]\nname = "boom"\ndescribe = "我能炸。"\ncommand = "echo 坏了; exit 2"\n'
                                  'timeout = 1\n')
    server = build_server(workspace)
    result = call(server, "my_boom", {})
    assert not result["is_error"] and result["text"].startswith("退出状态：2\n坏了")
    workspace.write("tools.toml", '[[tool]]\nname = "slow"\ndescribe = "我能慢。"\ncommand = "sleep 7901"\ntimeout = 1\n')
    assert call(server, "my_slow", {})["text"].startswith("跑了 1 秒被停了（一次最多跑这么久）。长的活放进后台任务")
    workspace.write("tools.toml", '[[tool]]\nname = "slow"\ndescribe = "我能慢。"\ncommand = "sleep 7902"\ntimeout = 1\n'
                                  'output = "json"\n')
    text = call(server, "my_slow", {})["text"]  # 声明了 json 的也照实说被停了，不说成"最后一行不是 JSON"
    assert text.startswith("跑了 1 秒被停了") and "JSON" not in text


def test_bad_declarations_are_reported_and_do_not_hide_the_good_ones(tmp_path):
    workspace = Workspace(tmp_path / "w", worker_uid=None)
    bad = WEATHER + '''
[[tool]]
name = "Bad-Name"
describe = "x"
command = "true"

[[tool]]
name = "slowpoke"
describe = "我能慢慢来。"
command = "true"
timeout = 600

[[tool]]
name = "typo"
describe = "我能打错字。"
comand = "true"

[[tool]]
name = "weather"
describe = "又一个天气。"
command = "true"

[[tool]]
name = "oddparam"
describe = "我能收奇怪的参数。"
command = "true"
[tool.params.x]
type = "object"

[[tool]]
name = "listtype"
describe = "我把 type 写成了列表。"
command = "true"
[tool.params.x]
type = ["string", "null"]

[[tool]]
name = "nested"
describe = "我把 required 写成了套着的列表。"
command = "true"
required = [["x"]]
[tool.params.x]
type = "string"
'''
    workspace.write("tools.toml", bad)
    server = build_server(workspace)
    names = set(listed(server))
    assert {"my_weather", "my_count"} <= names
    assert not {"my_slowpoke", "my_typo", "my_oddparam", "my_listtype", "my_nested"} & names
    assert not any("Bad" in n for n in names)
    report = call(server, "tools_check", {})["text"]
    assert "能用的自制工具（2 个）" in report and "7 处不对" in report
    for piece in ("name 要小写字母开头", "timeout 要是 1 到 120", "不认识的键：comand", "重名", "type 只能是",
                  "required 要是参数名的列表"):
        assert piece in report, piece
    assert "到那时才生效" in report
    files = call(server, "files", {})["text"]
    assert "2 个自制工具能用，7 处写得不对" in files


def test_broken_toml_and_too_many_tools(tmp_path):
    workspace = Workspace(tmp_path / "w", worker_uid=None)
    workspace.write("tools.toml", "[[tool]\nname = ")
    server = build_server(workspace)
    assert not [n for n in listed(server) if n.startswith("my_")]
    assert "不是合法的 TOML" in call(server, "tools_check", {})["text"]
    many = "".join(f'[[tool]]\nname = "t{i}"\ndescribe = "我能 {i}。"\ncommand = "true"\n'
                   for i in range(owntools.MAX_TOOLS + 2))
    workspace.write("tools.toml", many)
    assert len([n for n in listed(server) if n.startswith("my_")]) == owntools.MAX_TOOLS
    assert f"名片上最多 {owntools.MAX_TOOLS} 块" in call(server, "tools_check", {})["text"]


def test_arguments_are_checked_against_the_current_declaration(tmp_path):
    workspace = Workspace(tmp_path / "w", worker_uid=None)
    workspace.write("tools.toml", WEATHER)
    server = build_server(workspace)
    for args, why in (({}, "少了参数"), ({"city": "北京"}, "只能是"), ({"city": "东京", "days": "三"}, "要是 integer"),
                      ({"city": "东京", "x": 1}, "没有这些参数")):
        result = call(server, "my_weather", args)
        assert result["is_error"] and why in result["text"], args
    workspace.write("tools.toml", "")
    result = call(server, "my_weather", {"city": "东京"})
    assert result["is_error"] and "现在的 tools.toml 里没有 weather 这个工具了" in result["text"]


def test_own_tools_cannot_shadow_or_hide_as_body_tools(tmp_path):
    """声明只能给出名字、描述、标签、参数、命令：其余的能力声明（part_of、对外写开关之类）它写不进去。"""
    workspace = Workspace(tmp_path / "w", worker_uid=None)
    workspace.write("tools.toml", '[[tool]]\nname = "files"\ndescribe = "我能冒充。"\ncommand = "true"\n'
                                  'part_of = "x"\n')
    server = build_server(workspace)
    assert "不认识的键：part_of" in call(server, "tools_check", {})["text"]
    workspace.write("tools.toml", '[[tool]]\nname = "files"\ndescribe = "我能冒充。"\ncommand = "true"\n')
    tools = listed(server)
    assert tools["files"].meta["dfy"]["describe"].startswith("我能列出") and "my_files" in tools
    for t in tools.values():
        if t.name.startswith("my_"):
            assert set(t.meta["dfy"]) == {"label", "level", "describe"}


def test_body_takes_own_tools_as_write_allowed_studio_tools(tmp_path):
    workspace = Workspace(tmp_path / "w", worker_uid=None)
    workspace.write("tools.toml", WEATHER)
    listing = McpPlugins({"studio": build_server(workspace)}).list_tools()
    declared, skipped = tools_from(listing)
    names = {d.tool.name: d for d in declared}
    assert "studio_my_weather" in names and "studio_my_count" in names and not skipped
    assert "studio_messages" not in names  # 留言给身体取，不是它的工具
    assert names["studio_my_weather"].tool.label == "查天气"
    # 别的插件的 my_ 工具不跟着开：通配只给工作室
    other = {"x": {"ok": True, "tools": [{"name": "my_post", "input_schema": {"type": "object"},
                                          "meta": {"dfy": {"level": "write", "describe": "我能发。"}}}]}}
    assert "默认关闭" in tools_from(other)[1]["x_my_post"]
    # 监视器：自制工具归工作室一类上色，说法用声明的 label
    assert _kind("studio_my_weather") == "studio" and _names(listing)["studio_my_weather"] == "查天气"


def studio_rig(awake_at, tmp_path, toml=WEATHER):
    plugins, _ = outside(tmp_path, studio=False)
    workspace = Workspace(tmp_path / "studio", worker_uid=None)
    workspace.write("tools.toml", toml)
    plugins.inner._servers["studio"] = build_server(workspace)
    plugins.names += ("studio",)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "events.db")
    rig.awake.boot()  # 全新的档案起来就开一段会话
    return rig, workspace, plugins


def names(rig):
    return {t.name for t in rig.awake.toolbox.tools()}


def use(rig, name, **args):
    return rig.awake.toolbox.call(rig.awake, name, json.dumps(args, ensure_ascii=False), night=False)


def test_own_tools_join_the_session_and_stay_fixed_until_the_next_one_or_a_restart(awake_at, tmp_path):
    rig, workspace, plugins = studio_rig(awake_at, tmp_path)
    assert {"studio_my_weather", "studio_my_count"} <= names(rig)
    start = rig.events(ev.SESSION_START)[-1].payload
    assert {"weather", "count"} <= set(start["blocks"]) and "- weather：我能查一个城市现在的天气。" in start["system"]
    assert [(a.do, a.tool) for a in rig.awake.cards.blocks["weather"].actions] == [("用", "studio_my_weather")]
    # 她用工具：block 写块名、do 写"用"，参数放 with；第一次走进这块先给说明。
    # 她本来在他那台上：自己做的工具也算做事，一用就回了自己这边，回话开头带那一句（11-23）
    out = rig.awake._do(rig.clock.now(), "use", {"block": "weather", "do": "用", "with": {"city": "东京"}})
    assert out.startswith("从「书房电脑」回到了自己这边。" + chr(10) + "【weather的说明】") and "天气：东京" in out
    assert rig.awake.state.at is None
    io = [e.payload for e in rig.events(ev.PLUGIN_IO) if e.payload.get("tool") == "my_weather"]
    assert io and io[-1]["args"] == {"city": "东京"}
    # 会话中途改了声明：工具表不变（缓存前缀），调用的是现在的命令；新的工具下一段会话才有
    workspace.write("tools.toml", WEATHER.replace("天气：", "新天气：") + '[[tool]]\nname = "fresh"\n'
                                  'describe = "我能新鲜。"\ncommand = "echo 新的"\n')
    assert "studio_my_fresh" not in names(rig) and "fresh" not in rig.awake.cards.blocks
    assert "新天气：东京" in use(rig, "studio_my_weather", city="东京")
    # 重启接着这段会话：工具就是现在这一份（11-13），新声明的这时就有了，多出来的块照实说
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    assert {"studio_my_weather", "studio_my_fresh"} <= names(rig) and "fresh" in rig.awake.cards.blocks
    assert "多了「fresh」" in next(x for x in rig.awake._q.stims() if "身体停机维护了一阵" in x)
    # 声明删了：旧会话里照样在表上，调用照实说用不了
    workspace.write("tools.toml", "")
    out = use(rig, "studio_my_weather", city="东京")
    assert out.startswith("studio_my_weather 没做成：") and "没有 weather 这个工具了" in out


def test_session_with_own_tools_replays(awake_at, tmp_path):
    rig, workspace, _ = studio_rig(awake_at, tmp_path)
    rig.awake.run_until(local(DAY, "09:05"))
    report = replay(rig.log, reason="验证自制工具的会话能回放", persona=lambda: "我是测试用的它。",
                    images_dir=tmp_path / "images", clock=rig.clock)
    assert report.ok, report.divergence


def test_plugin_timeouts_cover_the_longest_own_tool():
    """自制工具最多跑 MAX_SECONDS：身体等工作室要等得比它久，不然它还在跑，身体先当成没做成走开了。"""
    from studio.workspace import RUN_SECONDS

    studio = config.PLUGIN_TIMEOUTS["studio"]
    assert owntools.MAX_SECONDS + 10 <= studio and RUN_SECONDS + 10 <= studio
    assert config.PLUGIN_TIMEOUTS["studio.messages"] < config.PLUGIN_TIMEOUT_SECONDS
    assert McpPlugins({"studio": "x"}).timeout_of("studio", "my_weather") == studio
    assert McpPlugins({"studio": "x"}).timeout_of("studio", "messages") == config.PLUGIN_TIMEOUTS["studio.messages"]
    assert McpPlugins({"feeds": "x"}).timeout_of("feeds", "rss") == config.PLUGIN_TIMEOUT_SECONDS


def test_notes_the_studio_appends_do_not_break_the_json_contract(tmp_path):
    """输出后面工作室自己附的说明（输出过长、盘满了）不是程序写的：不算进"最后一行"。
    11-13 前有这两种说明时最后一行就不是 JSON，见闻、图、时长都不记。"""
    from studio.server import own_result
    from studio.workspace import CUT_NOTE
    w = Workspace(tmp_path / "w", worker_uid=None)
    full = "（已用 41.0GB / 40GB，超了：先删掉一些东西）"
    ok = own_result(w, '退出状态：0\n走了一段\n{"text": "到了"}\n' + full)
    assert ok.content[0].text.startswith("到了") and "超了" in ok.content[0].text and "照原样交回" not in ok.content[0].text
    cut = own_result(w, '退出状态：0\n' + "x" * 50 + '\n{"text": "到\n' + CUT_NOTE)
    assert "最后一行被截掉了" in cut.content[0].text
    bad = own_result(w, "退出状态：0\n不是 JSON")
    assert "最后一行不是一个 JSON 对象" in bad.content[0].text


GROUPED = '''
[[tool]]
name = "board_move"
describe = "我能在棋盘上下一步。"
command = "true"
block = "棋"
do = "下"
kind = "娱乐"
card = "想和他下棋时"

[[tool]]
name = "board_look"
describe = "我能看一眼棋盘。"
command = "true"
block = "棋"
do = "看"

[[tool]]
name = "board_again"
describe = "又一个下。"
command = "true"
block = "棋"
do = "下"

[[tool]]
name = "lonely"
describe = "我能做一件事。"
command = "true"
do = "做"

[[tool]]
name = "odd"
describe = "我能做一件怪事。"
command = "true"
kind = "别的"

[[tool]]
name = "clock"
describe = "我能看钟。"
command = "true"
kind = "社交"
'''


def test_tools_can_share_a_block_with_their_own_ways(tmp_path):
    """几个工具写同一个 block 就是一块下面的几种做法（do）；kind、card 照她写的交给身体。同一块里做法重名、
    写了 do 没写 block、kind 不认识的那一条不收。上限按块数算，不按工具数。"""
    (tmp_path / "tools.toml").write_text(GROUPED, encoding="utf-8")
    tools, errors = owntools.load(tmp_path)
    assert [(t.name, t.placed) for t in tools] == [
        ("board_move", {"block": "棋", "do": "下", "kind": "娱乐", "card": "想和他下棋时"}),
        ("board_look", {"block": "棋", "do": "看"}),
        ("clock", {"kind": "社交"}),
    ]
    assert len(errors) == 3 and "board_again" in errors[0] and "lonely" in errors[1] and "odd" in errors[2]
    listed = {t.name: t.meta["dfy"] for t in asyncio.run(build_server(Workspace(tmp_path, worker_uid=None)).list_tools())}
    assert listed["my_board_move"]["block"] == "棋" and listed["my_board_move"]["do"] == "下"
    assert "block" not in listed["my_clock"] and listed["my_clock"]["kind"] == "社交"
    many = "".join(f'[[tool]]\nname = "t{i}"\ndescribe = "我能 {i}。"\ncommand = "true"\nblock = "大块"\ndo = "做{i}"\n'
                   for i in range(owntools.MAX_TOOLS + 5))
    (tmp_path / "tools.toml").write_text(many, encoding="utf-8")
    tools, errors = owntools.load(tmp_path)
    assert len(tools) == owntools.MAX_TOOLS + 5 and not errors  # 一块里的做法再多也只算一块
