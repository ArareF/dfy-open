"""客户端的无界面检查（client/tests/*_test.gd）一条条跑，按退出码和日志判，不信脚本自己打印的"通过"：
Godot 无界面跑时脚本出了错只会让那一个测试函数中途退出，最后照样打印"通过"（11-19 第 4 块碰到的）。
这台电脑上没有 Godot（client/CLAUDE.md 的检查命令那个，别处用 DFY_GODOT 指）、或者没有 client/（镜像里）就跳过。
window_helper_test.gd 会真起窗口清单助手、取这台电脑上真的窗口，不在这里跑（照 client/CLAUDE.md 手动跑）。"""

import subprocess

import pytest

from .test_client_contract import CLIENT, GODOT, GODOT_TIMEOUT_SECONDS

# 只喂假的数据、不碰这台电脑上真东西的那几个
SCRIPTS = [
    "picker_test.gd", "mouth_test.gd", "screen_sampler_test.gd", "ears_test.gd",
    "presence_test.gd", "mic_test.gd", "eye_cleanup_test.gd",
]
# 日志里出现这些就算没过：脚本出错、载不进来
TROUBLE = ("SCRIPT ERROR", "Parse Error", "Compile Error", "Failed to load script")

pytestmark = pytest.mark.skipif(not CLIENT.is_dir() or not GODOT.is_file(), reason="这台电脑上没法无界面跑客户端")


@pytest.mark.parametrize("script", SCRIPTS)
def test_client_check_passes_cleanly(script, tmp_path):
    run = subprocess.run([str(GODOT), "--headless", "--path", str(CLIENT), "--log-file", str(tmp_path / "godot.log"),
                          "--script", f"tests/{script}"], capture_output=True, timeout=GODOT_TIMEOUT_SECONDS)
    out = (run.stdout + run.stderr).decode("utf-8", "replace")
    assert run.returncode == 0, out[-3000:]
    assert not [line for line in out.splitlines() if any(t in line for t in TROUBLE)], out[-3000:]
    assert "通过" in out and "失败" not in out, out[-3000:]
