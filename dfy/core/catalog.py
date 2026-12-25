"""会话工具的来源与启用条件。保持工具顺序稳定，避免无关的提示词缓存失效。"""

from .. import events as ev
from ..animate import Animator
from ..compose import Composer
from ..ear import Ear
from ..helper import Helper, ReplayHelper
from ..paint import Painter
from ..plugins import Plugins
from ..recorder import Recorder
from ..tools import Tool, Toolbox, animate, archive, collection, compose, draw, frames, layers, ledger, listen
from ..tools import helper as helper_tools
from ..tools import more, phone, rest, revise, web


def default_toolbox() -> Toolbox:
    """身体自带的里层工具。插件、工作室和收藏夹在开会话时加入。"""
    return Toolbox(phone.TOOLS + rest.TOOLS + layers.TOOLS + archive.TOOLS
                   + ledger.TOOLS + revise.TOOLS + web.TOOLS + more.TOOLS)


def listing(rec: Recorder, plugins: Plugins, *, restored: bool) -> dict:
    """插件重启期间只沿用它上次成功的清单。实际回答和沿用项分开记，监视器仍能看见故障。"""
    last = next((e.payload for e in rec.log.latest(ev.PLUGIN_IO) if e.payload.get("op") == "list"), None)
    old = last["result"] | last.get("kept", {}) if last is not None else {}
    got = plugins.list_tools()
    kept = {p: old[p] for p, r in got.items() if not r.get("ok") and old.get(p, {}).get("ok")}
    payload = {"op": "list", "result": got}
    if kept:
        payload["kept"] = kept
    if restored:
        payload["restored"] = True
    rec(ev.PLUGIN_IO, payload)
    return got | kept


def studio_tools(*, pet: bool, painter: Painter | None, animator: Animator | None, composer: Composer | None,
                 ear: Ear | None, helper: Helper | ReplayHelper | None) -> list[Tool]:
    tools = list(collection.STUDIO_TOOLS)
    if pet:
        tools.append(frames.TO_STUDIO)
    if painter is not None:
        tools.append(draw.DRAW)
    if composer is not None and composer.sound_enabled:
        tools.append(compose.SOUND)
        if composer.instrumental_enabled:
            tools.append(compose.INSTRUMENTAL)
    for service, tool in ((animator, animate.ANIMATE), (composer, compose.COMPOSE),
                          (ear, listen.LISTEN), (helper, helper_tools.ASK)):
        if service is not None:
            tools.append(tool)
    return tools
