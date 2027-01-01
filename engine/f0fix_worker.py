"""Re-record pitch outliers without replacing a good take on failure."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from pipeline.records import append_log, iter_items, latest_records, replace_file


def previous_takes(cur, logged):
    """QA drops the manifest row. Advance past old seeds without replaying
    a pitch-correct take whose words may have failed QA.
    """
    if "f0fix" in cur or not cur.get("qa_retry"):
        return cur.get("f0fix", {})
    old = logged.get("chosen") or {}
    return {"next_k": max([old.get("next_k", 0)] +
                          [t["k"] + 1 for t in old.get("takes", [])])}


def take_order(previous, target, tol, count):
    """Replay a previously missed good seed first, then try fresh seeds."""
    history = previous.get("takes", [])
    good = [t for t in history if t["k"] != previous.get("take")
            and t.get("f0") and abs(t["f0"] / target - 1) <= tol]
    first = max([previous.get("next_k", 0)] + [t["k"] + 1 for t in history])
    order = [min(good, key=lambda t: abs(t["f0"] - target))["k"]] if good else []
    return (order + list(range(first, first + count)))[:count]


def save_chunk(man_path, man, rec, audio, sr):
    """Checkpoint each result. Never truncate a live WAV or manifest in place."""
    jid = rec["id"]
    wav = os.path.join(os.path.dirname(man_path), "parts", jid + ".wav")
    if audio is not None:
        sf.write(wav + ".tmp", audio, sr, format="WAV", subtype="PCM_16")
    # Open for append before publishing the new take. A UI reader may have
    # the manifest open, preventing atomic replacement of the whole log.
    with append_log(man_path) as f:
        if audio is not None:
            replace_file(wav + ".tmp", wav)
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    man[jid] = rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--voice", default="旁白")
    ap.add_argument("--voice-map", default="")
    ap.add_argument("--model", default=os.getenv("VOXCPM_MODEL", "models/VoxCPM2"))
    ap.add_argument("--device", default="auto")
    ap.add_argument("--dtype", default="float16")
    ap.add_argument("--steps", type=int, default=10)
    ap.add_argument("--cfg", type=float, default=2.0)
    ap.add_argument("--target", type=float, required=True)
    ap.add_argument("--takes", type=int, default=6)
    ap.add_argument("--tol", type=float, default=0.08)
    ap.add_argument("--short-ratio", type=float, default=0.7)
    ap.add_argument("--runaway-ratio", type=float, default=2.5)
    ap.add_argument("--ids", required=True)
    ap.add_argument("--log", default="",
                    help="per-take 日志；默认 <out>/f0fix_worker.jsonl")
    ap.add_argument("--max-len-ratio", type=float, default=8.0,
                    help="与 synth.py 一致；旧代码写死 4.0 会让每个 take 慢一倍"
                         "多（max_len 太紧时模型反复重生成）")
    ap.add_argument("--max-len-cap", type=int, default=1500)
    args = ap.parse_args()
    if args.target <= 0 or args.takes < 1 or not 0 < args.tol < 1:
        ap.error("need target > 0, takes >= 1 and 0 < tol < 1")
    if not args.log:
        args.log = os.path.join(args.out, "f0fix_worker.jsonl")

    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    import synth
    chapters = json.loads((Path(args.build) / "chapters.json").read_text("utf-8"))
    selected = set(ids)
    texts = {jid: item["text"] for jid, _, item in iter_items(chapters) if jid in selected}
    man_path = os.path.join(args.out, "manifest.jsonl")
    # Preserve the original broken rows separately for inspection.
    damaged = []
    man = latest_records(Path(man_path), damaged=damaged)
    if damaged:
        backup = Path(args.out) / f"manifest_rejected_{time.time_ns()}.jsonl"
        backup.write_bytes(b"".join(damaged))
        print(f"Saved {len(damaged)} damaged manifest rows to {backup}", flush=True)
    spoken = {}
    for jid in ids:
        rec = man[jid]
        if rec["text"] != texts[jid] or rec["voice"] != args.voice:
            raise ValueError(f"{jid}: text/voice changed, run synth first")
        spoken[jid] = synth.apply_pronunciation(texts[jid])
        if rec.get("spoken_sha1") and rec["spoken_sha1"] != synth.sha1_text(spoken[jid]):
            raise ValueError(f"{jid}: pronunciation changed, run synth first")

    prompt = ""
    try:
        vm = json.loads(Path(args.voice_map).read_text("utf-8"))
        prompt = synth.read_prompt(vm.get(args.voice, {}).get("prompt_text", ""))
    except (OSError, json.JSONDecodeError):
        pass

    t0 = time.time()
    tts = synth.load_voxcpm(args.model, args.device, args.dtype)
    sr = int(getattr(tts, "sample_rate", 48000))
    cache = synth.make_prompt(tts, args.ref, prompt)
    print(f"model ready {time.time()-t0:.1f}s target={args.target} "
          f"takes={args.takes} ids={len(ids)}", flush=True)

    logged = latest_records(Path(args.log))
    for n, jid in enumerate(ids, 1):
        text = texts[jid]
        cur = man[jid]
        prev = previous_takes(cur, logged.get(jid, {}))
        takes, chosen = [], None
        seed_base = int(jid.replace("_", "")) % 1000003
        order = take_order(prev, args.target, args.tol, args.takes)
        for k in order:
            a = synth._synth_once(tts, text, cache, args, spoken=spoken[jid],
                                  seed=seed_base * 7919 + k * 104729)
            a = synth.trim_tail(a, sr)
            dur = len(a) / sr
            ok, reason, _ = synth._check_candidate(a, text, None, args, sr)
            f0 = synth.f0_med(a, sr)[0] if ok and np.isfinite(a).all() else None
            inside = bool(f0 and abs(f0 / args.target - 1) <= args.tol)
            take = {"k": k, "f0": round(float(f0), 2) if f0 and np.isfinite(f0) else None,
                    "dur": round(dur, 4), "result": reason if not ok else
                    ("ok" if inside else "pitch")}
            takes.append(take)
            print(f"  {jid} k={k} f0={take['f0']} dur={dur:.2f} {take['result']}",
                  flush=True)
            if inside:
                chosen = take
                break
        rec = dict(cur)
        if chosen:
            rec.update(dur=chosen["dur"], f0=chosen["f0"], sr=sr)
        rec["f0fix"] = {"target": args.target, "tol": args.tol,
                        "take": chosen["k"] if chosen else None, "takes": takes,
                        "next_k": max([prev.get("next_k", 0), k + 1] +
                                      [t["k"] + 1 for t in prev.get("takes", [])])}
        save_chunk(man_path, man, rec, a if chosen else None, sr)
        with append_log(args.log) as log:
            log.write(json.dumps({"id": jid, "chosen": rec["f0fix"]},
                                 ensure_ascii=False) + "\n")
        print(f"[{n}/{len(ids)}] {jid} f0 {cur.get('f0')} -> {rec['f0']} "
              f"takes={len(takes)} ({time.time()-t0:.0f}s)", flush=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())
