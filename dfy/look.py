"""看图（第 3、6、9 节）：读消息、看群时，把他们发的图客观细描成文字，理解和联想交给她自己在会话里做。
网上的图不经这里：点开的图直接放进工具结果，它在会话里自己看（dfy/tools/external.py）。

细看（12-08 起去人格，纯客观描述）：交给帮手那家能看图的模型（config.ASSIST_PROVIDERS 的 look，现在是 Gemini Helium；
以前接 Claude 时是 Sonnet 5.5，额度不够退回 flash），没接、不肯看、没成退回 flash（最低思考挡，config.LOOK_MODEL）。
写下的就是这张图在它记忆里的样子：之后的会话、整理和回忆都只读这段文字。
扫一眼（11-28，群里判成"分享"的图）：flash 不带人格，写一句客观的话。
"""

import logging
import time
from pathlib import Path
from typing import Callable

from . import config, images, prompting
from .llm import DeepSeek, LLMError

log = logging.getLogger(__name__)

CUT = "……（没写完）"  # 写满上限被截断：进档案的就是这段，照实标出来


def _motion_text(video: bool, motion: images.Motion) -> str:
    """分镜前面那几句：是什么、多长、挑了几格；视频没有声音；截断了照实说看了多长、为什么（说法同网上的，images.motion_words）。"""
    what, cut = images.motion_words(motion, video)
    text = (f"\n这是{what}，下面一张图里是按时间挑出来的 {len(motion.at)} 个画面，"
            "每格上方写着时刻；不是完整视频，动作可能发生在格子之间。")
    if video:
        text += "只看到了画面，没有听到声音。"
    if cut:
        text += cut + "。"
    return text


class Eyes:
    """seer：细看图的那家（Claude 或兼容 OpenAI 的一家，都有 describe）；how 是（模型, 思考挡）。没接只用 flash。"""

    def __init__(self, ds: DeepSeek, root: Path = config.IMAGES_DIR, seer=None, how: tuple[str, str] | None = None):
        self._ds = ds
        self._root = root
        self.seer = seer if how is not None else None
        self._how = how
        self.allowed: Callable[[], bool] = lambda: True  # 这会儿还能不能花这家的钱（接 Claude 时身体按当月额度答）

    @property
    def provider(self) -> str | None:
        return self.seer.provider if self.seer is not None else None

    def _where(self, image: dict) -> Path:
        """这张图在哪个目录：他私信发的在根下，群里的在过眼的子目录（引用带 dir，images.folder）。"""
        return images.folder(image, self._root)

    def _picture(self, image: dict, task: str) -> tuple[str, str]:
        """交给模型的那张：动图、视频拼成分镜（task 后面接上是什么、多长），静图原样。返回（提问, 图的 data URL）。"""
        board = images.animation_board(image, self._where(image))
        if board:
            url, motion = board
            return task + _motion_text(image["type"] == "video/mp4", motion), url
        return task, images.data_url(image, self._where(image))

    def look(self, image: dict, *, deadline: float | None = None) -> str | None:
        """细看一张图（不带人格，纯客观描述画面细节并照抄文字，把理解交给主大脑）。
        deadline：读一批消息时这一批的预算（time.monotonic() 的时刻，dfy/tools/phone.py 定）。过了就不解动图、视频，
        返回 None，由调用的地方照实记没细看；静图照旧看。"""
        if deadline is not None and time.monotonic() >= deadline and images.is_animation(image, self._where(image)):
            return None
        task, url = self._picture(image, prompting.render("look"))
        parts = [{"type": "text", "text": task}, {"type": "image_url", "image_url": {"url": url}}]
        if self.seer is not None and self.allowed():
            model, effort = self._how
            try:
                return self.seer.describe("look", model, "", parts, effort=effort,
                                          max_tokens=config.LOOK_MAX_TOKENS + config.LOOK_REASONING_TOKENS,
                                          cut_note=CUT).strip()
            except LLMError as e:  # 拒答、不肯看、额度真用完了、网络：换 flash 看，不能让它看不见
                log.warning("%s 看图没成，换 flash：%s", self.seer.provider, e)
        messages = [{"role": "user", "content": parts}]
        return self._ds.chat("look", config.LOOK_MODEL, messages, thinking=True, effort=config.MIN_REASONING_EFFORT,
                             max_tokens=config.LOOK_MAX_TOKENS + config.LOOK_REASONING_TOKENS, cut_note=CUT).strip()

    def glance(self, image: dict, *, deadline: float | None = None) -> str | None:
        """扫一眼：flash 不带人格写一句客观的话（群里判成"分享"的图）。同 look，这一批过了预算的动图、视频返回 None。"""
        if deadline is not None and time.monotonic() >= deadline and images.is_animation(image, self._where(image)):
            return None
        task, url = self._picture(image, prompting.render("look_glance"))
        messages = [{"role": "user", "content": [{"type": "text", "text": task},
                                                  {"type": "image_url", "image_url": {"url": url}}]}]
        return self._ds.chat("glance", config.LOOK_MODEL, messages, thinking=False,
                             max_tokens=config.GLANCE_MAX_TOKENS, cut_note=CUT).strip()
