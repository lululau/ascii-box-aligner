"""Thin shim that delegates to the package CLI."""

from ascii_box_aligner.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
