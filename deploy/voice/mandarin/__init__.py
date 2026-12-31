"""她念中文的程序：单独一个进程常开着，一行一句递进去，拿回 24 kHz 的 WAV。一句 0.2 秒左右，占一个核。

程序的源码在 say/，编好的和模型一起放在模型目录里（FILES），不进仓库。
"""

import subprocess
from pathlib import Path

FILES = ("mandarin/fuyuka", "mandarin/fuyuka-q8.gguf")


class Mandarin:
    def __init__(self, program: Path | list):
        self.program = program if isinstance(program, list) else [program]
        self._start()

    def _start(self) -> None:
        self.process = subprocess.Popen([*self.program, "--serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self._line()  # ready

    def _line(self) -> str:
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(f"念中文的程序退出了（{self.process.wait()}）")
        return line.decode("utf-8").strip()

    def render(self, text: str) -> bytes:
        """念一段，交回 WAV。没有能念的字就抛 ValueError。"""
        if self.process.poll() is not None:
            self._start()
        self.process.stdin.write((" ".join(text.split()) + "\n").encode("utf-8"))
        self.process.stdin.flush()
        state, rest = self._line().split(" ", 1)
        if state == "no":
            raise ValueError(rest)
        return self.process.stdout.read(int(rest))
