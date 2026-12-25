"""提示词拼装：模板（dfy/prompts/）、人格、说话方式，以及几段常用的列法（对话、条目）。

会话的 system 开会话时拼好就不再动（dfy/core/brief.py 的 system），说话方式也在里面。
"""

import os
from functools import cache
from string import Template

from . import config, memdoc
from .memdoc import Doc
from .legacy import Impression, Meme, Wish
from .state import Line, Persona, State

NO_PERSONA = "（我还没写下第一版自传。）"


@cache
def _template(name: str) -> Template:
    return Template((config.PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8"))


def render(name: str, **values: str) -> str:
    return _template(name).substitute(values)


def speech_doc(s: State) -> Doc:
    """它现在的「怎么说话」，一条条的：自己改过的那份，没改过用默认那份切开（第 6 节，dfy/memdoc.py）。"""
    return s.speech_style or memdoc.parse(_template("speech_style").template)


def speech_style(s: State) -> str:
    """它现在的「怎么说话」正文（不带编号）。"""
    return memdoc.plain(speech_doc(s))




def studio_text() -> str:
    """工作室的说明；部署时给了作品展示页的地址（DFY_STUDIO_SITE_URL），就告诉它，好给他能点开的链接。"""
    url = os.environ.get("DFY_STUDIO_SITE_URL", "").strip()
    if url:
        url = url.rstrip("/") + "/"
        site = (f"他在浏览器里打开的地址是 {url}，`site/` 下的路径接在后面，比如 `site/walks/` 就是 {url}walks/。"
                "告诉他做了个页面时给完整的链接，光说 `site/…` 他找不到。")
    else:
        site = ""
    return render("studio", site=site).strip()


def persona_text(p: Persona | None) -> str:
    """人格前缀：事件表里最新的人格版本（第 9 节）。冷启动前为空，messages 里换成 NO_PERSONA。"""
    if p is None:
        return ""
    return (f"# 我的自传（第 {p.version} 版，我自己写的）\n\n{memdoc.shown(p.autobiography, prose=True)}"
            f"\n\n# 我和他\n\n{memdoc.shown(p.relationship, prose=True)}")


# 旧身体的印象和梗（旧档案迁移成笔记本的页时照这个写法，dfy/migrate.py）
_SOURCE_LABEL = {"他": "他说的", "网上": "网上看到的", "我": "我自己的"}


def impression(x: Impression) -> str:
    return f"{x.text}（{_SOURCE_LABEL.get(x.source, x.source)}{'，留着' if x.keep else ''}）"


_MEME_SOURCE = {"网上": "网上的梗", "我们": "我们之间的梗"}
_CAUGHT = {"yes": "他上次接住了", "no": "他上次没接住", "unclear": "上次看不出他接没接住"}


def meme(x: Meme) -> str:
    notes = [x.meaning, x.origin and f"出处：{x.origin}", x.usage and f"怎么用：{x.usage}",
             _MEME_SOURCE.get(x.source, x.source), _CAUGHT.get(x.caught, "")]
    return f"「{x.text}」：" + "；".join(n for n in notes if n)


def messages(persona: str, task: str) -> list[dict]:
    """单轮调用（写自传、反射回复）：人格放 system，没有就是占位句。"""
    return [
        {"role": "system", "content": persona or NO_PERSONA},
        {"role": "user", "content": task},
    ]


def clip(text: str, limit: int) -> str:
    """太长的只看开头，照实标出来。"""
    return text if len(text) <= limit else f"{text[:limit]}…（太长，后面没细看）"


def latest(lines, limit: int) -> list[str]:
    """最新的几条；没列全就照实说更早的还有几条。"""
    lines = list(lines)
    if len(lines) <= limit:
        return lines
    return [f"（更早的还有 {len(lines) - limit} 条，这里没列）"] + lines[-limit:]


def dialogue(lines: tuple[Line, ...]) -> str:
    if not lines:
        return "（还没有）"
    # 带上时间：不然分不清哪句是半夜发的、哪句已经回过了
    return "\n".join(f"{line.ts.astimezone(config.LIFE_TZ):%H:%M} {line.who}：{line.text}" for line in lines)


def bullets(items) -> str:
    items = list(items)
    return "\n".join(f"- {x}" for x in items) if items else "（没有）"


def wish(w: Wish) -> str:
    """旧身体的一条长期愿望和它的进度（旧档案迁移进长期记忆时照这个写法，dfy/layers.py）。"""
    notes = [f"{label}：{text}" for label, text in (("进度", w.progress), ("下一步", w.next),
                                                   ("上次试", w.last_try)) if text]
    return w.text + (f"（{'；'.join(notes)}）" if notes else "（还没开始）")
