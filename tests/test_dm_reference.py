"""引用的旧内容是上下文，不能被当成新消息正文触发危机规则。"""

import asyncio
from types import SimpleNamespace

from dfy import discord_im
from dfy.clock import SimClock
from dfy.inbox import Inbox
from dfy.simworld import local
from tests.conftest import DAY


def test_reply_context_is_kept_separate_from_new_message(monkeypatch):
    monkeypatch.setattr(discord_im.discord, "Message", SimpleNamespace)
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = discord_im.DiscordIM("token", 42, inbox, clock)
    old = SimpleNamespace(author=SimpleNamespace(id=42), content="昨天的旧话")
    message = SimpleNamespace(id=123, author=SimpleNamespace(id=42), guild=None, content="嗯",
                              attachments=[], stickers=[], reference=SimpleNamespace(resolved=old, message_id=77))
    asyncio.run(im.on_message(message))
    [arrival] = inbox.take(clock.now())
    assert arrival.text == "嗯"
    assert arrival.context == "他引用了他的消息：「昨天的旧话」"
    assert arrival.reply_to == "77"  # 引用的是哪一条：平台编号，身体再换成档案里的编号


def test_unavailable_reply_is_acknowledged():
    message = SimpleNamespace(reference=SimpleNamespace(resolved=None))
    assert "不可用" in discord_im.reply_context(message, 42, None)
