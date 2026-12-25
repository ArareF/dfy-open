"""已有会话获得工作室，且重启、故障时仍能恢复同一份工具表。
工作室的工具归进"工作室"那一块（dfy/core/cards.py），重启接着这段会话时多出来的块跟着"断片了"那条照实说。"""

from dfy import events as ev
from dfy.replay import replay
from dfy.simworld import local
from studio.server import build_server
from studio.workspace import Workspace

from .conftest import DAY
from .outside import outside
from .test_tools_external import next_session


def names(awake):
    return {tool.name for tool in awake.toolbox.tools()}


def test_a_restart_brings_the_studio_into_the_running_session(awake_at, tmp_path):
    plugins, _ = outside(tmp_path, studio=False)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "events.db")
    rig.awake.boot()  # 全新的档案起来就开一段会话
    original_session = rig.awake.state.session.seq
    before = names(rig.awake)
    assert "studio_read" not in before
    workspace = Workspace(tmp_path / "studio", worker_uid=None)
    plugins.inner._servers["studio"] = build_server(workspace)
    plugins.names += ("studio",)

    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    assert rig.awake.state.session.seq == original_session
    assert before <= names(rig.awake)
    assert {"studio_read", "studio_run", "studio_view"} <= names(rig.awake)
    asked = [e for e in rig.events(ev.PLUGIN_IO) if e.payload.get("op") == "list"]
    assert len(asked) == 2  # 开这一段时一次，重启时又问了一次清单
    assert "工作室" in rig.awake.cards.blocks
    blackout = next(x for x in rig.awake._q.stims() if "身体停机维护了一阵" in x)
    assert "工具块变了：多了「工作室」" in blackout
    # 工作室的说明书（prompts/studio.md，讲手册在哪）跟着那块的说明，第一次走进工作室时给
    manual = rig.awake.cards.manual("工作室")
    assert "# 你的工作室" in manual and "do「手册」" in manual

    rig.awake.run_until(local(DAY, "09:01"))
    report = replay(rig.log, reason="验证工作室接入旧会话", persona=lambda: "我是测试用的它。",
                    images_dir=tmp_path / "images", clock=rig.clock)
    assert report.ok, report.divergence
    count = plugins.listed
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    assert rig.awake.state.session.seq == original_session
    assert "studio_read" in names(rig.awake)
    assert plugins.listed == count + 1  # 每次重启问一次


def test_old_session_keeps_existing_tools_if_studio_is_down(awake_at, tmp_path):
    plugins, _ = outside(tmp_path, studio=False)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "events.db")
    rig.awake.boot()
    before = names(rig.awake)
    plugins.inner._servers["studio"] = build_server(Workspace(tmp_path / "studio", worker_uid=None))
    plugins.names += ("studio",)
    plugins.silent.add("studio")
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    assert names(rig.awake) == before
    plugins.silent.clear()
    rig.awake.shutdown("stop_signal")
    rig.awake = rig.build()
    rig.awake.boot()
    assert before <= names(rig.awake) and "studio_read" in names(rig.awake)


def rig_with_studio(awake_at, tmp_path):
    plugins, _ = outside(tmp_path, studio=False)
    plugins.inner._servers["studio"] = build_server(Workspace(tmp_path / "studio", worker_uid=None))
    plugins.names += ("studio",)
    rig = awake_at("09:00", plugins=plugins, images_dir=tmp_path / "images", db=tmp_path / "events.db")
    rig.awake.boot()
    assert "工作室" in rig.awake.cards.blocks
    return rig, plugins


def test_a_new_session_keeps_the_studio_if_it_does_not_answer_right_then(awake_at, tmp_path):
    """开新一段那一刻工作室没答上来（正在重启）：沿用最近一次清单里它那一项，不然一整段（要到整理完）都没有工作室。
    工具还在，调的时候不通照实失败，起来了同一段里接着能用。"""
    rig, plugins = rig_with_studio(awake_at, tmp_path)
    plugins.silent.add("studio")
    next_session(rig)
    asked = [e for e in rig.events(ev.PLUGIN_IO) if e.payload.get("op") == "list"]
    assert len(asked) == 2
    # 照实记这次没答上来（监视器照它报连不上），沿用的另记在 kept
    assert not asked[-1].payload["result"]["studio"]["ok"] and asked[-1].payload["kept"]["studio"]["ok"]
    assert "工作室" in rig.awake.cards.blocks and "studio_read" in names(rig.awake)
    next_session(rig)  # 还没答上来：再下一段照样沿用（kept 合进"最近一次清单"）
    assert "工作室" in rig.awake.cards.blocks
    plugins.down = True
    assert "连不上" in str(rig.awake.toolbox.call(rig.awake, "studio_files", "{}", night=False))
    plugins.down = False
    assert "连不上" not in str(rig.awake.toolbox.call(rig.awake, "studio_files", "{}", night=False))


