"""桌宠协议的输入校验和媒体解码。只处理收到的数据，不持有连接或写入档案。"""

import base64
import binascii
import io
import logging
import wave
from collections import Counter

from PIL import Image

from . import config, images

log = logging.getLogger(__name__)

PROTOCOL_VERSION = 2  # 第 2 版（11-19）：通话、一份、说了、他给什么；第 1 版的客户端连上来照实拒


def check_hello(msg: dict) -> str | None:
    """hello 合不合规矩；不合返回原因（回给客户端的 rejected），合规返回 None。"""
    if msg.get("version") != PROTOCOL_VERSION:
        return f"version 要是 {PROTOCOL_VERSION}"
    name = msg.get("device")
    if not isinstance(name, str) or not name.strip() or name != name.strip() or not name.isprintable():
        return "device 要是一个设备名（不能空、前后不能有空格、不能有控制字符）"
    if len(name) > config.PET_DEVICE_NAME_MAX:
        return f"device 最多 {config.PET_DEVICE_NAME_MAX} 个字"
    camera = msg.get("camera", False)
    if not isinstance(camera, bool):
        return "camera 要是 true 或 false"
    if not isinstance(msg.get("speech", False), bool):
        return "speech 要是 true 或 false"
    actions = msg.get("actions")
    if actions is None and (camera or msg.get("speech") is True):
        return None  # 没有形象的设备（手机）：不带动作清单
    if not isinstance(actions, dict):
        return "actions 要是一个对象"
    unknown = [k for k in actions if k not in config.PET_ACTION_KINDS]
    if unknown:
        return f"actions 里不认识的类：{'、'.join(map(str, unknown))}"
    for kind in config.PET_ACTION_KINDS:
        items = actions.get(kind, [])
        if not isinstance(items, list):
            return f"{kind} 要是一个列表"
        if kind != "pose" and len(items) > config.PET_ACTION_CHOICES_MAX:
            return f"{kind} 超过 {config.PET_ACTION_CHOICES_MAX} 个"
        names = []
        for item in items:
            n = item.get("name") if isinstance(item, dict) else None
            if not isinstance(n, str) or not n.strip() or not n.isprintable() or len(n) > config.PET_ACTION_NAME_MAX:
                return f"{kind} 里有动作名不对（1～{config.PET_ACTION_NAME_MAX} 个字，不能有控制字符）"
            if kind == "pose":
                about = item.get("about")
                if not isinstance(about, str) or not about.strip() or len(about) > config.PET_ACTION_ABOUT_MAX:
                    return f"pose「{n}」要带一句 about（最多 {config.PET_ACTION_ABOUT_MAX} 个字）"
            names.append(n)
        if len(set(names)) != len(names):
            return f"{kind} 里有重名的动作"
    both = {i["name"] for i in actions.get("reaction", [])} & {i["name"] for i in actions.get("pose", [])}
    if both:  # 这两类都用 pose 消息发，只带名字
        return f"reaction 和 pose 不能重名：{'、'.join(sorted(both))}"
    if config.PET_BASE_EXPRESSION not in [i["name"] for i in actions.get("expression", [])]:
        return f"expression 里要有「{config.PET_BASE_EXPRESSION}」"
    return None


def check_say(msg: dict) -> str | None:
    """say 合不合规矩；不合返回原因。"""
    sid, text = msg.get("id"), msg.get("text")
    if not isinstance(sid, str) or not sid or len(sid) > config.PET_SAY_ID_MAX or not sid.isprintable():
        return f"id 要是 1～{config.PET_SAY_ID_MAX} 个字符"
    if not isinstance(text, str) or not text.strip():
        return "text 不能空"
    if len(text) > config.PET_SAY_MAX_CHARS:
        return f"text 最多 {config.PET_SAY_MAX_CHARS} 个字"
    for key in ("heard", "more"):
        if not isinstance(msg.get(key, False), bool):
            return f"{key} 要是 true 或 false"
    if "image" in msg and not isinstance(msg["image"], dict):
        return "image 要是 {format, image}"
    if "ago" in msg:
        ago = integer(msg["ago"])
        if ago is None or not 0 <= ago <= config.PET_SAY_AGO_MAX:
            return f"ago 要是 0～{config.PET_SAY_AGO_MAX} 的整数秒"
    return None


# ---- 客户端送来的东西（一份、ask 带的图和声音）：客户端不可信，逐项校验 ----

def sound_pcm(msg: dict) -> bytes:
    """ask 的 write_sound 带的声音（交接文档 ask 一节）：base64 的裸 16 位单声道 PCM（不是 wav），采样率 PET_SOUND_RATE，
    最长 PET_SOUND_MAX_SECONDS 再宽 PET_SOUND_SLACK_SECONDS。不合规矩抛 ValueError（原因）。"""
    data = msg.get("pcm")
    limit = (config.PET_SOUND_MAX_SECONDS + config.PET_SOUND_SLACK_SECONDS) * config.PET_SOUND_RATE * 2
    if not isinstance(data, str) or not data:
        raise ValueError("pcm 要是 base64 的 16 位单声道 PCM")
    if len(data) > limit * 4 // 3 + 4:
        raise ValueError(f"一段最长 {config.PET_SOUND_MAX_SECONDS} 秒")
    try:
        pcm = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("pcm 要是 base64 的 16 位单声道 PCM") from None
    if not pcm or len(pcm) % 2:
        raise ValueError("pcm 要是 base64 的 16 位单声道 PCM")
    return pcm


def wav(pcm: bytes) -> bytes:
    """裸的 PCM 包成 wav（耳朵那边用 ffmpeg 认格式）。"""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(config.PET_SOUND_RATE)
        w.writeframes(pcm)
    return out.getvalue()


def shot(part, max_pixels: float, aspect: tuple[float, float]) -> tuple[bytes, str, tuple[int, int]] | str:
    """一份里的一张图（{"format", "image"}）：查格式、大小、像素（picture，像素放宽 PET_PEEK_PIXELS_SLACK），
    再查宽高比（宽 / 高在 aspect 之间）。合规返回（字节、格式、宽高），不合返回原因。"""
    got = picture(part, max_pixels * config.PET_PEEK_PIXELS_SLACK)
    if isinstance(got, str):
        return got
    width, height = got[2]
    if not aspect[0] <= width / height <= aspect[1]:
        return f"宽高比不对（{width}×{height}）"
    return got


def lines(raw, keys: tuple[str, ...], about: str, dropped: Counter[str], tagged: bool = False) -> list[dict]:
    """一份里攒着的字（notes）、这段时间的声音写成的字（sound）：[{"ago": 几秒前, 键: 字}]，按时间排（ago 大的在前）。
    ago 不信客户端的钟，只是"送来之前多久"；字先清洗、截到 PET_SOUND_TEXT_MAX_CHARS。不合规矩的那条丢掉。
    tagged：声音那几条可以带 from（room 麦克风录的、computer 电脑里放出来的，11-26），认得的照留，别的当没带。"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        dropped[f"{about} 不是列表，没收"] += 1
        return []
    out = []
    for item in raw[:config.PET_SCENE_LINES_MAX]:
        ago = integer(item.get("ago")) if isinstance(item, dict) else None
        texts = {k: item.get(k, "") for k in keys} if isinstance(item, dict) else {}
        if ago is None or not 0 <= ago <= config.PET_SCENE_AGO_MAX or not all(isinstance(v, str) for v in texts.values()):
            dropped[f"丢了 {{n}} 条 {about}：要有 0～{config.PET_SCENE_AGO_MAX} 的 ago 和字"] += 1
            continue
        texts = {k: cut(v) for k, v in texts.items()}
        if any(texts.values()):
            source = item.get("from") if tagged else None
            out.append({"ago": ago} | texts | ({"from": source} if source in config.PET_SOUND_FROM else {}))
    if len(raw) > config.PET_SCENE_LINES_MAX:
        dropped[f"{about} 超过 {config.PET_SCENE_LINES_MAX} 条，后面的没收"] += 1
    return sorted(out, key=lambda x: -x["ago"])


MISSED = ("dropped", "unwritten", "refused")  # 一份里报的几个数：丢了几段、没写成几段、那边没给看几次


def missed(raw, dropped: Counter[str]) -> dict:
    """一份里报的"这段时间漏了的"：{dropped 丢了几段, unwritten 没写成几段, refused 没给看几次}，
    只留认得的、0 以上的整数（0 不留）。不合规矩的那一个丢掉。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        dropped["missed 不是 {dropped, unwritten, refused}，没收"] += 1
        return {}
    out = {}
    for k, v in raw.items():
        n = integer(v) if k in MISSED else None
        if n is None or not 0 <= n <= config.PET_MISSED_MAX:
            dropped[f"missed 里的 {str(k)[:20]} 不收（要是 0～{config.PET_MISSED_MAX} 的整数）"] += 1
        elif n:
            out[k] = n
    return out


UNFINISHED = "……（没写完）"


def cut(text: str) -> str:
    """一份里的一段字：清洗、截到 PET_SOUND_TEXT_MAX_CHARS，截断了的末尾标"没写完"，连标一起不超过上限。"""
    got = clean(text, config.PET_SOUND_TEXT_MAX_CHARS + 1, keep="\n")
    if len(got) <= config.PET_SOUND_TEXT_MAX_CHARS:
        return got
    return got[:config.PET_SOUND_TEXT_MAX_CHARS - len(UNFINISHED)] + UNFINISHED


def _decoded(part) -> bytes:
    """{"format", "image"} 里的图解成字节；解不开、不是对象就是空的（之后按认不出是图算）。"""
    if not isinstance(part, dict):
        return b""
    try:
        return base64.b64decode(str(part.get("image") or ""), validate=True)
    except (binascii.Error, ValueError):
        return b""


def picture(part, max_pixels: float) -> tuple[bytes, str, tuple[int, int]] | str:
    """一张图：按开头的字节认格式（不信客户端说的），只收 PET_PEEK_FORMATS、不超过 IMAGE_MAX_BYTES；
    像素只读文件头查（不解码），超过 max_pixels 不收：几 MB 的 PNG 可以声明上亿像素（解压炸弹）。
    Pillow 按认出的那一种格式打开（formats 钉住解码器），别的格式的插件碰不到这些字节。
    合规返回（字节、格式、宽高），不合返回原因。"""
    data = _decoded(part)
    mime = images.sniff(data)
    if not data or mime is None:
        return "认不出是图"
    if mime not in config.PET_PEEK_FORMATS:
        return f"只收 {'、'.join(config.PET_PEEK_FORMATS)}（这张是 {mime}）"
    if len(data) > config.IMAGE_MAX_BYTES:
        return f"超过 {config.IMAGE_MAX_BYTES // (1024 * 1024)}MB"
    try:
        with Image.open(io.BytesIO(data), formats=[mime.removeprefix("image/").upper()]) as im:
            width, height = im.size
    except Image.DecompressionBombError:
        return "像素太多"
    except (OSError, ValueError):  # 头坏了、认不出（UnidentifiedImageError 也是 OSError）
        return "认不出是图"
    if width * height > max_pixels:
        return f"像素太多（{width}×{height}）"
    return data, mime, (width, height)


def integer(v) -> int | None:
    """JSON 里的整数；整数值的小数（Godot 会写成 30.0）也认。布尔、带小数的、NaN 是 None。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return int(v) if isinstance(v, float) and v.is_integer() else None


def refused(name: str, about: str, value) -> str:
    """客户端说的没给看的原因：只收 config.PET_REFUSED 里的，不认得的（新客户端加了取值、坏了的、带孤立代理字符的）
    记 PET_REFUSED_UNKNOWN（截不成），记日志（ascii，日志里也不放原样的怪字符）。"""
    if isinstance(value, str) and value in config.PET_REFUSED:
        return value
    log.warning("桌宠通道：「%s」的 %s 里 refused 不认得，记成 %s：%s", name, about, config.PET_REFUSED_UNKNOWN,
                ascii(value)[:80])
    return config.PET_REFUSED_UNKNOWN


def clean(text: str, limit: int, keep: str = "") -> str:
    """客户端给的字（一份里写成的字、听写）：先截到上限的 PET_PEEK_TEXT_SCAN_TIMES 倍（一千万字的标题不整串过一遍、
    占着 GIL），控制字符和孤立的代理字符（json.loads 放得过，写 sqlite 时抛 UnicodeEncodeError）换成空格，keep 里的留着；
    去掉头尾的空白，截到 limit 个字。"""
    head = text[:limit * config.PET_PEEK_TEXT_SCAN_TIMES]
    return "".join(c if c.isprintable() or c in keep else " " for c in head).strip()[:limit]
