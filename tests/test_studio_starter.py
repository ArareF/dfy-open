"""工作室里她的工具：新手装备第一次放进作品目录（studio/starter.py）、那个一直开着的浏览器的命令（studio/browser.py）、
账号那块盘里凭证文件的打码（studio/redact.py）。"""

import json
from pathlib import Path, PurePosixPath

import pytest

from studio import browser, owntools, starter
from studio.jobs import Jobs
from studio.redact import MASK, Redactor, _pieces
from studio.workspace import Workspace, cookie_files

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"
WEATHER = '[[tool]]\nname = "weather"\ndescribe = "我能查天气。"\ncommand = "echo 晴"\n'


def test_starter_goes_in_once_and_then_belongs_to_her(tmp_path):
    """每一套各装一次，声明接在她的 tools.toml 后面。"""
    ws = Workspace(tmp_path / "w", worker_uid=None)
    (ws.root / "tools.toml").write_text(WEATHER, encoding="utf-8")
    assert starter.install(ws, PLUGINS) == ["逛、新闻", "牌桌", "社交收件箱", "各家推荐"]
    home, table = ws.root / "工具" / "plugins", ws.root / "工具" / "table"
    assert (home / "run.py").is_file() and (home / "bili" / "api.py").is_file() and (home / "feeds" / "feeds.toml").is_file()
    assert not (home / "table").exists()  # 牌桌另成一套，不在逛那一套里
    assert not (home / "picks").exists() and (ws.root / "工具" / "picks" / "store.py").is_file()
    assert not (home / "social").exists() and (ws.root / "工具" / "social" / "inbox.py").is_file()
    assert (table / "game.py").is_file() and (table / "page" / "index.html").is_file()
    assert not list(ws.root.rglob("tools.toml"))[1:] and not list(ws.root.rglob("__pycache__"))  # 声明只有作品目录那一份
    tools, errors = owntools.load(ws.root)
    assert errors == [] and [t.name for t in tools][0] == "weather"  # 她原来声明的还在，别的接在后面
    assert {t.block for t in tools if t.block} == {"逛", "新闻", "下棋", "社交收件箱"}
    # 以后就是她的：她改了代码、删了声明，再启动也不动
    (home / "run.py").write_text("# 我改过了\n", encoding="utf-8")
    (ws.root / "tools.toml").write_text("", encoding="utf-8")
    assert starter.install(ws, PLUGINS) == []
    assert (home / "run.py").read_text(encoding="utf-8") == "# 我改过了\n"
    assert (ws.root / "tools.toml").read_text(encoding="utf-8") == ""


def test_a_new_kit_goes_in_beside_the_ones_she_already_has(tmp_path):
    """逛和新闻早就装过了（她可能改过）：新的一套（牌桌）照样装进来，已经有的那套不动。"""
    ws = Workspace(tmp_path / "w", worker_uid=None)
    (ws.root / "工具" / "plugins").mkdir(parents=True)
    (ws.root / "工具" / "plugins" / "run.py").write_text("# 她的\n", encoding="utf-8")
    (ws.root / "tools.toml").write_bytes((PLUGINS / "tools.toml").read_bytes())
    assert starter.install(ws, PLUGINS) == ["牌桌", "社交收件箱", "各家推荐"]
    assert (ws.root / "工具" / "plugins" / "run.py").read_text(encoding="utf-8") == "# 她的\n"
    tools, errors = owntools.load(ws.root)
    assert errors == [] and [t.name for t in tools].count("surf_open") == 1 and "game" in [t.name for t in tools]


def test_existing_studio_gets_only_the_new_kits_and_can_stop_polling(tmp_path):
    ws = Workspace(tmp_path / "w", worker_uid=None, accounts_dir=tmp_path / "accounts")
    for folder in ("table", "plugins"):
        (ws.root / "工具" / folder).mkdir(parents=True)
    mine = ws.root / "工具" / "plugins" / "run.py"
    mine.write_text("# 留着我写的", encoding="utf-8")
    ws.write("tools.toml", WEATHER)
    jobs = Jobs(ws)
    installed = starter.install(ws, PLUGINS)
    assert installed == ["社交收件箱", "各家推荐"]
    starter.start_schedules(jobs, installed)
    assert Jobs(ws).schedules["社交收件箱"]["command"].endswith("-m social poll")
    assert Jobs(ws).schedules["各家推荐"]["command"].endswith("-m picks poll")
    assert mine.read_text(encoding="utf-8") == "# 留着我写的"
    jobs.remove_schedule("社交收件箱")
    jobs.remove_schedule("各家推荐")
    starter.start_schedules(jobs, starter.install(ws, PLUGINS))
    assert not Jobs(ws).schedules


def test_starter_does_nothing_without_the_code_and_survives_a_half_copy(tmp_path):
    ws = Workspace(tmp_path / "w", worker_uid=None)
    assert starter.install(ws, tmp_path / "nothing") == [] and not (ws.root / "工具").exists()
    # 上一次拷到一半断了（留着 .partial、声明已经接上）：这次重来，声明不接第二遍
    (ws.root / "工具" / "plugins.partial").mkdir(parents=True)
    (ws.root / "tools.toml").write_bytes((PLUGINS / "tools.toml").read_bytes())
    assert starter.install(ws, PLUGINS) == ["逛、新闻", "牌桌", "社交收件箱", "各家推荐"]
    assert not (ws.root / "工具" / "plugins.partial").exists()
    tools, errors = owntools.load(ws.root)
    assert errors == [] and len([t for t in tools if t.name == "surf_open"]) == 1


def test_the_browser_command_clears_stale_locks_and_keeps_to_its_profile():
    cmd = browser.command(PurePosixPath("/accounts/profile"))
    assert "rm -f /tmp/.X99-lock" in cmd and "/accounts/profile/SingletonLock" in cmd
    assert f"--remote-debugging-port={browser.PORT}" in cmd and "--user-data-dir=/accounts/profile" in cmd
    assert f"--disk-cache-size={browser.CACHE_BYTES}" in cmd and "Xvfb :99" in cmd


class _Process:
    def __init__(self, lines=(), alive=False):
        self.stdout, self.pid, self.returncode, self._alive = iter(lines), 7, 0, alive

    def wait(self, *a):
        return 0

    def poll(self):
        return None if self._alive else 0


def test_the_browser_is_started_again_when_it_exits_and_stopped_when_it_stops_answering(tmp_path, monkeypatch):
    spawned, stopped, forgot = [], [], []

    class Ws:
        def spawn(self, command):
            spawned.append(command)
            if len(spawned) > 2:
                raise SystemExit  # 看够了：结束这条线程
            return _Process([b"log\n"])

        def forget(self, p):
            forgot.append(p)

        def stop(self, p):
            stopped.append(p)
            p._alive = False

    monkeypatch.setattr(browser, "RESTART_SECONDS", 0)
    monkeypatch.setattr(browser, "BOOT_SECONDS", 0)
    monkeypatch.setattr(browser, "PROBE_SECONDS", 0)
    b = browser.Browser(Ws(), tmp_path / "profile", probe=lambda: False)
    with pytest.raises(SystemExit):
        b._run()
    assert len(spawned) == 3 and len(forgot) == 2  # 退出了就重新开
    hung = _Process(alive=True)
    b._watch(hung)
    assert stopped == [hung]  # 连着不应答：停掉（_run 会重新开）
    fine = _Process(alive=True)
    answers = iter([True, True])

    def probe():
        if next(answers, None) is None:
            fine._alive = False  # 它自己退了，不用再问
        return True

    browser.Browser(Ws(), tmp_path / "profile", probe=probe)._watch(fine)
    assert stopped == [hung]


def test_cookie_lines_give_up_their_values():
    """按 Tab 分列的 cookies.txt：值在最后一列；#HttpOnly_ 开头的是一条真的 cookie，别的 # 行是注释。"""
    got = _pieces("# Netscape HTTP Cookie File\n"
                  ".youtube.com\tTRUE\t/\tTRUE\t1790000000\tSID\tsid-secret-456\n"
                  "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1790000000\tHSID\thsid-secret-789\n")
    assert {"sid-secret-456", "hsid-secret-789"} <= got and not any("Netscape" in x for x in got)


def test_cookie_files_in_the_accounts_volume_are_masked(tmp_path):
    accounts = tmp_path / "accounts"
    (accounts / "bili").mkdir(parents=True)
    (accounts / "youtube").mkdir()
    (accounts / "profile").mkdir()
    (accounts / "profile" / "Cookies").write_text("browser-db-secret-value", encoding="utf-8")
    (accounts / "bili" / "cookies.json").write_text(
        json.dumps({"SESSDATA": "sess-secret-0123456789abcdef", "DedeUserID": "42", "lang": "zh-Hans"}), encoding="utf-8")
    (accounts / "youtube" / "cookies.txt").write_text(
        "# Netscape HTTP Cookie File\n"
        ".youtube.com\tTRUE\t/\tTRUE\t1790000000\tSID\tsid-secret-0123456789abcdef\n", encoding="utf-8")
    assert cookie_files(None) == ()
    r = Redactor(None, cookie_files(accounts))
    out = r("a sess-secret-0123456789abcdef b sid-secret-0123456789abcdef c browser-db-secret-value d 42 "
            "https://www.bilibili.com/zh-Hans/video/BV1")
    # 浏览器自己存的认不出来；凭证文件里短的值（界面语言这类）不打，不然网址里同样的字也没了
    assert out == f"a {MASK} b {MASK} c browser-db-secret-value d 42 https://www.bilibili.com/zh-Hans/video/BV1"
    # 工作室把它接在作品进程的输出上，账号在哪交给作品进程
    ws = Workspace(tmp_path / "w", worker_uid=None, accounts_dir=accounts, worker_env={"BILI_HOME": "/accounts/bili"})
    assert ws.redact("sid-secret-0123456789abcdef") == MASK and ws.env()["BILI_HOME"] == "/accounts/bili"
