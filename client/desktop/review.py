"""静音跑桌面截图，含独立大小、采集图标和听写回显；会打开窗口。"""
from pathlib import Path
import os
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
GODOT = os.environ.get("GODOT", "godot")
PYTHON = sys.executable


if __name__ == "__main__":
    shots = ROOT / "shots"
    shots.mkdir(exist_ok=True)
    (shots / ".gdignore").touch()
    directory = ROOT / "build/review_user"
    directory.mkdir(parents=True, exist_ok=True)
    (directory.parent / ".gdignore").touch()
    for filename in ["pending.sqlite", "port"]:
        (directory / filename).unlink(missing_ok=True)
    with (shots / "import.log").open("w", encoding="utf-8") as log:
        subprocess.run([GODOT, "--headless", "--path", str(ROOT), "--import"], stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=60, creationflags=0x08000000)
    with (shots / "server.log").open("w", encoding="utf-8") as server_log, (shots / "client.log").open("w", encoding="utf-8") as client_log:
        server = subprocess.Popen([PYTHON, "-X", "utf8", str(ROOT / "review_server.py"), str(directory / "port")],
                                  stdout=server_log, stderr=subprocess.STDOUT, creationflags=0x08000000)
        try:
            deadline = time.monotonic() + 10
            while not (directory / "port").exists():
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("假的她没有启动，见 shots/server.log")
                time.sleep(.05)
            port = (directory / "port").read_text(encoding="utf-8")
            env = os.environ | {"DESKTOP_REVIEW_URL": f"ws://127.0.0.1:{port}", "DESKTOP_REVIEW_PYTHON": PYTHON}
            result = subprocess.run([GODOT, "--audio-driver", "Dummy", "--path", str(ROOT),
                                     "--log-file", str(shots / "godot.log"), "--", "--review"], env=env,
                                    stdout=client_log, stderr=subprocess.STDOUT, timeout=100, creationflags=0x08000000)
            errors = (shots / "client.log").read_text(encoding="utf-8")
            if result.returncode or "SCRIPT ERROR" in errors or "ERROR:" in errors:
                raise RuntimeError("桌面验收没通过，见 shots/client.log")
            print(f"截图完成：{shots}")
        finally:
            server.terminate()
            server.wait()
