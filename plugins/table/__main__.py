"""牌桌的入口：python -m table play（她下）/ python -m table door（他在页面上的操作，经身体的门转来）。

参数在环境变量 ARGS_JSON 里（工作室给的），结果是输出最后一行的一个 JSON 对象（工作室照它交回身体）。
"""

import json
import os
import sys

from .game import run


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(json.dumps({"error": "用法：python -m table <play|door>"}, ensure_ascii=False))
        return 2
    try:
        args = json.loads(os.environ.get("ARGS_JSON") or "{}")
        out = run(argv[0], args if isinstance(args, dict) else {})
    except Exception as e:  # noqa: BLE001  这份代码她会改：出什么错都照实交回一句
        out = {"error": f"这份工具代码自己出错了，原因是 {type(e).__name__}: {e}"}
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
