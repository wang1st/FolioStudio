"""Paths, profiles and worker arguments for an isolated local book project."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from pipeline.records import write_text

WORK = Path(__file__).resolve().parents[1]
WARM_EQ = (
    "highpass=f=45:p=2,afftdn=nr=8:nf=-45:tn=1:nt=w,"
    "equalizer=f=155:t=q:w=0.90:g=3.4,equalizer=f=330:t=q:w=1.1:g=-0.7,"
    "equalizer=f=2700:t=q:w=1.0:g=0.9,equalizer=f=7500:t=q:w=1.0:g=6,"
    "lowpass=f=14000"
)


class Book:
    def __init__(self, data: dict, path: Path | None = None):
        self.data = data
        self.path = Path(path).resolve() if path else None
        self.root = self.path.parent if self.path else Path.cwd()
        self.slug = data.get("slug", self.root.name)
        self.title = data.get("title") or self.slug
        self.author = data.get("author", "")
        self.narrator = data.get("narrator") or "旁白"
        self.build = self._p(data.get("build", "build"))
        self.out = self._p(data.get("out", "out"))
        self.text_dir = self._p(data.get("text_dir") or self.build.parent / "text")
        self.dest = self._p(data.get("dest", "audio"))
        self.cover = self._p(data.get("cover", "cover.jpg"))
        self.python = data.get("python") or sys.executable
        self.qa_python = data.get("qa_python") or self.python
        self.runtime_env = {name: str(self._p(data[key]))
                            for key, name in (("ffmpeg", "FFMPEG_BINARY"), ("hf_home", "HF_HOME"))
                            if data.get(key)}
        voice = data.get("voice", {})
        self.pron_input = voice.get("pron_input", "inline")
        if self.pron_input not in ("inline", "encoded"):
            raise ValueError("voice.pron_input must be inline or encoded")
        self.ref = self._p(voice.get("ref") or "ref.wav")
        self.prompt = voice.get("prompt_text") or ""
        self.map_path = self._p(voice["map"]) if voice.get("map") else None
        self.pron_json = self._p(voice.get("pron") or "pron_xy.json", WORK)
        extra = voice.get("pron_extra", "pron_voxcpm_extra.json")
        self.pron_extra = self._p(extra, WORK) if extra else None
        self.overrides = self._p(voice["overrides"]) if voice.get("overrides") else None

        eng = data.get("engine", {})
        self.backend = eng.get("backend", "voxcpm")
        self.model = self._p(eng.get("model") or os.getenv("VOXCPM_MODEL") or "models/VoxCPM2")
        self.device = eng.get("device", "auto")
        self.dtype = eng.get("dtype", "float16")
        self.steps = int(eng.get("steps", 10))
        self.cfg = float(eng.get("cfg", 2.0))
        self.seed = eng.get("seed", "chunk")
        asm = data.get("assembly", {})
        self.tempo = float(asm.get("tempo", .82))
        self.pause_scale = float(asm.get("pause_scale", 1.0))
        self.para_pause = float(asm.get("para_pause", 1.0))
        self.warm = asm.get("profile") == "warm"
        self.tone_af = WARM_EQ if self.warm else asm.get("tone_af", "")
        self.out_sr = 48000 if self.warm else int(asm.get("out_sr", 48000))
        self.bitrate = "320k" if self.warm else asm.get("bitrate", "192k")
        self.fade_ms = float(asm.get("fade_ms", 8))
        low, high = asm.get("tempo_clip", [.94, 1.07])
        self.tempo_clip = float(low), float(high)
        chunk = data.get("chunk", {})
        self.max_cjk = int(chunk.get("max_cjk", 120))
        self.max_raw = int(chunk.get("max_raw", 130))
        self.min_cjk = int(chunk.get("min_cjk", 20))
        qa = data.get("qa", {})
        self.qa_model = qa.get("model") or "large-v3"
        if (self.root / self.qa_model).is_dir():
            self.qa_model = str(self._p(self.qa_model))
        self.qa_device = qa.get("device", "auto")
        self.qa_compute_type = qa.get("compute_type", "auto")
        self.short_ratio = float(qa.get("short_ratio", .7))
        self.runaway_ratio = float(qa.get("runaway_ratio", 2.5))
        self.qa_coverage = float(qa.get("coverage", .82))
        self.qa_ratio = float(qa.get("ratio", .45))
        self.order = data.get("order") or []
        fx = data.get("f0fix", {})
        self.f0fix_enabled = bool(fx.get("enabled", False))
        self.f0fix_tol = float(fx.get("tol", .08))
        self.f0fix_takes = int(fx.get("takes", 6))
        self.f0fix_min_dur = float(fx.get("min_dur", 4))
        if self.f0fix_takes < 1 or not 0 <= self.f0fix_tol < 1 or self.f0fix_min_dur < 0:
            raise ValueError("Invalid pitch tolerances or take count")
        if not (0 < self.qa_coverage <= 1 and 0 < self.qa_ratio <= 1
                and 0 < self.short_ratio <= 1 <= self.runaway_ratio):
            raise ValueError("Invalid ASR or duration thresholds")
        if self.device not in ("auto", "cpu", "cuda", "mps"):
            raise ValueError("Unknown synthesis device")
        if self.qa_device not in ("auto", "cpu", "cuda"):
            raise ValueError("Unknown QA device")
        if min(self.max_cjk, self.max_raw, self.steps, self.tempo, self.out_sr) <= 0:
            raise ValueError("Invalid chunk, generation or assembly limits")
        if not 0 < self.tempo_clip[0] <= self.tempo_clip[1]:
            raise ValueError("Invalid tempo limits")

    def _p(self, value, root=None) -> Path:
        return ((root or self.root) / Path(value).expanduser()).resolve()

    @classmethod
    def load(cls, path: str | os.PathLike) -> "Book":
        p = Path(path).expanduser().resolve()
        return cls(json.loads(p.read_text("utf-8-sig")), p)

    def chapters(self) -> list[dict]:
        path = self.build / "chapters.json"
        if not path.is_file():
            raise SystemExit(f"Missing {path}. Run build first.")
        return json.loads(path.read_text("utf-8-sig"))

    def chapter_order(self) -> list[int]:
        return list(self.order) or [ch["index"] for ch in self.chapters()]

    def ensure_voice_map(self) -> Path:
        """Write only the chosen voice to project data, never into the application."""
        if self.map_path:
            return self.map_path
        prompt = self.prompt
        if prompt and (prompt.endswith(".txt") or Path(prompt).is_absolute()):
            prompt_file = self._p(prompt)
            if not prompt_file.is_file():
                raise FileNotFoundError(prompt_file)
            prompt = str(prompt_file)
        data = {self.narrator: {"ref": str(self.ref), "prompt_text": prompt}}
        self.out.mkdir(parents=True, exist_ok=True)
        path = self.out / "active_voice.json"
        content = json.dumps(data, ensure_ascii=False, indent=2)
        write_text(path, content)
        return path

    def pron_env(self) -> dict:
        return {
            "PRON_MODE": "voxcpm",
            "PRON_INPUT": self.pron_input,
            "PRON_JSON": str(self.pron_json),
            "PRON_EXTRA": str(self.pron_extra or ""),
            "PRON_OVERRIDES": str(self.overrides or ""),
        }

    def env(self) -> dict:
        env = os.environ.copy()
        env.update(self.runtime_env)
        env.update(self.pron_env())
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault("NUMBA_CACHE_DIR", str(self.out / "numba_cache"))
        env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", TQDM_DISABLE="1")
        return env

