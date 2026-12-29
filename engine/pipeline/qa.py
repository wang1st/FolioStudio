# -*- coding: utf-8 -*-
"""Run the full ASR coverage gate for a book."""
from __future__ import annotations

import json
import subprocess

from pipeline.config import Book, WORK
from pipeline.records import latest_records


def run_qa(book: Book, chapters: list[int] | None = None,
           ids: list[str] | None = None, redo: bool = False,
           limit: int = 0, log=print) -> int:
    cmd = [book.qa_python, "-u", "-X", "utf8", str(WORK / "qa_book.py"),
           "--build", str(book.build), "--out", str(book.out),
           "--short-ratio", str(book.short_ratio),
           "--coverage", str(book.qa_coverage), "--ratio", str(book.qa_ratio),
           "--device", book.qa_device, "--model", book.qa_model,
           "--compute-type", book.qa_compute_type]
    if chapters:
        cmd += ["--chapters", ",".join(str(x) for x in chapters)]
    if ids:
        cmd += ["--ids", ",".join(ids)]
    if redo:
        cmd += ["--redo"]
    if limit:
        cmd += ["--limit", str(limit)]
    log("qa: " + " ".join(cmd))
    return subprocess.run(cmd, cwd=str(WORK), env=book.env()).returncode


def flagged(book: Book) -> list[dict]:
    return list(latest_records(book.out / "qa_flagged.jsonl").values())


def summary(book: Book) -> dict | None:
    p = book.out / "qa_summary.json"
    if not p.exists():
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)
