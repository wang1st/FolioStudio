# -*- coding: utf-8 -*-
"""Full-book ASR coverage gate.

Per-chunk duration/f0 checks cannot see an early-EOS truncation that still
looks like speech; this script transcribes every part and compares it with the
source text. It is the end-to-end checksum for the audiobook.

Flags:
  * duration < 0.7 x expected (same rule as synth.py);
  * ASR coverage < 0.82 (missing text);
  * source tail (last 18 CJK chars) absent from ASR;
  * SequenceMatcher ratio < 0.45 (wrong content / severe misread).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from pipeline.asr_text import comparable_text, expected_dur, norm as norm
from pipeline.chunk import TAG, spoken_count as cjk
from pipeline.records import append_log, iter_items, latest_records


def qa_key(job, path, args):
    # A take can change even if the job id, text and duration are unchanged.
    try:
        with open(path, "rb") as f:
            digest = hashlib.file_digest(f, "sha256")
    except (FileNotFoundError, IsADirectoryError):
        return None
    version = "zh-number-v1"
    if TAG.search(job["text"]):
        version += "-tags-v2-" + os.getenv("PRON_INPUT", "inline")
    digest.update(json.dumps([job["text"], args.model, args.beam,
                              args.short_ratio, args.coverage, args.ratio,
                              getattr(args, "compute_type", "auto"), version]).encode())
    return digest.hexdigest()


def load_ids(build: str):
    chapters = json.loads((Path(build) / "chapters.json").read_text("utf-8"))
    return [{"id": jid, "chapter": ch, "text": item["text"]}
            for jid, ch, item in iter_items(chapters)]


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--compute-type", default="auto")
    ap.add_argument("--beam", type=int, default=5)
    ap.add_argument("--short-ratio", type=float, default=0.7)
    ap.add_argument("--coverage", type=float, default=0.82)
    ap.add_argument("--ratio", type=float, default=0.45)
    ap.add_argument("--chapters", default="")
    ap.add_argument("--ids", default="", help="comma-separated chunk ids")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--redo", action="store_true",
                    help="re-check ids already present in qa.jsonl")
    return ap.parse_args()


def select_jobs(all_jobs, args):
    chapters = {int(x) for x in args.chapters.split(",") if x.strip()}
    ids = {x.strip() for x in args.ids.split(",") if x.strip()}
    jobs = [j for j in all_jobs if (not args.chapters or j["chapter"] in chapters)
            and (not args.ids or j["id"] in ids)]
    if ids and len(jobs) != len(ids):
        raise SystemExit("Unknown clip ID in selected chapters")
    if args.limit:
        jobs = jobs[:args.limit]
    if not jobs:
        sys.exit("No matching QA jobs")
    return jobs


def score(job, asr, dur, args):
    """Score a transcript without loading any acoustic dependencies."""
    text = job["text"]
    src_n, asr_n = comparable_text(text, asr)
    exp = expected_dur(text)
    cov = len(asr_n) / max(len(src_n), 1)
    ratio = SequenceMatcher(None, src_n, asr_n).ratio()
    # Homophones are common. Check overlap in an expanded tail window.
    tail_hit = (len(src_n) < 18 or
                SequenceMatcher(None, src_n[-18:], asr_n[-36:]).ratio() >= 0.45)
    reasons = []
    if cjk(text) >= 15 and dur < args.short_ratio * exp:
        reasons.append("short")
    if cov < args.coverage:
        reasons.append("coverage")
    if not tail_hit and cov < 0.95:
        reasons.append("tail")
    if ratio < args.ratio:
        reasons.append("ratio")
    return {
        "id": job["id"], "chapter": job["chapter"], "dur": round(dur, 3),
        "exp": round(exp, 2), "src_cjk": len(src_n), "asr_cjk": len(asr_n),
        "cov": round(cov, 3), "ratio": round(ratio, 3),
        "tail_hit": tail_hit, "flags": reasons, "asr": asr, "qa_key": job["qa_key"],
    }


def reviewed_homophones(row, job, review):
    """Only acknowledge a listened-to, exact clip. Preserve raw ASR and flags.

    Review cannot clear omissions, ambiguous length or any timing failure.
    A new recording, transcript, source or QA version needs a new review.
    """
    if not review or row.get("flags") != ["ratio"] or not row.get("qa_key"):
        return row
    if (row["qa_key"] != job.get("qa_key") or row["qa_key"] != review.get("qa_key")
            or row["id"] != review.get("id") or not row.get("asr")
            or row["asr"] != review.get("asr") or job["text"] != review.get("text")
            or review.get("listened") is not True or not review.get("reason")):
        return row
    left, right = norm(job["text"]), norm(row["asr"])
    if not 2 <= len(left) == len(right) <= 12 or not row.get("tail_hit") or row.get("cov") != 1:
        return row
    try:
        from pypinyin import lazy_pinyin, Style
    except ImportError:
        return row
    def syllables(text):
        return lazy_pinyin(text, style=Style.TONE3, neutral_tone_with_five=True, errors=list)
    lhs, rhs = syllables(left), syllables(right)
    if len(lhs) != len(left) or lhs != rhs or not all(p[-1:] in "12345" and p for p in lhs):
        return row
    return dict(row, raw_flags=row["flags"], flags=[], reviewed=dict(
        reason=review["reason"], syllables=lhs, listened=True))


def check_jobs(jobs, args):
    """Load Whisper only on the first real miss and reuse it across chapters."""
    model = None
    for job in jobs:
        if not job["qa_key"]:
            yield {"id": job["id"], "chapter": job["chapter"], "cov": 0,
                   "flags": ["missing"], "qa_key": None}
            continue
        if model is None:
            import soundfile as sf
            import soxr
            from faster_whisper import WhisperModel
            device = args.device
            if device == "auto":
                import ctranslate2
                device = "cuda" if ctranslate2.get_cuda_device_count() else "cpu"
            precision = args.compute_type
            if precision == "auto":
                precision = "float16" if device == "cuda" else "int8"
            model = WhisperModel(args.model, device=device, compute_type=precision,
                                 local_files_only=os.getenv("HF_HUB_OFFLINE", "1") != "0")
        a, sr = sf.read(job["path"], dtype="float32", always_2d=False)
        if a.ndim > 1:
            a = a.mean(axis=1)
        if sr != 16000:
            a = soxr.resample(a, sr, 16000).astype("float32", copy=False)
        segs, _ = model.transcribe(
            a, language="zh", beam_size=args.beam, vad_filter=False,
            condition_on_previous_text=False)
        yield score(job, "".join(s.text for s in segs), len(a) / 16000, args)


def summarize(out, latest):
    import numpy as np

    by_ch = defaultdict(list)
    flagged = []
    for row in latest.values():
        by_ch[row["chapter"]].append(row)
        if row["flags"]:
            flagged.append(row)
    flagged.sort(key=lambda r: (r["chapter"], r["id"]))
    flag_path = out / "qa_flagged.jsonl"
    with flag_path.open("w", encoding="utf-8") as f:
        for row in flagged:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = []
    print("\nchapter  n  flagged  mean_cov")
    for ch, rows in sorted(by_ch.items()):
        mean = float(np.mean([r["cov"] for r in rows]))
        count = sum(bool(r["flags"]) for r in rows)
        summary.append({"chapter": ch, "n": len(rows), "flagged": count,
                        "mean_cov": round(mean, 3)})
        print(f"{ch:>7} {len(rows):>3} {count:>8} {mean:>8.3f}")
    with (out / "qa_summary.json").open("w", encoding="utf-8") as f:
        json.dump({"chapters": summary, "flagged": len(flagged),
                   "checked": len(latest)}, f, ensure_ascii=False, indent=1)
    print(f"\nchecked={len(latest)} flagged={len(flagged)} -> {flag_path}")
    return flagged


def main() -> None:
    args = parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    qa_path = out / "qa.jsonl"
    all_jobs = load_ids(args.build)
    jobs = select_jobs(all_jobs, args)
    selected = {j["id"] for j in jobs}
    valid = {j["id"] for j in all_jobs}
    # Read the append-only log once. Keep unselected chapters in the summary.
    latest = {k: v for k, v in latest_records(qa_path).items()
              if k in valid and {"chapter", "flags", "cov"} <= v.keys()}
    parts = str(out / "parts")
    pending = []
    reviews = latest_records(out / "listened.jsonl")
    selected_jobs = {job["id"]: job for job in jobs}
    for job in jobs:
        jid = job["id"]
        job["path"] = os.path.join(parts, jid + ".wav")
        key = job["qa_key"] = qa_key(job, job["path"], args)
        prior = latest.get(jid, {})
        if (args.redo or not key or prior.get("qa_key") != key or prior.get("reviewed")
                or (prior.get("flags") and jid in reviews)):
            pending.append(job)
    print(f"qa jobs={len(pending)} already={len(jobs)-len(pending)}", flush=True)

    n_flag = 0
    t0 = time.monotonic()
    with append_log(qa_path) as qa:
        for k, row in enumerate(check_jobs(pending, args), 1):
            jid = row["id"]
            row = reviewed_homophones(row, selected_jobs[jid], reviews.get(jid))
            if row.get("reviewed"):
                print(f"  LISTENED {jid} original flags={row['raw_flags']} transcript={row['asr']}")
            qa.write(json.dumps(row, ensure_ascii=False) + "\n")
            latest[jid] = row
            if row["flags"]:
                n_flag += 1
                if "asr" in row:
                    print(f"  FLAG {jid} {row['flags']} dur={row['dur']:.1f}/{row['exp']:.1f} "
                          f"cov={row['cov']:.2f} ratio={row['ratio']:.2f} :: {row['asr'][:40]}",
                          flush=True)
            if k % 20 == 0:
                elapsed = time.monotonic() - t0
                print(f"[{k}/{len(pending)}] {jid} elapsed={elapsed/60:.1f}m "
                      f"flagged={n_flag}", flush=True)

    flagged = summarize(out, latest)
    if selected - latest.keys() or any(r["id"] in selected for r in flagged):
        sys.exit(2)


if __name__ == "__main__":
    main()
