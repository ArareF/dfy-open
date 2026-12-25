"""贴纸和嵌入预览使用有限的图片路径，不伪称看到了视频。"""

import asyncio
from types import SimpleNamespace

import pytest

from dfy.clock import SimClock
from dfy.discord_im import DiscordIM
from dfy.inbox import Inbox
from dfy.simworld import local
from tests.conftest import DAY


def test_sticker_and_embed_images_use_saved_original(tmp_path):
    im = DiscordIM("token", 42, Inbox(), SimClock(local(DAY, "10:00")), images_dir=tmp_path)
    data = b"GIF89a" + b"example"
    async def download(url):
        return data
    im._download_media = download
    sticker = SimpleNamespace(name="猫", format=SimpleNamespace(name="gif"), url="https://media.discordapp.net/stickers/1.gif")
    saved, missing = asyncio.run(im._save_stickers([sticker], 0, None))
    assert not missing and (tmp_path / saved[0]["file"]).read_bytes() == data
    embed = SimpleNamespace(type="gifv", image=SimpleNamespace(proxy_url="https://media.discordapp.net/example"))
    saved, notices = asyncio.run(im._save_embeds([embed], 0, None))
    assert saved and any("动态内容目前看不到" in x for x in notices)


def test_untrusted_media_host_is_rejected_before_network():
    im = DiscordIM("token", 42, Inbox(), SimClock(local(DAY, "10:00")))
    with pytest.raises(ValueError, match="Discord CDN"):
        asyncio.run(im._download_media("https://example.com/image.gif"))


def test_late_proxy_is_delivered_only_when_preview_changes(tmp_path):
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", 42, inbox, clock, images_dir=tmp_path)
    async def download(url):
        return b"GIF89aexample"
    im._download_media = download
    before = SimpleNamespace(id=1, author=SimpleNamespace(id=42), guild=None, content="", embeds=[])
    after = SimpleNamespace(id=1, author=before.author, guild=None, content="",
                            embeds=[SimpleNamespace(type="image", image=SimpleNamespace(
                                proxy_url="https://media.discordapp.net/a.gif"))])
    edit = SimpleNamespace(message=after, cached_message=before, guild_id=None)
    asyncio.run(im.on_raw_message_edit(edit))
    [arrival] = inbox.take(clock.now())
    assert len(arrival.images) == 1 and arrival.kind == "media"
    asyncio.run(im.on_raw_message_edit(edit))
    assert inbox.take(clock.now()) == []


def test_mp4_attachment_is_saved_for_video_frame_sampling(tmp_path):
    clock = SimClock(local(DAY, "10:00"))
    inbox = Inbox()
    im = DiscordIM("token", 42, inbox, clock, images_dir=tmp_path)
    data = b"\x00\x00\x00\x10ftypisomexample"
    async def read():
        return data
    attachment = SimpleNamespace(content_type="video/mp4", filename="clip.mp4", size=len(data), read=read)
    msg = SimpleNamespace(id=10, author=SimpleNamespace(id=42), guild=None, content="看这个",
                          attachments=[attachment], stickers=[], embeds=[])
    asyncio.run(im.on_message(msg))
    [arrival] = inbox.take(clock.now())
    assert arrival.images[0]["type"] == "video/mp4"
    assert (tmp_path / arrival.images[0]["file"]).read_bytes() == data


def test_image_link_preview_is_read_from_the_thumbnail(tmp_path):
    """直接贴的图、GIF 链接（Discord 的 GIF 收藏栏发的就是这种）：预览的图在 thumbnail 里，image 是空的（11-03 他发的 GIF 没看到）。"""
    im = DiscordIM("token", 42, Inbox(), SimClock(local(DAY, "10:00")), images_dir=tmp_path)
    got = []
    async def download(url):
        got.append(url)
        return b"GIF89aexample"
    im._download_media = download
    embed = SimpleNamespace(type="image", image=None, thumbnail=SimpleNamespace(
        proxy_url="https://media.discordapp.net/attachments/1/2/a.gif", url="https://cdn.discordapp.com/attachments/1/2/a.gif"))
    saved, notices = asyncio.run(im._save_embeds([embed], 0, None))
    assert got == ["https://media.discordapp.net/attachments/1/2/a.gif"] and len(saved) == 1 and not notices
    article = SimpleNamespace(type="article", image=None, thumbnail=SimpleNamespace(proxy_url="https://media.discordapp.net/x.png"))
    assert asyncio.run(im._save_embeds([article], 0, None)) == ([], ())  # 网页预览的小图照旧不看
