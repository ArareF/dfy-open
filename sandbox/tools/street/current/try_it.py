"""换版前，真跑查路、翻旧照片的做法，不出网。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from archive import Archive

usage = json.load(sys.stdin)["usage"]
assert {"open", "move", "route", "next", "back", "history", "look", "note", "keep", "clean"} <= usage.keys()
with tempfile.TemporaryDirectory(dir=Path(os.environ["SANDBOX_ROOT"]) / "raw") as folder:
    archive = Archive(folder, lambda: 0)
    with archive.db:
        archive.db.execute("INSERT INTO visits VALUES ('visit', 'trip', 0, '雪见路', 35, 135, '', '风很轻。', 0, '')")
    archive.db.close()
    for action, args in (("history", {"street": "雪见"}), ("look", {"visit": "visit"})):
        output = subprocess.run([sys.executable, "main.py"], input=json.dumps(
            {"id": action, "action": action, "args": args, "context": {}}),
            env=os.environ | {"SANDBOX_ROOT": folder}, capture_output=True, check=True, text=True, encoding="utf-8")
        result = json.loads(output.stdout)
        assert result["state"] == "done" and "雪见路" in result["text"]
