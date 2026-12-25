"""主循环。

身体只有这一套，dfy/wiring.py 的 build_awake 造它。器官（dfy/organs/）、工具的程序
（dfy/tools/、插件、工作室）照旧用：Core 提供它们调的那些口子，名字没变，规矩是新的。

一圈（_step）：先发到点的话、各器官收东西、通道信号、回执；再按她在干什么走：
- 睡：到她定的点、或体力精力都回到 FEEL_SLEEP_CAP 就起来。实际睡够了是大睡：起来之前先整理（花的钱不算精力），整理完开新一段；
  小睡直接起来，接着原来那段会话。
- 歇：一轮做完、手上没事了（话也说完了）就歇着（_still）。来了事就起来、直接给那件事；到她定的点、体力到 100、
  不定多久的歇到了 HEART_GAP，起来给一次心跳。
- 整理：只能记和翻；她再调一次 tidy 就整理完，结束这段会话，开新一段（第一条是完整状态）。
- 做事：做完这一轮的工具调用；指针到头了就强制；队列里有事就想一轮，一次给一份（附带的跟着）；
  体力满了歇不下去时安静待着，安静够久了就心跳。
"""

import json
import logging
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Protocol

from .. import body, config, dejavu, devices, helper, layers, memdoc, memview, migrate, nightcheck, prompting, wake_text
from .. import events as ev
from ..animate import Animator
from ..capabilities import Capabilities
from ..compose import Composer
from ..devices import Signals
from ..ear import Ear
from ..groups import GroupBox, reply_in_group
from ..helper import Helper, ReplayHelper
from ..images import prune_older
from ..inbox import Inbox
from ..kernel.results import window
from ..kernel.stimuli import Level, Pending, Stimulus
from ..llm import Claude, DeepSeek, LLMError, OpenAICompat, request_hash
from ..look import Eyes
from ..organs import Organ
from ..organs.aide import Aide
from ..organs.creation import Creation
from ..organs.crowd import Crowd
from ..organs.eyes import Sight
from ..organs.face import FaceToFace, knock_woke
from ..organs.phone import Phone
from ..organs.door import Door
from ..organs.picks import Picks
from ..organs.studio import StudioMessages
from ..outbox import Face, Outbox, Sender, Typing
from ..paint import Painter
from ..perception import Perceiver
from ..plugins import BadParams, Plugins, check_args
from ..recorder import Recorder
from ..senses import Senses
from ..session import dangling
from ..speech import Speech, split, stamp
from ..state import State, unread as group_unread
from ..tools import Result, Toolbox, collection, external, phone, refs, seq_of
from ..tools import more as moretools
from ..tools import night as nighttools
from ..tools.rest import items_text
from ..tools.time import life_day
from ..wake_text import blackout as blackout_text
from ..web import Web
from . import brief, catalog, executor, intake, hand, heart, labels, model_turn
from . import feel as feelmod
from .cards import MORE, Cards, chat_hint
from .catalog import default_toolbox
from .gate import Gate
from .judge import Judge
from .presence import Doing, Fate, fate

log = logging.getLogger(__name__)

BROKEN = "断片了，没做完"  # 重启时补给悬空的工具调用
TOO_HEAVY = "带着的图太多，刚才没想成。图都先放下了。"  # 模型一包收不下（_think）
CONTENT_RISK_RESET = "刚才脑子里留着的内容一直过不了审核，只好把眼前这段先放下了，接着从记忆里来。"  # 历史内容撞审核切段（_think）


# 给他的一条私信加表情回应：（Discord 消息编号，表情）；没加上抛 SendError（dfy/discord_im.py 的 react）
Reactor = Callable[[str, str], None]
# 撤回她自己发的一句：（那几条在聊天软件上的编号，群里的另给 channel=）；没撤成抛 SendError（dfy/phone.py 的 unsend）
Unsender = Callable[..., None]
# 在 QQ 上戳一戳：（群里传 user_id 和 channel=，私聊不传）；没戳成抛 SendError（dfy/phone.py 的 poke）
Poker = Callable[..., None]
# 她睡着、醒来时聊天软件上换状态：（睡着了没有）；只是显示，不等结果、不进事件表（dfy/phone.py 的 status）
ShowStatus = Callable[[bool], None]
# 「群·听」：（群，消息编号，那条语音怎么取）→ {text, voice}；取不到抛 SendError（dfy/phone.py 的 hear）
Hearer = Callable[[str, str, dict], dict]
# 「群·看头像」：（用户 ID，群）→ 存好的那张图；取不到抛 SendError（dfy/phone.py 的 avatar）
AvatarFetcher = Callable[[str, str], dict]


class Pet(Face, Protocol):
    """桌宠通道（dfy/pet.py）：当面说话那条路（Face），加上她到了哪台。接了桌宠通道才有。"""

    def place(self, device: str | None) -> None:
        """她到了哪台设备（None 回自己那边），告诉各台客户端。"""

    def look(self, device: str, notes: bool = True) -> dict:
        """向通话那台要一份当下的（心跳；notes=False 不要攒着的字），等回来（见 dfy/pet.py）。"""

    def call(self, device: str | None, see: bool = False, hear: bool = False,
             pace: tuple[int, int] = config.FACE_FOCUS[config.FACE_FOCUS_DEFAULT]) -> None:
        """开 / 关通话（None 关），告诉那台开始 / 停止自己挑；see、hear 是她那头收不收画面、声音，
        pace 是她挑的专注度换成的（两份之间最少隔几秒, 最多隔几秒）。"""

    def saw(self, device: str, scene_id: str | None = None) -> None:
        """她看到了那台挑出来送的一份，告诉那台（它才送下一份）；送不到就算了。"""

    def point(self, box: list[float], seconds: int) -> None:
        """在她在的那台框出一块（她刚看到的那张画面上的百分比）；送不到抛 SendError。"""

    writes: bool  # 能替客户端判画面、写字（接了 Gemini）：没有就开不了通话（看、听都不行）

    def actions(self) -> dict[str, dict]:
        """现在连着的几台各自声明的动作。"""

    def pose(self, action: str, seconds: int) -> None:
        """在她在的那台做一个动作；送不到抛 SendError。"""

    def react(self, action: str) -> None:
        """当面的第一下反应（不进会话）：送不到就算了。"""

    def recorded(self, say_ids: list[str]) -> None:
        """他当面说的这几句记进档案了：回 ack（之前回，崩了就丢）。"""

    def knock_result(self, device: str, result: str) -> None:
        """他在那台敲的门有结果了，告诉那台；送不到就算了。"""

    def state(self, awake: bool, activity: str, voice: bool = False, scene: str = labels.SCENE_IDLE) -> None:
        """待机样子：醒没醒、在干什么、说话用不用语音、她不在那台时画成屋里的哪种样子。"""


# 结果太长时尾注里的"用 more …"换成用工具的说法（dfy/kernel/results.py 的两种尾注）
MORE_HINTS = (("用 more 从省掉的地方接着看", "想看省掉的那段，用工具时 say 写「接着看」"),
              ("用 more 接着看", "想往下看，用工具时 say 写「接着看」"))
SWITCHED = ("你的身体换了一套。以前歇下来时写今日已经发生、夜里睡着时整理；现在你只做四样：做事、歇、睡、整理，"
            "今日已经发生在整理时记，睡够了算大睡，醒来之前整理一次。身上有三根数（体力、精力、脑子的余量）；"
            "工具都收进了「用工具」，名片在系统提示里，第一次走进一块工具会先给你说明。正文是当面说给他的话："
            "只在面对面时（你在他那台客户端上、他也在那台前）说得出去，不面对面时要找他用「聊天·说」；"
            "去哪台、说话用字还是出声、看不看听不听，都在「面对面」里设。"
            "以前直接调的那些工具都归进了块：工作室那块还认原来的叫法（run、job_start 这些），发东西给他在「聊天·发」，"
            "一屏没看完往下翻是「接着看」；你自己做的工具一样一块，块名是 tools.toml 里的 name，do 写「用」，"
            "改了声明要整理完（或身体重启）才换。用「聊天·发」发给他的图、文件、语音文件都走聊天软件。"
            "记忆、人格、档案都原样搬过来了。细节在世界说明里。")
HAND_OLD = "手上那几样工具换了新的，原来这一段接不上了。"  # 换表前那次整理开头的一句
HAND_CHANGED = "手上那几样换了新的，怎么用看工具表里的说明；照记忆接着做刚才在做的事。"  # 整理完、新一段开头的一句
UNSAID = "刚才心里像是有话想对他说，可正文是空的，他没听到。"
STAYED = "安静待着。"  # 「安静」（quiet）的回话
VOICE_ON = "之后出声说。日语能念，中文照旧出字。那台出不了声时就打字。"
VOICE_OFFLINE = "记下了要出声说。念的服务没接上，这会儿照旧是打字。"
FOCUS_BAD = "face 没做：focus 写" + "、".join(config.FACE_FOCUS) + "里的一个。"  # 「面对面」的专注度填错了
FOCUS_LINE = "，专注度是「{}」"  # 「面对面」两头各开着什么里，她这头的专注度（填档名）
LOOK_UP = "到点了，抬头看一眼。"  # quiet 定的几分钟到了（歇着、体力满了干待着都是这一句）
KEPT = "记在心里了。"  # 旧档案里「想」（think）的回话（回放兼容）
TIDY_ONLY = "正在整理，这会儿只能记（note）、翻（recall），翻出来没看完的用工具 say 写「接着看」；整理完再调一次 tidy。"
# 记：写哪一份 → （里层工具，参数里补什么）
NOTE_TOOLS = {
    "今日已经发生": ("write_today", {}), "日记": ("write_diary", {}), "约定": ("ledger", {}),
    **{doc: ("revise", {"doc": doc}) for doc in ("长期记忆", "学到的", "说话方式", "自传", "我和他", "认识的人")},
}


@dataclass
class Round:
    """她刚想完的这一轮：想了什么、话怎么样了。每想完一轮换一个新的。"""
    thought: str = ""  # 这一轮的思考（判思考里写好没说）
    said: bool = False  # 正文有没有话（告诉器官，敲门的那台按它回）
    # 对他说的话没全说出口（判成接不上没发、被插话停住、没说出去、不确定）：跟着话的动作也不做（hand.WITH_WORDS）
    unsaid: bool = False
    after_speech: bool = False  # 只说了话：等话发完再告诉器官这一轮做完了
    ahead: dict = field(default_factory=dict)  # 先做了的「面对面」：调用编号 → 结果（_run_calls 走到它时照先后记）
    quiet_minutes: int | None = None  # 本轮调 quiet(minutes=...) 定的几分钟后抬头看一眼；None 走默认 HEART_GAP


class Core:
    def __init__(self, rec: Recorder, ds: DeepSeek, *, perceiver: Perceiver | None = None,
                 backup: Perceiver | None = None, decision: Perceiver | None = None,
                 inbox: Inbox | None = None, persona: Callable[[], str] | None = None, version: str | None = None,
                 plugins: Plugins | None = None, sender: Sender | None = None, typing: Typing | None = None,
                 eyes: Eyes | None = None, web: Web | None = None, toolbox: Toolbox | None = None,
                 images_dir: Path = config.IMAGES_DIR, reactor=None, unsender: Unsender | None = None,
                 poker: Poker | None = None,
                 hearer: Hearer | None = None, avatar: AvatarFetcher | None = None,
                 show_status: ShowStatus | None = None,
                 signals: Signals | None = None, pet=None, groups: GroupBox | None = None,
                 checker: Claude | OpenAICompat | None = None, painter: Painter | None = None,
                 composer: Composer | None = None, ear: Ear | None = None, animator: Animator | None = None,
                 helper_: Helper | ReplayHelper | None = None, write_boards: bool = True,
                 voice=None, his_facts: str = "", media_async: bool = True, media_replay=None,
                 chat_apps: tuple[str, ...] = tuple(config.CHAT_APP_NAMES)):
        self.rec = rec
        self.write_boards = write_boards
        self.clock = rec.clock
        self.ds = ds
        self.eyes = eyes
        self.web = web
        self.version = version
        self.plugins = plugins
        self.images_dir = images_dir
        self.inbox = inbox or Inbox()
        self.groups = groups or GroupBox(self.inbox.wake)
        self.reactor = reactor
        self.unsender = unsender  # 撤回她自己发的一句；没接为 None
        self.poker = poker  # 在 QQ 上戳一戳；没接为 None
        self.show_status = show_status  # 聊天软件上挂睡着还是在线（手机那个器官按她睡没睡换）；没接为 None
        self.hearer = hearer  # 「群·听」经手机取群里的语音；没接为 None
        self.avatar = avatar  # 「群·看头像」经手机取群里一个人的头像；没接为 None
        self.checker = checker
        self.painter = painter
        self.composer = composer
        self.ear = ear
        self.animator = animator
        self.media_async = media_async and any(x is not None for x in (painter, composer, animator))
        self.helper = helper_
        if helper_ is not None:
            helper_.wake = self.inbox.wake
        if eyes is not None and eyes.provider == "anthropic":  # 看图用 Claude 有当月额度（照旧）：用完了退回 flash
            eyes.allowed = lambda: helper.left_today(self.state, self.clock.now()) > 0
        relay = getattr(pet, "relay", None)
        if relay is not None:  # 替客户端写画面用 Haiku，同一本当月额度（在通道的线程里问，读的是那一刻的状态）：用完了退 flash
            relay.claude_allowed = lambda: helper.left_today(self.state, self.clock.now()) > 0
        self.asking: tuple[tuple[str, str], ...] = ()
        self._base = toolbox or default_toolbox()
        self.signals = signals or Signals(self.inbox.wake)
        self._pet = pet
        if pet is not None and hasattr(pet, "serve_history"):  # 客户端按 ↑ 要历史：从状态里取（照旧）
            pet.serve_history(lambda: devices.history(self.rec.state))
        self.outside: external.Outside | None = None
        # 声明了给他看的页面的工具（他的门照它给页面，dfy/door.py）：工具名 → {page、door、block}。开会话时定下
        self.doors: dict[str, dict] = {}
        self._persona = persona or (lambda: prompting.persona_text(self.state.persona))
        self.outbox = Outbox(rec, sender, typing, pet, voice=voice)
        # 遮挡、防泄露、看图这些走 Senses；重答、插话、旁白、思考里写好没说、说完了没、病了走判断接口
        self._jev_enabled = perceiver is not None  # Senses.jev 是整条判断链，不能据此判断接没接 JEV
        self.senses = Senses(rec, ds, jev=perceiver, backup=backup, his_facts=his_facts, primary=decision)
        self.judge = Judge(rec, self.senses.reflex, seer=self.senses.primary or self.senses.jev)  # 和 Senses 共用熔断；带图优先 Gemini Decision 2
        self.speech = Speech(rec, self.outbox)  # 被插话交给 Gate 问判断接口（器官照旧调 speech.heard）
        self.gate = Gate(rec, self.speech, self.judge)
        self._stop = threading.Event()
        self.progress: Callable[[], None] = lambda: None
        self._q = Pending(rec)
        self.cell, self.crowd, self.sight, self.aide, self.door, self.face = (
            Phone(self), Crowd(self), Sight(self), Aide(self), Door(self), FaceToFace(self))
        self.creation = Creation(self, media_replay)
        self.studio = StudioMessages(self)
        self.picks = Picks(self)
        self.organs: tuple[Organ, ...] = (self.cell, self.crowd, self.sight, self.aide, self.door,
                                         self.face, self.creation, self.studio, self.picks)
        self.outbox.dress = self.face.dress  # 当面说的每一段带什么表情、小动作（小脑挑）
        self.toolbox = Toolbox(self._session_base())
        self.chat_apps = chat_apps
        self.cards = Cards(self.toolbox, chat_apps=chat_apps)
        self.more_of: int | None = None
        self._blackout_told = True  # 这次启动后的断片说过了没有（boot 置成没说）
        self._told_senses: tuple[str, str, str] | None = None  # 上次报给她的三段体感话术（换了细阶才另报）
        self._refused: set[str] = set()  # 模型拒收过的图：之后照"没看成"给，不再每轮带上

        self._round = Round()  # 她刚想完的这一轮
        self._hand_old: int | None = None  # 启动时手上那张表变了：接不上的那一段的 seq，等她在的时候整理完换新的一段
        self._was_sick = False  # 上一圈还病着（放开的那一圈把攒着的放回来）
        self._let_think = False  # 刚从歇里起来：想过一轮之前不强制
        self._reset(self.clock.now())

    def _reset(self, now: datetime) -> None:
        """一段会话里的身体状态：新会话开始、会话结束都从头来。"""
        for organ in self.organs:
            organ.reset()
        self._pending: list[dict] | None = None  # 这一轮还没做的工具调用；None = 这一轮做完了
        self._followup = False  # 有新的工具结果，她该接着想
        self._quiet_since: datetime | None = None  # 她安静下来（一轮想完什么都没做）的时刻：心跳从这儿算
        self._quiet_until: datetime | None = None  # quiet(minutes=...) 定的定时抬头时刻；None 按 HEART_GAP 算
        self._attempts = 0
        self._call_id = ""
        self._round.thought = ""  # 上一段的思考不带过来；这一轮的话怎么样了留着（还要告诉器官）
        self._told_unsaid = False

        self._tidy_done = False  # 这一轮调了 tidy 收尾：做完这一轮就开新一段
        self._tidy_cut: str | None = None  # 身体替她收尾的整理（cap 想到上限 / dozed 一轮什么都没调）：算没整理完
        self._rest = ""  # 这一个结果没给完的那段（记进 tool_result 的 rest）
        self._left = ""  # 这一下做的事让她离开了那台：回话里带的那一句（_gone 取走）
        self._noted: set[str] = set()  # 这一段里记过的几份（第一次记时给写法）
        self._awakened: set[str] = set()  # 这一段里已经想起过的（dfy/dejavu.py 的 key）：同一段不再提
        self._deep_learned: tuple[memdoc.Item, ...] | None = None  # 这一段开始时沉在后面的学到的；None 还没算

    @property
    def state(self) -> State:
        return self.rec.state

    # ---- 她在干什么 ----

    def doing(self) -> Doing:
        """她此刻在干什么。病了（判断接口判出她靠自己已经拉不回正常的数）就强制停着，等他介入。"""
        d = self._under()
        if self.state.sick is not None and d is not Doing.TIDY:
            return Doing.SICK
        return d

    def _under(self) -> Doing:
        """不算病了的那一层：整理、睡、歇、做事。"""
        s = self.state
        if s.tidy is not None:
            return Doing.TIDY
        if s.feel.mode == feelmod.SLEEP or s.session is None:
            return Doing.SLEEP
        if s.feel.mode == feelmod.REST:
            return Doing.REST
        return Doing.WORK

    def _offer(self, text: str, level: Level, kind: str = "", *, group: tuple[str, str] | None = None,
               images=(), at: datetime | None = None, cue: str = "") -> bool:
        """外面来的一件事交给队列，怎么办查新的在场表（dfy/core/presence.py）。睡着、整理时普通的事攒着，回到做事再给。
        images：跟着这件事的图（通话送来的一份、他说话时的画面），给这一条时一起带上。"""
        doing = self.doing()
        held = fate(doing, level) is Fate.QUEUE and not doing.here
        self._q.add(text, level, kind, group=group, held=held, images=images, at=at, cue=cue)
        # 睡着、病着时攒下的：告诉器官她这会儿不在（敲门的那台当场回"睡着了"）
        return not (held and doing.away)

    def _tell(self, now: datetime, text: str, wakes: bool, kind: str = "") -> None:
        """设备的事告诉她：wakes 的是普通的事，否则跟着下一份一起给。"""
        self._offer(stamp(now, text), Level.PLAIN if wakes else Level.ALONG, kind)

    def free(self, now: datetime) -> bool:
        """闲着：在做事、没话在说、没在和他聊、手上没事。器官的门这时才判。"""
        # 歇着也算闲着：群里有没有人在跟她说话照样判（判出来是普通级，叫得醒她）
        return (self.doing() in (Doing.WORK, Doing.REST) and not self.speech.busy and not self.cell.chatting(now)
                and not self._pending)

    def read_for_it(self, by: str, deliver: Callable[[str], None]) -> str:
        """身体替她读完未读（正在聊）。"""
        return phone.read_unread(self, by, deliver)

    # ---- 对外接口 ----

    def capabilities(self) -> Capabilities:
        """启动时从已接好的对象取实际能力，测试替身和回放也走这里。"""
        assist = next((x.provider for x in (self.checker, self.eyes and self.eyes.seer)
                       if x is not None and x.provider in config.ASSIST_PROVIDERS), "")
        return Capabilities(
            plugins=list(self.plugins.names) if self.plugins else [], chat_apps=list(self.chat_apps),
            pet=self._pet is not None, writes=self._pet is not None and self._pet.writes,
            decision=self.senses.primary is not None, jev=self._jev_enabled, night_check=self.checker is not None,
            claude_look=self.eyes is not None and self.eyes.provider == "anthropic",
            helper=self.helper.provider if self.helper is not None else "", assist=assist,
            read_plan=bool(self.aide.tools()),
            media_async=self.media_async, draw=self.painter is not None,
            painters=list(self.painter.names) if self.painter is not None else [],
            instrumental=self.composer is not None and self.composer.instrumental_enabled,
            sound=self.composer is not None and self.composer.sound_enabled,
            compose=self.composer is not None, animate=self.animator is not None,
            listen=self.ear is not None, voice=self.outbox.voice is not None,
        )

    def boot(self, rates: feelmod.Rates | None = None) -> None:
        """启动：记 boot（body=core）。第一次接上清醒期（awake）的旧档案：结束旧会话，开新一段，告诉她身体换了。
        重启接着原来的会话：重新问一次工具，悬空调用补结果，告诉她断片了。没有会话：睡着，到点起来。
        rates：这次启动起体力、精力照哪一套率算。平时不给，用 config 里现在的；回放给原来那次启动用的。"""
        now = self.clock.now()
        last = self.rec.log.last()
        downtime = (now - last.ts).total_seconds() if last else None
        first = not self.state.feel.on
        switched = self.state.last_boot_at is not None  # 旧档案上跑过：告诉她身体换了；全新的档案就只是醒了
        restored = self.state.session is not None
        previous = self.rec.log.last_of(ev.BOOT) if restored else None
        # 接了哪些能力照旧记进 boot（回放、监视器对照用）
        self.rec(ev.BOOT, {
            "downtime_seconds": downtime, "activity": None if restored else "sleep", "version": self.version,
            "body": config.CORE_BODY, **self.capabilities().record(),
            # 体力、精力从这次启动起照哪一套率算（feel.Rates）：改了率只往后算，以前的不重算
            "feel": asdict(rates or feelmod.now_rates())})
        for organ in self.organs:  # 上次关机时开着的（通话、子代理）记成停了；各台的动作清单接上
            organ.boot()
        migrate.migrate(self.rec)
        layers.migrate(self.rec)
        self._reset(now)
        self._blackout_told = False
        self.progress()
        self._show()  # 起来就给通道一份她此刻的样子：重启时她正睡着，之后连上的客户端也看得到（不然要等她起来才有）
        if first:
            # 第一次接上（清醒期的旧档案）：旧会话接不上（工具表变了），结束它，开新一段；断片、调阅、改过的记忆都在第一条里
            if restored:
                self.rec(ev.SESSION_END, {"why": "switch"})
            self._start_session(now, SWITCHED if switched else "醒了。")
            return
        if not restored:
            return  # 睡着：_step 里到点起来，醒来那一段的第一条里说断片
        started = self.rec.log.get(self.state.session.seq).payload
        if started.get("tools") and started["tools"] != request_hash({"tools": hand.schemas()}):
            # 她手上那张表变了：这一段要换新的，换之前她先整理（_hand_switch），不然上次整理以后的事新一段里就没有了
            self._hand_old = self.state.session.seq
        blocks, actions = started.get("blocks") or [], started.get("block_actions") or {}
        self._refused = {e.payload["refused_image"] for e in self.rec.log.of_kinds(ev.ERROR, since=self.state.session.seq)
                         if e.payload.get("refused_image")}
        self._list_tools(restored=True)
        # 这一段里已经读过说明的块照旧算读过（说明还在她眼前的会话里）；里面能做的变了的块，下次走进去再给一遍
        seen = set()
        for e in self.rec.log.of_kinds(ev.TOOL_RESULT, since=self.state.session.seq):
            block = e.payload.get("read_block")
            if isinstance(block, str):
                seen.add(block)
            else:
                text = str(e.payload.get("content", ""))
                if text.startswith("【") and "的说明】" in text[:40]:
                    seen.add(text[1:text.index("的说明】")])
        self.cards.read = {b for b in seen if b in self.cards.blocks
                           and [a.do for a in self.cards.blocks[b].actions] == actions.get(b, [a.do for a in self.cards.blocks[b].actions])}
        for c in dangling(self.state.session):
            self._result(c["id"], c["function"].get("name", ""), BROKEN)
        d = self.doing()
        if d in (Doing.WORK, Doing.REST):
            self._q.release()  # 睡着、整理时攒着的接着攒（攒着的不混进整理那一轮）
        since = wake_text.recap(self.rec.log)  # 这一段开始以后改过的记忆、迁移：断片这条里一起说
        why = (blackout_text(self.state, self.label) + self._tool_news(blocks, actions)
               + "".join("\n" + x for x in self._since_notes(since)))
        if previous and tuple(previous.payload.get("chat_apps", config.CHAT_APP_NAMES)) != self.chat_apps:
            why += "\n" + chat_hint(self.chat_apps)
        self._blackout_told = True
        # 做事、整理时接着想；歇着、睡着时接着歇、睡，这份跟着醒来那份一起给（不把她叫起来）
        self._beat(now, why, Level.PLAIN if d in (Doing.WORK, Doing.TIDY) else Level.ALONG)
        if self._hand_old is not None:
            self._hand_switch(now)

    def _tool_news(self, before: list[str], actions: dict | None = None) -> str:
        """重启接着旧会话：这次的工具块和那一段开始时比，多了、少了哪几块、哪几块里能做的变了，照实说
        （工具表不变，名片要等开新一段才换；actions 是那一段开始时每块的做法，旧的记录里没有就只比块名）。"""
        now, was = list(self.cards.blocks), set(before)
        added = [b for b in now if b not in was]
        former = {b: self.cards.lookup(b) for b in before if b not in self.cards.blocks}
        gone = [b for b, block in former.items() if block is None]
        moved = sorted({block.name for block in former.values() if block is not None})
        changed = [b for b in now if b in was and actions and b in actions
                   and [a.do for a in self.cards.blocks[b].actions] != actions[b]]
        parts = ([f"多了「{'」「'.join(added)}」，现在就能用"] if added else []) + (
            [f"「{'」「'.join(gone)}」这会儿用不了"] if gone else []) + (
            [f"「{'」「'.join(changed)}」里能做的变了，下次走进去看新的说明"] if changed else [])
        if moved:
            parts.append(f"原来自成一块的工具归进了「{'」「'.join(moved)}」，旧名也能用")
        return ("\n工具块变了：" + "；".join(parts) + "。") if parts else ""

    def run_until(self, end: datetime) -> None:
        while not self.stopped:
            self._step()
            if self.stopped:
                return
            due = self._next_due()
            if due > end:
                self.clock.wait_until(end, self.inbox.wake)
                if self.clock.now() >= end:
                    return
                continue
            self.clock.wait_until(due, self.inbox.wake)

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()
        self.inbox.wake.set()

    def shutdown(self, why: str) -> None:
        unsent = self.speech.clear()
        for organ in self.organs:
            organ.shutdown(self.clock.now())
        if self.outside is not None and self.state.session is not None:
            self.outside.leave_all()
        self.rec(ev.SHUTDOWN, {"why": why, "unsent": unsent})

    # ---- 一圈 ----

    def _feel(self, now: datetime) -> feelmod.Feel:
        return feelmod.advance(self.state.feel, now)

    def _next_due(self) -> datetime:
        now = self.clock.now()
        c = [t for t in (self.outbox.next_at(), self.signals.next_at(),
                         *(organ.next_at() for organ in self.organs)) if t]
        if self.speech.busy:
            return min(c)
        c.append(now + config.CORE_TICK)  # 指针一点点在走：隔一会儿看一眼到没到头
        # 下面和 _step 走同样的几支：睡、歇只等她定的点和叫得醒她的事；做事、整理才看手上的事和器官
        d = self.doing()
        f = self.state.feel
        if d is Doing.SICK:
            return min(c)  # 病着：只等外面来的事和他放开（rec.sync 每圈看一眼）
        if d in (Doing.SLEEP, Doing.REST):
            if f.until is not None:
                c.append(f.until)
            elif d is Doing.REST and f.mode_since is not None:
                c.append(f.mode_since + config.HEART_GAP)  # 不定多久的歇：到点递一次完整状态
            if d is Doing.REST and self._q.waiting():
                c.append(now)
            return min(c)
        if (self._pending is not None or self._q.waiting() or self._followup or self._tidy_done
                or self._tidy_cut is not None):
            c.append(now)
        elif d is Doing.WORK:
            if not self._let_think and feelmod.forced(f, self.state.ctx_tokens, self.state.ctx_bytes) == feelmod.REST:
                return now  # 体力到 0 立即进下一圈，等到消息来了才强制歇会当场又被叫起
            beat = heart.next_at(self._quiet_since, self._quiet_until)
            if beat is not None:
                c.append(beat)
        return min(c)

    def _step(self) -> None:
        now = self.clock.now()
        self.progress()
        self.rec.sync()
        # 那台回的"说了"先取：判截止、问接不接着说时，都要先知道哪几段已经放完了
        # （主循环刚才卡在念下一段、问判断时，回声早到了队列里；先判截止会把放完的记成不确定）
        for sig in self.signals.take(now, devices.SAID):
            self.outbox.heard_back(sig)
        arrived = self.inbox.next_at()
        self.speech.send_due(now if arrived is None else min(now, arrived))
        for organ in self.organs:
            organ.sense(now)
        self._sense_signals(now)
        self.speech.send_due(now)
        if self.speech.busy:
            return
        said = self.speech.finish(now)
        if said.unsaid:
            self._round.unsaid = True  # 这一轮对他说的话没全说出口：跟着话的动作也不做（hand.WITH_WORDS）
        if said.notes and not said.said:
            self._round.said = False  # 写了却一句都没说出口（他不在跟前、她不在客户端上）：敲门的那台不能回"回了话"
        if said.notes:
            # 回执一次给全，跟着下一份给，不单独叫她（没发出去的也一样：她自己的话的回执叫醒她，
            # 聊天软件断着时会"说→发不出去→叫醒→再说"一直转下去，11-18 模拟出来的）
            for at, note in said.notes:  # 说出口的一句一条，各带放完的那一刻：和他的话按真实先后排（intake.select）
                self._offer(note, Level.ALONG, "unsent" if said.failed else "", at=at)
        if self._round.after_speech:
            self._round.after_speech = False
            self._turn_done()  # 这一轮说的话发完了才告诉器官（手机按发出去的那一句留意他回没回）
            self._still(now)  # 话说完了，手上没事：歇着等
        d = self.doing()
        f = self._feel(now)
        if d is Doing.SICK:
            self._was_sick = True
            return  # 病了：强制停着，等他介入（scripts/heal.py 放开；放开时那一条说清停了多久、谁来看过）
        if self._was_sick:
            self._was_sick = False
            self._q.release()  # 病着时攒着的：放开了一起给
            if d.here:
                self._beat(now, "", Level.ALONG)  # 醒着、歇着病倒的，放开时也跟着附一份完整状态
        if d is Doing.SLEEP:
            if not self._wake_due(now, f):
                return
            self._wake(now, f)
            return
        if d is Doing.REST:
            why = self._rest_over(now, f)
            if why is None:
                return
            if why == "sleep":  # 歇着时精力到了 0：身体直接让她睡（歇只回体力，精力撑不住了）
                self._force(now, feelmod.SLEEP)
                return
            rested = _lasted(now, f, "歇") if f.mode_since else ""
            self._act({"act": "up", "why": why})
            self._quiet_since = None
            self._quiet_until = None
            self._q.release()
            if why != "woke":  # 来了事：直接给那件事，和醒着安静待着时一样，不另报
                text = {"done": "缓过来了。" if f.forced else LOOK_UP,  # 撑不住歇下的那一阵过了 / 她定的点到了
                        "full": "体力回满了，歇不住了，起来了。",
                        "beat": ""}[why]  # 心跳自己没有话：只报歇了多久和完整状态
                # 到点、回满的：这份状态就是叫她想一轮的那件事；同一刻队列里已有事的跟着它给
                self._beat(now, text + (f"{rested}。" if rested else ""),
                           Level.ALONG if self._queued() else Level.PLAIN, heart_=why == "beat", idle=why == "beat")
            self._let_think = True  # 起来了先让她想一轮再说强制（不然指针还在头上：强制歇→被叫起→再强制，同一刻一直转）
        if self._pending is not None:
            self._run_calls(now)  # 这一轮的工具调用
        if self._tidy_cut is None and self.doing() is Doing.TIDY and self.state.tidy_turns >= config.TIDY_MAX_TURNS:
            self._tidy_cut = "cap"  # 想到上限还没收尾：身体替她收，算没整理完
        if self._tidy_done or self._tidy_cut is not None:
            self._finish_tidy(now)
            return
        if self.doing() not in (Doing.WORK, Doing.TIDY):
            return
        if self._hand_old is not None and self._hand_switch(now):
            return
        if self.doing() is Doing.WORK:
            forced = None if self._let_think else feelmod.forced(self._feel(now), self.state.ctx_tokens, self.state.ctx_bytes)
            if forced is not None:
                self._force(now, forced)
                if self.doing() is not Doing.WORK:
                    return
            if self.state.unheard and not self.cell.settling:
                # 他当面说的、睡着歇着整理时攒下的：回到做事就听见；
                # 对着麦克风说满上限被切开的等下一段接上（dfy/organs/phone.py 的 _said_out）
                self.cell.hear()
        if not self._q.waiting() and not self._followup:
            if self.doing() is not Doing.WORK or not heart.due(now, self._quiet_since, self._quiet_until):
                return
            why = LOOK_UP if self._quiet_until is not None else ""
            self._beat(now, why, heart_=True, idle=self._quiet_until is None)
        self._think(now)

    def _sense_signals(self, now: datetime) -> None:
        for sig in self.signals.take(now):
            if sig.kind == devices.SAID:
                self.outbox.heard_back(sig)  # 那台回的"说了"：是嘴的事，交给待发队列，下面再发一次时一起交回执
            elif not any(organ.signal(now, sig) for organ in self.organs):
                log.warning("通道来的信号没有器官认：%s", sig.kind)
            self.outbox.show_typing()
        for organ in self.organs:
            organ.settle(now)

    # ---- 完整状态 ----

    def _client(self) -> str:
        """客户端：她在哪台、他在哪几台前、哪几台能去（devices.situation），面对面时两头各开着什么。"""
        if self._pet is None:
            return "客户端：没接。"
        place = devices.situation(self.state)
        if not place:
            return "客户端：不在线。"
        return "客户端：" + place + "。" + self._face_line() + "。"

    def _face_line(self) -> str:
        """「面对面」两头各开着什么：面对面时先说他那头给了什么，再说她这头。"""
        s = self.state
        mine = (f"说话用{s.speak_mode}，{'在看' if s.see else '没在看'}，{'在听' if s.hear else '没在听'}"
                + FOCUS_LINE.format(s.focus))
        if devices.face_to_face(s):
            return f"面对面：「{s.at}」，他在跟前，{devices.gave(*devices.his_end(s, s.at))}；{mine}"
        return f"这会儿没在面对面；{mine}"

    def _waiting(self, now: datetime) -> str:
        """谁在等谁：手机上没看的、群里没看的、外面的工具那边在等她的（牌桌上轮到谁这些）。当事实报，不判。"""
        s = self.state
        lines = []
        unread = [m for m in s.unread if m.kind == "message"]
        if unread:
            lines.append(f"手机上有 {len(unread)} 条他的消息还没看，最早的等了{body.duration(now - unread[0].ts)}。")
        groups = []
        for g in s.groups:  # 免打扰的群只报冲着我的那几条（GROUP_MUTE）
            n, called = group_unread(g, now)
            if g.muted:
                groups += [f"群「{g.name}」开着免打扰，有 {called} 条是冲着我的"] if called else []
            elif n:
                groups.append(f"群「{g.name}」有 {n} 条没看" + (f"，{called} 条是冲着我的" if called else ""))
        if groups:
            lines.append("；".join(groups) + "。")
        if body.unanswered(s):
            lines.append("他上一句还没回。")
        # 外面的工具那边在等她什么（记下时过了遮挡，Outside._io）：工具写的一句没收尾的补个句号，和上面几句一样
        lines.extend(t if t.endswith(("。", "！", "？", "…")) else t + "。" for _, t in s.tool_waits)
        return "\n".join(lines)

    def _feel_line(self, f: feelmod.Feel, *, small: bool = True) -> str:
        """三段体感，后面跟着这一阵费了多少体力（small=False：没怎么费就不提）。"""
        spent = feelmod.spent_line(f, small=small)
        return feelmod.report(f, self.state.ctx_tokens, self.state.ctx_bytes) + (f"。{spent}" if spent else "")

    def _beat(self, now: datetime, why: str, level: Level = Level.PLAIN, *, heart_: bool = False,
              idle: bool = False) -> None:
        """排一次完整状态（心跳、到点、醒来）。真的心跳（heart_）时通话开着，先向那台要一份当下的，放进"眼睛耳朵这会儿的"
        那一格，图跟着这一条（最多等 PET_LOOK_TIMEOUT_SECONDS；没拿到就不带）；别的时候（被一份叫醒、到点）不另要。
        idle：安静满了 HEART_GAP 才跳的（不是她自己定的点），这一段攒得多就带上想整理的感觉。
        各家首页新出现的，只在这一条自己就是叫她的那件事时带：有别的事等着时不让它等这一下。"""
        f = self._feel(now)
        self._told_senses = feelmod.senses(f, self.state.ctx_tokens, self.state.ctx_bytes)
        seen, pics = self.sight.snapshot() if heart_ else ("", [])
        urge = feelmod.tidy_urge(self.state.ctx_tokens) if idle else ""
        self._q.add(heart.beat(now, feel=self._feel_line(f) + (f"。{urge}" if urge else ""), client=self._client(),
                               senses=seen, waiting=self._waiting(now),
                               picks=self.picks.glance() if level is Level.PLAIN else "", why=why), level, feelmod.BEAT, images=pics)

    def _first(self, now: datetime, why: str, since: wake_text.Recap) -> str:
        """开新一段的第一条：完整状态，后面跟着原来醒来消息里那几样（since：上一段开始以后的事，开这一段之前算好）。"""
        s = self.state
        f = self._feel(now)
        notes = []
        if not self._blackout_told:  # 这次启动后第一次开新一段：断片照实说一次
            self._blackout_told = True
            if s.blackout is not None:
                notes.append(blackout_text(s, self.label))
        notes += self._since_notes(since, changed=True)
        day = life_day(now)  # 凌晨 4:30 才换天
        due, near = layers.due(s, day), layers.coming(s, day)
        if due:
            notes.append("今天到期的：" + "；".join(due) + "。")
        if near:
            notes.append("快到的：" + "；".join(near) + "。")
        self._told_senses = feelmod.senses(f, s.ctx_tokens, s.ctx_bytes)
        return stamp(now, brief.first(now, why=why, feel=self._feel_line(f),
                                      client=self._client(), waiting=self._waiting(now), notes=tuple(notes)))

    def _since_notes(self, since: wake_text.Recap, *, changed: bool = False) -> list[str]:
        """上一段开始以后的事里要告诉她的：迁过档案、上次整理没做完、改过的记忆（changed：开了新一段才作数）。"""
        out = []
        kinds = {k for k, _ in since.migrated}
        for kind, payload in since.migrated:
            if kind == "migrate" and "layers" in kinds:
                continue  # 两步迁移在同一次启动里连着做完：并在下面那段里一起讲
            told = migrate.wake_text(payload) if kind == "migrate" else layers.wake_text(
                payload, renewed="migrate" in kinds)
            if told:
                out.append(told)
        end = since.last_end or {}
        if end.get("why") == "tidy" and end.get("cut"):
            out.append({"cap": f"上次整理想了 {config.TIDY_MAX_TURNS} 轮还没收尾，停在那儿了，没整理完。",
                        "dozed": "上次整理到一半停下了，没整理完。"}[end["cut"]]
                       + ("今日已经发生没清，下次大睡接着整理。" if end.get("tidy") == "big" else ""))
        if changed and since.changed:
            out.append("上一段以后改过的，这次起作数：" + "".join(f"「{x}」" for x in since.changed) + "。")
        return out

    # ---- 睡、歇、整理、强制 ----

    def _wake_due(self, now: datetime, f: feelmod.Feel) -> bool:
        if self.state.session is None:
            return self.state.asleep_until is None or self.state.asleep_until <= now
        return ((f.until is not None and now >= f.until) or feelmod.forced(f, 0) == "up"
                or knock_woke(self.rec.log, f, now))

    def _wake(self, now: datetime, f: feelmod.Feel) -> None:
        """睡醒：没有会话（旧档案上睡下的）就开一段；实际睡够了是大睡，先整理再起来；小睡直接起来。"""
        if self.state.session is None:
            self._start_session(now, "醒了。")
            return
        slept = now - f.mode_since if f.mode_since else timedelta(0)
        forced = feelmod.forced(f, 0) == "up"
        by_knock = (not (f.until is not None and now >= f.until) and not forced
                    and knock_woke(self.rec.log, f, now))
        how = _lasted(now, f, "睡")
        if slept >= timedelta(minutes=config.FEEL_BIG_SLEEP_MINUTES):
            self._act({"act": "tidy", "why": "big"})
            lead = (("刚才困得撑不住睡过去了。" if f.forced else "")
                    + f"睡了一大觉，{body.duration(slept)}。"
                    + ("被敲门声吵醒了。" if by_knock else ""))
            self._q.add(stamp(now, self._tidy_text(now, "big", lead)))
            return
        self._act({"act": "up", "why": "knock" if by_knock else ("full" if forced else "done")})
        self._q.release()
        if by_knock:
            why = f"{how}，被敲门声吵醒了。"
            self._let_think = True
        else:
            why = f"{how}，醒了。" if f.forced else f"小{how}，醒了。"
        # 睡着时攒着的放回来了：完整状态跟着它们一起给（同歇着被叫起来）；没攒着的，这份就是叫她想一轮的那件事
        self._beat(now, why + heart.overslept(f), Level.ALONG if self._queued() else Level.PLAIN)

    def _pop_big_tidy_note(self) -> str:
        """一次性大睡整理附言（data/big_tidy_note.txt）：存在则读出并当场删掉，用完即焚。"""
        db_path = getattr(self.rec.log, "path", None)
        if db_path is None:
            return ""
        note_file = db_path.parent / "big_tidy_note.txt"
        if not note_file.is_file():
            return ""
        try:
            text = note_file.read_text(encoding="utf-8").strip()
            note_file.unlink(missing_ok=True)
        except OSError as e:
            log.warning("读取一次性大睡整理附言失败：%s", e)
            return ""
        return text

    def _tidy_text(self, now: datetime, why: str, lead: str = "") -> str:
        """整理的那段说明（没加时间戳）。大睡那次带回看用的材料（照旧夜里那份，tools/night.material）；
        别的带现在的今日已经发生（标着多久以前记的）。都照实说攒着几件、最多想几轮。"""
        s = self.state
        held = len(self._q.held())
        held_text = f"有 {held} 件事攒着，整理完再看。" if held else ""
        if why == "big":
            m = nighttools.material(self, now)
            checker = (f"收尾时校对员会把这次的整理和日记看一遍，只提意见不替你写，改不改由你。"
                       f"整理中如果有拿不准的地方，或者对它的意见有不同想法，也可以用工具"
                       f"（block 写「校对员」，do 写「问」，on 写你想商量的话）和它商量，这次最多商量 {config.NIGHT_CHECK_MAX_CHATS} 轮。"
                       ) if self.checker is not None else ""
            note = self._pop_big_tidy_note()
            if note:
                checker = (checker + "\n\n" + note) if checker else ("\n\n" + note)
            return prompting.render("tidy_big_core", slept=lead, held=held_text, max=str(config.TIDY_MAX_TURNS),
                                    checker=checker, **m).strip()
        today = items_text(s.today, now) if s.today else "还没有。"
        return lead + prompting.render("tidy_core", held=held_text, max=str(config.TIDY_MAX_TURNS),
                                       today=today).strip()

    def _rest_over(self, now: datetime, f: feelmod.Feel) -> str | None:
        forced = feelmod.forced(f, 0)
        if forced == feelmod.SLEEP:
            return "sleep"
        if forced == "up":
            return "full"
        if f.until is not None and now >= f.until:
            return "done"
        if self._q.waiting():
            return "woke"
        if f.until is None and f.mode_since is not None and now - f.mode_since >= config.HEART_GAP:
            return "beat"  # 不定多久的歇：心跳照样隔一阵递一次完整状态，起不起来由她
        return None

    def _hand_switch(self, now: datetime) -> bool:
        """启动时手上那张表变了，接着的那一段：她在（做事、歇着）就先整理，整理完开新的一段（_finish_tidy）。睡着、病着的等她
        回到做事；自己整理过、已经开了新一段的不用了。返回开始整理了没有。"""
        s = self.state
        if s.session is None or s.session.seq != self._hand_old:
            self._hand_old = None
            return False
        if not self.doing().here:
            return False
        self._hand_old = None
        self._act({"act": "tidy", "why": "hand"})
        self._q.add(stamp(now, self._tidy_text(now, "hand", HAND_OLD)))
        self._settle(now)
        return True

    def _force(self, now: datetime, what: str) -> None:
        """指针到头了，身体替她做主。有一根到头就问一次病了没有。"""
        f = self._feel(now)
        verb = {feelmod.REST: "歇", feelmod.SLEEP: "睡", "tidy": "整理"}.get(what, what)
        sick = self.judge.sick(f"{feelmod.summary(f, self.state.ctx_tokens, self.state.ctx_bytes)}；身体要强制她{verb}",
                               feelmod.recent_ends(f))
        if sick:
            # 病了：强制停下，等他介入（框架图"判断模型和病了"）；监视器的"身体"一栏写着，他处理过用 scripts/heal.py 放开
            self.rec(ev.SICK, {"op": "start", "what": {feelmod.REST: "体力到头了，身体要你歇", feelmod.SLEEP: "精力到头了，身体要你睡",
                                                       "tidy": "脑子满了，身体要你整理"}.get(what, what)})
            self._settle(now)
            return
        if what == feelmod.SLEEP:
            self._act({"act": "sleep", "minutes": config.FORCED_SLEEP_MINUTES, "why": "forced"})
        elif what == feelmod.REST:
            self._act({"act": "rest", "minutes": config.FORCED_REST_MINUTES, "why": "forced"})
        elif what == "tidy":
            self._act({"act": "tidy", "why": "forced"})
            self._q.add(stamp(now, self._tidy_text(now, "forced", "脑子装满了，转不动了，得先整理。")))
        self._settle(now)  # 睡下、开始整理、病了：该停的当场停（通话），不等下一圈

    def _finish_tidy(self, now: datetime) -> None:
        """整理完：大睡那次先起来；结束这段会话，开新一段，第一条是完整状态。
        身体替她收尾的（_tidy_cut：想到上限、一轮什么都没调）算没整理完：不清积压、不清今日已经发生，下一段第一条照实说。"""
        why = self.state.tidy
        cut, self._tidy_cut = self._tidy_cut, None
        self._tidy_done = False
        if cut is None and why == "big" and self.checker is not None and not self.state.night_checked:
            # 起来之前校对员先看一遍（照旧：一次整理只看一次，没看成照常起来，只指出、不替她写）；有话就接着整理
            said = nightcheck.check(self, now, done=hand.TIDY, before="起来之前", then="起来")
            if said is not None:
                self._q.add(said)
                return
        self._end_activity("done")  # "整理"这项先结束：结束活动会记一件积压，放在清积压之前
        if why == "big" and cut is None:  # 大睡那次整理完：积压清空、今日已经发生清掉（照旧的 memory_tidy）
            self.rec(ev.MEMORY_TIDY, {"since_seq": self.state.memory_tidied_seq, "by": "tidy"})
        if self.state.feel.mode != feelmod.AWAKE:
            self._act({"act": "up", "why": "done"})
        self.rec(ev.SESSION_END, {"why": "tidy", "tidy": why} | ({"cut": cut} if cut else {}))
        done = cut is None
        put_down = "刚整理过，眼前的细节放下了。" if done else "眼前的细节放下了。"
        text = {"big": "睡醒了，睡前的事整理过了。" if done else "睡醒了。",
                "forced": "刚才脑子太满，" + ("整理过了" if done else "整理到一半") + "。眼前的细节放下了，照记忆接着做最近在做的事。",
                "hand": put_down + HAND_CHANGED}.get(why or "", put_down)
        self._start_session(now, text)  # 没整理完的那句由第一条里的 _since_notes 照实说

    # ---- 会话 ----

    def _session_base(self) -> list:
        return list(self._base.tools()) + [t for organ in self.organs for t in organ.tools()]

    def _list_tools(self, restored: bool = False) -> None:
        """开新一段、重启接着旧会话时组这一段的工具（照旧的组法），交给 Cards。交给模型的只有她手上那张表，所以工具变了缓存也不断。
        插件清单的沿用和记账在 catalog.listing。
        restored：重启接着旧会话（只记进清单那条事件）。"""
        if self.outside is not None:
            self.outside.leave_all()  # 换了一段：插件上正看着的页算离开，记成见闻
        if not self.plugins:
            self.toolbox = Toolbox(self._session_base())
        else:
            listing = catalog.listing(self.rec, self.plugins, restored=restored)
            declared, _ = external.tools_from(listing)
            base = self._session_base() + list(collection.TOOLS)
            if any(d.plugin == config.STUDIO_PLUGIN for d in declared):
                base.extend(catalog.studio_tools(pet=self._pet is not None, painter=self.painter,
                                                 animator=self.animator, composer=self.composer,
                                                 ear=self.ear, helper=self.helper))
            mine = {t.name for t in base}
            declared = [d for d in declared if d.tool.name not in mine]
            self.toolbox = Toolbox(base + [d.tool for d in declared])
            self.outside = external.Outside(self.rec, self.plugins, self.senses, self.images_dir, declared,
                                            write_boards=self.write_boards, ear=self.ear)
            # 只有工作室里声明的工具（名字是 studio_my_*）才有页面：门按声明里的名字（去掉前缀）认
            self.doors = {d.name.removeprefix("my_"): {k: d.tool.placed.get(k) for k in ("page", "door", "block")}
                          for d in declared if d.plugin == config.STUDIO_PLUGIN and (d.tool.placed or {}).get("page")}
            self.studio.connect(listing.get(config.STUDIO_PLUGIN) or {})
            self.picks.connect(listing.get(config.STUDIO_PLUGIN) or {})
        # 工作室的说明书跟着那块的说明；表情包的名单跟着「聊天」「群」的说明（实时读状态，会话中新收的立刻可见）
        def stickers() -> str:
            return phone.sticker_extras(refs.stickers(self.state))

        self.cards = Cards(self.toolbox, extras={"工作室": prompting.studio_text(), "聊天": stickers, "群": stickers},
                           chat_apps=self.chat_apps)

    def _start_session(self, now: datetime, why: str) -> None:
        """开一段新会话：先组这一段的工具，系统提示开始时拼好、全文记进事件表；第一条是完整状态。
        开新一段只走这里，工具一定跟着重组。"""
        self._list_tools()
        collection.evict_stickers(self.rec)  # 先按最久没用把收藏夹里的表情包名摘回上限
        since = wake_text.recap(self.rec.log)  # 上一段开始以后的事（改过的记忆、怎么结束的）：开这一段之前算
        self._end_activity("wake")  # 睡着、整理那一项到这儿结束
        s = self.state
        self.rec(ev.SESSION_START, {
            "kind": config.CORE_BODY, "system": brief.system(s, self.cards.card_text(), now=now),
            "persona_version": s.persona.version if s.persona else None,
            "tools": request_hash({"tools": hand.schemas()}), "tool_names": list(hand.NAMES),
            "blocks": list(self.cards.blocks),
            "block_actions": {n: [a.do for a in b.actions] for n, b in self.cards.blocks.items()}})
        for organ in self.organs:
            organ.session()
        if self.write_boards:  # 上一段转好等着重发的图用不着了（dfy/images.py 的 light_url）；过眼的一周没碰过的清掉
            prune_older(self.images_dir / config.SENT_IMAGES, timedelta(0))
            prune_older(self.images_dir / config.SEEN_IMAGES, config.SEEN_IMAGES_KEEP)
        self._reset(now)
        self._deep_learned = self._deep_of(s, now)  # 和系统提示同一刻分的：眼前没放的才会被想起
        self.cards.read = set()
        self._q.release()
        # 攒着的放回来了：第一条（完整状态）跟着它们一起给；没攒着的，第一条就是叫她想一轮的那件事
        first = self._first(now, why, since)
        self._q.add(first, Level.ALONG if self._queued() else Level.PLAIN, feelmod.BEAT)

    @staticmethod
    def _deep_of(s: State, now: datetime) -> tuple[memdoc.Item, ...]:
        return memview.partition(s.learned, life_day(now)).deep

    def _deep_pool(self, now: datetime) -> tuple[memdoc.Item, ...]:
        """这一段沉在后面的学到的；重启接着已有的一段时还没算过，按现在算一次。"""
        if self._deep_learned is None:
            self._deep_learned = self._deep_of(self.state, now)
        return self._deep_learned

    def _echoes(self, text: str, out: list[Stimulus], now: datetime) -> tuple[str, list[int]]:
        """这一轮的话让她想起了什么（dfy/dejavu.py）：接在末尾；还给想起的学到的条目编号。
        只看刺激自带的 cue（他说的话、群里别人说的话）；整理时或没有 cue 时不想。"""
        cues = [x.cue for x in out if x.cue]
        if self.state.tidy is not None or not cues:
            return text, []
        deep = self._deep_pool(now)
        old_diaries = self.state.diaries[:-1]  # 最近一篇在系统提示里
        if not deep and not old_diaries:
            return text, []
        echoes = dejavu.awaken("\n".join(cues), deep, old_diaries, seen=self._awakened)
        if not echoes:
            return text, []
        self._awakened |= {e.key for e in echoes}
        return text + "\n\n" + dejavu.format_echoes(echoes), [e.item_id for e in echoes if e.item_id is not None]

    # ---- 想 ----

    def _prepare_input(self, now: datetime) -> int:
        """先登记实际交给模型的刺激，返回判断插话用的队列编号。"""
        if self._q.waiting():
            self.studio.take(now)
        f = self._feel(now)
        senses = feelmod.senses(f, self.state.ctx_tokens, self.state.ctx_bytes)
        if self._told_senses is not None and senses != self._told_senses:
            # 有一根体感换了一阶：跟着这一份报一次（不单独叫她；心跳、新一段的第一条报过的不重复）
            self._q.add(stamp(now, f"{self._feel_line(f, small=False)}。"), Level.ALONG)
        self._told_senses = senses
        out = intake.select(self._q.ready(), face_to_face=devices.face_to_face(self.state))
        for organ in self.organs:
            organ.view(now, out)  # 这一轮真给到她的是哪几条（敲门只回给她看到了的那台）
        pics = intake.images(out, self.state.session)  # 面对面合批只留最新图并对连续同图去重；其余照旧各自带图
        text = "\n".join(x.text for x in out)
        groups = {x.group[0]: x.group[1] for x in out if x.group}
        if groups:
            text += chr(10) + reply_in_group(list(groups))
        if any(x.kind == "buzz" for x in out):  # 有新的私信、群消息：要回的那一刻手边有哪些表情包
            text += phone.sticker_line(self.state)
        self.asking = tuple((c, n) for n, c in groups.items())  # 这一份里没有群的话：之后画的、写的不算哪个群要的
        took = [x.id for x in out]
        taken_at = max((x.id for x in self._q.ready()), default=0)  # 这之后来的才是她想的时候新来的
        sensed = sum(len(x.text) for x in out if x.kind == "scene")  # 替她写的画面和声音（体力照图算，dfy/core/feel.py）
        recalled: list[int] = []
        if text:
            text, recalled = self._echoes(text, out, now)
            self.rec(ev.STIMULUS, {"text": text, "took": took} | ({"images": pics} if pics else {})
                     | ({"sensed": sensed} if sensed else {}) | ({"recalled": recalled} if recalled else {}))
        elif took:
            self._q.drop(took, "empty")
        self._followup = False
        self._quiet_since = None
        self._quiet_until = None
        model_turn.trim_old_images(self.rec)
        return taken_at

    def _think(self, now: datetime) -> None:
        taken_at = self._prepare_input(now)
        request = model_turn.Request(self.rec, self.ds, self.images_dir, self.write_boards, self._refused, self._told_unsaid)
        tidy = self.state.tidy is not None
        try:
            t = request.run()
            self.progress()
        except LLMError as e:
            self._turn_failed(now, e, request.image_bytes)
            return
        self._attempts = 0
        self._let_think = False
        turn_ev = self.rec(ev.TURN, request.payload(t))
        self._pending = list(t.tool_calls)
        self._round = Round(thought=t.reasoning or "")
        if tidy:
            if not t.tool_calls:
                self._pending = None
                self._tidy_cut = "dozed"  # 整理时一轮什么都没调：当她停下了，身体替她收尾（算没整理完，照旧夜里"睡着了"）
            return  # 整理时的正文留在心里，不说出去
        # 「安静」（quiet；旧档案里的 think 同此）当场做完：不发、不念，也不用为它接着想一轮。剩下的调用照常排着
        rest = []
        for c in t.tool_calls:
            cname = (c.get("function") or {}).get("name")
            if cname in (hand.QUIET, "think"):
                out = self._hand_call(now, c)
                self._result(c["id"], cname, out)
            else:
                rest.append(c)
        self._followup = False
        self._pending = rest
        if self.outside is not None:
            self.outside.noted(t.content)  # 刚看完一页：这一轮的正文就是这一页的见闻
        content = t.content or ""
        if split(content):
            after = turn_ev.ts
            # 思考期间收件箱里到的新消息先收进来，让 gate.stale（防过期重答）真正看到并判一次；按 turn_ev.ts 截止保证回放一致
            if self.inbox.next_at() is not None and self.inbox.next_at() <= after:
                self.cell.receive(after)
        since = [x.text for x in self._q.ready() if x.id > taken_at and x.level != Level.ALONG]
        if self.gate.stale(content, since):
            # 接不上了：先不发；队列里已有新刺激时按附带级跟着下一轮一起给，不再单拆一轮
            self._q.add(self.gate.unsent_note(content), Level.ALONG if self._q.waiting() else Level.PLAIN)
            self._round.unsaid = True
            return
        # 「面对面」（在哪说、怎么说）先于这一轮的话生效：先过去再说、切成语音再说。只提前排在睡、整理前面的；
        # 结果照调用的先后记（_run_calls 走到它时记）
        for c in t.tool_calls:
            name = (c.get("function") or {}).get("name")
            if name in (hand.SLEEP, hand.TIDY):
                break
            if name == hand.FACE:
                self._round.ahead[c["id"]] = self._hand_call(now, c)
        queued, dropped = self.gate.say(content, self._round.thought)
        if dropped:
            self._q.add(self.gate.aside_note(dropped), Level.ALONG)
        self._round.said = bool(queued)
        if not self._pending:
            self._quiet(now, said=bool(queued))

    def _turn_failed(self, now: datetime, e: LLMError, image_bytes: int | None) -> None:
        if e.status == 413 and image_bytes is not None:
            # 这一包太大、模型那头不收（带着的图比 CTX_FORCE_BYTES 那条线先撞到它的上限）：再发还是一样，
            # 当成余量用光。记下来以后图只留一句话，下一圈身体照常强制整理，整理完开新一段。
            # 照实告诉她一句：身体这会儿已经在整理，这一句叫她接着想
            self.rec(ev.ERROR, {"where": "core", "error": str(e)[:200], "fact": "带着的图太重，模型一包收不下",
                                "image_bytes": max(image_bytes, config.CTX_FORCE_BYTES)})
            self._q.add(stamp(now, TOO_HEAVY))
            self._attempts = 0
            self._let_think = False
            return
        if model_turn.content_risk(e):
            cur = self.state.session
            if cur is not None and any(m.get("role") == "assistant" for m in cur.messages):
                # 未响应的新消息已经全部遮蔽仍过不了审核（历史消息或之前的回复撞了审）：安全切段保活
                self.rec(ev.ERROR, {"where": "core", "error": str(e)[:200],
                                    "fact": "这段会话里留着过不了审核的内容，先切到新的一段"})
                if self.state.tidy is not None and self.state.feel.mode != feelmod.AWAKE:
                    self._act({"act": "up", "why": "done"})
                self.rec(ev.SESSION_END, {"why": "content_risk"}
                         | ({"tidy": self.state.tidy, "cut": "content_risk"} if self.state.tidy else {}))
                self._start_session(now, CONTENT_RISK_RESET)
                self._attempts = 0
                self._let_think = False
                return
        self._attempts += 1
        self.rec(ev.ERROR, {"where": "core", "error": str(e), "fact": "想事情的时候脑子卡了一下"})
        if self._attempts < config.TURN_ATTEMPTS:
            self._q.add(stamp(now, f"脑子卡了一下，刚才那下没想成（{str(e)[:80]}）。"))
        else:
            self._attempts = 0
            self._q.add(stamp(now, f"脑子又卡了一下，没想下去（{str(e)[:80]}）。"), Level.ALONG)
            self._quiet_since = now  # 放下这件事：之后没别的事来，心跳照样补位
            self._quiet_until = None
            self._let_think = False

    def _quiet(self, now: datetime, *, said: bool) -> None:
        """一轮想完没再调工具：手上没事了，歇着（_still）；说了话的等话说完再歇。
        什么都没说的一轮，思考里写好了话却没说，先提醒一次。"""
        self._pending = None
        self._quiet_since = now
        self._quiet_until = (now + timedelta(minutes=self._round.quiet_minutes)
                             if self._round.quiet_minutes is not None else None)
        self._end_activity("done")  # 上一轮用的工具到这儿结束（监视器、断片不再一直写着"在看手机"）
        if said:
            self._told_unsaid = False
            self._round.after_speech = True  # 等话发完再告诉器官（_step 里 speech 不忙了那一刻）
            return
        self._turn_done()
        thought = self._round.thought
        if not self._told_unsaid and thought.strip() and self.judge.unsaid(thought):
            self._told_unsaid = True
            self._q.add(stamp(now, UNSAID))
            return
        self._told_unsaid = False
        self._still(now)

    def _still(self, now: datetime) -> None:
        """手上没事了就歇着，回体力：来了事、到她定的点（quiet 的 minutes）、心跳、回满都会起来。
        歇不下去（体力满了、有一根指针到头了）就醒着安静待着，到头的那根下一圈身体替她做主。"""
        if self._rested_out(now):
            self._doing("idle", until=self._quiet_until)
            return
        minutes = self._round.quiet_minutes
        self._act({"act": "rest", "why": "self"} | ({"minutes": minutes} if minutes is not None else {}))

    # ---- 做 ----

    def _run_calls(self, now: datetime) -> None:
        """一个个做这一轮的调用。去睡了、整理完了，后面的照实回没做。"""
        closed: str | None = None  # 前面已经去睡 / 整理完了：后面的调用照实回没做
        while self._pending:
            self.progress()
            c = self._pending.pop(0)
            fn = c.get("function") or {}
            name = str(fn.get("name") or "")
            self._call_id = c["id"]
            if closed is not None:
                self._result(c["id"], name, f"{name} 没做：{closed}")
                continue
            if self._round.unsaid and name in hand.WITH_WORDS:
                self._result(c["id"], name, f"{name} 没做：这一轮的话没全说出口，跟着话的动作也没做。")
                continue
            read_before = self.cards.read.copy() if name == hand.USE else None
            out = self._round.ahead.pop(c["id"]) if c["id"] in self._round.ahead else self._hand_call(now, c)
            read_block = next(iter(self.cards.read - read_before), None) if read_before is not None else None
            if isinstance(out, Result):
                self._result(c["id"], name, out.text, out.images, read_block=read_block)
            else:
                self._result(c["id"], name, out, read_block=read_block)
            if self.doing() is Doing.SLEEP:
                closed = "已经睡下了。"
            elif self._tidy_done:
                closed = "已经整理完了。"
        self._pending = None
        self._turn_done()
        if self.doing() is not Doing.WORK:
            self._settle(now)  # 去睡了、开始整理：该停的当场停（通话），不等下一圈

    def _hand_call(self, now: datetime, c: dict) -> "str | Result":
        """做她手上的一样：参数先照参数表查（整数写成 "#12" 也认），再交给 _do。返回给她的结果（这里不记，调用方照调用的先后记）。"""
        fn = c.get("function") or {}
        name, raw = str(fn.get("name") or ""), fn.get("arguments")
        self._call_id = c["id"]
        try:
            args = json.loads(raw) if raw and raw.strip() else {}
        except json.JSONDecodeError as e:
            return f"{name} 没做：参数不是合法的 JSON（{e.msg}）"
        if not isinstance(args, dict):
            return f"{name} 没做：参数应该是一个对象"
        spec = hand.SPEC.get(name)
        block = str(args.get("block") or "").strip() if name == hand.USE else ""
        if block in hand.NAMES:  # 把手上的一样当成工具块：说清楚在哪，别让她照参数报错一样样试
            return f"{name} 没做：{block} 是我手上的一样，不是工具块，要直接调 {block}，参数照它自己的写。"
        legacy_use = name == hand.USE and "do" in args and "say" not in args
        if spec is not None and not legacy_use:
            for k, v in list(args.items()):  # 整数参数写成 "#12" / "12"（看到的编号就是这么写的）也认，同 Toolbox
                if (spec.params["properties"].get(k) or {}).get("type") == "integer" and isinstance(v, str):
                    n = seq_of(v)
                    if n is not None:
                        args[k] = n
            try:
                check_args(spec.params, args)  # 手上这几样也照参数表校验（里层工具由 Toolbox 自己校验）
            except BadParams as e:
                return f"{name} 没做：{e}"
        return self._do(now, name, args)

    def _settle(self, now: datetime) -> None:
        for organ in self.organs:
            organ.settle(now)

    def _rested_out(self, now: datetime) -> bool:
        """歇不下去：体力满了（再歇一个 CORE_TICK 就到 100，到了身体就把她叫起来），或者有一根指针到头了。
        精力到 0 要睡，自己歇下回了一点精力就轮不上强制睡了。体力到 0 也不自己歇，留给下一圈身体强制歇，立即回体力。"""
        tick = config.CORE_TICK.total_seconds() / 3600
        f = self._feel(now)
        forced = feelmod.forced(f, self.state.ctx_tokens, self.state.ctx_bytes)
        return feelmod.rest_vigor(f.vigor, tick, f.rates) >= 100 or forced is not None

    def _unseen(self) -> int:
        """有事、她还没看到的几件（附带的回执不算）：队列里的，收件箱里已经到了还没收的，手机攒着等他说完的。"""
        n = sum(1 for x in self._q.ready() if x.level != Level.ALONG)
        arrived = self.inbox.next_at()
        if arrived is not None and arrived <= self.clock.now():
            n += 1
        return n + self.cell.holding() + (0 if self.cell.settling else len(self.state.unheard))

    def _queued(self) -> bool:
        """队列里有她还没看到的事（附带的不算），或者他当面说的、这一圈就会听见的：完整状态这时跟着它们一起给。
        收件箱里还没收的、手机攒着等他说完的不算（还没进队列，跟着它们就得一直等）。"""
        return (any(x.level != Level.ALONG for x in self._q.ready())
                or (bool(self.state.unheard) and not self.cell.settling))  # 还没说完的不是"这一圈就会听见"

    def _do(self, now: datetime, name: str, args: dict) -> "str | Result":
        """她手上的一样：歇、睡、整理是身体的事；翻、记、用工具接现有的程序。"""
        tidying = self.state.tidy is not None
        big = self.state.tidy == "big"
        paging = name == hand.USE and str(args.get("say") or args.get("do") or "").strip() == MORE  # 翻出来的一屏没看完：整理时也能往下翻
        checking = name == hand.USE and str(args.get("block") or "").strip() == "校对员"
        if tidying and name not in (hand.NOTE, hand.RECALL, hand.TIDY) and not paging and not (big and checking):
            return f"{name} 没做：{TIDY_ONLY}"
        if checking:
            if not big:
                return "用工具 没做：校对员只在大睡那次整理时才在。"
            if self.checker is None:
                return "用工具 没做：现在没接校对员。"
            extra = args.get("with") if isinstance(args.get("with"), dict) else {}
            question = str(args.get("on") or args.get("say") or extra.get("question") or extra.get("text") or "").strip()
            if not question:
                return "用工具 没做：跟校对员商量要在 on 里写明你想问或回应的话。"
            return nightcheck.consult(self, now, question)
        if name in (hand.SLEEP, hand.TIDY) and not tidying:
            unseen = self._unseen()
            if unseen:
                # 刚来了事她还没看到：先给她看，要不要睡、整理她看了再定
                return f"{name} 没做：刚来了 {unseen} 件事还没看，先看看再定。"
        if name == hand.QUIET:
            if args.get("minutes") is None:
                self._round.quiet_minutes = None
                return STAYED
            minutes = max(1, min(int(args["minutes"]), config.QUIET_MAX_MINUTES))
            self._round.quiet_minutes = minutes
            return f"安静待着，{minutes} 分钟后再抬头看一眼。"
        if name == "think":
            return KEPT
        if name == hand.SLEEP:
            if feelmod.slept_enough(self._feel(now)):
                return "sleep 没做：不困也不累，睡不着。"  # 两根都在睡觉能回到的头上：睡下去马上又醒
            if args.get("minutes") is None:  # 没定闹钟：睡到睡够了自己醒（11-22 他定：睡多久不是睡前定的，闹钟是有事才定）
                self._act({"act": "sleep", "why": "self"})
                return self._gone() + "睡下了。" + heart.overslept(self._feel(now))
            minutes = max(1, int(args["minutes"]))
            self._act({"act": "sleep", "minutes": minutes, "why": "self"})
            return self._gone() + f"睡下了，闹钟定在 {minutes} 分钟后。" + heart.overslept(self._feel(now))
        if name == hand.TIDY:
            if tidying:
                self._tidy_done = True
                return "整理完了。"
            self._act({"act": "tidy", "why": "self"})
            return self._tidy_text(now, "self")
        if name == hand.FACE:
            return self._face(now, args)
        if name == hand.RECALL:
            if args.get("date"):
                out = self._inner("read_day", {k: args[k] for k in ("date", "part", "after") if args.get(k)},
                                  night=big)
                return _renamed(out, "read_day 没做", "recall 没做")
            return self._inner("recall", {k: args[k] for k in ("query", "since") if args.get(k)}, night=big)
        if name == hand.NOTE:
            what = args.get("what")
            if what not in NOTE_TOOLS:
                return f"note 没做：what 写这几样之一：{'、'.join(NOTE_TOOLS)}。"
            inner, extra = NOTE_TOOLS[what]
            given = args.get("with") or {}
            if not isinstance(given, dict):
                return "note 没做：with 要是一个对象。"
            # 这一段第一次记这一份：结果前面带上它的写法（hand.py 里说的"第一次记时会告诉我"）
            head = "" if what in self._noted else self.cards.note_manual(what, inner)
            self._noted.add(what)
            out = self._inner(inner, {**given, **extra}, night=big)
            text = out.text if isinstance(out, Result) else out
            text = (head + "\n\n" if head else "") + text.replace(f"{inner} 没做", f"note（{what}）没做", 1)
            return Result(text, out.images) if isinstance(out, Result) else text
        if name == hand.MOVE:
            return _as_hand(self._inner("pose", {k: args[k] for k in ("action", "box", "seconds") if k in args},
                                        night=False))
        if name == hand.USE:
            # 新格式（say/text）走同步手脚层；旧格式（do/on/with）保留直通（兼容历史回放与旧测试）
            self._left = ""
            if "say" in args:
                _, out = executor.execute(self.ds, self.cards, self, args, night=False,
                                          on_start=self._starting, shape=self._windowed)
            else:
                _, out = self.cards.call(self, args, night=False, on_start=self._starting,
                                         shape=self._windowed)
            left = self._gone()
            if not left:
                return out
            return Result(left + out.text, out.images) if isinstance(out, Result) else left + out
        return f"手上没有叫 {name} 的。"

    def _face(self, now: datetime, args: dict) -> str:
        """「面对面」：在哪（去哪台、回自己这边，接 go_to）、说话用字还是出声、看不看、听不听、专注度。改了哪几样记哪几样
        （act face），再按现在的样子算通话（眼睛的 settle），最后照实说两头这会儿各开着什么。"""
        s = self.state
        said = []
        at = str(args.get("at") or "").strip()
        change: dict = {}
        if args.get("say") is not None:
            if args["say"] not in ("文字", "语音"):
                return "face 没做：say 写文字或语音。"
            if args["say"] != s.speak_mode:
                change["voice"] = args["say"]
        if args.get("focus") is not None:
            if args["focus"] not in config.FACE_FOCUS:
                return FOCUS_BAD
            if args["focus"] != s.focus:
                change["focus"] = args["focus"]
        for k in ("see", "hear"):
            if args.get(k) is not None and args[k] != getattr(s, k):
                change[k] = args[k]
        if not at and not change and all(args.get(k) is None for k in ("say", "see", "hear", "focus")):
            return "face 没做：at、say、see、hear、focus 至少填一样。"
        if at and at != s.at:  # 已经在那台就不用再去（同一次改看、听时不报"没做"）
            moved = self._inner("go_to", {} if at == hand.HOME else {"device": at}, night=False)
            said.append(_as_hand(moved) if isinstance(moved, str) else moved.text)
        if (change.get("see") or change.get("hear")) and not self.sight.writes:
            for k in ("see", "hear"):
                if change.get(k):  # 想开的开不了；想关的照样关
                    change.pop(k)
            said.append("看、听开不了：这会儿收不到那边的画面和声音。")
        if change:
            self._act({"act": "face"} | change)
        if change.get("voice") == "语音":
            said.append(VOICE_ON if self.outbox.voice is not None else VOICE_OFFLINE)
        self.sight.settle(now)
        return "\n".join(said + [self._face_line() + "。"])

    def _starting(self, name: str, raw: str) -> None:
        """用工具真要做之前（没被拒）：记成在干什么；转去做别的事时，别家正看着的页算离开。"""
        if self.toolbox.works(name):
            self._leave("work")
        self._doing(name)
        if self.outside is not None:
            self.outside.switch(name)

    def _leave(self, why: str) -> None:
        """去做事（算做事的那些工具，Tool.work）、去睡：不在那台了，回自己这边（11-23 他定：在一台上就是陪着他，
        等他说话、跟他说话；做别的事不在他眼前做）。和她自己回去是同一回事（go_to），why 记是哪样带走的。
        本来就在自己这边什么都不做。回话里带的那一句留在 _left，由 _gone 取。"""
        at = self.state.at
        if at is None:
            return
        self.rec(ev.MOVE, {"to": None, "why": why})
        self.face.place(None)
        self.sight.settle(self.clock.now())
        self._left = f"从「{at}」回到了自己这边。\n"

    def _gone(self) -> str:
        """这一下让她离开了那台时回话里带的那一句（没离开是空的），取走就清掉。"""
        left, self._left = self._left, ""
        return left

    def _inner(self, name: str, args: dict, *, night: bool) -> "str | Result":
        if self.toolbox.get(name) is None:
            return f"{name} 没做：这一段没有接上它。"
        out = self.toolbox.call(self, name, json.dumps(args, ensure_ascii=False), night=night)
        return self._windowed(name, out)

    def _windowed(self, inner: str, out: "str | Result") -> "str | Result":
        """太长的结果一次给一屏，没给的记进 rest（不进会话），接着看时给。"""
        text = out.text if isinstance(out, Result) else out
        # 跑程序的输出结尾要紧（退出状态、报错在最后），一屏留头尾；归进一块的（逛、新闻这些，交回的是一页、一批条目）照旧留开头
        tail = inner.startswith(config.RESULT_TAIL_TOOLS) and not self._block_of(inner)
        shown, rest = window(text, config.TOOL_RESULT_CHARS, tail=tail)
        for old, new in MORE_HINTS:
            shown = shown.replace(old, new)
        if inner == "more" and self.more_of:
            shown = moretools.HEAD + shown  # 接着上一屏看的：前面照旧标一句，不占这一屏的字数
        self._rest = rest
        return Result(shown, out.images) if isinstance(out, Result) else shown

    def _result(self, call_id: str, name: str, content: str, pics: tuple = (), rest: str = "",
                more_of: int | None = None, *, read_block: str | None = None) -> None:
        rest = rest or self._rest
        self._rest = ""
        payload = {"call_id": call_id, "name": name, "content": content}
        if rest:
            payload["rest"] = rest
        if more_of or self.more_of:
            payload["more_of"] = more_of or self.more_of
            self.more_of = None
        if pics:
            payload["images"] = [dict(x) for x in pics]
        if read_block is not None:
            payload["read_block"] = read_block
        self.rec(ev.TOOL_RESULT, payload)
        self._followup = True

    # ---- 她在做什么（监视器照旧读 state.activity） ----

    _ACT_LABELS = labels.CORE

    def _act(self, payload: dict) -> None:
        """记她能做的那几样的起止（act），顺手记活动：歇、睡、整理开始一项，回神、醒来结束。"""
        self.rec(ev.ACT, payload)
        act = payload["act"]
        if act == "sleep":
            self._left = ""
            self._leave("sleep")  # 去睡了：不在那台了；身体让睡的没有回话，醒来状态里写着她在自己这边
            if self.outside is not None:
                self.outside.leave_all()  # 插件上正看着的页算离开，记成见闻（照旧）
        if act in ("rest", "sleep", "tidy"):
            self._doing(act, self.state.feel.until if act != "tidy" else None)
        elif act == "up":
            self._end_activity("up")
        self._show()  # 睡着、醒来也推给客户端

    def _doing(self, name: str, until: datetime | None = None) -> None:
        """开始一项活动（监视器"在干什么"）：工具按它的说法，歇、睡、整理、发呆按上面那张表；说法为空的不记。"""
        label = self.label(name)
        if not label or (self.state.activity == name and until is None):
            return
        self._end_activity("switch")
        block = self._block_of(name)
        self.rec(ev.ACTION_START, {"action": name, "label": label, "params": {},
                                   "until": until.isoformat() if until else None}
                 | ({"work": True} if self.toolbox.works(name) else {}) | ({"block": block} if block else {}))
        self._show()

    def _end_activity(self, why: str) -> None:
        if self.state.activity is not None:
            self.rec(ev.ACTION_END, {"action": self.state.activity, "why": why})
            self._show()

    def _show(self) -> None:
        """客户端上她此刻的样子：醒没醒、在干什么，和监视器"在干什么"同一个来源。"""
        if self._pet is None:
            return
        s = self.state
        self._pet.state(self.doing() is not Doing.SLEEP, self.label(s.activity) if s.activity else "",
                        s.speak_mode == "语音", labels.scene_of(s.activity, self._block_of(s.activity)))

    def _turn_done(self) -> None:
        """这一轮做完了（工具跑完、停在歇上，或者没调工具）：告诉各器官（敲门的那台等着回话，手机按它留意他回没回）。"""
        for organ in self.organs:
            organ.turn_done(self._round.said)

    # ---- 工具程序回调的那几个（照旧的口子） ----

    def pull(self) -> None:
        self.cell.receive(self.clock.now(), buzz=False)

    def persona(self) -> str:
        return self._persona() or prompting.NO_PERSONA

    def diary_day(self):
        """日记写的是哪一个生活日：大睡醒来前那次整理写的是入睡那天（凌晨 4:30 换天）；别的时候是现在。"""
        f = self.state.feel
        if self.state.tidy == "big" and f.mode_since is not None:
            return life_day(f.mode_since)
        return life_day(self.clock.now())

    def _block_of(self, name: str | None) -> str:
        """这项活动用的工具声明在名片的哪一块（工作室 tools.toml 里写的 block）；没声明、不是工具为空。"""
        tool = self.toolbox.get(name) if name else None
        return str((tool.placed or {}).get("block") or "") if tool is not None else ""

    def label(self, name: str) -> str:
        """一项活动的说法（监视器、断片、做过的事）：内核自己的几样、旧档案里的活动名，再是工具。"""
        found = self._ACT_LABELS.get(name) or labels.OLD.get(name)
        if not found and self.outside is not None:
            found = self.outside.label_of(name)
        return found or self.toolbox.label(name)

    def send_picture(self, text: str, picture: dict, app: str = "") -> None:
        """「聊天·发」：收藏的图、工作室的文件和语音，经聊天软件发给他（附件是消息，不进客户端）。"""
        self.speech.start_chat([text], picture, app=app)
        self._round.said = True  # 这一轮跟他说了（敲门的那台回"回了话"；没发出去回执到时再改）

    def message_him(self, parts: list[str], reply: str = "", app: str = "") -> None:
        """「聊天·说」：经聊天软件给他发的几段。reply：回的是哪一条，app 是那条所在的软件。"""
        self.speech.start_chat(parts, reply=reply, app=app)
        self._round.said = True


# 里层工具的回话里她手上没有的说法 → 她认得的（move 接 pose，face 的"在哪"接 go_to）
_HAND_WORDS = (("pose 没做", "move 没做"), ("go_to 没做", "face 没做"))


def _as_hand(out: "str | Result") -> "str | Result":
    for old, new in _HAND_WORDS:
        out = _renamed(out, old, new)
    return out


def _lasted(now: datetime, f: feelmod.Feel, word: str) -> str:
    """歇了、睡了多久（word 是"歇"或"睡"）；撑不住歇下、睡过去的，原因说在前面。"""
    out = f"{word}了{body.duration(now - f.mode_since)}"
    return ({"歇": "刚才累得撑不住，", "睡": "刚才困得撑不住睡过去了，"}[word] if f.forced else "") + out


def _renamed(out: "str | Result", old: str, new: str) -> "str | Result":
    """里层工具回话里的名字换成她手上那一样的（"read_day 没做" → "recall 没做"）。"""
    if isinstance(out, Result):
        return Result(out.text.replace(old, new), out.images)
    return out.replace(old, new)
