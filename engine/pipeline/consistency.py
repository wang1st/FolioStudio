"""Book-level pYIN inspection, targeted re-recording and export."""
from __future__ import annotations

import json
import subprocess
import time

from pipeline.config import Book, WORK

import numpy as np
from pipeline.pitch import PITCH_VERSION, measure_file

from pipeline.assemble_book import assemble_book, chapter_status, manifest_durs
from pipeline.records import iter_items, write_text, replace_file
from pipeline.tag import tag_chapters


def measure(book: Book, ids: list[str] | None = None, cache: bool = True,
            log=print) -> dict:
    """返回 {id: {'f0': float|None, 'dur': float}}；缓存按 part mtime 失效。"""
    idx_path = book.out / "f0_measure.json"
    data = {}
    if cache and idx_path.exists():
        try:
            data = json.loads(idx_path.read_text("utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
    want = set(ids) if ids is not None else None
    present = set()
    todo = []
    for p in sorted((book.out / "parts").glob("*.wav")):
        jid = p.stem
        if want is not None and jid not in want:
            continue
        present.add(jid)
        mtime = p.stat().st_mtime_ns
        rec = data.get(jid)
        if rec and rec.get("mtime") == mtime and rec.get("method") == PITCH_VERSION:
            continue
        todo.append((jid, p, mtime))
    if todo:
        log(f"f0 measure: {len(todo)}/{len(ids) if ids else 'all'} parts")
    for k, (jid, p, mtime) in enumerate(todo, 1):
        hz, duration = measure_file(p)
        data[jid] = {"f0": hz, "dur": round(duration, 3), "mtime": mtime, "method": PITCH_VERSION}
        if k % 100 == 0:
            log(f"  measured {k}/{len(todo)}")
    if cache and todo:
        tmp = idx_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        replace_file(tmp, idx_path)
    return {k: v for k, v in data.items() if k in present}


def book_median(measured: dict, min_dur: float = 4.0) -> float:
    vals = [v["f0"] for v in measured.values()
            if v.get("f0") and v.get("dur", 0) >= min_dur]
    return float(np.median(vals)) if vals else 0.0


def outliers(measured: dict, median: float, tol: float = 0.08,
             min_dur: float = 4.0) -> list[dict]:
    out = []
    for jid, v in measured.items():
        f0 = v.get("f0")
        if not f0 or median <= 0 or v.get("dur", 0) < min_dur:
            continue
        ratio = f0 / median
        if abs(ratio - 1.0) > tol:
            out.append({"id": jid, "f0": f0, "dur": v["dur"],
                        "ratio": round(ratio, 3)})
    out.sort(key=lambda r: -abs(r["ratio"] - 1.0))
    return out


def run_worker(book: Book, ids: list[str], target: float, takes: int,
               log=print, tol: float = 0.08) -> int:
    cmd = [book.python, "-u", "-X", "utf8", str(WORK / "f0fix_worker.py"),
           "--build", str(book.build), "--out", str(book.out),
           "--ref", str(book.ref), "--voice", book.narrator,
           "--voice-map", str(book.ensure_voice_map()), "--tol", str(tol),
           "--short-ratio", str(book.short_ratio),
           "--runaway-ratio", str(book.runaway_ratio),
           "--model", str(book.model), "--device", book.device, "--dtype", book.dtype,
           "--steps", str(book.steps), "--cfg", str(book.cfg),
           "--target", f"{target:.2f}", "--takes", str(takes),
           "--ids", ",".join(ids),
           "--log", str(book.out / "f0fix_worker.jsonl")]
    log("f0fix: " + " ".join(cmd[1:]))
    return subprocess.run(cmd, cwd=str(WORK), env=book.env()).returncode


def fix_book(book: Book, chapters: list[int] | None = None, tol: float = 0.08,
             takes: int = 6, min_dur: float = 4.0, dry_run: bool = False,
             reassemble: bool = True, log=print) -> dict:
    """完整跑一遍一致性修复。返回统计 dict。"""
    chapters_all = book.chapters()
    want = set(chapters) if chapters else None
    selected = [ch for ch in chapters_all if want is None or ch["index"] in want]
    ids = [jid for jid, _, _ in iter_items(selected)]
    log(f"f0fix: chapters={sorted(want) if want else 'all'} parts={len(ids)}")
    measured = measure(book, ids=ids, log=log)
    med = book_median(measured, min_dur=min_dur)
    bad = outliers(measured, med, tol=tol, min_dur=min_dur)
    log(f"f0 median={med:.1f}Hz outliers={len(bad)} (tol={tol:.0%})")
    report = {"chapters": [ch["index"] for ch in selected], "method": PITCH_VERSION,
              "target": round(med, 2), "tol": tol, "takes": takes,
              "parts": len(measured), "outliers": bad, "fixed": [],
              "reassembled": []}
    if not ids or len(measured) != len(ids):
        raise RuntimeError(f"f0fix needs complete audio ({len(measured)}/{len(ids)}), run synth first")
    if dry_run:
        report["dry_run"] = True
        (book.out / "f0fix.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"f0fix dry-run: would re-record {len(bad)} parts")
        return report

    retry = [b["id"] for b in bad]
    rc = run_worker(book, retry, med, takes, log=log, tol=tol) if bad else 0
    report["worker_rc"] = rc
    if rc:
        raise RuntimeError(f"f0fix worker failed ({rc}), re-run to resume")
    after = measure(book, ids=retry, log=log) if bad else {}
    residual = []
    for b in bad:
        a = after.get(b["id"], {})
        b["f0_after"] = a.get("f0")
        if a.get("f0"):
            b["ratio_after"] = round(a["f0"] / med, 3)
        if a.get("f0") and abs(a["f0"] / med - 1) <= tol:
            report["fixed"].append(b)
        else:
            residual.append(b)
    report["residual"] = residual

    if reassemble and not residual:
        # An interruption after the last good WAV can still require export.
        durs = manifest_durs(book.out)
        by_ch = [ch["index"] for ch in selected
                 if not chapter_status(book, ch, durs)["mp3"]]
        if by_ch:
            log(f"reassemble chapters {by_ch}")
            if assemble_book(book, by_ch, log=log)["rc"]:
                raise RuntimeError("Incomplete assembly after pitch check")
            if tag_chapters(book, by_ch, log=log) != len(by_ch):
                raise RuntimeError("Missing MP3 after pitch check")
            report["reassembled"] = by_ch
    report["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
    encoded = json.dumps(report, ensure_ascii=False, indent=1)
    write_text(book.out / "f0fix.json", encoded)
    if len(selected) == 1:
        write_text(book.out / f"f0fix-{selected[0]['index']:02d}.json", encoded)
    log(f"f0fix done: fixed={len(report['fixed'])} residual={len(residual)} "
        f"reassembled={report['reassembled']}")
    return report
