"""人格（第 9、11 节）：冷启动写下第一版自传。

人格是事件表的视图：每个版本全文记成一条 persona 事件，状态里折叠出最新一版，注入提示词。
写自传只用深度档（DeepSeek 高思考，第 3 节）。之后它自己在夜里用 revise_self 改人格（dfy/tools/self.py）。
"""

from dataclasses import dataclass
from pathlib import Path

from . import config, prompting
from . import events as ev
from .llm import DeepSeek, LLMError, parse_json
from .recorder import Recorder
from .state import Persona


class ColdStartError(RuntimeError):
    pass


@dataclass(frozen=True)
class Autobiography:
    text: str
    unfinished: tuple[str, ...]  # 里面没做完的事：写进最初的长期记忆"我想做的事"（第 9、11 节）


class Deep:
    """深度档：冷启动时写第一版自传。"""

    def __init__(self, ds: DeepSeek):
        self._ds = ds

    def _ask(self, persona: str, task: str) -> dict:
        content = self._ds.chat(
            "deep", config.DEEP_MODEL, prompting.messages(persona, task),
            thinking=True, effort=config.DEEP_REASONING_EFFORT, json_mode=True, max_tokens=config.DEEP_MAX_TOKENS,
        )
        return parse_json(content)

    def autobiography(self, seeds: list[tuple[str, str]]) -> Autobiography:
        task = prompting.render("autobiography", seeds="\n\n---\n\n".join(text for _, text in seeds))
        raw = self._ask("", task)
        text, unfinished = raw.get("autobiography"), raw.get("unfinished") or []
        if not isinstance(text, str) or not text.strip() or not isinstance(unfinished, list):
            raise LLMError(f"自传的输出格式不对：{str(raw)[:200]}")
        return Autobiography(text.strip(), tuple(str(u) for u in unfinished if str(u).strip()))


def read_seeds(directory: Path) -> list[tuple[str, str]]:
    """种子目录里的 Markdown，按文件名排序：（名字，原文）。"""
    seeds = [(p.stem, p.read_text(encoding="utf-8").strip()) for p in sorted(directory.glob("*.md"))]
    if not seeds:
        raise ColdStartError(f"{directory} 里没有种子（*.md）")
    return seeds


def first_relationship(seeds: list[tuple[str, str]]) -> str:
    """第一版"我和他"：他写的种子原文，以"他告诉我"的口吻放进来，是他的看法（第 11 节）。"""
    return "他告诉我的（这是他的看法，不是我对自己的定义）：\n\n" + "\n\n---\n\n".join(text for _, text in seeds)


def cold_start(rec: Recorder, deep: Deep, seeds: list[tuple[str, str]]) -> Persona:
    """出生（第 11 节）：档案从种子原文和第一版自传开始，在这之前不能有别的经历。

    写自传失败时种子已经入档，再跑一次会接着写（种子必须和档案里的一样）。"""
    if rec.log.exists(ev.BOOT, ev.PERSONA):
        raise ColdStartError("档案已经开始了，不能再冷启动")
    recorded = [(e.payload["name"], e.payload["text"]) for e in rec.log.of_kinds(ev.SEED)]
    if recorded and recorded != seeds:
        raise ColdStartError("上次没写完自传，这次的种子和档案里的不一样")
    if not recorded:
        for name, text in seeds:
            rec(ev.SEED, {"name": name, "text": text, "source": "你"})
    sources = [e.seq for e in rec.log.of_kinds(ev.SEED)]
    for _ in range(config.DEEP_ATTEMPTS):
        try:
            bio = deep.autobiography(seeds)
            break
        except LLMError as e:
            rec(ev.ERROR, {"where": "cold_start", "error": str(e), "fact": "写自传的时候脑子卡了一下"})
    else:
        raise ColdStartError("自传没写成，原因在事件表的 error 里；再跑一次会接着写")
    rec(ev.PERSONA, {"version": 1, "autobiography": bio.text, "relationship": first_relationship(seeds),
                     "unfinished": list(bio.unfinished), "why": "cold_start", "sources": sources})
    if bio.unfinished:
        # 自传里没做完的事就是它最初的长期记忆里的"我想做的事"（第 9、11 节；长期愿望不再单占一层）
        rec(ev.MEMORY, {"part": ev.LONGTERM, "by": "cold_start",
                        "text": "## 我想做的事\n\n" + "\n".join(f"- {x}" for x in bio.unfinished)})
    return rec.state.persona
