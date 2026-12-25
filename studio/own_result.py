"""自制工具的输出协议。把程序最后一行的 JSON、工作室文件和执行提示组装成 MCP 回执。"""

import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from mcp_types import CallToolResult, ImageContent, TextContent

from .workspace import CUT_NOTE, STOPPED, StudioError, Workspace

FILE_MIME = "application/octet-stream"  # get_file 交回的字节不是图，只是借 ImageContent 带着
IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
OWN_IMAGE_MIME = IMAGE_MIME | {".gif": "image/gif"}  # 自制工具交回的图另认 GIF（网上点开的动图）
_IMAGE_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}
OWN_IMAGES = 4  # 自制工具一次最多交回几张图（一条结果里的图都会放进会话）
OWN_MINUTES = 600  # minutes 最多写多少：再长的片子也是一次看一段
OWN_COST_USD = 2.0  # cost_usd 一次最多报多少（身体那边也按这个封顶，dfy/config.py 的 TOOL_COST_MAX_USD）
OWN_WAITING_CHARS = 80  # waiting 那句最长多少字
OWN_HIM_CHARS = 2000  # him（他在页面上做了什么）那句最长多少字
_SOUND_EXT = {".wav", ".mp3", ".ogg", ".opus", ".m4a", ".flac", ".mp4", ".webm"}
_SUFFIXES = "|".join(re.escape(s) for s in sorted(_SOUND_EXT | OWN_IMAGE_MIME.keys()))
# 旧工具会打印「→ 子目录/成品.jpg」等。只认独立路径，不从网址、参数或其他文件名里截取。
_OUTPUT_PATH = re.compile(
    r"""(?:^|[\s：:→，,、（(【\[「"'=])((?:/workspace/)?(?:\./)?[\w@+~-][\w./@+~-]*(?:"""
    + _SUFFIXES + r"""))(?=$|[\s，,。；;）)】\]」"'（(])""", re.I)


def own_result(workspace: Workspace, out: str, *, receipt: bool = False) -> CallToolResult:
    """output = "json" 的自制工具：输出最后一行的 JSON 对象按工具契约交回（设计文档第 5 节，11-01）。
    page / items 交回的形状和官方插件一样，身体照样记见闻、过遮挡；images 是作品目录里的图；minutes 是按真实时间
    要花多久。page 里还可以带 links（[{n, text}]）、images（[{n, alt}]）、part / parts（第几段、共几段）、
    kind（"search" 是搜索结果页）。动手的做法交回 done（一句做了什么）、url（发出去的那一条的链接），
    说不准做没做成写 unsure: true，没做成写 error（原因，交回成出错的结果）。cost_usd 是这一次花的钱，
    waiting 是在等她什么（一句话，空的是不等了）。images 里的一张可以只写路径，也可以写成表：path，加 alt（这张图的说明）、
    cells / real / at（视频画面拼图每格的时刻，身体照它写说明）。sound 是一段声音（path 是作品目录里的文件，
    title、url 是出自哪，start、end 是这一段在原片里从第几秒到第几秒）。图和声音可以一起交回。
    不合契约的部分不交，照实写在文字里，别的照常交回。"""
    status, _, body = out.partition("\n")
    if status.endswith(STOPPED) and not receipt:
        return CallToolResult(content=[TextContent(type="text", text=out)])
    # 评论里的 Unicode 行分隔符可以出现在 JSON 字符串里，不是程序输出的换行。
    lines = [x for x in body.split("\n") if x.strip()]
    # 工作室自己附在输出后面的说明（输出过长截断了、盘满了）不是程序写的：不算进"最后一行"。
    # 以前有这两种说明时最后一行就不是 JSON，整个契约失效（11-13）
    appended = []
    while lines and lines[-1].startswith("（") and lines[-1].endswith("）") and (
            lines[-1] == CUT_NOTE or "超了：先删掉一些东西" in lines[-1]):
        appended.insert(0, lines.pop())
    try:
        data = json.loads(lines[-1]) if lines else None
    except json.JSONDecodeError:
        data = None
    if receipt and (status.endswith(STOPPED) or not isinstance(data, dict)
                    or not (data.get("text") or data.get("done") or data.get("error"))):
        why = "超时了" if status.endswith(STOPPED) else "没收到完整回执"
        return CallToolResult(content=[TextContent(type="text", text=f"{why}，可能已经做了。先看一眼结果再决定要不要重来。")],
                              is_error=True, structured_content={"unsure": True})
    if not isinstance(data, dict):
        why = ("输出超过了上限，最后一行被截掉了：让程序少打一些，把 JSON 那一行留在最后" if CUT_NOTE in appended
               else "可输出最后一行不是一个 JSON 对象")
        return CallToolResult(content=[TextContent(
            type="text", text=out + f"\n（声明了 output = \"json\"，{why}，照原样交回）")])
    notes = ([] if status == "退出状态：0" else [status, *lines[:-1]]) + [x for x in appended if x != CUT_NOTE]
    text = str(data.get("text") or "")
    if isinstance(data.get("error"), str) and data["error"].strip():  # 没做成：身体照"没做成：原因"说
        return CallToolResult(content=[TextContent(type="text", text=data["error"].strip())], is_error=True)
    structured: dict[str, Any] = {}
    _metadata(data, text, structured, notes)
    done = str(data.get("done") or "").strip()
    if done:
        text = "\n".join(x for x in (done, text) if x)
    content = _media(workspace, data, structured, notes)
    text = "\n".join([text, *(f"（{n}）" for n in notes)]).strip()
    if not text and not structured and not content:
        text = "（什么也没交回来）"
    if data.get("unsure") is True:  # 点了、发了却没等到结果：说不准做没做成（同 plugins/common.py 的 Unsure）
        return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True,
                              structured_content=structured | {"unsure": True})
    return CallToolResult(content=[TextContent(type="text", text=text), *content],
                          structured_content=structured or None)


def _metadata(data: dict, text: str, structured: dict, notes: list[str]) -> None:
    page, items = data.get("page"), data.get("items")
    if page is not None:
        if isinstance(page, dict) and isinstance(page.get("url"), str) and page["url"].strip():
            # 身体按页给它看（标题、网址、正文），工具自己写的 text 放在正文前面，一起过遮挡
            body_text = "\n\n".join(x for x in (text, str(page.get("text") or "")) if x.strip())
            structured["page"] = {"title": str(page.get("title") or ""), "url": page["url"].strip(),
                                  "text": body_text,
                                  "links": [x for x in page.get("links") or () if isinstance(x, dict)]
                                  if isinstance(page.get("links"), list) else []}
            if isinstance(page.get("images"), list):
                structured["page"]["images"] = [x for x in page["images"] if isinstance(x, dict)]
            for key in ("part", "parts"):
                if isinstance(page.get(key), int) and not isinstance(page.get(key), bool):
                    structured["page"][key] = page[key]
            if page.get("kind") == "search":
                structured["page"]["kind"] = "search"
        else:
            notes.append("page 要是一张表，带 url（还有 title、text），这次没交")
    if items is not None:
        if "page" in structured:
            notes.append("page 和 items 一次只交一样，items 没交")
        elif isinstance(items, list):
            structured["items"] = [x for x in items if isinstance(x, dict)]
            structured["source"] = str(data.get("source") or "")
        else:
            notes.append("items 要是一组表（title、url、summary、published），这次没交")
    for key, limit in (("minutes", OWN_MINUTES), ("cost_usd", OWN_COST_USD)):
        value = data.get(key)
        if value is None:
            continue
        if type(value) in (int, float) and 0 <= value <= limit:
            structured[key] = value
        else:
            notes.append(f"{key} 要是 0 到 {limit} 的数")
    if isinstance(data.get("him"), str) and data["him"].strip():  # 他在页面上做了什么：身体推给她
        structured["him"] = data["him"].strip()[:OWN_HIM_CHARS]
    if isinstance(data.get("waiting"), str):
        structured["waiting"] = data["waiting"].strip()[:OWN_WAITING_CHARS]
    if isinstance(data.get("url"), str) and data["url"].strip():
        structured["url"] = data["url"].strip()


def printed_media(workspace: Workspace, out: str, started: int, listen: bool) -> CallToolResult:
    """旧的图像、影音工具仍输出文字。只取它这一次明确报出的新成品，不扫作品目录。"""
    data: dict = {"images": []}
    notes = []
    structured = {}
    if out.startswith("退出状态：0\n"):
        for match in _OUTPUT_PATH.finditer(out):
            path = Path(match[1].removeprefix("/workspace/"))
            if path.is_absolute() or any(p.startswith(".") for p in path.parts):
                continue
            name = path.as_posix()
            if path.suffix.lower() in _SOUND_EXT:
                if listen and "sound" not in data:
                    data["sound"] = {"path": name}
            elif name not in data["images"] and len(data["images"]) < OWN_IMAGES:
                data["images"].append(name)
        if listen and "sound" not in data:
            notes.append("这次没有交回可听的音频文件")
    content = _media(workspace, data, structured, notes, started=started)
    text = "\n".join([out, *(f"（{n}）" for n in notes)])
    return CallToolResult(content=[TextContent(type="text", text=text), *content],
                          structured_content=structured or None)


def _media(workspace: Workspace, data: dict, structured: dict, notes: list[str],
           *, started: int | None = None) -> list[ImageContent]:
    """声音占第一项，后面按 frames 顺序放图。某一项读不了不影响其他项。"""
    content: list[ImageContent] = []
    frames = []
    sound = data.get("sound")
    if sound is not None:
        try:
            if not isinstance(sound, dict):
                raise StudioError("sound 要是一张表，带 path、start、end")
            clip = ({"local": True} if started is not None else
                    {k: sound.get(k) for k in ("title", "url", "start", "end")})
            raw = workspace.take(str(sound.get("path") or ""), started=started)
            content.append(ImageContent(type="image", mime_type=FILE_MIME,
                                        data=base64.b64encode(raw).decode()))
            structured["clip"] = clip
            structured["media"] = True
        except (StudioError, OSError) as exc:
            notes.append(f"声音没交：{exc}")
    images = data.get("images")
    if not isinstance(images, list):
        return content
    for spec in images[:OWN_IMAGES]:
        path = spec.get("path") if isinstance(spec, dict) else spec
        try:
            pic, mime = workspace.take_image(str(path), OWN_IMAGE_MIME, started=started)
        except (StudioError, OSError) as exc:
            notes.append(f"图 {path} 没交：{exc}")
            continue
        ext = _IMAGE_EXT[mime]
        more = {k: spec[k] for k in ("alt", "cells", "real", "at") if k in spec} if isinstance(spec, dict) else {}
        frames.append({"file": f"{hashlib.sha256(pic).hexdigest()}.{ext}", "type": mime} | more)
        content.append(ImageContent(type="image", data=base64.b64encode(pic).decode(), mime_type=mime))
    if frames:
        structured["frames"] = frames
    return content
