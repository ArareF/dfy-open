"""韵律网络：看着读音和每个字的意思，定每个音多长、哪里停多久、每一刻多高多响。
结构照 tts/ 自己定长短和高低的那两段来，多接了原文的意思和语气；出声（音色）的那几层不归它。"""

import math

import torch
from torch import nn

from . import TONES
from .tts.model import ChibiTTS, Predictor, Stack, length_mask
from .tts.text import PITCH_VALUES, SYMBOLS

MEANING = 768  # meaning.py 给每个字的意思有多宽


class ProsodyNet(nn.Module):
    def __init__(self, model: ChibiTTS):
        super().__init__()
        c = model.config
        self.tokens = nn.Embedding(len(SYMBOLS), c.channels)
        self.stress = nn.Embedding(PITCH_VALUES, c.channels)
        self.voice = nn.Parameter(torch.empty(c.channels))
        self.text = nn.Sequential(nn.LayerNorm(MEANING), nn.Dropout(0.1), nn.Linear(MEANING, 384), nn.GELU(),
                                  nn.Dropout(0.1), nn.Linear(384, c.channels))
        self.tone = nn.Embedding(len(TONES), 2 * c.channels)  # 前一半管长短停顿，后一半管高低轻重
        self.encoder = Stack(c, c.encoder_layers)
        self.duration = Predictor(c, 2)
        self.frame_position = nn.Linear(3, c.channels)
        self.frame_voice = nn.Parameter(torch.empty(c.channels))
        self.prosody_stack = Stack(c, c.prosody_layers)
        self.head = nn.Linear(c.channels, 2)
        self.register_buffer("always", model.phone_tokens | model.edge_tokens, persistent=False)

    def read(self, tokens, stress, lengths, meaning, tone):
        """→ 每个符号的状态、哪些是真的、[log(1+帧数), 停不停]。"""
        mask = length_mask(lengths, tokens.shape[1])
        x = (self.tokens(tokens) + self.stress(stress) + self.voice + self.tone(tone)[:, None].chunk(2, -1)[0]
             + self.text(meaning))
        x = self.encoder(x * mask[..., None], mask)
        return x, mask, self.duration(x, mask)

    def frames(self, tokens, mask, timing):
        """每个符号占几帧。音素和首尾一定有，停顿只在判成要停时才有。"""
        n = torch.round(torch.expm1(timing[..., 0].clamp(0, math.log1p(400)))).long().clamp_min(1)
        return torch.where(self.always[tokens] | (timing[..., 1] > 0), n, torch.zeros_like(n)) * mask

    def shape(self, x, durations, tone):
        """按定好的长短铺开 → 每帧 [音高 log(Hz/200), 响度（tts/ 的刻度）]。"""
        frames, ends = durations.sum(1), durations.cumsum(1)
        size = int(frames.max())
        t = torch.arange(size)[None].expand(len(x), size).contiguous()
        i = torch.searchsorted(ends, t, right=True).clamp(max=durations.shape[1] - 1)
        own = durations.gather(1, i).clamp_min(1)
        within = ((t - (ends.gather(1, i) - durations.gather(1, i))).to(x.dtype) + 0.5) / own  # 这一帧在这个音里走到哪了
        keep = t < frames[:, None]
        place = self.frame_position(torch.stack((within, 1 - within, torch.log1p(own.to(x.dtype)) / 4), -1))
        y = x.gather(1, i[..., None].expand(-1, -1, x.shape[-1])) + place + self.frame_voice
        y = y + self.tone(tone)[:, None].chunk(2, -1)[1]
        return self.head(self.prosody_stack(y * keep[..., None], keep)) * keep[..., None]
