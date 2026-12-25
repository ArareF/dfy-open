"""手机：拿起手机，一次读完全部未读，标为已读；给他的一条私信加表情回应；撤回自己发的一句。

说话不是工具（正文冲着他的就说出口，dfy/speech.py）；发收藏的图 show_picture 在 dfy/tools/collection.py。
"""

import time

from .. import config, images, pointing
from .. import events as ev
from ..inbox import message_preview
from ..llm import LLMError
from ..outbox import SendError
from ..groups import who
from ..phone import app_of, parse_app
from ..speech import MARKUP_CUT, cut_markup, split
from ..state import Message, app_tag, quoted
from . import NO_PARAMS, Tool, refs
from .archive import find_message

NOTHING = "没有新消息"
LOOKED = "look_at_phone"  # read 事件的 by：它自己拿起来看的
CHATTING = "chatting"  # 正在聊：身体直接读完，等于手机就在眼前
PREVIEWED = "preview"  # 锁屏预览已展示全文且她直接「聊天·说」回复了：只消这几条未读


def read_unread(hands, by: str, deliver=None) -> str:
    """读完全部未读：他发的图先看（记 look），最后记 read，返回 `HH:MM 他：……` 逐行；没有就是 NOTHING。
    deliver：身体替它读的（正在聊），读到的先交给它排进队列，再记已读；
    看图要好几秒，以前先记已读、这中间断了，那几句就再也到不了它眼前（11-13）。"""
    hands.pull()
    unread = hands.state.unread
    if not unread:
        if deliver is not None:
            deliver(NOTHING)
        return NOTHING
    looked = _look(hands, unread)
    lines = []
    for m in unread:
        seen = "".join(f"\n{x}" for x in looked.get(m.seq, ()))
        context = "\n" + quoted(m.context) if m.context else ""
        who = {"reaction": "回应", "media": "预览"}.get(m.kind, "他") + app_tag(m.app)
        lines.append(f"{m.ts.astimezone(config.LIFE_TZ):%H:%M} {who}：{m.text}{context}{seen}")
    text = "\n".join(lines)
    if deliver is not None:
        deliver(text)
    hands.rec(ev.READ, {"seqs": [m.seq for m in unread], "by": by})
    return text


def _look(hands, unread: tuple[Message, ...]) -> dict[int, list[str]]:
    """看他发的图，照实：没下载下来、看不了、累了没细看、没看成都照实记。
    一批里的动图、视频从开始看图算起最多看 ANIMATION_BATCH_SECONDS，过了的照实说没细看（静图照旧看）。
    返回 {消息 seq: [格式化后的看图行]}。"""
    looked: dict[int, list[str]] = {}
    deadline = time.monotonic() + config.ANIMATION_BATCH_SECONDS
    for m in unread:
        for image in m.images:
            payload = {"msg": m.seq} | look_one(hands, image, deadline=deadline)
            hands.rec(ev.LOOK, payload)
            line = f"（图里是：{payload['seen']}）" if payload.get("seen") else f"（{payload['fact']}）"
            looked.setdefault(m.seq, []).append(line)
    return looked


def look_one(hands, image: dict, what: str = "他发的图", deadline: float | None = None) -> dict:
    """看一张图（私信、群里共用）：返回 {file, seen 或 fact}，由调用方记。没下载下来、看不了、累了没细看、没看成都照实。
    what 是报错里怎么说这张图。
    deadline：这一批的预算（time.monotonic() 的时刻），过了就不解动图、视频（Eyes.look 返回 None），照实说没细看。"""
    payload: dict = {"file": image.get("file")}
    if not image.get("file"):
        payload["fact"] = "这张图没下载下来，看不到"
    elif hands.eyes is None:
        payload["fact"] = "这张图看不到"
    else:
        try:
            seen = hands.eyes.look(image, deadline=deadline)
        except (LLMError, OSError) as e:
            # OSError：图片文件不在了（比如备份里没带上）、动图视频解不开
            hands.rec(ev.ERROR, {"where": "look", "error": str(e), "fact": f"想看{what}，没看成"})
            payload["fact"] = "想看这张图，没看成"
        else:
            if seen is None:
                payload["fact"] = images.LOOKED_TOO_LONG
            else:
                payload["seen"] = seen
    return payload


def react(hands, which: str, emoji: str, g=None) -> str:
    """给看过的一条消息加回应（他的私信，或 g 那个群里的）：which 是那条里的一段话
    （archive.find_message，11-27 起不写编号）。先真加回应、再照实记结果（plugin_io，回放靠它）。
    QQ 私信不行：SnowLuma 源码写死了私信不支持回应（和 11-03 在 NapCat 上实测失败一致）。"""
    tool = "react_in_group" if g is not None else "react_to_message"
    message, missing = find_message(hands, which, g)
    if message is None:
        return f"{tool} 没做：{missing}"
    p = message.payload
    platform_id, app = p["platform_id"], app_of(p["platform_id"])
    group = g.channel if g is not None else None
    if group is None and app != config.CHAT_APP:
        return f"{tool} 没做：{config.CHAT_APP_NAMES[app]} 私聊没法加回应。"
    if not emoji.strip():
        return f"{tool} 没做：表情不能为空。"
    call = {"op": "call", "plugin": app, "tool": "react", "args": {"seq": message.seq, "emoji": emoji}}
    try:
        if hands.reactor is None:
            raise SendError("回应功能没有连接")
        hands.reactor(platform_id, emoji, **({"channel": group} if group else {}))
    except SendError as e:
        hands.rec(ev.PLUGIN_IO, call | {"error": str(e)})
        return f"{tool} 没做成：{e}"
    hands.rec(ev.PLUGIN_IO, call | {"result": {"ok": True}})
    whose = f"群「{g.name}」里{who(p)}" if g is not None else "他"
    return f"给{whose}那条「{pointing.clip(p.get('text', ''))}」加了 {emoji} 回应。"


def _pick_up(hands) -> str:
    """「聊天·看手机」：读完未读；有新消息时末尾跟着表情包那一行。"""
    text = read_unread(hands, LOOKED)
    return text if text == NOTHING else text + sticker_line(hands.state)


LOOK_AT_PHONE = Tool(
    "look_at_phone",
    "我能看手机。未读的一次看完（他发的图我会看一眼），看过就标成已读；没有就是没有新消息。",
    NO_PARAMS, "看手机", run=lambda hands, args: _pick_up(hands))

EMOJI = {"type": "string", "description": "一个 Unicode 表情"}

STICKERS = ("【我的表情包】私信或群里说话时写 [名字]，对得上下面的名字，这几个字拿掉，对应的图跟在话后面发出去；对不上就照字发。"
            "想加新的，用「收藏·起表情包名」给收藏夹里的图起个名。\n{groups}")
STICKER_LINE = "\n{groups}。私信或群里写 [名字] 就发图。"
_STICKER_OWN = "我自己的 Q 版表情包："
_STICKER_COLLECTED = "收藏的表情包："


def _sticker_groups(names: list[str]) -> list[str]:
    """把表情包名单分成自带 Q 版一套与收藏夹里起名的两段，避免把自带 Q 版误当成系统默认表情。"""
    pack = set(config.STICKER_PACK)
    own = [n for n in names if n in pack]
    collected = [n for n in names if n not in pack]
    groups = []
    if own:
        groups.append(_STICKER_OWN + "、".join(own))
    if collected:
        groups.append(_STICKER_COLLECTED + "、".join(collected))
    return groups


def sticker_line(state) -> str:
    """跟在新消息末尾的一行：我有哪些表情包、怎么发。推给她的私信和群消息、她自己看手机和看群，都接在最后。
    放在这儿是拿真对话比出来的：写在系统提示末尾时，她开口几乎想不起来用。"""
    groups = _sticker_groups(refs.stickers(state))
    return STICKER_LINE.format(groups="；".join(groups)) if groups else ""

REACT = Tool(
    "react_to_message", "我能给他发来的、我看过的一条私信加表情回应（QQ 私信不行）：写那条里的一段话，写「他」就是他最近那条。",
    {"type": "object", "properties": {
        "which": {"type": "string", "description": "哪一条：那条里的一段话；写「他」就是他最近的一条"},
        "emoji": EMOJI,
    }, "required": ["which", "emoji"]}, "和他聊",
    run=lambda hands, args: react(hands, args["which"], args["emoji"]))

def sticker_extras(names: list[str]) -> str:
    """「聊天」「群」的说明后面附的那一段：我的表情包有哪些、怎么用（refs.stickers 的名单，开这一段时的）。"""
    groups = _sticker_groups(names)
    return STICKERS.format(groups="\n".join(groups)) if groups else ""


def _mark_previewed_read(hands, via: str) -> None:
    """单行纯文字私信若已在锁屏预览里给过全文、且她已在同一聊天软件里回话，顺手标为已读（by=preview），
    避免半小时后心跳重复报未读；含换行/图片/语音/引用的预览不全消息、或未推过预览的睡时消息一律保留未读。"""
    target_app = via or config.CHAT_APP
    seqs = []
    for m in hands.state.unread:
        if (m.kind != "message" or m.images or m.context or "\n" in m.text
                or (m.app or config.CHAT_APP) != target_app):
            continue
        needle = f"预览{app_tag(m.app)}：「{message_preview(m.text, 0)}」"
        if any(needle in e.payload.get("text", "") for e in hands.rec.log.of_kinds(ev.STIMULUS, since=m.seq)):
            seqs.append(m.seq)
    if seqs:
        hands.rec(ev.READ, {"seqs": seqs, "by": PREVIEWED})


def message_him(hands, args: dict) -> str:
    """「聊天·说」：用聊天软件给他发私信。她的正文只在客户端里说；客户端不在、或者想在聊天软件里回他时用这个。"""
    text, cut = cut_markup(args["text"])
    text, stickers = refs.spoken_stickers(hands.state, text)  # 话里的 [名字]：表情包跟在话后面发
    parts = split(text)
    if not parts and not stickers:
        return "message_him 没做：没有要说的话。" + (MARKUP_CUT if cut else "")
    asked_app = parse_app(args.get("app"))
    if asked_app is None:
        known = "、".join(config.CHAT_APP_NAMES.values())
        return f"message_him 没做：没有叫「{args.get('app')}」的聊天软件（可用：{known}）。"
    reply, quoted_note, app = "", "", asked_app
    if str(args.get("reply") or "").strip():  # 回他的某一条：走那条所在的软件
        message, missing = find_message(hands, args["reply"])
        if message is None:
            return f"message_him 没做：要回的那条，{missing}"
        reply = message.payload["platform_id"]
        quoted_note = f"回复的是他那条「{pointing.clip(message.payload.get('text', ''))}」。"
        reply_app = app_of(reply)
        if asked_app and asked_app != reply_app:
            return (f"message_him 没做：要回的那条在 {config.CHAT_APP_NAMES[reply_app]} 上，"
                    f"不能跨软件发到 {config.CHAT_APP_NAMES[asked_app]}（不填 reply 可直接换软件发）。")
        app = reply_app
    via = app or hands.state.chat_app
    said = ""
    if parts:
        hands.message_him(parts, reply=reply, app=app)
        said = f"正在用 {config.CHAT_APP_NAMES.get(via, via)} 打字发给他。{quoted_note}正文不用再写一遍。"
    from .collection import spoken_out  # 收藏那边经群那边引了这里，只能在用到时引
    extra = spoken_out(hands, stickers, None, "message_him", app)
    if parts or extra:
        _mark_previewed_read(hands, via)
    return said + extra + (MARKUP_CUT if cut else "")


MESSAGE_HIM = Tool(
    "message_him",
    "我能用聊天软件给他发私信（手机内置接着 Discord 和 QQ 两个通道），默认走他最近私信来的那个软件，也可填 app 指定发到 discord 或 qq，"
    "回某一条时走那条所在的；空一行分成几条，按打字的速度发。正文只在客户端里说，客户端不在、或者想在聊天软件里回他时用这个。",
    {"type": "object", "properties": {
        "text": {"type": "string", "description": "要发给他的话"},
        "reply": {"type": "string", "description": "要回他的哪一条：那条里的一段话；不填就是接着说"},
        "app": {"type": "string", "enum": ["discord", "qq"],
                "description": "指定发到哪个聊天软件（discord 或 qq）；不填默认走他最近发消息来的那个软件"},
    }, "required": ["text"]},
    "和他聊", run=message_him)

def unsend(hands, text: str, group=None) -> str:
    """撤回她自己发出去的一句（11-26）：按她写的那句话（整句或其中一段）往前找最近一条对得上的，私信里发给他的，
    或 group 那个群里说的；只认发出去了、聊天软件给过编号的，撤过的不再撤。先真撤、再照实记（plugin_io，回放靠它），
    撤成了记 unsent。能不能撤由那个软件定（QQ 超了时间不让撤），不成照实说。"""
    tool = "unsend_in_group" if group else "unsend"
    said = text.strip().strip("「」“”\"'").strip()
    key = pointing.plain(said)
    if not key:
        return f"{tool} 没做：没写要撤回哪句。"
    log = hands.rec.log
    gone = {e.payload.get("msg") for e in log.of_kinds(ev.UNSENT)}
    kind = ev.GROUP_OUT if group else ev.MESSAGE_OUT
    mine = next((e for e in log.latest(kind) if e.seq not in gone and e.payload.get("platform_ids")
                 and not e.payload.get("failed") and (not group or e.payload.get("channel") == group.channel)
                 and key in pointing.plain(e.payload.get("text", ""))), None)
    if mine is None:
        where = f"在群「{group.name}」说的" if group else "发给他的"
        return f"{tool} 没做：没找到我{where}「{said}」。"
    p, ids = mine.payload, mine.payload["platform_ids"]
    call = {"op": "call", "plugin": app_of(ids[0]), "tool": "unsend", "args": {"msg": mine.seq}}
    try:
        if hands.unsender is None:
            raise SendError("撤回功能没有连接")
        hands.unsender(ids, **({"channel": group.channel} if group else {}))
    except SendError as e:
        hands.rec(ev.PLUGIN_IO, call | {"error": str(e)})
        return f"{tool} 没做成：{e}"
    hands.rec(ev.PLUGIN_IO, call | {"result": {"ok": True}})
    hands.rec(ev.UNSENT, {"msg": mine.seq, "text": p["text"]}
              | ({"channel": group.channel, "channel_name": group.name} if group else {}))
    return f"在群「{group.name}」撤回了「{p['text']}」。" if group else f"撤回了发给他的「{p['text']}」。"


UNSEND = Tool(
    "unsend",
    "我能撤回自己用聊天软件发给他的一句：text 写那句话（整句或其中一段），撤回最近一条对得上的。",
    {"type": "object", "properties": {"text": {"type": "string", "description": "要撤回的那句话，整句或其中一段"}},
     "required": ["text"]},
    "和他聊", run=lambda hands, args: unsend(hands, args["text"]))


def poke(hands) -> str:
    """在 QQ 上戳他一下。先真戳、再照实记（plugin_io 给回放用，poked 留给自己看）。"""
    call = {"op": "call", "plugin": "qq", "tool": "poke", "args": {}}
    try:
        if hands.poker is None:
            raise SendError("戳一戳功能没有连接")
        hands.poker()
    except SendError as e:
        hands.rec(ev.PLUGIN_IO, call | {"error": str(e)})
        return f"戳一戳没做成：{e}"
    hands.rec(ev.PLUGIN_IO, call | {"result": {"ok": True}})
    hands.rec(ev.POKED, {"target": "他"})
    return "在 QQ 上戳了他一下。"


POKE = Tool(
    "poke",
    "我能在 QQ 上戳他一下。",
    NO_PARAMS, "和他聊", run=lambda hands, args: poke(hands))

TOOLS = (LOOK_AT_PHONE, REACT, MESSAGE_HIM, UNSEND, POKE)
