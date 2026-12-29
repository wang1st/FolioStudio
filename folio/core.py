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

    def create(self, title, chapters):
        if not chapters:
            raise ValueError("需要至少一章文字")
        key = uuid.uuid4().hex
        project = dict(
            id=key,
            title=clean_title(title),
            author="",
            chapters=chapters,
            voice=next(iter(self.voices), ""),
            tempo=0.9,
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

    def configure(self):
        save(self.settings_file, self.prefs)
        self.voices = voices(self.prefs)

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
        p = self.prefs
        v = self.voices[project["voice"]]
        run = self.run_folder(project)
        for i, chapter in enumerate(project["chapters"], 1):
            title = clean_title(chapter["title"])
            save(run / "text" / f"{i:06d}.txt", "# " + title + "\n\n" + chapter["text"])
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
                profile="warm", tempo=project["tempo"], out_sr=48000, bitrate="320k"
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
    parts = {r["id"]: r for r in lines(out / "manifest.jsonl") if "id" in r}
    ready = [0] * count
    for key, entry in parts.items():
        i = entry.get("chapter", 0)
        if 0 < i <= count and (out / "parts" / (key + ".wav")).is_file():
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


def certify(run, selected):
    rows = read(run / "output" / "qa_summary.json", {}).get("chapters", [])
    by_chapter = {r["chapter"]: r for r in rows}
    record = read(run / "verified.json", {})
    chapters = read(run / "build" / "chapters.json", [])
    for i in selected:
        row = by_chapter.get(i)
        n = sum(len(s["items"]) for s in chapters[i - 1]["sections"])
        if not row or row.get("flagged") or not n or row.get("n") != n:
            raise ValueError(f"第 {i} 章未通过全量质检")
        matches = [
            f
            for f in (run / "audio").glob(f"{i:02d}_*.mp3")
            if "（未完成" not in f.name
        ]
        if len(matches) != 1 or matches[0].stat().st_size < 1:
            raise ValueError(f"第 {i} 章成品缺失或有冲突")
        f = matches[0]
        record[str(i)] = [f.name, f.stat().st_size, f.stat().st_mtime_ns]
    save(run / "verified.json", record)


def record_event(home, event):
    with (home / "jobs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.time(), **event}, ensure_ascii=False) + "\n")
