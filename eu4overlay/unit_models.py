"""Current-country unit-model portraits for the page-2 right column.

The overlay ships offline-rendered sprites under
``eu4overlay/assets/unit_models/<unit_type>/<arm>.png``.  The group key is the
current player's save-side ``unit_type`` (the country unit-model group, e.g.
TUR -> ``ottoman``; FRA -> ``western``; MNG -> ``chinese``), exposed by the
snapshot as ``player.unitType``.  Technology group / graphical culture are
kept as secondary fallbacks for older snapshots.

The bundled ``ottoman`` trio is rendered offline from the game's actual
TUR_INFANTRY_1 mesh + TUR_01 diffuse atlas (infantry), the same TUR_01 rider
on ``cavalry_horse.mesh`` (cavalry), and TUR_INFANTRY_1 gunman with
``artillery.mesh`` (artillery, exactly the attachments of TUR_ARTILLERY_1).
Other groups resolve to the official EU4 shared 47px category icons (2x
Lanczos) until group-specific renders are dropped in under the same names.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image

from . import coalition_model as cm


ASSET_DIR = Path(__file__).resolve().parent / "assets" / "unit_models"
DEFAULT_GROUP = "default"
ARMS = cm.ARMS  # ("infantry", "cavalry", "artillery") — game display order


def available_groups() -> tuple[str, ...]:
    """Groups with all three bundled model sprites (excludes ``default``)."""
    if not ASSET_DIR.is_dir():
        return ()
    groups = []
    for child in sorted(ASSET_DIR.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.name == DEFAULT_GROUP:
            continue
        if all((child / f"{arm}.png").is_file() for arm in ARMS):
            groups.append(child.name)
    return tuple(groups)


def normalize_unit_group(value: Any) -> str:
    """Normalize a save unit-type token to a safe group key (or ``default``).

    Asset availability is resolved separately by :func:`resolve_unit_group`,
    so callers can still tell which current-country group was requested even
    when only the shared fallback icons are bundled for it.
    """
    try:
        token = str(value or "").strip().lower()
    except Exception:
        return DEFAULT_GROUP
    if not token or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789_" for ch in token):
        return DEFAULT_GROUP
    return token


def unit_group_from_snapshot(snapshot: Any) -> str:
    """Resolve the current country's unit-model group from a snapshot/model."""
    if not isinstance(snapshot, dict):
        return DEFAULT_GROUP
    player = snapshot.get("player")
    if not isinstance(player, dict):
        return DEFAULT_GROUP
    for key in (
        "unitType", "unit_type",
        "technologyGroup", "technology_group",
        "graphicalCulture", "graphical_culture",
    ):
        group = normalize_unit_group(player.get(key))
        if group != DEFAULT_GROUP:
            return group
    return DEFAULT_GROUP


def unit_model_asset_path(group: Any, arm: str) -> Path | None:
    """Path of the PNG used for ``group``/``arm`` (falls back to default)."""
    if arm not in ARMS:
        return None
    resolved = normalize_unit_group(group)
    candidate = ASSET_DIR / resolved / f"{arm}.png"
    if candidate.is_file():
        return candidate
    fallback = ASSET_DIR / DEFAULT_GROUP / f"{arm}.png"
    return fallback if fallback.is_file() else None


def resolve_unit_group(group: Any, arm: str) -> str:
    """Which folder actually supplies ``arm`` for this group."""
    if arm not in ARMS:
        return ""
    resolved = normalize_unit_group(group)
    if (ASSET_DIR / resolved / f"{arm}.png").is_file():
        return resolved
    if (ASSET_DIR / DEFAULT_GROUP / f"{arm}.png").is_file():
        return DEFAULT_GROUP
    return ""


@lru_cache(maxsize=64)
def _load_fitted(path_text: str, max_width: int, max_height: int) -> Image.Image | None:
    try:
        with Image.open(path_text) as source:
            image = source.convert("RGBA")
    except Exception:
        return None
    max_w = max(1, int(max_width))
    max_h = max(1, int(max_height))
    if image.width > max_w or image.height > max_h:
        image.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
    return image


def unit_model_image(group: Any, arm: str, max_width: int = 128, max_height: int = 84) -> Image.Image | None:
    """Return a fitted RGBA Pillow image for one arm, or ``None`` if missing."""
    path = unit_model_asset_path(group, arm)
    if path is None:
        return None
    try:
        max_w, max_h = int(max_width), int(max_height)
    except (TypeError, ValueError):
        return None
    if max_w < 1 or max_h < 1:
        return None
    image = _load_fitted(str(path), max_w, max_h)
    return image.copy() if image is not None else None


def unit_model_images(group: Any, max_width: int = 128, max_height: int = 84) -> dict[str, Image.Image]:
    """All three arms in game display order, keyed by arm name."""
    images: dict[str, Image.Image] = {}
    for arm in ARMS:
        image = unit_model_image(group, arm, max_width=max_width, max_height=max_height)
        if image is not None:
            images[arm] = image
    return images


__all__ = [
    "ASSET_DIR",
    "DEFAULT_GROUP",
    "ARMS",
    "available_groups",
    "normalize_unit_group",
    "unit_group_from_snapshot",
    "unit_model_asset_path",
    "resolve_unit_group",
    "unit_model_image",
    "unit_model_images",
]
