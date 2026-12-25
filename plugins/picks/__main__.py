"""一次工作室调用：poll 是定时取一遍，show 是她自己翻。"""

import json
import os
import sys
from pathlib import Path

from plugins.common import ToolError

from . import STATE, store


def main(root: Path, op: str) -> None:
    path = root / STATE
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if op == "poll":
        from . import sites
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".partial")
        temp.write_text(json.dumps(store.refresh(data, sites.SOURCES, sites.ERRORS), ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
        return
    try:
        result = {"text": store.show(data, **json.loads(os.environ["ARGS_JSON"]))}
    except ToolError as e:
        result = {"error": str(e)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main(Path(__file__).resolve().parents[2], sys.argv[1])
