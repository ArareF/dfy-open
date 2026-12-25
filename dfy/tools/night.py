"""整理时回看用的材料（设计文档第 4、9 节）：大睡醒来前那次整理（dfy/core/life.py 的 _tidy_text）给她的。

上次整理以后做过的事（从事件表照实列；白天整理过，就是今日已经发生的条目、白天删掉的条目和理由，加上最近一次记下以后做过的事）、
和他的全部对话、群里参与的、时间花在哪了、到期的约定、留到整理时落定的、带着多少、收藏夹、一块早些时候记下的「学到的」。
"""

from datetime import date, datetime

from .. import config, layers, memdoc, memview, prompting
from .. import events as ev
from .rest import items_text
from ..groups import joined
from .archive import deeds, dialogue, time_spent
from .time import life_day


DIALOGUE = (ev.MESSAGE_IN, ev.MESSAGE_OUT, ev.REACTION_IN, ev.MEDIA_IN, ev.LOOK)  # 对话里要的几种（archive.dialogue）


def carried(s, today: str, *, today_date: date | None = None) -> str:
    """带着多少：长期记忆、学到的各几条，其中今天加的几条。只陈述，放不放下由她（11-13）。
    给了 today_date，学到的有沉在后面的就分开报眼前几条、后面几条（分法同系统提示，dfy/memview.py）。"""
    def one(name: str, doc, deep: int = 0) -> str:
        items = doc.items if doc is not None else ()
        new = sum(1 for x in items if x.at == today)
        if deep:
            return (f"{name} {len(items)} 条（眼前 {len(items) - deep} 条，沉在后面 {deep} 条"
                    + (f"，今天加了 {new} 条" if new else "") + "）")
        return f"{name} {len(items)} 条" + (f"（今天加了 {new} 条）" if new else "")
    deep = 0
    if today_date is not None:
        deep = len(memview.partition(s.learned, today_date).deep)
    return f"带着的：{one('长期记忆', s.longterm)}，{one('学到的', s.learned, deep)}。"


def sunk_review_text(s, today_date: date) -> str:
    """每次大睡整理轮流翻出「学到的」里一块早些时候记下的原文，让她自己决定合不合并、挪不挪节或放下；
    沉底满 MEMORY_CLUSTER_MIN 的小节各自成组，其余零散沉底合为一组一并轮换。没有沉底为空。"""
    if s.learned is None:
        return ""
    view = memview.partition(s.learned, today_date)
    if not view.deep:
        return ""
    groups: list[tuple[str, list[memdoc.Item]]] = []
    scattered: list[memdoc.Item] = []
    for sec in s.learned.sections:
        sunk = [x for x in view.deep if x.section == sec]
        if not sunk:
            continue
        if len(sunk) >= config.MEMORY_CLUSTER_MIN:
            groups.append((sec.lstrip("#").strip() or "未分类", sunk))
        else:
            scattered.extend(sunk)
    if scattered:
        groups.append(("零散几块", scattered))
    if not groups:
        return ""
    title, items = groups[today_date.toordinal() % len(groups)]
    body = "\n".join(x.text + memdoc.dated(x) for x in items)
    return (f"\n\n这次大睡顺手翻出一块早些时候记下的「学到的」（{title}，一共 {len(items)} 条；"
            f"眼前那些你已经带着了）。有重复、过时或放错地方的可以用 note 合并、挪地方或放下，不想动就留着：\n{body}")


def later_text(tonight) -> str:
    """平时或上次大睡留到这次大睡整理的那几条：一条条摆出来，她照着用 note 再记一次就落定，或者改主意。没有为空。"""
    if not tonight:
        return ""
    import json
    lines = []
    for x in tonight:
        tag = "（上次大睡留下的新念头，现在还认可直接落定）" if x.get("ready") else ""
        lines.append(f"- {x['about']}{tag}：{json.dumps(x['args'], ensure_ascii=False)}")
    return ("白天想改、留到现在落定的。还想这么改就用 note 定下来；改主意了就不记，或者换个改法：\n"
            + "\n".join(lines) + "\n\n")



def material(hands, now: datetime, when: str = "整理时") -> dict[str, str]:
    """回看用的材料：今日已经发生的条目和白天删掉的、那之后做过的事、
    上次整理以后和他的全部对话、群里参与的、时间花在哪了、到期的约定、留到整理时落定的、带着多少、收藏夹、一块早些时候记下的「学到的」。
    白天记过今日已经发生（when：什么时候记的）：做过的事从最近一次记下的那条往后列；没记过就照旧列上次整理以后的全部。
    太多只留最近的。"""
    s = hands.state
    since, written = s.memory_tidied_seq, ""
    if s.today_at is not None:
        since = s.today_upto
        written = f"今日已经发生（{when}一条条记的）：\n{items_text(s.today) or '（都删了）'}\n\n"
        if s.today_dropped:
            written += "白天删掉的（和当时写的理由）：\n" + "\n".join(
                f"{items_text((x,))}——删掉：{why}" for x, why in s.today_dropped) + "\n\n"
    lines = deeds(hands.rec.log.since(since), hands.label, dated=True)
    shown = prompting.latest(lines, config.NIGHT_FACTS_LINES)
    # 回看今天的材料（11-01）：上次整理以后和他的全部对话（两边都有，改说话方式、人格时能引原话），时间花在哪了
    day = list(hands.rec.log.of_kinds(*DIALOGUE, since=s.memory_tidied_seq))
    talk = prompting.latest(dialogue(day), config.NIGHT_DIALOGUE_LINES)
    spent = time_spent(hands.rec.log.of_kinds(ev.ACTION_START, ev.ACTION_END, since=s.memory_tidied_seq), hands.label)
    collection = ""
    if "collection_list" in {t.name for t in hands.toolbox.tools()}:
        n = len(s.collection)
        collection = (f"收藏夹满了（{n} 张），收不进新的。" if n >= config.COLLECTION_MAX
                      else f"收藏夹里有 {n} 张（最多 {config.COLLECTION_MAX} 张）。")
    return {"today": written, "since": "那之后" if written else "上次整理以后", "deeds": prompting.bullets(shown),
            "due": prompting.bullets(layers.due(s, life_day(now))), "collection": collection,
            "talk": "\n".join(talk) or "（今天没和他说过话）", "groups": _groups(hands, s.memory_tidied_seq),
            "spent": prompting.bullets(spent), "later": later_text(s.tonight),
            "carried": carried(s, f"{now.astimezone(config.LIFE_TZ):%m-%d}", today_date=life_day(now)),
            "clusters": sunk_review_text(s, life_day(now))}



def _groups(hands, since: int) -> str:
    """群里参与过的那几段（第 6 节"群聊"）：它说的、冲着它的、聊着时读给它的；其余每个群只报条数。
    没进过群为空。"""
    lines, rest = joined(hands.rec.log.of_kinds(ev.GROUP_IN, ev.GROUP_OUT, ev.GROUP_READ, ev.GROUP_LOOK, ev.UNSENT,
                                                   ev.POKED, since=since))
    if not lines and not rest:
        return ""
    said = prompting.latest([f"{line.ts.astimezone(config.LIFE_TZ):%H:%M} {line.who}：{line.text}"
                             for seq, line in lines], config.NIGHT_GROUP_LINES)
    others = "；".join(f"「{name}」{n} 条" for name, n in rest.items())
    out = "\n\n今天在群里参与的（你说的、冲着你的、聊着时读到的）：\n" + ("\n".join(said) or "（没有）")
    if others:
        out += f"\n群里其余没参与的：{others}。想看用 recall 填 date，part 写\"群里\"。"
    if "revise" in {t.name for t in hands.toolbox.tools()}:
        out += "\n群里的人，对谁有了印象可以用 note 记一页（what 写认识的人，with 里 who 写这个人），记的是你眼里的这个人，不是关于他的事。"
    return out
