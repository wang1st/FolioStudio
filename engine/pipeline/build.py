# -*- coding: utf-8 -*-
"""Build chapters.json from clean per-chapter text files.

Input: `book.text_dir` (default: <build>/../text) containing one UTF-8 `.txt`
per chapter. Optional first line `# 标题` (or `title: ...`) sets the title;
otherwise the filename `NN_标题.txt` is used. Paragraphs are separated by a
blank line and are never merged across paragraphs.

The chunker is `pipeline.chunk.chunk_text` (<=120 CJK, <=130 raw, min 20 with
neighbour merging). The builder is lossless and reports a TTS-readiness lint,
but it does not rewrite the text: cleaning/繁简 conversion belongs to the
narration-script stage, so a human can review it.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from pipeline.chunk import TAG, chunk_paragraphs, cjk_count
from pipeline.config import Book
from pipeline.records import write_text

LINT = {
    "digit": re.compile(r"[0-9０-９]"),
    "latin": re.compile(r"[A-Za-z]"),
    "paren": re.compile(r"[（）()]"),
    "space": re.compile(r"\s"),
}


def _title_and_body(path: Path, text: str) -> tuple[str, str]:
    lines = text.splitlines()
    title = path.stem
    m = re.match(r"^\s*(\d+)[_\-\s]+(.+)$", title)
    if m:
        title = m.group(2).strip()
    if lines:
        first = lines[0].strip()
        if first.startswith("#"):
            title = first.lstrip("#").strip() or title
            lines = lines[1:]
        elif first.lower().startswith("title:"):
            title = first.split(":", 1)[1].strip() or title
            lines = lines[1:]
    return title, "\n".join(lines)


def build_book(book: Book, text_dir: str | Path | None = None,
               log=print) -> dict:
    text_dir = Path(text_dir) if text_dir else book.text_dir
    files = sorted(text_dir.glob("*.txt"))
    if not files:
        raise SystemExit(f"no *.txt under {text_dir}")
    chapters, script_lines, mapping = [], [], []
    lint = {k: 0 for k in LINT}
    over = 0
    for p in files:
        raw = p.read_text(encoding="utf-8-sig")
        title, body = _title_and_body(p, raw)
        paras = [x.strip() for x in re.split(r"\n\s*\n", body) if x.strip()]
        items = []
        for para_no, ch in chunk_paragraphs(enumerate(paras), book.max_cjk, book.max_raw, book.min_cjk):
            size = cjk_count(ch)
            if size > book.max_cjk or len(ch) > book.max_raw:
                over += 1
            items.append({"kind": "text", "text": ch, "voice": book.narrator, "para": para_no})
            script_lines.append(ch)
            mapping.append([len(chapters) + 1, para_no, ch[:40], size])
        if not items:
            continue
        chapters.append({
            "index": len(chapters) + 1, "kind": "chapter", "title": title,
            "album": book.title,
            "sections": [{"kind": "section", "title": "", "level": 0,
                          "items": items}],
        })
        visible = TAG.sub("", body)
        for k, pat in LINT.items():
            lint[k] += len(pat.findall(visible))

    if not chapters:
        raise SystemExit("No readable text in input files")
    if over:
        raise SystemExit(f"{over} block(s) cannot fit the configured chunk limits")
    book.build.mkdir(parents=True, exist_ok=True)
    write_text(book.build / "chapters.json", json.dumps(chapters, ensure_ascii=False, indent=1))
    write_text(book.build / "script_clean.txt", "\n\n".join(script_lines) + "\n")
    with open(book.build / "mapping.csv", "w", encoding="utf-8-sig",
              newline="") as f:
        w = csv.writer(f)
        w.writerow(["chapter", "para", "text40", "cjk"])
        w.writerows(mapping)

    n = len(mapping)
    cjk = sum(row[3] for row in mapping)
    log(f"chapters={len(chapters)} chunks={n} cjk={cjk} "
        f"max_cjk={book.max_cjk} max_raw={book.max_raw}")
    log(f"over_limit={over}  lint={lint}")
    if lint["digit"] or lint["latin"] or lint["paren"]:
        log("INFO: digits, Latin text or parentheses kept verbatim. Check readings in preview.")
    return {"chapters": len(chapters), "chunks": n, "cjk": cjk,
            "over_limit": over, "lint": lint, "build": str(book.build)}
