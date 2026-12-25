"""出声以后的两道修整，都在 24 kHz 上：把轻重推到要求的样子（follow_level），再压停顿里的漏声、调亮度（refine）。"""

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import firwin

STEP = 240  # 控制量每 10 毫秒更新一次
SMOOTH = 960  # 在 40 毫秒里平滑
_BAND = firwin(35, [3000, 9000], fs=24000, pass_zero=False).astype("float32")


def follow_level(wave, want, spoken, config):
    """出声那几层不完全照着要求的响度念。逐帧量出差多少，把音量推过去（最多 6 分贝，前后约 0.08 秒内平滑），停顿里不动。
    wave [样本]，want [帧] 要求的响度（tts/ 的刻度），spoken [帧] 是不是在出声。只动音量，不碰音色。"""
    c, n = config, len(want)
    half = c.n_fft // 2
    square = np.concatenate([[0], np.cumsum(np.pad(wave[:n * c.hop].astype("float64"), (half, half)) ** 2)])
    start = np.arange(n) * c.hop
    have = 0.5 * np.log(np.maximum((square[start + c.n_fft] - square[start]) / c.n_fft, 1e-10))
    push = np.clip(want * c.energy_scale + c.energy_mean - have, -0.7, 0.7) * spoken
    push = np.convolve(np.pad(push, 3, "edge"), np.hanning(9)[1:-1] / 4, "valid")
    at = np.arange(len(wave)) / c.hop
    return (wave * np.exp(np.interp(at, np.arange(n), push))).astype("float32")


def refine(x):
    """停顿里压下漏出来的声音；3–9 kHz 按这一刻本来的亮度补一点或收一点。"""
    band = np.convolve(x, _BAND, "same")

    def power(a):
        return uniform_filter1d(a * a, SMOOTH)[::STEP].clip(1e-11)

    def gain(db):
        return np.interp(np.arange(len(x)), np.arange(len(db)) * STEP, 10 ** (db / 20)).astype("float32")

    whole = power(x)
    level = 10 * np.log10(whole / whole.max())
    brightness = 10 * np.log10(power(band) / whole)
    # 清辅音本来就亮，不再加；低声和强声之间的高频差别留着
    more = np.clip(1.4 + 0.21 * (brightness + 29), -2.6, 4.1) * np.clip((-brightness - 5) / 10, 0, 1)
    gate = np.clip((level + 38) / 18, -1, 0) * 15
    z = (x + band * (gain(more) - 1)) * gain(gate)
    return z / max(1, abs(z).max() / 0.98)
