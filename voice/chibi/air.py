"""补 12 kHz 以上。tts/ 是 24 kHz 采样，12 kHz 往上全空，而 s、sh 最响的就在那一段。
纹理从她自己 7–11 kHz 的声音往上搬 5 kHz，每一刻每一小段该多响由小网络看 12 kHz 以下的样子定。12 kHz 以下不改。"""

import numpy as np
import torch
from scipy.signal import resample_poly
from torch import nn

N, HOP = 1024, 256  # 48 kHz 下 21 毫秒一窗
SHIFT = 108  # 往上搬多少格（5063 Hz）；是 4 的倍数，相位不用另修
BIN = 48000 / N
LOW = np.unique(np.round(np.geomspace(3, 11300 / BIN, 41)).astype(int))  # 看的频段的边，0.14–11.3 kHz
HIGH = np.round(np.array([12000, 12800, 13600, 14400, 15200, 16000]) / BIN).astype(int)  # 补的频段的边
WINDOW = torch.hann_window(N)


def _bands(power, edges):
    """每一段频率的平均能量 [段, 帧]。"""
    return torch.stack([power[a:b].mean(0) for a, b in zip(edges, edges[1:])])


class Air(nn.Module):
    """12 kHz 以下各段的 log 能量 [句, 段, 帧] → 12 kHz 以上各段该有的 log 能量，都相对这句话最响的一帧。"""

    def __init__(self, size=96):
        super().__init__()
        self.net = nn.Sequential(nn.Conv1d(len(LOW) - 1, size, 5, padding=2), nn.GELU(), nn.Dropout(0.1),
                                 nn.Conv1d(size, size, 5, padding=2), nn.GELU(), nn.Dropout(0.1),
                                 nn.Conv1d(size, len(HIGH) - 1, 3, padding=1))

    def forward(self, x):
        return self.net(x.clamp_min(-14) / 4 + 2) * 2 - 8


@torch.inference_mode()
def lift(x, net: Air):
    """24 kHz 的波形 → 补好高频的 48 kHz 波形。"""
    x = resample_poly(x, 2, 1).astype("float32")
    spectrum = torch.stft(torch.from_numpy(x), N, HOP, window=WINDOW, center=True, return_complex=True)
    seen = torch.log(_bands(spectrum.abs() ** 2, LOW) + 1e-9)
    top = seen.logsumexp(0).max()
    want = net((seen - top)[None])[0] + top

    a, b = HIGH[0], HIGH[-1]
    added = torch.zeros_like(spectrum)
    added[a:b] = spectrum[a - SHIFT:b - SHIFT]
    have = torch.log(_bands(added.abs() ** 2, HIGH) + 1e-9)
    gain = 0.5 * (want - have).clamp(-8, 8)
    # 段和段之间的增益按频率连起来，不留台阶
    middle = (HIGH[:-1] + HIGH[1:]) / 2
    where = np.interp(np.arange(a, b), middle, np.arange(len(middle)))
    lower = torch.from_numpy(np.minimum(where.astype(int), len(middle) - 2))
    part = torch.from_numpy(where).float()[:, None] - lower[:, None]
    added[a:b] *= torch.exp(gain[lower] * (1 - part) + gain[lower + 1] * part)
    return x + torch.istft(added, N, HOP, window=WINDOW, center=True, length=len(x)).numpy()
