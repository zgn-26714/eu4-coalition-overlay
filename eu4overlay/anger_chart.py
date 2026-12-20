"""愤怒值 v3 · 熔心水晶柱 + 嵌图竖向归零胶囊 + 右上「外交安抚」胶囊 — 雪瓷蓝 × 3D 液态玻璃.

Standalone Pillow/numpy renderer, drop-in for
``eu4overlay.charts.render_anger_chart``::

    render_anger_chart(view, width, height, theme=LIGHT, right_reserve=0, pixel_scale=1) -> PIL.Image
    anger_toggle_rect(width, height, right_reserve=102) -> (x0, y0, x1, y1)  # logical px, half-open
    anger_toggle_hit(x, y, width, height, right_reserve=102) -> bool
    anger_toggle_state(view) -> bool          # True only when view['mode'] == 'suppress'
    anger_pacify_state(view) -> bool          # True when view['mode'] == 'pacify' (or view['pacifyActive'])
    anger_pacify_rect(width, height, right_reserve=102) -> (x0, y0, x1, y1)  # logical px, half-open
    anger_pacify_hit(x, y, width, height, right_reserve=102) -> bool
    anger_bar_rects(view, width=416, height=320, right_reserve=102) -> list[dict]  # hot pillars only
    anger_bar_hit(x, y, view, width=416, height=320, right_reserve=102) -> str | None  # only in pacify mode

What changed in v2 (user feedback on the first prototype)
----------------------------------------------------------
The right-hand console slab is GONE.  No white/coloured board, no slab shadow,
no "EMBER CONSOLE" caps, no status dots, no divider, no legend, no medallion,
no ``runtime_bg`` rectangle.  The whole 416x320 image is one continuous
雪瓷蓝 glass stage (moon disc / astrolabe, aurora, dust, crystal pillars, jade
beads, grid, reflections).  The only extra object on the right is a single
vertical glass **归零~** toggle drawn straight into the artwork by Pillow:

  * OFF (default: ``mode`` is 'actual' or 'custom'): frosted porcelain-blue /
    lavender liquid-glass capsule with a white porcelain knob at the TOP.
  * ON (``view['mode'] == 'suppress'``): saturated azure-cobalt capsule with an
    icy glow, sparkles and the porcelain knob at the BOTTOM + a blue checkmark.
  * The small "归零~" label sits directly on the stage above the capsule; it is
    part of the button group and has no backing plate.

Live geometry (416x320, right_reserve=102)
------------------------------------------
  * capsule body: x=364..404, y=109.4..223.4 (40 x 114, centre 384, 166.4);
  * "归零~" label centre: (384, 92.4), bold ~11.5 px;
  * public hit rect (same logical pixels as the output image): **(357, 81, 410, 230)**
    i.e. half-open x in [357,410), y in [81,230).  It includes the label row
    and ~7 px breathing room around the capsule.
  * ``right_reserve=102`` is now only the *side reservation for the embedded
    toggle*: the plot right edge is width-64 = 352; with 8 columns the last bar
    centre is 332.6 and its right edge 342.6 (rightmost tag ends around x=341),
    while the capsule body starts at x=364.0 (21.4 px gap) and the hit rect at
    x=357.0 (14.4 px gap from the bar edge).  The label sits at (384, 92.4),
    horizontally well clear of every bar / value / tag.
  * ``right_reserve <= 0`` (e.g. the 380x300 test size) draws NO toggle and
    uses the full width for the plot; ``anger_toggle_rect`` then returns
    ``(0, 0, 0, 0)``.
  * Tk side: remove the old switch widgets, bind ``<Button-1>`` on the chart
    label and call ``anger_toggle_hit(event.x, event.y, width, height, 102)``;
    event x/y are already in the same logical pixels as this image (1:1).
  * The toggle's visual state is taken ONLY from ``view['mode'] == 'suppress'``
    (not from row values), so the caller's switch state and the drawn state
    always agree.

Page-2 "外交安抚" pill (v3, pacify mode)
---------------------------------------
  * A small horizontal glass capsule is embedded at the chart's top-right,
    directly above the "归零~" toggle, sharing the same axis (cx = width - 32):
      - draw rect: x=357..411, y=18..44 (54 x 26, radius 13, centre 384, 31)
      - public hit rect: **(352, 12, 414, 50)**, half-open, same logical pixels
        as the output image; it stays clear of the plot (right edge 352), the
        old toggle hit (top 81) and the rounded porcelain panel corner.
      - OFF: frosted porcelain-blue glass, deep-blue "外交安抚" label.
      - ON : saturated azure liquid glass + icy glow + white label.  Only the
        four-character label is drawn (no icon / tooltip / explanatory copy).
  * Like the toggle, it is drawn only when ``_toggle_geometry(width, height,
    right_reserve)`` is not None (i.e. a side reservation is active and the
    canvas is at least 180x140).  With no reservation (e.g. the plain 380x300
    render) neither the pill nor its hit area exists and ``anger_pacify_rect``
    returns ``(0, 0, 0, 0)``.
  * Its visual state comes ONLY from ``anger_pacify_state(view)``
    (``view['mode'] == 'pacify'`` / ``view['pacifyActive']``), never from the
    card's own switch state.

Red-pillar hit testing (pacify mode)
------------------------------------
  * Only rows whose normalized value is > 0.0 (the ruby/amber "hot" pillars,
    the same set the renderer draws with ``_hot_pillar``) get a hit rectangle;
    calm rows (jade beads / value 0 / cascade-calmed) can never be hit.
  * Per hot column i: ``hit_hw = min(slot * 0.48, hw + 6.0)`` and
    ``rect = (cx - hit_hw, hot_top(value) - 20.0*vs, cx + hit_hw, yb + 8.0*vs)``
    (logical px, half-open floats).  This covers the crystal pillar and its
    value label but not the country tag below the baseline; neighbouring
    columns never overlap and the rightmost hit edge is always < plot_right.
  * ``anger_bar_rects`` returns the hot columns for any view (geometry only).
    ``anger_bar_hit`` returns a tag ONLY when the view is in pacify mode, the
    controls are drawn (reservation active) and (x, y) falls inside that hot
    rectangle; otherwise it returns ``None``.  NaN / None / bad input is safe.
  * Hit geometry is derived from the SAME normalized rows + column layout as
    the renderer (``_anger_view_data`` + ``_anger_layout``); when yMax or the
    values change after a pacify/cascade redraw, callers must re-query with
    the freshly rendered view instead of caching old rectangles.

Art direction: unchanged from the approved v1 stage — cut-crystal "molten
heart" ruby/gold pillars for value > 0, polished jade beads on celadon saucers
for value == 0, frosted moon-disc + astrolabe ticks, pastel aurora, constellation
dust, glass floor reflections.  All-zero states keep their themes: custom
(jade/teal, 淬火成玉 · 万籁俱寂) vs suppress (ice-blue, 一键归零 · 冰心玉壶)
with the frosted "0" watermark.  Every value, country tag, zero label and
y-axis tick from the view is drawn; numbers are read verbatim from
``rows[].value`` (never recomputed).

``pixel_scale=2`` returns a 2x inspection image (832x640 for 416x320) with 4x
internal supersampling.  The renderer is pure: no file IO, never mutates the
view, depends only on Pillow + numpy.
"""
from __future__ import annotations

import math
import random
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .font_discovery import font_directories

SS = 2

# Fallback palette (mirrors eu4overlay.theme.LIGHT "雪瓷蓝"); a caller-supplied
# theme dict only needs a few keys — missing ones fall back to these.
LIGHT = {
    "surface": "#F8FAFE",
    "border": "#BDD0EA",
    "border_soft": "#D5E1F2",
    "text": "#13213A",
    "text2": "#3E5270",
    "muted": "#5F7592",
    "dim": "#7C90AB",
    "accent": "#2B5FD9",
    "accent_soft": "#E8F1FF",
    "good": "#0B7D68",
    "bad": "#BF3945",
    "runtime_bg": "#F1F6FD",
    "runtime_border": "#C3D5EE",
}

_FONT_DIRS = font_directories()


def _theme(theme) -> dict:
    out = dict(LIGHT)
    if isinstance(theme, dict):
        for key, value in theme.items():
            if isinstance(value, str):
                out[key] = value
    return out


# --------------------------------------------------------------------------- colour helpers
@lru_cache(maxsize=512)
def _c(hexstr: str) -> np.ndarray:
    s = hexstr.strip().lstrip("#")
    return np.array([int(s[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)


def _f32(*vals) -> np.ndarray:
    return np.array(vals, dtype=np.float32)


def _gradient(stops, t: np.ndarray) -> np.ndarray:
    """Piecewise-linear RGB gradient.  ``stops``: [(pos, '#RRGGBB')], t in 0..1."""
    tc = np.clip(np.asarray(t, dtype=np.float32), 0.0, 1.0)
    pos = np.array([float(p) for p, _ in stops], dtype=np.float32)
    cols = np.stack([_c(c) for _, c in stops], axis=0)  # (n, 3)
    flat = tc.ravel()
    channels = [np.interp(flat, pos, cols[:, ch]).astype(np.float32) for ch in range(3)]
    return np.stack(channels, axis=-1).reshape(tc.shape + (3,))


# --------------------------------------------------------------------------- fonts / text
@lru_cache(maxsize=96)
def _font(kind: str, px: int):
    """Load a cached FreeType font at ``px`` internal pixels."""
    px = int(max(6, px))
    names = {
        "num": ("bahnschrift.ttf", ("Regular", "segoeui.ttf", "arial.ttf")),
        "num_sb": ("bahnschrift.ttf", ("SemiBold", "seguisb.ttf", "arialbd.ttf")),
        "num_b": ("bahnschrift.ttf", ("Bold", "segoeuib.ttf", "arialbd.ttf")),
        "num_l": ("bahnschrift.ttf", ("Light", "segoeuil.ttf", "arial.ttf")),
        "num_sl": ("bahnschrift.ttf", ("SemiLight", "segoeuil.ttf", "arial.ttf")),
        "cn": ("msyh.ttc", (None, "simhei.ttf", "segoeui.ttf")),
        "cn_b": ("msyhbd.ttc", (None, "simhei.ttf", "segoeuib.ttf")),
        "song": ("STSONG.TTF", (None, "simsun.ttc", "msyh.ttc")),
        "kai": ("STKAITI.TTF", (None, "simkai.ttf", "msyh.ttc")),
    }
    family, weights = names.get(kind, names["num"])
    for i, filename in enumerate((family,) + weights[1:]):
        path = None
        for folder in _FONT_DIRS:
            cand = folder / filename
            if cand.is_file():
                path = cand
                break
        if path is None:
            continue
        try:
            font = ImageFont.truetype(str(path), px)
            if filename == "bahnschrift.ttf":
                try:
                    font.set_variation_by_name(weights[0] or "Regular")
                except Exception:
                    pass
            return font
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=px)
    except Exception:
        return ImageFont.load_default()


def _text_w(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    return float(draw.textlength(text, font=font))


def _draw_spaced(draw, xy, text, font, fill, spacing: float, anchor_center: bool = False):
    """Tiny letter-spaced caps (manual tracking)."""
    widths = [draw.textlength(ch, font=font) for ch in text]
    total = sum(widths) + spacing * max(0, len(text) - 1)
    x, y = xy
    if anchor_center:
        x -= total / 2.0
    for ch, cw in zip(text, widths):
        draw.text((x, y), ch, font=font, fill=fill)
        x += cw + spacing
    return total


def _draw_tracked(draw, center_x, y, text, font, fill, tracking, stroke_width=0, stroke_fill=None):
    """Centred text with extra per-character tracking (internal pixel units)."""
    widths = [float(draw.textlength(ch, font=font)) for ch in text]
    total = sum(widths) + tracking * max(0, len(text) - 1)
    x = center_x - total * 0.5
    for ch, cw in zip(text, widths):
        draw.text((x, y), ch, font=font, fill=fill, anchor="lm",
                  stroke_width=stroke_width, stroke_fill=stroke_fill)
        x += cw + tracking
    return total


# --------------------------------------------------------------------------- numpy compositing
def _region(canvas: np.ndarray, K: float, x0: float, y0: float, x1: float, y1: float):
    """Integer pixel slice covering logical box + local logical coordinate grids."""
    Hp, Wp = canvas.shape[:2]
    ix0 = max(0, int(math.floor(x0 * K)))
    iy0 = max(0, int(math.floor(y0 * K)))
    ix1 = min(Wp, int(math.ceil(x1 * K)))
    iy1 = min(Hp, int(math.ceil(y1 * K)))
    if ix1 <= ix0 or iy1 <= iy0:
        return None
    px = ((np.arange(ix0, ix1, dtype=np.float32) + 0.5) / K)[None, :]
    py = ((np.arange(iy0, iy1, dtype=np.float32) + 0.5) / K)[:, None]
    return ix0, iy0, ix1, iy1, px, py


def _apply(canvas, box, rgb, alpha, clip=None, mode="over"):
    """Blend ``rgb`` (3,) or (h,w,3) with alpha into a box returned by _region."""
    ix0, iy0, ix1, iy1 = box[:4]
    sub = canvas[iy0:iy1, ix0:ix1]
    if isinstance(alpha, np.ndarray):
        a = alpha
    else:
        a = np.full(sub.shape[:2], float(alpha), dtype=np.float32)
    if clip is not None:
        a = a * clip[iy0:iy1, ix0:ix1].astype(np.float32, copy=False)
    np.clip(a, 0.0, 1.0, out=a)
    col = np.asarray(rgb, dtype=np.float32)
    if mode == "screen":
        screen = 255.0 - (255.0 - sub) * (255.0 - col) / 255.0
        sub += (screen - sub) * a[..., None]
    else:
        sub += (col - sub) * a[..., None]


def _blob(canvas, K, clip, cx, cy, rx, ry, rgb, strength, decay=2.4, power=1.0, mode="over"):
    """Soft elliptical gaussian light/aura."""
    if strength <= 0 or rx <= 0 or ry <= 0:
        return
    ext = math.sqrt(5.0 / decay)
    reg = _region(canvas, K, cx - rx * ext, cy - ry * ext, cx + rx * ext, cy + ry * ext)
    if reg is None:
        return
    ix0, iy0, ix1, iy1, px, py = reg
    r2 = ((px - cx) / rx) ** 2 + ((py - cy) / ry) ** 2
    env = np.exp(-decay * r2)
    if power != 1.0:
        env = env ** power
    _apply(canvas, (ix0, iy0, ix1, iy1), rgb, env * strength, clip, mode)


def _ellipse_cov(px, py, cx, cy, rx, ry, K):
    """Analytic-ish anti-aliased coverage of an ellipse (logical units)."""
    rx = max(1e-3, float(rx))
    ry = max(1e-3, float(ry))
    r = np.sqrt(((px - cx) / rx) ** 2 + ((py - cy) / ry) ** 2)
    d = (r - 1.0) * min(rx, ry)
    return np.clip(0.5 - d * K, 0.0, 1.0).astype(np.float32)


def _rr_mask(Wp, Hp, K, x0, y0, x1, y1, radius) -> np.ndarray:
    """Rounded rectangle mask at internal resolution."""
    mask = Image.new("L", (Wp, Hp), 0)
    d = ImageDraw.Draw(mask)
    r = max(0, int(round(radius * K)))
    d.rounded_rectangle(
        [int(round(x0 * K)), int(round(y0 * K)), int(round(x1 * K)) - 1, int(round(y1 * K)) - 1],
        radius=r,
        fill=255,
    )
    return np.asarray(mask, dtype=np.float32) / 255.0


# --------------------------------------------------------------------------- palette for the stage
FIRE_STOPS = [
    (0.00, "#FFC65E"), (0.06, "#FF9B4C"), (0.17, "#FF6742"), (0.36, "#F93D42"),
    (0.58, "#E02544"), (0.80, "#B51642"), (1.00, "#800E36"),
]
CORE_STOPS = [(0.00, "#FFF0BC"), (0.30, "#FFDD8A"), (0.60, "#FFB25E"), (1.00, "#FF8A4E")]
CAP_STOPS = [(0.00, "#FFF3C9"), (0.28, "#FFDC90"), (0.52, "#FFC076"), (0.78, "#FF9E66"), (1.00, "#F47C5C")]
JADE_STOPS = [(0.00, "#F6FFFC"), (0.16, "#D2FAF0"), (0.34, "#8FEBDA"), (0.55, "#46D3BE"),
              (0.74, "#1DB5A4"), (0.88, "#0D9389"), (1.00, "#0A716E")]
SAUCER_STOPS = [(0.00, "#ECFCF6"), (0.22, "#C2F0E2"), (0.48, "#8EDDCC"), (0.72, "#5BC1B0"), (1.00, "#3A9D92")]
SLATE_STOPS = [(0.00, "#DDE6F0"), (0.22, "#C2D0E0"), (0.48, "#A2B4C9"), (0.74, "#8498B0"),
               (1.00, "#657A94")]
SLATE_CORE_STOPS = [(0.00, "#F8FAFD"), (0.35, "#E2EAF3"), (0.70, "#BDCBDA"), (1.00, "#94A6BC")]
SLATE_CAP_STOPS = [(0.00, "#F7FAFD"), (0.30, "#D9E3EE"), (0.58, "#BFCDDD"), (0.82, "#A3B5C9"),
                   (1.00, "#879BB2")]
SLATE_ORB_STOPS = [(0.00, "#FFFFFF"), (0.16, "#EEF3F9"), (0.34, "#CFDAE7"), (0.55, "#ADBDD0"),
                   (0.74, "#91A4BA"), (0.88, "#788DA6"), (1.00, "#60758F")]
SLATE_SAUCER_STOPS = [(0.00, "#F4F7FB"), (0.22, "#D8E1EC"), (0.48, "#B9C6D6"), (0.72, "#9BAEC2"),
                      (1.00, "#7E92AA")]


def _hot_pillar(canvas, K, clip, cx, yb, yt, hw, neutral=False):
    """One molten-heart crystal pillar: ruby glass body, lava core, gold cap."""
    # neutral=True paints the same cut-crystal pillar in blue-grey slate for
    # the aggregated page-2 Other average (never a real molten-heart actor).
    cap_ry = hw * 0.36
    bulge = hw * 0.34
    ty = yt + cap_ry
    reg = _region(canvas, K, cx - hw - 2.5, yt - 2.5, cx + hw + 2.5, yb + bulge + 3.0)
    if reg is None:
        return
    ix0, iy0, ix1, iy1, px, py = reg
    dx = px - cx
    cov_side = np.clip(0.5 + (hw - np.abs(dx)) * K, 0.0, 1.0)
    cov_mid = cov_side * np.clip(0.5 + (py - ty) * K, 0.0, 1.0)
    cov_top = _ellipse_cov(px, py, cx, ty, hw, cap_ry, K)
    cov_bot = _ellipse_cov(px, py, cx, yb, hw, bulge, K)
    cov = np.maximum(np.maximum(cov_mid, cov_top), cov_bot)
    clip_s = clip[iy0:iy1, ix0:ix1] if clip is not None else 1.0
    vis = np.clip(cov * clip_s, 0.0, 1.0)
    sub = canvas[iy0:iy1, ix0:ix1]

    def over(rgb, alpha):
        aa = np.clip(alpha * vis, 0.0, 1.0)
        sub[...] += (np.asarray(rgb, np.float32) - sub) * aa[..., None]

    def screen(rgb, alpha):
        aa = np.clip(alpha * vis, 0.0, 1.0)
        col = np.asarray(rgb, np.float32)
        scr = 255.0 - (255.0 - sub) * (255.0 - col) / 255.0
        sub[...] += (scr - sub) * aa[..., None]

    # ---- glass body: vertical heat gradient × cylindrical lighting
    hbody = max(1.0, yb - ty)
    t = np.clip((py - ty) / hbody, 0.0, 1.0)
    base = _gradient(SLATE_STOPS if neutral else FIRE_STOPS, t)
    d = np.clip(dx / hw, -1.0, 1.0)
    # cut-crystal prism: three visible vertical planes meeting at crisp creases
    face_l = 0.80 + 0.15 * np.clip((-0.50 - d) / 0.50, 0.0, 1.0)
    face_c = 0.88 + 0.23 * np.exp(-((d + 0.06) / 0.44) ** 2)
    face_r = 1.03 - 0.32 * np.clip((d - 0.46) / 0.54, 0.0, 1.0) ** 1.15
    mult = np.where(d < -0.50, face_l, np.where(d < 0.46, face_c, face_r))
    mult = mult - 0.10 * np.exp(-((d + 0.50) / 0.026) ** 2) + 0.035 * np.exp(-((d - 0.46) / 0.03) ** 2)
    base = np.clip(base * mult[..., None], 0.0, 255.0)
    sub += (base - sub) * vis[..., None]

    # ---- incandescent core (lava lamp inside the crystal)
    v_core = 0.90 * np.exp(-((t - 0.20) / 0.31) ** 2) + 0.24 * np.exp(-((t - 0.72) / 0.19) ** 2)
    h_core = np.exp(-((d + 0.02) / 0.37) ** 2)
    screen(_gradient(SLATE_CORE_STOPS if neutral else CORE_STOPS, t), np.clip(v_core * h_core * 0.86, 0.0, 0.84))

    # ---- warm ruby glow pooling at the foot
    foot = np.exp(-((t - 0.93) / 0.08) ** 2) * np.exp(-((d + 0.02) / 0.38) ** 2) * 0.24
    screen(_f32(192, 207, 225) if neutral else _f32(255, 150, 112), foot)

    # ---- left specular streaks
    g_spec = np.exp(-((t - 0.14) / 0.20) ** 2)
    spec = np.exp(-((d + 0.335) / 0.080) ** 2) * g_spec * 0.96
    over(_f32(255, 248, 240), spec)
    g2 = np.exp(-((t - 0.075) / 0.075) ** 2)
    spec2 = np.exp(-((d + 0.16) / 0.060) ** 2) * g2 * 0.52
    over(_f32(255, 250, 244), spec2)

    # soft sheen on the dark left bevel keeps it glassy rather than flat
    bevel = np.exp(-((d + 0.74) / 0.075) ** 2) * np.exp(-((t - 0.16) / 0.24) ** 2) * 0.34
    screen(_f32(224, 234, 246) if neutral else _f32(255, 190, 170), bevel)

    # ---- warm rim light on the right edge
    rim = np.exp(-((d - 0.80) / 0.080) ** 2) * np.exp(-((t - 0.20) / 0.28) ** 2) * 0.58
    screen(_f32(244, 249, 255) if neutral else _f32(255, 217, 160), rim)

    # ---- molten crown (top face)
    cap_vis = np.clip(cov_top * clip_s, 0.0, 1.0)
    tc = (np.clip(dx / hw, -1.0, 1.0) + 1.0) * 0.5
    cap_rgb = _gradient(SLATE_CAP_STOPS if neutral else CAP_STOPS, tc)
    sub += (cap_rgb - sub) * cap_vis[..., None]

    def cap_over(rgb, alpha):
        aa = np.clip(alpha * clip_s, 0.0, 1.0)
        sub[...] += (np.asarray(rgb, np.float32) - sub) * aa[..., None]

    # dark contour ring
    edge = np.clip(cov_top - _ellipse_cov(px, py, cx, ty, hw - 0.55, cap_ry - 0.42, K), 0.0, 1.0)
    cap_over(_f32(74, 92, 114) if neutral else _f32(122, 16, 44), edge * 0.42)

    # inner bright "molten table"
    inner = _ellipse_cov(px, py, cx - 0.05 * hw, ty + 0.02, hw * 0.62, cap_ry * 0.56, K)
    inner_rgb = _gradient(
        [(0.0, "#FFFFFF"), (0.5, "#F1F5FA"), (1.0, "#DCE5F0")] if neutral
        else [(0.0, "#FFFFF6"), (0.5, "#FFF8D6"), (1.0, "#FFE7A4")],
        tc,
    )
    cap_over(inner_rgb, inner * 0.94)

    # top-left crescent highlight on the rim
    crescent = np.clip(cov_top - _ellipse_cov(px, py, cx + 0.55, ty + 0.42, hw, cap_ry, K), 0.0, 1.0)
    cap_over(_f32(255, 253, 245), crescent * 0.92)

    # crisp glint on the table
    glint = _ellipse_cov(px, py, cx - 0.36 * hw, ty - 0.16 * cap_ry, hw * 0.17, cap_ry * 0.22, K)
    cap_over(_f32(255, 255, 255), glint * 0.95)


def _jade_bead(canvas, K, clip, cx, yb, r, calm_gain=1.0, neutral=False):
    """A small polished jade/celadon bead resting on a glass saucer (calm state)."""
    cy = yb - r * 0.80
    # soft cool halo
    _blob(canvas, K, clip, cx, cy, r * 2.75, r * 2.25,
          _c("#9DB0C7") if neutral else _c("#67DDC8"), 0.32 * calm_gain, decay=2.3)

    # ---------------- saucer
    reg = _region(canvas, K, cx - r * 2.05, yb - r * 0.80, cx + r * 2.05, yb + r * 1.00)
    if reg is not None:
        ix0, iy0, ix1, iy1, px, py = reg
        clip_s = clip[iy0:iy1, ix0:ix1] if clip is not None else 1.0
        sub = canvas[iy0:iy1, ix0:ix1]
        srx, sry, sy = r * 1.84, r * 0.62, yb + r * 0.08
        dx = px - cx
        cov_s = _ellipse_cov(px, py, cx, sy, srx, sry, K)
        vis_s = np.clip(cov_s * clip_s, 0.0, 1.0)
        ts = np.clip((dx / srx + 1.0) * 0.5, 0.0, 1.0)
        tyv = np.clip((py - sy) / sry * 0.5 + 0.5, 0.0, 1.0)
        sac_rgb = _gradient(SLATE_SAUCER_STOPS if neutral else SAUCER_STOPS, ts) * (1.06 - 0.18 * tyv)[..., None]
        sub += (sac_rgb - sub) * vis_s[..., None]

        def s_over(rgb, alpha):
            aa = np.clip(alpha * clip_s, 0.0, 1.0)
            sub[...] += (np.asarray(rgb, np.float32) - sub) * aa[..., None]

        # rim contour
        s_edge = np.clip(cov_s - _ellipse_cov(px, py, cx, sy, srx - 0.55, sry - 0.40, K), 0.0, 1.0)
        s_over(_f32(77, 93, 113) if neutral else _f32(38, 137, 128), s_edge * 0.50)
        # recessed seat
        seat = _ellipse_cov(px, py, cx, sy - r * 0.04, srx * 0.70, sry * 0.60, K)
        s_over(_f32(110, 125, 145) if neutral else _f32(44, 144, 134), seat * 0.42)
        # glossy top-left rim
        s_cres = np.clip(cov_s - _ellipse_cov(px, py, cx + 0.45, sy + 0.30, srx, sry, K), 0.0, 1.0)
        s_over(_f32(247, 250, 255) if neutral else _f32(240, 255, 250), s_cres * 0.68)

    # ---------------- orb
    reg = _region(canvas, K, cx - r * 1.25, cy - r * 1.25, cx + r * 1.25, cy + r * 1.25)
    if reg is None:
        return
    ix0, iy0, ix1, iy1, px, py = reg
    clip_s = clip[iy0:iy1, ix0:ix1] if clip is not None else 1.0
    sub = canvas[iy0:iy1, ix0:ix1]
    ocx, ocy = cx - 0.03 * r, cy

    # orb contact shadow on the saucer
    sh = _ellipse_cov(px, py, cx + 0.10 * r, cy + r * 0.86, r * 1.06, r * 0.30, K)
    sub += ((_f32(70, 84, 104) if neutral else _f32(20, 106, 102)) - sub) * np.clip(sh * 0.42 * clip_s, 0, 1)[..., None]

    cov_o = _ellipse_cov(px, py, ocx, ocy, r, r, K)
    vis_o = np.clip(cov_o * clip_s, 0.0, 1.0)

    def o_over(rgb, alpha):
        aa = np.clip(alpha * clip_s, 0.0, 1.0)
        sub[...] += (np.asarray(rgb, np.float32) - sub) * aa[..., None]

    def o_screen(rgb, alpha):
        aa = np.clip(alpha * clip_s, 0.0, 1.0)
        col = np.asarray(rgb, np.float32)
        scr = 255.0 - (255.0 - sub) * (255.0 - col) / 255.0
        sub[...] += (scr - sub) * aa[..., None]

    hx, hy = ocx - 0.33 * r, ocy - 0.36 * r
    q = np.clip(np.sqrt((px - hx) ** 2 + (py - hy) ** 2) / (r * 1.72), 0.0, 1.0)
    orb_rgb = _gradient(SLATE_ORB_STOPS if neutral else JADE_STOPS, q)
    sub += (orb_rgb - sub) * vis_o[..., None]

    # deep teal rim
    o_edge = np.clip(cov_o - _ellipse_cov(px, py, ocx, ocy, r - 0.55, r - 0.55, K), 0.0, 1.0)
    o_over(_f32(58, 75, 97) if neutral else _f32(5, 78, 78), o_edge * 0.50)

    # inner glass caustic on the lower-right
    rho = np.sqrt(((px - ocx) / r) ** 2 + ((py - ocy) / r) ** 2)
    nx = (px - ocx) / max(r, 1e-3)
    ny = (py - ocy) / max(r, 1e-3)
    direction = np.clip(nx * 0.45 + ny * 0.85, 0.0, 1.0)
    caustic = np.exp(-((rho - 0.70) / 0.11) ** 2) * direction * 0.55
    o_screen(_f32(230, 240, 251) if neutral else _f32(178, 255, 238), caustic * vis_o)

    # specular highlights
    spec = _ellipse_cov(px, py, ocx - 0.35 * r, ocy - 0.38 * r, r * 0.25, r * 0.16, K)
    o_over(_f32(255, 255, 255), spec * 0.96)
    spec2 = _ellipse_cov(px, py, ocx + 0.30 * r, ocy + 0.18 * r, r * 0.075, r * 0.16, K)
    o_over(_f32(249, 251, 255) if neutral else _f32(240, 255, 250), spec2 * 0.50)


def _star(canvas, K, clip, x, y, s, rgb, strength=0.9):
    """Four-point sparkle (white-hot glint)."""
    reg = _region(canvas, K, x - s * 1.15, y - s * 1.15, x + s * 1.15, y + s * 1.15)
    if reg is None:
        return
    ix0, iy0, ix1, iy1, px, py = reg
    dx = np.abs(px - x)
    dy = np.abs(py - y)
    ray_h = np.exp(-(dx / (s * 0.95)) ** 1.5) * np.exp(-(dy / (s * 0.15)) ** 2)
    ray_v = np.exp(-(dy / (s * 0.95)) ** 1.5) * np.exp(-(dx / (s * 0.15)) ** 2)
    core = np.exp(-((dx / (s * 0.24)) ** 2 + (dy / (s * 0.24)) ** 2))
    a = strength * np.clip(np.maximum(np.maximum(ray_h, ray_v), core), 0.0, 1.0)
    _apply(canvas, (ix0, iy0, ix1, iy1), rgb, a, clip, mode="screen")


def _ribbon(canvas, K, clip, plot_cx, plot_w, y0, amp, freq, phase, sigma, tilt,
            c_a, c_b, strength, x0, x1):
    """Soft aurora ribbon: a sinusoidal band of coloured light."""
    y_lo = y0 - amp - abs(tilt) * plot_w * 0.6 - 3.4 * sigma
    y_hi = y0 + amp + abs(tilt) * plot_w * 0.6 + 3.4 * sigma
    reg = _region(canvas, K, x0, y_lo, x1, y_hi)
    if reg is None:
        return
    ix0, iy0, ix1, iy1, px, py = reg
    tx = np.clip((px - x0) / max(1.0, x1 - x0), 0.0, 1.0)
    yc = y0 + amp * np.sin((px - plot_cx) / plot_w * math.pi * freq + phase) + tilt * (px - plot_cx)
    env = np.exp(-((py - yc) / sigma) ** 2)
    window = np.sin(np.pi * tx) ** 0.85
    rgb = c_a[None, None, :] + (c_b - c_a)[None, None, :] * tx[..., None]
    _apply(canvas, (ix0, iy0, ix1, iy1), rgb, strength * env * window, clip)


# --------------------------------------------------------------------------- embedded zero toggle
# Geometry is defined in output logical pixels; the same numbers drive the
# drawing and the public hit-test so Tk and Pillow can never drift apart.
TOGGLE_HALF_W = 20.0          # capsule half width  -> 40 px wide
TOGGLE_HALF_H = 57.0          # capsule half height -> 114 px tall
TOGGLE_RIGHT_INSET = 32.0     # capsule centre x = width - 32
TOGGLE_CENTER_Y_RATIO = 0.52  # capsule centre y = height * 0.52
TOGGLE_LABEL_GAP = 17.0       # "归零~" centre sits this far above the capsule
TOGGLE_HIT_PAD_X = 27.0       # hit rect extends 7 px past the capsule on each side
TOGGLE_HIT_TOP = 11.0         # extra above the label centre
TOGGLE_HIT_BOTTOM = 7.0       # extra below the capsule
TOGGLE_KNOB_R = 15.6

# --------------------------------------------------------------------------- drawdown slider (v4)
# Page-2's right-hand control is now an upward army-cut slider.  The legacy
# toggle geometry above is kept only for source/API compatibility; no UI
# drawing or click target uses it.  All slider numbers are logical pixels at
# the 416x320 production size and share one geometry table for drawing,
# hit-testing and Tk drag handling.
SLIDER_RIGHT_INSET = 32.0       # cx = width - 32  -> 384 at 416 px
SLIDER_TRACK_HALF_W = 9.0       # rail 18 px wide  -> x 375..393
SLIDER_TRACK_TOP = 58.0         # rail top at 416x320
SLIDER_TRACK_BOTTOM = 280.0     # rail bottom at 416x320 (222 px tall)
SLIDER_KNOB_R = 11.0            # porcelain pearl, 22 px diameter
SLIDER_HIT_HALF_W = 22.0        # comfortable 44 px hit corridor
SLIDER_HIT_TOP = 54.0           # 4 px clear of pacify hit bottom (50)
SLIDER_HIT_BOTTOM = 310.0       # includes the bottom button row
SLIDER_LABEL_CY = 298.0
SLIDER_DETENT_TOL = 0.035       # ±7 px of the 200 px knob travel
SLIDER_MIN_HEIGHT = 240.0       # smaller canvases hide the slider

# Page-2 bottom snapshot button ("调教AI"), painted where the old
# "清零 · 裁军" caption used to sit (centred on SLIDER_LABEL_CY).  The button
# owns its own hit rectangle; the card excludes that rectangle from the
# slider corridor so a button click can never start a slider drag.
PILOT_BUTTON_LABEL = "调教AI"
PILOT_BUTTON_HALF_W = 27.0      # drawn frosted pill: 54 px wide
PILOT_BUTTON_HALF_H = 10.5      # 21 px tall -> radius 10.5
PILOT_BUTTON_HIT_HALF_W = 30.0  # comfortable 60 px hit corridor
PILOT_BUTTON_HIT_HALF_H = 12.0


def _toggle_enabled(width, height, right_reserve) -> bool:
    try:
        reserve = int(right_reserve or 0)
    except (TypeError, ValueError):
        reserve = 0
    return bool(reserve > 0 and reserve < int(width) - 24 and width >= 180 and height >= 140)


def _controls_enabled(width, height, right_reserve) -> bool:
    """Whether the page-2 right-hand controls (pacify pill / slider) exist."""
    return _toggle_enabled(width, height, right_reserve)


def _toggle_geometry(width, height, right_reserve=102):
    """Internal geometry (logical px) or None when no button is drawn."""
    if not _toggle_enabled(width, height, right_reserve):
        return None
    W, H = float(width), float(height)
    cx = W - TOGGLE_RIGHT_INSET
    cy = H * TOGGLE_CENTER_Y_RATIO
    hw, hh = TOGGLE_HALF_W, TOGGLE_HALF_H
    x0, x1, y0, y1 = cx - hw, cx + hw, cy - hh, cy + hh
    label_cy = y0 - TOGGLE_LABEL_GAP
    hit_w = TOGGLE_HIT_PAD_X if TOGGLE_HIT_PAD_X >= hw + 3 else hw + 4.0
    hit = (
        int(round(cx - hit_w)),
        int(round(label_cy - TOGGLE_HIT_TOP)),
        int(round(cx + hit_w - 1.0)),
        int(round(y1 + TOGGLE_HIT_BOTTOM)),
    )
    return {
        "cx": cx, "cy": cy, "hw": hw, "hh": hh,
        "x0": x0, "x1": x1, "y0": y0, "y1": y1,
        "label_cy": label_cy,
        "knob_off_cy": y0 + hw + 1.0,
        "knob_on_cy": y1 - hw - 1.0,
        "hit": hit,
    }


def anger_toggle_rect(width, height, right_reserve=102):
    """Logical hit rectangle ``(x0, y0, x1, y1)`` for the embedded "归零~" toggle.

    The rectangle is half-open: a click toggles when
    ``x0 <= x < x1 and y0 <= y < y1``.  It covers the capsule plus the small
    "归零~" label above it and a few pixels of breathing room around both.
    For 416x320 / right_reserve=102 it returns ``(357, 81, 410, 230)``.
    When no toggle is drawn (right_reserve <= 0 or the canvas is too small)
    the empty rectangle ``(0, 0, 0, 0)`` is returned.
    """
    geom = _toggle_geometry(width, height, right_reserve)
    return geom["hit"] if geom is not None else (0, 0, 0, 0)


def anger_toggle_hit(x, y, width, height, right_reserve=102) -> bool:
    """Convenience hit test in output logical pixels (same units as Tk event x/y)."""
    x0, y0, x1, y1 = anger_toggle_rect(width, height, right_reserve)
    return bool(x1 > x0 and y1 > y0 and x0 <= x < x1 and y0 <= y < y1)


def anger_toggle_state(view) -> bool:
    """True = ON ("已归零" visual).  Only ``view['mode'] == 'suppress'`` is ON."""
    return isinstance(view, dict) and view.get("mode") == "suppress"


def _capsule_cov(px, py, cx, y0, y1, r, K):
    """Anti-aliased coverage of a vertical stadium (rounded capsule)."""
    half = (y1 - y0) * 0.5
    r = min(float(r), half)
    mid = (y0 + y1) * 0.5
    dx = px - cx
    dy = np.maximum(np.abs(py - mid) - (half - r), 0.0)
    dist = np.sqrt(dx * dx + dy * dy) - r
    return np.clip(0.5 - dist * K, 0.0, 1.0).astype(np.float32)


def _draw_toggle(canvas, K, clip, geom, on, th):
    """Embedded vertical liquid-glass capsule toggle, drawn straight on the stage.

    Off: frosted porcelain-blue / lavender rail, porcelain knob at the top.
    On : saturated azure-cobalt rail, glowing aura, porcelain knob at the bottom
         (the checkmark is inked later in the text layer).
    """
    cx, cy = geom["cx"], geom["cy"]
    hw, hh = geom["hw"], geom["hh"]
    y0, y1 = geom["y0"], geom["y1"]

    # ---------------- soft aura + diffuse contact shadow (no backing panel)
    if on:
        _blob(canvas, K, clip, cx, cy, hw * 2.46, hh * 1.06, _c("#3D8BFF"), 0.34, decay=2.15)
        _blob(canvas, K, clip, cx, cy, hw * 1.58, hh * 0.90, _c("#7FD4FF"), 0.30, decay=2.35)
        _blob(canvas, K, clip, cx, y0 + 10.0, hw * 1.22, hh * 0.52, _c("#BCEBFF"), 0.26, decay=2.5)
    else:
        _blob(canvas, K, clip, cx, cy, hw * 2.25, hh * 1.00, _c("#8FB0FF"), 0.19, decay=2.15)
        _blob(canvas, K, clip, cx, cy, hw * 1.44, hh * 0.86, _c("#BCC2FF"), 0.17, decay=2.35)
    _blob(canvas, K, clip, cx + 0.7, cy + 4.8, hw * 1.30, hh * 0.97, _c("#375283"), 0.21, decay=2.3)
    _blob(canvas, K, clip, cx, y1 + 1.5, hw * 0.82, 3.8, _c("#314C7D"), 0.24, decay=2.2)

    reg = _region(canvas, K, cx - hw - 2.4, y0 - 2.4, cx + hw + 2.4, y1 + 2.4)
    if reg is None:
        return
    ix0, iy0, ix1, iy1, px, py = reg
    sub = canvas[iy0:iy1, ix0:ix1]
    clip_s = clip[iy0:iy1, ix0:ix1] if clip is not None else 1.0
    dx = px - cx
    d = np.clip(dx / hw, -1.0, 1.0)
    t = np.clip((py - y0) / (y1 - y0), 0.0, 1.0)
    cov = _capsule_cov(px, py, cx, y0, y1, hw, K)
    vis = np.clip(cov * clip_s, 0.0, 1.0)
    cov_in = _capsule_cov(px, py, cx, y0 + 1.15, y1 - 1.15, hw - 1.15, K)
    rim = np.clip(cov - cov_in, 0.0, 1.0)

    if on:
        track_stops = [(0.0, "#8BD5FF"), (0.15, "#58AEFF"), (0.38, "#3184F6"), (0.62, "#205FE7"),
                       (0.84, "#1746C9"), (1.0, "#1335A6")]
        rim_stops = [(0.0, "#EFFAFF"), (0.26, "#9CDDFF"), (0.62, "#4A9EF6"), (1.0, "#11379A")]
        track_alpha, knob_alpha = 0.97, 0.36
    else:
        track_stops = [(0.0, "#F7FAFF"), (0.15, "#E5EDFF"), (0.38, "#CEDBFC"), (0.62, "#B4C6F5"),
                       (0.84, "#9BB0EC"), (1.0, "#879FE3")]
        rim_stops = [(0.0, "#FFFFFF"), (0.30, "#F2F6FF"), (0.66, "#C4D4FA"), (1.0, "#6D87CD")]
        track_alpha, knob_alpha = 0.94, 0.30

    def over(rgb, alpha):
        sub[...] += (np.asarray(rgb, np.float32) - sub) * np.clip(alpha * clip_s, 0.0, 1.0)[..., None]

    def screen(rgb, alpha):
        scr = 255.0 - (255.0 - sub) * (255.0 - np.asarray(rgb, np.float32)) / 255.0
        sub[...] += (scr - sub) * np.clip(alpha * clip_s, 0.0, 1.0)[..., None]

    # ---------------- frosted / charged glass track
    mult = (0.88 + 0.18 * np.exp(-((d + 0.30) / 0.50) ** 2)
            + 0.07 * np.exp(-((d - 0.72) / 0.18) ** 2)
            - 0.10 * np.clip((np.abs(d) - 0.86) / 0.14, 0.0, 1.0) ** 2)
    track_rgb = np.clip(_gradient(track_stops, t) * mult[..., None], 0.0, 255.0)
    sub[...] += (track_rgb - sub) * (vis * track_alpha)[..., None]

    # glass rim (bright on top, deep contour below)
    over(_gradient(rim_stops, t), rim * 0.88)
    # crisp top-left lens highlight
    crescent = np.clip(cov - _capsule_cov(px, py, cx + 0.85, y0 + 0.9, y1 + 0.9, hw, K), 0.0, 1.0)
    over(_f32(255, 255, 255), crescent * np.clip(1.0 - t / 0.80, 0.0, 1.0) * 0.72)

    # long specular streak + short companion on the glass
    win_y = np.clip((t - 0.02) / 0.10, 0.0, 1.0) * np.clip((0.985 - t) / 0.24, 0.0, 1.0) ** 0.7
    over(_f32(255, 255, 255), np.exp(-((d + 0.50) / 0.10) ** 2) * win_y * cov * (0.40 if on else 0.44))
    win_y2 = np.clip((t - 0.05) / 0.10, 0.0, 1.0) * np.clip((0.88 - t) / 0.30, 0.0, 1.0)
    over(_f32(255, 255, 255), np.exp(-((d - 0.62) / 0.065) ** 2) * win_y2 * cov * 0.24)

    # luminous liquid volume in the empty half of the rail
    if on:
        glow = np.exp(-(((px - cx) / (hw * 0.62)) ** 2 + ((py - (y0 + hh * 0.44)) / (hh * 0.34)) ** 2))
        screen(_f32(196, 235, 255), glow * cov * 0.34)
    else:
        glow = np.exp(-(((px - cx) / (hw * 0.62)) ** 2 + ((py - (y1 - hh * 0.36)) / (hh * 0.32)) ** 2))
        screen(_f32(255, 255, 255), glow * cov * 0.36)

    # tiny suspended bubbles (liquid glass cue; they swap halves with the knob)
    bubbles = ([(cx + 4.8, cy - 27.0, 1.7, 0.40), (cx - 4.5, cy - 16.0, 1.1, 0.33), (cx + 1.0, cy - 38.0, 0.8, 0.26)]
               if on else
               [(cx - 4.5, cy + 23.0, 1.8, 0.42), (cx + 4.5, cy + 34.0, 1.2, 0.34), (cx - 1.5, cy + 44.0, 0.8, 0.28)])
    for bx, by, br, ba in bubbles:
        bb = np.exp(-(((px - bx) ** 2 + (py - by) ** 2) / (br * br)) * 1.6) * cov
        over(_f32(255, 255, 255), bb * ba)

    # ---------------- porcelain knob
    rk = TOGGLE_KNOB_R
    kcy = geom["knob_on_cy"] if on else geom["knob_off_cy"]
    # shadow thrown on the track below the knob
    r2 = ((px - cx - 0.4) / (rk * 1.04)) ** 2 + ((py - kcy - 3.2) / (rk * 1.02)) ** 2
    over(_f32(35, 62, 120) if on else _f32(55, 82, 136), 0.34 * np.exp(-2.2 * r2) * cov_in)

    cov_k = _ellipse_cov(px, py, cx, kcy, rk, rk, K)
    vis_k = np.clip(cov_k * clip_s, 0.0, 1.0)
    if on:
        knob_stops = [(0.0, "#FFFFFF"), (0.22, "#FFFFFF"), (0.48, "#F5FBFF"), (0.72, "#DDEEFF"),
                      (0.90, "#B7D8FB"), (1.0, "#8DBCEF")]
    else:
        knob_stops = [(0.0, "#FFFFFF"), (0.24, "#FFFFFF"), (0.50, "#F5F9FF"), (0.75, "#E0E9F7"),
                      (0.92, "#C4D2EA"), (1.0, "#A9BADA")]
    hx, hy = cx - 0.33 * rk, kcy - 0.39 * rk
    q = np.clip(np.sqrt((px - hx) ** 2 + (py - hy) ** 2) / (rk * 1.72), 0.0, 1.0)
    knob_rgb = _gradient(knob_stops, q)
    sub[...] += (knob_rgb - sub) * vis_k[..., None]

    # knob contour
    kedge = np.clip(cov_k - _ellipse_cov(px, py, cx, kcy, rk - 0.80, rk - 0.80, K), 0.0, 1.0)
    over(_f32(52, 105, 196) if on else _f32(104, 130, 177), kedge * 0.58)
    # bottom-right bounce light, top-left crescent highlight
    bounce = np.clip(cov_k - _ellipse_cov(px, py, cx - 0.85, kcy - 0.95, rk, rk, K), 0.0, 1.0)
    over(_f32(120, 185, 255) if on else _f32(190, 208, 246), bounce * (0.40 if on else 0.30))
    kcres = np.clip(cov_k - _ellipse_cov(px, py, cx + 0.85, kcy + 0.95, rk, rk, K), 0.0, 1.0)
    over(_f32(255, 255, 255), kcres * 0.84)
    # specular glints
    glint = _ellipse_cov(px, py, cx - 0.34 * rk, kcy - 0.40 * rk, rk * 0.20, rk * 0.115, K)
    over(_f32(255, 255, 255), glint * 0.95)
    glint2 = _ellipse_cov(px, py, cx + 0.34 * rk, kcy + 0.28 * rk, rk * 0.055, rk * 0.15, K)
    over(_f32(246, 252, 255), glint2 * 0.38)

    # ---------------- active sparkle accents (on state only)
    if on:
        _star(canvas, K, clip, cx + hw * 0.72, y0 + 7.5, 3.3, _f32(234, 248, 255), 0.92)
        _star(canvas, K, clip, cx - hw * 0.82, y1 - 8.0, 2.0, _f32(255, 255, 255), 0.80)
        _star(canvas, K, clip, cx + hw * 0.58, y1 - 19.0, 1.7, _f32(255, 244, 214), 0.70)
    else:
        _star(canvas, K, clip, cx + hw * 0.58, y0 + 3.2, 2.2, _f32(255, 255, 255), 0.72)


def _draw_drawdown_slider(canvas, K, clip, geom, position, detent, locked):
    """Paint the slender centred bidirectional slider on the glass stage.

    ``position`` runs from 0.0 (bottom: reinforce the army until every AI's
    anger is cleared) through 0.5 (centre: current actual baseline) to 1.0
    (top: disarm to zero own troops, making the AI angrier).  Sliding up from
    the centre fills the upper half with azure liquid; sliding down fills the
    lower half with jade-aqua liquid.  At rest only the porcelain knob sits on
    the centre marker.  The no-intention state is pale/desaturated and locked
    to the centre.  A ruby detent gem is drawn separately in the text layer at
    ``detent`` (visual position of the first-anger notch).
    """
    cx = geom["cx"]
    hw = geom["track_hw"]
    rk = geom["knob_r"]
    y0, y1 = geom["track_top"], geom["track_bottom"]
    p = 0.0 if locked else max(0.0, min(1.0, position))
    kcy = geom["bottom_cy"] - p * geom["travel"]
    mid_y = (geom["top_cy"] + geom["bottom_cy"]) * 0.5
    up = max(0.0, p - 0.5)
    down = max(0.0, 0.5 - p)
    x0, x1 = cx - hw, cx + hw

    # soft aura / contact shadow (kept tight so it never touches the pacify pill)
    if locked:
        _blob(canvas, K, clip, cx, (y0 + y1) * 0.5, hw * 1.85, (y1 - y0) * 0.52,
              _c("#92A6C8"), 0.11, decay=2.2)
        _blob(canvas, K, clip, cx + 0.8, (y0 + y1) * 0.5 + 3.0, hw * 1.25, (y1 - y0) * 0.50,
              _c("#4F6A98"), 0.10, decay=2.3)
    elif up > 0.0005:
        _blob(canvas, K, clip, cx, (y0 + y1) * 0.5, hw * 2.55, (y1 - y0) * 0.54,
              _c("#3D8BFF"), 0.25, decay=2.1)
        _blob(canvas, K, clip, cx, (kcy + mid_y) * 0.5, hw * 2.15,
              max(14.0, 0.55 * (mid_y - kcy)), _c("#7FD4FF"), 0.16, decay=2.2)
        if up >= 0.45:
            _blob(canvas, K, clip, cx, y0 + 10.0, hw * 1.55, 10.0, _c("#5CAEFF"), 0.18, decay=2.1)
    elif down > 0.0005:
        _blob(canvas, K, clip, cx, (y0 + y1) * 0.5, hw * 2.55, (y1 - y0) * 0.54,
              _c("#1FBFC9"), 0.23, decay=2.1)
        _blob(canvas, K, clip, cx, (kcy + mid_y) * 0.5, hw * 2.15,
              max(14.0, 0.55 * (kcy - mid_y)), _c("#7BF0E4"), 0.16, decay=2.2)
        if down >= 0.45:
            _blob(canvas, K, clip, cx, y1 - 10.0, hw * 1.55, 10.0, _c("#36D3D0"), 0.17, decay=2.1)
    else:
        _blob(canvas, K, clip, cx, (y0 + y1) * 0.5, hw * 2.25, (y1 - y0) * 0.52,
              _c("#8FB0FF"), 0.14, decay=2.15)
        _blob(canvas, K, clip, cx, mid_y, hw * 1.6, 22.0, _c("#DCE8FF"), 0.18, decay=2.2)

    reg = _region(canvas, K, x0 - 2.8, y0 - 2.8, x1 + 2.8, y1 + 2.8)
    if reg is None:
        return
    ix0, iy0, ix1, iy1, px, py = reg
    sub = canvas[iy0:iy1, ix0:ix1]
    clip_s = clip[iy0:iy1, ix0:ix1] if clip is not None else 1.0

    cov = _capsule_cov(px, py, cx, y0, y1, hw, K)
    vis = np.clip(cov * clip_s, 0.0, 1.0)

    def over(rgb, alpha):
        sub[...] += (np.asarray(rgb, np.float32) - sub) * np.clip(alpha * clip_s, 0.0, 1.0)[..., None]

    # ---------------- frosted / locked rail
    t = np.clip((py - y0) / max(1.0, y1 - y0), 0.0, 1.0)
    if locked:
        track_stops = [(0.0, "#F6F9FE"), (0.45, "#E7EFF9"), (1.0, "#C9D8EC")]
        rim_stops = [(0.0, "#FFFFFF"), (0.55, "#E4EDF8"), (1.0, "#91A6C4")]
        track_alpha = 0.86
    else:
        track_stops = [(0.0, "#F8FBFF"), (0.26, "#E5EFFF"), (0.62, "#C7D9FA"), (1.0, "#A3BDE8")]
        rim_stops = [(0.0, "#FFFFFF"), (0.34, "#F2F6FF"), (0.70, "#C4D4FA"), (1.0, "#6D87CD")]
        track_alpha = 0.95
    sub[...] += (_gradient(track_stops, t) - sub) * (vis * track_alpha)[..., None]

    cov_in = _capsule_cov(px, py, cx, y0 + 0.8, y1 - 0.8, hw - 0.8, K)
    rim = np.clip(cov - cov_in, 0.0, 1.0)
    over(_gradient(rim_stops, t), rim * 0.88)

    # long porcelain highlight on the left third of the rail
    side_win = np.clip((py - (y0 + 4.0)) / 4.0, 0.0, 1.0) * np.clip(((y1 - 4.0) - py) / 5.0, 0.0, 1.0)
    streak = np.exp(-((px - (cx - 0.43 * hw)) / 0.95) ** 2) * side_win * cov * (0.32 if locked else 0.48)
    over(_f32(255, 255, 255), streak)

    # ---------------- luminous liquid between the centre line and the knob
    if not locked and (up > 0.0005 or down > 0.0005):
        if up > 0.0005:
            liq_top, liq_bottom = kcy, mid_y
            liquid_stops = [(0.0, "#93DDFF"), (0.32, "#54AEFF"), (0.70, "#2D77F0"), (1.0, "#173FBB")]
            bubble_col = _f32(255, 255, 255)
        else:
            liq_top, liq_bottom = mid_y, kcy
            liquid_stops = [(0.0, "#D9FFF8"), (0.30, "#7CEFE0"), (0.66, "#2AC8C8"), (1.0, "#1484A8")]
            bubble_col = _f32(240, 255, 252)
        span = max(1.0, float(liq_bottom - liq_top))
        liquid_mask = (
            cov_in
            * np.clip((py - liq_top) * K + 0.5, 0.0, 1.0)
            * np.clip((liq_bottom - py) * K + 0.5, 0.0, 1.0)
        )
        t_liq = np.clip((py - liq_top) / span, 0.0, 1.0)
        liq_rgb = _gradient(liquid_stops, t_liq)
        sub[...] += (liq_rgb - sub) * np.clip(liquid_mask * 0.96, 0.0, 1.0)[..., None]
        liq_vis = np.clip(liquid_mask * clip_s, 0.0, 1.0)
        over(_f32(255, 255, 255),
             np.exp(-((px - (cx - 4.6)) / 0.75) ** 2) * liq_vis * 0.40)
        over(_f32(214, 245, 255),
             np.exp(-((px - (cx + 3.9)) / 0.55) ** 2) * liq_vis * 0.22)
        # suspended micro-bubbles (only where liquid actually exists)
        for frac_b, bx_off, br, ba in ((0.24, 3.3, 1.05, 0.30), (0.48, -3.0, 0.78, 0.24), (0.72, 1.2, 0.60, 0.18)):
            bx = cx + bx_off
            by = liq_top + frac_b * span
            if liq_top + 6.0 < by < liq_bottom - 6.0:
                bb = np.exp(-(((px - bx) ** 2 + (py - by) ** 2) / (br * br)) * 1.65) * liq_vis
                over(bubble_col, bb * ba)

    # ---------------- porcelain pearl knob
    ksh = _ellipse_cov(px, py, cx + 0.45, kcy + 2.2, rk * 1.08, rk * 1.02, K)
    over(_f32(16, 92, 108) if down > 0.0005 else (_f32(34, 63, 122) if not locked else _f32(80, 99, 136)), ksh * 0.26)
    cov_k = _ellipse_cov(px, py, cx, kcy, rk, rk, K)
    vis_k = np.clip(cov_k * clip_s, 0.0, 1.0)
    if locked:
        knob_stops = [(0.0, "#FCFDFF"), (0.42, "#EEF3FA"), (0.76, "#D9E3F1"), (1.0, "#BFCEE1")]
        knob_edge = _f32(120, 142, 178)
        knob_bounce = _f32(169, 192, 222)
    else:
        knob_stops = [(0.0, "#FFFFFF"), (0.34, "#FCFDFF"), (0.64, "#EAF4FF"), (0.86, "#D3E6FC"), (1.0, "#B5D2F2")]
        knob_edge = _f32(104, 132, 188)
        knob_bounce = _f32(104, 214, 220) if down > 0.0005 else _f32(119, 166, 241)
    q = np.clip(np.sqrt((px - cx) ** 2 + (py - kcy) ** 2) / max(1e-6, rk), 0.0, 1.0)
    sub[...] += (_gradient(knob_stops, q) - sub) * vis_k[..., None]
    kedge = np.clip(cov_k - _ellipse_cov(px, py, cx, kcy, rk - 0.72, rk - 0.72, K), 0.0, 1.0)
    over(knob_edge, kedge * 0.62)
    bounce = np.clip(cov_k - _ellipse_cov(px, py, cx - 0.80, kcy - 0.90, rk, rk, K), 0.0, 1.0)
    over(knob_bounce, bounce * (0.26 if locked else 0.36))
    kcres = np.clip(cov_k - _ellipse_cov(px, py, cx + 0.80, kcy + 0.90, rk, rk, K), 0.0, 1.0)
    over(_f32(255, 255, 255), kcres * 0.82)
    glint = _ellipse_cov(px, py, cx - 0.35 * rk, kcy - 0.40 * rk, rk * 0.20, rk * 0.115, K)
    over(_f32(255, 255, 255), glint * 0.93)
    glint2 = _ellipse_cov(px, py, cx + 0.35 * rk, kcy + 0.31 * rk, rk * 0.085, rk * 0.13, K)
    over(_f32(255, 255, 255), glint2 * (0.24 if locked else 0.38))

    # full-travel ice sparkles (never on the locked state)
    if not locked and up > 0.465:
        _star(canvas, K, clip, cx + 15.0, y0 + 25.0, 1.7, _f32(255, 255, 255), 0.88)
        _star(canvas, K, clip, cx - 14.2, y0 + 56.0, 1.25, _f32(231, 247, 255), 0.80)
        _star(canvas, K, clip, cx + 13.6, y1 - 36.0, 1.4, _f32(255, 255, 255), 0.82)
        _star(canvas, K, clip, cx - 13.8, y1 - 70.0, 1.0, _f32(222, 245, 255), 0.68)
    if not locked and down > 0.465:
        _star(canvas, K, clip, cx + 14.6, y1 - 24.0, 1.65, _f32(235, 255, 249), 0.86)
        _star(canvas, K, clip, cx - 13.8, y1 - 55.0, 1.25, _f32(224, 255, 248), 0.80)
        _star(canvas, K, clip, cx + 13.4, y0 + 38.0, 1.35, _f32(255, 255, 255), 0.78)
        _star(canvas, K, clip, cx - 13.6, y0 + 71.0, 1.0, _f32(226, 246, 255), 0.66)


def _draw_pacify_button(canvas, K, clip, geom, on):
    """Tiny horizontal liquid-glass pill for the page-2 "外交安抚" toggle.

    OFF: frosted porcelain-blue rail with a deep-blue label drawn later in the
    text layer.  ON: saturated azure/cobalt glass with an icy aura and a white
    label.  Only the four-character label is drawn (no icon / second line).
    """
    cx, cy = geom["cx"], geom["cy"]
    hw, hh = geom["hw"], geom["hh"]
    x0, x1, y0, y1 = geom["x0"], geom["x1"], geom["y0"], geom["y1"]

    # ---------------- soft aura / contact shadow (kept tight above "归零~")
    if on:
        _blob(canvas, K, clip, cx, cy + 0.8, hw * 1.20, hh * 1.52, _c("#3D8BFF"), 0.34, decay=2.15)
        _blob(canvas, K, clip, cx, cy, hw * 0.98, hh * 1.22, _c("#7FD4FF"), 0.26, decay=2.35)
    else:
        _blob(canvas, K, clip, cx, cy + 1.6, hw * 1.04, hh * 1.16, _c("#375283"), 0.20, decay=2.3)
        _blob(canvas, K, clip, cx, cy, hw * 1.02, hh * 1.10, _c("#8FB0FF"), 0.10, decay=2.3)

    reg = _region(canvas, K, x0 - 2.0, y0 - 2.0, x1 + 2.0, y1 + 2.0)
    if reg is None:
        return
    ix0, iy0, ix1, iy1, px, py = reg
    sub = canvas[iy0:iy1, ix0:ix1]
    clip_s = clip[iy0:iy1, ix0:ix1] if clip is not None else 1.0
    t = np.clip((py - y0) / max(1e-6, y1 - y0), 0.0, 1.0)
    d = np.clip((px - cx) / hw, -1.0, 1.0)

    r = min(hw, hh)
    # horizontal capsule coverage: swap (px, py) roles of the vertical helper
    cov = _capsule_cov(py, px, cy, x0, x1, r, K)
    vis = np.clip(cov * clip_s, 0.0, 1.0)
    cov_in = _capsule_cov(py, px, cy, x0 + 0.9, x1 - 0.9, r - 0.9, K)
    rim = np.clip(cov - cov_in, 0.0, 1.0)

    if on:
        track_stops = [(0.0, "#79C6FF"), (0.30, "#489CFC"), (0.62, "#2670EE"), (1.0, "#1646C4")]
        rim_stops = [(0.0, "#EAF8FF"), (0.45, "#9CD7FF"), (1.0, "#0F3DAF")]
        track_alpha, rim_alpha = 0.98, 0.95
    else:
        track_stops = [(0.0, "#FCFEFF"), (0.42, "#EBF3FF"), (1.0, "#D2E1FA")]
        rim_stops = [(0.0, "#FFFFFF"), (0.45, "#FFFFFF"), (1.0, "#8FAFE0")]
        track_alpha, rim_alpha = 0.97, 0.94

    def over(rgb, alpha):
        sub[...] += (np.asarray(rgb, np.float32) - sub) * np.clip(alpha * clip_s, 0.0, 1.0)[..., None]

    # ---------------- frosted / charged glass body
    mult = (0.965 + 0.055 * np.exp(-((d + 0.22) / 0.55) ** 2)
            - 0.045 * np.clip((np.abs(d) - 0.82) / 0.18, 0.0, 1.0) ** 2)
    track_rgb = np.clip(_gradient(track_stops, t) * mult[..., None], 0.0, 255.0)
    sub[...] += (track_rgb - sub) * (vis * track_alpha)[..., None]

    # glass rim: bright at the top, deeper blue at the foot
    over(_gradient(rim_stops, t), rim * rim_alpha)

    # crisp inner top lens highlight + small left-cap glint
    hl = _capsule_cov(py, px, y0 + 3.0, x0 + 7.0, x1 - 7.0, 0.50, K)
    over(_f32(255, 255, 255), hl * (0.72 if on else 0.86))
    gl = _ellipse_cov(px, py, x0 + 9.0, y0 + 7.5, 2.4, 1.15, K)
    over(_f32(255, 255, 255), gl * (0.55 if on else 0.38))


def _draw_pilot_button(canvas, K, clip, geom, disabled):
    """Small frosted azure pill behind the bottom "调教AI" caption.

    Enabled: saturated azure glass with a white caption (drawn in the text
    layer).  Disabled (the model's own no-intention / no-eligible lock):
    pale porcelain pill with a muted caption.
    """
    if geom is None:
        return
    cx, cy = geom["cx"], geom["cy"]
    hw, hh = geom["hw"], geom["hh"]
    x0, x1, y0, y1 = geom["x0"], geom["x1"], geom["y0"], geom["y1"]
    if disabled:
        _blob(canvas, K, clip, cx, cy + 1.0, hw * 1.18, hh * 1.05, _c("#8FA3C2"), 0.15, decay=2.3)
    else:
        _blob(canvas, K, clip, cx, cy + 0.8, hw * 1.32, hh * 1.24, _c("#3D8BFF"), 0.28, decay=2.15)
        _blob(canvas, K, clip, cx, cy, hw * 1.08, hh * 1.10, _c("#7FD4FF"), 0.20, decay=2.35)
    reg = _region(canvas, K, x0 - 2.0, y0 - 2.0, x1 + 2.0, y1 + 2.0)
    if reg is None:
        return
    ix0, iy0, ix1, iy1, px, py = reg
    sub = canvas[iy0:iy1, ix0:ix1]
    clip_s = clip[iy0:iy1, ix0:ix1] if clip is not None else 1.0
    t = np.clip((py - y0) / max(1e-6, y1 - y0), 0.0, 1.0)
    d = np.clip((px - cx) / hw, -1.0, 1.0)
    r = min(hw, hh)
    cov = _capsule_cov(py, px, cy, x0, x1, r, K)
    vis = np.clip(cov * clip_s, 0.0, 1.0)
    cov_in = _capsule_cov(py, px, cy, x0 + 0.9, x1 - 0.9, r - 0.9, K)
    rim = np.clip(cov - cov_in, 0.0, 1.0)
    if disabled:
        track_stops = [(0.0, "#F7FAFE"), (0.45, "#E9EFF8"), (1.0, "#D2DDEC")]
        rim_stops = [(0.0, "#FFFFFF"), (0.50, "#EEF3FA"), (1.0, "#9FB2CC")]
        track_alpha, rim_alpha = 0.94, 0.90
    else:
        track_stops = [(0.0, "#8BD5FF"), (0.18, "#58AEFF"), (0.42, "#3184F6"), (0.68, "#205FE7"), (1.0, "#1746C9")]
        rim_stops = [(0.0, "#EFFAFF"), (0.28, "#9CDDFF"), (0.64, "#4A9EF6"), (1.0, "#11379A")]
        track_alpha, rim_alpha = 0.97, 0.94

    def over(rgb, alpha):
        sub[...] += (np.asarray(rgb, np.float32) - sub) * np.clip(alpha * clip_s, 0.0, 1.0)[..., None]

    mult = (0.965 + 0.055 * np.exp(-((d + 0.22) / 0.55) ** 2)
            - 0.045 * np.clip((np.abs(d) - 0.82) / 0.18, 0.0, 1.0) ** 2)
    track_rgb = np.clip(_gradient(track_stops, t) * mult[..., None], 0.0, 255.0)
    sub[...] += (track_rgb - sub) * (vis * track_alpha)[..., None]
    over(_gradient(rim_stops, t), rim * rim_alpha)
    hl = _capsule_cov(py, px, y0 + 2.6, x0 + 7.0, x1 - 7.0, 0.50, K)
    over(_f32(255, 255, 255), hl * (0.70 if not disabled else 0.80))
    gl = _ellipse_cov(px, py, x0 + 8.0, y0 + 5.0, 2.2, 1.05, K)
    over(_f32(255, 255, 255), gl * (0.55 if not disabled else 0.35))


# --------------------------------------------------------------------------- chart geometry
def _trim_num(value: float) -> str:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(f - round(f)) < 1e-6:
        return str(int(round(f)))
    return f"{f:g}"


# --------------------------------------------------------------------------- "外交安抚" pill geometry
# Logical output pixels (416x320 with a side reservation).  The drawing, the
# public hit rect and the Tk bindings all share these numbers.
PACIFY_HALF_W = 27.0          # 54 px wide horizontal pill
PACIFY_HEIGHT = 26.0          # 26 px tall -> radius 13
PACIFY_TOP_PAD = 12.0         # pill top = panel top + 12*vs -> y=18 at 320 px
PACIFY_HIT_PAD_LEFT = 5.0     # hit x0 = pill x0 - 5     -> 352
PACIFY_HIT_PAD_RIGHT = 3.0    # hit x1 = pill x1 + 3     -> 414 (panel edge)
PACIFY_HIT_PAD_Y = 6.0        # hit y0/y1 padding        -> 12 / 50


def _size_ints(width, height):
    """Return rounded int (w, h) for public helpers, or None for junk input."""
    try:
        w = int(round(float(width)))
        h = int(round(float(height)))
    except (TypeError, ValueError, OverflowError):
        return None
    return w, h


def _pacify_geometry(width, height, right_reserve=102):
    """Internal logical-px geometry of the top-right pacify pill, or None."""
    if not _controls_enabled(width, height, right_reserve):
        return None
    W, H = float(width), float(height)
    vs = H / 320.0
    cx = W - TOGGLE_RIGHT_INSET
    x0, x1 = cx - PACIFY_HALF_W, cx + PACIFY_HALF_W
    y0 = (5.0 * vs + 1.0) + PACIFY_TOP_PAD * vs
    y1 = y0 + PACIFY_HEIGHT
    hit = (
        int(round(x0 - PACIFY_HIT_PAD_LEFT)),
        int(round(y0 - PACIFY_HIT_PAD_Y * vs)),
        int(round(min(W - 2.0, x1 + PACIFY_HIT_PAD_RIGHT))),
        int(round(y1 + PACIFY_HIT_PAD_Y * vs)),
    )
    return {
        "cx": cx, "cy": (y0 + y1) * 0.5, "hw": PACIFY_HALF_W, "hh": PACIFY_HEIGHT * 0.5,
        "x0": x0, "x1": x1, "y0": y0, "y1": y1, "hit": hit,
    }


def _point_in_rect(x, y, rect) -> bool:
    """Half-open hit test that tolerates None / NaN / inf / junk coordinates."""
    try:
        xf = float(x)
        yf = float(y)
    except (TypeError, ValueError, OverflowError):
        return False
    if not (math.isfinite(xf) and math.isfinite(yf)):
        return False
    try:
        x0, y0, x1, y1 = rect
    except (TypeError, ValueError):
        return False
    return bool(x1 > x0 and y1 > y0 and x0 <= xf < x1 and y0 <= yf < y1)


def _finite_number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _clamp01(value) -> float:
    number = _finite_number(value)
    if number is None:
        return 0.0
    return max(0.0, min(1.0, number))


def _slider_geometry(width, height, right_reserve=102):
    """Internal drawdown-slider geometry (logical px), or None when hidden."""
    wh = _size_ints(width, height)
    if wh is None:
        return None
    w, h = wh
    if w < 32 or h < 32 or w < 180 or h < SLIDER_MIN_HEIGHT:
        return None
    if not _controls_enabled(w, h, right_reserve):
        return None
    vs = float(h) / 320.0
    cx = float(w) - SLIDER_RIGHT_INSET
    pacify = _pacify_geometry(w, h, right_reserve)
    pacify_bottom = float(pacify["hit"][3]) if pacify is not None else 0.0
    track_top = max(SLIDER_TRACK_TOP * vs, pacify_bottom + 5.0)
    track_bottom = SLIDER_TRACK_BOTTOM * vs
    hw = SLIDER_TRACK_HALF_W
    rk = SLIDER_KNOB_R
    if track_bottom - track_top < 2.0 * rk + 24.0:
        return None
    top_cy = track_top + rk
    bottom_cy = track_bottom - rk
    travel = max(1.0, bottom_cy - top_cy)
    hit = (
        int(round(cx - SLIDER_HIT_HALF_W)),
        int(round(max(SLIDER_HIT_TOP * vs, pacify_bottom + 4.0))),
        int(round(cx + SLIDER_HIT_HALF_W)),
        int(round(SLIDER_HIT_BOTTOM * vs)),
    )
    return {
        "cx": cx, "vs": vs,
        "track_top": track_top, "track_bottom": track_bottom,
        "track_hw": hw, "knob_r": rk,
        "top_cy": top_cy, "bottom_cy": bottom_cy, "travel": travel,
        "mid_cy": (top_cy + bottom_cy) * 0.5,
        "label_cy": SLIDER_LABEL_CY * vs,
        "track": (cx - hw, track_top, cx + hw, track_bottom),
        "hit": hit,
    }


def anger_slider_track_rect(width, height, right_reserve=102):
    """Logical rectangle ``(x0, y0, x1, y1)`` of the visible slider rail.

    For 416x320 / an active reservation this is ``(375.0, 58.0, 393.0, 280.0)``.
    When the slider is hidden (no reservation, too-small canvas) the empty
    rectangle ``(0, 0, 0, 0)`` is returned.
    """
    geom = _slider_geometry(width, height, right_reserve)
    return geom["track"] if geom is not None else (0, 0, 0, 0)


def anger_slider_hit_rect(width, height, right_reserve=102):
    """Half-open logical hit rectangle of the bidirectional slider.

    At 416x320 this is ``(362, 54, 406, 310)``: a 44 px corridor around the
    18 px rail and the 22 px knob; the corridor nominally reaches y=310 but the
    bottom button row is carved out by :func:`anger_pilot_button_rect` and the
    card's hit test.  It is disjoint from the pacify pill hit
    ``(352, 12, 414, 50)``.  Hidden sliders return ``(0, 0, 0, 0)``.
    """
    geom = _slider_geometry(width, height, right_reserve)
    return geom["hit"] if geom is not None else (0, 0, 0, 0)


def anger_slider_hit(x, y, width, height, right_reserve=102) -> bool:
    """Whether logical output pixel (x, y) is on the drawdown slider."""
    return _point_in_rect(x, y, anger_slider_hit_rect(width, height, right_reserve))


def _pilot_button_geometry(width, height, right_reserve=102):
    """Internal geometry of the bottom "调教AI" button, or None when hidden.

    The button is painted at the same ``label_cy`` as the old slider caption,
    so drawing, the public hit rect and the card's Tk hit-testing share one
    table.  At 416x320 the hit rect is ``(354, 286, 414, 310)``.
    """
    sg = _slider_geometry(width, height, right_reserve)
    if sg is None:
        return None
    cx = float(sg["cx"])
    cy = float(sg["label_cy"])
    hw, hh = PILOT_BUTTON_HALF_W, PILOT_BUTTON_HALF_H
    hit = (
        int(round(cx - PILOT_BUTTON_HIT_HALF_W)),
        int(round(cy - PILOT_BUTTON_HIT_HALF_H)),
        int(round(cx + PILOT_BUTTON_HIT_HALF_W)),
        int(round(cy + PILOT_BUTTON_HIT_HALF_H)),
    )
    return {
        "cx": cx, "cy": cy, "hw": hw, "hh": hh,
        "x0": cx - hw, "x1": cx + hw, "y0": cy - hh, "y1": cy + hh,
        "hit": hit,
    }


def anger_pilot_button_rect(width, height, right_reserve=102):
    """Logical half-open hit rectangle ``(x0, y0, x1, y1)`` of "调教AI".

    The rectangle is aligned with the drawn caption centre (``label_cy``).
    When the bottom controls are hidden the empty rectangle ``(0, 0, 0, 0)``
    is returned.
    """
    geom = _pilot_button_geometry(width, height, right_reserve)
    return geom["hit"] if geom is not None else (0, 0, 0, 0)


def anger_pilot_button_pill_rect(width, height, right_reserve=102):
    """Drawn pill rectangle ``(x0, y0, x1, y1)`` of the bottom button.

    The base artwork uses this neutral pill; the card overlays the highlighted
    azure state at exactly this position while the pilot snapshot is ACTIVE.
    Returns floats in logical chart coordinates, or ``(0.0, 0.0, 0.0, 0.0)``.
    """
    geom = _pilot_button_geometry(width, height, right_reserve)
    if geom is None:
        return (0.0, 0.0, 0.0, 0.0)
    return (float(geom["x0"]), float(geom["y0"]), float(geom["x1"]), float(geom["y1"]))


def anger_pilot_button_hit(x, y, width, height, right_reserve=102) -> bool:
    """Whether logical output pixel (x, y) is on the "调教AI" button."""
    return _point_in_rect(x, y, anger_pilot_button_rect(width, height, right_reserve))


def anger_pilot_button_label_cy(width, height, right_reserve=102):
    """Logical y of the drawn "调教AI" caption centre, or None when hidden."""
    geom = _pilot_button_geometry(width, height, right_reserve)
    return geom["cy"] if geom is not None else None


def anger_slider_knob_cy(fraction, width, height, right_reserve=102):
    """Logical y of the knob centre for visual ``fraction`` in [0, 1], or None.

    0.0 is the bottom (cleared end), 0.5 is the centre (actual baseline) and
    1.0 is the top (zero-army end).  At 416x320: 0 -> 269, 0.5 -> 169, 1 -> 69.
    """
    geom = _slider_geometry(width, height, right_reserve)
    if geom is None:
        return None
    f = _finite_number(fraction)
    if f is None:
        return None
    f = max(0.0, min(1.0, f))
    return geom["bottom_cy"] - f * geom["travel"]


def anger_slider_fraction(y, width, height, right_reserve=102):
    """Map a logical pointer y to a clamped visual slider position [0, 1].

    f = 0 at the bottom (cleared end), f = 0.5 at the centre (actual baseline),
    f = 1 at the top of the travel (full army cut).
    """
    geom = _slider_geometry(width, height, right_reserve)
    if geom is None:
        return None
    yy = _finite_number(y)
    if yy is None:
        return None
    return max(0.0, min(1.0, (geom["bottom_cy"] - yy) / geom["travel"]))


def anger_slider_snap(fraction, trigger_fraction, tol=SLIDER_DETENT_TOL) -> float:
    """Clamp ``fraction`` and magnetically snap to a case-2 detent.

    Only an interior trigger (``0 < trigger < 1``) is magnetic; tolerance is
    measured in slider-fraction units (default ±0.035 ≈ ±7 logical px on the
    200 px travel).  Bad inputs degrade safely to a clamped fraction.
    """
    f = _clamp01(fraction)
    trigger = _finite_number(trigger_fraction)
    band = _finite_number(tol)
    if band is None or band < 0 or trigger is None or not (0.0 < trigger < 1.0):
        return f
    return trigger if abs(f - trigger) <= band else f


def anger_pacify_state(view) -> bool:
    """True = the "外交安抚" pill is ON (view is in pacify mode)."""
    return isinstance(view, dict) and (
        view.get("mode") == "pacify" or bool(view.get("pacifyActive"))
    )


def anger_pacify_rect(width, height, right_reserve=102):
    """Logical hit rectangle ``(x0, y0, x1, y1)`` (half-open) of the pacify pill.

    For 416x320 with a side reservation this is ``(352, 12, 414, 50)`` and the
    drawn pill is ``(357, 18, 411, 44)``.  When no pill is drawn (no reservation
    or a canvas smaller than 180x140) the empty rectangle ``(0, 0, 0, 0)`` is
    returned, mirroring :func:`anger_toggle_rect`.
    """
    wh = _size_ints(width, height)
    if wh is None:
        return (0, 0, 0, 0)
    w, h = wh
    if w < 32 or h < 32:
        return (0, 0, 0, 0)
    geom = _pacify_geometry(w, h, right_reserve)
    return geom["hit"] if geom is not None else (0, 0, 0, 0)


def anger_pacify_hit(x, y, width, height, right_reserve=102) -> bool:
    """Whether logical output pixel (x, y) lies on the pacify pill."""
    return _point_in_rect(x, y, anger_pacify_rect(width, height, right_reserve))


# --------------------------------------------------------------------------- shared rows / layout
def _view_is_no_eligible(view) -> bool:
    """True when the page-2 view is the available, empty eligible scope.

    ``no-eligible`` means targeters exist but none can currently coalition us.
    It is distinct from ``no-intention`` (no targeters at all) and from an
    ordinary all-zero baseline, and must never borrow the gentle-player quote
    or the "暂无潜在国家" copy that belong to those older states.
    """
    if not isinstance(view, dict):
        return False
    if str(view.get("emptyState") or "") == "no-eligible":
        return True
    if str(view.get("scopeState") or "") == "no-eligible":
        return True
    for key in ("drawdown", "slider"):
        sub = view.get(key)
        if isinstance(sub, dict) and str(sub.get("state") or "") == "no-eligible":
            return True
    if str(view.get("targeterScope") or "").strip().lower() == "eligible" and not (view.get("rows") or []):
        try:
            return int(view.get("allCount") or 0) > 0
        except (TypeError, ValueError):
            return False
    return False


def _anger_view_data(view) -> dict:
    """Normalize the chart view exactly once for both drawing and hit tests.

    This mirrors the historic inline normalization of ``render_anger_chart``
    (finite, non-negative values; hot = value > 0.0; yMax fallback; ticks).
    """
    view = view if isinstance(view, dict) else {}
    raw_rows = view.get("chartRows")
    if not isinstance(raw_rows, list):
        raw_rows = view.get("rows") or []
    raw_rows = [r for r in raw_rows if isinstance(r, dict)]
    rows = []
    for r in raw_rows:
        try:
            value = float(r.get("value") or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if not math.isfinite(value):
            value = 0.0
        value = max(0.0, value)
        tag = str(r.get("tag") or "")
        rows.append({
            "tag": tag,
            "label": str(r.get("chartLabel") or tag),
            "value": value,
            "isOther": bool(r.get("isOther")) or tag == "__other__",
        })
    n = len(rows)
    hot_idx = [i for i, r in enumerate(rows) if r["value"] > 0.0]
    calm_idx = [i for i, r in enumerate(rows) if r["value"] <= 0.0]
    ruby_idx = [i for i in hot_idx if not rows[i]["isOther"]]
    other_idx = [i for i, r in enumerate(rows) if r["isOther"]]
    hot = bool(hot_idx)
    all_calm = bool(n) and not hot
    mode = str(view.get("mode") or ("suppress" if all_calm else "actual"))
    try:
        y_max = float(view.get("yMax") or 0.0)
    except (TypeError, ValueError):
        y_max = 0.0
    if not math.isfinite(y_max) or y_max <= 0:
        peak = max([0.0] + [r["value"] for r in rows])
        y_max = float(max(200, int(math.ceil(peak / 100.0)) * 100))
    ticks_raw = view.get("yTicks")
    if isinstance(ticks_raw, (list, tuple)) and ticks_raw:
        ticks = []
        for tval in ticks_raw:
            try:
                ticks.append(float(tval))
            except (TypeError, ValueError):
                pass
        if not ticks:
            ticks = [0.0, y_max / 4, y_max / 2, y_max * 3 / 4, y_max]
    else:
        ticks = [0.0, y_max / 4, y_max / 2, y_max * 3 / 4, y_max]
    return {
        "rows": rows, "hot_idx": hot_idx, "calm_idx": calm_idx, "hot": hot,
        "ruby_idx": ruby_idx, "other_idx": other_idx,
        "all_calm": all_calm, "mode": mode, "y_max": y_max, "ticks": ticks,
    }


def _anger_y_pos(value: float, yb: float, plot_h: float, y_max: float) -> float:
    return yb - max(0.0, min(1.0, value / y_max)) * plot_h


def _anger_hot_top(value: float, yb: float, vs: float, plot_h: float, y_max: float) -> float:
    # keep even a tiny positive anger value visible as a jewel, not a 0px sliver
    return min(_anger_y_pos(value, yb, plot_h, y_max), yb - 4.5 * vs)


def _anger_layout(width, height, right_reserve, n: int, y_max: float, values=None) -> dict:
    """Single source of truth for the page-2 column layout + hot-pillar hit rects.

    ``render_anger_chart`` uses the same return values it previously computed
    inline, so image output is unchanged.  Public hit helpers call this with
    the same normalized rows and yMax.
    """
    W, H = float(width), float(height)
    vs = H / 320.0
    try:
        reserve = max(0, int(right_reserve or 0))
    except (TypeError, ValueError):
        reserve = 0
    # Legacy toggle is no longer shown; the right-hand reservation is active
    # whenever the page-2 controls are enabled.
    has_reserve = _controls_enabled(int(round(W)), int(round(H)), reserve)
    panel = (2.0, 5.0 * vs + 1.0, W - 2.0, H - 4.0)
    radius = 16.0
    # v2: the stage is always full-bleed; a reserve only reserves room on the
    # right for the embedded controls (nothing else occupies that side).
    stage_right = W
    axis_x = 41.0 if has_reserve else 43.0
    plot_right = (W - 64.0) if has_reserve else (W - 12.0)
    plot_top = 48.0 * vs
    yb = H - 66.0 * vs
    plot_h = max(10.0, yb - plot_top)
    plot_w = max(10.0, plot_right - axis_x)
    slot = (plot_w / n) if n else plot_w
    cxs = [axis_x + slot * (i + 0.5) for i in range(n)]
    hw = min(10.0, max(3.2, slot * 0.285)) if n else 9.4
    cols = []
    if values is not None:
        hit_hw = min(slot * 0.48, hw + 6.0) if n else 0.0
        for i, value in enumerate(values):
            hot = value > 0.0
            yt = _anger_hot_top(value, yb, vs, plot_h, y_max) if hot else None
            rect = None
            if hot:
                cx = cxs[i]
                rect = (cx - hit_hw, yt - 20.0 * vs, cx + hit_hw, yb + 8.0 * vs)
            cols.append({
                "index": i, "cx": cxs[i], "hw": hw, "value": value,
                "hot": hot, "yt": yt, "rect": rect,
            })
    return {
        "vs": vs, "has_reserve": has_reserve, "toggle": None,
        "panel": panel, "radius": radius, "stage_right": stage_right,
        "axis_x": axis_x, "plot_right": plot_right, "plot_top": plot_top,
        "yb": yb, "plot_h": plot_h, "plot_w": plot_w, "slot": slot,
        "hw": hw, "cxs": cxs, "dense": (_clamp_f(slot / 28.0, 0.70, 1.0) if n else 1.0),
        "n": n, "cols": cols,
    }


def _anger_bar_entries(view, width, height, right_reserve=102) -> list[dict]:
    """Internal: hot-pillar hit entries (geometry only, ignores pacify state)."""
    wh = _size_ints(width, height)
    if wh is None:
        return []
    w, h = wh
    if w < 32 or h < 32:
        return []
    data = _anger_view_data(view)
    rows = data["rows"]
    if not rows:
        return []
    layout = _anger_layout(w, h, right_reserve, len(rows), data["y_max"], [r["value"] for r in rows])
    out = []
    for col, row in zip(layout["cols"], rows):
        # The neutral Other average is not a real country: never a clickable
        # pacify pillar and never a hand-cursor target.
        if col["rect"] is None or row.get("isOther"):
            continue
        out.append({
            "tag": row["tag"], "index": col["index"], "value": col["value"], "rect": col["rect"],
        })
    return out


def anger_bar_rects(view, width=416, height=320, right_reserve=102) -> list[dict]:
    """Logical hot-pillar hit rectangles for the currently angry (red) rows only.

    Each entry is ``{"tag", "index", "value", "rect": (x0, y0, x1, y1)}`` with a
    half-open float rectangle in output logical pixels.  Rows with value <= 0
    (calm jade beads, already-pacified or cascade-calmed actors) are omitted.
    This helper only reports geometry; clicks are additionally gated on
    pacify mode by :func:`anger_bar_hit`.
    """
    return _anger_bar_entries(view, width, height, right_reserve)


def anger_bar_hit(x, y, view, width=416, height=320, right_reserve=102):
    """Return the tag of the hot red pillar under (x, y), or ``None``.

    A hit requires ALL of: a dict view in pacify mode (``anger_pacify_state``),
    controls drawn (a side reservation active / :func:`_toggle_geometry` not
    None), the row's current value > 0.0, and (x, y) inside its half-open hit
    rectangle.  NaN / None / out-of-bounds coordinates simply return ``None``.
    """
    if not isinstance(view, dict) or not anger_pacify_state(view):
        return None
    wh = _size_ints(width, height)
    if wh is None:
        return None
    w, h = wh
    if w < 32 or h < 32:
        return None
    if not _controls_enabled(w, h, right_reserve):
        return None
    for entry in _anger_bar_entries(view, w, h, right_reserve):
        if entry["tag"] and _point_in_rect(x, y, entry["rect"]):
            return entry["tag"]
    return None


def render_anger_chart(view, width, height, theme=LIGHT, right_reserve=0, pixel_scale=1, gentle_hint=False):
    """Paint the page-2 anger chart.  See module docstring for the contract."""
    view = view if isinstance(view, dict) else {}
    width = int(round(width))
    height = int(round(height))
    if width < 32 or height < 32:
        raise ValueError("chart size too small")
    th = _theme(theme)
    reserve = max(0, int(right_reserve or 0))
    has_reserve = _controls_enabled(width, height, reserve)
    pacify_geom = _pacify_geometry(width, height, reserve) if has_reserve else None
    pacify_on = anger_pacify_state(view)
    slider_geom = _slider_geometry(width, height, reserve)
    ps = max(1, int(pixel_scale or 1))
    K = float(SS * ps)
    W, H = float(width), float(height)
    Wp, Hp = int(round(W * K)), int(round(H * K))

    # ---------------- data (read-only)
    data = _anger_view_data(view)
    rows = data["rows"]
    n = len(rows)
    hot_idx = data["hot_idx"]
    calm_idx = data["calm_idx"]
    ruby_idx = data["ruby_idx"]
    other_idx = data["other_idx"]
    hot = data["hot"]
    all_calm = data["all_calm"]
    mode = data["mode"]
    y_max = data["y_max"]
    ticks = data["ticks"]

    # Centred bidirectional slider: driven by view['slider'] (position 0..1,
    # 0.5 = actual baseline).  Views crafted without it fall back to the
    # legacy upward-only drawdown mapping (fraction 0..1 -> centre..top).
    raw_dd = view.get("drawdown") if isinstance(view, dict) else None
    dd = raw_dd if isinstance(raw_dd, dict) else {}
    no_eligible = _view_is_no_eligible(view)
    raw_slider = view.get("slider") if isinstance(view, dict) else None
    sl = raw_slider if isinstance(raw_slider, dict) else {}
    if sl:
        slider_locked = bool(sl.get("locked")) or str(sl.get("state") or "") == "no-intention"
        slider_pos_value = _finite_number(sl.get("position"))
        slider_pos = 0.5 if slider_locked or slider_pos_value is None else _clamp01(slider_pos_value)
        slider_detent = _finite_number(sl.get("triggerPosition"))
        if slider_detent is None:
            trig_frac = _finite_number(sl.get("triggerFraction"))
            slider_detent = 0.5 + 0.5 * trig_frac if trig_frac is not None else None
    else:
        slider_locked = (
            bool(dd.get("locked"))
            or bool(dd.get("state") == "no-intention")
            or dd.get("canSlide") is False
        )
        legacy_frac = _clamp01(dd.get("fraction")) if not slider_locked else 0.0
        slider_pos = 0.5 + 0.5 * legacy_frac
        trig_frac = _finite_number(dd.get("triggerFraction"))
        slider_detent = 0.5 + 0.5 * trig_frac if trig_frac is not None else None
    if slider_locked or slider_detent is None or not (0.0 < slider_detent < 1.0):
        slider_detent = None
    gentle = (
        (bool(dd.get("gentle")) or bool(gentle_hint and slider_locked))
        and not rows
        and not no_eligible
    )

    # ---------------- layout (logical px)
    layout = _anger_layout(width, height, reserve, n, y_max, [r["value"] for r in rows])
    vs = layout["vs"]
    panel = layout["panel"]
    radius = layout["radius"]
    stage_right = layout["stage_right"]
    axis_x = layout["axis_x"]
    plot_right = layout["plot_right"]
    plot_top = layout["plot_top"]
    yb = layout["yb"]
    plot_h = layout["plot_h"]
    plot_w = layout["plot_w"]
    slot = layout["slot"]
    cxs = layout["cxs"]
    hw = layout["hw"]

    def y_pos(val: float) -> float:
        return _anger_y_pos(val, yb, plot_h, y_max)

    def hot_top(value: float) -> float:
        # keep even a tiny positive anger value visible as a jewel, not a 0px sliver
        return _anger_hot_top(value, yb, vs, plot_h, y_max)

    surface = _c(th["surface"])
    lx = ((np.arange(Wp, dtype=np.float32) + 0.5) / K)[None, :]
    ly = ((np.arange(Hp, dtype=np.float32) + 0.5) / K)[:, None]

    # ---------------- outer porcelain-glass panel
    P = _rr_mask(Wp, Hp, K, panel[0], panel[1], panel[2], panel[3], radius)
    tt = np.clip((ly - panel[1]) / max(1.0, panel[3] - panel[1]), 0.0, 1.0)
    tt = np.broadcast_to(tt, (Hp, Wp))
    grad = _gradient([(0.0, "#FEFFFF"), (0.42, "#F5F9FF"), (1.0, "#E7F0FC")], tt)
    canvas = surface[None, None, :] + (grad - surface[None, None, :]) * P[..., None]
    canvas = np.ascontiguousarray(canvas, dtype=np.float32)

    # ---------------- stage backdrop
    plot_cx = (axis_x + plot_right) * 0.5
    halo_R = min(plot_w * 0.455, plot_h * 0.58)
    halo_cx = plot_cx
    halo_cy = yb - plot_h * 0.42

    # upper airy blue / blush washes
    _blob(canvas, K, P, plot_cx - plot_w * 0.32, plot_top + plot_h * 0.10, plot_w * 0.42, plot_h * 0.30,
          _c("#9CC6FF"), 0.17, decay=2.2)
    _blob(canvas, K, P, plot_cx + plot_w * 0.36, plot_top + plot_h * 0.20, plot_w * 0.32, plot_h * 0.25,
          _c("#FFD3C4") if hot else _c("#B7E8FF"), 0.16 if hot else 0.13, decay=2.2)

    # halo: frosted glass moon-disc + astrolabe ring
    if all_calm:
        edge_tint = _c("#D6F3F0") if mode not in ("suppress", "reinforce") else _c("#DCEBFC")
        ring_c1, ring_c2 = ((_c("#63BFC6"), _c("#8FDCC9")) if mode not in ("suppress", "reinforce")
                            else (_c("#6FA5E8"), _c("#9CC8F2")))
    else:
        edge_tint = _c("#DCE9FF")
        ring_c1, ring_c2 = _c("#6E9DEA"), _c("#9EC5F2")
    hreg = _region(canvas, K, halo_cx - halo_R - 8.0, halo_cy - halo_R - 8.0,
                   halo_cx + halo_R + 8.0, halo_cy + halo_R + 8.0)
    if hreg is not None:
        hx0, hy0, hx1, hy1, hpx, hpy = hreg
        subh = canvas[hy0:hy1, hx0:hx1]
        cliph = P[hy0:hy1, hx0:hx1]
        dxh = hpx - halo_cx
        dyh = hpy - halo_cy
        rr = np.sqrt(dxh * dxh + dyh * dyh)
        r_norm = np.clip(rr / halo_R, 0.0, 1.0)
        inside = np.clip((halo_R - rr) * K * 0.5 + 0.5, 0.0, 1.0)
        rn2 = r_norm * r_norm
        disc_rgb = _c("#FFFFFF")[None, None, :] + (edge_tint - _c("#FFFFFF"))[None, None, :] * rn2[..., None]
        disc_alpha = (0.30 + 0.30 * (1.0 - rn2)) * inside
        subh += (disc_rgb - subh) * (disc_alpha * cliph)[..., None]

        w_ring = 0.95
        ring_rgb = ring_c1[None, None, :] * (1.0 - r_norm[..., None]) + ring_c2[None, None, :] * r_norm[..., None]
        ring_a = np.exp(-((rr - halo_R) / w_ring) ** 2) * 0.74
        ring_a += np.exp(-((rr - (halo_R + 4.4)) / 0.42) ** 2) * 0.26
        ring_a += np.exp(-((rr - halo_R * 0.865) / 0.42) ** 2) * 0.20
        subh += (ring_rgb - subh) * np.clip(ring_a * cliph, 0.0, 1.0)[..., None]

        # astrolabe ticks just inside the ring
        theta = np.arctan2(dyh, dxh)
        tick_cos = np.cos(theta * 36.0)
        tick_band = np.exp(-((rr - (halo_R - 5.2)) / 1.75) ** 8)
        tick_ang = np.clip((tick_cos - 0.72) / 0.28, 0.0, 1.0)
        tick_a = tick_band * tick_ang * 0.42 * cliph
        subh += (ring_c1 - subh) * tick_a[..., None]

    # ambient coloured light (warm for embers, cool for jade beads)
    if ruby_idx:
        hot_cx = float(np.mean([cxs[i] for i in ruby_idx]))
        lead = max(ruby_idx, key=lambda i: rows[i]["value"])
        _blob(canvas, K, P, hot_cx, yb - plot_h * 0.26, slot * (len(ruby_idx) * 0.5 + 1.7), plot_h * 0.44,
              _c("#FF8E70"), 0.21, decay=2.1)
        _blob(canvas, K, P, cxs[lead], hot_top(rows[lead]["value"]) + 10.0, plot_h * 0.30, plot_h * 0.29,
              _c("#FFAE68"), 0.30 if not all_calm else 0.0, decay=2.1)
    if calm_idx and hot:
        calm_cx = float(np.mean([cxs[i] for i in calm_idx]))
        _blob(canvas, K, P, calm_cx, yb - 20.0 * vs, slot * (len(calm_idx) * 0.5 + 1.4), 30.0 * vs,
              _c("#63D9C3"), 0.24, decay=2.1)
    if all_calm:
        _blob(canvas, K, P, plot_cx - 16.0, plot_top + plot_h * 0.27, plot_w * 0.46, plot_h * 0.25,
              _c("#9BD6FF"), 0.26, decay=2.0)
        _blob(canvas, K, P, plot_cx + 30.0, plot_top + plot_h * 0.47, plot_w * 0.36, plot_h * 0.21,
              _c("#93ECD4"), 0.24, decay=2.0)
        _blob(canvas, K, P, plot_cx + 6.0, plot_top + plot_h * 0.10, plot_w * 0.34, plot_h * 0.14,
              _c("#B9C9FF"), 0.16, decay=2.0)
        _blob(canvas, K, P, plot_cx, yb - 17.0 * vs, slot * (n * 0.5 + 1.5), 36.0 * vs, _c("#59D4C0"), 0.27, decay=2.1)
        ice_mode = mode in ("suppress", "reinforce")
        c_a1, c_b1 = (_c("#8FCBFF"), _c("#B4EDFF")) if ice_mode else (_c("#8FD8FF"), _c("#A8F1DB"))
        c_a2, c_b2 = (_c("#B7C9FF"), _c("#A6DBFF")) if ice_mode else (_c("#C4C8FF"), _c("#9CEEDC"))
        rx0_r, rx1_r = axis_x - 6.0, plot_right + 2.0
        _ribbon(canvas, K, P, plot_cx, plot_w, plot_top + plot_h * 0.30, 12.5 * vs, 1.12, 0.45,
                8.2 * vs, -0.045, c_a1, c_b1, 0.27, rx0_r, rx1_r)
        _ribbon(canvas, K, P, plot_cx, plot_w, plot_top + plot_h * 0.61, 9.0 * vs, 1.32, 2.35,
                5.2 * vs, 0.050, c_a2, c_b2, 0.23, rx0_r, rx1_r)

    # ---------------- glass floor
    stage_x0 = panel[0] + 3.0
    freg = _region(canvas, K, panel[0] + 1.0, yb - 0.6, stage_right + 2.0, panel[3] - 0.3)
    if freg is not None:
        fx0, fy0, fx1, fy1, fpx, fpy = freg
        subf = canvas[fy0:fy1, fx0:fx1]
        clif = P[fy0:fy1, fx0:fx1]
        hfade = np.clip((fpx - stage_x0) / 12.0, 0, 1) * np.clip((stage_right - 2.0 - fpx) / 12.0, 0, 1)
        t_floor = np.clip((fpy - yb) / (plot_h * 0.40), 0.0, 1.0)
        floor_a = ((1.0 - t_floor) ** 1.8) * 0.42 * hfade * clif
        subf += (255.0 - subf) * floor_a[..., None]
    else:
        fpx = fpy = None

    if ruby_idx:
        hot_cx = float(np.mean([cxs[i] for i in ruby_idx]))
        _blob(canvas, K, P, hot_cx, yb + 6.0, slot * (len(ruby_idx) * 0.5 + 0.7), 13.0 * vs,
              _c("#FFAD98"), 0.34, decay=1.9)
    if calm_idx:
        calm_cx = float(np.mean([cxs[i] for i in calm_idx]))
        _blob(canvas, K, P, calm_cx, yb + 6.0, slot * (len(calm_idx) * 0.5 + 0.7), 11.0 * vs,
              _c("#8DE8D7"), 0.34, decay=1.9)
    # per-column pools of light at the foot (under the reflections)
    for i in ruby_idx:
        _blob(canvas, K, P, cxs[i] + 0.4, yb + 1.2, hw * 1.80, 3.4 * vs, _c("#FFB27A"), 0.52, decay=2.0)
    for i in other_idx:
        _blob(canvas, K, P, cxs[i], yb + 1.2, hw * 1.55, 2.9 * vs, _c("#A9BACD"), 0.34, decay=2.0)
    for i in calm_idx:
        _blob(canvas, K, P, cxs[i], yb + 1.3, hw * 0.92, 2.7 * vs, _c("#74E3D0"), 0.42, decay=2.0)
    if all_calm:
        # concentric jade ripples on the glass pond
        if fpx is not None:
            for k_rip, str_rip in ((1.0, 0.26), (1.52, 0.15), (2.10, 0.08)):
                rx_r = plot_w * 0.30 * k_rip
                ry_r = 9.5 * vs * k_rip
                rr_e = np.sqrt(((fpx - plot_cx) / rx_r) ** 2 + ((fpy - (yb + 9.0 * vs)) / ry_r) ** 2)
                ra = np.exp(-((rr_e - 1.0) / 0.045) ** 2) * str_rip * clif
                subf += (_c("#4FBEB8") - subf) * np.clip(ra, 0, 1)[..., None]

    # ---------------- constellation dust behind the bars
    rng = random.Random(20261217 if not all_calm else 71103)
    dust_cols = (["#6C9BE8", "#E4AE63", "#EC9A9A", "#7EAFE8", "#F2C27E"] if not all_calm
                 else ["#55C9B8", "#78B7E8", "#8CDDD0", "#E6C889", "#9AC5EF"])
    y_lo_d = plot_top - 12.0 * vs
    y_hi_d = yb - 22.0 * vs
    count_d = 32 if all_calm else 26
    for di in range(count_d):
        dxp = rng.uniform(axis_x + 6.0, plot_right - 6.0)
        dyp = rng.uniform(y_lo_d, y_hi_d)
        # keep clear of the axis label gutter
        dr = rng.uniform(0.55, 1.25) * (1.0 if ps == 1 else 0.95)
        da = rng.uniform(0.24, 0.50) * (0.9 if not all_calm else 1.0)
        _blob(canvas, K, P, dxp, dyp, dr, dr, _c(rng.choice(dust_cols)), da, decay=2.2)

    # ---------------- calm-state hero watermark ("0") behind the grid
    wm_cy = plot_top + plot_h * 0.355
    if all_calm:
        wm_font = _font("num_l", int(round(146.0 * vs * K)))
        bb = wm_font.getbbox("0", anchor="mm")
        wm_ax = plot_cx * K - (bb[0] + bb[2]) * 0.5
        wm_ay = wm_cy * K - (bb[1] + bb[3]) * 0.5
        wx0 = max(0, int(math.floor(wm_ax + bb[0])) - 2)
        wy0 = max(0, int(math.floor(wm_ay + bb[1])) - 2)
        wx1 = min(Wp, int(math.ceil(wm_ax + bb[2])) + 2)
        wy1 = min(Hp, int(math.ceil(wm_ay + bb[3])) + 2)
        wm_mask = Image.new("L", (wx1 - wx0, wy1 - wy0), 0)
        ImageDraw.Draw(wm_mask).text((wm_ax - wx0, wm_ay - wy0), "0", font=wm_font, fill=255, anchor="mm")
        wm = np.asarray(wm_mask, dtype=np.float32) / 255.0
        subw = canvas[wy0:wy1, wx0:wx1]
        tw = np.clip((ly[wy0:wy1] - (wm_cy - 52.0 * vs)) / (104.0 * vs), 0.0, 1.0)
        if mode in ("suppress", "reinforce"):
            wc_top, wc_bot = _c("#4C96EA"), _c("#9BCBF5")
        else:
            wc_top, wc_bot = _c("#1CA99D"), _c("#84E1CD")
        w_rgb = wc_top[None, None, :] + (wc_bot - wc_top)[None, None, :] * tw[..., None]
        w_a = wm * (0.31 - 0.17 * tw) * P[wy0:wy1, wx0:wx1]
        subw += (w_rgb - subw) * w_a[..., None]

    # ---------------- grid lines + baseline
    grid_rgb = _c("#BFD2EA")
    grid_region = _region(canvas, K, axis_x - 4.0, plot_top - 4.0, plot_right + 2.0, yb + 5.0)
    if grid_region is not None:
        gx0, gy0, gx1, gy1, gpx, gpy = grid_region
        clip_g = P[gy0:gy1, gx0:gx1]
        gfade = np.clip((gpx - (axis_x - 3.0)) / 6.0, 0.0, 1.0)
        for tv in ticks:
            if tv <= 0:
                continue
            yy = y_pos(tv)
            ga = np.exp(-((gpy - yy) / 0.46) ** 2) * 0.78 * gfade
            ga = np.broadcast_to(ga, (gy1 - gy0, gx1 - gx0)) * clip_g * 0.86
            sub = canvas[gy0:gy1, gx0:gx1]
            sub += (grid_rgb - sub) * np.clip(ga, 0, 1)[..., None]

    # stage edge / zero line
    base_region = _region(canvas, K, axis_x - 6.0, yb - 5.0, plot_right + 5.0, yb + 9.0)
    if base_region is not None:
        bx0, by0, bx1, by1, bpx, bpy = base_region
        bfade = np.clip((bpx - (axis_x - 5.0)) / 10.0, 0, 1) * np.clip(((plot_right + 4.0) - bpx) / 10.0, 0, 1)
        # soft shadow under the line
        sh_a = np.exp(-((bpy - (yb + 1.6)) / 1.6) ** 2) * 0.13 * bfade * P[by0:by1, bx0:bx1]
        sub = canvas[by0:by1, bx0:bx1]
        sub += (_c("#5A7FAE") - sub) * np.clip(sh_a, 0, 1)[..., None]
        line_a = np.exp(-((bpy - yb) / 0.58) ** 2) * 0.86 * bfade * P[by0:by1, bx0:bx1]
        sub += (_c("#7F9EC8") - sub) * np.clip(line_a, 0, 1)[..., None]
        hi_a = np.exp(-((bpy - (yb - 0.85)) / 0.38) ** 2) * 0.60 * bfade * P[by0:by1, bx0:bx1]
        sub += (_c("#FFFFFF") - sub) * np.clip(hi_a, 0, 1)[..., None]

    # ---------------- reflections below the baseline
    refl = _region(canvas, K, axis_x - 2.0, yb, plot_right + 4.0, min(panel[3] - 2.0, yb + 38.0 * vs))
    if refl is not None and n:
        rx0, ry0, rx1, ry1, rpx, rpy = refl
        clip_r = P[ry0:ry1, rx0:rx1]
        subr = canvas[ry0:ry1, rx0:rx1]
        for i, row in enumerate(rows):
            cx = cxs[i]
            if row["value"] > 0:
                yt = hot_top(row["value"])
                bh = max(2.0, yb - yt)
                rh = min(34.0 * vs, 12.0 + bh * 0.10)
                tt_r = np.clip((rpy - (yb + 0.8)) / rh, 0.0, 1.0)
                hp = np.exp(-((rpx - cx) / (hw * 0.50)) ** 2)
                ra = ((1.0 - tt_r) ** 1.70) * 0.62 * hp
                if row.get("isOther"):
                    rgb_r = _c("#8397AF")[None, None, :] * (1.0 - tt_r[..., None]) + _c("#C7D3E1")[None, None, :] * tt_r[..., None]
                else:
                    rgb_r = _c("#DA354C")[None, None, :] * (1.0 - tt_r[..., None]) + _c("#FF9466")[None, None, :] * tt_r[..., None]
                ra = np.clip(ra * clip_r, 0.0, 1.0)
                subr += (rgb_r - subr) * ra[..., None]
            else:
                rj = _clamp_f(hw * 0.57 * (1.10 if all_calm else 1.0), 3.4, 6.3)
                t2 = np.clip((rpy - (yb + 1.0)) / (10.5 * vs), 0.0, 1.0)
                hp = np.exp(-((rpx - cx) / (rj * 0.52)) ** 2)
                ra = ((1.0 - t2) ** 1.8) * 0.43 * hp * clip_r
                refl_col = _c("#9BAFC4") if row.get("isOther") else _c("#2BBFA9")
                subr += (refl_col - subr) * np.clip(ra, 0, 1)[..., None]

    # ---------------- pass 1: emissive auras, contact pools
    for i in ruby_idx:
        cx = cxs[i]
        value = rows[i]["value"]
        yt = hot_top(value)
        bh = max(2.0, yb - yt)
        strength = 0.80 + 0.25 * min(1.0, value / max(1.0, y_max))
        _blob(canvas, K, P, cx, yt + cap_ry_of(hw) + bh * 0.26, hw * 2.5, bh * 0.38 + 10.0 * vs,
              _c("#FF7C66"), 0.19 * strength, decay=2.2)
    # crown halos on top of the air (drawn behind the pillars)
    for i in ruby_idx:
        cx = cxs[i]
        value = rows[i]["value"]
        yt = hot_top(value)
        strength = 0.80 + 0.28 * min(1.0, value / max(1.0, y_max))
        _blob(canvas, K, P, cx, yt + 3.2, hw * 2.25, hw * 2.05, _c("#FFA158"), 0.46 * strength, decay=2.3)
        _blob(canvas, K, P, cx, yt + 1.8, hw * 1.28, hw * 1.15, _c("#FFD88E"), 0.52 * strength, decay=2.4)

    # ---------------- pass 2: jewels
    for i, row in enumerate(rows):
        cx = cxs[i]
        is_other = bool(row.get("isOther"))
        if row["value"] > 0:
            yt = hot_top(row["value"])
            if is_other:
                # Neutral slate pillar: the Other average is not an angry AI.
                _blob(canvas, K, P, cx + 0.7, yb + 2.0, hw * 1.22, 2.7 * vs, _c("#66798F"), 0.22, decay=2.1)
                _hot_pillar(canvas, K, P, cx, yb, yt, hw, neutral=True)
            else:
                # contact shadow + ruby pool
                _blob(canvas, K, P, cx + 0.7, yb + 2.0, hw * 1.22, 2.7 * vs, _c("#8A3350"), 0.24, decay=2.1)
                _hot_pillar(canvas, K, P, cx, yb, yt, hw)
        else:
            rj = _clamp_f(hw * 0.57 * (1.10 if all_calm else 1.0), 3.4, 6.3)
            _jade_bead(canvas, K, P, cx, yb, rj, calm_gain=1.0 if all_calm else 0.9, neutral=is_other)

    # ---------------- pass 3: foreground sparkles
    if ruby_idx:
        lead = max(ruby_idx, key=lambda i: rows[i]["value"])
        cx = cxs[lead]
        yt = hot_top(rows[lead]["value"])
        _star(canvas, K, P, cx + hw * 0.62, yt + 1.2, 4.8, _c("#FFF7E4"), 0.96)
        _star(canvas, K, P, cx - hw * 0.80, yt + 6.2 * vs, 2.6, _c("#FFFFFF"), 0.78)
        if len(ruby_idx) > 1:
            sec = sorted(ruby_idx, key=lambda i: -rows[i]["value"])[1]
            _star(canvas, K, P, cxs[sec] - hw * 0.55, hot_top(rows[sec]["value"]) + 1.8, 3.0, _c("#FFF4DC"), 0.85)
        # drifting embers
        rng2 = random.Random(4107)
        for _ in range(7):
            ex = float(np.mean([cxs[i] for i in ruby_idx])) + rng2.uniform(-plot_w * 0.38, plot_w * 0.38)
            ey = rng2.uniform(plot_top - 6.0 * vs, yb - plot_h * 0.42)
            er = rng2.uniform(0.6, 1.1)
            _blob(canvas, K, P, ex, ey, er, er, _c(rng2.choice(["#FFC27A", "#FFA07E", "#FFE0A6"])),
                  rng2.uniform(0.35, 0.6), decay=2.2)
    if all_calm:
        rng3 = random.Random(9021)
        for i in calm_idx:
            cx = cxs[i]
            rj = _clamp_f(hw * 0.57 * 1.10, 3.4, 6.3)
            cy = yb - rj * 0.80
            if i % 2 == 0:
                _star(canvas, K, P, cx + rj * 0.95, cy - rj * 0.92, 2.7, _c("#F2FFFA"), 0.82)
            else:
                _star(canvas, K, P, cx - rj * 0.85, cy - rj * 0.55, 2.0, _c("#FFFFFF"), 0.70)
        # floating motes / tiny starlight in the quiet air
        for _ in range(9):
            ex = rng3.uniform(axis_x + 12.0, plot_right - 12.0)
            ey = rng3.uniform(plot_top + 14.0 * vs, yb - 70.0 * vs)
            _star(canvas, K, P, ex, ey, rng3.uniform(1.6, 3.3), _c(rng3.choice(["#F4FFFB", "#DDF5FF", "#FFF7E0"])),
                  rng3.uniform(0.45, 0.78))

    # ---------------- embedded centred bidirectional slider (no slab / no backing panel)
    if slider_geom is not None:
        _draw_drawdown_slider(canvas, K, P, slider_geom, slider_pos, slider_detent, slider_locked)
        # bottom snapshot button ("调教AI") at the slider caption position.
        # The base artwork is ALWAYS the neutral/porcelain state; the card
        # overlays a bright azure Tk pill only while the pilot is ACTIVE.
        _draw_pilot_button(canvas, K, P, _pilot_button_geometry(width, height, reserve), True)
    # ---------------- embedded "外交安抚" pill, unchanged top-right control
    if has_reserve and pacify_geom is not None:
        _draw_pacify_button(canvas, K, P, pacify_geom, pacify_on)

    # ---------------- final downsample
    out_w, out_h = width * ps, height * ps
    img = Image.fromarray(np.clip(canvas + 0.5, 0.0, 255.0).astype(np.uint8), "RGB")
    if (Wp, Hp) != (out_w, out_h):
        img = img.resize((out_w, out_h), Image.Resampling.LANCZOS)

    # ================= text layer (drawn at internal resolution, downsampled with art)
    layer = Image.new("RGBA", (Wp, Hp), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    S = lambda v: v * K  # logical -> internal px

    # ---- y axis tick labels
    tick_font = _font("num_sb", int(round(9.9 * vs * K)))
    tick_rgb = "#4F6688"
    for tv in ticks:
        yy = y_pos(tv)
        d.text((S(axis_x - 7.4), S(yy)), _trim_num(tv), font=tick_font, fill=tick_rgb, anchor="rm")
        # small axis tick mark
        d.line([(S(axis_x - 3.4), S(yy)), (S(axis_x - 0.4), S(yy))], fill=(126, 154, 194, 190), width=max(1, int(round(0.8 * K))))

    # ---- bar values and tags
    dense = _clamp_f(slot / 28.0, 0.70, 1.0) if n else 1.0
    # The default 可包围 scope can now hold dozens of non-truce targeters
    # (e.g. 43 rows on the 1465-11-1 save).  In that dense case horizontal tags
    # and one 0-label per calm bead collide into unreadable ink; stack each tag
    # vertically under its column, skip the redundant 0 labels, and stagger
    # neighbouring hot value labels so they stay legible.
    compact_labels = n > 16
    hot_val_font = _font("num_b", int(round(12.4 * vs * dense * K)))
    if compact_labels:
        hot_val_font = _font("num_b", max(1, int(round(12.4 * vs * dense * K * 0.88))))
    calm_val_font = _font("num_sb", int(round(10.8 * vs * dense * K)))
    tag_hot_font = _font("num_sb", int(round(10.8 * vs * dense * K)))
    tag_calm_font = _font("num", int(round(10.6 * vs * dense * K)))
    # The neutral aggregate's label is Chinese ("其他"); the Latin/number tag
    # fonts do not carry CJK glyphs, so use the same CJK face as the captions.
    tag_other_font = _font("cn", int(round(10.0 * vs * dense * K)))
    hot_value_rgb = "#A0192C"
    calm_value_rgb = "#0A7B6D"
    tag_hot_rgb = th["text"]
    tag_calm_rgb = "#46636F"
    stroke_px = max(1, int(round(0.95 * K)))

    def _stacked_tag(cx: float, tag: str, font, fill) -> None:
        """Draw a compact tag rotated vertically under its column."""
        text = str(tag)[:4]
        if not text:
            return
        probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
        box = probe.textbbox((0, 0), text, font=font, anchor="lt")
        pad = 1
        tw = max(1, int(math.ceil(box[2] - box[0])))
        th = max(1, int(math.ceil(box[3] - box[1])))
        tile = Image.new("RGBA", (tw + 2 * pad, th + 2 * pad), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((pad - box[0], pad - box[1]), text, font=font, fill=fill, anchor="lt")
        tile = tile.rotate(90, expand=True, resample=Image.Resampling.BICUBIC)
        px = int(round(S(cx) - tile.width / 2.0))
        py = int(round(S(yb + 8.5 * vs)))
        x0, y0 = max(0, px), max(0, py)
        x1, y1 = min(layer.width, px + tile.width), min(layer.height, py + tile.height)
        if x1 > x0 and y1 > y0:
            layer.alpha_composite(tile.crop((x0 - px, y0 - py, x1 - px, y1 - py)), (x0, y0))

    for i, row in enumerate(rows):
        cx = cxs[i]
        value = row["value"]
        is_other = bool(row.get("isOther"))
        display_label = str(row.get("label") or row.get("tag") or "")
        value_rgb = ("#52657C" if is_other else hot_value_rgb) if value > 0 else ("#60748A" if is_other else calm_value_rgb)
        name_rgb = ("#3F5268" if is_other else tag_hot_rgb) if value > 0 else ("#4E6278" if is_other else tag_calm_rgb)
        value_stroke = (247, 250, 253, 235) if is_other else ((255, 247, 238, 235) if value > 0 else (240, 255, 250, 230))
        if value > 0:
            yt = hot_top(value)
            label = _trim_num(value)
            label_lift = ((hot_val_font.size / K) * 1.12) if (compact_labels and i % 2) else 0.0
            d.text((S(cx), S(yt - (7.2 + 3.2 * dense) * vs - label_lift)), label, font=hot_val_font,
                   fill=value_rgb,
                   anchor="mm", stroke_width=stroke_px, stroke_fill=value_stroke)
            # tag pill-free crisp tag
            tag_font = tag_other_font if is_other else tag_hot_font
            if compact_labels:
                _stacked_tag(cx, display_label, tag_font, name_rgb)
            else:
                d.text((S(cx), S(yb + 15.8 * vs)), display_label, font=tag_font, fill=name_rgb, anchor="mm")
        else:
            rj = _clamp_f(hw * 0.57 * (1.10 if all_calm else 1.0), 3.4, 6.3)
            cy = yb - rj * 0.80
            if not compact_labels:
                d.text((S(cx), S(cy - rj - 9.0 * dense * vs)), _trim_num(value), font=calm_val_font,
                       fill=value_rgb,
                       anchor="mm", stroke_width=max(1, int(round(0.8 * K))), stroke_fill=value_stroke)
            tag_font = tag_other_font if is_other else tag_calm_font
            if compact_labels:
                _stacked_tag(cx, display_label, tag_font, name_rgb)
            else:
                d.text((S(cx), S(yb + 15.8 * vs)), display_label, font=tag_font, fill=name_rgb, anchor="mm")

    if not rows:
        if no_eligible:
            # Eligible scope with hidden targeters but nobody able to
            # coalition us: neutral empty-state copy on the same 416x320
            # artwork (the locked slider and pill stay reachable/visible).
            d.text((S(plot_cx), S(yb - plot_h * 0.5)), "当前没有可以包围我国的国家",
                   font=_font("cn", int(round(12.5 * K))), fill=th["muted"], anchor="mm")
        elif gentle:
            # Case 3: after a denied upward swipe the empty-state hint inside
            # the halo becomes a two-line gentle reply (exact copy, no period).
            quote_font = _font("song", int(round(15.3 * vs * K)))
            quote_y1 = yb - plot_h * 0.529       # 145.0 at 416x320
            quote_y2 = quote_y1 + 23.0 * vs      # 168.0 at 416x320
            for text, yy in (("像您这样的温柔玩家，", quote_y1), ("AI是不会愤怒的喵~", quote_y2)):
                d.text((S(plot_cx), S(yy)), text, font=quote_font, fill="#1A5470", anchor="mm",
                       stroke_width=max(1, int(round(0.42 * vs * K))),
                       stroke_fill=(247, 252, 255, 228))
            # two tiny water-diamond accents under the quote
            base_y = quote_y2 + 17.5 * vs
            dia_r = 1.15 * vs
            for dx, col in ((-3.2, (39, 139, 154, 190)), (3.2, (70, 126, 188, 190))):
                gx = plot_cx + dx
                d.polygon([(S(gx), S(base_y - dia_r)), (S(gx + dia_r * 0.78), S(base_y)),
                           (S(gx), S(base_y + dia_r)), (S(gx - dia_r * 0.78), S(base_y))], fill=col)
        else:
            d.text((S(plot_cx), S(yb - plot_h * 0.5)), "暂无潜在国家", font=_font("cn", int(round(12.5 * K))),
                   fill=th["muted"], anchor="mm")

    # ---- all-calm state: poetic lock-up under the glass "0" watermark
    if all_calm:
        ice_mode = mode in ("suppress", "reinforce")
        accent_line = (68, 128, 208) if ice_mode else (32, 158, 148)
        cn_col = "#1C4D8C" if ice_mode else "#0B6064"
        caps_col = "#456FA2" if ice_mode else "#357983"
        phrase = "一键归零 · 冰心玉壶" if ice_mode else "淬火成玉 · 万籁俱寂"
        caps = "ONE TOUCH · ALL ZERO" if ice_mode else "ALL EMBERS QUIET"
        orn_y = wm_cy + 62.0 * vs
        # fading double rule with a tiny porcelain diamond
        seg_n = 26
        for side in (-1, 1):
            for k in range(seg_n):
                t0 = k / seg_n
                t1 = (k + 1) / seg_n
                a0 = math.sin(math.pi * t0) ** 0.8
                a1 = math.sin(math.pi * t1) ** 0.8
                xa = plot_cx + side * (7.5 + 42.0 * t0) * vs
                xb = plot_cx + side * (7.5 + 42.0 * t1) * vs
                d.line([(S(xa), S(orn_y)), (S(xb), S(orn_y))],
                       fill=(accent_line[0], accent_line[1], accent_line[2], int(round(175 * (a0 + a1) * 0.5))),
                       width=max(1, int(round(0.75 * K))))
        dia = 2.6 * vs
        d.polygon([(S(plot_cx), S(orn_y - dia)), (S(plot_cx + dia * 0.86), S(orn_y)),
                   (S(plot_cx), S(orn_y + dia)), (S(plot_cx - dia * 0.86), S(orn_y))],
                  fill=(accent_line[0], accent_line[1], accent_line[2], 235))
        d.ellipse([S(plot_cx - 0.65 * vs), S(orn_y - 0.65 * vs), S(plot_cx + 0.65 * vs), S(orn_y + 0.65 * vs)],
                  fill=(255, 255, 255, 225))
        cn_font = _font("song", int(round(14.6 * vs * K)))
        _draw_tracked(d, S(plot_cx), S(orn_y + 14.8 * vs), phrase, cn_font, cn_col,
                      tracking=S(1.35 * vs), stroke_width=max(1, int(round(0.55 * K))),
                      stroke_fill=(247, 252, 255, 215))
        cap_font = _font("num_sb", int(round(6.7 * vs * K)))
        _draw_spaced(d, (S(plot_cx), S(orn_y + 29.0 * vs)), caps, cap_font, caps_col, spacing=S(1.55 * vs), anchor_center=True)

    # ---- embedded bidirectional slider: centre tick, ruby detent gem + tiny label
    if slider_geom is not None:
        sg = slider_geom
        if not slider_locked:
            # neutral centre marker: two short hairlines flanking the rail at
            # the actual-baseline height, so "initial in the middle" is legible.
            mid_y = sg.get("mid_cy", (sg["top_cy"] + sg["bottom_cy"]) * 0.5)
            d.line([(S(sg["cx"] - 14.0), S(mid_y)), (S(sg["cx"] - 11.0), S(mid_y))],
                   fill=(109, 139, 188, 180), width=max(1, int(round(0.80 * vs * K))))
            d.line([(S(sg["cx"] + 11.0), S(mid_y)), (S(sg["cx"] + 14.0), S(mid_y))],
                   fill=(109, 139, 188, 180), width=max(1, int(round(0.80 * vs * K))))
        if slider_detent is not None and not slider_locked:
            # detent y is computed with the same knob mapping as the art
            det_y = sg["bottom_cy"] - slider_detent * sg["travel"]
            gem_x = sg["cx"] - 17.6
            # soft ruby halo + hairline pointing at the rail
            halo_r = 4.8 * vs
            d.ellipse([S(gem_x - halo_r), S(det_y - halo_r), S(gem_x + halo_r), S(det_y + halo_r)],
                      fill=(240, 118, 139, 34))
            d.line([(S(gem_x + 3.2), S(det_y)), (S(sg["cx"] - 8.7), S(det_y))],
                   fill=(211, 73, 100, 185), width=max(1, int(round(0.85 * vs * K))))
            rr = 2.55 * vs
            d.polygon([(S(gem_x), S(det_y - rr)), (S(gem_x + rr * 0.78), S(det_y)),
                       (S(gem_x), S(det_y + rr)), (S(gem_x - rr * 0.78), S(det_y))],
                      fill=(208, 61, 88, 250))
            d.ellipse([S(gem_x - 0.85 * vs), S(det_y - 1.1 * vs),
                       S(gem_x + 0.10 * vs), S(det_y - 0.25 * vs)], fill=(255, 242, 242, 235))
            if abs(slider_pos - slider_detent) <= 1e-6:
                snap_r = 5.4 * vs
                d.ellipse([S(gem_x - snap_r), S(det_y - snap_r), S(gem_x + snap_r), S(det_y + snap_r)],
                          outline=(255, 205, 211, 165), width=max(1, int(round(0.5 * vs * K))))
        label_font = _font("cn_b", int(round(10.6 * vs * K)))
        # Neutral caption in the base artwork; the bright active caption is
        # painted by the card's Tk overlay only while ACTIVE.
        label_fill, label_stroke = "#6F86A8", (249, 252, 255, 210)
        _draw_tracked(d, S(sg["cx"]), S(sg["label_cy"]), PILOT_BUTTON_LABEL, label_font, label_fill,
                      tracking=S(0.40 * vs), stroke_width=max(1, int(round(0.42 * vs * K))),
                      stroke_fill=label_stroke)

    # ---- embedded "外交安抚" pill: the only label is its four-character name
    if has_reserve and pacify_geom is not None:
        pg = pacify_geom
        pacify_font = _font("cn_b", int(round(10.5 * vs * K)))
        if pacify_on:
            pacify_fill, pacify_stroke = "#FFFFFF", (16, 66, 170, 200)
        else:
            pacify_fill, pacify_stroke = "#264E8E", (250, 252, 255, 150)
        _draw_tracked(d, S(pg["cx"]), S(pg["cy"] - 0.15), "外交安抚", pacify_font, pacify_fill,
                      tracking=S(0.50 * vs), stroke_width=max(1, int(round(0.38 * vs * K))),
                      stroke_fill=pacify_stroke)

    # downsample the text layer with the same Lanczos filter and composite
    if (Wp, Hp) != (out_w, out_h):
        layer_small = layer.resize((out_w, out_h), Image.Resampling.LANCZOS)
    else:
        layer_small = layer
    base = img.convert("RGBA")
    base.alpha_composite(layer_small)
    return base.convert("RGB")


def cap_ry_of(hw: float) -> float:
    return hw * 0.36


def _clamp_f(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


__all__ = [
    "render_anger_chart",
    "anger_slider_hit_rect",
    "anger_slider_hit",
    "anger_pilot_button_rect",
    "anger_pilot_button_pill_rect",
    "anger_pilot_button_hit",
    "anger_pilot_button_label_cy",
    "anger_slider_track_rect",
    "anger_slider_knob_cy",
    "anger_slider_fraction",
    "anger_slider_snap",
    "anger_toggle_rect",
    "anger_toggle_hit",
    "anger_toggle_state",
    "anger_pacify_state",
    "anger_pacify_rect",
    "anger_pacify_hit",
    "anger_bar_rects",
    "anger_bar_hit",
]
