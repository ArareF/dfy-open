"""翻档案（设计文档第 9 节）：recall / read_day。醒着、夜里都能用。

回忆是它自己的动作：想翻就翻。结果不带编号（11-27）：改人格、说话方式时引的是原话（dfy/tools/self.py 的 _found）。
- recall：按词初筛档案里的原句（沿用 dfy/recall.py：相邻两个字 / 英文按词算重合，越少见越算数），带上下文；
  长期记忆、学到的、日记也一起筛（现在的样子），另列几份最像的。
- read_day：翻某个生活日（time.life_day：过了零点还没睡算前一天）：对话 / 见闻 / 做过的事 / 日记。
  他的消息按发出的时间归日、显示（和看手机时一样；停机时发的补收进来，记录时间比发出晚）。
  做过的事（deeds）夜里整理时也用来列"上次整理以后做了什么"（旧档案里旧身体的活动也认）。
记录里没有的照实说没有。结果最后由身体截到 TOOL_RESULT_CHARS。
"""

import math
import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from typing import Callable, Iterable

from .. import config, layers, memdoc, pointing, prompting
from .. import events as ev
from ..groups import event_time, group_line
from ..inbox import message_preview
from ..recall import ARCHIVE_KINDS, archive_lines, candidates, grams
from ..state import app_tag, browsed_note, dialogue_lines
from . import ANY, Tool, cut
from .time import day_span, life_day, life_moment

PARTS = ("对话", "群里", "见闻", "做过的事", "日记")
# 做过的事里不列的活动：发呆、睡觉不算做了什么；idle 是旧身体的发呆
_QUIET = frozenset({"wait", "sleep", "idle"})
# 活动怎么结束的（含旧身体记的几种；正常做完、换了一件事不另说）
_ENDED = {"interrupted": "被打断了", "failed": "没做成", "watchdog": "中途断了", "boot": "断片了",
          "message": "手机震了", "crisis": "被手机惊醒", "fuse": "钱花完了", "burst": "脑子转不动了",
          "forced": "到了上限"}
_DATE = re.compile(r"(?:(\d{4})-)?(\d{1,2})-(\d{1,2})")
_RELATIVE = {"今天": 0, "昨天": 1, "前天": 2}


def _at(t: datetime, dated: bool) -> str:
    return f"{t.astimezone(config.LIFE_TZ):{'%m-%d %H:%M' if dated else '%H:%M'}}"


def _when(e: ev.Event) -> datetime:
    """一条事件算在什么时候：他的消息按发出的时间（补收的记录时间更晚），别的按记录时间。"""
    sent = e.payload.get("sent_at") if e.kind == ev.MESSAGE_IN else None
    return datetime.fromisoformat(sent) if sent else e.ts


def _previewed_unread(hands) -> set[int]:
    """已在锁屏预览里把正文推给她、但尚未记 read 的未读私信事件号（她已经看过预览，可直接回复/引用）。"""
    unread = getattr(hands.state, "unread", ())
    if not unread:
        return set()
    stims = list(hands.rec.log.of_kinds(ev.STIMULUS, since=min(m.seq for m in unread)))
    if not stims:
        return set()
    shown: set[int] = set()
    for m in unread:
        if m.kind != "message":
            continue
        needle = f"预览{app_tag(m.app)}：「{message_preview(m.text, len(m.images))}」"
        if any(s.seq > m.seq and needle in s.payload.get("text", "") for s in stims):
            shown.add(m.seq)
    return shown


def _seen_messages(hands, group=None, carrying: tuple[str, ...] = (), *, cutoff: datetime | None = None):
    """看过的消息，从新到旧：（那条事件，说话人）。
    - group 为 None：他的私信（已读，或已通过锁屏预览推给过她的未读私信；聊天软件来的，当面说的不算）；
    - group 不为 None：该群里实际展示过，或已通过 @她 / 回复她 震动把正文推给过她的消息。
    carrying 给了的，只要带着其中一样（voices、files）的。"""
    if group is None:
        unseen = {m.seq for m in hands.state.unread} - _previewed_unread(hands)
        kinds = (ev.MESSAGE_IN,)

        def mine(e):
            # 从新往旧找。撤回通知先于原文出现，移出未读不代表看过了。
            if removed := ev.retracted(e.payload):
                unseen.update(removed)
                return False
            return e.seq not in unseen
    else:
        kinds = (ev.GROUP_IN, ev.GROUP_READ)
        shown, calls = [], set()
        batch = None
        buzz_tag = f"群「{group.name}」里有人"
        buzz_stims = []
        for s in hands.rec.log.latest(ev.STIMULUS):
            if s.seq <= group.seen_upto or (cutoff is not None and s.ts < cutoff):
                break
            if buzz_tag in s.payload.get("text", ""):
                buzz_stims.append(s)

        def mine(e):
            nonlocal batch
            p = e.payload
            if p.get("channel") != group.channel:
                return False
            if e.kind == ev.GROUP_READ:
                # 倒序先遇到读记录。往前翻补到 from，和上页连成一段；前面单列的点名另记。
                batch = None
                calls.update(p.get("calls", ()))
                if p.get("by") == "chatting":  # 旧档：当场读给她的那一条
                    calls.add(p["upto"])
                elif "from" not in p:  # 旧档整批读完，或这一批全过期了；只认到上一次读为止
                    batch = e
                else:
                    shown.append((p["from"], p["upto"], e.ts - config.GROUP_FRESH))
                return False
            if p.get("kind", "message") != "message":
                return False
            if e.seq <= group.seen_upto:
                # 清掉未读不等于展示：跳过的前页和当时已过期的普通补收都不能拿来引用。
                if batch and e.seq <= batch.payload["upto"]:
                    if batch.ts - event_time(e) <= config.GROUP_FRESH:
                        return True
                    if e.seq == batch.payload["upto"]:  # 旧版遇到末条过期时，整批都没展示
                        batch = None
                shown[:] = [r for r in shown if r[0] <= e.seq]
                return e.seq in calls or any(e.seq <= hi and event_time(e) >= start for _, hi, start in shown)
            if not (p.get("at_me") or p.get("reply_to_me")) or not buzz_stims:
                return False
            clip = prompting.clip(p.get("text", ""), config.DEEP_LINE_CHARS)
            return any(s.seq > e.seq and clip in s.payload.get("text", "") for s in buzz_stims)

    for e in hands.rec.log.latest(*kinds):
        if cutoff is not None and e.ts < cutoff:
            break
        p = e.payload
        if mine(e) and p.get("platform_id") and (not carrying or any(p.get(k) for k in carrying)):
            yield e, "他" if group is None or p.get("him") else p.get("author", "")


_SEQ_REF = re.compile(r"^#(\d+)$")
_CARRIED = {"voices": "语音", "files": "文件"}  # find_carrying 找带着什么的，没找到时怎么说


def _where(group) -> str:
    return "他的私信" if group is None else f"群「{group.name}」"


def _strip_mentions(text: str, names: Iterable[str]) -> str:
    """剥离群消息正文里的 @群成员名（支持 QQ 无空格 @如 @someone1明天来吗），避免人名搜正文时撞中别人 @TA 的旧话。"""
    unique = sorted({n for n in names if n}, key=len, reverse=True)
    if not unique or "@" not in text:
        return text
    parts = [re.escape(n) + (r"(?![A-Za-z0-9_])" if n[-1].isascii() and (n[-1].isalnum() or n[-1] == "_") else "")
             for n in unique]
    return re.sub("@(?:" + "|".join(parts) + ")", "", text)


def _windowed_seen(hands, group=None) -> list[tuple[ev.Event, str]]:
    """时间窗口内看过的消息，从新到旧：（那条事件，说话人）。"""
    window = config.GROUP_REPLY_WINDOW if group is not None else config.DM_REPLY_WINDOW
    cutoff = hands.rec.clock.now() - window
    return [(e, who) for e, who in _seen_messages(hands, group, cutoff=cutoff) if event_time(e) >= cutoff]


def recent_seen(hands, group=None, limit: int = config.HAND_RECENT_MESSAGES) -> list[tuple[ev.Event, str]]:
    """供手脚层使用的近期已看消息（由旧到新，最多 limit 条，不暴露给主大脑）。"""
    return list(reversed(_windowed_seen(hands, group)[:limit]))


def find_message(hands, said, group=None) -> tuple[ev.Event | None, str]:
    """定位一条看过的消息（交回那条事件，找不到时照实的那句）：
    1. 手脚层传入的内部编号 `#seq`：按事件号在同群/私信的已看消息里精确命中；
    2. 兜底路径（近期窗口内）：先认精确发言人（「他」或精确全名），再剥离正文 `@提及` 后搜原话，
       最后在无正文命中时做发言人简称兜底（唯一命中，多人撞名则报错列候选，绝不乱引）。"""
    raw = str(said or "").strip()
    if not raw:
        return None, "要写是哪一条：那条里的一段话。"
    if m := _SEQ_REF.fullmatch(raw):
        target = int(m.group(1))
        for e, _ in _seen_messages(hands, group):
            if e.seq == target:
                return e, ""
        return None, f"在{_where(group)}里看过的消息中没找到编号 {raw}。"

    s = pointing.plain(raw)
    if not s:
        return None, "要写是哪一条：那条里的一段话。"

    windowed = _windowed_seen(hands, group)
    if s == pointing.plain("他"):
        if group is None:
            return (windowed[0][0], "") if windowed else (None, f"在{_where(group)}里最近没找到看过的消息。")
        for e, _ in windowed:
            if e.payload.get("him"):
                return e, ""
        return None, f"在{_where(group)}里最近没看到他发过的消息。"

    if group is not None:
        for e, who in windowed:
            author = e.payload.get("author", "")
            if pointing.plain(who) == s or (author and pointing.plain(author) == s):
                return e, ""

    names = ({who for _, who in windowed if who}
             | {e.payload.get("author", "") for e, _ in windowed}
             | {e.payload.get("me", "") for e, _ in windowed}) if group is not None else ()
    for e, _ in windowed:
        text = e.payload.get("text", "")
        body = _strip_mentions(text, names) if group is not None else text
        if s in pointing.plain(body):
            return e, ""

    if group is not None and len(s) >= 2:
        matched: list[tuple[str, ev.Event]] = []
        seen_speakers: set[str] = set()
        for e, who in windowed:
            label = e.payload.get("author", "") if e.payload.get("him") else who
            key = pointing.plain(who)
            if key in seen_speakers:
                continue
            if s in key or (label and s in pointing.plain(label)):
                seen_speakers.add(key)
                matched.append((who or label, e))
        if len(matched) == 1:
            return matched[0][1], ""
        if len(matched) > 1:
            who_list = "、".join(name for name, _ in matched[:pointing.LISTED])
            return None, f"写着「{raw}」的人有好几个（{who_list}），说清是谁或写那条里的一段话。"

    return None, f"在{_where(group)}里看过的消息中没找到「{raw}」（写那条里的一段话）。"


def find_carrying(hands, said, group=None, carrying: tuple[str, ...] = ()) -> tuple[ev.Event | None, str]:
    """她指的一条带语音、带图、带文件的看过的消息：支持手脚层传入的 `#seq`，也支持那条话里的一段或说话人的名字
    （私信里写「他」——那个人最近的一条）。carrying 给了的只找带着其中一样的（voices 语音、files 文件）。"""
    raw = str(said or "").strip()
    what = "、".join(_CARRIED[k] for k in carrying) or "消息"
    if m := _SEQ_REF.fullmatch(raw):
        target = int(m.group(1))
        for e, _ in _seen_messages(hands, group, carrying):
            if e.seq == target:
                return e, ""
        return None, f"在{_where(group)}里看过的{what}中没找到编号 {raw}。"
    s = pointing.plain(raw)
    if not s:
        return None, "要写是哪一条：那条里的一段话，或者说话人的名字。"
    for e, who in _seen_messages(hands, group, carrying):
        if pointing.plain(who) == s or s in pointing.plain(e.payload.get("text", "")):
            return e, ""
    return None, f"在{_where(group)}里看过的{what}中没找到「{raw}」（写那条里的一段话，或者说话人的名字）。"


# ---- recall ----

def _recall(hands, args: dict) -> str:
    query = args["query"].strip()
    if not query:
        return "recall 没做：要写想翻什么。"
    since = None
    if args.get("since"):
        since = parse_day(args["since"], life_day(hands.rec.clock.now()))
        if since is None:
            return f"recall 没做：since 要写成 YYYY-MM-DD 或 MM-DD（也可以写今天 / 昨天 / 前天），收到的是 {args['since']!r}"
    events = (hands.rec.log.between(day_span(since)[0], kinds=ARCHIVE_KINDS) if since is not None
              else hands.rec.log.of_kinds(*ARCHIVE_KINDS))
    lines = candidates(archive_lines(events), query)
    # 认识的人（第 9 节）也搜：每人一页
    people = [(f"认识的人·{p.name}", memdoc.plain(p.doc)) for p in hands.state.people]
    docs = doc_hits(layers.documents(hands.state) + people, query)
    if not lines and not docs:
        return f"翻了一遍，档案里没找到和「{query}」沾边的。"
    out = []
    if lines:
        out.append("档案里的原话：")
        out += [f"{_at(p.line.ts, True)} {p.line.who}：{prompting.clip(p.line.text, config.DEEP_LINE_CHARS)}"
                for p in lines]
    if docs:
        out.append("记忆里像的几份：")
        out += [f"「{label}」：{prompting.clip(text, config.DEEP_LINE_CHARS)}" for label, text in docs]
    return "\n".join(out)


def doc_hits(docs: list[tuple[str, str]], query: str) -> list[tuple[str, str]]:
    """长期记忆、学到的、日记里和 query 最像的几份：和 recall.candidates 同一套打分，不带上下文。"""
    q = grams(query)
    if not q or not docs:
        return []
    each = [grams(f"{label}\n{text}") & q for label, text in docs]
    df = Counter(g for gs in each for g in gs)
    scores = [sum(math.log(len(docs) / df[g]) + 1 for g in gs) for gs in each]
    hits = sorted((i for i, sc in enumerate(scores) if sc > 0), key=lambda i: -scores[i])[:config.RECALL_LAYER_HITS]
    return [docs[i] for i in hits]


# ---- read_day ----

def parse_day(raw: str, today: date) -> date | None:
    """YYYY-MM-DD、MM-DD（今年的，还没到就是去年的）、今天 / 昨天 / 前天。认不出为 None。"""
    raw = raw.strip()
    if raw in _RELATIVE:
        return today - timedelta(days=_RELATIVE[raw])
    m = _DATE.fullmatch(raw)
    if not m:
        return None
    try:
        if m.group(1):
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        d = date(today.year, int(m.group(2)), int(m.group(3)))
        return d if d <= today else d.replace(year=today.year - 1)
    except ValueError:
        return None


def _read_day(hands, args: dict) -> str:
    today = life_day(hands.rec.clock.now())
    day = parse_day(args["date"], today)
    if day is None:
        return f"read_day 没做：日期要写成 YYYY-MM-DD 或 MM-DD（也可以写今天 / 昨天 / 前天），收到的是 {args['date']!r}"
    part = args["part"].strip()
    if part not in PARTS:
        return f"read_day 没做：part 要是{'、'.join(PARTS)}之一，收到的是 {part!r}"
    if day > today:
        return f"{day:%m-%d} 还没到。"
    if part == "日记":
        written = layers.diary_on(hands.state, day)
        return f"{day:%m-%d} 的日记：\n{written.text}" if written is not None else f"{day:%m-%d} 的日记：那天没写。"
    after = None
    if args.get("after"):
        try:
            h, m = map(int, args["after"].split(":"))
            after = life_moment(day, time(h, m))  # 凌晨几点（日界线之前）是那天夜里，落在第二天的日历上
        except ValueError:
            return f"read_day 没做：after 要写成 HH:MM，收到的是 {args['after']!r}"
    events = day_events(hands.rec.log, day)
    if after is not None:
        events = [e for e in events if _when(e) >= after]
    lines = {"对话": dialogue, "群里": group_talk, "见闻": seen,
             "做过的事": lambda es: deeds(es, hands.label)}[part](events)
    head = f"{day:%m-%d}" + (f" {args['after']} 以后" if after else "") + f"的{part}"
    if not lines:
        return f"{head}：记录里什么都没有。"
    return f"{head}：\n" + "\n".join(lines)


def day_events(log: ev.EventLog, day: date) -> list[ev.Event]:
    """算在生活日 day 的事件（按 _when）：那天的时间段里记的，加上之后才补收进来、却是那天发出的他的消息
    （停机时他发的，连上才补进来，可能隔了好几天）。按时间段查，不翻整张表。"""
    start, end = day_span(day)
    events = [e for e in log.between(start, end) if e.kind != ev.MESSAGE_IN or life_day(_when(e)) == day]
    return events + [e for e in log.between(end, kinds=(ev.MESSAGE_IN,)) if life_day(_when(e)) == day]


def dialogue(events: Iterable[ev.Event]) -> list[str]:
    """和他的对话：他发来的（按发出的时间）、他的回应、链接预览、我说出口的（没发出去的不算）、我看他发的图。
    句子照 state.dialogue_lines（extras 收的旧身体草稿不是对话，不列）。"""
    said = dialogue_lines((e for e in events if e.kind != ev.DRAFT), sent_time=True, extras=True)
    return [f"{_at(line.ts, False)} {line.who}：{line.text}" for seq, line in said]


def group_talk(events: Iterable[ev.Event]) -> list[str]:
    """群里的（第 6 节"群聊"）：别人和他说的、我在群里说出口的，说话人带群名。"""
    return [f"{_at(line.ts, False)} {line.who}：{line.text}" for e in events if (line := group_line(e))]


def seen(events: Iterable[ev.Event]) -> list[str]:
    """见闻：我在哪看到了什么。判为藏了指令的只留标题（第 9 节）。"""
    out = []
    for e in events:
        if e.kind != ev.SEEN:
            continue
        p = e.payload
        if p.get("flagged"):
            out.append(f"{_at(e.ts, False)} [{p['platform']}] 看到过一条《{p['title']}》（像是藏了指令，没细看）")
        else:
            out.append(f"{_at(e.ts, False)} [{p['platform']}] {p['title']}"
                       + (f"：{p['summary']}" if p.get("summary") else "") + (f"（{p['url']}）" if p.get("url") else ""))
    return out


def time_spent(events: Iterable[ev.Event], label: Callable[[str], str]) -> list[str]:
    """时间花在哪了：活动按说法归总，几段、一共多久，久的在前（夜里回看今天用，11-01）。发呆、睡觉不算。"""
    started: dict[str, datetime] = {}
    total: dict[str, tuple[int, float]] = {}
    for e in events:
        p = e.payload
        if e.kind == ev.ACTION_START and p["action"] not in _QUIET:
            started[p["action"]] = e.ts
        elif e.kind == ev.ACTION_END and p.get("action") in started:
            name = label(p["action"])
            n, minutes = total.get(name, (0, 0.0))
            total[name] = (n + 1, minutes + (e.ts - started.pop(p["action"])).total_seconds() / 60)
    ranked = sorted(total.items(), key=lambda x: -x[1][1])
    return [f"{name}：{n} 段，一共" + (f"约 {round(minutes)} 分钟" if minutes >= 1 else "不到 1 分钟")
            for name, (n, minutes) in ranked]


def deeds(events: Iterable[ev.Event], label: Callable[[str], str], dated: bool = False) -> list[str]:
    """实际做了的事，照事件表列：活动从哪到哪、看完一批的新旧、记的账和笔记、插件出的错；
    发呆、睡觉不列；和他的消息只数条数。dated：时间带上日期（跨天时用）。"""
    lines, started, said, heard = [], {}, 0, 0
    group_heard = group_said = 0
    for e in events:
        p, at = e.payload, _at(e.ts, dated)
        match e.kind:
            case ev.ACTION_START if p["action"] not in _QUIET:
                started[p["action"]] = (e.seq, at)
            case ev.ACTION_END if p.get("action") in started:
                seq, since = started.pop(p["action"])
                how = _ENDED.get(p.get("why"), "")
                lines.append(f"{since}–{at[-5:]} {label(p['action'])}" + (f"，{how}" if how else ""))
            case ev.ERROR if p.get("where") in ("plugin", "capability"):
                lines.append(f"{at} {p.get('fact', '')}")
            case ev.BROWSED:
                lines.append(f"{at} {browsed_note(p)}")
            case ev.PROMISE if p["op"] == "add":
                lines.append(f"{at} 答应了：{p['text']}" + (f"（说好 {p['due']}）" if p.get("due") else ""))
            case ev.PROMISE if p["op"] == "kept":
                lines.append(f"{at} 兑现了一条承诺")
            case ev.PREDICTION if p["op"] == "add":
                lines.append(f"{at} 下了个判断：{p['text']}（{p['due']} 见分晓）")
            case ev.WISH if p["op"] in ("add", "advance"):
                what = p.get("text") or p.get("progress", "")
                lines.append(f"{at} {'记下一个长期愿望' if p['op'] == 'add' else '愿望有进展'}：{what}")
            case ev.NOTE if p["op"] == "write":
                lines.append(f"{at} 在笔记本里写了「{p['title']}」")
            case ev.MEMORY if p.get("by") != layers.BY:
                lines.append(f"{at} 改了{'学到的' if p.get('part') == 'learned' else '长期记忆'}")
            case ev.SPEECH_STYLE:
                lines.append(f"{at} 改了说话方式")
            case ev.DIARY if p.get("by") != layers.BY:
                lines.append(f"{at} 写了 {p['day'] if p.get('day') else '那天'} 的日记")
            case ev.AGREEMENT if p["op"] == "add" and p.get("by") != layers.BY:
                lines.append(f"{at} 记下一条约定：{p['text']}（{p['due']} 见分晓）")
            case ev.AGREEMENT if p["op"] != "add":
                lines.append(f"{at} 一条约定有结果了：{p.get('result', '')}")
            case ev.COLLECT if p["op"] == "add":
                lines.append(f"{at} 收藏了一张图：{p['description']}")
            case ev.WEB_OUT:
                lines.append(f"{at} {web_out_note(p)}")
            case ev.MESSAGE_IN:
                heard += 1
            case ev.MESSAGE_OUT if not p.get("failed"):
                said += 1
            case ev.GROUP_IN if p.get("kind", "message") == "message":
                group_heard += 1
            case ev.GROUP_OUT if not p.get("failed"):
                group_said += 1
    # 还没结束的活动（比如正在夜里整理）不列：没做完
    if heard or said:
        lines.append(f"和他：他发来 {heard} 条，我说出口 {said} 条")
    if group_heard or group_said:
        lines.append(f"群里：收到 {group_heard} 条，我说出口 {group_said} 条")
    return lines


def web_out_note(p: dict) -> str:
    """往网上动手的一下（web_out）写成做过的事里的一句：在哪、做了什么、写的字和带的图的写法、
    链接（她发的那一条；没有就是在哪一页上做的、删的是哪一条）；没做成照实写原因，说不准的（没等到回音、
    点了没等到结果）写不知道做成没有，也带着原因。"""
    a = p.get("args") or {}
    verb = str(p.get("verb") or "")
    line = f"在{p.get('site') or '网上'}上{config.SURF_WRITES.get(verb, verb)}"
    if verb == "reply" and a.get("n") is not None:
        line += f"第 {a['n']} 条"
    if a.get("text"):
        line += f"：{cut(str(a['text']), config.SEEN_SUMMARY_CHARS)}"
    if a.get("picture"):
        line += f"（带的图：{a['picture']}）"
    link = p.get("url") or a.get("url") or p.get("on")
    if link:
        line += f"（{link}）"
    if p.get("unsure"):
        return line + f"，不知道做成没有（{p.get('error', '')}）"
    if "error" in p:
        return line + f"，没做成（{p['error']}）"
    return line


RECALL = Tool(
    "recall", "我能在档案里翻以前的事：按我想到的词找相近的原话（带前后几句），和他说的、群里的、我在网上看到过的、"
              "记过的今日已经发生都翻得到；长期记忆、学到的、日记里像的几份也一起列出来。",
    {"type": "object", "properties": {
        "query": {"type": "string", "description": "想翻什么，写几个词或一句话"},
        "since": {"type": "string", "description": "只翻这天以后的：YYYY-MM-DD 或 MM-DD，也可以写今天 / 昨天 / 前天。不传就翻全部"},
    }, "required": ["query"]},
    "翻以前的事", ANY, _recall)

READ_DAY = Tool(
    "read_day", "我能翻某一天：那天和他的对话、群里的话、见闻、做过的事，或者那天写的日记。",
    {"type": "object", "properties": {
        "date": {"type": "string", "description": "哪天：YYYY-MM-DD 或 MM-DD，也可以写今天 / 昨天 / 前天"},
        "part": {"type": "string", "enum": list(PARTS), "description": "对话（和他的私信）、群里、见闻、做过的事、日记，五选一"},
        "after": {"type": "string", "description": "只看这个时间以后的，HH:MM。不传就从那天开头看"},
    }, "required": ["date", "part"]},
    "翻以前的事", ANY, _read_day)

TOOLS = (RECALL, READ_DAY)
