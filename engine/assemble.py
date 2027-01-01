"""Shared streaming audio blocks and sample-rate-checked two-pass mastering."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from pipeline.records import replace_file


SR = 48000

# punctuation -> trailing pause (seconds)
PAUSE = {
    "。": 0.50, "！": 0.50, "？": 0.50, "…": 0.55,
    "；": 0.30, "，": 0.26, "、": 0.20, "：": 0.30, "": 0.35,
}
PAUSE_DEFAULT = 0.35
PAUSE_HEADING_AFTER = 0.85
PAUSE_SECTION_BEFORE = 1.30
PAUSE_CHAPTER_LEAD = float(os.environ.get("CHAPTER_LEAD", "0.60"))
PAUSE_CHAPTER_TAIL = float(os.environ.get("CHAPTER_TAIL", "1.60"))
PAUSE_SCALE = float(os.environ.get("PAUSE_SCALE", "1.0"))
PARA_PAUSE = float(os.environ.get("PARA_PAUSE", "1.0"))


def read_mono(path):
    samples, rate = sf.read(str(path), dtype="float32")
    return (samples.mean(axis=1) if samples.ndim > 1 else samples), rate


def rms(x):
    return float(np.sqrt((x ** 2).mean() + 1e-12))


def fade_edges(a, sr, ms=8.0):
    """Use an 8 ms linear fade to prevent clicks at chunk boundaries."""
    n = int(sr * ms / 1000.0)
    if n < 2 or a.size < 2 * n:
        return a
    a = a.copy()
    w = np.linspace(0.0, 1.0, n, endpoint=False, dtype=np.float32)
    a[:n] *= w
    a[-n:] *= w[::-1]
    return a


def level_gain(level, target):
    """Limit per-chunk levelling to ±4 dB."""
    return min(1.58, max(0.63, target / level)) if level > 0 else 1.0


def match_levels(audio, log=print):
    """Pull every chunk toward the median level, capped so nothing is squashed."""
    levels = {k: rms(v) for k, v in audio.items() if v.size}
    if not levels:
        return audio
    med = float(np.median(list(levels.values())))
    gains = {k: level_gain(levels.get(k, 0), med) for k in audio}
    s = sorted(gains.values())
    log(f"  level match: median_rms={med:.4f} gain min={s[0]:.3f} "
        f"p50={s[len(s) // 2]:.3f} max={s[-1]:.3f}")
    return {k: v * gains[k] for k, v in audio.items()}


def pause_after(item):
    if item["kind"] == "heading":
        return PAUSE_HEADING_AFTER
    t = item["text"].rstrip("”’）)】》」』\"'")
    if t:
        return PAUSE.get(t[-1], PAUSE_DEFAULT)
    return PAUSE_DEFAULT


def iter_track(items, read_chunk, sr, pause_scale, para_pause, fade_ms):
    """Yield the same waveform for memory and streaming writers."""
    yield np.zeros(int(PAUSE_CHAPTER_LEAD * sr), dtype=np.float32)
    prev = None
    for it in items:
        a = read_chunk(it["id"])
        if a is None:
            continue
        if prev is not None:
            gap = pause_after(prev)
            if it["kind"] == "heading":
                gap = max(gap, PAUSE_SECTION_BEFORE)
            if prev.get("para") != it.get("para"):
                gap *= para_pause
            yield np.zeros(int(gap * pause_scale * sr), dtype=np.float32)
        yield fade_edges(a, sr, fade_ms)
        prev = it
    yield np.zeros(int(PAUSE_CHAPTER_TAIL * sr), dtype=np.float32)


def build_track(items, audio, sr=None, pause_scale=None, para_pause=None,
                fade_ms=8.0):
    """Legacy array API. The book pipeline streams these blocks to disk."""
    blocks = iter_track(items, audio.get, SR if sr is None else sr,
                        PAUSE_SCALE if pause_scale is None else pause_scale,
                        PARA_PAUSE if para_pause is None else para_pause,
                        fade_ms)
    return np.concatenate(list(blocks))


TEMPO = float(os.environ.get("TEMPO", "0.82"))
TONE_AF = os.environ.get("TONE_AF", "lowpass=f=8500:poles=2")
OUT_SR = int(os.environ.get("OUT_SR", "16000"))
def ffmpeg_exe():
    """Avoid a second process (Chocolatey's launcher) inside Windows workers."""
    if os.environ.get("FFMPEG_BINARY"):
        return os.environ["FFMPEG_BINARY"]
    exe = Path(shutil.which("ffmpeg") or "ffmpeg")
    if os.name == "nt" and exe.is_absolute():
        native = exe.parent.parent / "lib/ffmpeg/tools/ffmpeg/bin/ffmpeg.exe"
        if native.is_file():
            return str(native)
    return str(exe)


def run_ffmpeg(*args):
    cmd = [ffmpeg_exe(), "-nostdin", "-hide_banner", *args]
    for attempt in range(2):
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if not r.returncode:
            return r
        code = r.returncode & 0xffffffff
        if code != 0xC0000142 or attempt:
            raise RuntimeError(f"{cmd[0]} failed (0x{code:08X}): {r.stderr[-1600:]}")
        print("FFmpeg initialization failed (0xC0000142), retrying once", flush=True)
        time.sleep(1)


def _measure_loudnorm(src_wav, prefix):
    """Pass 1 must succeed before writing any audio to the destination."""
    af = f"{prefix},loudnorm=I=-18:TP=-1.5:LRA=11:print_format=json"
    r = run_ffmpeg("-nostats", "-i", src_wav, "-af", af, "-f", "null", "-")
    m = re.search(r'\{[^{}]*"input_i"[^{}]*\}', r.stderr, re.S)
    if not m:
        raise RuntimeError(f"Missing loudnorm measurements: {r.stderr[-600:]}")
    return json.loads(m.group(0))


def encode(src_wav, dst, bitrate="128k", tempo=None, tone_af=None, out_sr=None):
    """Normalize integrated loudness using measurements after tempo and EQ."""
    tempo = TEMPO if tempo is None else tempo
    tone_af = TONE_AF if tone_af is None else tone_af
    out_sr = OUT_SR if out_sr is None else out_sr
    prefix = f"atempo={tempo:.6f}"
    if tone_af:
        prefix += f",{tone_af}"
    meas = _measure_loudnorm(src_wav, prefix)
    af = (f"{prefix},loudnorm=I=-18:TP=-1.5:LRA=11:"
          f"measured_I={meas['input_i']}:measured_TP={meas['input_tp']}:"
          f"measured_LRA={meas['input_lra']}:"
          f"measured_thresh={meas['input_thresh']}:"
          f"offset={meas['target_offset']}:linear=true")
    with tempfile.TemporaryDirectory(dir=Path(dst).parent) as folder:
        tmp = Path(folder) / "encoded.mp3"
        run_ffmpeg("-loglevel", "error", "-y", "-i", src_wav,
                   "-af", af, "-c:a", "libmp3lame", "-b:a", bitrate, "-ac", "1",
                   "-ar", str(out_sr), str(tmp))
        info = sf.info(str(tmp))
        expected = sf.info(str(src_wav)).duration / tempo
        if (info.samplerate != out_sr or info.channels != 1 or info.frames <= 0
                or abs(info.duration - expected) > max(0.5, 0.005 * expected)):
            raise RuntimeError(f"Unexpected MP3: {info.duration:.2f}s, expected {expected:.2f}s")
        replace_file(tmp, dst)


def safe_name(s):
    return "".join(c for c in s if c not in '\\/:*?"<>|')


def fmt(sec):
    sec = int(round(sec))
    return f"{sec // 3600:d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"
