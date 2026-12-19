"""Miniature enamelled flag badges for the page-1 strength list.

Page 1 keeps the interactive crystal ring as its hero.  Its right-hand rows
use a small 22x22 RGBA tile: a restrained cool-silver / porcelain bezel around
a real rounded EU4 flag.  The page-3 rank palettes, rank numerals, glow and
sparkles are deliberately not reused; the flags themselves come from the same
bundled assets and cached loader (:func:`world_chart.flag_badge`).

This module is pure Pillow (no Tk).  The card wraps the returned RGBA images
in ``ImageTk.PhotoImage``.  Cached images are shared and read-only; callers
must not mutate them in place.  Missing / invalid / non-bundled tags return
``None`` so the caller can draw its neutral or sector-colour fallback in the
same fixed 22px slot.
"""

from __future__ import annotations

from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import world_chart


TILE = 22

_SUPERSAMPLE = 4
_FRAME_X0 = 1.0
_FRAME_Y0 = 0.5
_FRAME_SIZE = 20.0
_BEZEL_RADIUS = 5.2
_FLAG_SIZE = 17.0
_FLAG_RADIUS = 3.0
_SURFACE = "#F8FAFE"

_BEZEL_STOPS = (
    (0.0, "#FFFFFF"),
    (0.18, "#F2F7FF"),
    (0.42, "#D5E2F5"),
    (0.68, "#B0C4DE"),
    (0.86, "#8FA6C6"),
    (0.95, "#A7BBD7"),
    (1.0, "#DCE8F7"),
)
_BEZEL_STOPS_MEMBER = (
    (0.0, "#FFFFFF"),
    (0.20, "#F5F8FC"),
    (0.50, "#DEE6F0"),
    (0.75, "#BCC8D8"),
    (0.90, "#A5B4C8"),
    (1.0, "#CAD4E2"),
)
_OTHER_STOPS = (
    (0.0, "#F4F7FC"),
    (0.45, "#DDE6F1"),
    (1.0, "#B7C6D8"),
)


def _rgb(color: str) -> tuple[int, int, int]:
    value = color.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _vgrad(width: int, height: int, stops) -> Image.Image:
    """Vertical multi-stop gradient, at the supersampled working size."""
    width, height = max(1, int(round(width))), max(1, int(round(height)))
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    positions = [float(p) for p, _ in stops]
    colors = [_rgb(c) for _, c in stops]
    for y in range(height):
        t = y / max(1, height - 1)
        if t <= positions[0]:
            color = colors[0]
        else:
            color = colors[-1]
            for index in range(1, len(stops)):
                if t <= positions[index] or index == len(stops) - 1:
                    span = max(1e-9, positions[index] - positions[index - 1])
                    k = max(0.0, min(1.0, (t - positions[index - 1]) / span))
                    color = tuple(
                        int(round(colors[index - 1][ch] + (colors[index][ch] - colors[index - 1][ch]) * k))
                        for ch in range(3)
                    )
                    break
        draw.line([(0, y), (width - 1, y)], fill=color)
    return image


def _rounded_mask(width: int, height: int, radius: float) -> Image.Image:
    mask = Image.new("L", (max(1, width), max(1, height)), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, max(0, width - 1), max(0, height - 1)],
        radius=max(0.0, min(float(radius), width / 2.0, height / 2.0)),
        fill=255,
    )
    return mask


def _normalise_variant(variant: str | None) -> str:
    return "member" if str(variant or "").strip().lower() == "member" else "normal"


def _flag_source(tag: str) -> Image.Image | None:
    """Fetch the 4x rounded flag from the shared page-3 loader (never raises)."""
    try:
        return world_chart.flag_badge(
            tag,
            int(round(_FLAG_SIZE * _SUPERSAMPLE)),
            int(round(_FLAG_RADIUS * _SUPERSAMPLE)),
        )
    except Exception:
        return None


def _member_flag(flag: Image.Image) -> Image.Image:
    """Greyed-down copy of a flag: desaturate 38%, lift 10% toward the card, alpha 92%."""
    rgb = flag.convert("RGB")
    gray = rgb.convert("L")
    red, green, blue = rgb.split()
    red = Image.blend(red, gray, 0.38)
    green = Image.blend(green, gray, 0.38)
    blue = Image.blend(blue, gray, 0.38)
    softened = Image.merge("RGB", (red, green, blue))
    softened = Image.blend(softened, Image.new("RGB", softened.size, _SURFACE), 0.10).convert("RGBA")
    softened.putalpha(flag.getchannel("A").point(lambda value: int(value * 0.92)))
    return softened


def _render_badge(flag: Image.Image, *, member: bool) -> Image.Image:
    scale = _SUPERSAMPLE
    width = TILE * scale
    tile = Image.new("RGBA", (width, width), (0, 0, 0, 0))

    x0 = _FRAME_X0 * scale
    y0 = _FRAME_Y0 * scale
    frame = _FRAME_SIZE * scale
    x1, y1 = x0 + frame, y0 + frame

    # Soft, shallow contact shadow, baked into the transparent tile margin so
    # it follows Tk Label bg changes on hover (Tk 8.6 alpha-composites RGBA).
    shadow = Image.new("RGBA", (width, width), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [x0 + 0.35 * scale, y0 + 1.15 * scale, x1 + 0.35 * scale, y1 + 1.15 * scale],
        radius=_BEZEL_RADIUS * scale,
        fill=(16, 34, 70, 40 if member else 54),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(0.9 * scale))
    tile.alpha_composite(shadow)

    stops = _BEZEL_STOPS_MEMBER if member else _BEZEL_STOPS
    gradient = _vgrad(int(round(frame)), int(round(frame)), stops).convert("RGBA")
    mask = _rounded_mask(int(round(frame)), int(round(frame)), _BEZEL_RADIUS * scale)
    tile.paste(gradient, (int(round(x0)), int(round(y0))), mask)

    draw = ImageDraw.Draw(tile)
    edge = (142, 159, 180, 255) if member else (126, 150, 184, 255)
    draw.rounded_rectangle(
        [x0 + 0.35 * scale, y0 + 0.35 * scale, x1 - 0.35 * scale, y1 - 0.35 * scale],
        radius=5.0 * scale,
        outline=edge,
        width=max(1, int(round(0.55 * scale))),
    )
    # Top specular line and upper-left corner glint: the "liquid metal" cue,
    # kept much quieter than the page-3 medals.
    draw.line(
        [(x0 + 4.9 * scale, y0 + 0.95 * scale), (x1 - 4.9 * scale, y0 + 0.95 * scale)],
        fill=(255, 255, 255, 210 if member else 232),
        width=max(1, int(round(0.62 * scale))),
    )
    draw.arc(
        [x0 + 0.9 * scale, y0 + 0.9 * scale, x0 + 2 * 5.0 * scale + 0.9 * scale, y0 + 2 * 5.0 * scale + 0.9 * scale],
        180,
        268,
        fill=(255, 255, 255, 200 if member else 225),
        width=max(1, int(round(0.58 * scale))),
    )

    # Dark enamel seat behind the flag (also the fallback colour when a badge
    # is composited with a partially transparent RGBA flag).
    inset = 1.65 * scale
    draw.rounded_rectangle(
        [x0 + inset, y0 + inset, x1 - inset, y1 - inset],
        radius=4.0 * scale,
        fill=(46, 62, 82, 255) if member else (27, 44, 70, 255),
    )

    source = _member_flag(flag) if member else flag
    side = source.size[0]
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    px, py = int(round(cx - side / 2.0)), int(round(cy - side / 2.0))
    tile.alpha_composite(source, (px, py))

    # Diagonal glass gloss, much lower opacity than the page-3 flags.
    gloss = Image.new("RGBA", (side, side), (255, 255, 255, 0))
    gloss_draw = ImageDraw.Draw(gloss)
    strength = 0.38 if member else 0.72
    gloss_draw.polygon(
        [(0, 0), (side, 0), (side, side * 0.13), (0, side * 0.34)],
        fill=(255, 255, 255, int(46 * strength)),
    )
    gloss_draw.polygon(
        [(side * 0.60, 0), (side * 0.73, 0), (side * 0.37, side), (side * 0.24, side)],
        fill=(255, 255, 255, int(28 * strength)),
    )
    gloss = gloss.filter(ImageFilter.GaussianBlur(max(0.35, 0.5 * scale)))
    gloss_mask = _rounded_mask(side, side, _FLAG_RADIUS * scale)
    gloss.putalpha(ImageChops.multiply(gloss.getchannel("A"), gloss_mask))
    tile.alpha_composite(gloss, (px, py))

    output = tile.resize((TILE, TILE), Image.Resampling.LANCZOS)
    if member:
        output.putalpha(output.getchannel("A").point(lambda value: int(value * 0.95)))
    output.readonly = 1
    return output


@lru_cache(maxsize=256)
def _badge_tile_cached(normalised_tag: str, mode: str) -> Image.Image | None:
    flag = _flag_source(normalised_tag)
    if flag is None:
        return None
    try:
        return _render_badge(flag, member=(mode == "member"))
    except Exception:
        return None


def badge_tile(tag: str, variant: str = "normal") -> Image.Image | None:
    """Return a cached 22x22 RGBA enamelled flag tile, or ``None`` when absent.

    ``variant`` is ``"normal"`` for top-level country rows and ``"member"`` for
    the greyed-down, slightly transparent flags inside the expanded Other list.
    Unknown tags, non-string/invalid tags or unreadable flag files return
    ``None``; nothing is raised.  Tag spelling is normalised before the LRU
    lookup (``"ven"`` / ``" VEN "`` share one entry).  Callers must treat the
    shared cached image as read-only and copy before modifying it.
    """
    try:
        normalised = str(tag or "").strip().upper()
    except Exception:
        return None
    if not normalised:
        return None
    mode = _normalise_variant(variant)
    return _badge_tile_cached(normalised, mode)


@lru_cache(maxsize=8)
def other_tile() -> Image.Image:
    """Return the cached 22x22 neutral aggregate tile (three white dots).

    The gray Other row is not a country, so it never borrows a real flag.  The
    placeholder keeps the same 22px slot so the list columns stay aligned.
    The returned image is shared/read-only.
    """
    scale = _SUPERSAMPLE
    width = TILE * scale
    tile = Image.new("RGBA", (width, width), (0, 0, 0, 0))
    x0 = _FRAME_X0 * scale
    y0 = _FRAME_Y0 * scale
    frame = _FRAME_SIZE * scale
    x1, y1 = x0 + frame, y0 + frame

    shadow = Image.new("RGBA", (width, width), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [x0 + 0.35 * scale, y0 + 1.15 * scale, x1 + 0.35 * scale, y1 + 1.15 * scale],
        radius=5.4 * scale,
        fill=(16, 34, 70, 42),
    )
    tile.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(0.9 * scale)))

    gradient = _vgrad(int(round(frame)), int(round(frame)), _OTHER_STOPS).convert("RGBA")
    mask = _rounded_mask(int(round(frame)), int(round(frame)), 5.4 * scale)
    tile.paste(gradient, (int(round(x0)), int(round(y0))), mask)
    draw = ImageDraw.Draw(tile)
    draw.rounded_rectangle(
        [x0 + 0.35 * scale, y0 + 0.35 * scale, x1 - 0.35 * scale, y1 - 0.35 * scale],
        radius=5.2 * scale,
        outline=(150, 168, 190, 255),
        width=max(1, int(round(0.55 * scale))),
    )
    draw.line(
        [(x0 + 5 * scale, y0 + 0.95 * scale), (x1 - 5 * scale, y0 + 0.95 * scale)],
        fill=(255, 255, 255, 215),
        width=max(1, int(round(0.60 * scale))),
    )
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    for offset in (-4.1 * scale, 0.0, 4.1 * scale):
        draw.ellipse(
            [cx + offset - 1.55 * scale, cy - 1.55 * scale, cx + offset + 1.55 * scale, cy + 1.55 * scale],
            fill=(255, 255, 255, 236),
        )
    output = tile.resize((TILE, TILE), Image.Resampling.LANCZOS)
    output.readonly = 1
    return output


def clear_caches() -> None:
    """Drop this module's badge / placeholder caches (the shared flag loader is untouched)."""
    _badge_tile_cached.cache_clear()
    other_tile.cache_clear()


__all__ = ["TILE", "badge_tile", "other_tile", "clear_caches"]
