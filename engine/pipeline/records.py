"""Shared chunk identity and latest-row semantics for append-only JSONL logs."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import time


def replace_file(source, destination):
    """Wait for short-lived Windows file readers without truncating either file."""
    for delay in (.05, .1, .2, .4, .8, 1.6):
        try:
            return os.replace(source, destination)
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)
    os.replace(source, destination)


def indexed_items(chapter):
    """Assign IDs before filtering so resumed jobs keep their original position."""
    for section_no, section in enumerate(chapter["sections"]):
        for item_no, item in enumerate(section["items"]):
            jid = f"{chapter['index']:02d}_{section_no:03d}_{item_no:05d}"
            yield jid, section_no, item


def iter_items(chapters):
    for chapter in chapters:
        for jid, _, item in indexed_items(chapter):
            yield jid, chapter["index"], item


@contextmanager
def append_log(path):
    """Do not glue the next record onto a partial line left by a crash."""
    with open(path, "ab+") as raw:
        if raw.tell():
            raw.seek(-1, 2)
            if raw.read(1) != b"\n":
                raw.write(b"\n")
    with open(path, "a", encoding="utf-8", buffering=1) as stream:
        yield stream


def latest_records(path: Path, *, damaged=None) -> dict[str, dict]:
    path = Path(path)
    if not path.is_file():
        return {}
    rows = {}
    with path.open("rb") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                row = None
            if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]:
                rows[row["id"]] = row
            elif damaged is not None and line.strip():
                damaged.append(line)
    return rows

def write_text(path: Path, content: str) -> None:
    """Keep identical inputs stable for export caching. Replace changed data atomically."""
    if path.is_file() and path.read_text("utf-8") == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as stream:
        temp = Path(stream.name)
        stream.write(content)
    try:
        replace_file(temp, path)
    finally:
        temp.unlink(missing_ok=True)
