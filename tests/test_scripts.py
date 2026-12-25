"""脚本的测试：scripts/simulate_day.py 用假模型能跑完一天（假世界、身体和脚本一漂移，这里先发现）；
scripts/leak_samples.py 挑对了泄露关拦下的、带坐标或地址的那几次，全程纯只读不写留痕。"""

import json
import re
import runpy
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from dfy import events as ev
from dfy.events import EventLog

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "simulate_day.py"
LEAK_SCRIPT = SCRIPT.with_name("leak_samples.py")


def test_simulate_day_runs_through(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    runpy.run_path(str(SCRIPT), run_name="__main__")
    out = capsys.readouterr().out
    assert re.search(r"共 \d+ 条事件", out)
    said = re.findall(r"message_out\s+text=([^,]*)", out)
    # 发出去的都是对他说的话：假模型不再写"想："开头的心里话（清醒时正文都会发出去）
    assert said and not [x for x in said if x.startswith("想：")]


def _leak_archive(path: Path) -> None:
    """拦下四次：参数带坐标的、带地址的、判成住址或常去地点（place）的、只是普通私事的；另放行一次带坐标的。
    同一轮的两个调用，判断记在哪个结果前面就算哪一次的。"""
    log = EventLog(path)
    t = datetime(2026, 11, 20, 5, 3, tzinfo=timezone.utc)  # 东京 14:03

    def turn(*calls):
        log.append(t, ev.TURN, {"content": "", "tool_calls": [
            {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
            for cid, name, args in calls]})

    def judged(blocked, where, p, kind=None):
        log.append(t, ev.SENSE, {"layer": "reflex", "question": "leak", "by": "jev", "where": where, "part": 0, "p": p,
                                 "blocked": blocked, "checked": True, **({"kind": kind} if kind else {})})

    def result(cid, name, text):
        log.append(t, ev.TOOL_RESULT, {"call_id": cid, "name": name, "content": text})

    turn(("c1", "say_in", {"text": "我在 35.65858,139.74543 这边"}))
    judged(True, "某群（群里的人都看得到）", 0.91, "name")
    result("c1", "say_in", "say_in 没做：要说的话里像是带着私人信息，身体拦下了（最像是真实姓名，不一定判得准）。")
    turn(("c2", "draw", {"prompt": "夕阳下的猫"}), ("c3", "surf_open", {"url": "https://maps.example/?q=某町1丁目"}))
    judged(False, "draw（描述要发给 OpenAI）", 0.02)
    result("c2", "draw", "画好了")
    judged(True, "surf_open", 0.88, "other")
    result("c3", "surf_open", "前面一句\nsurf_open 没做：要发出去的内容里像是带着私人信息，身体拦下了（说不准是哪一类）。")
    turn(("c4", "listen", {"want": "他家楼下那家店的歌"}))
    judged(True, "listen（想要什么样的要发给谷歌）", 0.77, "place")
    result("c4", "listen", "listen 没做：想要什么样的那句里像是带着私人信息，身体拦下了。")
    turn(("c5", "ask_claude", {"task": "帮我记住密码 hunter2"}))
    judged(True, "ask_claude（要交给外面的模型）", 0.99, "secret")
    result("c5", "ask_claude", "ask_claude 没做：身体拦下了。")
    turn(("c6", "surf_open", {"url": "https://maps.example/@35.68123,139.76712"}))
    judged(False, "surf_open", 0.1)
    result("c6", "surf_open", "打开了")
    log.close()


def _accesses(db: Path) -> list:
    log = EventLog(db, readonly=True)
    try:
        return list(log.of_kinds(ev.ACCESS))
    finally:
        log.close()


def test_leak_samples_picks_blocked_calls_with_coordinates_or_addresses(tmp_path, monkeypatch, capsys):
    db = tmp_path / "events.db"
    _leak_archive(db)
    monkeypatch.setattr(sys, "argv", [str(LEAK_SCRIPT), str(db)])
    runpy.run_path(str(LEAK_SCRIPT), run_name="__main__")
    out = capsys.readouterr().out
    assert out.rstrip().endswith("一共拦下 4 次，其中带坐标、地址的 3 次")
    assert "35.65858,139.74543" in out and "某町1丁目" in out and "他家楼下那家店的歌" in out
    assert "hunter2" not in out and "35.68123" not in out and "夕阳下的猫" not in out
    first, second, third = (out.split(f"[{n}]")[1] for n in (1, 2, 3))
    assert "11-20 14:03" in first and "say_in" in first and "某群（群里的人都看得到）" in first and "0.91" in first
    assert "真实姓名" in first and "身体拦下了（最像是真实姓名" in first
    assert "surf_open 没做" in second and "前面一句" not in second and "说不准" in second
    assert "住址或常去的具体地点" in third
    assert _accesses(db) == []


def test_leak_samples_runs_from_stdin_silently(tmp_path, monkeypatch, capsys):
    """从标准输入喂进去跑（服务器上的镜像里还没有这个脚本时，python - 的 __file__ 是 "<stdin>"，也可能没有）也能用，
    不往 sys.path 里插奇怪的目录，也不写留痕。"""
    db = tmp_path / "events.db"
    _leak_archive(db)
    code = compile(LEAK_SCRIPT.read_text(encoding="utf-8"), "<stdin>", "exec")
    monkeypatch.setattr(sys, "path", list(sys.path))
    before = list(sys.path)
    for given in ({"__file__": "<stdin>"}, {}):
        monkeypatch.setattr(sys, "argv", ["-", str(db)])
        exec(code, {"__name__": "__main__"} | given)
        assert "一共拦下 4 次，其中带坐标、地址的 3 次" in capsys.readouterr().out
        assert sys.path == before  # 没有真的脚本文件：不调路径
    assert _accesses(db) == []


def test_client_release_takes_paths_from_environment(monkeypatch):
    from runpy import run_path

    monkeypatch.setenv("DFY_GODOT", "fixture/godot")
    monkeypatch.setenv("DFY_CLIENT_RELEASE_SERVER", "fixture@example.test")
    module = run_path(str(Path(__file__).resolve().parents[1] / "scripts/release_client.py"))
    assert module["GODOT"] == Path("fixture/godot")
    assert module["SERVER"] == "fixture@example.test"


def test_client_release_rejects_a_partial_desktop_export(tmp_path, monkeypatch):
    """Godot 只写出了 exe 就返回成功，不应继续制作安装包。"""
    from scripts import release_client

    monkeypatch.setattr(release_client, "EXPORT_DIR", tmp_path / "client")
    monkeypatch.setattr(release_client, "TMP_DIR", tmp_path / "tmp")
    monkeypatch.setattr(release_client, "run", lambda args, **kw: args[-1].write_bytes(b"MZ"))
    monkeypatch.setattr(release_client, "ears", lambda: pytest.fail("导出不完整却开始打包耳朵"))
    with pytest.raises(SystemExit, match=r"\.pck"):
        release_client.export("test")


def test_studio_manual_names_the_installed_site_examples():
    root = Path(__file__).resolve().parents[1] / "studio"
    manual = (root / "手册.md").read_text(encoding="utf-8")
    for installed, public in (("examples/page.html", "examples/page.html"), ("theme/site.js", "/_theme/site.js")):
        assert (root / installed).is_file()
        assert public in manual


def test_documents_named_in_the_index_exist():
    repo = SCRIPT.parents[1]
    index = repo / "CLAUDE.md"
    if not index.is_file():
        pytest.skip("运行镜像不含仓库文档")
    listed = index.read_text(encoding="utf-8")
    paths = set(re.findall(r"`((?:docs|client|种子)/[^`*]+\.(?:md|html))`", listed))
    assert "docs/部署.md" in paths
    assert [p for p in sorted(paths) if not (repo / p).is_file()] == []


SEEN_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "clear_old_seen.py"


def test_clear_old_seen_deletes_only_old_pictures_nobody_holds(tmp_path, monkeypatch, capsys):
    """11-29 以前攒下的：根下只在群里出现过的、web/ 里不是她画的做的，一周以前的才删；他私信发的、收藏在身体这边的、
    她画的、认不出来历的、这一周的都留着。不加 --apply 只数。"""
    import os
    import time

    from dfy import config
    from dfy.clock import SimClock
    from dfy.recorder import Recorder
    from dfy.simworld import local

    from .conftest import DAY

    data = tmp_path / "data"
    root, web = data / "images", data / "images" / "web"
    web.mkdir(parents=True)
    names = {"group": root / "g.png", "both": root / "b.png", "his": root / "h.png", "kept": root / "k.mp4",
             "unknown": root / "u.png", "new": root / "n.png", "page": web / "p.png", "drawn": web / "d.png",
             "gif": web / "a.gif"}
    old = time.time() - config.SEEN_IMAGES_KEEP.total_seconds() - 60
    for key, path in names.items():
        path.write_bytes(b"x")
        if key != "new":
            os.utime(path, (old, old))
    rec = Recorder(EventLog(data / "events.db"), SimClock(local(DAY, "10:00")))
    pics = lambda *keys: [{"file": names[k].name, "type": "image/png"} for k in keys]  # noqa: E731
    rec(ev.GROUP_IN, {"kind": "message", "channel": "qq:1", "images": pics("group", "both", "kept", "new")})
    rec(ev.MESSAGE_IN, {"text": "看", "images": pics("both", "his")})
    rec(ev.COLLECT, {"op": "add", "file": names["kept"].name, "description": "好玩", "storage": "身体"})
    rec(ev.DRAW, {"file": names["drawn"].name})
    rec(ev.ANIMATE, {"file": "clip.mp4", "gif": names["gif"].name})
    rec.log.close()
    monkeypatch.setattr(sys, "argv", [str(SEEN_SCRIPT), str(data)])
    runpy.run_path(str(SEEN_SCRIPT), run_name="__main__")
    assert all(p.exists() for p in names.values()) and "没删" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", [str(SEEN_SCRIPT), str(data), "--apply"])
    runpy.run_path(str(SEEN_SCRIPT), run_name="__main__")
    assert sorted(k for k, p in names.items() if not p.exists()) == ["group", "page"]
