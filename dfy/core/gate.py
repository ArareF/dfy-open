"""放出去：她的话先过身体，再从客户端出去（框架图"身体管输入，也管她的话什么时候放出去"）。

复用 dfy/speech.py 的 Speech（排队、按先后发、回执、插话停住；器官调 speech.heard 时它交给这里），
这里只加框架要的三件事，都问判断接口（2 号判断点）：
- 旁白：正文里形状像旁白的段（整段括号、整段英文），问是不是写给自己的、思考里漏出来的；是就拦下不发，回执里照实说。
- 被插话：他在她说话时开口了，问他是不是在明确打断她；只有判为明确打断才先停下，
  把插话的内容和没说出来的几句一起交还给她；随口附和、搭话、拿不准或挂了都让她自然说完（12-03 翻转）。
- 重答：她想这一轮时又来了新的事，答完先问这段话说出去还接不接得上；接不上就先不发，
  把新来的和"刚才那几句还没说出口"一起给她重新答。刚才那几句留在记录里，新的往后加（守"只往后加"）。
按先后：前一句语音没合成好，后面的哪怕是文字也不先出去：待发队列按先后发，语音在真发那一刻念好才发（dfy/outbox.py）。
"""

from ..speech import Speech, aside_shaped, cut_markup, split, stamp
from .judge import Judge

# 拦下旁白时附带告诉她的一句：附带级，不叫她
ASIDE_NOTE = "「{}」没说出口，像是自言自语。"


class Gate:
    def __init__(self, rec, speech: Speech, judge: Judge):
        self.rec = rec
        self.speech = speech
        self.judge = judge
        speech.gate = self  # 器官调 speech.heard（他在她说话时开口了）就交到这里

    def stale(self, content: str, since: list[str]) -> bool:
        """她想这一轮时又来了 since 这几件：这段话说出去还接不接得上。没来新的就不问。接不上返回 True（先别发）。"""
        if not since or not split(content):
            return False
        return self.judge.reanswer(content, "\n".join(since))

    def unsent_note(self, content: str) -> str:
        """重答时交还给她的那一句：刚才写好的还没说出口。"""
        kept, _ = cut_markup(content)  # 混进话里的工具调用标记不当成她写好的话交还
        return stamp(self.rec.clock.now(), "刚才写好的这几句还没说出口，这期间又来了新的事："
                     + "".join(f"「{x}」" for x in split(kept)))

    def say(self, content: str, thought: str) -> tuple[list[str], list[str]]:
        """这一轮的正文交给 Speech 去说。像旁白的段先问判断接口，是就拦下。返回（排进去的，拦下的）。"""
        kept, dropped = [], []
        for part in split(content):
            if aside_shaped(part) and self.judge.aside(part, thought):
                dropped.append(part)
            else:
                kept.append(part)
        return self.speech.start("\n\n".join(kept) if dropped else content), dropped

    def aside_note(self, dropped: list[str]) -> str:
        """拦下旁白时附带告诉她的那一句（调用方按附带级排进队列）。"""
        return stamp(self.rec.clock.now(), ASIDE_NOTE.format("」「".join(dropped)))

    def heard(self, previews: list[str]) -> list[str]:
        """他在她说话时开口了（调用方已经收下）：只有判为明确打断才先停下，否则让她自然说完。返回停住的几句（没停为空）。"""
        rest = self.speech.rest_for_him()
        if not rest:
            return []
        if not self.judge.interrupt("\n".join(rest), "\n".join(previews), "\n".join(self.speech.said_so_far())):
            return []
        return self.speech.hold_rest({"by": "judge"})
