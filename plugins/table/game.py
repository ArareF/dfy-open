"""牌桌：她和他下回合制的棋。规则在 rules.py，他看的页面在 page/。

一次只有一局，记在 状态.json（每一步下在哪，按先后；局面由规则从头摆）。每次有变化，都把他那边看的样子写进
page/table.json，页面隔一会儿来取。

两头都从这里过：
- 她下（play）：工作室 tools.toml 里的「下棋·下」，参数 at / start / i_go_first / resign，都不填是看一眼。
- 他下（door）：他在页面上开局、落子、认输，经身体的门转过来，path 是 start / move / resign，body 是页面发的。
  按现在的局面再查一遍，不合规矩的不作数。作数的把这件事写成一句交回（him），身体推给她。
两头都交回 waiting：牌桌上有一局没下完时说轮到谁，没有就是空的（身体清掉那一句）。
"""

import json
import os
from pathlib import Path

from . import rules

HOME = Path(__file__).resolve().parent
STATE = HOME / "状态.json"
VIEW = HOME / "page" / "table.json"
HER, HIM = "her", "him"
_BY_LABEL = {label: kind for kind, label in rules.KINDS.items()}
_GAMES = "、".join(rules.KINDS.values())


class Refused(ValueError):
    """这一步做不了：原因是给她看的话。"""


# ---- 一局 ----

def load(path: Path = STATE) -> dict:
    """{"next": 下一局的编号, "game": 最近一局或 None}。文件没了、坏了当成还没下过。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"next": 1, "game": None}
    if not isinstance(data, dict):
        return {"next": 1, "game": None}
    g = data.get("game")
    try:
        if g is not None:
            rules.replay(g["kind"], g["moves"])  # 摆不出来的当成没有
    except (KeyError, TypeError, rules.Illegal):
        g = None
    return {"next": int(data.get("next") or 1), "game": g}


def save(data: dict, state: Path = STATE, view: Path = VIEW) -> None:
    _write(state, data)
    _write(view, page_view(data["game"]))


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{os.getpid()}.partial")
    partial.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    partial.replace(path)


def position(g: dict) -> rules.Position:
    return rules.replay(g["kind"], g["moves"])


def live(g: dict | None) -> bool:
    return g is not None and not g.get("over")


def started(data: dict, kind: str, her: str, by: str) -> dict:
    g = {"id": data["next"], "kind": kind, "her": her, "by": by, "moves": [], "over": "", "winner": None}
    return {"next": data["next"] + 1, "game": g}


def moved(g: dict, side: str, at: str) -> rules.Position:
    """在这一局上 side 下一步：不合规矩抛 rules.Illegal；作数的记进 g，返回下完的局面。"""
    after = rules.play(position(g), side, at)
    g["moves"].append(after.last)
    if after.turn is None:
        g["over"], g["winner"] = ("draw", None) if after.winner == rules.DRAW else ("win", after.winner)
    return after


def resigned(g: dict, side: str) -> None:
    g["over"], g["winner"] = "resign", rules.other(side)


# ---- 给她看的 ----

def ended(g: dict) -> str:
    """没走到底就结束的一局怎么结束的；走到底的看局面（rules.outcome）。"""
    if g["over"] == "resign":
        return "我认输了，他赢了。" if g["winner"] != g["her"] else "他认输了，我赢了。"
    return "这一局没下完就收了。" if g["over"] == "dropped" else ""


def seen(g: dict) -> str:
    return "\n".join(x for x in (rules.view(position(g), g["her"]), ended(g)) if x)


def waiting(g: dict | None) -> str:
    """牌桌上有一局没下完时，完整状态里那一句；没有在下的为空。"""
    if not live(g):
        return ""
    turn = position(g).turn
    return f"牌桌上有一局没下完的{rules.KINDS[g['kind']]}，轮到{'我' if turn == g['her'] else '他'}"


# ---- 她下 ----

def play(args: dict, data: dict) -> tuple[str, dict]:
    """她的一次「下棋·下」：（给她的话，改过的数据）。做不了抛 Refused。一次只做一样。"""
    asked = [k for k in ("at", "start", "resign") if args.get(k)]
    if len(asked) > 1:
        raise Refused("一次只做一样：at 下一步、start 开一局、resign 认输，只填其中一个。")
    g = data["game"]
    if args.get("start"):
        if live(g):
            raise Refused(f"牌桌上那局{rules.KINDS[g['kind']]}还没下完。想换一局，先认输（resign 填 true）。")
        said = str(args["start"]).strip()
        kind = _BY_LABEL.get(said, said)
        if kind not in rules.KINDS:
            raise Refused(f"牌桌上没有「{said}」。能下的：{_GAMES}。")
        data = started(data, kind, rules.BLACK if args.get("i_go_first") else rules.WHITE, HER)
        return ("牌桌上摆好了一局。他不会收到提醒，想叫他来下就跟他说一声，他打开牌桌的网页就看得到。\n"
                + seen(data["game"])), data
    if args.get("at"):
        if not live(g):
            raise Refused("牌桌上没有正在下的棋。")
        if position(g).turn != g["her"]:
            raise Refused("还没轮到我，轮到他。")
        try:
            after = moved(g, g["her"], str(args["at"]))
        except rules.Illegal as e:
            raise Refused(f"{e}。") from e
        waits = "他下了会知道。" if after.turn == rules.other(g["her"]) else ""
        return f"{rules.view(after, g['her'])}{waits}", data
    if args.get("resign"):
        if not live(g):
            raise Refused("牌桌上没有正在下的棋。")
        resigned(g, g["her"])
        return f"我认输了，这局{rules.KINDS[g['kind']]}他赢了。", data
    if g is None:
        return f"牌桌上还没下过棋。能下的：{_GAMES}。", data
    return seen(g), data


# ---- 他下 ----

def door(path: str, body: dict, data: dict) -> tuple[str, dict]:
    """他在页面上的一次操作：（推给她的那一句，改过的数据）。不作数的抛 Refused（原因给他的页面）。"""
    g = data["game"]
    if path == "start":
        kind, first = body.get("kind"), body.get("first")
        if kind not in rules.KINDS:
            raise Refused("牌桌上没有这种棋")
        if first not in ("him", "her"):
            raise Refused("first 要是 him 或 her")
        again = live(g)
        if again:
            g["over"], g["winner"] = "dropped", None
        data = started(data, kind, rules.WHITE if first == "him" else rules.BLACK, HIM)
        head = "他把牌桌上没下完的那局收了，重新摆了一局。" if again else "他在牌桌上摆了一局。"
        return f"{head}\n{seen(data['game'])}", data
    if not live(g) or g["id"] != body.get("id"):
        raise Refused("这一局已经不在下了，刷新一下")
    if path == "move":
        try:
            after = moved(g, rules.other(g["her"]), str(body.get("at", "")))
        except rules.Illegal as e:
            raise Refused(str(e)) from e
        return f"他在牌桌上下了一步。\n{rules.view(after, g['her'])}", data
    if path == "resign":
        resigned(g, rules.other(g["her"]))
        return f"牌桌上那局{rules.KINDS[g['kind']]}，{ended(g)}", data
    raise Refused(f"没有 {path} 这种操作")


# ---- 他的页面看的 ----

def page_view(g: dict | None) -> dict:
    """页面画的东西：能下哪几种、最近的一局（没下过是 null）。她醒没醒由身体的门另给（/_her）。"""
    out = {"kinds": [{"kind": k, "label": v} for k, v in rules.KINDS.items()], "game": None}
    if g is None:
        return out
    pos = position(g)
    his = rules.other(g["her"])
    black, white = rules.count(pos)
    turn = None if g["over"] else pos.turn
    out["game"] = {
        "id": g["id"], "kind": g["kind"], "label": rules.KINDS[g["kind"]], "size": pos.size, "cells": list(pos.cells),
        "his": his, "turn": turn, "moves": len(g["moves"]), "last": pos.last, "line": list(pos.line),
        "skipped": pos.skipped, "over": g["over"], "winner": g["winner"], "black": black, "white": white,
        # 黑白棋轮到他时能下的地方（五子棋空着的都能下，不列）
        "legal": rules.legal(pos) if turn == his and g["kind"] == rules.OTHELLO else [],
    }
    return out


# ---- 入口 ----

def run(op: str, args: dict, state: Path = STATE, view: Path = VIEW) -> dict:
    """一次调用：op 是 play（她下）或 door（他下）。交回工作室工具契约那个 JSON。"""
    data = load(state)
    try:
        if op == "play":
            text, data = play(args, data)
            out = {"text": text}
        elif op == "door":
            body = args.get("body") if isinstance(args.get("body"), dict) else {}
            text, data = door(str(args.get("path") or ""), body, data)
            out = {"him": text}
        else:
            return {"error": f"不认识 {op}"}
    except Refused as e:
        return {"error": str(e), "waiting": waiting(data["game"])}
    save(data, state, view)
    return out | {"waiting": waiting(data["game"])}
