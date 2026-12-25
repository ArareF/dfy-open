"""离线回放器的命令行入口（设计文档第 13 节）。

把事件表里的一段生活（一次启动到下一次启动）用当前代码重跑一遍，逐条比对。不出网、不花钱。
只回放 boot 记着 body=core 的段落；清醒期（body=awake）、旧身体（v3 之前）录的，检出 boot 里记的代码版本再回放。
纯只读事件表，不写入调阅留痕、不告知她。

    python scripts/replay.py data/events.db
    python scripts/replay.py 备份解出来的/events.db --boot 2
    （备份是 dfy-年月日-时分.tar.gz，先解开；里面的 events.db 旁边就是 images/）

服务器上（事件表在身体容器里）：
    docker compose run --rm body python scripts/replay.py data/events.db
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dfy import config  # noqa: E402
from dfy.events import EventLog  # noqa: E402
from dfy.replay import NotReplayable, replay  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="离线回放：用当前代码重跑一段记录，报告第一处分叉")
    ap.add_argument("db", help="要回放的事件表")
    ap.add_argument("--boot", type=int, default=-1, help="回放第几次启动的那一段：1 是第一次，-1 是最近一次（默认）")
    ap.add_argument("--images", help="他发来的图存在哪；默认是 db 旁边的 images/（备份解出来也是这样）")
    args = ap.parse_args()

    if not Path(args.db).is_file():
        raise SystemExit(f"找不到事件表：{args.db}")
    source = EventLog(args.db, readonly=True)
    boot = args.boot - 1 if args.boot > 0 else args.boot
    try:
        r = replay(source, boot=boot,
                   images_dir=Path(args.images) if args.images else Path(args.db).parent / "images")
    except NotReplayable as e:
        raise SystemExit(f"没法回放：{e}")
    finally:
        source.close()

    local = lambda t: t.astimezone(config.LIFE_TZ).strftime("%m-%d %H:%M:%S")  # noqa: E731
    print(f"回放 boot #{r.boot_seq}：{local(r.started_at)} → {local(r.ended_at)}，原记录 {r.total} 条事件")
    print(f"代码版本：录的时候 {r.original_version or '未知'}，现在 {r.current_version or '未知'}")
    print(f"对上了 {r.compared} 条")
    if r.prompt_changes:
        print(f"\n提示词变了、但输出照旧喂回去的调用 {len(r.prompt_changes)} 次：")
        for c in r.prompt_changes[:10]:
            print(f"  {local(c.at)}  {c.role}")
    if r.divergence:
        d = r.divergence
        print(f"\n第一处分叉：{d.why}")
        if d.expected:
            print(f"  原来：{local(d.expected.ts)} #{d.expected.seq} {d.expected.kind} {d.expected.payload}")
        if d.got:
            print(f"  现在：{local(d.got.ts)} {d.got.kind} {d.got.payload}")
        sys.exit(1)
    if r.truncated:
        print(f"\n原记录到此为止（进程停了，或这是正在跑的那一段）；回放还想接着写 {r.truncated}，不算分叉。")
    print("\n零分叉。")


if __name__ == "__main__":
    main()
