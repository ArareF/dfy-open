"""新手装备：她的几块工具的代码和声明，从镜像放进作品目录，以后就是她的。

一套一套装（KITS）：
- 逛和新闻：镜像里的 plugins/（/opt/dfy/plugins，不带另成一套的那几个目录）拷到作品目录的 工具/plugins/，声明是 plugins/tools.toml。
- 牌桌：plugins/table/ 拷到 工具/table/，声明是 plugins/table/tools.toml。
- 社交收件箱：plugins/social/ 单独装进 工具/social/，不改她已经装过的逛。
- 各家推荐：plugins/picks/ 装进 工具/picks/，声明的「看推荐」归在「逛」里。
后两套带着一个定时任务，新装时登记（start_schedules）。
每一套只装一次：作品目录里已经有那个目录就不动；声明接在作品目录的 tools.toml 后面，已经声明过（有那一套的头一个工具）
就不再接。仓库里那一份以后改了也不往她那份里送，要修由她自己改；新加的一套，下一次工作室起来时装进去。
"""

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

from plugins import picks, social

from . import owntools
from .workspace import StudioError, Workspace

log = logging.getLogger(__name__)

HOME = "工具"  # 作品目录里放这几块工具的目录
_SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", owntools.DECLARATION, "状态.json", "table.json")


@dataclass(frozen=True)
class Kit:
    name: str  # 日志里的说法
    source: str  # 镜像里 plugins/ 下面的哪个目录（"" 是 plugins/ 自己）
    target: str  # 装到 工具/ 下面叫什么
    first: str  # 声明里头一个工具的名字：作品目录的 tools.toml 里有它，就是声明过了
    leave: tuple[str, ...] = ()  # 拷的时候顶上一层不带的（另成一套的）
    poll: tuple[str, int] | None = None  # 定时跑的命令、每隔几分钟；要用她的账号，没挂账号盘就不登记


KITS = (Kit("逛、新闻", "", "plugins", "surf_open", ("table", "social", "picks")),
        Kit("牌桌", "table", "table", "game"),
        Kit(social.NAME, "social", "social", "social_inbox", poll=(social.POLL_COMMAND, social.POLL_MINUTES)),
        Kit(picks.NAME, "picks", "picks", "picks_show", poll=(picks.POLL_COMMAND, picks.POLL_MINUTES)))


def start_schedules(jobs, installed: list[str]) -> None:
    """只在新装时登记一次。她自己停过或改过的定时任务不能被重启覆盖。"""
    for kit in KITS:
        if kit.poll is None or kit.name not in installed or jobs.ws.accounts_dir is None:
            continue
        if kit.name in jobs.schedules or kit.name in jobs.jobs:
            log.warning("已有同名任务，没另开%s", kit.name)
            continue
        command, minutes = kit.poll
        try:
            jobs.add_schedule(kit.name, command, every_minutes=minutes)
        except StudioError as exc:
            log.warning("%s没能登记定时任务：%s", kit.name, exc)


def install(workspace: Workspace, source: Path) -> list[str]:
    """把还没装的几套装进去，返回这次装了哪几套。镜像里没有那份代码的跳过。"""
    done = []
    for kit in KITS:
        if _one(workspace, source, kit):
            done.append(kit.name)
    return done


def _one(workspace: Workspace, source: Path, kit: Kit) -> bool:
    src = source / kit.source if kit.source else source
    target = workspace.root / HOME / kit.target
    declaration = src / owntools.DECLARATION
    if target.exists() or not declaration.is_file():
        return False

    def skip(folder, names):
        top = [n for n in names if n in kit.leave] if Path(folder) == src else []
        return set(_SKIP(folder, names)) | set(top)

    with workspace.lock:
        (workspace.root / HOME).mkdir(exist_ok=True)
        partial = target.with_name(f"{kit.target}.partial")
        shutil.rmtree(partial, ignore_errors=True)
        shutil.copytree(src, partial, ignore=skip)
        mine = workspace.root / owntools.DECLARATION
        had = mine.read_text(encoding="utf-8") if mine.is_file() else ""
        if f'name = "{kit.first}"' not in had:  # 上一次拷到一半断了、声明已经接上的，不接第二遍
            declared = declaration.read_text(encoding="utf-8")
            mine.write_text(had + ("\n\n" if had.strip() else "") + declared, encoding="utf-8", newline="\n")
        partial.rename(target)  # 最后才换成正式的名字：拷到一半断了，下次启动重来
        for path in [workspace.root / HOME, mine, target, *target.rglob("*")]:
            workspace._make_accessible(path)
    log.info("%s的代码放进了作品目录的 %s/%s，声明接在了 %s 后面", kit.name, HOME, kit.target, owntools.DECLARATION)
    return True
