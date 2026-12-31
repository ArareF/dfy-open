"""一段日语 → 48 kHz 的声音。长短、停顿、轻重、高低由 prosody.py 看着原文定，音色是 tts/ 的模型，最后修一遍、补高频。"""

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import torch

from . import tone_index
from .air import Air, lift
from .align import char_of_symbols
from .meaning import Meaning
from .polish import follow_level, refine
from .prosody import ProsodyNet
from .tts import infer
from .tts.text import finished, model_input, sentences
from .yomi.infer import load as load_reader
from .yomi.text import NothingToRead

VOICE = "fuyuka"  # 她的声音在出声模型里叫这个
GROUP_CHARS = 60  # 几句短话合在一起念，语气才连得上；太长就在句末断开
PEAK = 0.98
_FRACTION = re.compile(r"(?<![\d/])(\d+)/(\d+)(?![\d/])")


def groups(text: str) -> list[str]:
    """按句断开，再把挨着的短句合成一组一组。"""
    out: list[str] = []
    for sentence in sentences(finished(text)):
        if out and len(out[-1]) + len(sentence) <= GROUP_CHARS:
            out[-1] += sentence
        else:
            out.append(sentence)
    return out


def _load(path: Path):
    return torch.load(path, map_location="cpu", weights_only=True)  # 有的是在显卡上存下来的，没显卡的机器不写明就读不了


class Chibi:
    """从一个目录载入全部模型（缺哪几个文件先用 voice.chibi.missing 看）。一次念一段，后来的排队。"""

    def __init__(self, folder: Path, threads: int):
        torch.set_num_threads(threads)
        self.reader = load_reader(folder / "yomi")
        self.meaning = Meaning(folder / "text", threads)
        self.model = infer.load(folder / "tts")
        # 声码器在她的声音上另外练过，换掉 tts/ 里原来那份
        self.model.vocoder.load_state_dict(_load(folder / "vocoder.pt")["weights"])
        self.voice = self.model.config.voices.index(VOICE)
        self.prosody = ProsodyNet(self.model).eval()
        self.prosody.load_state_dict(_load(folder / "prosody.pt")["weights"])
        self.air = Air().eval()
        self.air.load_state_dict(_load(folder / "air.pt"))
        # 固定在一个线程里念：torch 给每个来念的线程各起一组计算线程，HTTP 一个请求一个线程，每句都重起要慢一成
        self._mouth = ThreadPoolExecutor(1)
        self._beside = ThreadPoolExecutor(1)  # 理解原文和读音互不依赖，同时跑省时间

    def render(self, text: str, tone: str | None = None) -> np.ndarray:
        """念一段，交回波形。没有能念的字就抛 ValueError。"""
        return self._mouth.submit(self._render, text, tone).result()

    def brighten(self, wave: np.ndarray) -> np.ndarray:
        """24 kHz 的波形补上 12 kHz 以上，交回 48 kHz。中文也用这个。"""
        return self._mouth.submit(self._brighten, wave).result()

    def _brighten(self, wave: np.ndarray) -> np.ndarray:
        wave = lift(wave, self.air)
        return wave / max(1, abs(wave).max() / PEAK)

    def _render(self, text: str, tone: str | None) -> np.ndarray:
        text = _FRACTION.sub(r"\2分の\1", text)  # 比分、进度（17/21）：不改的话读音模型会念成几月几日
        which, waves = tone_index(tone), []
        for part in groups(text):
            try:
                waves.append(self._speak(part, 1 + len(waves), which))
            except NothingToRead:
                continue
        if not waves:
            raise ValueError("没有可朗读的日语")
        return self._brighten(refine(np.concatenate(waves)))

    @torch.inference_mode()
    def _speak(self, text: str, seed: int, tone: int) -> np.ndarray:
        """念一组，交回 24 kHz 的波形。seed 只管噪声：同样的字每次念出来一模一样。"""
        model, c = self.model, self.model.config
        text = self.reader.prepare(text)
        thinking = self._beside.submit(self.meaning, text)
        reading = self.reader.read(text)
        symbols, ids, stress = model_input(reading.symbols, reading.pitch)
        chars = char_of_symbols(symbols, reading.at, len(text))
        understood = thinking.result()[chars][None]

        ids, stress, length = torch.tensor([ids]), torch.tensor([stress]), torch.tensor([len(ids)])
        voice, tone = torch.tensor([self.voice]), torch.tensor([tone])
        state, mask, timing = self.prosody.read(ids, stress, length, understood, tone)
        durations = self.prosody.frames(ids, mask, timing)
        hidden, _ = model.encode(ids, stress, length, voice)
        frames, keep, lengths = model.expand(hidden, durations, mask, voice)
        inner, own = infer.prosody(model, frames, keep, ids, durations)
        shape = self.prosody.shape(state, durations, tone)
        prosody = torch.stack((shape[..., 0], own[..., 1], shape[..., 1]), -1)  # 高低、轻重听韵律网络的，浊不浊听出声模型的

        acoustic = infer.acoustic(model, inner, prosody, keep)
        phase = infer.harmonic_phase(c, voice, lengths, acoustic.shape[1], seed)
        wave = infer.vocode(model, acoustic, prosody, lengths, infer.noise(lengths, c.hop, seed), phase)
        wave = infer.fade_edges(model, wave, ids, length, durations, lengths)[0].numpy()
        spoken = (model.phone_tokens[ids] & mask)[0].repeat_interleave(durations[0]).numpy()
        return follow_level(wave, prosody[0, :, 2].numpy(), spoken, c)
