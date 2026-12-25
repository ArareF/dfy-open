"""Discord 接入（第 2、14 节）：官方 Bot，只和他私信。

收：他发来的私信进收件箱（Inbox.deliver），之后由身体收进未读、它自己看手机（dfy/core/life.py）。别人发的不进事件表。
   按 gateway 送来的顺序一条一条进（_lock）：先发的大图下载慢，也不会排到后发的文字后面。
   连上（含断线重连）时先翻一遍私信记录，把没连着的那段时间他发的补进来，带上原本的发送时间。起点是事件表里
   最后一条 message_in 的 Discord 编号（start 的 after_id）：停机时还在收件箱里、没来得及记下的也能补回来；
   旧档案没有编号时才按时间（missed_since）。他改了、删了消息照实递一条（kind edit / delete），原来的样子
   discord.py 缓存里有就带上，没有（重启前发的）由身体按编号在档案里找（dfy/organs/phone.py 的 _resolve）。
   没连着时他改的、删的补不回来。
   他发的图到的时候就下载存好（Discord 的图片链接过一阵会失效），格式按字节认，读消息时它才看（dfy/look.py）。
   他发的语音（音频附件）到的时候下载存好、听写成字写进正文（dfy/hear.py）；原文件它想看再递进工作室。
   他转发的消息自己没有正文：写"（转发了一条消息）"，原话进上下文（forward_context，同引用），原消息里的图、语音照收。
群（第 6 节"群聊"）：只听 .env 白名单里的频道，进群信箱（dfy/groups.py），不进收件箱、不叫醒身体。
   名字、@ 换成能读的样子（clean_content）；群里的图到的时候存好（同私信），语音只记在哪、想听才「群·听」（hear_group）。
   它自己说的不收。
   改了、删了照实递一条（kind edit / delete）。连上时每个群从记下的最后一条往后补，最多 GROUP_CATCHUP_MAX 条，
   再多就先递一条"中间漏了"（kind gap）。
发：待发队列（dfy/outbox.py）到点调 send，同步等发完；发不出去（什么原因都算）抛 SendError，由它照实记下。
   收藏的图当附件发，不发说明文字。收到的 <:名字:编号> 读成 [名字]（readable），发出时方括号照字保留。
   还有话没发完时 typing(True)，他那边一直显示"正在输入"；
   发完或被插话停住时 typing(False)。

discord.py 跑在自己的线程和事件循环里；send 从身体的线程把协程交过去等结果。线程里的连接整个断了
（比如刚开机网络还没好，登录就失败），退避一阵、换一个新的 Client 重连，不会就此再也起不来。
"""

import asyncio
import io
import logging
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
import discord
from discord.http import handle_message_parameters

from . import config, hear, his_files, images, voicemsg
from .cache import remember
from .clock import Clock
from .ear import EarError
from .groups import NO_WORDS, VOICE_NOTE, GroupArrival, GroupBox, at_pattern
from .groups import aliases as group_aliases
from .im import chunks, heard_entry, incoming_text, run_sync, unheard, voice_text
from .inbox import Inbox
from .outbox import SendError

log = logging.getLogger(__name__)


_CUSTOM = re.compile(r"<a?:(\w+):\d+>")


def readable(text: str) -> str:
    """收到的自定义表情 <:名字:编号> 读成 [名字]。"""
    return _CUSTOM.sub(lambda m: f"[{m.group(1)}]", text or "")


FORWARDED = "（转发了一条消息）"  # 转发的消息自己没有正文：写这一句，原话进上下文


def forwarded(message) -> list:
    """转发的那几条原消息（快照）；不是转发为空。转发的 reference 不是引用。"""
    reference = getattr(message, "reference", None)
    if getattr(reference, "type", None) != discord.MessageReferenceType.forward:
        return []
    return list(getattr(message, "message_snapshots", None) or ())


def forward_context(message, who: str = "") -> str:
    """转发的原话作上下文：同引用，不当新话。who 是谁转发的（私信里是"他"）；不是转发为空。"""
    return "\n".join(f"{who}转发的消息：「{readable(s.content) or '（没有文字）'}」" for s in forwarded(message))


def reply_to(message) -> str:
    """引用的那条的编号（身体在档案里找出是哪条）；没引用、是转发的为空。"""
    reference = getattr(message, "reference", None)
    if reference is None or forwarded(message) or getattr(reference, "message_id", None) is None:
        return ""
    return str(reference.message_id)


def attachments(message) -> list:
    """这条消息带的附件：转发的连原消息的一起算（原消息里的图照存、语音照听）。"""
    return list(message.attachments) + [a for s in forwarded(message) for a in s.attachments]


def reply_context(message, user_id: int, bot_id: int | None) -> str:
    """引用是上下文，不混进新消息正文。转发的不是引用（forward_context）。"""
    reference = getattr(message, "reference", None)
    if reference is None or forwarded(message):
        return ""
    target = getattr(reference, "resolved", None)
    if not isinstance(target, discord.Message):
        return "他引用了一条消息，但引用内容不可用。"
    author_id = target.author.id
    author = "他" if author_id == user_id else "我" if author_id == bot_id else "别人"
    quoted = readable(target.content)[:config.DISCORD_REFERENCE_CHARS] or "（没有文字）"
    extras = []
    if getattr(target, "attachments", ()):
        extras.append("有附件")
    if getattr(target, "stickers", ()):
        extras.append("有贴纸")
    if getattr(target, "embeds", ()):
        extras.append("有链接预览")
    suffix = f"（{'、'.join(extras)}）" if extras else ""
    return f"他引用了{author}的消息：「{quoted}」{suffix}"


def embed_signature(embeds) -> tuple:
    """记录预览的资源地址；Discord 后补代理地址时应再次处理。"""
    return tuple((getattr(e, "type", ""), getattr(getattr(e, "image", None), "proxy_url", None),
                  getattr(getattr(e, "image", None), "url", None),
                  getattr(getattr(e, "thumbnail", None), "proxy_url", None),
                  getattr(getattr(e, "video", None), "proxy_url", None),
                  getattr(getattr(e, "video", None), "url", None)) for e in embeds)


def pictures(message) -> list:
    """附件里要看的：图和视频（动图常是 mp4）。Discord 说的类型只用来分拣，存成什么按字节认（images.receive）。"""
    return [a for a in attachments(message) if (a.content_type or "").startswith(("image/", "video/"))]


def sounds(message) -> list:
    """附件里的语音（音频文件）。"""
    return [a for a in attachments(message) if (a.content_type or "").startswith("audio/")]


def others(message) -> list:
    """附件里别的（不是图、视频、语音）：他私信的原样存下（his_files），群里的只说文件名。"""
    pics, voices = pictures(message), sounds(message)
    return [a for a in attachments(message) if a not in pics and a not in voices]


def group_text(message, images: int | None = None, unseen: tuple[str, ...] = ()) -> str | None:
    """一条群消息的正文：@ 和频道名换成能读的样子；图说几张（images 是存好的张数，没给就按附件数），
    看不了的照实说；语音只说发了一条、想听再「群·听」，别的附件只说文件名；转发的只说转发了。"""
    return incoming_text(FORWARDED if forwarded(message) else readable(message.clean_content),
                         len(pictures(message)) if images is None else images,
                         tuple((a.filename, "打不开") for a in others(message)),
                         tuple(s.name for s in message.stickers), unseen, (VOICE_NOTE,) * len(sounds(message)))


def _file(image: dict) -> discord.File:
    """发出去的图（收藏的、工作室的）、文件、语音做成附件。"""
    ext = "mp4" if image["type"] == "video/mp4" else config.IMAGE_TYPES.get(image["type"], "png")
    # 文件、语音（send_studio_file）用原文件名；语音先试语音消息（_post），不成才走到这里当音频附件
    return discord.File(io.BytesIO(image["data"]), filename=image.get("name") or f"picture.{ext}")


class _VoiceFile(discord.File):
    """语音消息的附件：discord.py 2.7 的 File 不带时长和波形，这里补上。"""

    def __init__(self, ogg: bytes, seconds: float, waveform: str):
        super().__init__(io.BytesIO(ogg), filename=config.VOICE_MESSAGE_NAME)
        self._voice = {"duration_secs": round(seconds, 2), "waveform": waveform}

    def to_dict(self, index: int) -> dict:
        return super().to_dict(index) | self._voice


async def _post(channel, image: dict) -> list[str]:
    """发一个附件，交回那条的编号。语音（send_as == "voice"）发成 Discord 的语音消息；太长、转不了、Discord 不收，就照旧当音频附件发。"""
    if image.get("send_as") == "voice":
        try:
            packed = await asyncio.to_thread(voicemsg.pack, image["data"])
            if packed is not None:
                # channel.send 不让带语音标记，直接走它底下那一层
                with handle_message_parameters(file=_VoiceFile(*packed),
                                               flags=discord.MessageFlags(voice=True)) as params:
                    sent = await channel._state.http.send_message(channel.id, params=params)
                return [str(sent["id"])]
        except (EarError, discord.HTTPException) as e:  # 边界：ffmpeg、Discord 的接口
            log.warning("没发成语音消息，当音频附件发：%s", e)
    return [str((await channel.send(file=_file(image))).id)]


def _quoting(message_id: str, channel_id: int) -> discord.MessageReference:
    """回某一条：引用那条；那条已经没了也照发（fail_if_not_exists=False），不因为这个发不出去。"""
    return discord.MessageReference(message_id=int(message_id), channel_id=channel_id, fail_if_not_exists=False)


def group_reply(message, user_id: int, bot_id: int | None) -> tuple[str, bool]:
    """群里引用的旧消息：（上下文，是不是在回它说的话）。"""
    reference = getattr(message, "reference", None)
    if reference is None:
        return "", False
    if forwarded(message):
        return forward_context(message), False
    target = getattr(reference, "resolved", None)
    if not isinstance(target, discord.Message):
        return "引用了一条消息，但引用内容不可用。", False
    who = "他" if target.author.id == user_id else "我" if target.author.id == bot_id else target.author.display_name
    quoted = readable(target.clean_content)[:config.DISCORD_REFERENCE_CHARS] or NO_WORDS
    return f"引用了{who}的消息：「{quoted}」", target.author.id == bot_id


class DiscordIM:
    def __init__(self, token: str, user_id: int, inbox: Inbox, clock: Clock, images_dir: Path = config.IMAGES_DIR,
                 groups: GroupBox | None = None, channels: frozenset[int] = frozenset(), ear=None):
        self._token = token
        self._ear = ear  # 耳朵（dfy/ear.py）：.env 有 DFY_GEMINI_KEY 才有；没有就本地听写
        self._user_id = user_id
        self._inbox = inbox
        self._clock = clock
        self._images_dir = images_dir
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._missed_since: datetime | None = None  # 第一次连上时从这个时间往后补
        self._got: OrderedDict[int, None] = OrderedDict()  # 进过收件箱的消息 id：补的和实时收到的不重复
        self._embedded: OrderedDict[int, tuple] = OrderedDict()  # 消息最近一次处理的预览，代理地址补齐时可再读
        self._last_id: int | None = None  # 进过收件箱的最后一条，重连时从它往后补
        self._typing: asyncio.Task | None = None  # 一直点亮"正在输入"的任务；只在 discord 线程里碰
        self._asleep: bool | None = None  # 该挂闲置还是在线（身体说了才有）；连上时照它挂一次
        self._lock = asyncio.Lock()  # 收消息一条一条来：进收件箱的顺序就是他发的顺序
        self._groups = groups if channels else None  # 群信箱；白名单是空的就不收群
        self._channels = channels
        self._group_after: dict[int, int] = {}  # 每个群记下的最后一条：重连时从它往后补
        self._dm_pending: discord.Object | datetime | None = None
        self._group_pending: dict[int, int] = {}
        self._client = self._new_client()

    def _new_client(self) -> discord.Client:
        intents = discord.Intents.none()
        intents.dm_messages = True  # 只收私信；私信的内容不需要特权 intent
        intents.dm_reactions = True
        intents.guilds = True  # 频道的缓存（取频道名、补收）
        if self._groups is not None:
            intents.guild_messages = True
            intents.message_content = True  # 群消息的内容是特权 intent：开发者后台要打开
        client = discord.Client(intents=intents)
        client.event(self.on_connect)
        client.event(self.on_ready)
        client.event(self.on_resumed)
        client.event(self.on_message)
        client.event(self.on_raw_message_edit)
        client.event(self.on_raw_message_delete)
        client.event(self.on_raw_reaction_add)
        return client

    # ---- 生命周期 ----

    def start(self, missed_since: datetime | None = None, after_id: str | int | None = None,
              group_after: dict[str, str] | None = None) -> None:
        """在后台线程连上 Discord。连不上不拦着身体活下去：发消息时会照实失败，线程自己接着重连。
        after_id：事件表里最后一条 message_in 的 platform_id，他在那之后发的私信连上后补进来（按编号，不怕时钟差）。
        missed_since：没有编号时（旧档案）退而按时间补：上次停机前最后一条事件的时间。
        group_after：每个群（频道编号）记下的最后一条消息编号；没记过的群不往回补，从连上起收。"""
        self._missed_since = missed_since
        self._group_after = {int(c): int(m) for c, m in (group_after or {}).items() if int(c) in self._channels}
        if after_id:
            self._last_id = int(after_id)
        threading.Thread(target=self._run, name="discord", daemon=True).start()

    def wait_ready(self, timeout: float) -> bool:
        return self._ready.wait(timeout)

    @property
    def connected(self) -> bool:
        """现在连着没有（给存活信号、监视器看）。"""
        return self._ready.is_set()

    def _run(self) -> None:
        """一直连着：整个连接退出了（登录失败、网络没好、discord.py 不再自己重连的关闭码），
        退避后换新的 Client 再连。"""
        delay = config.DISCORD_RETRY_MIN_SECONDS
        while True:
            try:
                asyncio.run(self._main())
                log.warning("Discord 连接结束了")
            except Exception:
                log.exception("Discord 连接断了")
            finally:
                self._loop = None
                self._typing = None  # asyncio.run 已收掉旧循环的任务
                if self._ready.is_set():
                    delay = config.DISCORD_RETRY_MIN_SECONDS  # 这一回连上过：从头退避
                self._ready.clear()
            log.info("%s 秒后重连 Discord", delay)
            time.sleep(delay)
            delay = min(delay * 2, config.DISCORD_RETRY_MAX_SECONDS)
            self._client = self._new_client()  # 关掉的 Client 不能再 start

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._lock = asyncio.Lock()  # 锁属于事件循环：每次重连是新的循环
        async with self._client:
            await self._client.start(self._token)  # 断线由 discord.py 自己重连；整个退出了由 _run 重连

    # ---- 收 ----

    def _dm_anchor(self) -> discord.Object | datetime | None:
        if self._dm_pending is None:
            self._dm_pending = discord.Object(id=self._last_id) if self._last_id else self._missed_since
        return self._dm_pending

    async def on_connect(self) -> None:
        """连上至 ready 之间也可能收到实时消息。先记住补收起点，上次没补完的仍从原处补。"""
        self._dm_anchor()
        for channel, after in self._group_after.items():
            self._group_pending.setdefault(channel, after)

    async def on_resumed(self) -> None:
        """恢复旧连接不再触发 ready；上次历史没补完就接着补。"""
        if self._dm_pending is not None or self._group_pending:
            await self.on_ready()

    async def on_ready(self) -> None:
        log.info("Discord 已连上：%s", self._client.user)
        # 补收出什么错都算连上了：以前只接三类异常，别的一抛，这次连接就一直算没连上，它什么都发不出去（复盘第 43 条）
        try:
            async with self._lock:
                await self._catch_up()
        except Exception:
            log.exception("补没连着时的私信失败了，这段时间他发的可能收不到")
        if self._groups is not None:
            for channel in sorted(self._group_after):
                try:
                    async with self._lock:
                        await self._catch_up_group(channel)
                except Exception:
                    log.exception("补群 %s 没连着时的消息失败了", channel)
        await self._apply_status()
        self._ready.set()

    def _outgoing(self, text: str, at: dict | None = None) -> str:
        """at（名字 → 号）里的 @名字 换成 <@号>（认法同认人，dfy/groups.py 的 at_pattern：整段对上才算）；别的照字发。"""
        if at:
            text = re.sub(at_pattern(at), lambda m: f"<@{at[m.group('at')]}>", text)
        return text

    async def _catch_up(self) -> None:
        after = self._dm_anchor()
        if after is None:
            return
        channel = await self._dm()
        n = 0
        async for message in channel.history(after=after, oldest_first=True, limit=None):
            if message.author.id == self._user_id:
                n += await self._accept(message, sent_at=message.created_at)
                # 只随有序历史推进，实时先到的较新编号不能越过还没补的消息。
                self._dm_pending = discord.Object(id=message.id)
        self._dm_pending = None
        if n:
            log.info("补上了没连着时他发的 %s 条私信", n)

    async def _catch_up_group(self, channel_id: int) -> None:
        """一个群从记下的最后一条往后补：从新往旧翻，翻到记过的那条为止，最多 GROUP_CATCHUP_MAX 条；
        翻满了还没到，先递一条中间漏了，再按先后递补上的。"""
        after = self._group_pending.setdefault(channel_id, self._group_after[channel_id])
        channel = self._client.get_channel(channel_id) or await self._client.fetch_channel(channel_id)
        missed, reached = [], False
        async for message in channel.history(limit=config.GROUP_CATCHUP_MAX + 1):
            if message.id <= after:
                reached = True
                break
            missed.append(message)
        if not reached and len(missed) > config.GROUP_CATCHUP_MAX:
            missed = missed[:config.GROUP_CATCHUP_MAX]
            self._groups.deliver(GroupArrival(
                self._clock.now(), str(channel_id), getattr(channel, "name", ""), kind="gap",
                text=f"（没连着的时候群里说了很多，只补上了最近 {config.GROUP_CATCHUP_MAX} 条，更早的没收到）"))
        n = 0
        for i, message in enumerate(reversed(missed)):  # 只有最近几条的图会看，更早的不下载
            n += await self._accept_group(message, sent_at=message.created_at,
                                          save=i >= len(missed) - config.GROUP_LOOK_RECENT)
            self._group_pending[channel_id] = message.id
        del self._group_pending[channel_id]
        if n:
            log.info("补上了群 %s 没连着时的 %s 条", channel_id, n)

    async def _accept_group(self, message: discord.Message, sent_at: datetime | None = None, save: bool = True) -> bool:
        """一条群消息进群信箱；它自己说的、进过的、没有内容的不进。调用方拿着 _lock。
        图同私信下载存好（它看群时看最近 GROUP_LOOK_RECENT 条里的），save 为假（补收里早的）只说几张。"""
        bot_id = getattr(self._client.user, "id", None)
        if message.author.id == bot_id or message.id in self._got:
            return False
        channel = message.channel.id
        saved = []
        if save:
            saved, unseen, notices = await self._media(message, pictures(message), config.SEEN_IMAGES)
            text = group_text(message, len(saved), unseen)
            if notices:
                text = (text + "\n" if text else "") + "\n".join(notices)
        else:
            text = group_text(message)
        if text is None:
            return False
        context, to_me = group_reply(message, self._user_id, bot_id)
        at_me = any(u.id == bot_id for u in message.mentions)
        names = self._my_names(message.guild)
        called = not at_me and any(n in message.clean_content for n in group_aliases(names))
        self._groups.deliver(GroupArrival(
            self._clock.now(), str(channel), getattr(message.channel, "name", ""), str(message.id),
            str(message.author.id), message.author.display_name, message.author.id == self._user_id, text,
            sent_at=sent_at, context=context, at_me=at_me, reply_to_me=to_me, bot=message.author.bot,
            called=called, me=names[0] if names else "", images=tuple(saved),
            voices=tuple({"name": a.filename, "type": (a.content_type or "").split(";")[0].strip()}
                         for a in sounds(message)), reply_to=reply_to(message)))
        remember(self._got, message.id, None, config.DISCORD_RECENT_MAX)
        self._group_after[channel] = max(self._group_after.get(channel, 0), message.id)
        return True

    def _my_names(self, guild) -> list[str]:
        """它在这个群里叫什么：群昵称、显示名、用户名（先列群里看得到的那个）。"""
        me = getattr(guild, "me", None) if guild is not None else None
        user = self._client.user
        names = [getattr(me, "display_name", None), getattr(user, "global_name", None), getattr(user, "name", None)]
        return list(dict.fromkeys(n for n in names if n))

    def _in_group(self, payload) -> bool:
        """raw 事件（改、删）是不是白名单里的群的。"""
        return self._groups is not None and payload.guild_id is not None and payload.channel_id in self._channels

    async def on_message(self, message: discord.Message) -> None:
        if message.guild is not None:
            if self._groups is not None and message.channel.id in self._channels:
                async with self._lock:
                    await self._accept_group(message)
            return
        if message.author.id != self._user_id:
            if message.author != self._client.user:
                log.info("忽略不是他发的私信：%s", message.author.id)
            return
        async with self._lock:
            await self._accept(message)

    async def on_raw_message_edit(self, payload) -> None:
        """他改了消息，或者 Discord 在消息发出后才补上链接预览。用 raw 事件：不在 discord.py 缓存里的
        （身体重启前发的）改了也收得到，这时 cached_message 是 None。"""
        after = payload.message
        if self._in_group(payload):
            before = payload.cached_message
            changed = after.edited_at is not None if before is None else before.content != after.content
            if after.author.id == getattr(self._client.user, "id", None):
                return
            embeds = getattr(after, "embeds", ())
            if not changed and embeds and self._embedded.get(after.id) != embed_signature(embeds):
                # 只是后补上了链接预览（GIF 收藏栏发的链接就是）：有图才递，同私信的预览
                async with self._lock:
                    saved, notices = await self._save_embeds(embeds, 0, config.SEEN_IMAGES)
                    remember(self._embedded, after.id, embed_signature(embeds), config.DISCORD_RECENT_MAX)
                    if saved or notices:
                        self._groups.deliver(GroupArrival(
                            self._clock.now(), str(payload.channel_id), getattr(after.channel, "name", ""),
                            str(after.id), str(after.author.id), after.author.display_name,
                            after.author.id == self._user_id, "\n".join(["（刚才那条消息的链接预览加载好了）", *notices]),
                            kind="media", bot=after.author.bot, images=tuple(saved)))
            if changed:
                old = "" if before is None else readable(before.clean_content)[:config.DISCORD_REFERENCE_CHARS] or "（没有文字）"
                async with self._lock:
                    self._groups.deliver(GroupArrival(
                        self._clock.now(), str(payload.channel_id), getattr(after.channel, "name", ""), str(after.id),
                        str(after.author.id), after.author.display_name, after.author.id == self._user_id,
                        group_text(after) or "（文字删光了）", kind="edit", context=old, bot=after.author.bot))
            return
        if after.author.id != self._user_id or payload.guild_id is not None:
            return
        async with self._lock:
            await self._edited(payload.cached_message, after)

    async def on_raw_message_delete(self, payload) -> None:
        """他删了私信（私信里删得了的只有自己发的）。缓存里有就先认是不是他的；不在缓存里的交给身体
        按编号在档案里找，找不到（不是他发给它的）就不提。"""
        cached = payload.cached_message
        if self._in_group(payload):
            if cached is not None and cached.author.id == getattr(self._client.user, "id", None):
                return
            async with self._lock:
                self._groups.deliver(GroupArrival(
                    self._clock.now(), str(payload.channel_id), platform_id=str(payload.message_id), kind="delete",
                    author_id=str(cached.author.id) if cached else "", author=cached.author.display_name if cached else "",
                    him=cached is not None and cached.author.id == self._user_id,
                    context=readable(cached.clean_content)[:config.DISCORD_REFERENCE_CHARS] if cached else ""))
            return
        if payload.guild_id is not None or (cached is not None and cached.author.id != self._user_id):
            return
        async with self._lock:
            self._inbox.deliver(self._clock.now(), "", platform_id=str(payload.message_id), kind="delete")

    async def _edited(self, before, after) -> None:
        """文字变了：照实递一条改过的（kind edit，context 是原来的文字，身体再写成一句），不冒充预览；
        只是预览补齐了：递一条预览。before 是 None（不在缓存里）：Discord 记着改过（edited_at）就算改了文字，
        原来的样子由身体在档案里找。"""
        changed = after.edited_at is not None if before is None else before.content != after.content
        embeds = getattr(after, "embeds", ())
        signature = embed_signature(embeds)
        fresh = bool(embeds) and self._embedded.get(after.id) != signature
        if not changed and not fresh:
            return
        saved, notices = await self._save_embeds(embeds, 0, None) if fresh else ([], ())
        if embeds:
            remember(self._embedded, after.id, signature, config.DISCORD_RECENT_MAX)
        if changed:
            text = incoming_text(readable(after.content), len(saved)) or "（文字删光了）"
            if notices:
                text += "\n" + "\n".join(notices)
            old = "" if before is None else readable(before.content)[:config.DISCORD_REFERENCE_CHARS] or "（没有文字）"
            self._inbox.deliver(self._clock.now(), text, images=tuple(saved), context=old,
                                platform_id=str(after.id), kind="edit")
            return
        text = "（刚才那条消息的链接预览加载好了）"
        if saved:
            text += f"\n（发了{len(saved)}张图片）"
        if notices:
            text += "\n" + "\n".join(notices)
        self._inbox.deliver(self._clock.now(), text, images=tuple(saved), platform_id=str(after.id), kind="media")

    async def on_raw_reaction_add(self, payload) -> None:
        """只接收他在双方私信中的回应；断线期间没有事件补发。"""
        if payload.user_id != self._user_id or payload.guild_id is not None:
            return
        try:
            channel = await self._dm()
            if payload.channel_id != channel.id:
                return
            try:
                target = await channel.fetch_message(payload.message_id)
            except (discord.DiscordException, aiohttp.ClientError, OSError) as e:
                log.warning("收到他的回应，但没能读取对应的私信：%s", e)
                self._inbox.deliver(self._clock.now(), f"他给一条消息加了 {payload.emoji} 回应，但对应内容没读到。",
                                    kind="reaction")
                return
            bot_id = getattr(self._client.user, "id", None)
            if target.author.id not in (self._user_id, bot_id):
                return
            who = "他自己" if target.author.id == self._user_id else "我"
            text = readable(target.content)[:config.DISCORD_REFERENCE_CHARS] or "（没有文字）"
            self._inbox.deliver(self._clock.now(), f"他给{who}的消息「{text}」加了 {payload.emoji} 回应。",
                                kind="reaction")
        except (discord.DiscordException, aiohttp.ClientError, OSError) as e:
            log.warning("收到他的回应，但没能读取对应的私信：%s", e)

    async def _accept(self, message: discord.Message, sent_at: datetime | None = None) -> bool:
        """一条他的私信进收件箱；进过的不再进。调用方拿着 _lock。"""
        if message.id in self._got:
            return False
        pics, audio, rest = pictures(message), sounds(message), others(message)
        try:
            voices, heard = await self._hear(audio)
            saved, unseen, embed_notices = await self._media(message, pics, None)
            kept, files = await self._keep_files(rest)
        except Exception:
            # 附件没收成，文字照样递进去（复盘第 44 条）。
            log.exception("他这条私信里带的东西没收成，文字照样递进去")
            voices, heard, saved, unseen, kept, files = [], (), [], (), [], ()
            embed_notices = ["（这条里带的图、语音或文件没收成）"]
        text = incoming_text(FORWARDED if forwarded(message) else readable(message.content), len(saved), files,
                             tuple(s.name for s in message.stickers), unseen, heard)
        if embed_notices:
            text = (text + "\n" if text else "") + "\n".join(embed_notices)
        if text is None:
            return False
        bot_id = getattr(self._client.user, "id", None)
        context = forward_context(message, "他") or reply_context(message, self._user_id, bot_id)
        self._inbox.deliver(self._clock.now(), text, sent_at, images=tuple(saved), context=context,
                            platform_id=str(message.id), voices=tuple(voices), reply_to=reply_to(message),
                            files=tuple(kept))
        # 下载中途断线会取消协程。确认进了收件箱，才算收过、才推进下次重连的起点。
        remember(self._got, message.id, None, config.DISCORD_RECENT_MAX)
        self._last_id = max(self._last_id or 0, message.id)
        return True

    async def _keep_files(self, found: list) -> tuple[list[dict], tuple[tuple[str, str], ...]]:
        """他私信里别的附件原样存下（his_files）。返回（存好的，正文里每个怎么说：（文件名，没收下的原因））。"""
        kept, said = [], []
        for a in found:
            if a.size > config.RECEIVED_FILE_MAX_BYTES:
                said.append((a.filename, "太大了没收下"))
                continue
            try:
                data = await a.read()
                if len(data) > config.RECEIVED_FILE_MAX_BYTES:
                    raise ValueError("下载后文件太大")
                kept.append(his_files.save(data, a.filename, self._images_dir))
                said.append((a.filename, ""))
            except (discord.DiscordException, aiohttp.ClientError, OSError, ValueError) as e:
                log.warning("他发的文件 %s 没下载下来：%s", a.filename, e)
                said.append((a.filename, "没下载下来"))
        return kept, tuple(said)

    async def _hear(self, sounds: list) -> tuple[list[dict], tuple[str, ...]]:
        """下载存好他发的语音，听写成字。返回（存好的，写进正文的几句）。没下载下来、没听成都照实说。
        听写在别的线程里等（单独的进程），拿着 _lock：后面的消息照样排在这条后面。"""
        saved, lines = [], []
        for a in sounds:
            voice, line, _ = await self._hear_one(a)
            if voice is not None:
                saved.append(voice)
            lines.append(line)
        return saved, tuple(lines)

    async def _hear_one(self, a) -> tuple[dict | None, str, str]:
        """一条语音：（存好的那一项，写进正文的那句，没听成的原因）。听成了原因是空的；没下载下来没有那一项；
        下载下来了却没听成的，那一项带着 error（和耳朵已经花了的钱）。"""
        mime = (a.content_type or "").split(";")[0].strip()
        if a.size > config.HEAR_MAX_BYTES:
            return None, unheard("太大了没听"), "太大了没听"
        try:
            data = await a.read()
            if len(data) > config.HEAR_MAX_BYTES:
                raise ValueError("下载后文件太大")
            voice = hear.save(data, a.filename, mime, self._images_dir)
        except (discord.DiscordException, aiohttp.ClientError, OSError, ValueError) as e:
            log.warning("他发的语音 %s 没下载下来：%s", a.filename, e)
            return None, unheard("没下载下来"), "没下载下来"
        try:
            got = await asyncio.to_thread(hear.hear, hear.path_of(voice, self._images_dir), self._ear)
        except hear.HearError as e:
            log.warning("他发的语音 %s 没听成：%s", a.filename, e)
            why = f"没听成：{e}"
            return voice | {"error": str(e)} | ({"cost": e.cost} if e.cost else {}), unheard(why), why
        return voice | heard_entry(got), voice_text(got), ""

    async def _save_images(self, pics: list, sub: str | None) -> tuple[list[dict], tuple[str, ...]]:
        """下载存好要看的图和视频；没下载下来、没转成的也算一张，读的时候照实说。返回（存好的，看不了的原因）。sub 同 _media。
        存成什么按字节认（images.receive，看图模型不收的图、不是 MP4 的视频先转），认不出就照实说格式看不了。"""
        saved, unseen = [], []
        for a in pics:
            mime = (a.content_type or "").split(";")[0].strip()
            if len(saved) >= config.IMAGES_PER_MESSAGE:
                unseen.append("，太多了没看")
            elif a.size > config.RECEIVED_IMAGE_MAX_BYTES:
                unseen.append("，太大了没看")
            else:
                try:
                    data = await a.read()
                    if len(data) > config.RECEIVED_IMAGE_MAX_BYTES:
                        raise ValueError("下载后文件太大")
                    got = await asyncio.to_thread(images.receive, data, self._images_dir, sub)
                except (discord.DiscordException, aiohttp.ClientError, OSError, ValueError) as e:
                    log.warning("他发的图 %s 没收成：%s", a.filename, e)
                    saved.append({"type": mime, "error": f"{type(e).__name__}: {e}"})
                    continue
                if got is None:
                    unseen.append("，格式看不了")
                else:
                    saved.append(got)
        return saved, tuple(unseen)

    async def _media(self, message, pics: list, sub: str | None) -> tuple[list[dict], tuple[str, ...], tuple[str, ...]]:
        """一条消息里要看的都存好：附件里的图、贴纸、链接预览。返回（存好的，看不了的原因，预览那边的说明）。
        sub：群里的存进过眼的子目录（config.SEEN_IMAGES，留一周），他私信的是 None、存在根下。"""
        saved, unseen = await self._save_images(pics, sub)
        sticker_pics, sticker_unseen = await self._save_stickers(message.stickers, len(saved), sub)
        saved.extend(sticker_pics)
        embeds = getattr(message, "embeds", ())
        embed_pics, notices = await self._save_embeds(embeds, len(saved), sub)
        saved.extend(embed_pics)
        if embeds:
            remember(self._embedded, message.id, embed_signature(embeds), config.DISCORD_RECENT_MAX)
        return saved, unseen + sticker_unseen, notices

    async def _save_stickers(self, stickers, already: int, sub: str | None) -> tuple[list[dict], tuple[str, ...]]:
        """从 Discord CDN 下载支持的贴纸，仍受单条图片数量和大小限制。"""
        saved, unseen = [], []
        for sticker in stickers:
            fmt = getattr(getattr(sticker, "format", None), "name", "")
            mime = {"png": "image/png", "apng": "image/png", "gif": "image/gif"}.get(fmt)
            if already + len(saved) >= config.IMAGES_PER_MESSAGE:
                unseen.append("，太多了没看")
            elif mime is None:
                unseen.append("，贴纸格式看不了")
            else:
                try:
                    data = await self._download_media(sticker.url)
                    if images.sniff(data) != mime:
                        raise ValueError("贴纸内容格式不对")
                    saved.append(images.save(data, mime, self._images_dir, sub))
                except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as e:
                    log.warning("贴纸 %s 没下载下来：%s", sticker.name, e)
                    unseen.append("，贴纸没下载下来")
        return saved, tuple(unseen)

    async def _save_embeds(self, embeds, already: int, sub: str | None) -> tuple[list[dict], tuple[str, ...]]:
        """只读 Discord 图片代理中的嵌入图；视频预览不能假装成动图。"""
        saved, notices = [], []
        for embed in embeds:
            if getattr(embed, "type", "") in ("gifv", "video"):
                video = getattr(embed, "video", None)
                video_url = (getattr(video, "proxy_url", None) or getattr(video, "url", None)) if video else None
                if already + len(saved) < config.IMAGES_PER_MESSAGE and video_url:
                    try:
                        data = await self._download_media(str(video_url))
                        saved.append(images.save_video(data, self._images_dir, sub))
                        continue
                    except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as e:
                        log.warning("链接里的动图视频没下载下来：%s", e)
                notices.append("（链接里的动态内容目前看不到）")
            image = getattr(embed, "image", None)
            url = (getattr(image, "proxy_url", None) or getattr(image, "url", None)) if image else None
            if not url and getattr(embed, "type", "") == "image":  # 直接贴的图、GIF 链接（GIF 收藏栏发的就是）：图在 thumbnail 里
                thumb = getattr(embed, "thumbnail", None)
                url = (getattr(thumb, "proxy_url", None) or getattr(thumb, "url", None)) if thumb else None
            if not url:
                continue
            if already + len(saved) >= config.IMAGES_PER_MESSAGE:
                notices.append("（链接预览图片太多，没全部看）")
                continue
            try:
                data = await self._download_media(str(url))
                mime = images.sniff(data)
                if mime not in config.IMAGE_TYPES:
                    raise ValueError("预览格式看不了")
                saved.append(images.save(data, mime, self._images_dir, sub))
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as e:
                log.warning("链接预览图片没下载下来：%s", e)
                notices.append("（链接预览图片没下载下来）")
        return saved, tuple(notices)

    async def _download_media(self, url: str) -> bytes:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443) or not (
                                            host in {"cdn.discordapp.com", "media.discordapp.net"}
                                            or re.fullmatch(r"images-ext-\d+\.discordapp\.net", host)):
            raise ValueError("媒体地址不是 Discord CDN")
        timeout = aiohttp.ClientTimeout(total=config.DISCORD_MEDIA_TIMEOUT_SECONDS)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, allow_redirects=False) as response:
                response.raise_for_status()
                if response.status != 200:
                    raise ValueError(f"媒体返回状态 {response.status}")
                data = bytearray()
                async for chunk in response.content.iter_chunked(config.DISCORD_MEDIA_CHUNK_BYTES):
                    data.extend(chunk)
                    if len(data) > config.RECEIVED_IMAGE_MAX_BYTES:
                        raise ValueError("媒体太大")
                return bytes(data)

    # ---- 发 ----

    def send(self, text: str, image: dict | None = None, to: str | None = None, reply: str = "",
             at: dict | None = None) -> list[str]:
        """发给他（私信）；to 是群的频道编号时发到那个群（say_in，第 6 节"群聊"），只认白名单里的群。
        reply：回的是哪一条，第一段带引用；at：群里要 @ 的人（名字 → 号）。
        交回发出去的那几条的编号（长的切成几条），撤回用。"""
        # 超时时请求可能已经送到了：照实说不确定，补不补由它自己定（第 13 节）
        if to is not None:
            if self._groups is None or int(to) not in self._channels:
                raise SendError("这个群不在它能说话的群里")
            return self._run_sync(self._send_group(int(to), text, image, reply, at), "发送",
                                  "Discord 发送超时，不确定发出去没有")
        return self._run_sync(self._send(text, image, reply), "发送", "Discord 发送超时，不确定发出去没有")

    def unsend(self, platform_ids: list[str], channel: str | None = None) -> None:
        """撤回它自己发的几条（私信里的，或 channel 那个群里的）；Discord 不让删就照实抛 SendError。"""
        if channel is not None and (self._groups is None or int(channel) not in self._channels):
            raise SendError("这个群不在它能说话的群里")
        self._run_sync(self._unsend(platform_ids, channel), "撤回", "Discord 撤回超时，不确定撤回了没有")

    async def _unsend(self, platform_ids: list[str], channel: str | None) -> None:
        target = (await self._dm() if channel is None
                  else self._client.get_channel(int(channel)) or await self._client.fetch_channel(int(channel)))
        for pid in platform_ids:
            await target.get_partial_message(int(pid)).delete()

    def react(self, message_id: str, emoji: str, channel: str | None = None) -> None:
        """给他的私信、或白名单里的群里的一条加回应；操作结果由调用方记录。"""
        if channel is not None and (self._groups is None or int(channel) not in self._channels):
            raise SendError("这个群不在它能说话的群里")
        self._run_sync(self._react(int(message_id), emoji, channel), "回应", "Discord 回应超时，实际结果未知")

    def poke(self, user_id: str | None = None, channel: str | None = None) -> None:
        raise SendError("Discord 没有戳一戳")

    def hear_group(self, channel: str, platform_id: str, voice: dict) -> dict:
        """「群·听」：按编号重新取那条群消息（附件地址过一阵会失效），照私信的听写（_hear_one）。
        听成了交回 {text 写给她的那句, voice 存好的那项}；没听成交回 {error 为什么}，下载下来了的另带 voice
        （带着 error 和耳朵已经花了的钱）。连不上、超时抛 SendError。"""
        if self._groups is None or int(channel) not in self._channels:
            raise SendError("这个群不在它能听的群里")
        return self._run_sync(self._hear_group(int(channel), int(platform_id), voice), "取语音",
                              "Discord 取语音、听写超时了", config.GROUP_HEAR_TIMEOUT_SECONDS)

    async def _hear_group(self, channel_id: int, message_id: int, voice: dict) -> dict:
        channel = self._client.get_channel(channel_id) or await self._client.fetch_channel(channel_id)
        message = await channel.fetch_message(message_id)
        found = [a for a in sounds(message) if a.filename == voice.get("name")]
        if not found:
            return {"error": "这条语音在 Discord 上已经找不到了"}
        saved, line, why = await self._hear_one(found[0])
        return ({"error": why} if why else {"text": line}) | ({"voice": saved} if saved else {})

    def avatar(self, user_id: str, channel: str) -> dict:
        """「群·看头像」：取这个人在这个群里显示的头像，存进过眼的那一处，交回存好的那一项。"""
        if self._groups is None or int(channel) not in self._channels:
            raise SendError("这个群不在它能看的群里")
        return self._run_sync(self._avatar(int(user_id), int(channel)), "取头像", "Discord 取头像超时了",
                              config.DISCORD_MEDIA_TIMEOUT_SECONDS)

    async def _avatar(self, user_id: int, channel_id: int) -> dict:
        channel = self._client.get_channel(channel_id) or await self._client.fetch_channel(channel_id)
        member = channel.guild.get_member(user_id) or await channel.guild.fetch_member(user_id)
        data = await member.display_avatar.replace(size=1024, static_format="png").read()
        got = await asyncio.to_thread(images.receive, data, self._images_dir, config.SEEN_IMAGES)
        if got is None:
            raise ValueError("头像的格式看不了")
        return got

    def _run_sync(self, coro, what: str, timed_out: str, timeout: float = config.DISCORD_SEND_TIMEOUT_SECONDS):
        return run_sync("Discord", self._loop, self._ready, coro, what, timed_out, timeout)

    async def _him(self):
        return self._client.get_user(self._user_id) or await self._client.fetch_user(self._user_id)

    async def _dm(self):
        user = await self._him()
        return user.dm_channel or await user.create_dm()

    async def _react(self, message_id: int, emoji: str, channel: str | None = None) -> None:
        """她写的表情（一个 Unicode 表情）照原样交给 Discord。"""
        what = emoji.strip()
        if channel is None:
            message = await (await self._dm()).fetch_message(message_id)
            if message.author.id != self._user_id:
                raise ValueError("只能回应他发来的私信")
            await message.add_reaction(what)
            return
        target = self._client.get_channel(int(channel)) or await self._client.fetch_channel(int(channel))
        await target.get_partial_message(message_id).add_reaction(what)

    def status(self, asleep: bool) -> None:
        """她睡着挂闲置（小月亮）、旁边写「睡觉中」，醒着挂在线。不等结果；没连上就等连上时挂。"""
        self._asleep = asleep
        loop = self._loop
        if loop is None or not self._ready.is_set():
            return
        change = self._apply_status()
        try:
            asyncio.run_coroutine_threadsafe(change, loop)
        except RuntimeError as e:
            change.close()  # 检查就绪后循环刚关掉，协程还没交出去
            log.warning("没换成 Discord 的状态：%s", e)

    async def _apply_status(self) -> None:
        if self._asleep is None:
            return
        try:
            if self._asleep:
                await self._client.change_presence(status=discord.Status.idle,
                                                   activity=discord.CustomActivity(name=config.DISCORD_ASLEEP_WORDS))
            else:
                await self._client.change_presence(status=discord.Status.online, activity=None)
        except Exception as e:  # 边界：只是显示，换不成不耽误别的
            log.warning("没换成 Discord 的状态：%s", e)

    def typing(self, on: bool) -> None:
        """他那边显示不显示"正在输入"。只是显示：不等结果，没连上就不显示。"""
        loop = self._loop
        if loop is None or not self._ready.is_set():
            return
        try:
            loop.call_soon_threadsafe(self._set_typing, on)
        except RuntimeError as e:  # 循环刚关掉
            log.warning("没点亮正在输入：%s", e)

    def _set_typing(self, on: bool) -> None:
        if self._typing is not None:
            self._typing.cancel()
            self._typing = None
        if on:
            # 每次都从头点亮：刚发出去的那条消息已经把它灭了
            self._typing = asyncio.get_running_loop().create_task(self._keep_typing())

    async def _keep_typing(self) -> None:
        while True:
            try:
                await (await self._him()).typing()
            except (discord.DiscordException, aiohttp.ClientError, OSError) as e:
                log.warning("没点亮正在输入：%s", e)
            await asyncio.sleep(config.DISCORD_TYPING_REFRESH_SECONDS)

    async def _send_group(self, channel_id: int, text: str, image: dict | None = None, reply: str = "",
                          at: dict | None = None) -> list[str]:
        """在群里说一条：只 @ 得到 at 里的人（身体认出来的），不 @ 所有人、身份组、别的人。
        带图就只发图（text 是记给自己的说明）。回某一条时第一段带引用，不顺带 @ 原作者。"""
        channel = self._client.get_channel(channel_id) or await self._client.fetch_channel(channel_id)
        if image:
            return await _post(channel, image)
        mentions = discord.AllowedMentions(everyone=False, roles=False,
                                           users=[discord.Object(id=int(i)) for i in dict.fromkeys((at or {}).values())])
        ids = []
        for k, part in enumerate(chunks(self._outgoing(text, at))):
            quoting = {"reference": _quoting(reply, channel.id), "mention_author": False} if reply and not k else {}
            ids.append(str((await channel.send(part, allowed_mentions=mentions, **quoting)).id))
        return ids

    async def _send(self, text: str, image: dict | None = None, reply: str = "") -> list[str]:
        user = await self._him()
        if image:
            return await _post(await self._dm() if image.get("send_as") == "voice" else user, image)
        quote = _quoting(reply, (await self._dm()).id) if reply else None
        ids = []
        for k, part in enumerate(chunks(self._outgoing(text))):
            ids.append(str((await user.send(part, **({"reference": quote} if quote is not None and not k else {}))).id))
        return ids
