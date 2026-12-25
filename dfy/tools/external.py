"""对外能力（设计文档第 5、9、12 节）：外面的每个 MCP 工具就是它的一个工具。外面现在只有工作室：
逛、新闻和她自己做的工具都是工作室 tools.toml 里声明的，身体不认得哪一样是哪一样，只照声明和交回的形状做。

- 声明转换（tools_from）：名字 `插件_工具`；describe / label / level 读 `_meta.dfy`，没有就用 MCP 自带的描述、
  label 用工具名。对外写要在 PLUGIN_WRITE_ALLOWED 里单独开启（可以带 * 通配：工作室里它自己做的工具 my_*）。
  名片上怎么摆（block / do / kind / card）、是不是做在正看着的那一页上（on_page）也读声明，放在 Tool.placed。
  旧清单（10-29 之前的插件声明，重启接着那时开的会话时照记录重建）里还有 v2 的字段：一趟里的某一步（step_of）
  自己没写的 label、level 跟着它所属的入口工具。给身体用的几个工具（part_of）不直接给它。
- 一家：声明了同一块（block）的几个工具是一家，共用"正看着的那一页"（Outside.family）。没声明块的，
  工作室的工具一个一家，别的服务一个服务一家。
- 她写的字过泄露那一关（Outside.write）：这次调用的整份参数判一次，读的、写的都判；只有数字、开关的不判。
- 插件清单只在会话开始时取一次，工具列表一段会话里固定（缓存要前缀一致）；白天工作室挂了，调用照实失败，不改列表。
- 结果进会话，只认这几种形状（Outside._shaped），每种都可以带花的钱、在等她什么（_extras）：
  - 一页（page）：照 render_page 的版式写成文字（标题、网址、第几段、正文、带编号的链接和图）；
    先过遮挡（senses.hidden），藏了或没判成只给标题；可能附一句直觉"这页像是广告或软文"。这一页带的图一起给。
    判为藏了指令的那一页上，声明了 on_page 的做法（点链接、往下读、看图、在那一页上动手）照实拒。
  - 一批条目（items）：同一链接看过的不再记，新的逐条过遮挡后记 seen，记一条 browsed；结果里照实写有几条新的。
  - 图（frames）：字节存进身体图片目录下过眼的 images/seen（按 sha256 起名；没人抓着，留一周、不进备份），
    结果带图的引用，调模型时直接放进 content parts 给它看。动图换成一张分镜（dfy/glance.py）。
    在一页上看的图记在 last_images，收不收由它（collect）；说明用工具写的（alt），视频画面的拼图照每格的时刻写。
  - 声音片段（clip）：可以随图文一起回来。她明确要听才交给耳朵（dfy/ear.py，ear_clip 的问法）听写，
    记 listen（算进今天的钱，字节不进事件表），听到的过遮挡再给她。
  - 做成没：一句话（过遮挡），带链接的附上。没做成照实说原因；没等到回音、工具说不准的，照"可能做了、也可能没做"说。
- 见闻：离开一页时记一条 seen（搜索结果页不算；往下读的几段合成一条；同一链接只记一次）。
  摘要是它对这一页的想法：结果交回以后，同一页上首次非空正文的第一段；不取思考，离开前一直没有正文就留空。
  离开 = 在同一家打开了另一页、转去做别的事（用了别家的工具；STAY 那几样不算）、会话结束或关机。
  判为藏了指令的那一页，转去做别的事以后也还记着：回来也不能在它上面点、往下读、看图。
  转去做别的事时，这一路看了几页、新的几页记一条 browsed（输入新鲜度照旧按它算）。
  重启后 Outside 是空的：重启前正看着的那一页没记成见闻（少见，照实少记一条）。
"""

import fnmatch
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .. import config, glance, images
from .. import events as ev
from ..kernel.gates import leaking
from ..ear import EarError, duration
from ..speech import cut_markup
from ..plugins import PluginError, _one_image, file_of, loggable, page_view, seen_items
from ..senses import veil
from ..state import seen_key
from . import NO_PARAMS, Result, Tool, _NAME, cut
from .listen import tags_text

log = logging.getLogger(__name__)

CLIP_PROMPT = "ear_clip"  # 声音片段交给耳朵的问法：初稿，还没拿真样本和 ear_listen 比过
WEB_IMAGES = "web"  # 她画的、做的动图在身体图片目录里的子目录（11-29 以前网上的图也存这里，旧记录没带 dir 的都按它找）
_FILE = re.compile(r"([0-9a-f]{64})\.(png|jpg|webp|gif)")
MOTION_BOARD = "motion"  # 网上的动图拼成的分镜（glance.render 的 kind），和原图一起存在 images/seen
# 用这几个不算"转去做别的事"：收下刚看的图、翻翻收藏夹，都还在看这一页
# （think_hard、wait 是清醒期旧档案里的工具：多想一会儿、按视频时长等着也不算离开。监视器画旧的那几天要认）
STAY = frozenset({"collect", "collection_list", "collection_look", "think_hard", "wait"})
# 以前「逛」里动手过泄露关时去处里写的这一句：监视器按它把旧记录里拦下的分成"往网上发"一类（dfy/monitor_days.py 的 _leak_where）
PUBLIC = "用我自己的号发，网上谁都看得到"
# 那边报的错，MCP SDK 会加一句英文前缀、带着里面的工具名：给她之前去掉
_SDK_ERROR = re.compile(r"^Error executing tool [\w-]+:?\s*")
# 写给她的话（由 Gemini 写，见设计文档第 7 节"给她的话怎么写"）
ON_FLAGGED = "正看着的这一页读着不对劲，没细看，不在这一页上接着做。"


@dataclass(frozen=True)
class Declared:
    """一个插件工具转成的工具，和它出自哪个插件的哪个工具。"""
    tool: Tool
    plugin: str
    name: str  # 插件里的工具名


def tools_from(listing: dict) -> tuple[list[Declared], dict[str, str]]:
    """把插件清单（McpPlugins.list_tools() 的结果）转成工具。返回（工具，没收进来的及原因）。"""
    out, skipped = [], {}
    for plugin, entry in listing.items():
        if not entry.get("ok"):
            skipped[plugin] = entry.get("error", "连不上")
            continue
        tools = [t for t in entry.get("tools", []) if isinstance(t, dict)]
        by_name = {t.get("name"): t for t in tools}
        for t in tools:
            d = _dfy(t)
            if d.get("part_of"):
                continue  # 给身体用的（收文件、发文件、留言）
            name = f"{plugin}_{t.get('name')}"
            try:
                out.append(Declared(_tool(plugin, t, _dfy(by_name.get(d.get("step_of")) or {})), plugin, str(t["name"])))
            except (KeyError, TypeError, ValueError) as e:
                skipped[name] = f"声明不全或不合法：{e}"
            except PermissionError as e:
                skipped[name] = str(e)
    return out, skipped


def _timed_out(why: str) -> bool:
    """插件那边没等到回音（不是连不上）：这件事可能做了、也可能没做。"""
    return "Timeout" in why or "timed out" in why


def unreachable(why: str) -> str:
    """没连上、没等到回音：照实说这件事做没做、接下来能怎么办（原因原样附在后面）。"""
    if _timed_out(why):
        return f"等了很久没有回音，这件事可能做了、也可能没做：先看一眼再决定要不要重来（{why}）"
    if "Connect" in why:
        return f"那边连不上，这件事没做；它可能在重启，过一会儿再试（{why}）"
    return why


def write_allowed(plugin: str, tool: str) -> bool:
    """对外写有没有单独开启：config.PLUGIN_WRITE_ALLOWED 里写"插件.工具"或"插件_工具"，可以带 * 通配
    （工作室里它自己做的工具都以 my_ 开头，一条 studio.my_* 全开）。"""
    names = (f"{plugin}.{tool}", f"{plugin}_{tool}")
    return any(fnmatch.fnmatchcase(n, pattern) for n in names for pattern in config.PLUGIN_WRITE_ALLOWED)


def _dfy(tool: dict) -> dict:
    meta = tool.get("meta")
    d = meta.get("dfy") if isinstance(meta, dict) else None
    return d if isinstance(d, dict) else {}


def _tool(plugin: str, t: dict, parent: dict) -> Tool:
    name = f"{plugin}_{t['name']}"
    if not _NAME.fullmatch(name):
        raise ValueError(f"工具名只能用字母、数字、_ 和 -，最长 128：{name!r}")
    d = _dfy(t)
    level = d.get("level") or parent.get("level")
    if level not in ("read", "write"):
        raise ValueError(f"读写级别只能是 read / write，拿到 {level!r}")
    if level == "write" and not write_allowed(plugin, str(t["name"])):
        raise PermissionError("对外写的能力默认关闭，没有单独开启")
    describe = str(d.get("describe") or t.get("description") or "").strip() or name
    label = str(d.get("label") or parent.get("label") or t["name"])
    schema = t.get("input_schema") or NO_PARAMS
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError("参数 schema 不是 object")
    docs = d.get("params") if isinstance(d.get("params"), dict) else {}
    props = {k: (dict(v) | {"description": str(docs[k])} if k in docs and isinstance(v, dict) else v)
             for k, v in (schema.get("properties") or {}).items()}
    params = dict(schema) | {"properties": props}
    tool = str(t["name"])
    # 外面的工具：她这次写的字先过泄露那一关，读的、写的都一样（Outside.write）。读写级别只管收不收这个工具。
    # 算做事（逛、看新闻、工作室、她自己做的工具）：记进 action_start 的 work，她去做就回自己这边。
    # 声明了给他看的页面的（牌桌）是和他一起的事，不算：她在那台上下棋，照样陪着他
    placed: dict = {k: d[k].strip() for k in ("block", "do", "kind", "card") if isinstance(d.get(k), str) and d[k].strip()}
    alias = d.get("alias")
    if plugin == config.STUDIO_PLUGIN and isinstance(alias, str) and alias and tool == f"my_{alias}":
        placed["alias"] = alias  # 归到新块后仍能按自己的原名调用，不能占用别人的名字
    if d.get("on_page") is True:
        placed["on_page"] = True
    if isinstance(d.get("page"), str) and d["page"].strip():  # 给他看的页面（他的门照它给，dfy/door.py）
        placed["page"] = d["page"].strip()
        placed["door"] = d.get("door") is True
    return Tool(name, describe, params, label, run=lambda hands, args: hands.outside.write(plugin, tool, args),
                work="page" not in placed, placed=placed or None)


def family(d: Declared) -> str:
    """这个工具是哪一家的（一家共用"正看着的那一页"）：声明了块的按块；没声明的，工作室的一个工具一家，别的一个服务一家。"""
    block = (d.tool.placed or {}).get("block")
    return block or (d.tool.name if d.plugin == config.STUDIO_PLUGIN else d.plugin)


@dataclass
class _Page:
    """正在看的一页：往下读还是同一页，离开时才记成见闻。"""
    url: str
    title: str
    platform: str
    via: str
    notes: list[str] = field(default_factory=list)
    flagged: bool = False
    checked: bool = True
    waiting: bool = False  # 结果刚交给它，等它下一轮的想法当摘要


class Outside:
    """一段会话里它在外面的工具上看到哪了。会话开始时新建，会话结束、关机时 leave_all。
    write_boards=False（回放用）：网上的动图拼的分镜只算名字、不往数据目录写（glance.render 的 write）。"""

    def __init__(self, rec, plugins, senses, images_dir: Path, declared: list[Declared] = (),
                 write_boards: bool = True, ear=None):
        self.ear = ear  # 声音片段交给它听（dfy/ear.py）；没接就听不了
        self.rec = rec
        self.plugins = plugins
        self.senses = senses
        self.images_dir = images_dir
        self.seen = images_dir / config.SEEN_IMAGES  # 交回的图、拼的分镜都存这里（没人抓着，留一周）
        self.write_boards = write_boards
        self.tools = {d.tool.name: family(d) for d in declared}  # 工具名 → 哪一家
        self.labels = {d.tool.name: d.tool.label for d in declared}  # 工具名 → 说法
        self._on_page = {d.tool.name for d in declared if (d.tool.placed or {}).get("on_page")}
        # 工具名 → 名片上的叫法（"逛·评论"）：泄露关的去处里带上，判断的人看得出这是往哪发，监视器也按它分类
        self.said = {d.tool.name: f"{d.tool.placed['block']}·{d.tool.placed.get('do') or '用'}"
                     for d in declared if (d.tool.placed or {}).get("block")}
        self.pages: dict[str, _Page] = {}  # 一家 → 正在看的页（搜索结果页不算）
        self.shown: dict[str, tuple[dict, bool]] = {}  # 一家 → 最近交给它的那一页（含搜索结果页）、藏没藏
        self.trips: dict[str, list[int]] = {}  # 一家 → [这一路看了几页, 其中新的几页]
        self.last_images: tuple[dict, ...] = ()  # 最近一次在一页上看的图（collect 收的是这里面的一张）

    # ---- 调插件 ----

    def io(self, plugin: str, tool: str, args: dict, logged: dict | None = None) -> tuple[dict | None, str | None]:
        """调一次插件，调用和原始返回照实记下（plugin_io，病历）。返回（结果，没做成的原因）。
        logged：档案里记的参数；不给就是 args。"""
        result, why, _ = self._io(plugin, tool, args, logged)
        return result, why

    def _io(self, plugin: str, tool: str, args: dict,
            logged: dict | None = None) -> tuple[dict | None, str | None, bool]:
        """同 io，另交回这件事做没做成说不准：那边没等到回音（PluginError 超时），或工具说点了、发了却没等到结果
        （is_error 的结构化结果标 unsure）。"""
        if logged is None:
            logged = args
            if tool in ("cache_image", config.STUDIO_PUT) and isinstance(args.get("data"), str):
                # 图、语音的字节不进事件表（和第 9 节一样），只记有多长
                logged = {k: v for k, v in args.items() if k != "data"} | {"bytes": len(args["data"])}
        call = {"op": "call", "plugin": plugin, "tool": tool, "args": logged}
        if self.plugins is None:
            return None, "没接插件", False
        try:
            result = self.plugins.call(plugin, tool, args)
        except PluginError as e:
            self.rec(ev.PLUGIN_IO, call | {"error": str(e)})
            return None, unreachable(str(e)), _timed_out(str(e))
        extras = _extras(result)
        self.rec(ev.PLUGIN_IO, call | {"result": loggable(result)} | extras)
        if "waiting" in extras:  # 外面的工具写的话，进完整状态之前先过遮挡；读着不对劲的只留工具名
            name = f"{plugin}_{_waits_for(tool, args)}"
            said = extras["waiting"] and self.senses.screen("工具交回的话", name, extras["waiting"])
            self.rec(ev.TOOL_WAIT, {"tool": name, "text": said})
        if result.get("is_error"):
            structured = result.get("structured")
            unsure = isinstance(structured, dict) and structured.get("unsure") is True
            return None, _SDK_ERROR.sub("", str(result.get("text", ""))).strip() or "那边出了错，没说为什么", unsure
        return result, None, False

    def write(self, plugin: str, tool: str, args: dict) -> str | Result:
        """她调外面的一个工具：这次写的字先判有没有私人信息，有就拦下、照实告诉她。
        读的、写的都判：打开网址、搜、写进工作室的文件，字都是从她这边到了外面。只有数字、开关的（第几个链接、往下读）没有字，不判。"""
        leak = self._leaking(f"{plugin}_{tool}", args)
        if leak:
            return leak
        return self.call(plugin, tool, args)

    def _leaking(self, name: str, args: dict) -> str | None:
        """这次调用里她写的字过泄露那一关：拦下了是照实的说明，放行、没有字是 None。"""
        if not any(isinstance(v, (str, dict, list)) and v for v in args.values()):
            return None
        where = f"{name}（{self.said[name]}）" if name in self.said else name
        return leaking(self.senses, name, where, json.dumps(args, ensure_ascii=False))

    def call(self, plugin: str, tool: str, args: dict) -> str | Result:
        """它调了外面的一个工具：照实做，结果按形状写成进会话的样子。"""
        name = f"{plugin}_{tool}"
        fam = self.tools.get(name, name)
        shown = self.shown.get(fam)
        if name in self._on_page and shown is not None and shown[1]:
            return f"{name} 没做：{ON_FLAGGED}"
        result, why, unsure = self._io(plugin, tool, args)
        if why is not None:
            return why if unsure else f"{name} 没做成：{why}"  # 说不准的那句自己说了可能做了、也可能没做
        listen = (plugin == config.STUDIO_PLUGIN and tool.startswith("my_")
                  and args.get("listen", tool in ("my_hear", "my_scene", "my_surf_listen")) is True)
        return _timed(self._shaped(plugin, name, fam, result, listen), result.get("structured"))

    def label_of(self, name: str) -> str | None:
        """外面的工具的说法（逛、看新闻……）；不是外面的工具为 None。"""
        return self.labels.get(name)

    def _shaped(self, plugin: str, name: str, fam: str, result: dict, listen: bool) -> str | Result:
        """先过遮挡、保留图文，再按请求听声音。听不了也交回已看到的部分。"""
        structured = result.get("structured")
        structured = structured if isinstance(structured, dict) else {}
        own = plugin == config.STUDIO_PLUGIN  # 工作室交回的文字是工具自己写的；别的服务的文字是结构化结果的原样，不重复给
        audio = None
        if "clip" in structured:
            if not structured.get("frames") and (structured.get("media") is not True or
                                                 (name == "studio_my_surf_listen" and not structured.get("watch"))):
                return self._listen(fam, name, result)  # 旧回执照原样回放，单独逛·听不重复说截了声音
            # 声音借第一项带回，余下的与 frames 逐一对应。回放中所有附件都是占位 PNG。
            raw = result.get("images") or []
            if len(raw) > len(structured.get("frames") or []):
                audio = result
                result = result | {"images": raw[1:]}
            else:
                audio = result | {"images": []}  # 声音缺失，不能把首张图交给耳朵
        try:
            if "page" in structured:
                text = self._page(fam, name, page_view(structured))
                if self.shown[fam][1]:
                    return text
                pics = self._kept_frames(result)
                if pics:
                    self._remember_images(fam, pics, (structured.get("frames") or []))
            elif "items" in structured:
                text = self._items(name, *seen_items(structured))
                said = str(result.get("text", "")).strip() if own else ""
                if said:  # 工具自己写的那几句也是外来内容：过遮挡，放在条目前面
                    hidden, _ = self.senses.hidden(plugin, "", said)
                    text = (veil("") if hidden else said) + "\n" + text
                    if audio and hidden:
                        return text
                pics = self._kept_frames(result) if own else ()
            elif structured.get("frames") or audio:
                text = str(result.get("text", "")).strip()
                # 工作室自带的那几样（看图、预览）带图时说的是它自己的一句话，不是外来的；声明的工具（my_*）带回来的才判
                foreign = text and not (own and not name.startswith(f"{config.STUDIO_PLUGIN}_my_"))
                if foreign and self.senses.hidden(plugin, "", text)[0]:
                    return veil("")  # 和网页一样：判为藏了指令的，画面也不给
                pics = self._kept_frames(result)
                if pics and fam in self.shown:  # 在一页上看的图：记着出自哪一页，收藏时用；她看了想到的也算这一页的见闻
                    self._remember_images(fam, pics, structured["frames"])
                    self._thought(fam)
            else:
                # 别的形状：一句话，同样先过遮挡；带链接的（她发出去的那一条）附上
                text = self.senses.screen(plugin, "", str(result.get("text", "")).strip()) or "（什么也没交回来）"
                url = _link(structured.get("url"))
                return text + (f"\n链接：{url}" if url else "")
        except ValueError as e:
            return f"{name} 没做成：交回来的东西看不懂（{e}）"
        if audio and listen:
            heard = self._listen(fam, name, audio)
            text = f"{text}\n\n{heard}" if text else heard
        return self._showing(text or "（什么也没交回来）", pics)

    def _thought(self, fam: str) -> None:
        """她在这一页上看了图、听了一段：接下来想到的也算这一页的见闻。"""
        cur = self.pages.get(fam)
        if cur is not None:
            cur.waiting = True

    # ---- 一页 ----

    def _page(self, fam: str, via: str, page: dict) -> str:
        host = urlsplit(page["url"]).hostname or "网页"
        content = page["text"] + "\n" + "\n".join(x["text"] for x in page["links"])
        hidden, checked = self.senses.hidden(host, page["title"], content)
        self.shown[fam] = (page, hidden)
        self.trips.setdefault(fam, [0, 0])
        first = False
        if not page["search"]:
            cur = self.pages.get(fam)
            if cur is None or cur.url != page["url"]:
                self._leave(fam)
                cur = self.pages[fam] = _Page(page["url"], page["title"] or page["url"], host, via)
                first = True
            cur.flagged |= hidden
            cur.checked &= checked
            cur.waiting = not hidden
        if hidden:
            return veil(page["title"] or page["url"])
        text = render_page(page)
        if first:
            feel = self.senses.ad(page["title"], page["text"][:config.SEEN_SUMMARY_CHARS])
            if feel:
                text += f"\n（{feel}）"
        return text

    def _listen(self, fam: str, name: str, result: dict) -> str:
        """工具交回一段声音：认截的是哪一段 → 耳朵听 → 记 listen（花费算进今天）→ 听到的过遮挡再给她；
        她听了想到的也算这一页的见闻。"""
        if self.ear is None:
            return f"{name} 没做成：这边没接耳朵。"
        try:
            data = file_of(result)
            clip = _clip_of(result.get("structured"))
            local = clip.get("local")
            host = "工作室" if local else urlsplit(clip["url"]).hostname or "网页"
        except ValueError as e:
            return f"{name} 没做成：交回来的声音看不懂（{e}）"
        record = {"via": fam, "by": config.EAR_MODEL} | clip
        try:
            got = self.ear.listen(data, prompt="ear_listen" if local else CLIP_PROMPT,
                                  max_seconds=config.SURF_LISTEN_MAX_SECONDS)
        except EarError as e:  # 没听成也照实记花了的钱
            self.rec(ev.LISTEN, record | {"error": str(e)} | ({"cost": e.cost} if e.cost else {}))
            return f"{name} 没做成：{e}。"
        self.rec(ev.LISTEN, record | {k: got[k] for k in ("text", "cut", "cost", "usage")}
                 | {"seconds": round(got["seconds"], 1)} | {k: got[k] for k in ("tags", "tags_error") if got.get(k)})
        heard = self.senses.screen(host, clip.get("title", ""), got["text"])
        self._thought(fam)
        head = f"只听了前{duration(got['seconds'])}" if got["cut"] else f"听了{duration(got['seconds'])}"
        if local:
            out = f"工作室的音频（{head}）：\n\n{heard}"
        else:
            span = f"{_clock(clip['start'])}～{_clock(clip['end'])}"
            out = (f"听了《{clip['title'] or '这个视频'}》{span}（{head}），听到的。时间从这一段的开头算起，这一段从视频的 {_clock(clip['start'])} 开始：\n\n{heard}")
        return out + tags_text(got, got["seconds"])

    def keep_web(self, data: bytes, mime: str, file: str) -> dict | None:
        """一张图按声明的文件名（内容的 sha256 + 后缀）核对，对上才存进过眼的目录（images/seen）。返回进会话的引用
        {"file", "type", "dir"}：格式按文件名的后缀定（回放时交回的是占位 PNG，按字节认会分叉）；文件名不对是 None。
        字节和文件名对不上（回放时的占位图也是这样）：不存，调模型时这张就看不到（照实写"看不到了"）。"""
        m = _FILE.fullmatch(file)
        if m is None:
            return None
        declared = {ext: mime for mime, ext in config.IMAGE_TYPES.items()}[m.group(2)]
        if hashlib.sha256(data).hexdigest() == m.group(1) and mime == declared:
            images.save(data, mime, self.images_dir, config.SEEN_IMAGES)
        else:
            log.warning("插件交回的图和文件名对不上：%s", file)
        return {"file": file, "type": declared, "dir": config.SEEN_IMAGES}

    def _kept_frames(self, result: dict) -> tuple[dict, ...]:
        """结构化结果里声明的画面。字节和文件名对上才存；对不上（回放的占位图）不存，引用仍按声明的文件名。"""
        declared = (result.get("structured") or {}).get("frames") or []
        raw = result.get("images") or []
        out = []
        for i, spec in enumerate(declared):
            if not isinstance(spec, dict):
                continue
            file, mime = str(spec.get("file") or ""), str(spec.get("type") or "")
            m = _FILE.fullmatch(file)
            if m is None or config.IMAGE_TYPES.get(mime) != m.group(2):
                continue
            if i < len(raw) and isinstance(raw[i], dict):
                try:
                    data, sniffed = _one_image(raw[i])
                except ValueError:
                    data, sniffed = b"", ""
                if sniffed == mime and hashlib.sha256(data).hexdigest() == m.group(1):
                    images.save(data, mime, self.images_dir, config.SEEN_IMAGES)
                else:
                    log.warning("插件交回的图和文件名对不上：%s", file)
            out.append({"file": file, "type": mime, "dir": config.SEEN_IMAGES})
        return tuple(out)

    def _showing(self, text: str, pics: tuple[dict, ...], src: Path | None = None) -> str | Result:
        """带图的结果进会话的样子：动图换成一张分镜，文字补一句是动图、多长；
        静图原样（文字、引用一字不变）。last_images 里照旧是原图：收藏、发出去用的是原图。
        src：原图在哪个目录，默认按引用找（image_dir：交回的在 images/seen，她做的动图在 images/web）；「收藏·看」他发的动图
        存在身体的图片目录（11-20）。分镜一律存进过眼的目录（images/seen）。
        一次结果里的几张算一批（同读一批未读，ANIMATION_BATCH_SECONDS，从开始解算）：过了预算，后面的动图不再解开，
        按静图给，照实说没细看（images.LOOKED_TOO_LONG）。预算是墙钟，回放时可能和原跑不一样（已知的分叉）。"""
        if not pics:
            return text
        deadline = time.monotonic() + config.ANIMATION_BATCH_SECONDS
        shown, notes = [], []
        for k, pic in enumerate(pics, 1):
            if time.monotonic() >= deadline:
                shown.append(pic)
                if self._moving(pic, src):
                    notes.append(f"{'' if len(pics) == 1 else f'第 {k} 张图：'}{images.LOOKED_TOO_LONG}。")
                continue
            seen = self._board(pic, src)
            if seen is None:
                shown.append(pic)
                continue
            board, motion = seen
            shown.append(board)
            notes.append(_motion_note(motion, pic["type"] == "video/mp4", None if len(pics) == 1 else k))
        return Result(text + "".join("\n" + note for note in notes), tuple(shown))

    def _board(self, pic: dict, src: Path | None = None) -> tuple[dict, images.Motion] | None:
        """存好的这张是动图：拼一张分镜存进过眼的目录（images/seen），返回（进会话的引用，挑出来的几格）；静图返回 None。
        解的是 src（默认按引用找，image_dir）里按声明的文件名找到的原图，不是插件交回的字节（回放时那是占位图）。
        原图没存成、打不开、拼不成（电脑一侧交回的不可信，极端窄长的拼不进像素上限；抛什么都算，同 awake._board）
        记日志带类型，按静图给，页面文字照常。
        分镜按输入命名（原图文件名、挑帧参数、每格时刻）：文件已经在就不重拼；回放（write_boards=False）只算名字、不写盘。"""
        try:
            motion = images.animation_frames(pic, src or image_dir(pic, self.images_dir))
            if motion is None:
                return None
            board = glance.render(MOTION_BOARD, {"file": pic["file"], "params": motion.params},
                                  [glance.at_label(ms) for ms in motion.at], motion.cells, self.seen,
                                  write=self.write_boards) | {"dir": config.SEEN_IMAGES}
        except Exception as e:  # noqa: BLE001  电脑一侧交回的图，坏法什么样都有
            log.warning("网上的图没认成是不是动图，照原图给：%s（%s: %s）", pic["file"], type(e).__name__, e)
            return None
        return board, motion

    def _moving(self, pic: dict, src: Path | None = None) -> bool:
        """过了一批的预算时：这张是不是动图（只认格式、数帧，不解帧）。认不出按静图算，同 _board。"""
        try:
            return images.is_animation(pic, src or image_dir(pic, self.images_dir))
        except Exception as e:  # noqa: BLE001
            log.warning("网上的图没认成是不是动图，照原图给：%s（%s: %s）", pic["file"], type(e).__name__, e)
            return False

    def _remember_images(self, fam: str, pics: tuple[dict, ...], specs: list | None = None) -> None:
        """最近一次带图的结果整体换掉上一批。url / title 用当时那一页；说明先用工具写的那句（spec 的 alt），
        没写的，视频画面的说明用第几秒：
        拼成一张的（11-10，spec 带 cells）写这张从几秒到几秒、几格（_board_alt）：现截的真画面（spec 带 real）
        说成"那几秒的画面"，进度预览说成"大约……的进度预览"；
        没有 cells 的（旧记录里一格一张、带 at）照旧写那一秒，回放时说明一字不差。"""
        if not pics:
            return
        page = self.shown.get(fam, ({}, False))[0]
        url, title = page.get("url", ""), page.get("title", "")
        specs = specs or []
        remembered = []
        for i, pic in enumerate(pics):
            spec = specs[i] if i < len(specs) and isinstance(specs[i], dict) else {}
            if isinstance(spec.get("alt"), str) and spec["alt"].strip():
                alt = cut(spec["alt"].strip(), config.BROWSE_LINK_CHARS)
            elif "cells" in spec:
                alt = _board_alt(spec["cells"], spec.get("real") is True)
            else:
                alt = _preview_alt(spec.get("at", pic.get("at")))
            remembered.append({"file": pic["file"], "type": pic["type"],
                               "url": pic.get("url") or url, "title": pic.get("title") or title,
                               "alt": pic.get("alt") or alt})
        self.last_images = tuple(remembered)

    # ---- 一批条目 ----

    def _items(self, via: str, platform: str, items: list[dict]) -> str:
        """外来条目进记忆前先过遮挡，判为藏了或没判成的只留标题。看过的不再记。"""
        lines, total, fresh = ingest(self.rec, self.senses, via, platform, items)
        if not total:
            return f"{platform}什么都没有。"
        if not fresh:
            return f"{platform}没有新东西（{total} 条都看过了）。"
        return f"{platform}有 {fresh} 条新的（一共 {total} 条）：\n" + "\n\n".join(lines)

    # ---- 离开 ----

    def noted(self, content: str) -> None:
        """看完一页或图后，等同一页上的非空正文，将第一段记成摘要；思考不进见闻。"""
        first = (content or "").strip().split("\n\n", 1)[0].strip()
        note = cut(" ".join(first.split()), config.SEEN_SUMMARY_CHARS)
        for cur in self.pages.values():
            if cur.waiting and note:
                cur.notes.append(note)
                cur.waiting = False

    def switch(self, tool: str) -> None:
        """要用这个工具了：别家正看着的页都算离开（转去做别的事）。STAY 那几样不算；
        同一家的做法（在那一页上点、读、动手，发帖、删掉）也不算。"""
        if tool in STAY:
            return
        mine = self.tools.get(tool)
        for fam in list(self.trips):
            if fam != mine:
                self._end_trip(fam)

    def leave_all(self) -> None:
        """会话结束、关机：正看着的页都离开。"""
        for fam in list(self.trips):
            self._end_trip(fam)

    def _end_trip(self, fam: str) -> None:
        self._leave(fam)
        total, new = self.trips.pop(fam)
        if not self.shown.get(fam, ({}, False))[1]:
            self.shown.pop(fam, None)  # 藏了指令的那页留着标记：回来也不在它上面点（打开别的页才换掉）
        self.rec(ev.BROWSED, {"via": fam, "platform": "网页", "total": total, "new": new, "unit": "页"})

    def _leave(self, fam: str) -> None:
        """离开一页：记一条见闻（往下读的几段合成一条；同一链接只记一次）。"""
        cur = self.pages.pop(fam, None)
        if cur is None:
            return
        trip = self.trips.setdefault(fam, [0, 0])
        trip[0] += 1
        item = {"title": cur.title, "summary": cut("；".join(cur.notes), config.SEEN_SUMMARY_CHARS),
                "url": cur.url, "published": ""}
        if seen_key(cur.platform, item) in self.rec.state.seen_keys:
            return
        trip[1] += 1
        self.rec(ev.SEEN, {"source": "网上", "platform": cur.platform, "via": cur.via, **item,
                           "flagged": cur.flagged, "checked": cur.checked})


def _waits_for(tool: str, args: dict) -> str:
    """在等她什么算在哪个工具名下：他的门转去的那一次（door）算在那个工具上，和她调它时一样，一个工具只留一句。"""
    return f"my_{args.get('tool')}" if tool == config.STUDIO_DOOR else tool


def _extras(result: dict) -> dict:
    """工具结果里顺带交回的两样，记在这次 plugin_io 上：cost 这一次花的钱（算进当天的钱，dfy/state.py）、
    waiting 在等她什么（原样记；过了遮挡的那句另记 tool_wait，进完整状态；交回空字符串是清掉）。没交、交得不对就不记。"""
    s = result.get("structured")
    if not isinstance(s, dict):
        return {}
    out: dict = {}
    cost = s.get("cost_usd")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
        out["cost"] = min(float(cost), config.TOOL_COST_MAX_USD)
    if isinstance(s.get("waiting"), str):
        out["waiting"] = cut(s["waiting"].strip(), config.TOOL_WAITING_CHARS)
    return out


def ingest(rec, senses, via: str, platform: str, items: list[dict]) -> tuple[list[str], int, int]:
    """一批外来条目进记忆（第 9 节）：先过遮挡，判为藏了或没判成的只留标题；看过的不再记。
    返回（给它的行，一共几条，新的几条）。订阅和搜索共用这一套。"""
    known = set(rec.state.seen_keys)
    fresh = []
    for it in items:
        key = seen_key(platform, it)
        if key not in known:
            known.add(key)
            fresh.append(it)
    lines = []
    for i, it in enumerate(fresh, 1):
        hidden, checked = senses.hidden(platform, it["title"], it["summary"])
        rec(ev.SEEN, {"source": "网上", "platform": platform, "via": via, **it,
                      "flagged": hidden, "checked": checked})
        if hidden:
            lines.append(f"{i}. {veil(it['title'])}")
        else:
            when = " · ".join(x for x in (it["published"], it.get("site") or "") if x)
            stamp = f"（{when}）" if when else ""
            lines.append("\n".join(x for x in (f"{i}. {it['title']}{stamp}", it["summary"], it["url"]) if x))
    rec(ev.BROWSED, {"via": via, "platform": platform, "total": len(items), "new": len(fresh)})
    return lines, len(items), len(fresh)


def _preview_alt(at) -> str:
    """视频进度预览的说明：大约第几秒。没有时间就空。"""
    if not _is_seconds(at):
        return ""
    return f"大约 {_clock(at)} 的预览"


def _clip_of(structured) -> dict:
    """工作室本地音频没有视频时刻。视频片段的起止不是整数、倒过来、超过上限就拒收。"""
    clip = structured.get("clip") if isinstance(structured, dict) else None
    if not isinstance(clip, dict):
        raise ValueError("没说截的是哪一段")
    if structured.get("media") is True and clip.get("local") is True and len(clip) == 1:
        return {"local": True}
    start, end = clip.get("start"), clip.get("end")
    if not (_is_seconds(start) and _is_seconds(end) and 0 <= start < end
            and end - start <= config.SURF_LISTEN_MAX_SECONDS):
        raise ValueError("截的那一段对不上")
    return {"title": cut(str(clip.get("title") or ""), config.SEEN_TITLE_CHARS),
            "url": cut(str(clip.get("url") or ""), config.SEEN_TITLE_CHARS), "start": start, "end": end}


def _board_alt(cells, real: bool = False) -> str:
    """拼成一张的视频画面的说明（11-10）。进度预览：一格同 _preview_alt，几格写"大约 0:10～15:30 的 16 格进度预览"；
    现截的真画面（real，11-20）：一格写"0:15 那一秒的画面"，几格写"0:05～1:05 那几秒的 2 格画面"。
    电脑一侧交回的不可信：不是非空列表、超过 SURF_BOARD_CELLS_MAX 格、哪一格的 at 不是整数，就空；
    旧记录的格子还带着想看的秒（asked），带了就得是整数列表。"""
    if not isinstance(cells, list) or not 0 < len(cells) <= config.SURF_BOARD_CELLS_MAX:
        return ""
    if not all(isinstance(c, dict) and _is_seconds(c.get("at"))
               and (isinstance(c.get("asked", []), list) and all(_is_seconds(t) for t in c.get("asked", [])))
               for c in cells):
        return ""
    times = [c["at"] for c in cells]
    if real:
        if len(cells) == 1:
            return f"{_clock(times[0])} 那一秒的画面"
        return f"{_clock(min(times))}～{_clock(max(times))} 那几秒的 {len(cells)} 格画面"
    if len(cells) == 1:
        return _preview_alt(cells[0]["at"])
    return f"大约 {_clock(min(times))}～{_clock(max(times))} 的 {len(cells)} 格进度预览"


def _motion_note(motion: images.Motion, video: bool, k: int | None) -> str:
    """动图换成分镜时补的一句（说法同 dfy/look.py，images.motion_words）。video：是 mp4；k：一批里有好几张时，这是第几张。"""
    what, cut = images.motion_words(motion, video)
    if k is None:
        note = f"{what}按时间抽出来的几帧，每格上方是时刻"
    else:
        note = f"第 {k} 张图是{what}按时间抽出来的几帧，每格上方是时刻"
    if cut:
        note += "；" + cut
    return note + "。"


def _is_seconds(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _clock(at: int) -> str:
    minutes, seconds = divmod(max(0, at), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _timed(out: str | Result, structured) -> str | Result:
    """结果说了这段按真实时间要花多久（自制工具的 minutes，工具契约 11-01）：照实告诉它。身体不按这个数让她停，
    接下来做什么由她。"""
    minutes = structured.get("minutes") if isinstance(structured, dict) else None
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
        return out
    note = f"\n这一段有 {minutes:g} 分钟。"
    return Result(out.text + note, out.images) if isinstance(out, Result) else out + note


def _link(url) -> str | None:
    """工具交回的她发的那一条的链接：外面交回的不可信，只认不带空白的 https 链接。"""
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > 500 or any(c.isspace() for c in url):
        return None
    return url


def render_page(page: dict) -> str:
    """一页的版式：标题、网址、第几段 / 共几段、这一段正文、带编号的链接、带编号的图。"""
    kind = "搜索结果" if page["search"] else "网页"
    part = f"（第 {page['part']}/{page['parts']} 段）\n" if page["parts"] > 1 else ""
    links = "\n".join(f"{x['n']}. {x['text']}" for x in page["links"]) or "（没有）"
    out = [f"{kind}：{page['title'] or '（没有标题）'}", f"网址：{page['url']}", part + page["text"],
           f"这一页的链接、按钮和框：\n{links}"]
    if page.get("images"):
        pics = "\n".join(f"{x['n']}. {x['alt'] or '（没写说明）'}" for x in page["images"])
        out.append(f"这一页上的图（只有网页写的说明，要看得点开）：\n{pics}")
    return "\n\n".join(out)


HEAVY = "\n（这张图先放下了）"


def image_dir(x: dict, images_dir: Path) -> Path:
    """工具结果里的图在身体图片目录的哪个子目录：带 dir 的是窥屏的、过眼的（images.folder），
    没带的在 web/（她画的、做的动图，和旧记录里交回的图）。"""
    return images.folder(x, images_dir, WEB_IMAGES)


def api_message(m: dict, images_dir: Path, fresh: bool = True, refused: bool = False, heavy: bool = False,
                keep: bool = False) -> dict:
    """会话里的一条消息发给模型的样子：带图引用的 tool 消息换成 content parts（文字 + 图）。
    图不在了（备份里没带上、回放时没有原图）照实写一句，不让整轮调用失败。
    fresh=False：它已经看过这张图（之后又想过一轮），细节记不清了，只留文字。看过的东西细节会忘，
    也免得每一轮都重传一张最大 8MB 的图；想再看就再点开。
    refused=True：模型刚拒收了这一轮的图（尺寸太极端之类），这一张换成一句没看成、带上尺寸，让它自己切小了再看。
    heavy=True：这一段带着的图太重、模型那头一包收不下了（dfy/core/model_turn.py 的 Request）：图都只留一句，整理完开新一段再看。
    这一句不说"看过了"：最后来的那张她可能还没看到。
    图转成轻的那一份再给（images.light_url）；keep=True 把转好的存在 images_dir 的 SENT_IMAGES 下，下一轮直接读。
    历史 assistant 消息里混进的工具调用标记（<｜｜DSML｜｜…）在发回模型前截掉，免得模型越看越照着吐。"""
    if m.get("role") == "assistant" and isinstance(m.get("content"), str):
        kept, cut = cut_markup(m["content"])
        if cut:
            return m | {"content": kept.rstrip()}
    if "images" not in m:
        return m
    text = m["content"]
    if heavy:
        return {k: v for k, v in m.items() if k != "images"} | {"content": text + "".join(HEAVY for _ in m["images"])}
    if fresh and refused:
        return {k: v for k, v in m.items() if k != "images"} | {
            "content": text + "".join(f"\n（这张图{images.size_note(x, image_dir(x, images_dir))}，太大或太窄长，没看清，切小一点再看）" for x in m["images"])}
    if not fresh:
        return {k: v for k, v in m.items() if k != "images"} | {
            "content": text + "".join("\n（这张图看过了，细节记不清了）" for _ in m["images"])}
    pics = []
    for x in m["images"]:
        try:
            url = images.light_url(x, image_dir(x, images_dir), images_dir / config.SENT_IMAGES if keep else None)
            pics.append({"type": "image_url", "image_url": {"url": url}})
        except OSError:
            text += "\n（这张图现在看不到了）"
    out = {k: v for k, v in m.items() if k != "images"}
    out["content"] = [{"type": "text", "text": text}] + pics
    return out
