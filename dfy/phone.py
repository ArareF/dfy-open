"""它的手机（第 6 节"送到哪"）：上面装着几个聊天软件（Discord、QQ）。

身体说话、点亮"正在输入"、加表情回应、取群里的语音来听、撤回她发的都经它，由它交给对应的那个软件；走哪个由待发队列在真发那一刻定
（他最近一条私信来的那个，state.chat_app），群按频道的前缀认。哪个软件连没连上、怎么连各管各的（dfy/discord_im.py、
dfy/qq_im.py），手机不管。没装的软件发不出去，不自动换到另一个。
"""

from typing import Protocol

from . import config
from .outbox import SendError


class App(Protocol):
    """一个聊天软件：发给他（to 是群时发到群里，交回发出去的那几条的编号）、他那边显示不显示"正在输入"。"""

    def send(self, text: str, image: dict | None = None, to: str | None = None, **more) -> list[str]: ...

    def typing(self, on: bool) -> None: ...

    def status(self, asleep: bool) -> None: ...

    def hear_group(self, channel: str, platform_id: str, voice: dict) -> dict: ...

    def avatar(self, user_id: str, channel: str) -> dict: ...

    def react(self, platform_id: str, emoji: str, channel: str | None = None) -> None: ...

    def unsend(self, platform_ids: list[str], channel: str | None = None) -> None: ...

    def poke(self, user_id: str | None = None, channel: str | None = None) -> None: ...


def app_of(ref: str) -> str:
    """一个消息编号 / 群 / 人是哪个软件上的：带 QQ 前缀的是 QQ，其余是 Discord。"""
    return "qq" if ref.startswith(config.QQ_PREFIX) else config.CHAT_APP


_APP_ALIASES = {"discord": "discord", "dc": "discord", "qq": "qq"}


def parse_app(raw: str | None) -> str | None:
    """把聊天软件名（discord / dc / qq，不区分大小写）规范成内部键；未填返回空串，不认识返回 None。"""
    text = str(raw or "").strip().lower()
    if not text:
        return ""
    return _APP_ALIASES.get(text)


class Phone:
    def __init__(self, apps: dict[str, App | None]):
        self.apps = {name: app for name, app in apps.items() if app is not None}

    def send(self, text: str, image: dict | None = None, to: str | None = None, app: str = config.CHAT_APP,
             **more) -> list[str]:
        """more：回某一条（reply）、群里 @ 谁（at），原样交给那个软件。交回发出去的那几条的编号（撤回用）。"""
        name = app_of(to) if to else app
        target = self.apps.get(name)
        if target is None:
            raise SendError(f"手机上没有 {config.CHAT_APP_NAMES[name]}")
        return target.send(text, image, to, **more) or []

    def status(self, asleep: bool) -> None:
        """她睡着、醒来：每个软件上换成睡着的样子或在线（11-26），只换状态，号一直登着。"""
        for target in self.apps.values():
            target.status(asleep)

    def typing(self, on: bool, app: str = config.CHAT_APP) -> None:
        """只在要发的那个软件上显示；别的都灭掉（换了软件，旧的那边别一直亮着）。"""
        for name, target in self.apps.items():
            target.typing(on and name == app)

    def hear(self, channel: str, platform_id: str, voice: dict) -> dict:
        """「群·听」：群里的一条语音交给那个群所在的软件取下来、听写。没这个软件、取不到抛 SendError。"""
        name = app_of(channel)
        target = self.apps.get(name)
        if target is None:
            raise SendError(f"手机上没有 {config.CHAT_APP_NAMES[name]}")
        return target.hear_group(channel, platform_id, voice)

    def avatar(self, user_id: str, channel: str) -> dict:
        """「群·看头像」：群里一个人现在的头像，由那个群所在的软件取下来存好，交回存好的那一项。取不到抛 SendError。"""
        name = app_of(channel)
        target = self.apps.get(name)
        if target is None:
            raise SendError(f"手机上没有 {config.CHAT_APP_NAMES[name]}")
        return target.avatar(user_id, channel)

    def react(self, platform_id: str, emoji: str, channel: str | None = None) -> None:
        """给一条消息加回应，按编号的前缀交给对应的软件；channel 是群里的那条在哪个群。
        QQ 私聊没有回应（dfy/tools/phone.react 先挡掉）。"""
        name = app_of(platform_id)
        target = self.apps.get(name)
        if target is None:
            raise SendError(f"手机上没有 {config.CHAT_APP_NAMES[name]}")
        target.react(platform_id, emoji, **({"channel": channel} if channel else {}))

    def unsend(self, platform_ids: list[str], channel: str | None = None) -> None:
        """撤回她自己发的一句（那几条的编号），按编号的前缀交给对应的软件；channel 是群里的那句在哪个群。"""
        name = app_of(platform_ids[0])
        target = self.apps.get(name)
        if target is None:
            raise SendError(f"手机上没有 {config.CHAT_APP_NAMES[name]}")
        target.unsend(platform_ids, **({"channel": channel} if channel else {}))

    def poke(self, user_id: str | None = None, channel: str | None = None) -> None:
        """戳一戳：私聊走 QQ 戳他，群聊按群前缀交给对应软件（只有 QQ 有戳一戳）。"""
        name = app_of(channel) if channel else "qq"
        target = self.apps.get(name)
        if target is None:
            raise SendError(f"手机上没有 {config.CHAT_APP_NAMES[name]}")
        target.poke(user_id, channel=channel)
