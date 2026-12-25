"""感知（第 8 节）：有客观答案、一步能判的选择题。JEV 只做这个；替它做决定的题不在这里。

这里只有题的形状和问的办法；题本身在 dfy/senses.py（反射、直觉、小脑）。
接口能换实现：JEV、DeepSeek JSON 替身，"JEV 挂了就退到替身"的组合，以及连着失败就先不问的熔断。
"""

import json
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Protocol

from . import config
from .clock import Clock
from .llm import DeepSeek, GeminiDecision, InputBlockedError, Jev, LLMError, parse_json


@dataclass(frozen=True)
class Question:
    type: str  # "choice" / "noul"
    instructions: str
    criteria: dict[str, str]  # choice：选项 → 什么时候选它；noul：{"true": ..., "false": ...}


@dataclass(frozen=True)
class Answer:
    value: str | bool
    confidence: float

    @property
    def sure(self) -> bool:
        return self.confidence >= config.JEV_CONFIDENCE_FLOOR


class Perceiver(Protocol):
    name: str

    def ask(self, state: dict, questions: dict[str, Question]) -> dict[str, Answer]: ...


class JevPerceiver:
    name = "jev"

    def __init__(self, jev: Jev):
        self._jev = jev

    def ask(self, state: dict, questions: dict[str, Question]) -> dict[str, Answer]:
        wire = {k: {"type": q.type, "instructions": q.instructions, "criteria": q.criteria} for k, q in questions.items()}
        raw = self._jev.decide(state, wire)
        return {k: _normalize(q, raw.get(k), choice_key="choice", p_key="noul") for k, q in questions.items()}


class GeminiPerceiver:
    """Gemini Decision 2：支持纯文本 dict（转成文本块）和带图/音/视频的内容块 list[dict]。"""

    name = "gemini-decision"

    def __init__(self, gemini: GeminiDecision):
        self._gemini = gemini

    def ask(self, state: dict | list[dict], questions: dict[str, Question]) -> dict[str, Answer]:
        blocks = [{"type": "text", "text": json.dumps(state, ensure_ascii=False)}] if isinstance(state, dict) else state
        wire = {k: {"type": q.type, "instructions": q.instructions,
                    "criteria": ({"true_description": q.criteria["true"], "false_description": q.criteria["false"]}
                                 if q.type == "noul" else q.criteria)} for k, q in questions.items()}
        raw = self._gemini.decide(blocks, wire)
        return {k: _normalize(q, raw.get(k), choice_key="choice", p_key="noul") for k, q in questions.items()}


class DeepSeekPerceiver:
    """JEV 的替身：DeepSeek 最低思考挡以 JSON 回答同一组题。"""

    name = "deepseek"

    def __init__(self, ds: DeepSeek):
        self._ds = ds

    def ask(self, state: dict, questions: dict[str, Question]) -> dict[str, Answer]:
        spec = {}
        for k, q in questions.items():
            if q.type == "choice":
                spec[k] = {"题目": q.instructions, "选项": q.criteria,
                           "回答格式": {"choice": "选项名", "confidence": "0 到 1"}}
            else:
                spec[k] = {"题目": q.instructions, "含义": q.criteria, "回答格式": {"p": "是的概率，0 到 1"}}
        prompt = (
            "你只做感知判断。根据状态回答每道题，只输出 json 对象，键是题目名。\n"
            f"状态：\n{json.dumps(state, ensure_ascii=False)}\n\n题目：\n{json.dumps(spec, ensure_ascii=False)}"
        )
        content = self._ds.chat(
            "perceive", config.PERCEIVER_BACKUP_MODEL, [{"role": "user", "content": prompt}],
            thinking=True, effort=config.MIN_REASONING_EFFORT, json_mode=True,
            max_tokens=config.BACKUP_MAX_TOKENS + config.REASONING_TOKENS,
        )
        raw = parse_json(content)
        return {k: _normalize(q, raw.get(k), choice_key="choice", p_key="p") for k, q in questions.items()}


class Tripped(LLMError):
    """熔断中：这次没去问。"""


class Breaker:
    """熔断：连着失败 JEV_BREAKER_FAILURES 次，之后 JEV_BREAKER_COOLDOWN 之内不出网，直接抛 Tripped。
    挂了的 JEV 每次都要等满总时限才失败，一批遮挡、一串直觉叠起来就是好几分钟。时间用注入的时钟，回放照样重现。"""

    def __init__(self, inner: Perceiver, clock: Clock):
        self._inner = inner
        self._clock = clock
        self.name = inner.name
        self._failures = 0
        self._open_until: datetime | None = None
        self._lock = threading.Lock()  # 替客户端问的那一份在通道的几个线程里同时用（dfy/relay.py）

    def ask(self, state: dict, questions: dict[str, Question]) -> dict[str, Answer]:
        now = self._clock.now()
        with self._lock:
            if self._open_until is not None and now < self._open_until:
                raise Tripped(f"{self.name} 刚才连着没判成，先不问它")
        try:
            answers = self._inner.ask(state, questions)
        except InputBlockedError:
            # 单条输入被安全策略拦截不是服务挂了：不计失败、不触发熔断
            raise
        except LLMError:
            with self._lock:
                self._failures += 1
                if self._failures >= config.JEV_BREAKER_FAILURES:
                    self._failures, self._open_until = 0, now + config.JEV_BREAKER_COOLDOWN
            raise
        with self._lock:
            self._failures = 0
        return answers


class FallbackPerceiver:
    """先问 JEV，出错（超时、HTTP 错、格式不对）就退到替身，并记一笔；熔断中（Tripped）直接走替身，不再另记。"""

    def __init__(self, primary: Perceiver, backup: Perceiver, on_switch: Callable[[str, str, str], None]):
        self._primary = primary
        self._backup = backup
        self._on_switch = on_switch
        self.name = primary.name
        self.last_used = primary.name

    def ask(self, state: dict, questions: dict[str, Question]) -> dict[str, Answer]:
        try:
            answers = self._primary.ask(state, questions)
            self.last_used = getattr(self._primary, "last_used", self._primary.name)
            return answers
        except Tripped:
            pass
        except LLMError as e:
            self._on_switch(self._primary.name, self._backup.name, str(e))
        answers = self._backup.ask(state, questions)
        self.last_used = getattr(self._backup, "last_used", self._backup.name)
        return answers


def chain_perceivers(perceivers: list[Perceiver | None],
                     on_switch: Callable[[str, str, str], None]) -> Perceiver | None:
    """按优先级串起多个判断者（如 Gemini Decision 2 → JEV → DeepSeek），跳过 None。"""
    active = [p for p in perceivers if p is not None]
    if not active:
        return None
    cur = active[-1]
    for p in reversed(active[:-1]):
        cur = FallbackPerceiver(p, cur, on_switch)
    return cur


def _normalize(q: Question, raw: dict | None, *, choice_key: str, p_key: str) -> Answer:
    if not isinstance(raw, dict):
        raise LLMError(f"缺少回答：{raw!r}")
    try:
        if q.type == "choice":
            value = raw[choice_key]
            if value not in q.criteria:
                raise LLMError(f"选项不在题目里：{value!r}")
            conf = raw.get("confidence")
            if conf is None:
                conf = max(raw.get("probabilities", {value: 0.0}).values())
            return Answer(value, _unit(conf, raw))
        p = _unit(raw[p_key], raw)
        return Answer(p >= 0.5, max(p, 1 - p))
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise LLMError(f"回答格式不对：{raw!r}") from e


def _unit(x, raw: dict) -> float:
    """概率、置信度得在 0 到 1 之间：替身偶尔写成百分数（80），当它没判成，不当很确定。"""
    v = float(x)
    if not 0 <= v <= 1:
        raise LLMError(f"概率不在 0 到 1 之间：{raw!r}")
    return v
