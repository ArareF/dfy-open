"""让一张图动起来（第 5 节，11-28）：xAI 的 Grok Imagine Video 1.5 Lite，一张图当第一帧 + 一句怎么动 → 几秒的 mp4，
再转成 GIF（群里、聊天软件上发 GIF 最省事）。身体自己出网，用 .env 的 DFY_XAI_KEY。

这里管发请求、等它做完、取回视频、转 GIF，把视频、GIF 的字节和花费交回来；参考图从哪来、泄露反射、群里的冷却、
记账、放进工作室都在工具那层（dfy/tools/animate.py），回放时换成按记录作答的实现（dfy/replay.py 的 ReplayAnimator）。
接口是先交任务、再隔一会儿问做好没有（xAI 文档 2026-11）；交任务、问、取视频合起来有墙钟总时限（config.ANIMATE_DEADLINE_SECONDS）。
花费照接口回的 usage.cost_in_usd_ticks 记（1 美元 = 10^10），没回就按秒数估。
"""

import base64
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

from . import config, images

_IN_PROGRESS = ("pending", "in_progress", "processing", "queued")


class AnimateError(RuntimeError):
    """连不上、超时、xAI 报错（鉴权、余额、判为不能做）、交回来的不是视频、转不成 GIF。"""

    def __init__(self, message: str, *, cost: float | None = None):
        super().__init__(message)
        self.cost = cost


class Animator:
    def __init__(self, key: str, transport: httpx.BaseTransport | None = None,
                 deadline: float = config.ANIMATE_DEADLINE_SECONDS, pause=time.sleep):
        self._key = key
        self._deadline = deadline
        self._pause = pause  # 两次问之间等多久（测试里不真等）
        self._http = httpx.Client(transport=transport, timeout=None)  # 超时按每次请求给

    def animate(self, prompt: str, image: tuple[bytes, str], seconds: int) -> dict:
        """{"video": mp4 字节, "gif": GIF 字节, "cost": 美元}。image 是第一帧（字节, 格式）。"""
        until = time.monotonic() + self._deadline
        data, mime = image
        body = {"model": config.ANIMATE_MODEL, "prompt": prompt, "duration": seconds,
                "resolution": config.ANIMATE_RESOLUTION, "generate_audio": False,
                "image": {"url": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"}}
        task = self._call("POST", config.ANIMATE_URL, until, json=body).get("request_id")
        if not task:
            raise AnimateError("交了任务，它没给编号")
        while True:
            self._pause(min(config.ANIMATE_POLL_SECONDS, max(0.0, until - time.monotonic())))
            got = self._call("GET", f"{config.ANIMATE_POLL_URL}/{task}", until)
            status = got.get("status")
            if status == "done":
                break
            if status not in _IN_PROGRESS:
                err = got.get("error") if isinstance(got.get("error"), dict) else {}
                raise AnimateError(_said(err.get("code"), err.get("message")) or f"没做成（{status}）")
        video = got.get("video") if isinstance(got.get("video"), dict) else {}
        usage = got.get("usage")
        ticks = usage.get("cost_in_usd_ticks") if isinstance(usage, dict) else None
        cost = (ticks / config.ANIMATE_COST_TICKS_PER_USD if isinstance(ticks, (int, float))
                else seconds * config.ANIMATE_PRICE_PER_SECOND)
        url = video.get("url")
        if not isinstance(url, str) or not url:
            raise AnimateError("xAI 判这段按它的规定不能给" if video.get("respect_moderation") is False
                               else "做好了，可没给视频", cost=cost)
        try:
            clip = self._fetch(url, until)
            if not images.is_mp4(clip):
                raise AnimateError("交回来的不是视频")
            gif = to_gif(clip)
        except AnimateError as e:
            raise AnimateError(str(e), cost=cost) from e
        return {"video": clip, "gif": gif, "cost": cost}

    def _call(self, method: str, url: str, until: float, **body) -> dict:
        left = until - time.monotonic()
        if left <= 0:
            raise AnimateError(f"超过 {self._deadline:g} 秒还没做完")
        try:
            r = self._http.request(method, url, headers={"Authorization": f"Bearer {self._key}"},
                                   timeout=httpx.Timeout(left, connect=min(left, config.LLM_CONNECT_SECONDS)), **body)
        except httpx.HTTPError as e:
            raise AnimateError(f"{type(e).__name__}: {e}") from e
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code != 200:
            raise AnimateError(_error(r.status_code, data))
        if not isinstance(data, dict):
            raise AnimateError("交回来的东西看不懂")
        return data

    def _fetch(self, url: str, until: float) -> bytes:
        """取视频：地址是 xAI 存视频的地方，不带 key。"""
        left = until - time.monotonic()
        if left <= 0 or not url.startswith("https://"):
            raise AnimateError("视频没取回来")
        clip = bytearray()
        try:
            with self._http.stream("GET", url, timeout=httpx.Timeout(left, connect=min(left, config.LLM_CONNECT_SECONDS))) as r:
                if r.status_code != 200:
                    raise AnimateError("视频没取回来")
                for chunk in r.iter_bytes():
                    if time.monotonic() >= until or len(clip) + len(chunk) > config.ANIMATE_MAX_BYTES:
                        raise AnimateError("视频没取回来")
                    clip.extend(chunk)
        except httpx.HTTPError as e:
            raise AnimateError(f"视频没取回来（{type(e).__name__}）") from e
        return bytes(clip)


def to_gif(clip: bytes) -> bytes:
    """mp4 → GIF：宽 config.ANIMATE_GIF_WIDTH、每秒 config.ANIMATE_GIF_FPS 帧，按这段自己的颜色挑调色板。
    11-28 拿 4 秒 960 见方的试过：480 宽 15 帧约 5MB。不许解码器走网络协议，有时限。"""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "in.mp4", Path(tmp) / "out.gif"
            src.write_bytes(clip)
            scale = f"fps={config.ANIMATE_GIF_FPS},scale={config.ANIMATE_GIF_WIDTH}:-1:flags=lanczos"
            done = subprocess.run(["ffmpeg", "-v", "error", "-protocol_whitelist", "file,pipe", "-i", str(src),
                                   "-vf", f"{scale},split[a][b];[a]palettegen=stats_mode=diff[p];"
                                          "[b][p]paletteuse=dither=bayer:bayer_scale=4",
                                   "-y", str(out)], capture_output=True, timeout=config.ANIMATE_GIF_SECONDS)
            if done.returncode or not out.exists():
                said = done.stderr.decode("utf-8", "replace").strip().splitlines()
                raise AnimateError("转不成 GIF" + (f"（{said[-1][:200]}）" if said else ""))
            return out.read_bytes()
    except subprocess.TimeoutExpired as e:
        raise AnimateError("转不成 GIF，超时了") from e
    except OSError as e:
        raise AnimateError(f"转不成 GIF（{type(e).__name__}）") from e


def _error(status: int, data) -> str:
    """xAI 的报错说成她听得懂的话。鉴权类的原文可能带 key 的片段，不往外传。"""
    err = data.get("error") if isinstance(data, dict) else None
    code = err.get("code") if isinstance(err, dict) else (data.get("code") if isinstance(data, dict) else None)
    message = (err.get("message") if isinstance(err, dict) else err if isinstance(err, str) else "") or ""
    if status in (401, 403) and "credit" not in str(message).lower():
        return f"xAI HTTP {status}：鉴权没过"
    return _said(code, message) or f"xAI HTTP {status}：{str(message)[:200]}"


def _said(code, message) -> str:
    text = str(message or "")
    if "credit" in text.lower() or "balance" in text.lower():
        return "xAI 那边的余额用完了"
    if code == "invalid_argument" and ("moderat" in text.lower() or "content" in text.lower()):
        return "xAI 判这段描述（或这张图）按它的规定不能做"
    return f"xAI：{text[:200]}" if text else ""
