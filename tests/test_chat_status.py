"""她睡着时聊天软件上挂睡着的样子，醒了换回在线（11-26）：手机那个器官按她睡没睡换，只在变了时换。"""

from datetime import timedelta

from dfy.simworld import local
from tests.conftest import DAY, AwakeRig

PERSONA = "我是测试用的它。"


def test_status_follows_her_sleep():
    rig = AwakeRig(local(DAY, "09:00"), persona=lambda: PERSONA, sleep_from=9, wake_at="12:30",
                   night_think=timedelta(minutes=5))
    shown = []
    rig.awake.show_status = shown.append
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "13:30"))
    # 起来先照实挂一次在线；睡下挂睡着；12:30 醒来（起来整理时就算醒了）换回在线；假模型 9 点以后都想睡，13:10 又睡下
    assert shown == [False, True, False, True]


def test_discord_goes_idle_with_a_line_while_asleep():
    import asyncio
    from types import SimpleNamespace

    import discord

    from dfy.clock import SimClock
    from dfy.discord_im import DiscordIM
    from dfy.inbox import Inbox
    changed = []

    async def change_presence(**kw):
        changed.append(kw)
    im = DiscordIM("token", 42, Inbox(), SimClock(local(DAY, "10:00")))
    im._client = SimpleNamespace(change_presence=change_presence)
    asyncio.run(im._apply_status())  # 身体还没说过：不动
    im.status(True)  # 没连上：只记着，连上时（on_ready）照它挂
    asyncio.run(im._apply_status())
    im.status(False)
    asyncio.run(im._apply_status())
    assert changed[0]["status"] == discord.Status.idle and changed[0]["activity"].name == "睡觉中"
    assert changed[1] == {"status": discord.Status.online, "activity": None}
