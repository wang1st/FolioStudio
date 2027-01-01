"""Read local manuscripts as plain data. Never run a project's tools or extract ZIPs."""

from __future__ import annotations

import io
import json
import re
import stat
import zlib
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from defusedxml import ElementTree as XML
from defusedxml.common import DefusedXmlException


MAX_BYTES = 64 * 1024 * 1024
MAX_EXPANDED = 256 * 1024 * 1024
MAX_CHAPTERS = 2_000
MAX_CHARS = 4_000_000
_TEXT = {".txt", ".md", ".markdown"}
_INVALID = re.compile(r"[\0\ud800-\udfff]")
_UNSAFE = "只支持本地文件，不能包含外链、越界路径或符号链接。"
_LARGE = "文档过大，请按章节拆分后导入。"
_EMPTY = "未提取到可朗读正文。扫描件或图片请先进行文字识别。"


def _checked(path: Path) -> Path:
    if (
        str(path).startswith(("//", "\\\\"))
        or ".." in path.parts
        or (path.drive and not path.is_absolute())
        or ":" in str(path)[len(path.anchor) :]
    ):
        raise ValueError(_UNSAFE)
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError(_UNSAFE)
    return path


def _bytes(path: Path) -> bytes:
    if not path.is_file():
        raise ValueError("找不到可读取的文稿。")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(_LARGE)
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(_LARGE)
    return data


def _decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
    if "\0" in text:
        raise ValueError("文件含二进制数据，请另存为 UTF-8 纯文本。")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _text(path: Path) -> dict:
    text = _decode(_bytes(path))
    if len(text) > MAX_CHARS:
        raise ValueError(_LARGE)
    if path.suffix.lower() != ".txt":
        refs = r"""(?:\]\(\s*<?|^[ \t]*\[[^\]\n]+\]:\s*<?|\b(?:href|src)\s*=\s*["'])([^\s"')>]+)"""
        for link in re.finditer(refs, text, re.M | re.I):
            _archive_path("", link[1])
        if re.search(r"<(?:[a-z][\w+.-]*://|mailto:|//)", text, re.I):
            raise ValueError(_UNSAFE)
    title = re.sub(r"^\d+[_\s-]+", "", path.stem) or path.stem
    first, _, body = text.partition("\n")
    header = re.fullmatch(r"(?:#\s+|title:\s*)(.+)", first.strip(), re.I)
    if header and body.strip():
        title, text = header[1].strip(), body.lstrip("\n")
    return {"title": title, "text": text}


def _folder(path: Path):
    sources = []
    total = 0
    for entry in path.iterdir():
        if entry.name.startswith(".") or entry.suffix.lower() not in _TEXT:
            continue
        _checked(entry)
        if entry.is_file():
            total += entry.stat().st_size
            sources.append(entry)
        if total > MAX_BYTES or len(sources) > MAX_CHAPTERS:
            raise ValueError(_LARGE)

    def sequence(file):
        return [
            int(s) if s.isdecimal() else s.casefold()
            for s in re.split(r"(\d+)", file.name)
        ]

    for source in sorted(sources, key=sequence):
        yield _text(source)


def _chapters(chapters):
    if not isinstance(chapters, list):
        raise ValueError("章节索引必须是列表。")
    for i, chapter in enumerate(chapters, 1):
        paragraphs = []
        for section in chapter["sections"]:
            parts = []
            previous = None
            for item in section["items"]:
                if parts and item.get("para") != previous:
                    paragraphs.append("".join(parts))
                    parts = []
                previous = item.get("para")
                parts.append(item["text"])
            if parts:
                paragraphs.append("".join(parts))
        yield {
            "title": chapter.get("title") or f"第 {i} 章",
            "text": "\n\n".join(paragraphs),
        }


def _book_dir(config: Path, value: str) -> Path:
    # A config in <workspace>/books may refer to sibling build and text folders.
    root = config.parent
    if root.name == "books":
        root = root.parent
    if not isinstance(value, str) or not value or value.startswith(("//", "\\\\")):
        raise ValueError(_UNSAFE)
    candidate = Path(value.replace("\\", "/"))
    if not candidate.is_absolute():
        if PureWindowsPath(value).drive or ":" in value:
            raise ValueError(_UNSAFE)
        if root.name == "_work" and candidate.parts[:1] == ("_work",):
            candidate = Path(*candidate.parts[1:])
        candidate = root / candidate
    if not candidate.is_relative_to(root) or candidate == root or not root.name:
        raise ValueError(_UNSAFE)
    return _checked(candidate)


def _project(path: Path):
    data = json.loads(_decode(_bytes(path)))
    if isinstance(data, list):
        title = data[0].get("album") if data else None
        return title or path.stem, _chapters(data)
    if not isinstance(data, dict):
        raise ValueError("无法识别书籍配置。")
    title = data.get("title") or path.stem
    if data.get("build"):
        index = _checked(_book_dir(path, data["build"]) / "chapters.json")
        if index.is_file():
            return title, _chapters(json.loads(_decode(_bytes(index))))
    if data.get("text_dir"):
        return title, _folder(_book_dir(path, data["text_dir"]))
    raise ValueError("缺少章节索引或本地文稿目录。")


def _archive_path(base: str, href: str) -> str:
    """Resolve URI references within the ZIP, including legal parent segments."""
    ref = urlsplit(href)
    name = unquote(ref.path, errors="strict")
    if (
        ref.scheme
        or ref.netloc
        or name.startswith("/")
        or any(c in name for c in ":\\\0")
    ):
        raise ValueError(_UNSAFE)
    parts = base.split("/")[:-1]
    for part in name.split("/"):
        if part == "..":
            if not parts:
                raise ValueError(_UNSAFE)
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)


def _check_zip(book: ZipFile):
    entries = book.infolist()
    if len(entries) > 8192 or sum(e.file_size for e in entries) > MAX_EXPANDED:
        raise ValueError(_LARGE)
    names = set()
    for entry in entries:
        name = entry.filename
        if entry.flag_bits & 1 or name.lower() == "meta-inf/encryption.xml":
            raise ValueError("请先解密文档再导入。")
        if (
            stat.S_ISLNK(entry.external_attr >> 16)
            or name in names
            or ".." in name.split("/")
            or name.startswith("/")
            or "\\" in name
            or ":" in name
        ):
            raise ValueError(_UNSAFE)
        names.add(name)


def _xml(book: ZipFile, name: str):
    if book.getinfo(name).file_size > 16 * 1024 * 1024:
        raise ValueError(_LARGE)
    root = XML.fromstring(book.read(name))
    for node in root.iter():
        for key, value in node.attrib.items():
            if key.split("}")[-1] in {"href", "src", "Target"}:
                _archive_path(name, value)
            if key == "TargetMode" and value.lower() == "external":
                raise ValueError(_UNSAFE)
    return root


def _docx(book: ZipFile) -> str:
    for name in book.namelist():
        if name.endswith(".rels"):
            _xml(book, name)
    body = _xml(book, "word/document.xml")
    paragraphs = []

    def visit(node, parts):
        tag = node.tag.split("}")[-1]
        if tag in {"del", "moveFrom"}:
            return
        if tag == "p":
            parts = []
        if tag == "t":
            parts.append(node.text or "")
        if tag in {"tab", "br", "cr"}:
            parts.append("\t" if tag == "tab" else "\n")
        for child in node:
            visit(child, parts)
        if tag == "p" and parts:
            paragraphs.append("".join(parts))

    visit(body, [])
    return "\n\n".join(paragraphs)


_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCKS = _HEADINGS | {
    "p",
    "li",
    "div",
    "section",
    "tr",
    "blockquote",
    "article",
    "caption",
    "table",
}
_PAGE_KINDS = {
    "toc": "目录",
    "cover": "封面",
    "preface": "序言",
    "foreword": "序言",
    "afterword": "后记",
    "appendix": "附录",
    "bibliography": "参考文献",
    "acknowledgments": "致谢",
    "copyright-page": "版权",
    "index": "索引",
    "endnotes": "注释",
    "footnotes": "注释",
    "advertisement": "广告",
}
_TITLE_KINDS = (
    (r"目录|目次|contents|tableofcontents", "目录"),
    (r"封面|扉页|cover", "封面"),
    (r"版权(?:页|信息|声明)?|图书在版编目.*|copyright", "版权"),
    (r"序|前言|.{0,12}版序|自序.*|序言.*|foreword|preface", "序言"),
    (r"附录.*|appendix.*", "附录"),
    (r"引用文献|参考文献.*|参考书目.*|bibliography", "参考文献"),
    (r"致谢|鸣谢|acknowledg[e]?ments", "致谢"),
    (r"后记.*|跋|afterword", "后记"),
    (r"注释|尾注|脚注|endnotes|footnotes", "注释"),
    (r"索引|人名索引|index", "索引"),
    (r"广告|新书推荐|延伸阅读|更多好书|图书推荐", "广告"),
)


def _roles(node):
    tokens = node.get("{http://www.idpf.org/2007/ops}type", "").lower().split()
    roles = node.get("role", "").lower().split()
    return set(tokens) | {role.removeprefix("doc-") for role in roles}


def _page_kind(body, heading, title, nav, linear):
    # Suggestions for the picker only. Never delete a chapter based on its name.
    roles = _roles(body)
    for role, kind in _PAGE_KINDS.items():
        if role in roles:
            return kind
    for value in (heading, title):
        value = re.sub(r"\s+", "", value or "").casefold()
        for pattern, kind in _TITLE_KINDS:
            if re.fullmatch(pattern, value):
                return kind
    if nav:
        return "目录"
    return "正文" if linear else "附页"


def _skip(node, tag, figures, notes):
    """Match structural metadata, not body text or arbitrary superscripts."""
    if tag in {"script", "style", "iframe", "object", "noscript", "rp", "rt"}:
        return "排版"
    roles = _roles(node)
    classes = node.get("class", "").casefold().split()
    if tag == "nav" or "navigation" in roles:
        return "导航"
    if "pagebreak" in roles:
        return "页码"
    if "advertisement" in roles or "advertisement" in classes:
        return "广告"
    if not notes and (
        roles & {"footnote", "footnotes", "endnote", "endnotes", "noteref"}
        or set(classes) & {"footnote", "endnote", "noteref"}
    ):
        return "注释"
    if not figures:
        if tag == "figcaption" or set(classes) & {"figcaption", "image-caption"}:
            return "图注"
        if (
            tag == "div"
            and any(re.fullmatch(r"(?:image|figure)\d*", cls) for cls in classes)
            and node.find("./{*}img") is not None
        ):
            return "图注"
    return None


def _xhtml(body, *, figures, notes):
    parts = []
    skipped = {}
    heading = ""

    def visit(node):
        nonlocal heading
        tag = node.tag.split("}")[-1].lower()
        reason = _skip(node, tag, figures, notes)
        if reason:
            if reason != "排版":
                skipped[reason] = skipped.get(reason, 0) + 1
            return
        if tag in _BLOCKS or tag == "br":
            parts.append("\n")
        start = len(parts)
        if node.text:
            parts.append(node.text)
        for child in node:
            visit(child)
            if child.tail:
                parts.append(child.tail)
        if tag in _HEADINGS and not heading:
            heading = "".join(parts[start:]).strip()
        if tag in {"td", "th"}:
            # Separate cells without inventing spoken labels. Exclude cells
            # consisting solely of the lines and arrows of a layout diagram.
            cell = "".join(parts[start:]).strip()
            del parts[start:]
            if cell and not re.fullmatch(r"[｜|─—↑↓↘↙╲╱\s]+[？?]?", cell):
                parts.append(cell + "\u3000")
        if tag in _BLOCKS:
            parts.append("\n")

    visit(body)
    lines = (line.strip() for line in "".join(parts).split("\n"))
    text = re.sub(r"\n{2,}", "\n\n", "\n".join(lines)).strip()
    return text, heading, skipped


def _epub(book: ZipFile, fallback: str, meta, figures, notes):
    container = _xml(book, "META-INF/container.xml")
    package = _archive_path("", container.find(".//{*}rootfile").attrib["full-path"])
    opf = _xml(book, package)
    title = opf.findtext(".//{*}metadata/{*}title") or fallback
    meta["author"] = (opf.findtext(".//{*}metadata/{*}creator") or "").strip()
    manifest = {
        node.attrib["id"]: node for node in opf.findall(".//{*}manifest/{*}item")
    }
    # EPUB 2 names a cover item by id. EPUB 3 marks the image directly.
    cover_ids = {
        n.get("content")
        for n in opf.findall(".//{*}metadata/{*}meta")
        if n.get("name") == "cover"
    }
    for key, item in manifest.items():
        if (
            key not in cover_ids
            and "cover-image" not in item.get("properties", "").split()
        ):
            continue
        if item.get("media-type") not in {"image/jpeg", "image/png"}:
            continue
        image = _archive_path(package, item.attrib["href"])
        if (
            image in book.NameToInfo
            and book.getinfo(image).file_size <= 8 * 1024 * 1024
        ):
            data = book.read(image)
            if data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
                meta["cover"] = data
                break
    chapters = []
    total = chars = 0
    for ref in opf.findall(".//{*}spine/{*}itemref"):
        item = manifest[ref.attrib["idref"]]
        name = _archive_path(package, item.attrib["href"])
        if item.get("media-type") not in {"application/xhtml+xml", "text/html"}:
            raise ValueError("EPUB 包含不支持的章节格式，请先导出为文本。")
        total += book.getinfo(name).file_size
        if total > MAX_EXPANDED:
            raise ValueError(_LARGE)
        doc = _xml(book, name)
        body = doc.find(".//{*}body")
        if body is None:
            raise ValueError("EPUB 章节缺少正文。")
        text, heading, skipped = _xhtml(body, figures=figures, notes=notes)
        for reason, count in skipped.items():
            meta["omitted"][reason] = meta["omitted"].get(reason, 0) + count
        if not text:
            continue
        chars += len(text)
        if chars > MAX_CHARS:
            raise ValueError(_LARGE)
        page = doc.findtext(".//{*}title")
        chapter_title = heading or page or f"第 {len(chapters) + 1} 章"
        kind = _page_kind(
            body,
            heading,
            page,
            "nav" in item.get("properties", "").split(),
            ref.get("linear") != "no",
        )
        chapters.append({"title": chapter_title, "text": text})
        meta["kinds"].append(kind)
        meta["omitted_by_chapter"].append(skipped)
        if len(chapters) > MAX_CHAPTERS:
            raise ValueError(_LARGE)
    return title, chapters


def _pdf(data: bytes, title: str):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("请先解密 PDF 再导入。")
        on_open = reader.root_object.get("/OpenAction")
        on_open = on_open.get_object() if on_open else None
        if reader.root_object.get("/AA") or (
            isinstance(on_open, dict) and on_open.get("/S") != "/GoTo"
        ):
            raise ValueError("PDF 含自动执行动作，请另存为纯文字 PDF。")
        if len(reader.pages) > MAX_CHAPTERS:
            raise ValueError(_LARGE)
        pages = []
        size = 0
        for page in reader.pages:
            for annotation in page.annotations or []:
                action = annotation.get_object().get("/A")
                if action and action.get_object().get("/S") != "/GoTo":
                    raise ValueError(_UNSAFE)
            text = page.extract_text().strip()
            if text:
                size += len(text)
                if size > MAX_CHARS:
                    raise ValueError(_LARGE)
                pages.append(text)
            elif len(page.images):
                raise ValueError(_EMPTY)
        return title, [{"title": title, "text": "\n\n".join(pages)}]
    except PyPdfError as exc:
        raise ValueError("PDF 已损坏或不受支持。") from exc


def _read(path: Path, meta, figures, notes):
    if path.is_dir():
        return path.name, _folder(path)
    ext = path.suffix.lower()
    if ext in _TEXT:
        chapter = _text(path)
        return chapter["title"], [chapter]
    if ext == ".json":
        return _project(path)
    if ext == ".pdf":
        return _pdf(_bytes(path), path.stem)
    if ext in {".docx", ".epub"}:
        with ZipFile(io.BytesIO(_bytes(path))) as book:
            _check_zip(book)
            if ext == ".epub":
                return _epub(book, path.stem, meta, figures, notes)
            return path.stem, [{"title": path.stem, "text": _docx(book)}]
    raise ValueError(
        "请选择 TXT、Markdown、DOCX、文字 PDF、EPUB、书籍 JSON 或文稿文件夹。"
    )


def read_source(path: Path) -> tuple[str, list[dict]]:
    """Return a title and ordered chapter dictionaries with only title and text."""
    title, rows, _ = read_preview(path)
    return title, rows


def read_preview(
    path: Path, *, include_figures=False, include_notes=False
) -> tuple[str, list[dict], dict]:
    """Read once for the chapter picker. Suggestions have the same order as rows."""
    meta = {"author": "", "omitted": {}, "omitted_by_chapter": [], "kinds": []}
    try:
        title, rows = _read(_checked(Path(path)), meta, include_figures, include_notes)
        if _INVALID.search(title):
            raise ValueError("书名含无效字符。")
        result = []
        size = len(title)
        for row in rows:
            name, text = row["title"], row["text"]
            if not text.strip():
                raise ValueError(_EMPTY)
            size += len(name) + len(text)
            if size > MAX_CHARS or len(result) >= MAX_CHAPTERS:
                raise ValueError(_LARGE)
            if _INVALID.search(text) or _INVALID.search(name):
                raise ValueError("正文含无效字符，请检查文稿编码。")
            result.append(
                {"title": name.strip() or f"第 {len(result) + 1} 章", "text": text}
            )
        if not result:
            raise ValueError(_EMPTY)
        if not meta["kinds"]:
            meta["kinds"] = ["正文"] * len(result)
            meta["omitted_by_chapter"] = [{} for _ in result]
        meta["selected"] = [kind == "正文" for kind in meta["kinds"]]
        return title.strip() or Path(path).stem, result, meta
    except DefusedXmlException as exc:
        raise ValueError(_UNSAFE) from exc
    except (
        OSError,
        UnicodeError,
        KeyError,
        TypeError,
        AttributeError,
        BadZipFile,
        zlib.error,
        XML.ParseError,
        RecursionError,
        NotImplementedError,
        json.JSONDecodeError,
    ) as exc:
        raise ValueError("文档结构、编码或本地路径无效，请检查原文件。") from exc
