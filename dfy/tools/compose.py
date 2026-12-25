"""作曲（第 5 节，11-07）：compose。谷歌的 Lyria，一次一首，带图用 3.5；不给她挑档位。

- 写什么样的曲子（风格、乐器、情绪、速度）写在 prompt；给了 lyrics 就照着唱，不给就是器乐。
- 参考图（以图生曲：照着图的氛围写）最多 config.COMPOSE_REFS_MAX 张，取法同画画（人设图、收藏、工作室里的，dfy/tools/draw.py 的 _ref）；
  工具不收参考音频。
- 交给替她写曲的模型不算拿到外面：描述、歌词不过泄露那一关，写成的不另记只给他（同画画，dfy/tools/draw.py）。
- 群里的话叫起来的这一轮（Hands.asking）写的，一个群往回数 config.COMPOSE_GROUP_WINDOW 内最多 config.COMPOSE_GROUP_MAX 首；
  她自己想写不限（11-07 用户定）。
- 写成的按 sha256 存进 images/music（跟着备份，回放读原件），同时放进工作室的 config.STUDIO_COMPOSED/；
  要发给他、发到群里用 send（她用「聊天·发」调到）。
- 记 compose（按 config.COMPOSE_PRICES，算进今天的钱）。只在接了工作室、.env 有 DFY_GEMINI_KEY 时进工具表（dfy/core/life.py）。
"""

import base64
import hashlib
from functools import partial

from .. import config
from .. import events as ev
from ..files import atomic_write
from ..compose import ComposeError
from . import AWAKE, Tool, refs
from .draw import _ref, group_cooling


def save(data: bytes, mime: str, root, *, write: bool = True) -> dict:
    """存一首（按内容命名，同一首只存一份），回放只算记进 compose 的那几项。"""
    name = f"{hashlib.sha256(data).hexdigest()}.{config.COMPOSE_SUFFIXES[mime]}"
    path = root / name
    if write and not path.exists():
        root.mkdir(parents=True, exist_ok=True)
        atomic_write(path, data)
    return {"file": name, "type": mime, "bytes": len(data)}


def _compose(hands, args: dict) -> str:
    prompt = str(args.get("prompt") or "").strip()
    lyrics = str(args.get("lyrics") or "").strip()
    if not prompt:
        return "compose 没做：要写想要什么样的曲子。"
    if len(prompt) > config.COMPOSE_PROMPT_CHARS:
        return f"compose 没做：描述最多 {config.COMPOSE_PROMPT_CHARS} 字。"
    if len(lyrics) > config.COMPOSE_LYRICS_CHARS:
        return f"compose 没做：歌词最多 {config.COMPOSE_LYRICS_CHARS} 字。"
    raws = [str(r).strip() for r in args.get("refs") or ()]
    if not all(raws):
        return "compose 没做：参考图有一项是空的。"
    if len(raws) > config.COMPOSE_REFS_MAX:
        return f"compose 没做：参考图最多 {config.COMPOSE_REFS_MAX} 张。"
    if hands.composer is None:
        return "compose 没做成：这边没接作曲。"
    if hands.outside is None:
        return "compose 没做成：工作室连不上，写好了也放不进去。"
    now = hands.rec.clock.now()
    cooling = group_cooling(hands, now, ev.COMPOSE, config.COMPOSE_GROUP_WINDOW, config.COMPOSE_GROUP_MAX,
                            "compose", "写", "首")
    if cooling:
        return cooling
    refs = []
    for raw in raws:
        got = _ref(hands, raw)
        if isinstance(got, str):
            return f"compose 没做：{got}"
        refs.append(got)
    stamp = f"{now.astimezone(config.LIFE_TZ):%Y%m%d-%H%M%S}"
    record = {"prompt": prompt, "lyrics": lyrics, "refs": raws, "groups": [c for c, _ in hands.asking]}
    return hands.creation.start(ev.COMPOSE, _write(hands, record, refs, stamp))


def _sound(hands, args, *, instrumental=False):
    label = "纯音乐" if instrumental else "音效"
    limit = config.INSTRUMENTAL_MAX_SECONDS if instrumental else config.SOUND_MAX_SECONDS
    prompt = str(args.get("prompt") or "").strip()
    seconds = args.get("seconds")
    if not prompt or len(prompt) > config.COMPOSE_PROMPT_CHARS:
        return f"{label}没做：声音描述要写 1 到 {config.COMPOSE_PROMPT_CHARS} 字。"
    if (type(seconds) not in (int, float) or not 0.1 <= seconds <= limit
            or round(seconds, 1) != seconds):
        return f"{label}没做：时长填 0.1 到 {limit} 秒，最多一位小数。"
    now = hands.rec.clock.now()
    cooling = group_cooling(hands, now, ev.COMPOSE, config.COMPOSE_GROUP_WINDOW, config.COMPOSE_GROUP_MAX,
                            "instrumental" if instrumental else "sound", "做", "段")
    if cooling:
        return cooling
    record = {"prompt": prompt, "seconds": seconds, "lyrics": "", "refs": [], "groups": [c for c, _ in hands.asking]}
    if instrumental:
        record["instrumental"] = True
    stamp = f"{label}-{now.astimezone(config.LIFE_TZ):%Y%m%d-%H%M%S-%f}"
    return hands.creation.start(ev.COMPOSE, _write(hands, record, [], stamp))


SOUND = Tool(
    "sound", f"我能做音效和环境声。写清声源、远近、先后变化，填时长。做好放在{config.STUDIO_COMPOSED}/，"
    "可以用「工作室·听」试听，用「聊天·发」分享。和写歌共用群额度。人声和歌曲不在这里做。",
    {"type": "object", "properties": {
        "prompt": {"type": "string", "description": "想听到什么声音"},
        "seconds": {"type": "number", "description": f"0.1 到 {config.SOUND_MAX_SECONDS} 秒，最多一位小数"},
    }, "required": ["prompt", "seconds"]}, "作曲", AWAKE, _sound, work=True)


INSTRUMENTAL = Tool(
    "instrumental",
    "写纯音乐时我自己选。用「写」不填歌词是 Lyria 4，用「Codex纯音乐」是 Sound，可以指定秒数。"
    "想要人声或参考图就用「写」。这里做原创器乐，写清速度、乐器、情绪和段落变化。"
    f"做好放进工作室 {config.STUDIO_COMPOSED}/，可以试听、分享，和写歌共用群额度。",
    {"type": "object", "properties": {
        "prompt": {"type": "string", "description": "想写什么样的纯音乐"},
        "seconds": {"type": "number", "description": f"0.1 到 {config.INSTRUMENTAL_MAX_SECONDS} 秒，最多一位小数"},
    }, "required": ["prompt", "seconds"]}, "作曲", AWAKE, partial(_sound, instrumental=True), work=True)


def _write(hands, record, refs, stamp):
    lyrics = record["lyrics"]
    sound = "seconds" in record
    instrumental = record.get("instrumental", False)
    label = "纯音乐" if instrumental else "音效"
    model = config.SOUND_MODEL if sound else hands.composer.model_for(refs)
    if model is not None:
        record["model"] = model
    try:
        if sound:
            got = yield partial(hands.composer.sound, record["prompt"], record["seconds"], instrumental=instrumental)
        else:
            got = yield partial(hands.composer.compose, record["prompt"], lyrics, refs)
    except ComposeError as e:
        hands.rec(ev.COMPOSE, record | {"error": str(e)})
        return f"{label}没做成：{e}。" if sound else f"compose 没做成：{e}。"
    record["cost"] = config.COMPOSE_PRICES[model or config.COMPOSE_IMAGE_MODEL]
    if "save_error" in got:
        return hands.creation.save_failed(ev.COMPOSE, record, got["save_error"])
    path = f"{config.STUDIO_COMPOSED}/{stamp}.{config.COMPOSE_SUFFIXES[got['type']]}"
    try:
        saved = save(got["data"], got["type"], hands.images_dir / config.COMPOSED_IMAGES, write=hands.write_boards)
        if sound and hands.write_boards:
            original = hands.images_dir / config.COMPOSED_IMAGES / saved["file"]
            if "wav" in got:
                atomic_write(original.with_suffix(".wav"), got["wav"])
            atomic_write(original.with_suffix(".dat"), got["state"])
    except OSError as exc:
        return hands.creation.save_failed(ev.COMPOSE, record, type(exc).__name__)
    if "export_error" in got:
        record["export_error"] = got["export_error"]
    hands.rec(ev.COMPOSE, record | saved | {"path": path, "text": got["text"]})
    if "export_error" in got:
        return f"{got['export_error']}，原曲已留存：{path}。用「工作室·听」填这个路径和 original=true 可以听原曲。"
    _, err = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_PUT,
                              {"path": path, "data": base64.b64encode(got["data"]).decode("ascii")})
    if err is None:
        where = f"放进工作室了：{path}（{saved['bytes']} 字节）。要给他听用「聊天·发」"
    else:
        where = f"没放进工作室（{err}），原曲已留存：{path}"
        if hands.ear is not None:
            where += "。用「工作室·听」填这个路径和 original=true 可以听原曲"
    sung = f"\n它交回的歌词结构：\n{got['text']}" if lyrics and got["text"] else ""
    return f"{label}做好了，{where}。" if sound else f"写好了，{where}。{sung}"


COMPOSE = Tool(
    "compose",
    "我能写一首曲子：写清楚想要什么样的（风格、乐器、情绪、速度、多长），给歌词就照着唱，不给就是纯音乐。"
    "调和明暗直接写（比如 in C minor、冷、暗），速度写 BPM，不写它容易写成明亮的大调。"
    "写想要的，少写不要的：写了「不要鼓」也常照样有鼓，中段它爱自己加鼓、推高潮。"
    "乐器别写牌子名（比如 Rhodes），整段会被拦下来。"
    "歌词用什么语言唱就用什么语言写，可以用 [Verse] [Chorus] [Bridge] 标段落。"
    f"可以给几张参考图，照着图的氛围写（以图生曲）：可以写「我:完全体」这样的人设图；{refs.HOW}。"
    "不能拿一段音乐当参考。"
    f"写好的放进工作室的 {config.STUDIO_COMPOSED}/；要给他听再用「聊天·发」。"
    f"群里有人要我写，一个群 {int(config.COMPOSE_GROUP_WINDOW.total_seconds() // 60)} 分钟内最多写 "
    f"{config.COMPOSE_GROUP_MAX} 首。",
    {"type": "object", "properties": {
        "prompt": {"type": "string", "description": f"想要什么样的曲子，最多 {config.COMPOSE_PROMPT_CHARS} 字"},
        "lyrics": {"type": "string", "description": f"歌词，最多 {config.COMPOSE_LYRICS_CHARS} 字；不给就是纯音乐"},
        "refs": {"type": "array", "items": {"type": "string"},
                 "description": f"参考图，最多 {config.COMPOSE_REFS_MAX} 张：「我:完全体」这样的人设图；{refs.HOW}"},
    }, "required": ["prompt"]}, "作曲", AWAKE, _compose, work=True)
