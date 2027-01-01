"""Seed a new desktop pronunciation revision with individually verified PCM takes."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import wave

from pipeline.config import Book
from pipeline.records import iter_items, latest_records
from pron_layer import apply
from qa_book import qa_key, score
from synth import QUOTES, sha1_file, sha1_text


def _local(root, *parts):
    """Only direct children of known directories, including on Windows junctions."""
    path = root
    for part in parts:
        path = path / part
        try:
            s = path.lstat()
        except FileNotFoundError:
            continue
        if (getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISDIR(s.st_mode) or stat.S_ISREG(s.st_mode) and s.st_nlink == 1)):
            raise ValueError(f"Unsafe reuse path: {path}")
    return path


def _rules(root, slug):
    # Never instantiate a Book or follow any configurable input from the old run.
    data = json.loads(_local(root, "book.json").read_text("utf-8-sig"))
    voice = data["voice"]
    paths = dict(build="build", text_dir="text", out="output", dest="audio", cover="cover.jpg")
    if (data["slug"] != slug or voice.get("map") or voice.get("pron_input", "inline") != "inline"
            or root / voice["overrides"] != root / "overrides.json"
            or any(root / data.get(k, v) != root / v for k, v in paths.items())):
        raise ValueError("Expected the same desktop project and local run layout")
    rules = json.loads(_local(root, "overrides.json").read_text("utf-8-sig"))["rules"]
    by_word = {rule["from"]: rule for rule in rules}
    if len(by_word) != len(rules) or not all(by_word):
        raise ValueError("Ambiguous pronunciation overrides")
    return by_word


def _profile(book):
    # Match the metadata written by synth.build_record, including prompt contents.
    prompt = (book.root / book.prompt).read_text("utf-8-sig").strip() if book.prompt else ""
    if not book.ref.is_file() or not book.model.is_dir():
        raise ValueError("Missing voice or model")
    return dict(voice=book.narrator, backend="voxcpm", sr=48000, model=str(book.model),
                model_mtime=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(book.model.stat().st_mtime)),
                ref_sha1=sha1_file(book.ref), prompt_sha1=sha1_text(prompt),
                pron_sha1=sha1_file(book.pron_json), pron_mode="voxcpm",
                params=dict(steps=book.steps, cfg=book.cfg, vox_dtype=book.dtype,
                            vox_seed=book.seed, fixed_seed=1234, device=book.device,
                            short_ratio=book.short_ratio, runaway_ratio=book.runaway_ratio))


def _verified(path, rec, qa, review, opts):
    """Check the staged bytes, not a possibly older version at the source."""
    try:
        with wave.open(str(path), "rb") as wav:
            n = wav.getnframes()
            if (wav.getparams()[:3] != (1, 2, 48000) or n <= 0 or n * 2 > path.stat().st_size
                    or len(wav.readframes(n)) != n * 2
                    or not all(math.isclose(n / 48000, row["dur"], abs_tol=.001) for row in (rec, qa))):
                return False
    except (wave.Error, EOFError, KeyError, TypeError):
        return False

    key = qa_key(rec, path, opts)
    if not key or key != qa.get("qa_key") or not isinstance(qa.get("asr"), str):
        return False
    expected = score(dict(rec, qa_key=key), qa["asr"], qa["dur"], opts)
    heard = qa.get("reviewed")
    if heard or qa.get("raw_flags"):
        # qa_book always re-runs recognition and tone checks on reviewed rows.
        if (not review or expected["flags"] != ["ratio"] or qa.get("raw_flags") != ["ratio"]
                or not isinstance(heard, dict) or heard.get("listened") is not True
                or review.get("listened") is not True or not review.get("reason")
                or review["reason"] != heard.get("reason")
                or review.get("qa_key") != key or review.get("text") != rec["text"]
                or review.get("asr") != qa["asr"]):
            return False
        if "sha256" in review:
            with path.open("rb") as stream:
                if review["sha256"] != hashlib.file_digest(stream, "sha256").hexdigest():
                    return False
        expected["flags"] = []
    return all(qa.get(k) == v for k, v in expected.items())


def _publish(src, dst):
    # No replacement, even if a different writer created the file since preflight.
    if os.name == "nt":
        src.rename(dst)
    else:
        os.link(src, dst)
        src.unlink()


def reuse(book: Book, from_run: str) -> dict:
    root = book.root
    if (root.parent.name != "runs" or root.name == from_run
            or not all(re.fullmatch("[0-9a-f]{16}", x) for x in (from_run, root.name))
            or book.out != root / "output" or book.build != root / "build"
            or book.overrides != root / "overrides.json" or book.backend != "voxcpm"):
        raise ValueError("Expected two distinct sibling desktop revisions")
    old = _local(root.parent, from_run)
    before, after = (_rules(p, book.slug) for p in (old, root))
    changed = {w for w in before.keys() | after.keys() if before.get(w) != after.get(w)}
    chapters, previous = (json.loads(_local(p, "build", "chapters.json").read_text("utf-8-sig"))
                          for p in (root, old))
    if [c["index"] for c in chapters] != [c["index"] for c in previous]:
        raise ValueError("Chapter layout changed")
    # A reading-profile update can change punctuation or normalize a split glyph.
    # Invalidate the entire affected chapter even if just one clip changed.
    same = {a["index"] for a, b in zip(chapters, previous) if a == b}

    out = _local(root, "output")
    parts = _local(out, "parts")
    logs = {"listened.jsonl": [], "qa.jsonl": [], "manifest.jsonl": []}
    if (parts.exists() and any(parts.iterdir())) or any(
            _local(out, name).exists() for name in (*logs, "reuse.json", "qa_summary.json")):
        raise FileExistsError("Reuse requires an unrecorded revision")
    reviews, checks, records = (latest_records(_local(old, "output", name)) for name in logs)
    env, profile = book.pron_env(), _profile(book)
    opts = SimpleNamespace(model=book.qa_model, beam=5, short_ratio=book.short_ratio,
                           coverage=book.qa_coverage, ratio=book.qa_ratio,
                           compute_type=book.qa_compute_type)
    counts, total = Counter(), 0
    out.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=out, prefix=".reuse-") as work:
        stage = Path(work)
        for jid, chapter, item in iter_items(chapters):
            total += 1
            if chapter not in same:
                continue
            text = item["text"]
            rec, qa = records.get(jid, {}), checks.get(jid, {})
            if (qa.get("flags") != [] or rec.get("text") != text or rec.get("chapter") != chapter
                    or rec.get("section") != int(jid.split("_")[1]) or rec.get("kind") != "text"
                    or item["kind"] != "text" or item.get("voice") != book.narrator
                    or any(rec.get(k) != v for k, v in profile.items())
                    or rec.get("text_sha1") != sha1_text(text)
                    or rec.get("spoken_sha1") != sha1_text(apply(text, env=env))):
                continue
            # A fallback take may have dropped quotes or split the sentence.
            plain = QUOTES.sub("", text)
            if any(w in text or w in plain for w in changed):
                continue
            src = _local(old, "output", "parts", f"{jid}.wav")
            if not src.is_file():
                continue
            wav = stage / src.name
            shutil.copyfile(src, wav)
            review = reviews.get(jid)
            if not _verified(wav, rec, qa, review, opts):
                wav.unlink()
                continue
            if qa.get("reviewed"):
                logs["listened.jsonl"].append(review)
            logs["qa.jsonl"].append(qa)
            logs["manifest.jsonl"].append(rec)
            counts[chapter] += 1

        # No WAV is a cache hit until its manifest exists. Publish that file last.
        parts.mkdir(exist_ok=True)
        for wav in stage.glob("*.wav"):
            _publish(wav, parts / wav.name)
        for name, rows in logs.items():
            if rows:
                (stage / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                                                  for r in rows), "utf-8")
                _publish(stage / name, out / name)
        result = dict(from_run=from_run, reused=sum(counts.values()), total=total,
                      chapters={str(k): v for k, v in counts.items()})
        (stage / "reuse.json").write_text(json.dumps(result, indent=2), "utf-8")
        _publish(stage / "reuse.json", out / "reuse.json")
        return result
