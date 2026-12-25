"""让一张图动起来（第 5 节，11-28）：animate，「画画·动」。xAI 的 Grok Imagine Video 1.5 Lite，只用这一个（他定的）。

- 第一帧是一张图，写法同画画的参考图（人设图、收藏、工作室里的，包括她画过的，dfy/tools/draw.py 的 _ref）；
  prompt 写怎么动；秒数 config.ANIMATE_SECONDS 之内，不填 config.ANIMATE_DEFAULT_SECONDS。
- 交给替她做动图的模型不算拿到外面：描述不过泄露那一关，做成的不另记只给他（同画画）。
- 群里的话叫起来的这一轮（Hands.asking）做的，一个群往回数 config.ANIMATE_GROUP_WINDOW 内最多 config.ANIMATE_GROUP_MAX 段；
  她自己想做不限。
- 做成的 mp4 和转好的 GIF 都按 sha256 存进 images/web（跟着备份，回放读原件）；GIF 放进工作室的 config.STUDIO_DRAWN/，
  要发给他、发到群里用 send（「聊天·发」）。她当下看到的是 mp4 拼成的分镜（同别处的视频，Outside._showing）。
- 记 animate（花费照接口回的，算进今天的钱）。说明里写明一段的钱顶好几张画，别随手用（11-28 他定）；
  身体不另设限额，xAI 账户是预付的，余额就是保险丝。只在接了工作室、.env 有 DFY_XAI_KEY 时进工具表（dfy/core/life.py）。
"""

import base64
from functools import partial

from .. import config, images
from .. import events as ev
from ..animate import AnimateError
from . import AWAKE, Result, Tool, refs
from .draw import _ref, group_cooling
from .external import WEB_IMAGES

LO, HI = config.ANIMATE_SECONDS


def _animate(hands, args: dict) -> str | Result:
    what = str(args.get("what") or "").strip()
    prompt = str(args.get("prompt") or "").strip()
    seconds = args.get("seconds")
    if seconds is None:
        seconds = config.ANIMATE_DEFAULT_SECONDS
    if not what:
        return "animate 没做：要写让哪张图动起来。"
    if not prompt:
        return "animate 没做：要写怎么动。"
    if len(prompt) > config.ANIMATE_PROMPT_CHARS:
        return f"animate 没做：怎么动最多写 {config.ANIMATE_PROMPT_CHARS} 字。"
    if not LO <= seconds <= HI:  # 类型由参数表先查
        return f"animate 没做：一段 {LO} 到 {HI} 秒。"
    if hands.animator is None:
        return "animate 没做成：这边没接这个。"
    if hands.outside is None:
        return "animate 没做成：工作室连不上，做好了也放不进去。"
    now = hands.rec.clock.now()
    cooling = group_cooling(hands, now, ev.ANIMATE, config.ANIMATE_GROUP_WINDOW, config.ANIMATE_GROUP_MAX,
                            "animate", "做", "段")
    if cooling:
        return cooling
    got = _ref(hands, what)
    if isinstance(got, str):
        return f"animate 没做：{got}"
    data, mime = got
    path = f"{config.STUDIO_DRAWN}/{now.astimezone(config.LIFE_TZ):%Y%m%d-%H%M%S}.gif"
    record = {"what": what, "prompt": prompt, "seconds": seconds, "path": path,
              "groups": [c for c, _ in hands.asking]}
    return hands.creation.start(ev.ANIMATE, _make(hands, record, (data, mime)))


def _make(hands, record, image):
    path = record["path"]
    try:
        made = yield partial(hands.animator.animate, record["prompt"], image, record["seconds"])
    except AnimateError as e:
        if e.cost is not None:
            record["cost"] = e.cost
        hands.rec(ev.ANIMATE, record | {"error": str(e)})
        return f"animate 没做成：{e}。"
    record["cost"] = made["cost"]
    if "save_error" in made:
        return hands.creation.save_failed(ev.ANIMATE, record, made["save_error"])
    web = hands.images_dir / WEB_IMAGES
    try:
        clip = images.save_video(made["video"], web, write=hands.write_boards)
        gif = images.save(made["gif"], "image/gif", web, write=hands.write_boards)
    except OSError as exc:
        return hands.creation.save_failed(ev.ANIMATE, record, type(exc).__name__)
    hands.rec(ev.ANIMATE, record | clip | {"gif": gif["file"]})
    _, err = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_PUT,
                              {"path": path, "data": base64.b64encode(made["gif"]).decode("ascii")})
    where = f"放进工作室了：{path}。要给他看用「聊天·发」" if err is None else \
        f"没放进工作室（{err}），原片和 GIF 已留存"
    return hands.outside._showing(f"动起来了，{where}。", ({"file": clip["file"], "type": clip["type"]},))


ANIMATE = Tool(
    "animate",
    "我能让一张图动起来，做成几秒的小动图：写清楚让哪张图动、怎么动（动作、表情、镜头别动之类）。"
    f"图的写法和画画的参考图一样：可以写「我:Q版」这样的人设图；{refs.HOW}。"
    "想要一张动图，先画一张，再让它动。"
    f"做好的 GIF 放进工作室的 {config.STUDIO_DRAWN}/；要给他看再用「聊天·发」。"
    "一段的钱顶好几张画，账上钱也不多，想玩可以试试，别随手用。"
    f"群里有人要我做，一个群 {int(config.ANIMATE_GROUP_WINDOW.total_seconds() // 60)} 分钟内最多做 "
    f"{config.ANIMATE_GROUP_MAX} 段。",
    {"type": "object", "properties": {
        "what": {"type": "string",
                 "description": f"让哪张图动起来，它就是第一帧：「我:Q版」这样的人设图；{refs.HOW}"},
        "prompt": {"type": "string", "description": f"怎么动，最多 {config.ANIMATE_PROMPT_CHARS} 字"},
        "seconds": {"type": "integer", "minimum": LO, "maximum": HI,
                    "description": f"多长，{LO} 到 {HI} 秒，默认 {config.ANIMATE_DEFAULT_SECONDS}；越长越贵"},
    }, "required": ["what", "prompt"]}, "画画", AWAKE, _animate, work=True)
