"""Batch-synthesise the segmented lecture into per-chunk WAVs.

Resumable: every chunk is written to its own file and recorded in
manifest.jsonl, so an interrupted multi-hour run restarts where it stopped.

Usage:
  python synth.py --build build --out out --ref voice/ref_raw.wav
                   [--steps 12] [--limit N] [--chapters 1,2]
"""
import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
import zlib
from contextlib import contextmanager
from pathlib import Path

from pipeline.chunk import CJK as CJK, TAG, cjk_count as cjk_count, split_near_middle, spoken_count
from pipeline.records import append_log, indexed_items, latest_records, replace_file
from pipeline.asr_text import CPS as CPS, expected_dur
from pipeline.pitch import f0_med

from pron_layer import apply as apply_pronunciation

DEFAULT_MODEL = os.environ.get("VOXCPM_MODEL", "models/VoxCPM2")


def trim_tail(arr, sr, keep=0.12, thresh_db=-45.0, win=0.02):
    """Trim a long near-silent tail, keeping `keep` seconds of it."""
    import numpy as np
    if arr.size == 0:
        return arr
    w = max(1, int(sr * win))
    n = len(arr) // w
    if n < 3:
        return arr
    frames = arr[:n * w].reshape(n, w)
    rms = np.sqrt((frames ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-12)
    voiced = np.nonzero(db > thresh_db)[0]
    if voiced.size == 0:
        return arr
    end = (voiced[-1] + 1) * w + int(keep * sr)
    return arr[:min(len(arr), end)]


QUOTES = re.compile(r"[\u201c\u201d\u2018\u2019\"']")


def sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def sha1_file(path: str) -> str:
    if not path or not os.path.exists(path):
        return ""
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def log_event(path: str, **kw) -> None:
    if not path:
        return
    kw["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(kw, ensure_ascii=False) + "\n")
    except OSError:
        pass


def split_text_balanced(text: str, target: int = 90) -> list[str]:
    """Split at sentence boundaries, then commas, into balanced pieces.

    Used only when a chunk is SHORT/truncated. The model is reliable on
    sentence-sized units; retrying the same long chunk often reproduces the
    same early EOS. Never split a <target*1.2 chunk.
    """
    text = text.strip()
    if len(text) <= target * 1.2:
        return [text]
    units = [u for u in re.split(r"(?<=[。！？!?…])", text) if u]
    if len(units) < 2:
        # one long sentence: split at clause punctuation near the middle
        clause = [u for u in re.split(r"(?<=[；;：:，,、])", text) if u]
        if len(clause) >= 2:
            units = clause
    if len(units) < 2:
        return split_near_middle(text)
    total = sum(len(u) for u in units)
    n_parts = max(2, min(4, round(total / target)))
    per = total / n_parts
    parts, cur = [], ""
    for u in units:
        if cur and len(cur) + len(u) > per * 1.15 and len(parts) < n_parts - 1:
            parts.append(cur)
            cur = u
        else:
            cur += u
    if cur:
        parts.append(cur)
    return [p for p in parts if p.strip()] or [text]


def join_parts(parts: list, sr: int, gap: float = 0.12):
    """Concatenate split generations with a short natural gap."""
    import numpy as np
    out = []
    for i, p in enumerate(parts):
        if i:
            out.append(np.zeros(int(gap * sr), dtype=np.float32))
        out.append(p)
    return np.concatenate(out) if out else np.zeros(0, dtype=np.float32)


def _synth_once(tts, text, cache, args, seed=None, *, spoken=None):
    import numpy as np
    if seed is not None:
        import torch
        torch.manual_seed(int(seed) & 0x7FFFFFFF)
    mlen = min(int(len(text) * args.max_len_ratio) + 64, args.max_len_cap)
    wav, _, _ = tts.generate_with_prompt_cache(
        target_text=apply_pronunciation(text) if spoken is None else spoken,
        prompt_cache=cache,
        inference_timesteps=args.steps, cfg_value=args.cfg,
        max_len=mlen, retry_badcase=False)
    return np.asarray(wav, dtype=np.float32).reshape(-1)


def _gen_once_retry(tts, text, cache, args, seed=None, *, spoken=None):
    for retry in range(3):
        try:
            return _synth_once(
                tts, text, cache, args, spoken=spoken,
                seed=None if seed is None else seed + retry * 104729)
        except Exception as e:                       # noqa: BLE001
            if type(e).__name__ == "OutOfMemoryError":
                import torch
                torch.cuda.empty_cache()
            print(f"  ERR single attempt {retry + 1}: "
                  f"{type(e).__name__}: {e}", flush=True)
            time.sleep(2 * (retry + 1))
    return None


def _check_candidate(arr, text, ref_f0, args, sr):
    """Return (ok, reason, f0). reason in ok/empty/runaway/short/drift."""
    if arr is None or arr.size == 0:
        return False, "empty", None
    import numpy as np
    if not np.isfinite(arr).all():
        return False, "nonfinite", None
    dur = len(arr) / sr
    exp = expected_dur(text)
    if dur > exp * args.runaway_ratio:
        return False, "runaway", None
    if spoken_count(text) >= 15 and dur < exp * args.short_ratio:
        return False, "short", None
    if ref_f0 is None:
        return True, "ok", None
    m, _ = f0_med(arr, sr)
    if m != m:                    # 气声/极短块测不出基频：不做判断
        return True, "ok", None
    ratio = m / ref_f0
    if ratio and 1 / args.drift_ratio <= ratio <= args.drift_ratio:
        return True, "ok", m
    return False, "drift", m


def _split_targets(parts, spoken):
    """Preserve context when a forced retry cuts through a matched phrase."""
    if spoken == "".join(parts):
        return parts
    units = re.findall(TAG.pattern + "|.", spoken, re.S)
    if len(units) != sum(map(len, parts)):
        # A rule added a pause or the source contained an inline instruction.
        # Without 1:1 alignment, re-apply the original rules on each part.
        return [None] * len(parts)
    offset = 0
    targets = []
    for part in parts:
        targets.append("".join(units[offset:offset + len(part)]))
        offset += len(part)
    return targets


def _retry_split(tts, parts, target, text, cache, ref_f0, args, sr,
                 events, voice, jid, seed_base):
    if len(parts) < 2:
        return None, None, "short"
    waves = []
    for i, (part, spoken) in enumerate(zip(parts, _split_targets(parts, target)), 1):
        seed = None if seed_base is None else seed_base + i * 1543
        wave, _, _ = generate_checked(tts, part, cache, ref_f0, args, sr, 1,
                                      events, voice, jid, seed, spoken=spoken)
        if wave is None or not wave.size:
            return None, None, "short"
        waves.append(wave)
    joined = join_parts(waves, sr)
    ok, reason, f0 = _check_candidate(joined, text, ref_f0, args, sr)
    if not ok:
        log_event(events, event="split_fail", id=jid, voice=voice,
                  parts=len(parts), reason=reason)
        return None, None, reason
    log_event(events, event="split_ok", id=jid, voice=voice,
              parts=len(parts), dur=round(len(joined) / sr, 3))
    return joined, f0, "split"


def generate_checked(tts, text, cache, ref_f0, args, sr, depth=0,
                     events="", voice="", jid="", seed_base=None, *, spoken=None):
    """Generate one chunk and enforce duration/f0.

    Returns (arr, f0, reason). A SHORT chunk is never accepted: after two
    normal attempts it is split at sentence boundaries and each part is
    generated separately.
    """
    import numpy as np
    variants = [text]
    if ref_f0 is not None:
        nq = QUOTES.sub("", text)
        if nq != text:
            variants.append(nq)
    best = None                    # (score, arr, f0) for drift candidates
    last_reason = "fail"
    for vt in variants:
        target = spoken if vt == text and spoken is not None else apply_pronunciation(vt)
        for attempt in range(1, args.drift_tries + 1):
            seed = (None if seed_base is None
                    else (seed_base + attempt * 7919) & 0x7FFFFFFF)
            cand = _gen_once_retry(tts, vt, cache, args, seed=seed, spoken=target)
            if cand is None:
                last_reason = "error"
                break
            ok, reason, f0 = _check_candidate(cand, vt, ref_f0, args, sr)
            if f0 is not None and ref_f0:
                score = abs(np.log(f0 / ref_f0))
                if best is None or score < best[0]:
                    best = (score, cand, f0)
            if ok:
                return cand, f0, "ok"
            last_reason = reason
            log_event(events, event=reason, id=jid, voice=voice, depth=depth,
                      dur=round(len(cand) / sr, 3), f0=round(f0, 1) if f0 else None,
                      attempt=attempt)
            if reason == "short" and depth == 0 and attempt >= 2:
                joined, f0, last_reason = _retry_split(
                    tts, split_text_balanced(vt), target, text, cache, ref_f0, args,
                    sr, events, voice, jid, seed_base)
                if joined is not None:
                    return joined, f0, last_reason
                break
    if best is not None and last_reason in ("drift", "runaway"):
        return best[1], best[2], "kept-best"
    return None, None, last_reason


def build_record(job, args, sr, dur, f0, meta, voice):
    return {
        "id": job["id"], "chapter": job["chapter"], "section": job["section"],
        "kind": job["kind"], "text": job["text"], "dur": round(dur, 4),
        "sr": sr, "backend": args.backend, "voice": voice,
        "f0": round(f0, 2) if f0 == f0 and f0 else None,
        "text_sha1": job["text_sha1"], "spoken_sha1": job["spoken_sha1"],
        "model": meta["model"], "model_mtime": meta["model_mtime"],
        "ref_sha1": meta["ref_sha1_by_voice"].get(voice, ""),
        "prompt_sha1": meta["prompt_sha1_by_voice"].get(voice, ""),
        "pron_sha1": meta["pron_sha1"], "pron_mode": meta["pron_mode"],
        "params": meta["params"],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def _seed(args, jid):
    if args.vox_seed == "fixed":
        base = args.vox_seed_fixed
    elif args.vox_seed == "chunk":
        base = zlib.crc32(jid.encode("utf-8")) & 0x7FFFFFFF
    else:
        return None
    return base + args.retry_index * 104729


@contextmanager
def _watchdog(job, args, failed, events):
    jid = job["id"]
    timeout = max(args.chunk_timeout_base, expected_dur(job["text"]) * args.chunk_timeout_mult)

    def kill():
        log_event(failed, id=jid, reason="timeout")
        log_event(events, event="timeout", seconds=round(timeout, 1), id=jid)
        print(f"TIMEOUT {jid} after {timeout:.0f}s", flush=True)
        os._exit(3)

    timer = threading.Timer(timeout, kill)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def _run_jobs(args, tts, todo, caches, f0s, default_voice,
              sr, parts, man_path, failed_path, events_path, meta):
    import soundfile as sf
    failures = 0
    total = 0.0
    start = time.monotonic()
    with append_log(man_path) as manifest:
        for n, job in enumerate(todo, 1):
            voice = job["voice"] or default_voice
            jid = job["id"]
            with _watchdog(job, args, failed_path, events_path):
                wav, f0, reason = generate_checked(
                    tts, job["text"], caches[voice], f0s.get(voice), args, sr,
                    events=events_path, voice=voice, jid=jid,
                    seed_base=_seed(args, jid), spoken=job["spoken"])
            if wav is None or not wav.size:
                failures += 1
                print(f"FAILED {jid} ({reason})", flush=True)
                log_event(failed_path, id=jid, reason=reason)
                continue
            wav = trim_tail(wav, sr)
            path = os.path.join(parts, jid + ".wav")
            sf.write(path + ".tmp", wav, sr, format="WAV", subtype="PCM_16")
            replace_file(path + ".tmp", path)
            dur = len(wav) / sr
            total += dur
            rec = build_record(job, args, sr, dur, f0, meta, voice)
            if args.redo:
                rec["redo_seed"] = _seed(args, jid)
            elif args.retry_index:
                rec["qa_retry"] = args.retry_index
            manifest.write(json.dumps(rec, ensure_ascii=False) + "\n")
            log_event(events_path, event="ok", id=jid, voice=voice, reason=reason,
                      dur=round(dur, 3), f0=round(f0, 1) if f0 else None)
            elapsed = time.monotonic() - start
            print(f"[{n}/{len(todo)}] {jid} dur={dur:.2f}s elapsed={elapsed:.1f}s "
                  f"rtf={elapsed/max(total, 1e-9):.2f} fail={failures}", flush=True)
    print(f"done: ok={len(todo)-failures} fail={failures} audio={total/60:.1f} min", flush=True)
    return 2 if failures else 0


def select_jobs(chapters, args):
    """Select first, then annotate exactly the text whose hash we will record."""
    want = {int(c) for c in args.chapters.split(",") if c.strip()} if args.chapters else None
    jobs = []
    for ch in chapters:
        ci = ch["index"]
        if want is not None and ci not in want:
            continue
        for jid, section, item in indexed_items(ch):
            jobs.append({"id": jid, "chapter": ci, "chapter_title": ch["title"],
                         "section": section, "kind": item["kind"], "text": item["text"],
                         "voice": item.get("voice") or args.voice})
    if args.ids:
        ids = {x.strip() for x in args.ids.split(",") if x.strip()}
        jobs = [j for j in jobs if j["id"] in ids]
        if len(jobs) != len(ids):
            raise SystemExit("Unknown clip ID in selected chapters")
        print(f"ids: {len(ids)} requested -> {len(jobs)} jobs", flush=True)
    if args.voice_only:
        only = {v.strip() for v in args.voice_only.split(",") if v.strip()}
        jobs = [j for j in jobs if j["voice"] in only]
        print(f"voice-only: {sorted(only)} -> {len(jobs)} jobs", flush=True)
    if args.shard:
        index, count = map(int, args.shard.split("/"))
        jobs = [j for i, j in enumerate(jobs) if i % count == index]
    if args.limit:
        jobs = jobs[:args.limit]
    for job in jobs:
        job["spoken"] = apply_pronunciation(job["text"])
        job["text_sha1"] = sha1_text(job["text"])
        job["spoken_sha1"] = sha1_text(job["spoken"])
    return jobs


def _stale_reason(job, rec, args, voice, meta):
    if rec.get("text_sha1"):
        if any(job[k] != rec.get(k) for k in ("text_sha1", "spoken_sha1")):
            return "text/pron changed"
    elif args.legacy_cache == "reject" or rec.get("text") != job["text"]:
        return "legacy, no hash"
    expected = {"voice": voice, "backend": args.backend, "model": meta["model"],
                "ref_sha1": meta["ref_sha1_by_voice"].get(voice, "")}
    if rec.get("prompt_sha1") != meta["prompt_sha1_by_voice"].get(voice, ""):
        return "prompt changed"
    for key, value in expected.items():
        if rec.get(key) and rec[key] != value:
            return f"{key} changed"
    if rec.get("params"):
        for key in meta["params"]:
            if rec["params"].get(key) != meta["params"].get(key):
                return f"param {key} changed"
    return None


def pending_jobs(jobs, args, default_voice, meta, man_path, parts):
    if getattr(args, "redo", False):
        return jobs
    # Only the latest row describes the WAV at a given path.
    latest = latest_records(Path(man_path))
    todo = []
    stale = 0
    for job in jobs:
        jid = job["id"]
        if jid in latest and (Path(parts) / f"{jid}.wav").is_file() and (Path(parts) / f"{jid}.wav").stat().st_size > 44:
            reason = _stale_reason(job, latest[jid], args, job["voice"] or default_voice, meta)
            if not reason:
                continue
            stale += 1
            print(f"  STALE {jid} ({reason})", flush=True)
        todo.append(job)
    print(f"jobs={len(jobs)} already-done={len(jobs)-len(todo)} todo={len(todo)} "
          f"stale={stale}", flush=True)
    return todo


def load_voxcpm(model_path, device, runtime_dtype):
    if not Path(model_path).is_dir():
        raise FileNotFoundError(f"Set engine.model to a local VoxCPM2 directory: {model_path}")
    from voxcpm import VoxCPM
    import voxcpm.model.voxcpm2 as v2
    from voxcpm.model.utils import auto_select_device
    if device == "auto":
        device = auto_select_device()
    # The checkpoint may request half precision on devices requiring FP32.
    precision = runtime_dtype if device == "cuda" else "float32"
    # VoxCPM 2.0.3 has no dtype parameter. Scope the override to checkpoint
    # loading in this isolated worker, including the error path.
    pick = v2.pick_runtime_dtype
    try:
        v2.pick_runtime_dtype = lambda *args, **kwargs: precision
        model = VoxCPM.from_pretrained(str(model_path), load_denoiser=False,
                                       local_files_only=True, optimize=False, device=device)
    finally:
        v2.pick_runtime_dtype = pick
    return model.tts_model


def load_engine(args):
    start = time.time()
    path = args.model
    if not args.voice_map and not Path(args.ref).is_file():
        raise FileNotFoundError(f"Missing reference WAV: {args.ref}")
    tts = load_voxcpm(path, args.device, args.vox_dtype)
    sr = int(getattr(tts, "sample_rate", 48000))
    print(f"backend={args.backend} model={path} loaded in "
          f"{time.time()-start:.1f}s, sr={sr}", flush=True)
    return tts, sr


def read_prompt(value):
    if value and os.path.isfile(value):
        return Path(value).read_text("utf-8-sig").strip()
    return value or ""


def make_prompt(tts, ref, prompt):
    if prompt:
        return tts.build_prompt_cache(prompt_text=prompt, prompt_wav_path=ref)
    return tts.build_prompt_cache(reference_wav_path=ref)


def prepare_voices(tts, args, vmap, default_voice):
    import soundfile as sf
    voices = vmap or {default_voice: {"ref": args.ref, "prompt_text": args.prompt_text}}
    caches, f0s = {}, {}
    for name, spec in voices.items():
        ref = spec["ref"]
        prompt = read_prompt(spec.get("prompt_text", ""))
        caches[name] = make_prompt(tts, ref, prompt)
        mode = f"continuation, {len(prompt)} chars" if prompt else "reference mode"
        print(f"prompt cache: {name} ({mode})", flush=True)
        if not vmap or args.no_drift_check:
            continue
        audio, sr = sf.read(ref, dtype="float32", always_2d=False)
        f0, _ = f0_med(audio.mean(axis=1) if audio.ndim > 1 else audio, sr)
        if f0 == f0:
            f0s[name] = f0
            print(f"drift check ON: {name} ref f0={f0:.1f}Hz accept "
                  f"[{f0/args.drift_ratio:.1f}, {f0*args.drift_ratio:.1f}]Hz", flush=True)
    return caches, f0s


def _parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", default="build")
    ap.add_argument("--out", default="out")
    ap.add_argument("--ref", required=True)
    ap.add_argument("--voice", default="",
                    help="该批默认音色名（可用 chapters.json 里 item 的 voice 覆盖）")
    ap.add_argument("--voice-map", default="",
                    help="音色名 -> {ref, prompt_text} 的 JSON 文件路径")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--backend", default="voxcpm", choices=["voxcpm"])
    ap.add_argument("--steps", type=int, default=10)
    ap.add_argument("--vox-dtype", default="float16", choices=["float16", "float32", "bfloat16"])
    ap.add_argument("--vox-seed", default="chunk", choices=["off", "chunk", "fixed"])
    ap.add_argument("--vox-seed-fixed", type=int, default=1234)
    ap.add_argument("--retry-index", type=int, default=0)
    ap.add_argument("--redo", action="store_true", help="Render a new take even on cache hit")
    ap.add_argument("--cfg", type=float, default=2.0)
    ap.add_argument("--short-ratio", type=float, default=0.7)
    ap.add_argument("--runaway-ratio", type=float, default=2.5)
    ap.add_argument("--legacy-cache", choices=["accept", "reject"], default="reject")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="", help="comma-separated chunk ids (targeted redo)")
    ap.add_argument("--chapters", default="")
    ap.add_argument("--voice-only", default="",
                    help="只合成这些音色的块（逗号分隔），用于并行/分批补跑")
    ap.add_argument("--shard", default="", help="i/N — take every N-th job starting at i")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "mps", "cpu"])
    ap.add_argument("--prompt-text", default="",
                    help="参考音频的逐字转写（或存放它的文件路径）。提供则改用 continuation 模式")
    ap.add_argument("--no-drift-check", action="store_true",
                    help="关闭生成后的基频漂移校验")
    ap.add_argument("--drift-ratio", type=float, default=1.5,
                    help="生成音频 f0 超出参考 f0 的此倍数（或低于其倒数）即判为漂移并重试")
    ap.add_argument("--drift-tries", type=int, default=4,
                    help="判为漂移后的重试次数；之后用去引号文本兜底")
    ap.add_argument("--max-len-ratio", type=float, default=8.0,
                    help="生成 token 上限 = 文本字数 × 此系数（防模型不收尾死循环）")
    ap.add_argument("--max-len-cap", type=int, default=1500,
                    help="单块生成 token 硬上限")
    ap.add_argument("--chunk-timeout-mult", type=float, default=6.0,
                    help="单块看门狗超时 = 预估时长 × 此倍数")
    ap.add_argument("--chunk-timeout-base", type=float, default=180.0,
                    help="单块看门狗最低超时（秒）")
    return ap.parse_args()


def main() -> None:
    args = _parse_args()
    if args.redo and not args.retry_index:
        args.retry_index = time.time_ns() & 0x7fffffff
    chapters = json.loads((Path(args.build) / "chapters.json").read_text("utf-8"))
    jobs = select_jobs(chapters, args)

    parts = os.path.join(args.out, "parts")
    os.makedirs(parts, exist_ok=True)
    man_path = os.path.join(args.out, "manifest.jsonl")
    failed_path = os.path.join(args.out, "failed.jsonl")
    events_path = os.path.join(args.out, "events.jsonl")
    # ---- voice map + provenance (needed before cache validation) ----
    vmap = json.loads(Path(args.voice_map).read_text("utf-8-sig")) if args.voice_map else {}
    default_voice = args.voice or next(iter(vmap), "旁白")
    if not jobs:
        raise SystemExit("No matching synthesis jobs")
    requested = {job["voice"] or default_voice for job in jobs}
    if vmap and requested - vmap.keys():
        raise SystemExit("The selected voice is missing. Run build after changing voices.")

    model_path = args.model
    try:
        model_mtime = time.strftime(
            "%Y-%m-%dT%H:%M:%S", time.localtime(os.path.getmtime(model_path)))
    except OSError:
        model_mtime = ""
    ref_sha1_by_voice = {
        name: sha1_file(spec["ref"]) for name, spec in vmap.items()
    }
    if not ref_sha1_by_voice:
        ref_sha1_by_voice[default_voice] = sha1_file(args.ref)
    prompts = {name: sha1_text(read_prompt(spec.get("prompt_text"))) for name, spec in vmap.items()}
    if not prompts:
        prompts[default_voice] = sha1_text(read_prompt(args.prompt_text))
    pron_path = os.environ.get("PRON_JSON", "")
    meta = {
        "model": model_path,
        "model_mtime": model_mtime,
        "ref_sha1_by_voice": ref_sha1_by_voice, "prompt_sha1_by_voice": prompts,
        "pron_sha1": sha1_file(pron_path) if pron_path else "",
        "pron_mode": "voxcpm",
        "params": {
            "steps": args.steps, "cfg": args.cfg, "vox_dtype": args.vox_dtype,
            "vox_seed": args.vox_seed, "fixed_seed": args.vox_seed_fixed, "device": args.device,
            "short_ratio": args.short_ratio, "runaway_ratio": args.runaway_ratio,
        },
    }

    todo = pending_jobs(jobs, args, default_voice, meta, man_path, parts)
    if not todo:
        print("nothing to do")
        return

    used = {job["voice"] or default_voice for job in todo}
    voices = {name: spec for name, spec in vmap.items() if name in used}
    for spec in voices.values():
        if not Path(spec["ref"]).is_file():
            raise FileNotFoundError(f"Missing reference WAV: {spec['ref']}")
    tts, sr = load_engine(args)
    caches, f0s = prepare_voices(tts, args, voices, default_voice)
    rc = _run_jobs(args, tts, todo, caches, f0s, default_voice, sr, parts,
                   man_path, failed_path, events_path, meta)
    if rc:
        sys.exit(rc)


if __name__ == "__main__":
    main()
