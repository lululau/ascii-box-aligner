"""Command line entry point for ``ascii-box-aligner``.

By default the aligned output is written to stdout. Pass ``-w``/``--write``
to rewrite the input file(s) in place.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ascii_box_aligner.aligner import align_text


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ascii-box-aligner",
        description=(
            "Align ASCII box-drawing diagrams inside fenced code blocks of "
            "Markdown files. CJK characters are accounted for, and nested "
            "boxes are supported."
        ),
    )
    p.add_argument(
        "files",
        nargs="*",
        help=(
            "Markdown file(s) to align. Use '-' or omit to read from stdin. "
            "With -w, each file is rewritten in place."
        ),
    )
    p.add_argument(
        "-w",
        "--write",
        action="store_true",
        help="Write changes back to each input file instead of stdout.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    files = args.files or ["-"]

    if args.write and "-" in files:
        print(
            "ascii-box-aligner: -w/--write requires a file path (stdin is not "
            "writable).",
            file=sys.stderr,
        )
        return 2

    exit_code = 0
    for spec in files:
        try:
            _process_one(spec, write=args.write)
        except FileNotFoundError as exc:
            print(f"ascii-box-aligner: {exc}", file=sys.stderr)
            exit_code = 1
        except OSError as exc:
            print(f"ascii-box-aligner: {exc}", file=sys.stderr)
            exit_code = 1
    return exit_code


def _process_one(spec: str, *, write: bool) -> None:
    if spec == "-":
        text = sys.stdin.read()
        out = align_text(text)
        sys.stdout.write(out)
        return

    path = Path(spec)
    text = path.read_text(encoding="utf-8")
    out = align_text(text)
    if write:
        if out != text:
            path.write_text(out, encoding="utf-8")
    else:
        sys.stdout.write(out)


if __name__ == "__main__":
    raise SystemExit(main())
