"""画画（第 5 节，11-03）：draw。几家画师（config.DRAW_PAINTERS，dfy/paint.py）按固定顺序自动顺延
（Codex → GPT → Nano Banana → Grok），不给她挑画师或档位；配了哪几家就接哪几家，前面挂了（包括占锁、超时、
额度用完或审核拒画）自动换下一家，每家失败当场落一条 draw 事件（同时刷新存活信号并留账）。

- 要动图先画一张，再用「画画·动」（dfy/tools/animate.py）让它动起来；GPT 自己出的 GIF 画得卡，11-28 试过不用。

- 参考图（以图生图）最多 config.DRAW_REFS_MAX 张，可以是她的人设图（见 config.SELF_SHEETS，
  在 config.SELF_SHEETS_DIR）、收藏夹里的（"#12"）、工作室里的文件（路径，包括她自己画过的）。
- 交给替她画的模型不算拿到外面：描述不过泄露那一关，他私信发来的图也可以拿来参考。画出来的是她的作品，
  放进工作室，不另记只给他。
- 群里的话叫起来的这一轮（Hands.asking）画的，一个群往回数 config.DRAW_GROUP_WINDOW 内最多 config.DRAW_GROUP_MAX 张；
  她自己想画不限（11-03 用户定）。
  身体分不清她是不是被人求着画，只看这一轮是不是群里的话叫起来的。
- 画成的图按 sha256 存进 images/web（跟着备份），放进结果里她当下看得到；同时放进工作室的 config.STUDIO_DRAWN/，
  要发给他、发到群里用 send（她用「聊天·发」调到），也能放进她做的网页里。
- 记 draw（谁画的 by、花费也在里面，花费算进今天的钱）。只在接了工作室、至少有一家画师时进工具表（dfy/core/life.py）。
- 放进工作室的扩展名跟着交回来的格式走（PNG、JPEG 或 WebP）。
"""

import base64
from datetime import datetime, timedelta
from functools import partial

from .. import config, images
from .. import events as ev
from ..paint import PaintError
from ..plugins import image_of
from . import AWAKE, Result, Tool
from . import refs
from .external import WEB_IMAGES

REF_TYPES = ("image/png", "image/jpeg", "image/webp")  # OpenAI 收的参考图格式


def group_cooling(hands, now: datetime, kind: str, window: timedelta, most: int, tool: str, verb: str,
                  unit: str) -> str | None:
    """群里的话叫起来的这一轮：这几个群里有做满了的（往回数 window 内 kind 已经成了 most 次），返回照实的说明。
    draw（画 N 张）和 compose（写 N 首）共用。"""
    asking = dict(hands.asking)
    if not asking:
        return None
    since = now - window
    done: dict[str, list] = {c: [] for c in asking}  # 每个群窗口里做成的时间，新的在前
    for e in hands.rec.log.latest(kind):
        if e.ts <= since:  # 出了窗口的不算
            break
        if not e.payload.get("error"):
            for c in e.payload.get("groups") or ():
                if c in done:
                    done[c].append(e.ts)
    for c, times in done.items():
        if len(times) >= most:
            free = times[most - 1] + window  # 窗口里最早算数的那次出窗口时
            left = max(1, round((free - now).total_seconds() / 60))
            minutes = int(window.total_seconds() // 60)
            return (f"{tool} 没做：这一轮是群「{asking[c]}」里的话叫起来的，一个群 {minutes} 分钟内最多{verb} "
                    f"{most} {unit}，这 {minutes} 分钟里已经{verb}满了，还要等大约 {left} 分钟。"
                    f"你自己想{verb}的不受这个限制。")
    return None


def _cooling(hands, now: datetime) -> str | None:
    return group_cooling(hands, now, ev.DRAW, config.DRAW_GROUP_WINDOW, config.DRAW_GROUP_MAX, "draw", "画", "张")


def _ref_labeled(hands, raw: str) -> tuple[bytes, str, str] | str:
    """一张参考图：（字节，格式，称呼）；不行就返回原因。"""
    ref = refs.parse(raw)
    if ref.kind == refs.SELF:
        name = config.SELF_SHEETS.get(ref.which)
        if name is None:
            return f"人设图只有{'、'.join(f'「我:{k}」' for k in config.SELF_SHEETS)}。"
        try:
            data = (config.SELF_SHEETS_DIR / name).read_bytes()
        except OSError as e:
            return f"人设图「{ref.which}」读不到（{e}）。"
        return data, images.sniff(data) or "image/webp", f"我的{ref.which}人设图"
    if ref.kind == refs.SEEN:
        got, missing = refs.find_seen(hands.rec.log, hands.images_dir, ref.which, allow_n=False)
        if got is None:
            return missing
        if got.moving:
            return f"{refs.seen_called(got)}是动图，不能当参考。"
        loaded = refs.seen_bytes(got, hands.images_dir, "参考图")
        if isinstance(loaded, str):
            return loaded
        data, mime = loaded
        if mime not in REF_TYPES:
            return f"参考图「{raw}」是 {mime}，只能是 PNG、JPEG 或 WebP。"
        return data, mime, f"{got.source}{'' if got.avatar else '发的'}{refs.seen_called(got)}"
    if ref.kind == refs.PACK:
        got = refs.pack(hands.state, ref)
        if isinstance(got, (str, bytes)):
            return got if isinstance(got, str) else (got, "image/png", f"表情包「{ref.which}」")
        item = got  # 收藏夹里起了表情包名字的：照收藏的取
    if ref.kind == refs.COLLECTED:
        item, missing = refs.collected(hands.state, ref)
        if item is None:
            return missing
    if ref.kind in (refs.PACK, refs.COLLECTED):
        if refs.moving(item):
            return f"{refs.called(item)}是动图，不能当参考。"
        try:  # 收藏的图在身体的图片目录里
            data = (hands.images_dir / item.file).read_bytes()
        except OSError as e:
            return f"参考图「{raw}」没取出来（{e}）。"
        mime = images.sniff(data)
        if mime not in REF_TYPES:
            return f"参考图「{raw}」是 {mime}，只能是 PNG、JPEG 或 WebP。"
        return data, mime, f"收藏的{refs.called(item)}"
    result, why = hands.outside.io(config.STUDIO_PLUGIN, "view", {"path": ref.which})
    if why is not None:
        # 画成后可能没能放进工作室，按同一路径取最近一次画成的原图。
        if ref.kind == refs.STUDIO and ref.which.startswith(f"{config.STUDIO_DRAWN}/"):
            for e in hands.rec.log.latest(ev.DRAW):
                p = e.payload
                if p.get("error") or p.get("path") != ref.which:
                    continue
                if p.get("file"):
                    try:
                        data = (hands.images_dir / WEB_IMAGES / p["file"]).read_bytes()
                    except OSError as exc:
                        return f"参考图「{raw}」没取出来（{why}，原图也读不到：{exc}）。"
                    mime = images.sniff(data)
                    if mime in REF_TYPES:
                        return data, mime, ref.which
                break
        return f"参考图「{raw}」没取出来（{why}）。"
    try:
        data, mime = image_of(result)
    except ValueError as e:
        return f"参考图「{raw}」不是能看的图（{e}）。"
    if mime not in REF_TYPES:
        return f"参考图「{raw}」是 {mime}，只能是 PNG、JPEG 或 WebP。"
    return data, mime, ref.which


def _ref(hands, raw: str) -> tuple[bytes, str] | str:
    """一张参考图：（字节，格式）；不行就返回原因（animate / compose 共用）。"""
    got = _ref_labeled(hands, raw)
    return got if isinstance(got, str) else (got[0], got[1])


def _draw(hands, args: dict) -> str | Result:
    prompt = args["prompt"]
    if not prompt.strip():
        return "draw 没做：要写画什么。"
    if len(prompt) > config.DRAW_PROMPT_CHARS:
        return f"draw 没做：描述最多 {config.DRAW_PROMPT_CHARS} 字。"
    shape = args.get("shape") or "方"
    if shape not in config.DRAW_SHAPES:
        return f"draw 没做：shape 只能是{'、'.join(config.DRAW_SHAPES)}。"
    raws = [str(r).strip() for r in args.get("refs") or ()]
    if not all(raws):
        return "draw 没做：参考图有一项是空的。"
    if len(raws) > config.DRAW_REFS_MAX:
        return f"draw 没做：参考图最多 {config.DRAW_REFS_MAX} 张。"
    if hands.painter is None or not hands.painter.names:
        return "draw 没做成：这边没接画画。"
    if hands.outside is None:
        return "draw 没做成：工作室连不上，画好了也放不进去。"
    now = hands.rec.clock.now()
    cooling = _cooling(hands, now)
    if cooling:
        return cooling
    refs = []
    labels = []
    for raw in raws:
        got = _ref_labeled(hands, raw)
        if isinstance(got, str):
            return f"draw 没做：{got}"
        data, mime, label = got
        refs.append((data, mime))
        labels.append(label)
    stem = f"{config.STUDIO_DRAWN}/{now.astimezone(config.LIFE_TZ):%Y%m%d-%H%M%S}"
    groups = [c for c, _ in hands.asking]
    return hands.creation.start(ev.DRAW, _paint(hands, prompt, shape, refs, labels, raws, stem, groups))


def _paint(hands, prompt, shape, refs, labels, raws, stem, groups):
    """参考图、群和路径按发起时刻固定，返回后只在主循环里落账、保存、顺延。"""
    errors: list[str] = []
    for by in hands.painter.names:
        size = (config.DRAW_PAINTERS.get(by) or {}).get("sizes", {}).get(shape, "")
        record = {"prompt": prompt, "refs": raws, "size": size, "path": f"{stem}.png", "groups": groups, "by": by}
        try:
            got = yield partial(hands.painter.draw, by, prompt, shape, refs)
        except PaintError as e:
            hands.rec(ev.DRAW, record | {"error": str(e)} | e.spent)
            errors.append(str(e))
            continue
        spent = {"usage": got["usage"], "cost": got["cost"]}
        if "save_error" in got:  # 回放没有存下来的作品
            return hands.creation.save_failed(ev.DRAW, record | spent, got["save_error"])
        data = got["data"]
        mime = images.sniff(data)
        if mime not in REF_TYPES:
            why = "交回来的不是能看的图"
            hands.rec(ev.DRAW, record | {"error": why} | spent)
            errors.append(why)
            continue
        path = f"{stem}.{config.IMAGE_TYPES[mime]}"
        try:
            saved = images.save(data, mime, hands.images_dir / WEB_IMAGES, write=hands.write_boards)
        except OSError as exc:
            return hands.creation.save_failed(ev.DRAW, record | spent, type(exc).__name__)
        hands.rec(ev.DRAW, record | {"path": path} | saved | spent)
        _, err = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_PUT,
                                  {"path": path, "data": base64.b64encode(data).decode("ascii")})
        where = f"放进工作室了：{path}。要给他看用「聊天·发」" if err is None else \
            f"没放进工作室（{err}），原图已留存，接着画时参考图可以写 {path}"
        shape_word = {"方": "方图", "竖": "竖图", "横": "横图"}[shape]
        if labels:
            joined = labels[0] if len(labels) == 1 else f"{'、'.join(labels[:-1])}和{labels[-1]}"
            text = f"照着{joined}画好了{shape_word}，{where}。"
        else:
            text = f"只照文字画好了{shape_word}，没带参考图，{where}。"
        return Result(text, ({"file": saved["file"], "type": saved["type"]},))
    last = errors[-1]
    if len(errors) == 1:
        return f"draw 没做成：{last}。"
    return f"draw 没做成：试了几次都没画成（最后一次：{last}）。"


DRAW = Tool(
    "draw",
    "我能画一张图：写清楚画什么、什么风格，可以带几张参考图照着改或照着画。"
    "画面里有我时，带一张我的人设图，按这张画里我穿什么来选，不按叫法选：\n"
    f"「我:完全体」：穿平时那身{config.USUAL_OUTFIT}。{config.USUAL_LOOK}。画名单里没有的衣服时也带它，认脸和头发。\n"
    + "".join(f"「我:{name}」：{look}。\n" for name, look in config.OUTFITS.items()) +
    "「我:迷你」「我:Q版」：平时那身的迷你版和 Q 版，要画成迷你或 Q 版时用。\n"
    "一个我只带一张。明说不带参考图、画的不是我，就不带。创可贴只跟平时那身。\n"
    "照上一张或某张已有的画局部修改时，把要改的那张放进参考图第一张，人设图放后面；"
    f"也可以用别的参考图：{refs.HOW}。"
    f"画好的放进工作室的 {config.STUDIO_DRAWN}/，我当下就看得到；要给他看再用「聊天·发」。"
    f"群里有人要我画，一个群 {int(config.DRAW_GROUP_WINDOW.total_seconds() // 60)} 分钟内最多画 {config.DRAW_GROUP_MAX} 张。",
    {"type": "object", "properties": {
        "prompt": {"type": "string", "description": f"画什么，最多 {config.DRAW_PROMPT_CHARS} 字；写清楚内容、风格、构图"},
        "refs": {"type": "array", "items": {"type": "string"},
                 "description": f"参考图，最多 {config.DRAW_REFS_MAX} 张。画面里有我就从人设图里按衣服选一张；{refs.HOW}"},
        "shape": {"type": "string", "enum": list(config.DRAW_SHAPES), "description": "方图、竖图还是横图，默认方"},
    }, "required": ["prompt"]}, "画画", AWAKE, _draw, work=True)


def tool(_names: tuple[str, ...] = ()) -> Tool:
    return DRAW
