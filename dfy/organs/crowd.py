"""群：它进的那些群（第 6 节"群聊"）。

群信箱和状态在 dfy/groups.py，她的工具（look_at_group、say_in）在 dfy/tools/groups.py。这里是感官那一半：到了的记成
group_in；@ 了她、回她的话、戳她就震；别的带着近期上下文（含她自己的发言）让 JEV 判有没有人在跟她说话（这是群的门）：
平时闲着时隔一阵判一次，正在那个群里聊时短等 GROUP_CHAT_SETTLE 合成一次判。
"""

from datetime import datetime

from .. import config, memdoc, prompting
from .. import events as ev
from ..core import feel as feelmod
from ..groups import (NO_WORDS, buzzes as group_buzzes, context_line, event_time, is_chat_event,
                      label as group_label, payload as group_payload, who as group_who)
from ..kernel.stimuli import Level
from ..speech import stamp
from ..state import chatting as group_chatting, quoted, unread as group_unread
from ..tools import cut
from ..tools import groups as grouptools
from . import Organ


class Crowd(Organ):
    name = "群"

    def reset(self) -> None:
        self._people_shown: set[tuple[str, int]] = set()  # 这一段会话里已经递过的认识的人那几页：（用户 ID，那一版的 seq）

    def tools(self) -> tuple:
        """进过群（档案里有群消息）才有：看群、在群里说话。"""
        return grouptools.TOOLS if self.state.groups else ()

    def sense(self, now: datetime) -> None:
        self._record_groups(now)
        self._judge_groups(now)

    def shutdown(self, now: datetime) -> None:
        self._record_groups(now, shutdown=True)  # 信箱只在内存里：到了还没记的先落盘

    def next_at(self) -> datetime | None:
        """信箱里下一条几点到；加上各群下一次该判的时间（正在聊走短防抖，平时闲着走间隔判）。"""
        now = self.clock.now()
        due = [t for t in [self.core.groups.next_at()] if t is not None]
        if self.senses.jev is not None:
            due += [t for g in self.state.groups if (t := self._judge_due(g, now)) is not None]
        return min(due) if due else None

    def _chat_pending(self, g, now: datetime) -> bool:
        """这条未判消息是在她正在这个群里聊（CHATTING_WITHIN）期间到达，且仍在本次聊的短防抖有效期内。"""
        return (g.pending_since is not None and group_chatting(g, g.pending_since)
                and (group_chatting(g, now) or now - g.pending_since < config.GROUP_JUDGE_SETTLE))

    def _record_groups(self, now: datetime, shutdown: bool = False) -> None:
        """群信箱里到了的记成 group_in（第 6 节"群聊"），不进未读，原文不读给她，要看她自己去看群。
        @ 了她、回她的话、戳她（硬规则，groups.buzzes）就震一下，只说哪个群、有人怎么叫到她（戳一戳说是谁戳的）。
        别的交给 JEV（_judge_groups）：正在这个群里聊（CHATTING_WITHIN 以内在这个群说过话、自己看过，或判出有人找她，
        state.chatting）时短等 GROUP_CHAT_SETTLE 合成一次判，判出来就震，"正在聊"也跟着续上；平时闲着时隔一阵判一批。
        睡着、病着不推（完整状态里说哪个群有几条没看）；别的时候震是普通的事：做事时排着，歇着叫她起来，整理时攒着。
        攒到 GROUP_REPORT_AT 的几个数时顺带说一声，不叫醒她（开了免打扰的不说）。"""
        for a in self.core.groups.take(now):
            before = next((g for g in self.state.groups if g.channel == a.channel), None)
            e = self.rec(ev.GROUP_IN, group_payload(a, shutdown) | self._quoted(a))
            if shutdown:
                continue
            p = e.payload
            g = next(g for g in self.state.groups if g.channel == a.channel)
            if not self.away():
                if how := group_buzzes(p):
                    # 戳一戳没有内容，是谁戳的就是全部；@她或回她的话附上发言人与过遮挡的正文（12-08），
                    # 不推进 group_read，想看前后文或细看图照旧调「群·看」
                    self.senses.group_rule(g.channel, e.seq, how)
                    if p.get("kind") == "poke":
                        text = f"手机震了。群「{g.name}」里{group_who(p)}{how}。"
                        cue = ""
                    else:
                        text = f"手机震了。群「{g.name}」里有人{how}。\n{self._buzz_line(g, p)}"
                        cue = prompting.clip(p.get("text", ""), config.DEEP_LINE_CHARS).strip()
                    self.offer(stamp(a.at, text), Level.PLAIN, "buzz", group=(g.name, g.channel), cue=cue)
            g = next(g for g in self.state.groups if g.channel == a.channel)
            before = group_unread(before, a.at)[0] if before is not None else 0
            crossed = [n for n in config.GROUP_REPORT_AT if before < n <= group_unread(g, a.at)[0]]
            if crossed and not g.muted:
                self.offer(stamp(a.at, f"群「{g.name}」攒了 {crossed[-1]} 条没看了。"), Level.ALONG)

    def _buzz_line(self, g, p: dict) -> str:
        """@她或回她的话：附上发言人与正文（非本人先过群聊遮挡检测，防注入；同 look_at_group）。"""
        said = prompting.clip(p.get("text", ""), config.DEEP_LINE_CHARS)
        line = f"{group_who(p)}：{said}{quoted(p.get('context', ''))}"
        if not p.get("him"):
            line += grouptools.warn(self.core, group_label(g.channel, g.name), line)
        return line

    def _quoted(self, a) -> dict:
        """引用的那条（reply_to）在同一个群的消息里找到了：{reply_seq: 它的编号}；没引用、找不到为空。
        引用的只有图、没有字的，context 里换成几点发的图，她才知道说的是哪一张。"""
        if not a.reply_to:
            return {}
        e = next((e for e in self.rec.log.latest(ev.GROUP_IN) if e.payload.get("channel") == a.channel
                  and e.payload.get("platform_id") == a.reply_to and e.payload.get("kind", "message") == "message"), None)
        if e is None:
            return {}
        out = {"reply_seq": e.seq}
        if n := len(e.payload.get("images") or ()):
            shown = f" {event_time(e).astimezone(config.LIFE_TZ):%H:%M} 发的{'一张' if n == 1 else f' {n} 张'}图片"
            out["context"] = a.context.replace(f"的消息：「{NO_WORDS}」", shown)
        return out

    def _judge_due(self, g, now: datetime) -> datetime | None:
        """一个群下一次该判的时间：正在这个群里聊时（只要没睡没病，即便开了免打扰或正跟他私聊）短等 GROUP_CHAT_SETTLE；
        平时闲着（core.free）且没开免打扰：最早那条没判的到了以后等 GROUP_JUDGE_SETTLE，和上一次判至少隔按体感放慢的 GROUP_JUDGE_GAP。"""
        if g.pending_since is None:
            return None
        if self._chat_pending(g, now):
            return None if self.away() else g.pending_since + config.GROUP_CHAT_SETTLE
        if g.muted or not self.core.free(now):
            return None
        due = g.pending_since + config.GROUP_JUDGE_SETTLE
        if g.judged_at is None:
            return due
        # 只读已记录的体感，不推进到 now，保持回放确定。
        low = feelmod.body_state(self.state.feel).low_level
        gap = config.GROUP_JUDGE_GAP * config.BODY_PACE_MULT.get(low, 1.0)
        return max(due, g.judged_at + gap)

    def _judge_groups(self, now: datetime) -> None:
        """到点的群判一次最近没判的那几条（JEV，第 8 节"直觉·群里"）。"""
        if self.senses.jev is None:
            return
        for g in self.state.groups:
            due = self._judge_due(g, now)
            if due is not None and due <= now:
                self._judge(g, now)

    def _judge_context(self, channel: str, first: ev.Event, last: ev.Event) -> tuple[list[str], list[str], str]:
        """组装给 JEV 的（上文、新消息、她刚说的话）。上文取距首条新消息 GROUP_JUDGE_CONTEXT_WINDOW 以内最多
        GROUP_JUDGE_CONTEXT 条（含她自己的发言/发图、戳人、别人戳她）；若防抖期间她插了话，照时序并进新消息；
        她刚说的话只认留在上述上下文里且在最后一条新消息之前的发言（被闲聊顶出窗口则按未发言判）。"""
        first_t, last_t = event_time(first), event_time(last)
        since = first.ts - config.GROUP_JUDGE_CONTEXT_WINDOW
        window = [
            e for e in self.rec.log.between(since, kinds=(ev.GROUP_IN, ev.GROUP_OUT, ev.POKED))
            if e.seq <= last.seq and is_chat_event(e, channel)
        ]
        before = [e for e in window if e.seq < first.seq
                  and first_t - event_time(e) <= config.GROUP_JUDGE_CONTEXT_WINDOW][-config.GROUP_JUDGE_CONTEXT:]
        fresh = [e for e in window if e.seq >= first.seq]
        her = next((e for e in reversed(before + [e for e in fresh if e.seq < last.seq])
                    if e.kind == ev.GROUP_OUT and last_t - event_time(e) <= config.GROUP_JUDGE_CONTEXT_WINDOW), None)
        her_last = (f"{event_time(her).astimezone(config.LIFE_TZ).strftime('%H:%M')} "
                    f"{cut(her.payload['text'], config.GROUP_JUDGE_CHARS)}") if her else ""
        return [context_line(e) for e in before], [context_line(e) for e in fresh], her_last

    def _judge(self, g, now: datetime) -> None:
        """问 JEV 这个群上次判过以后新来的那几条里有没有人在跟她说话、接她的话或说起她，很确定才震（同上只说来源）。"""
        fresh = [e for e in self.rec.log.of_kinds(ev.GROUP_IN, since=g.judged_upto)
                 if e.payload["channel"] == g.channel and e.payload.get("kind", "message") == "message"]
        if not fresh:
            self.senses.group_rule(g.channel, g.last_seq, "")  # 只有改了、删了的：不用判
            return
        recent = fresh[-config.GROUP_JUDGE_MESSAGES:]
        before_lines, fresh_lines, her_last = self._judge_context(g.channel, recent[0], recent[-1])
        felt = self.senses.group(g.channel, g.last_seq, g.me, fresh_lines,
                                 group_name=g.name, before=before_lines, her_last=her_last)
        if felt:
            self.offer(stamp(now, f"手机震了。群「{g.name}」里{felt}。"), Level.PLAIN, "buzz", group=(g.name, g.channel))

    def known(self, ids: list[str]) -> str:
        """这几个人里它认得的（第 9 节"认识的人"）：这一段会话里还没给过的那几页（改过的算新的一页）。没有为空。"""
        pages = []
        for pid in dict.fromkeys(ids):
            page = next((x for x in self.state.people if x.id == pid), None)
            if page is None or (pid, page.seq) in self._people_shown:
                continue
            self._people_shown.add((pid, page.seq))
            pages.append(f"「{page.name}」那一页：\n{memdoc.shown(page.doc)}")
        return "\n我认得：\n" + "\n".join(pages) if pages else ""

    def say_in(self, channel: str, name: str, parts: list[str], reply: str = "", at: dict | None = None) -> None:
        """在群里说的几段排进待发队列（say_in 工具调）；reply 是回的那条在聊天软件上的编号，
        at 是要 @ 的人（名字 → 号）。"""
        self.core.speech.start_group(channel, name, parts, reply=reply, at=at)

    def send_picture(self, channel: str, name: str, text: str, picture: dict) -> None:
        """一张图发到群里（show_picture / show_studio_picture 填了 group）：排在这一轮的话后面；群里记成 text。"""
        self.core.speech.start_group(channel, name, [text], picture)
