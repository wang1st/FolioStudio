"""Read-only acoustic and transcription report for the synthetic narrator pack."""
import argparse
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import os

import librosa
import numpy as np
import soundfile as sf
import soxr


def acoustics(data, sr):
    mono = soxr.resample(data, sr, 16000)
    pitch = librosa.pyin(mono, fmin=60, fmax=400, sr=16000, frame_length=2048)[0]
    voiced = pitch[np.isfinite(pitch)]
    if len(voiced) < 8:
        raise ValueError("Insufficient pitched speech")
    # Envelope grid of 10 ms. Silence threshold is -45 dBFS.
    hop = sr // 100
    frames = data[:len(data) // hop * hop].reshape(-1, hop)
    active = np.flatnonzero(np.mean(frames ** 2, axis=1) > 10 ** (-4.5))
    if active.size < 2:
        raise ValueError("Silence only")
    return {
        "f0_hz": round(float(np.median(voiced)), 2),
        "f0_10_90_hz": np.round(np.percentile(voiced, [10, 90]), 2).tolist(),
        "seconds": round(len(data) / sr, 3),
        "peak_dbfs": round(float(20 * np.log10(np.max(np.abs(data)))), 2),
        "rms_dbfs": round(float(10 * np.log10(np.mean(data ** 2))), 2),
        "clipped": int(np.count_nonzero(np.abs(data) >= 32767 / 32768)),
        "lead_ms": int(active[0]) * 10,
        "tail_ms": int(len(frames) - active[-1] - 1) * 10,
        "longest_pause_ms": int(np.diff(active).max() - 1) * 10,
    }


def compare(script, transcript):
    expected, recognized = (re.sub("[^一-鿿]", "", s) for s in (script, transcript))
    return {
        "asr": transcript,
        "characters_match": bool(expected and expected == recognized),
        "ratio": round(SequenceMatcher(None, expected, recognized).ratio(), 4),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", type=Path, help="Directory containing a folder per voice")
    ap.add_argument("--whisper", type=Path, help="Local faster-whisper snapshot directory")
    args = ap.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    model = None
    if args.whisper:
        from faster_whisper import WhisperModel
        model = WhisperModel(str(args.whisper.resolve()), device="cuda", compute_type="float16",
                             local_files_only=True)
    clips = sorted(args.root.glob("*/ref.wav"))
    if not clips:
        ap.error("No clips")
    for wav in clips:
        data, sr = sf.read(str(wav), dtype="float32")
        if data.ndim != 1 or sr != 48000 or not np.isfinite(data).all():
            raise ValueError(f"{wav.name}: expected finite mono 48 kHz audio")
        row = {"id": wav.parent.name, **acoustics(data, sr),
               "sha256": hashlib.sha256(wav.read_bytes()).hexdigest()}
        prompt = wav.with_name("prompt.txt").read_text("utf-8").strip()
        if model:
            segments, _ = model.transcribe(soxr.resample(data, sr, 16000), language="zh",
                                           beam_size=5, vad_filter=False,
                                           condition_on_previous_text=False)
            row.update(compare(prompt, "".join(s.text for s in segments)))
        print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
