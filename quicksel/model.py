"""Session model for discovering images and managing category symlinks."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PIL import Image

Image.init()

_CANDIDATE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".jpe",
    ".jfif",
    ".png",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
    ".avif",
    ".heic",
    ".heif",
    ".ppm",
    ".pgm",
    ".pbm",
    ".pnm",
    ".qoi",
    ".tga",
}
_REGISTERED = {ext.lower() for ext in Image.registered_extensions()}
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(_CANDIDATE_EXTENSIONS & _REGISTERED)

VALID_CATEGORIES: frozenset[str] = frozenset("0123456789abcdefghijklmnopqrstuvwxyz")

_NATURAL_SPLIT_RE = re.compile(r"(\d+)")


def natural_sort_key(path: Path) -> tuple[tuple[tuple[int, int, str], ...], str]:
    """Return a natural sort key splitting digits and text case-insensitively."""
    name = path.name
    parts: list[tuple[int, int, str]] = []
    for token in _NATURAL_SPLIT_RE.split(name):
        if not token:
            continue
        if token.isdigit():
            parts.append((0, int(token), ""))
        else:
            parts.append((1, 0, token.casefold()))
    return (tuple(parts), name)


def is_supported_image(path: Path) -> bool:
    """Return True if *path* is a non-hidden existing supported image file."""
    if path.name.startswith("."):
        return False
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return False
    return path.is_file()


@dataclass
class CategoryState:
    """State for one single-character category directory."""

    key: str
    directory: Path
    count: int
    photo_names: set[str] = field(default_factory=set)
    representative: Path | None = None
    recent_order: list[Path] = field(default_factory=list)
    preexisting_empty: bool = False


@dataclass(frozen=True)
class UndoRecord:
    """Undo entry for a category symlink toggle."""

    action: Literal["add", "remove"]
    category: str
    photo: Path
    photo_index: int
    created_dir: bool
    removed_dir: bool
    prev_representative: Path | None


@dataclass(frozen=True)
class ToggleResult:
    """Outcome of toggling or undoing a photo category assignment."""

    action: Literal["added", "removed", "blocked"]
    category: str
    photo: Path
    new_index: int
    message: str


class SessionModel:
    """Manages images, category symlink directories, navigation, and undo history."""

    def __init__(self, root_dir: Path | str = ".") -> None:
        raw_path = Path(root_dir)
        if not raw_path.exists():
            raise FileNotFoundError(f"Directory does not exist: {raw_path}")
        if not raw_path.is_dir():
            raise NotADirectoryError(f"Path is not a directory: {raw_path}")

        self.root_dir: Path = raw_path.resolve()
        self.images: list[Path] = self._discover_images()
        self._image_by_name: dict[str, Path] = {p.name: p for p in self.images}
        self._image_resolved: dict[str, Path] = {p.name: p.resolve() for p in self.images}
        self.current_index: int = 0
        self.categories: dict[str, CategoryState] = {}
        self.undo_stack: list[UndoRecord] = []

        self._scan_existing_categories()

    def _discover_images(self) -> list[Path]:
        """Discover and naturally sort direct supported images in root_dir."""
        found = [p for p in self.root_dir.iterdir() if is_supported_image(p)]
        found.sort(key=natural_sort_key)
        return found

    def _matches_root_image(self, entry: Path) -> bool:
        """Return True if *entry* corresponds to one of the root images."""
        root_photo = self._image_by_name.get(entry.name)
        if root_photo is None:
            return False
        if entry.is_symlink():
            try:
                return entry.resolve() == self._image_resolved[entry.name]
            except OSError:
                return False
        return True

    def _scan_category_entries(self, cat_dir: Path) -> tuple[list[tuple[int, str, Path]], bool]:
        """Return entries sorted ascending by (lstat mtime_ns, name) and dir emptiness."""
        entries: list[tuple[int, str, Path]] = []
        any_entries = False
        for item in cat_dir.iterdir():
            any_entries = True
            if not is_supported_image(item):
                continue
            try:
                st = os.lstat(item)
            except OSError:
                continue
            entries.append((st.st_mtime_ns, item.name, item))
        entries.sort(key=lambda t: (t[0], t[1]))
        return entries, not any_entries

    def _scan_existing_categories(self) -> None:
        """Load pre-existing single-character category subdirectories."""
        self.categories.clear()
        for entry in self.root_dir.iterdir():
            if len(entry.name) != 1 or entry.name not in VALID_CATEGORIES:
                continue
            if not entry.is_dir():
                continue

            sorted_entries, is_empty = self._scan_category_entries(entry)
            recent_order: list[Path] = []
            photo_names: set[str] = set()
            for _, _, item in sorted_entries:
                try:
                    resolved = item.resolve()
                except OSError:
                    resolved = item
                recent_order.append(resolved)
                if self._matches_root_image(item):
                    photo_names.add(item.name)

            representative = recent_order[-1] if recent_order else None
            count = len(sorted_entries)
            self.categories[entry.name] = CategoryState(
                key=entry.name,
                directory=entry,
                count=count,
                photo_names=photo_names,
                representative=representative,
                recent_order=recent_order,
                preexisting_empty=(count == 0 and is_empty),
            )

    @property
    def image_count(self) -> int:
        """Total number of discovered images in the root directory."""
        return len(self.images)

    @property
    def current_image(self) -> Path | None:
        """Currently focused image path, or None if no images exist."""
        if not self.images:
            return None
        return self.images[self.current_index]

    def go_next(self) -> bool:
        """Advance to the next image; return True if index changed."""
        if self.current_index + 1 >= len(self.images):
            return False
        self.current_index += 1
        return True

    def go_prev(self) -> bool:
        """Move to the previous image; return True if index changed."""
        if self.current_index <= 0:
            return False
        self.current_index -= 1
        return True

    def go_first(self) -> bool:
        """Jump to the first image; return True if index changed."""
        if not self.images or self.current_index == 0:
            return False
        self.current_index = 0
        return True

    def go_last(self) -> bool:
        """Jump to the last image; return True if index changed."""
        if not self.images:
            return False
        last = len(self.images) - 1
        if self.current_index == last:
            return False
        self.current_index = last
        return True

    def sorted_categories(self) -> list[CategoryState]:
        """Return categories ordered by key ('0'-'9', then 'a'-'z')."""
        return [self.categories[k] for k in sorted(self.categories)]

    def categories_for_image(self, photo: Path) -> list[str]:
        """Return sorted category keys currently containing *photo*."""
        name = photo.name
        return [k for k in sorted(self.categories) if name in self.categories[k].photo_names]

    def _refresh_category_after_change(
        self,
        key: str,
        preferred_rep: Path | None = None,
    ) -> CategoryState | None:
        """Reconcile CategoryState with disk contents after a symlink mutation."""
        cat = self.categories.get(key)
        cat_dir = cat.directory if cat is not None else (self.root_dir / key)
        if not cat_dir.is_dir():
            self.categories.pop(key, None)
            return None

        sorted_entries, is_empty = self._scan_category_entries(cat_dir)
        disk_resolved: list[Path] = []
        disk_resolved_set: set[Path] = set()
        photo_names: set[str] = set()
        for _, _, item in sorted_entries:
            try:
                res = item.resolve()
            except OSError:
                res = item
            disk_resolved.append(res)
            disk_resolved_set.add(res)
            if self._matches_root_image(item):
                photo_names.add(item.name)

        prev_recent = cat.recent_order if cat is not None else []
        recent_order = [p for p in prev_recent if p in disk_resolved_set]
        seen = set(recent_order)
        for p in disk_resolved:
            if p not in seen:
                recent_order.append(p)
                seen.add(p)

        representative: Path | None = None
        if preferred_rep is not None and preferred_rep in disk_resolved_set:
            representative = preferred_rep
        elif recent_order:
            representative = recent_order[-1]
        elif disk_resolved:
            representative = disk_resolved[-1]

        preexisting_empty = cat.preexisting_empty if cat is not None else False
        count = len(sorted_entries)

        if count == 0 and is_empty and not preexisting_empty:
            try:
                cat_dir.rmdir()
                self.categories.pop(key, None)
                return None
            except OSError:
                pass

        state = CategoryState(
            key=key,
            directory=cat_dir,
            count=count,
            photo_names=photo_names,
            representative=representative,
            recent_order=recent_order,
            preexisting_empty=preexisting_empty,
        )
        self.categories[key] = state
        return state

    def toggle_category(self, key: str) -> ToggleResult | None:
        """Toggle membership of the current image in category *key*."""
        if key not in VALID_CATEGORIES:
            return None
        photo = self.current_image
        if photo is None:
            return None

        idx = self.current_index
        cat_dir = self.root_dir / key
        link_path = cat_dir / photo.name
        existing_cat = self.categories.get(key)
        prev_rep = existing_cat.representative if existing_cat is not None else None

        # Safety guard: never delete or overwrite a non-symlink file/dir.
        if os.path.lexists(link_path) and not link_path.is_symlink():
            return ToggleResult(
                action="blocked",
                category=key,
                photo=photo,
                new_index=self.current_index,
                message=f"Blocked: '{key}/{photo.name}' exists and is not a symlink",
            )

        # Toggle off if valid symlink already exists.
        if link_path.is_symlink() and link_path.exists():
            link_path.unlink()
            if existing_cat is not None:
                resolved_photo = photo.resolve()
                existing_cat.recent_order = [
                    p for p in existing_cat.recent_order if p != resolved_photo
                ]
                existing_cat.photo_names.discard(photo.name)
            refreshed = self._refresh_category_after_change(key)
            removed_dir = refreshed is None and not cat_dir.exists()
            self.undo_stack.append(
                UndoRecord(
                    action="remove",
                    category=key,
                    photo=photo,
                    photo_index=idx,
                    created_dir=False,
                    removed_dir=removed_dir,
                    prev_representative=prev_rep,
                )
            )
            return ToggleResult(
                action="removed",
                category=key,
                photo=photo,
                new_index=self.current_index,
                message=f"Removed {photo.name} from '{key}'",
            )

        # Clean up a broken symlink before recreating.
        if os.path.lexists(link_path) and link_path.is_symlink():
            link_path.unlink()

        created_dir = not cat_dir.exists()
        cat_dir.mkdir(exist_ok=True)
        os.symlink(os.path.join("..", photo.name), link_path)

        resolved_photo = photo.resolve()
        if existing_cat is None:
            self.categories[key] = CategoryState(
                key=key,
                directory=cat_dir,
                count=0,
                photo_names=set(),
                representative=resolved_photo,
                recent_order=[resolved_photo],
                preexisting_empty=False,
            )
        else:
            existing_cat.recent_order = [
                p for p in existing_cat.recent_order if p != resolved_photo
            ]
            existing_cat.recent_order.append(resolved_photo)

        self._refresh_category_after_change(key, preferred_rep=resolved_photo)
        self.undo_stack.append(
            UndoRecord(
                action="add",
                category=key,
                photo=photo,
                photo_index=idx,
                created_dir=created_dir,
                removed_dir=False,
                prev_representative=prev_rep,
            )
        )
        if self.current_index + 1 < len(self.images):
            self.current_index += 1

        return ToggleResult(
            action="added",
            category=key,
            photo=photo,
            new_index=self.current_index,
            message=f"Added {photo.name} to '{key}'",
        )

    def undo(self) -> ToggleResult | None:
        """Undo the most recent category toggle and return to that image."""
        if not self.undo_stack:
            return None

        rec = self.undo_stack.pop()
        cat_dir = self.root_dir / rec.category
        link_path = cat_dir / rec.photo.name
        if self.images:
            self.current_index = max(0, min(rec.photo_index, len(self.images) - 1))

        if rec.action == "add":
            if os.path.lexists(link_path) and link_path.is_symlink():
                link_path.unlink()
            existing_cat = self.categories.get(rec.category)
            if existing_cat is not None:
                resolved_photo = rec.photo.resolve()
                existing_cat.recent_order = [
                    p for p in existing_cat.recent_order if p != resolved_photo
                ]
                existing_cat.photo_names.discard(rec.photo.name)
            self._refresh_category_after_change(
                rec.category, preferred_rep=rec.prev_representative
            )
            if rec.created_dir and cat_dir.is_dir():
                try:
                    if not any(cat_dir.iterdir()):
                        cat_dir.rmdir()
                        self.categories.pop(rec.category, None)
                except OSError:
                    pass
            return ToggleResult(
                action="removed",
                category=rec.category,
                photo=rec.photo,
                new_index=self.current_index,
                message=f"Undid add of {rec.photo.name} to '{rec.category}'",
            )

        # Undo remove: restore symlink and directory.
        if os.path.lexists(link_path) and not link_path.is_symlink():
            return ToggleResult(
                action="blocked",
                category=rec.category,
                photo=rec.photo,
                new_index=self.current_index,
                message=f"Blocked undo: '{rec.category}/{rec.photo.name}' is not a symlink",
            )
        if os.path.lexists(link_path) and link_path.is_symlink():
            link_path.unlink()

        cat_dir.mkdir(exist_ok=True)
        os.symlink(os.path.join("..", rec.photo.name), link_path)

        resolved_photo = rec.photo.resolve()
        existing_cat = self.categories.get(rec.category)
        if existing_cat is None:
            self.categories[rec.category] = CategoryState(
                key=rec.category,
                directory=cat_dir,
                count=0,
                photo_names=set(),
                representative=rec.prev_representative or resolved_photo,
                recent_order=[resolved_photo],
                preexisting_empty=False,
            )
        else:
            existing_cat.recent_order = [
                p for p in existing_cat.recent_order if p != resolved_photo
            ]
            existing_cat.recent_order.append(resolved_photo)

        self._refresh_category_after_change(
            rec.category, preferred_rep=rec.prev_representative or resolved_photo
        )
        return ToggleResult(
            action="added",
            category=rec.category,
            photo=rec.photo,
            new_index=self.current_index,
            message=f"Undid removal of {rec.photo.name} from '{rec.category}'",
        )
