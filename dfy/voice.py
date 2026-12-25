"""她的声音：身体这边调念的服务（voice/server.py，
compose 的 voice，只在 voice_inner 上）。语音模式下她的正文先念好，再和字一起交给客户端放（dfy/outbox.py）。

- 只念日语，中文照文字出。中文里夹着日语的菜单名、人名是常事，所以看哪种占得多，不看有没有假名（speakable）。
- 真发那一刻才念（dfy/outbox.py）：念完才交给那台，后面的自然等着；念的那几秒主循环停着。念不成、念太久
  （VOICE_DEADLINE_SECONDS）那一段照文字出。
- 念好的声音不留：只在交给客户端的那一刻带着，事件表里只记多长（同镜头那边录到的声音不留）。
- 回放时换成按记录作答的（dfy/replay.py 的 ReplayVoice），不再念。
- 语气有两份一起发：tone 是名字，voice/chibi 用它；tts_text 和 style_caption（render_tone）是给上一版念的服务（Irodori）的，
  换回那个镜像时靠它们带语气。
"""

import io
import re
import wave
from datetime import datetime, timedelta

import httpx

from . import config
from .clock import Clock

_HIRAGANA = re.compile(r"[ぁ-ゖ]")
_KANA = re.compile(r"[ぁ-ゖァ-ヺ]")
_HAN = re.compile(r"[\u4e00-\u9fff]")
_QUOTED = re.compile(r"「[^」]*」|『[^』]*』|《[^》]*》|“[^”]*”")


class VoiceError(Exception):
    """没念成：连不上、超时、服务报错、交回来的不是声音。"""


def speakable(text: str) -> bool:
    """念得出来吗：只念日语。引号里引用的不算，除非引号外什么都没有。"""
    bare = _QUOTED.sub("", text)
    if not (_KANA.search(bare) or _HAN.search(bare)):
        bare = text
    if not _KANA.search(bare):
        return False
    hiragana, han = len(_HIRAGANA.findall(bare)), _HAN.findall(bare)
    mostly_han = hiragana < config.VOICE_JA_SHARE * (hiragana + len(han))
    return not (mostly_han and any(_not_japanese(c) for c in han))


def _not_japanese(han: str) -> bool:
    """日语里不用的汉字（这、吗、说）。Shift_JIS 收的就是日语用的字。「金曜日か。」这样汉字多的短句靠它认出是日语。"""
    try:
        han.encode("shift_jis")
    except UnicodeEncodeError:
        return True
    return False


def render_tone(text: str, tone: str | None) -> tuple[str, str]:
    """按配置表把小脑挑的语气档位渲染成 Irodori v5 的 (tts_text, style_caption)；未知或空退回默认档。"""
    _, template, style = config.VOICE_TONES.get(tone or "", config.VOICE_TONES[config.VOICE_BASE_TONE])
    return template.format(text=text), style


def _request(text: str, tone: str | None = None, tts_text: str | None = None, style_caption: str | None = None) -> dict:
    """发给念的那头的字和语气；没有的不带。"""
    body = {"text": text, "tone": tone, "tts_text": tts_text, "style_caption": style_caption}
    return {k: v for k, v in body.items() if v}


def seconds(wav: bytes) -> float:
    """一段 WAV 多长（秒）。"""
    try:
        with wave.open(io.BytesIO(wav)) as w:
            return round(w.getnframes() / w.getframerate(), 1)
    except (wave.Error, EOFError, ZeroDivisionError) as e:
        raise VoiceError("交回来的不是声音") from e


class Voice:
    def __init__(self, url: str, clock: Clock, transport: httpx.BaseTransport | None = None):
        self._url = url.rstrip("/")
        self._http = httpx.Client(transport=transport, timeout=config.VOICE_DEADLINE_SECONDS)
        self._clock = clock
        self._rest_until: datetime | None = None  # 超时、连不上以后到这一刻之前不再去念（服务卡住时每段都要等满时限）

    def can_say(self, text: str) -> bool:
        return speakable(text)

    def say(self, text: str, **style) -> tuple[bytes, float]:
        """念一段：（WAV 字节，多长）；没念成抛 VoiceError。style 是这一段的语气：tone、tts_text、style_caption，都可以不给（_request）。
        超时、连不上一次，之后 VOICE_COOLDOWN_SECONDS 秒里不再去念，直接抛（这几秒主循环是停着的，不能一段接一段地白等）。"""
        now = self._clock.now()
        if self._rest_until is not None and now < self._rest_until:
            raise VoiceError(f"念的服务刚才没回，先不念（还有 {int((self._rest_until - now).total_seconds()) + 1} 秒）")
        try:
            r = self._http.post(f"{self._url}/say", json=_request(text, **style))
        except httpx.HTTPError as e:
            self._rest_until = self._clock.now() + timedelta(seconds=config.VOICE_COOLDOWN_SECONDS)
            raise VoiceError(f"连不上念的服务（{type(e).__name__}）") from e
        if r.status_code != 200:
            try:
                why = str(r.json().get("error") or "")
            except ValueError:
                why = ""
            raise VoiceError(f"念的服务 HTTP {r.status_code}" + (f"：{why[:200]}" if why else ""))
        return r.content, seconds(r.content)
