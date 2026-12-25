"""他给她看过的画面（11-30 他定）：翻回去看（review_frames），挑几张放进工作室留下（frame_to_studio）。

面对面时那台送来的画面（通话里的一份 scene 的主图、他当面说话时带的那张 seen）存在 images/peek，一天后删、不进备份
（11-10 他定的隐私）。重不重要当下不一定知道，所以一天之内都能翻回去看、挑着留：
- 翻：拼成一张，每格上面写时刻（dfy/glance.py），一张最多 config.FRAMES_REVIEW_CELLS 格，多了照实说还有几张、从几点接着翻。
  不写从几点起就是最近那一场：最新一张往前，到上一次通话停了为止。拼的那张也放在 images/peek，跟着一天后删。
- 留：写那张的时刻，放进工作室「他发的/画面/」下，按时刻起名。工作室在外面，放进去要写一句为什么、判一次（dfy/kernel/gates.py 的 taking_out），
  往群里、往网上发都拦着；放进去的长期留、跟着工作室备份。
算不算还在按注入的钟算（离现在不到 PEEK_IMAGES_KEEP），不看文件在不在：回放时原图可能早删了，判的范围也要和原跑一样。
屏幕和摄像头一样算。之前几张拼成的小图（scene 的 board）不算一张画面，不翻也不留。
"""

import base64
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from PIL import Image

from .. import config, glance, images
from .. import events as ev
from ..kernel.gates import STUDIO_OUTSIDE, taking_out
from . import AWAKE, Result, Tool

_CLOCK = re.compile(r"\s*(\d{1,2})\s*[:：]\s*(\d{2})(?:\s*[:：]\s*(\d{2}))?\s*")
FRAMES_BOARD = "frames"  # 翻画面拼的那张（glance.render 的 kind）
STUDIO_FRAMES = f"{config.STUDIO_VOICES}/画面"  # 放进工作室的哪个目录：他发的/ 下面


@dataclass(frozen=True)
class Frame:
    seq: int
    at: datetime  # 生活时区的时刻
    device: str
    file: str
    type: str


def _frames(hands) -> tuple[list[Frame], list[int]]:
    """还在的画面（按先后），和这段时间里通话停了的那几条的 seq。"""
    now = hands.rec.clock.now()
    frames, stops, files = [], [], set()
    for e in hands.rec.log.between(now - config.PEEK_IMAGES_KEEP, kinds=(ev.SCENE, ev.MESSAGE_IN, ev.CALL)):
        p = e.payload
        if e.kind == ev.CALL:
            if not p.get("on"):
                stops.append(e.seq)
            continue
        pic = p.get("main") if e.kind == ev.SCENE else (p.get("seen") if p.get("via") == "face" else None)
        if pic and pic.get("file") and pic.get("type") in config.IMAGE_TYPES and pic["file"] not in files:
            files.add(pic["file"])  # 同一张（他说话时带的正是刚送来的那张）只算一次
            frames.append(Frame(e.seq, e.ts.astimezone(config.LIFE_TZ), p.get("device") or "", pic["file"], pic["type"]))
    return frames, stops


def _clock(said, now: datetime) -> tuple[datetime, bool] | None:
    """她写的时刻（23:01 或 23:01:37）：离现在最近的、不晚于现在的那一刻，和写没写到秒。认不出为 None。"""
    m = _CLOCK.fullmatch(str(said or ""))
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), m.group(3)
    if h > 23 or mi > 59 or (s is not None and int(s) > 59):
        return None
    local = now.astimezone(config.LIFE_TZ)
    at = local.replace(hour=h, minute=mi, second=int(s or 0), microsecond=0)
    if at > local:
        at -= timedelta(days=1)
    return at, s is not None


def _hms(at: datetime) -> str:
    return f"{at:%H:%M:%S}"


def _review(hands, args: dict) -> str | Result:
    frames, stops = _frames(hands)
    if not frames:
        return TEXT["none"]
    now = hands.rec.clock.now()
    start = args.get("from")
    if str(start or "").strip():
        got = _clock(start, now)
        if got is None:
            return TEXT["bad_time"].format(said=start)
        shown = [f for f in frames if f.at >= got[0]]
        if not shown:
            return TEXT["none_after"].format(at=str(start).strip())
    else:
        last = frames[-1].seq
        cut = max((s for s in stops if s < last), default=0)
        shown = [f for f in frames if f.seq > cut]
    page, rest = shown[:config.FRAMES_REVIEW_CELLS], shown[config.FRAMES_REVIEW_CELLS:]
    root = hands.images_dir / config.PEEK_IMAGES
    labels = [_hms(f.at) for f in page]
    try:
        board = glance.render(FRAMES_BOARD, {"files": [f.file for f in page]}, labels,
                              lambda: [Image.open(root / f.file) for f in page], root,
                              write=hands.write_boards) | {"dir": config.PEEK_IMAGES}
    except (OSError, ValueError) as e:
        return TEXT["board_failed"].format(error=e)
    devices = "、".join(f"「{d}」" for d in dict.fromkeys(f.device for f in page if f.device))
    text = TEXT["shown"].format(first=labels[0], last=labels[-1], n=len(page), devices=devices)
    if rest:
        text += TEXT["more"].format(n=len(rest), next=_hms(rest[0].at))
    return Result(text, (board,))


def _to_studio(hands, args: dict) -> str:
    said = str(args.get("at") or "").strip()
    got = _clock(said, hands.rec.clock.now())
    if got is None:
        return TEXT["bad_time"].format(said=said)
    at, exact = got
    frames, _ = _frames(hands)
    span = timedelta(seconds=1 if exact else 60)
    hits = [f for f in frames if at <= f.at.replace(microsecond=0) < at + span]
    if not hits:
        return TEXT["not_found"].format(at=said)
    if len(hits) > 1:
        return TEXT["which_one"].format(at=said, n=len(hits), times="、".join(_hms(f.at) for f in hits))
    frame = hits[0]
    if hands.outside is None:
        return TEXT["no_studio"]
    refused = taking_out(hands.senses, "frame_to_studio", "他面对面时给它看的一张画面（他的屏幕或摄像头）", STUDIO_OUTSIDE,
                         str(args.get("why") or ""), what="这张画面", to="工作室")
    if refused:
        return refused
    try:
        data = (hands.images_dir / config.PEEK_IMAGES / frame.file).read_bytes()
    except OSError:
        return TEXT["gone"].format(at=_hms(frame.at))
    if images.sniff(data) != frame.type:
        return TEXT["gone"].format(at=_hms(frame.at))
    target = f"{STUDIO_FRAMES}/{frame.at:%m%d-%H%M%S}.{config.IMAGE_TYPES[frame.type]}"
    _, err = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_PUT,
                              {"path": target, "data": base64.b64encode(data).decode("ascii")})
    if err:
        return TEXT["put_failed"].format(error=err)
    return TEXT["done"].format(path=target)


# 写给她的话（11-30 起这几句由 Gemini 写，见设计文档第 7 节"给她的话怎么写"）
TEXT = {
    "none": "这一天里没有他给我看过的画面。",
    "bad_time": "没认出「{said}」是几点，要写成 23:01 或 23:01:37 这样。",
    "none_after": "{at} 以后没有他给我看过的画面。",
    "board_failed": "画面没拼成，原因是 {error}。",
    "shown": "{first} 到 {last}，{devices}那边给我看过的 {n} 张，每格上面是时刻。",
    "more": "\n后面还有 {n} 张，从 {next} 接着翻。",
    "not_found": "{at} 没有他给我看过的画面，一天以前的已经没了。",
    "which_one": "{at} 那一分钟有 {n} 张，分别是 {times}，要写到秒。",
    "no_studio": "工作室连不上，放不进去。",
    "gone": "{at} 那张已经没了。",
    "put_failed": "工作室那边没放上，原因是 {error}。",
    "done": "放进工作室了，路径是 {path}。",
}

REVIEW = Tool(
    "review_frames",
    "我能翻回去看他面对面时给我看过的屏幕或摄像头画面，一天以内的都在。画面拼成一张，每格写着时刻，不写从几点起就翻最近那一场。",
    {"type": "object", "properties": {
        "from": {"type": "string", "description": "从几点起翻，写成 23:01 这样，不写就翻最近那一场"},
    }},
    "翻画面", AWAKE, _review)

TO_STUDIO = Tool(
    "frame_to_studio",
    "我能把他给我看过的一张画面放进工作室留下来，写那张的时刻就行，一天以内的都还在。放进工作室还要写一句为什么。",
    {"type": "object", "properties": {
        "at": {"type": "string", "description": "哪一张的时刻，写成 23:01 或 23:01:37"},
        "why": {"type": "string", "description": "为什么要把它放进工作室，一句话"},
    }, "required": ["at", "why"]},
    "在工作室", AWAKE, _to_studio, work=True)
