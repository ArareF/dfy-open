# 改自 chibi-yomi d288b12（https://github.com/simulacra-inc/chibi-yomi，Apache-2.0，见同目录 LICENSE）：只留推理用到的部分。
"""The model's text processing: kana and moras, units and the English word dictionary, the reading notation and layer 1.

A reading is katakana with three marks: ' after the mora the pitch falls after (none in a flat phrase, at the end of
an odaka phrase), / between accent phrases and _ between phrases with a pause.
"""
import re
import unicodedata
from pathlib import Path

LAYOUT = "ja-l1-1"
DICTIONARY = "chibi-yomi-words 2"
WORD = re.compile(r"[A-Za-z]{4,}")
PHRASE = re.compile(r"[A-Za-z]+(?: [A-Za-z]+)+")
# The Latin letters other than ASCII ones, as ranges of a character class. A run of ASCII letters beside one of them or
# beside a combining mark is a piece of a longer word (the rich of Zürich), which the dictionary does not replace.
OTHER_LATIN = "À-ÖØ-öø-ɏḀ-ỿ"
LETTERS = re.compile(rf"[A-Za-z{OTHER_LATIN}̀-ͯ]+")
DIGITS = set("0123456789")
KANA_ONLY = re.compile(r"[ァ-ヺー]+")

# Units written in letters, read in place of the letters when they come right after a number (a space between them is
# dropped), since the model misreads many of them (12kV as ケーブイト, 12GW as ゴールデンウィーク). Only units of two or
# more letters that mean nothing else after a number are here, matched in their exact case; single letters (5G, 4K,
# 2B), the units read two ways (cm: センチ and センチメートル) and those the model reads right are left to the model.
UNITS = {
    "ft": "フィート", "yd": "ヤード", "oz": "オンス", "lb": "ポンド", "lbs": "ポンド", "kL": "キロリットル",
    "ms": "ミリ秒", "sec": "秒", "min": "分", "mph": "マイル毎時",
    "kV": "キロボルト", "mA": "ミリアンペア", "Wh": "ワットアワー", "mAh": "ミリアンペアアワー", "mH": "ミリヘンリー",
    "kPa": "キロパスカル", "MPa": "メガパスカル", "GPa": "ギガパスカル", "atm": "気圧", "bar": "バール",
    "kB": "キロバイト", "bps": "ビーピーエス", "kbps": "キロビーピーエス", "Mbps": "メガビーピーエス",
    "Gbps": "ギガビーピーエス",
    "kJ": "キロジュール", "MJ": "メガジュール", "cal": "カロリー",
    "eV": "エレクトロンボルト", "keV": "キロエレクトロンボルト", "MeV": "メガエレクトロンボルト",
    "GeV": "ギガエレクトロンボルト", "TeV": "テラエレクトロンボルト",
    "Da": "ダルトン", "kDa": "キロダルトン", "lx": "ルクス", "lm": "ルーメン", "px": "ピクセル", "pt": "ポイント",
    "Gy": "グレイ", "mGy": "ミリグレイ", "Sv": "シーベルト", "mSv": "ミリシーベルト", "Bq": "ベクレル",
    "kBq": "キロベクレル", "kN": "キロニュートン",
}

SMALL = set("ァィゥェォャュョヮ")
ONE = {
    "ア": "a", "イ": "i", "ウ": "u", "エ": "e", "オ": "o",
    "カ": "k a", "キ": "k i", "ク": "k u", "ケ": "k e", "コ": "k o",
    "ガ": "g a", "ギ": "g i", "グ": "g u", "ゲ": "g e", "ゴ": "g o",
    "サ": "s a", "シ": "sh i", "ス": "s u", "セ": "s e", "ソ": "s o",
    "ザ": "z a", "ジ": "j i", "ズ": "z u", "ゼ": "z e", "ゾ": "z o",
    "タ": "t a", "チ": "ch i", "ツ": "ts u", "テ": "t e", "ト": "t o",
    "ダ": "d a", "ヂ": "j i", "ヅ": "z u", "デ": "d e", "ド": "d o",
    "ナ": "n a", "ニ": "n i", "ヌ": "n u", "ネ": "n e", "ノ": "n o",
    "ハ": "h a", "ヒ": "h i", "フ": "f u", "ヘ": "h e", "ホ": "h o",
    "バ": "b a", "ビ": "b i", "ブ": "b u", "ベ": "b e", "ボ": "b o",
    "パ": "p a", "ピ": "p i", "プ": "p u", "ペ": "p e", "ポ": "p o",
    "マ": "m a", "ミ": "m i", "ム": "m u", "メ": "m e", "モ": "m o",
    "ヤ": "y a", "ユ": "y u", "ヨ": "y o",
    "ラ": "r a", "リ": "r i", "ル": "r u", "レ": "r e", "ロ": "r o",
    "ワ": "w a", "ヰ": "i", "ヱ": "e", "ヲ": "o", "ン": "N", "ッ": "cl", "ヴ": "v u",
    "ヷ": "v a", "ヸ": "v i", "ヹ": "v e", "ヺ": "v o",
    "ァ": "a", "ィ": "i", "ゥ": "u", "ェ": "e", "ォ": "o", "ャ": "y a", "ュ": "y u", "ョ": "y o", "ヮ": "w a",
}
TWO = {}
for _head, _consonant in [("キ", "ky"), ("ギ", "gy"), ("シ", "sh"), ("ジ", "j"), ("チ", "ch"), ("ニ", "ny"),
                          ("ヒ", "hy"), ("ビ", "by"), ("ピ", "py"), ("ミ", "my"), ("リ", "ry"), ("ヂ", "j")]:
    for _small, _vowel in [("ャ", "a"), ("ュ", "u"), ("ョ", "o"), ("ェ", "e")]:
        TWO[_head + _small] = f"{_consonant} {_vowel}"
TWO.update({
    "ファ": "f a", "フィ": "f i", "フェ": "f e", "フォ": "f o", "フュ": "fy u", "フャ": "fy a", "フョ": "fy o",
    "ティ": "t i", "ディ": "d i", "トゥ": "t u", "ドゥ": "d u", "テュ": "ty u", "デュ": "dy u",
    "テャ": "ty a", "テョ": "ty o", "デャ": "dy a", "デョ": "dy o",
    "ウィ": "w i", "ウェ": "w e", "ウォ": "w o",
    "ヴァ": "v a", "ヴィ": "v i", "ヴェ": "v e", "ヴォ": "v o",
    "ツァ": "ts a", "ツィ": "ts i", "ツェ": "ts e", "ツォ": "ts o",
    "スィ": "s i", "ズィ": "z i", "イェ": "y e",
    "クァ": "kw a", "クィ": "kw i", "クェ": "kw e", "クォ": "kw o", "クヮ": "kw a",
    "グァ": "gw a", "グィ": "gw i", "グェ": "gw e", "グォ": "gw o", "グヮ": "gw a",
})
VOWELS = set("aiueo")


def normalize(text):
    """NFKC, so that full-width digits and letters become half-width."""
    return unicodedata.normalize("NFKC", text)


class NothingToRead(ValueError):
    """A sentence whose reading has no kana (only symbols or emoji)."""


def check_word(word, reading):
    """-> the dictionary's key for ``word``. A word is four or more ASCII letters, since shorter ones can change their
    reading with their case (IT and it); a phrase is two or more words of any length joined by single spaces (thank
    you), read as a whole. A reading is katakana and ー that moras_of reads on its own, so it does not start with ー,
    whose vowel would come from the word before it."""
    if not (WORD.fullmatch(word) or PHRASE.fullmatch(word)) or not KANA_ONLY.fullmatch(reading):
        raise ValueError(f"not a word of four or more letters or a phrase, and its katakana: {word!r} {reading!r}")
    try:
        moras_of(reading)
    except ValueError as e:
        raise ValueError(f"a reading layer 1 cannot read: {word!r} {reading!r} ({e})") from e
    return word.lower()


def load_dictionary(path):
    """An English word dictionary: the line chibi-yomi-words 2, then a word or phrase, a tab and its kana a line ->
    {word or phrase in lower case: kana}."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != DICTIONARY:
        raise ValueError(f"{path} does not start with the line {DICTIONARY}")
    words = {}
    for number, line in enumerate(lines[1:], 2):
        parts = line.split("\t")
        if len(parts) != 2:
            raise ValueError(f"{path}:{number} is not a word, a tab and its reading")
        words[check_word(*parts)] = parts[1]
    return words


def unit_at(text, start, end):
    """The run of letters text[start:end] read as a unit -> (where its replacement starts, the reading), or None if it is
    not one of UNITS right after a digit (or a digit and a space) and before anything but a digit."""
    reading = UNITS.get(text[start:end])
    if reading is None or text[end:end + 1] in DIGITS:
        return None
    if text[start - 1:start] in DIGITS:
        return start, reading
    if text[start - 1:start] == " " and text[start - 2:start - 1] in DIGITS:
        return start - 1, reading
    return None


def in_dictionary(text, runs, words, longest):
    """The longest phrase or word of ``words`` that starts at runs[0] -> (how many runs it takes, its reading), or None.
    The runs of a phrase must be joined by spaces alone."""
    for n in range(min(longest, len(runs)), 0, -1):
        if any(text[runs[j][1]:runs[j + 1][0]].strip(" ") for j in range(n - 1)):
            continue
        key = " ".join(text[s:e] for s, e in runs[:n]).lower()
        if key in words:
            return n, words[key]
    return None


def substitute(text, words):
    """``text`` with each run of ASCII letters that is a unit after a number (UNITS) read as one, and each that the
    dictionary ``words`` has replaced by its kana, in any case: a phrase (runs joined by spaces) before a word, the
    longest first. Only whole runs are replaced, and a run of Latin letters with any that are not ASCII (Zürich) is left
    to the model."""
    runs = [m.span() for m in LETTERS.finditer(text) if m.group().isascii()]
    longest = max((key.count(" ") + 1 for key in words), default=1)
    out, pos, i = [], 0, 0
    while i < len(runs):
        start, end = runs[i]
        unit = unit_at(text, start, end)
        found = in_dictionary(text, runs[i:], words, longest) if unit is None else None
        if unit is not None:
            out += [text[pos:unit[0]], unit[1]]
            pos, i = end, i + 1
        elif found is not None:
            out += [text[pos:start], found[1]]
            pos, i = runs[i + found[0] - 1][1], i + found[0]
        else:
            i += 1
    return "".join(out) + text[pos:]


def split_moras(kana):
    """Kana -> the kana of each mora (ー, ッ and ン are moras of their own)."""
    out, i = [], 0
    while i < len(kana):
        pair = kana[i:i + 2]
        if len(pair) == 2 and pair[1] in SMALL and pair in TWO:
            out.append(pair)
            i += 2
        else:
            out.append(kana[i])
            i += 1
    return out


def moras_of(kana, starts=None):
    """Kana -> the phonemes of each mora. ー repeats the vowel before it (ンー is ン once more). ``starts``, when
    given, receives the index in ``kana`` where each mora begins. Raises ValueError on anything that is not kana."""
    out, i = [], 0
    while i < len(kana):
        if starts is not None:
            starts.append(i)
        pair = kana[i:i + 2]
        if len(pair) == 2 and pair[1] in SMALL and pair in TWO:
            out.append(tuple(TWO[pair].split()))
            i += 2
            continue
        char = kana[i]
        if char == "ー":
            if out and out[-1] == ("N",):
                out.append(("N",))
                i += 1
                continue
            last = next((p for m in reversed(out) for p in reversed(m) if p in VOWELS), None)
            if last is None:
                raise ValueError("ー with no vowel before it")
            out.append((last,))
        elif char in ONE:
            out.append(tuple(ONE[char].split()))
        else:
            raise ValueError(f"not a kana: {char}")
        i += 1
    return out


def vowel(mora):
    return next((p for p in reversed(mora) if p in VOWELS), None)


def assemble(moras, falls, bounds, boundaries):
    """Moras with, for each, whether the pitch falls after it and the index in ``boundaries`` of the boundary after
    it -> the reading with its marks. No boundary follows the last mora."""
    out = []
    for j, mora in enumerate(moras):
        out.append(mora)
        if falls[j]:
            out.append("'")
        if j + 1 < len(moras) and bounds[j]:
            out.append(boundaries[bounds[j]])
    return "".join(out)


def layer1(text, tokens, long):
    """The text the model read, its reading with marks and the long-vowel answer of each mora -> layer 1 of layout
    ja-l1-1: (symbols, pitch).

    * Kana become phonemes; a ウ after an o and an イ after an e become the vowel before them where ``long`` says so.
    * Pitch, phrase by phrase in the Tokyo pattern: 3 on the mora the pitch falls after (and on the last mora of an
      odaka phrase), 2 on the other high moras, 1 on the low ones, 0 on symbols that are not phonemes.
    * / becomes <sp> and _ becomes _. The end of the sentence comes from the symbols after its last word: ? for ?,
      ! for !, _ for any other symbol. <bos> and <eos> enclose the sentence.
    """
    phrases, current = [], ""
    for c in tokens:
        if c in "/_":
            phrases.append((current, c))
            current = ""
        elif c != "？":
            current += c
    phrases.append((current, ""))
    moras, high, breaks, falls_at_end = [], [], [], []
    for phrase, separator in phrases:
        plain = phrase.replace("'", "")
        if not plain:
            continue
        these = moras_of(plain)
        n = len(these)
        at = phrase.find("'")
        nucleus = len(moras_of(phrase[:at])) if at > 0 else n
        if nucleus >= n:
            nucleus = 0
        for j in range(n):
            high.append(j == 0 if nucleus == 1 else j > 0 and (nucleus == 0 or j < nucleus))
            breaks.append(None)
            falls_at_end.append(False)
        moras += these
        if phrase.endswith("'"):
            falls_at_end[-1] = True
        if separator:
            breaks[-1] = separator
    if not moras:
        raise NothingToRead("nothing to read")
    if len(long) != len(moras):
        raise ValueError(f"{len(long)} long-vowel answers for {len(moras)} moras")
    breaks[-1] = None
    spoken = []
    for j, mora in enumerate(moras):
        if spoken:
            before = vowel(spoken[-1])
            candidate = len(mora) == 1 and (before, mora[0]) in (("o", "u"), ("e", "i"))
            if candidate and long[j]:
                mora = (before,)
        spoken.append(mora)
    symbols, pitch = ["<bos>"], [0]
    for j, mora in enumerate(spoken):
        last_of_phrase = breaks[j] is not None or j + 1 == len(spoken)
        value = 1 if not high[j] else (3 if not last_of_phrase and not high[j + 1] else 2)
        if falls_at_end[j]:
            value = 3
        for p in mora:
            symbols.append(p)
            pitch.append(value)
        if breaks[j]:
            symbols.append("<sp>" if breaks[j] == "/" else "_")
            pitch.append(0)
    trailing = ""
    for c in reversed(text.strip()):
        if c.isalnum() or c == "_":
            break
        trailing = c + trailing
    final = "?" if "?" in trailing else "!" if "!" in trailing else "_" if trailing.strip() else ""
    if final:
        symbols.append(final)
        pitch.append(0)
    symbols.append("<eos>")
    pitch.append(0)
    return symbols, pitch
