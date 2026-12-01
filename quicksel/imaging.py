"""Pillow + NumPy image decoding, Gdk.MemoryTexture conversion, and LRU cache."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Callable, Sequence

import numpy as np
from PIL import Image, ImageOps

MAIN_MAX_DIM = 2560
THUMB_MAX_DIM = 512


@dataclass(frozen=True)
class DecodedImage:
    """RGBA pixel buffer ready for Gdk.MemoryTexture creation on the main thread."""

    width: int
    height: int
    stride: int
    rgba_bytes: bytes
    orig_width: int
    orig_height: int


def decode_image_rgba(path: Path, max_dim: int) -> DecodedImage:
    """Decode *path* into an EXIF-oriented, scaled RGBA buffer."""
    if max_dim < 1:
        raise ValueError(f"max_dim must be >= 1, got {max_dim}")

    with Image.open(path) as img:
        raw_w, raw_h = img.size
        try:
            orientation = img.getexif().get(274, 1)
        except Exception:
            orientation = 1

        if orientation in (5, 6, 7, 8):
            orig_w, orig_h = raw_h, raw_w
        else:
            orig_w, orig_h = raw_w, raw_h

        if img.format == "JPEG" and img.mode in ("RGB", "L") and max(raw_w, raw_h) > max_dim * 2:
            try:
                img.draft("RGB", (max_dim, max_dim))
            except Exception:
                pass

        try:
            oriented = ImageOps.exif_transpose(img)
        except Exception:
            oriented = img

        if oriented.width > max_dim or oriented.height > max_dim:
            oriented.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

        if oriented.mode != "RGBA":
            oriented = oriented.convert("RGBA")

        arr = np.ascontiguousarray(oriented, dtype=np.uint8)
        height, width, _ = arr.shape
        rgba_bytes = arr.tobytes()

    return DecodedImage(
        width=width,
        height=height,
        stride=width * 4,
        rgba_bytes=rgba_bytes,
        orig_width=orig_w,
        orig_height=orig_h,
    )


def decoded_to_texture(decoded: DecodedImage):
    """Convert *decoded* into a Gdk.MemoryTexture (call on GTK main thread)."""
    import gi

    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib

    gbytes = GLib.Bytes.new(decoded.rgba_bytes)
    return Gdk.MemoryTexture.new(
        decoded.width,
        decoded.height,
        Gdk.MemoryFormat.R8G8B8A8,
        gbytes,
        decoded.stride,
    )


CacheKey = tuple[Path, int, int, int]


class ImageCache:
    """Thread-safe LRU decoded image cache with background prefetching."""

    def __init__(self, max_entries: int = 16, max_workers: int = 2) -> None:
        if max_entries < 1:
            raise ValueError(f"max_entries must be >= 1, got {max_entries}")
        if max_workers < 1:
            raise ValueError(f"max_workers must be >= 1, got {max_workers}")

        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._cache: OrderedDict[CacheKey, DecodedImage] = OrderedDict()
        self._in_flight: set[CacheKey] = set()
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="quicksel-img"
        )
        self._closed = False

    def _make_key(self, path: Path, max_dim: int) -> CacheKey:
        resolved = path.resolve()
        st = resolved.stat()
        return (resolved, st.st_mtime_ns, st.st_size, max_dim)

    def _store(self, key: CacheKey, decoded: DecodedImage) -> None:
        with self._lock:
            self._cache[key] = decoded
            self._cache.move_to_end(key)
            while len(self._cache) > self._max_entries:
                self._cache.popitem(last=False)

    def get_cached(self, path: Path, max_dim: int) -> DecodedImage | None:
        """Return cached DecodedImage if present and fresh, else None."""
        try:
            key = self._make_key(path, max_dim)
        except OSError:
            return None

        with self._lock:
            item = self._cache.get(key)
            if item is not None:
                self._cache.move_to_end(key)
            return item

    def get_sync(self, path: Path, max_dim: int) -> DecodedImage:
        """Return DecodedImage from cache or decode synchronously."""
        key = self._make_key(path, max_dim)
        with self._lock:
            item = self._cache.get(key)
            if item is not None:
                self._cache.move_to_end(key)
                return item

        decoded = decode_image_rgba(path, max_dim)
        self._store(key, decoded)
        return decoded

    def _decode_and_store(self, path: Path, key: CacheKey, max_dim: int) -> DecodedImage:
        try:
            decoded = decode_image_rgba(path, max_dim)
            self._store(key, decoded)
            return decoded
        finally:
            with self._lock:
                self._in_flight.discard(key)

    def prefetch(self, paths: Sequence[Path], max_dim: int) -> None:
        """Submit uncached paths for background decoding."""
        if self._closed:
            return
        for path in paths:
            try:
                key = self._make_key(path, max_dim)
            except OSError:
                continue

            with self._lock:
                if self._closed:
                    return
                if key in self._cache or key in self._in_flight:
                    continue
                self._in_flight.add(key)

            try:
                self._executor.submit(self._decode_quietly, path, key, max_dim)
            except RuntimeError:
                with self._lock:
                    self._in_flight.discard(key)

    def _decode_quietly(self, path: Path, key: CacheKey, max_dim: int) -> None:
        try:
            self._decode_and_store(path, key, max_dim)
        except Exception:
            pass

    def load_async(
        self,
        path: Path,
        max_dim: int,
        on_done: Callable[[DecodedImage | None, Exception | None], None],
    ) -> None:
        """Invoke *on_done* immediately on cache hit or after background decode."""
        try:
            key = self._make_key(path, max_dim)
        except Exception as exc:
            on_done(None, exc)
            return

        with self._lock:
            item = self._cache.get(key)
            if item is not None:
                self._cache.move_to_end(key)
                cached = item
            else:
                cached = None

        if cached is not None:
            on_done(cached, None)
            return

        if self._closed:
            on_done(None, RuntimeError("ImageCache is closed"))
            return

        def _worker() -> None:
            try:
                decoded = decode_image_rgba(path, max_dim)
                self._store(key, decoded)
            except Exception as exc:
                on_done(None, exc)
                return
            on_done(decoded, None)

        try:
            self._executor.submit(_worker)
        except RuntimeError as exc:
            on_done(None, exc)

    def shutdown(self) -> None:
        """Stop background worker threads without waiting for pending futures."""
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)
