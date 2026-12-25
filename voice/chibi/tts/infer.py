# 改自 chibi-tts 3434ee5（https://github.com/simulacra-inc/chibi-tts，Apache-2.0，见同目录 LICENSE）：只留推理用到的部分。
"""The stages from the prosody to 24 kHz audio. ``voice/chibi/speak.py`` calls them in order; the same inputs and seed give
the same samples."""
import math

import torch
from torch import nn
from torch.nn import functional as F

from . import config as checkpoint
from .model import ChibiTTS


def load(folder):
    """The model of a checkpoint folder."""
    config, weights = checkpoint.load(folder)
    model = ChibiTTS(config)
    model.load_state_dict(weights)
    return model.eval()


def prosody(model, frames, frame_mask, ids, durations):
    """``(hidden, prosody)``: log pitch, voicing logit and energy per frame. Vowels are voiced, even where the voicing
    predictor learned the pitch tracker's misses."""
    hidden, predicted = model.predict_prosody(frames, frame_mask)
    ends = durations.cumsum(1)
    frame = torch.arange(frames.shape[1], device=ids.device)[None].expand(ids.shape[0], -1).contiguous()
    owner = torch.searchsorted(ends, frame, right=True).clamp(max=ids.shape[1] - 1)
    vowel = model.vowel_tokens[ids].gather(1, owner) & frame_mask
    predicted = torch.cat((predicted[..., :1], torch.where(vowel, predicted[..., 1].clamp_min(2.0), predicted[..., 1])[..., None],
                           predicted[..., 2:]), dim=-1)
    return hidden, predicted


def acoustic(model, prosody_hidden, prosody, frame_mask):
    return model.decode(prosody_hidden, model.hard_prosody(prosody), frame_mask)


def noise(frame_lengths, hop, seed):
    """White noise for the noise branch. Each row is drawn at its own length, so batching never changes its audio."""
    return nn.utils.rnn.pad_sequence([torch.randn(int(n) * hop, generator=torch.Generator().manual_seed(seed + row))
                                      for row, n in enumerate(frame_lengths)], batch_first=True)


def phase_noise_white(frame_lengths, frames, config, seed):
    """White noise for ``phase_field``, each row drawn at its own length so batching never changes it."""
    c = config
    steps, smooth, bins = c.hop // c.synth_hop, c.phase_noise_smooth, c.synth_fft // 2 + 1
    rows = [torch.randn(steps * int(n) + 3 + 2 * smooth, bins, generator=torch.Generator().manual_seed(seed + 104729 + row))
            for row, n in enumerate(frame_lengths)]
    white = nn.utils.rnn.pad_sequence(rows, batch_first=True)
    return F.pad(white, (0, 0, 0, steps * frames + 3 + 2 * smooth - white.shape[1]))


def phase_field(white, depth, config):
    """Phase noise for the harmonic filter in radians [B, steps, bins] from white noise [B, steps + 2 * smooth, bins]:
    smoothed over time with a unit-norm Hann kernel, scaled by each row's ``depth`` [B] and ramped in from
    ``phase_noise_start`` to ``phase_noise_full`` Hz."""
    c = config
    width = 2 * c.phase_noise_smooth + 1
    kernel = torch.hann_window(width + 2, dtype=torch.float64)[1:-1]
    kernel = (kernel / kernel.norm()).tolist()
    steps = white.shape[1] - (width - 1)
    # Shifted copies summed in this order: the published samples were made so.
    smoothed = sum(weight * white[:, j:j + steps] for j, weight in enumerate(kernel))
    hz = torch.arange(white.shape[-1], device=white.device, dtype=white.dtype) * (c.sample_rate / c.synth_fft)
    ramp = ((hz - c.phase_noise_start) / (c.phase_noise_full - c.phase_noise_start)).clamp(0, 1)
    return smoothed * depth.to(white.dtype)[:, None, None] * ramp


def harmonic_phase(config, voices, frame_lengths, frames, seed):
    """The phase noise of the voices' rows, or None when none of them has any."""
    depth = torch.tensor(config.phase_noise, device=voices.device)[voices]
    if not bool((depth > 0).any()):
        return None
    white = phase_noise_white(frame_lengths, frames, config, seed).to(voices.device)
    return phase_field(white, depth, config)


def vocode(model, acoustic, prosody, frame_lengths, noise, phase):
    return model.vocoder(acoustic, model.frequency(prosody[..., 0]), frame_lengths, noise=noise.to(acoustic.device),
                         harmonic_phase=phase)


def edge_gain(lead, trail, total, samples, hop):
    """Per-sample gain [B, samples] that silences the edge tokens: 0 in the first quarter of the leading silence and a
    raised-cosine rise in its second, the mirror image at the end. ``lead`` and ``trail`` are the frames of the edge
    tokens [B] and ``total`` the frames of each utterance [B]."""
    position = torch.arange(samples, device=lead.device, dtype=torch.float32)[None]
    quarter_lead = (lead.float() * hop / 4)[:, None]
    quarter_trail = (trail.float() * hop / 4)[:, None]
    end = (total.float() * hop)[:, None]
    up = torch.where(quarter_lead > 0, (position - quarter_lead) / quarter_lead.clamp_min(1.0), torch.ones_like(position))
    down = torch.where(quarter_trail > 0, (end - quarter_trail - position) / quarter_trail.clamp_min(1.0), end - position)
    return (0.5 - 0.5 * torch.cos(math.pi * up.clamp(0, 1))) * (0.5 - 0.5 * torch.cos(math.pi * down.clamp(0, 1)))


def fade_edges(model, wave, ids, lengths, durations, frame_lengths):
    last = (lengths - 1).clamp_min(0)[:, None]
    lead = torch.where(model.edge_tokens[ids[:, 0]], durations[:, 0], torch.zeros_like(durations[:, 0]))
    trail = torch.where(model.edge_tokens[ids.gather(1, last)[:, 0]], durations.gather(1, last)[:, 0], torch.zeros_like(lead))
    return wave * edge_gain(lead, trail, frame_lengths, wave.shape[1], model.config.hop).to(wave.dtype)
