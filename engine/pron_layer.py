"""Pronunciation for the synthesis copy only. Prefer longer phrases, then file order."""
import json
import os
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from pytone import to_tone3_diacritic

_HAN = re.compile("[一-鿿]")
_ANNO = re.compile(r"([一-鿿])?\{([a-zA-ZüÜ]+[1-5])\}")
_HERE = Path(__file__).resolve().parent


def _replacement(rule, mode="voxcpm"):
    word = rule["from"]
    sounds = to_tone3_diacritic(rule.get("pinyin") or "").split()
    if not sounds or len(sounds) != len(_HAN.findall(word)):
        return word
    # Preserve punctuation inside a rule such as 数“.
    syllables = iter(sounds)
    return ("，" if rule.get("pause_before") else "") + _HAN.sub(lambda _: "{%s}" % next(syllables), word)


@lru_cache(maxsize=8)
def _compile(paths):
    active = []
    for path, _ in paths:
        for rule in json.loads(path.read_text("utf-8-sig")).get("rules", []):
            if (rule.get("enabled", True) and rule.get("from") and rule.get("pinyin")
                    and rule.get("mode", "voxcpm") == "voxcpm"):
                active.append(rule)
    active.sort(key=lambda r: -len(r["from"]))

    def guard(value):
        return tuple(value) if isinstance(value, list) else value

    index = defaultdict(list)
    for r in active:
        word = r["from"]
        index[word[0]].append((word, guard(r.get("not_after")),
                               guard(r.get("not_before")), _replacement(r)))
    return dict(index)


def _index(env):
    paths = [env.get("PRON_OVERRIDES"),
             env.get("PRON_JSON") or _HERE / "pron_xy.json",
             env.get("PRON_EXTRA", _HERE / "pron_voxcpm_extra.json")]
    # Detect dictionaries edited in place during a running studio session.
    return _compile(tuple((Path(p), Path(p).stat().st_mtime_ns) for p in paths if p))


def apply(text, mode="voxcpm", *, hits=None, env=os.environ, matches=None):
    if env.get("PRON_INPUT") == "encoded":
        return text
    if "{" in text:
        text = _ANNO.sub(r"{\2}", text)
    index = _index(env)
    out, end = [], 0
    for i, ch in enumerate(text):
        if i < end:
            continue
        for word, left, right, replacement in index.get(ch, ()):
            if not text.startswith(word, i) or left and text.endswith(left, 0, i):
                continue
            if right and text.startswith(right, i + len(word)):
                continue
            out.extend((text[end:i], replacement))
            end = i + len(word)
            if matches is not None:
                matches.append((i,word,replacement))
            if hits is not None:
                hits[word] += 1
            break
    out.append(text[end:])
    # Table cells like "，(甲)，" can be swallowed as stage directions.
    # Preserve the word and both boundaries. Match after recording raw offsets.
    spoken = re.sub(r"(?<=，)(?:（([一-鿿])）|\(([一-鿿])\))，",
                    lambda m: (m[1] or m[2]) + "；", "".join(out))
    # A trailing parenthesized citation may sound like a stage direction.
    # Keep every word and attach the source to the preceding sentence.
    return re.sub(r"。（([^（）《》。！？\n]{0,20})《([^《》（）\n]{1,80})》）。?$",
                  lambda m: "；" + (m[1] + "，" if m[1] else "")
                  + m[2].replace("·", "，") + "。", spoken)
