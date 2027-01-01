"""Opt-in reading copy for a book with dates, headings and tabular rows."""

import re
import sys


def narration_text(project, text):
    if project.get("reading_profile") != "history-v1":
        return text
    from .core import ENGINE

    sys.path.insert(0, str(ENGINE))
    try:
        from pipeline.asr_text import expand_numbers
    finally:
        sys.path.pop(0)
    paragraphs = []
    short = []

    def flush():
        if short:
            paragraphs.append("".join(short))
            short.clear()

    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        if not block:
            continue
        block = re.sub(r"^(\d{1,2})\.\s+", r"\1、", block)
        block = re.sub(r"^([一-鿿])　([一-鿿])　", r"\1\2：", block)
        block = re.sub(r"[　\n]+", "，", block)
        block = re.sub(r"(?<=\d)[－—–~～-](?=前?\d)", "至", block)
        # Older typesettings may spell the name 鍼虎 with a separate metal radical.
        block = expand_numbers(block.replace("□", "方框").replace("钅咸虎", "鍼虎"))
        block = re.sub(r"(?<=[。！？；：，])，", "", block)
        if len(block) < 26:
            if not re.search(r"[。！？!?…：；]([”’」])?$", block):
                block += "。"
            if sum(map(len, short)) + len(block) > 76:
                flush()
            short.append(block)
        else:
            flush()
            paragraphs.append(block)
    flush()
    return "\n\n".join(paragraphs)
