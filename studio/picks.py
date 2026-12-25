"""各家推荐里她还没看到的标题：定时任务（plugins/picks）记在作品目录里，这里交给身体，记住交到了哪。"""

import json
import logging

from plugins.picks import STATE, store

from .localpath import open_regular
from .workspace import Workspace

log = logging.getLogger(__name__)


def take(workspace: Workspace) -> str:
    """上次交出去以后新记下的，一处一段；没有是空的。那份代码归她，写坏了当没有，修好了接着交。"""
    mark = workspace.state_dir() / "picks.json"
    try:
        with open_regular(workspace.root, workspace.root / STATE) as f:
            data = json.load(f)
        done = json.loads(mark.read_text(encoding="utf-8"))["n"] if mark.is_file() else 0
        if done > data["n"]:  # 那一份从头记起了
            done = 0
        text = workspace.redact(store.fresh(data, done))
        mark.write_text(json.dumps({"n": data["n"]}), encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        log.warning("各家推荐读不出来：%s", e)
        return ""
    return text
