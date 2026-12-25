"""用假的 OneBot 服务（SnowLuma 那边）验证 QQ 私信接入。"""

import asyncio
import base64
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from websockets.asyncio.server import serve

from dfy import config, hear, his_files
from dfy.clock import SimClock
from dfy.groups import VOICE_NOTE
from dfy.inbox import Inbox
from dfy.outbox import SendError
from dfy.qq_im import QQIM

HIM, ME = 42, 99
NOW = datetime(2026, 11, 3, tzinfo=timezone.utc)


class NapCat:
    def __init__(self):
        self.clients = []
        self.ready = threading.Event()
        self.calls = []
        self.responses = {"get_login_info": {"user_id": ME}, "get_friend_msg_history": {"messages": []}}
        self.fail = set()
        self.slow = {}  # 这个接口过多少秒才回
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        assert self.ready.wait(5)

    def run(self):
        asyncio.run(self.main())

    async def main(self):
        self.loop = asyncio.get_running_loop()
        self.stop = asyncio.Event()

        def authorize(connection, request):
            if request.headers.get("Authorization") != "Bearer secret":
                return connection.respond(401, "错误的令牌")

        async def handler(ws):
            self.ws = ws
            async for raw in ws:
                call = json.loads(raw)
                self.calls.append(call)
                await asyncio.sleep(self.slow.get(call["action"], 0))
                failed = call["action"] in self.fail
                data = self.responses.get(call["action"], {})  # 也可以是函数：按这次的参数作答
                await ws.send(json.dumps({"echo": call["echo"], "status": "failed" if failed else "ok",
                                          "retcode": 1 if failed else 0, "message": "失败",
                                          "data": data(call["params"]) if callable(data) else data}))

        async with serve(handler, "127.0.0.1", 0, process_request=authorize) as server:
            self.url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            self.ready.set()
            await self.stop.wait()

    def push(self, event):
        asyncio.run_coroutine_threadsafe(self.ws.send(json.dumps(event)), self.loop).result(5)

    def start_client(self, client, *args, **kwargs):
        self.clients.append(client)
        client.start(*args, **kwargs)

    def close(self):
        for client in self.clients:
            client.stop()
        self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(5)


@pytest.fixture
def napcat():
    server = NapCat()
    yield server
    server.close()


def message(mid, segments, timestamp=None, user=HIM, **extra):
    return {"post_type": "message", "message_type": "private", "user_id": user, "message_id": mid,
            "time": int(NOW.timestamp()) if timestamp is None else timestamp,
            "sender": {"nickname": "他"}, "message": segments, **extra}


def seg(kind, **data):
    return {"type": kind, "data": data}


def start(server, tmp_path, after=None, known=frozenset(), token="secret"):
    inbox = Inbox()
    clock = SimClock(NOW)
    client = QQIM(server.url, token, HIM, inbox, clock, tmp_path)
    server.start_client(client, after, known)
    return client, inbox


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    assert predicate()


def arrivals(inbox, count):
    wait_for(lambda: len(inbox._items) >= count)
    return inbox.take(NOW)


def test_text_face_at(napcat, tmp_path):
    napcat.responses["fetch_sys_faces"] = {"packs": [{"pack_name": "小黄脸", "emojis": [{"q_sid": "1", "q_des": "/微笑"}]}]}
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(1, [seg("text", text="你好"), seg("face", id="1"),
                            seg("face", id="2"), seg("at", name="宁", qq="99")]))
    item = arrivals(inbox, 1)[0]
    assert (item.text, item.platform_id, item.app) == ("你好[微笑][QQ表情]@宁", "qq:1", "qq")


def test_images(napcat, tmp_path, monkeypatch):
    downloaded = []
    async def download(url):
        downloaded.append(url)
        return b"\x89PNG\r\n\x1a\nimage"
    monkeypatch.setattr("dfy.qq_im.download_image", download)
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    url = "https://multimedia.nt.qq.com.cn/image"
    napcat.push(message(1, [seg("image", url=url), seg("image", url="https://example.com/a")]))
    item = arrivals(inbox, 1)[0]
    assert downloaded == [url] and len(item.images) == 2
    assert (tmp_path / item.images[0]["file"]).is_file() and "dir" not in item.images[0]  # 他私信发的存在根下、长期留
    assert "error" in item.images[1]
    assert "https://example.com" in item.images[1]["error"]  # 被拒的域名记下来，换了新图床一眼看得到
    others = ["https://gchat.qpic.cn/gchatpic_new/a", "https://gxh.vip.qq.com/club/item/a"]
    napcat.push(message(2, [seg("image", url=u) for u in others]))
    assert all("file" in x for x in arrivals(inbox, 1)[0].images) and downloaded[1:] == others
    # 群里的图给的是 http：照样下，走 https
    napcat.push(message(3, [seg("image", url="http://gchat.qpic.cn/gchatpic_new/b?term=2")]))
    assert "file" in arrivals(inbox, 1)[0].images[0] and downloaded[-1] == "https://gchat.qpic.cn/gchatpic_new/b?term=2"


def test_voice(napcat, tmp_path, monkeypatch):
    napcat.responses["get_record"] = {"base64": base64.b64encode(b"wave").decode()}
    monkeypatch.setattr(hear, "transcribe", lambda path: {"text": "听见了", "seconds": 2, "cut": False})
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(1, [seg("record", file="voice.wav")]))
    item = arrivals(inbox, 1)[0]
    assert "听见了" in item.text and len(item.voices) == 1
    assert next(c for c in napcat.calls if c["action"] == "get_record")["params"] == {
        "file": "voice.wav", "out_format": "wav"}


def test_private_file_is_kept_and_private_addresses_are_refused(napcat, tmp_path, monkeypatch):
    downloaded = []

    async def download(url, limit, what):
        downloaded.append(url)
        return b"%PDF-1.4"
    monkeypatch.setattr("dfy.qq_im.download_image", download)
    urls = iter(["http://121.51.0.9:80/ftn_handler/abc?fname=", "http://192.168.1.2:80/x"])
    napcat.responses["get_private_file_url"] = lambda params: {"url": next(urls)}
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(1, [seg("file", file="报告.pdf", file_id="f1", file_size="8", file_hash="h")]))
    item = arrivals(inbox, 1)[0]
    assert item.text == "（发了一个文件「报告.pdf」）" and item.files[0]["name"] == "报告.pdf"
    assert his_files.path_of(item.files[0], tmp_path).read_bytes() == b"%PDF-1.4"
    assert next(c for c in napcat.calls if c["action"] == "get_private_file_url")["params"] == {
        "user_id": HIM, "file_id": "f1", "file_hash": "h"}
    napcat.push(message(2, [seg("file", file="b.zip", file_id="f2", file_size=str(config.RECEIVED_FILE_MAX_BYTES + 1)),
                            seg("file", file="c.txt", file_id="f3")]))
    item = arrivals(inbox, 1)[0]  # 太大的不去取；内网地址不下
    assert item.text == "（发了一个文件「b.zip」，太大了没收下）\n（发了一个文件「c.txt」，没下载下来）" and item.files == ()
    assert downloaded == ["http://121.51.0.9:80/ftn_handler/abc?fname="]


def test_reply(napcat, tmp_path):
    """引用的原文照段翻（小黄脸写名字）；引用的是哪一条带 qq: 前缀记在 reply_to。"""
    napcat.responses["fetch_sys_faces"] = {"packs": [{"pack_name": "小黄脸", "emojis": [{"q_sid": "1", "q_des": "/微笑"}]}]}
    napcat.responses["get_msg"] = {"user_id": ME, "message": [seg("text", text="旧话"), seg("face", id="1")]}
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(1, [seg("reply", id=12), seg("text", text="新话")]))
    item = arrivals(inbox, 1)[0]
    assert item.text == "新话" and item.context == "他引用了我的消息：「旧话[微笑]」"
    assert item.reply_to == "qq:12"


def test_notices_and_ignored_events(napcat, tmp_path):
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push({"post_type": "notice", "notice_type": "friend_recall", "user_id": HIM, "message_id": 8})
    napcat.push({"post_type": "notice", "notice_type": "notify", "sub_type": "poke", "user_id": HIM, "target_id": ME})
    group = message(9, [seg("text", text="群")], message_type="group")
    sent = message(10, [seg("text", text="自己")], post_type="message_sent")
    for event in (group, message(11, [seg("text", text="别人")], user=7), sent):
        napcat.push(event)
    got = arrivals(inbox, 2)
    assert [(a.kind, a.text, a.platform_id) for a in got] == [
        ("delete", "", "qq:8"), ("reaction", "他戳了戳我。", "")]
    time.sleep(0.1)
    assert inbox.take(NOW) == []


def test_catchup(napcat, tmp_path):
    timestamp = int(NOW.timestamp())
    napcat.responses["get_friend_msg_history"] = {"messages": [
        message(4, [seg("text", text="晚")], timestamp + 2), message(1, [seg("text", text="早")], timestamp - 1),
        message(2, [seg("text", text="已知")], timestamp), message(5, [], timestamp + 3),
        message(3, [seg("text", text="先")], timestamp + 1)]}
    client, inbox = start(napcat, tmp_path, NOW, frozenset({"qq:2"}))
    assert client.wait_ready(5)
    got = inbox.take(NOW)
    assert [x.text for x in got] == ["先", "晚"]
    assert [int(x.sent_at.timestamp()) for x in got] == [timestamp + 1, timestamp + 2]


def test_restart_recovers_unseen_messages_in_the_same_qq_second(awake_at, monkeypatch):
    """QQ 只给整秒；本机收到和写档都稍晚。重启后同秒的已收不重投，未收不漏。"""
    from dfy.__main__ import qq_since
    from dfy import events as ev, groups

    rig = awake_at("10:00")
    sent = rig.clock.now()
    rig.clock.wait_until(sent + timedelta(seconds=2, milliseconds=500), None)
    stamp = int(sent.timestamp())
    dm = [message(i, [seg("text", text=str(i))], timestamp=stamp) for i in (1, 2)]
    group = [group_message(i, [seg("text", text=str(i))], timestamp=stamp) for i in (3, 4)]

    async def history(action, params):
        return {"messages": group if action == "get_group_msg_history" else dm}

    def client():
        im = QQIM("ws://unused", "secret", HIM, rig.inbox, rig.clock, groups=rig.groups, channels=frozenset({GROUP}))
        im._call, im._named, im._titles = history, {GROUP: ["她"]}, {GROUP: "群"}
        return im

    first = client()
    asyncio.run(first._event(dm[0]))
    asyncio.run(first._event(group[0]))
    rig.awake.cell.receive(rig.clock.now())
    rig.awake.rec(ev.GROUP_IN, groups.payload(rig.groups.take(rig.clock.now())[0]))
    # 晚到的旧消息和刚才那条的撤回通知都不应改变发送时间起点。
    late = (sent - timedelta(seconds=1)).isoformat()
    rig.log.append(rig.clock.now(), ev.MESSAGE_IN, {"platform_id": "qq:8", "sent_at": late})
    rig.log.append(rig.clock.now(), ev.GROUP_IN, {"channel": f"qq:{GROUP}", "platform_id": "qq:9", "sent_at": late})
    run = rig.events(ev.MESSAGE_IN)[0]
    rig.log.append(rig.clock.now(), ev.MESSAGE_IN, {"platform_id": "qq:1", "retracts": run.seq})
    after, known, group_after = qq_since(rig.log)
    assert after == group_after[GROUP] == sent
    again = client()
    monkeypatch.setattr(threading.Thread, "start", lambda self: None)
    again.start(after, known, group_after)
    asyncio.run(again._catch_up())
    asyncio.run(again._catch_up_group(GROUP))
    assert [m.platform_id for m in rig.inbox.take(rig.clock.now())] == ["qq:2"]
    assert [m.platform_id for m in rig.groups.take(rig.clock.now())] == ["qq:4"]


def test_send(napcat, tmp_path):
    client, _ = start(napcat, tmp_path)
    assert client.wait_ready(5)
    client.send("你好")
    assert next(c for c in napcat.calls if c["action"] == "send_private_msg")["params"] == {
        "user_id": HIM, "message": [seg("text", text="你好")]}
    napcat.fail.add("send_private_msg")
    with pytest.raises(SendError, match="QQ 发送失败：失败"):
        client.send("失败")
    with pytest.raises(SendError, match="这个群不在它能说话的群里"):
        client.send("群", to="qq:1")
    disconnected = QQIM(napcat.url, "secret", HIM, Inbox(), SimClock(NOW), tmp_path)
    with pytest.raises(SendError, match="QQ 没连上"):
        disconnected.send("你好")


def test_send_gives_back_ids_and_unsend_deletes_them(napcat, tmp_path, monkeypatch):
    """发出去交回那几条的编号（撤回用，长的切成几条）；撤回逐条 delete_msg，QQ 不让撤照实抛。"""
    ids = iter([11, 12])
    napcat.responses["send_private_msg"] = lambda params: {"message_id": next(ids)}
    monkeypatch.setattr("dfy.qq_im.config.QQ_MESSAGE_LIMIT", 3)
    client, _ = start(napcat, tmp_path)
    assert client.wait_ready(5)
    assert client.send("一二三四五") == ["qq:11", "qq:12"]
    client.unsend(["qq:11", "qq:12"])
    assert [c["params"] for c in napcat.calls if c["action"] == "delete_msg"] == [{"message_id": 11}, {"message_id": 12}]
    napcat.fail.add("delete_msg")
    with pytest.raises(SendError, match="QQ 撤回失败：失败"):
        client.unsend(["qq:13"])


def test_status_follows_her_sleep_and_is_set_again_on_connect(napcat, tmp_path):
    """睡着挂「睡觉中」、醒着挂在线（set_online_status）；没连上时说的，连上时照它挂。"""
    client = QQIM(napcat.url, "secret", HIM, Inbox(), SimClock(NOW), tmp_path)
    client.status(True)  # 还没连上：记着，连上时挂
    napcat.start_client(client)
    assert client.wait_ready(5)
    client.status(False)
    wait_for(lambda: len([c for c in napcat.calls if c["action"] == "set_online_status"]) >= 2)
    assert [c["params"] for c in napcat.calls if c["action"] == "set_online_status"] == [
        {"status": 10, "ext_status": 1016}, {"status": 10, "ext_status": 0}]


def test_typing(napcat, tmp_path):
    client, _ = start(napcat, tmp_path)
    assert client.wait_ready(5)
    client.typing(True)
    wait_for(lambda: any(c["action"] == "set_input_status" for c in napcat.calls))
    assert next(c for c in napcat.calls if c["action"] == "set_input_status")["params"] == {
        "user_id": HIM, "event_type": 1}
    client.typing(False)


def test_bad_token(napcat, tmp_path):
    client, _ = start(napcat, tmp_path, token="wrong")
    assert not client.wait_ready(0.5)
    assert not client.connected


GROUP = 500


def start_groups(server, tmp_path, group_after=None):
    from dfy.groups import GroupBox

    server.responses |= {"get_group_info": {"group_name": "四号群"},
                         "get_group_member_info": {"card": "霖"}}
    box = GroupBox()
    client = QQIM(server.url, "secret", HIM, Inbox(), SimClock(NOW), tmp_path, groups=box,
                  channels=frozenset({GROUP}))
    server.start_client(client, group_after=group_after)
    assert client.wait_ready(5)
    return client, box


def group_message(mid, segments, user=7, group=GROUP, timestamp=None, card="小明"):
    return message(mid, segments, timestamp, user=user, message_type="group", group_id=group,
                   sender={"nickname": "昵称", "card": card})


def landed(box, count):
    wait_for(lambda: len(box._items) >= count)
    return box.take(NOW)


def test_group_messages_land_in_the_group_box(napcat, tmp_path):
    """白名单里的群：群名、说话人的群名片、他是不是他、@ 了它、叫了它的名字；别的群、它自己说的不收。"""
    client, box = start_groups(napcat, tmp_path)
    napcat.push(group_message(1, [seg("text", text="外面的群")], group=999))
    napcat.push(group_message(2, [seg("text", text="我自己")], user=ME))
    napcat.push(group_message(3, [seg("at", qq=str(ME)), seg("text", text=" 在吗")]))
    napcat.push(group_message(4, [seg("text", text="霖今天来了吗"), seg("image", url="x"), seg("record", file="a")],
                              user=HIM, card="小圆"))
    got = landed(box, 2)
    assert [(a.channel, a.channel_name, a.platform_id, a.author_id, a.author, a.him, a.at_me, a.called, a.me)
            for a in got] == [("qq:500", "四号群", "qq:3", "qq:7", "小明", False, True, False, "霖"),
                              ("qq:500", "四号群", "qq:4", "qq:42", "小圆", True, False, True, "霖")]
    assert got[0].text == "@霖 在吗"  # @ 换成名字（@ 段只带号码）
    assert got[1].text == "霖今天来了吗\n（发了1张图片）\n" + VOICE_NOTE  # 图没下载下来也算一张；语音没转成文字
    assert got[1].voices == ({"file": "a"},)  # 只记怎么取，想听再取（「群·听」）
    assert not any(c["action"] == "get_record" for c in napcat.calls)


def test_group_keeps_text_when_a_segment_or_media_is_bad(napcat, tmp_path, monkeypatch):
    async def broken_media(*args):
        raise ValueError("图坏了")

    client, box = start_groups(napcat, tmp_path)
    monkeypatch.setattr(client, "_images", broken_media)
    napcat.push(group_message(31, ["坏段", seg("text", text="正文还在"), seg("record"), seg("image", url="x")]))

    [arrived] = landed(box, 1)
    assert "正文还在" in arrived.text and "没收成" in arrived.text
    assert arrived.voices == () and arrived.platform_id == "qq:31"


def test_group_deduplicates_only_after_delivery(napcat, tmp_path, monkeypatch):
    client, box = start_groups(napcat, tmp_path)
    deliver = box.deliver
    attempts = []

    def first_fails(item):
        attempts.append(item)
        if len(attempts) == 1:
            raise ValueError("第一次投递失败")
        deliver(item)

    monkeypatch.setattr(box, "deliver", first_fails)
    message = group_message(32, [seg("text", text="同一条")])
    napcat.push(message)
    wait_for(lambda: bool(attempts))
    assert "qq:32" not in client._got
    napcat.push(message)
    assert landed(box, 1)[0].text == "同一条"


def test_group_voice_lands_as_plain_text(napcat, tmp_path):
    """群里的语音：QQ 转好的字当普通文字递，叫了她的名字照样算；没转成写发了一条语音。怎么取照记，「群·听」还能用。"""
    napcat.responses["fetch_ptt_text"] = lambda p: {"text": "霖在不在"} if p["message_id"] == 4 else None
    _, box = start_groups(napcat, tmp_path)
    napcat.push(group_message(4, [seg("record", file="a.amr")]))
    napcat.push(group_message(5, [seg("record", file="b.amr")]))
    got = landed(box, 2)
    assert [(a.text, a.called, a.voices) for a in got] == [
        ("霖在不在", True, ({"file": "a.amr"},)), (VOICE_NOTE, False, ({"file": "b.amr"},))]
    assert not any(c["action"] == "get_record" for c in napcat.calls)


def test_group_voice_is_heard_only_when_asked(napcat, tmp_path, monkeypatch):
    """「群·听」：当场把那条语音取下来，照私信的听写交给耳朵（这里是本地听写的替身）；没连上照实说。"""
    napcat.responses["get_record"] = {"base64": base64.b64encode(b"wave").decode()}
    monkeypatch.setattr(hear, "transcribe", lambda path: {"text": "大家好", "seconds": 2, "cut": False})
    client, box = start_groups(napcat, tmp_path)
    got = client.hear_group(f"qq:{GROUP}", "qq:4", {"file": "a.amr"})
    assert got["text"] == "（发了一条2秒的语音，听写出来是：「大家好」）"
    assert got["voice"]["file"].endswith(".wav") and got["voice"]["heard_by"] == "whisper"
    assert next(c for c in napcat.calls if c["action"] == "get_record")["params"] == {
        "file": "a.amr", "out_format": "wav"}
    gone = QQIM(napcat.url, "secret", HIM, Inbox(), SimClock(NOW), tmp_path,
                groups=box, channels=frozenset({GROUP}))
    with pytest.raises(SendError, match="QQ 没连上"):
        gone.hear_group(f"qq:{GROUP}", "qq:4", {"file": "a.amr"})
    time.sleep(0.1)
    assert box.take(NOW) == []
    # 没下载下来、没听成：交回 error（为什么），不交回听成的那句；下载下来了的另带 voice（花了的钱在里面）
    napcat.responses["get_record"] = {"base64": "不是 base64"}
    assert client.hear_group(f"qq:{GROUP}", "qq:4", {"file": "a.amr"}) == {"error": "没下载下来"}
    napcat.responses["get_record"] = {"base64": base64.b64encode(b"wave2").decode()}

    def deaf(path, ear):
        raise hear.HearError("听写没跑起来", 0.002)

    monkeypatch.setattr(hear, "hear", deaf)
    got = client.hear_group(f"qq:{GROUP}", "qq:4", {"file": "a.amr"})
    assert got["error"] == "没听成：听写没跑起来" and "text" not in got and got["voice"]["cost"] == 0.002


def test_old_group_cannot_fetch_voices_or_retract_after_removal(napcat, tmp_path):
    client, _ = start_groups(napcat, tmp_path)
    with pytest.raises(SendError, match="这个群不在"):
        client.hear_group("qq:999", "qq:4", {"file": "a.amr"})
    with pytest.raises(SendError, match="这个群不在"):
        client.unsend(["qq:4"], channel="qq:999")
    assert not any(c["action"] in ("get_record", "delete_msg") for c in napcat.calls)
    client.unsend(["qq:5"], channel=f"qq:{GROUP}")
    assert [c["params"] for c in napcat.calls if c["action"] == "delete_msg"] == [{"message_id": 5}]


def test_group_reply_to_it_and_recall(napcat, tmp_path):
    napcat.responses["get_msg"] = {"user_id": ME, "message": [seg("text", text="我说的")], "sender": {}}
    client, box = start_groups(napcat, tmp_path)
    napcat.push(group_message(5, [seg("reply", id="9"), seg("text", text="对")]))
    napcat.push({"post_type": "notice", "notice_type": "group_recall", "group_id": GROUP, "user_id": ME,
                 "message_id": 6})  # 它自己撤的不算
    napcat.push({"post_type": "notice", "notice_type": "group_recall", "group_id": GROUP, "user_id": 7,
                 "message_id": 5})
    reply, gone = landed(box, 2)
    assert (reply.context, reply.reply_to_me, reply.text, reply.reply_to) == ("引用了我的消息：「我说的」", True, "对", "qq:9")
    assert (gone.kind, gone.platform_id, gone.author_id) == ("delete", "qq:5", "qq:7")


def test_group_called_matches_underscore_prefix(napcat, tmp_path):
    """QQ 群名片带 _ 后缀时（如 小雨点_rain），群里叫「小雨点老师」也算 called。"""
    client, box = start_groups(napcat, tmp_path)
    napcat.responses["get_group_member_info"] = {"card": "小雨点_rain"}
    napcat.push(group_message(15, [seg("text", text="小雨点老师今天咋样")]))
    [got] = landed(box, 1)
    assert got.called and not got.at_me and got.me == "小雨点_rain"


def test_group_poke(napcat, tmp_path):
    """群里有人戳它（谁都算）进群信箱，记成 poke；戳别人的、它自己戳的、别的群的不收。"""
    client, box = start_groups(napcat, tmp_path)
    poke = {"post_type": "notice", "notice_type": "notify", "sub_type": "poke", "group_id": GROUP}
    napcat.push(poke | {"user_id": 7, "target_id": 8})
    napcat.push(poke | {"user_id": ME, "target_id": ME})
    napcat.push(poke | {"user_id": 7, "target_id": ME, "group_id": 999})
    napcat.push(poke | {"user_id": HIM, "target_id": ME})
    [got] = landed(box, 1)
    assert (got.kind, got.channel, got.author_id, got.author, got.him, got.me) == (
        "poke", "qq:500", "qq:42", "霖", True, "霖")  # 名字取群名片（假接口都回「霖」）
    time.sleep(0.1)
    assert box.take(NOW) == []


def test_group_catch_up_says_when_it_could_not_reach_back(napcat, tmp_path, monkeypatch):
    """记过的群从记下的时间往后补，带原本的发送时间；整批都是新的（翻满了），先说中间漏了。"""
    monkeypatch.setattr("dfy.config.QQ_CATCHUP_COUNT", 2)
    t = int(NOW.timestamp())
    napcat.responses["get_group_msg_history"] = {"messages": [
        group_message(12, [seg("text", text="二")], timestamp=t + 2),
        group_message(11, [seg("text", text="一")], timestamp=t + 1)]}
    client, box = start_groups(napcat, tmp_path, group_after={GROUP: NOW, 999: NOW})
    got = box.take(NOW)
    assert [a.kind for a in got] == ["gap", "message", "message"]
    assert [a.text for a in got[1:]] == ["一", "二"] and got[1].sent_at.timestamp() == t + 1
    assert [c["params"]["group_id"] for c in napcat.calls if c["action"] == "get_group_msg_history"] == [GROUP]


def test_her_words_turn_into_segments():
    """@名字 发成 @ 段（后面她写的空格照留，SnowLuma 不补）；方括号不再换成小黄脸（12-05 撤了清单），照字发。"""
    from dfy.qq_im import segments
    assert segments("你好[微笑]，@小明 在吗@小", {"小明": "7"}) == [
        seg("text", text="你好[微笑]，"), seg("at", qq="7"), seg("text", text=" 在吗@小")]
    # @ 后面的名字整段对上才算（@小明明 不是 @小明），和认人、Discord 是同一个认法（dfy/groups.py 的 at_pattern）
    assert segments("@小明明 在 @小明", {"小明": "7"}) == [seg("text", text="@小明明 在 "), seg("at", qq="7")]
    assert segments("没有表情") == [seg("text", text="没有表情")]


def test_a_reply_goes_in_front_of_the_first_message(napcat, tmp_path, monkeypatch):
    """回某一条：第一条前面插 reply 段，切开的后几条不挂；私信、群里一样。"""
    monkeypatch.setattr(config, "QQ_MESSAGE_LIMIT", 2)
    client, _ = start_groups(napcat, tmp_path)
    client.send("好的呀", reply="qq:5")
    client.send("对", to=f"qq:{GROUP}", reply="qq:9")
    sent = [c["params"]["message"] for c in napcat.calls if c["action"] in ("send_private_msg", "send_group_msg")]
    assert sent == [[seg("reply", id="5"), seg("text", text="好的")], [seg("text", text="呀")],
                    [seg("reply", id="9"), seg("text", text="对")]]


def test_mentions_in_the_group(napcat, tmp_path):
    """群里 @ 人：@名字 发成 @ 段（号码不带前缀），后面那个空格去掉。"""
    client, _ = start_groups(napcat, tmp_path)
    client.send("@小明 你好", to=f"qq:{GROUP}", at={"小明": "qq:7"})
    assert next(c for c in napcat.calls if c["action"] == "send_group_msg")["params"]["message"] == [
        seg("at", qq="7"), seg("text", text=" 你好")]


def test_reaction_in_the_group(napcat, tmp_path):
    """群里回应：set_msg_emoji_like，小黄脸交编号，单个 Unicode 表情交码点；私信不行（SnowLuma 写死了）。"""
    napcat.responses["fetch_sys_faces"] = {"packs": [{"pack_name": "小黄脸", "emojis": [{"q_sid": "76", "q_des": "/赞"}]}]}
    client, _ = start_groups(napcat, tmp_path)
    client.react("qq:5", "[赞]", channel=f"qq:{GROUP}")
    client.react("qq:6", "👍️", channel=f"qq:{GROUP}")  # 带变体选择符的也认
    assert [c["params"] for c in napcat.calls if c["action"] == "set_msg_emoji_like"] == [
        {"message_id": 5, "emoji_id": "76"}, {"message_id": 6, "emoji_id": "128077"}]
    with pytest.raises(SendError, match="认不出"):
        client.react("qq:7", "不存在的表情", channel=f"qq:{GROUP}")
    with pytest.raises(SendError, match="私聊"):
        client.react("qq:8", "👍")
    with pytest.raises(SendError, match="这个群不在"):
        client.react("qq:9", "👍", channel="qq:999")


def test_say_in_goes_to_the_group(napcat, tmp_path):
    client, _ = start_groups(napcat, tmp_path)
    client.send("大家好", to="qq:500")
    assert next(c for c in napcat.calls if c["action"] == "send_group_msg")["params"] == {
        "group_id": GROUP, "message": [seg("text", text="大家好")]}
    with pytest.raises(SendError, match="这个群不在它能说话的群里"):
        client.send("大家好", to="qq:999")


def test_download_reads_the_whole_image():
    """图比一段缓冲大也读全（11-03 他在 QQ 上发的 GIF 只存下了前 16KB，没看成）。"""
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from dfy.qq_im import download_image

    body = b"GIF89a" + bytes(200_000)

    async def handler(request):
        response = web.StreamResponse()
        await response.prepare(request)
        for i in range(0, len(body), 8192):
            await response.write(body[i:i + 8192])
        return response

    async def fetch():
        app = web.Application()
        app.router.add_get("/", handler)
        async with TestServer(app) as server:
            return await download_image(str(server.make_url("/")))

    assert asyncio.run(fetch()) == body


def test_a_file_or_picture_may_take_longer_than_a_message(napcat, tmp_path, monkeypatch):
    """带着字节的（文件、图、语音）传得比一句话慢是常事（11-05 实测 4.2MB 约 25 秒；11-27 线上往群里发图常过 15 秒），
    不算超时；只有字的时限照旧。"""
    client, _ = start_groups(napcat, tmp_path)[:2]
    assert client.wait_ready(5)
    monkeypatch.setattr("dfy.config.QQ_SEND_TIMEOUT_SECONDS", 0.05)
    napcat.slow = {"upload_private_file": 0.2, "send_private_msg": 0.2, "send_group_msg": 0.2}
    file = {"id": None, "file": "a/b.txt", "data": b"abc", "type": "text/plain", "name": "b.txt", "send_as": "file"}
    picture = {"id": 3, "file": "c.png", "data": b"png", "type": "image/png"}
    client.send("（发了一个文件：b）", file)
    client.send("（发了一张图：c）", picture, to=f"qq:{GROUP}")
    with pytest.raises(SendError, match="超时"):
        client.send("你好")


def test_send_file_and_voice(napcat, tmp_path):
    """send_studio_file 发的：文件走 upload_*，语音是 record 段；私信、群各一遍。"""
    client, _ = start_groups(napcat, tmp_path)[:2]
    assert client.wait_ready(5)
    content = "base64://" + base64.b64encode(b"abc").decode()
    file = {"id": None, "file": "a/b.txt", "data": b"abc", "type": "application/octet-stream", "name": "b.txt",
            "send_as": "file"}
    voice = file | {"name": "b.mp3", "send_as": "voice"}
    client.send("（发了一个文件：b）", file)
    assert next(c for c in napcat.calls if c["action"] == "upload_private_file")["params"] == {
        "user_id": HIM, "file": content, "name": "b.txt"}
    client.send("（发了一个文件：b）", file, to=f"qq:{GROUP}")
    assert next(c for c in napcat.calls if c["action"] == "upload_group_file")["params"] == {
        "group_id": GROUP, "file": content, "name": "b.txt"}
    client.send("（发了一段语音：b）", voice)
    assert next(c for c in napcat.calls if c["action"] == "send_private_msg")["params"] == {
        "user_id": HIM, "message": [seg("record", file=content)]}
    napcat.fail.add("upload_private_file")
    with pytest.raises(SendError, match="QQ 发送失败"):
        client.send("（发了一个文件：b）", file)


def test_send_image_and_sticker(napcat, tmp_path):
    """普通图只发 file；标了 sticker 的表情包在私信和群里都带 subType 与 summary（按动画表情样式发）。"""
    client, _ = start_groups(napcat, tmp_path)[:2]
    assert client.wait_ready(5)
    content = "base64://" + base64.b64encode(b"png").decode()
    picture = {"id": 1, "file": "a.png", "data": b"png", "type": "image/png"}
    sticker = picture | {"sticker": True}
    client.send("（发了一张图：a）", picture)
    client.send("（发了一个表情包：晚安）", sticker)
    client.send("（发了一张图：a）", picture, to=f"qq:{GROUP}")
    client.send("（发了一个表情包：晚安）", sticker, to=f"qq:{GROUP}")
    priv = [c["params"] for c in napcat.calls if c["action"] == "send_private_msg"]
    grp = [c["params"] for c in napcat.calls if c["action"] == "send_group_msg"]
    assert priv == [
        {"user_id": HIM, "message": [seg("image", file=content)]},
        {"user_id": HIM, "message": [seg("image", file=content, subType=config.QQ_STICKER_SUB_TYPE,
                                         summary=config.QQ_STICKER_SUMMARY)]},
    ]
    assert grp == [
        {"group_id": GROUP, "message": [seg("image", file=content)]},
        {"group_id": GROUP, "message": [seg("image", file=content, subType=config.QQ_STICKER_SUB_TYPE,
                                           summary=config.QQ_STICKER_SUMMARY)]},
    ]


def test_one_bad_event_does_not_take_the_connection_down(napcat, tmp_path):
    """一条形状意外的事件只丢它自己（11-13 复盘第 41 条）：以前整条连接断掉重连，补收时又碰到它。"""
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push({"post_type": "message", "message_type": "private", "message_id": 1})  # 连是谁发的都没有
    napcat.push(message(2, [{"type": "text"}, seg("text", text="后半句还在")]))  # 有一段没有 data
    napcat.push(message(3, [seg("text", text="你好")]))
    got = arrivals(inbox, 2)
    assert [a.text for a in got] == ["后半句还在\n（有一段内容读不出来）", "你好"]
    assert client.wait_ready(0)  # 连接没断过


def test_his_words_get_through_when_an_attachment_cannot_be_taken(napcat, tmp_path, monkeypatch):
    """图没收成（下载那一步抛了没料到的错）：他说的话照样递进去，照实说带的东西没收成。"""
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)

    async def broken(images):
        raise RuntimeError("没料到的")

    monkeypatch.setattr(client, "_images", broken)
    napcat.push(message(1, [seg("text", text="看这个"), seg("image", url="http://x/a.png", file="a.png")]))
    [a] = arrivals(inbox, 1)
    assert a.text == "看这个\n（这条里带的图、语音、文件或引用没收成）"


def test_private_catch_up_says_when_it_could_not_reach_back(napcat, tmp_path, monkeypatch):
    """私信补收翻满了一批还没接上：更早的没收到，照实说一句（11-13 复盘第 42 条；群那边一直有）。"""
    monkeypatch.setattr(config, "QQ_CATCHUP_COUNT", 2)
    timestamp = int(NOW.timestamp())
    napcat.responses["get_friend_msg_history"] = {"messages": [
        message(1, [seg("text", text="一")], timestamp + 1), message(2, [seg("text", text="二")], timestamp + 2)]}
    client, inbox = start(napcat, tmp_path, NOW)
    assert client.wait_ready(5)
    got = inbox.take(NOW)
    assert got[0].kind == "reaction" and got[0].text.startswith("（没连着的时候 QQ 上说了很多，只补上了最近 2 条")
    assert [x.text for x in got[1:]] == ["一", "二"]


# ---- 卡片：标题、简介、链接读出来 ----
# 段的样子照 OneBot 11（json / xml 段的 data.data 是一串文本），SnowLuma 真发来的样子待真机核对后换进来

from dfy.qq_im import card_text, parse  # noqa: E402

BILI_CARD = {"app": "com.tencent.miniapp_01", "prompt": "[QQ小程序]哔哩哔哩", "meta": {"detail_1": {
    "title": "哔哩哔哩", "desc": "【猫】今天也在睡觉", "icon": "https://example.com/i.png",
    "qqdocurl": "https://b23.tv/abc", "preview": "pubminishare-30161.picsz.qpic.cn/x"}}}
NEWS_CARD = {"app": "com.tencent.structmsg", "meta": {"news": {
    "title": "一篇长文", "desc": "简介" * 300, "jumpUrl": "https://example.com/post", "tag": "知乎"}}}


def test_card_reads_title_summary_and_link():
    """不按卡片种类一样样认：逐层往下找第一个标题、简介、带 url 的 http 链接；简介截到引用的长度。"""
    bili = card_text("json", {"data": json.dumps(BILI_CARD, ensure_ascii=False)})
    assert bili == "（发了一张卡片：「哔哩哔哩」【猫】今天也在睡觉 https://b23.tv/abc）"
    news = card_text("json", {"data": json.dumps(NEWS_CARD, ensure_ascii=False)})
    assert news.startswith("（发了一张卡片：「一篇长文」简介") and news.endswith(" https://example.com/post）")
    assert news.count("简介") == config.QQ_REFERENCE_CHARS // 2


def test_xml_card_is_read_without_an_xml_parser():
    """xml 卡片用正则取、再还原转义（内容不可信，不交给 XML 解析器）。"""
    xml = ('<?xml version="1.0"?><msg serviceID="1" brief="[分享]标题" url="https://example.com/a?x=1&amp;y=2">'
           '<item><title>标题 &amp; 副标题</title><summary>这是&lt;简介&gt;</summary></item></msg>')
    assert card_text("xml", {"data": xml}) == "（发了一张卡片：「标题 & 副标题」这是<简介> https://example.com/a?x=1&y=2）"


def test_card_that_says_nothing_is_told_honestly():
    assert card_text("json", {"data": "不是 JSON"}) == "（发了一张卡片，读不出内容）"
    assert card_text("json", {"data": json.dumps({"app": "x", "meta": {}})}) == "（发了一张卡片，读不出内容）"


def test_card_in_a_private_message(napcat, tmp_path):
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(1, [seg("json", data=json.dumps(BILI_CARD, ensure_ascii=False))]))
    item = arrivals(inbox, 1)[0]
    assert item.text == "（发了一张卡片：「哔哩哔哩」【猫】今天也在睡觉 https://b23.tv/abc）"
    assert "打不开" not in "".join(parse([seg("xml", data="<msg/>")]).extras)


# ---- 转发的聊天记录展开----
# get_forward_msg 交回的样子照 NapCat（messages 里一条条带 sender、message）和 OneBot 11 的 node 段，
# SnowLuma v2.4.0 真交回哪一种待真机核对后换进来

PNG = b"\x89PNG\r\n\x1a\nimage"
PIC = "https://multimedia.nt.qq.com.cn/forwarded"


def node(name, content):
    return {"sender": {"nickname": name}, "message": content}


def onebot_node(name, content):
    return {"type": "node", "data": {"nickname": name, "content": content}}


def records(**groups):
    return lambda params: {"messages": groups[params["id"]]}


@pytest.fixture
def downloads(monkeypatch):
    got = []

    async def download(url):
        got.append(url)
        return PNG

    monkeypatch.setattr("dfy.qq_im.download_image", download)
    return got


def test_forward_is_unfolded_into_context_not_his_words(napcat, tmp_path, downloads):
    """他转发的一组：正文只说转发了，逐条"名字：话"放进上下文（别人说过的不当他的新话、不进危机判断）；
    套着的缩进两格；里面的图照这条消息的图收。"""
    napcat.responses["get_forward_msg"] = records(
        outer=[node("小明", [seg("text", text="看这个"), seg("image", url=PIC)]),
               onebot_node("小红", [seg("forward", id="inner")])],
        inner=[node("老王", [seg("text", text="我不想活了")])])
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(1, [seg("forward", id="outer")]))
    item = arrivals(inbox, 1)[0]
    assert item.text == "（转发了一组聊天记录）\n（发了1张图片）"
    assert item.context == ("他转发的聊天记录：\n小明：看这个（发了1张图片）\n小红：（转发了一组聊天记录）\n"
                            "  老王：我不想活了")
    assert downloads == [PIC] and len(item.images) == 1 and "file" in item.images[0]
    assert [c["params"] for c in napcat.calls if c["action"] == "get_forward_msg"] == [{"id": "outer"}, {"id": "inner"}]


def test_forward_shares_one_budget_and_does_not_loop(napcat, tmp_path, monkeypatch):
    """所有层共用一份字数（借 FETCH_CONTENT_CHARS），超了照实说后面没展开；套回自己的不再展开。"""
    monkeypatch.setattr(config, "FETCH_CONTENT_CHARS", 30)
    napcat.responses["get_forward_msg"] = records(
        a=[node("小明", [seg("forward", id="a")]), node("小明", [seg("text", text="长" * 20)]),
           node("小红", [seg("text", text="再长" * 20)]), node("老王", [seg("text", text="没到这里")])])
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(1, [seg("forward", id="a")]))
    context = arrivals(inbox, 1)[0].context
    assert "没到这里" not in context and context.endswith("（后面还有，太长了没往下展开）")
    assert len([c for c in napcat.calls if c["action"] == "get_forward_msg"]) == 1


def test_a_forwarded_entry_that_cannot_be_read_drops_only_itself(napcat, tmp_path):
    napcat.responses["get_forward_msg"] = records(x=["不是一条消息", node("小明", [seg("text", text="还在")])])
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(1, [seg("forward", id="x")]))
    assert arrivals(inbox, 1)[0].context == "他转发的聊天记录：\n（有一条读不出来）\n小明：还在"


def test_forward_that_cannot_be_unfolded_is_told(napcat, tmp_path):
    napcat.fail.add("get_forward_msg")
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(1, [seg("forward", id="x")]))
    item = arrivals(inbox, 1)[0]
    assert item.text == "（转发了一组聊天记录）"
    assert item.context == "他转发的聊天记录：\n（这组聊天记录没展开：失败）"


def test_group_forward_unfolds_and_early_catch_up_skips_its_pictures(napcat, tmp_path, monkeypatch, downloads):
    """群里转发的一样展开进上下文；补收里早的几条只展开文字，图不下载。"""
    monkeypatch.setattr(config, "GROUP_LOOK_RECENT", 1)
    t = int(NOW.timestamp())
    napcat.responses["get_forward_msg"] = records(
        old=[node("小明", [seg("text", text="早的"), seg("image", url=PIC + "/old")])],
        new=[node("小红", [seg("text", text="新的"), seg("image", url=PIC + "/new")])])
    napcat.responses["get_group_msg_history"] = {"messages": [
        group_message(11, [seg("forward", id="old")], timestamp=t + 1),
        group_message(12, [seg("forward", id="new")], timestamp=t + 2)]}
    client, box = start_groups(napcat, tmp_path, group_after={GROUP: NOW})
    old, new = box.take(NOW)
    assert old.context == "转发的聊天记录：\n小明：早的（发了1张图片）" and old.images == ()
    assert old.text == "（转发了一组聊天记录）\n（发了1张图片）"
    assert new.context == "转发的聊天记录：\n小红：新的（发了1张图片）" and len(new.images) == 1
    [pic] = new.images  # 群里的图没人抓着：存进过眼的目录
    assert pic["dir"] == config.SEEN_IMAGES and (tmp_path / config.SEEN_IMAGES / pic["file"]).is_file()
    assert downloads == [PIC + "/new"]


# ---- 去 SnowLuma 耦合、短视频分镜、图片回退、去重上限、状态快照（2026-11-28）----

MP4 = b"\x00\x00\x00\x18ftypmp42" + bytes(32)


def test_static_face_fallback_without_fetch_sys_faces(napcat, tmp_path):
    """不提供 fetch_sys_faces 的标准 OneBot 11 端（如 LLBot）：自动回退内置静态表，收到的读得出名字、群回应写名字也认；
    段里自带名字（raw.faceText）优先于静态表。"""
    napcat.fail.add("fetch_sys_faces")
    client, box = start_groups(napcat, tmp_path)
    napcat.push(group_message(101, [seg("face", id="14"), seg("face", id="999999", raw={"faceText": "/自带名"}),
                                    seg("face", id="999998")]))
    [got] = landed(box, 1)
    assert got.text == "[微笑][自带名][QQ表情]"
    client.react("qq:101", "[赞]", channel=f"qq:{GROUP}")
    assert next(c for c in napcat.calls if c["action"] == "set_msg_emoji_like")["params"] == {
        "message_id": 101, "emoji_id": "76"}


def test_image_falls_back_to_get_image_when_url_is_missing(napcat, tmp_path, downloads):
    """image 段缺失 url 时回退调标准 OneBot 11 的 get_image（支持 base64 与可信 url）。"""
    napcat.responses["get_image"] = lambda p: (
        {"base64": base64.b64encode(PNG).decode()} if p["file"] == "a.png"
        else {"url": "http://gchat.qpic.cn/gchatpic_new/fallback"})
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(201, [seg("image", file="a.png"), seg("image", file="b.png")]))
    [item] = arrivals(inbox, 1)
    assert len(item.images) == 2 and all("file" in x for x in item.images)
    assert downloads == ["https://gchat.qpic.cn/gchatpic_new/fallback"]


def test_video_is_saved_as_mp4_for_storyboard(napcat, tmp_path, monkeypatch):
    """QQ 短视频（video 段）：可信 CDN 直链（自动升 https）或 get_file base64 存成 mp4 走现有分镜；
    拿不到或不可信域名照实写看不了，不丢正文。"""
    fetched = []

    async def download(url):
        fetched.append(url)
        return MP4

    monkeypatch.setattr("dfy.qq_im.download_image", download)
    napcat.responses["get_file"] = {"base64": base64.b64encode(MP4).decode()}
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    napcat.push(message(301, [seg("text", text="看视频"),
                              seg("video", url="http://vweixinf.tc.qq.com/clip.mp4"),
                              seg("video", file="clip2.mp4"),
                              seg("video", url="https://evil.example/a.mp4")]))
    [item] = arrivals(inbox, 1)
    assert fetched == ["https://vweixinf.tc.qq.com/clip.mp4"]
    assert [x["type"] for x in item.images] == ["video/mp4", "video/mp4"]
    assert all((tmp_path / x["file"]).is_file() for x in item.images)
    assert "看视频" in item.text and "（发了2张图片）" in item.text and "（发了一段视频，看不了）" in item.text


def test_got_dedup_set_is_bounded(napcat, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "QQ_GOT_MAX", 3)
    client, inbox = start(napcat, tmp_path)
    assert client.wait_ready(5)
    for i in range(1, 6):
        napcat.push(message(400 + i, [seg("text", text=f"m{i}")]))
    arrivals(inbox, 5)
    assert list(client._got) == ["qq:403", "qq:404", "qq:405"]


def test_status_snapshot_updates_on_connect_and_heartbeat(napcat, tmp_path):
    """QQ 状态快照（data/qq-status.json）：连上写版本和在线态，心跳报不在线时立刻刷新。"""
    napcat.responses["get_version_info"] = {"app_name": "LLBot", "app_version": "5.1.0"}
    napcat.responses["get_status"] = {"online": True, "good": True}
    status_file = tmp_path / "qq-status.json"
    client = QQIM(napcat.url, "secret", HIM, Inbox(), SimClock(NOW), tmp_path, status_path=status_file)
    napcat.start_client(client)
    assert client.wait_ready(5)
    wait_for(lambda: status_file.exists())
    first = json.loads(status_file.read_text(encoding="utf-8"))
    assert (first["connected"], first["online"], first["app_name"], first["app_version"]) == (True, True, "LLBot", "5.1.0")
    napcat.push({"post_type": "meta_event", "meta_event_type": "heartbeat", "status": {"online": False}})
    wait_for(lambda: json.loads(status_file.read_text(encoding="utf-8"))["online"] is False)
    assert client.online is False
    client.stop()
    assert not client.connected
    assert json.loads(status_file.read_text(encoding="utf-8"))["connected"] is False


def test_reconnect_wait_resets_after_connection_reached_ready(tmp_path, monkeypatch):
    client = QQIM("ws://unused", "test", HIM, Inbox(), SimClock(NOW), tmp_path)
    failures = iter((True, False))
    delays = []

    async def connect_once():
        if next(failures):
            raise ConnectionError("登录前断开")
        client._reached_ready = True
        client._ready.set()
        client._ready.clear()  # 实际 _main 退出时先清掉可用标志

    def wait(delay):
        delays.append(delay)
        if len(delays) == 2:
            client._stopping.set()

    monkeypatch.setattr(client, "_main", connect_once)
    monkeypatch.setattr(client._stopping, "wait", wait)
    client._run()
    assert delays == [config.QQ_RETRY_MIN_SECONDS] * 2


def test_failed_status_poll_does_not_refresh_online_observation(tmp_path, monkeypatch):
    clock = SimClock(NOW)
    status = tmp_path / "qq-status.json"
    client = QQIM("ws://unused", "test", HIM, Inbox(), clock, tmp_path, status_path=status)
    results = iter(({"online": True}, TimeoutError("协议端没答")))

    async def get_status(*args):
        got = next(results)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(client, "_call", get_status)
    asyncio.run(client._refresh_online())
    clock.wait_until(NOW + config.QQ_STATUS_STALE + timedelta(seconds=1), None)
    asyncio.run(client._refresh_online())
    client._write_status(connected=True, online=client.online)

    raw = json.loads(status.read_text(encoding="utf-8"))
    assert raw["online"] is None and raw["connected"]
    assert raw["online_at"] == NOW.isoformat() and raw["updated"] != raw["online_at"]


def test_poke_friend_and_group(napcat, tmp_path):
    """QQ 戳一戳：私聊调 friend_poke，群聊调 group_poke（仅限白名单）；SnowLuma 回传的自己戳别人不进 group_in。"""
    client, box = start_groups(napcat, tmp_path)
    client.poke()
    assert next(c for c in napcat.calls if c["action"] == "friend_poke")["params"] == {"user_id": HIM}
    client.poke("qq:7", channel=f"qq:{GROUP}")
    assert next(c for c in napcat.calls if c["action"] == "group_poke")["params"] == {"group_id": GROUP, "user_id": 7}
    with pytest.raises(SendError, match="这个群不在我能说话的群里"):
        client.poke("qq:7", channel="qq:999")
    napcat.fail.add("group_poke")
    with pytest.raises(SendError, match="QQ 戳一戳失败：失败"):
        client.poke("qq:7", channel=f"qq:{GROUP}")
    # SnowLuma 回传她自己戳群里别人：不进 group_in
    napcat.push({"post_type": "notice", "notice_type": "notify", "sub_type": "poke",
                 "group_id": GROUP, "user_id": ME, "target_id": 7})
    time.sleep(0.1)
    assert box.take(NOW) == []
