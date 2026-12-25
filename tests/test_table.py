"""牌桌：她下、他在页面上下（经身体的门转给工作室里的牌桌）、他的门给页面、回放。
工作室在进程内（studio/server.py），声明照 plugins/table/tools.toml；跑命令换成在这个进程里跑 plugins/table/game.py。
不出网（门只连本机）。"""

import json
import shutil
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from dfy import config
from dfy import events as ev
from dfy.clock import SimClock
from dfy.core import feel as feelmod
from dfy.devices import Signal, Signals, received
from dfy.door import CSP, Door
from dfy.events import EventLog
from dfy.inbox import Inbox
from dfy.plugins import McpPlugins
from dfy.recorder import Recorder
from dfy.replay import replay
from dfy.simworld import local
from dfy.tools.external import tools_from
from plugins.table import game
from studio import owntools
from studio.server import build_server as studio_server
from studio.workspace import Workspace

from .conftest import DAY
from .test_core_loop import Script, body

TABLE = Path(__file__).resolve().parent.parent / "plugins" / "table"
QUIET = ("", [])  # 没话说、什么都不调：安静的一轮，之后闲着
REST30 = ("", [("quiet", {"minutes": 30})])  # 歇着：牌桌上他动了叫得醒她
_logs: list[EventLog] = []


@pytest.fixture(autouse=True)
def _close_logs():
    yield
    while _logs:
        _logs.pop().close()


def at(hhmm):
    return local(DAY, hhmm)


def play(**args):
    """她在牌桌上下一步（用工具：下棋·下，参数放 with）。"""
    return ("use", {"block": "下棋", "do": "下", "with": args})


def he(hhmm, path, **body):
    """他在牌桌页面上的一次操作，经门到主循环时的样子。"""
    return Signal(at(hhmm), ev.DOOR, "game", True, path, {"body": body})


def studio(root: Path):
    """进程内的工作室：作品目录里装着牌桌（声明、页面），跑命令换成在这个进程里跑牌桌的代码。交回（MCP 服务，牌桌目录）。"""
    ws = Workspace(root, worker_uid=None)
    home = root / "工具" / "table"
    shutil.copytree(TABLE / "page", home / "page", dirs_exist_ok=True)
    shutil.copyfile(TABLE / "tools.toml", root / owntools.DECLARATION)

    def run(command, *, seconds=0, stdin=None, extra_env=None):
        args = json.loads((extra_env or {}).get("ARGS_JSON") or "{}")
        out = game.run(command.split()[-1], args, home / "状态.json", home / "page" / "table.json")
        return "退出状态：0\n" + json.dumps(out, ensure_ascii=False)

    ws.run = run
    return studio_server(ws), home


class Body:
    """模拟时钟上的身体，按脚本一轮一轮地回；接着装了牌桌的工作室。"""

    def __init__(self, tmp_path, turns, signals=()):
        self.clock = SimClock(at("10:00"))
        self.log = EventLog(tmp_path / "e.db")
        _logs.append(self.log)
        rec = Recorder(self.log, self.clock)
        self.script = Script(turns)
        srv, self.home = studio(tmp_path / "studio")
        self.plugins = McpPlugins({"studio": srv})
        inbox = Inbox()
        self.awake = body(rec, self.clock, self.script, inbox=inbox, signals=Signals(inbox.wake, list(signals)),
                          plugins=self.plugins, images_dir=tmp_path / "images")
        self.awake.boot()

    def run(self, until):
        self.awake.run_until(at(until))
        return self

    def state(self) -> dict:
        return game.load(self.home / "状态.json")

    def stimuli(self):
        return "\n".join(e.payload["text"] for e in self.log.of_kinds(ev.STIMULUS))


# ---- 牌桌那份代码自己 ----

def files(tmp_path):
    return tmp_path / "状态.json", tmp_path / "page" / "table.json"


def test_she_sets_up_a_game_and_plays(tmp_path):
    s, v = files(tmp_path)
    assert game.run("play", {}, s, v)["text"] == "牌桌上还没下过棋。能下的：五子棋、黑白棋。"
    out = game.run("play", {"start": "五子棋", "i_go_first": True}, s, v)
    assert out["text"].startswith("牌桌上摆好了一局。") and "我执黑（●）" in out["text"]
    assert out["waiting"] == "牌桌上有一局没下完的五子棋，轮到我"
    out = game.run("play", {"at": "h8"}, s, v)
    assert "上一步：你下在 H8。\n轮到他。" in out["text"] and out["text"].endswith("他下了会知道。")
    assert out["waiting"] == "牌桌上有一局没下完的五子棋，轮到他"
    view = json.loads(v.read_text(encoding="utf-8"))  # 他的页面看的：从他那边看
    assert (view["game"]["his"], view["game"]["turn"], view["game"]["moves"], view["game"]["last"]) == ("white", "white", 1, "H8")
    assert game.run("play", {"at": "H9"}, s, v) == {"error": "还没轮到我，轮到他。", "waiting": out["waiting"]}
    assert game.run("play", {"at": "H8", "resign": True}, s, v)["error"].startswith("一次只做一样")
    assert "还没下完" in game.run("play", {"start": "黑白棋"}, s, v)["error"]
    assert game.run("play", {"resign": True}, s, v) == {"text": "我认输了，这局五子棋他赢了。", "waiting": ""}
    assert game.run("play", {}, s, v)["text"].endswith("我认输了，他赢了。")
    assert "没有「象棋」" in game.run("play", {"start": "象棋"}, s, v)["error"]


def test_his_moves_come_through_the_door_and_stale_ones_are_refused(tmp_path):
    s, v = files(tmp_path)
    out = game.run("door", {"path": "start", "body": {"kind": "gomoku", "first": "him"}}, s, v)
    assert out["him"].startswith("他在牌桌上摆了一局。\n五子棋，我执白（○）") and out["waiting"].endswith("轮到他")
    gid = game.load(s)["game"]["id"]
    out = game.run("door", {"path": "move", "body": {"id": gid, "at": "H8"}}, s, v)
    assert out["him"].startswith("他在牌桌上下了一步。") and "上一步：他下在 H8。\n轮到我。" in out["him"]
    assert out["waiting"].endswith("轮到我")
    # 连点两下（没轮到他）、不是这一局的、没有的操作：不作数，照实拒，局面不动
    assert game.run("door", {"path": "move", "body": {"id": gid, "at": "H9"}}, s, v)["error"] == "现在轮到白方"
    assert game.run("door", {"path": "move", "body": {"id": gid + 9, "at": "A1"}}, s, v)["error"] == "这一局已经不在下了，刷新一下"
    assert "没有 fly" in game.run("door", {"path": "fly", "body": {"id": gid}}, s, v)["error"]
    assert game.load(s)["game"]["moves"] == ["H8"]
    # 他重开一局：没下完的那局收了
    out = game.run("door", {"path": "start", "body": {"kind": "othello", "first": "her"}}, s, v)
    assert out["him"].startswith("他把牌桌上没下完的那局收了，重新摆了一局。\n黑白棋，我执黑")
    assert game.load(s)["game"]["id"] == gid + 1
    out = game.run("door", {"path": "resign", "body": {"id": gid + 1}}, s, v)
    assert out == {"him": "牌桌上那局黑白棋，他认输了，我赢了。", "waiting": ""}
    assert game.run("door", {"path": "start", "body": {"kind": "chess", "first": "him"}}, s, v)["error"] == "牌桌上没有这种棋"


def test_a_broken_state_file_is_an_empty_table(tmp_path):
    s, v = files(tmp_path)
    s.write_text("不是 JSON", encoding="utf-8")
    assert game.load(s) == {"next": 1, "game": None}
    s.write_text(json.dumps({"next": 3, "game": {"kind": "gomoku", "moves": ["Z99"]}}), encoding="utf-8")
    assert game.load(s) == {"next": 3, "game": None}  # 摆不出来的局当成没有


# ---- 工作室：页面和门的声明 ----

def test_page_and_door_are_declared_in_tools_toml(tmp_path):
    (tmp_path / "tools.toml").write_bytes((TABLE / "tools.toml").read_bytes())
    [t], errors = owntools.load(tmp_path)
    assert errors == [] and (t.page, t.block) == ("工具/table/page", "下棋") and t.door.endswith("-m table door")
    assert t.placed["page"] == "工具/table/page" and t.placed["door"] is True
    base = '[[tool]]\nname = "x"\ndescribe = "我能。"\ncommand = "true"\n'
    for bad, why in (('page = "../outside"\n', "不带 .."), ('page = "/abs"\n', "page"), ('door = "go"\n', "和 page 一起写")):
        (tmp_path / "tools.toml").write_text(base + bad, encoding="utf-8")
        tools, errors = owntools.load(tmp_path)
        assert not tools and why in errors[0], (bad, errors)


def test_the_studio_runs_the_declared_door_and_hands_back_what_he_did(tmp_path):
    srv, home = studio(tmp_path)
    p = McpPlugins({"studio": srv})
    [t] = [x for x in p.list_tools()["studio"]["tools"] if x["name"] == "my_game"]
    assert t["meta"]["dfy"]["page"] == "工具/table/page" and t["meta"]["dfy"]["door"] is True
    by = {d.tool.name: d.tool for d in tools_from(p.list_tools())[0]}
    assert not by["studio_my_game"].work  # 和他一起下：不算去做别的事，她在那台上照样陪着他
    door = next(x for x in p.list_tools()["studio"]["tools"] if x["name"] == "door")
    assert door["meta"]["dfy"]["part_of"] == "他的门"  # 给身体用，不给她当工具
    r = p.call("studio", "door", {"tool": "game", "path": "start", "body": {"kind": "gomoku", "first": "him"}})
    assert not r["is_error"] and r["structured"]["him"].startswith("他在牌桌上摆了一局。")
    assert r["structured"]["waiting"] == "牌桌上有一局没下完的五子棋，轮到他"
    r = p.call("studio", "door", {"tool": "game", "path": "move", "body": {"id": 99, "at": "H8"}})
    assert r["is_error"] and "不在下了" in r["text"]
    assert p.call("studio", "door", {"tool": "nope", "path": "move", "body": {}})["is_error"]


# ---- 主循环：他来的事推给她 ----

def test_his_new_game_reaches_her_and_wakes_her_from_a_rest(tmp_path):
    b = Body(tmp_path, [REST30], [he("10:05", "start", kind="gomoku", first="her")]).run("10:10")
    [d] = [e.payload for e in b.log.of_kinds(ev.DOOR)]
    assert d == {"tool": "game", "path": "start", "body": {"kind": "gomoku", "first": "her"},
                 "received": received(at("10:05"))}
    assert "「下棋」那边有动静：\n他在牌桌上摆了一局。\n五子棋，我执黑（●）" in b.stimuli()
    assert "有事来了，回过神来。" not in b.stimuli()
    assert [(e.payload["act"], e.payload["why"]) for e in b.log.of_kinds(ev.ACT)][:2] == [("rest", "self"), ("up", "woke")]
    assert b.awake.state.tool_waits == (("studio_my_game", "牌桌上有一局没下完的五子棋，轮到我"),)


def test_a_game_back_and_forth(tmp_path):
    turns = [QUIET, ("我先来", [play(at="H8")]), QUIET, ("", [play(at="I8")])]
    b = Body(tmp_path, turns, [he("10:05", "start", kind="gomoku", first="her")]).run("10:06")
    b.awake.signals.deliver(he("10:10", "move", id=b.state()["game"]["id"], at="H9"))
    b.run("10:30")
    assert b.state()["game"]["moves"] == ["H8", "H9", "I8"]
    assert "他在牌桌上下了一步。" in b.stimuli() and "上一步：他下在 H9。\n轮到我。" in b.stimuli()
    used = [e.payload["action"] for e in b.log.of_kinds(ev.ACTION_START)]
    assert "studio_my_game" in used  # 她下：工作室里声明的「下棋·下」
    assert b.awake.state.tool_waits == (("studio_my_game", "牌桌上有一局没下完的五子棋，轮到他"),)


def test_his_refused_moves_are_not_told(tmp_path):
    b = Body(tmp_path, [QUIET]).run("10:01")
    b.awake.signals.deliver(he("10:02", "move", id=7, at="H8"))  # 没有这一局
    b.run("10:05")
    assert len(list(b.log.of_kinds(ev.DOOR))) == 1 and "牌桌" not in b.stimuli()
    io = [e.payload for e in b.log.of_kinds(ev.PLUGIN_IO) if e.payload.get("tool") == "door"]
    assert len(io) == 1 and io[0]["result"]["is_error"]


def test_asleep_she_is_not_woken_but_the_full_state_says_whose_turn(tmp_path):
    b = Body(tmp_path, [QUIET]).run("10:01")
    b.awake._act({"act": "sleep", "minutes": 30, "why": "self"})
    b.awake.signals.deliver(he("10:02", "start", kind="gomoku", first="him"))
    b.run("10:03")
    assert any("他在牌桌上摆了一局" in x for x in b.awake._q.held()) and not b.awake._q.waiting()
    assert "牌桌上有一局没下完的五子棋，轮到他。" in b.awake._waiting(at("10:03"))
    b.awake.signals.deliver(he("10:04", "move", id=b.state()["game"]["id"], at="H8"))
    b.run("10:05")
    assert "牌桌上有一局没下完的五子棋，轮到我。" in b.awake._waiting(at("10:05"))
    b.run("10:32")
    assert "他在牌桌上摆了一局" in b.stimuli()  # 攒着的醒来一起给


def test_a_game_is_replayed(tmp_path):
    turns = [QUIET, ("我先来", [play(at="H8")]), QUIET, ("", [play(resign=True)])]
    b = Body(tmp_path, turns, [he("10:05", "start", kind="gomoku", first="her")]).run("10:06")
    b.awake.signals.deliver(he("10:10", "move", id=b.state()["game"]["id"], at="H9"))
    b.run("10:30")
    assert b.state()["game"]["over"] == "resign"
    r = replay(b.log, reason="测试回放", persona=lambda: "我是它。", clock=b.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


# ---- 他的门 ----

class Hands:
    """门看的状态：一份只有事件表的身体。"""

    def __init__(self):
        self.clock = SimClock(at("10:00"))
        self.log = EventLog(":memory:")
        _logs.append(self.log)
        self.rec = Recorder(self.log, self.clock)

    @property
    def state(self):
        return self.rec.state


@pytest.fixture
def door(tmp_path):
    srv, home = studio(tmp_path / "studio")
    plugins = McpPlugins({"studio": srv})
    h = Hands()
    d = Door(Signals(threading.Event()), h.clock, host="127.0.0.1", port=0)
    pages = {"game": {"page": "工具/table/page", "door": True, "block": "下棋"},
             "view": {"page": "工具/table/page", "door": None, "block": None}}  # 一个只能看、不能操作的页面
    d.watch(lambda: h.state, lambda: pages, plugins)
    d.start()
    d.hands, d.home, d.plugins = h, home, plugins
    yield d
    d.stop()


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def get(d, path):
    req = urllib.request.Request(f"http://127.0.0.1:{d.port}{path}")
    try:
        with urllib.request.build_opener(_Stay).open(req, timeout=5) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def post(d, path, body, headers=None, raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{d.port}{path}", data=data, method="POST",
                                 headers={"Content-Type": "application/json"} | (headers or {}))
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        text = e.read()
        return e.code, json.loads(text) if e.headers.get_content_type() == "application/json" else text.decode()


def test_the_door_gives_the_declared_page_and_nothing_else(door):
    status, headers, page = get(door, "/game/")
    assert status == 200 and headers.get_content_type() == "text/html" and "牌桌".encode() in page
    assert headers["Content-Security-Policy"] == CSP and headers["X-Content-Type-Options"] == "nosniff"
    assert get(door, "/game")[0] == 302 and get(door, "/game")[1]["Location"] == "/game/"
    assert get(door, "/game/table.json")[0] == 404  # 还没下过：局面文件还没写
    game.run("play", {"start": "五子棋"}, door.home / "状态.json", door.home / "page" / "table.json")
    status, headers, view = get(door, "/game/table.json")
    assert status == 200 and json.loads(view)["game"]["kind"] == "gomoku"
    (door.home / "secret.txt").write_text("不给", encoding="utf-8")
    for bad in ("/game/../secret.txt", "/game/%2e%2e/secret.txt", "/game/a//b.html", "/game/x.py", "/nope/", "/Game/"):
        assert get(door, bad)[0] == 404, bad
    assert get(door, "/")[0] == 200  # 两个工具有页面：列出来


def test_the_door_tells_the_page_what_she_is_doing(door):
    h = door.hands

    def her():
        return json.loads(get(door, "/_her")[2])["her"]

    assert her() == "asleep"
    h.rec(ev.BOOT, {"downtime_seconds": None, "activity": None, "body": config.CORE_BODY})
    h.rec(ev.SESSION_START, {"kind": config.CORE_BODY, "system": ""})
    assert her() == "awake"
    h.rec(ev.ACT, {"act": "rest", "minutes": 20, "why": "self"})
    assert h.state.feel.mode == feelmod.REST and her() == "resting"
    h.rec(ev.ACT, {"act": "sleep", "minutes": 60, "why": "self"})
    assert her() == "asleep"


def test_his_actions_are_queued_for_the_main_loop(door):
    now = door.hands.clock.now()
    assert post(door, "/game/start", {"kind": "gomoku", "first": "him"}) == (200, {"ok": True})
    [sig] = door._signals.take(now)
    assert (sig.kind, sig.device, sig.why, sig.detail) == (ev.DOOR, "game", "start",
                                                           {"body": {"kind": "gomoku", "first": "him"}})
    assert post(door, "/view/start", {})[0] == 404  # 这个页面只能看
    assert post(door, "/nope/start", {})[0] == 404
    assert post(door, "/game/a/b", {})[0] == 404


def test_only_the_page_itself_may_post(door):
    ok = {"kind": "gomoku", "first": "him"}
    assert post(door, "/game/start", ok, {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert post(door, "/game/start", ok, {"Origin": "https://evil.example"})[0] == 403
    assert post(door, "/game/start", ok, {"Content-Type": "text/plain"})[0] == 415
    assert post(door, "/game/start", None, raw=b"[1]")[0] == 400
    assert post(door, "/game/start", None, raw=b"x" * (config.DOOR_MAX_BODY + 1))[0] == 400
    assert post(door, "/game/start", ok, {"Sec-Fetch-Site": "same-origin"})[0] == 200
    assert post(door, "/game/start", ok, {"Origin": f"http://127.0.0.1:{door.port}"})[0] == 200
    assert len(door._signals.take(door.hands.clock.now())) == 2


def test_before_the_body_is_watched_the_door_says_so():
    d = Door(Signals(threading.Event()), SimClock(at("10:00")), host="127.0.0.1", port=0)
    d.start()
    try:
        assert get(d, "/_her")[0] == 503 and get(d, "/game/")[0] == 404
    finally:
        d.stop()
