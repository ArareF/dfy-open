"""听一段有没有人声（12-11）：麦克风那一路录到的先在本地听一下，没人说话就不交给耳朵（dfy/relay.py）。

用 faster-whisper 自带的 Silero VAD（镜像里已经装着，模型就在它的包里），onnxruntime 在 CPU 上跑，
一段 30 秒的几十毫秒，不出网、不花钱。第一次用时才加载，之后一直留着。
在通道的几个线程里同时用：推理加一把锁，一次只跑一段。
出了任何错都当有人声：宁可多花一次钱交给耳朵，也不能把他说的话漏掉。
"""

import logging
import threading

from . import config

log = logging.getLogger(__name__)
_lock = threading.Lock()


def has_speech(pcm: bytes) -> bool:
    """pcm：16 位单声道裸 PCM，采样率 PET_SOUND_RATE（客户端送来的那份）。"""
    if not pcm.strip(b"\x00"):
        return False
    try:
        import numpy as np
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], "<i2").astype(np.float32) / 32768.0
        options = VadOptions(threshold=config.VAD_THRESHOLD, min_speech_duration_ms=config.VAD_MIN_SPEECH_MS)
        with _lock:
            return bool(get_speech_timestamps(samples, options, sampling_rate=config.PET_SOUND_RATE))
    except Exception as e:  # 系统边界：没装、模型坏了、推理出错，一律当有人声
        log.warning("听不出有没有人声，照样交给耳朵：%s", e)
        return True
