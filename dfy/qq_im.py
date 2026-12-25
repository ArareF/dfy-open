"""QQ 接入：它自己的 QQ 号跑在 SnowLuma 里（compose 的 qq），身体经 qq_inner
连它的 OneBot 11 正向 WebSocket：他的私信，和白名单里的群（.env 的 QQ_GROUPS）。同一条连接既收事件、也调接口
（按 echo 对上回话）。

收：他的私信按到达先后一条一条进收件箱（app="qq"，编号带 qq: 前缀），之后和 Discord 的一样进未读、它自己看手机。
   别人的私信、它自己发的都不收。段翻成文字：小黄脸照表情目录写名字（连上时取一次），卡片读出标题、简介、链接，商城表情是带说明的动图，
   图到的时候就下载存好（只认 QQ 的图床，按字节认格式），语音让 SnowLuma 转成 wav 交回来、听写进正文（dfy/hear.py），
   引用只作上下文；转发的聊天记录正文只说转发了，里面逐条展开进上下文（_unfold），不当他的新话。
   他撤回一条照 Discord 的删除递（身体在档案里找原文），戳它一下递一条回应。QQ 没有改消息。
   连上（含断线重连）时翻最近一批私信补没连着时他发的：QQ 的编号是哈希、不递增，只能按发送时间，同一秒的按编号去重。
群：白名单里的群进群信箱（dfy/groups.py），编号、群号、人都带 qq: 前缀，之后身体那一套照 Discord 的群走。
   图同私信下载存好，语音请 QQ 自己转成文字、当普通文字递（_voice_text），另记怎么取，想听语气用「群·听」（hear_group）；@ 了它、回它的话、叫它的名字（群名片、昵称）照实标上；有人戳它记成 poke（谁都算）。
   撤回递成删除；连上时每个记过的群翻最近一批补收，翻满了还没接上先递一条"中间漏了"。
发：待发队列到点调 send，同步等发完（say_in 发到群里，只认白名单里的群）；发不出去（什么原因都算）抛 SendError。"正在输入"隔一阵点亮一次，QQ 自己会灭。
   群里按名单把 @名字 变成 @ 段（qq_message.segments），其余内容照字发送。
   QQ 私聊没有表情回应（SnowLuma 写死了不支持，dfy/tools/phone.react 先挡掉）；群里的回应走 set_msg_emoji_like（react）。

跑在自己的线程和事件循环里；连接整个断了退避一阵再连，不会就此再也起不来（同 dfy/discord_im.py）。
"""

import asyncio
import base64
import ipaddress
import json
import logging
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from . import config, hear, his_files, images, qq_faces, qq_message
from .clock import Clock
from .files import atomic_write
from .groups import NO_WORDS, VOICE_NOTE, GroupArrival, GroupBox
from .groups import aliases as group_aliases
from .im import chunks, heard_entry, incoming_text, run_sync, unheard, voice_text
from .inbox import Inbox
from .outbox import SendError
from .qq_message import OTHER, forward_node, parse, segments

log = logging.getLogger(__name__)

card_text = qq_message.card_text


async def download_image(url: str, limit: int = config.RECEIVED_IMAGE_MAX_BYTES, what: str = "图片") -> bytes:
    """下载他发的一张图（一个文件）：不跟重定向，超过 limit 的不下（地址能不能下由调用方先认）。"""
    timeout = aiohttp.ClientTimeout(total=config.QQ_MEDIA_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url, allow_redirects=False) as response:
            if response.status != 200:
                raise ValueError(f"{what}下载失败：HTTP {response.status}")
            if response.content_length is not None and response.content_length > limit:
                raise ValueError(f"{what}太大")
            data = bytearray()  # read(n) 只交回已到的一段（11-03 一张 GIF 只存下了 16KB），一段段读到完
            async for chunk in response.content.iter_any():
                data.extend(chunk)
                if len(data) > limit:
                    raise ValueError(f"{what}太大")
            return bytes(data)


def _public_url(raw: str) -> str:
    """QQ 交回的文件地址：只认 http(s)；主机写的是 IP 的，只认公网的。"""
    url = urlsplit(raw)
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ValueError(f"文件地址不对：{url.scheme}://{url.hostname}")
    try:
        address = ipaddress.ip_address(url.hostname)
    except ValueError:
        return raw
    if not address.is_global:
        raise ValueError(f"文件地址不在公网：{url.hostname}")
    return raw


def _unopened(files: list[dict]) -> tuple[tuple[str, str], ...]:
    """群里、转发的聊天记录里的文件：不下载，只说文件名。"""
    return tuple((d["file"], "打不开") for d in files)


def _wait(attachment: dict | None) -> float:
    """发一条最多等多久：带着图、语音、文件的要把字节传上去，从国外连 QQ 慢（11-27 线上往群里发图 5 次 3 次过了 15 秒），
    和传文件等一样久；只有字的照旧。"""
    return config.QQ_SEND_TIMEOUT_SECONDS if attachment is None else config.QQ_UPLOAD_TIMEOUT_SECONDS


FAILED = (KeyError, ValueError, OSError, TimeoutError, ConnectionError, WebSocketException)  # 调一个接口没成


class QQIM:
    def __init__(self, url: str, token: str, user_id: int, inbox: Inbox, clock: Clock,
                 images_dir: Path = config.IMAGES_DIR, groups: GroupBox | None = None,
                 channels: frozenset[int] = frozenset(), ear=None, status_path: Path | None = None):
        self._url, self._token, self._user_id = url, token, user_id
        self._ear = ear  # 耳朵（dfy/ear.py）：.env 有 DFY_GEMINI_KEY 才有；没有就本地听写
        self._inbox, self._clock, self._images_dir = inbox, clock, images_dir
        self._groups = groups if channels else None  # 群信箱；白名单是空的就不收群
        self._channels = channels
        self._status_path = status_path  # 状态快照（data/qq-status.json）：监视器只读，测试不传就不写盘
        self._ready = threading.Event()
        self._stopping = threading.Event()
        self._connection: asyncio.Task | None = None
        self._thread: threading.Thread | None = None
        self._reached_ready = False
        self._loop = None
        self._after = None
        self._group_after: dict[int, datetime] = {}  # 每个群记下的最后一条的时间：重连时从它往后补
        self._got: dict[str, None] = {}  # 有序去重集合：按插入先后淘汰，上限 QQ_GOT_MAX
        self._typing = None
        self._asleep: bool | None = None  # 该挂睡觉中还是在线（身体说了才有）；连上时照它挂一次
        self._status_task = None
        self._faces: dict[str, str] = {}  # 小黄脸的名字：协议端有 fetch_sys_faces 就取实时目录，没有就退回内置静态表
        self._face_ids: dict[str, str] = {}  # 小黄脸：名字 → 编号（不是超级表情的），群里回应写名字时照它认
        self._self_id: int | None = None
        self._nickname: str = ""
        self._app_name: str = ""
        self._app_version: str = ""
        self._online: bool | None = None
        self._online_at: datetime | None = None

    def start(self, after: datetime | None = None, known: frozenset[str] = frozenset(),
              group_after: dict[int, datetime] | None = None) -> None:
        """在后台线程连上。after：档案里他最后一条 QQ 私信的发送时间，连上时补这之后的（None 就不补）；
        known：档案里最近几条 QQ 私信、群消息的编号，补收时不重复递；group_after：每个记过的群最后一条的时间，
        没记过的群不往回补。连不上不拦着身体活下去：发消息时照实失败。"""
        self._after, self._got = after, dict.fromkeys(known)
        self._group_after = {g: t for g, t in (group_after or {}).items() if g in self._channels}
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, name="qq", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """停掉当前连接或重连等待，等本次状态快照写完。"""
        self._stopping.set()
        task = self._connection
        if task is not None:
            loop = task.get_loop()
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                if not loop.is_closed():
                    raise
        if self._thread is not None:
            self._thread.join(config.QQ_CALL_TIMEOUT_SECONDS)
            if self._thread.is_alive():
                raise TimeoutError("QQ 连接线程未按时退出")

    def wait_ready(self, timeout: float) -> bool:
        return self._ready.wait(timeout)

    @property
    def connected(self) -> bool:
        return self._ready.is_set()

    @property
    def online(self) -> bool | None:
        return self._online

    def _remember(self, platform_id: str) -> None:
        self._got[platform_id] = None
        while len(self._got) > config.QQ_GOT_MAX:
            self._got.pop(next(iter(self._got)))

    def _write_status(self, *, connected: bool, online: bool | None = None, error: str = "") -> None:
        """把当前连接态和登录在线态原子写给监视器看（只含状态字段，不记聊天内容，不进事件表）。"""
        self._online = online
        if self._status_path is None:
            return
        payload = {
            "updated": self._clock.now().isoformat(),
            "connected": connected,
            "online": online,
            "online_at": self._online_at.isoformat() if self._online_at is not None else None,
            "self_id": self._self_id,
            "app_name": self._app_name,
            "app_version": self._app_version,
            "error": error,
        }
        try:
            self._status_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._status_path, (json.dumps(payload, ensure_ascii=False) + "\n").encode())
        except OSError as e:
            log.warning("写不了 QQ 状态快照：%s", e)

    def _run(self) -> None:
        delay = config.QQ_RETRY_MIN_SECONDS
        while not self._stopping.is_set():
            err = ""
            self._reached_ready = False
            try:
                asyncio.run(self._main())
                if self._stopping.is_set():
                    return
                err = "连接结束了"
                log.warning("QQ 连接结束了")
            except asyncio.CancelledError:
                if not self._stopping.is_set():
                    raise
                return
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
                log.exception("QQ 连接断了")
            finally:
                self._connection = None
                self._loop = None
                if self._reached_ready:
                    delay = config.QQ_RETRY_MIN_SECONDS
                self._ready.clear()
                self._online_at = None
                self._write_status(connected=False, online=False, error=err)
            self._stopping.wait(delay)
            delay = min(delay * 2, config.QQ_RETRY_MAX_SECONDS)

    async def _main(self) -> None:
        self._connection = asyncio.current_task()
        if self._stopping.is_set():
            return
        self._loop = asyncio.get_running_loop()
        self._pending = {}
        self._events = asyncio.Queue()
        async with connect(self._url, additional_headers={"Authorization": f"Bearer {self._token}"},
                           max_size=None) as self._ws:
            reader = asyncio.create_task(self._read())
            poller = event_task = None
            try:
                login = await self._call("get_login_info", {})
                self._self_id, self._nickname = login["user_id"], login.get("nickname", "")
                self._named, self._titles = {}, {}  # 它在各群里叫什么、群名：每次连上重新取
                await self._probe_backend()
                self._faces = await self._face_names()
                if self._after is not None:
                    try:
                        await self._catch_up()
                    except (KeyError, ValueError, TimeoutError) as e:
                        log.warning("补没连着时的 QQ 私信失败了，这段时间他发的可能收不到：%s", e)
                if self._groups is not None:
                    for group in sorted(self._group_after):
                        try:
                            await self._catch_up_group(group)
                        except FAILED as e:
                            log.warning("补 QQ 群 %s 没连着时的消息失败了：%s", group, e)
                await self._apply_status()
                self._reached_ready = True
                self._ready.set()
                self._write_status(connected=True, online=self._online)
                poller = asyncio.create_task(self._poll_status())
                while True:
                    event_task = asyncio.create_task(self._events.get())
                    done, _ = await asyncio.wait((reader, event_task), return_when=asyncio.FIRST_COMPLETED)
                    if reader in done:
                        await reader
                        return
                    await self._guarded("事件", self._event(event_task.result()))
            finally:
                self._ready.clear()
                # 连接关闭或外部取消时，先收齐本次连接上的收发任务，再退出 WebSocket 上下文。
                tasks = [t for t in (reader, event_task, poller, self._typing, self._status_task) if t is not None]
                self._typing = self._status_task = None
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def _probe_backend(self) -> None:
        """探测协议端名称、版本与登录在线态（全走标准 OneBot 11 接口，失败不阻断启动）。"""
        self._app_name = self._app_version = ""  # 重连时可能已切换协议端，不沿用旧版本
        try:
            ver = await self._call("get_version_info", {})
            if isinstance(ver, dict):
                self._app_name = str(ver.get("app_name") or "")
                self._app_version = str(ver.get("app_version") or "")
        except FAILED as e:
            log.debug("取 QQ 协议端版本失败（忽略）：%s", e)
        await self._refresh_online()

    async def _refresh_online(self) -> None:
        try:
            st = await self._call("get_status", {})
        except FAILED as e:
            log.debug("查 QQ 在线态失败（忽略）：%s", e)
            st = None
        online = st.get("online", st.get("good")) if isinstance(st, dict) else None
        self._online = online if isinstance(online, bool) else None
        if self._online is not None:
            self._online_at = self._clock.now()

    async def _poll_status(self) -> None:
        """定期向本地协议端问一次 get_status 并刷新状态快照（只读协议端内存，不向腾讯发包）。"""
        while True:
            await asyncio.sleep(config.QQ_STATUS_POLL_SECONDS)
            await self._refresh_online()
            self._write_status(connected=True, online=self._online)

    async def _face_names(self) -> dict[str, str]:
        """表情目录：编号 → 名字（读的时候全认）；不是超级表情的另记下来（名字 → 编号），群里回应写名字时用。
        支持 fetch_sys_faces（如 SnowLuma）时用实时目录；没有该私有接口的标准 OneBot 11 端（如 LLBot）退回内置静态表。"""
        try:
            got = await self._call("fetch_sys_faces", {})
            packs = got.get("packs") if isinstance(got, dict) else None
            if packs:
                faces = [face for pack in packs for face in pack["emojis"]]
                self._face_ids = {}
                for face in faces:
                    name = str(face["q_des"]).lstrip("/")
                    if name and not face.get("is_super"):  # 只列小黄脸那一包：别的包（超级表情、emoji、汪汪这些）is_super 都是真
                        self._face_ids.setdefault(name, str(face["q_sid"]))
                return {str(face["q_sid"]): str(face["q_des"]).lstrip("/") for face in faces}
        except FAILED as e:
            log.debug("协议端未提供 fetch_sys_faces，使用内置 QQ 小黄脸静态表：%s", e)
        self._face_ids = qq_faces.static_face_ids()
        return dict(qq_faces.FACES)

    async def _catch_up(self) -> None:
        """翻最近一批私信，递 after 之后他发的（按发送时间先后，带原本的发送时间）。"""
        history = await self._call("get_friend_msg_history", {"user_id": self._user_id, "count": config.QQ_CATCHUP_COUNT})
        times = [datetime.fromtimestamp(m["time"], UTC) for m in history["messages"]]
        if len(times) == config.QQ_CATCHUP_COUNT and all(t >= self._after for t in times):
            # 翻满了一批还没接上没连着之前的那条：更早的没收到，照实说（群那边一直有这句，私信以前没有，11-13 复盘第 42 条）
            self._inbox.deliver(self._clock.now(), f"（没连着的时候 QQ 上说了很多，只补上了最近 {config.QQ_CATCHUP_COUNT} 条里"
                                                   "他发的，更早的没收到）", kind="reaction", app="qq")
        for event in sorted(history["messages"], key=lambda m: m["time"]):
            sent_at = datetime.fromtimestamp(event["time"], UTC)
            if event["user_id"] == self._user_id and sent_at >= self._after:
                await self._guarded("补收的私信", self._accept(event))

    async def _catch_up_group(self, group: int) -> None:
        """一个群翻最近一批，递记下的那条之后的；整批都是新的（翻满了还没接上），先递一条中间漏了。"""
        history = await self._call("get_group_msg_history", {"group_id": group, "count": config.QQ_CATCHUP_COUNT})
        messages = sorted(history["messages"], key=lambda m: m["time"])
        after = self._group_after[group]
        missed = [m for m in messages if datetime.fromtimestamp(m["time"], UTC) >= after]
        if len(missed) == len(messages) == config.QQ_CATCHUP_COUNT:
            self._groups.deliver(GroupArrival(
                self._clock.now(), config.QQ_PREFIX + str(group), await self._group_name(group), kind="gap",
                text=f"（没连着的时候群里说了很多，只补上了最近 {config.QQ_CATCHUP_COUNT} 条，更早的没收到）"))
        for i, m in enumerate(missed):  # 只有最近几条的图会看，更早的不下载
            await self._guarded("补收的群消息", self._accept_group(m, save=i >= len(missed) - config.GROUP_LOOK_RECENT))

    async def _guarded(self, what: str, step) -> None:
        """一条事件、一条补收的消息各自兜底（Discord 那边每个事件也是各自兜底的）：处理不了的那一条记日志、跳过，
        不拖垮整条连接。以前一条形状意外的事件让连接断掉重连，补收时又碰到它，反复退避（11-13 复盘第 41 条）。
        连接真断了的不吞：照旧抛出去重连。"""
        try:
            await step
        except (ConnectionError, WebSocketException):
            raise
        except Exception:
            log.exception("QQ 的一条%s处理不了，跳过", what)

    async def _read(self) -> None:
        try:
            async for raw in self._ws:
                try:
                    item = json.loads(raw)
                    echo = item.get("echo")
                except (ValueError, AttributeError):
                    log.warning("QQ 那边来了一条不是 JSON 对象的东西，跳过")
                    continue
                if echo is not None:
                    future = self._pending.get(echo)
                    if future and not future.done():
                        future.set_result(item)
                elif "post_type" in item:
                    self._events.put_nowait(item)
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(ConnectionError("QQ 连接断了"))

    async def _call(self, action: str, params: dict, timeout: float = config.QQ_CALL_TIMEOUT_SECONDS):
        echo = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self._pending[echo] = future
        try:
            await self._ws.send(json.dumps({"action": action, "params": params, "echo": echo}))
            result = await asyncio.wait_for(future, timeout)
            if result.get("status") != "ok" or result.get("retcode") != 0:
                raise ValueError(result.get("message", ""))
            return result.get("data")
        finally:
            self._pending.pop(echo, None)

    async def _event(self, event: dict) -> None:
        kind = event.get("post_type")
        if kind == "message" and event.get("message_type") == "private":
            if event["user_id"] == self._user_id:
                await self._accept(event)
            else:
                log.info("忽略别人的 QQ 私信：%s", event["user_id"])
        elif kind == "message" and event.get("message_type") == "group":
            if self._groups is not None and event["group_id"] in self._channels:
                await self._accept_group(event)
        elif kind == "notice":
            await self._notice(event)
        elif kind == "meta_event" and event.get("meta_event_type") == "heartbeat":
            status = event.get("status")
            online = status.get("online") if isinstance(status, dict) else None
            if isinstance(online, bool):
                self._online_at = self._clock.now()
                self._write_status(connected=True, online=online)

    async def _notice(self, event: dict) -> None:
        """他撤回私信、他在私聊里戳它、白名单里的群有人戳它（谁都算，它自己戳的不算）、白名单里的群有人撤回（它自己撤的不算）。
        戳一戳的样子照 OneBot 11 写的（notify / poke，带 target_id，群里的另带 group_id），照 SnowLuma 源码核对过。"""
        notice, user = event.get("notice_type"), event.get("user_id")
        poked = notice == "notify" and event.get("sub_type") == "poke" and event.get("target_id") == self._self_id
        if notice == "friend_recall" and user == self._user_id:
            self._inbox.deliver(self._clock.now(), "", platform_id=config.QQ_PREFIX + str(event["message_id"]),
                                kind="delete", app="qq")
        elif poked and user == self._user_id and "group_id" not in event:
            self._inbox.deliver(self._clock.now(), "他戳了戳我。", kind="reaction", app="qq")
        elif (poked and self._groups is not None and event.get("group_id") in self._channels
              and user != self._self_id):
            group = event["group_id"]
            named = await self._at_names(group, [{"type": "at", "data": {"qq": str(user)}}])
            self._groups.deliver(GroupArrival(
                self._clock.now(), config.QQ_PREFIX + str(group), await self._group_name(group),
                author_id=config.QQ_PREFIX + str(user), author=named.get(str(user), str(user)),
                him=user == self._user_id, kind="poke", me=next(iter(await self._names(group)), "")))
        elif (notice == "group_recall" and self._groups is not None and event.get("group_id") in self._channels
              and user != self._self_id):
            group = event["group_id"]
            self._groups.deliver(GroupArrival(
                self._clock.now(), config.QQ_PREFIX + str(group), await self._group_name(group),
                config.QQ_PREFIX + str(event["message_id"]), config.QQ_PREFIX + str(user), him=user == self._user_id,
                kind="delete"))

    async def _accept(self, event: dict) -> None:
        """一条他的私信进收件箱；进过的、什么都没有的（历史里撤回的那条）不进。"""
        platform_id = config.QQ_PREFIX + str(event["message_id"])
        if platform_id in self._got:
            return
        got = parse(event["message"], faces=self._faces)
        voices, heard, contexts, saved, unseen, extra_notes = [], [], [], [], [], []
        kept, files = [], tuple((d["file"], "没下载下来") for d in got.files)
        try:
            kept, files = await self._keep_files(got.files)
            for data in got.records:
                voice, line, _ = await self._hear(data)
                if voice:
                    voices.append(voice)
                heard.append(line)
            contexts = [await self._reply(i) for i in got.replies]
            pics = list(got.images)
            if got.forwards:
                contexts.append("他转发的聊天记录：\n" + await self._unfold(got.forwards, None, pics))
            saved, unseen = await self._images(pics, None)
            vid_saved, vid_unseen, vid_notes = await self._videos(got.videos, len(saved), None)
            saved.extend(vid_saved)
            unseen.extend(vid_unseen)
            extra_notes.extend(vid_notes)
        except (ConnectionError, WebSocketException):
            raise
        except Exception:
            # 他说的话不能因为附件丢：文字照样递进去，照实说带的东西没收成
            log.exception("他这条 QQ 私信里带的东西没收成，文字照样递进去")
            got.extras.append("（这条里带的图、语音、文件或引用没收成）")
        body = incoming_text("".join(got.text), images=len(saved), files=files, unseen=tuple(unseen),
                             voices=tuple(heard))
        body = "\n".join(([body] if body else []) + extra_notes + got.extras)
        if not body:
            return
        # 实时消息也存 QQ 的发送秒。附件处理可能很久，拿收件时间补收会漏掉后面同秒发来的话。
        timestamp = datetime.fromtimestamp(event["time"], UTC)
        self._inbox.deliver(self._clock.now(), body, sent_at=timestamp, images=tuple(saved),
                            context="\n".join(contexts), platform_id=platform_id, voices=tuple(voices), app="qq",
                            reply_to=config.QQ_PREFIX + str(got.replies[0]) if got.replies else "", files=tuple(kept))
        self._remember(platform_id)
        if self._after is None or timestamp > self._after:
            self._after = timestamp

    async def _accept_group(self, event: dict, save: bool = True) -> None:
        """一条群消息进群信箱；它自己说的、进过的、什么都没有的不进。
        图和短视频同私信下载存好（它看群时看最近 GROUP_LOOK_RECENT 条里的），save 为假（补收里早的）只说几张；
        语音由 QQ 转成文字、当普通文字写进正文（save 为假或没转成写 VOICE_NOTE），另记怎么取。"""
        platform_id = config.QQ_PREFIX + str(event["message_id"])
        if platform_id in self._got or event["user_id"] == self._self_id:
            return
        group = event["group_id"]
        got = parse(event["message"], await self._at_names(group, event["message"]), self._faces)
        pics = list(got.images)
        extra_notes: list[str] = []

        async def optional(what, receive, fallback):
            try:
                return await receive
            except (ConnectionError, WebSocketException):
                raise
            except Exception:
                log.exception("QQ 群 %s 这条消息的%s没收成，正文照样递进去", group, what)
                extra_notes.append(f"（这条里带的{what}没收成）")
                return fallback

        unfolded = await optional("转发", self._unfold(got.forwards, group, pics), "") if got.forwards else ""
        context, to_me = (await optional("引用", self._group_reply(group, got.replies[0]), ("", False))
                          if got.replies else ("", False))
        if save:
            saved, unseen = await optional("图", self._images(pics, config.SEEN_IMAGES), ([], [])) if pics else ([], [])
            vid_saved, vid_unseen, vid_notes = (await optional("视频", self._videos(got.videos, len(saved), config.SEEN_IMAGES), ([], [], []))
                                               if got.videos else ([], [], []))
            saved.extend(vid_saved)
            unseen.extend(vid_unseen)
            extra_notes.extend(vid_notes)
        else:
            saved, unseen = [], []
            extra_notes.extend([OTHER["video"]] * len(got.videos))
        text = incoming_text("".join(got.text), images=len(saved) if save else len(pics), files=_unopened(got.files),
                             unseen=tuple(unseen))
        said = await self._voice_text(event["message_id"]) if save and got.records else ""
        voices = [said or VOICE_NOTE, *[VOICE_NOTE] * (len(got.records) - 1)] if got.records else []  # QQ 只转第一段
        text = "\n".join(([text] if text else []) + voices + extra_notes + got.extras)
        if not text:
            return
        context = "\n".join(x for x in (context, unfolded and "转发的聊天记录：\n" + unfolded) if x)
        names = await self._names(group)
        at_me = str(self._self_id) in got.ats
        sender = event.get("sender") or {}
        timestamp = datetime.fromtimestamp(event["time"], UTC)
        self._groups.deliver(GroupArrival(
            self._clock.now(), config.QQ_PREFIX + str(group), await self._group_name(group), platform_id,
            config.QQ_PREFIX + str(event["user_id"]), sender.get("card") or sender.get("nickname") or "",
            event["user_id"] == self._user_id, text, sent_at=timestamp, context=context, at_me=at_me, reply_to_me=to_me,
            called=not at_me and any(n in "".join(got.text) + said for n in group_aliases(names)), me=names[0] if names else "",
            images=tuple(saved), voices=tuple({"file": r["file"]} for r in got.records),
            reply_to=config.QQ_PREFIX + str(got.replies[0]) if got.replies else ""))
        self._remember(platform_id)
        self._group_after[group] = max(self._group_after.get(group, timestamp), timestamp)

    async def _voice_text(self, message_id) -> str:
        """请 QQ 把一条语音转成文字（SnowLuma 的 fetch_ptt_text，用她的号问腾讯）。没转成交回空的。"""
        try:
            got = await self._call("fetch_ptt_text", {"message_id": message_id}, config.QQ_VOICE_TEXT_TIMEOUT_SECONDS)
            return str(got["text"]).strip()
        except (ConnectionError, WebSocketException):
            raise
        except (*FAILED, TypeError) as e:
            log.warning("QQ 群语音没转成文字：%s", e or type(e).__name__)
            return ""

    async def _unfold(self, forwards: list, group: int | None, pics: list) -> str:
        """转发的聊天记录展开成上下文：逐条"名字：话"，套着的缩进两格，所有层共用 FETCH_CONTENT_CHARS 的字数；
        里面的图收进 pics，和这条消息自己的图一起下载（受每条看几张的上限管）。展开不了的照实写一句。
        group：群里转发的（@ 换成名字）；私信为 None。取法是 SnowLuma v2.4.0 的 get_forward_msg。"""
        left, seen = [config.FETCH_CONTENT_CHARS], set()
        lines = []
        for res_id in forwards:
            lines += await self._forward(res_id, group, pics, left, seen, "")
        return "\n".join(lines)

    async def _forward(self, res_id, group: int | None, pics: list, left: list[int], seen: set, pad: str) -> list[str]:
        if res_id in seen:  # 套回自己的（或同一组出现两次）不再展开
            return []
        seen.add(res_id)
        try:
            got = await self._call("get_forward_msg", {"id": res_id})
            nodes = got.get("messages", got.get("message")) if isinstance(got, dict) else None
            if not isinstance(nodes, list):
                raise ValueError("交回来的不是一组聊天记录")
        except FAILED as e:
            return [f"{pad}（这组聊天记录没展开：{e or type(e).__name__}）"]
        lines = []
        for node in nodes:
            if left[0] <= 0:
                lines.append(f"{pad}（后面还有，太长了没往下展开）")
                break
            try:  # 样子没核对过：读不出的一条只丢它自己，不连累这条消息
                name, segments = forward_node(node)
                part = parse(segments, await self._at_names(group, segments) if group is not None else None,
                             self._faces)
            except (KeyError, TypeError, AttributeError):
                log.warning("转发的聊天记录里有一条读不出来：%r", node)
                lines.append(f"{pad}（有一条读不出来）")
                continue
            pics += part.images
            said = (incoming_text("".join(part.text), images=len(part.images), files=_unopened(part.files)) or "")
            said = "".join([said.replace("\n", ""), *part.extras, *["（发了一条语音）"] * len(part.records)])
            line = f"{pad}{name}：{said or '（没有内容）'}"
            lines.append(line[:left[0]])
            left[0] -= len(line)
            for inner in part.forwards:
                lines += await self._forward(inner, group, pics, left, seen, pad + "  ")
        return lines

    async def _names(self, group: int) -> list[str]:
        """它在这个群里叫什么：群名片、QQ 昵称（先列群里看得到的那个）。"""
        if group not in self._named:
            try:
                card = (await self._call("get_group_member_info", {"group_id": group, "user_id": self._self_id}))["card"]
            except FAILED as e:
                log.warning("没取到它在 QQ 群 %s 的群名片：%s", group, e)
                card = ""
            self._named[group] = list(dict.fromkeys(n for n in (card, self._nickname) if n))
        return self._named[group]

    async def _at_names(self, group: int, segments: list[dict]) -> dict[str, str]:
        """群里 @ 到的人叫什么（同 Discord 的 clean_content）：它自己用它在群里的名字，别人取群名片或昵称，取不到留号码。"""
        named = {}
        for segment in segments:
            if not isinstance(segment, dict) or segment.get("type") != "at":
                continue
            data = segment.get("data")
            if not isinstance(data, dict):
                continue
            qq = str(data.get("qq", ""))
            if not qq or data.get("name") or qq in named:
                continue
            if qq == "all":
                named[qq] = "全体成员"
            elif qq == str(self._self_id):
                named[qq] = next(iter(await self._names(group)), qq)
            else:
                try:
                    info = await self._call("get_group_member_info", {"group_id": group, "user_id": int(qq)})
                    named[qq] = info.get("card") or info.get("nickname") or qq
                except FAILED as e:
                    log.warning("没取到 QQ 群 %s 里 %s 的名字：%s", group, qq, e)
        return named

    async def _group_name(self, group: int) -> str:
        """群名；没取到就空着（下次再取）。"""
        if group not in self._titles:
            try:
                self._titles[group] = (await self._call("get_group_info", {"group_id": group}))["group_name"]
            except FAILED as e:
                log.warning("没取到 QQ 群 %s 的名字：%s", group, e)
                return ""
        return self._titles[group]

    async def _group_reply(self, group: int, message_id) -> tuple[str, bool]:
        """群里引用的旧消息：（上下文，是不是在回它说的话），同 dfy/discord_im.group_reply。"""
        try:
            result = await self._call("get_msg", {"message_id": message_id})
            author, sender = result["user_id"], result.get("sender") or {}
            who = ("他" if author == self._user_id else "我" if author == self._self_id
                   else sender.get("card") or sender.get("nickname") or "别人")
            segments = result["message"]
            quoted = "".join(parse(segments, await self._at_names(group, segments), self._faces).text)[:config.QQ_REFERENCE_CHARS]
            quoted = quoted or NO_WORDS
            return f"引用了{who}的消息：「{quoted}」", author == self._self_id
        except FAILED as e:
            log.warning("QQ 群里引用的内容不可用：%s", e)
            return "引用了一条消息，但引用内容不可用。", False

    async def _fetch_trusted(self, raw_url: str, hosts: frozenset[str], what: str) -> bytes:
        url = urlsplit(raw_url)
        if url.scheme not in ("http", "https") or url.hostname not in hosts:
            raise ValueError(f"{what}地址不是 QQ 的图床：{url.scheme}://{url.hostname}")
        # 群里的图 SnowLuma 给的是 http（gchat，11-26 线上全被拦了），图床都接 https：一律走 https 下
        return await download_image(url._replace(scheme="https").geturl())

    async def _images(self, pics: list, sub: str | None) -> tuple[list, list]:
        """下载存好要看的图；缺失 url 时尝试 get_image 回退；没下载下来的也算一张，读的时候照实说。返回（存好的，看不了的原因）。
        sub：群里的存进过眼的子目录（config.SEEN_IMAGES，留一周），他私信的是 None、存在根下。"""
        saved, unseen = [], []
        for data in pics:
            if len(saved) >= config.IMAGES_PER_MESSAGE:
                unseen.append("，太多了没看")
                continue
            try:
                content = await self._image_bytes(data)
                got = await asyncio.to_thread(images.receive, content, self._images_dir, sub)
            except (KeyError, aiohttp.ClientError, OSError, TimeoutError, ValueError, WebSocketException) as e:
                log.warning("QQ 图片没收成：%s", e)
                saved.append({"type": "image", "error": str(e)})
                continue
            if got is None:
                unseen.append("，格式看不了")
            else:
                saved.append(got)
        return saved, unseen

    async def _image_bytes(self, data: dict) -> bytes:
        if url := data.get("url"):
            return await self._fetch_trusted(url, config.QQ_MEDIA_HOSTS, "图片")
        if file_id := data.get("file"):
            info = await self._call("get_image", {"file": file_id})
            if isinstance(info, dict):
                if b64 := info.get("base64"):
                    content = base64.b64decode(b64, validate=True)
                    if len(content) > config.RECEIVED_IMAGE_MAX_BYTES:
                        raise ValueError("图片太大")
                    return content
                if fallback_url := info.get("url"):
                    return await self._fetch_trusted(fallback_url, config.QQ_MEDIA_HOSTS, "图片")
        raise ValueError("图片没有下载地址")

    async def _videos(self, vids: list, already: int, sub: str | None) -> tuple[list, list, list[str]]:
        """下载存好 QQ 短视频，复用现有的动图/视频分镜管线（不是 MP4 的先转，images.receive）；拿不到、认不出照实说看不了。
        sub 同 _images。"""
        saved, unseen, notes = [], [], []
        for data in vids:
            if already + len(saved) >= config.IMAGES_PER_MESSAGE:
                unseen.append("，太多了没看")
                continue
            try:
                content = await self._video_bytes(data)
                got = await asyncio.to_thread(images.receive, content, self._images_dir, sub)
            except (KeyError, aiohttp.ClientError, OSError, TimeoutError, ValueError, WebSocketException) as e:
                log.warning("QQ 短视频没收成：%s", e)
                got = None
            if got is None:
                notes.append(OTHER["video"])
            else:
                saved.append(got)
        return saved, unseen, notes

    async def _video_bytes(self, data: dict) -> bytes:
        if url := data.get("url"):
            return await self._fetch_trusted(url, config.QQ_VIDEO_HOSTS, "视频")
        if file_id := data.get("file"):
            info = await self._call("get_file", {"file": file_id})
            if isinstance(info, dict):
                if b64 := info.get("base64"):
                    content = base64.b64decode(b64, validate=True)
                    if len(content) > config.RECEIVED_IMAGE_MAX_BYTES:
                        raise ValueError("视频太大")
                    return content
                if fallback_url := info.get("url"):
                    return await self._fetch_trusted(fallback_url, config.QQ_VIDEO_HOSTS, "视频")
        raise ValueError("视频没有下载地址")

    async def _keep_files(self, found: list[dict]) -> tuple[list[dict], tuple[tuple[str, str], ...]]:
        """他私信里的文件原样存下（his_files，同 Discord 的 _keep_files）。返回（存好的，正文里每个怎么说）。
        取法是 SnowLuma v2.4.0 的 get_private_file_url：交回的是腾讯文件服务器的 http 地址（服务器、端口由 QQ 给），
        只认公网地址（身体的防火墙也拦着内网）。"""
        kept, said = [], []
        for data in found:
            name = data["file"]
            try:
                if int(data.get("file_size") or 0) > config.RECEIVED_FILE_MAX_BYTES:
                    said.append((name, "太大了没收下"))
                    continue
                result = await self._call("get_private_file_url", {"user_id": self._user_id, "file_id": data["file_id"],
                                                                   "file_hash": data.get("file_hash") or ""})
                content = await download_image(_public_url(result["url"]), config.RECEIVED_FILE_MAX_BYTES, "文件")
                kept.append(his_files.save(content, name, self._images_dir))
                said.append((name, ""))
            except FAILED + (aiohttp.ClientError,) as e:
                log.warning("QQ 文件 %s 没下载下来：%s", name, e)
                said.append((name, "没下载下来"))
        return kept, tuple(said)

    async def _hear(self, data: dict) -> tuple[dict | None, str, str]:
        """让 SnowLuma 把一条语音转成 wav 交回来，存好、听写。返回（存好的，写进正文的那句，没听成的原因）；
        听成了原因是空的，没拿到、没听成都照实说（同 Discord 的 _hear_one）。"""
        try:
            result = await self._call("get_record", {"file": data["file"], "out_format": "wav"})
            content = base64.b64decode(result["base64"], validate=True)
            if len(content) > config.HEAR_MAX_BYTES:
                return None, unheard("太大了没听"), "太大了没听"
            voice = hear.save(content, Path(data["file"]).with_suffix(".wav").name, "audio/wav", self._images_dir)
        except (KeyError, ValueError, OSError, TimeoutError, ConnectionError, WebSocketException) as e:
            log.warning("QQ 语音没下载下来：%s", e)
            return None, unheard("没下载下来"), "没下载下来"
        try:
            got = await asyncio.to_thread(hear.hear, hear.path_of(voice, self._images_dir), self._ear)
        except hear.HearError as e:
            log.warning("QQ 语音没听成：%s", e)
            why = f"没听成：{e}"
            return voice | {"error": str(e)} | ({"cost": e.cost} if e.cost else {}), unheard(why), why
        return voice | heard_entry(got), voice_text(got), ""

    async def _reply(self, message_id) -> str:
        """引用是上下文，不混进新消息正文（同 dfy/discord_im.reply_context）。"""
        try:
            result = await self._call("get_msg", {"message_id": message_id})
            author = "他" if result["user_id"] == self._user_id else "我" if result["user_id"] == self._self_id else "别人"
            quoted = "".join(parse(result["message"], faces=self._faces).text)  # 同群里的引用：小黄脸写名字
            return f"他引用了{author}的消息：「{quoted[:config.QQ_REFERENCE_CHARS] or '（没有文字）'}」"
        except (KeyError, ValueError, OSError, TimeoutError, ConnectionError, WebSocketException) as e:
            log.warning("QQ 引用内容不可用：%s", e)
            return "他引用了一条消息，但引用内容不可用。"

    def send(self, text: str, image: dict | None = None, to: str | None = None, reply: str = "",
             at: dict | None = None) -> list[str]:
        """发给他（私信）；to 是群（qq: 群号）时发到那个群（say_in），只认白名单里的群。
        reply：回的是哪一条（qq: 编号），第一条前面插 reply 段；at：群里要 @ 的人（名字 → qq: 号）。
        交回发出去的那几条的编号（qq: 前缀；长的切成几条），撤回用；传文件没有编号。"""
        group = int(to.removeprefix(config.QQ_PREFIX)) if to is not None else None
        if group is not None and (self._groups is None or group not in self._channels):
            raise SendError("这个群不在它能说话的群里")
        return self._sync(self._send(text, image, group, reply, at), "发送", "QQ 发送超时，不确定发出去没有",
                          _wait(image))

    def unsend(self, platform_ids: list[str], channel: str | None = None) -> None:
        """撤回它自己发的几条（delete_msg，OneBot 11）；能不能撤由 QQ 定（比如超了时间），不成照实抛 SendError。"""
        if channel is not None and (self._groups is None
                                    or int(channel.removeprefix(config.QQ_PREFIX)) not in self._channels):
            raise SendError("这个群不在它能说话的群里")
        self._sync(self._unsend(platform_ids), "撤回", "QQ 撤回超时，不确定撤回了没有", config.QQ_SEND_TIMEOUT_SECONDS)

    async def _unsend(self, platform_ids: list[str]) -> None:
        for pid in platform_ids:
            await self._call("delete_msg", {"message_id": int(pid.removeprefix(config.QQ_PREFIX))},
                             config.QQ_SEND_TIMEOUT_SECONDS)

    def react(self, platform_id: str, emoji: str, channel: str | None = None) -> None:
        """给群里的一条加回应：set_msg_emoji_like，小黄脸交编号，单个 Unicode 表情交码点。
        私信不行：SnowLuma v2.4.0 源码写死了私聊不支持（11-03 在 NapCat 上也是 65011）。"""
        if channel is None:
            raise SendError("QQ 私聊没法加回应")
        group = int(channel.removeprefix(config.QQ_PREFIX))
        if self._groups is None or group not in self._channels:
            raise SendError("这个群不在它能说话的群里")
        name = emoji.strip().strip("[]")
        face = self._face_ids.get(name)
        bare = name.replace("️", "")  # 变体选择符不算一个字
        if face is None and len(bare) != 1:
            raise SendError(f"QQ 认不出「{emoji}」这个表情（写小黄脸的名字，或者一个 Unicode 表情）")
        self._sync(self._call("set_msg_emoji_like", {"message_id": int(platform_id.removeprefix(config.QQ_PREFIX)),
                                                    "emoji_id": face or str(ord(bare))}),
                   "回应", "QQ 回应超时，实际结果未知", config.QQ_SEND_TIMEOUT_SECONDS)

    def poke(self, user_id: str | None = None, channel: str | None = None) -> None:
        """在 QQ 上戳一戳（friend_poke / group_poke，照 SnowLuma 源码核对过，与 LLBot 通用）：
        私聊戳他（channel 为 None）；群聊戳白名单群里的人（user_id 带 qq: 前缀）。"""
        if channel is None:
            self._sync(self._call("friend_poke", {"user_id": self._user_id}),
                       "戳一戳", "QQ 戳一戳超时，不确定戳出去没有", config.QQ_SEND_TIMEOUT_SECONDS)
            return
        group = int(channel.removeprefix(config.QQ_PREFIX))
        if self._groups is None or group not in self._channels:
            raise SendError("这个群不在我能说话的群里")
        if not user_id:
            raise SendError("没写要戳谁")
        target = int(user_id.removeprefix(config.QQ_PREFIX))
        self._sync(self._call("group_poke", {"group_id": group, "user_id": target}),
                   "戳一戳", "QQ 戳一戳超时，不确定戳出去没有", config.QQ_SEND_TIMEOUT_SECONDS)

    def hear_group(self, channel: str, platform_id: str, voice: dict) -> dict:
        """「群·听」：当场把群里那条语音取下来，照私信的听写（_hear）。听成了交回 {text 写给她的那句,
        voice 存好的那项}；没听成交回 {error 为什么}，下载下来了的另带 voice（同 Discord 的 hear_group）。
        连不上、超时抛 SendError。刚到的群语音取得到；过了几天还取不取得到没试过。"""
        if self._groups is None or int(channel.removeprefix(config.QQ_PREFIX)) not in self._channels:
            raise SendError("这个群不在它能听的群里")
        saved, line, why = self._sync(self._hear(voice), "取语音", "QQ 取语音、听写超时了",
                                      config.GROUP_HEAR_TIMEOUT_SECONDS)
        return ({"error": why} if why else {"text": line}) | ({"voice": saved} if saved else {})

    def avatar(self, user_id: str, channel: str) -> dict:
        """「群·看头像」：按 QQ 号取头像，存进过眼的那一处（config.SEEN_IMAGES），交回存好的那一项。"""
        if self._groups is None or int(channel.removeprefix(config.QQ_PREFIX)) not in self._channels:
            raise SendError("这个群不在它能看的群里")
        return self._sync(self._avatar(int(user_id.removeprefix(config.QQ_PREFIX))), "取头像", "QQ 取头像超时了",
                          config.QQ_MEDIA_TIMEOUT_SECONDS)

    async def _avatar(self, user: int) -> dict:
        data = await download_image(config.QQ_AVATAR_URL.format(user=user), what="头像")
        got = await asyncio.to_thread(images.receive, data, self._images_dir, config.SEEN_IMAGES)
        if got is None:
            raise ValueError("头像的格式看不了")
        return got

    def _sync(self, coro, what: str, timed_out: str, timeout: float):
        return run_sync("QQ", self._loop, self._ready, coro, what, timed_out, timeout)

    async def _send(self, text: str, image: dict | None, group: int | None = None, reply: str = "",
                    at: dict | None = None) -> list[str]:
        if image is not None and image.get("send_as") == "file":
            action, to = (("upload_group_file", {"group_id": group}) if group is not None
                          else ("upload_private_file", {"user_id": self._user_id}))
            content = "base64://" + base64.b64encode(image["data"]).decode()
            await self._call(action, to | {"file": content, "name": image["name"]}, _wait(image))
            return []
        if image is not None:
            kind = "record" if image.get("send_as") == "voice" else "image"  # 语音由 SnowLuma 转成 QQ 的格式
            data: dict = {"file": "base64://" + base64.b64encode(image["data"]).decode()}
            if kind == "image" and image.get("sticker"):
                data["subType"] = config.QQ_STICKER_SUB_TYPE
                data["summary"] = config.QQ_STICKER_SUMMARY
            messages = [[{"type": kind, "data": data}]]
        else:
            people = {n: str(i).removeprefix(config.QQ_PREFIX) for n, i in (at or {}).items()} if group is not None else {}
            messages = [segments(part, people) for part in chunks(text, config.QQ_MESSAGE_LIMIT)]
        if reply:  # 回某一条：第一条前面插 reply 段（OneBot 11）
            messages[0] = [{"type": "reply", "data": {"id": reply.removeprefix(config.QQ_PREFIX)}}] + messages[0]
        action, to = (("send_group_msg", {"group_id": group}) if group is not None
                      else ("send_private_msg", {"user_id": self._user_id}))
        ids = []
        for message in messages:
            got = await self._call(action, to | {"message": message}, _wait(image))
            if isinstance(got, dict) and got.get("message_id") is not None:
                ids.append(config.QQ_PREFIX + str(got["message_id"]))
        return ids

    def status(self, asleep: bool) -> None:
        """她睡着挂「睡觉中」、醒着挂在线（只换状态，号一直登着）。不等结果；没连上就等连上时挂。"""
        self._asleep = asleep
        loop = self._loop
        if loop is None or not self._ready.is_set():
            return
        try:
            loop.call_soon_threadsafe(self._start_status)
        except RuntimeError as e:
            log.warning("没换成 QQ 的状态：%s", e)

    def _start_status(self) -> None:
        self._status_task = asyncio.create_task(self._apply_status())

    async def _apply_status(self) -> None:
        if self._asleep is None:
            return
        try:
            await self._call("set_online_status", config.QQ_ASLEEP_STATUS if self._asleep else config.QQ_AWAKE_STATUS)
        except FAILED as e:
            log.warning("没换成 QQ 的状态：%s", e)

    def typing(self, on: bool) -> None:
        loop = self._loop
        if loop is None or not self._ready.is_set():
            return
        try:
            loop.call_soon_threadsafe(self._set_typing, on)
        except RuntimeError as e:
            log.warning("没点亮 QQ 正在输入：%s", e)

    def _set_typing(self, on: bool) -> None:
        if self._typing:
            self._typing.cancel()
            self._typing = None
        if on:
            self._typing = asyncio.create_task(self._keep_typing())

    async def _keep_typing(self) -> None:
        while True:
            try:
                await self._call("set_input_status", {"user_id": self._user_id, "event_type": 1})
            except (ValueError, OSError, TimeoutError, ConnectionError, WebSocketException) as e:
                log.warning("没点亮 QQ 正在输入：%s", e)
            await asyncio.sleep(config.QQ_TYPING_REFRESH_SECONDS)
