"""SnowLuma 的 OneBot WebSocket：QQ 收发、补收和群工具。对应「QQ」「手机」。"""
import asyncio
import base64
import html
import json
import re
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .. import config
from ..hands import APPROVED, Outcome, Tool, Work
from ..things import Place, Refused, Unavailable, Withheld
from ..seeing.typing import sentences
from .media import VOICE
from .qzone import Qzone

# OneBot 的小黄脸编号是协议数据；没有名字的其他表情不把编号给她看。
FACES = {"0": "惊讶", "4": "得意", "5": "流泪", "6": "害羞", "9": "大哭", "14": "微笑",
         "21": "可爱", "25": "困", "28": "憨笑", "66": "爱心", "76": "赞", "99": "鼓掌",
         "104": "哈欠", "106": "委屈", "179": "doge", "182": "笑哭", "264": "捂脸", "350": "贴贴"}


def card(kind, raw):
    if kind == "xml":
        parts = re.findall(r"<(?:title|summary)\b[^>]*>(.*?)</(?:title|summary)>|\b(?:brief|url)=[\"'](.*?)[\"']", raw, re.S)
        return " ".join(dict.fromkeys(html.unescape(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", a or b, flags=re.S)).strip()
                                     for a, b in parts if a or b))
    pending, found = [json.loads(raw) if isinstance(raw, str) else raw], {}
    while pending:
        node = pending.pop(0)
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    pending.append(value)
                elif isinstance(value, str):
                    key = key.lower()
                    if key in ("title", "desc", "summary"):
                        found.setdefault("summary" if key == "desc" else key, value)
                    elif "url" in key and value.startswith(("http://", "https://")):
                        found.setdefault("url", value)
    return " ".join(dict.fromkeys(found.values()))


class QQ:
    name = "QQ"

    def __init__(self, chat, url, token, owner, dial=connect):
        self.chat, self.url, self.token, self.owner, self.dial = chat, url, token, str(owner), dial
        self.pending, self.events, self.titles = {}, asyncio.Queue(), {}
        self.online, self.self_id, self.ws = False, "", None
        self.frozen = False

    async def call(self, action, params):
        if self.frozen:
            raise Refused("QQ 号被冻结了，先停下了。")
        if self.ws is None:
            raise Refused("QQ 掉线了。")
        if not action.startswith("get_") and not self.online:
            raise Refused("QQ 现在不在线。")
        echo = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[echo] = future
        try:
            await self.ws.send(json.dumps({"action": action, "params": params, "echo": echo}))
            upload = (action.startswith("upload_") or "file" in params and not action.startswith("get_")
                      or bool(params.get("images")) or any(p["type"] in ("image", "record", "video", "file")
                                                          for p in params.get("message", [])))
            answer = await asyncio.wait_for(future, 90 if upload else config.CHAT_TIMEOUT)
        except (WebSocketException, OSError, TimeoutError) as error:
            raise Unavailable("QQ 刚才没回音。") from error
        finally:
            self.pending.pop(echo, None)
        if answer.get("status") != "ok" or answer.get("retcode") != 0:
            message = str(answer.get("message", "")) + str(answer.get("wording", ""))
            if any(word in message for word in ("冻结", "封号", "封禁")):
                self.frozen = True
                await self.chat.disconnected(self.name, "QQ 号被冻结了，先停下了，要去解封。")
            if any(word in message for word in ("扫码", "验证", "登录")):
                await self.chat.disconnected(self.name, "QQ 掉登录了，要重新扫码或验证。")
            reason = next((text for words, text in (
                (("禁言",), "QQ 禁言了，这里发不了话。"), (("撤回",), "QQ 那条已经撤不回来了。"),
                (("频繁", "限流"), "QQ 太频繁被拦了，先停一阵。"), (("文件", "大小"), "QQ 没收下这个文件。"))
                           if any(word in message for word in words)), "QQ 报错了，没办成。")
            raise Refused(reason)
        return answer["data"]

    async def read(self):
        try:
            async for raw in self.ws:
                try:
                    event = json.loads(raw)
                    echo = event.get("echo")
                except (ValueError, AttributeError):
                    self.chat.tell("QQ 有一条消息读不出来。", True)
                    continue
                if echo in self.pending:
                    future = self.pending[echo]
                    if not future.done():
                        future.set_result(event)
                elif "post_type" in event:
                    self.events.put_nowait(event)
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(Unavailable("QQ 掉线了。"))

    async def consume(self):
        while True:
            event = await self.events.get()
            try:
                await self.event(event)
            except (KeyError, TypeError, ValueError, Refused, Unavailable, httpx.HTTPError, OSError):
                self.chat.tell("QQ 有条消息没收全。", True)

    async def status(self, status):
        online = status["online"]
        if not online:
            self.online = False
            await self.chat.disconnected(self.name, "QQ 离线了，要看看是不是得扫码或验证。")
        elif not self.online and not self.frozen:
            self.online = True
            for where, room in list(self.chat.rooms.items()):
                if room["place"]["software"] == self.name:
                    try:
                        await self.history(where)
                    except (Refused, Unavailable, KeyError):
                        self.chat.gap(where, room.get("last", self.chat.clock.now()), self.chat.clock.now())
            await self.chat.connected(self.name)

    async def poll(self):
        while not self.frozen:
            await self.chat.clock.sleep(config.CHAT_STATUS_SECONDS)
            await self.status(await self.call("get_status", {}))

    async def run(self):
        delay = config.RETRY_FIRST
        while not self.frozen:
            tasks = []
            try:
                async with self.dial(self.url, additional_headers={"Authorization": f"Bearer {self.token}"},
                                     max_size=config.CHAT_FILE_BYTES) as ws:
                    self.ws = ws
                    reader = asyncio.create_task(self.read())
                    tasks.append(reader)
                    login = await self.call("get_login_info", {})
                    self.self_id = str(login["user_id"])
                    await self.status(await self.call("get_status", {}))  # 先补断开那段，再接新来的
                    tasks.append(asyncio.create_task(self.consume()))
                    tasks.append(asyncio.create_task(self.poll()))
                    delay = config.RETRY_FIRST
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
            except (WebSocketException, OSError, Unavailable, Refused, KeyError):
                pass  # 网络出口统一在下面报告，再重连；不重发业务操作。
            finally:
                self.ws, self.online = None, False
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            if not self.frozen:
                if delay >= config.CHAT_DOWN_DELAY:  # 闪一下就回来的不说
                    await self.chat.disconnected(self.name, "QQ 掉线了。")
                await self.chat.clock.sleep(delay)
                delay = min(delay * config.RETRY_FACTOR, config.RETRY_MAX)

    async def event(self, event):
        if event["post_type"] == "meta_event" and event.get("meta_event_type") == "heartbeat":
            await self.status(event["status"])
        elif event["post_type"] == "message":
            await self.message(event)
        elif event["post_type"] == "notice":
            kind = event["notice_type"]
            if kind in ("group_recall", "friend_recall") or kind == "notify" and event.get("sub_type") == "poke":
                group = "group_id" in event
                target = str(event["group_id"] if group else event["user_id"])
                where = f"qq:{'group' if group else 'private'}:{target}"
                if where in self.chat.rooms:
                    if "recall" in kind:
                        async with self.chat.incoming[where]:
                            self.chat.media.forget(self.chat.id(where, event["message_id"]))
                            self.chat.revise(where, event["message_id"], "撤回了一条消息。", deleted=True)
                        return
                    source = f"{kind}:{event.get('message_id', event['time'])}:{event['user_id']}"
                    who = "我" if str(event["user_id"]) == self.self_id else await self.person(where, event["user_id"])
                    text = "撤回了一条消息。" if "recall" in kind else "戳了戳我。"
                    if "recall" in kind or str(event["target_id"]) == self.self_id:
                        self.chat.received(where, source, who, event["time"], text,
                                           directed=kind == "notify" or not group, author=str(event["user_id"]))
        elif event["post_type"] == "request":
            who = (await self.call("get_stranger_info", {"user_id": int(event["user_id"])}))["nickname"]
            friend, invited = event["request_type"] == "friend", event.get("sub_type") == "invite"
            about = f"{who}{'想加我好友' if friend else '拉我进群' if invited else '想进群'}" + (
                f"：{event['comment']}" if event.get("comment") else "。")
            asked = self.chat.store.get("qq_requests", {}) | {uuid4().hex[:6]: {
                "params": {"flag": event["flag"]} | ({} if friend else {"sub_type": event["sub_type"]}),
                "action": "set_friend_add_request" if friend else "set_group_add_request", "about": about}}
            self.chat.store.put("qq_requests", asked)
            self.chat.tell(f"QQ 上{about}", outside=True)

    async def person(self, where, user):
        if str(user) == self.self_id:
            return "我"
        room = self.chat.rooms[where]
        if room["place"]["kind"] == "群":
            person = await self.call("get_group_member_info", {"group_id": int(room["target"]), "user_id": int(user)})
            return person.get("card") or person["nickname"]
        return room["place"]["name"]

    async def message(self, event):
        group = event["message_type"] == "group"
        mine = str(event["user_id"]) == self.self_id
        # 私聊里她自己发的，对面是谁写在 target_id
        target = str(event["group_id"] if group else event["target_id"] if mine else event["user_id"])
        where = f"qq:{'group' if group else 'private'}:{target}"
        async with self.chat.incoming[where]:
            if self.chat.has(where, event["message_id"]) or self.chat.deleted(where, event["message_id"]):
                return
            sender = event["sender"]
            who = "我" if mine else sender.get("card") or sender["nickname"]
            if group and target not in self.titles:
                self.titles[target] = (await self.call("get_group_info", {"group_id": int(target)}))["group_name"]
            place = Place(where, self.name, "群" if group else "私聊", self.titles[target] if group else who)
            if group or not mine:
                self.chat.room(place, target, "" if group else target)
            text, images, reply, directed, speech = await self.parts(where, event["message"],
                                                            self.chat.id(where, event["message_id"]), set(), event["message_id"])
            self.chat.received(where, event["message_id"], who, event["time"], text, images, reply,
                               directed or not group, str(event["user_id"]), speech=speech)

    async def parts(self, where, parts, source, visited, message_id=None):
        text, images, reply, directed = [], [], "", False
        speech = []
        for part in parts:
            try:
                kind, data = part["type"], part["data"]
                if kind == "text":
                    text.append(data["text"])
                    speech.append(data["text"])
                elif kind == "face":
                    name = data.get("name") or data.get("raw", {}).get("faceText") or FACES.get(str(data["id"]), "表情")
                    text.append(f"[{name.lstrip('/')}]")
                elif kind == "at":
                    user = str(data["qq"])
                    text.append("@" + ("全体成员" if user == "all" else await self.person(where, user)))
                    directed |= user in (self.self_id, "all")
                elif kind == "reply":
                    reply = str(data["id"])
                    key = f"reply:{reply}"
                    if key in visited:
                        continue
                    visited.add(key)
                    original = await self.call("get_msg", {"message_id": int(reply)})
                    directed |= str(original["user_id"]) == self.self_id
                    if not self.chat.has(where, reply):
                        words, pics, _, _, spoken = await self.parts(where, original["message"], self.chat.id(where, reply), visited)
                        who = "我" if str(original["user_id"]) == self.self_id else original["sender"]["nickname"]
                        self.chat.quote(where, reply, who, original["time"], words, pics, speech=spoken)
                elif kind == "forward":
                    key = data["id"]
                    if key in visited or len(visited) >= config.CHAT_FORWARD_DEPTH:
                        text.append("（还有转发没展开）")
                        continue
                    visited.add(key)
                    nodes = (await self.call("get_forward_msg", {"id": key}))["messages"]
                    body, pics, _, _, spoken = await self.parts(where, [node if node.get("type") == "node" else
                        {"type": "node", "data": node}
                        for node in nodes], source, visited)
                    text.append(body)
                    speech.append(spoken)
                    images.extend(pics)
                elif kind == "node":
                    who, content = (data["nickname"], data["content"]) if "content" in data else (
                        data["sender"]["nickname"], data["message"])
                    body, pics, _, _, spoken = await self.parts(where, content, source, visited)
                    text.append(f"\n转发，{who}：{body}")
                    speech.append(spoken)
                    images.extend(pics)
                elif kind in ("json", "xml"):
                    text.append(card(kind, data["data"]) or "（有一段内容暂时看不了）")
                elif kind == "record":
                    said = await self.voice_text(message_id)
                    text.append(f"（语音）{said}" if said else VOICE)
                    speech.append(said)
                    body = await self.media_bytes(where, kind, data, message_id)
                    await self.chat.media.receive(source, "voice", body, voice_text=said or None)
                elif kind in ("image", "mface", "video", "file"):
                    media_kind = "image" if kind == "mface" else kind
                    body = await self.media_bytes(where, kind, data, message_id)
                    said, pics, _ = await self.chat.media.receive(source, media_kind, body, data.get("file", ""))
                    text.append(said)
                    images.extend(pics)
                else:
                    text.append("（有一段内容暂时看不了）")
            except (KeyError, TypeError, ValueError, OSError, httpx.HTTPError, Refused, Unavailable):
                text.append("（有一段内容没收完整）")
        return "".join(text), images, reply, directed, "\n".join(filter(None, speech))

    async def voice_text(self, message_id):
        if message_id is None:
            return ""
        try:
            words = (await self.call("fetch_ptt_text", {"message_id": int(message_id)}))["text"].strip()
        except (Refused, Unavailable, KeyError, TypeError, ValueError):
            words = ""
        return words

    async def media_bytes(self, where, kind, data, message_id=None):
        if kind == "record":
            got = await self.call("get_record", {"file": data["file"], "out_format": "wav"})
            body = base64.b64decode(got["base64"], validate=True)
            if len(body) > config.CHAT_FILE_BYTES:
                raise Refused("附件太大，没收下来。")
            return body
        if data.get("url"):
            return await self.download(data["url"])
        if kind == "video":
            if message_id is None:
                raise Refused("这段视频没有能下载的地址。")
            got = await self.call("get_msg", {"message_id": int(message_id)})
            fresh = next((p["data"] for p in got["message"] if p["type"] == "video" and p["data"]["file"] == data["file"]), {})
            if not fresh.get("url"):
                raise Refused("这段视频没有能下载的地址。")
            return await self.download(fresh["url"])
        if kind == "file" and self.chat.rooms[where]["place"]["kind"] == "私聊":
            got = await self.call("get_private_file_url", {"user_id": int(self.chat.rooms[where]["target"]),
                                  "file_id": data["file_id"], "file_hash": data.get("file_hash", "")})
        elif kind == "file":
            got = await self.call("get_group_file_url", self.target(where) | {"file_id": data["file_id"]}
                                  | ({"busid": data["busid"]} if "busid" in data else {}))
        else:
            got = await self.call("get_image", {"file": data["file"]})
        return await self.download(got["url"])

    async def download(self, url):
        address = urlsplit(url)
        if address.scheme == "http" and any(address.hostname == host or (address.hostname or "").endswith("." + host)
                                            for host in ("qq.com", "qq.com.cn", "qpic.cn", "qlogo.cn", "gtimg.cn")):
            url = address._replace(scheme="https").geturl()
        return await self.chat.media.download(url)

    async def history(self, where):
        room = self.chat.rooms[where]
        group = room["place"]["kind"] == "群"
        got = await self.call("get_group_msg_history" if group else "get_friend_msg_history",
                              {"group_id" if group else "user_id": int(room["target"]), "count": config.CHAT_CATCHUP})
        messages = sorted(got["messages"], key=lambda event: event["time"])
        since = room.get("last", self.chat.clock.now() - config.UNREAD_SECONDS)
        if len(messages) == config.CHAT_CATCHUP and messages[0]["time"] > since:
            self.chat.gap(where, since, messages[0]["time"])
        for event in (m for m in messages if m["time"] >= since):  # 断开以前的，那时候就收过了
            await self.message(event | {"message_type": "group" if group else "private",
                                        "group_id" if group else "target_id": int(room["target"])})

    def target(self, where):
        room = self.chat.rooms[where]
        return {"group_id" if room["place"]["kind"] == "群" else "user_id": int(room["target"])}

    async def typing(self, where):
        if self.chat.rooms[where]["place"]["kind"] == "私聊" and self.online:
            await self.call("set_input_status", self.target(where) | {"event_type": 1})

    async def send(self, where, kind, value, reply, at, nonce):
        if not self.online or self.frozen:
            raise Refused("QQ 现在没连着。")
        if kind in ("image", "sticker") and value.suffix == ".mp4":
            kind = "video"
        if kind == "text" and len(value) > 3000:
            ids = []
            for n, text in enumerate(sentences(value, 3000)):
                ids.extend(await self.send(where, kind, text, reply if n == 0 else "", at, f"{nonce}:{n}"))
            return ids
        target = self.target(where)
        group = "group_id" in target
        if kind == "file":
            await self.call("upload_group_file" if group else "upload_private_file", target | {
                "file": "base64://" + base64.b64encode(value.read_bytes()).decode(), "name": self.chat.media.name(value)})
            return []
        if kind == "text":
            segments, offset = [], 0
            pattern = r"@(" + "|".join(re.escape(n) for n in sorted(at, key=len, reverse=True)) + r")(?![\w])"
            for match in re.finditer(pattern, value) if at else ():
                if match.start() > offset:
                    segments.append({"type": "text", "data": {"text": value[offset:match.start()]}})
                segments.append({"type": "at", "data": {"qq": at[match[1]]}})
                offset = match.end()
            if offset < len(value):
                segments.append({"type": "text", "data": {"text": value[offset:]}})
        else:
            segments = [{"type": "record" if kind == "voice" else "video" if kind == "video" else "image",
                         "data": {"file": "base64://" + base64.b64encode(value.read_bytes()).decode()}}]
            if kind == "sticker":
                segments[0]["data"].update(subType=config.CHAT_QQ_STICKER, summary="[表情]")
        if reply:
            segments.insert(0, {"type": "reply", "data": {"id": reply}})
        got = await self.call("send_group_msg" if group else "send_private_msg", target | {"message": segments})
        return [str(got["message_id"])]

    async def retract(self, where, id):
        await self.call("delete_msg", {"message_id": int(id)})

    async def reaction(self, where, id, text):
        if "group_id" not in self.target(where):
            raise Refused("QQ 私聊不能加表情回应。")
        names = {name: id for id, name in FACES.items()}
        bare = text.strip("[]").replace("️", "")
        if bare not in names and len(bare) != 1:
            raise Refused("QQ 没认出这个表情。")
        emoji = names[bare] if bare in names else str(ord(bare))
        await self.chat.public(where, text, lambda: self.call("set_msg_emoji_like", {"message_id": int(id), "emoji_id": emoji}))

    async def profile(self, where, user):
        text = await self.person(where, user)
        data = await self.download(config.CHAT_QQ_AVATAR.format(user=int(user)))
        return Outcome(text, images=(self.chat.media.pictures.add(data),), outside=True)

    def register(self, hands):
        Qzone(self).register(hands)
        hands.register(Tool("qq_poke", "戳一戳。", {"where": "窗口编号", "user": "戳谁"},
                            self.poke, ("where", "user"), slow=True, sends=True, lane="chat"))
        hands.register(Tool("qq_status", "改在线状态。", {"state": {"type": "string", "enum": ["在线", "睡觉"]}},
                            self.change_status, ("state",), sends=True))
        where, source = {"where": "窗口编号"}, {"source": "图在哪一条，或者哪件作品"}
        for tool in (
            Tool("qq_notices", "看群公告。", where, self.notices, ("where",), awaited=True),
            Tool("qq_notice", "发一条群公告。", where | {"text": "公告的原话"}, self.notice, ("where", "text"), sends=True),
            Tool("qq_files", "看群文件里有什么。", where, self.group_files, ("where",), awaited=True),
            Tool("qq_download", "下载一个群文件。", where | {"name": "文件名"}, self.group_download, ("where", "name"), slow=True),
            Tool("qq_photos", "看群相册里最近的图。", where | {"album": "相册名，不写就看第一个"}, self.photos, ("where",), awaited=True),
            Tool("qq_album", "把图传进群相册。", where | source | {"album": "相册名，不写就传第一个"}, self.album,
                 ("where", "source"), slow=True, sends=True),
            Tool("qq_card", "改自己在这个群的名片。", where | {"card": "新名片"}, self.card, ("where", "card"), sends=True),
            Tool("qq_sign", "改自己的签名。", {"sign": "新签名"}, self.sign, ("sign",), sends=True),
            Tool("qq_avatar", "换头像。", source | APPROVED, self.avatar, ("source",), sends=True),
            Tool("qq_requests", "看谁想加好友、谁拉我进群。", {}, self.requests, awaited=True),
            Tool("qq_answer", "答应或者回绝一个申请。", {"request": "申请编号", "yes": {"type": "boolean"}} | APPROVED,
                 self.answer, ("request", "yes"), sends=True),
            Tool("qq_leave", "退出一个群。", where | APPROVED, self.leave, ("where",), sends=True),
        ):
            hands.register(tool)

    async def poke(self, call, args):
        target = self.target(args["where"])
        action = "group_poke" if "group_id" in target else "friend_poke"
        return await self.chat.attempt(self.chat.public(args["where"], "戳一戳", lambda: self.call(
            action, target | {"user_id": int(args["user"])})))

    async def change_status(self, call, args):
        async def change():
            async with self.chat.presences[self.name]:
                self.chat.store.put("qq_presence", args["state"])
                await self.presence(self.chat.sleeping)
        return await self.chat.attempt(self.chat.public("", args["state"], change))

    async def presence(self, sleeping):
        state = "睡觉" if sleeping else self.chat.store.get("qq_presence", "在线")
        await self.call("set_online_status", config.CHAT_QQ_STATUS[state])

    async def notices(self, call, args):
        got = await self.call("_get_group_notice", self.target(args["where"]))
        return Outcome("群公告：\n" + "\n".join(n["message"]["text"] for n in got) if got else "没有群公告。", outside=True)

    async def notice(self, call, args):
        return await self.chat.attempt(self.chat.public(args["where"], args["text"], lambda: self.call(
            "_send_group_notice", self.target(args["where"]) | {"content": args["text"], "confirm_required": 0})),
            done="公告发了。")

    async def _files(self, where):
        """群文件，连文件夹里的。"""
        top = await self.call("get_group_root_files", self.target(where))
        files = top["files"]
        for folder in top["folders"]:
            files += (await self.call("get_group_files_by_folder",
                                      self.target(where) | {"folder_id": folder["folder_id"]}))["files"]
        return files

    async def group_files(self, call, args):
        files = await self._files(args["where"])
        return Outcome("群文件：\n" + "\n".join(f"{f['file_name']}（{f['uploader_name']}传的）" for f in files)
                       if files else "没有群文件。", outside=True)

    async def group_download(self, call, args):
        file = next((f for f in await self._files(args["where"]) if f["file_name"] == args["name"]), None)
        if not file:
            return Outcome(f"群文件里没找到{args['name']}。", "failed")
        got = await self.call("get_group_file_url", self.target(args["where"]) | {"file_id": file["file_id"], "busid": file["busid"]})
        path = self.chat.media.keep(await self.download(got["url"]), args["name"])
        return Outcome(f"把群文件{args['name']}下好了。", works=(Work(path, args["name"]),))

    def picture(self, call, args):
        """挑中的那张图，写成 QQ 收的样子。"""
        source = args["source"]
        file = call.works[source]["file"] if source in call.works else next(iter(call.items[source].images), "")
        if not file:
            raise Refused("那条里没有图。")
        return file, "base64://" + base64.b64encode((self.chat.media.files / file).read_bytes()).decode()

    async def shown(self, file):
        """要挂出去给人看的图，先查私事。"""
        permission = await self.chat.media.check(self.chat.private, "image", self.chat.media.files / file)
        if not permission.allowed:
            raise Withheld(f"{permission.reason}，没说出去。")

    async def _album(self, args):
        albums = await self.call("get_group_album_list", self.target(args["where"]))
        for album in albums:
            if args.get("album") in (None, album["name"]):
                return album
        raise Refused("没有这个相册。有的是：" + "、".join(a["name"] for a in albums))

    async def photos(self, call, args):
        album = await self._album(args)
        got = await self.call("get_group_album_media_list", self.target(args["where"]) | {"album_id": album["id"]})
        urls = [m["image"]["defaultUrl"]["url"] for m in got["mediaList"]
                if m.get("image") and m["image"].get("defaultUrl") and m["image"]["defaultUrl"].get("url")][:config.PICTURES_AT_ONCE]
        files = [self.chat.media.pictures.add(await self.download(url)) for url in urls]
        return Outcome(f"群相册「{album['name']}」：", images=tuple(files), outside=True)

    async def album(self, call, args):
        async def upload():
            file, data = self.picture(call, args)
            target = self.target(args["where"])
            album = await self._album(args)
            await self.shown(file)
            await self.call("upload_image_to_qun_album", target | {"album_id": album["id"], "album_name": album["name"], "file": data})
        return await self.chat.attempt(upload(), done="传进群相册了。")

    async def card(self, call, args):
        return await self.chat.attempt(self.chat.public(args["where"], args["card"], lambda: self.call(
            "set_group_card", self.target(args["where"]) | {"user_id": int(self.self_id), "card": args["card"]})), done="名片改了。")

    async def sign(self, call, args):
        return await self.chat.attempt(self.chat.public("", args["sign"], lambda: self.call(
            "set_qq_profile", {"personal_note": args["sign"]})), done="签名改了。")

    async def avatar(self, call, args):
        async def change():
            file, data = self.picture(call, args)
            await self.shown(file)
            await self.call("set_qq_avatar", {"file": data})
        return await self.chat.attempt(change(), done="头像换了。")

    async def requests(self, call, args):
        asked = self.chat.store.get("qq_requests", {})
        return Outcome("\n".join(r["about"] for r in asked.values()) or "没有人申请。",
                       note="\n".join(f"{id}：{r['about']}" for id, r in asked.items()), outside=True)

    async def answer(self, call, args):
        asked = self.chat.store.get("qq_requests", {})
        one = asked.pop(args["request"])
        got = await self.chat.attempt(self.call(one["action"], one["params"] | {"approve": args["yes"]}),
                                      done=f"{'答应' if args['yes'] else '回绝'}了：{one['about']}")
        if got.state == "done":
            self.chat.store.put("qq_requests", asked)
        return got

    async def leave(self, call, args):
        return await self.chat.attempt(self.call("set_group_leave", self.target(args["where"])), done="退群了。")

    async def close(self):
        if self.ws is not None:
            await self.ws.close()
