"""一次工作室调用。定时任务没有发言入口，也不往日志写通知内容。"""

import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from plugins.common import ToolError, Unsure

from . import bili, x, youtube
from .inbox import Inbox

SITES = {"X": x, "B站": bili, "YouTube": youtube}


def run(box, op, args):
    try:
        if op == "inbox":
            return box.inbox(**args)
        if op == "thread":
            return box.thread(**args)
        if op == "mark":
            return box.mark(**args)
        if op == "act":
            return box.act(**args)
        raise ToolError("没有这种收件箱操作")
    except Unsure as exc:
        return {"unsure": True, "text": str(exc)}
    except ToolError as exc:
        return {"error": str(exc)}


def main(home: Path, op: str):
    state = home / "状态"
    state.mkdir(exist_ok=True)
    with closing(sqlite3.connect(state / "social.sqlite3")) as db:
        box = Inbox(db, home.parent / "留言", SITES, lambda: datetime.now(timezone.utc))
        if op == "poll":
            changes = box.refresh()
            if changes:
                with Path(os.environ["STUDIO_SAY"]).open("a", encoding="utf-8") as f:
                    print(changes + "。", file=f)
            return
        result = run(box, op, json.loads(os.environ["ARGS_JSON"]))
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main(Path(__file__).resolve().parents[1], sys.argv[1])
