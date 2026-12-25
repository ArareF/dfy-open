"""判断接口（框架图"判断模型是公用的，只给判断，不写字"）。

一个口子：一道是非题，加几样短材料，只回"是"或"否"。
- 挂了、没接、熔断中、拿不准（把握不到 config.JEV_CONFIDENCE_FLOOR），一律按"否"走。11-17 他定：取更保守的那一边。
  所以每道题都问成让"否"落在更保守的那一边：照常说出去、被插话时默认让她说完（12-03 翻转）、不提醒、照常发、不算病。
- 每判一次记一条 SENSE（layer="judge"）：问的哪道题、谁判的、判成什么、没判成的原因。
- 底下复用 dfy/perception：先问 JEV，挂了退 DeepSeek 替身，连着失败就熔断一阵（Breaker、FallbackPerceiver）。
- 材料只给要紧的几样，每样截到 config.JUDGE_CLIP 字（不给整段会话）。

图上 1 到 4 号判断点：1 客户端（画面重要吗、人声是对她说的吗，客户端经身体去问，dfy/relay.py）、
2 放出去（重答、被插话接着说吗、思考里写好没说、旁白漏进正文）、3 眼睛耳朵（他说完了没有、群图分类）、4 感受（病了）。

判一次分两步：decide 只问、不写档案（替客户端问的那一半在通道的线程里调它）；Judge.ask 在主线程上问完就记。
带图的题交给能看图的判断者（Gemini Decision 2），它没有备用的模型，挂了照样按"否"。
"""

from dataclasses import dataclass

from .. import config
from .. import events as ev
from ..clock import Clock
from ..llm import InputBlockedError, LLMError
from ..perception import Answer, Breaker, FallbackPerceiver, Perceiver, Question

LAYER = "judge"


@dataclass(frozen=True)
class Ask:
    """一道有名字的是非题。key 记进 SENSE 的 question。floor：把握到多少才算"是"，不填是 JEV_CONFIDENCE_FLOOR。"""
    key: str
    question: Question
    floor: float | None = None


# 2 号：她写好一段话、还没说出去，这期间来了新的事。说出去还接得上吗。只问接不接得上，不问有没有更好的说法（11-16 他定）。
REANSWER = Ask("reanswer", Question(
    "noul",
    "她写好了\"要说的话\"，还没说出去；这期间又来了\"新来的\"。这段话现在说出去，是不是已经接不上了"
    "（答非所问、和新来的事对不上、说出去会让人莫名其妙）？只看接不接得上，不看有没有更好的说法；"
    "稍微旧一点但还说得通的，算接得上。",
    {"true": "接不上了，要重新答", "false": "还接得上，照常说"},
))

# 2 号：她说到一半他插话了，他是不是在明确打断她、需要她先停下（12-03 翻转：随口附和/搭话/拿不准都让她自然说完）。
INTERRUPT = Ask("interrupt", Question(
    "noul",
    "她正在说话，说到一半他插了一句（\"他插的话\"）。他是不是在明确打断她、需要她立刻停嘴别再把\"还没说的\"说下去？"
    "算打断（需要停嘴）：明确纠错、叫她停下（等等、别说了）、直接发问等她回答、或者彻底换了新话题。"
    "不算打断（让她自然说完）：随口附和（嗯、哦、是、哈哈、原来如此）、顺嘴接茬或感叹、一起看画面或吃东西时的随口吐槽或搭话。"
    "拿不准就不算打断。",
    {"true": "在明确打断，先停下不说了", "false": "不是在打断，接着说完"},
))

# 2 号：正文空着，思考里却写好了要对他说的话（11-04 线上撞到过：写好了话没说出去，以为回了）。
UNSAID = Ask("unsaid", Question(
    "noul",
    "下面是她这一轮的思考。说出去的只有正文，而这一轮她的正文是空的，什么也没说。"
    "思考里她是否打算现在就对他说点什么（已经写好了要说的句子，或决定回他、告诉他什么）？"
    "决定不回、留到以后再说、话是要用工具发到别处的、只是在想别的事，都不算。",
    {"true": "打算对他说话", "false": "没打算说"},
))

# 2 号：正文里一段像旁白的，是不是写给自己的、思考里漏出来的（是就不说出去；11-14 线上）。
ASIDE = Ask("aside", Question(
    "noul",
    "\"这一段\"出现在她要说出去的正文里，形状像旁白。它是不是写给她自己的话、或者思考里漏出来的半句"
    "（比如\"（先不回他）\"\"嗯，他应该是在开玩笑\"），而不是要说给他听的？拿不准就不算。",
    {"true": "是写给自己的，不该说出去", "false": "是说给他听的"},
))

# 3 号：他在聊天软件上一条条发，这一阵说完了没有（11-18 他定：说完了就给她，没说完等他停 config.DM_SETTLE 没新消息再给）。
FINISHED = Ask("finished", Question(
    "noul",
    "他在聊天软件上一条一条地给她发消息。\"他这阵发的\"是他刚发来、她还没看的几条（\"前面几句\"是之前的对话）。"
    "他这一阵的话说完了吗？话说到一半、刚起个头（\"我跟你说\"\"等下\"\"然后\"）、一句明显没写完，算没说完；"
    "一句完整的话、一个完整的问题、一声回应或一个表情，算说完了。拿不准就算没说完。",
    {"true": "说完了，现在给她看", "false": "还没说完，等他接着发"},
))

# 4 号：有一根指针到头了。她是不是已经没法靠自己把数拉回正常（11-18 他定：病了是靠自己的歇、睡、整理，
# 或几样搭着，已经恢复不到正常的数）。
SICK = Ask("sick", Question(
    "noul",
    "她身上有三根数：体力、精力（都是 50 最舒服，0 和 100 是两头）和脑子的余量（用光了要整理）。"
    "歇主要回体力，睡主要回精力，整理腾出脑子的余量。现在有一根到头了，身体要强制她歇、睡或整理（\"现在\"）；"
    "\"之前几次到头\"是最近几次身体强制她的时候、那时的数和结束时的数，新的在前。"
    "她是不是已经没法靠自己的歇、睡、整理，或几样搭着，把数拉回正常（大约 20 到 80 之间）？"
    "之前到头以后都回到了正常、隔了一阵才又到头的，不算；拿不准就不算。",
    {"true": "拉不回正常了，算病了", "false": "还能自己拉回来"},
))


# 1 号：客户端看到画面变化够大，问这一张值不值得送给她。从看摄像头时那道 WATCH_NEW 起步（11-13 拿 7 对
# 真画面比出来的：真有新内容 0.66～0.91，只是动了一下 0.16～0.20），加了最近几句对话（先照这个做：拿样本重新比）
IMPORTANT = Ask("important", Question(
    "noul",
    "第一张图是她上次看到的画面，第二张是现在的；文字里是他和她最近几句对话。一个只看过第一张、知道这几句对话的人，"
    "现在看第二张，会不会觉得画面里出现了之前没有的内容、值得她现在看一眼，而不只是同一个画面稍微动了一下？",
    {"true": "出现了新内容，值得她现在看", "false": "只是同一个画面稍微动了一下"},
), floor=config.WATCH_WORTH_FLOOR)  # 门槛照那道题比出来的（"是"的概率到 0.5，0.66 那一档要算）

# 1 号：客户端录到一段有人声的，问是不是在对她说（11-19 他定通话时默认只有他对她说话，判成"是"就算他说的）。
# 11-20 拿本机试跑真录到的比过：原来那版（拿不准就不算，门槛 0.7）他对她说的 11 段只判对三四段，
# 48 次对 25 次；照他的默认改成这版（只有明显不是的才不算、拿不准算是）对 42 次，门槛降到 0.6 对 45 次。
# 反例只有编的 5 条（电视、打电话、跟旁边的人说），都判"不是"；真反例攒到了再比。
# 11-23 拿线上两天的 159 次比过（他说的 123 段、只有视频或别人的 24 段，是谁按听写的字标的）：门槛 0.6 时他的话
# 有 18 段没给她，多半是答了"是"、把握差一点的；答"是"就算（门槛 0.5）剩 9 段，视频声当成他说的从 6 段到 7 段。
# 题目里已经写了"拿不准就算是"，门槛不再拦一道。把"自言自语也算、混着的也算"说得更重的一版问法试过：
# 他的话只丢 2 段，视频声放进来 14 段，没用。剩下丢的、放进来的多半是听写那一步标错了（他的话标成视频里的、
# 视频里的没标），这道题只看字，分不出。
# 11-28：耳朵写的男声女声常常不准，写错了这道题就当成别人在说话。
# 拿 11-21 起 578 次真判断里最难的 100 段比过（他的话 51 段、视频或别人的 49 段，每版判 4 遍）：原来这版他的话丢 76%、
# 视频放进来 6%；加上"男声女声不可靠"这句丢 39%、放进来 14%（自言自语的也救回不少）；说得更窄的一版
# 丢 53%、放进来 12%。他定用加的这句（公开版删了这句里的一个例子，删后没重新比过）
TO_HER = Ask("to_her", Question(
    "noul",
    "\"听写\"是他那边的客户端在通话里录到、听写出来的一段（标着（电视或视频里）的是电视、视频放出来的），"
    "\"听起来\"是这段声音听起来是什么，\"最近几句对话\"是他和她刚才说的话。通话时默认只有他在跟前，他出声说的话就是对她说的"
    "（跟她说、问她、叫她、回她、试她听不听得见、自言自语说给她听都算）。"
    "\"听起来\"里说是男声还是女声不可靠，不能凭这个就认定是别人在说话。这段是不是他对她说的？"
    "只有明显不是的才不算：标着（电视或视频里）的、听得出是别人在说话或者他在跟别人说（打电话、跟旁边的人说话）、"
    "听写里只有杂音没有话。拿不准就算是。",
    {"true": "他在对她说话", "false": "不是对她说的"},
), floor=config.TO_HER_FLOOR)


# 群里的图先分类再看（11-28 他定）：按这张图在这段聊天里起的作用分四类，话题、分享扫一眼（话题 12-05 以前细看）、表情和擦边不看
# （dfy/tools/groups.py）。带图问 JEV（seer，实验功能），它看不了图的替身不接；挂了、没判成按"分享"扫一眼。
# 11-28 拿线上 40 张群图试过两轮（第一轮只问"值不值得细看"，没顾到聊天，照片截图全判成看），这一版他看过说大差不差
TOPIC, SHARE, EMOTE, SPICY = "topic", "share", "emote", "spicy"
GROUP_PICTURE = Ask("group_picture", Question(
    "choice",
    "这是一个群聊里有人发的一张图。文字里是这张图前面几句群聊、发图的人和配的话。她也在这个群里，正在往下刷聊天。"
    "先看前面几句在聊什么，再看这张图是不是在接这些话：按它在这段聊天里起的作用，它是哪一类？",
    {EMOTE: "表情包、反应图、动图表情：用来表达情绪或语气，扫一眼就懂",
     SPICY: "福利图、擦边的 cos 照或插画：主要是在看身体",
     TOPIC: "接着前面几句在聊的事：截图、照片、游戏画面等，不看清内容就接不上这段聊天",
     SHARE: "随手发的照片、截图、梗图、游戏画面，和前面几句没有直接关系"},
))
# 不看的那两类，她那一行看到的（dfy/tools/groups.py 的 seen_text、翻档案时的那一句）
SKIPPED = {EMOTE: "（是个表情）", SPICY: "（是张擦边图）"}

@dataclass(frozen=True)
class Verdict:
    """判一次的结果。yes 已经按规矩折过：挂了、没接、拿不准都是 False。"""
    yes: bool
    by: str | None = None  # 谁判的；没判成为 None
    answer: Answer | None = None
    error: str = ""

    def payload(self, ask: Ask) -> dict:
        """记进 SENSE（替客户端问的记进 RELAY）的那几项。"""
        out: dict = {"question": ask.key, "by": self.by, "yes": self.yes}
        if self.answer is not None:
            out |= {"value": self.answer.value, "confidence": round(self.answer.confidence, 3)}
        if self.error:
            out["error"] = self.error
        return out


def decide(perceiver: Perceiver | None, ask: Ask, material) -> Verdict:
    """问一道题，不写档案。material：只有字的是 {名字: 字}（每样截到 JUDGE_CLIP）；带图的是一串内容块
    （{"type": "text" / "image", ...}，交给能看图的判断者）。"""
    if isinstance(material, dict):
        material = {k: _clip(v) for k, v in material.items()}
    if perceiver is None:
        return Verdict(False, error="没接")
    try:
        answers = perceiver.ask(material, {ask.key: ask.question})
    except (LLMError, KeyError) as e:
        return Verdict(False, error=str(e)[:200] or type(e).__name__)
    by = getattr(perceiver, "last_used", perceiver.name)
    a = answers.get(ask.key)
    if a is None:
        return Verdict(False, by, error="缺少回答")
    sure = a.confidence >= ask.floor if ask.floor is not None else a.sure
    return Verdict(a.value is True and sure, by, a)


class Judge:
    """判断接口。perceiver 为 None 就是没接：每道题都按"否"，照样记一条 SENSE（原因写"没接"）。
    seer：带图的题交给谁（JEV，和 perceiver 共用熔断，没有替身）；没接就按没判成。"""

    def __init__(self, rec, perceiver: Perceiver | None, seer: Perceiver | None = None):
        self.rec = rec
        self.perceiver = perceiver
        self.seer = seer

    @classmethod
    def build(cls, rec, clock: Clock, jev: Perceiver | None, backup: Perceiver | None) -> "Judge":
        """两家各套熔断，JEV 挂了退替身并记一笔（rec.perceiver_switch）。"""
        jev = Breaker(jev, clock) if jev is not None else None
        backup = Breaker(backup, clock) if backup is not None else None
        if jev is not None and backup is not None:
            return cls(rec, FallbackPerceiver(jev, backup, rec.perceiver_switch))
        return cls(rec, jev or backup)

    def ask(self, ask: Ask, material: dict[str, str]) -> bool:
        v = decide(self.perceiver, ask, material)
        self.rec(ev.SENSE, {"layer": LAYER} | v.payload(ask))
        return v.yes

    # ---- 各处用的几道题 ----

    def reanswer(self, draft: str, since: str) -> bool:
        return self.ask(REANSWER, {"要说的话": draft, "新来的": since})

    def interrupt(self, unsaid: str, heard: str, said: str = "") -> bool:
        return self.ask(INTERRUPT, {"已经说出口的": said or "（还没说）", "还没说的": unsaid, "他插的话": heard})

    def unsaid(self, thought: str) -> bool:
        return self.ask(UNSAID, {"她这一轮的思考": _tail(thought)})

    def aside(self, part: str, thought: str) -> bool:
        return self.ask(ASIDE, {"这一段": part, "她这一轮的思考": _tail(thought) if thought.strip() else "（没有思考）"})

    def finished(self, new: str, before: str = "") -> bool:
        return self.ask(FINISHED, {"他这阵发的": new, "前面几句": _tail(before) if before else "（没有）"})

    def sick(self, now: str, before: str) -> bool:
        return self.ask(SICK, {"现在": now, "之前几次到头": before})

    def group_picture(self, text: str, url: str) -> str:
        """群里的一张图是哪一类（GROUP_PICTURE）。text 是前面几句群聊、发图的人、配的话，url 是 images.judge_url 转好的。
        seer 是 Gemini Decision 2 时发内容块（遇到 InputBlockedError 直接按 SPICY 跳过，不降级 SHARE）；
        否则沿用 JEV 格式。没接、挂了、没判成按 SHARE（扫一眼：省钱，她也知道大概是什么）。记一条 SENSE。"""
        if self.seer is None:
            v = Verdict(False, error="没接")
            self.rec(ev.SENSE, {"layer": LAYER} | v.payload(GROUP_PICTURE))
            return SHARE
        material = _group_picture_material(self.seer, text, url)
        try:
            answers = self.seer.ask(material, {GROUP_PICTURE.key: GROUP_PICTURE.question})
        except InputBlockedError as e:
            by = getattr(self.seer, "last_used", self.seer.name)
            v = Verdict(False, by, Answer(SPICY, 1.0), error=f"安全拦截按擦边跳过：{str(e)[:160]}")
            self.rec(ev.SENSE, {"layer": LAYER} | v.payload(GROUP_PICTURE))
            return SPICY
        except (LLMError, KeyError) as e:
            v = Verdict(False, error=str(e)[:200] or type(e).__name__)
            self.rec(ev.SENSE, {"layer": LAYER} | v.payload(GROUP_PICTURE))
            return SHARE
        by = getattr(self.seer, "last_used", self.seer.name)
        a = answers.get(GROUP_PICTURE.key)
        if a is None:
            v = Verdict(False, by, error="缺少回答")
            self.rec(ev.SENSE, {"layer": LAYER} | v.payload(GROUP_PICTURE))
            return SHARE
        v = Verdict(a.value is True and a.sure, by, a)
        self.rec(ev.SENSE, {"layer": LAYER} | v.payload(GROUP_PICTURE))
        return a.value


def _group_picture_material(seer: Perceiver, text: str, url: str) -> list:
    """按看图判断者的格式拼群图材料：Gemini Decision 2 用标准内容块，JEV 用 image_url。"""
    if getattr(seer, "name", None) == "gemini-decision" and url.startswith("data:") and ";base64," in url:
        head, b64 = url.split(";base64,", 1)
        mime = head[len("data:"):] or "image/jpeg"
        return [
            {"type": "text", "text": text},
            {"type": "image", "mime_type": mime, "data": b64, "resolution": config.WATCH_WORTH_RESOLUTION},
        ]
    return [text, {"type": "image_url", "image_url": {"url": url}}]


def _clip(text) -> str:
    text = str(text)
    return text if len(text) <= config.JUDGE_CLIP else text[:config.JUDGE_CLIP] + "…"


def _tail(text: str) -> str:
    """思考长的时候要紧的在后面：留最后那一截。"""
    return text if len(text) <= config.JUDGE_CLIP else "…" + text[-(config.JUDGE_CLIP - 1):]
