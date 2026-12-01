"""Tests for quicksel.model."""

from __future__ import annotations

import os
from pathlib import Path
from PIL import Image
import pytest

from quicksel.model import SessionModel


def _make_image(path: Path, size: tuple[int, int] = (32, 24), color: tuple[int, int, int] = (20, 80, 160)) -> Path:
    img = Image.new("RGB", size, color)
    img.save(path)
    return path


def test_discovery_filtering_and_natural_sort(tmp_path: Path) -> None:
    _make_image(tmp_path / "img10.jpg")
    _make_image(tmp_path / "img2.jpg")
    _make_image(tmp_path / "img1.png")
    _make_image(tmp_path / ".hidden.jpg")
    (tmp_path / "notes.txt").write_text("not an image")
    (tmp_path / "subdir").mkdir()
    (tmp_path / "subdir.jpg").mkdir()
    os.symlink(tmp_path / "does_not_exist.jpg", tmp_path / "broken.jpg")

    model = SessionModel(tmp_path)
    names = [p.name for p in model.images]
    assert names == ["img1.png", "img2.jpg", "img10.jpg"]
    assert model.image_count == 3
    assert model.current_image == (tmp_path / "img1.png").resolve()


def test_preexisting_categories_loading(tmp_path: Path) -> None:
    p1 = _make_image(tmp_path / "a.jpg")
    p2 = _make_image(tmp_path / "b.jpg")
    _make_image(tmp_path / "c.jpg")

    # Pre-existing '1' with two symlinks, where 'a.jpg' is older and 'b.jpg' is newer.
    cat1 = tmp_path / "1"
    cat1.mkdir()
    link_a = cat1 / "a.jpg"
    link_b = cat1 / "b.jpg"
    os.symlink("../a.jpg", link_a)
    os.symlink("../b.jpg", link_b)
    os.symlink("../missing.jpg", cat1 / "missing.jpg")
    os.utime(link_a, ns=(1_000_000_000, 1_000_000_000), follow_symlinks=False)
    os.utime(link_b, ns=(2_000_000_000, 2_000_000_000), follow_symlinks=False)

    # Pre-existing empty single-char directory 'z' should still appear with count 0.
    (tmp_path / "z").mkdir()
    # Multi-character directory should be ignored.
    (tmp_path / "favorites").mkdir()

    model = SessionModel(tmp_path)
    cats = {c.key: c for c in model.sorted_categories()}
    assert list(cats.keys()) == ["1", "z"]
    assert cats["1"].count == 2
    assert cats["1"].representative == p2.resolve()
    assert cats["1"].photo_names == {"a.jpg", "b.jpg"}
    assert model.categories_for_image(p1) == ["1"]
    assert model.categories_for_image(p2) == ["1"]

    assert cats["z"].count == 0
    assert cats["z"].representative is None
    assert cats["z"].preexisting_empty is True


def test_add_toggle_multiple_categories_and_clamp(tmp_path: Path) -> None:
    p1 = _make_image(tmp_path / "01.jpg")
    p2 = _make_image(tmp_path / "02.jpg")
    model = SessionModel(tmp_path)

    # Add first image to category 'a' -> auto-advances to index 1.
    res1 = model.toggle_category("a")
    assert res1 is not None and res1.action == "added"
    assert model.current_index == 1
    assert model.current_image == p2.resolve()

    link1 = tmp_path / "a" / "01.jpg"
    assert link1.is_symlink()
    assert os.readlink(link1) == os.path.join("..", "01.jpg")
    assert link1.resolve() == p1.resolve()
    assert model.categories["a"].count == 1
    assert model.categories["a"].representative == p1.resolve()

    # Add second image (last) to 'a' and also to '5' -> index stays clamped at 1.
    res2 = model.toggle_category("a")
    assert res2 is not None and res2.action == "added"
    assert model.current_index == 1
    assert model.categories["a"].count == 2
    assert model.categories["a"].representative == p2.resolve()

    res3 = model.toggle_category("5")
    assert res3 is not None and res3.action == "added"
    assert model.current_index == 1
    assert model.categories_for_image(p2) == ["5", "a"]
    assert [c.key for c in model.sorted_categories()] == ["5", "a"]


def test_toggle_off_fallback_representative_and_empty_dir_cleanup(tmp_path: Path) -> None:
    p1 = _make_image(tmp_path / "01.jpg")
    p2 = _make_image(tmp_path / "02.jpg")
    model = SessionModel(tmp_path)

    model.toggle_category("k")  # adds 01.jpg, advances to 02.jpg
    model.toggle_category("k")  # adds 02.jpg, stays on 02.jpg
    assert model.categories["k"].representative == p2.resolve()

    # Toggle off 02.jpg -> stays on index 1 (no auto-advance on removal), rep falls back to 01.jpg.
    rem1 = model.toggle_category("k")
    assert rem1 is not None and rem1.action == "removed"
    assert model.current_index == 1
    assert not (tmp_path / "k" / "02.jpg").exists()
    assert model.categories["k"].count == 1
    assert model.categories["k"].representative == p1.resolve()

    # Navigate back to 01.jpg and toggle off -> empty dir 'k' removed.
    assert model.go_prev() is True
    rem2 = model.toggle_category("k")
    assert rem2 is not None and rem2.action == "removed"
    assert "k" not in model.categories
    assert not (tmp_path / "k").exists()


def test_regular_file_safety_guard(tmp_path: Path) -> None:
    _make_image(tmp_path / "01.jpg")
    cat_dir = tmp_path / "1"
    cat_dir.mkdir()
    regular = cat_dir / "01.jpg"
    regular.write_bytes(b"real user file")

    model = SessionModel(tmp_path)
    res = model.toggle_category("1")
    assert res is not None and res.action == "blocked"
    assert regular.exists() and not regular.is_symlink()
    assert regular.read_bytes() == b"real user file"
    assert model.current_index == 0


def test_undo_add_and_remove_multistep(tmp_path: Path) -> None:
    p1 = _make_image(tmp_path / "01.jpg")
    p2 = _make_image(tmp_path / "02.jpg")
    _make_image(tmp_path / "03.jpg")
    model = SessionModel(tmp_path)

    # Step 1: add p1 to 'x' (index 0 -> 1)
    model.toggle_category("x")
    # Step 2: add p2 to 'x' (index 1 -> 2)
    model.toggle_category("x")
    # Step 3: go back to p1 and remove from 'x'
    model.go_first()
    model.toggle_category("x")
    assert model.categories["x"].count == 1
    assert model.categories["x"].representative == p2.resolve()

    # Undo step 3 (remove p1) -> restores p1 symlink and stays/returns to index 0
    u1 = model.undo()
    assert u1 is not None and u1.action == "added"
    assert model.current_index == 0
    assert (tmp_path / "x" / "01.jpg").is_symlink()
    assert model.categories["x"].count == 2

    # Undo step 2 (add p2) -> removes p2 symlink, restores rep to p1, jumps to index 1
    u2 = model.undo()
    assert u2 is not None and u2.action == "removed"
    assert model.current_index == 1
    assert not (tmp_path / "x" / "02.jpg").exists()
    assert model.categories["x"].count == 1
    assert model.categories["x"].representative == p1.resolve()

    # Undo step 1 (add p1) -> removes p1 symlink and newly created 'x' dir, jumps to index 0
    u3 = model.undo()
    assert u3 is not None and u3.action == "removed"
    assert model.current_index == 0
    assert not (tmp_path / "x").exists()
    assert "x" not in model.categories

    # Undo when empty returns None
    assert model.undo() is None


def test_navigation_bounds(tmp_path: Path) -> None:
    _make_image(tmp_path / "a.jpg")
    _make_image(tmp_path / "b.jpg")
    _make_image(tmp_path / "c.jpg")
    model = SessionModel(tmp_path)

    assert model.go_prev() is False
    assert model.go_first() is False
    assert model.go_next() is True
    assert model.current_index == 1
    assert model.go_last() is True
    assert model.current_index == 2
    assert model.go_last() is False
    assert model.go_next() is False
    assert model.go_first() is True
    assert model.current_index == 0


def test_invalid_root_errors(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        SessionModel(tmp_path / "missing")
    file_path = tmp_path / "file.txt"
    file_path.write_text("hi")
    with pytest.raises(NotADirectoryError):
        SessionModel(file_path)
