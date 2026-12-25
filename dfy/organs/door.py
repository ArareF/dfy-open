"""他的门：他在她工具的页面上做了什么（dfy/door.py 投进信号队列），交给工作室跑那个工具声明的 door，
回话里带的他来的事（him）推给她。

- 先记一条 door（哪个工具、什么操作、页面发的参数、信号到的时刻）：回放按它把信号放回去（devices.replayed）。
- 交给工作室（door 工具，part_of 他的门）：一次 plugin_io，和她调工具一样记下；交回的 waiting 照样进完整状态
  （按那个工具记，dfy/state.py）。
- 他来的事是外面的话：过遮挡，标明是哪个工具那边来的，当一件普通的事推给她：歇着叫起来，睡着、整理、病着时攒着。
  不作数的（她的代码照实拒了）、没连上的不推，记在日志里。
"""

import logging
from datetime import datetime

from .. import config, devices
from .. import events as ev
from . import Organ

log = logging.getLogger(__name__)

# 写给她的话（由 Gemini 写，见设计文档第 7 节"给她的话怎么写"）
TEXT = {"him": "「{block}」那边有动静：\n{text}"}


class Door(Organ):
    name = "他的门"

    def signal(self, now: datetime, sig) -> bool:
        if sig.kind != ev.DOOR:
            return False
        self._came(now, sig.device, sig.why, sig.detail.get("body") or {}, devices.received(sig.at))
        return True

    def _came(self, now: datetime, tool: str, path: str, body: dict, received: str) -> None:
        self.rec(ev.DOOR, {"tool": tool, "path": path, "body": body, "received": received})
        out = self.core.outside
        if out is None:
            log.info("他的门：%s 的 %s 没交出去（没接工作室）", tool, path)
            return
        result, why = out.io(config.STUDIO_PLUGIN, config.STUDIO_DOOR, {"tool": tool, "path": path, "body": body})
        if why is not None:
            log.info("他的门：%s 的 %s 不作数（%s）", tool, path, why)
            return
        said = (result.get("structured") or {}).get("him")
        if not isinstance(said, str) or not said.strip():
            return
        block = self.core.doors.get(tool, {}).get("block") or tool
        heard = self.senses.screen(f"「{block}」那边", "", said.strip())
        self.tell(now, TEXT["him"].format(block=block, text=heard), wakes=True, kind="door")
