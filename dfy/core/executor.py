"""同步「手脚层」（路线 3 第一阶段）：用不思考的 DeepSeek Flash 把主大脑的自然语言意图翻译成精确工具调用。

主大脑只看简短名片，调用 use(block, say, text?)：
- say == "接着看"：零延迟短路直接调 more，不调模型。
- 普通调用：手脚层拿着这一块工具的真实参数表、附注（表情清单 / 工作室说明）和群名清单，
  同步调一次不思考 deepseek-flash（json_mode），输出三选一：
  1. {"tool": "<里层工具名>", "args": {...}, "left": "..."}：把 "$TEXT" 机械替换为原封不动的 text，经原有校验与安全闸门执行；
     若参数校验被拒，最多在手脚层静默自纠重试 config.HAND_RETRIES 次，不打扰主大脑。
     一次只调一个工具：意图里托了几件事时，left 是这一次没做的那些，接在结果后面照实告诉她。
  2. {"manual": true}：主大脑明确要看这块工具的完整说明或表情清单时，按需返回。
  3. {"ask": "<缺少什么>"}：缺关键信息或有歧义时严禁瞎猜，原样反问主大脑。

同步执行，不另开后台线程，绝不抢浏览器、不写乱事件表；每次模型调用记入 model_call(role="hand") 与 model_io，
支持 100% 离线回放。后续若扩展到路线 3 第二阶段（多步机械浏览/检索），只需把内部单步扩成有上限循环，
主大脑接口 use(block, say, text) 不变。
"""

import json
import re
from collections.abc import Callable
from typing import Any

from .. import config, events as ev, pointing
from ..llm import DeepSeek, LLMError
from ..phone import app_of
from ..state import chatting
from ..tools import Result, refs
from ..tools.archive import _strip_mentions, _when, recent_seen
from .cards import MORE, Block, Cards

LEFT = "还有「{left}」没做，要做就再说一次。"  # 接在结果后面（由 Gemini 写，见设计文档第 7 节"给她的话怎么写"）
_SEQ_REF = re.compile(r"^#(\d+)$")
_REF_FIELDS = {
    "say_in": "reply",
    "message_him": "reply",
    "react_in_group": "which",
    "react_to_message": "which",
    "listen_group_voice": "which",
    "look_group_image": "which",
}
_PICTURE_FIELDS = {  # 哪个参数指一张图
    "collect": "which",
    "collection_look": "which",
    "collection_to_studio": "which",
    "send": "what",
    "animate": "what",
    "his_to_studio": "which",
}
_SAYS_PICTURE = re.compile(r"图|头像|照片|[那这]张")
_SAYS_OTHER = re.compile(r"语音|录音|音频|文件")
_CLOCK = re.compile(r"(?<!\d)(\d{1,2})[:：](\d{2})(?!\d)")
_PICK_PICTURE = (
    "\n指私信或群里看过的图：先照她说的发图人、时间和内容，从 user 附带的「近期的图」里选出那一张，"
    "填成「看过的图:#编号」（这时不用填 group 和 n）。单子里没有那一张，才写「看过的图:」加图里看到的词；"
    "拿不准是哪一张就返回 ask。"
)
_GROUP_NOISE_GRAMS = frozenset({"群里", "这个", "那个", "消息", "最近", "刚才", "一下", "一条"})
_NO_REPLY_CUES = ("不要引用", "不引用", "别引用", "不用引用", "不要回复")
_DM_TARGET_CUES = ("引用", "那条", "那句", "哪条", "哪句", "这条", "这句", "刚才", "前面", "上面", "之前", "早先",
                   "回应", "表情", "赞", "react", "语音")


def _forbids_reply(say: str) -> bool:
    return any(k in say for k in _NO_REPLY_CUES)


def _dm_wants_target(say: str) -> bool:
    """私信是 1 对 1 聊天：只有明确指明要引用/定位某条消息或回应/听语音时，才提供 #seq 并允许填 reply。"""
    if _forbids_reply(say):
        return False
    low = say.lower()
    return any(k in low for k in _DM_TARGET_CUES)

_SYSTEM_HEAD = (
    "你是小雨的手脚执行层，只负责把她的自然语言意图准确翻译成当前工具块里的一次底层工具调用。\n"
    "必须只输出合法 JSON 对象，且只能是以下三种之一：\n"
    '1. 执行工具：{"tool": "<工具名>", "args": {<符合该工具参数表的参数>}}\n'
    '2. 她明确要查看这块工具的详细说明、用法、手册或表情包名单：{"manual": true}\n'
    '3. 缺少必填信息或存在明显歧义：{"ask": "<简短直接说明缺了什么或哪里需要确认>"}\n\n'
    "硬规则：\n"
    "- 只能选用下方列出的本块工具名，严禁编造不存在的工具名或参数名。\n"
    "- 严禁瞎猜缺失的关键信息（尤其是发送目标群/人、要说的话、文件路径、网址、删除对象）；拿不准必须返回 ask。\n"
    f"- 若她提供了「原文透传内容」，请把需要填入该长正文/原话的字符串参数值写成精确占位符 \"{config.HAND_TEXT_TOKEN}\"，"
    "程序会原封不动替换，绝对不要在 JSON 里复述或改写她的原话或代码。\n"
    "- 一次只能调用一个工具。她的意图里托了几件事、这一次调用做不完时，先做第一件，"
    "并在同一个 JSON 里加上 \"left\": \"<这一次没做的那些事，照她的说法简短写>\"。"
    "例如「看看 A 群和 B 群」→ 先看 A 群，left 写「看看 B 群」。一次就全做到了的不写 left；"
    "原因、语气、背景说明和参数里已经写进去的内容都不算没做。\n"
    "- 参数类型必须严格符合 schema（例如 integer 写数字不加引号，boolean 写 true/false）。\n"
    "- 若所选工具带有 why 或 share_why 等“为什么往外发/设为表情包”的可选参数，且她的意图里提到了原因（如“他发来让我用的”“想给大家看”），务必提取填入，不要漏掉。"
)


def _block_prompt(cards: Cards, block: Block, hands: Any) -> str:
    """拼出手脚层这一块工具的完整系统提示：每个底层工具的精确名字、说明、JSON schema 与附注。"""
    lines = [_SYSTEM_HEAD, f"\n当前工具块：「{block.name}」（{block.when}）", "\n可用工具列表："]
    for a in block.actions:
        t = cards.toolbox.get(a.tool)
        if t is None:
            continue
        bare = f" / {block.bare(a)}" if block.prefix and block.bare(a) != a.do else ""
        lines.append(f"- tool=\"{t.name}\"（做法「{a.do}」{bare}）：{t.describe}")
        lines.append(f"  params_schema: {json.dumps(t.params, ensure_ascii=False)}")
    extra = cards.extra(block.name)
    if extra:
        lines.append(f"\n附注：\n{extra}")
    if block.name == "画画":
        lines.append(
            "\n没有原文透传内容时，prompt 照她的描述原样整理，不添加她没说的画风词，如“卡通角色插画”。"
            "改上一张、刚才那张或照他或群里刚发的图画时，必须从「近期的图」选对应路径或看过的图:#编号"
            "放进 refs，待修改的图放第一张。对不上就返回 ask，不能丢掉参考图直接画。"
        )
    if block.name in ("画画", "收藏", "聊天"):
        lines.append(_PICK_PICTURE)
    if block.name == "收藏":
        lines.append(
            "\n补充：「近期的图」里没有、又是他私信发来的，which 填图里看到的词、那条消息里的话，或直接写「他」（不要填他的网名/昵称）；"
            "若同时起表情包名且她的意图里提到了他允许/拿去用的原因，请填进 share_why（起表情包名工具填 why）。"
        )
    # 「群」「聊天」块补充当前已加入的群名，避免她写简称（如「卡牌群」）时手脚层不认识全称
    if block.name in ("群", "聊天"):
        groups = getattr(getattr(hands, "state", None), "groups", None) or ()
        items = groups.values() if isinstance(groups, dict) else groups
        names = [g.name for g in items if getattr(g, "name", "")]
        if names:
            hint = "当前所在的群（往群里发时 group 参数请填精确群名；发给他时不填 group）：" if block.name == "聊天" else \
                "当前所在的群（group 参数请填精确群名）："
            lines.append("\n" + hint + "、".join(names))
        if block.name == "群":
            # 她这会儿在哪个群里聊着（刚看过、刚说过话）：她没写群名时指的就是它；不在哪个群里就只能反问（12-05 起，以前会猜错群）
            now = hands.rec.clock.now()
            talking = max((g for g in items if chatting(g, now)), key=lambda g: g.talk_at, default=None)
            lines.append(f"她这会儿正在群「{talking.name}」里聊着：意图里没写群名时，group 填这个群。" if talking else
                         "她这会儿没在哪个群里聊：意图里没写是哪个群时，必须返回 ask，不许自己挑一个群。")
            lines.append(
                "引用/定位消息规则（严格遵守）：只有当她的意图明确要回复某人或某条消息"
                "（例如「回 NightOwl」「回小雷」「回他」「回复刚才问 XX 的那条」「给某条加回应/听语音/看图」）时，"
                '才从 user 附带的「近期已看消息」列表中选出对应那一条，将 reply 或 which 精确填成该条编号（如 "#123"）；'
                "严禁只把发言人名字填进 reply；只是「在群里说：…」顺着聊时，一律不要填 reply。"
            )
        else:
            lines.append(
                "引用/定位消息规则（严格遵守）：私信是 1 对 1 聊天，默认严禁填 reply！"
                "只有当她的意图明确指定要引用前面某一条特定消息（如「引用他说 XX 那句」「回他刚才说好看那句」）"
                '或给某条加回应时，才从列表中选对应 #编号 填进 reply / which；'
                "只是「跟他说：…」「发给他：…」顺着聊时，一律不要填 reply。"
            )
    return "\n".join(lines)


def _one_line(payload: dict) -> str:
    """把一条消息压成给手脚层看的单行摘要，保留含图/含语音提示。"""
    text = " ".join(str(payload.get("text") or "").split())
    if len(text) > config.HAND_RECENT_CHARS:
        text = text[:config.HAND_RECENT_CHARS] + "…"
    tags = []
    if payload.get("images") and "图" not in text:
        tags.append("含图")
    if payload.get("voices") and "语音" not in text:
        tags.append("含语音")
    if payload.get("files") and "文件" not in text:
        tags.append("含文件")
    suffix = f" [{'/'.join(tags)}]" if tags else ""
    return (text or "（无文字）") + suffix


def _target_groups(hands: Any, say: str) -> list:
    """根据主大脑自然语言意图定位目标群：先精确群名，再双字重合（唯一命中），最后退回正在聊的群。"""
    groups = getattr(getattr(hands, "state", None), "groups", None) or ()
    all_groups = list(groups.values() if isinstance(groups, dict) else groups)
    if not all_groups:
        return []
    say_plain = pointing.plain(say)
    exact = [g for g in all_groups if getattr(g, "name", "") and pointing.plain(g.name) in say_plain]
    if exact:
        return exact
    if len(say_plain) >= 2:
        grams = {say_plain[i:i + 2] for i in range(len(say_plain) - 1)} - _GROUP_NOISE_GRAMS
        if grams:
            scored = [g for g in all_groups if getattr(g, "name", "") and any(bg in pointing.plain(g.name) for bg in grams)]
            if len(scored) == 1:
                return scored
    now = hands.rec.clock.now()
    talking = max((g for g in all_groups if chatting(g, now)), key=lambda g: g.talk_at, default=None)
    return [talking] if talking is not None else []


def _recent_pictures(hands: Any, *, drawing: bool) -> tuple[str, dict[int, refs.SeenPicture], list[str]]:
    """近期的图，带编号给手脚层挑（不给她看）。drawing：画画用，带上她画过的、不带动图（当不了参考）。"""
    lines = []
    paths, seqs = [], {}
    log = hands.rec.log
    for e in log.latest(ev.DRAW) if drawing else ():
        p = e.payload
        path = p.get("path")
        if p.get("error") or not path or path in paths:
            continue
        paths.append(path)
        lines.append(f"{path}：{pointing.clip(p.get('prompt', ''), 40)}")
        if len(paths) == 3:
            break
    listed = set()
    for e in log.latest(ev.LOOK, ev.GROUP_LOOK):
        got, _ = refs.seen_event(log, hands.images_dir, e)
        if got is None or (drawing and got.moving) or (got.message.seq, got.file) in listed:
            continue
        listed.add((got.message.seq, got.file))  # 扫过一眼又细看的只列一次
        seqs[e.seq] = got
        lines.append(f"看过的图:#{e.seq}：{refs.sent(got)} {got.source}"
                     f"{'：' if got.avatar else '发的动图：' if got.moving else '发的'}"
                     f"{pointing.clip(got.about, 50)}")
        if len(seqs) == config.HAND_RECENT_PICTURES:
            break
    return ("\n\n近期的图（各类从新到旧）：\n" + "\n".join(lines) if lines else ""), seqs, paths


def _recent_context(block_name: str, hands: Any, say: str) -> tuple[str, set[int], set[str], list[str],
                                                                  dict[int, refs.SeenPicture], list[str]]:
    text, seqs, speakers, bodies = _recent_messages(block_name, hands, say)
    looks, paths = {}, []
    if hasattr(hands, "rec") and (block_name in ("画画", "收藏") or (block_name == "聊天" and _SAYS_PICTURE.search(say))):
        pictures, looks, paths = _recent_pictures(hands, drawing=block_name == "画画")
        text += pictures
    return text, seqs, speakers, bodies, looks, paths


def _recent_messages(block_name: str, hands: Any, say: str) -> tuple[str, set[int], set[str], list[str]]:
    """为「群 / 聊天」块组装放在 user prompt 里的近期已看消息（不碰 system prompt，保住缓存命中率）。"""
    if block_name not in ("群", "聊天") or not hasattr(hands, "rec") or not hasattr(hands, "state"):
        return "", set(), set(), []
    if _forbids_reply(say) or (block_name == "聊天" and not _dm_wants_target(say)):
        return "", set(), set(), []
    sections: list[str] = []
    valid_seqs: set[int] = set()
    speaker_plains: set[str] = set()
    clean_bodies: list[str] = []

    if block_name == "聊天":
        items = recent_seen(hands, group=None, limit=config.HAND_RECENT_MESSAGES)
        if items:
            lines = []
            for e, _ in items:
                p = e.payload
                t = _when(e).astimezone(config.LIFE_TZ).strftime("%H:%M")
                app = config.CHAT_APP_NAMES.get(app_of(p.get("platform_id", "")), "")
                who_tag = f"他（{app}）" if app else "他"
                lines.append(f"[#{e.seq}] {t} {who_tag}：{_one_line(p)}")
                valid_seqs.add(e.seq)
                clean_bodies.append(pointing.plain(p.get("text", "")))
            speaker_plains.add(pointing.plain("他"))
            sections.append("他的近期已读私信：\n" + "\n".join(lines))
    else:
        for g in _target_groups(hands, say):
            items = recent_seen(hands, group=g, limit=config.HAND_RECENT_MESSAGES)
            if not items:
                continue
            names = ({who for _, who in items if who}
                     | {e.payload.get("author", "") for e, _ in items}
                     | {e.payload.get("me", "") for e, _ in items})
            lines = []
            for e, who in items:
                p = e.payload
                t = _when(e).astimezone(config.LIFE_TZ).strftime("%H:%M")
                lines.append(f"[#{e.seq}] {t} {who}：{_one_line(p)}")
                valid_seqs.add(e.seq)
                if who:
                    speaker_plains.add(pointing.plain(who))
                if p.get("author"):
                    speaker_plains.add(pointing.plain(p["author"]))
                clean_bodies.append(pointing.plain(_strip_mentions(p.get("text", ""), names)))
            speaker_plains.add(pointing.plain("他"))
            sections.append(f"群「{g.name}」近期已看消息：\n" + "\n".join(lines))

    if not sections:
        return "", valid_seqs, speaker_plains, clean_bodies
    head = (
        "\n\n近期已看消息（由旧到新；仅供参考：仅当意图明确要求回复某人/引用某条/回应/听语音/看图时"
        "才填对应 #编号；普通顺着发消息一律不要填 reply）：\n"
    )
    return head + "\n\n".join(sections), valid_seqs, speaker_plains, clean_bodies


def _picture_problem(hands: Any, ref: refs.Ref, say: str, looks: dict[int, refs.SeenPicture],
                     group: str = "") -> str | None:
    """她指的看过的图有没有认准：编号要在近期的图里；写词的，对上的那张要和她说的时间、发图人合得上。
    词是在一周的图里找的，她说「11:40 那张紫发的」，会对上昨天另一张写着紫发的。"""
    if refs.numbered(ref.which):
        number = ref.which.strip()[1:]
        if len(number) > 19 or int(number) not in looks:
            return "近期的图里没有这个看图编号，请选对应的看过的图:#编号，或返回 ask"
        return None
    if not looks:
        return None
    g = next((g for g in hands.state.groups if g.name == group), None)
    got, _ = refs.find_seen(hands.rec.log, hands.images_dir, ref.which, group=g)
    if got is None:
        return "写的词没对上看过的图，请从近期的图里选对应的看过的图:#编号，对不上就返回 ask"
    clocks = {f"{int(h):02d}:{m}" for h, m in _CLOCK.findall(say)}
    said = pointing.plain(say)
    for part in (lambda x: refs.sent(x)[-5:] in clocks, lambda x: _sender_named(x, said)):
        fits = [seq for seq, x in looks.items() if part(x)]
        if fits and not part(got):
            return (f"写的词对上的是{got.source} {refs.sent(got)} 发的另一张，和她说的不符；像是 "
                    f"{'、'.join(f'看过的图:#{seq}' for seq in fits)}，请选对应的那张，拿不准就返回 ask")
    return None


def _sender_named(got: refs.SeenPicture, said: str) -> bool:
    """她的话里提没提到发这张图的人。群名片后面括号里的（比如"(bug,建议,@我)"）她不会念，不算。"""
    name = pointing.plain(re.split(r"[(（]", got.message.payload.get("author") or "")[0])
    return len(name) >= 2 and name in said


def _draw_ref_problem(hands: Any, filled: dict, say: str, valid_look_seqs: dict[int, refs.SeenPicture],
                      valid_draw_paths: list[str]) -> str | None:
    raw = filled.get("refs", [])
    if not isinstance(raw, list) or not all(isinstance(r, str) for r in raw):
        return "refs 要填参考图列表，对不上就返回 ask"
    items = [refs.parse(r) for r in raw]
    seen = None
    for i, ref in enumerate(items):
        if ref.kind == refs.SEEN:
            if problem := _picture_problem(hands, ref, say, valid_look_seqs):
                return problem
            if i == 0 and (m := _SEQ_REF.fullmatch(ref.which)):
                seen = valid_look_seqs[int(m[1])]
    # 改图时只认第一张，后面的人设、配色等参考不能替代原图。
    previous = re.search(r"上一张|刚才[那这]张", say)
    his = re.search(r"他刚?发的|照他发", say)
    group = re.search(r"群里刚?发的", say)
    chat = his or group or "刚看过的" in say
    collected = re.search(r"收藏夹|收藏里|收藏的|收藏[:：]", say)
    edit = re.search(r"照着改|在这张上改", say) or ("改" in say and (previous or chat or collected))
    if edit:
        items = items[:1]
        if (chat and collected) or ("上一张" in say and (chat or collected)):
            return "有几种来源的图，拿不准要改哪一张请返回 ask"
        if chat:
            if not seen or (group and seen.his_dm) or (his and not (seen.his_dm or seen.message.payload.get("him"))):
                return "请把对应来源的看过的图:#编号放进 refs 第一张，对不上就返回 ask"
            return None
        if collected:
            if not items or items[0].kind != refs.COLLECTED or not items[0].which:
                return "请把要改的收藏图放进 refs 第一张，对不上就返回 ask"
            return None
        if "上一张" in say:
            valid_draw_paths = valid_draw_paths[:1]
    paths = {r.which for r in items if r.kind == refs.STUDIO and r.which}
    if previous or edit:
        if not any(path in valid_draw_paths or path in say for path in paths):
            return "请把要改的那张画的工作室路径放进 refs 第一张，对不上就返回 ask"
    if chat or re.search(r"那张立绘|那张图|照这张", say):
        if not paths and not any(r.kind in (refs.SEEN, refs.COLLECTED) and r.which for r in items):
            return "请从近期的图里选对应的看过的图:#编号放进 refs，对不上就返回 ask"
    return None


def _ref_problem(hands: Any, tool_name: str, filled: dict, valid_seqs: set[int],
                 speaker_plains: set[str], clean_bodies: list[str], say: str = "",
                 valid_look_seqs: dict[int, refs.SeenPicture] | None = None,
                 valid_draw_paths: list[str] | None = None) -> str | None:
    """拦截未要求引用时擅自填 reply、编造的 #seq，或把人名直接塞进群 reply/which 的错误，触发静默自纠。"""
    if tool_name == "draw":
        return _draw_ref_problem(hands, filled, say, valid_look_seqs or {}, valid_draw_paths or [])
    if raw := str(filled.get(_PICTURE_FIELDS.get(tool_name)) or "").strip():
        ref = refs.parse(raw)
        if tool_name == "collect" and ref.kind != refs.SEEN:  # 收藏的 which 只指看过的图，前缀可以不写
            ref = refs.Ref(refs.SEEN, raw, raw)
        if (tool_name == "his_to_studio" and ref.kind != refs.SEEN
                and _SAYS_PICTURE.search(say) and not _SAYS_OTHER.search(say)):
            return "她说的是图，这样填会拿成语音或文件；请从近期的图里选对应的看过的图:#编号，对不上就返回 ask"
        return _picture_problem(hands, ref, say, valid_look_seqs or {},
                                str(filled.get("group") or "")) if ref.kind == refs.SEEN else None
    field = _REF_FIELDS.get(tool_name)
    if not field:
        return None
    val = str(filled.get(field) or "").strip()
    if not val:
        return None
    if field == "reply":
        if _forbids_reply(say):
            return "她明确要求不要引用或回复具体消息，请去掉 reply 参数重发"
        if tool_name == "message_him" and not _dm_wants_target(say):
            return "私信里她只是顺着跟他说，没有指定要引用哪一条旧消息，请去掉 reply 参数重发"
    if not valid_seqs:
        return None
    if m := _SEQ_REF.fullmatch(val):
        if int(m.group(1)) not in valid_seqs:
            return f"近期已看消息列表里没有编号 {val}，请只选用列表中真实存在的 #编号，或者改填原话片段 / ask"
        return None
    if tool_name in ("say_in", "react_in_group"):
        p = pointing.plain(val)
        exact_speaker = p in speaker_plains
        partial_speaker = (len(p) >= 2 and any(p in sp for sp in speaker_plains)
                           and not any(p in body for body in clean_bodies))
        if exact_speaker or partial_speaker:
            sample = max(valid_seqs)
            return f'不要把人名「{val}」直接填进 {field}，请从近期已看消息列表里选出对应那条的 #编号（如 "#{sample}"）'
    return None


def _user_prompt(say: str, verbatim: str | None, recent: str = "", *, whole: bool = False) -> str:
    """whole：原文整段给它看（画画：参考图和画幅要看原文里穿什么、什么构图才选得对）；平时只给开头几个字。"""
    token = config.HAND_TEXT_TOKEN
    if verbatim is None:
        base = f"意图：{say}\n（本次未提供原文透传内容，请直接从意图提取参数，严禁使用 \"{token}\"）"
    elif whole:
        base = (f"意图：{say}\n"
                f"已提供原文透传内容，全文如下，供你看懂要画什么、选参考图和画幅：\n<原文>\n{verbatim}\n</原文>\n"
                f"prompt 直接设为 \"{token}\"，不要复述或照抄。")
    else:
        preview = verbatim[:config.HAND_PREVIEW_CHARS].replace("\n", "\\n")
        base = (f"意图：{say}\n"
                f"已提供原文透传内容（共 {len(verbatim)} 字，开头：{preview!r}）："
                f"请把对应的正文/原话/代码参数值直接设为 \"{token}\"，不要复述或照抄。")
    return base + recent


def _walk_strings(obj: Any):
    """递归产出参数结构里的所有字符串（含字典键与值），供占位符守卫全面检查。"""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_strings(item)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield k
            yield from _walk_strings(v)


def _verbatim_problem(raw_args: dict, say: str, verbatim: str | None, tool_name: str = "") -> str | None:
    """双向占位符硬守卫：杜绝未传 text 时泄漏字面量 $TEXT，也杜绝传了 text 时漏用 $TEXT 照抄截断预览。"""
    token = config.HAND_TEXT_TOKEN
    strings = list(_walk_strings(raw_args))
    if verbatim is None:
        for s in strings:
            if token in s and (token not in say or (s.strip() == token and say.strip() != token)):
                return (f"本次她没有提供「原文透传内容」，不能在参数里写占位符 \"{token}\"，"
                        "请直接把她意图里的内容填进参数（缺信息则改回 ask）")
        return None
    if tool_name == "draw" and raw_args.get("prompt") != token:
        return f'画画的 prompt 必须只填 "{token}"，前后不要添加任何文字'
    if not any(token in s for s in strings):
        return (f"她提供了「原文透传内容」，但 args 里没有出现占位符 \"{token}\"，"
                f"请把需要填入该长正文/原话/代码的参数值设为 \"{token}\"（不要复述或照抄预览）")
    return None


def _inject_verbatim(obj: Any, verbatim: str | None) -> Any:
    """递归把占位符 "$TEXT" 原封不动替换成她亲手写的原文，不经过模型转抄。"""
    if verbatim is None:
        return obj
    token = config.HAND_TEXT_TOKEN
    if isinstance(obj, str):
        return verbatim if obj == token else obj.replace(token, verbatim)
    if isinstance(obj, list):
        return [_inject_verbatim(x, verbatim) for x in obj]
    if isinstance(obj, dict):
        return {k: _inject_verbatim(v, verbatim) for k, v in obj.items()}
    return obj


def _parse_reply(raw: str) -> dict | None:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _with_left(out: "str | Result", left: Any) -> "str | Result":
    """意图里这一次没做的那些，接在结果后面。"""
    left = left.strip() if isinstance(left, str) else ""
    if not left:
        return out
    note = "\n" + LEFT.format(left=left)
    return Result(out.text + note, out.images) if isinstance(out, Result) else out + note


def execute(ds: DeepSeek | None, cards: Cards, hands: Any, args: dict, *, night: bool,
            on_start: Callable[[str, str], None] | None = None,
            shape: Callable[[str, "str | Result"], "str | Result"] | None = None) -> tuple[str | None, "str | Result"]:
    """同步执行一次自然语言 use(block, say, text?) 调用。"""
    say = str(args.get("say") or "").strip()
    block_name = str(args.get("block") or "").strip()
    raw_text = args.get("text")
    verbatim = raw_text if isinstance(raw_text, str) and raw_text != "" else None

    if not say:
        return None, "用工具 没做：请在 say 里写明想做什么。"
    if say == MORE:
        return cards.call(hands, {"block": block_name, "do": MORE}, night=night, on_start=on_start, shape=shape)

    block = cards.lookup(block_name)
    if block is None:
        return None, f"用工具 没做：没有叫\"{block_name}\"的工具块。现在有：{'、'.join(cards.blocks)}。"
    if ds is None:
        return None, "用工具 没做成：手脚层未接上模型。"

    actions_by_tool = {a.tool: a for a in block.actions}
    recent_text, valid_seqs, speaker_plains, clean_bodies, look_seqs, draw_paths = _recent_context(block.name, hands, say)
    messages = [
        {"role": "system", "content": _block_prompt(cards, block, hands)},
        {"role": "user", "content": _user_prompt(say, verbatim, recent_text, whole=block.name == "画画")},
    ]

    last_problem = ""
    for attempt in range(config.HAND_RETRIES + 1):
        try:
            reply_text = ds.chat("hand", config.HAND_MODEL, messages, thinking=False,
                                 max_tokens=config.HAND_MAX_TOKENS, json_mode=True)
        except LLMError as e:
            return None, f"用工具 没做成：手脚层暂时没响应（{str(e)[:80]}）。"

        data = _parse_reply(reply_text)
        if data is None:
            last_problem = "返回内容不是合法 JSON 对象"
        elif data.get("manual"):
            cards.read.add(block.name)
            return None, cards.manual(block.name)
        elif data.get("ask"):
            return None, f"用工具 需要确认：{str(data['ask']).strip()}"
        else:
            tool_name = str(data.get("tool") or "").strip()
            action = actions_by_tool.get(tool_name)
            # 有时漏写 args 这一层、参数直接跟在 tool 旁边：意思没有歧义，照样认，下面照常校验
            raw_tool_args = data["args"] if "args" in data else {
                k: v for k, v in data.items() if k not in ("tool", "manual", "ask", "left")}
            if action is None:
                last_problem = f"本块没有叫 {tool_name!r} 的工具（可选：{', '.join(actions_by_tool)}）"
            elif raw_tool_args is not None and not isinstance(raw_tool_args, dict):
                last_problem = f"args 必须是一个 JSON 对象，收到的是 {raw_tool_args!r}"
            else:
                raw_dict = raw_tool_args or {}
                v_err = _verbatim_problem(raw_dict, say, verbatim, tool_name)
                if v_err is not None:
                    last_problem = v_err
                else:
                    filled = _inject_verbatim(raw_dict, verbatim)
                    r_err = _ref_problem(hands, tool_name, filled, valid_seqs, speaker_plains, clean_bodies, say,
                                         look_seqs, draw_paths)
                    if r_err is not None:
                        last_problem = r_err
                    else:
                        raw_json = json.dumps(filled, ensure_ascii=False)
                        why = cards.toolbox.refusal(tool_name, raw_json, night=night)
                        if why is None:
                            name, out = cards.run_inner(hands, block, action, filled, night=night,
                                                        on_start=on_start, shape=shape, with_manual=False)
                            return name, _with_left(out, data.get("left"))
                        last_problem = why

        if attempt < config.HAND_RETRIES:
            messages.append({"role": "assistant", "content": reply_text})
            messages.append({"role": "user", "content": (
                f"刚才那次不对：{last_problem}。请对照工具参数表修正一次；"
                '如果确实缺必要信息请改回 {"ask": "..."}。'
            )})

    return None, f"用工具 没做（{block.name}）：{last_problem}"
