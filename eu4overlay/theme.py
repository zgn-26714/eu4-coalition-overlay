"""Light theme palette shared by the two overlay cards and chart renderers.

The palette is the "雪瓷蓝" light theme from the concept previews: cool white
porcelain surfaces, ink-blue accent, semantic red/amber/teal status colours.
"""

from __future__ import annotations

import colorsys
import math


LIGHT = {
    "name": "雪瓷蓝",
    "surface": "#F8FAFE",
    "surface_alt": "#F1F6FD",
    "border": "#BDD0EA",
    "border_soft": "#D5E1F2",
    "text": "#13213A",
    "text2": "#3E5270",
    "muted": "#5F7592",
    "dim": "#7C90AB",
    "accent": "#2B5FD9",
    "accent_dark": "#1E49B8",
    "on_accent": "#FFFFFF",
    "accent_soft": "#E8F1FF",
    "accent_bar": "#2D63DD",
    "good": "#0B7D68",
    "good_soft": "#E6F6F1",
    "warn": "#A26000",
    "warn_fill": "#D18A00",
    "warn_soft": "#FFF1D2",
    "bad": "#BF3945",
    "bad_soft": "#FDECEE",
    "info": "#2563EB",
    "neutral": "#8A99AD",
    "neutral_soft": "#EFF3F8",
    "zero": "#8F9FB6",
    "divider": "#D5E1F2",
    "row_divider": "#E6EEF8",
    "runtime_bg": "#F1F6FD",
    "runtime_border": "#C3D5EE",
    "christian": "#A26712",
    "muslim": "#0B7D68",
    "religion_surface": "#F9FBFF",
}


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def rgb_to_hex(values) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(round(v)))) for v in values)


def mix(a: str, b: str, weight_a: float) -> str:
    ra, rb = hex_to_rgb(a), hex_to_rgb(b)
    return rgb_to_hex([ra[i] * weight_a + rb[i] * (1.0 - weight_a) for i in range(3)])


def soft(tone: str, surface: str = LIGHT["surface"], amount: float = 0.10) -> str:
    return mix(tone, surface, amount)


def darken(color: str, amount: float = 0.2) -> str:
    return mix(color, "#000000", 1.0 - amount)


def lighten(color: str, amount: float = 0.2) -> str:
    return mix("#FFFFFF", color, amount)


def relative_luminance(color: str) -> float:
    """WCAG relative luminance for a #RRGGBB string."""
    rgb = [v / 255.0 for v in hex_to_rgb(color)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(color_a: str, color_b: str) -> float:
    """WCAG contrast ratio between two #RRGGBB strings (1..21)."""
    high, low = sorted((relative_luminance(color_a), relative_luminance(color_b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# ---------------------------------------------------------------- country palette
# Hue-dependent lightness keeps generated colours at a similar visual weight:
# yellow-greens need to be darker than blues/violets at the same HSL lightness.
_HUE_LIGHTNESS = (
    (0.0, 0.47), (25.0, 0.45), (45.0, 0.42), (65.0, 0.37), (85.0, 0.35),
    (110.0, 0.36), (140.0, 0.38), (170.0, 0.38), (195.0, 0.41), (220.0, 0.47),
    (245.0, 0.47), (270.0, 0.46), (295.0, 0.43), (320.0, 0.44), (345.0, 0.46),
    (360.0, 0.47),
)

# Extra tiers once more than 16 countries need colours: alternate lighter /
# darker and slightly less/more saturated variants so rings of hues stay apart.
_EXTRA_TIERS = (
    (0.00, 0.00),
    (0.09, -0.10),
    (-0.08, 0.02),
    (0.16, -0.20),
    (-0.14, 0.08),
)


def _hue_lightness(hue: float, light_surface: bool) -> float:
    h = hue % 360.0
    for (a, la), (b, lb) in zip(_HUE_LIGHTNESS, _HUE_LIGHTNESS[1:]):
        if a <= h <= b:
            t = 0.0 if b == a else (h - a) / (b - a)
            base = la + (lb - la) * t
            break
    else:
        base = 0.45
    return base if light_surface else min(0.80, base + 0.26)


def _hsl_hex(hue: float, saturation: float, lightness: float) -> str:
    r, g, b = colorsys.hls_to_rgb((hue % 360.0) / 360.0, max(0.0, min(1.0, lightness)), max(0.0, min(1.0, saturation)))
    return "#%02X%02X%02X" % (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def generate_country_colors(theme: dict, count: int) -> list[str]:
    """Generate ``count`` distinct, theme-harmonised colours for country marks.

    * The hue wheel is anchored on the theme's accent colour (first colour is
      the accent itself), so each light/dark theme gets its own family.
    * Up to 16 countries get evenly spaced hues with hue-compensated lightness.
    * Larger sets reuse 16 hue slots in extra rings: ring hues are staggered
      across the slot gap and each ring shifts lightness/saturation.  A final
      duplicate guard keeps every returned colour unique for arbitrarily large
      country counts.
    * On a light surface colours are medium-dark enough for small swatches and
      white donut separators; dark surfaces get lifted colours automatically.
    """
    try:
        n = max(0, int(count))
    except (TypeError, ValueError):
        n = 0
    if n == 0:
        return []
    accent = str(theme.get("accent") or "#2B5FD9").upper()
    if len(accent) != 7 or not accent.startswith("#"):
        accent = "#2B5FD9"
    try:
        ar, ag, ab = hex_to_rgb(accent)
        accent_h, accent_l, accent_s = colorsys.rgb_to_hls(ar / 255.0, ag / 255.0, ab / 255.0)
        base_hue = accent_h * 360.0
        base_sat = max(0.56, min(0.72, accent_s))
        accent_l = max(0.24, min(0.72, accent_l))
    except Exception:
        base_hue, base_sat, accent_l = 221.0, 0.66, 0.51
    surface = str(theme.get("surface") or LIGHT["surface"])
    if len(surface) != 7 or not surface.startswith("#"):
        surface = LIGHT["surface"]
    surface = surface.upper()
    try:
        sr, sg, sb = hex_to_rgb(surface)
        surface_lum = 0.2126 * sr + 0.7152 * sg + 0.0722 * sb
    except Exception:
        surface_lum = 245.0
    light_surface = surface_lum > 140.0
    slots = n if n <= 16 else 16
    rings = 1 if n <= 16 else int(math.ceil(n / 16.0))
    colors: list[str] = []
    seen: set[str] = set()
    min_swatch_contrast = 2.35
    for index in range(n):
        if index == 0:
            hue, sat, light = base_hue, base_sat, accent_l
            color = accent
            # A very light accent would vanish on a light surface; fall back to
            # the generated hue-0 colour in that rare case.
            if light_surface:
                if contrast_ratio(color, surface) < min_swatch_contrast:
                    hue, sat, light = base_hue, base_sat, _hue_lightness(base_hue, True)
                    color = _hsl_hex(hue, sat, light)
        else:
            if n <= 16:
                hue = base_hue + index * (360.0 / max(1, slots))
                dl, ds = 0.0, 0.0
            else:
                ring = index // 16
                slot = index % 16
                hue = base_hue + slot * 22.5 + ring * (22.5 / rings)
                dl, ds = _EXTRA_TIERS[ring % len(_EXTRA_TIERS)]
            sat = max(0.38, min(0.82, base_sat + ds))
            light = max(0.24, min(0.78, _hue_lightness(hue, light_surface) + dl))
            color = _hsl_hex(hue, sat, light)
        # Keep even the lightest/darkest tier visible as a 10px square/slice
        # against that theme's own card surface (>=2.35:1).
        for _ in range(20):
            if contrast_ratio(color, surface) >= min_swatch_contrast:
                break
            if light_surface:
                if light <= 0.20:
                    break
                light = max(0.20, light - 0.025)
            else:
                if light >= 0.84:
                    break
                light = min(0.84, light + 0.025)
            color = _hsl_hex(hue, sat, light)
        attempt = 0
        while color in seen and attempt < 64:
            attempt += 1
            hue = (base_hue + (index + attempt * 0.61803398875) * (360.0 / max(16, slots))) % 360.0
            sat = max(0.36, min(0.84, base_sat - 0.04 * (attempt % 3)))
            light = max(0.24, min(0.78, _hue_lightness(hue, light_surface) + 0.04 * (attempt % 4 - 1.5)))
            color = _hsl_hex(hue, sat, light)
            if light_surface and contrast_ratio(color, surface) < min_swatch_contrast:
                light = max(0.20, light - 0.05)
                color = _hsl_hex(hue, sat, light)
        seen.add(color)
        colors.append(color)
    return colors
