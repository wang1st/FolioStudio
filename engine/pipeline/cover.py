# -*- coding: utf-8 -*-
"""Generate a simple square audiobook cover with PIL (no external art)."""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from pipeline.config import Book

def _font(size, bold=False):
    fonts = Path(os.getenv("WINDIR", "/")) / "Fonts"
    candidates = (
        os.getenv("FOLIO_CJK_FONT"),
        fonts / ("msyhbd.ttc" if bold else "msyh.ttc"),
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    )
    for path in candidates:
        if path and Path(path).is_file():
            return ImageFont.truetype(str(path), size)
    raise FileNotFoundError("Set FOLIO_CJK_FONT to a local Chinese TTF/OTF/TTC font")


def make_cover(book: Book, dest: Path | str | None = None) -> str:
    out = Path(dest) if dest else book.cover
    return draw_cover(out, book.title, book.author or None, book.narrator, len(book.chapters()))


def draw_cover(out: Path, title: str, author: str | None, narrator: str, count: int) -> str:
    out.parent.mkdir(parents=True, exist_ok=True)
    W = H = 1400
    img = Image.new("RGB", (W, H), (18, 24, 32))
    d = ImageDraw.Draw(img)
    for y in range(H):
        k = y / H
        d.line([(0, y), (W, y)],
               fill=(int(18 + 12 * k), int(24 + 10 * k), int(32 + 8 * k)))
    d.rectangle([52, 52, W - 52, H - 52], outline=(176, 141, 87), width=3)
    d.line([(110, 330), (W - 110, 330)], fill=(176, 141, 87), width=2)

    def fitted(text, size, bold=False):
        font = _font(size, bold)
        while font.getlength(text) > W - 200 and size > 16:
            size -= 2
            font = font.font_variant(size=size)
        return font

    title_font = fitted(f"《{title}》", 126, True)
    small_font = _font(40)

    def center(text, font, y, fill):
        box = d.textbbox((0, 0), text, font=font)
        d.text(((W - (box[2] - box[0])) / 2, y), text, font=font, fill=fill)

    center(f"《{title}》", title_font, 400, (245, 238, 220))
    if author is not None:
        center(f"{author}  著", fitted(f"{author}  著", 54), 640, (210, 200, 180))
    center("有声书", small_font, 760, (176, 141, 87))
    center(f"{narrator}  朗读", fitted(f"{narrator}  朗读", 54), 980, (235, 225, 205))
    center(f"全 {count} 章", small_font, 1110, (170, 165, 155))

    img.save(out, quality=92)
    return str(out)
