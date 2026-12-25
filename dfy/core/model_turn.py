"""清醒时的一次模型请求。重试只更新本次计量，拒收的图片和遮蔽记录随事件回放。"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from .. import config, devices, events as ev
from ..images import tokens as image_tokens
from ..llm import DeepSeek, LLMError, Turn
from ..recorder import Recorder
from ..session import BLOCKED_CONTENT, SessionView
from ..tools import external
from . import hand


def content_risk(e: LLMError) -> bool:
    """DeepSeek 输入内容审核拒收（HTTP 400 Content Exists Risk）。"""
    return e.status == 400 and "content exists risk" in str(e).lower()


def _risk_candidates(msgs: tuple[dict, ...]) -> list[int]:
    """上一轮 assistant 之后尚未被遮蔽的 user / tool 消息下标（按先后排）。"""
    last_asst = max((i for i, m in enumerate(msgs) if m.get("role") == "assistant"), default=-1)
    return [
        i for i in range(last_asst + 1, len(msgs))
        if msgs[i].get("role") in ("user", "tool")
        and (msgs[i].get("content") != BLOCKED_CONTENT or "images" in msgs[i])
    ]


def _key(m: dict) -> str:
    """一条带图的消息认哪几张图（模型拒收过的按它记）。没图为空。"""
    return json.dumps(m.get("images") or [], ensure_ascii=False, sort_keys=True) if m.get("images") else ""


def trim_old_images(rec: Recorder) -> None:
    """带着的图总重越过 CTX_IMAGE_TRIM_BYTES（还没到强制整理线）时，分批卸掉较早的图，只留最近 CTX_IMAGE_KEEP_IMAGES 张：
    把每轮重传压回轻档，又只在这一次付缓存失效，不每轮打碎 DeepSeek 前缀缓存。触发与切点只看 state.ctx_bytes 和会话事件，回放完全确定。"""
    v = rec.state.session
    if v is None or rec.state.tidy is not None:
        return
    if not (config.CTX_IMAGE_TRIM_BYTES <= rec.state.ctx_bytes < config.CTX_FORCE_BYTES):
        return
    img_msgs = [(i, len(m["images"])) for i, m in enumerate(v.messages) if m.get("images")]
    if len(img_msgs) < 2:
        return
    kept = 0
    first_kept = img_msgs[-1][0]
    for i, n in reversed(img_msgs):
        if kept > 0 and kept + n > config.CTX_IMAGE_KEEP_IMAGES:
            break
        kept += n
        first_kept = i
    if first_kept <= img_msgs[0][0]:
        first_kept = img_msgs[len(img_msgs) // 2][0]
    rec(ev.FORGET, {"images_before": first_kept, "why": "images"})


@dataclass
class Request:
    rec: Recorder
    ds: DeepSeek
    images_dir: Path
    write_boards: bool
    refused: set[str]
    told_unsaid: bool
    image_bytes: int | None = field(default=None, init=False)
    image_tokens: int | None = field(init=False)
    no_tools: bool = field(init=False)

    def payload(self, t: Turn) -> dict:
        """记录最终发出的请求。只留文字的轮次沿用上次图片计量。"""
        return ({"content": t.content, "reasoning": t.reasoning, "tool_calls": list(t.tool_calls),
                           "effort": config.AWAKE_EFFORT, "prompt_tokens": t.prompt_tokens, "finish": t.finish,
                           "output_tokens": t.output_tokens}
                 | ({} if self.image_bytes is None
                    else {"image_bytes": self.image_bytes, "image_tokens": self.image_tokens})
                 | ({"tool_choice": "none"} if self.no_tools else {}))

    def _call(self, cur: SessionView) -> Turn:
        heavy = self.rec.state.ctx_bytes >= config.CTX_FORCE_BYTES
        msgs = [external.api_message(m, self.images_dir, fresh=True, refused=_key(m) in self.refused, heavy=heavy,
                                     keep=self.write_boards)  # 回放不往图片目录里写
                for m in cur.messages]
        # 只留一句话的那几轮量不出来：照旧记着过线时的数，开新一段才清
        urls = [p["image_url"]["url"] for m in msgs if isinstance(m.get("content"), list)
                for p in m["content"] if p.get("type") == "image_url"]
        self.image_bytes = None if heavy else sum(len(u) for u in urls)
        self.image_tokens = None if heavy else sum(image_tokens(u) for u in urls)
        no_tools = self.told_unsaid and devices.face_to_face(self.rec.state) and self.rec.state.tidy is None
        self.no_tools = no_tools
        return self.ds.turn("awake", config.AWAKE_MODEL, cur.system, msgs, hand.schemas(),
                            effort=config.AWAKE_EFFORT, max_tokens=config.AWAKE_MAX_TOKENS, quiet=True,
                            tool_choice="none" if no_tools else None)

    def run(self) -> Turn:
        cur = self.rec.state.session
        while True:
            try:
                return self._call(cur)
            except LLMError as e:
                if e.status == 400 and ".image[" in str(e):
                    latest = next((m for m in reversed(cur.messages) if m.get("images") and _key(m) not in self.refused), None)
                    if latest is None:
                        raise
                    self.refused.add(_key(latest))
                    self.rec(ev.ERROR, {"where": "core", "error": str(e)[:200], "fact": "模型收不了这一张图，换成一句没看成",
                                        "refused_image": _key(latest)})  # 记进档案：重启接着这一段时照样不再带它
                    continue
                if content_risk(e):
                    cand = _risk_candidates(cur.messages)
                    if not cand:
                        raise
                    drop = cand[:-1] if len(cand) > config.CONTENT_RISK_SINGLE_LIMIT else [cand[-1]]
                    self.rec(ev.FORGET, {"indices": drop, "why": "content_risk"})
                    self.rec(ev.ERROR, {"where": "core", "error": str(e)[:200], "fact": "刚才那段内容过不了审核，先略过了",
                                        "masked": drop})
                    cur = self.rec.state.session
                    if cur is None:
                        raise
                    continue
                raise
