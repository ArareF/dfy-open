"""老师（Irodori）的文字模型，压成 8 位、用 onnxruntime 在 CPU 上跑：一句话 → 每个字在这句话里的意思。"""

import json
from pathlib import Path

import numpy as np
import onnxruntime
import torch
from tokenizers import Tokenizer

TAG = "[relaxed, conversational]"  # 韵律网络学的时候，每句前面都带着这个标签；念别的语气也不换


class Meaning:
    def __init__(self, folder: Path, threads: int):
        onnxruntime.disable_telemetry_events()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")  # 算完别占着核空转：出声那步正要用，6 核上会慢一倍
        self.net = onnxruntime.InferenceSession(str(folder / "text8.onnx"), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        settings = json.loads((folder / "tokenizer_config.json").read_text(encoding="utf-8"))
        self.bos = self.tokenizer.token_to_id(settings["bos_token"])

    def __call__(self, text: str) -> torch.Tensor:
        """text 是读音模型整理过的文字 → [字数, 768]。"""
        text = TAG + text
        encoded = self.tokenizer.encode(text, add_special_tokens=False)
        cover: list[int | None] = [None] * len(text)  # 每个字在第几个词块里
        for i, (start, end) in enumerate(encoded.offsets):
            for c in range(start, end):
                cover[c] = i
        last, at = 0, []
        for i in cover:
            last = last if i is None else i  # 没有词块盖到的字跟着前一个
            at.append(last + 1)  # 第 0 个是 bos
        ids = np.array([[self.bos] + encoded.ids], dtype=np.int64)
        states = self.net.run(None, {"ids": ids, "mask": np.ones_like(ids)})[0]
        return torch.from_numpy(states.reshape(ids.shape[1], -1)[at[len(TAG):]])
