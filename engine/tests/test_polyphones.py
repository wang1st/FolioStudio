"""Exercise both input conventions, book isolation and actual phrase boundaries."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pron_layer
from pipeline.chunk import chunk_text, spoken_count, split_near_middle, TAG
from pipeline.config import Book
from pipeline.pron_audit import audit_book
from pytone import to_tone3_diacritic


class Readings(unittest.TestCase):
    def setUp(self):
        self.env = Book({}).pron_env()
        ctx = patch.dict(os.environ, self.env)
        ctx.start()
        self.addCleanup(ctx.stop)

    def test_single_cell_keeps_its_character_and_mark_positions(self):
        for punctuation in ("（弟）", "(弟)"):
            hits = []
            text = f"甲，{punctuation}，长大。"
            spoken = pron_layer.apply(text, matches=hits)
            self.assertEqual(spoken, "甲，弟；{zhang3}{da4}。")
            self.assertEqual(hits[0][:2], (text.index("长大"), "长大"))
        self.assertEqual(pron_layer.apply("（二）父母（兄弟），其余。"), "（二）父母（兄弟），其余。")

    def test_context_wins_without_cascading(self):
        self.assertEqual(pron_layer.apply("长大，长大衣。"), "{zhang3}{da4}，{chang2}{da4}{yi1}。")
        self.assertEqual(pron_layer.apply("供养、提供养分"),
                         "{gong4}{yang3}、{ti2}{gong1}{yang3}{fen4}")
        self.assertIn("{cheng2}{le5}", pron_layer.apply("成了无止境的挣扎"))
        self.assertIn("{wei4}{le5}", pron_layer.apply("为了达到目标"))

    def test_terminal_citation_remains_audible_without_touching_body_notes(self):
        self.assertEqual(pron_layer.apply("甲。（古本《乙》）"), "甲；古本，乙。")
        self.assertEqual(pron_layer.apply("甲。（《乙·丙》）。"), "甲；乙，丙。")
        for plain in ("古本《乙》", "甲。（乙）", "甲。（《乙》）丙。"):
            self.assertEqual(pron_layer.apply(plain), plain)

    def test_cross_word_false_positives(self):
        self.assertEqual(pron_layer.apply("三处在施工，看守门员，台上当主持人。"),
                         "三处在施工，看守门员，台上当主持人。")
        self.assertEqual(pron_layer.apply("处在"), "{chu3}{zai4}")
        self.assertEqual(pron_layer.apply("看守"), "{kan1}{shou3}")

    def test_book_switch_and_punctuation(self):
        plain = pron_layer.apply("数“")
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "dictionary.json"
            rules.write_text(json.dumps({"rules": [{"from": "数“", "pinyin": "shu3"}]}), "utf8")
            book = Book({"voice": {"overrides": str(rules)}})
            self.assertEqual(pron_layer.apply("数“", env=book.pron_env()), "{shu3}“")
            self.assertEqual(pron_layer.apply("著{zhuo2}衣"), "{zhuo2}衣")
        self.assertEqual(pron_layer.apply("数“"), plain)

    def test_tone_numbers(self):
        self.assertEqual(to_tone3_diacritic("lǜ nǚ， de"), "lv4 nv3 de5")
        self.assertEqual(to_tone3_diacritic("zhang3"), "zhang3")

    def test_encoded_text_is_already_complete(self):
        with patch.dict(os.environ, PRON_INPUT="encoded"):
            for text in ("参{chan2}长大", "长大", "云{bo1}{re3}"):
                self.assertEqual(pron_layer.apply(text), text)
            self.assertEqual(spoken_count("云{bo1}{re3}"), 3)
        self.assertEqual(spoken_count("著{zhuo2}衣"), 2)

    def test_never_slice_a_pronunciation(self):
        text = "甲" * 14 + "著{zhuo2}衣" + "{xin1}{xin1}" * 4
        for chunks in (chunk_text(text, 12, 17), split_near_middle(text)):
            self.assertEqual("".join(chunks), text)
            self.assertEqual(sum(len(TAG.findall(x)) for x in chunks), 9)
            self.assertTrue(any("著{zhuo2}" in part for part in chunks))
        self.assertEqual(split_near_middle("著{zhuo2}"), ["著{zhuo2}"])

    def test_audit_does_not_invent_words_across_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            items = [{"text": text} for text in ["银", "行", "银行", "提供养分"]]
            chapters = [{"index": 1, "sections": [{"items": items}]}]
            Path(tmp, "chapters.json").write_text(json.dumps(chapters), "utf8")
            book = Book({"slug": "audit", "build": tmp, "out": tmp, "voice": {"ref": "unused"}})
            report = audit_book(book)
            self.assertEqual(dict(report["top_hits"])["银行"], 1)
            self.assertNotIn("供养", dict(report["top_hits"]))
            self.assertEqual(report["annotations"], 2)

    def test_phrase_boundaries(self):
        text = "进行业务，执行业务，看护士，长出了一口气，应当成为，理当作为。"
        self.assertEqual(pron_layer.apply(text), text)
        from pipeline.pron_audit import _uncovered
        encoded = "{bo1}{re3}，银行"
        self.assertEqual(list(_uncovered(encoded, encoded, "encoded")), ["银行"])

    def test_qa_only_recovers_matching_syllables(self):
        from pipeline.asr_text import comparable_text
        import sys
        from types import SimpleNamespace
        module = SimpleNamespace(Style=SimpleNamespace(TONE3=1),
                                 lazy_pinyin=lambda *a, **k: ["yun2", "bo1", "re3"])
        with patch.dict(os.environ, PRON_INPUT="encoded"), patch.dict(sys.modules, pypinyin=module):
            self.assertEqual(comparable_text("云{bo1}{re3}", "云般若"), ("云般若", "云般若"))
            self.assertEqual(comparable_text("云{bo1}{ruo4}", "云般若"), ("云般�", "云般若"))
            self.assertEqual(comparable_text("云{bo1}{re3}", "云般"), ("云��", "云般"))

