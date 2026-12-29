"""Audit the exact text chunks and rule matches used at synthesis time."""
import json
import re
import sys
from collections import Counter, defaultdict

import pron_layer
from pipeline.chunk import CJK, TAG, cjk_count
from pipeline.config import Book
from pipeline.records import iter_items, write_text

WATCH = {
    "了": ["了生脱死", "明了", "未了", "了然", "了知", "了义", "直了", "不了了之"],
    "著": ["执著", "著相", "无著", "显著", "著作"],
    "伽": ["僧伽", "瑜伽", "伽蓝", "楞伽", "摩睺罗伽", "菩提伽耶"],
    "行": ["行者", "行由", "行棒行喝", "银行", "行号"],
    "说": ["游说", "说客", "佛说", "经说"],
    "为": ["无为", "有为", "为了", "因为"],
    "重": ["重关", "重增", "重复", "重要", "重建", "重叠", "重重", "多重"],
    "长": ["长老", "长跪", "长养", "增长", "长大", "班长", "助长"],
    "数": ["数起", "数数", "数不尽"],
    "处": ["处在", "处境", "独处"],
    "乐": ["极乐", "音乐", "快乐", "菩萨乐"],
}


# Even valid pinyin was insufficient on these trials. Keep these separate
# from missing annotations and do not treat the list as confirmed errors.
_LISTEN = re.compile("多重因缘|重新数起|台上当|看守门员|[一二两三四五六七八九十几]处在|无明了|满了无")
_GROUP = re.compile(f"(?:{TAG.pattern})+")
_TOKEN = re.compile(f"{TAG.pattern}|{CJK.pattern}")
_RISKS = {w: ch for ch, words in WATCH.items() for w in words}
_WATCH = re.compile("(?=(" + "|".join(map(re.escape, _RISKS)) + "))")


def _uncovered(text, spoken, mode):
    # Map by Han position, ignoring commas inserted for pauses. Strip only
    # inline instructions. A standalone encoded syllable occupies one slot.
    if "{" in text:
        if mode == "inline":
            text = re.sub(f"(?<={CJK.pattern}){TAG.pattern}", "", text)
        text = TAG.sub("甲", text)
    mask = _TOKEN.findall(spoken)
    positions = {m.start(): i for i, m in enumerate(CJK.finditer(text))}
    for match in _WATCH.finditer(text):
        word = match[1]
        index = positions[match.start()] + word.index(_RISKS[word])
        if index >= len(mask) or len(mask[index]) == 1:
            yield word


def audit_book(book):
    hits, annotations, misses = Counter(), Counter(), Counter()
    count = 0
    listen = []
    env = book.pron_env()
    for jid, chapter, item in iter_items(book.chapters()):
        text = item["text"]
        spoken = pron_layer.apply(text, hits=hits, env=env)
        annotations.update(_GROUP.findall(spoken))
        count += cjk_count(text)
        if _WATCH.search(text):
            misses.update(_uncovered(text, spoken, book.pron_input))
        for match in _LISTEN.finditer(text):
            listen.append(dict(chapter=chapter, id=jid, position=match.start()+1,
                               phrase=match[0], wav=f"parts/{jid}.wav"))
    uncovered = defaultdict(list)
    for word, n in misses.items():
        uncovered[_RISKS[word]].append({"word": word, "count": n})
    rules = json.loads(book.pron_json.read_text("utf-8-sig")).get("rules", [])
    report = dict(book=book.slug, text_cjk=count, rules=len(rules),
                  rule_hits=sum(hits.values()), top_hits=hits.most_common(20),
                  annotations=sum(annotations.values()), top_annotations=annotations.most_common(20),
                  uncovered_watch=uncovered, listen_review=listen, pron_json=str(book.pron_json))
    out = book.out / "pron_audit.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_text(out, json.dumps(report, ensure_ascii=False, indent=1))
    print(f"text {count} cjk, rules {len(rules)}, hits {report['rule_hits']}, "
          f"annotations {report['annotations']}")
    print("UNCOVERED high-risk contexts:" if misses else "all watched contexts are covered by a pronunciation rule")
    for word, n in misses.items():
        print(f"  {_RISKS[word]}: {word} × {n}")
    if listen:
        print(f"listen_review: {len(listen)} occurrences -> {out}")
    print(f"-> {out}")
    return report


def main():
    audit_book(Book.load(sys.argv[1]))


if __name__ == "__main__":
    main()
