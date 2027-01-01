"""Listen-copy preview using production slicing, preserving editor positions."""

import re
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path
from .core import ENGINE, read, save

sys.path.insert(0, str(ENGINE))
try:
    import pron_layer
    from pipeline.chunk import chunk_text
finally:
    sys.path.pop(0)


@lru_cache(maxsize=2)
def _individual_tokens(path, stamp):
    data = read(path)
    tokens = data["model"]["vocab"]
    if not isinstance(tokens, dict) or not tokens:
        return None
    return frozenset(t for t in tokens if len(t) == 1) | {
        row["content"] for row in data.get("added_tokens", [])
    }


def listen_candidates(model, spoken):
    """Unannotated characters without their own token merit a listen, not a QA failure."""
    if not model:
        return {}
    try:
        path = Path(model) / "tokenizer.json"
        st = path.stat()
        if not path.is_file() or st.st_size > 64 * 1024**2:
            return {}
        known = _individual_tokens(path, (st.st_size, st.st_mtime_ns))
    except (OSError, KeyError, TypeError, ValueError):
        return {}
    if not known:
        return {}
    return Counter(
        ch
        for ch in re.findall(
            r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]", spoken
        )
        if ch not in known
    )


def annotate(lib, project, original):
    # Keep edits isolated from any production job already in progress.
    env = {}
    if project["overrides"]:
        path = lib.folder(project) / "preview-rules.json"
        save(path, {"rules": lib.overrides(project)})
        env["PRON_OVERRIDES"] = str(path)
    pieces, marks = [], []
    start = 0
    for para in re.split(r"\n\s*\n", original):
        for chunk in chunk_text(para):
            index = original.find(chunk, start)
            hits = []
            pieces.append(pron_layer.apply(chunk, env=env, matches=hits))
            if index < 0:
                continue
            start = index + len(chunk)
            for pos, word, raw in hits:
                if chunk[pos : pos + len(word)] != word:
                    continue
                syllables = " ".join(re.findall(r"\{([^}]+)\}", raw))
                if syllables:
                    marks.append((index + pos, word, syllables))
    if project.get("reading_profile"):
        from .reading import narration_text

        copy = narration_text(project, original)
        pieces = [
            pron_layer.apply(chunk, env=env)
            for para in re.split(r"\n\s*\n", copy)
            for chunk in chunk_text(para)
        ]
    return "\n\n".join(pieces), marks
