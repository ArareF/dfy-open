"""替客户端问（图在 docs/新框架/客户端交互.html）。

客户端挑画面、挑声音时要的判断和写字，经身体转，钥匙不出服务器：
- 判断两道题：画面重要吗（带图，问能看图的判断者 Gemini Decision 2，没有备用的模型）、
  这段人声是对她说的吗（只有字，依次问 Gemini Decision 2、JEV、DeepSeek）。都挂了、没接、拿不准按"否"（dfy/core/judge.py）。
- 写字两样：一张画面写成一两句（先请 Claude Haiku，Claude 当月额度用完、拒答、出错就交给 DeepSeek flash；
  11-20 拿试跑的真画面比过：同样写得好，Haiku 从会过期的额度里出），一段声音写成听写和"听起来是什么"（dfy/ear.py）：
  麦克风先在本地检测人声（dfy/vad.py），没听到人声就不交出去。通过检测的麦克风声音和电脑声音
  都先交给 OpenRouter 上的 EAR_CHEAP_MODEL，没成再交给 Gemini。
  旧客户端没说是哪一路的，照原来全交给 Gemini。

在通道的线程里做（dfy/pet.py 的 _ask）。档案只能由主线程写，所以这里的模型客户端是单独一套：调一次不写档案，
调用记录收进这一次自己的列表（Calls）；熔断也单独一份，不和主线程的共用。答案当场交回给客户端，
结果和花费装成一条 RELAY 信号交给主线程记（算进今天的钱，Claude 的也算进当月额度，按当前规则不扣精力）。
回放按记下的事件喂回去，不再问模型。
"""

import base64
import logging
import threading
from collections.abc import Callable
from contextlib import contextmanager

from . import config, prompting
from .clock import Clock
from .core.judge import IMPORTANT, TO_HER, Ask, _tail, decide
from .ear import EarError
from .llm import LLMError
from .perception import Breaker, Perceiver, chain_perceivers

log = logging.getLogger(__name__)
PICTURE_SYSTEM = "用简体中文回答。"

QUESTIONS: dict[str, Ask] = {"important": IMPORTANT, "to_her": TO_HER}
WRITES = ("write_picture", "write_sound")
KINDS = (*QUESTIONS, *WRITES)
ROOM, COMPUTER = config.PET_SOUND_FROM


class Calls:
    """模型客户端的 on_call：调一次不写档案，记录收进当前线程正在收的那个列表（collect 里），几个线程互不相干。"""

    def __init__(self):
        self._local = threading.local()

    def __call__(self, record: dict) -> None:
        got = getattr(self._local, "got", None)
        if got is not None:
            got.append(record)

    @contextmanager
    def collect(self):
        self._local.got = got = []
        try:
            yield got
        finally:
            self._local.got = None


class Relay:
    """带图的题只问 seer，只看字的题依次问 seer、jev、backup。ear（Gemini）、cheap_ear（OpenRouter）写声音。
    writer（Claude）、flash（DeepSeek）：写画面。哪样为 None 就是没接。这几样底下的模型客户端（两只耳朵也是），
    on_call 都要接 calls（不写档案），花费照调用记录算。vad：麦克风录的一段有没有人声（dfy/vad.py），None 是不听、都交给耳朵。
    claude_allowed：这会儿还能不能花 Claude 的额度（身体按当月花费答，同看图；不接身体时一直能）。"""

    def __init__(self, clock: Clock, calls: Calls, *, jev: Perceiver | None = None, backup: Perceiver | None = None,
                 seer: Perceiver | None = None, ear=None, cheap_ear=None, vad: Callable[[bytes], bool] | None = None,
                 writer=None, flash=None):
        self.calls = calls
        self._jev = Breaker(jev, clock) if jev is not None else None
        self._backup = Breaker(backup, clock) if backup is not None else None
        self._seer = Breaker(seer, clock) if seer is not None else None
        self._ear = ear
        self._cheap_ear = cheap_ear
        self._vad = vad
        self._writer = writer
        self._flash = flash
        self.claude_allowed: Callable[[], bool] = lambda: True

    @property
    def sees(self) -> bool:
        """接了判画面（带图的题）和写字：没有这两样，通话里一份都送不来（看、听都开不了）。"""
        return self._seer is not None and self._ear is not None

    def ask(self, what: str, material: dict) -> tuple[dict, dict]:
        """问一次：（交回给客户端的, 记进 RELAY 的）。material 是通道校验过的：
        important：before、now（图的格式, 字节）、recent（最近几句对话，身体自己填的）；
        to_her：text、sound、recent；write_picture：now、before（可以没有）；
        write_sound：wav（字节）、pcm（同一段的裸 PCM，听有没有人声用）、from（哪一路录的，旧客户端没有）、
        recent、screen（那台的画面写成的那一句；这两样给耳朵分辨同音字，可以没有）。
        花费、token 都照这一次的调用记录加起来（每样模型客户端都交记录，不另算）。"""
        switched: list[dict] = []
        with self.calls.collect() as got:
            if what in QUESTIONS:
                answer, detail = self._judge(QUESTIONS[what], material, switched)
            elif what == "write_picture":
                answer, detail = self._picture(material["now"], material.get("before"))
            elif what == "write_sound":
                answer, detail = self._sound(material)
            else:
                raise ValueError(f"不认得 {what}")
        spent = sum(r.get("cost") or 0.0 for r in got)
        # 替她看、替她听用了多少 token（只记着，体力不照它掉：dfy/core/feel.py 只算她自己读写的）
        tokens = sum((r.get("input_tokens") or 0) + (r.get("output_tokens") or 0) for r in got)
        detail |= {"what": what, "cost": round(spent, 6), "tokens": int(tokens), "calls": [_summary(r) for r in got]}
        if switched:
            detail["switched"] = switched
        return answer, detail

    def _judge(self, ask: Ask, material: dict, switched: list[dict]) -> tuple[dict, dict]:
        if ask is IMPORTANT:
            blocks = [{"type": "text", "text": f"最近几句对话：\n{_tail(material['recent']) or '（没有）'}"},
                      *({"type": "image", "mime_type": mime, "data": base64.b64encode(data).decode("ascii"),
                         "resolution": config.WATCH_WORTH_RESOLUTION} for mime, data in (material["before"], material["now"]))]
            v = decide(self._seer, ask, blocks)
        else:
            v = decide(self._text(switched), ask, {"听写": material["text"], "听起来": material["sound"] or "（没有）",
                                                   "最近几句对话": _tail(material["recent"]) or "（没有）"})
        return {"yes": v.yes} | ({"error": v.error} if v.error else {}), v.payload(ask)

    def _text(self, switched: list[dict]) -> Perceiver | None:
        """只看字的题：优先 Gemini Decision 2（seer）、挂了退 JEV、再退 DeepSeek 替身，换的时候记一笔。
        每次现组一条链：FallbackPerceiver 记着这次是谁判的，几个线程共用一个会串。"""
        return chain_perceivers(
            [self._seer, self._jev, self._backup],
            lambda frm, to, error: switched.append({"from": frm, "to": to, "error": error[:200]}),
        )

    def _picture(self, now: tuple[str, bytes], before: tuple[str, bytes] | None) -> tuple[dict, dict]:
        """一张画面写成一两句（给了 before 就顺带写和它比变了什么）：先 Claude Haiku（还有额度时），没成就 DeepSeek flash。
        花费在调用记录里（ask 照记录加起来）；记下是谁写的（by），Haiku 没成的原因也记一笔。"""
        hint = ({"before": "第一张是之前的画面，第二张是现在的。", "change": "，和之前比变了什么"} if before is not None
                else {"before": "", "change": ""})
        parts = [{"type": "text", "text": prompting.render("ear_picture", **hint)},
                 *({"type": "image_url", "image_url": {"url": _data_url(p)}} for p in (before, now) if p is not None)]
        skipped = ""
        if self._writer is not None and self.claude_allowed():
            try:
                text = self._writer.describe("relay", config.WRITE_PICTURE_CLAUDE_MODEL, PICTURE_SYSTEM, parts,
                                             effort=config.WRITE_PICTURE_CLAUDE_EFFORT,
                                             max_tokens=config.WRITE_PICTURE_MAX_TOKENS).strip()
                return {"text": text}, {"text": text, "by": config.WRITE_PICTURE_CLAUDE_MODEL}
            except LLMError as e:  # 拒答、网络、额度真用完了：换 flash 写，不能让这张白看
                log.warning("替客户端写画面：Claude 没成，换 flash：%s", e)
                skipped = str(e)[:200]
        if self._flash is None:
            why = "没接写画面的"
            return {"error": why}, {"error": why} | ({"claude_error": skipped} if skipped else {})
        try:
            text = self._flash.chat("relay", config.LOOK_MODEL, [{"role": "system", "content": PICTURE_SYSTEM},
                                                                  {"role": "user", "content": parts}],
                                    thinking=False, max_tokens=config.WRITE_PICTURE_MAX_TOKENS).strip()
        except LLMError as e:
            why = str(e)[:200]
            return {"error": why}, {"error": why} | ({"claude_error": skipped} if skipped else {})
        return {"text": text}, {"text": text, "by": config.LOOK_MODEL} | ({"claude_error": skipped} if skipped else {})

    def _sound(self, material: dict) -> tuple[dict, dict]:
        """一段声音写成听写和听起来怎样。麦克风录的先听有没有人声，没有就交回空的（by 记 vad，不花钱）；
        电脑里放出来的和麦克风录的都先请便宜的那只，没成交给 Gemini，原因记一笔（cheap_error）。记下是哪一路的（from）、谁写的（by）。"""
        source = material.get("from", "")
        marked = {"from": source} if source else {}
        if self._ear is None:
            return {"error": "没接耳朵"}, {"error": "没接耳朵"} | marked
        if source == ROOM and self._vad is not None and not self._vad(material["pcm"]):
            return {"text": "", "sound": ""}, {"text": "", "sound": "", "by": "vad"} | marked
        before = (_tail(material.get("recent", "")), material.get("screen", ""))
        tried = {}
        if source in (COMPUTER, ROOM) and self._cheap_ear is not None:
            try:
                got = self._cheap_ear.write_sound(material["wav"], *before)
                return _written(got, config.EAR_CHEAP_MODEL, marked)
            except EarError as e:  # 出错、超时、交回来的看不懂：当场交给 Gemini，这一段不能白录
                log.warning("替客户端写声音：便宜的那只没成，交给 Gemini：%s", e)
                tried = {"cheap_error": str(e)[:200]}
        try:
            got = self._ear.write_sound(material["wav"], *before)
        except EarError as e:  # 请求花了的钱在调用记录里，照记
            return {"error": str(e)[:200]}, {"error": str(e)[:200]} | marked | tried
        return _written(got, config.EAR_MODEL, marked | tried)


def _written(got: dict, by: str, more: dict) -> tuple[dict, dict]:
    """耳朵写成的：（交回给客户端的, 记进 RELAY 的）。"""
    written = {"text": got["text"], "sound": got["sound"]}
    return dict(written), written | {"by": by} | more


def _data_url(part: tuple[str, bytes]) -> str:
    """（图的格式, 字节）写成 data URL（Claude、DeepSeek 的看图都收这个，dfy/llm.py）。"""
    return f"data:{part[0]};base64,{base64.b64encode(part[1]).decode('ascii')}"


def _summary(record: dict) -> dict:
    """一次模型调用记进 RELAY 的样子：谁、哪个模型、成没成、花了多少、用了多少 token（原始请求和响应不留，回放不再问模型）。"""
    out = {k: record[k] for k in ("provider", "model", "ok", "cost", "input_tokens", "output_tokens") if k in record}
    if record.get("error"):
        out["error"] = str(record["error"])[:200]
    return out
