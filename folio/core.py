"""Project store. Manuscripts and machine-specific preferences never belong in the application."""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
import wave

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
ENGINE = ROOT / "engine"
VOICE_DIR = ROOT / "folio" / "voices"
VALID = re.compile(r"[a-z0-9_-]{1,48}")
DEMO = [
    (
        "潮水到来之前",
        """潮水来的时候，整座小镇还没有醒。只有码头尽头的灯塔，正把一束缓慢的白光，投向越来越远的海面。

小时候，我以为那盏灯是给晚归的人留的。长大以后才知道，它也在为离开的人指明方向。

父亲总说，海边的清晨有两种声音。一种是浪花落回沙滩，另一种是风从旧船的缆绳间穿过。你要是愿意等一等，就会听见它们在短暂的寂静里，重新相遇。""",
    ),
    (
        "灯塔值夜人",
        "我沿着石阶走到塔顶。看守灯塔的老人正在擦拭玻璃。他告诉我，夜里最难的事，是在重重迷雾中分清远处的星光和船灯。",
    ),
    (
        "写在风里的信",
        "那封寄往北方的信，在抽屉里躺了整整一个夏天。我把它交给邮差的时候，秋天已经悄悄爬上了院墙。",
    ),
    (
        "盐与白帆",
        "晨雾散了。渔船把一条长长的白线，留在海湾的入口。我看着白帆在远方重叠，又慢慢分开。",
    ),
    (
        "退潮以后",
        "退潮以后，岸边铺满潮水留下的礼物。我们数不清小小的贝壳，只记得回家的那条路上，一直有光。",
    ),
]


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        value
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False, indent=2)
    )
    if path.is_file() and path.read_text("utf-8") == text:
        return
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, encoding="utf-8", delete=False
    ) as f:
        tmp = Path(f.name)
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read(path, default=None):
    try:
        return json.loads(Path(path).read_text("utf-8-sig"))
    except FileNotFoundError:
        return default


def lines(path):
    if Path(path).is_file():
        with Path(path).open("rb") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except (UnicodeError, ValueError):
                    continue
                if isinstance(row, dict):
                    yield row


def clean_title(title):
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", title).strip(". #\t")
    return (
        clean[:88].encode("utf-8")[:210].decode("utf-8", "ignore").rstrip(". ")
        or "未命名"
    )


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    description: str
    ref: Path
    prompt: Path
    gender: str = ""
    f0: float = 0
    private: bool = False


def voices(prefs):
    entries = []
    for filename in sorted(VOICE_DIR.glob("*/profile.json")):
        p = read(filename)
        folder = filename.parent
        entries.append(
            Voice(
                folder.name,
                p["name"],
                p["description"],
                folder / "ref.wav",
                folder / "prompt.txt",
                p.get("gender", ""),
                p.get("f0_hz", 0),
            )
        )
    entries.sort(key=lambda v: (v.id != "yuanshan", v.id))
    for v in prefs.get("local_voices", []):
        entries.append(
            Voice(
                "local-" + v["id"],
                v["name"],
                "仅本机可用 · 请勿公开",
                Path(v["ref"]),
                Path(v["prompt"]),
                private=True,
            )
        )
    return {v.id: v for v in entries}


def local_path(value):
    """Reject relative, network and device paths before probing imported settings."""
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("路径为空或含首尾空格")
    if not value.isprintable():
        raise ValueError("路径含控制字符")
    path = Path(value)
    if (
        not path.is_absolute()
        or value.replace("\\", "/").startswith("//")
        or ".." in path.parts
    ):
        raise ValueError("需使用本机绝对路径")
    if os.name == "nt" and (path.is_reserved() or ":" in value[2:]):
        raise ValueError("不支持设备路径")
    # Keep a venv's interpreter path; replacing a symlink with its target
    # would silently select a different Python environment on macOS/Linux.
    if path.resolve(strict=True).as_posix().startswith("//"):
        raise ValueError("请使用本机文件")
    return path


def validate_setting(key, value):
    """Check an imported value without running or loading its target."""
    if not isinstance(value, str):
        raise ValueError("格式无效")
    if key == "device":
        if value not in ("auto", "cuda", "cpu", "mps"):
            raise ValueError("设备无效")
        return
    if key == "asr_model" and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}", value):
        return
    path = local_path(value)
    if key in ("python", "qa_python", "ffmpeg"):
        name = "ffmpeg" if key == "ffmpeg" else r"python(?:3(?:\.\d+)?)?"
        if os.name == "nt":
            name += r"\.exe"
        if (
            not re.fullmatch(name, path.name, re.I)
            or not path.is_file()
            or not os.access(path, os.X_OK)
        ):
            raise ValueError("程序文件无效")
    elif key in ("model", "hf_home", "asr_model"):
        if not path.is_dir() or (
            key == "model" and not (path / "config.json").is_file()
        ):
            raise ValueError("模型或缓存目录无效")
    else:
        raise ValueError("未知设置")


def validate_voice(voice):
    name = voice.get("name")
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name) > 18
        or not name.isprintable()
    ):
        raise ValueError("请输入有效声线名称，限 18 个字")
    ref, prompt = local_path(voice.get("ref")), local_path(voice.get("prompt"))
    if not ref.is_file() or ref.suffix.lower() != ".wav":
        raise ValueError("请选择 WAV 录音")
    if (
        not prompt.is_file()
        or prompt.suffix.lower() != ".txt"
        or prompt.stat().st_size > 1048576
    ):
        raise ValueError("逐字稿须为不超过 1 MB 的 TXT 文件")
    with wave.open(str(ref)) as source:
        if (
            source.getframerate() <= 0
            or source.getnframes() < 2 * source.getframerate()
        ):
            raise ValueError("录音过短，建议使用 8–15 秒")
    if not prompt.read_text("utf-8-sig").strip():
        raise ValueError("逐字稿为空")


def import_options(path, current):
    """Return selectable settings and warnings. Never mutate the live workspace."""
    source = local_path(str(path))
    if not source.is_file() or source.stat().st_size > 1048576:
        raise ValueError("请选择小于 1 MB 的 preferences.json")
    data = read(source)
    if not isinstance(data, dict):
        raise ValueError("设置文件格式无效")
    options, warnings = [], []
    for key in (
        "python",
        "qa_python",
        "model",
        "ffmpeg",
        "hf_home",
        "asr_model",
        "device",
    ):
        value = data.get(key)
        if not value or value == current.get(key):
            continue
        try:
            validate_setting(key, value)
            options.append((key, value))
        except (ValueError, OSError, RuntimeError) as exc:
            warnings.append(f"{key} 已跳过 · {exc}")
    existing = voices(current)
    names = {v.name.casefold() for v in existing.values()}
    pairs = {(v.ref, v.prompt) for v in existing.values()}
    candidates = data.get("local_voices", [])
    if not isinstance(candidates, list) or len(candidates) > 256:
        raise ValueError("声线清单格式无效或过大")
    for index, v in enumerate(candidates, 1):
        try:
            if not isinstance(v, dict):
                raise ValueError("格式无效")
            validate_voice(v)
            pair = Path(v["ref"]), Path(v["prompt"])
            if pair in pairs:
                continue
            pairs.add(pair)
            name = base = v["name"].strip()
            i = 2
            while name.casefold() in names:
                suffix = f" ({i})"
                name = base[: 18 - len(suffix)] + suffix
                i += 1
            names.add(name.casefold())
            voice = dict(
                name=name, id=uuid.uuid4().hex, ref=v["ref"], prompt=v["prompt"]
            )
            options.append(("local_voices", voice))
        except (ValueError, OSError, RuntimeError, EOFError, wave.Error) as exc:
            warnings.append(f"声线 {index} 已跳过 · {exc}")
    return options, warnings


class Library:
    def __init__(self, home):
        self.home = Path(home).resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        self.settings_file = self.home / "preferences.json"
        self.prefs = dict(
            python="",
            qa_python="",
            model="",
            ffmpeg="",
            hf_home="",
            asr_model="large-v3",
            device="auto",
            local_voices=[],
            default_voice="yuanshan",
            default_tempo=0.90,
        )
        self.prefs.update(read(self.settings_file, {}))
        self.voices = voices(self.prefs)
        self.projects = {}
        self.errors = []
        for path in sorted(
            self.home.glob("projects/*/project.json"), key=lambda p: -p.stat().st_mtime
        ):
            try:
                data = read(path)
                if not VALID.fullmatch(data["id"]) or path.parent.name != data["id"]:
                    raise ValueError("项目编号不匹配")
                if not data["chapters"] or not all(
                    isinstance(ch["text"], str) for ch in data["chapters"]
                ):
                    raise ValueError("章节为空")
                self.projects[data["id"]] = data
            except (TypeError, KeyError, ValueError, OSError) as exc:
                self.errors.append(f"{path.name} · {exc}")
        if not self.projects:
            self.create("潮汐来信", [dict(title=t, text=s) for t, s in DEMO])

    @property
    def default_tempo(self):
        tempo = self.prefs.get("default_tempo")
        if type(tempo) in (int, float) and 0.70 <= tempo <= 1.35:
            return round(tempo, 2)
        return 0.90

    def create(self, title, chapters):
        if not chapters:
            raise ValueError("需要至少一章文字")
        key = uuid.uuid4().hex
        voice = self.prefs.get("default_voice")
        if not isinstance(voice, str) or voice not in self.voices:
            voice = next(iter(self.voices), "")
        project = dict(
            id=key,
            title=clean_title(title),
            author="",
            chapters=chapters,
            voice=voice,
            tempo=self.default_tempo,
            overrides={},
        )
        self.store(project)
        self.projects[key] = project
        return project

    def folder(self, project):
        if not VALID.fullmatch(project["id"]):
            raise ValueError("项目编号无效")
        return self.home / "projects" / project["id"]

    def store(self, project):
        save(self.folder(project) / "project.json", project)

    def configure(self, **updates):
        candidate = {**self.prefs, **updates}
        registry = voices(candidate)
        save(self.settings_file, candidate)
        self.prefs.update(updates)
        self.voices = registry

    def revision(self, project):
        # Isolate stale audio and partial renders by source, voice and model.
        voice = self.voices.get(project["voice"])
        stamp = [
            project,
            self.prefs["model"],
            self.prefs["asr_model"],
            self.prefs["device"],
        ]
        if voice:
            for f in [voice.ref, voice.prompt]:
                stamp.append(
                    hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else ""
                )
        for f in ("pron_xy.json", "pron_voxcpm_extra.json"):
            if (ENGINE / f).is_file():
                stamp.append(hashlib.sha256((ENGINE / f).read_bytes()).hexdigest())
        return hashlib.sha256(json.dumps(stamp, sort_keys=True).encode()).hexdigest()[
            :16
        ]

    def run_folder(self, project):
        return self.folder(project) / "runs" / self.revision(project)

    def previous_pronunciation(self, project, run):
        """Find a sibling whose revision differs only by its pronunciation rules."""
        candidates = []
        for folder in run.parent.iterdir():
            if folder == run or not re.fullmatch(r"[a-f0-9]{16}", folder.name):
                continue
            try:
                qa = folder / "output" / "qa.jsonl"
                if folder.resolve() == folder and qa.is_file() and qa.resolve() == qa:
                    candidates.append((qa.stat().st_mtime_ns, folder))
            except (OSError, RuntimeError):
                continue
        for _, folder in sorted(candidates, reverse=True):
            try:
                path = folder / "overrides.json"
                if path.resolve() != path:
                    continue
                rules = read(path, {})["rules"]
                prior = dict(project, overrides={r["from"]: r["pinyin"] for r in rules})
                prior.pop("pause_before", None)
                pauses = [r["from"] for r in rules if r.get("pause_before")]
                if not pauses and self.run_folder(prior) == folder:
                    return folder.name
                if self.run_folder(dict(prior, pause_before=pauses)) == folder:
                    return folder.name
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                continue
        return None

    def problems(self, project, render=True):
        p = self.prefs
        voice = self.voices.get(project["voice"])
        issues = []
        if not (ENGINE / "pipeline" / "cli.py").is_file():
            issues.append("缺少生产引擎")
        if render and not Path(p["python"]).is_file():
            issues.append("选择合成 Python")
        if not voice or not (voice.ref.is_file() and voice.prompt.is_file()):
            issues.append("参考声线缺失")
        if render:
            if not Path(p["qa_python"] or p["python"]).is_file():
                issues.append("选择质检 Python")
            if not (Path(p["model"]) / "config.json").is_file():
                issues.append("选择 VoxCPM2 模型目录")
            if not shutil.which(p["ffmpeg"] or "ffmpeg"):
                issues.append("选择 FFmpeg")
        if any(not c["text"].strip() for c in project["chapters"]):
            issues.append("请补充空白章节")
        return issues

    def overrides(self, project):
        return [
            {
                "from": word,
                "pinyin": tone,
                "pause_before": word in project.get("pause_before", []),
            }
            for word, tone in project["overrides"].items()
        ]

    def prepare(self, project):
        from .reading import narration_text

        p = self.prefs
        v = self.voices[project["voice"]]
        run = self.run_folder(project)
        art = self.folder(project) / "cover.jpg"
        if art.is_file() and not (run / "cover.jpg").exists():
            run.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(art, run / "cover.jpg")
        for i, chapter in enumerate(project["chapters"], 1):
            title = clean_title(chapter["title"])
            save(
                run / "text" / f"{i:06d}.txt",
                "# " + title + "\n\n" + narration_text(project, chapter["text"]),
            )
        rules = self.overrides(project)
        save(run / "overrides.json", {"rules": rules})
        paths = dict(
            build="build",
            text_dir="text",
            out="output",
            dest="audio",
            cover="cover.jpg",
        )
        config = {k: str(run / d) for k, d in paths.items()}
        for key in ("ffmpeg", "hf_home"):
            if p.get(key) and Path(p[key]).is_absolute():
                config[key] = str(p[key])
        config.update(
            slug=project["id"],
            title=project["title"],
            author=project["author"],
            narrator=v.name,
            python=p["python"],
            qa_python=p["qa_python"] or p["python"],
            voice=dict(
                ref=str(v.ref),
                prompt_text=str(v.prompt),
                overrides=str(run / "overrides.json"),
                pron=str(ENGINE / "pron_xy.json"),
                pron_extra=str(ENGINE / "pron_voxcpm_extra.json"),
            ),
            engine=dict(
                backend="voxcpm",
                model=p["model"],
                device=p["device"],
                steps=10,
                cfg=2.0,
                seed="chunk",
                dtype="float16",
            ),
            qa=dict(
                device="cpu" if p["device"] in ("cpu", "mps") else "auto",
                model=p["asr_model"] or "large-v3",
                compute_type="auto",
            ),
            assembly=dict(
                profile="warm",
                tempo=project["tempo"],
                tempo_clip=[1, 1],
                out_sr=48000,
                bitrate="320k",
            ),
            f0fix=dict(enabled=True, tol=0.08, takes=6, min_dur=4),
        )
        save(run / "book.json", config)
        return run


def progress(run, count):
    out = run / "output"
    chapters = read(run / "build" / "chapters.json", [])
    total = {
        ch["index"]: sum(len(s["items"]) for s in ch["sections"]) for ch in chapters
    }
    ready = [0] * count
    try:
        with os.scandir(out / "parts") as parts:
            available = {
                f.name[:-4] for f in parts if f.name.endswith(".wav") and f.is_file()
            }
    except FileNotFoundError:
        return ready, total
    latest = {
        r["id"]: r.get("chapter")
        for r in lines(out / "manifest.jsonl")
        if isinstance(r.get("id"), str) and r["id"] in available
    }
    for i in latest.values():
        if isinstance(i, int) and 0 < i <= count:
            ready[i - 1] += 1
    return ready, total


def exports(run):
    """Only show complete files from a successful, checked production pass."""
    stamp = read(run / "verified.json", {})
    if not stamp:
        return {}
    result = {}
    for key, item in stamp.items():
        name, size, date = item
        if Path(name).name != name or not name.endswith(".mp3"):
            continue
        f = run / "audio" / name
        if f.is_file() and (f.stat().st_size, f.stat().st_mtime_ns) == (size, date):
            result[int(key)] = f
    return result


def chapter_audio(run, i):
    matches = [
        f for f in (run / "audio").glob(f"{i:02d}_*.mp3") if "（未完成" not in f.name
    ]
    if len(matches) != 1 or matches[0].stat().st_size < 1:
        raise ValueError(f"第 {i} 章成品缺失或有冲突")
    return matches[0]


def certify(run, selected, *, validate=None):
    rows = read(run / "output" / "qa_summary.json", {}).get("chapters", [])
    by_chapter = {r["chapter"]: r for r in rows}
    record = read(run / "verified.json", {})
    chapters = read(run / "build" / "chapters.json", [])
    for i in selected:
        row = by_chapter.get(i)
        n = sum(len(s["items"]) for s in chapters[i - 1]["sections"])
        if not row or row.get("flagged") != 0 or not n or row.get("n") != n:
            raise ValueError(f"第 {i} 章未通过全量质检")
        f = chapter_audio(run, i)
        if validate is not None:
            validate(f)
        record[str(i)] = [f.name, f.stat().st_size, f.stat().st_mtime_ns]
    save(run / "verified.json", record)


def record_event(home, event):
    with (home / "jobs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.time(), **event}, ensure_ascii=False) + "\n")
