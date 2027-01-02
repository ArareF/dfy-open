"""看视频、想听的：取一段分镜和字幕，声音只交给耳朵。"""
import asyncio
import base64
from http.cookiejar import Cookie
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit
from xml.etree import ElementTree

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from .. import config
from ..things import Refused
from .video_range import RangeRelay, direct


def extract(url, cookies):
    with YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True,
                    "format": "bv*+ba/b", "writesubtitles": True, "socket_timeout": config.EXIT_SECONDS,
                    "retries": 0, "extractor_retries": 0}) as ydl:
        for c in cookies:
            ydl.cookiejar.set_cookie(Cookie(0, c["name"], c["value"], None, False,
                c["domain"], c["domain"].startswith("."), c["domain"].startswith("."),
                c["path"], True, c["secure"], int(c["expires"]) if c["expires"] > 0 else None,
                c["expires"] <= 0, None, None, {}))
        info = ydl.extract_info(url, download=False)
        streams = info.get("requested_formats", [info])
        for stream in streams:
            stream["headers"] = dict(stream["http_headers"])
            stream["live"] = info.get("is_live", False)
            stream["duration"] = info.get("duration")
            cookie = ydl.cookiejar.get_cookie_header(stream["url"])
            if cookie:
                stream["headers"]["Cookie"] = cookie
        tracks = [t for tracks in (info.get("subtitles") or {}).values() for t in tracks]

        def read(track):
            if "data" in track:
                return track["data"]
            with ydl.urlopen(track["url"]) as response:
                return response.read().decode()
        lines = next((captions(read(t)) for t in tracks if t["ext"] in ("srt", "vtt")), [])
        barrage = next((danmaku(read(t)) for t in tracks if t["ext"] == "xml"), [])
        return streams, lines, barrage


def danmaku(xml):
    """弹幕：第几秒飘过，写了什么。"""
    return sorted((float(d.get("p").split(",")[0]), d.text or "") for d in ElementTree.fromstring(xml).iter("d"))


def captions(vtt):
    lines = []
    for block in re.split(r"\r?\n\s*\r?\n", vtt):
        parts = block.splitlines()
        timed = next((i for i, p in enumerate(parts) if " --> " in p), -1)
        if timed < 0:
            continue
        start, end = parts[timed].split(" --> ")
        def seconds(value):
            result = 0
            for number in value.split(":"):
                result = result * 60 + float(number.replace(",", "."))
            return result
        lines.append((seconds(start), seconds(end.split()[0]),
                      re.sub(r"<[^>]+>", "", "\n".join(parts[timed + 1:]))))
    return lines


async def run(argv):
    process = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.DEVNULL,
                                                  stderr=asyncio.subprocess.PIPE)
    try:
        async with asyncio.timeout(config.WEB_SECONDS):
            _, error = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise OSError(error.decode(errors="replace"))


async def segment(page, pictures, args, fetch=extract, command=run):
    host = urlsplit(page.url).hostname
    if host not in ("www.youtube.com", "www.bilibili.com", "m.bilibili.com"):
        raise Refused("这个网页不是能分段看的视频。")
    start = float(args["start"])
    length = float(args["seconds"])
    if start < 0 or not 0 < length <= config.WEB_VIDEO_SECONDS:
        raise Refused("这一段太长了，一次看不了这么多。")
    cookies = await page.context.cookies([page.url])
    try:
        async with asyncio.timeout(config.WEB_SECONDS):
            return await read_segment(page, pictures, args, cookies, fetch, command, start, length)
    except (DownloadError, OSError, TimeoutError) as error:
        detail = re.sub(r"https?://[^\s<>\"']+", lambda m: m[0].split("?", 1)[0].split("#", 1)[0], str(error))
        detail = re.sub(r"(?im)^.*\b(?:cookie|authorization)\s*:.*$", "", detail)
        for cookie in cookies:
            if cookie["value"]:
                detail = detail.replace(cookie["value"], "[已隐去]")
        return {"state": "failed", "text": "这段视频没看成。",
                "diagnostic": f"{type(error).__name__}: {detail}"}


def timestamp(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


async def read_segment(page, pictures, args, cookies, fetch, command, start, length):
    streams, subtitles, barrage = await asyncio.to_thread(fetch, page.url, cookies)
    duration = None if streams[0]["live"] else streams[0].get("duration")
    if duration is not None:
        start = min(start, duration)
        length = min(length, duration - start)
    position = start + length
    ended = duration is not None and position >= duration
    progress = ""
    if duration is not None:
        progress = f"看到结尾了，全长 {timestamp(duration)}。" if ended else f"看到 {timestamp(position)}，全长 {timestamp(duration)}。"
    if not length:
        return {"state": "done", "text": progress, "position": position, "ended": ended, "cursor": page.url}
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        clip = root / "clip.mkv"
        video = next(i for i, stream in enumerate(streams) if stream.get("vcodec") != "none")
        audio = next((i for i, stream in enumerate(streams) if stream.get("acodec") != "none"), -1)  # 有的没有声音
        async with RangeRelay(streams) as relay:
            inputs = []
            for stream, url in zip(streams, relay.urls):
                if not stream["live"]:
                    inputs.extend(["-ss", str(start)])
                if not direct(stream):
                    headers = "".join(f"{k}: {v}\r\n" for k, v in stream["headers"].items())
                    inputs.extend(["-headers", headers])
                inputs.extend(["-i", url])
            argv = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *inputs,
                    "-t", str(length), "-map", f"{video}:v:0", *(["-map", f"{audio}:a:0"] if audio >= 0 else []), "-c", "copy", str(clip)]
            for attempt in range(2):
                relay.errors.clear()
                try:
                    try:
                        await command(argv)
                    except OSError:
                        relay.check()
                        raise
                    relay.check()
                    break
                except OSError as error:
                    if attempt or not re.search(r"\b403\b", str(error)):
                        raise
                    await asyncio.sleep(3)
        sheet = root / "frames.webp"
        grid = f"trim=duration={length},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={length},fps={config.WEB_VIDEO_FRAMES / length},scale={config.WEB_FRAME_WIDTH}:{config.WEB_FRAME_HEIGHT}:force_original_aspect_ratio=decrease,pad={config.WEB_FRAME_WIDTH}:{config.WEB_FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2,tile={config.WEB_FRAME_COLUMNS}x{config.WEB_VIDEO_FRAMES // config.WEB_FRAME_COLUMNS}"
        await command(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(clip),
                       "-vf", grid, "-frames:v", "1", str(sheet)])
        text = "\n".join(t for a, b, t in subtitles if a < start + length and b > start)
        got = {"state": "done", "text": text, "images": [pictures.add(sheet.read_bytes())],
               "position": position, "ended": ended, "cursor": page.url}
        flying = [t for at, t in barrage if start <= at < start + length]
        if flying:
            few = flying[::-(-len(flying) // config.WEB_DANMAKU)]
            got["text"] = "\n".join(filter(None, [text, "弹幕：" + "／".join(few)]))
        if audio >= 0 and (args.get("listen", False) or not text):
            sound = root / "sound.opus"
            await command(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(clip),
                           "-vn", "-c:a", "libopus", str(sound)])
            got["audio"] = base64.b64encode(sound.read_bytes()).decode()
        got["text"] = "\n".join(filter(None, (got["text"], progress)))
        return got
