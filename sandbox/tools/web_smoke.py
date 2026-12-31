"""用存下来的假回包试用，不连接网页。"""
import asyncio
import json
from pathlib import Path
import sys
import tempfile


def smoke(cls, name):
    usage = json.load(sys.stdin)["usage"]
    fixture = json.loads(Path("fixture.json").read_text(encoding="utf-8"))
    assert {"open", "act", "look", "news"} <= usage.keys()

    async def check():
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            async def browse(operation, args):
                if operation == "open":
                    return {"state": "done", "text": "", "page": "test"}
                assert operation == "screen"
                return fixture["screen"]
            tool = cls(name, root, root / "data", browse, now=lambda: 1000)
            try:
                got = await tool.run("open", {"url": fixture["url"]}, {})
                assert got["state"] == "done" and fixture["expected"] in got["text"]
                assert fixture["url"] not in got["text"]
            finally:
                tool.db.close()
    asyncio.run(check())
