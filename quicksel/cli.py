"""Command-line interface for quicksel."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Sequence

from quicksel import __version__
from quicksel.model import SessionModel


def build_parser() -> argparse.ArgumentParser:
    """Build and return the argument parser for quicksel."""
    parser = argparse.ArgumentParser(
        prog="quicksel",
        description="Quickly select and categorize pictures into single-key symlink directories.",
    )
    parser.add_argument(
        "directory",
        nargs="?",
        default=".",
        help="Directory containing pictures (defaults to current working directory).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning a process exit status."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    target = Path(args.directory)
    try:
        model = SessionModel(target)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"quicksel: {exc}", file=sys.stderr)
        return 1

    if model.image_count == 0:
        print(f"quicksel: no supported images found in {model.root_dir}", file=sys.stderr)
        return 1

    from quicksel.ui import run_gui

    return run_gui(model)
