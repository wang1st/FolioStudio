# -*- coding: utf-8 -*-
"""Generic ID3 + cover tagging for VoxCPM2 books."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from assemble import run_ffmpeg
from pipeline.assemble_book import safe_name
from pipeline.config import Book
from pipeline.records import append_log, latest_records, replace_file


def _stamp(path):
    if path is None or not path.is_file():
        return None
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def pending_tags(book, rows):
    """Recover an interrupted tag stage without rerunning the audio encoder."""
    receipts = latest_records(book.out / "tags.jsonl")
    cover = _stamp(book.cover)
    return [row["index"] for row in rows if row["mp3"]
            and ((rec := receipts.get(str(row["index"]), {})).get("mp3") != _stamp(Path(row["mp3"]))
                 or rec.get("cover") != cover)]



def tag_chapters(book: Book, chapters: list[int] | None = None,
                 dest: Path | str | None = None, log=print) -> int:
    dest = Path(dest) if dest else book.dest
    all_chapters = book.chapters()
    total = len(all_chapters)
    cover = book.cover if book.cover.is_file() else None
    want = set(chapters) if chapters else None
    n_tagged = 0
    for ch in all_chapters:
        n = ch["index"]
        if want is not None and n not in want:
            continue
        src = dest / f"{n:02d}_{safe_name(ch['title'])}.mp3"
        if not src.is_file():
            log(f"  {n:02d} no mp3, skip")
            continue
        meta = {
            "title": ch["title"] if total == 1 else f"第{n:02d}章 {ch['title']}",
            "album": ch.get("album", book.title),
            "artist": book.narrator,
            "album_artist": book.narrator,
            "composer": book.author,
            "track": f"{n}/{total}",
            "genre": ch.get("genre", book.data.get("genre", "Audiobook")),
            "comment": ch.get("comment", ""),
            "date": ch.get("date", book.data.get("date", "")),
        }
        cmd = ["-y", "-v", "error", "-i", str(src)]
        if cover:
            cmd += ["-i", str(cover), "-map", "0:a", "-map", "1:v",
                    "-c:a", "copy", "-c:v", "copy",
                    "-disposition:v", "attached_pic", "-id3v2_version", "3",
                    "-metadata:s:v", "title=Album cover",
                    "-metadata:s:v", "comment=Cover (front)"]
        else:
            cmd += ["-c", "copy", "-id3v2_version", "3"]
        for k, v in meta.items():
            cmd += ["-metadata", f"{k}={v}"]
        with tempfile.TemporaryDirectory(dir=dest) as folder:
            tmp = Path(folder) / "tagged.mp3"
            run_ffmpeg(*cmd, str(tmp))
            replace_file(tmp, src)
        book.out.mkdir(parents=True, exist_ok=True)
        with append_log(book.out / "tags.jsonl") as receipts:
            receipts.write(json.dumps(dict(id=str(n), mp3=_stamp(src), cover=_stamp(cover))) + "\n")
        n_tagged += 1
        log(f"  {n:02d} tagged {src.name}"
            f"{' + cover' if cover else ''}")
    return n_tagged
