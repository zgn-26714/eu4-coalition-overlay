"""Chart façade for the four-page porcelain-blue overlay.

The visual work lives in focused renderer modules:

* ``ring3d``        – page 1: interactive faceted 3-D crystal-crown ring
* ``anger_chart``   – page 2: molten-crystal pillar chart on a glass stage
* ``world_chart``   – page 3: celestial liquid-metal leaderboard (real flags)
* ``guide_chart``   – page 4: illustrated field-guide page
* ``decor``         – brand emblem + centre readout overlays

This module keeps the historical public function names used by the card and
tests.  All renderers are pure Pillow/NumPy and never touch game data.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw

from .theme import LIGHT, hex_to_rgb


FLAGS_DIR = Path(__file__).resolve().parent / "assets" / "flags"


@lru_cache(maxsize=512)
def _flag_badge(tag: str, px: int, radius: int) -> Image.Image | None:
    """Load ``assets/flags/<TAG>.png`` as a rounded-square RGBA badge."""
    path = FLAGS_DIR / f"{tag}.png"
    if not path.is_file():
        return None
    try:
        flag = Image.open(path).convert("RGBA").resize((px, px), Image.Resampling.LANCZOS)
    except Exception:
        return None
    mask = Image.new("L", (px, px), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, px - 1, px - 1], radius=radius, fill=255)
    flag.putalpha(mask)
    return flag


# --------------------------------------------------------------------------- page 1: strength
def _ring_has_data(dist: dict) -> bool:
    if not isinstance(dist, dict):
        return False
    try:
        return any((s.get("value") or 0) > 0 for s in (dist.get("slices") or []) if isinstance(s, dict))
    except Exception:
        return False


def render_ring_frame(
    dist: dict,
    size: int = 290,
    yaw: float = 0.0,
    elev: float = 52.0,
    theme: dict | None = None,
    hover=None,
) -> Image.Image:
    """One frame of the interactive 3D ring (yaw/elev in degrees)."""
    from . import ring3d

    return ring3d.render_ring(dist, size=int(size), yaw=float(yaw), elev=float(elev), theme=theme or LIGHT, hover=hover)


def render_strength_pie(dist: dict, size: int, theme: dict | None = None) -> Image.Image:
    """Static 3D ring frame with the centre readout baked in (tests/previews).

    The live card animates :func:`render_ring_frame` in a Canvas and overlays
    the readout as a separate transparent image; this one-shot helper is kept
    for the historical API and returns an RGB image of ``size`` x ``size``.
    """
    from . import ring3d
    from .decor import ring_center_overlay

    th = theme or LIGHT
    size = int(size)
    dist = dist if isinstance(dist, dict) else {}
    try:
        ring = ring3d.render_ring(dist, size=size, yaw=0.0, elev=52.0, theme=th)
    except Exception:
        # Extremely small sizes or malformed slices: graceful porcelain tile.
        return Image.new("RGB", (size, size), th.get("surface", "#F8FAFE"))
    count = int(dist.get("countryCount") or 0)
    ox, oy = int(ring.width / 2), int(ring.height / 2)
    overlay = ring_center_overlay(
        count,
        _ring_has_data(dist),
        size,
        str(th.get("accent") or "#2B5FD9"),
        "#6B4BE0",
        str(th.get("text") or "#13213A"),
        str(th.get("text2") or th.get("muted") or "#3E5270"),
        str(th.get("dim") or "#7C90AB"),
        str(th.get("surface") or "#F8FAFE"),
    )
    out = ring.convert("RGBA")
    if overlay.size == out.size:
        out.alpha_composite(overlay)
    return out.convert("RGB")


# --------------------------------------------------------------------------- page 2: anger
def render_anger_chart(
    view: dict,
    width: int,
    height: int,
    theme: dict | None = None,
    right_reserve: int = 0,
    **kwargs,
) -> Image.Image:
    """Molten-crystal pillar chart; see ``anger_chart.render_anger_chart``."""
    from . import anger_chart

    return anger_chart.render_anger_chart(view, width, height, theme or LIGHT, right_reserve=right_reserve, **kwargs)


def anger_toggle_rect(width: int, height: int, right_reserve: int = 102) -> tuple[int, int, int, int]:
    """Deprecated: legacy "归零~" toggle geometry (no longer drawn or clicked)."""
    from . import anger_chart

    return anger_chart.anger_toggle_rect(width, height, right_reserve)


def anger_toggle_hit(x: float, y: float, width: int, height: int, right_reserve: int = 102) -> bool:
    """Deprecated: legacy toggle hit test; page 2 uses :func:`anger_slider_hit`."""
    from . import anger_chart

    return bool(anger_chart.anger_toggle_hit(x, y, width, height, right_reserve))


def anger_slider_hit_rect(width: int, height: int, right_reserve: int = 102) -> tuple[int, int, int, int]:
    """Logical hit rectangle of the upward army-cut slider (0,0,0,0 if hidden)."""
    from . import anger_chart

    return anger_chart.anger_slider_hit_rect(width, height, right_reserve)


def anger_slider_hit(x: float, y: float, width: int, height: int, right_reserve: int = 102) -> bool:
    """Whether output-image logical pixel (x, y) lies on the army-cut slider."""
    from . import anger_chart

    return bool(anger_chart.anger_slider_hit(x, y, width, height, right_reserve))


def anger_slider_track_rect(width: int, height: int, right_reserve: int = 102) -> tuple[float, float, float, float]:
    """Logical rectangle of the visible slider rail (0,0,0,0 if hidden)."""
    from . import anger_chart

    return anger_chart.anger_slider_track_rect(width, height, right_reserve)


def anger_slider_knob_cy(fraction: float, width: int, height: int, right_reserve: int = 102):
    """Logical knob-centre y for a clamped slider fraction, or None."""
    from . import anger_chart

    return anger_chart.anger_slider_knob_cy(fraction, width, height, right_reserve)


def anger_slider_fraction(y: float, width: int, height: int, right_reserve: int = 102):
    """Map a logical pointer y coordinate to a clamped fraction in [0, 1]."""
    from . import anger_chart

    return anger_chart.anger_slider_fraction(y, width, height, right_reserve)


def anger_slider_snap(fraction: float, trigger_fraction, tol: float = 0.035) -> float:
    """Clamp a slider fraction and magnetically snap it to the case-2 detent."""
    from . import anger_chart

    return anger_chart.anger_slider_snap(fraction, trigger_fraction, tol)


def anger_pacify_state(view: dict) -> bool:
    """Whether page 2's embedded "外交安抚" pill is ON for this view."""
    from . import anger_chart

    return bool(anger_chart.anger_pacify_state(view))


def anger_pacify_rect(width: int, height: int, right_reserve: int = 102) -> tuple[int, int, int, int]:
    """Logical hit rectangle of the embedded "外交安抚" pill (0,0,0,0 if not drawn)."""
    from . import anger_chart

    return anger_chart.anger_pacify_rect(width, height, right_reserve)


def anger_pacify_hit(x: float, y: float, width: int, height: int, right_reserve: int = 102) -> bool:
    """Whether output-image logical pixel (x, y) lies on the "外交安抚" pill."""
    from . import anger_chart

    return bool(anger_chart.anger_pacify_hit(x, y, width, height, right_reserve))


def anger_bar_rects(
    view: dict, width: int = 416, height: int = 320, right_reserve: int = 102
) -> list[dict]:
    """Hit rectangles (logical px, half-open) of the currently angry red pillars."""
    from . import anger_chart

    return anger_chart.anger_bar_rects(view, width, height, right_reserve)


def anger_bar_hit(
    x: float, y: float, view: dict, width: int = 416, height: int = 320, right_reserve: int = 102
) -> str | None:
    """Tag of the red pillar under (x, y) while pacify mode is ON, else None."""
    from . import anger_chart

    return anger_chart.anger_bar_hit(x, y, view, width, height, right_reserve)


# --------------------------------------------------------------------------- page 3: world
def render_world_ranking(view: dict, width: int, theme: dict | None = None, **kwargs) -> Image.Image:
    """Celestial liquid-metal leaderboard; see ``world_chart.render_world_ranking``."""
    from . import world_chart

    return world_chart.render_world_ranking(view, width, theme or LIGHT, **kwargs)


def world_scope_toggle_label(scope) -> str:
    """Small grey footer caption for the page-3 ranking scope toggle."""
    from . import world_chart

    return world_chart.world_scope_toggle_label(scope)


def world_scope_toggle_rect(width: int, height: int) -> tuple[int, int, int, int]:
    """Logical hit rectangle of the footer "切换全球 / 切回玩家视野" text."""
    from . import world_chart

    return world_chart.world_scope_toggle_rect(width, height)


def world_scope_toggle_hit(x: float, y: float, width: int, height: int) -> bool:
    """Whether output-image logical pixel (x, y) hits the footer scope toggle."""
    from . import world_chart

    return bool(world_chart.world_scope_toggle_hit(x, y, width, height))


# --------------------------------------------------------------------------- page 4: guide
def render_guide_page(guide: dict, width: int, theme: dict | None = None) -> Image.Image:
    """Illustrated field-guide page; see ``guide_chart``."""
    from . import guide_chart

    fn = getattr(guide_chart, "render_guide_chart", None) or getattr(guide_chart, "render_guide_page")
    return fn(guide, width, theme or LIGHT)


def render_guide_chart(guide: dict, width: int, theme: dict | None = None) -> Image.Image:
    """Alias kept for symmetry with the other renderers."""
    return render_guide_page(guide, width, theme)


__all__ = [
    "FLAGS_DIR",
    "_flag_badge",
    "render_strength_pie",
    "render_ring_frame",
    "render_anger_chart",
    "anger_toggle_rect",
    "anger_toggle_hit",
    "anger_slider_hit_rect",
    "anger_slider_hit",
    "anger_slider_track_rect",
    "anger_slider_knob_cy",
    "anger_slider_fraction",
    "anger_slider_snap",
    "anger_pacify_state",
    "anger_pacify_rect",
    "anger_pacify_hit",
    "anger_bar_rects",
    "anger_bar_hit",
    "render_world_ranking",
    "world_scope_toggle_label",
    "world_scope_toggle_rect",
    "world_scope_toggle_hit",
    "render_guide_page",
    "render_guide_chart",
]
