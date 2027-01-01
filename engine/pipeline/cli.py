"""Local production CLI. Run python -m pipeline.cli --book book.json status."""
from __future__ import annotations

import argparse
import os

from pipeline.config import Book
from pipeline.run import chapter_batches, print_status, run_all, synth_chapter
from pipeline.tag import tag_chapters


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", required=True)
    ap.add_argument("--chapters", default="",
                    help="comma-separated chapter indexes")
    ap.add_argument("--ids", default="", help="comma-separated chunk ids")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--no-qa", action="store_true")
    ap.add_argument("--redo", action="store_true", help="synth: record a new take; qa: ignore cached transcripts")
    ap.add_argument("--allow-partial", action="store_true")
    ap.add_argument("--text-dir", default="")
    ap.add_argument("--from-run", help="reuse: sibling desktop revision ID")
    ap.add_argument("--tol", type=float, default=None,
                    help="f0fix: 允许偏离全书中位数的比例，默认取配置")
    ap.add_argument("--takes", type=int, default=None,
                    help="f0fix: 每块最多生成几个 take")
    ap.add_argument("--dry-run", action="store_true", help="f0fix: 只审计不重录")
    ap.add_argument("cmd", choices=["build", "status", "synth", "assemble",
                                    "tag", "qa", "cover", "pron", "all",
                                    "f0fix", "reuse"])
    args = ap.parse_args()
    if (args.cmd == "reuse") != (args.from_run is not None):
        ap.error("reuse requires --from-run, only valid with this command")

    book = Book.load(args.book)
    os.environ.update(book.runtime_env)
    chapters = [int(x) for x in args.chapters.split(",") if x.strip()] or None
    ids = [x.strip() for x in args.ids.split(",") if x.strip()] or None

    if (args.ids or args.redo) and args.cmd not in {"synth", "qa"}:
        ap.error("--ids and --redo are available for synth and qa only")
    if args.ids and not ids:
        ap.error("Missing clip IDs")

    if args.chapters:
        if args.cmd in {"build", "pron", "cover", "reuse"}:
            ap.error("This command always applies to the complete book")
        available = {ch["index"] for ch in book.chapters()}
        if not chapters or len(set(chapters)) != len(chapters) or set(chapters) - available:
            ap.error("Missing, duplicate or unknown chapter index")
    if args.takes is not None and args.takes < 1 or args.rounds < 1:
        ap.error("Take and round counts must be positive")
    if args.tol is not None and not 0 <= args.tol < 1:
        ap.error("Pitch tolerance must be between 0 and 1")
    if args.cmd == "build":
        from pipeline.build import build_book
        build_book(book, args.text_dir or None)
    elif args.cmd == "reuse":
        from pipeline.reuse import reuse
        try:
            result = reuse(book, args.from_run)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            ap.error(str(exc))
        print(f"reuse: {result['reused']}/{result['total']} from {args.from_run}")
    elif args.cmd == "status":
        print_status(book, chapters)
    elif args.cmd == "cover":
        from pipeline.cover import make_cover
        print(make_cover(book))
    elif args.cmd == "pron":
        from pipeline.pron_audit import audit_book
        audit_book(book)
    elif args.cmd == "tag":
        expected = chapters or [ch["index"] for ch in book.chapters()]
        if tag_chapters(book, chapters) != len(expected):
            raise SystemExit(2)
    elif args.cmd == "assemble":
        from pipeline.assemble_book import assemble_book
        result = assemble_book(book, chapters or book.chapter_order(), allow_partial=args.allow_partial)
        raise SystemExit(result["rc"])
    elif args.cmd == "all":
        raise SystemExit(run_all(book, chapters, rounds=args.rounds,
                                 do_qa=not args.no_qa,
                                 allow_partial=args.allow_partial))
    elif args.cmd == "f0fix":
        from pipeline.consistency import fix_book
        result = fix_book(book, chapters,
                          tol=args.tol if args.tol is not None else book.f0fix_tol,
                          takes=args.takes if args.takes is not None else book.f0fix_takes,
                          min_dur=book.f0fix_min_dur, dry_run=args.dry_run)
        raise SystemExit(2 if result.get("residual") else 0)
    else:
        order = chapters or book.chapter_order()
        from pipeline.qa import run_qa
        rc = 0
        batches = [order] if ids else chapter_batches(book, order)
        for batch in batches:
            if args.cmd == "synth":
                rc |= synth_chapter(book, batch, ids=ids, redo=args.redo)
            else:
                selection = batch if isinstance(batch, list) else [batch]
                rc |= run_qa(book, selection, ids=ids, redo=args.redo)
        raise SystemExit(rc)


if __name__ == "__main__":
    main()
