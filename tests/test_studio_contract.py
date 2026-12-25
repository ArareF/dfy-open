"""自制工具的结果契约（设计文档第 5 节，11-01）：output = "json" 的工具交回页 / 条目 / 图 / 时长，
身体照官方插件的样子记见闻、过遮挡，时长照实告诉它。"""

import base64
import hashlib
import json
from types import SimpleNamespace

from dfy import events as ev
from dfy.tools import Result
from dfy.tools.external import Outside
from studio.owntools import _one
from studio.server import own_result
from studio.workspace import Workspace, stopped

PNG = b"\x89PNG\r\n\x1a\n" + b"walk"


class FakeRec:
    def __init__(self):
        self.events = []
        self.state = SimpleNamespace(seen_keys=set())

    def __call__(self, kind, payload):
        self.events.append((kind, payload))


def _senses(hidden=False):
    return SimpleNamespace(hidden=lambda *_: (hidden, True), ad=lambda *_: None,
                           screen=lambda _s, title, text: "（这段读着不对劲，没往下看）" if hidden else text)


def test_declaration_takes_output_json():
    base = {"name": "walk", "describe": "我能走一段街景。", "command": "python3 walk.py"}
    assert _one(base).output == "text"
    assert _one(base | {"output": "json"}).output == "json"
    try:
        _one(base | {"output": "html"})
    except ValueError as e:
        assert "output 只能是 text 或 json" in str(e)
    else:
        raise AssertionError("output 写错了应该不收")


def test_own_result_shapes_page_images_and_minutes(tmp_path):
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "key").write_text("fake-key", encoding="utf-8")
    workspace = Workspace(tmp_path / "work", worker_uid=None, secrets_dir=secrets)
    (workspace.root / "strip.png").write_bytes(PNG)
    (workspace.root / "带凭证.png").write_bytes(PNG + b"fake-key")
    line = json.dumps({"text": "从高台寺往南走了八站", "page": {"title": "高台寺往南", "url": "https://maps.example/k",
                                                         "text": "石板坡，木格子门"},
                       "images": ["strip.png", "没有.png", "带凭证.png"], "minutes": 9}, ensure_ascii=False)
    got = own_result(workspace, f"退出状态：0\n调试输出\n{line}")
    s = got.structured_content
    assert s["page"] == {"title": "高台寺往南", "url": "https://maps.example/k",
                         "text": "从高台寺往南走了八站\n\n石板坡，木格子门", "links": []}
    assert s["minutes"] == 9
    assert s["frames"] == [{"file": hashlib.sha256(PNG).hexdigest() + ".png", "type": "image/png"}]
    text = got.content[0].text
    assert text.startswith("从高台寺往南走了八站") and "图 没有.png 没交" in text and "调试输出" not in text
    assert "图 带凭证.png 没交" in text and "凭证原文" in text
    assert base64.b64decode(got.content[1].data) == PNG


def test_own_result_carries_what_plugins_carry():
    """自制工具交回的格式和插件一样全：一页里的链接、图、分段、是不是搜索结果；动手的回执和链接；说不准做没做成；
    花的钱；在等她什么。交得不对的不交，照实说。"""
    page = {"title": "搜到的", "url": "https://s.example/?q=x", "text": "三条", "kind": "search", "part": 1, "parts": 3,
            "links": [{"n": 1, "text": "第一条"}, "不是表"], "images": [{"n": 1, "alt": "封面"}]}
    s = own_result(SimpleNamespace(), "退出状态：0\n" + json.dumps(
        {"page": page, "cost_usd": 0.02, "waiting": "牌桌上轮到我"}, ensure_ascii=False)).structured_content
    assert s["page"]["links"] == [{"n": 1, "text": "第一条"}] and s["page"]["images"] == [{"n": 1, "alt": "封面"}]
    assert (s["page"]["kind"], s["page"]["part"], s["page"]["parts"]) == ("search", 1, 3)
    assert s["cost_usd"] == 0.02 and s["waiting"] == "牌桌上轮到我"
    done = own_result(SimpleNamespace(), '退出状态：0\n{"done": "评论好了。", "url": "https://x.example/1", "waiting": ""}')
    assert done.content[0].text == "评论好了。" and done.structured_content == {"url": "https://x.example/1", "waiting": ""}
    assert not done.is_error
    unsure = own_result(SimpleNamespace(), '退出状态：0\n{"text": "点了发送，没等到结果", "unsure": true}')
    assert unsure.is_error and unsure.structured_content == {"unsure": True}
    bad = own_result(SimpleNamespace(), '退出状态：0\n{"text": "好了", "cost_usd": 99}')
    assert bad.structured_content is None and "cost_usd 要是 0 到" in bad.content[0].text


def test_own_result_falls_back_when_not_json():
    got = own_result(SimpleNamespace(), "退出状态：1\nTraceback ...")
    assert "Traceback" in got.content[0].text and "不是一个 JSON 对象" in got.content[0].text
    assert got.structured_content is None
    bad = own_result(SimpleNamespace(), '退出状态：2\n出错了\n{"text": "半截", "page": {"title": "没网址"}, "minutes": -1}')
    text = bad.content[0].text
    assert "退出状态：2" in text and "出错了" in text and "page 要是一张表，带 url" in text and "minutes 要是" in text


def test_own_result_says_a_stopped_run_was_stopped():
    """跑到时限被停了：照实说跑了多久、长的活放进后台任务，不说成"最后一行不是 JSON"。"""
    assert stopped(0.5).startswith("跑了 0.5 秒被停了（一次最多跑这么久）。")
    got = own_result(SimpleNamespace(), stopped(120) + "\n走到第三站")
    text = got.content[0].text
    assert text.startswith("跑了 120 秒被停了（一次最多跑这么久）。长的活放进后台任务（job_start），之后用 jobs 看它跑完没有。")
    assert "走到第三站" in text and "JSON" not in text and got.structured_content is None


def test_reply_without_receipt_is_uncertain_and_unicode_inside_a_page_is_preserved():
    for out in (stopped(60), '退出状态：1\n{"text":"半条回执'):
        lost = own_result(SimpleNamespace(), out, receipt=True)
        assert lost.is_error and lost.structured_content == {"unsure": True}
    page = own_result(SimpleNamespace(), '退出状态：0\n{"page":{"url":"https://x.com","text":"前\u2028后"}}')
    assert page.structured_content["page"]["text"] == "前\u2028后"


def test_body_records_own_tool_page_as_seen_and_says_minutes(tmp_path):
    result = {"is_error": False, "text": "从高台寺往南走了八站",
              "structured": {"page": {"title": "高台寺往南", "url": "https://maps.example/k",
                                      "text": "从高台寺往南走了八站\n\n石板坡", "links": []}, "minutes": 9}}
    rec = FakeRec()
    outside = Outside(rec, SimpleNamespace(call=lambda *_: result), _senses(), tmp_path)
    got = outside.call("studio", "my_walk", {})
    assert isinstance(got, str) and "高台寺往南" in got and "石板坡" in got
    assert got.endswith("这一段有 9 分钟。") and "wait" not in got
    outside.leave_all()
    seen = [p for k, p in rec.events if k == ev.SEEN]
    assert len(seen) == 1 and seen[0]["title"] == "高台寺往南" and seen[0]["url"] == "https://maps.example/k"
    assert seen[0]["platform"] == "maps.example" and seen[0]["source"] == "网上"


def test_body_keeps_frames_with_own_tool_items(tmp_path):
    name = hashlib.sha256(PNG).hexdigest() + ".png"
    result = {"is_error": False, "text": "翻了首页", "images": [{"data": base64.b64encode(PNG).decode()}],
              "structured": {"items": [{"title": "雨天的尾道", "url": "https://b.example/1", "summary": "散步"}],
                             "source": "B站", "frames": [{"file": name, "type": "image/png"}]}}
    rec = FakeRec()
    outside = Outside(rec, SimpleNamespace(call=lambda *_: result), _senses(), tmp_path)
    got = outside.call("studio", "my_bili_home", {})
    assert isinstance(got, Result) and got.text.startswith("翻了首页\n") and "雨天的尾道" in got.text
    assert got.images == ({"file": name, "type": "image/png", "dir": "seen"},)
    assert [p["title"] for k, p in rec.events if k == ev.SEEN] == ["雨天的尾道"]


def test_outward_write_is_screened_for_private_info(tmp_path):
    # 对外写的工具（level=write）先过泄露那一道：拦下就不调插件，照实告诉它
    from dfy.tools.external import tools_from
    listing = {"studio": {"ok": True, "tools": [
        {"name": "my_comment", "description": "", "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}},
         "meta": {"dfy": {"label": "发评论", "level": "write", "describe": "我能发一条评论。"}}},
        {"name": "read", "description": "", "input_schema": {"type": "object", "properties": {}},
         "meta": {"dfy": {"label": "工作室", "level": "read", "describe": "我能读文件。"}}}]}}
    declared, skipped = tools_from(listing)
    assert not skipped
    tools = {d.tool.name: d.tool for d in declared}
    called, checked = [], []

    def leak(where, content):
        checked.append((where, content))
        return ("某某区" in content, True, "")

    plugins = SimpleNamespace(call=lambda plugin, tool, args: called.append(tool) or {"is_error": False, "text": "发了"})
    senses = _senses()
    senses.leak = leak
    hands = SimpleNamespace(outside=Outside(FakeRec(), plugins, senses, tmp_path))
    assert "不能往外发" in tools["studio_my_comment"].run(hands, {"text": "他住在某某区"})
    assert called == []
    assert tools["studio_my_comment"].run(hands, {"text": "这条片子好看"}) == "发了" and called == ["my_comment"]
    assert tools["studio_read"].run(hands, {}) == "发了" and len(checked) == 2  # 只读的不判
    senses.leak = lambda *_: (True, False, "（这次没判成，也先拦下了）")
    assert "这会儿分不清" in tools["studio_my_comment"].run(hands, {"text": "x"})


def test_legacy_tools_share_cards_without_rewriting_or_displacing_her_tools(tmp_path):
    from studio import owntools

    def entry(name, extra=""):
        return f'[[tool]]\nname = "{name}"\ndescribe = "我能用 {name}"\ncommand = "python3 {name}.py"\n{extra}\n'

    source = entry("walk", 'page = "街道/page"\non_page = true\nrequired = ["city"]\n[tool.params.city]\ntype = "string"')
    source += "".join(entry(n) for n in ("walked", "route_walk", "bili_sheet", "bili_frames", "youtube_sheet",
                                         "ytread", "livecam", "hear", "sound", "scene"))
    source += entry("revisit", 'block = "故地"\ndo = "再去"')
    source += entry("my_route", 'block = "街景"\ndo = "散步"\nkind = "创作"\ncard = "我想画沿途的风景时"')
    source += "".join(entry(f"other{i}") for i in range(owntools.MAX_TOOLS - 4))
    path = tmp_path / "tools.toml"
    path.write_text(source, encoding="utf-8")
    tools, errors = owntools.load(tmp_path)
    assert not errors and path.read_text(encoding="utf-8") == source
    by = {t.name: t for t in tools}
    assert by["revisit"].placed == {"block": "故地", "do": "再去"}
    assert by["my_route"].do == "散步" and by["my_route"].card == "我想画沿途的风景时"
    walk = by["walk"]
    assert walk.placed == {"block": "街景", "do": "散步2", "alias": "walk", "page": "街道/page", "on_page": True}
    assert walk.tool_name == "my_walk" and walk.command == "python3 walk.py" and walk.schema["required"] == ["city"]
    assert by["other0"].placed == {}
    grouped = [(t.block, t.do) for t in tools if t.alias]
    assert len(grouped) == len(set(grouped)) == 11 and {b for b, _ in grouped} == {"街景", "视频", "声音"}
    assert by["bili_frames"].do == "B站整片" and by["sound"].do == "看声谱"


def test_grouped_media_survives_old_calls_without_reusing_stale_files(tmp_path, monkeypatch):
    from dfy.core.cards import Cards
    from dfy.plugins import McpPlugins
    from dfy.tools import Toolbox
    from dfy.tools.external import tools_from
    from studio.server import build_server
    from .test_tools_external import Ear

    ws = Workspace(tmp_path / "tools", worker_uid=None)
    (ws.root / "tools.toml").write_text("".join(
        f'[[tool]]\nname="{name}"\ncommand="{name}"\ndescribe="我的声音工具"\n'
        for name in ("sound", "scene")), encoding="utf-8")
    (ws.root / "上次.png").write_bytes(PNG)
    monkeypatch.setattr("studio.server.time.time_ns", lambda: (ws.root / "上次.png").stat().st_mtime_ns + 1)

    def run(command, *, seconds, stdin, extra_env):
        assert command == "sound" and json.loads(extra_env["ARGS_JSON"]) == {}
        (ws.root / "声谱.png").write_bytes(PNG)
        (ws.root / "片段.ogg").write_bytes(b"OggS")
        return "退出状态：0\n成品→声谱.png，片段.ogg 上次.png https://example.com/图.png"

    monkeypatch.setattr(ws, "run", run)
    plugins = McpPlugins({"studio": build_server(ws)})
    declared, skipped = tools_from(plugins.list_tools())
    assert not skipped
    cards = Cards(Toolbox(d.tool for d in declared))
    assert "声音" in cards.blocks and "sound" not in cards.blocks
    assert [a.tool for a in cards.lookup("sound").actions] == ["studio_my_sound"]
    ear = Ear("海浪")
    hands = SimpleNamespace(outside=Outside(FakeRec(), plugins, _senses(), tmp_path, declared, ear=ear))
    _, silent = cards.call(hands, {"block": "sound", "do": "用"}, night=False)
    assert len(silent.images) == 1 and not ear.asked and "没有更新" in silent.text
    _, both = cards.call(hands, {"block": "声音", "do": "看声谱", "with": {"listen": True}}, night=False)
    assert both.images == silent.images and "海浪" in both.text
    assert len(ear.asked) == 1 and ear.asked[0][0] == b"OggS"
