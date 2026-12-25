"""听他发的语音（第 6 节，11-03）：到的时候听写成字，写进那条私信的正文，锁屏预览、回放都照文字走。
11-07 起先交给耳朵（Gemini，dfy/ear.py），听写之外还写听起来怎样；没接、没听成退回本地的 faster-whisper small
（和它在工作室里自己装的是同一个模型）。

原文件按 sha256 存进图片目录的 voices/，跟着每日备份；事件表里只记引用（message_in 的 voices）。
它想自己看看声音的样子，用 his_to_studio 把原文件递进工作室（dfy/tools/voice.py）。
听写在单独的进程里跑（python -m dfy.hear 文件），有时限，跑完就释放内存；模型在镜像里（config.HEAR_MODEL_DIR）。
"""

import json
import logging
import subprocess
import sys
from pathlib import Path

from . import config
from .files import keep_original, original_path

log = logging.getLogger(__name__)
VOICES = "voices"  # 图片目录下放语音的子目录
SAMPLE_RATE = 16000  # whisper 要的采样率


class HearError(Exception):
    """没听成：原因照实写进那条消息。cost：没听成之前耳朵已经花了的钱（耳朵收了钱、交回来的看不懂，本地又没听成），
    接住它的那边照实记进语音那一项。"""

    def __init__(self, message: str, cost: float = 0.0):
        super().__init__(message)
        self.cost = cost


def save(data: bytes, filename: str, mime: str, root: Path) -> dict:
    """存一条语音（root 是图片目录），返回记进 message_in 的那一项。后缀照原文件名，认不出就用 .audio。"""
    return {"file": keep_original(data, filename, root / VOICES, ".audio"), "type": mime, "bytes": len(data)}


def path_of(voice: dict, root: Path) -> Path:
    """一条语音的文件。"""
    return original_path(voice, root / VOICES, "语音")


def hear(path: Path, ear=None) -> dict:
    """听他的一条语音（11-07 起先交给耳朵，dfy/ear.py）：{"text", "seconds", "cut", "by"}，耳朵听的多 "sound"、"cost"。
    没接耳朵、耳朵没听成就本地听写，没听成的原因记在 ear_error；本地也没听成抛 HearError。
    耳朵没听成却已经收了钱的（EarError 带着 cost），钱照记：本地听成了记在 cost，本地也没听成带在 HearError 里。"""
    from .ear import EarError  # 放在这里：听写子进程（python -m dfy.hear）用不着加载耳朵那一套
    if ear is not None:
        try:
            got = ear.voice(path.read_bytes())
            return {k: got[k] for k in ("text", "sound", "seconds", "cut", "cost")} | {"by": config.EAR_MODEL}
        except (EarError, OSError) as e:
            log.warning("耳朵没听成这条语音，换本地听写：%s", e)
            spent = getattr(e, "cost", 0.0)
            try:
                got = transcribe(path)
            except HearError as err:
                raise HearError(str(err), spent) from err
            return got | {"by": "whisper", "ear_error": str(e)} | ({"cost": spent} if spent else {})
    return transcribe(path) | {"by": "whisper"}


def transcribe(path: Path) -> dict:
    """听写一条语音：{"text", "seconds", "cut"}（cut：太长只听了前 HEAR_MAX_SECONDS 秒）。没听成抛 HearError。"""
    try:
        done = subprocess.run([sys.executable, "-m", "dfy.hear", str(path)], capture_output=True,
                              timeout=config.HEAR_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as e:
        raise HearError("听写太久了，没听完") from e
    except OSError as e:
        raise HearError(f"听写没跑起来：{e}") from e
    if done.returncode != 0:
        tail = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise HearError(tail[-1] if tail else f"听写出错（退出状态 {done.returncode}）")
    try:
        got = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
        return {"text": str(got["text"]), "seconds": float(got["seconds"]), "cut": bool(got["cut"])}
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise HearError(f"听写交回来的看不懂：{e}") from e


def _decode(path: Path):
    """ffmpeg 解成 16k 单声道 float32；不许网络协议，最多解 HEAR_MAX_SECONDS 再多一点（多出来就是太长了）。"""
    import numpy as np
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-protocol_whitelist", "file,pipe", "-threads", "1", "-i", str(path),
         "-t", str(config.HEAR_MAX_SECONDS + 1), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1"],
        capture_output=True, timeout=config.HEAR_TIMEOUT_SECONDS)
    if done.returncode != 0:
        why = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise HearError("解不开这段声音" + (f"（{why[-1][:200]}）" if why else ""))  # 一行：transcribe 只带回最后一行
    audio = np.frombuffer(done.stdout, np.float32)
    limit = config.HEAR_MAX_SECONDS * SAMPLE_RATE
    return audio[:limit], len(audio) > limit


def main(file: str) -> None:
    if not config.HEAR_MODEL_DIR.is_dir():
        raise HearError("身体里没装听写模型")
    audio, cut = _decode(Path(file))
    from faster_whisper import WhisperModel
    model = WhisperModel(str(config.HEAR_MODEL_DIR), device="cpu", compute_type="int8",
                         cpu_threads=config.HEAR_THREADS)
    segments, _ = model.transcribe(audio, vad_filter=True, beam_size=1)
    text = "".join(s.text for s in segments).strip()
    print(json.dumps({"text": text, "seconds": len(audio) / SAMPLE_RATE, "cut": cut}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except HearError as e:
        sys.exit(str(e))  # 原因写在 stderr 最后一行，transcribe 照实带回
