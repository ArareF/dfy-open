"""各家首页上新出现了什么：B 站、油管、X 的标题由工作室定时记着（plugins/picks），心跳时取新的，
让便宜的模型写成两三句，跟在完整状态后面。只说有什么，看不看由她。"""

from .. import config, prompting
from ..llm import LLMError
from . import Organ


class Picks(Organ):
    name = "各家推荐"
    connected = False

    def connect(self, studio: dict) -> None:
        self.connected = bool(studio.get("ok")) and any(
            isinstance(t, dict) and t.get("name") == config.STUDIO_PICKS for t in studio.get("tools") or ())

    def glance(self) -> str:
        """上次心跳以后新出现的，写成两三句；没有新的、没取到、没写成都是空的。"""
        if not self.connected or self.core.ds is None:
            return ""
        result, why = self.core.outside.io(config.STUDIO_PLUGIN, config.STUDIO_PICKS, {})
        fresh = (result.get("structured") or {}).get("fresh") if why is None else ""
        if not fresh:
            return ""
        try:
            said = self.core.ds.chat("picks", config.PICKS_MODEL, [
                {"role": "system", "content": prompting.render("picks").strip()},
                {"role": "user", "content": fresh}], thinking=False, max_tokens=config.PICKS_MAX_TOKENS)
        except LLMError:
            return ""
        said = " ".join(said.split())
        hidden, _ = self.senses.hidden("各家首页的标题", "", said)
        return "" if hidden else said
