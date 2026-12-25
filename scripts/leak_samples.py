"""把泄露关拦下的、带坐标或地址的那几次调用原文列出来给他看。

泄露关（dfy/kernel/gates.py 的 leaking，问法是 dfy/senses.py 的 LEAK）拦下时，判断那条 sense 只记了去处、p、最像哪一类，
没记是哪次调用。这个脚本顺着事件表对回去：一轮（turn）里记着每个调用的编号、工具名和参数；拦下的判断先攒着，
下一条工具结果（tool_result）是哪个编号，就是哪一次的。挑出参数里带坐标（35.65858,139.74543 这样的一对小数）、
地址（〒、丁目、番地、住所、住址、地址、address）的，或者判成"住址或常去的具体地点"（kind=place）的，按编号列出来，
他照编号标出哪些是误拦。

纯只读打开事件表（不写调阅留痕、不告知她）。输出放本机 data/，不贴进对话、不进提交。

本机的档案：
    python scripts/leak_samples.py data/events.db > data/leak_samples.txt
服务器上的档案（以容器用户跑，事件表在 /app/data）。脚本从标准输入喂进容器，镜像里还没有它也能跑，输出落在本机 data/：
    ssh user@your-server 'cd ~/dfy && docker compose exec -T -u 10001 body python - data/events.db' \\
        < scripts/leak_samples.py > data/leak_samples.txt
"""

import argparse
import json
import re
import sys
from pathlib import Path

# 只在真有这个脚本文件时才调路径：从标准输入喂进去跑（python -）时 __file__ 是 "<stdin>"（或者没有），
# 用装好的 dfy（容器里装过），不往 sys.path 最前面插一个不相干的目录
_SCRIPT = Path(globals().get("__file__") or "")
if _SCRIPT.name and _SCRIPT.is_file():
    sys.path.insert(0, str(_SCRIPT.resolve().parent.parent))

from dfy import config  # noqa: E402
from dfy import events as ev  # noqa: E402
from dfy.events import EventLog  # noqa: E402
from dfy.senses import LEAK_KIND  # noqa: E402

COORDINATES = re.compile(r"-?\d{1,3}\.\d{3,}\s*,\s*-?\d{1,3}\.\d{3,}")
ADDRESS = re.compile(r"〒|丁目|番地|住所|住址|地址|address", re.IGNORECASE)
PLACE = "place"  # LEAK_KIND 里"住址或常去的具体地点"那一类


def blocked_calls(log: EventLog) -> list[dict]:
    """泄露关拦下的每一次（一条判断一次），按先后：判断那条事件、工具名、参数原文、工具结果。
    对不上调用的（判断之后没等到结果就开了下一轮）工具名、参数、结果都是空的。"""
    calls: dict[str, tuple[str, str]] = {}  # 调用编号 → 工具名、参数原文
    waiting: list[ev.Event] = []  # 拦下了、还没等到结果的判断
    out: list[dict] = []

    def settle(name: str = "", args: str = "", result: str = "") -> None:
        out.extend({"sense": s, "name": name, "args": args, "result": result} for s in waiting)
        waiting.clear()

    for e in log.of_kinds(ev.TURN, ev.SENSE, ev.TOOL_RESULT):
        p = e.payload
        if e.kind == ev.TURN:
            settle()
            for c in p.get("tool_calls") or ():
                fn = c.get("function") or {}
                calls[c.get("id")] = (fn.get("name", ""), fn.get("arguments", ""))
        elif e.kind == ev.SENSE:
            if p.get("question") == "leak" and p.get("blocked"):
                waiting.append(e)
        else:
            name, args = calls.pop(p.get("call_id"), (p.get("name", ""), ""))
            settle(name, args, str(p.get("content") or ""))
    settle()
    return out


def readable(args: str) -> str:
    """参数原文：JSON 里转义的字（\\u6771 这样的）还原成字，别的照原样。"""
    try:
        return json.dumps(json.loads(args), ensure_ascii=False)
    except ValueError:
        return args


def picked(x: dict) -> bool:
    text = readable(x["args"])
    return bool(COORDINATES.search(text) or ADDRESS.search(text)) or x["sense"].payload.get("kind") == PLACE


def said(result: str) -> str:
    """工具结果里说拦下了的那一句；没有就是第一行。"""
    lines = [x.strip() for x in result.splitlines() if x.strip()]
    return next((x for x in lines if "拦下" in x), lines[0] if lines else "")


def entry(n: int, x: dict) -> str:
    s = x["sense"]
    p = s.payload
    kind = p.get("kind")
    likely = LEAK_KIND.criteria.get(kind, kind) if kind else "没问成"
    chance = f"p={p['p']:.2f}" if isinstance(p.get("p"), (int, float)) else "没判成"
    return "\n".join([
        f"[{n}] {s.ts.astimezone(config.LIFE_TZ):%m-%d %H:%M}  {x['name'] or '（对不上是哪次调用）'}  去处：{p.get('where', '')}"
        f"  {chance}  最像：{likely}",
        f"    参数：{readable(x['args']) or '（没有）'}",
        f"    结果：{said(x['result']) or '（没有）'}",
    ])


def main() -> None:
    ap = argparse.ArgumentParser(description="列出泄露关拦下的、带坐标或地址的那几次调用原文")
    ap.add_argument("db", help="事件表")
    args = ap.parse_args()
    if not Path(args.db).is_file():
        raise SystemExit(f"找不到事件表：{args.db}")
    log = EventLog(args.db, readonly=True)
    try:
        blocked = blocked_calls(log)
    finally:
        log.close()
    chosen = [x for x in blocked if picked(x)]
    for n, x in enumerate(chosen, 1):
        print(entry(n, x))
    print(f"一共拦下 {len(blocked)} 次，其中带坐标、地址的 {len(chosen)} 次")


if __name__ == "__main__":
    main()
