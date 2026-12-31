# 改自 chibi-yomi d288b12（https://github.com/simulacra-inc/chibi-yomi，Apache-2.0，见同目录 LICENSE）：只留推理用到的部分。
"""Reading a sentence with a checkpoint and its English word dictionary, stage by stage:

text -> prepare (NFKC, the dictionary's words as kana) -> char_ids -> encode -> the kana of each slot (greedy CTC)
-> mora_ids -> accent (falls, boundaries, long vowels) -> text.assemble (the reading with marks) -> text.layer1.
"""
from dataclasses import dataclass
from pathlib import Path

import torch

from . import config as checkpoint
from .model import ChibiYomi, ctc_greedy
from .text import LAYOUT, NothingToRead, assemble, layer1, load_dictionary, normalize, split_moras, substitute


@dataclass(frozen=True)
class Reading:
    symbols: list       # layer 1 (layout ja-l1-1)
    pitch: list         # for each symbol, 0 to 3
    at: list            # for each mora, the character of the text it was written at


class Reader:
    def __init__(self, config, state, words):
        if config["layout"] != LAYOUT:
            raise ValueError(f"the checkpoint gives layout {config['layout']}, this code {LAYOUT}")
        self.config = config
        self.model = ChibiYomi.from_config(config)
        self.model.load_state_dict(state)
        self.model.eval()
        self.chars = {c: i for i, c in enumerate(config["chars"])}
        self.moras = {m: i for i, m in enumerate(config["moras"])}
        self.words = words

    def prepare(self, text):
        return substitute(normalize(text), self.words)

    @staticmethod
    def _ids(items, table):
        """-> (1, N) ids (<unk> for items not in the table) and the mask."""
        ids = torch.tensor([[table.get(x, table["<unk>"]) for x in items]], dtype=torch.long)
        return ids, torch.ones_like(ids, dtype=torch.bool)

    @torch.inference_mode()
    def read(self, text):
        """A prepared sentence -> Reading. Raises NothingToRead when its reading has no kana."""
        if len(text) > self.config["max_chars"]:
            raise ValueError(f"a sentence of {len(text)} characters is longer than the model's {self.config['max_chars']}")
        ids, mask = self._ids(text, self.chars)
        memory = self.model.encode(ids, mask)
        log_probs, _ = self.model.read(memory, mask)
        kana, at = ctc_greedy(log_probs[0].argmax(-1).tolist(), self.config["tokens"], self.config["k"])
        moras = split_moras(kana)
        if not moras:
            raise NothingToRead("nothing to read")
        fall, boundary, long = self.model.accent(*self._ids(moras, self.moras), memory, mask)
        tokens = assemble(moras, fall[0].argmax(-1).tolist(), boundary[0].argmax(-1).tolist(), self.config["boundaries"])
        symbols, pitch = layer1(text, tokens, [bool(v) for v in long[0].argmax(-1).tolist()])
        starts, i = [], 0
        for mora in moras:
            starts.append(at[i])
            i += len(mora)
        return Reading(symbols, pitch, starts)


def load(folder):
    """A checkpoint folder with its dictionary words.tsv -> Reader."""
    return Reader(*checkpoint.read(folder), load_dictionary(Path(folder) / "words.tsv"))
