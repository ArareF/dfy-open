# 改自 chibi-tts 3434ee5（https://github.com/simulacra-inc/chibi-tts，Apache-2.0，见同目录 LICENSE）：只留推理用到的部分。
"""The checkpoint's settings, and reading a checkpoint.

A checkpoint is a folder: ``model.safetensors`` (float32, under the names of ``model.py``) and ``config.json``, which
holds ``format``, ``model``, the identity (``name``, ``version``, ``license``, ``source``, ``data``), the training
``step``, what the model reads (``input``) and every field of ``Config``.
"""
from dataclasses import dataclass, fields
import json
from pathlib import Path

from safetensors.torch import load_file

from .text import identity as input_identity

FORMAT = 1
MODEL = "chibi-tts"
IDENTITY = ("name", "version", "license", "source", "data")


@dataclass(frozen=True)
class Config:
    voices: tuple[str, ...]
    sample_rate: int = 24000
    hop: int = 256
    n_fft: int = 1024
    n_mels: int = 80
    f0_min: float = 50.0
    f0_max: float = 1100.0
    # Silence kept around the speech when features are made (seconds), and the level below the loudest hop that counts
    # as silence.
    edge_lead: float = 0.15
    edge_trail: float = 0.25
    edge_threshold_db: float = 40.0
    channels: int = 192
    heads: int = 4
    feedforward: int = 640
    kernel: int = 7
    encoder_layers: int = 4
    prosody_layers: int = 2
    acoustic_layers: int = 5
    dropout: float = 0.1
    predictor_channels: int = 128
    synth_fft: int = 512
    synth_hop: int = 128
    noise_fft: int = 256
    noise_hop: int = 64
    cep_causal: int = 80
    cep_anti: int = 16
    noise_cep: int = 32
    harmonic_limit: float = 0.47
    # Radians of phase noise in the harmonic filter per voice, at synthesis only. It ramps in from phase_noise_start to
    # phase_noise_full Hz and is smoothed over phase_noise_smooth steps.
    phase_noise: tuple[float, ...] = ()
    phase_noise_start: float = 500.0
    phase_noise_full: float = 2000.0
    phase_noise_smooth: int = 2
    max_tokens: int = 512
    max_frames: int = 3000
    mel_mean: float = -5.0
    mel_scale: float = 5.0
    energy_mean: float = -4.0
    energy_scale: float = 2.0
    pitch_reference_hz: float = 200.0

    def __post_init__(self):
        object.__setattr__(self, "voices", tuple(self.voices))
        object.__setattr__(self, "phase_noise", tuple(float(v) for v in self.phase_noise) or (0.0,) * len(self.voices))
        if not self.voices or len(set(self.voices)) != len(self.voices):
            raise ValueError("voice names must be unique and there must be one")
        if self.channels % self.heads or (self.channels // self.heads) % 2:
            raise ValueError("channels must be divisible by heads with an even head width")
        for fft, hop in ((self.synth_fft, self.synth_hop), (self.noise_fft, self.noise_hop)):
            if fft != 4 * hop or self.hop % hop:
                raise ValueError("synthesis windows need 4x overlap and a hop dividing the acoustic hop")
        if self.cep_causal + self.cep_anti >= self.synth_fft // 2 or self.noise_cep >= self.noise_fft // 2:
            raise ValueError("cepstrum orders must be well below half the synthesis FFT size")
        if min(self.encoder_layers, self.prosody_layers, self.acoustic_layers, self.kernel) < 1 or not self.kernel % 2:
            raise ValueError("layer counts must be positive and the kernel odd")
        if min(self.mel_scale, self.energy_scale) <= 0 or not 0 < self.harmonic_limit < 0.5:
            raise ValueError("invalid normalization scale or harmonic limit")
        if len(self.phase_noise) != len(self.voices) or min(self.phase_noise) < 0:
            raise ValueError("phase_noise needs one non-negative value per voice")
        if not 0 <= self.phase_noise_start < self.phase_noise_full or self.phase_noise_smooth < 0:
            raise ValueError("phase noise needs 0 <= start < full and a non-negative smoothing")

    @classmethod
    def from_dict(cls, value):
        """Every field must be given: nothing is filled in from a default."""
        names = {f.name for f in fields(cls)}
        missing, extra = names - set(value), set(value) - names
        if missing or extra:
            raise ValueError(f"configuration fields missing {sorted(missing)}, unknown {sorted(extra)}")
        return cls(**value)


def load(folder):
    """``(config, weights)`` of a checkpoint folder."""
    path = Path(folder) / "config.json"
    card = json.loads(path.read_text(encoding="utf-8"))
    if card.get("format") != FORMAT or card.get("model") != MODEL:
        raise ValueError(f"{path} is not a {MODEL} checkpoint of format {FORMAT}")
    if card.get("input") != input_identity():
        raise ValueError(f"{path} reads {card.get('input')}, not {input_identity()}")
    names = {f.name for f in fields(Config)}
    unknown = set(card) - names - {"format", "model", "step", "input", *IDENTITY}
    if unknown:
        raise ValueError(f"{path} has keys this version does not know: {sorted(unknown)}")
    config = Config.from_dict({key: value for key, value in card.items() if key in names})
    return config, load_file(str(Path(folder) / "model.safetensors"))
