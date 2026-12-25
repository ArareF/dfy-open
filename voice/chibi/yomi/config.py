# 改自 chibi-yomi d288b12（https://github.com/simulacra-inc/chibi-yomi，Apache-2.0，见同目录 LICENSE）：只留推理用到的部分。
"""A checkpoint: a folder with model.safetensors (float32, under the names model.py gives) and config.json, which holds
the identity, the training data's credits and every constant the computation uses, and nothing else; reading refuses a
missing or unknown key. The English word dictionary is a file of its own (text.load_dictionary)."""
import json
from pathlib import Path

from safetensors.torch import load_file

from .model import NETWORK

FORMAT = 2
MODEL = "chibi-yomi"
IDENTITY = ("format", "model", "name", "version", "license", "source", "data")
TEXT = ("layout", "chars", "tokens", "moras", "boundaries")
KEYS = IDENTITY + NETWORK + TEXT


def check(config):
    missing, unknown = set(KEYS) - set(config), set(config) - set(KEYS)
    if missing or unknown:
        raise ValueError(f"config.json: missing {sorted(missing)}, unknown {sorted(unknown)}")
    if config["format"] != FORMAT or config["model"] != MODEL:
        raise ValueError(f"config.json is {config['model']} format {config['format']}, not {MODEL} format {FORMAT}")
    if config["chars"][:2] != ["<pad>", "<unk>"] or config["moras"][:2] != ["<pad>", "<unk>"]:
        raise ValueError("config.json: the character and mora tables must start with <pad> and <unk>")
    if config["tokens"][0] != "<blank>":
        raise ValueError("config.json: the token table must start with <blank>")


def read(folder):
    """-> (config, state dict)."""
    folder = Path(folder)
    config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    check(config)
    return config, load_file(folder / "model.safetensors")
