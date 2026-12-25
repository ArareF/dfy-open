"""把各部分接起来。密钥从 .env 读，不进仓库。"""

import logging
import os
import subprocess
from functools import cache
from pathlib import Path

import httpx
from dotenv import load_dotenv

from . import config, tags
from .clock import Clock
from .codex import Codex
from .core.life import AvatarFetcher, Core, Hearer, Pet, Poker, Reactor, ShowStatus, Unsender
from .devices import Signals
from .events import EventLog
from .groups import GroupBox, channels_from
from .inbox import Inbox
from .helper import Helper, ReplayHelper
from .llm import Claude, DeepSeek, GeminiDecision, Jev, OpenAICompat
from .look import Eyes
from .outbox import Sender, Typing
from .paint import Painter
from .animate import Animator
from .compose import Composer
from .ear import CheapEar, Ear
from .perception import DeepSeekPerceiver, GeminiPerceiver, JevPerceiver
from .plugins import McpPlugins, Plugins
from .recorder import Recorder
from .relay import Calls, Relay
from .vad import has_speech
from .voice import Voice
from .web import Web


def build_awake(log: EventLog, clock: Clock, *, deepseek_key: str, openrouter_key: str,
                transport: httpx.BaseTransport | None = None, inbox: Inbox | None = None, persona=None,
                rec: Recorder | None = None, plugins: Plugins | None = None,
                sender: Sender | None = None, typing: Typing | None = None,
                images_dir: Path = config.IMAGES_DIR, web: Web | None = None, reactor: Reactor | None = None,
                unsender: Unsender | None = None, poker: Poker | None = None, show_status: ShowStatus | None = None,
                hearer: Hearer | None = None, avatar: AvatarFetcher | None = None,
                signals: Signals | None = None, pet: Pet | None = None, groups: GroupBox | None = None,
                anthropic_key: str = "", openai_key: str = "", painter: Painter | None = None,
                gemini_key: str = "", composer: Composer | None = None, ear: Ear | None = None,
                xai_key: str = "", animator: Animator | None = None,
                voice=None,
                assist: str = "", assist_key: str = "", claude_look: bool = True, decision_key: str | None = None,
                codex_helper: bool = False, codex_image: bool = False, codex_sound: bool = False,
                night_check: bool = config.NIGHT_CHECK_ENABLED,
                helper_: Helper | ReplayHelper | None = None, write_boards: bool = True,
                his_facts: str = "", media_async: bool = True, media_replay=None,
                chat_apps: tuple[str, ...] = tuple(config.CHAT_APP_NAMES)) -> Core:
    """身体，工具由 dfy/core/hand.py 和 dfy/tools 给出。
    小脑和直觉按 Gemini Decision、JEV 顺序问，反射还可退到 DeepSeek。
    decision_key 默认用 gemini_key；回放单独接判断，避免顺带打开没记录的画画、作曲、听音。
    web：搜索 / 抓取（回放时换成按记录作答的）；
    没给就用真的，和模型走同一个 transport（测试里的假模型也接住它，不出网）。
    signals、pet：形象的设备（第 17 节），队列要和 inbox 共用 wake；pet 接了桌宠通道才给。
    groups：群信箱（第 6 节"群聊"），Discord 往里放。anthropic_key：有才接夜里的校对员（dfy/nightcheck.py）。
    openai_key、gemini_key、xai_key、codex_image：画画（dfy/paint.py）按 Codex → GPT → Nano Banana → Grok 顺延，
    有哪家配置就接哪家，一家都没有就没有，接了工作室才有 draw；painter 直接给（回放时按记录作答的）就不看 key。
    gemini_key 也管作曲（dfy/compose.py）和耳朵（dfy/ear.py），接了工作室才有 compose、listen；composer、ear 同 painter。
    xai_key 同时管让图动起来（dfy/animate.py，接了工作室才有 animate）；animator 同 painter。
    assist：看图、校对员、子代理交给谁（config.ASSIST_ENV）。不填：有 anthropic_key 就是 Claude；
    填 ASSIST_PROVIDERS 里的名字（assist_key 是那家的 key）就是那家，那家填了 look 的也细看图，没填看图回到 flash；off 全关。
    claude_look：Claude 看不看图（回放时照 boot 记的）。helper_：直接给（回放时按记录作答的）就不自己造。
    write_boards：身体自己拼的图（网上的动图分镜）画不画进 images_dir；回放时 False，只按输入算名字。
    身体是 dfy/core/life.py 的 Core。"""
    rec = rec or Recorder(log, clock)
    ds = DeepSeek(deepseek_key, clock, rec.model_call, transport)
    if decision_key is None:
        decision_key = gemini_key
    decision = GeminiPerceiver(GeminiDecision(decision_key, rec.model_call, transport)) if decision_key else None
    perceiver = JevPerceiver(Jev(openrouter_key, rec.model_call, transport)) if openrouter_key else None
    assist = assist or (config.ASSIST_CLAUDE if anthropic_key else config.ASSIST_OFF)
    brain_for, checker, eyes = None, None, Eyes(ds, images_dir)
    if assist == config.ASSIST_CLAUDE and anthropic_key:
        assist_client = Claude(anthropic_key, rec.model_call, transport)
        checker = assist_client if night_check else None

        def brain_for(hook):
            return Claude(anthropic_key, hook, transport)

        if claude_look:
            eyes = Eyes(ds, images_dir, assist_client, (config.LOOK_CLAUDE_MODEL, config.LOOK_CLAUDE_EFFORT))
    elif assist in config.ASSIST_PROVIDERS and assist_key:
        assist_client = OpenAICompat(assist, assist_key, clock, rec.model_call, transport)
        checker = assist_client if night_check else None

        def brain_for(hook):
            return OpenAICompat(assist, assist_key, clock, hook, transport)

        eyes = Eyes(ds, images_dir, assist_client, assist_client.look)
    if codex_helper and assist != config.ASSIST_OFF:
        brain_for = Codex
    the_web = web if web is not None else Web(deepseek_key, transport)
    if helper_ is None and brain_for is not None and plugins is not None and config.STUDIO_PLUGIN in plugins.names:
        helper_ = Helper(brain_for, plugins, clock, the_web)
    return Core(rec, ds, perceiver=perceiver, backup=DeepSeekPerceiver(ds), decision=decision, inbox=inbox, persona=persona,
                 version=code_version(), images_dir=images_dir, plugins=plugins, sender=sender, typing=typing,
                 eyes=eyes, web=the_web,
                 reactor=reactor, unsender=unsender, poker=poker, show_status=show_status, hearer=hearer, avatar=avatar,
                 signals=signals, pet=pet, groups=groups,
                 checker=checker, helper_=helper_, write_boards=write_boards, voice=voice,
                 his_facts=his_facts, media_async=media_async, media_replay=media_replay, chat_apps=chat_apps,
                 painter=painter if painter is not None else _painter(openai_key, gemini_key, xai_key, transport, codex_image),
                 composer=composer if composer is not None else (
                     Composer(gemini_key, transport, sound_enabled=codex_sound) if gemini_key else None),
                 animator=animator if animator is not None else Animator(xai_key, transport) if xai_key else None,
                 ear=ear if ear is not None else Ear(gemini_key, transport,
                                                     tagger=tags.tag if tags.available() else None) if gemini_key else None)


def _painter(openai_key: str, gemini_key: str, xai_key: str, transport, codex_image: bool = False) -> Painter | None:
    painter = Painter({config.OPENAI_KEY_ENV: openai_key, config.GEMINI_KEY_ENV: gemini_key,
                       config.XAI_KEY_ENV: xai_key}, transport, codex_image=codex_image)
    return painter if painter.names else None


def local_feeds() -> McpPlugins:
    """新闻那一份代码直接在本进程里跑（抓真实网站），不连工作室：本机试跑、模拟一天用。"""
    from plugins.feeds.server import build_server

    return McpPlugins({"feeds": build_server()})


def discord_from_env(inbox: Inbox, clock: Clock, groups: GroupBox | None = None):
    """Discord 三项都空就不接。填了任一项就要求 Bot 令牌和他的用户 ID 配齐。"""
    load_dotenv(config.ROOT / ".env")
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    user = os.environ.get("DISCORD_USER_ID", "").strip()
    group_ids = os.environ.get(config.DISCORD_GROUP_CHANNELS_ENV, "").strip()
    if not (token or user or group_ids):
        logging.getLogger(__name__).info("没有配置 Discord，不接 Discord")
        return None
    missing = [k for k, v in (("DISCORD_BOT_TOKEN", token), ("DISCORD_USER_ID", user)) if not v]
    if missing:
        raise SystemExit(f".env 里缺少：{', '.join(missing)}（参考 .env.example）")
    if not user.isdigit():
        raise SystemExit("DISCORD_USER_ID 应该是一串数字（Discord 里开发者模式 → 右键自己 → 复制用户 ID）")
    try:
        channels = channels_from(group_ids)
    except ValueError as e:
        raise SystemExit(f"{config.DISCORD_GROUP_CHANNELS_ENV}：{e}（Discord 里开发者模式 → 右键频道 → 复制频道 ID）")
    from .discord_im import DiscordIM

    return DiscordIM(token, int(user), inbox, clock, groups=groups, channels=channels, ear=ear_from_env())


def ear_from_env() -> Ear | None:
    """耳朵（dfy/ear.py）：.env 有 DFY_GEMINI_KEY 才有，他的语音先交给它听；没有就本地听写。"""
    key = os.environ.get(config.GEMINI_KEY_ENV, "")
    return Ear(key) if key else None


def qq_from_env(inbox: Inbox, clock: Clock, groups: GroupBox | None = None):
    """它的 QQ（标准 OneBot 11）。.env 里没有令牌就不接。QQ 群和 Discord 的群进同一个群信箱。"""
    load_dotenv(config.ROOT / ".env")
    token = os.environ.get(config.QQ_TOKEN_ENV, "")
    if not token:
        logging.getLogger(__name__).info("没有 %s，不接 QQ", config.QQ_TOKEN_ENV)
        return None
    user = os.environ.get(config.QQ_USER_ENV, "")
    if not user.isdigit():
        raise SystemExit(f"{config.QQ_USER_ENV} 应该是他的 QQ 号（一串数字）")
    try:
        channels = channels_from(os.environ.get(config.QQ_GROUPS_ENV, ""))
    except ValueError as e:
        raise SystemExit(f"{config.QQ_GROUPS_ENV}：{e}（QQ 群号）")
    from .qq_im import QQIM

    return QQIM(os.environ.get(config.QQ_URL_ENV, config.QQ_URL), token, int(user), inbox, clock, groups=groups,
                channels=channels, ear=ear_from_env(), status_path=config.QQ_STATUS_PATH)


def pet_from_env(inbox: Inbox, signals: Signals, clock: Clock, host: str = config.PET_HOST):
    """桌宠通道（第 17 节）。她的正文只从客户端出，这条通道是她的嘴：.env 里没有令牌就不让起来。
    host：本机试跑时只听 127.0.0.1。"""
    from .pet import PetChannel

    load_dotenv(config.ROOT / ".env")
    token = os.environ.get(config.PET_TOKEN_ENV, "")
    if not token:
        raise SystemExit(f"没有 {config.PET_TOKEN_ENV}：她的话只从客户端出，不开桌宠通道她就说不出话"
                         "（ASCII，比如 openssl rand -hex 32）")
    if not token.isascii() or not token.isprintable():
        raise SystemExit(f"{config.PET_TOKEN_ENV} 要是 ASCII（比如 openssl rand -hex 32）")
    return PetChannel(token, inbox, signals, clock, host=host, frames_dir=config.IMAGES_DIR / config.PEEK_IMAGES,
                      relay=relay_from_env(clock))


def relay_from_env(clock: Clock) -> Relay:
    """替客户端问判断、写字（dfy/relay.py）：单独一套模型客户端，调一次不写档案（Calls 收着，交给主线程记）。
    哪把 key 没有，那一样就是没接：判画面、写声音要 DFY_GEMINI_KEY（麦克风和电脑声音都先请 OpenRouter），
    只看字的题要 JEV 或 DeepSeek，写画面先 ANTHROPIC_API_KEY（Claude Haiku，DFY_ASSIST 是 Claude 时）、再 DEEPSEEK_API_KEY（flash）。"""
    calls = Calls()
    openrouter, deepseek = os.environ.get("OPENROUTER_API_KEY", ""), os.environ.get("DEEPSEEK_API_KEY", "")
    gemini, anthropic = os.environ.get(config.GEMINI_KEY_ENV, ""), os.environ.get("ANTHROPIC_API_KEY", "")
    # 写画面先请 Claude Haiku：和看图同一个开关（DFY_ASSIST 不填有 key 就是 Claude），额度由身体答（Core 接 claude_allowed）
    assist = _assist_from_env()["assist"] or (config.ASSIST_CLAUDE if anthropic else config.ASSIST_OFF)
    return Relay(clock, calls,
                 jev=JevPerceiver(Jev(openrouter, calls)) if openrouter else None,
                 backup=DeepSeekPerceiver(DeepSeek(deepseek, clock, calls)) if deepseek else None,
                 seer=GeminiPerceiver(GeminiDecision(gemini, calls)) if gemini else None,
                 ear=Ear(gemini, deadline=config.EAR_RELAY_DEADLINE_SECONDS, on_call=calls) if gemini else None,
                 cheap_ear=CheapEar(openrouter, calls) if openrouter else None,
                 vad=has_speech if config.VAD_ROOM else None,
                 writer=Claude(anthropic, calls) if assist == config.ASSIST_CLAUDE and anthropic else None,
                 flash=DeepSeek(deepseek, clock, calls) if deepseek else None)


def his_facts_from_env() -> str:
    """他的硬信息（判泄露时带给判断模型，dfy/senses.py）。没有这份文件、读不了就是空的，照样跑。"""
    path = Path(os.environ.get(config.HIS_FACTS_ENV) or config.HIS_FACTS_FILE)
    try:
        return path.read_text(encoding="utf-8").strip()[:config.HIS_FACTS_CHARS]
    except OSError:
        return ""


def build_from_env(clock: Clock, db_path: Path | str = config.DB_PATH, inbox: Inbox | None = None,
                   plugins: Plugins | None = None, sender: Sender | None = None,
                   typing: Typing | None = None, reactor: Reactor | None = None, hearer: Hearer | None = None,
                   avatar: AvatarFetcher | None = None,
                   unsender: Unsender | None = None, poker: Poker | None = None, show_status: ShowStatus | None = None,
                   signals: Signals | None = None, pet: Pet | None = None, groups: GroupBox | None = None,
                   chat_apps: tuple[str, ...] = tuple(config.CHAT_APP_NAMES)) -> Core:
    """真模型。密钥从 .env 读。"""
    load_dotenv(config.ROOT / ".env")
    keys = {name: os.environ.get(name, "") for name in ("DEEPSEEK_API_KEY", "OPENROUTER_API_KEY")}
    missing = [k for k, v in keys.items() if not v]
    if missing:
        raise SystemExit(f".env 里缺少：{', '.join(missing)}（参考 .env.example）")
    log = EventLog(db_path)
    return build_awake(log, clock, rec=Recorder(log, clock, checkpoints=True), deepseek_key=keys["DEEPSEEK_API_KEY"],
                       openrouter_key=keys["OPENROUTER_API_KEY"], inbox=inbox, chat_apps=chat_apps,
                       plugins=plugins or McpPlugins(config.PLUGIN_SERVERS), sender=sender, typing=typing,
                       reactor=reactor, unsender=unsender, poker=poker, show_status=show_status, hearer=hearer, avatar=avatar,
                       signals=signals, pet=pet, groups=groups,
                       his_facts=his_facts_from_env(),
                       anthropic_key=os.environ.get(config.ANTHROPIC_KEY_ENV, ""), **_assist_from_env(),
                       openai_key=os.environ.get(config.OPENAI_KEY_ENV, ""),
                       codex_helper=os.environ.get("DFY_CODEX_HELPER") == "1",
                       codex_sound=os.environ.get("DFY_CODEX_SOUND") == "1",
                       codex_image=os.environ.get("DFY_CODEX_IMAGE") == "1",
                       gemini_key=os.environ.get(config.GEMINI_KEY_ENV, ""),
                       xai_key=os.environ.get(config.XAI_KEY_ENV, ""),
                       voice=Voice(os.environ.get(config.VOICE_URL_ENV), clock)
                       if os.environ.get(config.VOICE_URL_ENV) else None)


def _assist_from_env() -> dict:
    """.env 的 DFY_ASSIST。写错了启动时就说，不悄悄换成别的。"""
    name = os.environ.get(config.ASSIST_ENV, "").strip()
    if not name or name in (config.ASSIST_CLAUDE, config.ASSIST_OFF):
        return {"assist": name}
    entry = config.ASSIST_PROVIDERS.get(name)
    if entry is None:
        known = [config.ASSIST_CLAUDE, *config.ASSIST_PROVIDERS, config.ASSIST_OFF]
        raise SystemExit(f"{config.ASSIST_ENV} 只能是 {' / '.join(known)}，现在是 {name}")
    key = os.environ.get(entry["key_env"], "")
    if not key:
        raise SystemExit(f"{config.ASSIST_ENV}={name} 要有 {entry['key_env']}")
    return {"assist": name, "assist_key": key}


@cache
def code_version() -> str | None:
    """当前代码版本：服务器上由构建时传入的 DFY_VERSION 给出；本机从 git 读，有未提交的改动就加 -dirty。"""
    if os.environ.get("DFY_VERSION"):
        return os.environ["DFY_VERSION"]
    try:
        head = subprocess.run(["git", "-C", str(config.ROOT), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, check=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(config.ROOT), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, check=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        logging.getLogger(__name__).warning("读不到代码版本：%s", e)
        return None
    return head + ("-dirty" if dirty else "")
