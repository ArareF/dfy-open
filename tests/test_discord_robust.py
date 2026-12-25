"""Discord 接入的边角（dfy/discord_im.py）：整个断了会重连、按编号补收、按到达顺序进收件箱、
附件按字节认格式、发送的错一律 SendError、改过的消息照实递。不出网。"""

import asyncio
import threading
from types import SimpleNamespace

import pytest

from dfy import config
from dfy.clock import SimClock
from dfy.discord_im import DiscordIM
from dfy.inbox import Inbox
from dfy.outbox import SendError
from dfy.simworld import local

from .conftest import DAY

HIM = 42
PNG = b"\x89PNG\r\n\x1a\n" + b"fake" * 10


def _im(tmp_path=None):
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    kw = {"images_dir": tmp_path} if tmp_path else {}
    return DiscordIM("token", HIM, inbox, clock, **kw), inbox, clock


def _msg(id_, content="", attachments=(), created_at=None):
    return SimpleNamespace(id=id_, author=SimpleNamespace(id=HIM), content=content, guild=None,
                           attachments=list(attachments), stickers=[], embeds=[], created_at=created_at)


def test_thread_reconnects_with_a_fresh_client_after_login_fails(monkeypatch):
    im, _, _ = _im()
    monkeypatch.setattr(config, "DISCORD_RETRY_MIN_SECONDS", 0)
    tries, clients, done = [], [], threading.Event()

    async def main():
        clients.append(im._client)
        tries.append(1)
        if len(tries) < 3:
            raise OSError("网络还没好")
        im._ready.set()
        done.set()
        await asyncio.Event().wait()  # 连上了就一直连着

    im._main = main
    im.start()
    assert done.wait(5)
    assert len(tries) == 3 and len({id(c) for c in clients}) == 3  # 每次重连都是新的 Client
    assert im.connected


class _Channel:
    def __init__(self, messages):
        self.messages = messages
        self.asked_after = []

    async def history(self, after, oldest_first, limit):
        self.asked_after.append(after)
        for m in self.messages:
            if m.id > after.id:
                yield m


def test_catch_up_starts_after_the_last_recorded_message_id():
    """停机时还在收件箱里、没记进事件表的私信，按编号补回来；记过的不重复。"""
    im, inbox, clock = _im()
    recorded = _msg(100, "记下了的", created_at=local(DAY, "09:00"))
    lost = _msg(101, "还在收件箱里就停机了", created_at=local(DAY, "09:01"))
    channel = _Channel([recorded, lost])
    im._client = SimpleNamespace(user="它", get_user=lambda uid: SimpleNamespace(dm_channel=channel))
    im._missed_since = local(DAY, "09:05")  # 按时间会把 101 漏掉
    im._last_id = 100  # start(after_id=...) 设的起点
    asyncio.run(im.on_ready())
    assert [a.text for a in inbox.take(clock.now())] == ["还在收件箱里就停机了"]
    assert channel.asked_after[0].id == 100


def test_interrupted_download_is_retried_on_reconnect(monkeypatch):
    im, inbox, clock = _im()
    msg = _msg(101, "没进收件箱", created_at=clock.now())
    channel = _Channel([msg])
    im._client = SimpleNamespace(user="它", get_user=lambda uid: SimpleNamespace(dm_channel=channel))
    im._last_id = 100

    async def cancelled(*args):
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(im, "_media", cancelled)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(im.on_message(msg))
    asyncio.run(im.on_ready())
    assert [a.platform_id for a in inbox.take(clock.now())] == ["101"]


@pytest.mark.parametrize("failed_first", [False, True])
def test_live_message_does_not_skip_unfinished_catch_up(monkeypatch, failed_first):
    im, inbox, clock = _im()
    channel = _Channel([_msg(101, "停机时", created_at=clock.now())])
    im._client = SimpleNamespace(user="它", get_user=lambda uid: SimpleNamespace(dm_channel=channel))
    im._last_id = 100

    async def failed():
        raise TimeoutError

    asyncio.run(im.on_connect())
    if failed_first:
        with monkeypatch.context() as patch:
            patch.setattr(im, "_dm", failed)
            asyncio.run(im.on_ready())
    live = _msg(102, "刚连上", created_at=clock.now())
    asyncio.run(im.on_message(live))
    channel.messages.append(live)
    asyncio.run(im.on_resumed() if failed_first else im.on_ready())
    asyncio.run(im.on_resumed())  # 已经补完，不再重复翻历史
    asyncio.run(im.on_ready())
    assert [a.platform_id for a in inbox.take(clock.now())] == ["102", "101"]
    assert [a.id for a in channel.asked_after] == [100, 102]


def test_start_takes_the_last_platform_id(monkeypatch):
    im, _, _ = _im()
    monkeypatch.setattr(threading.Thread, "start", lambda self: None)
    im.start(missed_since=local(DAY, "09:00"), after_id="12345")
    assert im._last_id == 12345


def test_no_group_access_cannot_fetch_an_archived_voice():
    im, _, _ = _im()
    with pytest.raises(SendError, match="这个群不在"):
        im.hear_group("500", "4", {"name": "voice.ogg"})


def test_slow_download_does_not_reorder_messages(tmp_path):
    """先发的大图下载慢，也排在后发的文字前面。"""
    im, inbox, clock = _im(tmp_path)
    gate = asyncio.Event()

    async def read():
        await gate.wait()
        return PNG

    pic = SimpleNamespace(content_type="image/png", filename="a.png", size=len(PNG), read=read)

    async def both():
        first = asyncio.create_task(im.on_message(_msg(1, "看图", [pic])))
        second = asyncio.create_task(im.on_message(_msg(2, "哈哈哈")))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        gate.set()
        await asyncio.gather(first, second)

    asyncio.run(both())
    assert [a.platform_id for a in inbox.take(clock.now())] == ["1", "2"]


def test_attachment_format_comes_from_its_bytes(tmp_path):
    im, inbox, clock = _im(tmp_path)

    def att(data, content_type):
        async def read():
            return data
        return SimpleNamespace(content_type=content_type, filename="x.jpg", size=len(data), read=read)

    asyncio.run(im.on_message(_msg(3, "", [att(PNG, "image/jpeg"), att(b"\x00\x00\x00\x18ftypheic", "image/jpeg")])))
    [a] = inbox.take(clock.now())
    [saved] = a.images
    assert saved["type"] == "image/png" and saved["file"].endswith(".png")
    assert "格式看不了" in a.text


def test_send_errors_of_any_kind_become_send_error():
    im, _, _ = _im()
    loop, stopped = asyncio.new_event_loop(), threading.Event()

    def run():
        loop.run_forever()
        stopped.set()

    threading.Thread(target=run, daemon=True).start()
    im._loop = loop
    im._ready.set()

    async def boom(*args):
        raise KeyError("data")

    im._send = boom
    with pytest.raises(SendError, match="发送失败"):
        im.send("在吗", {"type": "image/png"})
    loop.call_soon_threadsafe(loop.stop)
    assert stopped.wait(5)
    loop.close()
    with pytest.raises(SendError, match="没连上"):
        im.send("在吗")  # 循环已经关了，_ready 还没清
    im.typing(True)  # 只是显示：不抛


def _edit(before, after):
    """raw 编辑事件：不在缓存里时 cached_message 是 None。"""
    return SimpleNamespace(message=after, cached_message=before, guild_id=None)


def test_edited_text_is_delivered_as_an_edit_not_a_preview():
    im, inbox, clock = _im()
    before = SimpleNamespace(id=7, author=SimpleNamespace(id=HIM), guild=None, content="明天去", embeds=[])
    after = SimpleNamespace(id=7, author=before.author, guild=None, content="明天不去了", embeds=[], edited_at=clock.now())
    asyncio.run(im.on_raw_message_edit(_edit(before, after)))
    [a] = inbox.take(clock.now())
    assert a.kind == "edit" and a.text == "明天不去了" and a.context == "明天去" and a.platform_id == "7"
    asyncio.run(im.on_raw_message_edit(_edit(after, after)))  # 没变：什么也不递
    assert inbox.take(clock.now()) == []


def test_edit_of_uncached_message_is_delivered_without_the_old_text():
    """身体重启前发的，discord.py 已经不记得原来的样子：照样递，原来的样子由身体在档案里找。"""
    im, inbox, clock = _im()
    after = SimpleNamespace(id=7, author=SimpleNamespace(id=HIM), guild=None, content="明天不去了", embeds=[],
                            edited_at=clock.now())
    asyncio.run(im.on_raw_message_edit(_edit(None, after)))
    [a] = inbox.take(clock.now())
    assert a.kind == "edit" and a.text == "明天不去了" and a.context == "" and a.platform_id == "7"
    asyncio.run(im.on_raw_message_edit(_edit(None, SimpleNamespace(**(vars(after) | {"edited_at": None})))))
    assert inbox.take(clock.now()) == []  # 没改过文字（只是 Discord 更新了别的）


def test_deleted_message_is_delivered_unless_it_is_not_his():
    im, inbox, clock = _im()
    asyncio.run(im.on_raw_message_delete(SimpleNamespace(message_id=7, guild_id=None, cached_message=None)))
    [a] = inbox.take(clock.now())
    assert a.kind == "delete" and a.platform_id == "7"
    other = SimpleNamespace(author=SimpleNamespace(id=HIM + 1))
    asyncio.run(im.on_raw_message_delete(SimpleNamespace(message_id=8, guild_id=None, cached_message=other)))
    asyncio.run(im.on_raw_message_delete(SimpleNamespace(message_id=9, guild_id=5, cached_message=None)))
    assert inbox.take(clock.now()) == []


def test_ready_even_when_catching_up_breaks_in_an_unexpected_way():
    """补收抛了没料到的错也算连上了（11-13 复盘第 43 条）：不然这次连接一直算没连上，它什么都发不出去。"""
    im = DiscordIM("token", 1, Inbox(), SimClock(local(DAY, "10:00")))

    async def broken():
        raise KeyError("没料到的")

    im._catch_up = broken
    im._client = SimpleNamespace(user="它")
    asyncio.run(im.on_ready())
    assert im._ready.is_set()


def test_his_words_get_through_when_an_attachment_cannot_be_taken():
    """附件那一步抛了没料到的错，文字照样递进去（11-13 复盘第 44 条）。"""
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", 1, inbox, clock)

    async def broken(message, pics):
        raise RuntimeError("没料到的")

    im._media = broken
    m = SimpleNamespace(id=5, author=SimpleNamespace(id=1), content="看这个", guild=None, attachments=[], stickers=[],
                        created_at=None)
    asyncio.run(im.on_message(m))
    [a] = inbox.take(clock.now())
    assert a.text == "看这个\n（这条里带的图、语音或文件没收成）"
