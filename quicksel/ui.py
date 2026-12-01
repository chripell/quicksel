"""GTK 4 user interface for quicksel."""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from quicksel.imaging import (
    MAIN_MAX_DIM,
    THUMB_MAX_DIM,
    DecodedImage,
    ImageCache,
    decoded_to_texture,
)
from quicksel.layout import compute_category_grid
from quicksel.model import CategoryState, SessionModel

_DISALLOWED_MODIFIERS = (
    Gdk.ModifierType.CONTROL_MASK
    | Gdk.ModifierType.ALT_MASK
    | Gdk.ModifierType.SUPER_MASK
    | Gdk.ModifierType.META_MASK
)

_KEYVAL_TO_CAT: dict[int, str] = {}
for _d in "0123456789":
    _KEYVAL_TO_CAT[getattr(Gdk, f"KEY_{_d}")] = _d
    _KEYVAL_TO_CAT[getattr(Gdk, f"KEY_KP_{_d}")] = _d
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _KEYVAL_TO_CAT[getattr(Gdk, f"KEY_{_ch}")] = _ch
    _KEYVAL_TO_CAT[getattr(Gdk, f"KEY_{_ch.upper()}")] = _ch

_INITIAL_WIDTH = 1280
_INITIAL_HEIGHT = 800
_INITIAL_SPLIT_RATIO = 0.75

_CSS = """
window.quicksel-window {
    background-color: #18181b;
    color: #f4f4f5;
}

.viewer-pane {
    background-color: #121215;
}

.viewer-overlay-msg {
    background-color: rgba(24, 24, 27, 0.88);
    color: #fca5a5;
    border: 1px solid #7f1d1d;
    border-radius: 8px;
    padding: 12px 18px;
    font-size: 14px;
}

paned.quicksel-paned > separator {
    background-color: #3f3f46;
    min-width: 5px;
}

paned.quicksel-paned > separator:hover {
    background-color: #60a5fa;
}

.categories-pane {
    background-color: #1e1e24;
    padding: 8px;
}

.categories-empty-hint {
    color: #a1a1aa;
    font-size: 13px;
}

.category-tile {
    background-color: #27272f;
    border: 2px solid #3f3f46;
    border-radius: 6px;
    padding: 4px;
    min-width: 0;
    min-height: 0;
}

.category-tile:hover {
    border-color: #71717a;
    background-color: #2e2e38;
}

.category-tile.active {
    border-color: #4ea1ff;
    background-color: #1e324a;
}

.category-label {
    color: #e4e4e7;
    font-weight: 600;
    padding-top: 2px;
}

.category-tile.active .category-label {
    color: #93c5fd;
}

.grid-normal .category-label {
    font-size: 13px;
}

.grid-compact .category-tile {
    padding: 3px;
}

.grid-compact .category-label {
    font-size: 11px;
}

.grid-dense .category-tile {
    padding: 2px;
    border-width: 1px;
}

.grid-dense .category-label {
    font-size: 10px;
}

.status-bar {
    background-color: #222228;
    border-top: 1px solid #3f3f46;
    padding: 6px 12px;
    font-size: 12px;
    color: #d4d4d8;
}

.status-badges {
    color: #93c5fd;
    font-weight: 600;
}

.status-feedback {
    color: #a1a1aa;
}

.status-hints {
    color: #71717a;
}
"""

_css_installed = False


def _ensure_css(display: Gdk.Display | None) -> None:
    """Install application CSS on *display* once."""
    global _css_installed
    if _css_installed or display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_string(_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _css_installed = True


def keyval_to_category(keyval: int, state: int) -> str | None:
    """Map a GDK keyval and modifier mask to a category key ('0'-'9', 'a'-'z')."""
    if int(state) & int(_DISALLOWED_MODIFIERS):
        return None
    return _KEYVAL_TO_CAT.get(keyval)


def _dispatch_main(fn: Callable[[], None]) -> None:
    """Execute *fn* now if on main thread, otherwise schedule via GLib.idle_add."""
    if threading.current_thread() is threading.main_thread():
        fn()
        return

    def _wrapper() -> bool:
        fn()
        return False

    GLib.idle_add(_wrapper)


class CategoryTile(Gtk.Box):
    """Thumbnail card for one category in the right-hand grid."""

    def __init__(self, key: str, on_click: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.key = key
        self._on_click = on_click
        self._thumb_path: Path | None = None
        self._thumb_gen = 0

        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.add_css_class("category-tile")

        self.picture = Gtk.Picture.new()
        self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.picture.set_can_shrink(True)
        self.picture.set_hexpand(True)
        self.picture.set_vexpand(True)

        self.label = Gtk.Label()
        self.label.set_ellipsize(Pango.EllipsizeMode.END)
        self.label.set_width_chars(1)
        self.label.set_max_width_chars(10)
        self.label.set_xalign(0.5)
        self.label.add_css_class("category-label")

        self.append(self.picture)
        self.append(self.label)

        gesture = Gtk.GestureClick.new()
        gesture.set_button(1)
        gesture.connect("pressed", self._handle_pressed)
        self.add_controller(gesture)

    def _handle_pressed(self, _gesture: Gtk.GestureClick, _n_press: int, _x: float, _y: float) -> None:
        self._on_click(self.key)

    def update(self, state: CategoryState, is_active: bool, thumb_cache: ImageCache) -> None:
        """Update label, active styling, and thumbnail if representative changed."""
        self.label.set_text(f"{state.key} ({state.count})")
        self.set_tooltip_text(
            f"Category '{state.key}' ({state.count}) — press '{state.key}' or click to toggle"
        )
        if is_active:
            self.add_css_class("active")
        else:
            self.remove_css_class("active")

        rep = state.representative
        if rep == self._thumb_path:
            return

        self._thumb_path = rep
        self._thumb_gen += 1
        gen = self._thumb_gen

        if rep is None:
            self.picture.set_paintable(None)
            return

        def _on_done(decoded: DecodedImage | None, err: Exception | None) -> None:
            def _apply() -> None:
                if gen != self._thumb_gen:
                    return
                if err is not None or decoded is None:
                    self.picture.set_paintable(None)
                    return
                self.picture.set_paintable(decoded_to_texture(decoded))

            _dispatch_main(_apply)

        thumb_cache.load_async(rep, THUMB_MAX_DIM, _on_done)


class QuickSelWindow(Gtk.ApplicationWindow):
    """Main split-pane window for viewing and categorizing pictures."""

    def __init__(self, app: Gtk.Application, model: SessionModel) -> None:
        super().__init__(application=app)
        self.model = model
        self._main_cache = ImageCache(max_entries=16, max_workers=2)
        self._thumb_cache = ImageCache(max_entries=64, max_workers=2)
        self._load_generation = 0
        self._initial_split_applied = False
        self._tiles: dict[str, CategoryTile] = {}
        self._grid_keys: list[str] = []
        self._current_dims: tuple[int, int] | None = None

        self.set_title(f"quicksel — {self.model.root_dir}")
        self.set_default_size(_INITIAL_WIDTH, _INITIAL_HEIGHT)
        self.add_css_class("quicksel-window")
        _ensure_css(self.get_display())

        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_child(root_box)

        self._paned = Gtk.Paned.new(Gtk.Orientation.HORIZONTAL)
        self._paned.add_css_class("quicksel-paned")
        self._paned.set_hexpand(True)
        self._paned.set_vexpand(True)
        self._paned.set_resize_start_child(True)
        self._paned.set_resize_end_child(True)
        self._paned.set_shrink_start_child(True)
        self._paned.set_shrink_end_child(True)
        self._paned.set_wide_handle(True)
        self._paned.set_position(int(_INITIAL_WIDTH * _INITIAL_SPLIT_RATIO))
        root_box.append(self._paned)

        # Left pane: picture viewer + centered error overlay.
        left_overlay = Gtk.Overlay()
        left_overlay.add_css_class("viewer-pane")
        left_overlay.set_hexpand(True)
        left_overlay.set_vexpand(True)

        self._main_picture = Gtk.Picture.new()
        self._main_picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._main_picture.set_can_shrink(True)
        self._main_picture.set_hexpand(True)
        self._main_picture.set_vexpand(True)
        left_overlay.set_child(self._main_picture)

        self._overlay_label = Gtk.Label()
        self._overlay_label.add_css_class("viewer-overlay-msg")
        self._overlay_label.set_halign(Gtk.Align.CENTER)
        self._overlay_label.set_valign(Gtk.Align.CENTER)
        self._overlay_label.set_wrap(True)
        self._overlay_label.set_visible(False)
        left_overlay.add_overlay(self._overlay_label)
        self._paned.set_start_child(left_overlay)

        # Right pane: empty hint + dynamically shrinking non-scrolling grid.
        right_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        right_box.add_css_class("categories-pane")
        right_box.set_hexpand(True)
        right_box.set_vexpand(True)
        right_box.set_overflow(Gtk.Overflow.HIDDEN)

        self._empty_hint = Gtk.Label(
            label="Press 0-9 or a-z\nto assign a category"
        )
        self._empty_hint.add_css_class("categories-empty-hint")
        self._empty_hint.set_justify(Gtk.Justification.CENTER)
        self._empty_hint.set_halign(Gtk.Align.CENTER)
        self._empty_hint.set_valign(Gtk.Align.CENTER)
        self._empty_hint.set_hexpand(True)
        self._empty_hint.set_vexpand(True)
        right_box.append(self._empty_hint)

        self._grid = Gtk.Grid()
        self._grid.set_row_spacing(6)
        self._grid.set_column_spacing(6)
        self._grid.set_row_homogeneous(True)
        self._grid.set_column_homogeneous(True)
        self._grid.set_hexpand(True)
        self._grid.set_vexpand(True)
        self._grid.set_visible(False)
        right_box.append(self._grid)
        self._paned.set_end_child(right_box)

        # Bottom status bar.
        status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        status_bar.add_css_class("status-bar")

        self._status_info = Gtk.Label()
        self._status_info.set_xalign(0.0)
        self._status_info.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        status_bar.append(self._status_info)

        self._status_badges = Gtk.Label()
        self._status_badges.add_css_class("status-badges")
        self._status_badges.set_xalign(0.0)
        self._status_badges.set_hexpand(True)
        self._status_badges.set_ellipsize(Pango.EllipsizeMode.END)
        status_bar.append(self._status_badges)

        self._status_feedback = Gtk.Label()
        self._status_feedback.add_css_class("status-feedback")
        self._status_feedback.set_xalign(1.0)
        self._status_feedback.set_ellipsize(Pango.EllipsizeMode.END)
        status_bar.append(self._status_feedback)

        hints = Gtk.Label(
            label="←/→ prev/next  ↑/↓ first/last  0-9/a-z toggle  Ctrl+Z undo  Esc quit"
        )
        hints.add_css_class("status-hints")
        status_bar.append(hints)
        root_box.append(status_bar)

        # Capture-phase key controller so Gtk.Paned does not swallow arrows.
        key_ctrl = Gtk.EventControllerKey.new()
        key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        self.connect("map", self._on_mapped)
        self.connect("close-request", self._on_close_request)

        self._refresh_categories()
        self._load_current_image()

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        """Apply 75%/25% initial paned split once real width is allocated."""
        if self._initial_split_applied:
            return

        attempts = 0

        def _apply_split() -> bool:
            nonlocal attempts
            if self._initial_split_applied:
                return False
            width = self._paned.get_width()
            if width > 0:
                self._paned.set_position(int(width * _INITIAL_SPLIT_RATIO))
                self._initial_split_applied = True
                return False
            attempts += 1
            if attempts >= 25:
                self._initial_split_applied = True
                return False
            return True

        GLib.timeout_add(20, _apply_split)

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        self._main_cache.shutdown()
        self._thumb_cache.shutdown()
        return False

    def _on_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        mask = int(state)
        ctrl = bool(mask & int(Gdk.ModifierType.CONTROL_MASK))
        alt = bool(mask & int(Gdk.ModifierType.ALT_MASK))
        super_m = bool(mask & int(Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.META_MASK))

        if not ctrl and not alt and not super_m and keyval == Gdk.KEY_Escape:
            self.close()
            return True

        if ctrl and not alt and not super_m and keyval in (Gdk.KEY_q, Gdk.KEY_Q):
            self.close()
            return True

        if ctrl and not alt and not super_m and keyval in (Gdk.KEY_z, Gdk.KEY_Z):
            self._handle_undo()
            return True

        if not ctrl and not alt and not super_m:
            if keyval in (Gdk.KEY_Left, Gdk.KEY_KP_Left):
                if self.model.go_prev():
                    self._on_photo_changed("")
                else:
                    self._set_feedback("First picture")
                return True
            if keyval in (Gdk.KEY_Right, Gdk.KEY_KP_Right):
                if self.model.go_next():
                    self._on_photo_changed("")
                else:
                    self._set_feedback("Last picture")
                return True
            if keyval in (Gdk.KEY_Up, Gdk.KEY_KP_Up, Gdk.KEY_Home, Gdk.KEY_KP_Home):
                if self.model.go_first():
                    self._on_photo_changed("")
                else:
                    self._set_feedback("First picture")
                return True
            if keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down, Gdk.KEY_End, Gdk.KEY_KP_End):
                if self.model.go_last():
                    self._on_photo_changed("")
                else:
                    self._set_feedback("Last picture")
                return True

        category = keyval_to_category(keyval, mask)
        if category is not None:
            self._handle_category(category)
            return True

        return False

    def _handle_category(self, key: str) -> None:
        prev_photo = self.model.current_image
        result = self.model.toggle_category(key)
        if result is None:
            return
        self._refresh_categories()
        if self.model.current_image != prev_photo:
            self._on_photo_changed(result.message)
        else:
            self._update_status_bar(result.message)

    def _handle_undo(self) -> None:
        prev_photo = self.model.current_image
        result = self.model.undo()
        if result is None:
            self._set_feedback("Nothing to undo")
            return
        self._refresh_categories()
        if self.model.current_image != prev_photo:
            self._on_photo_changed(result.message)
        else:
            self._update_status_bar(result.message)

    def _on_photo_changed(self, feedback: str) -> None:
        self._refresh_categories()
        self._load_current_image()
        self._update_status_bar(feedback)

    def _set_feedback(self, text: str) -> None:
        self._status_feedback.set_text(text)

    def _update_status_bar(self, feedback: str | None = None) -> None:
        photo = self.model.current_image
        total = self.model.image_count
        if photo is None or total == 0:
            self.set_title(f"quicksel — {self.model.root_dir}")
            self._status_info.set_text("No images")
            self._status_badges.set_text("")
        else:
            idx = self.model.current_index + 1
            self.set_title(f"quicksel — {photo.name} [{idx}/{total}]")
            dims = (
                f" ({self._current_dims[0]}x{self._current_dims[1]})"
                if self._current_dims is not None
                else ""
            )
            self._status_info.set_text(f"[{idx}/{total}] {photo.name}{dims}")
            cats = self.model.categories_for_image(photo)
            if cats:
                self._status_badges.set_text("Categories: " + " ".join(f"[{k}]" for k in cats))
            else:
                self._status_badges.set_text("Categories: none")
        if feedback is not None:
            self._status_feedback.set_text(feedback)

    def _refresh_categories(self) -> None:
        cats = self.model.sorted_categories()
        keys = [c.key for c in cats]
        photo = self.model.current_image
        active_keys = set(self.model.categories_for_image(photo)) if photo is not None else set()

        if keys != self._grid_keys:
            while child := self._grid.get_first_child():
                self._grid.remove(child)

            key_set = set(keys)
            for stale in [k for k in self._tiles if k not in key_set]:
                del self._tiles[stale]

            placement = compute_category_grid(len(cats))
            for cls in ("grid-normal", "grid-compact", "grid-dense"):
                self._grid.remove_css_class(cls)
            self._grid.add_css_class(f"grid-{placement.density}")

            for i, cat in enumerate(cats):
                tile = self._tiles.get(cat.key)
                if tile is None:
                    tile = CategoryTile(cat.key, self._handle_category)
                    self._tiles[cat.key] = tile
                col, row = placement.positions[i]
                self._grid.attach(tile, col, row, 1, 1)

            has_cats = len(cats) > 0
            self._empty_hint.set_visible(not has_cats)
            self._grid.set_visible(has_cats)
            self._grid_keys = keys

        for cat in cats:
            self._tiles[cat.key].update(
                cat, is_active=(cat.key in active_keys), thumb_cache=self._thumb_cache
            )

    def _load_current_image(self) -> None:
        photo = self.model.current_image
        self._load_generation += 1
        gen = self._load_generation
        self._current_dims = None

        if photo is None:
            self._main_picture.set_paintable(None)
            self._overlay_label.set_text("No supported images found")
            self._overlay_label.set_visible(True)
            self._update_status_bar()
            return

        self._overlay_label.set_visible(False)
        self._update_status_bar()

        def _on_done(decoded: DecodedImage | None, err: Exception | None) -> None:
            def _apply() -> None:
                if gen != self._load_generation:
                    return
                if err is not None or decoded is None:
                    self._main_picture.set_paintable(None)
                    self._overlay_label.set_text(
                        f"Could not load {photo.name}: {err or 'unknown error'}"
                    )
                    self._overlay_label.set_visible(True)
                    self._current_dims = None
                    self._update_status_bar()
                    return

                self._overlay_label.set_visible(False)
                self._main_picture.set_paintable(decoded_to_texture(decoded))
                self._current_dims = (decoded.orig_width, decoded.orig_height)
                self._update_status_bar()

            _dispatch_main(_apply)

        self._main_cache.load_async(photo, MAIN_MAX_DIM, _on_done)
        self._prefetch_neighbors()

    def _prefetch_neighbors(self) -> None:
        total = self.model.image_count
        if total <= 1:
            return
        idx = self.model.current_index
        candidates: list[Path] = []
        for offset in (1, 2, -1):
            n_idx = idx + offset
            if 0 <= n_idx < total:
                candidates.append(self.model.images[n_idx])
        if candidates:
            self._main_cache.prefetch(candidates, MAIN_MAX_DIM)


class QuickSelApplication(Gtk.Application):
    """GTK 4 application wrapper allowing independent per-directory windows."""

    def __init__(self, model: SessionModel) -> None:
        super().__init__(
            application_id="org.quicksel.QuickSel",
            flags=Gio.ApplicationFlags.NON_UNIQUE,
        )
        self._model = model
        self._window: QuickSelWindow | None = None

    def do_activate(self) -> None:
        if self._window is None:
            self._window = QuickSelWindow(self, self._model)
        self._window.present()


def run_gui(model: SessionModel) -> int:
    """Launch the GTK 4 UI for *model* and return the application exit code."""
    app = QuickSelApplication(model)
    return int(app.run([]))
