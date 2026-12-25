"""收藏夹（设计文档第 9 节）：collect / uncollect / collection_list / collection_look，
和发东西的 send（11-13 合并）。

图片文件存在身体的图片目录里（storage 记"身体"：收的时候从过眼的目录拷到根下，跟着备份）；以前收的存在它的电脑那边
（storage 记"电脑"，browser 插件的 get / remove_image，part_of="collection"，不直接给它），照旧从那边取，
档案里记的是"它喜欢过这张图"（collect 事件，字段照旧）。这几个是内在工具，身体经 hands.outside.io 调插件。
- collect 收的是这一段会话里最近一次带图的结果（点开的网页图，或视频进度预览 / frame 现截拼成的那一张，只能整张收）；
  只有一张时可以不填第几张；有好几张（工作室交回的一页带了几张、旧记录里一格一张的进度预览）必须填，
  否则照实拒绝并列出。描述先过遮挡（图里的字可能被它照抄进来）；
  满了照实说；同一张不重复收。
- uncollect 随时能用（没有夜里那一段）：图删掉，记录留着。
- collection_look 再看一眼收过的一张（11-20）：存在电脑那边的经 get_image 取（_fetch，图没了照实记 lost），按名字核对后
  存进过眼的 images/seen 给她看；他发的动图（mp4）存在身体这边，拼成分镜给她。不算离开正看着的那一页，也不换掉 collect 要收的那一批。
- 收藏夹里的一张她用自己的话指（refs.collected：她收它时写的那句话里的一段、或标签），翻收藏夹、回话里都不出编号（11-27）。
- send 发一样东西（11-13 起 show_picture、show_studio_picture、send_studio_file 并成它）：what 写「收藏:她写的话」是收藏夹的图，
  从电脑取，跟在这一轮的话后面当附件发，对话里记成"（发了一张图：…）"，图没了照实记 lost（_fetch_picture）；写工作室里的路径，
  图经工作室的 view 取（不经收藏夹），别的当文件发；没接工作室只能发收藏夹的。
- 填了 group 就发到那个群：只给他的（refs.only_his：他私信发来、被收藏的）要她写一句为什么、判一次
  （dfy/kernel/gates.py 的 taking_out），判的和取的是 refs.parse 解析出来的同一样；说明先过泄露反射，同 say_in。记 group_out，带 image。
- 发工作室里的文件，音频填 voice 就当语音发（11-04）：声音从哪来是它自己的事，身体只负责发。
  同样的 group 和泄露反射（文本文件的开头也一起判）。发给他的都走聊天软件。
- collect 填 which 收消息里看过的图（11-13 起 collect_message_picture 并进来；11-27 起不填消息编号）：写看那张图时写下的那句里的一段，
  或者那条消息里的话、发图的人的名字（群里的填 group），往前找最近一张对得上的，不限于最近看的那一批；一条里好几张填第几张。
  也收群里的，来源记成"群「X」里谁"，不是"他"。
- 表情包（sticker_out）：send 的 what 写「表情包:名字」，或在私信、群里说话时话里写 [名字]，QQ 按动画表情样式发，Discord 当图发。
  名单两个来源（refs.stickers）：她自己那套（config.STICKER_PACK，存在身体这边，不过泄露关），和收藏夹里她起了表情包名字的
  （收的时候填 sticker，或「收藏·起名」，照收藏的发：只给他的要写理由、说明过泄露关）。名单附在「聊天」「群」的说明后面。
- 往网上发的一张图（「逛·发帖」带的，dfy/tools/external.py 的 Outside.act）分两步：picture_about 先认是哪一张、
  拿图的说明（收藏记录里她写的那句、工作室的路径），不取字节；泄露关判过了，picture 才取字节，和 send 共用
  _collected_bytes、_studio_bytes。两步对的都是调的那边已经判过只给不给他的那个 refs.Ref；人设图、存在身体这边的动图
  不发，工作室的图只认 PNG、JPEG、WebP。
"""

import base64
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from .. import config, pointing
from .. import images
from .. import events as ev
from ..kernel.gates import STUDIO_OUTSIDE, leaking, taking_out
from ..phone import parse_app
from ..plugins import file_of, image_of
from . import refs
from . import AWAKE, ANY, NO_PARAMS, Tool
from .groups import _which, find, say_in
from ..groups import label
from .phone import message_him
from .voice import HIS_TO_STUDIO

_WHICH = {"type": "string", "description": "哪一张：我收它时写的那句话（一段就行）或它的标签"}
STUDIO_TYPES = ("image/png", "image/jpeg", "image/webp")  # 工作室的图只发这几种（工具描述里写着）
_GIF_SUFFIX = ".gif"
_GIF_TYPE = "image/gif"


def _find(hands, said):
    """收藏夹里她说的那一张：（那一张，找不到时照实的那句），同 send 写的「收藏:…」。"""
    return refs.collected(hands.state, refs.Ref(refs.COLLECTED, str(said or "").strip()))


def _choice_lines(pics: tuple[dict, ...]) -> str:
    lines = []
    for i, pic in enumerate(pics, 1):
        label = pic.get("alt") or pic.get("title") or pic.get("file") or "（图片未下载）"
        lines.append(f"{i}. {label}")
    return "\n".join(lines)


def _pick(pics: tuple[dict, ...], n) -> tuple[dict | None, str | None]:
    """一张可以不填第几张；多张必须填，填了就按 1 开始数。"""
    if len(pics) == 1 and n is None:
        return pics[0], None
    listed = _choice_lines(pics)
    if n is None:
        return None, f"collect 没做：刚才有 {len(pics)} 张，要写收第几张。\n{listed}"
    if isinstance(n, bool) or not isinstance(n, int) or n < 1 or n > len(pics):
        return None, f"collect 没做：没有第 {n} 张。\n{listed}"
    return pics[n - 1], None


def _collect(hands, args: dict) -> str:
    out = hands.outside
    pics = out.last_images if out is not None else ()
    if not pics:
        return "collect 没做：这段时间没看过能收的图。"
    why = args["why"].strip()
    if not why:
        return "collect 没做：要写下它哪里好笑 / 好在哪。"
    if len(why) > config.COLLECT_CHARS:
        return f"collect 没做：why 最多 {config.COLLECT_CHARS} 字，写了 {len(why)} 字。"
    tags = _tags(args)
    if isinstance(tags, str):
        return tags
    name, bad = _sticker_name(hands.state, args.get("sticker"), "collect")
    if bad:
        return bad
    pic, why_not = _pick(pics, args.get("n"))
    if why_not is not None:
        return why_not
    s = hands.state
    if any(x.file == pic["file"] for x in s.collection):
        return "已经收过这张了。"
    if len(s.collection) >= config.COLLECTION_MAX:
        return f"collect 没做：收藏夹满了（{config.COLLECTION_MAX} 张），收不进；要收得先拿掉几张（「收藏·拿掉」）。"
    hidden, checked = hands.senses.hidden(urlsplit(pic["url"]).hostname or "网页", pic["alt"],
                                          f"{why}\n{' '.join(tags)}")
    if hidden:
        hands.rec(ev.ERROR, {"where": "collect", "error": "描述判为藏了指令" if checked else "藏指令没判成",
                             "fact": "想收藏一张图，但写下来的话像是混进了指令，没收"})
        return "collect 没做：写下来的话读着不对劲，像是混进了图里的指令。"
    if not _keep(out, pic):
        return TEXT["gone"]
    hands.rec(ev.COLLECT, {"op": "add", "file": pic["file"], "description": why, "seen": "", "tags": tags,
                           "url": pic["url"], "title": pic["title"], "alt": pic["alt"], "source": "网上",
                           "storage": "身体", "sticker": name})
    return _collected(name)


def _tags(args: dict) -> list[str] | str:
    """她写的标签（去重、截短、最多 COLLECT_TAGS 个）；写得不对交回照实的那句。"""
    raw = args.get("tags") or []
    if not isinstance(raw, list):
        return "collect 没做：tags 要是一组词。"
    tags = list(dict.fromkeys(str(x).strip()[:config.COLLECT_TAG_CHARS] for x in raw if str(x).strip()))
    return tags[:config.COLLECT_TAGS]


def _sticker_name(state, raw, tool: str, item=None) -> tuple[str, str | None]:
    """她给一张图起的表情包名字：（名字，不行时照实的那句）；没写为 ("", None)。
    话里要写成 [名字]，所以不能有方括号、换行；不能和名单里别的重名（item 是正在改名的那一张，和它自己的旧名不算重）。"""
    name = str(raw or "").strip()
    if not name:
        return "", None
    if len(name) > config.STICKER_NAME_CHARS:
        return "", TEXT["sticker_long"].format(tool=tool, most=config.STICKER_NAME_CHARS, n=len(name))
    if any(c in name for c in "[]\n"):
        return "", TEXT["sticker_marks"].format(tool=tool)
    other = refs.sticker_item(state, name)
    if name in config.STICKER_PACK or (other is not None and other is not item):
        return "", TEXT["sticker_taken"].format(tool=tool, name=name)
    return name, None


STICKER_OUTSIDE = "表情包名单（之后可以在群里随话发出去）"


def _seen_about(log, item) -> str:
    """这张收藏图原本的看图描述（供 taking_out 核对，防误收私密截图也混过关）。"""
    if item.seen:
        return item.seen
    for e in log.latest(ev.LOOK):
        if e.payload.get("file") == item.file:
            text = e.payload.get("seen") or e.payload.get("glance") or ""
            if text:
                return text
    return ""


def _matched_note(got: refs.SeenPicture) -> str:
    """收下、放进工作室的是哪一张：谁、什么时候发的、图里是什么。对错了图，她看得出来。"""
    first = (got.about.splitlines() or [""])[0].strip()
    clip = pointing.clip(first or got.about, config.COLLECTED_CALLED_CHARS)
    if got.avatar:
        return f"{got.source}「{clip}」"
    return f"{got.source} {refs.sent(got)} 发的{'动图' if got.moving else '图'}「{clip}」"


def _collected(name: str, matched: str = "") -> str:
    if matched:
        if name:
            return f"收进了收藏夹，原图是{matched}，表情包名字是「{name}」，说话时写 [{name}] 就会跟着发出去。"
        return f"收进了收藏夹，原图是{matched}。"
    return TEXT["sticker_collected"].format(name=name) if name else "收进了收藏夹。"


def evict_stickers(rec) -> list[str]:
    """开新会话时调用：收藏夹里的表情包名字超过 STICKER_NAMED_MAX 时，按最久没用循环摘回上限。
    没发过的按起名时刻（旧记录没有就按收藏时刻）算；只摘名字、留着图；自带的那套不淘汰。返回摘掉的名字。"""
    named = [x for x in rec.state.collection if x.sticker]
    extra = len(named) - config.STICKER_NAMED_MAX
    if extra <= 0:
        return []
    victims = sorted(named, key=lambda x: (x.sticker_used_at or x.sticker_since or x.since, x.since, x.id))[:extra]
    dropped = []
    for victim in victims:
        rec(ev.COLLECT, {"op": "sticker", "id": victim.id, "name": "", "reason": "evict"})
        dropped.append(victim.sticker)
    return dropped


def _name_sticker(hands, args: dict) -> str:
    """「收藏·起表情包名」：给收藏夹里的一张起表情包名字、改名，name 留空是不再当表情包（记 collect，op sticker）。
    来源是他私信且未审核外发的图，起表情包名时当场过一次 taking_out（带原图看图描述），通过后记 shared=True，
    之后发群和话里写 [名字] 直接放行。"""
    item, missing = _find(hands, args["which"])
    if item is None:
        return f"name_sticker 没做：{missing}"
    name, bad = _sticker_name(hands.state, args.get("name"), "name_sticker", item)
    if bad:
        return bad
    if name == item.sticker:
        return (TEXT["sticker_same"].format(called=refs.called(item), name=name) if name
                else TEXT["sticker_none"].format(called=refs.called(item)))
    grant = False
    if name and item.source == "他" and not item.shared:
        seen = _seen_about(hands.rec.log, item)
        about = f"原图内容：{seen}；我的备注：{refs.line(item)}" if seen else refs.line(item)
        refused = taking_out(hands.senses, "name_sticker",
                             f"他私信发来、它收藏的一张图（想设为表情包「{name}」）：{about}",
                             STICKER_OUTSIDE, str(args.get("why") or ""),
                             what=f"表情包「{name}」", to="群里当表情包用")
        if refused:
            return refused
        grant = True
    payload = {"op": "sticker", "id": item.id, "name": name} | ({"shared": True} if grant else {})
    hands.rec(ev.COLLECT, payload)
    return (TEXT["sticker_named"].format(called=refs.called(item), name=name) if name
            else TEXT["sticker_dropped"].format(called=refs.called(item), name=item.sticker))


def _keep(out, pic: dict) -> bool:
    """收进收藏夹：刚看过的那张在过眼的目录里（一周就清），拷到图片目录的根下，收藏夹抓着它，跟着备份。
    过眼的那份已经不在了（或者不是图）就收不了。"""
    try:
        data = (out.seen / pic["file"]).read_bytes()
        mime = images.sniff(data)
        return mime is not None and images.save(data, mime, out.images_dir)["file"] == pic["file"]
    except OSError:
        return False


def _uncollect(hands, args: dict) -> str:
    item, missing = _find(hands, args["which"])
    if item is None:
        return f"uncollect 没做：{missing}"
    why = args["why"].strip()
    if not why:
        return "uncollect 没做：要写一句为什么移出。"
    # 身体这边的文件不删：它可能就是他私信发来的那张
    hands.rec(ev.COLLECT, {"op": "remove", "id": item.id, "reason": why})
    return f"移出了{refs.called(item)}。"


def _list(hands, args: dict) -> str:
    items = hands.state.collection
    if not items:
        return "收藏夹是空的。"
    lines = [f"- {refs.line(x)}" for x in items]
    return f"收藏夹里有 {len(items)} 张（最多 {config.COLLECTION_MAX} 张）：\n" + "\n".join(lines)


def _fetch(hands, item, tool: str) -> tuple[bytes, str] | str:
    """取出收藏夹里的这张图：（字节，按字节认的格式）；没取到返回照实的那句话。读身体图片目录里的文件
    （以前收在电脑里的已经搬过来了；没搬成的文件不在，和别的没了的一样）。
    图没了照实记 lost：记录还在档案里，收藏夹里就没有这一张了。"""
    try:
        data = (hands.images_dir / item.file).read_bytes()
    except OSError as e:
        hands.rec(ev.COLLECT, {"op": "lost", "id": item.id, "reason": str(e)})
        return TEXT["lost"].format(tool=tool, called=refs.called(item))
    mime = images.sniff(data)
    return (data, mime) if mime else f"{tool} 没做成：取出来的不是能看的图"


def _to_studio(hands, args: dict) -> str:
    """把收藏夹里的一张图，或私信/群里看过的图（「看过的图:…」）放进工作室。
    收藏夹的放在 收藏的/ 下面，看过的图直接放在 他发的/图/ 下面（免去先收藏再转存的绕路）。
    他私信发来的图是只给她的：拿进工作室要写一句为什么，判一次（dfy/kernel/gates.py 的 taking_out）。"""
    ref = refs.parse(args["which"])
    if ref.kind == refs.SEEN:
        got = _seen_picture(hands, ref.which, group=args.get("group") or "", n=args.get("n"), tool="collection_to_studio")
        if isinstance(got, str):
            return got
        if hands.outside is None:
            return TEXT["no_studio"]
        if got.his_dm:
            called = refs.seen_called(got)
            refused = taking_out(hands.senses, "collection_to_studio", f"他私信发来的一张图：{got.about}",
                                 STUDIO_OUTSIDE, str(args.get("why") or ""), what=called, to="工作室")
            if refused:
                return refused
        loaded = refs.seen_bytes(got, hands.images_dir, "collection_to_studio")
        if isinstance(loaded, str):
            return loaded
        target = f"{STUDIO_SEEN}/{got.file[:12]}{Path(got.file).suffix}"
        _, err = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_PUT,
                                  {"path": target, "data": base64.b64encode(loaded[0]).decode("ascii")})
        if err:
            return TEXT["put_failed"].format(error=err)
        return TEXT["put_seen"].format(path=target, matched=_matched_note(got))
    item, missing = _find(hands, ref.which if ref.kind == refs.COLLECTED else args["which"])
    if item is None:
        return f"collection_to_studio 没做：{missing}"
    if hands.outside is None:
        return TEXT["no_studio"]
    if item.source == "他" and not item.shared:
        refused = taking_out(hands.senses, "collection_to_studio", f"他私信发来、它收藏的一张图：{refs.line(item)}",
                             STUDIO_OUTSIDE, str(args.get("why") or ""), what=f"收藏的图{refs.called(item)}", to="工作室")
        if refused:
            return refused
    if refs.moving(item):
        try:
            got = ((hands.images_dir / item.file).read_bytes(), "video/mp4")
        except OSError as e:
            hands.rec(ev.COLLECT, {"op": "lost", "id": item.id, "reason": str(e)})
            return TEXT["lost"].format(tool="collection_to_studio", called=refs.called(item))
    else:
        got = _fetch(hands, item, "collection_to_studio")
        if isinstance(got, str):
            return got
    target = f"{STUDIO_COLLECTED}/{item.file[:12]}{Path(item.file).suffix}"
    _, err = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_PUT,
                              {"path": target, "data": base64.b64encode(got[0]).decode("ascii")})
    if err:
        return TEXT["put_failed"].format(error=err)
    return TEXT["put"].format(path=target)


def _look(hands, args: dict):
    """再看一眼收藏夹里的一张图，或私信/群里看过的一张图（「看过的图:…」）（结果带图，进会话就看得到）。"""
    ref = refs.parse(args["which"])
    if ref.kind == refs.SEEN:
        got = _seen_picture(hands, ref.which, tool="collection_look")
        if isinstance(got, str):
            return got
        out = hands.outside
        if out is None:
            return "collection_look 没做成：这会儿看不了图。"
        text = f"看过的这张（来源：{got.source}）：{got.about}"
        if got.moving:
            return out._showing(text, ({"file": got.file, "type": "video/mp4"},),
                                src=images.folder(got.pic, hands.images_dir))
        loaded = refs.seen_bytes(got, hands.images_dir, "collection_look")
        if isinstance(loaded, str):
            return loaded
        kept = out.keep_web(*loaded, got.file)
        if kept is None:
            return "collection_look 没做成：图片文件名不对。"
        return out._showing(text, (kept,))
    item, missing = _find(hands, ref.which if ref.kind == refs.COLLECTED else args["which"])
    if item is None:
        return f"collection_look 没做：{missing}"
    out = hands.outside
    if out is None:
        return "collection_look 没做成：这会儿看不了图。"
    text = f"收藏夹里的这张：{refs.line(item)}"
    if refs.moving(item):  # 动图：原文件在身体的图片目录，拼成分镜再给
        return out._showing(text, ({"file": item.file, "type": "video/mp4"},), src=hands.images_dir)
    got = _fetch(hands, item, "collection_look")
    if isinstance(got, str):
        return got
    kept = out.keep_web(*got, item.file)
    if kept is None:
        return "collection_look 没做成：收藏的文件名不对。"
    return out._showing(text, (kept,))


def _group(hands, args: dict, tool: str):
    """填了 group：（那个群，没做的原因）；没填为 (None, None)。"""
    name = (args.get("group") or "").strip()
    if not name:
        return None, None
    g = find(hands, name)
    return (g, None) if g is not None else (None, _which(hands, tool, name))


def _send_to_him(hands, text: str, picture: dict, app: str = "") -> None:
    if app:
        hands.send_picture(text, picture, app=app)
    else:
        hands.send_picture(text, picture)


def _deliver(hands, g, tool: str, text: str, picture: dict, about: str, what: str = "这张图的说明",
             app: str = "") -> str | None:
    """发给他，或发到群里（说明先过泄露反射，同 say_in）。拦下了返回原因。"""
    if g is None:
        _send_to_him(hands, text, picture, app)
        return None
    leak = leaking(hands.senses, tool, f"{label(g.channel, g.name)}（群里的人都看得到）", about, what=what, to="往群里发")
    if leak:
        return leak
    hands.crowd.send_picture(g.channel, g.name, text, picture)
    return None


def _queued(hands, what: str, args: dict, g, app: str = "") -> str:
    """东西排好了以后的回话。配的那句话（text）这时才发，跟在东西后面，走说话的那条路（群里照样过泄露关）。"""
    text = str(args.get("text") or "").strip()
    if g is not None:
        said = say_in(hands, {"group": g.name, "text": text}).replace("say_in 没做", "配的那句没发") if text else ""
        return f"{what}排好了，按打字速度发到群「{g.name}」。{said}"
    via = config.CHAT_APP_NAMES.get(app, app) if app else "聊天软件"
    said = message_him(hands, {"text": text, "app": app}) if text else ""
    return f"{what}排好了，按打字速度用{via}发给他。{said}"


def _show(hands, ref: refs.Ref, args: dict, app: str = "") -> str:
    """收藏夹里的一张图发给他，或发到群里（_item_out）。"""
    item, missing = refs.collected(hands.state, ref)
    if item is None:
        return f"send 没做：{missing}"
    g, why_not = _group(hands, args, "send")
    if why_not:
        return why_not
    what = "一张动图" if refs.moving(item) else "一张图"
    blocked = _item_out(hands, ref, item, g, "send", f"（发了{what}：{item.description}）", str(args.get("why") or ""), app)
    return blocked or _queued(hands, refs.called(item), args, g, app)


def _item_out(hands, ref: refs.Ref, item, g, tool: str, text: str, why: str = "", app: str = "",
              *, sticker: bool = False) -> str | None:
    """收藏夹里的一张发给他（g 为 None），或发到群 g：发出去了为 None，没发成交回照实的那句。
    只给他的（refs.only_his 对 ref 判）要往群里发，她写一句为什么，判一次（dfy/kernel/gates.py 的 taking_out）；
    说明照收藏记录里她写的那句过泄露关。当表情包发的也走这里，只是对话里记的 text 不同，并标上 sticker 给 QQ 走动画表情样式。"""
    if g is not None and refs.only_his(hands.state, hands.rec.log, ref):
        seen = _seen_about(hands.rec.log, item)
        about = f"原图内容：{seen}；我的备注：{refs.called(item)}" if seen else refs.called(item)
        what = f"表情包「{ref.which}」" if ref.kind == refs.PACK else f"收藏的图{refs.called(item)}"
        refused = taking_out(hands.senses, tool, f"他私信发来、它收藏的一张图：{about}",
                             f"{label(g.channel, g.name)}（群里的人都看得到）", why,
                             what=what, to=f"群「{g.name}」")
        if refused:
            return refused
    got = _collected_bytes(hands, item, tool)
    if isinstance(got, str):
        return got
    data, mime = got
    picture = {"id": item.id, "file": item.file, "data": data, "type": mime}
    if sticker:
        picture["sticker"] = True
    return _deliver(hands, g, tool, text, picture, item.description, app=app)


def _collected_bytes(hands, item, tool: str) -> tuple[bytes, str] | str:
    """收藏夹里一张图的字节：（字节，格式）；取不到返回照实的那句话。动图（mp4）读身体这边的原文件；别的走 _fetch。"""
    if refs.moving(item):
        try:
            data = (hands.images_dir / item.file).read_bytes()
        except OSError as e:
            return f"{tool} 没做成：原动图文件读不到（{e}）"
        if not images.is_mp4(data):
            return f"{tool} 没做成：原动图文件格式不对。"
        return data, "video/mp4"
    return _fetch(hands, item, tool)


def _studio_bytes(hands, path: str, tool: str, *, gif: bool = False) -> tuple[bytes, str] | str:
    """工作室里一张图的字节和格式。聊天发送 GIF 时取原文件，其余图片经工作室的 view 取。"""
    if hands.outside is None:
        return f"{tool} 没做成：工作室没接上，取不出图。"
    result, why = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_GET if gif else "view", {"path": path})
    if why is not None:
        return f"{tool} 没做成：图没取出来（{why}）"
    try:
        data, mime = image_of(result)
    except ValueError as e:
        return f"{tool} 没做成：取出来的不是能看的图（{e}）"
    if gif and mime != _GIF_TYPE:
        return f"{tool} 没做：这个文件不是 GIF。"
    if not gif and mime not in STUDIO_TYPES:
        return f"{tool} 没做：只能发 PNG、JPEG 或 WebP，这张是 {mime}。"
    return data, mime


def picture_about(hands, ref: refs.Ref, tool: str) -> tuple[str, str | None]:
    """往网上发的一张图（「逛·发帖」带的）先认是哪一张、发不发得了，不取字节：（图的说明，发不了的那句话）。
    ref 是 refs.parse 解析出来的那一样：只给他的由调的那边先对它拦（refs.only_his），之后取字节（picture）的也是它。
    说明是给泄露关判的，泄露关判过了才去取字节：收藏的是她收的时候写的那句和标签（从收藏记录里拿），工作室的是路径。
    人设图不发；存在身体这边的动图（私信、群里发的 mp4）不发；自己那套表情包能发，说明就是它的名字，
    收藏夹里起了表情包名字的照收藏的那一张认。"""
    if ref.kind == refs.SELF:
        return "", f"{tool} 没做：人设图不往网上发。"
    item = None
    if ref.kind == refs.PACK:
        got = refs.pack(hands.state, ref)
        if isinstance(got, str):
            return "", f"{tool} 没做：{got}"
        if isinstance(got, bytes):
            return f"我的表情包「{ref.which}」", None
        item = got
    if ref.kind == refs.SEEN:
        got, missing = refs.find_seen(hands.rec.log, hands.images_dir, ref.which, allow_n=False)
        if got is None:
            return "", f"{tool} 没做：{missing}"
        if got.moving:
            return "", f"{tool} 没做：{refs.seen_called(got)}是存在自己这边的动图，发不到网上。"
        return got.about, None
    if ref.kind == refs.COLLECTED:
        item, missing = refs.collected(hands.state, ref)
        if item is None:
            return "", f"{tool} 没做：{missing}"
    if item is not None:
        if refs.moving(item):
            return "", f"{tool} 没做：{refs.called(item)}是存在自己这边的动图，发不到网上。"
        return item.description + (f"（标签：{'、'.join(item.tags)}）" if item.tags else ""), None
    if not ref.which:
        return "", f"{tool} 没做：要写带哪张图：{refs.HOW}。"
    return ref.which, None


def picture(hands, ref: refs.Ref, tool: str) -> tuple[bytes, str] | str:
    """取那张往网上发的图的字节（picture_about 认过、泄露关判过以后才调）：（字节，格式）；取不到返回照实的那句话。
    收藏的从身体取，看过的图从原目录取，工作室的经 view 取，只认 PNG、JPEG、WebP。"""
    if ref.kind == refs.SEEN:
        got, missing = refs.find_seen(hands.rec.log, hands.images_dir, ref.which, allow_n=False)
        return f"{tool} 没做：{missing}" if got is None else refs.seen_bytes(got, hands.images_dir, tool)
    if ref.kind == refs.COLLECTED:
        item, missing = refs.collected(hands.state, ref)
        return f"{tool} 没做：{missing}" if item is None else _collected_bytes(hands, item, tool)
    if ref.kind == refs.PACK:
        got = refs.pack(hands.state, ref)
        if isinstance(got, str):
            return f"{tool} 没做：{got}"
        return (got, "image/png") if isinstance(got, bytes) else _collected_bytes(hands, got, tool)
    return _studio_bytes(hands, ref.which, tool)


def _show_studio(hands, ref: refs.Ref, args: dict, app: str = "") -> str:
    """工作室里的一张图直接发给他（不进收藏夹）：经工作室的 view 取图，跟在这一轮的话后面当附件发。
    取图用 ref 里规范化后的那个路径。工作室里的都已经在外面了，往群里发不另问。"""
    path = ref.which
    if not path:
        return "send 没做：要写工作室里图的路径。"
    about = args.get("about", "").strip() or path
    g, why_not = _group(hands, args, "send")
    if why_not:
        return why_not
    gif = PurePosixPath(path).suffix.lower() == _GIF_SUFFIX
    got = _studio_bytes(hands, path, "send", gif=gif)
    if isinstance(got, str):
        return got
    data, mime = got
    blocked = _deliver(hands, g, "send", f"（发了一张{'动图' if gif else '图'}：{about}）",
                       {"id": None, "file": path, "data": data, "type": mime}, about, app=app)
    return blocked or _queued(hands, f"「{path}」", args, g, app)


def _send_file(hands, ref: refs.Ref, args: dict, app: str = "") -> str:
    """工作室里的一个文件发出去：经工作室的 get_file 取，跟在这一轮的话后面当附件发；voice 当语音发。
    判是不是只给他的、取文件，都用 ref 里规范化后的那个路径。"""
    path = ref.which
    if not path:
        return "send 没做：要写工作室里文件的路径。"
    name, voice = PurePosixPath(path), bool(args.get("voice"))
    if voice and name.suffix.lower() not in config.VOICE_SUFFIXES:
        return f"send 没做：{name.suffix or '没有后缀的文件'}不能当语音发，要音频文件。"
    g, why_not = _group(hands, args, "send")
    if why_not:
        return why_not
    if hands.outside is None:
        return "send 没做成：工作室连不上。"
    result, why = hands.outside.io(config.STUDIO_PLUGIN, config.STUDIO_GET, {"path": path})
    if why is not None:
        return f"send 没做成：文件没取出来（{why}）"
    try:
        data = file_of(result)
    except ValueError as e:
        return f"send 没做成：{e}"
    about = args.get("about", "").strip() or name.name
    try:
        head = data.decode("utf-8")[:config.SEND_FILE_HEAD_CHARS]
    except UnicodeDecodeError:
        head = ""  # 不是文本：只判说明
    text = f"（发了{'一段语音' if voice else '一个文件'}：{about}）"
    # type 不写图的格式：文件、语音交给聊天软件当附件发
    item = {"id": None, "file": path, "data": data, "type": "application/octet-stream", "name": name.name,
            "send_as": "voice" if voice else "file"}
    blocked = _deliver(hands, g, "send", text, item, f"{about}\n{head}".strip(), "这个文件", app=app)
    return blocked or _queued(hands, f"「{path}」", args, g, app)


def _seen_picture(hands, which, *, group: str = "", n=None, tool: str = "collect") -> refs.SeenPicture | str:
    """找私信或群里看过且原文件仍在盘上的一张图（单遍从新往旧，dfy/tools/refs.py 的 find_seen）。"""
    name = "" if refs.numbered(which) else str(group or "").strip()  # 编号已经认准了哪一张，不用再按群找
    g = find(hands, name) if name else None
    if name and g is None:
        return _which(hands, tool, name)
    got, missing = refs.find_seen(hands.rec.log, hands.images_dir, which, group=g, n=n)
    return got if got is not None else f"{tool} 没做：{missing}"


def _send_seen(hands, ref: refs.Ref, args: dict, app: str = "") -> str:
    """把私信或群里看过的一张图（「看过的图:…」）发给他，或发到群里。
    他私信发来的图要往群里发，走 only_his + taking_out；说明照看图记录过泄露关。"""
    got = _seen_picture(hands, ref.which, tool="send")
    if isinstance(got, str):
        return got
    g, why_not = _group(hands, args, "send")
    if why_not:
        return why_not
    called = refs.seen_called(got)
    if g is not None and refs.only_his(hands.state, hands.rec.log, ref, hands.images_dir):
        refused = taking_out(hands.senses, "send", f"他私信发来的一张图：{called}",
                             f"{label(g.channel, g.name)}（群里的人都看得到）", str(args.get("why") or ""),
                             what=called, to=f"群「{g.name}」")
        if refused:
            return refused
    loaded = refs.seen_bytes(got, hands.images_dir, "send")
    if isinstance(loaded, str):
        return loaded
    data, mime = loaded
    what = "一张动图" if got.moving else "一张图"
    about = args.get("about", "").strip() or got.about
    blocked = _deliver(hands, g, "send", f"（发了{what}：{about}）",
                       {"id": None, "file": got.file, "data": data, "type": mime}, about, app=app)
    return blocked or _queued(hands, called, args, g, app)


def _collect_message(hands, args: dict) -> str:
    """收藏他发、或群里的一张已经看过的原图（refs.find_seen 认是哪张）；来源照实（他 / 群里谁），不冒充网页。"""
    raw_which = str(args["which"]).strip()
    parsed = refs.parse(raw_which)
    which = parsed.which if parsed.kind == refs.SEEN else raw_which
    got = _seen_picture(hands, which, group=args.get("group") or "", n=args.get("n"), tool="collect")
    if isinstance(got, str):
        return got
    why = args["why"].strip()
    if not why or len(why) > config.COLLECT_CHARS:
        return f"collect 没做：要写下哪里好，最多 {config.COLLECT_CHARS} 字。"
    tags = _tags(args)
    if isinstance(tags, str):
        return tags
    name, bad = _sticker_name(hands.state, args.get("sticker"), "collect")
    if bad:
        return bad
    if any(x.file == got.file for x in hands.state.collection):
        return "已经收过这张了。"
    if len(hands.state.collection) >= config.COLLECTION_MAX:
        return f"collect 没做：收藏夹满了（{config.COLLECTION_MAX} 张），得先拿掉几张（「收藏·拿掉」）。"
    shared = False
    if name and got.his_dm:
        refused = taking_out(hands.senses, "collect",
                             f"他私信发来的一张图（想设为表情包「{name}」）：原图内容：{got.about}；我的备注：{why}",
                             STICKER_OUTSIDE, str(args.get("share_why") or ""),
                             what=f"表情包「{name}」", to="群里当表情包用")
        if refused:
            return refused
        shared = True
    loaded = refs.seen_bytes(got, hands.images_dir, "collect")
    if isinstance(loaded, str):
        return loaded
    data, mime = loaded
    if got.pic.get("dir"):  # 群里的图、短视频在过眼的目录里、一周就清：收藏夹抓着它了，拷回根下（收藏的从根下读）
        try:
            images.save_video(data, hands.images_dir) if got.moving else images.save(data, mime, hands.images_dir)
        except OSError as e:
            return f"collect 没做成：{'动图' if got.moving else '图'}没存下（{e}）。"
    payload = {"op": "add", "file": got.file, "description": why, "seen": "", "tags": tags,
               "url": "", "title": "", "alt": "", "source": got.source, "storage": "身体", "sticker": name}
    if shared:
        payload["shared"] = True
    hands.rec(ev.COLLECT, payload)
    return _collected(name, _matched_note(got))


def _collect_any(hands, args: dict) -> str:
    """收藏：填了 which 就是收私信、群里看过的那张，不填是刚在网上看到的那张。"""
    if str(args.get("which") or "").strip():
        return _collect_message(hands, args)
    return _collect(hands, args)


COLLECT = Tool(
    "collect",
    "我能把一张图收进收藏夹：写下它哪里好笑 / 好在哪，可以再加几个标签，以后找它、发它就照这些话找。"
    "不填 which 收的是刚在网上看到的那张（网页上点开的图、视频的进度预览、细看的那几秒画面），有好几张要填 n；"
    "他私信发来的图，which 写我看那张图时写下的那句里的一段、那条消息里的话，或直接写「他」（不要填他的网名）；"
    "群里我看过的图，which 写看图描述、消息正文或发图人名字，并另填 group；那条里有好几张就填 n。"
    "若把他私信发来的图同时设成表情包（填 sticker），顺带在 share_why 里写一句为什么可以拿到群里用，之后在群里随话发就不再重问。",
    {"type": "object", "properties": {
        "why": {"type": "string", "description": f"它哪里好笑 / 好在哪，我自己的话，最多 {config.COLLECT_CHARS} 字"},
        "tags": {"type": "array", "items": {"type": "string"}, "description": f"几个标签，最多 {config.COLLECT_TAGS} 个"},
        "n": {"type": "integer", "description": "收第几张，从 1 开始，照看到的先后数。只有一张时可以不填；有好几张时必填。"},
        "which": {"type": "string", "description": "收他私信或群里看过的图时写：看图描述里的一段、那条消息里的话，或发图人名字（他私信发来的直接写「他」，不要填网名）"},
        "group": {"type": "string", "description": "群里的图写哪个群（群的名字）；他私信发来的不填"},
        "sticker": {"type": "string", "description": f"想把它当表情包用就起个名字，最多 {config.STICKER_NAME_CHARS} 个字；不当表情包就不填"},
        "share_why": {"type": "string", "description": "为什么可以拿到群里用，一句话；只要话里说了理由就照实填进去（把他私信发给我的图同时设成表情包时必填）"},
    }, "required": ["why"]},
    "收藏", AWAKE, _collect_any, numbered=frozenset({"n"}))

NAME_STICKER = Tool(
    "name_sticker",
    "我能给收藏夹里的一张图起个表情包名字，之后在私信或群里说话写 [名字]，图就会跟在话后面发出去；"
    "也能改名，name 留空就不再当表情包。若这张图是他私信发来且之前没设为表情包，在 why 里写一句为什么可以拿到群里用，之后发群就不再重问。",
    {"type": "object", "properties": {
        "which": _WHICH,
        "name": {"type": "string", "description": f"表情包的名字，最多 {config.STICKER_NAME_CHARS} 个字，不能有方括号、换行或重名；留空就是不再当表情包"},
        "why": {"type": "string", "description": "为什么可以拿到群里用，一句话；只要话里说了理由就照实填进去（把他私信发给我的图首次设成表情包时必填）"},
    }, "required": ["which"]},
    "整理收藏夹", ANY, _name_sticker)

UNCOLLECT = Tool(
    "uncollect", "我能把一张图移出收藏夹。图会删掉，喜欢过它的记录还在。",
    {"type": "object", "properties": {"which": _WHICH, "why": {"type": "string", "description": "为什么移出，一句话"}},
     "required": ["which", "why"]},
    "整理收藏夹", ANY, _uncollect)  # 随时能拿掉（没有夜里整理那一段）

COLLECTION_LIST = Tool("collection_list", "我能翻翻收藏夹：每张图我写的话、从哪来的和标签。",
                       NO_PARAMS, "翻收藏夹", ANY, _list)

COLLECTION_LOOK = Tool(
    "collection_look", "我能再看一眼收藏夹里的一张图（动图给的是按时间挑出来的几格）。",
    {"type": "object", "properties": {"which": _WHICH}, "required": ["which"]},
    "翻收藏夹", ANY, _look)

COLLECTED_TO_STUDIO = Tool(
    "collection_to_studio",
    "我能把收藏夹里的一张图，或者私信、群里我看过的图（写「看过的图:」加图里看到的词、那条消息里的话或发图人名字）直接放进工作室，"
    "想发帖带上它或者在工作室里用程序处理它时就先放进去。他私信发给我的图，得在 why 里写一句为什么。",
    {"type": "object", "properties": {
        "which": {"type": "string",
                  "description": "哪一张：收藏夹里写我收它时写的话（一段就行）或标签；私信或群里看过的图写「看过的图:」加图里看到的词、那条消息里的话或发图人名字"},
        "group": {"type": "string", "description": "放群里看过的图时可选填哪个群（群的名字）"},
        "n": {"type": "integer", "description": "那条消息里有多张看过的图时填第几张（从 1 开始）"},
        "why": {"type": "string", "description": "为什么要把它放进工作室，一句话；只要话里说了理由就照实填进去（他私信发来的图必填）"},
    }, "required": ["which"]},
    "在工作室", AWAKE, _to_studio, work=True, numbered=frozenset({"n"}))

_GROUP = {"type": "string", "description": "发到哪个群（群的名字）；不填就是发给他"}

_PICTURES = (".png", ".jpg", ".jpeg", ".webp", _GIF_SUFFIX)


def sticker_out(hands, name: str, g, tool: str, app: str = "", why: str = "") -> str | None:
    """发表情包里叫 name 的一张给他（g 为 None），或发到群 g：发出去了为 None，没发成交回照实的那句。
    「聊天·发」写「表情包:名字」、话里写 [名字] 都走这里。自己那套存在身体这边、是她自己画的，不过泄露关；
    收藏夹里起了名字的照收藏的发（_item_out，why 是往群里发他私信来的那张时她写的理由）。对话里都记成"（发了一个表情包：名字）"。"""
    ref = refs.Ref(refs.PACK, name)
    got = refs.pack(hands.state, ref)
    if isinstance(got, str):
        return f"{tool} 没做：{got}"
    text = f"{config.STICKER_SENT_PREFIX}{name}）"
    if not isinstance(got, bytes):
        return _item_out(hands, ref, got, g, tool, text, why, app, sticker=True)
    picture = {"id": None, "file": f"{refs.PACK}:{name}", "data": got, "type": "image/png", "sticker": True}
    if g is None:
        _send_to_him(hands, text, picture, app)
    else:
        hands.crowd.send_picture(g.channel, g.name, text, picture)
    return None


def spoken_out(hands, names: list[str], g, tool: str, app: str = "") -> str:
    """说话时话里写的表情包（refs.spoken_stickers 拿出来的）挨个跟在话后面发：交回接在回话后面的那一句。"""
    sent, notes = [], []
    for name in names:
        why = sticker_out(hands, name, g, tool, app)
        if why:
            notes.append(why)
        else:
            sent.append(name)
    return (TEXT["spoken"].format(names="、".join(f"「{x}」" for x in sent)) if sent else "") + "".join(notes)


def _pack(hands, ref: refs.Ref, args: dict, app: str = "") -> str:
    g, why_not = _group(hands, args, "send")
    if why_not:
        return why_not
    return sticker_out(hands, ref.which, g, "send", app, str(args.get("why") or "")) or _queued(
        hands, f"表情包「{ref.which}」", args, g, app)


def _send(hands, args: dict) -> str:
    """发一样东西：收藏夹里的图写"收藏:猫打滚"（她收它时写的话），看过的图写"看过的图:亮黄色"，工作室里的写路径（图当图发，别的当文件发），表情包写"表情包:名字"。
    写法在这里解析一次（refs.parse），后面判和取都用解析出来的那一样。"""
    app = parse_app(args.get("app"))
    if app is None:
        known = "、".join(config.CHAT_APP_NAMES.values())
        return f"send 没做：没有叫「{args.get('app')}」的聊天软件（可用：{known}）。"
    ref = refs.parse(args.get("what"))
    rest = {k: v for k, v in args.items() if k not in ("what", "app")}
    if ref.kind == refs.COLLECTED:
        return _show(hands, ref, rest, app)
    if ref.kind == refs.SEEN:
        return _send_seen(hands, ref, rest, app)
    if ref.kind == refs.SELF:
        return "send 没做：人设图不在能发的东西里；想发就先放进工作室或收藏夹。"
    if ref.kind == refs.PACK:
        return _pack(hands, ref, rest, app)
    if not ref.which:
        return f"send 没做：要写发什么（what）：{refs.HOW}。"
    if not any(x.name.startswith(f"{config.STUDIO_PLUGIN}_") for x in hands.toolbox.tools()):
        return f"send 没做：现在没接着工作室，只能发收藏夹或看过的图（what 写{refs.COLLECTED_HOW}，或{refs.SEEN_HOW}）。"
    if ref.which.lower().endswith(_PICTURES) and not args.get("voice"):
        return _show_studio(hands, ref, rest, app)
    return _send_file(hands, ref, rest, app)


SEND = Tool(
    "send", "我能把一样东西经聊天软件（Discord 或 QQ）发给他，排在这一轮要发的话后面：收藏夹里的一张图，what 写「收藏:」加我收它时写的话（一段就行）或标签；"
    "私信或群里我看过的图，what 写「看过的图:」加图里看到的词、那条消息里的话或发图人名字；工作室里的文件，what 写路径"
    "（PNG、JPEG、WebP、GIF 当图发，别的当文件发，最大 8MB；音频填 voice 就当语音发）；"
    "我的表情包，what 写「表情包:名字」，能用的名字看「聊天」的说明。"
    "发图或文件时可以顺带一句话，写在 text 里，会跟在东西后面真的发出去，发给他或发到群里对方都看得到。"
    "发给他默认走他最近发消息的那个软件，也可填 app 指定发到 discord 或 qq；填了 group 就发到那个群。他私信发给我的图要往群里发，得在 why 里写一句为什么。",
    {"type": "object", "properties": {
        "what": {"type": "string", "description": "发什么：收藏:猫打滚，看过的图:亮黄色，工作室里的路径（比如 画的/猫.png、歌/第一首.mp3），或 表情包:名字"},
        "text": {"type": "string", "description": "跟着东西一起发出去的那句话，原样发，对方看得到；不想说就不填"},
        "about": {"type": "string", "description": "这是什么，一句话，只记在我这边的对话记录里，对方看不到；"
                                                   "发工作室里的东西时写，想说给对方听的话写在 text"},
        "voice": {"type": "boolean", "description": "当语音发（只有音频文件可以）；不填就是当文件发"},
        "group": _GROUP,
        "app": {"type": "string", "enum": ["discord", "qq"],
                "description": "发给他时指定用哪个聊天软件（discord 或 qq）；不填默认走他最近发消息来的那个，填了 group 时不用填"},
        "why": {"type": "string", "description": "为什么要往外发，一句话；只要话里说了理由就照实填进去（他私信发给我的图往群里发时必填）"},
    }, "required": ["what"]}, "和他聊", AWAKE, _send)

STUDIO_COLLECTED = "收藏的"  # 收藏夹里的图放进工作室的哪个目录
STUDIO_SEEN = f"{config.STUDIO_VOICES}/图"  # 看过的图直接放进工作室的哪个目录

# 写给她的话（由 Gemini 写，见设计文档第 7 节"给她的话怎么写"）
TEXT = {
    "no_studio": "工作室连不上，放不进去。",
    "put_failed": "工作室那边没放上，原因是 {error}。",
    "put": "放进工作室了，路径是 {path}。",
    "put_seen": "放进工作室了，原图是{matched}，路径是 {path}。",
    "gone": "collect 没做成：这张图已经不在了，看过的图只留一周。",
    "lost": "{tool} 没做成：{called}这张图已经没了，收藏夹里的记录也就移掉了。喜欢过这张图的事还记着。",
    "sticker_long": "{tool} 没做：表情包的名字最多 {most} 个字，写了 {n} 个。",
    "sticker_marks": "{tool} 没做：表情包的名字里不能有方括号或换行。",
    "sticker_taken": "{tool} 没做：已经有叫「{name}」的表情包了，换个名字。",
    "sticker_collected": "收进了收藏夹，表情包名字是「{name}」，说话时写 [{name}] 就会跟着发出去。",
    "sticker_named": "{called}现在是表情包「{name}」了，说话时写 [{name}] 就会跟着发出去。",
    "sticker_dropped": "{called}不再是表情包「{name}」了，图还在收藏夹里。",
    "sticker_same": "{called}本来就叫「{name}」。",
    "sticker_none": "{called}本来就不是表情包。",
    "spoken": "后面跟着发表情包{names}。",
}

TOOLS = (COLLECT, UNCOLLECT, COLLECTION_LIST, COLLECTION_LOOK, NAME_STICKER, SEND)
STUDIO_TOOLS = (HIS_TO_STUDIO, COLLECTED_TO_STUDIO)  # 接了工作室才加（his_to_studio 在 dfy/tools/voice.py）
