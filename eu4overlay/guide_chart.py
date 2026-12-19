# -*- coding: utf-8 -*-
"""Page 4 “说明” — 星盘手札 / illustrated star-chart handbook (Pillow prototype).

The page is rendered as one anti-aliased Pillow image, meant to be dropped into
``eu4overlay`` as a PhotoImage (the same way ``charts.py`` feeds the other
pages).  Every word comes from ``cm.guide_view(model)`` at render time; this
module only adds decoration, colour and layout.

Public API
----------
``render_guide_chart(guide, width=614, theme=LIGHT)`` -> PIL.Image (1x logical)
``render_guide_page``  alias of the above (task-board friendly name)
``render_guide_with_meta(guide, width=614, theme=LIGHT, output_scale=1)``
    -> (PIL.Image, meta dict)   meta is for QA / benchmarks.

Only Pillow + numpy are required.  Fonts are read from C:/Windows/Fonts.
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# The overlay's theme is reused when available.  The literal fallback keeps the
# module runnable from the isolated prototype folder without importing the app.
try:  # pragma: no cover - import path depends on how the prototype is loaded
    from .theme import LIGHT, mix as _theme_mix  # type: ignore
except Exception:  # pragma: no cover
    try:
        from eu4overlay.theme import LIGHT, mix as _theme_mix  # type: ignore
    except Exception:
        LIGHT = {
            "surface": "#F8FAFE", "surface_alt": "#F1F6FD", "border": "#BDD0EA",
            "border_soft": "#D5E1F2", "text": "#13213A", "text2": "#3E5270",
            "muted": "#5F7592", "dim": "#7C90AB", "accent": "#2B5FD9",
            "accent_dark": "#1E49B8", "accent_soft": "#E8F1FF",
            "good": "#0B7D68", "good_soft": "#E6F6F1", "warn": "#A26000",
            "warn_fill": "#D18A00", "warn_soft": "#FFF1D2", "bad": "#BF3945",
            "bad_soft": "#FDECEE", "divider": "#D5E1F2",
        }

        def _theme_mix(a: str, b: str, weight_a: float) -> str:
            ra = tuple(int(a.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
            rb = tuple(int(b.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
            return "#%02X%02X%02X" % tuple(round(ra[i] * weight_a + rb[i] * (1 - weight_a)) for i in range(3))


FONT_DIR = Path("C:/Windows/Fonts")
SS = 2  # internal supersample factor for the 1x deliverable (drawn @2x)
_CN_CANDIDATES = ("msyh.ttc", "msyh.ttf", "simhei.ttf", "simsun.ttc")
_CN_BOLD_CANDIDATES = ("msyhbd.ttc", "msyhbd.ttf", "msyh.ttc", "simhei.ttf")
_NUM_CANDIDATES = ("bahnschrift.ttf", "segoeuib.ttf", "arialbd.ttf", "msyhbd.ttc")

# --------------------------------------------------------------------- palette
# Snow-porcelain base + cobalt / gold / vermilion / jade accents.  The theme's
# semantic colours seed the tints; the rest is decorative foil for this page.
INK = "#15243E"
INK_SOFT = "#223655"
INK_MUTED = "#5F7592"
INK_DIM = "#7C90AB"
COBALT = "#2B5FD9"
COBALT_DEEP = "#173F9F"
COBALT_NIGHT = "#102A66"
COBALT_LIGHT = "#6C9BFF"
ICE = "#EAF3FF"
GOLD = "#C59A4E"
GOLD_LIGHT = "#F3D593"
GOLD_DEEP = "#8E6526"
IVORY = "#FFF9EC"
VERMILION = "#D34F35"
CORAL = "#EF7E4E"
AMBER = "#E7A03E"
JADE = "#0B7D68"
JADE_DEEP = "#075C4E"
JADE_BRIGHT = "#2FB79E"
VIOLET = "#6857C9"
VIOLET_DEEP = "#493B9D"
SLATE = "#8296B1"

PAGE_MX = 14.0          # page side margin
CARD_GAP = 12.0
CARD_RADIUS = 19.0
CARD_PAD = 11.0
CUTE_H = 46.0
FACTOR_GAP = 5.5
BODY_LH = 17.0          # card body line box (12px type)
FACTOR_LH = 16.6        # factor body line box (11.5px type)
FACTOR_PAD = 5.0
FACTOR_TILE = 24.0
PARA_GAP = 4.6


# --------------------------------------------------------------------- colours
def _rgb(value: str | Sequence[int]) -> tuple[int, int, int]:
    if isinstance(value, str):
        h = value.lstrip("#")
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return int(value[0]), int(value[1]), int(value[2])


def _rgba(value: str | Sequence[int], alpha: float = 1.0) -> tuple[int, int, int, int]:
    r, g, b = _rgb(value)
    return r, g, b, int(round(max(0.0, min(1.0, alpha)) * 255))


def _mix(a: str, b: str, t: float) -> str:
    """Mix two #RRGGBB colours, t=0 -> a, t=1 -> b."""
    ra, rb = _rgb(a), _rgb(b)
    return "#%02X%02X%02X" % tuple(int(round(ra[i] + (rb[i] - ra[i]) * t)) for i in range(3))


def _with_alpha(color: tuple[int, int, int, int], alpha: float) -> tuple[int, int, int, int]:
    return color[0], color[1], color[2], int(round(max(0.0, min(1.0, alpha)) * 255))


# ----------------------------------------------------------------------- fonts
def _resolve_font(candidates: Iterable[str]) -> str | None:
    for name in candidates:
        p = FONT_DIR / name
        if p.is_file():
            return str(p)
    return None


_CN_PATH = _resolve_font(_CN_CANDIDATES)
_CN_BOLD_PATH = _resolve_font(_CN_BOLD_CANDIDATES) or _CN_PATH
_NUM_PATH = _resolve_font(_NUM_CANDIDATES) or _CN_BOLD_PATH or _CN_PATH
_FALLBACK_FONT = None


@lru_cache(maxsize=256)
def _font(kind: str, px: int, spacing: float = 0.0) -> Any:
    """Cached FreeType font at device pixels.  ``kind`` in cn/cn_b/num/num_sb/num_b."""
    px = max(6, int(px))
    try:
        if kind == "cn":
            return ImageFont.truetype(_CN_PATH, px)  # type: ignore[arg-type]
        if kind == "cn_b":
            return ImageFont.truetype(_CN_BOLD_PATH, px)  # type: ignore[arg-type]
        if kind == "cn_l":
            return ImageFont.truetype(str(FONT_DIR / "msyhl.ttc"), px)
        font = ImageFont.truetype(_NUM_PATH, px)  # type: ignore[arg-type]
        weight = {"num": "Regular", "num_sb": "SemiBold", "num_b": "Bold"}.get(kind, "Regular")
        try:
            font.set_variation_by_name(weight)
        except Exception:
            try:
                font.set_variation_by_axes([700 if kind == "num_b" else 400])
            except Exception:
                pass
        return font
    except Exception:
        # Last-resort fallback (should not happen on Windows with msyh fonts).
        try:
            return ImageFont.load_default(size=px)
        except Exception:
            return ImageFont.load_default()


def _has_cjk(text: str) -> bool:
    return any(ord(ch) > 0x2E7F for ch in text)


# ------------------------------------------------------------- gradient helpers
def _lerp_stops(stops: Sequence[tuple[float, str | tuple]], t: np.ndarray, with_alpha: bool = True) -> np.ndarray:
    """Interpolate colour stops for a float array t in [0, 1] -> uint8 RGBA."""
    stops = sorted(stops, key=lambda s: s[0])
    n = len(stops)
    out = np.zeros(t.shape + (4,), dtype=np.float32)
    cols = []
    for _, col in stops:
        cols.append(_rgba(col) if isinstance(col, str) else tuple(col))
    cols_arr = np.array(cols, dtype=np.float32)
    pos = np.array([s[0] for s in stops], dtype=np.float32)
    tt = np.clip(t.astype(np.float32), 0.0, 1.0)
    idx = np.searchsorted(pos, tt, side="right") - 1
    idx = np.clip(idx, 0, n - 2)
    p0 = pos[idx]
    p1 = pos[idx + 1]
    frac = np.where(p1 > p0, (tt - p0) / np.maximum(p1 - p0, 1e-6), 0.0)
    for c in range(4):
        out[..., c] = cols_arr[idx, c] + (cols_arr[idx + 1, c] - cols_arr[idx, c]) * frac
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def _linear_rgba(w: int, h: int, stops: Sequence[tuple[float, Any]], angle: float = 90.0,
                 extent: tuple[float, float] | None = None) -> Image.Image:
    """RGBA linear gradient. angle 90 = top->bottom, 0 = left->right."""
    w, h = max(1, int(w)), max(1, int(h))
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    rad = math.radians(angle)
    dx, dy = math.cos(rad), math.sin(rad)
    proj = xs * dx + ys * dy
    if extent is None:
        lo = min(0.0 * dx, (w - 1) * dx) + min(0.0 * dy, (h - 1) * dy)
        hi = max(0.0 * dx, (w - 1) * dx) + max(0.0 * dy, (h - 1) * dy)
    else:
        lo, hi = extent
    t = (proj - lo) / max(hi - lo, 1e-6)
    arr = _lerp_stops(stops, t)
    return Image.fromarray(arr, "RGBA")


def _freeze_stops(stops: Sequence[tuple[float, Any]]) -> tuple[tuple[float, Any], ...]:
    return tuple((float(p), c if isinstance(c, str) else tuple(c)) for p, c in stops)


@lru_cache(maxsize=384)
def _radial_tile_cached(w: int, h: int, cx: float, cy: float, rx: float, ry: float,
                        stops: tuple[tuple[float, Any], ...]) -> Image.Image:
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    dx = (xs - cx * w) / max(rx * w, 1e-6)
    dy = (ys - cy * h) / max(ry * h, 1e-6)
    d = np.sqrt(dx * dx + dy * dy)
    arr = _lerp_stops(stops, d)
    return Image.fromarray(arr, "RGBA")


def _radial_tile(w: int, h: int, cx: float, cy: float, rx: float, ry: float,
                 stops: Sequence[tuple[float, Any]]) -> Image.Image:
    """RGBA radial gradient ellipse (coordinates are fractions of w/h). Cached (immutable use)."""
    return _radial_tile_cached(max(1, int(w)), max(1, int(h)), float(cx), float(cy), float(rx), float(ry), _freeze_stops(stops))


@lru_cache(maxsize=128)
def _round_mask(w: int, h: int, radius: float) -> Image.Image:
    w, h = int(w), int(h)
    mask = Image.new("L", (w, h), 0)
    r = max(0.0, min(float(radius), w / 2.0, h / 2.0))
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    return mask


def _round_gradient(w: int, h: int, radius: float, stops: Sequence[tuple[float, Any]], angle: float = 90.0,
                    tile: Image.Image | None = None,
                    outline: Sequence[tuple[float, Any]] | None = None, outline_w: float = 2.0) -> Image.Image:
    """Rounded-rectangle RGBA tile filled with a gradient (or a supplied tile)."""
    w, h = max(1, int(w)), max(1, int(h))
    grad = tile if tile is not None else _linear_rgba(w, h, stops, angle)
    if grad.size != (w, h):
        grad = grad.resize((w, h), Image.Resampling.LANCZOS)
    mask = _round_mask(w, h, radius)
    out = grad.convert("RGBA")
    alpha = np.asarray(out.getchannel("A"), dtype=np.float32) * (np.asarray(mask, dtype=np.float32) / 255.0)
    out.putalpha(Image.fromarray(alpha.astype(np.uint8), "L"))
    if outline is not None:
        border = _linear_rgba(w, h, outline, angle)
        bm = Image.new("L", (w, h), 0)
        ImageDraw.Draw(bm).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, outline=255, width=max(1, int(round(outline_w))))
        # keep the existing fill where the border is drawn, border over it
        ba = np.asarray(border.getchannel("A"), dtype=np.float32) * (np.asarray(bm, dtype=np.float32) / 255.0)
        border.putalpha(Image.fromarray(ba.astype(np.uint8), "L"))
        out.alpha_composite(border)
    return out


def _blur_mask(mask: Image.Image, radius: float) -> Image.Image:
    return mask.filter(ImageFilter.GaussianBlur(max(0.0, float(radius))))


def _sparkle_points(cx: float, cy: float, r: float, pinch: float = 0.18, rot: float = 0.0,
                    points: int = 4) -> list[tuple[float, float]]:
    """A classic 4-point sparkle with concave sides."""
    pts: list[tuple[float, float]] = []
    for i in range(points * 2):
        ang = rot + i * math.pi / points - math.pi / 2
        rad = r if i % 2 == 0 else r * pinch
        pts.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
    return pts


def _star_points(cx: float, cy: float, r_out: float, r_in: float, n: int = 5, rot: float = -math.pi / 2) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(n * 2):
        ang = rot + i * math.pi / n
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    return pts


def _bezier(points: Sequence[tuple[float, float]], steps: int = 14) -> list[tuple[float, float]]:
    """De Casteljau sample of a Bezier curve of any degree."""
    pts = list(points)
    out: list[tuple[float, float]] = []
    for s in range(steps + 1):
        t = s / steps
        cur = pts[:]
        while len(cur) > 1:
            cur = [(cur[i][0] * (1 - t) + cur[i + 1][0] * t, cur[i][1] * (1 - t) + cur[i + 1][1] * t)
                   for i in range(len(cur) - 1)]
        out.append(cur[0])
    return out


def _rot(pt: tuple[float, float], cx: float, cy: float, deg: float) -> tuple[float, float]:
    rad = math.radians(deg)
    x, y = pt[0] - cx, pt[1] - cy
    return cx + x * math.cos(rad) - y * math.sin(rad), cy + x * math.sin(rad) + y * math.cos(rad)


# ============================================================================
#  Rich text: atomic tokenisation + keyword colouring + kinsoku-safe wrapping
# ============================================================================
NO_START = set("，。、；：！？）】》」』”’…～~·%,.;:!?)]}")
NO_END = set("（【《「『“‘([{")
_ASCII_EXTRA = set("._'’%-−=+/,()[]")


@dataclass
class _Atom:
    text: str
    font: Any
    color: tuple[int, int, int, int]
    width: float = 0.0
    style: str = "body"


def _tokenize(text: str) -> list[tuple[int, int, str, bool]]:
    """Return (start, end, text, is_space) tokens; ASCII words/formulas stay whole."""
    out: list[tuple[int, int, str, bool]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == " ":
            j = i + 1
            while j < n and text[j] == " ":
                j += 1
            out.append((i, j, text[i:j], True))
            i = j
            continue
        if (c.isascii() and c.isalnum()) or c in _ASCII_EXTRA:
            j = i + 1
            while j < n and ((text[j].isascii() and text[j].isalnum()) or text[j] in _ASCII_EXTRA):
                j += 1
            out.append((i, j, text[i:j], False))
            i = j
            continue
        out.append((i, i + 1, c, False))
        i += 1
    return out


def _build_atoms(text: str, base_font: Any, base_color: tuple[int, int, int, int],
                 rules: Sequence[tuple[str, Any, tuple[int, int, int, int], str]] = ()) -> list[_Atom]:
    """Tokenise ``text`` and apply keyword rules; glue CJK punctuation to neighbours."""
    styles = [0] * len(text)
    for ri, (pattern, _font, _color, _style) in enumerate(rules, start=1):
        for m in re.finditer(pattern if isinstance(pattern, str) else pattern, text):
            for k in range(m.start(), m.end()):
                if styles[k] == 0:
                    styles[k] = ri
    style_table = [(base_font, base_color, "body")] + [(r[1], r[2], r[3]) for r in rules]

    atoms: list[_Atom] = []
    for (i, j, tok, is_space) in _tokenize(text):
        if is_space:
            atoms.append(_Atom(tok, base_font, base_color))
            continue
        k = i
        while k < j:
            sid = styles[k]
            m = k + 1
            while m < j and styles[m] == sid:
                m += 1
            font, color, st = style_table[sid]
            piece = text[k:m]
            atoms.append(_Atom(piece, font, color, style=st))
            k = m

    # Kinsoku: closing punctuation never starts a line; opening quotes stick to
    # what follows.  Merged atoms keep a single style so runs draw seamlessly.
    merged: list[_Atom] = []
    for a in atoms:
        if not a.text.strip():
            merged.append(a)
            continue
        if merged and not merged[-1].text.isspace():
            prev = merged[-1]
            if a.text[0] in NO_START:
                prev.text += a.text
                continue
            if prev.text[-1] in NO_END:
                new_style = a.style if a.style != "body" else prev.style
                new_font = a.font if a.style != "body" else prev.font
                new_color = a.color if a.style != "body" else prev.color
                merged[-1] = _Atom(prev.text + a.text, new_font, new_color, style=new_style)
                continue
        merged.append(a)
    for a in merged:
        a.width = (float(a.font.getlength(a.text)) / SS) if a.text else 0.0
    return merged


def _wrap_atoms(atoms: Sequence[_Atom], max_width: float) -> list[list[_Atom]]:
    lines: list[list[_Atom]] = []
    cur: list[_Atom] = []
    cur_w = 0.0
    for a in atoms:
        w = a.width if a.text else 0.0
        if cur and cur_w + w > max_width + 0.02:
            while cur and cur[-1].text.isspace():
                cur_w -= cur[-1].width
                cur.pop()
            if cur:
                lines.append(cur)
            cur, cur_w = [], 0.0
            if not a.text or a.text.isspace():
                continue
        if not cur and a.text.isspace():
            continue
        cur.append(a)
        cur_w += w
    while cur and cur[-1].text.isspace():
        cur.pop()
    if cur:
        lines.append(cur)
    return lines


def _atoms_height(atoms: Sequence[_Atom], width: float, line_h: float, para_gap: float) -> float:
    lines = _wrap_atoms(atoms, width)
    if not lines:
        return 0.0
    return len(lines) * line_h


def _plain_atoms(text: str, font: Any, color: tuple[int, int, int, int]) -> list[_Atom]:
    return _build_atoms(text, font, color)


# Keyword colouring rules (regex, font, colour, style-tag).  The text itself is
# never altered: only fonts/colours of matched tokens change.
def _rules_for(role: str, cn_font: Any, cn_bold: Any, px: int) -> list[tuple[str, Any, tuple[int, int, int, int], str]]:
    cb = cn_bold
    cr = cn_font
    col_cobalt = _rgba(COBALT_DEEP)
    col_warm = _rgba("#B2422C")
    col_jade = _rgba(JADE_DEEP)
    col_violet = _rgba(VIOLET_DEEP)
    if role == "strength":
        return [
            (r"S\(X\)", cb, col_cobalt, "kw"),
            (r"\d+(?:\.\d+)?", cr, col_cobalt, "num"),
        ]
    if role == "anger":
        return [
            (r"out1", cb, col_warm, "kw"),
            (r"(?<![0-9.])0(?![0-9.])", cb, col_jade, "zero"),
            (r"\d+(?:\.\d+)?", cr, col_warm, "num"),
        ]
    return [
        (r"AngerCascadeHook", cb, col_violet, "hook"),
        (r"out1", cb, col_cobalt, "kw"),
        (r"∞", cb, col_violet, "inf"),
        (r"(?<![0-9.])0(?![0-9.])", cb, col_jade, "zero"),
        (r"\d+(?:\.\d+)?", cr, col_warm, "num"),
    ]


# ============================================================================
#  Self-drawn illustration tiles (drawn big, Lanczos-downsampled to 2x size)
# ============================================================================
def _ellipse_layer(w: int, h: int, box: Sequence[float], stops: Sequence[tuple[float, Any]],
                   angle: float = 90.0, outline: Any = None, outline_w: float = 0.0) -> Image.Image:
    """Ellipse filled with a linear gradient, optional outline.  Local tile px."""
    grad = _linear_rgba(w, h, stops, angle)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).ellipse([round(v) for v in box], fill=255)
    a = np.asarray(grad.getchannel("A"), dtype=np.float32) * (np.asarray(mask, dtype=np.float32) / 255.0)
    grad.putalpha(Image.fromarray(a.astype(np.uint8), "L"))
    if outline is not None and outline_w > 0:
        ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(ov).ellipse([round(v) for v in box], outline=outline, width=max(1, int(round(outline_w))))
        grad.alpha_composite(ov)
    return grad


def _poly_layer(w: int, h: int, pts: Sequence[tuple[float, float]], stops: Sequence[tuple[float, Any]],
                 angle: float = 90.0, outline: Any = None, outline_w: float = 0.0) -> Image.Image:
    grad = _linear_rgba(w, h, stops, angle)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).polygon([(round(x), round(y)) for x, y in pts], fill=255)
    a = np.asarray(grad.getchannel("A"), dtype=np.float32) * (np.asarray(mask, dtype=np.float32) / 255.0)
    grad.putalpha(Image.fromarray(a.astype(np.uint8), "L"))
    if outline is not None and outline_w > 0:
        ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(ov).line([(round(x), round(y)) for x, y in pts] + [(round(pts[0][0]), round(pts[0][1]))],
                                fill=outline, width=max(1, int(round(outline_w))), joint="curve")
        grad.alpha_composite(ov)
    return grad


def _glossy_orb(d: int, light: str = "#FFFFFF", mid: str = "#A9C9FF", dark: str = "#3F6DD1",
                deep: str = "#1F3F98", light_pos: tuple[float, float] = (0.36, 0.30),
                spec: float = 0.20) -> Image.Image:
    """Shaded sphere: radial gradient offset to top-left + curved specular."""
    d = max(8, int(round(d)))
    yy, xx = np.mgrid[0:d, 0:d].astype(np.float32)
    nx = (xx + 0.5) / d * 2.0 - 1.0
    ny = (yy + 0.5) / d * 2.0 - 1.0
    r = np.sqrt(nx * nx + ny * ny)
    lx = (light_pos[0] * 2.0 - 1.0)
    ly = (light_pos[1] * 2.0 - 1.0)
    dist = np.sqrt((nx - lx) ** 2 + (ny - ly) ** 2) / 1.72
    cols = _lerp_stops([(0.0, light), (0.32, mid), (0.76, dark), (1.0, deep)], np.clip(dist, 0, 1))
    # limb darkening for the lower-right rim
    rim = np.clip((r - 0.80) / 0.22, 0, 1)[..., None] * np.array([60, 40, 60, 0], dtype=np.float32) * (
        (nx + ny) > 0
    )[..., None]
    arr = np.clip(cols.astype(np.float32) - rim, 0, 255).astype(np.uint8)
    alpha = np.clip((1.0 - r) * d * 0.5 + 0.5, 0, 1) * 255.0
    arr[..., 3] = alpha.astype(np.uint8)
    orb = Image.fromarray(arr, "RGBA")
    if spec > 0:
        sp = Image.new("RGBA", (d, d), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sp)
        sw, sh = d * spec * 1.35, d * spec * 0.72
        box = [d * light_pos[0] - sw * 0.62, d * light_pos[1] - sh * 0.66,
               d * light_pos[0] + sw * 0.38, d * light_pos[1] + sh * 0.34]
        sd.ellipse([round(v) for v in box], fill=(255, 255, 255, 150))
        sp = sp.filter(ImageFilter.GaussianBlur(max(0.6, d * 0.018)))
        orb.alpha_composite(sp)
    return orb


def _composite_soft(tile: Image.Image, layer: Image.Image, blur: float = 0.0) -> None:
    if blur > 0:
        layer = layer.filter(ImageFilter.GaussianBlur(blur))
    tile.alpha_composite(layer)


@lru_cache(maxsize=16)
def _emblem_strength(logical: int = 58) -> Image.Image:
    """青花星盘: a cobalt-and-gold armillary ring around a pearl with a gold star."""
    K = 6
    N = logical * K
    c = N / 2.0
    tile = Image.new("RGBA", (N, N), (0, 0, 0, 0))

    # airy halo + contact shadow
    glow = _radial_tile(N, N, 0.5, 0.5, 0.5, 0.5, [(0.0, _rgba("#77A4FF", 0.40)), (0.45, _rgba("#9EC2FF", 0.20)),
                                                   (1.0, _rgba("#FFFFFF", 0.0))])
    tile.alpha_composite(glow)
    sh = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([N * 0.20, N * 0.80, N * 0.80, N * 0.96], fill=_rgba("#2A4A94", 0.28))
    _composite_soft(tile, sh, N * 0.026)

    # faint orbit guide + gold dust
    guide = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    gd = ImageDraw.Draw(guide)
    gd.ellipse([c - N * 0.445, c - N * 0.445, c + N * 0.445, c + N * 0.445], outline=_rgba(GOLD, 0.42), width=max(1, round(N * 0.007)))
    for ang in (-38, 52, 143, 226, 305):
        px, py = c + math.cos(math.radians(ang)) * N * 0.445, c + math.sin(math.radians(ang)) * N * 0.445
        gd.ellipse([px - N * 0.012, py - N * 0.012, px + N * 0.012, py + N * 0.012], fill=_rgba("#F3D18A", 0.95))
    tile.alpha_composite(guide)

    def ring(rx: float, ry: float, angle: float, base: str, light: str, shadow: str, width: float) -> Image.Image:
        layer = Image.new("RGBA", (N, N), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        w = max(2, int(round(width * N)))
        box = [c - rx * N, c - ry * N, c + rx * N, c + ry * N]
        ld.ellipse(box, outline=_rgba(base, 1.0), width=w)
        # soft highlight along the upper-left, shadow along the lower-right
        hl = Image.new("RGBA", (N, N), (0, 0, 0, 0))
        hd = ImageDraw.Draw(hl)
        inset = w * 0.12
        hbox = [box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset]
        hd.arc(hbox, 188, 318, fill=_rgba(light, 0.92), width=max(1, int(w * 0.38)))
        hl = hl.filter(ImageFilter.GaussianBlur(max(0.5, w * 0.10)))
        layer.alpha_composite(hl)
        shl = Image.new("RGBA", (N, N), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shl)
        sd.arc([box[0] + w * 0.10, box[1] + w * 0.16, box[2] + w * 0.10, box[3] + w * 0.16], 15, 140,
               fill=_rgba(shadow, 0.80), width=max(1, int(w * 0.34)))
        layer.alpha_composite(shl.filter(ImageFilter.GaussianBlur(max(0.5, w * 0.10))))
        layer = layer.rotate(angle, resample=Image.Resampling.BICUBIC, center=(c, c))
        tile.alpha_composite(layer)
        return layer

    # back cobalt ring (tilted one way) + front gold ring (tilted the other)
    ring(0.385, 0.205, -28, "#2D58C4", "#B8D0FF", "#142F7C", 0.078)

    # pearl
    pr = N * 0.215
    pearl = _glossy_orb(int(pr * 2), "#FFFFFF", "#C2DBFF", "#4F7BDD", "#1C3C93", (0.36, 0.30), 0.24)
    tile.alpha_composite(pearl, (round(c - pr), round(c - pr + N * 0.012)))
    # soft inner ring on the pearl for a porcelain medallion feel
    pr2 = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(pr2).ellipse([c - pr * 0.80, c - pr * 0.80 + N * 0.012, c + pr * 0.80, c + pr * 0.80 + N * 0.012],
                                 outline=_rgba("#FFFFFF", 0.42), width=max(1, round(N * 0.009)))
    tile.alpha_composite(pr2.filter(ImageFilter.GaussianBlur(N * 0.002)))

    ring(0.445, 0.140, 20, "#D6A653", "#FFF1C2", "#875B21", 0.058)

    # gold four-point star at the heart
    star_r = N * 0.115
    star = _poly_layer(N, N, _sparkle_points(c, c + N * 0.002, star_r, 0.26, rot=0.0),
                       [(0.0, "#FFFFFF"), (0.55, "#FFF1BD"), (1.0, "#E3AE52")], 90)
    st_glow = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(st_glow).polygon(_sparkle_points(c, c + N * 0.002, star_r * 1.5, 0.26), fill=_rgba("#FFE8A6", 0.55))
    tile.alpha_composite(st_glow.filter(ImageFilter.GaussianBlur(N * 0.018)))
    tile.alpha_composite(star)
    # gold bead where the gold ring meets the pearl (front)
    for bx, by, br, bc in ((c - N * 0.288, c - N * 0.055, 0.020, "#FFF4C8"), (c + N * 0.325, c + N * 0.050, 0.016, "#FFE5A2")):
        tile.alpha_composite(_glossy_orb(int(N * br * 2), "#FFFFFF", bc, "#D49B3D", "#8C5B1D", (0.34, 0.30), 0.2),
                             (round(bx - N * br), round(by - N * br)))

    # sparkles
    sp = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sp)
    sd.polygon(_sparkle_points(N * 0.855, N * 0.165, N * 0.085, 0.20), fill=_rgba("#FFF6D8", 0.98))
    sd.polygon(_sparkle_points(N * 0.135, N * 0.80, N * 0.050, 0.20), fill=_rgba("#FFE8AA", 0.95))
    sd.ellipse([N * 0.885 - N * 0.016, N * 0.30 - N * 0.016, N * 0.885 + N * 0.016, N * 0.30 + N * 0.016], fill=_rgba("#FFFFFF", 0.95))
    sd.ellipse([N * 0.115 - N * 0.013, N * 0.185 - N * 0.013, N * 0.115 + N * 0.013, N * 0.185 + N * 0.013], fill=_rgba("#CFE1FF", 0.95))
    tile.alpha_composite(sp)
    return tile.resize((logical * 2, logical * 2), Image.Resampling.LANCZOS)


def _flame_outline(N: int) -> list[tuple[float, float]]:
    """Smooth flame-gem silhouette in local 0..1 units, returning px points."""
    def P(x: float, y: float) -> tuple[float, float]:
        return x * N, y * N

    segs = [
        _bezier([P(0.58, 0.070), P(0.73, 0.200), P(0.825, 0.355), P(0.805, 0.500)], 14),
        _bezier([P(0.805, 0.500), P(0.80, 0.680), P(0.675, 0.805), P(0.500, 0.820)], 14),
        _bezier([P(0.500, 0.820), P(0.305, 0.805), P(0.19, 0.675), P(0.198, 0.500)], 14),
        _bezier([P(0.198, 0.500), P(0.20, 0.360), P(0.295, 0.245), P(0.352, 0.170)], 14),
        _bezier([P(0.352, 0.170), P(0.425, 0.268), P(0.505, 0.250), P(0.58, 0.070)], 14),
    ]
    pts: list[tuple[float, float]] = []
    for s in segs:
        pts.extend(s[:-1])
    return pts


@lru_cache(maxsize=16)
def _emblem_anger(logical: int = 58) -> Image.Image:
    """熔心翡翠: a faceted vermilion flame-gem cradling a glossy jade orb in gold."""
    K = 6
    N = logical * K
    tile = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    cx, cy = N * 0.50, N * 0.52

    # warm bloom + jade kiss
    tile.alpha_composite(_radial_tile(N, N, 0.5, 0.48, 0.52, 0.52, [(0.0, _rgba("#FFB45E", 0.42)), (0.5, _rgba("#FFC48B", 0.17)),
                                                                   (1.0, _rgba("#FFFFFF", 0.0))]))
    tile.alpha_composite(_radial_tile(N, N, 0.5, 0.72, 0.34, 0.32, [(0.0, _rgba("#53D9BD", 0.34)), (0.6, _rgba("#7AE3CF", 0.12)),
                                                                    (1.0, _rgba("#FFFFFF", 0.0))]))
    sh = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([N * 0.20, N * 0.81, N * 0.80, N * 0.97], fill=_rgba("#8A3E28", 0.26))
    _composite_soft(tile, sh, N * 0.026)

    # flame silhouette: gradient ruby/amber + translucent facets
    pts = _flame_outline(N)
    flame = _poly_layer(N, N, pts, [(0.0, "#FFD26C"), (0.24, "#FFA04C"), (0.52, "#F5673D"), (0.78, "#D94239"), (1.0, "#A92936")], 108)
    # light left facet & shadow right facet, clipped to the flame silhouette
    clip = Image.new("L", (N, N), 0)
    ImageDraw.Draw(clip).polygon([(round(x), round(y)) for x, y in pts], fill=255)
    left_facet = _poly_layer(N, N, [(0.58 * N, 0.07 * N), (0.352 * N, 0.17 * N), (0.198 * N, 0.50 * N),
                                     (0.50 * N, 0.82 * N), (0.475 * N, 0.48 * N)],
                              [(0.0, _rgba("#FFF2B8", 0.86)), (0.50, _rgba("#FFD987", 0.32)), (1.0, _rgba("#FFFFFF", 0.0))], 70)
    right_facet = _poly_layer(N, N, [(0.58 * N, 0.07 * N), (0.825 * N, 0.355 * N), (0.805 * N, 0.500 * N),
                                      (0.50 * N, 0.82 * N), (0.53 * N, 0.46 * N)],
                               [(0.0, _rgba("#7D1F2C", 0.0)), (1.0, _rgba("#7D1F2C", 0.34))], 90)
    edge = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(edge).line([(round(x), round(y)) for x, y in pts] + [(round(pts[0][0]), round(pts[0][1]))],
                               fill=_rgba("#FFF1C0", 0.55), width=max(1, round(N * 0.008)), joint="curve")
    for layer in (left_facet, right_facet):
        a = np.asarray(layer.getchannel("A"), dtype=np.float32) * (np.asarray(clip, dtype=np.float32) / 255.0)
        layer.putalpha(Image.fromarray(a.astype(np.uint8), "L"))
        flame.alpha_composite(layer)
    ea = np.asarray(edge.getchannel("A"), dtype=np.float32) * (np.asarray(clip, dtype=np.float32) / 255.0)
    edge.putalpha(Image.fromarray(ea.astype(np.uint8), "L"))
    flame.alpha_composite(edge)
    # jewel ridge: a fine warm highlight down the left shoulder of the flame
    ridge = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(ridge).line([(round(x * N), round(y * N)) for x, y in ((0.58, 0.078), (0.555, 0.235), (0.512, 0.40), (0.498, 0.56))],
                               fill=_rgba("#FFF3C4", 0.46), width=max(2, round(N * 0.014)), joint="curve")
    ra = np.asarray(ridge.getchannel("A"), dtype=np.float32) * (np.asarray(clip, dtype=np.float32) / 255.0)
    ridge.putalpha(Image.fromarray(ra.astype(np.uint8), "L"))
    flame.alpha_composite(ridge.filter(ImageFilter.GaussianBlur(N * 0.004)))
    tile.alpha_composite(flame)

    # inner cream flame glow (gives the gem depth behind the orb)
    inner_pts = _flame_outline(N)
    inner_pts = [(cx + (x - cx) * 0.46 - N * 0.018, N * 0.71 + (y - N * 0.70) * 0.46) for x, y in inner_pts]
    inner = _poly_layer(N, N, inner_pts, [(0.0, _rgba("#FFF7D0", 0.94)), (0.5, _rgba("#FFD471", 0.78)), (1.0, _rgba("#FF9A44", 0.0))], 100)
    inner = inner.filter(ImageFilter.GaussianBlur(N * 0.008))
    tile.alpha_composite(inner)

    # gold bezel + jade orb
    ocx, ocy = N * 0.500, N * 0.687
    orb_r = N * 0.143
    bez_w = N * 0.040
    bezel = _glossy_orb(int((orb_r + bez_w) * 2), "#FFF4C0", "#F0C263", "#B67A2B", "#784815", (0.34, 0.28), 0.18)
    tile.alpha_composite(bezel, (round(ocx - orb_r - bez_w), round(ocy - orb_r - bez_w)))
    orb = _glossy_orb(int(orb_r * 2), "#D9FFF2", "#48D7B9", "#10957F", "#07554D", (0.34, 0.28), 0.26)
    tile.alpha_composite(orb, (round(ocx - orb_r), round(ocy - orb_r)))
    # crisp specular spark on the jade jewel
    gl = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    gd = ImageDraw.Draw(gl)
    gd.ellipse([ocx - N * 0.070, ocy - N * 0.086, ocx - N * 0.022, ocy - N * 0.050], fill=(255, 255, 255, 215))
    gd.ellipse([ocx + N * 0.022, ocy + N * 0.052, ocx + N * 0.042, ocy + N * 0.072], fill=(210, 255, 242, 170))
    tile.alpha_composite(gl.filter(ImageFilter.GaussianBlur(N * 0.004)))
    # small sparkle on the jade + ring highlights
    sp = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sp)
    sd.polygon(_sparkle_points(N * 0.855, N * 0.18, N * 0.085, 0.20), fill=_rgba("#FFF7DD", 0.98))
    sd.polygon(_sparkle_points(N * 0.125, N * 0.80, N * 0.050, 0.20), fill=_rgba("#FFE4A2", 0.95))
    sd.polygon(_sparkle_points(N * 0.455, N * 0.640, N * 0.032, 0.2), fill=_rgba("#FFFFFF", 0.92))
    sd.ellipse([N * 0.865 - N * 0.015, N * 0.335 - N * 0.015, N * 0.865 + N * 0.015, N * 0.335 + N * 0.015], fill=_rgba("#FFFFFF", 0.95))
    sd.ellipse([N * 0.135 - N * 0.013, N * 0.19 - N * 0.013, N * 0.135 + N * 0.013, N * 0.19 + N * 0.013], fill=_rgba("#FFE7B6", 0.95))
    tile.alpha_composite(sp)
    return tile.resize((logical * 2, logical * 2), Image.Resampling.LANCZOS)


@lru_cache(maxsize=8)
def _cat_tile(logical: int = 46) -> Image.Image:
    """青花瓷白猫 with a red collar and gold bell, inside a soft jade medallion."""
    K = 8
    N = logical * K
    u = N / float(logical)                       # one logical unit in local px

    def B(x0: float, y0: float, x1: float, y1: float) -> list[float]:
        return [x0 * u, y0 * u, x1 * u, y1 * u]

    def ellipse(stops: Sequence[tuple[float, Any]], box: Sequence[float], angle: float = 90.0,
                outline: Any = None, ow: float = 0.0) -> Image.Image:
        return _ellipse_layer(N, N, box, stops, angle, outline, ow * u)

    content = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    # medallion background
    bg_mask = Image.new("L", (N, N), 0)
    ImageDraw.Draw(bg_mask).ellipse(B(2.0, 2.0, 44.0, 44.0), fill=255)
    bg = _radial_tile(N, N, 0.40, 0.34, 0.62, 0.62, [(0.0, "#FFFEF8"), (0.55, "#ECF9F5"), (1.0, "#D3EEE8")]).copy()
    bg.putalpha(bg_mask)
    content.alpha_composite(bg)
    # tiny porcelain dots on the halo
    dd = ImageDraw.Draw(content)
    for (dx, dy, dr, dc) in ((8.0, 11.5, 0.7, "#D9B77B"), (39.0, 35.5, 0.75, "#8FB8D9"), (37.2, 9.4, 0.5, "#E5C791")):
        dd.ellipse(B(dx - dr, dy - dr, dx + dr, dy + dr), fill=_rgba(dc, 0.9))

    # --- body / shoulders
    content.alpha_composite(ellipse([(0.0, "#FFFFFF"), (0.55, "#F3F8FF"), (1.0, "#D6E6FA")], B(10.0, 29.2, 36.0, 52.0),
                                    95, _rgba("#9DB7DB", 0.65), 0.55))
    # --- red collar (behind chin, in front of body)
    content.alpha_composite(ellipse([(0.0, "#FF7A73"), (0.45, "#E24D55"), (1.0, "#B92A40")], B(13.4, 29.6, 32.6, 38.6),
                                    100, _rgba("#96243A", 0.55), 0.5))
    # --- ears (behind head)
    ear_l = [(9.0, 16.6), (10.8, 6.3), (11.7, 5.6), (12.6, 6.1), (20.6, 11.6), (14.0, 17.4)]
    ear_r = [(37.0, 16.6), (35.2, 6.3), (34.3, 5.6), (33.4, 6.1), (25.4, 11.6), (32.0, 17.4)]
    for pts in (ear_l, ear_r):
        scaled = [(x * u, y * u) for x, y in pts]
        content.alpha_composite(_poly_layer(N, N, scaled, [(0.0, "#FFFFFF"), (0.6, "#F8FBFF"), (1.0, "#DDEBFC")], 100,
                                            _rgba("#9DB7DB", 0.7), 0.55 * u))
    # inner ears (blush pink)
    content.alpha_composite(_poly_layer(N, N, [(11.9 * u, 9.0 * u), (12.2 * u, 13.4 * u), (16.6 * u, 12.0 * u)],
                                         [(0.0, "#FBD2D6"), (1.0, "#F4AEB9")], 100))
    content.alpha_composite(_poly_layer(N, N, [(34.1 * u, 9.0 * u), (33.8 * u, 13.4 * u), (29.4 * u, 12.0 * u)],
                                         [(0.0, "#FBD2D6"), (1.0, "#F4AEB9")], 100))
    # cobalt painted ear tips (青花釉彩)
    content.alpha_composite(_poly_layer(N, N, [(10.2 * u, 9.6 * u), (11.0 * u, 5.7 * u), (14.6 * u, 8.5 * u)],
                                         [(0.0, _rgba("#6E97EA", 0.92)), (1.0, _rgba("#3A63C6", 0.92))], 100))
    content.alpha_composite(_poly_layer(N, N, [(35.8 * u, 9.6 * u), (35.0 * u, 5.7 * u), (31.4 * u, 8.5 * u)],
                                         [(0.0, _rgba("#6E97EA", 0.92)), (1.0, _rgba("#3A63C6", 0.92))], 100))

    # --- head
    content.alpha_composite(ellipse([(0.0, "#FFFFFF"), (0.40, "#FBFDFF"), (0.80, "#E8F1FC"), (1.0, "#D6E5F8")],
                                    B(7.8, 10.4, 38.2, 35.0), 100, _rgba("#96AFD5", 0.72), 0.62))
    # soft cheek shadow near the bottom edge for volume
    shade = _radial_tile(N, N, 0.5, 0.86, 0.56, 0.30, [(0.0, _rgba("#A9C4E6", 0.30)), (0.7, _rgba("#BBD2EF", 0.10)), (1.0, _rgba("#FFFFFF", 0.0))]).copy()
    sh_mask = Image.new("L", (N, N), 0)
    ImageDraw.Draw(sh_mask).ellipse([round(v) for v in B(7.9, 10.5, 38.1, 34.9)], fill=255)
    shade.putalpha(Image.fromarray((np.asarray(shade.getchannel("A"), dtype=np.float32) * (np.asarray(sh_mask, dtype=np.float32) / 255.0)).astype(np.uint8), "L"))
    content.alpha_composite(shade)

    # --- blush
    blush_layer = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    bd = ImageDraw.Draw(blush_layer)
    bd.ellipse(B(10.6, 24.6, 15.6, 27.6), fill=_rgba("#F9A3B3", 0.50))
    bd.ellipse(B(30.4, 24.6, 35.4, 27.6), fill=_rgba("#F9A3B3", 0.50))
    content.alpha_composite(blush_layer.filter(ImageFilter.GaussianBlur(0.62 * u)))

    # --- blue-and-white forehead cloud curl (青花卷云纹)
    ink = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    idr = ImageDraw.Draw(ink)
    blue = _rgba("#355EC4", 0.90)
    blue_soft = _rgba("#5A82DF", 0.72)
    # main curl
    idr.arc(B(20.5, 13.9, 25.5, 18.9), 30, 330, fill=blue, width=max(2, int(round(0.72 * u))))
    idr.ellipse(B(22.35, 15.75, 23.65, 17.05), fill=blue)
    # two little flanking cloud curls + dots
    idr.arc(B(18.15, 15.3, 20.35, 17.5), 40, 300, fill=blue_soft, width=max(2, int(round(0.5 * u))))
    idr.arc(B(25.65, 15.3, 27.85, 17.5), 240, 500, fill=blue_soft, width=max(2, int(round(0.5 * u))))
    idr.ellipse(B(16.7, 13.6, 17.75, 14.65), fill=blue_soft)
    idr.ellipse(B(28.25, 13.6, 29.3, 14.65), fill=blue_soft)
    content.alpha_composite(ink)

    # --- whiskers (behind eyes, in front of cheeks)
    wk = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wk)
    wc = _rgba("#8BA3C8", 0.80)
    ww = max(2, int(round(0.42 * u)))
    for (x0, y0, x1, y1) in ((10.4, 23.0, 5.2, 21.6), (10.4, 25.1, 5.4, 26.5), (35.6, 23.0, 40.8, 21.6), (35.6, 25.1, 40.6, 26.5)):
        wd.line([(x0 * u, y0 * u), (x1 * u, y1 * u)], fill=wc, width=ww)
    content.alpha_composite(wk)

    # --- eyes
    for ex in (17.7, 28.3):
        ey = 22.4
        eye = _ellipse_layer(N, N, B(ex - 2.25, ey - 2.85, ex + 2.25, ey + 2.85),
                             [(0.0, "#233866"), (0.55, "#17294F"), (1.0, "#0C1935")], 90)
        content.alpha_composite(eye)
        lower = Image.new("RGBA", (N, N), (0, 0, 0, 0))
        ld2 = ImageDraw.Draw(lower)
        ld2.ellipse(B(ex - 1.25, ey + 0.7, ex + 1.25, ey + 2.25), fill=_rgba("#5C9BE8", 0.55))
        lower = lower.filter(ImageFilter.GaussianBlur(0.18 * u))
        # clip the lower iris glow to the eye oval
        em = Image.new("L", (N, N), 0)
        ImageDraw.Draw(em).ellipse(B(ex - 2.25, ey - 2.85, ex + 2.25, ey + 2.85), fill=255)
        lower.putalpha(Image.fromarray((np.asarray(lower.getchannel("A"), dtype=np.float32) * (np.asarray(em, dtype=np.float32) / 255.0)).astype(np.uint8), "L"))
        content.alpha_composite(lower)
        hi = Image.new("RGBA", (N, N), (0, 0, 0, 0))
        hd = ImageDraw.Draw(hi)
        hd.ellipse(B(ex - 1.55, ey - 2.25, ex - 0.15, ey - 0.85), fill=(255, 255, 255, 248))
        hd.ellipse(B(ex + 0.55, ey + 0.55, ex + 1.25, ey + 1.25), fill=(255, 255, 255, 205))
        content.alpha_composite(hi)

    # --- nose + tiny "w" mouth
    fo = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fo)
    fd.polygon([(21.95 * u, 24.85 * u), (24.05 * u, 24.85 * u), (23.15 * u, 25.85 * u), (22.85 * u, 25.85 * u)], fill=_rgba("#ED8B9E", 1.0))
    mouth_col = _rgba("#56658A", 0.95)
    mw = max(2, int(round(0.52 * u)))
    left_arc = _bezier([(23.0 * u, 26.05 * u), (22.7 * u, 27.25 * u), (21.2 * u, 27.3 * u), (20.75 * u, 26.55 * u)], 12)
    right_arc = _bezier([(23.0 * u, 26.05 * u), (23.3 * u, 27.25 * u), (24.8 * u, 27.3 * u), (25.25 * u, 26.55 * u)], 12)
    fd.line(left_arc, fill=mouth_col, width=mw, joint="curve")
    fd.line(right_arc, fill=mouth_col, width=mw, joint="curve")
    # soft little nose highlight
    fd.ellipse(B(22.45, 24.95, 23.0, 25.35), fill=(255, 255, 255, 120))
    content.alpha_composite(fo)

    # --- gold bell on the collar + a tiny gold stud
    bell_d = int(5.4 * u)
    bell = _glossy_orb(bell_d, "#FFF9D9", "#F8D77E", "#C6902F", "#825418", (0.34, 0.28), 0.22)
    content.alpha_composite(bell, (round(23.0 * u - bell_d / 2), round(35.9 * u - bell_d / 2)))
    bd2 = ImageDraw.Draw(content)
    bd2.line([(22.05 * u, 36.25 * u), (23.95 * u, 36.25 * u)], fill=_rgba("#7A5018", 0.9), width=max(2, int(round(0.42 * u))))
    bd2.ellipse(B(22.72, 36.62, 23.28, 37.18), fill=_rgba("#7A5018", 0.9))
    bd2.ellipse(B(21.1, 35.05, 21.95, 35.9), fill=(255, 255, 255, 210))
    # small cobalt porcelain stud on the collar's right side
    bd2.ellipse(B(29.2, 34.4, 30.75, 35.95), fill=_rgba("#3E66C8", 0.95))
    bd2.ellipse(B(29.5, 34.65, 29.95, 35.1), fill=(255, 255, 255, 190))

    # --- little paws peeking over the rim
    for (px0, px1) in ((12.8, 19.8), (26.2, 33.2)):
        content.alpha_composite(ellipse([(0.0, "#FFFFFF"), (0.6, "#F6FAFF"), (1.0, "#DCEAFB")], B(px0, 39.9, px1, 44.6),
                                        100, _rgba("#98B0D5", 0.70), 0.52))
        pd = ImageDraw.Draw(content)
        cx0 = (px0 + px1) / 2.0
        for dx in (-1.25, 1.25):
            pd.line([((cx0 + dx) * u, 42.15 * u), ((cx0 + dx * 0.92) * u, 43.35 * u)], fill=_rgba("#94ACD0", 0.78), width=max(1, int(round(0.4 * u))))

    # --- clip to the medallion circle
    clip_mask = Image.new("L", (N, N), 0)
    ImageDraw.Draw(clip_mask).ellipse(B(2.5, 2.5, 43.5, 43.5), fill=255)
    a = np.asarray(content.getchannel("A"), dtype=np.float32) * (np.asarray(clip_mask, dtype=np.float32) / 255.0)
    content.putalpha(Image.fromarray(a.astype(np.uint8), "L"))
    tile = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    sh = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse(B(4.5, 5.5, 41.5, 43.5), fill=_rgba("#3E6E70", 0.26))
    _composite_soft(tile, sh, 1.25 * u)
    tile.alpha_composite(content)
    # gold halo ring + crisp inner white ring
    rim = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.ellipse(B(2.2, 2.2, 43.8, 43.8), outline=_rgba("#CFA55F", 0.95), width=max(2, int(round(0.85 * u))))
    rd.arc(B(2.9, 2.9, 43.1, 43.1), 200, 300, fill=_rgba("#FFF3CE", 0.95), width=max(1, int(round(0.45 * u))))
    rd.ellipse(B(3.9, 3.9, 42.1, 42.1), outline=_rgba("#FFFFFF", 0.72), width=max(1, int(round(0.35 * u))))
    tile.alpha_composite(rim)
    # outer sparkle + gold dust
    sp = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    spd = ImageDraw.Draw(sp)
    spd.polygon(_sparkle_points(42.1 * u, 7.2 * u, 2.9 * u, 0.20), fill=_rgba("#F6D58E", 0.98))
    spd.ellipse(B(4.4, 37.4, 5.7, 38.7), fill=_rgba("#F1CE8A", 0.95))
    spd.polygon(_sparkle_points(38.0 * u, 6.0 * u, 1.25 * u, 0.20), fill=_rgba("#FFFFFF", 0.95))
    tile.alpha_composite(sp)
    return tile.resize((logical * 2, logical * 2), Image.Resampling.LANCZOS)


@lru_cache(maxsize=8)
def _mini_star_tile(logical: int = 30) -> Image.Image:
    """Small navy & gold astrolabe medallion used in the masthead."""
    K = 8
    N = logical * K
    c = N / 2.0
    tile = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    tile.alpha_composite(_radial_tile(N, N, 0.5, 0.5, 0.5, 0.5, [(0.0, _rgba("#8BB5FF", 0.36)), (0.55, _rgba("#B4D0FF", 0.12)),
                                                                (1.0, _rgba("#FFFFFF", 0.0))]))
    sh = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([N * 0.20, N * 0.78, N * 0.80, N * 0.96], fill=_rgba("#2A4389", 0.30))
    _composite_soft(tile, sh, N * 0.03)
    # gold rim
    tile.alpha_composite(_glossy_orb(int(N * 0.90), "#FFF5D2", "#F0C875", "#C18B3C", "#85571D", (0.34, 0.28), 0.18), (int(N * 0.05), int(N * 0.05)))
    # navy enamel disc
    tile.alpha_composite(_glossy_orb(int(N * 0.77), "#5F92F4", "#3565CD", "#1C3E8D", "#0F255C", (0.35, 0.28), 0.18), (int(N * 0.115), int(N * 0.115)))
    # ring engraved
    ring = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    rd.ellipse([N * 0.185, N * 0.185, N * 0.815, N * 0.815], outline=_rgba("#F5D793", 0.75), width=max(2, round(N * 0.016)))
    rd.ellipse([N * 0.235, N * 0.235, N * 0.765, N * 0.765], outline=_rgba("#C6DCFF", 0.38), width=max(1, round(N * 0.010)))
    for ang in range(0, 360, 45):
        px, py = c + math.cos(math.radians(ang)) * N * 0.285, c + math.sin(math.radians(ang)) * N * 0.285
        rr = N * (0.016 if ang % 90 == 0 else 0.010)
        rd.ellipse([px - rr, py - rr, px + rr, py + rr], fill=_rgba("#F2D18D", 0.85 if ang % 90 == 0 else 0.55))
    tile.alpha_composite(ring)
    # compass star: 4 long gold rays + 4 shorter ivory rays
    star = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    sd = ImageDraw.Draw(star)
    for i, (rot, r, col) in enumerate(((0, 0.255, "#FFEAB6"), (45, 0.165, "#D5E4FF"), (90, 0.255, "#F4CE7F"),
                                       (135, 0.165, "#D5E4FF"), (180, 0.255, "#FFEAB6"), (225, 0.165, "#D5E4FF"),
                                       (270, 0.255, "#F4CE7F"), (315, 0.165, "#D5E4FF"))):
        pts = _sparkle_points(c, c, N * r, 0.26, rot=math.radians(rot), points=2)
        sd.polygon(pts, fill=_rgba(col, 0.97))
    tile.alpha_composite(star)
    # centre jewel + top-left glossy sweep
    tile.alpha_composite(_glossy_orb(int(N * 0.14), "#FFFFFF", "#FFF0C6", "#E7B45E", "#A9762E", (0.36, 0.30), 0.2), (int(c - N * 0.07), int(c - N * 0.07)))
    gloss = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(gloss).arc([N * 0.09, N * 0.09, N * 0.91, N * 0.91], 196, 292, fill=(255, 255, 255, 150), width=max(2, round(N * 0.026)))
    tile.alpha_composite(gloss.filter(ImageFilter.GaussianBlur(N * 0.006)))
    return tile.resize((logical * 2, logical * 2), Image.Resampling.LANCZOS)


@lru_cache(maxsize=8)
def _seal_tile(logical: int = 30) -> Image.Image:
    """Vermilion wax-seal sticker with 喵, used at the right end of the cute ribbon."""
    K = 8
    N = logical * K
    c = N / 2.0
    tile = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    sh = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([N * 0.13, N * 0.17, N * 0.87, N * 0.93], fill=_rgba("#8F342E", 0.36))
    _composite_soft(tile, sh, N * 0.032)
    # scalloped wax edge
    wax = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wax)
    for i in range(14):
        ang = 2 * math.pi * i / 14 + 0.10
        px, py = c + math.cos(ang) * N * 0.385, c + math.sin(ang) * N * 0.385
        rr = N * (0.095 if i % 2 == 0 else 0.082)
        wd.ellipse([px - rr, py - rr, px + rr, py + rr], fill=_rgba("#CC4A40" if i % 2 == 0 else "#D75749", 1.0))
    body = _ellipse_layer(N, N, [N * 0.105, N * 0.105, N * 0.895, N * 0.895],
                          [(0.0, "#F57862"), (0.42, "#DE5147"), (0.80, "#C13A3C"), (1.0, "#A32B34")], 110)
    # press the few blobs that peek out from the bigger disc to the same deep crimson
    wax_a = np.asarray(wax.getchannel("A"), dtype=np.float32)
    wax_arr = np.asarray(wax).astype(np.float32)
    wax_arr[..., :3] = wax_arr[..., :3] * 0.0 + np.array([196, 66, 64], dtype=np.float32)
    wax = Image.fromarray(wax_arr.astype(np.uint8), "RGBA")
    tile.alpha_composite(wax)
    tile.alpha_composite(body)
    # embossed ring + inner dashed ring + gloss
    deco = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    dd = ImageDraw.Draw(deco)
    dd.ellipse([N * 0.175, N * 0.175, N * 0.825, N * 0.825], outline=_rgba("#FFE1C8", 0.62), width=max(2, round(N * 0.024)))
    for i in range(24):
        a0 = i * 15 + 2
        dd.arc([N * 0.215, N * 0.215, N * 0.785, N * 0.785], a0, a0 + 7, fill=_rgba("#FFE6D2", 0.55), width=max(1, round(N * 0.012)))
    tile.alpha_composite(deco)
    gloss = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(gloss).arc([N * 0.15, N * 0.15, N * 0.85, N * 0.85], 202, 286, fill=(255, 255, 255, 120), width=max(2, round(N * 0.042)))
    tile.alpha_composite(gloss.filter(ImageFilter.GaussianBlur(N * 0.012)))
    # 喵
    f = _font("cn_b", int(round(N * 0.385)))
    txt = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    td = ImageDraw.Draw(txt)
    td.text((c, c - N * 0.004), "喵", font=f, fill=_rgba("#FFF7EC", 0.98), anchor="mm")
    # soft emboss shadow first, then cream text
    em = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(em).text((c, c + N * 0.02), "喵", font=f, fill=_rgba("#7C1F2C", 0.45), anchor="mm")
    tile.alpha_composite(em.filter(ImageFilter.GaussianBlur(N * 0.012)))
    tile.alpha_composite(txt)
    return tile.resize((logical * 2, logical * 2), Image.Resampling.LANCZOS)


_ICON_COLORS = {
    "shield": ("#5E9AFF", "#3A73E8", "#1F49B4", "#15358A"),
    "flame": ("#FFB061", "#F67B4B", "#D84A38", "#A52F34"),
    "sliders": ("#4DD4BF", "#1FAF9A", "#0C8679", "#075E61"),
    "snow": ("#A091F6", "#7B6AE0", "#5946BE", "#3B2C92"),
}


@lru_cache(maxsize=16)
def _icon_tile(kind: str = "shield", logical: int = 24) -> Image.Image:
    """Glossy rounded-square tone tile with a white pictogram."""
    K = 8
    N = logical * K
    c = N / 2.0
    cols = _ICON_COLORS.get(kind, _ICON_COLORS["shield"])
    tile = _round_gradient(N, N, N * 0.325, [(0.0, cols[0]), (0.48, cols[1]), (1.0, cols[2])], 128)
    # soft top gloss
    gloss = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(gloss).ellipse([N * 0.06, -N * 0.30, N * 0.94, N * 0.52], fill=(255, 255, 255, 72))
    ga = np.asarray(gloss.getchannel("A"), dtype=np.float32) * (np.asarray(_round_mask(N, N, N * 0.325), dtype=np.float32) / 255.0)
    gloss.putalpha(Image.fromarray(ga.astype(np.uint8), "L"))
    tile.alpha_composite(gloss.filter(ImageFilter.GaussianBlur(N * 0.03)))
    # inner highlight rim
    rim = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle([N * 0.045, N * 0.045, N * 0.955, N * 0.955], radius=N * 0.29,
                                          outline=(255, 255, 255, 80), width=max(2, round(N * 0.022)))
    tile.alpha_composite(rim)
    glyph = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glyph)
    white = (255, 255, 255, 248)
    deep = _rgba(cols[3], 0.95)
    if kind == "shield":
        pts = [(c - N * 0.205, c - N * 0.24), (c + N * 0.205, c - N * 0.24), (c + N * 0.235, c + N * 0.035),
               (c + N * 0.165, c + N * 0.20), (c, c + N * 0.305), (c - N * 0.165, c + N * 0.20), (c - N * 0.235, c + N * 0.035)]
        sm = Image.new("L", (N, N), 0)
        ImageDraw.Draw(sm).polygon([(round(x), round(y)) for x, y in pts], fill=255)
        layer = _linear_rgba(N, N, [(0.0, "#FFFFFF"), (1.0, "#DCE9FF")], 100)
        layer.putalpha(Image.fromarray((np.asarray(layer.getchannel("A"), dtype=np.float32) * (np.asarray(sm, dtype=np.float32) / 255.0)).astype(np.uint8), "L"))
        glyph.alpha_composite(layer)
        gd.polygon(_star_points(c, c - N * 0.005, N * 0.108, N * 0.042, 4, -math.pi / 2), fill=deep)
        # tiny gold sparkle at the shield's shoulder
        gd.polygon(_sparkle_points(c + N * 0.03, c - N * 0.21, N * 0.045, 0.24), fill=_rgba("#FFE6A6", 0.96))
    elif kind == "flame":
        pts = _bezier([(c + N * 0.045, c - N * 0.30), (c + N * 0.12, c - N * 0.16), (c + N * 0.245, c - N * 0.04),
                       (c + N * 0.24, c + N * 0.10), (c + N * 0.17, c + N * 0.255), (c, c + N * 0.30)], 13)
        pts += _bezier([(c, c + N * 0.30), (c - N * 0.18, c + N * 0.25), (c - N * 0.245, c + N * 0.10),
                        (c - N * 0.21, c - N * 0.035), (c - N * 0.135, c - N * 0.095), (c - N * 0.085, c - N * 0.20)], 13)[1:]
        pts += _bezier([(c - N * 0.085, c - N * 0.20), (c - N * 0.045, c - N * 0.08), (c + N * 0.01, c - N * 0.085),
                         (c + N * 0.045, c - N * 0.30)], 13)[1:]
        sm = Image.new("L", (N, N), 0)
        ImageDraw.Draw(sm).polygon([(round(x), round(y)) for x, y in pts], fill=255)
        layer = _linear_rgba(N, N, [(0.0, "#FFFFFF"), (0.6, "#FFF3E4"), (1.0, "#FFDCC4")], 100)
        layer.putalpha(Image.fromarray((np.asarray(layer.getchannel("A"), dtype=np.float32) * (np.asarray(sm, dtype=np.float32) / 255.0)).astype(np.uint8), "L"))
        glyph.alpha_composite(layer)
        inner = _bezier([(c + N * 0.015, c - N * 0.03), (c + N * 0.095, c + N * 0.07), (c + N * 0.10, c + N * 0.155),
                          (c + N * 0.045, c + N * 0.215), (c, c + N * 0.225)], 10)
        inner += _bezier([(c, c + N * 0.225), (c - N * 0.095, c + N * 0.19), (c - N * 0.105, c + N * 0.10),
                           (c - N * 0.035, c + N * 0.035), (c + N * 0.015, c - N * 0.03)], 10)[1:]
        gd.polygon([(round(x), round(y)) for x, y in inner], fill=_rgba("#F06F45", 0.88))
    elif kind == "sliders":
        ww = max(3, round(N * 0.062))
        for yy, kx in ((-0.175, 0.075), (0.0, -0.095), (0.175, 0.115)):
            y = c + N * yy
            gd.line([(c - N * 0.245, y), (c + N * 0.245, y)], fill=white, width=ww)
            gd.ellipse([c + N * kx - N * 0.085, y - N * 0.085, c + N * kx + N * 0.085, y + N * 0.085], fill=(255, 255, 255, 255))
            gd.ellipse([c + N * kx - N * 0.032, y - N * 0.032, c + N * kx + N * 0.032, y + N * 0.032], fill=_rgba(cols[3], 0.96))
    elif kind == "snow":
        ww = max(3, round(N * 0.058))
        for ang in (0, 60, 120):
            rad = math.radians(ang - 90)
            dx, dy = math.cos(rad), math.sin(rad)
            gd.line([(c - dx * N * 0.25, c - dy * N * 0.25), (c + dx * N * 0.25, c + dy * N * 0.25)], fill=white, width=ww)
            for side in (-1, 1):
                bx, by = c + dx * N * 0.225 * side, c + dy * N * 0.225 * side
                for ba in (-48, 48):
                    br = math.radians(ang - 90 + ba)
                    ex, ey = bx + math.cos(br) * N * 0.10 * side, by + math.sin(br) * N * 0.10 * side
                    gd.line([(bx, by), (ex, ey)], fill=white, width=max(2, round(N * 0.045)))
            # dot caps
            gd.ellipse([c + dx * N * 0.25 - ww / 2, c + dy * N * 0.25 - ww / 2, c + dx * N * 0.25 + ww / 2, c + dy * N * 0.25 + ww / 2], fill=white)
        gd.ellipse([c - N * 0.062, c - N * 0.062, c + N * 0.062, c + N * 0.062], fill=_rgba(cols[3], 0.96))
        gd.ellipse([c - N * 0.028, c - N * 0.028, c + N * 0.028, c + N * 0.028], fill=(255, 255, 255, 245))
    tile.alpha_composite(glyph)
    return tile.resize((logical * 2, logical * 2), Image.Resampling.LANCZOS)


@lru_cache(maxsize=8)
def _stamp_tile(char: str = "兵", logical: int = 23, kind: str = "blue") -> Image.Image:
    """Tiny porcelain maker's chop tucked into the lower corner of a concept card."""
    K = 8
    N = logical * K
    cols = {
        "blue": ("#5B8EF6", "#3265DD", "#1B43A8", "#102E7E"),
        "red": ("#F58268", "#DB5142", "#AE3037", "#801F2D"),
    }.get(kind, ("#5B8EF6", "#3265DD", "#1B43A8", "#102E7E"))
    tile = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    tile.alpha_composite(_round_gradient(N, N, N * 0.19, [(0.0, cols[0]), (0.46, cols[1]), (0.82, cols[2]), (1.0, cols[3])], 118))
    # soft glaze bloom at the top-left
    gl = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(gl).ellipse([-N * 0.10, -N * 0.20, N * 0.78, N * 0.50], fill=(255, 255, 255, 74))
    ga = np.asarray(gl.getchannel("A"), dtype=np.float32) * (np.asarray(_round_mask(N, N, N * 0.19), dtype=np.float32) / 255.0)
    gl.putalpha(Image.fromarray(ga.clip(0, 255).astype(np.uint8), "L"))
    tile.alpha_composite(gl.filter(ImageFilter.GaussianBlur(N * 0.03)))
    # double frame: ivory hairline + fine inner gold
    ov = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.rounded_rectangle([N * 0.075, N * 0.075, N * 0.925, N * 0.925], radius=N * 0.125,
                         outline=(255, 255, 255, 196), width=max(2, round(N * 0.030)))
    od.rounded_rectangle([N * 0.150, N * 0.150, N * 0.850, N * 0.850], radius=N * 0.085,
                         outline=(255, 236, 194, 150), width=max(1, round(N * 0.018)))
    tile.alpha_composite(ov)
    # the character, gently embossed
    f = _font("cn_b", int(round(N * 0.52)))
    sh = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(sh).text((N / 2, N / 2 + N * 0.035), char, font=f, fill=_rgba(cols[3], 0.55), anchor="mm")
    tile.alpha_composite(sh.filter(ImageFilter.GaussianBlur(N * 0.012)))
    td = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ImageDraw.Draw(td).text((N / 2, N / 2 - N * 0.012), char, font=f, fill=_rgba("#FFFAEE", 0.98), anchor="mm")
    tile.alpha_composite(td)
    return tile.resize((logical * 2, logical * 2), Image.Resampling.LANCZOS)


# ============================================================================
#  Page layout + painting
# ============================================================================
def _dpx(v: float) -> int:
    return int(round(v * SS))


def _layout_atoms_paragraphs(paras: Sequence[str], atoms_fn: Any, max_w: float, lh: float,
                             para_gap: float = 0.0) -> tuple[list[dict[str, Any]], float]:
    """Wrap paragraphs into line items with top offsets; returns (items, total_height)."""
    items: list[dict[str, Any]] = []
    y = 0.0
    pending = 0.0
    started = False
    for para in paras:
        if not str(para).strip():
            if started:
                pending = para_gap
            continue
        wrapped = _wrap_atoms(atoms_fn(str(para)), max_w)
        for wi, wr in enumerate(wrapped):
            if wi == 0 and pending:
                y += pending
                pending = 0.0
            items.append({"atoms": wr, "top": y, "width": sum(a.width for a in wr)})
            y += lh
        started = True
    total = (items[-1]["top"] + lh) if items else 0.0
    return items, total


@lru_cache(maxsize=6)
def _bg_base_rgba(width: int, height: int, surface: str) -> Image.Image:
    """Cached snow-porcelain backdrop: sky washes, engraved astrolabe arcs, star dust."""
    W, H = int(width) * SS, int(height) * SS
    arr = np.asarray(_linear_rgba(W, H, [(0.0, "#FAFCFF"), (0.46, surface), (1.0, "#F1F7FE")], 90)).astype(np.float32)
    ys, xs = np.mgrid[0:H, 0:W].astype(np.float32)
    ux, uy = xs / W, ys / H
    washes = [
        (0.01, -0.02, 0.62, 0.38, "#CCE1FF", 0.62),
        (1.01, 0.00, 0.52, 0.30, "#FFE5D4", 0.42),
        (0.04, 0.97, 0.58, 0.36, "#D6F1EC", 0.42),
        (0.99, 0.98, 0.50, 0.34, "#F5E9D3", 0.24),
    ]
    for cx, cy, rx, ry, col, alpha in washes:
        d = np.sqrt(((ux - cx) / rx) ** 2 + ((uy - cy) / ry) ** 2)
        a = np.clip(1.0 - d, 0.0, 1.0) ** 2 * alpha
        c = np.array(_rgb(col), dtype=np.float32)
        arr[..., :3] = arr[..., :3] * (1.0 - a[..., None]) + c * a[..., None]
    arr[..., 3] = 255.0
    img = Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGBA")
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    ww = max(1, int(round(0.7 * SS)))
    for cx, cy, rad, a, col in (
        (width - 6.0, 2.0, 96.0, 0.11, "#B58C4F"),
        (width - 6.0, 2.0, 124.0, 0.07, "#5B7FBE"),
        (width - 6.0, 2.0, 158.0, 0.055, "#B58C4F"),
        (4.0, height - 6.0, 92.0, 0.07, "#5B9B98"),
    ):
        od.ellipse([(cx - rad) * SS, (cy - rad) * SS, (cx + rad) * SS, (cy + rad) * SS],
                   outline=_rgba(col, a), width=ww)
    for fx, fy, rr in ((0.028, 0.055, 1.3), (0.30, 0.026, 1.0), (0.52, 0.040, 1.25), (0.745, 0.030, 1.0),
                       (0.985, 0.30, 1.4), (0.018, 0.50, 1.15), (0.985, 0.56, 1.0), (0.025, 0.74, 1.25),
                       (0.40, 0.47, 1.0), (0.97, 0.80, 1.2)):
        pts = [(x * SS, y * SS) for x, y in _sparkle_points(fx * width, fy * height, rr * 2.6, 0.18)]
        od.polygon(pts, fill=_rgba("#E7C989", 0.55))
    for cx, cy, rr, col, a in ((width - 8.5, 8.5, 4.2, "#D7B06C", 0.80), (PAGE_MX + 2.0, height - 9.0, 3.4, "#8FB4EA", 0.70),
                               (width - 6.5, height - 12.0, 2.4, "#D7B06C", 0.75)):
        od.polygon([(x * SS, y * SS) for x, y in _sparkle_points(cx, cy, rr, 0.18)], fill=_rgba(col, a))
    img.alpha_composite(ov)
    return img


_CARD_TONES: dict[str, dict[str, Any]] = {
    "strength": {
        "name": "cobalt", "emblem": "strength",
        "shadow": "#24478F", "shadow_alpha": 0.16,
        "fill": [(0.0, "#F9FCFF"), (0.46, "#EEF6FF"), (1.0, "#DDECFF")], "angle": 110.0,
        "washes": [
            {"cx": 0.12, "cy": 0.06, "rx": 0.62, "ry": 0.60,
             "stops": [(0.0, _rgba("#FFFFFF", 0.92)), (0.55, _rgba("#FFFFFF", 0.42)), (1.0, _rgba("#FFFFFF", 0.0))]},
            {"cx": 0.96, "cy": 1.02, "rx": 0.52, "ry": 0.58,
             "stops": [(0.0, _rgba("#9EC4FF", 0.46)), (0.6, _rgba("#B7D4FF", 0.16)), (1.0, _rgba("#B7D4FF", 0.0))]},
            {"cx": 0.05, "cy": 0.94, "rx": 0.46, "ry": 0.42,
             "stops": [(0.0, _rgba("#CCE8FF", 0.40)), (1.0, _rgba("#CCE8FF", 0.0))]},
        ],
        "border": [(0.0, "#FFFFFF"), (0.42, "#D4E4FB"), (1.0, "#8FB4EC")],
        "eyebrow": "#2B58BC", "caption": "综合国力", "body": "#203655",
        "rule": "#6E9CE6", "orn": "#3D6FD5", "num_tint": "#DCEBFF",
    },
    "anger": {
        "name": "vermilion", "emblem": "anger",
        "shadow": "#8C4A2E", "shadow_alpha": 0.14,
        "fill": [(0.0, "#FFFBF6"), (0.46, "#FFF2E7"), (0.82, "#FFE8DA"), (1.0, "#FBE9DE")], "angle": 110.0,
        "washes": [
            {"cx": 0.10, "cy": 0.05, "rx": 0.62, "ry": 0.60,
             "stops": [(0.0, _rgba("#FFFFFF", 0.92)), (0.55, _rgba("#FFFFFF", 0.40)), (1.0, _rgba("#FFFFFF", 0.0))]},
            {"cx": 0.94, "cy": 0.02, "rx": 0.55, "ry": 0.50,
             "stops": [(0.0, _rgba("#FFC894", 0.55)), (0.6, _rgba("#FFD5AE", 0.18)), (1.0, _rgba("#FFD5AE", 0.0))]},
            {"cx": 0.96, "cy": 1.00, "rx": 0.55, "ry": 0.62,
             "stops": [(0.0, _rgba("#8FD8C6", 0.52)), (0.55, _rgba("#ACE2D4", 0.22)), (1.0, _rgba("#ACE2D4", 0.0))]},
        ],
        "border": [(0.0, "#FFFFFF"), (0.45, "#F4DCC5"), (1.0, "#DDB596")],
        "eyebrow": "#AE452C", "caption": "愤怒门槛", "body": "#2B3448",
        "rule": "#E29B76", "orn": "#D9623F", "num_tint": "#FFE5D2",
    },
}

_FACTOR_TONES: list[dict[str, str]] = [
    {"icon": "shield", "label": "#1D49B0", "main": "#3D74E8", "light": "#8DB3FF", "deep": "#1F48AD",
     "tint": "#EAF3FF", "border": "#C6DAF8", "shadow": "#315AA8"},
    {"icon": "flame", "label": "#AE402A", "main": "#EB7048", "light": "#FFB283", "deep": "#C64B32",
     "tint": "#FFF1E8", "border": "#F3D1BD", "shadow": "#9D4C2C"},
    {"icon": "sliders", "label": "#0A6C61", "main": "#1FAE9A", "light": "#6ED9C8", "deep": "#0E8879",
     "tint": "#E9F9F5", "border": "#BCE5DD", "shadow": "#1B7E72"},
    {"icon": "snow", "label": "#4E3EA8", "main": "#816FE0", "light": "#B9ADF8", "deep": "#5C4ABF",
     "tint": "#F2EFFF", "border": "#D8D1F4", "shadow": "#5E4DB6"},
]


class _Renderer:
    """One-shot page layout + painter.  Create, call render(), keep meta for QA."""

    def __init__(self, guide: dict[str, Any], width: int, theme: dict[str, Any]):
        self.guide = guide if isinstance(guide, dict) else {}
        self.width = int(width)
        self.theme = theme if isinstance(theme, dict) else LIGHT
        self.M = PAGE_MX
        self.usable = self.width - 2.0 * self.M
        self.blocks: list[dict[str, Any]] = []
        self.decor: list[dict[str, Any]] = []
        self._ov_id = 0
        # fonts (device pixels = 2 * logical px)
        self.f_cn12 = _font("cn", 24)
        self.f_cn_b12 = _font("cn_b", 24)
        self.f_cn115 = _font("cn", 23)
        self.f_cn_b115 = _font("cn_b", 23)
        self.f_arrow = _font("cn_b", 16)
        self.f_source = _font("cn", 20)
        self.f_note = _font("cn", 19)
        self.f_link = _font("cn_b", 23)
        self._prepare()
        self.W, self.H = _dpx(self.width), _dpx(self.height)
        self.img = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        self.draw = ImageDraw.Draw(self.img)

    # ------------------------------------------------------------------ layout
    def _card_role(self, card: dict[str, Any]) -> str:
        key = str(card.get("key") or "")
        if key == "anger":
            return "anger"
        if key == "strength":
            return "strength"
        tone = str(card.get("tone") or "")
        return "anger" if tone in ("warn", "bad") else "strength"

    def _body_items(self, text: str, role: str, max_w: float) -> tuple[list[dict[str, Any]], float]:
        rules = _rules_for(role, self.f_cn12, self.f_cn_b12, 24)
        body_color = _rgba(_CARD_TONES[role]["body"], 0.98)
        paras = text.split("\n") if text else []
        return _layout_atoms_paragraphs(
            paras,
            lambda p: _build_atoms(p, self.f_cn12, body_color, rules),
            max_w, BODY_LH, PARA_GAP,
        )

    def _derive_formula(self, role: str, title: str, body: str) -> dict[str, str]:
        """Big decorative formula, derived from the live copy rather than hard-coded.

        * strength: the S(X)-style symbol mentioned in title/body.
        * anger: ``out1 − threshold → 0`` read from ``max(0, out1 − N)`` when present.
        """
        text = (title or "") + "\n" + (body or "")
        if role == "strength":
            m = re.search(r"\b([A-Za-z])\(X\)", text)
            return {"kind": "kw", "text": m.group(0) if m else "S(X)"}
        m = re.search(r"max\(\s*(\d+)\s*,\s*([A-Za-z]+\d*)\s*[−\-–—]\s*(\d+)\s*\)", text)
        if m:
            floor, lhs, threshold = m.group(1), m.group(2), m.group(3)
        else:
            m2 = re.search(r"([A-Za-z]+\d*)\s*[−\-–—]\s*(\d+)", text)
            floor, lhs, threshold = ("0", m2.group(1), m2.group(2)) if m2 else ("0", "out1", "750")
        return {"kind": "eq", "floor": floor, "lhs": lhs, "threshold": threshold}

    def _prepare(self) -> None:
        guide = self.guide
        y = 8.0
        self.mast_top = y
        self.mast_h = 30.0
        y += self.mast_h

        # ---- hero concept cards (two per row; normally exactly two)
        cards = [c for c in (guide.get("cards") or []) if isinstance(c, dict)]
        self.card_rows: list[dict[str, Any]] = []
        self.hero_top = y
        if cards:
            y += 5.0
            self.hero_top = y
            for rs in range(0, len(cards), 2):
                row_cards = cards[rs:rs + 2]
                n = len(row_cards)
                gap = CARD_GAP if n > 1 else 0.0
                cw = (self.usable - gap * (n - 1)) / n
                inner_w = cw - 2.0 * CARD_PAD
                title_x_off = CARD_PAD + 58.0 + 9.0
                title_col_w = inner_w - 58.0 - 9.0
                items: list[dict[str, Any]] = []
                for ci, card in enumerate(row_cards):
                    idx = rs + ci
                    role = self._card_role(card)
                    title = str(card.get("title") or "").strip()
                    body = str(card.get("body") or "").strip()
                    body_items, body_h = self._body_items(body, role, inner_w)
                    items.append({
                        "idx": idx, "key": str(card.get("key") or ""), "role": role, "tone": _CARD_TONES[role],
                        "title": title, "body": body, "body_items": body_items, "body_h": body_h,
                        "formula": self._derive_formula(role, title, body),
                    })
                body_h = max((it["body_h"] for it in items), default=0.0)
                row_h = 12.0 + 62.0 + 6.0 + 1.0 + 7.0 + body_h + 12.0
                self.card_rows.append({
                    "items": items, "n": n, "cw": cw, "gap": gap, "text_w": inner_w,
                    "title_x_off": title_x_off, "title_col_w": title_col_w,
                    "top": y, "height": row_h, "body_h": body_h,
                })
                y += row_h
            self.hero_bottom = y
        else:
            self.hero_bottom = y

        # ---- cute line ribbon
        self.cute_line = str(guide.get("cute_line") or "").strip()
        self.has_cute = bool(self.cute_line)
        self.cute_top = y
        self.cute_h = CUTE_H
        if self.has_cute:
            y += 9.0
            self.cute_top = y
            y += self.cute_h

        # ---- factors: "what moves it" ledger rows
        self.factors = [f for f in (guide.get("factors") or []) if isinstance(f, dict)]
        self.fhead_top = y
        self.fhead_h = 21.0
        self.rows: list[dict[str, Any]] = []
        self.rows_top = y
        self.rows_bottom = y
        self.factor_text_w = self.usable - 38.0 - 5.0
        if self.factors:
            y += 11.5
            self.fhead_top = y
            y += self.fhead_h
            y += 5.5
            self.rows_top = y
            for i, fac in enumerate(self.factors):
                label = str(fac.get("label") or "").strip()
                text = str(fac.get("text") or "").strip()
                tone = _FACTOR_TONES[i % len(_FACTOR_TONES)]
                rules = _rules_for("factor", self.f_cn115, self.f_cn_b115, 23)
                body_atoms = _build_atoms(text, self.f_cn115, _rgba("#263955", 0.98), rules) if text else []
                prefix: list[_Atom] = []
                if label:
                    prefix.append(_Atom(label, self.f_cn_b12, _rgba(tone["label"]), style="term"))
                    prefix.append(_Atom(" ", self.f_cn115, _rgba(INK), style="marker"))
                    prefix.append(_Atom("→", self.f_arrow, _rgba("#B4853F", 0.96), style="marker"))
                    prefix.append(_Atom(" ", self.f_cn115, _rgba(INK), style="marker"))
                all_atoms = prefix + body_atoms
                for a in all_atoms:
                    if not a.width:
                        a.width = (float(a.font.getlength(a.text)) / SS) if a.text else 0.0
                wrapped = _wrap_atoms(all_atoms, self.factor_text_w) if all_atoms else []
                items = []
                yy = 0.0
                for wr in wrapped:
                    items.append({"atoms": wr, "top": yy, "width": sum(a.width for a in wr)})
                    yy += FACTOR_LH
                items_h = ((items[-1]["top"] + FACTOR_LH) if items else 0.0)
                row_h = max(2.0 * FACTOR_PAD + items_h, FACTOR_TILE + 2.4)
                self.rows.append({
                    "idx": i, "label": label, "text": text, "tone": tone, "items": items,
                    "top": y, "height": row_h, "items_h": items_h,
                })
                y += row_h
                if i < len(self.factors) - 1:
                    y += FACTOR_GAP
            self.rows_bottom = y

        # ---- footer: source line (left) + unlinked "详细说明（暂未接入）" (right)
        link = guide.get("link") if isinstance(guide.get("link"), dict) else {}
        self.link_label = str((link or {}).get("label") or "详细说明").strip()
        self.link_note = str((link or {}).get("note") or "暂未接入").strip()
        self.link_note_drawn = ("（" + self.link_note + "）") if self.link_note else ""
        self.source_line = str(guide.get("source_line") or "").strip()
        self.has_footer = bool(self.source_line or self.link_label or self.link_note)
        prof = self.f_link.getlength(self.link_label) / SS if self.link_label else 0.0
        nw = self.f_note.getlength(self.link_note_drawn) / SS if self.link_note_drawn else 0.0
        self.link_label_w = float(prof)
        self.link_note_w = float(nw)
        self.link_block_w = (13.0 + 4.5 if self.link_label else 0.0) + self.link_label_w + (2.5 if self.link_note_drawn and self.link_label else 0.0) + self.link_note_w
        right_reserve = (self.link_block_w + 18.0) if self.link_block_w else 0.0
        source_max_w = self.usable - (18.0 if self.source_line else 0.0) - right_reserve
        self.source_max_w = max(80.0, source_max_w)
        if self.source_line:
            self.source_items, self.source_h = _layout_atoms_paragraphs(
                self.source_line.split("\n"),
                lambda p: _build_atoms(p, self.f_source, _rgba("#566C8B", 0.98)),
                self.source_max_w, 14.8, 2.0,
            )
        else:
            self.source_items, self.source_h = [], 0.0
        self.footer_line_y = y
        self.footer_top = y
        self.footer_h = 0.0
        if self.has_footer:
            y += 9.0
            self.footer_line_y = y
            y += 6.0
            self.footer_top = y
            self.footer_h = max(self.source_h if self.source_line else 0.0, 18.0 if self.link_block_w else 0.0)
            y += self.footer_h
        self.content_bottom = y
        self.height = int(math.ceil(y + 8.5))

    # ------------------------------------------------------------- primitives
    def _i(self, v: float) -> int:
        return int(round(v * SS))

    def _overlay(self, x0: float, y0: float, x1: float, y1: float) -> tuple[Image.Image, ImageDraw.ImageDraw, float, float]:
        """Blank local RGBA layer covering logical box; returns (layer, draw, ox_px, oy_px)."""
        ox, oy = self._i(math.floor(x0)) - 2, self._i(math.floor(y0)) - 2
        ex, ey = self._i(math.ceil(x1)) + 3, self._i(math.ceil(y1)) + 3
        layer = Image.new("RGBA", (max(1, ex - ox), max(1, ey - oy)), (0, 0, 0, 0))
        return layer, ImageDraw.Draw(layer), ox, oy

    def _put(self, layer: Image.Image, ox: int, oy: int) -> None:
        self.img.alpha_composite(layer, (max(0, ox), max(0, oy)), (max(0, -ox), max(0, -oy)))

    def line(self, pts: Sequence[tuple[float, float]], fill: tuple[int, int, int, int], width: float = 1.0,
             caps: bool = True) -> None:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        pad = width + 2
        layer, ld, ox, oy = self._overlay(min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)
        wpx = max(1, int(round(width * SS)))
        dpts = [(x * SS - ox, y * SS - oy) for x, y in pts]
        ld.line(dpts, fill=fill, width=wpx, joint="curve")
        if caps:
            for (x, y) in (dpts[0], dpts[-1]):
                ld.ellipse([x - wpx / 2.0, y - wpx / 2.0, x + wpx / 2.0, y + wpx / 2.0], fill=fill)
        self._put(layer, ox, oy)

    def poly(self, pts: Sequence[tuple[float, float]], fill: tuple[int, int, int, int]) -> None:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        layer, ld, ox, oy = self._overlay(min(xs) - 1, min(ys) - 1, max(xs) + 1, max(ys) + 1)
        ld.polygon([(x * SS - ox, y * SS - oy) for x, y in pts], fill=fill)
        self._put(layer, ox, oy)

    def ellipse(self, cx: float, cy: float, rx: float, ry: float | None = None, fill: Any = None,
                outline: Any = None, width: float = 1.0, rot: float = 0.0) -> None:
        ry = rx if ry is None else ry
        rr = max(rx, ry)
        layer, ld, ox, oy = self._overlay(cx - rr - width - 1, cy - rr - width - 1, cx + rr + width + 1, cy + rr + width + 1)
        box = [cx * SS - rx * SS - ox, cy * SS - ry * SS - oy, cx * SS + rx * SS - ox, cy * SS + ry * SS - oy]
        if abs(rot) < 1e-6:
            if fill is not None:
                ld.ellipse(box, fill=fill)
            if outline is not None:
                ld.ellipse(box, outline=outline, width=max(1, int(round(width * SS))))
        else:
            pts = []
            for k in range(48):
                ang = 2 * math.pi * k / 48
                px_, py_ = math.cos(ang) * rx, math.sin(ang) * ry
                qx, qy = _rot((px_, py_), 0, 0, rot)
                pts.append((cx + qx, cy + qy))
            layer, ld, ox, oy = self._overlay(cx - rr - width - 1, cy - rr - width - 1, cx + rr + width + 1, cy + rr + width + 1)
            dpts = [(x * SS - ox, y * SS - oy) for x, y in pts]
            if fill is not None:
                ld.polygon(dpts, fill=fill)
            if outline is not None:
                ld.line(dpts + [dpts[0]], fill=outline, width=max(1, int(round(width * SS))), joint="curve")
        self._put(layer, ox, oy)

    def sparkle(self, cx: float, cy: float, r: float, color: Any = None, pinch: float = 0.20,
                alpha: float = 1.0, rot: float = 0.0, glow: float = 0.0) -> None:
        if color is None:
            col = _rgba("#FFE7AD", alpha)
        elif isinstance(color, str):
            col = _rgba(color, alpha)
        else:
            col = _with_alpha(tuple(color), alpha)
        rot_rad = math.radians(rot)
        pts = _sparkle_points(cx, cy, r, pinch, rot=rot_rad)
        if glow > 0:
            g = _rgba(col, 0.55)
            for k in range(8):
                pass
            layer, ld, ox, oy = self._overlay(cx - r * 2.2, cy - r * 2.2, cx + r * 2.2, cy + r * 2.2)
            ld.polygon([(x * SS - ox, y * SS - oy) for x, y in _sparkle_points(cx, cy, r * 1.75, 0.30, rot=rot_rad)], fill=g)
            layer = layer.filter(ImageFilter.GaussianBlur(max(0.6, r * SS * glow)))
            self._put(layer, ox, oy)
        self.poly(pts, col)

    def shadow(self, box: Sequence[float], radius: float, blur: float = 6.0, offset: tuple[float, float] = (0.0, 2.0),
               color: str = "#1B2E52", alpha: float = 0.16, ellipse: bool = False) -> None:
        x0, y0, x1, y1 = box
        pad = max(2.0, blur * 2.6)
        bx0, by0 = x0 - pad, y0 - pad
        bx1, by1 = x1 + pad, y1 + pad
        w, h = max(1, self._i(bx1 - bx0)), max(1, self._i(by1 - by0))
        mask = Image.new("L", (w, h), 0)
        md = ImageDraw.Draw(mask)
        bx = [self._i(pad), self._i(pad), self._i(pad + (x1 - x0)), self._i(pad + (y1 - y0))]
        if ellipse:
            md.ellipse(bx, fill=255)
        else:
            md.rounded_rectangle(bx, radius=self._i(radius), fill=255)
        if blur > 0:
            mask = mask.filter(ImageFilter.GaussianBlur(max(0.1, blur * SS)))
        a = (np.asarray(mask, dtype=np.float32) * alpha).clip(0, 255).astype(np.uint8)
        r, g, b = _rgb(color)
        tile = np.zeros((h, w, 4), dtype=np.uint8)
        tile[..., 0], tile[..., 1], tile[..., 2] = r, g, b
        tile[..., 3] = a
        self._put(Image.fromarray(tile, "RGBA"), self._i(bx0 + offset[0]), self._i(by0 + offset[1]))

    # ------------------------------------------------------------- text drawing
    def plain(self, x: float, baseline: float, text: str, font: Any, color: Any, anchor: str = "ls",
              spacing: float = 0.0, log: bool = True, kind: str = "decor") -> float:
        """Draw plain (opaque) text at a baseline; returns logical advance.  spacing in logical px."""
        if not text:
            return 0.0
        if spacing:
            pen = self._i(x)
            md = self.draw
            for ch in text:
                md.text((pen, self._i(baseline)), ch, font=font, fill=color, anchor="ls")
                pen += font.getlength(ch) + spacing * SS
            adv = (pen - self._i(x)) / SS - spacing
        else:
            self.draw.text((self._i(x), self._i(baseline)), text, font=font, fill=color, anchor="ls")
            adv = font.getlength(text) / SS
        if log:
            self.decor.append({"text": text, "x": round(x, 2), "baseline": round(baseline, 2), "kind": kind})
        return adv

    def text_top(self, x: float, ink_top: float, text: str, font: Any, color: Any, spacing: float = 0.0,
                 log: bool = True, kind: str = "decor") -> tuple[float, float]:
        """Draw a single line placing its ink-top at logical ``ink_top``; returns (width, ink_height)."""
        bbox = font.getbbox(text if not spacing else text[:1], anchor="ls")
        baseline = ink_top - bbox[1] / SS
        adv = self.plain(x, baseline, text, font, color, spacing=spacing, log=log, kind=kind)
        hgt = (bbox[3] - bbox[1]) / SS
        return adv, hgt

    def mid_text(self, x: float, cy: float, text: str, font: Any, color: Any, anchor: str = "lm",
                 spacing: float = 0.0, log: bool = True, kind: str = "decor") -> float:
        """Draw a single line vertically centred on ``cy`` (anchor l/r/m)."""
        bbox = font.getbbox(text, anchor="ls")
        baseline = cy - (bbox[1] + bbox[3]) / 2.0 / SS
        if spacing:
            adv = self.plain(x, baseline, text, font, color, spacing=spacing, log=log, kind=kind)
        else:
            self.draw.text((self._i(x), self._i(baseline)), text, font=font, fill=color, anchor="ls")
            adv = font.getlength(text) / SS
            if log:
                self.decor.append({"text": text, "x": round(x, 2), "baseline": round(baseline, 2), "kind": kind})
        return adv

    def grad_text(self, x: float, baseline: float, text: str, font: Any, stops: Sequence[tuple[float, Any]],
                  angle: float = 0.0, spacing: float = 0.0) -> float:
        """Gradient-filled text via a local mask.  Returns logical advance."""
        if not text:
            return 0.0
        adv = 0.0
        if spacing:
            adv = sum(font.getlength(ch) for ch in text) / SS + spacing * (len(text) - 1)
        else:
            adv = font.getlength(text) / SS
        left = self._i(x - font.size * 0.35) - 2
        top = self._i(baseline - font.size * 1.35) - 2
        right = self._i(x + adv + font.size * 0.35) + 2
        bottom = self._i(baseline + font.size * 0.55) + 2
        w, h = max(1, right - left), max(1, bottom - top)
        mask = Image.new("L", (w, h), 0)
        md = ImageDraw.Draw(mask)
        if spacing:
            pen = x * SS - left
            for ch in text:
                md.text((int(round(pen)), self._i(baseline) - top), ch, font=font, fill=255, anchor="ls")
                pen += font.getlength(ch) + spacing * SS
        else:
            md.text((self._i(x) - left, self._i(baseline) - top), text, font=font, fill=255, anchor="ls")
        grad = _linear_rgba(w, h, stops, angle)
        arr = np.asarray(grad).astype(np.float32)
        arr[..., 3] = arr[..., 3] * (np.asarray(mask, dtype=np.float32) / 255.0)
        self._put(Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGBA"), left, top)
        return float(adv)

    def _draw_atoms(self, atoms: Sequence[_Atom], x: float, top: float) -> None:
        """Draw wrapped rich atoms in one line; baseline is shared across fonts."""
        baseline_px = self._i(top) + 25
        pen = x * SS
        for a in atoms:
            if not a.text:
                continue
            if a.text.strip():
                self.draw.text((int(round(pen)), baseline_px), a.text, font=a.font, fill=a.color, anchor="ls")
            pen += float(a.font.getlength(a.text))

    def _block(self, block_id: str, kind: str, source: str, rect: Sequence[float], lines: list[dict[str, Any]],
               font_px: float, line_h: float, **extra: Any) -> None:
        rec = {
            "id": block_id, "kind": kind, "source": source,
            "rect": [round(float(v), 2) for v in rect],
            "lines": lines, "font_px": font_px, "line_height": line_h,
        }
        rec.update(extra)
        self.blocks.append(rec)

    def _line_rec(self, text: str, x: float, top: float, width: float) -> dict[str, Any]:
        return {"text": text, "x": round(float(x), 2), "top": round(float(top), 2), "width": round(float(width), 2)}

    # ------------------------------------------------------------- background
    def paint_background(self) -> None:
        surface = str(self.theme.get("surface") or "#F8FAFE")
        self.img = _bg_base_rgba(self.width, self.height, surface).copy()
        self.draw = ImageDraw.Draw(self.img)

    # ------------------------------------------------------------- masthead
    def paint_masthead(self) -> None:
        y = self.mast_top
        cy = y + self.mast_h / 2.0
        self._put_tile(_mini_star_tile(30), self.M - 1.0, y - 0.5)
        title_font = _font("cn_b", 40)
        title = "星盘手札"
        tx = self.M + 38.0
        baseline = cy + 10.6
        adv = self.grad_text(tx, baseline, title, title_font, [(0.0, "#152B55"), (0.55, "#22468F"), (1.0, "#2E62CC")],
                             90.0, spacing=1.7)
        self.decor.append({"text": title, "x": round(tx, 2), "baseline": round(baseline, 2), "kind": "title"})
        # little gold sparkle kissing the title
        self.sparkle(tx + adv + 2.5, y + 5.0, 4.0, "#E5BD74", pinch=0.19, alpha=0.95)
        # thin gold divider
        dx = tx + adv + 12.5
        self.line([(dx, cy - 7.5), (dx, cy + 7.5)], _rgba("#D5B171", 0.9), 0.8)
        # subtitle
        sub = "国力与愤怒 · 图解读本"
        self.mid_text(dx + 8.5, cy + 0.2, sub, _font("cn_b", 20), _rgba("#5B7190", 0.98), spacing=0.5, kind="subtitle")

        # right ivory pill: issue tag (decorative)
        pill_text = "EU4 · 观星札记"
        pf = _font("cn_b", 18)
        tw = pf.getlength(pill_text) / SS + 0.35 * (len(pill_text) - 1)
        ph, pr = 21.0, 10.5
        pw = 10.0 + 8.0 + 4.0 + tw + 10.5
        px0 = self.width - self.M - pw
        py0 = cy - ph / 2.0
        self.shadow([px0, py0, px0 + pw, py0 + ph], pr, 3.0, (0.0, 1.2), "#7D5B28", 0.14)
        self.round_rect([px0, py0, px0 + pw, py0 + ph], pr, [(0.0, "#FFFEF8"), (1.0, "#FFF4DD")], 90,
                        outline=[(0.0, "#F1DCB4"), (1.0, _rgba("#D2AD73", 0.95))], outline_w=0.8)
        self.sparkle(px0 + 14.0, cy, 3.3, "#C4944B", pinch=0.20, alpha=0.95)
        self.mid_text(px0 + 21.5, cy + 0.1, pill_text, pf, _rgba("#7E5C28", 0.98), spacing=0.35, kind="pill")

    def _put_tile(self, tile: Image.Image, x: float, y: float) -> None:
        """Paste a 2x-resolution RGBA tile at logical (x, y)."""
        self.img.alpha_composite(tile, (self._i(x), self._i(y)))

    # ------------------------------------------------------------- tile helpers
    def round_rect(self, box: Sequence[float], radius: float, stops: Sequence[tuple[float, Any]] | None = None,
                   angle: float = 90.0, tile: Image.Image | None = None, outline: Any = None,
                   outline_w: float = 1.0, opacity: float = 1.0) -> None:
        x0, y0, x1, y1 = box
        w, h = max(1, self._i(x1) - self._i(x0)), max(1, self._i(y1) - self._i(y0))
        if tile is None:
            tile = _linear_rgba(w, h, stops or [(0.0, "#FFFFFF"), (1.0, "#FFFFFF")], angle)
        elif tile.size != (w, h):
            tile = tile.resize((w, h), Image.Resampling.LANCZOS)
        mask = _round_mask(w, h, radius * SS).convert("L")
        rgba = tile.convert("RGBA")
        arr = np.asarray(rgba).astype(np.float32)
        arr[..., 3] *= np.asarray(mask, dtype=np.float32) / 255.0
        if opacity < 1.0:
            arr[..., 3] *= opacity
        rgba = Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGBA")
        if outline is not None:
            if isinstance(outline, (list, tuple)) and outline and isinstance(outline[0], (list, tuple)) and len(outline[0]) == 2:
                border = _linear_rgba(w, h, outline, angle)
            elif isinstance(outline, str):
                border = Image.new("RGBA", (w, h), _rgba(outline))
            elif isinstance(outline, (list, tuple)) and len(outline) == 4 and all(isinstance(v, (int, float)) for v in outline):
                border = Image.new("RGBA", (w, h), tuple(int(v) for v in outline))
            else:
                border = Image.new("RGBA", (w, h), outline)
            bm = Image.new("L", (w, h), 0)
            ImageDraw.Draw(bm).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius * SS, outline=255,
                                                width=max(1, int(round(outline_w * SS))))
            ba = np.asarray(border.getchannel("A"), dtype=np.float32) * (np.asarray(bm, dtype=np.float32) / 255.0)
            border.putalpha(Image.fromarray(ba.clip(0, 255).astype(np.uint8), "L"))
            rgba.alpha_composite(border)
        self.img.alpha_composite(rgba, (self._i(x0), self._i(y0)))

    def round_tile_from_parts(self, box: Sequence[float], radius: float, stops: Sequence[tuple[float, Any]],
                              angle: float = 90.0, washes: Sequence[dict[str, Any]] = (),
                              border: Sequence[tuple[float, Any]] | None = None, border_w: float = 1.0) -> None:
        """Rounded fill with radial washes and a gradient border (cards)."""
        x0, y0, x1, y1 = box
        w, h = max(1, self._i(x1) - self._i(x0)), max(1, self._i(y1) - self._i(y0))
        sphere = _linear_rgba(w, h, stops, angle)
        for wash in washes:
            rad = _radial_tile(w, h, wash["cx"], wash["cy"], wash["rx"], wash["ry"], wash["stops"])
            sphere.alpha_composite(rad)
        mask = _round_mask(w, h, radius * SS)
        arr = np.asarray(sphere).astype(np.float32)
        arr[..., 3] = np.minimum(255.0, arr[..., 3])
        arr[..., 3] *= np.asarray(mask, dtype=np.float32) / 255.0
        sphere = Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGBA")
        if border is not None:
            bt = _linear_rgba(w, h, border, 118.0)
            bm = Image.new("L", (w, h), 0)
            ImageDraw.Draw(bm).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius * SS, outline=255,
                                                width=max(1, int(round(border_w * SS))))
            ba = np.asarray(bt.getchannel("A"), dtype=np.float32) * (np.asarray(bm, dtype=np.float32) / 255.0)
            bt.putalpha(Image.fromarray(ba.clip(0, 255).astype(np.uint8), "L"))
            sphere.alpha_composite(bt)
        self.img.alpha_composite(sphere, (self._i(x0), self._i(y0)))

    def hgrad_line(self, x0: float, x1: float, y: float, stops: Sequence[tuple[float, Any]], thickness: float = 1.0) -> None:
        """Horizontal hairline filled with a left->right gradient."""
        w = max(1, self._i(x1 - x0))
        h = max(1, int(round(thickness * SS)))
        tile = _linear_rgba(w, h, stops, 0.0)
        self.img.alpha_composite(tile, (self._i(x0), self._i(y)))

    def center_text(self, cx: float, cy: float, text: str, font: Any, color: Any, spacing: float = 0.0,
                    log: bool = True, kind: str = "decor") -> float:
        """Draw one line centred both ways at (cx, cy); returns logical width."""
        bbox = font.getbbox(text if not spacing else text[:1], anchor="ls")
        if spacing:
            adv = sum(font.getlength(ch) for ch in text) / SS + spacing * max(0, len(text) - 1)
        else:
            adv = font.getlength(text) / SS
        baseline = cy - (bbox[1] + bbox[3]) / 2.0 / SS
        self.plain(cx - adv / 2.0, baseline, text, font, color, spacing=spacing, log=log, kind=kind)
        return adv

    # ------------------------------------------------------------- hero cards
    def _corner_motif(self, x: float, y: float, tone: dict[str, Any], role: str) -> None:
        """A small porcelain / sun-ring engraved motif in the card's top-right corner."""
        col = tone["orn"]
        cx, cy = x + 22.0, y + 10.0
        for rad, alpha, ww in ((24.0, 0.17, 0.75), (18.0, 0.24, 0.75), (12.0, 0.30, 0.75)):
            self.ellipse(cx, cy, rad, rad, outline=_rgba(col, alpha), width=ww)
        if role == "strength":
            # orbit tick + tiny star
            for ang in (38, 82, 132, 210):
                px_, py_ = cx + math.cos(math.radians(ang)) * 18.0, cy + math.sin(math.radians(ang)) * 18.0
                self.ellipse(px_, py_, 1.15, 1.15, fill=_rgba("#C49A52", 0.85))
            self.sparkle(cx - 6.0, cy + 5.0, 4.6, "#D3A557", pinch=0.20, alpha=0.90)
        else:
            # sun-burst motif
            for k in range(8):
                ang = k * math.pi / 4 + 0.15
                self.line([(cx + math.cos(ang) * 13.0, cy + math.sin(ang) * 13.0),
                           (cx + math.cos(ang) * 22.0, cy + math.sin(ang) * 22.0)], _rgba(col, 0.28), 0.75)
            self.sparkle(cx, cy, 5.0, "#D9A763", pinch=0.22, alpha=0.92)

    def paint_card(self, row: dict[str, Any], item: dict[str, Any], box: Sequence[float]) -> None:
        x0, y0, x1, y1 = box
        tone = item["tone"]
        role = item["role"]
        cw = x1 - x0

        # soft coloured drop shadow + a crisp contact shadow
        self.shadow(box, CARD_RADIUS, 7.5, (0.0, 3.2), tone["shadow"], tone["shadow_alpha"])
        self.shadow(box, CARD_RADIUS, 1.6, (0.0, 0.8), tone["shadow"], 0.10)
        self.round_tile_from_parts(box, CARD_RADIUS, tone["fill"], tone["angle"], tone["washes"], tone["border"], 1.05)
        # inner top glass highlight
        layer, ld, ox, oy = self._overlay(x0, y0, x1, y1)
        ld.rounded_rectangle([self._i(x0 + 2.0) - ox, self._i(y0 + 2.0) - oy, self._i(x1 - 2.0) - ox, self._i(y1 - 2.0) - oy],
                             radius=self._i(CARD_RADIUS - 2.0), outline=(255, 255, 255, 145), width=max(1, round(0.7 * SS)))
        self._put(layer.filter(ImageFilter.GaussianBlur(0.25 * SS)), ox, oy)
        # corner motif
        self._corner_motif(x1 - CARD_PAD - 30.0, y0 + 9.0, tone, role)

        # emblem
        emblem = _emblem_strength(58) if role == "strength" else _emblem_anger(58)
        self._put_tile(emblem, x0 + CARD_PAD, y0 + 11.0)

        h0 = y0 + 12.0
        col_x = x0 + row["title_x_off"]
        # eyebrow: CONCEPT 0n · 综合国力 / 愤怒门槛
        eb_font = _font("num_sb", 18)
        eb_text = f"CONCEPT {item['idx'] + 1:02d}"
        eb_bbox = eb_font.getbbox("CONCEPT", anchor="ls")
        eb_top = h0 + 1.0
        eb_base = eb_top - eb_bbox[1] / SS
        self.sparkle(col_x + 2.4, eb_top + 4.9, 2.8, "#C79B4C", pinch=0.20, alpha=0.92)
        w_eb = self.plain(col_x + 8.0, eb_base, eb_text, eb_font, _rgba(tone["eyebrow"], 0.96), spacing=0.72, kind="eyebrow")
        cap_font = _font("cn_b", 18)
        dot_x = col_x + 8.0 + w_eb + 3.2
        self.plain(dot_x, eb_base, "·", cap_font, _rgba(tone["eyebrow"], 0.72), kind="eyebrow")
        self.plain(dot_x + 6.0, eb_base, tone["caption"], cap_font, _rgba(tone["eyebrow"], 0.96), spacing=0.35, kind="eyebrow")

        # title
        title_font = _font("cn_b", 34)
        title = item["title"]
        t_ink_top = h0 + 14.2
        if title:
            tb = title_font.getbbox(title, anchor="ls")
            self.draw.text((self._i(col_x), self._i(t_ink_top - tb[1] / SS)), title, font=title_font, fill=_rgba(INK), anchor="ls")
            tw = title_font.getlength(title) / SS
            th = (tb[3] - tb[1]) / SS
            self._block(f"card:{item['idx']}:title", "card_title", title, [col_x, t_ink_top, min(x1 - CARD_PAD, col_x + tw), t_ink_top + th],
                        [self._line_rec(title, col_x, t_ink_top, tw)], 17.0, th)
        else:
            tw = 0.0

        # large formula / keyword
        baseline = h0 + 58.2
        fm = item["formula"]
        avail_w = row["title_col_w"] - 1.0
        if role == "strength":
            formula = fm["text"]
            fsize = 32.0
            ff = _font("num_sb", int(round(fsize * SS)))
            while ff.getlength(formula) / SS > avail_w and fsize > 16.0:
                fsize -= 1.0
                ff = _font("num_sb", int(round(fsize * SS)))
            fw = self.grad_text(col_x, baseline, formula, ff, [(0.0, "#143A96"), (0.42, "#2357D0"), (0.78, "#3D7EF5"), (1.0, "#2455C8")], 0.0)
            self.decor.append({"text": formula, "x": round(col_x, 2), "baseline": round(baseline, 2), "kind": "formula"})
            tag_text = tone["caption"]
            tag_font = _font("cn_b", 18)
            tag_w = sum(tag_font.getlength(ch) / SS for ch in tag_text) + 0.5 * max(0, len(tag_text) - 1)
            pill_h, pill_w = 17.0, tag_w + 14.0
            pill_x, pill_y = col_x + fw + 7.0, baseline - 16.4
            if pill_x + pill_w <= x1 - CARD_PAD:
                self.shadow([pill_x, pill_y, pill_x + pill_w, pill_y + pill_h], 8.5, 2.4, (0.0, 1.0), "#1A3F97", 0.22)
                self.round_rect([pill_x, pill_y, pill_x + pill_w, pill_y + pill_h], 8.5,
                                [(0.0, "#4D86F3"), (0.55, "#2E63DB"), (1.0, "#1D4AB8")], 100,
                                outline=_rgba("#FFFFFF", 0.42), outline_w=0.7)
                self.center_text(pill_x + pill_w / 2.0, pill_y + pill_h / 2.0 + 0.2, tag_text, tag_font, (255, 255, 255, 255), spacing=0.5, kind="formula-tag")
        else:
            # Bahnschrift has no U+2212 / U+2192 glyphs: numerals stay in
            # Bahnschrift, while the true minus and arrow come from msyh bold.
            warm = [(0.0, "#9F3022"), (0.48, "#CF5230"), (1.0, "#EA8541")]
            jade = [(0.0, "#086F5D"), (0.5, "#0E917B"), (1.0, "#23AF96")]
            lhs, threshold, floor = fm.get("lhs", "out1"), fm.get("threshold", "750"), fm.get("floor", "0")
            fsize = 28.0
            gap = 4.8
            while True:
                fnum = _font("num_sb", int(round(fsize * SS)))
                fop = _font("cn_b", int(round(fsize * 0.80 * SS)))
                pieces = (
                    ("lhs", lhs, fnum, warm, 0.0), ("op", "−", fop, warm, gap), ("threshold", threshold, fnum, warm, gap),
                    ("arrow", "→", fop, jade, gap + 1.2), ("floor", floor, fnum, jade, gap + 1.2),
                )
                total = sum(g + f.getlength(t) / SS for _k, t, f, _c, g in pieces)
                if total <= avail_w or fsize <= 16.0:
                    break
                fsize -= 1.0
            pen = col_x
            for _k, t, f, cols_grad, g in pieces:
                pen += g
                w = self.grad_text(pen, baseline, t, f, cols_grad, 0.0)
                pen += w
            fw = pen - col_x
            self.decor.append({"text": f"{lhs} − {threshold} → {floor}", "x": round(col_x, 2), "baseline": round(baseline, 2), "kind": "formula"})

        # divider with a tiny gold finial
        yd = y0 + 12.0 + 62.0 + 6.0
        self.hgrad_line(x0 + CARD_PAD, x1 - CARD_PAD, yd, [(0.0, _rgba(tone["rule"], 0.58)), (0.55, _rgba(tone["rule"], 0.22)),
                                                           (1.0, _rgba(tone["rule"], 0.02))], 1.0)
        self.sparkle(x1 - CARD_PAD - 5.0, yd + 0.2, 2.7, "#C9A25C", pinch=0.20, alpha=0.92)

        # body copy
        body_x = x0 + CARD_PAD
        body_top = yd + 1.0 + 7.0
        lines: list[dict[str, Any]] = []
        for it in item["body_items"]:
            top = body_top + it["top"]
            self._draw_atoms(it["atoms"], body_x, top)
            txt = "".join(a.text for a in it["atoms"])
            lines.append(self._line_rec(txt, body_x, top, sum(a.width for a in it["atoms"])))
        self._block(f"card:{item['idx']}:body", "card_body", item["body"],
                    [body_x, body_top, body_x + row["text_w"], body_top + item["body_h"]],
                    lines, 12.0, BODY_LH, para_gap=PARA_GAP)

        # porcelain chop: 兵 in cobalt (strength), 怒 in vermilion (anger)
        stamp_char = "兵" if role == "strength" else "怒"
        stamp_kind = "blue" if role == "strength" else "red"
        ssize = 23.0
        sx = x1 - CARD_PAD - ssize - 0.6
        sy = y1 - 10.6 - ssize
        self.shadow([sx + 0.8, sy + 1.4, sx + ssize + 0.8, sy + ssize + 1.4], 4.6, 2.0, (0.0, 0.9), tone["shadow"], 0.22)
        rot = _stamp_tile(stamp_char, int(ssize), stamp_kind).rotate(-5.0 if role == "strength" else 4.0,
                                                                      resample=Image.Resampling.BICUBIC, expand=True)
        self.img.alpha_composite(rot, (self._i(sx) - (rot.width - self._i(ssize)) // 2,
                                      self._i(sy) - (rot.height - self._i(ssize)) // 2))
        self.decor.append({"text": stamp_char, "kind": "stamp", "x": round(sx, 2), "y": round(sy, 2)})

    def paint_cards(self) -> None:
        for row in self.card_rows:
            for ci, item in enumerate(row["items"]):
                cx0 = self.M + ci * (row["cw"] + row["gap"])
                box = (cx0, row["top"], cx0 + row["cw"], row["top"] + row["height"])
                self.paint_card(row, item, box)

    # ------------------------------------------------------------- cute ribbon
    def paw(self, cx: float, cy: float, r: float, rot_deg: float, color: str, alpha: float = 0.7) -> None:
        col = _rgba(color, alpha)
        # main pad + four toes (ellipses rotated around the paw centre)
        for (ox, oy, rx, ry, rrot) in ((0.0, 0.20, 0.62, 0.50, 0.0),
                                        (-0.62, -0.30, 0.25, 0.33, -28.0), (-0.22, -0.62, 0.25, 0.34, -9.0),
                                        (0.22, -0.62, 0.25, 0.34, 9.0), (0.62, -0.30, 0.25, 0.33, 28.0)):
            qx, qy = _rot((ox * r, oy * r), 0.0, 0.0, rot_deg)
            self.ellipse(cx + qx, cy + qy, rx * r, ry * r, fill=col, rot=rot_deg + rrot)

    def paint_cute(self) -> None:
        if not self.has_cute:
            return
        y = self.cute_top
        box = [self.M, y, self.M + self.usable, y + self.cute_h]
        cy = y + self.cute_h / 2.0
        self.shadow(box, 17.0, 6.0, (0.0, 2.8), "#80623A", 0.18)
        self.shadow(box, 17.0, 1.4, (0.0, 0.8), "#80623A", 0.08)
        washes = [
            {"cx": 0.085, "cy": 0.5, "rx": 0.22, "ry": 1.05,
             "stops": [(0.0, _rgba("#DDF4EE", 0.88)), (0.5, _rgba("#E7F7F3", 0.46)), (1.0, _rgba("#FFFFFF", 0.0))]},
            {"cx": 0.965, "cy": 0.48, "rx": 0.20, "ry": 0.95,
             "stops": [(0.0, _rgba("#FFE2B0", 0.58)), (0.55, _rgba("#FFEBCD", 0.24)), (1.0, _rgba("#FFFFFF", 0.0))]},
            {"cx": 0.42, "cy": -0.10, "rx": 0.50, "ry": 0.55,
             "stops": [(0.0, _rgba("#FFFFFF", 0.72)), (0.6, _rgba("#FFFFFF", 0.20)), (1.0, _rgba("#FFFFFF", 0.0))]},
        ]
        self.round_tile_from_parts(box, 17.0, [(0.0, "#FFFEF9"), (0.5, "#FFFAF0"), (1.0, "#FFF2DF")], 95.0,
                                   washes, [(0.0, "#FFFFFF"), (0.3, "#EFD9AF"), (0.68, "#DAB97F"), (1.0, "#C8A265")], 1.05)
        # inner stitched hairline
        w, h = self._i(self.usable), self._i(self.cute_h)
        inner = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(inner).rounded_rectangle([self._i(3.2), self._i(3.2), w - 1 - self._i(3.2), h - 1 - self._i(3.2)],
                                                radius=self._i(13.8), outline=(255, 255, 255, 170), width=max(1, round(0.65 * SS)))
        self.img.alpha_composite(inner, (self._i(box[0]), self._i(box[1])))

        # cat medallion (peeks 1px above the ribbon edge)
        self._put_tile(_cat_tile(46), self.M + 6.0, y - 1.0)

        # dotted ticket separator
        for k in range(8):
            self.ellipse(self.M + 58.6, y + 8.8 + k * 4.1, 0.95, 0.95, fill=_rgba("#C7A266", 0.74))

        # main quote: gradient-filled bold jade text
        qf = _font("cn_b", 31)
        qx = self.M + 70.0
        qb = qf.getbbox(self.cute_line, anchor="ls")
        qbase = cy + 0.4 - (qb[1] + qb[3]) / 2.0 / SS
        qw = self.grad_text(qx, qbase, self.cute_line, qf,
                            [(0.0, "#075C50"), (0.32, "#0B7664"), (0.68, "#0D8675"), (1.0, "#087E8C")], 0.0)
        self.decor.append({"text": self.cute_line, "x": round(qx, 2), "baseline": round(qbase, 2), "kind": "cute"})
        # soft gold underline brush under the quote
        self.hgrad_line(qx + 1.0, qx + qw - 1.0, y + 34.4, [(0.0, _rgba("#D9B36F", 0.0)), (0.12, _rgba("#D9B36F", 0.52)),
                                                              (0.88, _rgba("#D9B36F", 0.52)), (1.0, _rgba("#D9B36F", 0.0))], 0.8)
        self._block("cute_line", "cute_line", self.cute_line,
                    [qx, cy - 8.4, qx + qw, cy + 8.4],
                    [self._line_rec(self.cute_line, qx, cy - 8.4, qw)], 15.5, 16.8)

        # paw-print trail leading to the seal
        seal_x = self.M + self.usable - 10.0 - 30.0
        trail_x0 = qx + qw + 17.0
        paw_specs = ((0.0, -2.3, 4.3, -16.0), (11.6, 2.0, 4.9, 12.0), (23.4, -1.4, 4.5, -9.0), (35.4, 2.2, 5.1, 14.0))
        for dx, dy, rr, rot in paw_specs:
            self.paw(trail_x0 + dx, cy + 1.0 + dy, rr, rot, "#BD9253", 0.60)

        # "星盘箴言" micro-caption + dotted gold line in the right bay
        zone_x0 = trail_x0 + 44.0
        zone_x1 = seal_x - 6.0
        zc = (zone_x0 + zone_x1) / 2.0
        cap = "星盘箴言"
        cf = _font("cn_b", 17)
        cadv = self.center_text(zc, cy - 5.4, cap, cf, _rgba("#9A763E", 0.95), spacing=2.4, kind="caption")
        self.sparkle(zc - cadv / 2.0 - 6.0, cy - 5.2, 2.2, "#C8A15E", alpha=0.9)
        self.sparkle(zc + cadv / 2.0 + 6.0, cy - 5.2, 2.2, "#C8A15E", alpha=0.9)
        x_dot = zc - cadv / 2.0 - 6.0
        while x_dot <= zc + cadv / 2.0 + 6.0:
            self.ellipse(x_dot, cy + 5.4, 0.72, 0.72, fill=_rgba("#C8A361", 0.80))
            x_dot += 4.0

        # wax seal sticker
        self._put_tile(_seal_tile(30), seal_x, y + 8.0)
        self.sparkle(seal_x + 2.6, y + 8.0, 2.7, "#D2A65F", alpha=0.92)
        self.sparkle(seal_x - 3.4, y + 39.4, 1.9, "#D2A65F", alpha=0.9)

    # ------------------------------------------------------------- factor ledger
    def paint_factors_heading(self) -> None:
        if not self.factors:
            return
        y = self.fhead_top
        cy = y + self.fhead_h / 2.0
        # little gold compass star
        self.ellipse(self.M + 7.6, cy, 8.4, 8.4, outline=_rgba("#CFA65C", 0.52), width=0.8)
        self.sparkle(self.M + 7.6, cy, 5.9, "#C5964C", pinch=0.20, alpha=0.96)
        title = "它受什么影响"
        tf = _font("cn_b", 31)
        tw = self.mid_text(self.M + 22.0, cy + 0.2, title, tf, _rgba(INK), kind="section-title")
        tick_x = self.M + 22.0 + tw + 9.0
        self.line([(tick_x, cy - 6.4), (tick_x, cy + 6.4)], _rgba("#CAA35F", 0.85), 0.8)
        cap = f"{len(self.factors)} 条线索 · 因果图解"
        cf = _font("cn", 20)
        self.mid_text(tick_x + 8.5, cy + 0.2, cap, cf, _rgba("#5E7593", 0.98), spacing=0.25, kind="section-caption")
        # right small caps + hairlines
        ef = _font("num_sb", 17)
        ecap = "CAUSE & EFFECT"
        esp = 1.25
        ew = sum(ef.getlength(ch) for ch in ecap) / SS + esp * (len(ecap) - 1)
        ex = self.width - self.M - ew
        self.mid_text(ex, cy + 0.2, ecap, ef, _rgba("#9D8258", 0.95), spacing=esp, kind="section-caps")
        if ex - 92.0 > tick_x + 8.5 + cf.getlength(cap) / SS + 16.0:
            self.hgrad_line(ex - 78.0, ex - 10.0, cy, [(0.0, _rgba("#C7A15C", 0.0)), (0.6, _rgba("#C7A15C", 0.42)),
                                                       (1.0, _rgba("#C7A15C", 0.70))], 0.8)
            self.ellipse(ex - 84.0, cy, 1.6, 1.6, fill=_rgba("#C7A15C", 0.72))

    def paint_factor_row(self, row: dict[str, Any]) -> None:
        idx = row["idx"]
        tone = row["tone"]
        y = row["top"]
        h = row["height"]
        x0, x1 = self.M, self.M + self.usable
        box = [x0, y, x1, y + h]
        cy = y + h / 2.0
        # row card
        self.shadow(box, 11.5, 4.0, (0.0, 1.6), tone["shadow"], 0.09)
        washes = [
            {"cx": 0.055, "cy": 0.5, "rx": 0.44, "ry": 1.10,
             "stops": [(0.0, _rgba(tone["tint"], 0.96)), (0.45, _rgba(tone["tint"], 0.62)), (1.0, _rgba(tone["tint"], 0.0))]},
            {"cx": 0.5, "cy": -0.25, "rx": 0.62, "ry": 0.72,
             "stops": [(0.0, _rgba("#FFFFFF", 0.62)), (0.6, _rgba("#FFFFFF", 0.14)), (1.0, _rgba("#FFFFFF", 0.0))]},
        ]
        self.round_tile_from_parts(box, 11.5, [(0.0, "#FFFFFF"), (0.55, "#FCFDFF"), (1.0, "#F8FBFF")], 100.0, washes,
                                   [(0.0, "#FFFFFF"), (0.36, tone["border"]), (1.0, "#DCE7F4")], 0.9)
        # colour band on the left edge
        bar_w = 3.0
        bar_top = y + (6.0 if h >= 30 else 4.0)
        bar_bot = y + h - (6.0 if h >= 30 else 4.0)
        self.round_rect([x0 + 2.2, bar_top, x0 + 2.2 + bar_w, bar_bot], 1.5,
                        [(0.0, tone["light"]), (0.42, tone["main"]), (1.0, tone["deep"])], 90.0)
        # icon tile + numbered gold tag
        ix, iy = x0 + 9.0, cy - FACTOR_TILE / 2.0
        self._put_tile(_icon_tile(tone["icon"], 24), ix, iy)
        bw, bh = 16.6, 10.6
        bx, by = ix + 24.0 - 9.6, iy + 24.0 - 8.2
        self.shadow([bx, by, bx + bw, by + bh], bh / 2.0, 1.8, (0.0, 0.7), "#6A4E24", 0.26)
        self.round_rect([bx, by, bx + bw, by + bh], bh / 2.0, [(0.0, "#FFFEF8"), (1.0, "#F8E9CB")], 90.0,
                        outline=_rgba("#C39A56", 0.92), outline_w=0.7)
        nb = _font("num_b", 15)
        self.center_text(bx + bw / 2.0, by + bh / 2.0 + 0.15, f"{idx + 1:02d}", nb, _rgba("#735023", 0.98), kind="index")

        # text
        text_x = self.M + 38.0
        maxw = self.factor_text_w
        base_top = y + FACTOR_PAD
        term_lines: list[dict[str, Any]] = []
        body_lines: list[dict[str, Any]] = []
        for it in row["items"]:
            wr = it["atoms"]
            top = base_top + it["top"]
            self._draw_atoms(wr, text_x, top)
            # term atoms (only style "term"); marker is the gold arrow, skipped in QA
            term_atoms = [a for a in wr if a.style == "term"]
            if term_atoms:
                term_lines.append(self._line_rec("".join(a.text for a in term_atoms), text_x, top, sum(a.width for a in term_atoms)))
            # body atoms = everything that is not the inline label / marker
            pen = text_x
            body_start = None
            body_parts: list[str] = []
            body_w = 0.0
            for a in wr:
                if a.style not in ("term", "marker"):
                    if body_start is None:
                        body_start = pen
                    body_parts.append(a.text)
                    body_w += a.width
                pen += a.width
            if body_parts:
                body_lines.append(self._line_rec("".join(body_parts), body_start if body_start is not None else text_x, top, body_w))
        if row["label"]:
            lw = sum(a.width for a in row["items"][0]["atoms"] if a.style == "term") if row["items"] else 0.0
            self._block(f"factor:{idx}:label", "factor_label", row["label"],
                        [text_x, base_top, text_x + max(lw, 1.0), base_top + FACTOR_LH],
                        term_lines, 12.0, FACTOR_LH)
        self._block(f"factor:{idx}:text", "factor_text", row["text"],
                    [text_x, base_top, text_x + maxw, base_top + max(row["items_h"], FACTOR_LH)],
                    body_lines, 11.5, FACTOR_LH)

    def paint_factor_rows(self) -> None:
        for row in self.rows:
            self.paint_factor_row(row)

    # ------------------------------------------------------------- footer
    def _book_icon(self, x: float, cy: float, color: str, alpha: float = 0.9) -> None:
        """Small open-book line icon, 12 logical px wide."""
        c = _rgba(color, alpha)
        left = [(x + 0.6, cy - 4.2), (x + 5.2, cy - 5.4), (x + 5.9, cy - 4.6), (x + 5.9, cy + 3.4), (x + 5.2, cy + 2.8), (x + 0.6, cy + 4.0)]
        right = [(x + 12.0, cy - 4.2), (x + 7.4, cy - 5.4), (x + 6.7, cy - 4.6), (x + 6.7, cy + 3.4), (x + 7.4, cy + 2.8), (x + 12.0, cy + 4.0)]
        self.poly(left, _rgba("#FFF9EC", 0.92))
        self.poly(right, _rgba("#FFF9EC", 0.92))
        self.line(left + [left[0]], c, 0.85)
        self.line(right + [right[0]], c, 0.85)
        self.line([(x + 6.35, cy - 4.6), (x + 6.35, cy + 3.4)], c, 0.8)
        self.line([(x + 2.2, cy - 1.8), (x + 4.4, cy - 2.3)], _rgba(color, alpha * 0.55), 0.55)
        self.line([(x + 8.3, cy - 2.3), (x + 10.5, cy - 1.8)], _rgba(color, alpha * 0.55), 0.55)
        self.sparkle(x + 9.8, cy - 4.6, 1.8, "#C99B4F", alpha=0.95)

    def paint_footer(self) -> None:
        if not self.has_footer:
            return
        y = self.footer_line_y
        # hairline
        self.hgrad_line(self.M, self.M + self.usable, y, [(0.0, _rgba("#C7A15C", 0.0)), (0.12, _rgba("#C7A15C", 0.55)),
                                                           (0.55, _rgba("#7491C2", 0.28)), (0.88, _rgba("#7491C2", 0.14)),
                                                           (1.0, _rgba("#7491C2", 0.0))], 0.85)

        # source line: small open book + fine print
        ftop = self.footer_top
        if self.source_line:
            sx = self.M + 18.0
            cy_icon = ftop + 7.4
            self._book_icon(self.M + 0.5, cy_icon, "#A88750", 0.95)
            lines: list[dict[str, Any]] = []
            for it in self.source_items:
                top = ftop + it["top"]
                self._draw_atoms(it["atoms"], sx, top)
                txt = "".join(a.text for a in it["atoms"])
                lines.append(self._line_rec(txt, sx, top, sum(a.width for a in it["atoms"])))
            self._block("source_line", "source_line", self.source_line,
                        [sx, ftop, sx + self.source_max_w, ftop + self.source_h], lines, 10.0, 14.8, para_gap=2.0)

        # right: "详细说明（暂未接入）" — deliberately not a link and not clickable.
        if self.link_label or self.link_note:
            bx = self.width - self.M - self.link_block_w
            cy_l = ftop + 9.0
            if self.link_label:
                self._book_icon(bx + 0.4, cy_l - 0.2, "#7B633D", 0.95)
                lx = bx + 17.5
                lw = self.mid_text(lx, cy_l + 0.1, self.link_label, self.f_link, _rgba(COBALT_DEEP, 0.98), spacing=0.25, kind="link-label")
                self._block("link.label", "link_label", self.link_label,
                            [lx, cy_l - 7.0, lx + lw, cy_l + 7.0],
                            [self._line_rec(self.link_label, lx, cy_l - 7.0, lw)], 11.5, 14.0)
                nx = lx + lw + 2.6
            else:
                nx = bx
            if self.link_note_drawn:
                nw = self.mid_text(nx, cy_l + 0.5, self.link_note_drawn, self.f_note, _rgba("#7A8BA3", 0.98), kind="link-note")
                self._block("link.note", "link_note", self.link_note,
                            [nx, cy_l - 6.5, nx + nw, cy_l + 6.5],
                            [self._line_rec(self.link_note_drawn, nx, cy_l - 6.5, nw)], 9.5, 12.0)

    # ------------------------------------------------------------- final image
    def render(self) -> tuple[Image.Image, dict[str, Any]]:
        self.paint_background()
        self.paint_masthead()
        self.paint_cards()
        self.paint_cute()
        self.paint_factors_heading()
        self.paint_factor_rows()
        self.paint_footer()
        meta = {
            "engine": "guide_chart/star-chart-handbook", "width": self.width, "height": self.height,
            "scale": SS, "theme": str(self.theme.get("name") or "light"),
            "blocks": self.blocks, "decor": self.decor,
            "fonts": {"cn": _CN_PATH, "cn_bold": _CN_BOLD_PATH, "num": _NUM_PATH},
            "layout": {
                "masthead_top": self.mast_top, "hero_top": self.hero_top, "hero_bottom": self.hero_bottom,
                "cute_top": self.cute_top, "cute_bottom": (self.cute_top + self.cute_h) if self.has_cute else None,
                "factors_heading_top": self.fhead_top if self.factors else None,
                "rows_top": self.rows_top if self.factors else None, "rows_bottom": self.rows_bottom if self.factors else None,
                "footer_top": self.footer_top, "footer_bottom": (self.footer_top + self.footer_h) if self.has_footer else None,
                "factor_text_w": self.factor_text_w, "cards": [
                    {"top": r["top"], "height": r["height"], "card_w": r["cw"], "text_w": r["text_w"]} for r in self.card_rows
                ],
                "rows": [{"idx": r["idx"], "top": r["top"], "height": r["height"], "lines": len(r["items"])} for r in self.rows],
            },
        }
        return self.img, meta


# ============================================================================
#  Public API
# ============================================================================
def render_guide_with_meta(guide: dict[str, Any], width: int = 614, theme: dict[str, Any] = LIGHT,
                           output_scale: int = 1) -> tuple[Image.Image, dict[str, Any]]:
    """Render the guide page; returns (RGB image, meta).  output_scale: 1 -> logical px, 2 -> 2x master."""
    t0 = time.perf_counter()
    r = _Renderer(guide, int(width), theme)
    master, meta = r.render()
    t_paint = time.perf_counter() - t0
    if output_scale == 1:
        out = master.resize((r.width, r.height), Image.Resampling.LANCZOS).convert("RGB")
    elif output_scale == 2:
        out = master.convert("RGB")
    else:
        out = master.resize((r.width * output_scale, r.height * output_scale), Image.Resampling.LANCZOS).convert("RGB")
    meta["duration_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    meta["paint_ms"] = round(t_paint * 1000.0, 1)
    meta["output_scale"] = output_scale
    return out, meta


@lru_cache(maxsize=8)
def _render_cached(guide_key: str, width: int, theme_key: str) -> Image.Image:
    guide = json.loads(guide_key)
    theme = json.loads(theme_key)
    img, _meta = render_guide_with_meta(guide, width=width, theme=theme, output_scale=1)
    return img


def _json_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))


def render_guide_chart(guide: dict[str, Any], width: int = 614, theme: dict[str, Any] = LIGHT) -> Image.Image:
    """Render page 4 (“说明”) as one anti-aliased RGB Pillow image at logical width.

    ``guide`` is the dict returned by ``cm.guide_view(model)``.  All copy is read
    from it at call time; nothing is hard-coded.  The returned image is
    ``width x H`` logical pixels (2x supersampled, Lanczos-downsampled).

    Results are memoised on the exact guide JSON + width + theme (8 entries), so
    Tk page rebuilds are instant while any copy change invalidates the cache.
    A defensive copy is returned; use :func:`render_guide_with_meta` to measure
    an uncached paint or to obtain QA metadata.
    """
    key = _json_key(guide if isinstance(guide, dict) else {})
    tkey = _json_key(theme if isinstance(theme, dict) else LIGHT)
    return _render_cached(key, int(width), tkey).copy()


def render_guide_page(guide: dict[str, Any], width: int = 614, theme: dict[str, Any] = LIGHT) -> Image.Image:
    """Alias of :func:`render_guide_chart` (name used on the team task board)."""
    return render_guide_chart(guide, width=width, theme=theme)


def prewarm() -> None:
    """Optionally build the cached illustration tiles ahead of the first page view.

    Safe to call once after startup (not required).  It touches only in-memory
    caches; it never reads game files, the network or any overlay process.
    """
    _emblem_strength(58)
    _emblem_anger(58)
    _cat_tile(46)
    _seal_tile(30)
    _mini_star_tile(30)
    for kind in ("shield", "flame", "sliders", "snow"):
        _icon_tile(kind, 24)
    _stamp_tile("兵", 23, "blue")
    _stamp_tile("怒", 23, "red")
