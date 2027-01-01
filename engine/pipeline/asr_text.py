"""Comparable Chinese transcripts. Keep digits (including monetary values)
when Whisper switches from Chinese characters to Arabic numerals."""
import os
import re
import unicodedata

from pipeline.chunk import CJK, TAG, spoken_count

CPS = 3.4


def expected_dur(text: str) -> float:
    """Shared by synthesis and ASR. Very short lines have a two-second floor."""
    n = spoken_count(text)
    return max(n / CPS, 2.0 if n < 15 else 4.0)


_NUM = re.compile(r"(?P<whole>[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)"
                  r"(?:\.(?P<frac>[0-9]+))?(?P<percent>%)?")
_DIGITS = "零一二三四五六七八九"
_TABLE = str.maketrans("0123456789", _DIGITS)


def _cardinal(n):
    if n < 10:
        return _DIGITS[n]
    for scale, unit in [(10**8, "亿"), (10000, "万"), (1000, "千"),
                        (100, "百"), (10, "十")]:
        if n >= scale:
            whole, rest = divmod(n, scale)
            left = _cardinal(whole) + unit
            if not rest:
                return left
            return left + ("零" if rest < scale // 10 else "") + _cardinal(rest)


def _spoken_number(m):
    digits = m["whole"].replace(",", "")
    follows_era = m.string[:m.start()].endswith(("前", "公元"))
    finishes_year = m.string.startswith("年", m.end())
    starts_span = re.match(r"[至－—–~～-]前?[0-9]{2,4}年",m.string[m.end():])
    year = (len(digits) == 4 or (follows_era and 2 <= len(digits) <= 3)) and (
        finishes_year or starts_span
    )
    if year or digits.startswith("0") or len(digits) > 12:
        result = digits.translate(_TABLE)
    else:
        result = _cardinal(int(digits))
        if result.startswith("一十"):
            result = result[1:]
    if m["frac"]:
        result += "点" + m["frac"].translate(_TABLE)
    return ("百分之" if m["percent"] else "") + result


def expand_numbers(s):
    """Expand quantities and years without touching tone tags."""
    if "{" not in s:
        return _NUM.sub(_spoken_number, s)
    return "".join(part if TAG.fullmatch(part) else _NUM.sub(_spoken_number, part)
                   for part in re.split(f"({TAG.pattern})",s))


def norm(s):
    s = unicodedata.normalize("NFKC", s)
    # Tone numbers are not quantities. Inline tags follow their original
    # Han character. A standalone encoded syllable has no recoverable Han
    # character, so count it but never give it a free transcription match.
    tagged = "{" in s
    if tagged:
        encoded = os.getenv("PRON_INPUT") == "encoded"

        def replacement(match):
            inline = match.start() and CJK.match(match.string, match.start() - 1)
            return "" if inline and not encoded else "\ufffd"

        s = TAG.sub(replacement, s)
    expanded = expand_numbers(s)
    expanded = re.sub("两(?=[百千万亿])", "二", expanded)
    if tagged:
        return "".join(re.findall(r"[\u4e00-\u9fff\ufffd]", expanded))
    return "".join(CJK.findall(expanded))


def comparable_text(text, transcript):
    """For an encoded source, verify each missing glyph against the ASR reading.

    Only recover a position if the transcript is aligned and its numbered
    pronunciation agrees. Never treat an unknown syllable as a wildcard.
    """
    source, heard = norm(text), norm(transcript)
    if "\ufffd" not in source or os.getenv("PRON_INPUT") != "encoded" or len(source) != len(heard):
        return source, heard
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:
        return source, heard
    sounds = lazy_pinyin(heard, style=Style.TONE3, neutral_tone_with_five=True, errors=list)
    tags = [m[0][1:-1].lower().replace("ü", "v") for m in TAG.finditer(text)]
    if len(sounds) != len(source) or len(tags) != source.count("\ufffd"):
        return source, heard
    chars = list(source)
    positions = (i for i, ch in enumerate(source) if ch == "\ufffd")
    for i, syllable in zip(positions, tags):
        if sounds[i].replace("ü", "v") == syllable:
            chars[i] = heard[i]
    return "".join(chars), heard
