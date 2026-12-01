"""Tests for quicksel.imaging."""

from __future__ import annotations

from pathlib import Path
import threading
import time

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk
from PIL import Image
import pytest

from quicksel.imaging import ImageCache, decode_image_rgba, decoded_to_texture


def test_exif_transpose_and_orig_dimensions(tmp_path: Path) -> None:
    path = tmp_path / "rotated.jpg"
    img = Image.new("RGB", (200, 100), (255, 10, 20))
    exif = img.getexif()
    exif[274] = 6  # Rotate 90 CW -> 100x200
    img.save(path, format="JPEG", exif=exif)

    decoded = decode_image_rgba(path, max_dim=1024)
    assert decoded.width == 100
    assert decoded.height == 200
    assert decoded.orig_width == 100
    assert decoded.orig_height == 200
    assert decoded.stride == 400
    assert len(decoded.rgba_bytes) == 100 * 200 * 4


def test_large_jpeg_draft_downscaling(tmp_path: Path) -> None:
    path = tmp_path / "large.jpg"
    img = Image.new("RGB", (1600, 800), (0, 180, 90))
    exif = img.getexif()
    exif[274] = 6  # Oriented 800x1600
    img.save(path, format="JPEG", exif=exif)

    decoded = decode_image_rgba(path, max_dim=400)
    assert decoded.orig_width == 800
    assert decoded.orig_height == 1600
    assert max(decoded.width, decoded.height) <= 400
    assert decoded.width < decoded.height


def test_decoded_to_texture(tmp_path: Path) -> None:
    path = tmp_path / "sample.png"
    Image.new("RGBA", (64, 48), (12, 34, 56, 255)).save(path)

    decoded = decode_image_rgba(path, max_dim=512)
    tex = decoded_to_texture(decoded)
    assert isinstance(tex, Gdk.MemoryTexture)
    assert tex.get_width() == 64
    assert tex.get_height() == 48


def test_corrupt_image_raises(tmp_path: Path) -> None:
    bad = tmp_path / "corrupt.jpg"
    bad.write_bytes(b"not valid image bytes")
    with pytest.raises(Exception):
        decode_image_rgba(bad, max_dim=512)


def test_image_cache_lru_mtime_prefetch_and_async(tmp_path: Path) -> None:
    p1 = tmp_path / "1.png"
    p2 = tmp_path / "2.png"
    p3 = tmp_path / "3.png"
    Image.new("RGB", (40, 30), (255, 0, 0)).save(p1)
    Image.new("RGB", (50, 30), (0, 255, 0)).save(p2)
    Image.new("RGB", (60, 30), (0, 0, 255)).save(p3)

    cache = ImageCache(max_entries=2, max_workers=2)
    try:
        d1 = cache.get_sync(p1, 256)
        assert d1.width == 40
        assert cache.get_cached(p1, 256) is d1

        # Fill capacity 2 and evict LRU (p1).
        cache.get_sync(p2, 256)
        cache.get_sync(p3, 256)
        assert cache.get_cached(p1, 256) is None
        assert cache.get_cached(p2, 256) is not None
        assert cache.get_cached(p3, 256) is not None

        # Modify p2 -> mtime/size key changes so old cache entry misses.
        time.sleep(0.01)
        Image.new("RGB", (77, 33), (10, 20, 30)).save(p2)
        assert cache.get_cached(p2, 256) is None

        # Async load miss -> decodes on worker thread.
        ev = threading.Event()
        box: list[tuple[object, object]] = []
        cache.load_async(p2, 256, lambda dec, err: (box.append((dec, err)), ev.set()))
        assert ev.wait(timeout=5.0)
        dec2, err2 = box[0]
        assert err2 is None
        assert dec2 is not None and dec2.width == 77

        # Async load hit -> synchronous callback.
        hit_box: list[tuple[object, object]] = []
        cache.load_async(p2, 256, lambda dec, err: hit_box.append((dec, err)))
        assert len(hit_box) == 1
        assert hit_box[0][0] is dec2

        # Prefetch p1 into cache.
        cache.prefetch([p1], 256)
        deadline = time.monotonic() + 5.0
        while cache.get_cached(p1, 256) is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert cache.get_cached(p1, 256) is not None
    finally:
        cache.shutdown()
