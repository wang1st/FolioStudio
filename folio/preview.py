"""Listen-copy preview using production slicing, preserving editor positions."""

import re
import sys
from .core import ENGINE, save

sys.path.insert(0, str(ENGINE))
try:
    import pron_layer
    from pipeline.chunk import chunk_text
finally:
    sys.path.pop(0)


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
    return "\n\n".join(pieces), marks
