"""Synthetic, local fixtures only. No speech service or network is required."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from pypdf import PdfWriter
from pypdf.annotations import Link
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from folio.ingest import read_source


class SourceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def archive(self, name, files):
        path = self.root / name
        with ZipFile(path, "w") as z:
            for key, value in files.items():
                z.writestr(key, value)
        return path

    def test_original_and_encoding(self):
        text = "字形、拼音{yin1}、2026 年与数目都保留。\n\n结尾。"
        path = self.root / "一篇.txt"
        for encoding in ("utf-8-sig", "utf-16", "gb18030"):
            path.write_bytes(text.encode(encoding))
            self.assertEqual(read_source(path), ("一篇", [{"title": "一篇", "text": text}]))

    def test_folder_in_natural_order(self):
        (self.root / "10_结束.txt").write_text("乙。", encoding="utf8")
        (self.root / "2_文件.md").write_text("# 开始\n\n甲。", encoding="utf8")
        (self.root / "private.bin").write_bytes(b"\0")
        title, chapters = read_source(self.root)
        self.assertEqual(title, self.root.name)
        self.assertEqual(chapters, [dict(title="开始", text="甲。"), dict(title="结束", text="乙。")])

    def test_markdown_rejects_external_or_escaping_links(self):
        path = self.root / "intro.md"
        for sample in ["[介绍](https://example.invalid)", "![图](./a/../../outside.png)",
                       '<a href="file:///data">文件</a>', "<https://example.invalid>"]:
            path.write_text(sample, encoding="utf8")
            with self.assertRaises(ValueError):
                read_source(path)

    def test_word_runs_and_deletions(self):
        body = """<w:document xmlns:w="urn:example"><w:body>
          <w:p><w:r><w:t>日</w:t></w:r><w:del><w:r><w:t>旧</w:t></w:r></w:del>
          <w:r><w:t>月。</w:t><w:br/><w:t>天地。</w:t></w:r></w:p>
          <w:p><w:r><w:t>星河。</w:t></w:r></w:p></w:body></w:document>"""
        path = self.archive("稿.docx", {"word/document.xml": body})
        self.assertEqual(read_source(path)[1][0]["text"], "日月。\n天地。\n\n星河。")

    def epub(self, first="first.xhtml", body=None):
        files = {
            "META-INF/container.xml": '<container><rootfile full-path="OPS/package.opf"/></container>',
            "OPS/package.opf": f"""<package xmlns="urn:opf">
              <metadata><title>秋日</title></metadata>
              <manifest>
               <item id="b" media-type="application/xhtml+xml" href="second.xhtml"/>
               <item id="a" media-type="application/xhtml+xml" href="{first}"/>
              </manifest>
              <spine><itemref idref="a"/><itemref idref="b"/></spine></package>""",
            "OPS/second.xhtml": "<html><body><p>落叶。</p></body></html>",
            "OPS/first.xhtml": body or """<html xmlns="urn:xhtml">
                <head><title>第一页</title></head><body><h1>开篇</h1>
                <p>清<em>风</em>来。<script>忽略脚本</script></p></body></html>""",
        }
        return self.archive("册.epub", files)

    def test_spine_and_inline_text(self):
        title, chapters = read_source(self.epub())
        self.assertEqual(title, "秋日")
        self.assertEqual(chapters[0], {"title": "开篇", "text": "开篇\n\n清风来。"})
        self.assertEqual(chapters[1]["text"], "落叶。")

    def test_archive_safety(self):
        for href in ("https://example.invalid", "../../test", "%2e%2e/%2e%2e/secret"):
            with self.assertRaises(ValueError):
                read_source(self.epub(href))
        with self.assertRaises(ValueError):
            read_source(self.epub(body='<html><body><img src="//example.invalid"/></body></html>'))
        for files in (
            {"../side.txt": "xx", "word/document.xml": "<doc/>"},
            {"word/document.xml": '<!DOCTYPE a [<!ENTITY t "xx">]><doc>&t;</doc>'},
            {"word/document.xml": "<doc/>", "word/_rels/doc.rels": '<r TargetMode="External"/>'},
            {"META-INF/encryption.xml": "encrypted"},
        ):
            with self.assertRaises(ValueError):
                read_source(self.archive("拒绝.docx", files))

    def pdf(self, encrypted=False, blank=False, link=False):
        writer = PdfWriter()
        page = writer.add_blank_page(width=300, height=300)
        if not blank:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                     NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
            })
            stream = DecodedStreamObject()
            stream.set_data(b"BT /F1 16 Tf 15 120 Td (Chapter 1.) Tj ET")
            page[NameObject("/Contents")] = stream
        if link:
            writer.add_annotation(0, Link(rect=(0, 0, 50, 50), url="https://example.invalid"))
        if encrypted:
            writer.encrypt("example")
        path = self.root / "sample.pdf"
        writer.write(str(path))
        return path

    def test_pdf_text_only(self):
        self.assertEqual(read_source(self.pdf())[1][0]["text"], "Chapter 1.")
        with self.assertRaises(ValueError):
            read_source(self.pdf(encrypted=True))
        with self.assertRaises(ValueError):
            read_source(self.pdf(blank=True))
        with self.assertRaises(ValueError):
            read_source(self.pdf(link=True))

    def test_symlink_cannot_escape_project(self):
        source = self.root / "private.txt"
        source.write_text("不得读取", "utf8")
        folder = self.root / "book"
        folder.mkdir()
        try:
            (folder / "chapter.txt").symlink_to(source)
        except OSError:
            self.skipTest("Symbolic links are unavailable for this account.")
        with self.assertRaises(ValueError):
            read_source(folder)

    def test_link_is_rejected_before_file_read(self):
        file = self.root / "chapter.txt"
        file.write_text("示例", "utf8")
        with patch.object(Path, "is_symlink", lambda path: path == file), \
                patch("folio.ingest._bytes") as read, self.assertRaises(ValueError):
            read_source(self.root)
        read.assert_not_called()

    def test_engine_index_and_project(self):
        home = self.root / "_work"
        build = home / "build"
        build.mkdir(parents=True)
        index = build / "chapters.json"
        items = [{"para": p, "text": t} for p, t in [(0, "月"), (0, "亮。"), (1, "晴。")]]
        data = [{"album": "书", "title": "第一章", "sections": [{"items": items}]}]
        index.write_text(json.dumps(data), "utf8")
        expected = ("书", [{"title": "第一章", "text": "月亮。\n\n晴。"}])
        self.assertEqual(read_source(index), expected)
        config = home / "books" / "book.json"
        config.parent.mkdir()
        for path in ("_work/build", "build", str(build)):
            config.write_text(json.dumps({"title": "书", "build": path, "python": "ignored",
                                          "voice": {"ref": "ignored"}}), "utf8")
            self.assertEqual(read_source(config), expected)
        text_dir = home / "text"
        text_dir.mkdir()
        (text_dir / "1_第一章.txt").write_text("月亮。\n\n晴。", "utf8")
        config.write_text(json.dumps({"title": "书", "text_dir": "text"}), "utf8")
        self.assertEqual(read_source(config), expected)

    def test_sandboxed_project(self):
        source = self.root / "project"
        source.mkdir()
        config = source / "book.json"
        (self.root / "other.txt").write_text("不应读取", "utf8")
        for outside in (str(self.root), "..", "../outside", "https://example.invalid",
                        "\\\\example.invalid\\share", "/var"):
            config.write_text(json.dumps({"text_dir": outside}), "utf8")
            with self.assertRaises(ValueError):
                read_source(config)

    def test_size_and_empty(self):
        path = self.root / "input.txt"
        path.write_text("文字", "utf8")
        for setting in ("MAX_BYTES", "MAX_CHARS", "MAX_CHAPTERS"):
            with patch("folio.ingest." + setting, 0), self.assertRaises(ValueError):
                read_source(path)
        path.write_text("  \n", "utf8")
        with self.assertRaises(ValueError):
            read_source(path)
        with self.assertRaises(ValueError):
            read_source(self.root / "unsupported.bin")
