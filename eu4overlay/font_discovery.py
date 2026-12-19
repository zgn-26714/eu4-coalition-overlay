"""Locate Windows font directories without assuming a particular drive letter.

The overlay deliberately does not bundle Microsoft fonts.  It asks Windows for
the current user's registered Fonts folder, then adds environment-derived and
per-user font folders as fallbacks.  Only existing directories are returned.
"""

from __future__ import annotations

import ctypes
import os
from functools import lru_cache
from pathlib import Path

CSIDL_FONTS = 0x0014


def _known_fonts_directory() -> Path | None:
    """Return the real Windows Fonts Known Folder, or None when unavailable."""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        result = ctypes.windll.shell32.SHGetFolderPathW(
            None, CSIDL_FONTS, None, 0, buffer
        )
        if int(result) == 0 and buffer.value:
            return Path(buffer.value)
    except Exception:
        pass
    return None


@lru_cache(maxsize=1)
def font_directories() -> tuple[Path, ...]:
    """Existing font directories in discovery order, deduplicated."""
    candidates: list[Path] = []
    known = _known_fonts_directory()
    if known is not None:
        candidates.append(known)
    for env_name in ("WINDIR", "SystemRoot"):
        root = os.environ.get(env_name)
        if root:
            candidates.append(Path(root) / "Fonts")
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Microsoft" / "Windows" / "Fonts")

    found: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            if not candidate.is_dir():
                continue
            key = os.path.normcase(os.path.abspath(str(candidate)))
        except OSError:
            continue
        if key in seen:
            continue
        seen.add(key)
        found.append(candidate)
    return tuple(found)


def find_font(filename: str) -> Path | None:
    """Return the first existing font file with this name across known dirs."""
    for directory in font_directories():
        candidate = directory / filename
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


__all__ = ["font_directories", "find_font"]
