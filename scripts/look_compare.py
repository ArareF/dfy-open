"""看图换模型之前，拿线上真图把几家各看一遍，排出来给他对着读。

挑最近看过的图（私信的 look、群里的 group_look 各一半，按文件去重），照 dfy/look.py 现在的做法：同一份人格、
同一句提问（look.md），动图照样拼成分镜。每张交给 Sonnet 5.5、Gemini Helium、Gemini 3.8 Flash、DeepSeek flash
各看一次，连同她当时写下的那段一起输出。调模型的记录不进档案（不算她花的钱，不推精力）。

纯只读打开事件表（不写调阅留痕、不告知她）。输出是一份 JSON（图是发给模型的那张 data URL），放本机 data/，不进提交。

服务器上跑（以容器用户跑，事件表在 /app/data）：
    ssh user@your-server 'cd ~/dfy && docker compose exec -T -u 10001 body python - data/events.db' \\
        < scripts/look_compare.py > data/look-compare/raw.json
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

_SCRIPT = Path(globals().get("__file__") or "")
if _SCRIPT.name and _SCRIPT.is_file():
    sys.path.insert(0, str(_SCRIPT.resolve().parent.parent))

import httpx  # noqa: E402

from dfy import config, images, prompting  # noqa: E402
from dfy import events as ev  # noqa: E402
from dfy.clock import RealClock  # noqa: E402
from dfy.compose import post  # noqa: E402
from dfy.events import EventLog  # noqa: E402
from dfy.groups import who  # noqa: E402
from dfy.llm import Claude, DeepSeek, LLMError  # noqa: E402
from dfy.look import CUT, _motion_text  # noqa: E402
from dfy.state import fold  # noqa: E402

# 每百万 token 的美元价（输入, 输出含思考）。3.8 Flash 是 2026 年底前的价
GEMINI = {"gemini-helium": (1.50, 7.50), "gemini-3.8-flash": (0.75, 3.75)}
MAX_TOKENS = config.LOOK_MAX_TOKENS + config.LOOK_REASONING_TOKENS


def log_err(*a) -> None:
    print(*a, file=sys.stderr, flush=True)


def picks(log: EventLog, n: int) -> list[dict]:
    """最近看过的图：私信、群里各一半（一边不够另一边补），按文件去重，按时间排。"""
    per = {ev.LOOK: [], ev.GROUP_LOOK: []}
    seen_files: set[str] = set()
    for e in log.latest(ev.LOOK, ev.GROUP_LOOK):
        p = e.payload
        f = p.get("file")
        if not p.get("seen") or not f or f in seen_files or len(per[e.kind]) >= n:
            continue
        msg = log.get(p.get("msg")) if p.get("msg") else None
        if msg is None:
            continue
        image = next((x for x in msg.payload.get("images") or () if x.get("file") == f), None)
        if image is None or not (images.folder(image, config.IMAGES_DIR) / f).is_file():
            continue
        seen_files.add(f)
        per[e.kind].append((e, msg, image))
        if all(len(v) >= n for v in per.values()):
            break
    a, b = per[ev.LOOK], per[ev.GROUP_LOOK]
    half = n // 2
    take = a[:max(half, n - len(b))] + b[:max(n - half, n - len(a))]
    take = sorted(take[:n], key=lambda x: x[0].seq)
    out = []
    for e, msg, image in take:
        mp = msg.payload
        if e.kind == ev.LOOK:
            sender = f"他在 {config.CHAT_APP_NAMES[mp.get('app') or config.CHAT_APP]} 上"
        else:
            sender = f"群「{e.payload.get('channel_name', '')}」里{who(mp)}"
        out.append({"seq": e.seq, "kind": e.kind, "at": e.ts.astimezone(config.LIFE_TZ).strftime("%m-%d %H:%M"),
                    "sender": sender, "said": mp.get("text", ""), "image": image, "then": e.payload["seen"]})
    return out


def task_and_url(x: dict) -> tuple[str, str]:
    """同 dfy/look.py 的 Eyes.look：客观细描提问（不带人格）、动图拼分镜。"""
    image = x["image"]
    task = prompting.render("look")
    root = images.folder(image, config.IMAGES_DIR)
    board = images.animation_board(image, root)
    if board:
        url, motion = board
        task += _motion_text(image["type"] == "video/mp4", motion)
    else:
        url = images.data_url(image, root)
    return task, url


def gemini(http: httpx.Client, key: str, model: str, task: str, url: str, thinking: str = "low") -> tuple[str, float, dict]:
    head, data = url.split(",", 1)
    mime = head[len("data:"):].split(";")[0]
    body = {"model": model, "store": False,
            "input": [{"type": "text", "text": task}, {"type": "image", "mime_type": mime, "data": data}],
            "generation_config": {"thinking_level": thinking, "max_output_tokens": MAX_TOKENS}}
    got = post(http, key, body, config.LLM_DEADLINES["look"], LLMError)
    text = "".join(str(b["text"]) for s in got.get("steps") or () if isinstance(s, dict)
                   and s.get("type", "model_output") == "model_output"
                   for b in s.get("content") or () if isinstance(b, dict) and b.get("type") == "text" and b.get("text"))
    u = got.get("usage") if isinstance(got.get("usage"), dict) else {}
    tin, tout = u.get("total_input_tokens") or 0, (u.get("total_output_tokens") or 0) + (u.get("total_thought_tokens") or 0)
    pin, pout = GEMINI[model]
    usage = {"in": tin, "out": tout, "thought": u.get("total_thought_tokens") or 0}
    return text.strip(), (tin * pin + tout * pout) / 1e6, usage


def main() -> None:
    ap = argparse.ArgumentParser(description="拿最近看过的真图，让几家各看一遍")
    ap.add_argument("db", help="事件表")
    ap.add_argument("-n", type=int, default=20, help="几张（默认 20）")
    args = ap.parse_args()
    if not Path(args.db).is_file():
        raise SystemExit(f"找不到事件表：{args.db}")
    keys = {k: os.environ.get(k, "") for k in ("ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", config.GEMINI_KEY_ENV)}
    missing = [k for k, v in keys.items() if not v]
    if missing:
        raise SystemExit(f"没有 key：{', '.join(missing)}")
    log = EventLog(args.db, readonly=True)
    try:
        chosen = picks(log, args.n)
        persona = prompting.persona_text(fold(log.all()).persona) or prompting.NO_PERSONA
    finally:
        log.close()
    log_err(f"挑了 {len(chosen)} 张")

    calls: list[dict] = []
    claude = Claude(keys["ANTHROPIC_API_KEY"], calls.append)
    ds = DeepSeek(keys["DEEPSEEK_API_KEY"], RealClock(), calls.append)
    http = httpx.Client()
    out = []
    for i, x in enumerate(chosen, 1):
        task, url = task_and_url(x)
        row = {k: x[k] for k in ("seq", "kind", "at", "sender", "said", "then")} | {"task": task, "url": url, "by": {}}
        runs = {
            config.LOOK_CLAUDE_MODEL: lambda: claude.describe(
                "look", config.LOOK_CLAUDE_MODEL, "",
                [{"type": "text", "text": task}, {"type": "image_url", "image_url": {"url": url}}],
                effort=config.LOOK_CLAUDE_EFFORT, max_tokens=MAX_TOKENS, cut_note=CUT),
            "gemini-helium": lambda: gemini(http, keys[config.GEMINI_KEY_ENV], "gemini-helium", task, url, "minimal"),
            "gemini-3.8-flash": lambda: gemini(http, keys[config.GEMINI_KEY_ENV], "gemini-3.8-flash", task, url),
            config.LOOK_MODEL: lambda: ds.chat(
                "look", config.LOOK_MODEL,
                [{"role": "user", "content": [{"type": "text", "text": task}, {"type": "image_url", "image_url": {"url": url}}]}],
                thinking=True, effort=config.MIN_REASONING_EFFORT, max_tokens=MAX_TOKENS, cut_note=CUT),
        }
        for model, run in runs.items():
            before = len(calls)
            t0 = time.monotonic()
            try:
                got = run()
            except LLMError as e:
                row["by"][model] = {"error": str(e), "seconds": round(time.monotonic() - t0, 1)}
                log_err(f"[{i}] {model} 没成：{e}")
                continue
            secs = round(time.monotonic() - t0, 1)
            if isinstance(got, tuple):
                text, cost, usage = got
            else:
                rec = calls[before] if len(calls) > before else {}
                text, cost = got.strip(), rec.get("cost", 0.0)
                usage = {k: rec.get(k) for k in ("input_tokens", "output_tokens") if k in rec}
            row["by"][model] = {"text": text, "cost": round(cost, 5), "seconds": secs, "usage": usage}
        log_err(f"[{i}/{len(chosen)}] 看完")
        out.append(row)
    json.dump({"persona_chars": len(persona), "rows": out}, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
