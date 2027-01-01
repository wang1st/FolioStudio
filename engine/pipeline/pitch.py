"""One pitch measurement for synthesis, re-takes, QA and recovery."""


PITCH_VERSION = "pyin-16k-quiet-majority-v1"


def voiced_pitch(f0, rms):
    """Exclude pauses when they dominate the voiced frames of a short take.

    Speech itself often has quiet onsets and endings. Protect those when
    most voiced frames are speech, and keep the original acceptance band.
    """
    import numpy as np
    voiced = np.isfinite(f0)
    active = voiced & (rms > rms.max(initial=0) * (10 ** (-35 / 20)))
    if 2 * np.count_nonzero(active) < np.count_nonzero(voiced):
        voiced = active
    values = f0[voiced]
    if values.size < 8:
        return float("nan"), 0
    return float(np.median(values)), int(values.size)


def f0_med(x, sr):
    """Return the median voiced pYIN frequency at a fixed 16 kHz rate."""
    import librosa
    y = x if sr == 16000 else librosa.resample(x, orig_sr=sr, target_sr=16000)
    f0 = librosa.pyin(y, fmin=60, fmax=400, sr=16000, frame_length=2048)[0]
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=512)[0]
    return voiced_pitch(f0, rms)


def measure_file(path):
    import soundfile as sf
    samples, sr = sf.read(str(path), dtype="float32", always_2d=False)
    mono = samples.mean(axis=1) if samples.ndim > 1 else samples
    hz, count = f0_med(mono, sr)
    return (round(hz, 2) if count else None), len(samples) / sr
