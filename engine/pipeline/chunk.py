"""Lossless paragraph splitting. Prefer sentences, then clauses, then syllables."""
from __future__ import annotations

import os
import re

CJK = re.compile(r"[\u4e00-\u9fff]")
TAG = re.compile(r"\{[a-zA-ZüÜ]+[1-5]\}")
# Keep an inline instruction attached to its preceding character even on retry.
_UNIT = re.compile(CJK.pattern + "?" + TAG.pattern + "|.", re.S)
SENT_END = "。！？!?…"
SOFT_END = "；;：:，,、"


def cjk_count(s: str) -> int:
    return len(CJK.findall(s))


def spoken_count(text: str, mode=None) -> int:
    if "{" not in text:
        return cjk_count(text)
    if (mode or os.getenv("PRON_INPUT")) == "encoded":
        return cjk_count(text) + len(TAG.findall(text))
    return len(re.findall(CJK.pattern + "?" + TAG.pattern + "|" + CJK.pattern, text))


def split_near_middle(text: str) -> list[str]:
    """Pick the nearest safe cut to the original retry midpoint."""
    mid = len(text) // 2
    if "{" in text:
        cuts = (m.start() for m in _UNIT.finditer(text) if m.start())
        mid = min(cuts, key=lambda i: abs(i - mid), default=0)
    return [text[:mid], text[mid:]] if mid else [text]


def _pack(parts, limit_cjk, limit_raw):
    buf = []
    count = size = 0
    for part in parts:
        n = cjk_count(part)
        if buf and (count + n > limit_cjk or size + len(part) > limit_raw):
            yield "".join(buf)
            buf = []
            count = size = 0
        buf.append(part)
        count += n
        size += len(part)
    if buf:
        yield "".join(buf)


def _pieces(text, limit_cjk, limit_raw, levels=(SENT_END, SOFT_END)):
    if len(text) <= limit_raw and cjk_count(text) <= limit_cjk:
        yield text
    elif levels:
        for part in re.split(f"(?<=[{levels[0]}])", text):
            if part:
                yield from _pieces(part, limit_cjk, limit_raw, levels[1:])
    else:
        units = _UNIT.findall(text) if "{" in text else text
        yield from _pack(units, limit_cjk, limit_raw)


def chunk_text(text: str, limit_cjk: int = 120, limit_raw: int = 130,
               min_cjk: int = 20) -> list[str]:
    """Greedy packing already merges every adjacent pair that fits.

    min_cjk remains accepted for existing callers. A lone short reply is valid.
    """
    text = text.strip()
    if not text:
        return []
    if len(text) <= limit_raw and cjk_count(text) <= limit_cjk:
        return [text]
    pieces = list(_pack(_pieces(text, limit_cjk, limit_raw), limit_cjk, limit_raw))
    # A closing quotation mark alone cannot be synthesized. Move a clause
    # with it, retaining every character and both size limits.
    for i in range(len(pieces)-1,0,-1):
        if not re.fullmatch(r'[\s。”’！？，；…】》」』）。，!?]+', pieces[i]):
            continue
        prev=pieces[i-1]
        ends=[m.end() for m in _UNIT.finditer(prev)]
        for end in sorted(ends[:-1], key=lambda j:(prev[j-1] not in SENT_END+SOFT_END,abs(j-len(prev)//2))):
            tail=prev[end:]+pieces[i]
            if (len(tail)<=limit_raw and cjk_count(tail)<=limit_cjk
                    and cjk_count(tail) and cjk_count(prev[:end])):
                pieces[i-1],pieces[i]=prev[:end],tail
                break
    return pieces


def chunk_paragraphs(paragraphs: list[tuple[int, str]], limit_cjk: int = 120,
                     limit_raw: int = 130, min_cjk: int = 20):
    return [(number, piece) for number, text in paragraphs
            for piece in chunk_text(text, limit_cjk, limit_raw, min_cjk)]
