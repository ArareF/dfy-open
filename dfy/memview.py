"""学到的分成眼前和后面（设计文档第 9 节）：开会话拼系统提示时，只把眼前的那些放进去，别的沉在后面。
沉下去的一条都不删：还在 Doc.items 里，recall 翻得到，note 照样改、删，碰到相关的事由 dfy/dejavu.py 浮上来。

- 近因：常（care=2）的 MEMORY_SURFACE_DAYS 天内、轻（care=1）的 MEMORY_LIGHT_DAYS 天内留在眼前；
  只按她自己最近一次记或改的日子算（被动既视感不提回表层）。
- 在意度：重（care=3）的不按日子沉，一直在眼前。
- 一块（小节）里沉下去的够 MEMORY_CLUSTER_MIN 条，就在那块下面写一句还有几条；这样的一块里，
  眼前的常、轻条目最多留最新的 MEMORY_MAX_SURFACE_IN_SECTION 条，再早的也沉下去。
  别的块零散沉下去的，合起来在最后说一句。
- 纯函数：同样的文档、同一天拼出同样的字（系统提示开会话时冻结，缓存前缀要一致）。
"""

from dataclasses import dataclass
from datetime import date

from . import config, memdoc


@dataclass(frozen=True)
class MemoryView:
    surface: memdoc.Doc  # 留在眼前的：小节只留有条目或有折叠那句的
    deep: tuple[memdoc.Item, ...]  # 沉在后面的，按原来的先后
    folded_by_section: dict[str, int]  # 每个小节沉下去几条（没有沉的不列）


def _day(iso: str, md: str, today: date) -> date | None:
    """一个日子：有带年份的用它；只有 MM-DD 的（旧档案）取离 today 最近、不在 today 之后的那一年。"""
    if iso:
        try:
            return date.fromisoformat(iso)
        except ValueError:
            pass
    if not md:
        return None
    try:
        month, day = (int(x) for x in md.split("-"))
        date(2000, month, day)  # 闰年里都没有这一天：写坏了
    except ValueError:
        return None
    year = today.year
    while True:  # 在 today 之后就往前一年；02-29 往前找到闰年为止
        try:
            d = date(year, month, day)
        except ValueError:
            year -= 1
            continue
        if d <= today:
            return d
        year -= 1


def _last_touched(x: memdoc.Item, today: date) -> date | None:
    """这条最近一次被她自己碰到的日子：记、改，哪个晚算哪个。"""
    days = [d for d in (_day(x.at_iso, x.at, today), _day(x.ed_iso, x.ed, today)) if d is not None]
    return max(days) if days else None


def _recent(x: memdoc.Item, touched: date | None, today: date) -> bool:
    """按近因和在意度该不该在眼前。"""
    if x.care >= memdoc.CARE_HEAVY:
        return True
    if touched is None:
        return False
    keep = config.MEMORY_LIGHT_DAYS if x.care <= memdoc.CARE_LIGHT else config.MEMORY_SURFACE_DAYS
    return (today - touched).days <= keep


def partition(doc: memdoc.Doc | None, today: date) -> MemoryView:
    """把学到的分成眼前的和沉在后面的。"""
    if doc is None:
        return MemoryView(memdoc.Doc(), (), {})
    touched = {x.id: _last_touched(x, today) for x in doc.items}
    up = {x.id for x in doc.items if _recent(x, touched[x.id], today)}
    for section in doc.sections:
        mine = [x for x in doc.items if x.section == section]
        if sum(x.id not in up for x in mine) < config.MEMORY_CLUSTER_MIN:
            continue
        # 沉得多的一块：眼前的常、轻条目只留最新的几条，重的不算在里面
        open_ = sorted((x for x in mine if x.id in up and x.care < memdoc.CARE_HEAVY),
                       key=lambda x: (touched[x.id] or date.min, x.id), reverse=True)
        up -= {x.id for x in open_[config.MEMORY_MAX_SURFACE_IN_SECTION:]}
    surface = tuple(x for x in doc.items if x.id in up)
    deep = tuple(x for x in doc.items if x.id not in up)
    folded: dict[str, int] = {}
    for x in deep:
        folded[x.section] = folded.get(x.section, 0) + 1
    sections = tuple(s for s in doc.sections
                     if any(x.section == s for x in surface) or folded.get(s, 0) >= config.MEMORY_CLUSTER_MIN)
    return MemoryView(memdoc.Doc(sections, surface, doc.next), deep, folded)


def render_learned(view: MemoryView) -> str:
    """系统提示里「学到的」那一节的正文：眼前的条目（同 memdoc.shown），沉得多的一块下面一句，零散的最后一句。"""
    blocks = []
    for section in view.surface.sections:
        lines = [x.text + memdoc.dated(x) for x in view.surface.items if x.section == section]
        n = view.folded_by_section.get(section, 0)
        if n >= config.MEMORY_CLUSTER_MIN:
            lines.append(f"这一块还有 {n} 条早些时候记的沉在后面，聊到相关的事会自己冒出来，想翻也可以用 recall 找。")
        blocks.append("\n\n".join(x for x in (section, "\n".join(lines)) if x))
    rest = sum(n for n in view.folded_by_section.values() if n < config.MEMORY_CLUSTER_MIN)
    if rest > 0:
        blocks.append(f"另外还有 {rest} 条以前零散记下的沉在后面，平时不占眼前的地儿，碰到相关的事会自己想起来，随时也能用 recall 翻。")
    return "\n\n".join(x for x in blocks if x)
