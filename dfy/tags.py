"""认是什么声音（11-08 用户定）：listen 时除了 Gemini 写的，另附本地分类模型每 10 秒认出的几类声音和把握。

Gemini 收音频前降到 16 Kbps 单声道，环境声常认错声源（真停车场录音听成老风扇，提示词改了也一样）；
分类模型（CED-base，按 AudioSet 的 527 类）认持续的声源（嗡声、水、风、机器）比较准，两边对着看。
回响里的脚步、敲击它也认不出（11-08 实测原始脚步录音也听成火、雨），结果里照实告诉她。

在单独的进程里跑（python -m dfy.tags，16k 单声道 16 位 PCM 从 stdin 进），有时限，跑完就释放内存；
PCM 是耳朵已经解好、截好的那份（dfy/ear.py 的 clip），这里不再解码。模型在镜像里（config.TAGS_MODEL_DIR），
没有就不认（本机开发、测试）。回放时读数照记录喂回去（dfy/replay.py 的 ReplayEar）。
"""

import csv
import json
import subprocess
import sys

from . import config

MODEL = "model.onnx"


class TagError(RuntimeError):
    """没认成：原因照实告诉她，Gemini 写的照样交回。"""


def available() -> bool:
    return (config.TAGS_MODEL_DIR / MODEL).is_file()


def tag(pcm: bytes) -> list[dict]:
    """认一段（16k 单声道 16 位 PCM）：[{"at": 第几秒起, "top": [[类名, 把握], ...]}, ...]。没认成抛 TagError。"""
    try:
        done = subprocess.run([sys.executable, "-m", "dfy.tags"], input=pcm, capture_output=True,
                              timeout=config.TAGS_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as e:
        raise TagError("分类模型太久了，没认完") from e
    except OSError as e:
        raise TagError(f"分类模型没跑起来：{e}") from e
    if done.returncode != 0:
        tail = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise TagError(tail[-1][:200] if tail else f"分类模型出错（退出状态 {done.returncode}）")
    try:
        got = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
        return [{"at": int(w["at"]), "top": [[str(n), float(p)] for n, p in w["top"]]} for w in got]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise TagError(f"分类模型交回来的看不懂：{e}") from e


def windows(samples, score, labels: list[str]) -> list[dict]:
    """按 TAGS_WINDOW_SECONDS 一段段认（samples 是 float 波形，score 把一段变成每类的把握）。
    每段列最多 TAGS_TOP 类、把握不低于 TAGS_FLOOR，至少列最高的一类；最后不到 TAGS_MIN_SECONDS 的不认（只有这一段除外）。"""
    rate, step = config.EAR_SAMPLE_RATE, config.TAGS_WINDOW_SECONDS * config.EAR_SAMPLE_RATE
    out = []
    for start in range(0, len(samples), step):
        seg = samples[start:start + step]
        if out and len(seg) < config.TAGS_MIN_SECONDS * rate:
            break
        probs = [float(p) for p in score(seg)]
        ranked = sorted(range(len(probs)), key=lambda i: -probs[i])[:config.TAGS_TOP]
        top = [[labels[i], round(probs[i], 2)] for i in ranked if probs[i] >= config.TAGS_FLOOR] or \
              [[labels[ranked[0]], round(probs[ranked[0]], 2)]]
        out.append({"at": start // rate, "top": top})
    return out


def lines(tags: list[dict], seconds: float) -> str:
    """说给她的读数：一段一行，"0:00–0:10 Hum 0.50、Mains hum 0.35"。"""
    def at(s):
        return f"{int(s) // 60}:{int(s) % 60:02d}"
    rows = []
    for i, w in enumerate(tags):
        end = tags[i + 1]["at"] if i + 1 < len(tags) else seconds
        rows.append(f"{at(w['at'])}–{at(end)} " + "、".join(f"{n} {p:.2f}" for n, p in w["top"]))
    return "\n".join(rows)


def labels() -> list[str]:
    with open(config.TAGS_LABELS, encoding="utf-8", newline="") as f:
        return [row["display_name"] for row in csv.DictReader(f)]


def main() -> None:
    import numpy as np
    import onnxruntime as ort
    if not available():
        raise TagError("身体里没装分类模型")
    samples = np.frombuffer(sys.stdin.buffer.read(), np.int16).astype(np.float32) / 32768
    if not len(samples):
        raise TagError("这段声音是空的")
    options = ort.SessionOptions()
    options.intra_op_num_threads = config.TAGS_THREADS
    session = ort.InferenceSession(str(config.TAGS_MODEL_DIR / MODEL), options, providers=["CPUExecutionProvider"])
    names = labels()
    def score(seg):
        return session.run(None, {"waveform": seg[None, :]})[0][0]  # 官方导出的已经过了 sigmoid
    print(json.dumps(windows(samples, score, names), ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except TagError as e:
        sys.exit(str(e))  # 原因写在 stderr 最后一行，tag 照实带回
