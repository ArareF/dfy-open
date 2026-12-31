"""换版前，用一盘临时棋真跑工具，留下的棋不碰。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

usage = json.load(sys.stdin)["usage"]
assert {"new", "move", "open", "list"} <= usage.keys()
with tempfile.TemporaryDirectory(dir=Path(os.environ["SANDBOX_ROOT"]) / "raw") as folder:
    def call(id, action, args):
        output = subprocess.run([sys.executable, "main.py"], input=json.dumps(
            {"id": id, "action": action, "args": args, "context": {}}),
            env=os.environ | {"SANDBOX_ROOT": folder}, capture_output=True, check=True, text=True, encoding="utf-8")
        result = json.loads(output.stdout)
        assert result["state"] == "done", result
        return result
    game = json.loads(call("start", "new", {"kind": "gomoku", "name": "窗边的一盘", "mode": "一起", "color": "黑"})["cursor"])
    call("move", "move", {"game": game["id"], "revision": 0, "row": 8, "column": 8})
    result = call("resume", "open", {"game": game["id"]})
    assert json.loads(result["cursor"])["board"][7][7] == 1
    assert (Path(folder) / result["images"][0]).read_bytes()[8:12] == b"WEBP"
    assert "窗边的一盘" in call("list", "list", {})["text"]
