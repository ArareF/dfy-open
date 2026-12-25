"""替她听（11-07 用户定）：listen。她听不到声音，工作室里的音频（自己写的曲、自己的声音、他发的语音）交给耳朵听，
写成文字给她（dfy/ear.py）。

- 默认经工作室的 get_file 取（最大 8MB）。明确选 original 时只从同路径的成功作曲记录取原曲。
  两者都只听开头 config.LISTEN_MAX_SECONDS 秒。
- want 写了想要什么样的：耳朵先不看这句听一遍，再对照着听一遍说哪里不像（免得意图带偏耳朵）。
  want 和音频要发给谷歌，和作曲一样不过泄露反射。
- 身体里装了分类模型就另附它每 10 秒认出的几类声音（11-08，dfy/tags.py）：Gemini 听环境声常认错声源，
  分类模型认持续的声源比较准，两边对着看；回响里的脚步、敲击它也认不出，结果里照实说。
- 记 listen（花费算进今天的钱）。只在接了工作室、.env 有 DFY_GEMINI_KEY 时进工具表（dfy/core/life.py）。
"""

from .. import config
from .. import events as ev
from ..ear import EarError, duration
from ..plugins import file_of
from ..tags import lines
from . import refs
from . import AWAKE, Tool


def _listen(hands, args: dict) -> str:
    ref = refs.parse(args.get("path"))
    path = ref.which
    if ref.kind != refs.STUDIO:
        return "listen 没做：只能听工作室里的音频，path 写它在工作室里的路径。"
    want = str(args.get("want") or "").strip()
    if not path:
        return "listen 没做：要写工作室里音频的路径。"
    if len(want) > config.LISTEN_WANT_CHARS:
        return f"listen 没做：想要什么样的最多写 {config.LISTEN_WANT_CHARS} 字。"
    if hands.ear is None:
        return "listen 没做成：这边没接耳朵。"
    record = {"path": path, "want": want, "by": config.EAR_MODEL}
    original = args.get("original") is True
    if original:
        # 路径只作匹配，磁盘文件名始终来自她自己写成的那首曲子的记录。
        song = next((e.payload for e in hands.rec.log.latest(ev.COMPOSE)
                     if e.payload.get("path") == path and e.payload.get("file")), None)
        if song is None:
            return "listen 没做成：这个路径没有我写好的原曲。"
        try:
            data = (hands.images_dir / config.COMPOSED_IMAGES / song["file"]).read_bytes()
        except OSError as exc:
            return f"listen 没做成：原曲读不到（{type(exc).__name__}）。"
        record["original"] = True
    else:
        if hands.outside is None:
            return "listen 没做成：工作室连不上。"
        result, why = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_GET, {"path": path})
        if why is not None:
            return f"listen 没做成：文件没取出来（{why}）"
        try:
            data = file_of(result)
        except ValueError as e:
            return f"listen 没做成：{e}"
    try:
        got = hands.ear.listen(data, want)
    except EarError as e:  # 没听成也照实记花了的钱
        hands.rec(ev.LISTEN, record | {"error": str(e)} | ({"cost": e.cost} if e.cost else {}))
        return f"listen 没做成：{e}。"
    hands.rec(ev.LISTEN, record | {k: got[k] for k in ("text", "compare", "cut", "cost", "usage")}
              | {"seconds": round(got["seconds"], 1)}
              | {k: got[k] for k in ("tags", "compare_error", "tags_error") if got.get(k)})
    head = f"只听了前{duration(got['seconds'])}" if got["cut"] else f"听了{duration(got['seconds'])}"
    source = f"原曲 {path}" if original else path
    out = f"听了 {source}（{head}），听到的：\n\n{got['text']}"
    if got["compare"]:
        out += f"\n\n对照想要的：\n{got['compare']}"
    elif got.get("compare_error"):
        out += f"\n\n对照想要的那一遍没听成：{got['compare_error']}。"
    return out + tags_text(got, got["seconds"])


def tags_text(got: dict, seconds: float) -> str:
    """耳朵交回的分类模型读数写给她的那一段（工作室·听、逛·听共用）；没装模型、没读数为空。"""
    if got.get("tags"):
        return ("\n\n分类模型（本地跑的，按 AudioSet 的 527 类）每 10 秒认出的声音，数字是把握（0 到 1）。"
                "持续的声源（嗡声、水、风、机器）它认得比 Gemini 准；回响里的脚步、敲击它也认不出，常认成火、雨这类：\n"
                + lines(got["tags"], seconds))
    if got.get("tags_error"):
        return f"\n\n分类模型这次没认成：{got['tags_error']}。"
    return ""


LISTEN = Tool(
    "listen",
    "我能听工作室里的一段音频：自己写的曲子、自己的声音、放进来的他的语音。"
    "听到的会写下来：听起来像什么，再按时间说每段发生了什么。"
    "写了想要什么样的，会先不看这句听一遍，再对照着说哪几秒不像。"
    "另附每 10 秒认出的是什么声音，环境声的声源看它的。"
    f"只听开头 {config.LISTEN_MAX_SECONDS // 60} 分钟。",
    {"type": "object", "properties": {
        "path": {"type": "string", "description": "工作室里音频文件的路径，比如 作曲的/20261107-213500.mp3"},
        "original": {"type": "boolean", "description": "填 true 听我自己在这个路径最后写成的原曲，即使没放进工作室也能听"},
        "want": {"type": "string", "description": f"想要它听起来是什么样的，最多 {config.LISTEN_WANT_CHARS} 字；不写就只听"},
    }, "required": ["path"]}, "听", AWAKE, _listen, work=True)
