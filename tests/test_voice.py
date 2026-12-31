"""念中文的程序怎么收发。"""
import sys

import pytest

from deploy.voice.mandarin import Mandarin

FAKE = """
import sys
out = sys.stdout.buffer
out.write(b"ready\\n"); out.flush()
for line in sys.stdin.buffer:
    text = line.decode("utf-8").strip()
    if text == "死": sys.exit(3)
    body = ("念了" + text + "\\n第二行").encode("utf-8")
    out.write(b"ok %d\\n" % len(body) + body if text != "？" else "no 没有可读的文字\\n".encode("utf-8")); out.flush()
"""


def test_一行一句念不成还能接着念退出了会重新起(tmp_path):
    program = tmp_path / "fake.py"
    program.write_text(FAKE, encoding="utf-8")
    voice = Mandarin([sys.executable, program])
    assert voice.render("回来了\n吃饭").decode() == "念了回来了 吃饭\n第二行"
    with pytest.raises(ValueError, match="没有可读的文字"):
        voice.render("？")
    with pytest.raises(RuntimeError, match="退出了（3）"):
        voice.render("死")
    assert voice.render("好").decode() == "念了好\n第二行"
    voice.process.stdin.close()
    voice.process.wait()
