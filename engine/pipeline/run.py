# -*- coding: utf-8 -*-
"""Generic stage runner / supervisor for VoxCPM2 books."""
from __future__ import annotations

from collections import Counter
from itertools import groupby
import json
import shutil
import subprocess
import time

from pipeline import qa
from pipeline.assemble_book import assemble_book, chapter_status
from pipeline.config import Book, WORK
from pipeline.records import latest_records, write_text, replace_file
from pipeline.tag import pending_tags, tag_chapters


def synth_chapter(book: Book, ch: int | list[int], ids: list[str] | None = None,
                  log=print, retry_index: int = 0, redo: bool = False) -> int:
    if book.backend != "voxcpm":
        raise SystemExit("this pipeline is VoxCPM2-only; set engine.backend=voxcpm")
    selection = str(ch) if isinstance(ch, int) else ",".join(map(str, ch))
    cmd = [book.python, "-u", "-X", "utf8", str(WORK / "synth.py"),
           "--build", str(book.build), "--out", str(book.out),
           "--ref", str(book.ref), "--voice", book.narrator,
           "--voice-map", str(book.ensure_voice_map()), "--chapters", selection,
           "--backend", "voxcpm", "--model", str(book.model), "--device", book.device,
           "--vox-dtype", book.dtype, "--steps", str(book.steps),
           "--cfg", str(book.cfg), "--vox-seed", book.seed,
           "--short-ratio", str(book.short_ratio),
           "--runaway-ratio", str(book.runaway_ratio)]
    if ids:
        cmd += ["--ids", ",".join(ids)]
    if redo:
        cmd.append("--redo")
    if retry_index:
        cmd += ["--retry-index", str(retry_index)]
    log(f"synth {selection}: " + " ".join(cmd[1:]))
    return subprocess.run(cmd, cwd=str(WORK), env=book.env()).returncode


def assemble_one(book: Book, ch: int, allow_partial: bool = False,
                 log=print) -> int:
    return assemble_book(book, [ch], allow_partial=allow_partial,
                         log=log)["rc"]


def chapter_batches(book, order):
    """One model load for consecutive work in source order.

    synth.py uses set membership. Keep explicit ordering, duplicate requests
    and unseeded jobs on the original, separate-process path.
    """
    if len(order) > 1 and book.seed in ("chunk", "fixed"):
        selected = set(order)
        if [c["index"] for c in book.chapters() if c["index"] in selected] == order:
            return [order]
    return order


def _f0_by_chapter(latest):
    out = {}
    for r in latest.values():
        if r.get("f0"):
            out.setdefault(r["chapter"], []).append(float(r["f0"]))
    return {k: (round(float(sorted(v)[len(v) // 2]), 1),
                round(min(v), 1), round(max(v), 1))
            for k, v in out.items() if v}


def status(book: Book, chapters: list[int] | None = None) -> list[dict]:
    want = set(chapters) if chapters else None
    flags = Counter(row["chapter"] for row in qa.flagged(book))
    records = latest_records(book.out / "manifest.jsonl")
    f0s = _f0_by_chapter(records)
    durs = {key: row.get("dur") for key, row in records.items()}
    rows = []
    for ch in book.chapters():
        n = ch["index"]
        if want is not None and n not in want:
            continue
        s = chapter_status(book, ch, durs)
        s["qa_flags"] = flags.get(n, 0)
        s["f0"] = f0s.get(n)
        rows.append(s)
    return rows


def print_status(book: Book, chapters: list[int] | None = None, log=print):
    rows = status(book, chapters)
    log(f"{'ch':>3} {'have':>7} {'mp3':>3} {'qa':>3} "
        f"{'f0 med/min/max':>18}  title")
    for s in rows:
        f0 = s.get("f0")
        f0s = f"{f0[0]:.1f}/{f0[1]:.1f}/{f0[2]:.1f}" if f0 else "-"
        log(f"{s['index']:>3} {s['have']:>3}/{s['total']:<3} "
            f"{'Y' if s['mp3'] else 'N':>3} {s['qa_flags']:>3} "
            f"{f0s:>18}  {s['title']}")
    return rows


def drop_chunks(book: Book, ids: set[str], log=print) -> None:
    """Remove parts + manifest rows so synth.py will re-render them."""
    man = book.out / "manifest.jsonl"
    if man.exists():
        tmp = man.with_suffix(".tmp")
        with man.open("rb") as source, tmp.open("wb") as target:
            for line in source:
                try:
                    row = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    row = None
                if not isinstance(row, dict) or row.get("id") not in ids:
                    target.write(line)
        replace_file(tmp, man)
    backup = book.out / "qa_rejected"
    backup.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for jid in ids:
        p = book.out / "parts" / f"{jid}.wav"
        if p.exists():
            shutil.move(str(p), str(backup / f"{jid}_{stamp}.wav"))
    log(f"  dropped {len(ids)} flagged chunk(s) for re-render "
        f"(backup: {backup})")


def run_all(book: Book, chapters: list[int] | None = None,
            rounds: int = 3, do_qa: bool = True,
            allow_partial: bool = False, log=print) -> int:
    order = chapters or book.chapter_order()
    t0 = time.time()
    pending = set(order)
    if not order or not pending.issubset({c["index"] for c in book.chapters()}):
        raise ValueError("No matching chapter(s)")
    # Keep cursors outside the manifest: QA removes rejected rows before synthesis.
    cursor = book.out / "retry_state.json"
    state = json.loads(cursor.read_text("utf-8")) if cursor.exists() else {}
    synthesis = state.setdefault("synth", {})
    rejected = state.setdefault("qa", {})

    def retry_for(ch):
        row = synthesis.get(str(ch), {})
        return row["index"] if row.get("pending") else 0

    def checkpoint(chapters, *, failed):
        # Negative indices leave 0 and QA's 1, 2, ... intact. Each synthesis
        # attempt may also try index + 1 and + 2 on generation exceptions.
        for ch in chapters:
            if failed:
                row = synthesis.setdefault(str(ch), {})
                row.update(index=row.get("index", 0) - 3, pending=True)
            elif retry_for(ch):
                synthesis[str(ch)]["pending"] = False
        if synthesis:
            write_text(cursor, json.dumps(state))

    # Even if a previous MP3 exists, let synth validate text, voice, settings
    # and pronunciation hashes. Cache hits exit before loading VoxCPM2.
    batches = [batch for _, group in groupby(order, retry_for)
               for batch in chapter_batches(book, list(group))]
    for rnd in range(1, rounds + 1):
        log(f"=== round {rnd}/{rounds} ===")
        for batch in batches:
            selected = batch if isinstance(batch, list) else [batch]
            retry = retry_for(selected[0])
            rc = synth_chapter(book, batch, log=log, retry_index=retry)
            if rc or retry:
                checkpoint(selected, failed=bool(rc))
            if rc == 0:
                pending.difference_update(selected)
        if not pending:
            break
        # Isolate failures on retry. Successful chunks remain cache hits.
        batches = [ch for ch in order if ch in pending]
    rows = status(book, order)
    if pending or any(s["partial"] for s in rows):
        if allow_partial:
            assemble_book(book, order, allow_partial=True, log=log)
        log("Synthesis incomplete. Re-run to resume.")
        return 2

    # Do not publish an intermediate MP3 or repeat both FFmpeg passes on
    # every correction. Revalidate all selected parts; QA caches by content.
    for attempt in range(3):
        if book.f0fix_enabled:
            from pipeline.consistency import fix_book
            rep = fix_book(book, order, tol=book.f0fix_tol,
                           takes=book.f0fix_takes, min_dur=book.f0fix_min_dur,
                           reassemble=False, log=log)
            if rep.get("residual"):
                log("Pitch outliers remain. See f0fix.json. Re-run for new takes.")
                return 2
        if not do_qa:
            break
        qa_rc = qa.run_qa(book, chapters=order, log=log)
        if qa_rc == 0:
            break
        if qa_rc != 2 or attempt == 2:
            log(f"QA failed (rc={qa_rc}). See {book.out / 'qa_flagged.jsonl'}")
            return 2
        by_ch = {}
        for row in qa.flagged(book):
            if row["chapter"] in order:
                by_ch.setdefault(row["chapter"], set()).add(row["id"])
        if not by_ch:
            return 2
        previous = latest_records(book.out / "manifest.jsonl")
        for ch, ids in sorted(by_ch.items()):
            # Also resume books created before retry_state.json existed.
            retry = 1 + max(attempt, max(rejected.get(jid, 0) for jid in ids),
                            max(previous.get(jid, {}).get("qa_retry", 0) for jid in ids))
            rejected.update(dict.fromkeys(ids, retry))
            checkpoint([ch], failed=True)  # Reserve recovery before dropping.
            drop_chunks(book, ids, log=log)
            if synth_chapter(book, ch, ids=sorted(ids), log=log,
                             retry_index=retry) != 0:
                return 2
            checkpoint([ch], failed=False)

    stale = [s["index"] for s in status(book, order) if not s["mp3"]]
    if stale:
        result = assemble_book(book, stale, log=log)
        if result["rc"] or result["chapters"] != len(stale):
            return 2
    need_tags = pending_tags(book, status(book, order))
    if need_tags and tag_chapters(book, need_tags, log=log) != len(need_tags):
        return 2
    rows = print_status(book, order, log=log)
    rc = 0 if all(s["mp3"] and not s["partial"] for s in rows) else 2
    log(f"done in {(time.time() - t0) / 60:.1f} min rc={rc}")
    return rc
