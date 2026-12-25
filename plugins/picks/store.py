"""记下来的那些：每条一个编号，越新越大；同一个链接只记一次。

存成一份 JSON：n 是最大的编号，items 是最近的这些条，errors 是这一次哪几处没取到。
"""

import logging

from plugins.common import ToolError, budget, cut

log = logging.getLogger(__name__)

KEEP = 600  # 留最近多少条：各家一小时换三四十条，够认出这一天里重复的
TITLE_CHARS = 120
FRESH_EACH = 8  # 一处一次最多交出去几条
SHOW_EACH = 12  # 「看推荐」里一处列几条


def refresh(data: dict, sources, errors: tuple) -> dict:
    """各处取一遍，交回新的一份。一处没取到不影响别处。"""
    n, items, failed = data.get("n", 0), list(data.get("items", ())), []
    known = {x["url"] for x in items}
    for site, kind, fetch in sources:
        try:
            with budget():
                got = fetch()
        except errors as e:
            failed.append(f"{site}·{kind}没取到：{cut(' '.join(str(e).split()), 160).rstrip('。')}。")
            continue
        except (KeyError, TypeError, ValueError, AttributeError):
            log.exception("%s的%s认不出来", site, kind)
            failed.append(f"{site}·{kind}没取到：页面的格式变了。")
            continue
        for x in reversed(got):  # 排在最上面的编号最大
            if x["url"] in known:
                continue
            known.add(x["url"])
            n += 1
            items.append({"n": n, "site": site, "kind": kind, "title": cut(" ".join(x["title"].split()), TITLE_CHARS),
                          "by": x["by"], "url": x["url"]})
    return {"n": n, "items": items[-KEEP:], "errors": failed}


def _groups(items: list[dict], each: int) -> list[tuple[str, list[dict]]]:
    """按哪一处归在一起，一处只留最新的几条，新的在前。"""
    groups: dict[str, list[dict]] = {}
    for x in sorted(items, key=lambda x: -x["n"]):
        group = groups.setdefault(f"{x['site']}·{x['kind']}", [])
        if len(group) < each:
            group.append(x)
    return sorted(groups.items())


def fresh(data: dict, after: int) -> str:
    """编号在 after 之后的，一处一段；没有是空的。"""
    return "\n".join("\n".join([f"{where}：", *(f"- {x['title']}（{x['by']}）" for x in group)])
                     for where, group in _groups([x for x in data["items"] if x["n"] > after], FRESH_EACH))


def show(data: dict, where: str = "") -> str:
    """她自己翻：最近记下的，带链接。"""
    items = [x for x in data.get("items", ()) if where in ("", x["site"])]
    lines = []
    for name, group in _groups(items, SHOW_EACH):
        lines += [f"{name}：", *(f"- {x['title']}（{x['by']}） {x['url']}" for x in group)]
    lines += [e for e in data.get("errors", ()) if e.startswith(where)]
    if not lines:
        raise ToolError("目前一条都还没记下。")
    return "\n".join(lines)
