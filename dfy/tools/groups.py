"""群（第 6 节"群聊"）：看一个群（look_at_group）、在群里说话（say_in）、听群里的语音（listen_group_voice）、
撤回自己在群里说的一句（unsend_in_group，同私信的 dfy/tools/phone.py 的 unsend）。

- 群里的消息不进未读，看不看由它：look_at_group 先给上次看过以后最新的 GROUP_READ_FIRST 条，再早的照实说还有几条没看，
  也算看过（11-26 起；以前从最早没看的往下读，热闹的群永远追不上）。想看前面的用 scroll_group（「群·往前翻」，11-27）：
  像在聊天软件里往上划，从上次给她的最早那条再往前给 GROUP_SCROLL 条，能一直翻到更早的；翻到哪了记在 group_read 的 from。
  给她的这几条里，是群里最近 GROUP_LOOK_RECENT 条的，图也看（同私信，记 group_look；看过的照记下的给，不再看），
  再早的只说发了几张（11-03 用户定）。一次看群算一批：动图、视频从开始看算起最多看 ANIMATION_BATCH_SECONDS，
  过了的照实说没细看，静图照旧（同看手机，dfy/tools/phone.py）。
  别人说的过一道判断：整批判一次，判为像在操纵它（或没判成）再逐条判，那几条原文照给、后面接一句提醒
  （GROUP_WARNED，11-03 起不遮）；他说的、它自己说的不判。读完记 group_read。
- 群里的语音：QQ 的到时候已经转成文字，Discord 的只写一句发了语音；想听哪条的声音用 listen_group_voice（「群·听」），
  当场取下来、照私信的听写，记 group_hear。
- 正文是在客户端里说给他的；在群里开口一律用 say_in。群里的人都看得到，说之前过泄露反射（第 8 节），有他的私事就拦下。
  with 里填 reply 回这个群里看过的某一条（写那条里的一段话，archive.find_message）；话里的 @名字 只认在这个群里说过话的人（mentions），认不出的照字发、回话里说没 @ 上。
  说的话排进同一个待发队列，按打字速度发出去，说出口了身体在回执里告诉它。
- 认识的人（第 9 节）：群里的人一人一页，按用户 ID 记（QQ 的带 qq: 前缀），revise_person 一条条加、改、删（歇下来、夜里才改；11-03 以前是整页换掉，dfy/memdoc.py）。
  不进系统提示：看群、正在聊时读给它的那几条里有谁，身体把那几页附上（这一段会话里每页只附一次，改了再附）。
  按群聊来源：不能当改人格的依据；他不在这一层。
"""

import re
import time

from .. import config, images, memdoc, pointing, prompting
from .. import events as ev
from ..core.judge import SHARE, SKIPPED, TOPIC
from ..kernel.gates import leaking
from ..groups import at_pattern, event_time, hit, label, recent_before, who
from ..llm import LLMError
from ..outbox import SendError
from ..phone import app_of
from ..senses import GROUP_WARNED
from ..speech import MARKUP_CUT, cut_markup, split
from ..state import quoted, settling
from . import Tool, cut, refs
from .archive import find_carrying, find_message
from .phone import EMOJI, look_one, react, sticker_line, unsend

NAMED = {"type": "string", "description": "群名（重名时写成 QQ 群「群名」或 Discord 群「群名」），也可写频道编号"}

# 看群、往前翻时打头的几句（写给她的话，12-05 起）
CALLS_HEAD = "（前面冲着我的几条：）"
BEFORE = "（前面还有 {n} 条没看，想看就「群·往前翻」）"
MORE_BEFORE = "（再往前还有）"
SEEN_BEFORE = "（以下为之前看过的消息：）"
UNSEEN_BEFORE = "（以下为之前没看过的消息：）"
EXPIRED = "群「{name}」再往前是半天前的了，不翻了。"


def _matches(hands, name: str):
    name = name.strip().lstrip("#")
    return [g for g in hands.state.groups if name in (g.name, g.channel, label(g.channel, g.name))]


def find(hands, name: str):
    """只认唯一的目标。不同软件上可以有同名的群，不能按进群顺序猜。"""
    matches = _matches(hands, name)
    return matches[0] if len(matches) == 1 else None


def _which(hands, tool: str, name: str) -> str:
    action = tool + " " if tool.isascii() else tool
    matches = _matches(hands, name)
    if matches:
        labels = dict.fromkeys(label(g.channel, g.name) for g in matches)
        how = "请写频道编号" if len(labels) == 1 else "请写明是" + "还是".join(labels)
        return f"{action}没做：「{name}」对上了好几个群。{how}。"
    groups = "、".join(f"「{g.name}」" for g in hands.state.groups)
    return f"{action}没做：没有叫「{name}」的群。我在的群：{groups or '（还没有）'}。"


def recent(log, channel: str) -> set[int]:
    """这个群最近 GROUP_LOOK_RECENT 条消息（含后补的链接预览）的 seq：这些条里的图才看。"""
    out = set()
    for e in log.latest(ev.GROUP_IN):
        p = e.payload
        if p.get("channel") == channel and p.get("kind", "message") in ("message", "media"):
            out.add(e.seq)
            if len(out) >= config.GROUP_LOOK_RECENT:
                break
    return out


def look(hands, e, name: str, deadline: float | None = None) -> str:
    """看一条群消息带的图，记 group_look；返回接在那一行后面的（seen_text）。
    11-28 起先分类再看（dfy/core/judge.py 的 GROUP_PICTURE）：话题、分享扫一眼，表情和擦边不看，记在 as；
    他发的、@她的、回她的不分，直接细看。想细看没细看的，她自己用「群·细看」。
    12-05 起话题图也只扫一眼：11-29 以来细看的 41 张别人的话题图，看完她接话的只有 10 张，细看一张的钱够扫五十多眼。
    deadline：这一批的预算（time.monotonic() 的时刻，look_at_group 定），过了的动图、视频照实说没细看；不给就不限。"""
    p = e.payload
    out = ""
    for image in p.get("images", ()):
        payload = {"msg": e.seq, "channel": p["channel"], "channel_name": name}
        if p.get("him") or p.get("at_me") or p.get("reply_to_me"):
            payload |= _closely(hands, e, image, name, deadline)
        else:
            payload |= _sorted(hands, e, image, name, deadline)
        hands.rec(ev.GROUP_LOOK, payload)
        out += "\n" + seen_text(payload)
    return out


def _closely(hands, e, image: dict, name: str, deadline: float | None = None) -> dict:
    """细看（纯客观描述，同私信）。"""
    return look_one(hands, image, "群里的图", deadline=deadline)


def _sorted(hands, e, image: dict, name: str, deadline: float | None) -> dict:
    """先问这张图在聊天里是哪一类，再照类看：话题、分享扫一眼，表情、擦边不看。没下载下来、看不了的照 look_one
    照实记；图打不开按"分享"，扫的时候再照实记没看成。"""
    if not image.get("file") or hands.eyes is None:
        return look_one(hands, image, "群里的图")
    try:
        url = images.judge_url(image, images.folder(image, hands.images_dir))
    except OSError:  # 文件不在了、解不开：不判，扫一眼那步照实记
        kind = SHARE
    else:
        kind = hands.judge.group_picture(_material(hands, e), url)
    if kind not in (TOPIC, SHARE):
        return {"as": kind, "file": image["file"]}
    out: dict = {"as": kind, "file": image["file"]}
    try:
        seen = hands.eyes.glance(image, deadline=deadline)
    except (LLMError, OSError) as err:
        hands.rec(ev.ERROR, {"where": "glance", "error": str(err), "fact": "想扫一眼群里的图，没看成"})
        return out | {"fact": "想看这张图，没看成"}
    return out | ({"fact": images.LOOKED_TOO_LONG} if seen is None else {"glance": seen})


def _material(hands, e) -> str:
    """交给判断接口的字：这张图前面几句群聊（共用 groups.recent_before，含她自己的发言）、发图的人、配的话。"""
    p = e.payload
    chat = "\n".join(recent_before(hands.rec.log, p.get("channel", ""), e.seq,
                                   limit=config.GROUP_PICTURE_BEFORE, scan=config.GROUP_PICTURE_SCAN,
                                   chars=config.GROUP_PICTURE_LINE))
    return (f"前面几句群聊：\n{chat or '（没有）'}\n\n发图的人：{who(p)}\n"
            f"配的话：{p.get('text', '')[:config.GROUP_PICTURE_LINE] or '（没有）'}")


def seen_bare(p: dict) -> str:
    """一条 look / group_look 看到了什么，不加括号（列几张图让她挑时用）。"""
    return p.get("seen") or p.get("glance") or SKIPPED.get(p.get("as"), "").strip("（）") or p.get("fact", "")


def seen_text(p: dict) -> str:
    """一条 group_look 接在那一行后面的样子：细看的、扫一眼的、没看的（表情、擦边）、没看成的。"""
    if p.get("seen"):
        return f"（图里是：{p['seen']}）"
    if p.get("glance"):
        return f"（我扫了一眼：{p['glance']}）"
    if p.get("as") in SKIPPED:
        return SKIPPED[p["as"]]
    return f"（{p.get('fact', '')}）"


def _line(e, seen: str = "") -> tuple[str, bool]:
    """一条群里的事写成一行，seen 是看图写下的（接在后面）；返回（这一行，要不要过遮挡：别人说的才要）。"""
    p = e.payload
    t = f"{e.ts.astimezone(config.LIFE_TZ):%H:%M}"
    if e.kind == ev.GROUP_OUT:
        return f"{t} 我：{p['text']}", False
    if e.kind == ev.UNSENT:
        return f"{t} 我撤回了「{p['text']}」", False
    if e.kind == ev.POKED:
        return f"{t} 我戳了戳 {p['target']}", False
    kind = p.get("kind", "message")
    if kind == "gap":
        return f"{t} {p['text']}", False
    name = who(p)
    said = prompting.clip(p["text"], config.DEEP_LINE_CHARS)  # 别人一条刷屏的长文不能占满一屏，把后面的挤掉
    if kind == "edit":
        was = f"（原来是「{p['context']}」）" if p.get("context") else ""
        return f"{t} {name}改了一条，改成：{said}{was}", not p.get("him")
    if kind == "media":
        return f"{t} {name}：{said}{seen}", not p.get("him")
    if kind == "delete":
        was = f"：「{p['context']}」" if p.get("context") else ""
        return f"{t} {name or '有人'}删了一条{was}", False
    if kind == "poke":
        return f"{t} {name}戳了戳我", False
    return f"{t} {name}：{said}{quoted(p.get('context', ''))}{seen}", not p.get("him")


def look_at_group(hands, args: dict) -> str:
    g = find(hands, args["group"])
    if g is None:
        return _which(hands, "look_at_group", args["group"])
    log = hands.rec.log
    news = [e for e in log.of_kinds(ev.GROUP_IN, ev.GROUP_OUT, ev.UNSENT, ev.POKED, since=g.seen_upto)
            if e.payload.get("channel") == g.channel]
    heard = [e for e in news if e.kind == ev.GROUP_IN]
    if not heard:
        return f"群「{g.name}」没有新消息。"
    n = sum(e.payload.get("kind", "message") == "message" for e in heard)  # 没给的、过期的也算看过了
    window = horizon(log, g.channel, hands.rec.clock.now())
    fresh = [e for e in heard if e.seq in window]
    # 先给最新的这几条（11-27 她想先看几条再定要不要往前看；11-26 以前从最早没看的往下读，热闹的群永远追不上）
    shown = fresh[-config.GROUP_READ_FIRST:]
    # 冲着她的没看过的不过期、也不埋在前面：没在最新这几条里的先列出来（12-05）
    to_me = {x[0] for x in g.unread if x[2]} - {e.seq for e in shown}
    calls = [e for e in heard if e.seq in to_me]
    if not shown and not calls:  # 没看的全过期了
        hands.rec(ev.GROUP_READ, {"channel": g.channel, "upto": heard[-1].seq, "n": n})
        return f"群「{g.name}」没有新消息。"
    sections = [(CALLS_HEAD, calls)] if calls else []
    if shown:
        skipped = sum(e.payload.get("kind", "message") == "message" and e.seq not in to_me
                      for e in fresh[:-len(shown)])
        before = BEFORE.format(n=skipped) if skipped else ""
        sections.append((before, [e for e in news if e.seq >= shown[0].seq
                                  and (e.kind != ev.GROUP_IN or e.seq in window)]))
    return _show(hands, g, sections, heard[-1].seq, n,
                 from_seq=shown[0].seq if shown else calls[0].seq,
                 calls=[e.seq for e in calls]) + sticker_line(hands.state)


def horizon(log, channel: str, now) -> set[int]:
    """群里还可以看的来信。按记录时间倒序，补收的发送时间可能乱序，逐条筛，不能只取一个起点。
    普通消息的条数上限和未读一致。冲着她的过期未读另由 look_at_group 列出。"""
    window = set()
    n = 0
    for e in log.latest(ev.GROUP_IN):
        if now - e.ts > config.GROUP_FRESH:  # 记下的时间都过了，发出的只会更早
            break
        p = e.payload
        if p.get("channel") != channel or now - event_time(e) > config.GROUP_FRESH:
            continue
        if p.get("kind", "message") == "message" and not hit(p):
            if n == config.GROUP_UNREAD_MAX:
                break
            n += 1
        window.add(e.seq)
    return window


def _recent_calls(log, channel: str) -> set[int]:
    """最近一次非往前翻的 look_at_group 在 CALLS_HEAD 里刚列过的消息 seq：紧接着往前翻时跳过，不立刻重复。"""
    for e in log.latest(ev.GROUP_READ):
        p = e.payload
        if p.get("channel") == channel and not p.get("back"):
            return set(p.get("calls") or ())
    return set()


def _seen_ranges(log, channel: str, since: int) -> list[tuple[int, int]]:
    """这个群自 since 以来历次 group_read 已经展示过的 seq 区间（闭区间列表）：往前翻跨入这些区间时标清分界。"""
    ranges: list[tuple[int, int]] = []
    prev_from: int | None = None
    for e in log.of_kinds(ev.GROUP_READ, since=since):
        p = e.payload
        if p.get("channel") != channel:
            continue
        lo = p.get("from", p["upto"])
        if p.get("back"):
            hi = (prev_from - 1) if prev_from is not None else p["upto"]
            if lo <= hi:
                ranges.append((lo, hi))
        else:
            ranges.append((lo, p["upto"]))
            for seq in p.get("calls") or ():
                ranges.append((seq, seq))
        prev_from = lo
    return ranges


def _split_seen(events: list, ranges: list[tuple[int, int]], more: bool) -> list[tuple[str, list]]:
    """按是否先前已经展示过拆分往前翻出来的消息段：全都没看过时不加多余标题；混有或全为看过的时用分界标题标明。"""
    if not ranges:
        return [(MORE_BEFORE if more else "", events)]
    marks = [any(lo <= e.seq <= hi for lo, hi in ranges) for e in events]
    if not any(marks):
        return [(MORE_BEFORE if more else "", events)]
    sections: list[tuple[str, list]] = []
    for e, seen in zip(events, marks):
        head = SEEN_BEFORE if seen else UNSEEN_BEFORE
        if sections and sections[-1][0] == head:
            sections[-1][1].append(e)
        else:
            sections.append((head, [e]))
    if more:
        sections[0] = (f"{MORE_BEFORE}\n{sections[0][0]}", sections[0][1])
    return sections


def scroll_group(hands, args: dict) -> str:
    """「群·往前翻」（11-27）：从上次给她的最早那条再往前给 GROUP_SCROLL 条，像在聊天软件里往上划。
    看到哪了不变（不再算新看了几条）；翻到哪了记在 group_read 的 from，下次接着往前。翻到过期的那里为止（horizon，12-05）。
    紧接着看群往前翻时跳过刚在 CALLS_HEAD 里列过的消息；跨入先前已读区间时标清分界，避免误以为是重复推来的新消息（12-08）。"""
    g = find(hands, args["group"])
    if g is None:
        return _which(hands, "scroll_group", args["group"])
    log = hands.rec.log
    last = next((e.payload for e in log.latest(ev.GROUP_READ) if e.payload.get("channel") == g.channel), None)
    if last is None:
        return f"scroll_group 没做：还没看过群「{g.name}」，先「群·看」。"
    start = last.get("from", last["upto"])  # 正在聊时读给她的（没有 from）就从那一条往前
    window = horizon(log, g.channel, hands.rec.clock.now())
    edge = min(window, default=None)
    skip_calls = _recent_calls(log, g.channel)
    older, heard, more, expired = [], 0, False, False
    for e in log.latest(ev.GROUP_IN, ev.GROUP_OUT, ev.UNSENT, ev.POKED):
        if e.seq >= start or e.payload.get("channel") != g.channel:
            continue
        if edge is None or e.seq < edge:
            expired = True
            break
        if e.seq in skip_calls or (e.kind == ev.GROUP_IN and e.seq not in window):
            continue
        if e.kind == ev.GROUP_IN:
            if heard == config.GROUP_SCROLL:  # 再往前还有一条：这次给够了
                more = True
                break
            heard += 1
        older.append(e)
    if not older:
        return EXPIRED.format(name=g.name) if expired else f"群「{g.name}」往前没有了。"
    ranges = _seen_ranges(log, g.channel, edge) if edge is not None else []
    sections = _split_seen(older[::-1], ranges, more)
    return _show(hands, g, sections, g.seen_upto, 0, back=True, from_seq=older[-1].seq)


def _show(hands, g, sections: list, upto: int, n: int, back: bool = False, *,
          from_seq: int | None = None, calls: list[int] = ()) -> str:
    """把群里的这几段写给她（每段是（打头的一句，那几条）；打头的一句为空就不写）：最近几条里的图看（看过的照记下的给），
    别人说的过判断，附上认识的人那几页；记 group_read（upto 是看到了哪条，n 新看了几条，from 是往前翻的起点）。"""
    deadline = time.monotonic() + config.ANIMATION_BATCH_SECONDS  # 这一次看群算一批（群里的图是不受信任的人发的，可能几十张）
    log = hands.rec.log
    fresh = recent(log, g.channel)
    events = [e for _, part in sections for e in part]
    looked: dict[int, str] = {}
    if back:  # 往前翻会碰到看过的：图照记下的给，不再花钱看
        for x in log.of_kinds(ev.GROUP_LOOK, since=events[0].seq):
            if x.payload.get("channel") == g.channel and not x.payload.get("avatar"):
                looked[x.payload["msg"]] = looked.get(x.payload["msg"], "") + "\n" + seen_text(x.payload)
    lines = []
    for head, part in sections:
        lines += [(head, False)] if head else []
        lines += [_line(e, looked[e.seq] if e.seq in looked else look(hands, e, g.name, deadline) if e.seq in fresh
                        else _early(e)) for e in part]
    lines, warned = _screen(hands, label(g.channel, g.name), lines)
    payload = {"channel": g.channel, "upto": upto, "n": n,
               "from": sections[-1][1][0].seq if from_seq is None else from_seq}
    if back:
        payload["back"] = True
    if warned:
        payload["warned"] = warned
    if calls:
        payload["calls"] = list(calls)
    hands.rec(ev.GROUP_READ, payload)
    met = [e.payload.get("author_id", "") for e in events if e.kind == ev.GROUP_IN and not e.payload.get("him")]
    return f"群「{g.name}」：\n" + "\n".join(lines) + hands.crowd.known(met)


def _early(e) -> str:
    """不在最近几条里的图：照实说没看。"""
    images = e.payload.get("images", ()) if e.kind == ev.GROUP_IN else ()
    return "\n（图是早先发的，没看）" if images else ""


def warn(hands, where: str, text: str) -> str:
    """群里别人说的一条：判为像在操纵它（或没判成）返回提醒，接在原文后面；不然为空。where 是 label 给的群的称呼。"""
    return GROUP_WARNED if hands.senses.hidden(f"{where}里别人说的话", "", text, group=True)[0] else ""


def _screen(hands, where: str, lines: list[tuple[str, bool]]) -> tuple[list[str], int]:
    """别人说的过判断：整批判一次；判为像在操纵它或没判成，再逐条判，那几条后面接提醒（不遮）。返回（这些行，接了几条提醒）。"""
    others = [text for text, check in lines if check]
    if not others or not warn(hands, where, cut("\n".join(others), config.GROUP_SHIELD_CHARS)):
        return [text for text, _ in lines], 0
    out = [text + (warn(hands, where, text) if check else "") for text, check in lines]
    return out, sum(o != text for o, (text, _) in zip(out, lines))


_AT = re.compile(r"@[^\s@，。！？、,.!?：:；;（）()「」]+")


def people_in(log, channel: str) -> dict[str, str]:
    """这个群里露过面的人（名字 → 用户 ID）：在这个群里说过话或戳过我的人，名字按各人最近一次的，
    「他」是他在这个群里的号；认不出的不猜。@ 人和群里戳一戳共用这一份名单。"""
    people: dict[str, str] = {}
    for e in log.latest(ev.GROUP_IN):
        p = e.payload
        if (p.get("channel") == channel and p.get("kind", "message") in ("message", "poke")
                and p.get("author_id")):
            for name in [p.get("author")] + (["他"] if p.get("him") else []):
                if name:
                    people.setdefault(name, p["author_id"])
    return people


def member(log, channel: str, said: str) -> tuple[str, str, bool] | list[str]:
    """她说的是这个群里的谁：（用户 ID，名字，是不是他）。名字要整段对上；群名片后面带括号的（"小明(改名中)"），
    只写括号前面那段也算。认不准的交回对得上的几个名字（没有就是空的），不猜。"""
    people = people_in(log, channel)
    him = people.pop("他", None)
    names = {}  # 用户 ID → 最近一次的名字
    for name, pid in people.items():
        names.setdefault(pid, name)
    pid = him if said == "他" else people.get(said)
    if pid is None:
        short = [i for i, name in names.items() if re.split(r"[(（]", name)[0].strip() == said]
        if len(short) != 1:
            return [names[i] for i in short]
        pid = short[0]
    return pid, names.get(pid, said), pid == him


def mentions(log, channel: str, text: str) -> tuple[dict[str, str], list[str]]:
    """她在群里要 @ 的人：@名字 在这个群里说过话或戳过我的人里找（共用 people_in，整段对上才算，
    认法是 dfy/groups.py 的 at_pattern），"@他"是他在这个群里的号。返回（名字 → 号，认不出的那几个 @……）。
    只认名单里的人：永远出不了 @全体成员，认不出的不猜。"""
    if "@" not in text:
        return {}, []
    people = people_in(log, channel)
    at, taken = {}, set()
    pattern = at_pattern(people)
    for m in re.finditer(pattern, text) if pattern else ():
        at.setdefault(m.group("at"), people[m.group("at")])
        taken.add(m.start())
    return at, list(dict.fromkeys(m.group(0) for m in _AT.finditer(text) if m.start() not in taken))


def say_in(hands, args: dict) -> str:
    g = find(hands, args["group"])
    if g is None:
        return _which(hands, "say_in", args["group"])
    text, cut = cut_markup(args["text"])
    text, stickers = refs.spoken_stickers(hands.state, text)  # 话里的 [名字]：表情包跟在话后面发
    parts = split(text)
    if not parts and not stickers:
        return "say_in 没做：没有要说的话。" + (MARKUP_CUT if cut else "")
    said = ""
    if parts:
        reply, quoted_note = "", ""
        if str(args.get("reply") or "").strip():  # 回这个群里的某一条：编号、原话或无歧义发言人
            e, missing = find_message(hands, args["reply"], g)
            if e is None:
                return f"say_in 没做：要回的那条，{missing}"
            reply = e.payload["platform_id"]
            quoted_note = f"回复的是{who(e.payload)}那条「{pointing.clip(e.payload.get('text', ''))}」。"
        leak = leaking(hands.senses, "say_in", f"{label(g.channel, g.name)}（群里的人都看得到）", "\n\n".join(parts),
                       what="要说的话", to="往群里说")
        if leak:
            return leak
        at, missed = mentions(hands.rec.log, g.channel, "\n\n".join(parts))
        hands.crowd.say_in(g.channel, g.name, parts, reply=reply, at=at)
        said = f"正在群「{g.name}」里打字。{quoted_note}正文不用再写一遍。" + (f"@ 上了：{'、'.join(at)}。" if at else "") + (
            f"没 @ 上：{'、'.join(missed)}（这个群里没有叫这个名字、说过话的人），照字发。" if missed else "")
    from .collection import spoken_out  # 收藏那边要引这里的找群，只能在用到时引
    return said + spoken_out(hands, stickers, g, "say_in") + (MARKUP_CUT if cut else "")


def listen_group_voice(hands, args: dict) -> str:
    """「群·听」：看过的一条群消息里的语音，当场交给那个聊天软件取下来、
    照私信的听写（耳朵，没接退本地）。记 group_hear（钱算进今天）；听成过的再问不再花钱，照记下的给。别人说的过一道判断。
    只有真听写出来才算听过：软件没连上、没下载下来、没听成，照实说没做成，记 error（已经花了的钱在 voice 里，照样算），
    下次再问再去取。"""
    g = find(hands, args["group"])
    if g is None:
        return _which(hands, "listen_group_voice", args["group"])
    e, missing = find_carrying(hands, args["which"], g, ("voices",))
    if e is None:
        return f"listen_group_voice 没做：{missing}"
    p = e.payload
    voices = p["voices"]
    n = args.get("n")
    if n is None and len(voices) > 1:
        return f"listen_group_voice 没做：{who(p)}那条里有 {len(voices)} 条语音，要填 n（第几条，从 1 开始）。"
    n = 1 if n is None else n
    if not 1 <= n <= len(voices):
        return f"listen_group_voice 没做：{who(p)}那条里只有 {len(voices)} 条语音。"
    heard = next((x.payload for x in hands.rec.log.of_kinds(ev.GROUP_HEAR, since=e.seq)
                  if x.payload.get("msg") == e.seq and x.payload.get("n") == n and "error" not in x.payload), None)
    if heard is None:
        about = {"msg": e.seq, "channel": p["channel"], "channel_name": p.get("channel_name", ""), "n": n}
        try:
            if hands.hearer is None:
                raise SendError("手机上没接聊天软件")
            got = hands.hearer(p["channel"], p["platform_id"], voices[n - 1])
        except SendError as err:
            got = {"error": str(err)}
        voice = {"voice": got["voice"]} if got.get("voice") else {}
        if got.get("error"):  # 没听成：照实说，不算听过（下次再取）；花了的钱在 voice 里照记
            hands.rec(ev.GROUP_HEAR, about | {"error": got["error"]} | voice)
            return f"listen_group_voice 没做成：{got['error']}"
        heard = hands.rec(ev.GROUP_HEAR, about | {"text": got["text"]} | voice).payload
    where = label(p["channel"], p.get("channel_name", ""))
    warned = "" if p.get("him") else warn(hands, where, heard["text"])
    return f"群「{p.get('channel_name', '')}」里{who(p)}那条的语音：{heard['text']}{warned}"


def revise_person(hands, args: dict) -> str:
    s = hands.state
    raw = args["who"].strip().lstrip("@")
    if raw == "他":
        return "revise 没做：他不在这一层，关于他的写进长期记忆或\"我和他\"。"
    found = next(((i, n) for i, n in reversed(s.met) if raw in (i, n)), None)
    if found is None:
        found = next(((p.id, p.name) for p in s.people if raw in (p.id, p.name)), None)
    if found is None:
        names = "、".join(n for _, n in s.met[-config.PEOPLE_LISTED:])
        return f"revise 没做：群里没有叫「{raw}」的人。最近在群里说过话的：{names or '（还没有）'}。"
    pid, name = found
    old = next((p.doc for p in s.people if p.id == pid), memdoc.Doc())
    if not settling(s):
        return memdoc.later(hands, "revise", f"认识的人·{name}", old, args)
    done = memdoc.change(old, args)
    if isinstance(done, list):
        return f"revise 没做（{name}那一页）：" + "；".join(done) + "。"
    doc, ops = done
    hands.rec(ev.PERSON, {"id": pid, "name": name, "text": memdoc.plain(doc), **memdoc.payload(doc), "ops": ops})
    return (f"记下对{name}的印象了：{memdoc.report(doc, ops)}。"
            "之后在群里碰到会想起来。")


LOOK_AT_GROUP = Tool(
    "look_at_group",
    f"我能看一个群：上次看过以后的新消息，前面有冲着我还没看过的会先列出来，再接最新的 {config.GROUP_READ_FIRST} 条，"
    "前面还有也会标出来；他说的标成\"他\"，我自己说的标成\"我\"。",
    {"type": "object", "properties": {"group": NAMED}, "required": ["group"]}, "看群",
    run=look_at_group)

SCROLL_GROUP = Tool(
    "scroll_group",
    f"我能在一个群里往前翻：从上次看到的最早那条再往前看 {config.GROUP_SCROLL} 条，最多翻到半天前。",
    {"type": "object", "properties": {"group": NAMED}, "required": ["group"]}, "看群",
    run=scroll_group)

SAY_IN = Tool(
    "say_in",
    "我能在群里说话。正文只说给他，群里要用这个。群里的人都看得到；空一行分成几条，按打字的速度发。"
    "话里写 @名字 能 @ 到在这个群里说过话的人（@他 就是他），@名字后面空一格。",
    {"type": "object", "properties": {
        "group": NAMED, "text": {"type": "string", "description": "要在群里说的话"},
        "reply": {"type": "string", "description": "要回这个群里的哪一条：那条里的一段话；不填就是接着说"},
    }, "required": ["group", "text"]}, "在群里说话",
    run=say_in)

LISTEN_GROUP_VOICE = Tool(
    "listen_group_voice",
    "我能听群里的一条语音：当场取下来听写，再说一句听起来怎样（他的私信里的语音到的时候就听写好了，不用这个）。",
    {"type": "object", "properties": {
        "group": NAMED,
        "which": {"type": "string", "description": "哪一条语音：发语音的人的名字（就是他最近那条），或那条里的一段字"},
        "n": {"type": "integer", "description": "一条消息里有几条语音时，第几条，从 1 开始；只有一条时不用填"},
    }, "required": ["group", "which"]}, "听群里的语音",
    run=listen_group_voice)

# 群里的回应：和私信的是同一件事（dfy/tools/phone.py 的 react），进过群才有，在「群」那块里
REACT_IN_GROUP = Tool(
    "react_in_group", "我能给群里看过的一条消息加表情回应：写那条里的一段话。",
    {"type": "object", "properties": {
        "group": NAMED,
        "which": {"type": "string", "description": "哪一条：那条里的一段话"},
        "emoji": EMOJI,
    }, "required": ["group", "which", "emoji"]}, "在群里回应",
    run=lambda hands, args: _react_in(hands, args))


def _react_in(hands, args: dict) -> str:
    g = find(hands, args["group"])
    if g is None:
        return _which(hands, "react_in_group", args["group"])
    return react(hands, args["which"], args["emoji"], g)


def unsend_in_group(hands, args: dict) -> str:
    """群里的撤回：和私信的是同一件事（dfy/tools/phone.py 的 unsend），在这个群里我说过的话里找。"""
    g = find(hands, args["group"])
    return _which(hands, "unsend_in_group", args["group"]) if g is None else unsend(hands, args["text"], g)


UNSEND_IN_GROUP = Tool(
    "unsend_in_group",
    "我能撤回自己在群里说的一句：text 写那句话（整句或其中一段），撤回这个群里最近一条对得上的。",
    {"type": "object", "properties": {
        "group": NAMED,
        "text": {"type": "string", "description": "要撤回的那句话，整句或其中一段"},
    }, "required": ["group", "text"]}, "在群里撤回", run=unsend_in_group)

def look_group_image(hands, args: dict) -> str:
    """「群·细看」（11-28）：看群时只扫了一眼、没细看的图（分类见 look），她想看就自己点开，带人格细看，记 group_look。
    那条里的图细看过的照记下的给，不再花钱。"""
    g = find(hands, args["group"])
    if g is None:
        return _which(hands, "look_group_image", args["group"])
    message, missing = find_carrying(hands, args["which"], g)
    if message is None:
        return f"look_group_image 没做：{missing}"
    pics = message.payload.get("images") or ()
    if not pics:
        return "look_group_image 没做：那条消息里没有图。"
    n = args.get("n")
    if n is None and len(pics) > 1:
        return f"look_group_image 没做：那条里有 {len(pics)} 张，要写看第几张（n）。"
    if n is not None and (isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= len(pics)):
        return f"look_group_image 没做：那条里只有 {len(pics)} 张，没有第 {n} 张。"
    image = pics[(n or 1) - 1]
    done = next((x for x in hands.rec.log.of_kinds(ev.GROUP_LOOK, since=message.seq)
                 if x.payload.get("msg") == message.seq and x.payload.get("file") == image.get("file")
                 and x.payload.get("seen")), None)
    if done is not None:
        return seen_text(done.payload)
    payload = {"msg": message.seq, "channel": g.channel, "channel_name": g.name, "closer": True} | _closely(
        hands, message, image, g.name)
    hands.rec(ev.GROUP_LOOK, payload)
    return seen_text(payload)


LOOK_GROUP_IMAGE = Tool(
    "look_group_image",
    "我能细看群里看过的一条消息带的图（看群时有的图我只扫了一眼，或者只看出是个表情）："
    "写那条里的一段话，或者发图的人的名字（就是那个人最近的一条）。",
    {"type": "object", "properties": {
        "group": NAMED,
        "which": {"type": "string", "description": "哪一条：那条里的一段话，或者发图的人的名字（就是那个人最近的一条）"},
        "n": {"type": "integer", "description": "那条里有几张图时，看第几张，从 1 开始；只有一张时不用填"},
    }, "required": ["group", "which"]}, "细看群里的图",
    run=look_group_image)

def look_avatar(hands, args: dict) -> str:
    """「群·看头像」：当场取这个人现在的头像来看，记 group_look（带 avatar），之后照「看过的图」拿去用。
    取图记一条 plugin_io（回放用）。头像没换过就照上次看到的，不再花钱。"""
    g = find(hands, args["group"])
    if g is None:
        return _which(hands, "看头像", args["group"])
    raw = str(args.get("who") or "").strip().lstrip("@").strip()
    if not raw:
        return "看头像没做：没写要看谁的。"
    log = hands.rec.log
    got = member(log, g.channel, raw)
    if isinstance(got, list):
        if got:
            return f"看头像没做：群「{g.name}」里叫「{raw}」的有几个：{'、'.join(got)}。"
        names = "、".join(list(people_in(log, g.channel))[:config.PEOPLE_LISTED])
        return f"看头像没做：群「{g.name}」里没有叫「{raw}」的人。最近说过话或戳过我的：{names or '（还没有）'}。"
    pid, name, him = got
    call = {"op": "call", "plugin": app_of(g.channel), "tool": "avatar", "args": {"channel": g.channel, "target": pid}}
    try:
        if hands.avatar is None:
            raise SendError("手机上没接聊天软件")
        pic = hands.avatar(pid, g.channel)
    except SendError as e:
        hands.rec(ev.PLUGIN_IO, call | {"error": str(e)})
        return f"头像没看成：{e}"
    hands.rec(ev.PLUGIN_IO, call | {"result": pic})
    before = next((x.payload["seen"] for x in log.latest(ev.GROUP_LOOK)
                   if x.payload.get("avatar") and x.payload.get("file") == pic["file"] and x.payload.get("seen")), None)
    payload = {"channel": g.channel, "channel_name": g.name, "avatar": True, "author": name, "author_id": pid, "him": him,
               "text": f"{name}的头像", "images": [pic]}
    payload |= {"file": pic["file"], "seen": before} if before else look_one(hands, pic, "群里的头像")
    hands.rec(ev.GROUP_LOOK, payload)
    return f"我看了{who(payload)}的头像：{payload['seen']}" if payload.get("seen") else f"头像没看成：{payload['fact']}。"


LOOK_AVATAR = Tool(
    "look_avatar",
    "我能看群里一个人的头像，要是在这个群里说过话或戳过我的人。写对方的名字，写「他」就是他。"
    "看过以后，这张头像可以拿去当画画的参考、收藏或放进工作室。",
    {"type": "object", "properties": {
        "group": NAMED,
        "who": {"type": "string", "description": "看谁的：这个群里说过话或戳过我的人的名字，写「他」就是他"},
    }, "required": ["group", "who"]}, "看群里的人的头像", run=look_avatar)


def poke_in_group(hands, args: dict) -> str:
    """在 QQ 群里戳人：和 @ 共用 people_in 找人。先真戳，再记 plugin_io（回放用）和 poked（群记录里看得到）；
    只认 QQ 群，Discord 群照实说不行。"""
    g = find(hands, args["group"])
    if g is None:
        return _which(hands, "戳一戳", args["group"])
    app = app_of(g.channel)
    if app != "qq":
        return f"戳一戳没做：{config.CHAT_APP_NAMES.get(app, app)} 群里没法戳一戳。"
    raw = str(args.get("who") or "").strip().lstrip("@").strip()
    if not raw:
        return "戳一戳没做：没写要戳谁。"
    people = people_in(hands.rec.log, g.channel)
    pid = people.get(raw)
    if pid is None:
        names = "、".join(list(people)[:config.PEOPLE_LISTED])
        return f"戳一戳没做：群「{g.name}」里没有叫「{raw}」的人。最近说过话或戳过我的：{names or '（还没有）'}。"
    call = {"op": "call", "plugin": "qq", "tool": "poke", "args": {"channel": g.channel, "target": pid}}
    try:
        if hands.poker is None:
            raise SendError("戳一戳功能没有连接")
        hands.poker(pid, channel=g.channel)
    except SendError as e:
        hands.rec(ev.PLUGIN_IO, call | {"error": str(e)})
        return f"戳一戳没做成：{e}"
    hands.rec(ev.PLUGIN_IO, call | {"result": {"ok": True}})
    hands.rec(ev.POKED, {"target": raw, "target_id": pid, "channel": g.channel, "channel_name": g.name})
    return f"在群「{g.name}」里戳了{raw}一下。"


POKE_IN_GROUP = Tool(
    "poke_in_group",
    "我能在 QQ 群里戳一下在这个群里说过话或戳过我的人，写对方的名字，写「他」就是他。",
    {"type": "object", "properties": {
        "group": NAMED,
        "who": {"type": "string", "description": "要戳谁：这个群里说过话或戳过我的人的名字，写「他」就是他"},
    }, "required": ["group", "who"]}, "在群里戳人", run=poke_in_group)

def mute_group(hands, args: dict) -> str:
    """「群·免打扰」（12-05）：开了以后不报这个群有几条没看、不顺带说攒了多少、闲着时不判有没有人在跟她说话；
    @ 她、戳她照旧震，冲着她的照旧报。记 group_mute，状态里的 muted 跟着它。"""
    g = find(hands, args["group"])
    if g is None:
        return _which(hands, "mute_group", args["group"])
    on = bool(args["on"])
    if g.muted == on:
        return (MUTE_ALREADY if on else UNMUTE_ALREADY).format(name=g.name)
    hands.rec(ev.GROUP_MUTE, {"channel": g.channel, "channel_name": g.name, "on": on})
    return (MUTED if on else UNMUTED).format(name=g.name)


MUTED = "群「{name}」开了免打扰。"
UNMUTED = "群「{name}」关了免打扰。"
MUTE_ALREADY = "群「{name}」本来就开着免打扰。"
UNMUTE_ALREADY = "群「{name}」本来就没开免打扰。"

MUTE_GROUP = Tool(
    "mute_group",
    "我能给一个群开或关免打扰。开着时不管里头攒了多少没看的，闲着也不去留意，但有人 @ 我、戳我、回我或叫我照样能知道，"
    "想看随时自己看；关掉就照旧。",
    {"type": "object", "properties": {
        "group": NAMED,
        "on": {"type": "boolean", "description": "true 开免打扰，false 关掉"},
    }, "required": ["group", "on"]}, "设群免打扰", run=mute_group)

TOOLS = (LOOK_AT_GROUP, SCROLL_GROUP, SAY_IN, REACT_IN_GROUP, LISTEN_GROUP_VOICE, LOOK_GROUP_IMAGE, LOOK_AVATAR,
         UNSEND_IN_GROUP, POKE_IN_GROUP, MUTE_GROUP)
