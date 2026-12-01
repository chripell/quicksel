# quicksel

`quicksel` is a GTK 4, Pillow, and NumPy desktop tool for rapidly selecting and categorizing pictures in a directory using single-keystroke symbolic links.

## Features

- Displays one picture at a time in the main (left) pane, scaled to fit while preserving aspect ratio and EXIF orientation.
- Resizable horizontal split pane defaulting to 75% viewer / 25% categories.
- Single-keystroke categorization (`0`–`9`, `a`–`z`):
  - Creates a subdirectory named after the key (if not already present) and adds a relative symbolic link (`../<filename>`) inside it.
  - Auto-advances to the next picture when an image is added to a category.
  - Pressing an already-assigned key (or clicking a category tile) toggles membership off and removes the symlink (removing the directory if it becomes empty, unless it existed empty at startup).
  - Supports assigning the same picture to multiple categories.
  - Loads pre-existing single-character (`0`–`9`, `a`–`z`) subdirectories on startup.
- Category grid in the right pane showing each category's most recent representative thumbnail, key name, and item count (`<key> (<count>)`), highlighting active categories for the current picture.
- Non-scrolling right-pane grid capped at 5 rows per column, adding columns horizontally and shrinking tiles to fit as more categories are added.
- Multi-step undo (`Ctrl+Z`) and background prefetching of adjacent pictures.

## Requirements

- Python 3.10+
- PyGObject (`gi`) with GTK 4 (`Gtk 4.0`, `Gdk 4.0`)
- Pillow
- NumPy

## Running

Directly from the repository without installation:

```bash
./bin/quicksel /path/to/pictures
```

Or via Python module execution:

```bash
python3 -m quicksel /path/to/pictures
```

Or install as a package (with `--no-build-isolation` if offline/using system packages):

```bash
pip install --no-build-isolation -e .
quicksel /path/to/pictures
```

If no directory argument is provided, `quicksel` opens the current working directory.

## Controls

| Input | Action |
| --- | --- |
| `Left` / `Right` | Previous / next picture |
| `Up` / `Down` (or `Home` / `End`) | First / last picture |
| `0`–`9`, `a`–`z` (or click tile) | Toggle current picture in category; advances on add |
| `Ctrl+Z` | Undo last category toggle and return to that picture |
| `Esc` or `Ctrl+Q` | Quit |
| Drag center handle | Adjust left/right pane split |

## Tests

Run the headless unit test suite with:

```bash
pytest -v
```
