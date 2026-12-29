"""Convert an accented pinyin phrase to numbered syllables (neutral tone = 5)."""
import unicodedata


def to_tone3_diacritic(s):
    def tone(word):
        # Separate the diaeresis in ü from the four tone marks.
        base = unicodedata.normalize("NFD", word.lower()).replace("u\u0308", "v")
        marks = "\u0304\u0301\u030c\u0300"
        for number, mark in enumerate(marks, 1):
            if mark in base:
                return base.replace(mark, "") + str(number)
        return base if base[-1] in "12345" else base + "5"
    return " ".join(map(tone, s.replace("，", " ").split()))
