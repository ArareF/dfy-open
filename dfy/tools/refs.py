"""她指一样东西的写法，一处认（设计 3.3，11-13）：发东西（send）、参考图（draw、compose）、替她听（listen）、
往网上发帖带的图（逛·发帖）都用这一种。

- 「收藏:猫打滚」：收藏夹里的一张，冒号后面写她收它时写的那句话（或其中一段）、或它的一个标签（11-27 起不写编号：
  编号是程序记的，她只用自己的话指，同撤回）。对上一张就是它；整句对上的有好几张取最新的；对上好几张又分不清的，
  把那几张写的话列给她，让她多写几个字。
- 「看过的图:亮黄色」（别名「看过:」）：私信或群里看过、且文件还在盘上的一张图（12-08）。单遍从新往旧按图里描述、
  消息正文或发图人名字找，免去「先收藏再放进工作室 / 当参考图」的绕路；他私信发来的照样受 only_his / taking_out 拦截。
- 「我:完全体」：她的人设图（config.SELF_SHEETS）。
- 「工作室:画的/猫.png」，或者直接写路径：工作室里的文件。
- 「表情包:晚安」：她的表情包，QQ 按动画表情样式发，Discord 当图发；也能当参考图。有两个来源，共用一份名单（stickers）：
  她自己那套（config.STICKER_PACK，存在身体这边），和收藏夹里她起了表情包名字的（Collected.sticker，12-05）。
  「贴纸:」是它的旧叫法，照表情包认（Discord 的贴纸 12-05 撤了）。

写法只解析一次（parse），解析成那一样东西（Ref）：工作室的路径写成规范的样子。
只给他的（only_his）、从收藏夹里找那一项（collected）、找看过的图（find_seen）、去工作室取字节，都对这同一个 Ref 做，
不再各自拿原来的写法去比：写法换个样子（收藏:012、./画的/猫.png）判和取指的还是同一样。
往群里发、往网上发、当参考图画出来的算不算他的，都问 only_his。
"""

import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

from .. import config, images, pointing
from .. import events as ev
from ..groups import event_time, who

COLLECTED, SELF, STUDIO, PACK, SEEN = "收藏", "我", "工作室", "表情包", "看过的图"
_ALIASES = {"贴纸": PACK, "看过": SEEN}
_PREFIX = re.compile(r"(收藏|我|工作室|贴纸|表情包|看过的图|看过)\s*[:：]\s*(.*)", re.S)

_NUMBER = re.compile(r"#\d+")  # 看过的图的编号（look / group_look 的 seq），只有手脚层会写

COLLECTED_HOW = "「收藏:」后面写我收它时写的话（一段就行）或它的标签"
SEEN_HOW = f"「{SEEN}:」后面写图里看到的词、那条消息里的话或发图人的名字"
PACK_HOW = f"「{PACK}:名字」"
HOW = f"收藏夹里的写{COLLECTED_HOW}，私信或群里看过的写{SEEN_HOW}，工作室里的写路径，自己的表情包写{PACK_HOW}"  # 工具共用的写法
HIS = "是他私信发给我的"


@dataclass(frozen=True)
class Ref:
    """她写的一样东西解析成的那一样。kind 是哪一类；which：收藏是她写的那段话（collected 拿它找），
    工作室是规范化后的路径（studio_path），人设图、贴纸、表情包是名字。raw 是她原样写的，只在照实说的时候用。"""
    kind: str
    which: str
    raw: str = ""


def parse(raw) -> Ref:
    """解析她的写法。认不出前缀的都当工作室里的路径。"""
    raw = str(raw or "").strip()
    m = _PREFIX.fullmatch(raw)
    if m:
        kind, rest = _ALIASES.get(m.group(1), m.group(1)), m.group(2).strip()
        return Ref(kind, studio_path(rest) if kind == STUDIO else rest, raw)
    return Ref(STUDIO, studio_path(raw), raw)


def studio_path(path: str) -> str:
    """工作室里的路径写成一种样子（./画的/猫.png、画的//猫.png 都是 画的/猫.png）：工作室那边按目录解开，
    写法不同指的还是同一个文件。"""
    path = str(path or "").strip()
    return posixpath.normpath(path) if path else ""


def stickers(state) -> list[str]:
    """她能用的表情包的名字：自己那套在前，再是收藏夹里起了名字的（按收的先后）。"""
    return list(config.STICKER_PACK) + [x.sticker for x in state.collection if x.sticker]


_SPOKEN = re.compile(r"\[([^\[\]\n]+)\]")


def spoken_stickers(state, text: str) -> tuple[str, list[str]]:
    """说话时话里写的 [名字]：对上表情包名单的从话里拿掉，名字按先后交回（同一个只算一次）；对不上的方括号照字留着。
    名字按原样对，不做模糊匹配。"""
    have, names = set(stickers(state)), []

    def take(m):
        if m.group(1) not in have:
            return m.group(0)
        names.append(m.group(1))
        return ""
    return _SPOKEN.sub(take, text), list(dict.fromkeys(names))


def sticker_item(state, name: str):
    """收藏夹里叫这个表情包名字的那一张；没有为 None（她自己那套的不在收藏夹里）。"""
    return next((x for x in state.collection if x.sticker and x.sticker == name), None)


def pack(state, ref: Ref):
    """她表情包里的一张（ref 是「表情包:名字」解析出来的）：自己那套的交回 PNG 的字节，收藏夹里的交回那一项（Collected，
    取字节照收藏的取）；没有这一张、读不到交回照实的那句话。"""
    if ref.which in config.STICKER_PACK:
        try:
            return (config.STICKER_PACK_DIR / f"{ref.which}.png").read_bytes()
        except OSError as e:
            return f"表情包「{ref.which}」读不到（{e}）。"
    item = sticker_item(state, ref.which)
    return item if item is not None else f"我的表情包里没有「{ref.which}」，有：{'、'.join(stickers(state))}。"


def collected(state, ref: Ref):
    """她说的是收藏夹里的哪一张：（那一张，找不到时照实的那句话）；不是收藏的写法为 (None, "")。
    她写的那段在哪张写的话或标签里，就是哪张（dfy/pointing.py 的 pick：整句对上的优先，分不清的不猜）。"""
    if ref.kind != COLLECTED:
        return None, ""
    if not pointing.plain(ref.which):
        return None, f"要写是收藏夹里的哪张：{COLLECTED_HOW}。"
    item, hits = pointing.pick(state.collection, ref.which,
                               lambda x: (x.description, *([x.sticker] if x.sticker else []), *x.tags))
    if item is not None:
        return item, ""
    if not hits:
        return None, f"收藏夹里没有写着「{ref.which}」的图。"
    return None, "收藏夹里" + pointing.many(ref.which, hits, line, "张")


def line(item) -> str:
    """收藏夹里的一张写成一行：我写的话，从哪来的，标签。翻收藏夹、对上好几张时列的都是它。"""
    tags = f"（标签：{'、'.join(item.tags)}）" if item.tags else ""
    sticker = f"（表情包：{item.sticker}）" if item.sticker else ""
    return f"{item.description}（来源：{item.source}）{tags}{sticker}"


def moving(item) -> bool:
    """收藏夹里的这一张是不是动图（存下来的 mp4）。"""
    return item.file.endswith(".mp4")


def called(item) -> str:
    """回话里提到收藏夹里的一张：「我写的话」，太长的截一段。"""
    return f"「{pointing.clip(item.description, config.COLLECTED_CALLED_CHARS)}」"


@dataclass(frozen=True)
class SeenPicture:
    """私信或群里看过、且原文件仍在盘上的一张图（find_seen 交回）。"""
    file: str
    pic: dict
    source: str
    about: str
    his_dm: bool
    moving: bool
    look: ev.Event
    message: ev.Event  # 带这张图的那条消息；头像没有哪条消息，就是 look 自己

    @property
    def avatar(self) -> bool:
        return bool(self.look.payload.get("avatar"))


def numbered(which) -> bool:
    """写的是不是看过的图的编号（#123）。"""
    return _NUMBER.fullmatch(str(which or "").strip()) is not None


def sent(got: SeenPicture) -> str:
    """这张图是什么时候发的（月-日 时:分）。"""
    return f"{event_time(got.message).astimezone(config.LIFE_TZ):%m-%d %H:%M}"


def seen_called(got: SeenPicture) -> str:
    """回话里提到一张看过的图：「看图描述」，太长的截一段。"""
    return f"「{pointing.clip(got.about, config.COLLECTED_CALLED_CHARS)}」"


def _seen_item(look: ev.Event, message: ev.Event | None, images_dir: Path) -> tuple[SeenPicture | None, bool]:
    """从一条 look / group_look 构造 SeenPicture：（结果，是否仅因原文件已不在盘上而被跳过）。"""
    if message is None:
        return None, False
    about = look.payload.get("seen") or look.payload.get("glance") or ""
    file = look.payload.get("file") or ""
    if not about or not file or file != Path(file).name:
        return None, False
    pic = next((p for p in message.payload.get("images", ()) if p.get("file") == file), None)
    if pic is None:
        return None, False
    if not (images.folder(pic, images_dir) / file).is_file():
        return None, True
    his_dm = message.kind not in (ev.GROUP_IN, ev.GROUP_LOOK)
    source = "他" if his_dm else f"群「{message.payload.get('channel_name', '')}」里{who(message.payload)}"
    if look.payload.get("avatar"):
        source += "的头像"
    return SeenPicture(file, pic, source, about, his_dm, pic.get("type") == "video/mp4", look, message), False


_HIS_NAMES_SCAN = 200  # 从最近多少条群消息里认他在群里用过的名字


def _his_names(log) -> tuple[str, ...]:
    """他私信里的发图人叫法：固定认「他」，顺带认他在近期群消息里用过的名字（him=True），
    避免她按群昵称指他私信发的图时对不上新消息、反而被旧截图里的昵称截胡。"""
    names: list[str] = ["他"]
    for i, e in enumerate(log.latest(ev.GROUP_IN)):
        if i >= _HIS_NAMES_SCAN:
            break
        p = e.payload
        if p.get("him") and p.get("author"):
            name = p["author"]
            if name not in names:
                names.append(name)
    return tuple(names)


def _message_matches(message: ev.Event, s: str, his_names: tuple[str, ...] = ("他",)) -> bool:
    """一条带图消息的正文或发图人名字是否对上 s。"""
    p = message.payload
    if s in pointing.plain(p.get("text", "")):
        return True
    if message.kind == ev.MESSAGE_IN:
        senders = his_names
    else:
        author = p.get("author", "")
        senders = (author, "他") if p.get("him") else (author,)
    return any(pointing.plain(name) == s for name in senders if name)


def _message_seen_items(log, kind: str, message: ev.Event, images_dir: Path) -> tuple[list[SeenPicture], bool]:
    """收集同一条消息下所有看过且仍在盘上的图（保持原先后顺序，同一文件多次看去重取最新一条）。"""
    by_file: dict[str, ev.Event] = {}
    for e in log.of_kinds(kind, since=message.seq):
        if e.payload.get("msg") == message.seq and (e.payload.get("seen") or e.payload.get("glance")):
            file = e.payload.get("file") or ""
            if file:
                by_file[file] = e
    alive, expired = [], False
    for look in by_file.values():
        item, gone = _seen_item(look, message, images_dir)
        if item is not None:
            alive.append(item)
        elif gone:
            expired = True
    return alive, expired


_EXPIRED = "找到的那张图文件已经不在了（看过的图只留一周）。"


def seen_event(log, images_dir: Path, look: ev.Event) -> tuple[SeenPicture | None, bool]:
    msg = look.payload.get("msg")
    message = look if look.payload.get("avatar") else log.get(msg) if msg is not None else None
    return _seen_item(look, message, images_dir)


def find_seen(log, images_dir: Path, which, *, group=None, n=None, allow_n: bool = True) -> tuple[SeenPicture | None, str]:
    """单遍从新往旧查找私信或群里看过且原文件仍在盘上的图。
    对描述、消息正文、发图人名字任意一项对上即命中（不跨一遍全历史找完描述再回退找人名，避免旧记录截胡）；
    盘上已删的文件跳过并记下 expired，若全部命中的图文件都已清理，返回清晰的过期提示而不暴露路径。"""
    said = str(which or "").strip()
    kinds = (ev.GROUP_LOOK,) if group is not None else (ev.LOOK, ev.GROUP_LOOK)
    if match := re.fullmatch(r"#(\d+)", said):
        digits = match[1]
        seq = int(digits) if len(digits) <= 19 else 0
        e = log.get(seq) if 0 < seq < 2**63 else None
        missing = f"没找到编号为 {said} 的看过的图。"
        if e is None or e.kind not in kinds or (group is not None and e.payload.get("channel") != group.channel):
            return None, missing
        item, gone = seen_event(log, images_dir, e)
        if item is None:
            return None, _EXPIRED if gone else missing
        if n is not None and (type(n) is not int or n != 1):
            return None, f"按说明只对上一张，没有第 {n} 张。"
        return item, ""
    s = pointing.plain(said)
    if not s:
        return None, f"要写是哪张看过的图：{SEEN_HOW}。"
    if group is not None and s == pointing.plain(group.name):
        return None, f"不能只写群名「{group.name}」，要写图里看到的词、那条消息里的话或发图人的名字。"
    his_names = ("他",) if group is not None else _his_names(log)
    msgs: dict[int, ev.Event | None] = {}
    checked_msgs: set[int] = set()
    expired = False
    for x in log.latest(*kinds):
        if group is not None and x.payload.get("channel") != group.channel:
            continue
        about = x.payload.get("seen") or x.payload.get("glance") or ""
        if not about:
            continue
        avatar = bool(x.payload.get("avatar"))
        msg_seq = x.seq if avatar else x.payload.get("msg")
        if msg_seq is None:
            continue
        if msg_seq not in msgs:
            msgs[msg_seq] = log.get(msg_seq)
        message = msgs[msg_seq]
        if message is None:
            continue
        if s in pointing.plain(about) or (avatar and _message_matches(message, s, his_names)):
            item, gone = _seen_item(x, message, images_dir)
            if item is not None:
                if n is not None and (isinstance(n, bool) or not isinstance(n, int) or n != 1):
                    return None, f"按说明只对上一张，没有第 {n} 张。"
                return item, ""
            if gone:
                expired = True
            continue
        if msg_seq in checked_msgs:
            continue
        if not _message_matches(message, s, his_names):
            continue
        checked_msgs.add(msg_seq)
        alive, msg_expired = _message_seen_items(log, x.kind, message, images_dir)
        if not alive:
            if msg_expired:
                expired = True
            continue
        if n is None and len(alive) > 1:
            listed = "\n".join(f"第 {i} 张：{item.about}" for i, item in enumerate(alive, 1))
            if not allow_n:
                return None, f"那条里有 {len(alive)} 张，分不清是哪一张，照下面写具体一点。\n{listed}"
            return None, f"那条里有 {len(alive)} 张，要写收第几张（n）。\n{listed}"
        if n is not None and (isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= len(alive)):
            return None, f"那条里只有 {len(alive)} 张，没有第 {n} 张。"
        return alive[(n or 1) - 1], ""
    if expired:
        return None, _EXPIRED
    where = "他的私信" if group is None else f"群「{group.name}」"
    return None, f"在{where}里看过的消息中没找到「{said}」（写图里看到的词、那条里的一段话，或者发图人的名字）。"


def seen_bytes(got: SeenPicture, images_dir: Path, tool: str) -> tuple[bytes, str] | str:
    """读取看过的图的字节：（字节，格式）；失败返回照实的那句话（不含裸路径）。"""
    try:
        data = (images.folder(got.pic, images_dir) / got.file).read_bytes()
    except OSError:
        return f"{tool} 没做成：这张图的文件已经不在了（看过的图只留一周）。"
    if got.moving:
        return (data, "video/mp4") if images.is_mp4(data) else f"{tool} 没做成：原动图文件格式不对。"
    mime = images.sniff(data)
    if mime is None or (got.pic.get("type") and mime != got.pic.get("type")):
        return f"{tool} 没做成：图片格式和记录不一致。"
    return data, mime


def only_his(state, log, ref: Ref, images_dir: Path = config.IMAGES_DIR) -> str | None:
    """这样东西是不是只给他的：是就返回为什么（一句"是他私信发给我的"这样的话，接在它的写法后面），不是为 None。
    ref 是 parse 交回的那一样，取字节的那边用的也是它。
    认两种：收藏里来源是"他"的（含收藏夹里起了表情包名字的），以及私信里看过的图（看过的图:…）。
    工作室里的都已经在外面了（放进去时写过理由），照他的东西画的画、作的曲是她的作品，不算。
    群里别人发的、网上的不算（11-20 他定：群里别人发的梗图可以往网上发）；人设图、她自己那套表情包不是他的。
    他屏幕和摄像头的画面进不了收藏夹（tests/test_dm_collection.py 守着），她挑着留的放在工作室「他发的/画面/」下，照第三种认。"""
    if ref.kind == SEEN:
        got, _ = find_seen(log, images_dir, ref.which)
        return HIS if got is not None and got.his_dm else None
    item = (collected(state, ref)[0] if ref.kind == COLLECTED
            else sticker_item(state, ref.which) if ref.kind == PACK else None)  # 收藏夹里起了表情包名字的照收藏认
    return HIS if item is not None and item.source == "他" and not item.shared else None
