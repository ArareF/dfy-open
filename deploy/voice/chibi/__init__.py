"""她念日语的模型 chibi：看着原文定怎么念，CPU 上一句一两百毫秒，出 48 kHz。

一段话怎么变成声音（speak.py 串起来）：
- yomi/      读音模型：文字 → 音素和声调，还有每一拍写在哪个字上。
- meaning.py 老师的文字模型：每个字在这句话里的意思。
- prosody.py 看着读音和意思，定每个音多长、哪里停多久、每一刻多高多响。
- tts/       出声的模型：音色在这里。
- polish.py  出声以后修音量、压停顿里的漏声、调亮度。
- air.py     补 12 kHz 以上。

yomi/ 和 tts/ 是官方代码里推理用到的那部分，各带自己的 LICENSE。模型文件不进仓库，全在一个目录里（FILES）。
这个文件不碰 torch：身体那边的测试也读它。
"""

from pathlib import Path

FILES = ("tts/config.json", "tts/model.safetensors", "vocoder.pt",
         "yomi/config.json", "yomi/model.safetensors", "yomi/words.tsv",
         "text/text8.onnx", "text/tokenizer.json", "text/tokenizer_config.json",
         "prosody.pt", "air.pt")
TONES = ("平常", "吐槽", "温柔", "困倦", "低落", "惊讶")  # 教过的语气，次序就是 prosody.pt 里的编号；名字和 dfy/config.py 的 VOICE_TONES 一致
RATE = 48000  # 出来的声音的采样率


def missing(folder: Path) -> list[str]:
    """模型目录里还缺哪几个文件。"""
    return [name for name in FILES if not (folder / name).is_file()]


def tone_index(name) -> int:
    """语气名 → 编号；没教过的、没给的都按「平常」念。"""
    return TONES.index(name) if name in TONES else 0
