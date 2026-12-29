"""One pitch measurement for synthesis, re-takes, QA and recovery."""


def f0_med(x, sr):
    """Return the median voiced pYIN frequency at a fixed 16 kHz rate."""
    import librosa
    import numpy as np
    y = x if sr == 16000 else librosa.resample(x, orig_sr=sr, target_sr=16000)
    f0 = librosa.pyin(y, fmin=60, fmax=400, sr=16000, frame_length=2048)[0]
    f0 = f0[~np.isnan(f0)]
    if f0.size < 8:
        return float("nan"), 0
    return float(np.median(f0)), int(f0.size)


def measure_file(path):
    import soundfile as sf
    samples, sr = sf.read(str(path), dtype="float32", always_2d=False)
    mono = samples.mean(axis=1) if samples.ndim > 1 else samples
    hz, count = f0_med(mono, sr)
    return (round(hz, 2) if count else None), len(samples) / sr
