# 改自 chibi-yomi d288b12（https://github.com/simulacra-inc/chibi-yomi，Apache-2.0，见同目录 LICENSE）：只留推理用到的部分。
"""The network: a Transformer over the characters of a sentence and two heads.

* The reading head widens each character into ``k`` slots, runs a Transformer over the slots, and gives each slot a
  kana or a blank (CTC).
* The accent head is a Transformer decoder over the moras of the reading that attends to the characters. For each
  mora it gives whether the pitch falls after it, the boundary after it, and, for a ウ after an o or an イ after an
  e, whether it is said as a long vowel. In training it gets the moras of the true reading; in use, those the reading
  head read.
"""
import torch
from torch import nn

NETWORK = ("d", "emb", "layers", "slot_layers", "heads", "ff", "k", "max_chars", "accent_layers", "accent_ff",
           "accent_max_moras", "activation", "layer_norm_eps", "dropout")

class AccentHead(nn.Module):
    def __init__(self, n_moras, n_boundaries, d, layers, heads, ff, max_moras, activation, layer_norm_eps, dropout):
        super().__init__()
        self.embed = nn.Embedding(n_moras, d)
        self.pos = nn.Embedding(max_moras, d)
        layer = nn.TransformerDecoderLayer(d, heads, ff, dropout, activation, layer_norm_eps, batch_first=True,
                                           norm_first=True)
        self.decoder = nn.TransformerDecoder(layer, layers)
        self.norm = nn.LayerNorm(d, eps=layer_norm_eps)
        self.fall = nn.Linear(d, 2)
        self.boundary = nn.Linear(d, n_boundaries)
        self.long = nn.Linear(d, 2)

    def forward(self, moras, mora_mask, memory, memory_mask):
        """-> the logits of (falls, boundaries, long vowels) of each mora."""
        positions = torch.arange(moras.shape[1], device=moras.device)
        y = self.embed(moras) + self.pos(positions)[None]
        y = self.decoder(y, memory, tgt_key_padding_mask=~mora_mask, memory_key_padding_mask=~memory_mask)
        y = self.norm(y)
        return self.fall(y), self.boundary(y), self.long(y)


class ChibiYomi(nn.Module):
    def __init__(self, n_chars, n_tokens, n_moras, n_boundaries, d, emb, layers, slot_layers, heads, ff, k,
                 max_chars, accent_layers, accent_ff, accent_max_moras, activation, layer_norm_eps, dropout):
        super().__init__()
        self.k = k
        # the character table has about 10,000 entries: a narrow embedding widened to d leaves more for the layers
        self.embed = nn.Sequential(nn.Embedding(n_chars, emb), nn.Linear(emb, d, bias=False))
        self.pos = nn.Embedding(max_chars, d)

        def layer():
            return nn.TransformerEncoderLayer(d, heads, ff, dropout, activation, layer_norm_eps, batch_first=True,
                                              norm_first=True)

        self.encoder = nn.TransformerEncoder(layer(), layers, enable_nested_tensor=False)
        self.expand = nn.Linear(d, k * d)
        self.slot = nn.Embedding(k, d)
        self.slot_encoder = nn.TransformerEncoder(layer(), slot_layers, enable_nested_tensor=False)
        self.norm = nn.LayerNorm(d, eps=layer_norm_eps)
        self.out = nn.Linear(d, n_tokens)
        self.accent = AccentHead(n_moras, n_boundaries, d, accent_layers, heads, accent_ff, accent_max_moras,
                                 activation, layer_norm_eps, dropout)

    @classmethod
    def from_config(cls, config):
        return cls(len(config["chars"]), len(config["tokens"]), len(config["moras"]), len(config["boundaries"]),
                   **{key: config[key] for key in NETWORK})

    def encode(self, chars, mask):
        """chars: (B, T) character ids, mask: (B, T), True where there is a character -> (B, T, d)."""
        positions = torch.arange(chars.shape[1], device=chars.device)
        x = self.embed(chars) + self.pos(positions)[None]
        return self.encoder(x, src_key_padding_mask=~mask)

    def read(self, x, mask):
        """The characters' features -> (B, T*k, tokens) log-probabilities and the (B, T*k) mask of the slots."""
        b, t, _ = x.shape
        y = self.expand(x).view(b, t * self.k, -1)
        y = y + self.slot(torch.arange(self.k, device=x.device)).repeat(t, 1)[None]
        slots = mask.repeat_interleave(self.k, dim=1)
        y = self.slot_encoder(y, src_key_padding_mask=~slots)
        return self.out(self.norm(y)).log_softmax(-1), slots


def ctc_greedy(best, tokens, k):
    """The likeliest token of each slot, without repeats and blanks (token 0) -> the kana, and for each of them the
    character it was written at (a character has ``k`` slots)."""
    previous, kana, at = 0, "", []
    for slot, index in enumerate(best):
        if index != previous and index != 0:
            kana += tokens[index]
            at += [slot // k] * len(tokens[index])
        previous = index
    return kana, at
