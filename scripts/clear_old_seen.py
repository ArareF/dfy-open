"""清掉 11-29 以前攒下的、没人抓着的图（一次性）。

11-29 起没人抓着的图（群里的、工具交回的）存进过眼的目录 images/seen，开新一段时身体自己清一周没碰过的
（config.SEEN_IMAGES）。这以前的都混在别处、只进不出：群里收到的在 images/ 根下（和他私信发的在一起），
工具交回的、拼的分镜、早先窥屏的在 images/web/（和她画的、做的动图在一起）。这个脚本按事件表认出哪些没人抓着，
删掉修改时间在 --days 天以前的：
  - 根下：只在群里（group_in）出现过的。他私信发的（message_in、media_in）、收藏在身体这边的（collect 的 storage 是身体）
    留着；事件表里找不到的也留着（认不出来历的不删）。
  - web/：不是她画的（draw 的 file）、做的动图（animate 的 file、gif）的。
子目录（peek、seen、sent、music、voices、files）不碰。删的是像素，事件表里她当时看到了什么、说了什么都还在。
上线后跑一次清一周以前的，一周后再跑一次清剩下的。不加 --apply 只数一数、不删。不告诉她，不在档案里留记录。

服务器上（以容器用户跑，数据在 /app/data）：
    docker compose exec -T -u 10001 body python scripts/clear_old_seen.py data --apply
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dfy import config  # noqa: E402
from dfy import events as ev  # noqa: E402
from dfy.events import EventLog  # noqa: E402
from dfy.tools.external import WEB_IMAGES  # noqa: E402

_HIS = (ev.MESSAGE_IN, ev.MEDIA_IN)
_MADE = (ev.DRAW, ev.ANIMATE)
_BODY = "身体"  # 收藏在身体这边的（collect 的 storage）


def _files(payload: dict) -> set[str]:
    """一条消息里存下了的图（没下载下来的没有 file）。带 dir 的已经在子目录里了，不算根下的。"""
    return {x["file"] for x in payload.get("images") or () if isinstance(x, dict) and x.get("file") and not x.get("dir")}


def passing(log: EventLog, images_dir: Path) -> dict[str, list[Path]]:
    """没人抓着的旧图：{"群里的": 根下的文件, "工具交回的": web/ 下的文件}，只列真在盘上的。"""
    his, group, made = set(), set(), set()
    for e in log.all():
        p = e.payload
        if e.kind in _HIS:
            his |= _files(p)
        elif e.kind == ev.GROUP_IN:
            group |= _files(p)
        elif e.kind == ev.COLLECT and p.get("op") == "add" and p.get("storage") == _BODY:
            his.add(p.get("file"))
        elif e.kind in _MADE:
            made |= {p[k] for k in ("file", "gif") if p.get(k)}
    web = images_dir / WEB_IMAGES
    return {"群里的": sorted(images_dir / f for f in group - his if (images_dir / f).is_file()),
            "工具交回的": sorted(p for p in web.iterdir() if p.is_file() and p.name not in made) if web.is_dir() else []}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data", type=Path, help="数据目录（里面有 events.db 和 images/）")
    ap.add_argument("--days", type=float, default=config.SEEN_IMAGES_KEEP.days,
                    help=f"只删修改时间在这么多天以前的（默认 {config.SEEN_IMAGES_KEEP.days}，同过眼的目录）")
    ap.add_argument("--apply", action="store_true", help="真删；不加只数一数")
    args = ap.parse_args(argv)
    log = EventLog(args.data / "events.db", readonly=True)
    try:
        found = passing(log, args.data / config.IMAGES_DIR.name)
    finally:
        log.close()
    cutoff = time.time() - args.days * 86400
    for what, paths in found.items():
        old = [p for p in paths if p.stat().st_mtime < cutoff]
        size = sum(p.stat().st_size for p in old)
        print(f"{what}：一共 {len(paths)} 张，{args.days:g} 天以前的 {len(old)} 张，{size / 2 ** 20:.0f} MB")
        if args.apply:
            for p in old:
                p.unlink()
    print("删了。" if args.apply else "没删（加 --apply 才删）。")


if __name__ == "__main__":
    main()
