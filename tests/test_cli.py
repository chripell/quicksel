"""Tests for quicksel.cli and key mapping helpers."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk

from quicksel.cli import build_parser, main
from quicksel.ui import keyval_to_category


def test_cli_parser_defaults_and_directory() -> None:
    parser = build_parser()
    assert parser.parse_args([]).directory == "."
    assert parser.parse_args(["/tmp/pics"]).directory == "/tmp/pics"


def test_cli_error_exit_codes(tmp_path: Path, capsys) -> None:
    # Missing directory -> 1
    rc_missing = main([str(tmp_path / "missing")])
    assert rc_missing == 1
    assert "quicksel:" in capsys.readouterr().err

    # Regular file instead of directory -> 1
    f = tmp_path / "file.txt"
    f.write_text("hi")
    rc_file = main([str(f)])
    assert rc_file == 1
    assert "quicksel:" in capsys.readouterr().err

    # Empty directory -> 1
    empty = tmp_path / "empty"
    empty.mkdir()
    rc_empty = main([str(empty)])
    assert rc_empty == 1
    assert "no supported images found" in capsys.readouterr().err


def test_keyval_to_category_mapping() -> None:
    for d in "0123456789":
        assert keyval_to_category(getattr(Gdk, f"KEY_{d}"), 0) == d
        assert keyval_to_category(getattr(Gdk, f"KEY_KP_{d}"), 0) == d

    for ch in "abcdefghijklmnopqrstuvwxyz":
        assert keyval_to_category(getattr(Gdk, f"KEY_{ch}"), 0) == ch
        assert keyval_to_category(getattr(Gdk, f"KEY_{ch.upper()}"), 0) == ch
        assert keyval_to_category(
            getattr(Gdk, f"KEY_{ch.upper()}"), int(Gdk.ModifierType.SHIFT_MASK)
        ) == ch

    # Disallow Ctrl / Alt / Super / Meta combinations
    assert keyval_to_category(Gdk.KEY_q, int(Gdk.ModifierType.CONTROL_MASK)) is None
    assert keyval_to_category(Gdk.KEY_z, int(Gdk.ModifierType.CONTROL_MASK)) is None
    assert keyval_to_category(Gdk.KEY_a, int(Gdk.ModifierType.ALT_MASK)) is None
    assert keyval_to_category(Gdk.KEY_1, int(Gdk.ModifierType.SUPER_MASK)) is None
    assert keyval_to_category(Gdk.KEY_1, int(Gdk.ModifierType.META_MASK)) is None

    # Non-category keys return None
    assert keyval_to_category(Gdk.KEY_Escape, 0) is None
    assert keyval_to_category(Gdk.KEY_Left, 0) is None
    assert keyval_to_category(Gdk.KEY_Right, 0) is None
    assert keyval_to_category(Gdk.KEY_Up, 0) is None
    assert keyval_to_category(Gdk.KEY_Down, 0) is None
    assert keyval_to_category(Gdk.KEY_space, 0) is None
