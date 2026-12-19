# -*- coding: utf-8 -*-
"""Celestial liquid-metal leaderboard for the page-3 world ranking.

Prototype for the "雪瓷蓝 × 3D 液态玻璃 / 青花瓷 × 鎏金星盘" page-3 redesign.
Everything is procedural (Pillow + numpy): a midnight star-chart lacquer band
with a gold compass, ten porcelain-glass rails, jewelled gold/silver/bronze
rank coins, real flags set as enamel pins and extruded liquid-metal capsule
bars whose lengths are exactly ``frac * BAR_LEN``.

Public API::

    render_world_ranking(view, width=614, theme=LIGHT, *, flags_dir=None,
                         supersample=3, show_header=True) -> PIL.Image.Image

Drop-in for ``eu4overlay.charts.render_world_ranking(view, width, theme)``.
Only the light "雪瓷蓝" theme is art-directed; the ``theme`` mapping is used
for the background / empty-state colours so it still blends with the card.
"""
from __future__ import annotations

import colorsys
import math
import os
import random
import re
from collections import OrderedDict
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from .font_discovery import font_directories

try:  # live palette when importable (the caller normally passes theme=LIGHT)
    from eu4overlay.theme import LIGHT as _LIVE_LIGHT
except Exception:  # pragma: no cover - standalone prototype
    try:
        from .theme import LIGHT as _LIVE_LIGHT
    except Exception:
        _LIVE_LIGHT = None

_FALLBACK_LIGHT = {
    "surface": "#F8FAFE",
    "text": "#13213A",
    "text2": "#3E5270",
    "muted": "#5F7592",
    "accent": "#2B5FD9",
}
LIGHT = dict(_FALLBACK_LIGHT)
if _LIVE_LIGHT:
    LIGHT.update(_LIVE_LIGHT)


# --------------------------------------------------------------------------- layout
SS = 3
DESIGN_W = 614.0

ROW_X = 7.0
ROW_W = 600.0
ROW_PITCH = 39.0
PLATE_H = 35.0
ROWS_TOP = 60.0
HEADER_BOX = (7.0, 6.0, 607.0, 54.0)  # x0, y0, x1, y1

COIN_CX = 31.0
COIN_R = 12.4
FLAG_CX = 65.5
FLAG_FRAME = 30.0
FLAG_SIZE = 26.0
LABEL_X = 87.0
NAME_RIGHT = 189.0
TAG_SIZE = 11.35
NAME_SIZE = 12.9
VALUE_SIZE = 14.8
VALUE_RIGHT = 600.0

BAR_X = 197.0
BAR_LEN = 327.0
TRACK_H = 19.2
PILL_H = 17.2
PILL_EXT = 3.7
PILL_TOP_OFF = -10.35

FOOTER_H = 16.0

# ---- page-3 scope toggle (bottom centre, small grey text) ------------------
WORLD_SCOPE_PLAYER = "player"
WORLD_SCOPE_GLOBAL = "global"
WORLD_TOGGLE_LABELS = {
    WORLD_SCOPE_PLAYER: "切换全球",
    WORLD_SCOPE_GLOBAL: "切回玩家视野",
}
WORLD_TOGGLE_FONT_KIND = "cn"
WORLD_TOGGLE_FONT_PX = 9.4
WORLD_TOGGLE_PAD_X = 9.0
WORLD_TOGGLE_PAD_Y = 4.0


def _normalize_world_scope(scope) -> str:
    return WORLD_SCOPE_GLOBAL if str(scope or "").strip().lower() in {"global", "world", "all"} else WORLD_SCOPE_PLAYER


def world_scope_toggle_label(scope) -> str:
    """Small grey footer caption: default offers switching to global."""
    return WORLD_TOGGLE_LABELS[_normalize_world_scope(scope)]


def world_scope_toggle_rect(width: float = 614, height: float = 466) -> tuple[int, int, int, int]:
    """Logical output-pixel hit rectangle of the footer scope toggle.

    Centred at the bottom of the rendered ranking image, padded around the
    widest caption so both "切换全球" and "切回玩家视野" share one stable,
    easy-to-click target.  Works for any rendered width/height (the card uses
    width=614; the default 10-row image is 614x466).
    """
    try:
        w = float(width)
        h = float(height)
    except (TypeError, ValueError):
        w, h = 614.0, 466.0
    if not math.isfinite(w) or w <= 0:
        w = 614.0
    if not math.isfinite(h) or h <= 0:
        h = 466.0
    k = w / DESIGN_W
    font_px = max(6, int(round(WORLD_TOGGLE_FONT_PX * SS * k)))
    font = _font(WORLD_TOGGLE_FONT_KIND, font_px)
    widest = max(float(font.getlength(text)) for text in WORLD_TOGGLE_LABELS.values()) / float(SS)
    cx = w / 2.0
    cy = h - (FOOTER_H / 2.0) * k
    half_w = widest / 2.0 + WORLD_TOGGLE_PAD_X * k
    half_h = max(6.0 * k, font_px / float(SS) / 2.0 + WORLD_TOGGLE_PAD_Y * k)
    return (
        max(0, int(math.floor(cx - half_w))),
        max(0, int(math.floor(cy - half_h))),
        min(int(math.ceil(w)), int(math.ceil(cx + half_w))),
        min(int(math.ceil(h)), int(math.ceil(cy + half_h))),
    )


def world_scope_toggle_hit(x: float, y: float, width: float = 614, height: float = 466) -> bool:
    """Whether logical output pixel (x, y) is inside the footer scope toggle."""
    try:
        px, py = float(x), float(y)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(px) and math.isfinite(py)):
        return False
    x0, y0, x1, y1 = world_scope_toggle_rect(width, height)
    return x0 <= px < x1 and y0 <= py < y1


# --------------------------------------------------------------------------- colours
def _rgb(color) -> tuple[int, int, int]:
    if isinstance(color, str):
        c = color.strip().lstrip("#")
        if len(c) == 3:
            c = "".join(ch * 2 for ch in c)
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    return (int(color[0]), int(color[1]), int(color[2]))


def _rgba(color, a: int = 255) -> tuple[int, int, int, int]:
    r, g, b = _rgb(color)
    return (r, g, b, int(a))


def _mix(c1, c2, t: float) -> tuple[int, int, int]:
    a, b = _rgb(c1), _rgb(c2)
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _hsl(h: float, s: float, l: float) -> tuple[int, int, int]:
    r, g, b = colorsys.hls_to_rgb((h % 360.0) / 360.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def _to_hex(c) -> str:
    return "#%02X%02X%02X" % _rgb(c)


def _rel_lum(c) -> float:
    vals = [v / 255.0 for v in _rgb(c)]
    lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in vals]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast_ratio(a, b) -> float:
    hi, lo = sorted((_rel_lum(a), _rel_lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# --------------------------------------------------------------------------- palettes
_GOLD = {
    "name": "gold", "rank_hint": 1,
    "bar_stops": [
        (0.00, "#FFFCEB"), (0.08, "#FFF1B4"), (0.22, "#FFDE72"), (0.38, "#FFC947"),
        (0.52, "#F6AD2A"), (0.64, "#E29012"), (0.76, "#BF7308"), (0.87, "#955406"),
        (0.94, "#733D03"), (1.00, "#F0AE33"),
    ],
    "ext_stops": [
        (0.00, "#C18622"), (0.45, "#8E580B"), (0.80, "#5B3505"), (0.91, "#3F2402"),
        (0.965, "#5A3304"), (1.00, "#E4A840"),
    ],
    "rim_light": (255, 250, 226),
    "track_stops": [(0.0, "#DCC898"), (0.42, "#EFE2C2"), (0.80, "#FBF5E5"), (1.0, "#FFFDF6")],
    "track_edge": "#DDC384", "track_inner": "#C8AE74", "track_tick": "#D8C593",
    "plate_stops": [(0.0, "#FFFDF6"), (0.38, "#FFFAEC"), (1.0, "#FFF1D5")],
    "plate_edge": "#E4C06A", "plate_inner": "#FFF8E2", "plate_highlight": "#FFFFFF",
    "glow": (255, 178, 58), "halo_pill_alpha": 155, "halo_coin_alpha": 110, "halo_flag_alpha": 100,
    "halo_plate_alpha": 145,
    "coin_outer": [
        (0.0, "#FFFBE6"), (0.20, "#FFEDAA"), (0.42, "#F4C65C"), (0.60, "#D69A30"),
        (0.79, "#94601A"), (0.93, "#B37C2A"), (1.0, "#E7B65A"),
    ],
    "coin_face": [(0.0, "#FFF6C8"), (0.35, "#FDE07F"), (0.72, "#F0BC4C"), (1.0, "#D8982E")],
    "coin_rim": "#7A4A0A", "coin_text": "#482A02", "coin_engrave_hi": "#FFF7D2",
    "coin_face_light": True, "coin_ring_hi": "#FFF8DF", "coin_ring_lo": "#6E4A17", "coin_glint": "#FFFEF4",
    "bezel_stops": [
        (0.0, "#FFFBE8"), (0.22, "#FFEAA6"), (0.48, "#F0C35A"), (0.70, "#C89432"),
        (0.86, "#8B5B19"), (0.95, "#A87428"), (1.0, "#E9BC62"),
    ],
    "bezel_edge": "#855818", "bezel_recess": "#2B1A05", "bezel_highlight": "#FFF9E2",
    "bezel_glow": (255, 184, 72), "bezel_glow_alpha": 100,
    "tag": "#7B4E07", "name": "#2B2213", "value": "#281A05",
    "spark": (255, 247, 220), "fallback_top": "#E2A63A", "fallback_bottom": "#6A3E09",
}

_SILVER = {
    "name": "silver", "rank_hint": 2,
    "bar_stops": [
        (0.00, "#FFFFFF"), (0.08, "#F6FAFF"), (0.21, "#E6F0FB"), (0.35, "#D0E0F2"),
        (0.48, "#B8CDE4"), (0.60, "#9BB3CF"), (0.72, "#7B95B5"), (0.83, "#5E799C"),
        (0.92, "#466186"), (0.965, "#3B5477"), (1.00, "#A9C0DF"),
    ],
    "ext_stops": [
        (0.00, "#8DA4C2"), (0.45, "#647E9F"), (0.80, "#3F5879"), (0.91, "#2E4464"),
        (0.965, "#405A7D"), (1.00, "#B7CCE7"),
    ],
    "rim_light": (250, 253, 255),
    "track_stops": [(0.0, "#CBD8EA"), (0.42, "#E3ECF8"), (0.80, "#F7FAFE"), (1.0, "#FFFFFF")],
    "track_edge": "#BECDE1", "track_inner": "#B1C2D9", "track_tick": "#C3D1E3",
    "plate_stops": [(0.0, "#FFFFFF"), (0.38, "#F8FBFF"), (1.0, "#EAF2FC")],
    "plate_edge": "#BFCFE4", "plate_inner": "#F7FBFF", "plate_highlight": "#FFFFFF",
    "glow": (198, 222, 255), "halo_pill_alpha": 160, "halo_coin_alpha": 125, "halo_flag_alpha": 105,
    "halo_plate_alpha": 130,
    "coin_outer": [
        (0.0, "#FFFFFF"), (0.20, "#F5F9FF"), (0.42, "#DCE8F6"), (0.60, "#B1C5DD"),
        (0.79, "#7088A8"), (0.93, "#91A8C5"), (1.0, "#D6E3F4"),
    ],
    "coin_face": [(0.0, "#FFFFFF"), (0.35, "#EEF4FC"), (0.72, "#D5E1F1"), (1.0, "#B4C7DD")],
    "coin_rim": "#637A98", "coin_text": "#243A55", "coin_engrave_hi": "#FFFFFF",
    "coin_face_light": True, "coin_ring_hi": "#FFFFFF", "coin_ring_lo": "#5F7592", "coin_glint": "#FFFFFF",
    "bezel_stops": [
        (0.0, "#FFFFFF"), (0.22, "#F0F6FF"), (0.48, "#CAD9ED"), (0.70, "#93A9C5"),
        (0.86, "#687F9E"), (0.95, "#8198B6"), (1.0, "#D5E2F2"),
    ],
    "bezel_edge": "#6F86A4", "bezel_recess": "#1B2C46", "bezel_highlight": "#FFFFFF",
    "bezel_glow": (200, 224, 255), "bezel_glow_alpha": 105,
    "tag": "#3F5674", "name": "#1B2A40", "value": "#142238",
    "spark": (255, 255, 255), "fallback_top": "#C2D1E4", "fallback_bottom": "#5C7494",
}

_BRONZE = {
    "name": "bronze", "rank_hint": 3,
    "bar_stops": [
        (0.00, "#FFF8F0"), (0.08, "#FFE9D4"), (0.22, "#FFD2AD"), (0.38, "#FAB586"),
        (0.52, "#EC9660"), (0.64, "#D87A48"), (0.76, "#B75E34"), (0.87, "#8D4424"),
        (0.94, "#6C3218"), (1.00, "#E39762"),
    ],
    "ext_stops": [
        (0.00, "#B06E46"), (0.45, "#814A2C"), (0.80, "#522C19"), (0.91, "#381C0E"),
        (0.965, "#4E2A17"), (1.00, "#D08F60"),
    ],
    "rim_light": (255, 244, 231),
    "track_stops": [(0.0, "#E1CBB8"), (0.42, "#F0E1D4"), (0.80, "#FCF6F0"), (1.0, "#FFFEFB")],
    "track_edge": "#DCC0AA", "track_inner": "#C9AC94", "track_tick": "#D9C5B4",
    "plate_stops": [(0.0, "#FFFDFB"), (0.38, "#FFF8F3"), (1.0, "#FFEEE3")],
    "plate_edge": "#E2BFA7", "plate_inner": "#FFF8F1", "plate_highlight": "#FFFFFF",
    "glow": (255, 166, 112), "halo_pill_alpha": 145, "halo_coin_alpha": 105, "halo_flag_alpha": 92,
    "halo_plate_alpha": 120,
    "coin_outer": [
        (0.0, "#FFF8EF"), (0.20, "#FFE1C4"), (0.42, "#F2B181"), (0.60, "#CD7E4E"),
        (0.79, "#864725"), (0.93, "#A8603A"), (1.0, "#DFA076"),
    ],
    "coin_face": [(0.0, "#FFEBD7"), (0.35, "#F9CBA7"), (0.72, "#E8AA7C"), (1.0, "#C97D4E")],
    "coin_rim": "#74391D", "coin_text": "#3B1B0B", "coin_engrave_hi": "#FFF1E1",
    "coin_face_light": True, "coin_ring_hi": "#FFEBD7", "coin_ring_lo": "#6B3A1C", "coin_glint": "#FFFCF4",
    "bezel_stops": [
        (0.0, "#FFF8EF"), (0.22, "#FFE1C4"), (0.48, "#EBAD80"), (0.70, "#BD7548"),
        (0.86, "#824321"), (0.95, "#9E5A33"), (1.0, "#DFA278"),
    ],
    "bezel_edge": "#7B4020", "bezel_recess": "#2D1609", "bezel_highlight": "#FFF4E6",
    "bezel_glow": (255, 170, 118), "bezel_glow_alpha": 92,
    "tag": "#844823", "name": "#2B1E15", "value": "#27170C",
    "spark": (255, 241, 224), "fallback_top": "#E3A377", "fallback_bottom": "#753E20",
}

_BLUE_SPECS = [
    {"hue": 205.0, "sheen": 186.0, "sat": 0.94},  # Ming - azure / aqua
    {"hue": 224.0, "sheen": 250.0, "sat": 0.92},  # France - royal blue / periwinkle
    {"hue": 191.0, "sheen": 172.0, "sat": 0.95},  # Vijayanagar - turquoise
    {"hue": 233.0, "sheen": 268.0, "sat": 0.88},  # Ayutthaya - indigo / violet sheen
    {"hue": 212.0, "sheen": 192.0, "sat": 0.94},  # Transoxiana - cerulean
    {"hue": 219.0, "sheen": 200.0, "sat": 0.93},  # Venice - cobalt
    {"hue": 228.0, "sheen": 210.0, "sat": 0.92},  # Hungary - sapphire
]
_GOLD_RING = [
    (0.0, "#FFFBE6"), (0.20, "#FFEA9E"), (0.42, "#F2C156"), (0.60, "#D0952E"),
    (0.79, "#8E5D1A"), (0.93, "#B27C2B"), (1.0, "#E5B455"),
]


def _blue_palette(hue: float, sheen: float, sat: float) -> dict:
    h, sh, s = hue, sheen, sat

    def C(hh, ss, ll):
        return _to_hex(_hsl(hh, ss, ll))

    # The turquoise hues read much lighter than the indigo ones at the same
    # HSL lightness; darken the TAG ink until it clears >=5.6:1 on the darkest
    # (bottom) rail stop so every tag stays comfortably legible at 11.35 px.
    plate_bottom_rgb = _hsl(h, 0.46, 0.962)
    tag_l = 0.355
    tag_rgb = _hsl(h, 0.88, tag_l)
    while tag_l > 0.20 and contrast_ratio(tag_rgb, plate_bottom_rgb) < 5.6:
        tag_l -= 0.014
        tag_rgb = _hsl(h, 0.88, tag_l)

    return {
        "name": "blue", "rank_hint": 4, "hue": h, "sheen_hue": sh,
        "bar_stops": [
            (0.00, C(sh, 0.55, 0.975)), (0.08, C(sh, 0.80, 0.905)), (0.21, C(sh, min(0.98, s + 0.02), 0.80)),
            (0.35, C((sh + h) / 2.0, s, 0.665)), (0.48, C(h, s, 0.565)), (0.60, C(h, s, 0.47)),
            (0.72, C(h, s, 0.375)), (0.83, C(h, min(0.99, s + 0.03), 0.295)), (0.92, C(h, s, 0.225)),
            (0.965, C(h, s, 0.17)), (1.00, C(sh, s * 0.92, 0.55)),
        ],
        "ext_stops": [
            (0.00, C(h, 0.88, 0.28)), (0.45, C(h, 0.90, 0.22)), (0.80, C(h, 0.90, 0.15)),
            (0.91, C(h, 0.90, 0.11)), (0.965, C(h, 0.88, 0.13)), (1.00, C(sh, 0.86, 0.48)),
        ],
        "rim_light": _mix((236, 250, 255), C(sh, 0.6, 0.95), 0.5),
        "track_stops": [(0.0, C(h, 0.44, 0.865)), (0.42, C(h, 0.34, 0.938)), (0.80, C(h, 0.22, 0.976)), (1.0, "#FFFFFF")],
        "track_edge": C(h, 0.46, 0.77), "track_inner": C(h, 0.42, 0.70), "track_tick": C(h, 0.32, 0.82),
        "plate_stops": [(0.0, "#FFFFFF"), (0.38, C(h, 0.28, 0.988)), (1.0, C(h, 0.46, 0.962))],
        "plate_edge": C(h, 0.44, 0.83), "plate_inner": "#FFFFFF", "plate_highlight": "#FFFFFF",
        "glow": _hsl(h, 0.95, 0.56), "halo_pill_alpha": 74, "halo_coin_alpha": 46, "halo_flag_alpha": 38,
        "halo_plate_alpha": 0,
        "coin_outer": _GOLD_RING,
        "coin_face": [(0.0, C(h, 0.80, 0.50)), (0.40, C(h, 0.88, 0.39)), (0.75, C(h, 0.90, 0.30)), (1.0, C(h, 0.88, 0.22))],
        "coin_rim": C(h, 0.88, 0.17), "coin_text": "#FFFFFF", "coin_text_shadow": "#081633",
        "coin_face_light": False, "coin_ring_hi": "#FFF7DD", "coin_ring_lo": "#5E3F14", "coin_glint": "#FFFEF5",
        "bezel_stops": [
            (0.0, "#FFFFFF"), (0.20, C(h, 0.45, 0.96)), (0.45, C(h, 0.60, 0.86)),
            (0.65, C(h, 0.68, 0.72)), (0.82, C(h, 0.62, 0.56)), (0.93, C(h, 0.60, 0.46)), (1.0, C(h, 0.60, 0.72)),
        ],
        "bezel_edge": C(h, 0.55, 0.42), "bezel_recess": C(h, 0.72, 0.10), "bezel_highlight": "#FFFFFF",
        "bezel_glow": _hsl(h, 0.90, 0.68), "bezel_glow_alpha": 62,
        "tag": _to_hex(tag_rgb), "name": "#14213A", "value": "#0E1B33",
        "spark": (236, 250, 255),
        "fallback_top": C(h, 0.72, 0.58), "fallback_bottom": C(h, 0.86, 0.26),
    }


def _palette_for(rank: int) -> dict:
    if rank == 1:
        return _GOLD
    if rank == 2:
        return _SILVER
    if rank == 3:
        return _BRONZE
    spec = _BLUE_SPECS[(rank - 4) % len(_BLUE_SPECS)]
    return _blue_palette(spec["hue"], spec["sheen"], spec["sat"])


# --------------------------------------------------------------------------- raster helpers
def _gradient_image(w, h, stops, alpha: int = 255, horizontal: bool = False) -> Image.Image:
    w, h = max(1, int(round(w))), max(1, int(round(h)))
    n = w if horizontal else h
    pos = np.linspace(0.0, 1.0, n)
    ps = np.array([float(s[0]) for s in stops], dtype=np.float64)
    cols = np.array([_rgb(s[1]) for s in stops], dtype=np.float64)
    lines = np.empty((n, 3), dtype=np.float64)
    for ch in range(3):
        lines[:, ch] = np.interp(pos, ps, cols[:, ch])
    lines = np.clip(lines + 0.5, 0, 255).astype(np.uint8)
    arr = np.empty((h, w, 4), dtype=np.uint8)
    if horizontal:
        arr[:, :, :3] = lines[None, :, :]
    else:
        arr[:, :, :3] = lines[:, None, :]
    arr[:, :, 3] = int(alpha)
    return Image.fromarray(arr, "RGBA")


def _rounded_mask(w, h, radius: float) -> Image.Image:
    w, h = max(1, int(round(w))), max(1, int(round(h)))
    mask = Image.new("L", (w, h), 0)
    r = max(0.0, min(float(radius), w / 2.0, h / 2.0))
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    return mask


def _grad_round_rect(canvas: Image.Image, x0, y0, x1, y1, radius, stops, alpha: int = 255) -> None:
    xa, ya = int(round(x0)), int(round(y0))
    xb, yb = int(round(x1)), int(round(y1))
    w, h = xb - xa, yb - ya
    if w < 1 or h < 1:
        return
    grad = _gradient_image(w, h, stops, alpha)
    mask = _rounded_mask(w, h, radius)
    canvas.paste(grad, (xa, ya), mask)


def _star_polygon(cx: float, cy: float, radius: float, inner: float = 0.18, points: int = 4,
                  rotation: float = 0.0):
    pts = []
    for i in range(points * 2):
        ang = math.radians(rotation - 90.0 + i * 180.0 / points)
        rr = radius if i % 2 == 0 else radius * inner
        pts.append((cx + math.cos(ang) * rr, cy + math.sin(ang) * rr))
    return pts


def _draw_sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, R: float, color=(255, 250, 230),
                  alpha: int = 255, inner: float = 0.16) -> None:
    if R <= 0.2:
        return
    col = _rgba(color, alpha)
    draw.polygon(_star_polygon(cx, cy, R, inner=inner), fill=col)
    # hot core, slightly pinched
    draw.polygon(_star_polygon(cx, cy, R * 0.46, inner=inner * 1.15), fill=_rgba((255, 255, 252), min(255, alpha)))


def _normalise_rgba_float(out: Image.Image) -> Image.Image:
    """Original float32 RGBA blur normalization (reference / fallback path)."""
    arr = np.asarray(out).astype(np.float32)
    a = arr[..., 3:4]
    rgb = np.where(a > 0.75, arr[..., :3] * (255.0 / np.maximum(a, 0.75)), arr[..., :3])
    res = np.empty_like(arr)
    res[..., :3] = np.clip(rgb, 0, 255)
    res[..., 3] = arr[..., 3]
    return Image.fromarray(res.astype(np.uint8), "RGBA")


def _build_rgba_norm_lut() -> np.ndarray:
    """256x256 byte table exactly reproducing the float32 normalization above.

    After GaussianBlur the RGBA layer is uint8, so alpha and each RGB channel
    are exact integers 0..255.  For alpha >= 1 the legacy expression is
    ``trunc(clip(float32(rgb) * float32(255 / max(float32(alpha), 0.75))))``;
    for alpha == 0 the legacy ``np.where`` keeps rgb unchanged.  Building the
    table with the same float32 operations makes the byte lookup bit-identical
    while avoiding per-frame float32 full-canvas temporaries.
    """
    rgb = np.arange(256, dtype=np.float32)
    scale = (255.0 / np.maximum(rgb, np.float32(0.75))).astype(np.float32)
    lut = np.empty((256, 256), dtype=np.uint8)
    lut[0, :] = np.arange(256, dtype=np.uint8)
    for alpha in range(1, 256):
        scaled = rgb * scale[alpha]
        lut[alpha, :] = np.clip(scaled, np.float32(0.0), np.float32(255.0)).astype(np.uint8)
    return lut


_RGBA_NORM_LUT = _build_rgba_norm_lut()


def _normalise_rgba_lut(out: Image.Image) -> Image.Image:
    """Byte-exact table lookup for the legacy float32 normalization."""
    raw = np.asarray(out)
    if raw.ndim != 3 or raw.shape[2] != 4 or raw.dtype != np.uint8:
        return _normalise_rgba_float(out)
    h, w = raw.shape[:2]
    res = np.empty((h, w, 4), dtype=np.uint8)
    res[..., 3] = raw[..., 3]
    alpha = raw[..., 3]
    lut = _RGBA_NORM_LUT
    for channel in range(3):
        res[..., channel] = lut[alpha, raw[..., channel]]
    return Image.fromarray(res, "RGBA")


def _blur_rgba(layer: Image.Image, sigma: float, normalize: bool = False) -> Image.Image:
    if sigma <= 0.05:
        return layer
    out = layer.filter(ImageFilter.GaussianBlur(float(sigma)))
    if not normalize:
        return out
    # The LUT is valid only for the RGBA uint8 output of GaussianBlur.  Other
    # modes keep the original code path (including its ValueError behaviour);
    # an unexpected lookup failure also falls back to the reference formula.
    if out.mode != "RGBA":
        return _normalise_rgba_float(out)
    try:
        return _normalise_rgba_lut(out)
    except Exception:
        return _normalise_rgba_float(out)


def _center_baseline(font: ImageFont.FreeTypeFont, cy: float) -> float:
    ascent, descent = font.getmetrics()
    return cy + (ascent - descent) / 2.0


def _text_extent(font, text: str, tracking: float = 0.0) -> float:
    if not text:
        return 0.0
    if abs(tracking) < 1e-7:
        return float(font.getlength(text))
    return float(sum(font.getlength(ch) for ch in text) + tracking * (len(text) - 1))


def _ellipsize(font, text: str, max_w: float, tracking: float = 0.0) -> str:
    if _text_extent(font, text, tracking) <= max_w:
        return text
    ell = "…"
    while len(text) > 1 and _text_extent(font, text + ell, tracking) > max_w:
        text = text[:-1]
    return text + ell


# --------------------------------------------------------------------------- fonts
_FONT_DIRS = font_directories()
_FONT_DIR = _FONT_DIRS[0] if _FONT_DIRS else None
_FONT_KINDS = {
    "title": (("bahnschrift.ttf", "Bold"), ("segoeuib.ttf", None), ("arialbd.ttf", None)),
    "sub": (("bahnschrift.ttf", "SemiBold"), ("seguisb.ttf", None), ("arial.ttf", None)),
    "ui": (("bahnschrift.ttf", "Regular"), ("segoeui.ttf", None), ("arial.ttf", None)),
    "tag": (("bahnschrift.ttf", "Bold"), ("segoeuib.ttf", None), ("arialbd.ttf", None)),
    "num": (("bahnschrift.ttf", "Bold"), ("segoeuib.ttf", None), ("arialbd.ttf", None)),
    "value": (("bahnschrift.ttf", "SemiBold"), ("seguisb.ttf", None), ("arialbd.ttf", None)),
    "name": (("seguisb.ttf", None), ("bahnschrift.ttf", "SemiBold"), ("arialbd.ttf", None)),
    "cn": (("msyh.ttc", None), ("msyhbd.ttc", None), ("simhei.ttf", None), ("arial.ttf", None)),
    "cn_b": (("msyhbd.ttc", None), ("msyh.ttc", None), ("simhei.ttf", None), ("arialbd.ttf", None)),
}

# Chinese country names (from the game's CN localisation mod) need a CJK-capable
# font: Segoe UI / Bahnschrift have no CJK glyphs and Pillow does not fall back
# per glyph, so using the Latin "name" font would draw tofu boxes.
_CJK_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
_CN_NAME_KIND = "cn_b"


def _has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


@lru_cache(maxsize=256)
def _font(kind: str, px: int) -> ImageFont.FreeTypeFont:
    px = int(max(6, min(2400, int(round(px)))))
    for fname, var in _FONT_KINDS.get(kind, _FONT_KINDS["ui"]):
        for folder in _FONT_DIRS:
            path = folder / fname
            if not path.is_file():
                continue
            try:
                font = ImageFont.truetype(str(path), px)
            except Exception:
                continue
            if var:
                try:
                    font.set_variation_by_name(var)
                except Exception:
                    pass
            return font
    try:
        return ImageFont.load_default(size=px)
    except Exception:
        return ImageFont.load_default()


# --------------------------------------------------------------------------- flags
_TAG_RE = re.compile(r"^[A-Z0-9_]{1,8}$")


def _resolve_flags_dir(override=None) -> Path:
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    candidates = []
    env = os.environ.get("EU4_FLAGS_DIR")
    if env:
        candidates.append(Path(env))
    candidates.append(Path.cwd() / "eu4overlay" / "assets" / "flags")
    candidates.append(here.parent / "assets" / "flags")
    candidates.extend(up / "eu4overlay" / "assets" / "flags" for up in list(here.parents)[:6])
    for cand in candidates:
        try:
            if cand.is_dir() and any(cand.glob("*.png")):
                return cand
        except Exception:
            continue
    return Path.cwd() / "eu4overlay" / "assets" / "flags"


FLAGS_DIR = _resolve_flags_dir()


@lru_cache(maxsize=512)
def _cached_flag_badge(tag: str, px: int, radius: int, dir_key: str) -> Image.Image | None:
    if not _TAG_RE.match(tag or ""):
        return None
    base = FLAGS_DIR if dir_key == "__auto__" else Path(dir_key)
    path = base / f"{tag}.png"
    if not path.is_file():
        return None
    try:
        with Image.open(path) as src:
            flag = src.convert("RGB").resize((px, px), Image.Resampling.LANCZOS).convert("RGBA")
    except Exception:
        return None
    mask = _rounded_mask(px, px, radius)
    flag.putalpha(mask)
    return flag


def _flag_badge(tag: str, px: int, radius: float, dir_key: str = "__auto__") -> Image.Image | None:
    return _cached_flag_badge((tag or "").strip().upper(), int(px), int(round(radius)), dir_key)


def flag_badge(tag: str, px: int, radius: float = 4.3, flags_dir=None) -> Image.Image | None:
    """Public rounded-square flag loader shared by the charts.

    This is the same cached loader used by the page-3 enamel pins.  Page 1
    composes the returned RGBA square into its own smaller list badge.  A
    missing file, invalid tag or unreadable PNG returns ``None``.  The cached
    image is shared: callers must treat it as read-only and paste/composite it
    onto their own canvas instead of modifying it in place.

    ``flags_dir`` overrides the ``eu4overlay/assets/flags`` directory; when
    omitted the normal :data:`FLAGS_DIR` lookup (including ``EU4_FLAGS_DIR``)
    is used.
    """
    if not isinstance(tag, str):
        return None
    try:
        px_i = int(px)
        radius_i = float(radius)
    except (TypeError, ValueError, OverflowError):
        return None
    if px_i <= 0 or radius_i < 0 or not math.isfinite(radius_i):
        return None
    dir_key = "__auto__" if flags_dir is None else str(Path(flags_dir))
    return _flag_badge(tag, px_i, radius_i, dir_key)


def clear_caches() -> None:
    """Clear font / flag / whole-image / static-base caches (honest cold state)."""
    _font.cache_clear()
    _cached_flag_badge.cache_clear()
    _render_world_ranking_cached.cache_clear()
    _reset_static_base_cache()


# --------------------------------------------------------------------------- background
def _make_background(W: int, H: int, U: float, theme: Mapping) -> Image.Image:
    """Soft porcelain-dawn aurora.  Painted at reduced resolution because it is
    made only of very smooth fields, then bicubic-upscaled (big speed-up)."""
    surface = np.array(_rgb(theme.get("surface", "#F8FAFE")), dtype=np.float64)
    top = surface * 0.55 + 255.0 * 0.45
    bottom = surface * 0.80 + np.array([226.0, 238.0, 253.0]) * 0.20
    sw = max(8, min(384, W))
    sh = max(8, int(round(sw * H / float(W))))
    ys = np.linspace(0.0, 1.0, sh)[:, None]
    xs = np.linspace(0.0, 1.0, sw)[None, :]
    col = top[None, :] * (1.0 - ys) + bottom[None, :] * ys
    arr = np.repeat(col[:, None, :], sw, axis=1)

    def blob(cx, cy, rx, ry, color, strength):
        nonlocal arr
        gx = np.exp(-((xs - cx) ** 2) / (2.0 * rx * rx))
        gy = np.exp(-((ys - cy) ** 2) / (2.0 * ry * ry))
        g = gy * gx
        g = (g * strength)[..., None]
        arr = arr * (1.0 - g) + np.array(color, dtype=np.float64)[None, None, :] * g

    blob(0.02, 0.02, 0.30, 0.18, (255, 240, 212), 0.50)
    blob(0.98, 0.06, 0.34, 0.24, (205, 230, 255), 0.58)
    blob(0.02, 0.62, 0.22, 0.34, (228, 228, 255), 0.32)
    blob(0.98, 0.86, 0.30, 0.28, (208, 238, 252), 0.42)
    blob(0.50, 1.02, 0.45, 0.10, (255, 246, 227), 0.34)
    small = Image.fromarray(np.clip(arr + 0.5, 0, 255).astype(np.uint8), "RGB")
    if small.size != (W, H):
        small = small.resize((W, H), Image.Resampling.BICUBIC)
    # +/-1 LSB dither breaks 8-bit banding on the smooth pale field
    rng = np.random.default_rng(20261217)
    out = np.asarray(small).astype(np.int16)
    out = out + rng.integers(-1, 2, (H, W, 1), dtype=np.int16)
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")


# --------------------------------------------------------------------------- gradient text
def _gradient_text_layer(text: str, font, stops, tracking: float = 0.0):
    asc, desc = font.getmetrics()
    pad = 4
    tw = int(math.ceil(_text_extent(font, text, tracking))) + pad * 2
    th = asc + desc + pad * 2
    mask = Image.new("L", (tw, th), 0)
    md = ImageDraw.Draw(mask)
    x = float(pad)
    base = float(pad + asc)
    for ch in text:
        md.text((x, base), ch, font=font, fill=255, anchor="ls")
        x += font.getlength(ch) + tracking
    bbox = mask.getbbox() or (0, 0, tw, th)
    top, bot = bbox[1], bbox[3]
    line = np.arange(th, dtype=np.float64)
    tt = np.clip((line - top) / max(1.0, float(bot - top)), 0.0, 1.0)
    ps = np.array([float(s[0]) for s in stops])
    cs = np.array([_rgb(s[1]) for s in stops], dtype=np.float64)
    arr = np.zeros((th, tw, 4), dtype=np.uint8)
    for ci in range(3):
        arr[:, :, ci] = np.clip(np.interp(tt, ps, cs[:, ci]) + 0.5, 0, 255).astype(np.uint8)[:, None]
    arr[:, :, 3] = np.asarray(mask)
    return Image.fromarray(arr, "RGBA"), mask, pad, asc, tw, th


def _paste_gradient_text(canvas: Image.Image, left: float, baseline: float, text: str, font, stops,
                         tracking: float = 0.0, shadow=None) -> float:
    layer, mask, pad, asc, tw, th = _gradient_text_layer(text, font, stops, tracking)
    px = int(round(left - pad))
    py = int(round(baseline - asc - pad))
    if shadow:
        scol, dx, dy, blur = shadow
        sh = Image.new("RGBA", (tw, th), _rgba(scol, 0))
        sh.putalpha(mask)
        if blur > 0.05:
            sh = sh.filter(ImageFilter.GaussianBlur(float(blur)))
        canvas.paste(sh, (int(round(px + dx)), int(round(py + dy))), sh)
    canvas.paste(layer, (px, py), layer)
    return left + _text_extent(font, text, tracking)


# --------------------------------------------------------------------------- compass ornament
def _draw_compass(canvas: Image.Image, draw: ImageDraw.ImageDraw, cx: float, cy: float, R: float,
                  U: float) -> None:
    # low dark rim shadow for depth
    draw.ellipse([cx - R - 0.5 * U, cy - R + 0.9 * U, cx + R + 0.5 * U, cy + R + 2.2 * U], fill=(3, 9, 24))
    _grad_round_rect(
        canvas, cx - R - 0.8 * U, cy - R - 0.8 * U, cx + R + 0.8 * U, cy + R + 0.8 * U, R + 0.8 * U,
        [(0.0, "#FFF8DD"), (0.22, "#FFE8A6"), (0.45, "#F1C264"), (0.64, "#C58F38"),
         (0.82, "#7C5219"), (0.93, "#936623"), (1.0, "#E1B45B")],
    )
    inner_r = R - 2.25 * U
    _grad_round_rect(
        canvas, cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r, inner_r,
        [(0.0, "#1D376B"), (0.35, "#12264F"), (0.75, "#0B1B3D"), (1.0, "#07112A")],
    )
    # hour ticks inside the navy face
    for i in range(24):
        ang = math.radians(i * 15.0)
        major = i % 6 == 0
        r1 = inner_r - (2.0 if major else 1.5) * U
        r2 = inner_r - 0.5 * U
        col = (245, 219, 160) if major else (150, 171, 207)
        draw.line(
            [(cx + math.cos(ang) * r1, cy + math.sin(ang) * r1),
             (cx + math.cos(ang) * r2, cy + math.sin(ang) * r2)],
            fill=col, width=max(1, int(round((0.62 if major else 0.46) * U))),
        )

    def facet(tip_deg: float, length: float, halfw: float, light, dark):
        a = math.radians(tip_deg)
        tip = (cx + math.cos(a) * length, cy + math.sin(a) * length)
        midr = length * 0.30
        left = (cx + math.cos(a) * midr - math.sin(a) * halfw, cy + math.sin(a) * midr + math.cos(a) * halfw)
        right = (cx + math.cos(a) * midr + math.sin(a) * halfw, cy + math.sin(a) * midr - math.cos(a) * halfw)
        left_light = (left[0] + left[1]) <= (right[0] + right[1])
        draw.polygon([(cx, cy), left, tip], fill=light if left_light else dark)
        draw.polygon([(cx, cy), tip, right], fill=dark if left_light else light)

    L = R - 4.1 * U
    for deg in (45, 135, 225, 315):
        facet(deg, L * 0.64, L * 0.64 * 0.20, "#F0D188", "#A8752A")
    for deg in (-90, 0, 90, 180):
        facet(deg, L, L * 0.255, "#FFF0B8", "#D29A3E")
    # hub
    hub = max(1.0, 2.6 * U)
    draw.ellipse([cx - hub, cy - hub, cx + hub, cy + hub], fill="#F7D275", outline="#6C4715", width=max(1, int(round(0.5 * U))))
    draw.ellipse([cx - 1.55 * U, cy - 1.55 * U, cx + 1.55 * U, cy + 1.55 * U], fill="#FFE8A1")
    draw.ellipse([cx - 1.05 * U, cy - 1.25 * U, cx + 0.25 * U, cy + 0.05 * U], fill="#FFFEF4")
    # metallic rim speculars
    box = [cx - (R - 0.7 * U), cy - (R - 0.7 * U), cx + (R - 0.7 * U), cy + (R - 0.7 * U)]
    draw.arc(box, 197, 262, fill="#FFF7DC", width=max(1, int(round(1.05 * U))))
    draw.arc(box, 22, 102, fill="#6B4A1D", width=max(1, int(round(0.8 * U))))
    # welcome sparkle on the ring (north-east)
    _draw_sparkle(draw, cx + R * 0.80, cy - R * 0.95, 2.85 * U, (255, 247, 222), 245, inner=0.15)


# --------------------------------------------------------------------------- static base cache (OPT-10)
# The first paint stages -- background, header shadow, lacquer band/title,
# rail shadows, plates and tracks -- depend only on layout, theme and each
# row's rank / palette / row_top.  They never read values, frac, tag, name,
# scope or flags_dir.  That composited RGB canvas is memoised in a bounded LRU
# (one entry).  paint() always draws the dynamic stages on a `.copy()`; the
# cached object is never handed out or mutated.  Single-thread renderer: like
# the rest of _Painter, cache access belongs on the Tk/main render thread.
_STATIC_BASE_CACHE_VERSION = "static-base-v1"
_STATIC_BASE_CACHE_MAXSIZE = 1
_static_base_cache: "OrderedDict[tuple, Image.Image]" = OrderedDict()
_static_base_hits = 0
_static_base_misses = 0
_static_base_evictions = 0


def _header_shadow_strip_height(H: int, U: float) -> int:
    """Height of the top strip whose blur equals the full-canvas header shadow."""
    sigma = 3.0 * U
    shape_bottom = (HEADER_BOX[3] + 3.2) * U
    return min(int(H), int(math.ceil(shape_bottom + 7.0 * sigma)) + 8)


def _paint_header_shadow(canvas: Image.Image, U: float, W: int, H: int) -> None:
    """Blur only the top strip (OPT-10c); byte-identical to the legacy full layer."""
    sigma = 3.0 * U
    strip_h = _header_shadow_strip_height(H, U)
    pre = Image.new("RGBA", (W, strip_h), (0, 0, 0, 0))
    ImageDraw.Draw(pre).rounded_rectangle(
        [HEADER_BOX[0] * U, (HEADER_BOX[1] + 3.2) * U, HEADER_BOX[2] * U, (HEADER_BOX[3] + 3.2) * U],
        radius=15.0 * U, fill=(16, 34, 78, 82),
    )
    pre = pre.filter(ImageFilter.GaussianBlur(sigma))
    canvas.paste(pre, (0, 0), pre)


def _palette_base_atom(pal) -> tuple:
    """Palette identity used by the static base key (rank is also in the key)."""
    return (str(pal.get("name") or ""), pal.get("hue"), pal.get("sheen"), pal.get("sat"))


def _static_base_hook_stamp() -> tuple:
    """Live identities of the helpers that paint the static stages.

    The base memo deliberately lives across new values, but a test (or tool)
    that swaps an internal static painter, e.g. mock.patch.object(wc,
    "_make_background", ...) or wc._Painter._draw_header, must not silently
    receive a stale pre-patch base.  Function objects are hashable and keep
    their own identity alive; this is not a view/model identity key.
    """
    return (
        _make_background, _grad_round_rect, _gradient_image, _rounded_mask,
        _draw_compass, _draw_sparkle, _paste_gradient_text, _gradient_text_layer,
        _font, _text_extent, _star_polygon, _palette_for, _rgb, _rgba,
        _header_shadow_strip_height, _paint_header_shadow,
        _Painter._draw_header, _Painter._draw_subtitle, _Painter._tracked,
        _Painter._draw_plate, _Painter._draw_track,
    )


def _static_base_key(p) -> tuple:
    """Content/layout key for the static base; deliberately excludes data."""
    return (
        _STATIC_BASE_CACHE_VERSION,
        _static_base_hook_stamp(),
        int(p.width), int(p.S), int(p.Wd), int(p.Hd), float(p.base_h),
        bool(p.show_header), float(p.rows_top),
        _theme_key(p.theme), len(p.items),
        tuple((int(it["rank"]), _palette_base_atom(it["pal"]), float(it["row_top"])) for it in p.items),
    )


def _build_static_base(p) -> Image.Image:
    """Paint the static base stages on p.canvas and return that RGB canvas."""
    U = p.U
    W, H = p.Wd, p.Hd
    p.canvas = _make_background(W, H, U, p.theme)
    c = p.canvas
    p.d = ImageDraw.Draw(c)

    if p.show_header:
        # Soft shadow under the lacquer band (OPT-10c): blur only the top
        # strip with 7*sigma of empty padding below the shadow shape.  The
        # untouched remainder is zero-alpha in the legacy full-canvas layer
        # too; _header_shadow_strip_height clamps to H for tiny canvases.
        _paint_header_shadow(c, U, W, H)
        # Midnight star-chart band, compass, gradient title and subtitle.
        p._draw_header()

    # Soft shadows of the porcelain-glass rails.
    ps = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(ps)
    for it in p.items:
        top = it["row_top"] * U
        sd.rounded_rectangle(
            [ROW_X * U + 0.4 * U, top + 2.05 * U, (ROW_X + ROW_W) * U - 0.4 * U, top + (PLATE_H + 2.05) * U],
            radius=13.2 * U, fill=(25, 51, 104, 42),
        )
    ps = ps.filter(ImageFilter.GaussianBlur(2.35 * U))
    c.paste(ps, (0, 0), ps)

    # Porcelain rails and their recessed tracks.
    for it in p.items:
        p._draw_plate(it)
    for it in p.items:
        p._draw_track(it)
    return c


def _static_base_cache_acquire(p) -> Image.Image:
    """Return the pristine cached base for p's static inputs, building it on miss."""
    global _static_base_hits, _static_base_misses, _static_base_evictions
    key = _static_base_key(p)
    base = _static_base_cache.get(key)
    if base is not None:
        _static_base_cache.move_to_end(key)
        _static_base_hits += 1
        return base
    _static_base_misses += 1
    base = _build_static_base(p)
    if _STATIC_BASE_CACHE_MAXSIZE > 0:
        if key in _static_base_cache:
            del _static_base_cache[key]
        while len(_static_base_cache) >= _STATIC_BASE_CACHE_MAXSIZE:
            _static_base_cache.popitem(last=False)
            _static_base_evictions += 1
        _static_base_cache[key] = base
    return base


def _static_base_cache_info():
    """Internal stats mirroring functools.cache_info() field names (for tests/diagnostics)."""
    return SimpleNamespace(
        hits=_static_base_hits,
        misses=_static_base_misses,
        evictions=_static_base_evictions,
        maxsize=_STATIC_BASE_CACHE_MAXSIZE,
        currsize=len(_static_base_cache),
    )


def _reset_static_base_cache() -> None:
    """Drop the static base memo and reset its counters (called by clear_caches)."""
    global _static_base_hits, _static_base_misses, _static_base_evictions
    _static_base_cache.clear()
    _static_base_hits = 0
    _static_base_misses = 0
    _static_base_evictions = 0


# --------------------------------------------------------------------------- painter
class _Painter:
    def __init__(self, view: Mapping, width: float, theme: Mapping, flags_dir=None,
                 supersample: int = SS, show_header: bool = True):
        rows = [r for r in (view.get("rows") or []) if isinstance(r, Mapping)]
        self.rows = rows
        self.scope = _normalize_world_scope(view.get("scope"))
        self.theme = dict(LIGHT)
        self.theme.update(theme or {})
        self.width = int(max(120, round(width)))
        self.k = self.width / DESIGN_W
        self.S = int(max(1, supersample))
        self.Wd = int(round(self.width * self.S))
        self.U = self.Wd / DESIGN_W
        self.flags_dir_key = "__auto__" if flags_dir is None else str(Path(flags_dir))
        self.show_header = bool(show_header)
        self.rows_top = ROWS_TOP if self.show_header else 6.0
        self.n = len(rows)
        self.base_h = self.rows_top + self.n * ROW_PITCH + FOOTER_H
        self.H_logical = int(round(self.base_h * self.k))
        self.Hd = int(round(self.base_h * self.U))
        self.canvas = Image.new("RGB", (self.Wd, self.Hd), _rgb(self.theme.get("surface", "#F8FAFE")))
        self.d = ImageDraw.Draw(self.canvas)
        self.items: list[dict] = []

    # ---- layout / data ------------------------------------------------
    def _build_items(self) -> None:
        rows = self.rows
        maxv = 1.0
        for r in rows:
            try:
                v = float(r.get("value") or 0)
            except (TypeError, ValueError):
                v = 0.0
            if v > maxv:
                maxv = v
        items = []
        for i, r in enumerate(rows):
            try:
                rank = int(r.get("rank") or i + 1)
            except (TypeError, ValueError):
                rank = i + 1
            if rank <= 0:
                rank = i + 1
            tag = str(r.get("tag") or "").strip().upper()
            name = str(r.get("name") or r.get("label") or tag or "").strip()
            if not name:
                name = tag
            raw_value = r.get("value")
            vnum = 0.0
            try:
                vnum = float(raw_value)
            except (TypeError, ValueError):
                pass
            try:
                frac = float(r.get("frac"))
            except (TypeError, ValueError):
                frac = vnum / maxv if maxv > 0 else 0.0
            frac = max(0.0, min(1.0, frac))
            row_top = self.rows_top + i * ROW_PITCH
            items.append({
                "index": i, "rank": rank, "tag": tag, "tag_display": tag or "—", "name": name,
                "value_text": _format_value(raw_value), "frac": frac, "pal": _palette_for(rank),
                "row_top": row_top, "cy": row_top + PLATE_H / 2.0, "pill_len": frac * BAR_LEN,
            })
        self.items = items

    def _pill_geometry(self, it: Mapping):
        U = self.U
        x0 = BAR_X * U
        cy = it["cy"] * U
        w = max(2.0 * U, it["pill_len"] * U)
        h = PILL_H * U
        ext = PILL_EXT * U
        top = cy + PILL_TOP_OFF * U
        return x0, top, w, h, ext

    def _sparkle_specs(self, it: Mapping):
        U = self.U
        x0, top, w, h, ext = self._pill_geometry(it)
        pal = it["pal"]
        rank = it["rank"]
        tipx = x0 + w
        if rank == 1:
            return [(tipx - 0.9 * U, top + 0.1 * U, 4.5 * U, 250, pal["spark"]),
                    (x0 + w * 0.40, top + 0.9 * U, 1.8 * U, 200, pal["spark"])]
        if rank in (2, 3):
            return [(tipx - 0.9 * U, top + 0.1 * U, 3.3 * U, 245, pal["spark"]),
                    (x0 + w * 0.46, top + 0.65 * U, 1.4 * U, 180, pal["spark"])]
        return [(tipx - 0.8 * U, top + 0.15 * U, 1.85 * U, 225, pal["spark"])]

    # ---- header -------------------------------------------------------
    def _draw_header(self) -> None:
        U, c, d, W, H = self.U, self.canvas, self.d, self.Wd, self.Hd
        x0 = int(round(HEADER_BOX[0] * U))
        y0 = int(round(HEADER_BOX[1] * U))
        x1 = int(round(HEADER_BOX[2] * U))
        y1 = int(round(HEADER_BOX[3] * U))
        bw, bh = x1 - x0, y1 - y0
        radius = 15.0 * U
        # midnight lacquer band -------------------------------------------------
        ys = np.linspace(0.0, 1.0, bh)[:, None]
        xs = np.linspace(0.0, 1.0, bw)[None, :]
        stops = [(0.0, (10, 26, 60)), (0.30, (17, 42, 92)), (0.62, (12, 35, 82)), (1.0, (6, 17, 42))]
        ps = np.array([s[0] for s in stops])
        cs = np.array([_rgb(s[1]) for s in stops], dtype=np.float64)
        arr = np.empty((bh, bw, 3), dtype=np.float64)
        for ch in range(3):
            arr[:, :, ch] = np.interp(ys[:, 0], ps, cs[:, ch])[:, None]

        def glow(cx, cy, rx, ry, color, strength):
            nonlocal arr
            g = np.exp(-(((xs - cx) ** 2) / (2 * rx * rx) + ((ys - cy) ** 2) / (2 * ry * ry)))
            g = (g * strength)[..., None]
            arr = arr * (1.0 - g) + np.array(color, dtype=np.float64)[None, None, :] * g

        glow(0.055, 0.62, 0.085, 0.52, (255, 186, 94), 0.46)   # sunrise behind the compass
        glow(0.865, 0.00, 0.20, 0.55, (56, 150, 255), 0.42)    # cobalt nebula, right
        glow(0.60, 1.05, 0.32, 0.40, (120, 86, 210), 0.22)     # violet dust
        glow(0.30, 0.00, 0.25, 0.30, (60, 110, 210), 0.20)
        band = Image.fromarray(np.clip(arr + 0.5, 0, 255).astype(np.uint8), "RGB").convert("RGBA")
        mask = _rounded_mask(bw, bh, radius)
        c.paste(band, (x0, y0), mask)

        # engraved star chart on the band --------------------------------------
        art = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        ad = ImageDraw.Draw(art)

        def LA(gx, gy):
            return (gx * U - x0, gy * U - y0)

        ccx, ccy = LA(86.0, 30.0)
        for rr, aa, ww in ((34.0, 27, 0.55), (47.0, 22, 0.55), (61.0, 17, 0.60), (77.0, 12, 0.55)):
            ad.ellipse([ccx - rr * U, ccy - rr * U, ccx + rr * U, ccy + rr * U],
                       outline=(176, 205, 255, aa), width=max(1, int(round(ww * U))))
        for deg in range(-90, 61, 6):
            rad = math.radians(deg)
            r1, r2 = 52.0, 55.6
            ad.line([(ccx + math.cos(rad) * r1 * U, ccy + math.sin(rad) * r1 * U),
                     (ccx + math.cos(rad) * r2 * U, ccy + math.sin(rad) * r2 * U)],
                    fill=(236, 207, 148, 54), width=max(1, int(round(0.5 * U))))
        ad.arc([ccx - 25 * U, ccy - 25 * U, ccx + 25 * U, ccy + 25 * U], 205, 330,
               fill=(244, 205, 124, 125), width=max(1, int(round(1.0 * U))))

        gold_star = (255, 228, 164)
        pale_star = (218, 235, 255)
        for pts, a in (
            ([(283, 16), (298, 36), (313, 20)], 24),
            ([(362, 14), (378, 35), (394, 18), (412, 40)], 26),
            ([(430, 22), (462, 34), (478, 17)], 30),
        ):
            for (pa, pb) in zip(pts, pts[1:]):
                ad.line([LA(*pa), LA(*pb)], fill=(185, 212, 255, a), width=max(1, int(round(0.45 * U))))
        stars = [
            (283, 16, 2.2, 180, gold_star), (298, 36, 1.15, 120, pale_star), (313, 20, 1.45, 140, pale_star),
            (328, 43, 1.9, 160, gold_star), (345, 26, 1.05, 95, pale_star), (362, 14, 1.65, 150, pale_star),
            (378, 35, 2.3, 180, gold_star), (394, 18, 1.15, 105, pale_star), (412, 40, 1.5, 135, pale_star),
            (430, 22, 2.7, 200, gold_star), (446, 11, 1.1, 95, pale_star), (462, 34, 1.8, 150, pale_star),
            (478, 17, 1.3, 120, gold_star), (493, 41, 1.35, 105, pale_star), (502, 22, 1.0, 85, pale_star),
            (270, 44, 1.2, 95, pale_star), (508, 10, 0.9, 70, pale_star),
        ]
        for gx, gy, rr, aa, col in stars:
            lx, ly = LA(gx, gy)
            if rr >= 1.55:
                ad.ellipse([lx - rr * 0.9 * U, ly - rr * 0.9 * U, lx + rr * 0.9 * U, ly + rr * 0.9 * U],
                           fill=_rgba(col, int(aa * 0.22)))
                ad.polygon(_star_polygon(lx, ly, rr * U, inner=0.17), fill=_rgba(col, aa))
            else:
                ad.ellipse([lx - rr * 0.62 * U, ly - rr * 0.62 * U, lx + rr * 0.62 * U, ly + rr * 0.62 * U],
                           fill=_rgba(col, aa))
        # tiny shooting-star tail near the right nebula
        ad.line([LA(447, 7.5), LA(470, 11.5)], fill=(255, 232, 180, 46), width=max(1, int(round(0.55 * U))))
        art.putalpha(ImageChops.multiply(art.getchannel("A"), mask))
        c.paste(art, (x0, y0), art)

        # band border / bevel ---------------------------------------------------
        d.rounded_rectangle([x0, y0, x1 - 1, y1 - 1], radius=radius, outline=(233, 202, 137),
                            width=max(1, int(round(0.8 * U))))
        d.rounded_rectangle([x0 + U, y0 + U, x1 - 1 - U, y1 - 1 - U], radius=max(1.0, radius - U),
                            outline=(75, 95, 134), width=max(1, int(round(0.4 * U))))
        d.line([(x0 + radius * 1.1, y0 + 1.25 * U), (x1 - radius * 1.1, y0 + 1.25 * U)],
               fill=(126, 148, 191), width=max(1, int(round(0.5 * U))))

        # compass ----------------------------------------------------------------
        _draw_compass(c, d, 34.5 * U, 29.5 * U, 13.6 * U, U)

        # title -----------------------------------------------------------------
        f_title = _font("title", 16.9 * U)
        _paste_gradient_text(
            c, 62.0 * U, 29.3 * U, "WORLD POWER INDEX", f_title,
            [(0.0, "#FFFAE6"), (0.28, "#FFEDB2"), (0.55, "#F4CE78"), (0.78, "#DDA74A"),
             (0.92, "#C88E33"), (1.0, "#F1C875")],
            tracking=1.30 * U, shadow=((4, 10, 26), 0.55 * U, 1.02 * U, 1.25 * U),
        )

        # bilingual subtitle ------------------------------------------------------
        self._draw_subtitle(62.4 * U, 42.0 * U)

        # divider ----------------------------------------------------------------
        dw, dh = int(round(7 * U)), int(round(32 * U))
        div = Image.new("RGBA", (dw, dh), (255, 222, 160, 0))
        dd = ImageDraw.Draw(div)
        dcx = dw / 2.0
        for i in range(dh):
            a = int(150 * math.sin(math.pi * (i + 0.5) / dh) ** 1.3)
            dd.line([(dcx, i), (dcx, i + 1)], fill=(255, 222, 160, a), width=max(1, int(round(0.62 * U))))
        dcy = dh / 2.0
        rh = 1.55 * U
        dd.polygon([(dcx, dcy - rh), (dcx + rh * 0.62, dcy), (dcx, dcy + rh), (dcx - rh * 0.62, dcy)],
                   fill=(255, 236, 190, 220))
        c.paste(div, (int(round(508.5 * U - dw / 2)), int(round(15 * U))), div)

        # TOP / 10 badge ------------------------------------------------------------
        bx = 558.0 * U
        f_top = _font("sub", 7.1 * U)
        top_txt = "TOP"
        top_tr = 1.85 * U
        tw = _text_extent(f_top, top_txt, top_tr)
        self._tracked(bx - tw / 2.0, 20.5 * U, top_txt, f_top, (240, 214, 148), top_tr,
                      shadow=((3, 9, 24), 0.4 * U, 0.7 * U))
        for side in (-1, 1):
            _draw_sparkle(d, bx + side * (tw / 2.0 + 5.7 * U), 17.4 * U, 1.35 * U, (244, 216, 152), 235, inner=0.2)
        f_ten = _font("title", 25.4 * U)
        w10 = _text_extent(f_ten, "10")
        _paste_gradient_text(
            c, bx - w10 / 2.0, 45.9 * U, "10", f_ten,
            [(0.0, "#FFFBEA"), (0.24, "#FFF0BC"), (0.50, "#F6D479"), (0.72, "#DEAA4A"),
             (0.90, "#B98230"), (1.0, "#EEC271")],
            tracking=0.0, shadow=((2, 8, 22), 0.9 * U, 1.5 * U, 1.7 * U),
        )

    def _draw_subtitle(self, x: float, baseline: float) -> None:
        U, d = self.U, self.d
        segs = [
            ("世界兵力排行", _font("cn", 8.95 * U), (222, 200, 148), 0.72 * U),
            ("  ·  ", _font("sub", 7.7 * U), (150, 174, 214), 0.20 * U),
            ("S(X) STRENGTH RANKING", _font("sub", 7.7 * U), (175, 200, 240), 1.12 * U),
        ]
        for text, font, color, tr in segs:
            for ch in text:
                d.text((x + 0.4 * U, baseline + 0.65 * U), ch, font=font, fill=(5, 14, 36), anchor="ls")
                d.text((x, baseline), ch, font=font, fill=color, anchor="ls")
                x += font.getlength(ch) + tr

    def _tracked(self, x: float, baseline: float, text: str, font, color, tracking: float = 0.0,
                 shadow=None) -> float:
        d = self.d
        if shadow:
            scol, sx, sy = shadow
            for ch in text:
                d.text((x + sx, baseline + sy), ch, font=font, fill=scol, anchor="ls")
                x += font.getlength(ch) + tracking
            x -= _text_extent(font, text, tracking) + tracking
        for ch in text:
            d.text((x, baseline), ch, font=font, fill=color, anchor="ls")
            x += font.getlength(ch) + tracking
        return x

    # ---- plates / tracks ------------------------------------------------
    def _draw_plate(self, it: Mapping) -> None:
        U, c, d = self.U, self.canvas, self.d
        pal = it["pal"]
        top = it["row_top"] * U
        bot = (it["row_top"] + PLATE_H) * U
        left = ROW_X * U
        right = (ROW_X + ROW_W) * U
        r = 13.2 * U
        _grad_round_rect(c, left, top, right, bot, r, pal["plate_stops"], 255)
        d.rounded_rectangle([left, top, right - 1, bot - 1], radius=r, outline=pal["plate_edge"],
                            width=max(1, int(round(0.85 * U))))
        ins = 1.15 * U
        d.rounded_rectangle([left + ins, top + ins, right - 1 - ins, bot - 1 - ins],
                            radius=max(1.0, r - ins), outline=pal["plate_inner"],
                            width=max(1, int(round(0.42 * U))))
        # crisp top glass glint
        d.line([(left + r * 0.95, top + 1.75 * U), (right - r * 1.3, top + 1.75 * U)],
               fill=pal["plate_highlight"], width=max(1, int(round(0.48 * U))))

    def _draw_track(self, it: Mapping) -> None:
        U, c, d = self.U, self.canvas, self.d
        pal = it["pal"]
        cy = it["cy"] * U
        x0 = BAR_X * U
        x1 = (BAR_X + BAR_LEN) * U
        top = cy - (TRACK_H / 2.0) * U
        h = TRACK_H * U
        r = h / 2.0
        _grad_round_rect(c, x0, top, x1, top + h, r, pal["track_stops"], 255)
        d.rounded_rectangle([x0, top, x1 - 1, top + h - 1], radius=r, outline=pal["track_edge"],
                            width=max(1, int(round(0.7 * U))))
        # recessed upper lip + polished lower lip
        d.line([(x0 + r, top + 0.95 * U), (x1 - r, top + 0.95 * U)], fill=pal["track_inner"],
               width=max(1, int(round(0.72 * U))))
        d.line([(x0 + r, top + h - 1.15 * U), (x1 - r, top + h - 1.15 * U)], fill=(255, 255, 255),
               width=max(1, int(round(0.62 * U))))
        # scale ticks at 25 / 50 / 75 / 100 %
        for f in (0.25, 0.50, 0.75, 1.0):
            tx = x0 + (x1 - x0) * f
            if f >= 1.0:
                tx = x1 - 1.05 * U
            d.rounded_rectangle([tx - 0.42 * U, top + 5.5 * U, tx + 0.42 * U, top + h - 5.5 * U],
                                radius=0.42 * U, fill=pal["track_tick"])

    # ---- light layers ----------------------------------------------------
    def _paint_halo(self, layer: Image.Image) -> None:
        U, ld = self.U, ImageDraw.Draw(layer)
        for it in self.items:
            pal = it["pal"]
            cy = it["cy"] * U
            glow = _rgb(pal["glow"])
            # aura ring around the top-3 podium rails (transparent centre)
            pa = int(pal.get("halo_plate_alpha", 0) or 0)
            if pa > 0:
                rtop = it["row_top"] * U
                ld.rounded_rectangle([ROW_X * U - 0.5 * U, rtop + 0.2 * U, (ROW_X + ROW_W) * U + 0.5 * U,
                                      rtop + (PLATE_H + 1.5) * U], radius=14.4 * U, fill=glow + (pa,))
                ld.rounded_rectangle([ROW_X * U + 0.35 * U, rtop + 0.9 * U, (ROW_X + ROW_W) * U - 0.35 * U,
                                      rtop + (PLATE_H + 0.8) * U], radius=13.6 * U, fill=glow + (0,))
            x0, top, w, h, ext = self._pill_geometry(it)
            ld.rounded_rectangle([x0 - 0.9 * U, top - 0.5 * U, x0 + w + 0.9 * U, top + h + ext + 1.4 * U],
                                 radius=h / 2.0 + 0.9 * U, fill=glow + (int(pal["halo_pill_alpha"]),))
            cx = COIN_CX * U
            R = COIN_R * U
            ld.ellipse([cx - R - 2.2 * U, cy - R - 2.2 * U, cx + R + 2.2 * U, cy + R + 2.2 * U],
                       fill=glow + (int(pal["halo_coin_alpha"]),))
            fcx = FLAG_CX * U
            half = FLAG_FRAME * U / 2.0 + 1.3 * U
            ld.rounded_rectangle([fcx - half, cy - half, fcx + half, cy + half], radius=9.4 * U,
                                 fill=glow + (int(pal["halo_flag_alpha"]),))
            for sx, sy, sr, sa, scol in self._sparkle_specs(it):
                ld.ellipse([sx - sr * 1.05, sy - sr * 1.05, sx + sr * 1.05, sy + sr * 1.05],
                           fill=_rgba(scol, 120))

    def _paint_shadows(self, layer: Image.Image) -> None:
        U, ld = self.U, ImageDraw.Draw(layer)
        for it in self.items:
            cy = it["cy"] * U
            cx = COIN_CX * U
            R = COIN_R * U
            ld.ellipse([cx - R + 0.1 * U, cy - R + 1.55 * U, cx + R + 0.7 * U, cy + R + 1.85 * U],
                       fill=(16, 34, 70, 80))
            fcx = FLAG_CX * U
            half = FLAG_FRAME * U / 2.0
            ld.rounded_rectangle([fcx - half + 0.5 * U, cy - half + 1.7 * U, fcx + half + 0.5 * U, cy + half + 1.7 * U],
                                 radius=8.2 * U, fill=(16, 34, 70, 88))
            x0, top, w, h, ext = self._pill_geometry(it)
            ld.rounded_rectangle([x0 - 0.15 * U, top + 1.95 * U, x0 + w + 0.15 * U, top + h + ext + 1.95 * U],
                                 radius=min(h / 2.0, w / 2.0), fill=(12, 28, 62, 62))

    # ---- objects -----------------------------------------------------------
    def _draw_coin(self, it: Mapping) -> None:
        U, c, d, pal = self.U, self.canvas, self.d, it["pal"]
        cx, cy, R = COIN_CX * U, it["cy"] * U, COIN_R * U
        _grad_round_rect(c, cx - R, cy - R, cx + R, cy + R, R, pal["coin_outer"], 255)
        fr = R - 2.15 * U
        _grad_round_rect(c, cx - fr, cy - fr, cx + fr, cy + fr, fr, pal["coin_face"], 255)
        d.ellipse([cx - fr - 0.2 * U, cy - fr - 0.2 * U, cx + fr + 0.2 * U, cy + fr + 0.2 * U],
                  outline=pal["coin_rim"], width=max(1, int(round(0.55 * U))))
        # inner face gloss crescent (top-left)
        d.arc([cx - fr + 1.05 * U, cy - fr + 1.05 * U, cx + fr - 1.05 * U, cy + fr - 1.05 * U], 201, 256,
              fill=pal["coin_glint"], width=max(1, int(round(0.75 * U))))
        # ring speculars
        ring = [cx - R + 0.8 * U, cy - R + 0.8 * U, cx + R - 0.8 * U, cy + R - 0.8 * U]
        d.arc(ring, 197, 262, fill=pal["coin_ring_hi"], width=max(1, int(round(1.05 * U))))
        d.arc(ring, 22, 102, fill=pal["coin_ring_lo"], width=max(1, int(round(0.85 * U))))
        ang = math.radians(228)
        gr = R - 0.88 * U
        gx, gy = cx + math.cos(ang) * gr, cy + math.sin(ang) * gr
        d.ellipse([gx - 0.75 * U, gy - 0.75 * U, gx + 0.75 * U, gy + 0.75 * U], fill=pal["coin_glint"])
        # numeral
        text = str(it["rank"])
        size = (15.0 if len(text) <= 1 else 12.4) * U
        font = _font("num", size)
        maxw = fr * 1.64
        while font.getlength(text) > maxw and size > 5 * U:
            size *= 0.92
            font = _font("num", size)
        base = _center_baseline(font, cy + 0.22 * U)
        tx = cx - font.getlength(text) / 2.0
        if pal.get("coin_face_light"):
            d.text((tx + 0.34 * U, base + 0.42 * U), text, font=font, fill=pal["coin_engrave_hi"], anchor="ls")
            d.text((tx, base), text, font=font, fill=pal["coin_text"], anchor="ls")
        else:
            d.text((tx + 0.32 * U, base + 0.50 * U), text, font=font, fill=pal.get("coin_text_shadow", "#081633"),
                   anchor="ls")
            d.text((tx, base), text, font=font, fill=pal["coin_text"], anchor="ls")

    def _flag_gloss(self, x: float, y: float, fs: float, radius: float, strength: float) -> None:
        U, c = self.U, self.canvas
        iw = max(2, int(round(fs)))
        ih = iw
        ov = Image.new("RGBA", (iw, ih), (255, 255, 255, 0))
        od = ImageDraw.Draw(ov)
        od.polygon([(0, 0), (iw, 0), (iw, ih * 0.13), (0, ih * 0.34)], fill=(255, 255, 255, int(64 * strength)))
        od.polygon([(iw * 0.60, 0), (iw * 0.73, 0), (iw * 0.37, ih), (iw * 0.24, ih)], fill=(255, 255, 255, int(40 * strength)))
        ov = ov.filter(ImageFilter.GaussianBlur(max(0.35, 0.55 * U)))
        m = _rounded_mask(iw, ih, radius)
        ov.putalpha(ImageChops.multiply(ov.getchannel("A"), m))
        c.paste(ov, (int(round(x)), int(round(y))), ov)

    def _draw_flag_pin(self, it: Mapping) -> None:
        U, c, d, pal = self.U, self.canvas, self.d, it["pal"]
        cx, cy = FLAG_CX * U, it["cy"] * U
        fs = FLAG_SIZE * U
        fw = FLAG_FRAME * U
        fx0, fy0 = cx - fs / 2.0, cy - fs / 2.0
        fx1, fy1 = fx0 + fs, fy0 + fs
        bx0, by0, bx1, by1 = cx - fw / 2.0, cy - fw / 2.0, cx + fw / 2.0, cy + fw / 2.0
        br = 8.2 * U
        _grad_round_rect(c, bx0, by0, bx1, by1, br, pal["bezel_stops"], 255)
        d.rounded_rectangle([bx0, by0, bx1 - 1, by1 - 1], radius=br, outline=pal["bezel_edge"],
                            width=max(1, int(round(0.55 * U))))
        # bezel speculars (top edge + upper-left corner)
        d.line([(bx0 + br * 0.95, by0 + 0.82 * U), (bx1 - br * 0.95, by0 + 0.82 * U)],
               fill=pal["bezel_highlight"], width=max(1, int(round(0.62 * U))))
        d.arc([bx0 + 0.75 * U, by0 + 0.75 * U, bx0 + br * 2.0 + 0.75 * U, by0 + br * 2.0 + 0.75 * U], 180, 268,
              fill=pal["bezel_highlight"], width=max(1, int(round(0.6 * U))))
        # recessed enamel seat
        ins = 1.55 * U
        d.rounded_rectangle([fx0 - ins, fy0 - ins, fx1 + ins - 1, fy1 + ins - 1], radius=6.4 * U,
                            fill=pal["bezel_recess"])
        flag = _flag_badge(it["tag"], int(round(fs)), 4.3 * U, self.flags_dir_key)
        f_r = 4.3 * U
        if flag is not None:
            c.paste(flag, (int(round(fx0)), int(round(fy0))), flag)
            self._flag_gloss(fx0, fy0, fs, f_r, 1.0)
        else:
            # graceful fallback: lacquer colour tile + big rank numeral + tiny star
            _grad_round_rect(c, fx0, fy0, fx1, fy1, f_r,
                             [(0.0, pal["fallback_top"]), (0.55, _mix(pal["fallback_top"], pal["fallback_bottom"], 0.55)),
                              (1.0, pal["fallback_bottom"])], 255)
            self._flag_gloss(fx0, fy0, fs, f_r, 0.82)
            text = str(it["rank"])
            size = (11.2 if len(text) <= 1 else 9.4) * U
            ff = _font("num", size)
            while ff.getlength(text) > fs * 0.74 and size > 4 * U:
                size *= 0.92
                ff = _font("num", size)
            d.text((cx + 0.35 * U, cy + 0.6 * U), text, font=ff, fill=(4, 12, 28), anchor="mm")
            d.text((cx, cy + 0.1 * U), text, font=ff, fill=(255, 250, 236), anchor="mm")
            _draw_sparkle(d, cx + fs * 0.31, cy - fs * 0.32, fs * 0.115, (255, 244, 210), 230, inner=0.18)
            d.rounded_rectangle([fx0, fy0, fx1 - 1, fy1 - 1], radius=f_r, outline=pal["bezel_highlight"],
                                width=max(1, int(round(0.42 * U))))

    def _draw_pill(self, it: Mapping) -> None:
        U, c, d, pal = self.U, self.canvas, self.d, it["pal"]
        x0, top, w, h, ext = self._pill_geometry(it)
        r = min(h / 2.0, w / 2.0)
        # extruded side wall
        _grad_round_rect(c, x0, top + ext, x0 + w, top + ext + h, r, pal["ext_stops"], 255)
        # main liquid-metal body
        _grad_round_rect(c, x0, top, x0 + w, top + h, r, pal["bar_stops"], 255)
        # glass sheen overlay (clipped to capsule)
        iw, ih = max(2, int(round(w))), max(2, int(round(h)))
        m = _rounded_mask(iw, ih, r)
        ov = Image.new("RGBA", (iw, ih), (255, 255, 255, 0))
        od = ImageDraw.Draw(ov)
        # top gloss ribbon
        gx0 = r * 0.92
        gx1 = min(w - r * 0.95, w * 0.74)
        if gx1 - gx0 > 2.5 * U:
            gh = h * 0.205
            od.rounded_rectangle([gx0, h * 0.155, gx1, h * 0.155 + gh], radius=gh / 2.0, fill=(255, 255, 255, 152))
        # thin secondary streak
        sx0 = r * 1.25
        sx1 = min(w - r * 1.15, w * 0.90)
        if sx1 - sx0 > 2.5 * U:
            sh = h * 0.06
            od.rounded_rectangle([sx0, h * 0.315, sx1, h * 0.315 + sh], radius=sh / 2.0, fill=(255, 255, 255, 86))
        # third, cool chrome streak just below the midline (liquid-metal horizon)
        cx0 = r * 1.55
        cx1 = min(w - r * 1.25, w * 0.80)
        if cx1 - cx0 > 2.5 * U:
            chh = h * 0.038
            od.rounded_rectangle([cx0, h * 0.545, cx1, h * 0.545 + chh], radius=chh / 2.0, fill=(255, 255, 255, 62))
        # diagonal glass refraction band on longer capsules
        if w > 2.25 * h:
            xb = w * 0.61
            od.polygon([(xb, 0), (xb + 0.11 * h, 0), (xb + 0.11 * h - 0.26 * h, h), (xb - 0.26 * h, h)],
                       fill=(255, 255, 255, 44))
        # luminous liquid roll near the tip: a soft bloom + a crisp crescent
        if w > 4.4 * r:
            od.ellipse([w - r * 2.10, h * 0.13, w - r * 0.92, h * 0.68], fill=(255, 255, 255, 84))
            od.arc([w - r * 2.00, h * 0.115, w - r * 0.32, h * 0.92], 194, 288, fill=(255, 255, 255, 168),
                   width=max(1, int(round(h * 0.085))))
        # right-tip vertical specular sliver
        if w > 3.5 * U:
            od.rounded_rectangle([w - r * 0.62, h * 0.34, w - r * 0.30, h * 0.72], radius=r * 0.16,
                                 fill=(255, 255, 255, 118))
        ov = ov.filter(ImageFilter.GaussianBlur(max(0.4, 0.62 * U)))
        ov.putalpha(ImageChops.multiply(ov.getchannel("A"), m))
        c.paste(ov, (int(round(x0)), int(round(top))), ov)
        # inner rim light along the top face edges
        d.rounded_rectangle([x0 + 0.42 * U, top + 0.42 * U, x0 + w - 0.42 * U, top + h - 0.42 * U],
                            radius=max(1.0, r - 0.42 * U), outline=pal["rim_light"],
                            width=max(1, int(round(0.58 * U))))

    # ---- row typography ------------------------------------------------------
    def _fit_font(self, kind: str, base_size: float, text: str, max_width: float, tracking: float = 0.0,
                  min_size: float = 8.0, step: float = 0.16):
        size = float(base_size)
        while True:
            font = _font(kind, size * self.U)
            w = _text_extent(font, text, tracking)
            if w <= max_width or size <= min_size:
                return font, size, w
            size = max(min_size, size - step)

    def _draw_row_text(self, it: Mapping) -> None:
        U, d, pal = self.U, self.d, it["pal"]
        cy = it["cy"] * U
        tag = it["tag_display"]
        tag_tr = 0.34 * U
        tag_max = 40.0 * U
        f_tag = _font("tag", TAG_SIZE * U)
        if _text_extent(f_tag, tag, tag_tr) > tag_max:
            f_tag, _sz, _w = self._fit_font("tag", TAG_SIZE, tag, tag_max, tag_tr, min_size=7.0)
            tag = _ellipsize(f_tag, tag, tag_max, tag_tr)
        tag_w = _text_extent(f_tag, tag, tag_tr)
        x = LABEL_X * U
        # Tag keeps its established Latin baseline.  Names use the Latin face
        # for English names and the Microsoft YaHei face for Chinese names.
        name_font_base = _font("name", NAME_SIZE * U)
        base = _center_baseline(name_font_base, cy)
        if _has_cjk(it["name"]):
            name_kind = _CN_NAME_KIND
        else:
            name_kind = "name"
        self._tracked(x, base, tag, f_tag, pal["tag"], tag_tr)
        name = it["name"]
        if name and name.upper() != it["tag"].upper():
            nx = x + tag_w + 6.4 * U
            max_w = max(8.0 * U, NAME_RIGHT * U - nx)
            f_name, sz, w = self._fit_font(name_kind, NAME_SIZE, name, max_w, 0.0, min_size=9.0)
            if w > max_w:
                name = _ellipsize(f_name, name, max_w, 0.0)
            name_base = _center_baseline(f_name, cy) if name_kind == _CN_NAME_KIND else base
            d.text((nx, name_base), name, font=f_name, fill=pal["name"], anchor="ls")
        # right-aligned value
        vt = it["value_text"]
        vmax = (VALUE_RIGHT - 529.0) * U
        f_val, sz, w = self._fit_font("value", VALUE_SIZE, vt, vmax, 0.0, min_size=9.6)
        if w > vmax:
            vt = _ellipsize(f_val, vt, vmax, 0.0)
        vb = _center_baseline(f_val, cy + 0.12 * U)
        d.text((VALUE_RIGHT * U, vb), vt, font=f_val, fill=pal["value"], anchor="rs")

    # ---- footer --------------------------------------------------------------
    def _draw_footer(self) -> None:
        """Paint the small grey scope-switch caption at the bottom centre.

        Default scope is the player's own view -> "切换全球"; after switching
        to the worldwide ranking the caption turns into "切回玩家视野".  The
        clickable area is exported by :func:`world_scope_toggle_rect`.
        """
        U = self.U
        text = world_scope_toggle_label(self.scope)
        font = _font(WORLD_TOGGLE_FONT_KIND, max(6, int(round(WORLD_TOGGLE_FONT_PX * U))))
        cx = (DESIGN_W / 2.0) * U
        cy = (self.base_h - FOOTER_H / 2.0) * U
        grey = _rgb(self.theme.get("muted") or "#5F7592")
        self.d.text((cx, cy), text, font=font, fill=grey, anchor="mm")

    # ---- master paint ----------------------------------------------------------
    def paint(self) -> Image.Image:
        U = self.U
        W, H = self.Wd, self.Hd
        self._build_items()
        # Steps 1-5 (background, header shadow, header band, rail shadows,
        # plates, tracks) are layout-only and come from the bounded static
        # base memo.  The cached canvas is immutable by convention: every
        # paint continues on its own copy.
        base = _static_base_cache_acquire(self)
        c = base.copy()
        self.canvas = c
        self.d = ImageDraw.Draw(c)

        # 6) coloured aura (pills / coins / flag pins / sparkles)
        halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        self._paint_halo(halo)
        halo = _blur_rgba(halo, 2.9 * U, normalize=True)
        c.paste(halo, (0, 0), halo)

        # 7) contact shadows for coin / flag pin / capsule
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        self._paint_shadows(sh)
        sh = sh.filter(ImageFilter.GaussianBlur(1.35 * U))
        c.paste(sh, (0, 0), sh)

        # 8) row objects + typography
        for it in self.items:
            self._draw_coin(it)
            self._draw_flag_pin(it)
            self._draw_pill(it)
            for sx, sy, sr, sa, scol in self._sparkle_specs(it):
                _draw_sparkle(self.d, sx, sy, sr, scol, sa)
            self._draw_row_text(it)

        # 9) footer scope-switch caption (small grey "切换全球 / 切回玩家视野")
        self._draw_footer()

        return c.resize((self.width, self.H_logical), Image.Resampling.LANCZOS)


# --------------------------------------------------------------------------- data helpers
def _format_value(value) -> str:
    if value is None or isinstance(value, bool):
        return "—"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(num):
        return "—"
    if abs(num - round(num)) < 1e-9:
        return f"{int(round(num)):,}"
    return f"{num:,.1f}"


# --------------------------------------------------------------------------- empty state
def _render_empty(width: int, theme: Mapping, supersample: int = SS) -> Image.Image:
    base_h = 128.0
    k = width / DESIGN_W
    Wd = int(round(width * supersample))
    U = Wd / DESIGN_W
    H_logical = int(round(base_h * k))
    Hd = int(round(base_h * U))
    c = _make_background(Wd, Hd, U, theme)
    d = ImageDraw.Draw(c)
    d.rounded_rectangle([24 * U, 10 * U, (DESIGN_W - 24) * U, (base_h - 10) * U], radius=18 * U,
                        outline=(211, 223, 240), width=max(1, int(round(0.85 * U))))
    d.rounded_rectangle([25.2 * U, 11.2 * U, (DESIGN_W - 25.2) * U, (base_h - 11.2) * U], radius=17 * U,
                        outline=(255, 255, 255), width=max(1, int(round(0.8 * U))))
    _draw_compass(c, d, 307 * U, 43 * U, 14.0 * U, U)
    f_cn = _font("cn", 13.0 * U)
    d.text((307 * U, 79 * U), "暂无可显示的排行", font=f_cn, fill=(60, 80, 110), anchor="mm")
    f_sub = _font("sub", 7.0 * U)
    sub = "AWAITING THE CELESTIAL LEDGER"
    tr = 1.55 * U
    tw = _text_extent(f_sub, sub, tr)
    x = 307 * U - tw / 2.0
    for ch in sub:
        d.text((x, 98.0 * U), ch, font=f_sub, fill=(126, 148, 180), anchor="ls")
        x += f_sub.getlength(ch) + tr
    for sx, sy, sr, col in ((222, 32, 2.3, (236, 196, 120)), (394, 57, 1.5, (170, 193, 228)),
                            (234, 98, 1.3, (153, 180, 220)), (388, 29, 1.8, (236, 196, 120))):
        _draw_sparkle(d, sx * U, sy * U, sr * U, col, 235)
    return c.resize((width, H_logical), Image.Resampling.LANCZOS)


# --------------------------------------------------------------------------- public API
def _key_atom(value, _depth: int = 0):
    """Hashable, type-tagged representation of one arbitrary cache-key input.

    The whole rendered image is cached, so the key must distinguish every
    value that can change a pixel (including bool vs int, NaN, mappings and
    nested containers).  Objects that cannot be walked fall back to a typed
    ``repr`` (always safe, merely less likely to hit).
    """
    if value is None:
        return ("none",)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int):
        return ("int", value)
    if isinstance(value, float):
        if math.isnan(value):
            return ("float", "nan")
        if math.isinf(value):
            return ("float", "inf" if value > 0 else "-inf")
        return ("float", value)
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, (bytes, bytearray)):
        return ("bytes", bytes(value))
    if _depth >= 8:
        return ("repr", type(value).__name__, repr(value))
    if isinstance(value, Mapping):
        items = [(_key_atom(k, _depth + 1), _key_atom(v, _depth + 1)) for k, v in value.items()]
        items.sort(key=repr)
        return ("map", tuple(items))
    if isinstance(value, (list, tuple)):
        return ("list" if isinstance(value, list) else "tuple",
                tuple(_key_atom(item, _depth + 1) for item in value))
    if isinstance(value, (set, frozenset)):
        items = [_key_atom(item, _depth + 1) for item in value]
        items.sort(key=repr)
        return ("set", tuple(items))
    return ("repr", type(value).__name__, repr(value))


def _theme_key(theme: Mapping):
    items = [(_key_atom(k), _key_atom(v)) for k, v in theme.items()]
    items.sort(key=repr)
    return tuple(items)


def _world_row_key(row: Mapping):
    """Every field of a row mapping, type-tagged; extra keys only cost misses."""
    items = [(_key_atom(k), _key_atom(v)) for k, v in row.items()]
    items.sort(key=repr)
    return tuple(items)


class _WorldRenderInput:
    """Hashable cache handle whose equality is the full picture key.

    ``lru_cache`` compares/hashes this object by :attr:`key`; on a miss the
    cached worker reads the exact normalized render inputs kept on the
    instance.  On a hit the freshly built duplicate is simply discarded.
    """

    __slots__ = ("key", "width", "theme", "rows", "scope", "flags_dir",
                 "supersample", "show_header", "_hash")

    def __init__(self, key, *, width, theme, rows, scope, flags_dir,
                 supersample, show_header):
        self.key = key
        self.width = width
        self.theme = theme
        self.rows = rows
        self.scope = scope
        self.flags_dir = flags_dir
        self.supersample = supersample
        self.show_header = show_header
        self._hash = hash(key)

    def __hash__(self):
        return self._hash

    def __eq__(self, other):
        if isinstance(other, _WorldRenderInput):
            return self.key == other.key
        return NotImplemented


@lru_cache(maxsize=4)
def _render_world_ranking_cached(bundle: _WorldRenderInput) -> Image.Image:
    """Bounded whole-image cache body; callers always receive ``.copy()``."""
    if not bundle.rows:
        return _render_empty(bundle.width, bundle.theme, bundle.supersample)
    view = {"rows": bundle.rows, "scope": bundle.scope}
    painter = _Painter(
        view, bundle.width, bundle.theme, flags_dir=bundle.flags_dir,
        supersample=bundle.supersample, show_header=bundle.show_header,
    )
    return painter.paint()


def _world_render_key(width_i, theme, flags_dir, supersample, show_header, scope, rows):
    if flags_dir is None:
        flags_key = "__auto__"
    else:
        try:
            flags_key = str(Path(flags_dir))
        except Exception:
            flags_key = ("invalid-dir", type(flags_dir).__name__, repr(flags_dir))
    try:
        header_key = bool(show_header)
    except Exception:
        header_key = ("bool-error", type(show_header).__name__, repr(show_header))
    return (
        "world-ranking-v1",
        _key_atom(width_i),
        _theme_key(theme),
        flags_key,
        _key_atom(supersample),
        header_key,
        scope,
        tuple(_world_row_key(row) for row in rows),
    )


def render_world_ranking(view, width: float = 614, theme: Mapping = LIGHT, *, flags_dir=None,
                         supersample: int = SS, show_header: bool = True) -> Image.Image:
    """Render the page-3 world top-10 as a 3D celestial leaderboard.

    Parameters
    ----------
    view : mapping
        ``cm.world_strength_view(model)``; uses ``view["rows"]`` with
        rank / tag / name / value / frac.
    width : int
        Logical output width. Designed at 614; the logical height scales as
        ``round(466 * width / 614)`` for ten rows (466 at 614).
    theme : mapping
        Card theme (defaults to the snow-porcelain blue ``LIGHT``).
    flags_dir : path, optional
        Override the ``eu4overlay/assets/flags`` directory.
    supersample : int
        Internal raster scale (default 3), downsampled with Lanczos.
    show_header : bool
        Include the midnight star-chart band (set False when the host page
        keeps its own heading above the chart; ten rows become 412 px tall).

    Returns
    -------
    PIL.Image.Image (RGB)
    """
    view = view or {}
    supplied_theme = theme
    theme = dict(LIGHT)
    theme.update(supplied_theme if isinstance(supplied_theme, Mapping) else {})
    try:
        width_i = int(max(120, round(width)))
    except (TypeError, ValueError):
        width_i = 614
    rows = [r for r in (view.get("rows") or []) if isinstance(r, Mapping)] if isinstance(view, Mapping) else []
    scope = _normalize_world_scope(view.get("scope")) if isinstance(view, Mapping) else WORLD_SCOPE_PLAYER
    key = _world_render_key(width_i, theme, flags_dir, supersample, show_header, scope, rows)
    bundle = _WorldRenderInput(
        key, width=width_i, theme=theme, rows=rows, scope=scope, flags_dir=flags_dir,
        supersample=supersample, show_header=show_header,
    )
    # The LRU stores the internal image; always hand out a defensive copy so
    # a caller drawing on / mutating the result can never poison the cache.
    return _render_world_ranking_cached(bundle).copy()


def logical_height(row_count: int, show_header: bool = True, width: float = 614) -> int:
    """Expected output height for ``row_count`` rows (10 -> 466 with header)."""
    if row_count <= 0:
        base = 128.0
    else:
        base = (ROWS_TOP if show_header else 6.0) + row_count * ROW_PITCH + FOOTER_H
    return int(round(base * width / DESIGN_W))


__all__ = [
    "render_world_ranking", "logical_height", "clear_caches", "LIGHT", "contrast_ratio",
    "flag_badge",
    "WORLD_SCOPE_PLAYER", "WORLD_SCOPE_GLOBAL", "WORLD_TOGGLE_LABELS",
    "world_scope_toggle_label", "world_scope_toggle_rect", "world_scope_toggle_hit",
]
