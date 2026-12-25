"""她手上的：交给模型的工具表（框架图"她手上的：开会话时交给模型，之后不变"）。

说就是正文，不是工具；这轮不想说话也不做事，调「安静」（quiet），留在她自己的记录里，不发、不念
（12-03 替掉带 text 参数的 think，免得把要说的话写进参数吞掉）。手上没事了身体就让她歇着回体力，不另有「歇」
（dfy/core/life.py 的 _still）。其余固定这几样：面对面（在哪台、说话用字还是出声、看不看、听不听）、
安静、做动作、睡、整理、翻、记、用工具。11-19 起「面对面」替掉了切文字语音、看、听三样（客户端只管面对面，三条线两头各管自己那一头，
docs/新框架/客户端状态.html）。
这张表永远是这几样、这个顺序、这些说法：加工具、改工具只动名片和说明（dfy/core/cards.py），表不动，缓存不断。
这里只定名字、说明和参数；做的时候怎么接（歇、睡、整理是身体的事，翻、记接现有的 recall / read_day / revise ……，
用工具交给 cards），在主循环里（dfy/core/life.py）。
"""

from dataclasses import dataclass

from .. import config

FACE, QUIET, MOVE, SLEEP, TIDY, RECALL, NOTE, USE = (
    "face", "quiet", "move", "sleep", "tidy", "recall", "note", "use")
HOME = "自己这边"  # 「面对面」的 at 写这个是回自己这边
# 跟着这一轮的话的：工具调用本来就等这一轮的话说完（那台回了"说了"）才做；话没全说出口（判成接不上没发、
# 被插话停住、没说出去、不确定说出来没有），它们也不做
WITH_WORDS = (MOVE,)

# 记：写哪一份 → 里层的工具（revise 的 doc 照它原来的说法）
NOTE_DOCS = ("今日已经发生", "日记", "约定", "长期记忆", "学到的", "说话方式", "自传", "我和他", "认识的人")


@dataclass(frozen=True)
class Spec:
    name: str
    describe: str
    params: dict


def _obj(props: dict, required: tuple[str, ...] = ()) -> dict:
    return {"type": "object", "properties": props, "required": list(required)}


SPECS: tuple[Spec, ...] = (
    Spec(FACE, "调整和他面对面（我在客户端上、他也在那台前）的状态。去哪台、什么时候过去由我自己定；待在那台就是陪着他，"
               "我去逛、去做东西或去睡时会自动回自己这边，想接着陪他再过去。文字线一直通；"
               "说可选文字或语音，看决定要不要收他给的画面，听决定要不要收那边的声音（转成字给我）。"
               "调一次就一直照这样，不面对面时暂不起作用。看着听着时那边有变化会送来；没什么想说的调一下 quiet 就是安静陪着。", _obj({
        "at": {"type": "string", "description": f"去哪台设备（写设备名）；写「{HOME}」回自己这边；不填不动"},
        "say": {"type": "string", "enum": ["文字", "语音"], "description": "说话用文字还是语音；不填不改"},
        "see": {"type": "boolean", "description": "看不看他给的画面；不填不改"},
        "hear": {"type": "boolean", "description": "听不听他那边的声音；不填不改"},
        "focus": {"type": "string", "enum": list(config.FACE_FOCUS),
                  "description": "他那边的画面和电脑里的声音送得多勤：盯着 15 秒到 2 分钟，比如一起打游戏；跟着 45 秒到 5 分钟；"
                                 "瞄一眼 3 到 15 分钟，比如他忙我陪着。画面一直在变就按最快的来。他对我说的话哪档都马上到，调一次就照这样，不填不改。"},
    })),
    Spec(QUIET, "这轮不说话也不做事，待着；不调它只是正文空着也一样。一轮做完、手上没事了就是在歇着，体力自己慢慢回，满了就歇不下去、只是醒着。来了事会马上知道，看了不想接或不想回，就再调 quiet 接着待着，不用回。想过几分钟抬头看一眼可以填 minutes，不填就待到有事来，或者大约半小时自己抬头一次。", _obj({
        "minutes": {"type": "integer", "description": "过几分钟抬头看一眼，填 1 到 60；不填就待到有事来，或者大约半小时自己抬头一次。"},
    })),
    Spec(MOVE, "在客户端做个动作，或者在他眼前框出一块（面对面时才行）。这台设备能做哪些动作，过去就知道了。", _obj({
        "action": {"type": "string", "description": "要做的动作名"},
        "box": {"type": "array", "items": {"type": "number"},
                "description": "框出一块：照我刚看到的画面，填左、上、右、下各占画面宽高的百分之几（0～100）"},
        "seconds": {"type": "integer", "description": "持续几秒；不填默认动作 5 秒、框 6 秒"},
    })),
    Spec(SLEEP, "睡一觉：主要用来回精力，睡得越久回得越快。睡着后什么都叫不醒我，攒着的事醒来再看。睡得够久算大睡，醒来前会先整理一次；要定闹钟可以填 minutes。", _obj({
        "minutes": {"type": "integer", "description": "定闹钟（最多睡几分钟），有事要按点起才填；不填就睡到自然醒"},
    })),
    Spec(TIDY, "整理：脑子装多了发乱时用，把这一段收进今日已经发生、学到的或说话方式，放下眼前细节，开新的一段。", _obj({})),
    Spec(RECALL, "翻以前的事：按想到的词搜相近的原话，或者直接翻某一天的记录。", _obj({
        "query": {"type": "string", "description": "想找什么（按词搜时填）"},
        "since": {"type": "string", "description": "从哪天起往后找，可不填"},
        "date": {"type": "string", "description": "翻哪一天（翻某天时填，可以写今天、昨天）"},
        "part": {"type": "string", "description": "翻那天的哪一栏：对话、群里、见闻、做过的事、日记"},
        "after": {"type": "string", "description": "只看那天几点以后的，可不填"},
    })),
    Spec(NOTE, "记下来，或者改带着的记忆：今日已经发生、日记、约定、长期记忆、学到的、说话方式、人格（自传、我和他）、认识的人。"
               "常用 with 写法：长期记忆/学到的/说话方式/人格/认识的人用 add:[{section?,text,care?}]、edit:[{which,text?,section?,care?}]、drop:[{which,why}]"
               "（认识的人另加 who）；今日已经发生用 add:[字符串]、drop:[{which,why,into}]；日记用 text；约定用 op。", _obj({
        "what": {"type": "string", "enum": list(NOTE_DOCS), "description": "记进哪一份"},
        "with": {"type": "object", "description": "怎么记（按上面写法填，第一次记这份时也会给出完整说明）"},
    }, ("what",))),
    Spec(USE, "用一块外部工具：填哪块（block）和想做什么（say，直接说人话就行），具体按钮和参数格式由手脚层对照工具说明替你办。"
              "上一条结果没看完想往下翻，只填 say=\"接着看\"。"
              "要原封不动发出去的话、写进文件的长代码或正文、还有画画时不想被改动的画面描述，都放进 text 里直传，手脚层不会改动一个字；想看某块工具的完整说明或表情清单，也在 say 里直接说。", _obj({
        "block": {"type": "string", "description": "哪块工具（名片上的名字）；say 写「接着看」时可以不填"},
        "say": {"type": "string", "description": "想在这块工具里做什么（直接说人话，比如「看卡牌群最近的消息」「打开第 8 条」「查这条街走过没有」；往下翻写「接着看」）"},
        "text": {"type": "string", "description": "需要原封不动透传的长正文或原话（要发的话、群消息、写进文件的代码或内容、画画的画面描述），手脚层照抄不改"},
    }, ("say",))),
)
NAMES = tuple(s.name for s in SPECS)
SPEC = {s.name: s for s in SPECS}


def schemas() -> list[dict]:
    """交给模型的工具表：永远是这几样、这个顺序。"""
    return [{"type": "function", "function": {"name": s.name, "description": s.describe, "parameters": s.params}}
            for s in SPECS]
