# -*- coding: utf-8 -*-
"""Stream level-matched chapters with book-wide tempo and completeness checks."""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import soundfile as sf

import assemble as A
from pipeline.chunk import cjk_count as cjk_count, spoken_count
from pipeline.config import Book
from pipeline.records import iter_items, latest_records


def safe_name(s: str) -> str:
    return A.safe_name(s).strip()


def manifest_durs(out: Path) -> dict:
    return {jid: row.get("dur")
            for jid, row in latest_records(out / "manifest.jsonl").items()}


def chapter_items(book: Book, ch: dict, durs: dict) -> tuple[list[dict], list[str]]:
    items, missing = [], []
    parts = book.out / "parts"
    for jid, _, it in iter_items([ch]):
        if not durs.get(jid) or not (parts / f"{jid}.wav").is_file():
            missing.append(jid)
            continue
        items.append({"id": jid, "kind": it["kind"], "text": it["text"],
                      "para": it.get("para"), "dur": durs[jid]})
    return items, missing


def chapter_status(book: Book, ch: dict, durs: dict | None = None) -> dict:
    if durs is None:
        durs = manifest_durs(book.out)
    items, missing = chapter_items(book, ch, durs)
    total = len(items) + len(missing)
    mp3 = book.dest / f"{ch['index']:02d}_{safe_name(ch['title'])}.mp3"
    current = not missing and mp3.is_file() and mp3.stat().st_size > 0
    if current:
        stamp = mp3.stat().st_mtime_ns
        inputs = [book.out / "parts" / f"{it['id']}.wav" for it in items]
        inputs.append(book.build / "chapters.json")
        if book.path:
            inputs.append(book.path)
        current = all(p.stat().st_mtime_ns <= stamp for p in inputs)
        if current and book.warm:
            try:
                info = sf.info(str(mp3))
                current = (info.samplerate == 48000 and info.duration > 0 and
                           mp3.stat().st_size * 8 >= 315000 * info.duration)
            except (RuntimeError, OSError):
                current = False
    return {"index": ch["index"], "title": ch["title"], "have": len(items),
            "total": total, "missing": missing, "mp3": str(mp3)
            if current else None, "partial": len(items) < total}


def _levels(book: Book, items: list[dict]) -> tuple[float, dict]:
    """Reuse each unchanged WAV's RMS. One retry must not rescan a whole book."""
    path = book.out / "level_median.json"
    try:
        cache = json.loads(path.read_text("utf-8"))["parts"]
        if not isinstance(cache, dict):
            cache = {}
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        cache = {}
    levels, stamps = {}, {}
    for it in items:
        jid = it["id"]
        wav = book.out / "parts" / f"{jid}.wav"
        stat = wav.stat()
        stamp = [stat.st_mtime_ns, stat.st_size]
        entry = cache.get(jid)
        if (isinstance(entry, list) and len(entry) == 3 and entry[:2] == stamp
                and isinstance(entry[2], (int, float)) and 0 < entry[2] < float("inf")):
            level = entry[2]
        else:
            level = A.rms(A.read_mono(wav)[0])
        levels[jid] = level
        stamps[jid] = [*stamp, level]
    median = float(np.median(list(levels.values())))
    if stamps != cache:
        manifest = book.out / "manifest.jsonl"
        data = {"n": len(items), "manifest_mtime": round(manifest.stat().st_mtime, 3),
                "median": median, "parts": stamps}
        path.write_text(json.dumps(data), encoding="utf-8")
    return median, levels


def _write_track(book, items, wav, median, levels):
    """Write one block at a time. Only a few chunks are ever resident in RAM."""
    parts = book.out / "parts"
    sr = sf.info(str(parts / f"{items[0]['id']}.wav")).samplerate

    def read_chunk(jid):
        samples, rate = A.read_mono(parts / f"{jid}.wav")
        if rate != sr:
            raise ValueError(f"{jid}: expected {sr} Hz, got {rate} Hz")
        samples *= A.level_gain(levels[jid], median)
        return samples

    with sf.SoundFile(str(wav), "w", sr, 1, subtype="FLOAT") as out:
        for block in A.iter_track(items, read_chunk, sr, book.pause_scale,
                                  book.para_pause, book.fade_ms):
            out.write(block)
        return out.frames / sr


def assemble_book(book: Book, chapters: list[int] | None = None,
                  dest: Path | str | None = None, allow_partial: bool = False,
                  log=print) -> dict:
    """Assemble chapters; returns {'rc': 0|2, 'partial': [...], ...}."""
    if book.backend != "voxcpm":
        log(f"warning: backend={book.backend}; this pipeline is VoxCPM2-first")
    chapters_all = book.chapters()
    want = set(chapters) if chapters else None
    dest = Path(dest) if dest else book.dest
    dest.mkdir(parents=True, exist_ok=True)
    durs = manifest_durs(book.out)

    full = []
    for ch in chapters_all:
        items, missing = chapter_items(book, ch, durs)
        rates = [n / it["dur"] for it in items if it["dur"] > 0
                 and (n := spoken_count(it["text"], book.pron_input)) >= 20]
        full.append({"chapter": ch, "items": items, "rates": rates,
                     "total": len(items) + len(missing)})
    all_items = [it for p in full for it in p["items"]]
    if not all_items:
        raise SystemExit(f"no parts under {book.out / 'parts'}")

    med, levels = _levels(book, all_items)
    rates = [rate for p in full for rate in p["rates"]]
    book_rate = float(np.median(rates)) if rates else 3.0
    log(f"parts={len(all_items)} level_median={med:.4f} "
        f"book_rate={book_rate:.2f} cjk/s")

    work = book.out / "mixwork"
    work.mkdir(parents=True, exist_ok=True)
    lines = [f"《{book.title}》", ""]
    cursor, partial_ch, done_ch = 0.0, [], 0
    completed = set()
    for p in full:
        ch = p["chapter"]
        if want is not None and ch["index"] not in want:
            continue
        if not p["items"]:
            log(f"  skip {ch['index']:02d} {ch['title']}: no audio")
            partial_ch.append(ch["index"])
            continue
        ch_rate = float(np.median(p["rates"])) if p["rates"] else book_rate
        lo, hi = book.tempo_clip
        tempo_ch = float(np.clip(book_rate / ch_rate, lo, hi))
        tempo_total = book.tempo * tempo_ch

        wav = work / f"{ch['index']:02d}.wav"
        duration = _write_track(book, p["items"], wav, med, levels)
        done_n, total_n = len(p["items"]), p["total"]
        partial = done_n < total_n
        name = f"{ch['index']:02d}_{safe_name(ch['title'])}"
        if partial:
            partial_ch.append(ch["index"])
            name += f"（未完成{100 * done_n // total_n}%）"
        mp3 = dest / f"{name}.mp3"
        A.encode(str(wav), str(mp3), bitrate=book.bitrate, tempo=tempo_total,
                 tone_af=book.tone_af, out_sr=book.out_sr)
        if not partial:
            completed.add(name)
        finished = duration / tempo_total
        lines.append(f"{name}.mp3\t{A.fmt(cursor)} - {A.fmt(cursor + finished)}"
                     f"\t{finished / 60:.1f} 分钟\t{done_n}/{total_n} 句"
                     f"\t{tempo_total:.3f}×"
                     f"{'  【未完成】' if partial else ''}")
        log(f"  {name}.mp3 {finished / 60:6.1f} min {done_n}/{total_n}"
            f" tempo={tempo_total:.3f}× ({ch_rate:.2f} cjk/s)")
        cursor += finished
        done_ch += 1

    note = dest / "分段说明.txt"
    note.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Remove only pipeline-generated partial names after their final MP3 exists.
    for partial in dest.glob("*（未完成*%）.mp3"):
        match = re.fullmatch(r"([0-9]+_.+)（未完成[0-9]{1,2}%）", partial.stem)
        if match and match[1] in completed and (dest / f"{match[1]}.mp3").is_file():
            partial.unlink()
    log(f"chapters={done_ch} total={cursor / 60:.1f} min dest={dest}")
    if partial_ch:
        log(f"INCOMPLETE: {partial_ch} (allow_partial={allow_partial})")
    return {"rc": 2 if (partial_ch and not allow_partial) else 0,
            "partial": partial_ch, "chapters": done_ch,
            "total_min": round(cursor / 60, 2), "dest": str(dest)}
