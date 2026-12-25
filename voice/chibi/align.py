"""每个音素来自原文哪个字：韵律网络要拿着这个字的意思定这个音怎么念。"""

from .tts.text import BOS, EOS, MORA_END, PHONE_SET, SP


def char_of_symbols(symbols, mora_chars: list[int], length: int) -> list[int]:
    """symbols 是出声模型读的一串符号，mora_chars 是每一拍写在第几个字上，length 是原文几个字 → 每个符号对应第几个字。"""
    out, mora = [], 0
    for s in symbols:
        out.append(mora_chars[min(mora, len(mora_chars) - 1)])
        if s in MORA_END:
            mora += 1
    for i, s in enumerate(symbols):
        if s in PHONE_SET:
            continue
        if s == BOS:
            out[i] = 0
        elif s == EOS:
            out[i] = length - 1
        elif s == SP:
            out[i] = out[i - 1]
        else:  # 停顿、问号、叹号：落在下一个字前面那个字符上，也就是标点自己
            following = out[i + 1] if symbols[i + 1] in PHONE_SET else length
            out[i] = max(out[i - 1], following - 1)
    return out
