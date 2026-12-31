"""Discord 机器人：消息、补收、回应、子区、投票和状态。对应「Discord」「手机」。"""
import asyncio
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

import aiohttp
import discord
import httpx

from .. import config
from ..hands import Outcome, Tool
from ..things import Place, Refused, Unavailable
from ..seeing.typing import sentences


class Discord:
    name = "Discord"

    def __init__(self, chat, token, owner, client=None):
        self.chat, self.token, self.owner = chat, token, str(owner)
        if client is None:
            intents = discord.Intents.default()
            intents.message_content = True
            client = discord.Client(intents=intents)
        self.client = client
        self.ready = asyncio.Lock()
        self.cursors = chat.store.get("discord_history", {
            where: room.get("last", chat.clock.now() - config.UNREAD_SECONDS)
            for where, room in chat.rooms.items() if room["place"]["software"] == self.name})
        chat.store.put("discord_history", self.cursors)
        self.stopped = False
        for event in (self.on_ready, self.on_resumed, self.on_disconnect, self.on_message,
                      self.on_raw_message_edit, self.on_raw_message_delete, self.on_raw_reaction_add):
            client.event(event)

    async def run(self):
        delay = config.RETRY_FIRST
        while not self.stopped:
            try:
                async with self.client:
                    await self.client.start(self.token, reconnect=True)
            except (discord.LoginFailure, discord.PrivilegedIntentsRequired, discord.Forbidden):
                await self.chat.disconnected(self.name, "Discord 登不上，或者缺读消息权限，先停下了，要检查机器人设置。")
                return
            except (discord.DiscordException, aiohttp.ClientError, OSError) as error:
                if isinstance(error, discord.ConnectionClosed) and error.code in (4004, 4010, 4011, 4012, 4013, 4014):
                    await self.chat.disconnected(self.name, "Discord 登不上，或者缺读消息权限，先停下了，要检查机器人设置。")
                    return
            if self.stopped:
                return
            await self.chat.disconnected(self.name, "Discord 连不上了，要检查机器人。")
            await self.chat.clock.sleep(delay)
            delay = min(delay * config.RETRY_FACTOR, config.RETRY_MAX)
            self.client.clear()

    @property
    def online(self):
        return self.client.is_ready()

    def room(self, channel):
        group = getattr(channel, "guild", None) is not None
        name = f"{channel.guild.name} · {channel.name}" if group else channel.recipient.display_name
        place = Place(f"discord:{channel.id}", self.name, "群" if group else "私聊", name)
        self.chat.room(place, channel.id, "" if group else channel.recipient.id)
        self.cursors.setdefault(place.id, self.chat.clock.now() - config.UNREAD_SECONDS)
        self.chat.store.put("discord_history", self.cursors)
        return place.id

    async def channel(self, where):
        return await self.client.fetch_channel(int(self.chat.rooms[where]["target"]))

    async def on_ready(self):
        async with self.ready:
            owner = await self.client.fetch_user(int(self.owner))
            self.room(await owner.create_dm())
            for where, room in list(self.chat.rooms.items()):
                if room["place"]["software"] != self.name:
                    continue
                try:
                    await self.history(where)
                except (discord.HTTPException, OSError):
                    self.chat.gap(where, self.cursors[where], self.chat.clock.now())
            await self.chat.connected(self.name)

    async def on_resumed(self):
        await self.on_ready()

    async def on_disconnect(self):
        await self.chat.clock.sleep(config.CHAT_DOWN_DELAY * 2)
        if self.client.is_ready():
            return  # 闪一下就回来的不说
        await self.chat.disconnected(self.name, "Discord 掉线了。")

    async def on_message(self, message, edited=None):
        mine = message.author.id == self.client.user.id
        where = f"discord:{message.channel.id}"
        if message.guild:
            self.room(message.channel)
        elif where not in self.chat.rooms:  # 刚到的私聊不带对方是谁，头一回聊才去问
            self.room(await self.client.fetch_channel(message.channel.id))
        async with self.chat.incoming[where]:
            if self.chat.deleted(where, message.id) or edited is None and self.chat.has(where, message.id):
                return
            source = self.chat.id(where, message.id)
            if edited is not None:
                self.chat.media.forget(source)
            text, images = [message.clean_content], []
            speech = [message.clean_content]
            for part in [message, *message.message_snapshots]:
                if part is not message:
                    text.append(f"\n转发的消息：{part.content}")
                    speech.append(part.content)
                for attachment in part.attachments:
                    content = attachment.content_type or ""
                    kind = next((kind for prefix, kind in (("image/", "image"), ("audio/", "voice"), ("video/", "video"))
                                 if content.startswith(prefix)), "file")
                    try:
                        data = await self.chat.media.download(attachment.url)
                        said, pics, words = await self.chat.media.receive(source, kind, data, attachment.filename)
                        text.append(said)
                        speech.append(words)
                        images.extend(pics)
                    except (Refused, Unavailable, OSError, httpx.HTTPError, ValueError):
                        text.append("（有个附件没收下来）")
            for sticker in message.stickers:
                text.append(f"[{sticker.name}]")
                try:
                    data = await self.chat.media.download(str(sticker.url))
                    images.extend(self.chat.media.pictures.views(data))
                except (Refused, OSError, httpx.HTTPError, ValueError):
                    text.append("（贴纸的画面没收下来）")
            for embed in message.embeds:
                preview = embed.video if embed.type in ("gifv", "video") else embed.image if embed.image.url else embed.thumbnail
                url = preview.proxy_url or preview.url
                if url:
                    try:
                        kind = "video" if embed.type in ("gifv", "video") else "image"
                        _, pics, _ = await self.chat.media.receive(source, kind, await self.chat.media.download(url))
                        images.extend(pics)
                    except (Refused, Unavailable, OSError, httpx.HTTPError, ValueError):
                        text.append("（预览图没收下来）")
            reply = ""
            directed = not message.guild or self.client.user in message.mentions or message.mention_everyone
            if message.reference and not message.message_snapshots:
                reply = str(message.reference.message_id)
                if not self.chat.has(where, reply):
                    try:
                        quoted = await message.channel.fetch_message(int(reply))
                        pictures = []
                        for attachment in quoted.attachments:
                            if (attachment.content_type or "").startswith("image/"):
                                pictures.extend(self.chat.media.pictures.views(await self.chat.media.download(attachment.url)))
                        self.chat.quote(where, reply, "我" if quoted.author.id == self.client.user.id else quoted.author.display_name,
                                        quoted.created_at.timestamp(), quoted.clean_content, pictures, speech=quoted.clean_content)
                    except (discord.HTTPException, OSError, httpx.HTTPError, Refused, ValueError):
                        pass
                directed |= any(i.who == "我" for i in self.chat.store.items([self.chat.id(where, reply)]))
            if edited is not None and self.chat.has(where, message.id):
                self.chat.revise(where, message.id, "".join(text), images, reply, directed, edited=edited,
                                 speech="\n".join(filter(None, speech)))
            else:
                self.chat.received(where, message.id, "我" if mine else message.author.display_name, message.created_at.timestamp(),
                                   "".join(text), images, reply, directed, str(message.author.id), speech="\n".join(filter(None, speech)))

    async def on_raw_message_edit(self, event):
        where = f"discord:{event.channel_id}"
        if where not in self.chat.rooms or not {"content", "embeds", "attachments"}.intersection(event.data):
            return
        try:
            message = await (await self.channel(where)).fetch_message(event.message_id)
        except discord.NotFound:
            await self.on_raw_message_delete(event)
            return
        await self.on_message(message, edited="content" in event.data)

    async def on_raw_message_delete(self, event):
        where = f"discord:{event.channel_id}"
        if where in self.chat.rooms:
            async with self.chat.incoming[where]:
                self.chat.media.forget(self.chat.id(where, event.message_id))
                self.chat.revise(where, event.message_id, "撤回了一条消息。", deleted=True)

    async def on_raw_reaction_add(self, event):
        where = f"discord:{event.channel_id}"
        if where in self.chat.rooms and event.user_id != self.client.user.id:
            user = await self.client.fetch_user(event.user_id)
            mine = any(i.who == "我" for i in self.chat.store.items([self.chat.id(where, event.message_id)]))
            self.chat.received(where, f"reaction:{event.message_id}:{event.user_id}:{event.emoji}", user.display_name,
                               self.chat.clock.now(), f"用 {event.emoji.name} 回应了一句。", reply=str(event.message_id), directed=mine)

    async def history(self, where):
        room = self.chat.rooms[where]
        since = self.cursors.setdefault(where, room.get("last", self.chat.clock.now() - config.UNREAD_SECONDS))
        until = self.chat.clock.now()
        channel = await self.channel(where)
        bounds = {"after": datetime.fromtimestamp(since, timezone.utc), "before": datetime.fromtimestamp(until, timezone.utc)}
        if room["place"]["kind"] == "私聊":
            async for message in channel.history(limit=None, oldest_first=True, **bounds):
                await self.on_message(message)
        else:
            messages = [m async for m in channel.history(limit=config.CHAT_CATCHUP, oldest_first=False, **bounds)]
            messages.reverse()
            if len(messages) == config.CHAT_CATCHUP:
                self.chat.gap(where, since, messages[0].created_at.timestamp())
            for message in messages:
                await self.on_message(message)
        self.cursors[where] = until
        self.chat.store.put("discord_history", self.cursors)

    async def network(self, operation):
        try:
            return await operation()
        except discord.Forbidden as error:
            raise Refused("在 Discord 里没这个权限。") from error
        except discord.NotFound as error:
            raise Refused("Discord 里找不到了，可能已经删了。") from error
        except discord.HTTPException as error:
            if error.status == config.CHAT_RATE_STATUS:
                raise Refused("Discord 太频繁被拦了，先停一阵。") from error
            raise Unavailable("Discord 刚才没回完整。") from error

    async def typing(self, where):
        async def show():
            await (await self.channel(where)).typing()
        await self.network(show)

    async def send(self, where, kind, value, reply, at, nonce):
        if kind in ("image", "sticker") and value.suffix == ".mp4":
            kind = "video"
        async def post():
            channel = await self.channel(where)
            kwargs = {"nonce": uuid5(NAMESPACE_URL, nonce).hex[:config.CHAT_NONCE_CHARS], "allowed_mentions": discord.AllowedMentions(
                everyone=False, roles=False, users=[discord.Object(id=int(id)) for id in at.values()], replied_user=False)}
            if reply:
                kwargs["reference"] = channel.get_partial_message(int(reply))
            if kind == "text":
                content = value
                for name in sorted(at, key=len, reverse=True):
                    value_text = f"<@{at[name]}>"
                    content = re.sub(r"@" + re.escape(name) + r"(?![\w])", lambda m: value_text, content)
                ids = []
                for n, part in enumerate(sentences(content, 2000)):
                    kwargs["nonce"] = uuid5(NAMESPACE_URL, f"{nonce}:{n}").hex[:config.CHAT_NONCE_CHARS]
                    sent = await channel.send(part, **kwargs)
                    ids.append(str(sent.id))
                    kwargs.pop("reference", None)
                return ids
            else:
                name = {"image": "图片", "sticker": "表情", "voice": "语音", "video": "视频", "file": "文件"}[kind]
                with closing(discord.File(value, filename=self.chat.media.name(value) if kind in ("file", "video") else name + value.suffix)) as file:
                    sent = await channel.send(file=file, **kwargs)
            return [str(sent.id)]
        return await self.network(post)

    async def retract(self, where, id):
        async def remove():
            await (await self.channel(where)).get_partial_message(int(id)).delete()
        await self.network(remove)

    async def reaction(self, where, id, text):
        async def react():
            await (await self.channel(where)).get_partial_message(int(id)).add_reaction(text)
        await self.chat.public(where, text, lambda: self.network(react))

    async def profile(self, where, user):
        async def read():
            person = await self.client.fetch_user(int(user))
            image = self.chat.media.pictures.add(await self.chat.media.download(str(person.display_avatar.url)))
            return Outcome(person.display_name, images=(image,), outside=True)
        return await self.network(read)

    def register(self, hands):
        hands.register(Tool("discord_thread", "开一个子区，单独聊一件事。", {"where": "窗口编号", "name": "子区名字"},
                            self.thread, ("where", "name"), sends=True, lane="chat"))
        hands.register(Tool("discord_poll", "发一个投票。", {"where": "窗口编号", "question": "问题", "answers": {
            "type": "array", "items": {"type": "string"}, "description": "选项"}}, self.poll, ("where", "question", "answers"),
                            sends=True, lane="chat"))
        hands.register(Tool("discord_status", "改自己的状态。", {"state": "状态"}, self.status, ("state",), sends=True))

    async def thread(self, call, args):
        async def create():
            channel = await self.channel(args["where"])
            if channel.type != discord.ChannelType.text:
                raise Refused("Discord 这里不能开子区。")
            thread = await channel.create_thread(name=args["name"], type=discord.ChannelType.public_thread)
            self.room(thread)
        return await self.chat.attempt(self.chat.public(args["where"], args["name"], lambda: self.network(create)))

    async def poll(self, call, args):
        async def create():
            poll = discord.Poll(args["question"], timedelta(hours=config.CHAT_POLL_HOURS))
            for answer in args["answers"]:
                poll.add_answer(text=answer)
            await (await self.channel(args["where"])).send(poll=poll, allowed_mentions=discord.AllowedMentions.none())
        return await self.chat.attempt(self.chat.public(args["where"], "\n".join([args["question"], *args["answers"]]),
                                                        lambda: self.network(create)))

    async def status(self, call, args):
        async def change():
            async with self.chat.presences[self.name]:
                self.chat.store.put("discord_presence", args["state"])
                await self.presence(self.chat.sleeping)
        return await self.chat.attempt(self.chat.public("", args["state"], change))

    async def presence(self, sleeping):
        state = "睡觉中" if sleeping else self.chat.store.get("discord_presence", "")
        await self.network(lambda: self.client.change_presence(
            status=discord.Status.idle if sleeping else discord.Status.online,
            activity=discord.CustomActivity(name=state) if state else None))

    async def close(self):
        self.stopped = True
        await self.client.close()
