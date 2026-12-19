"""Small decorative assets for the porcelain-blue overlay shell.

Only Pillow is used here; the Tk card turns the returned images into
PhotoImage instances.  The brand mark is a tiny "orrery" tile: an indigo
porcelain tile with an ivory orbit ring and a warm gold planet.
"""

from __future__ import annotations

from functools import lru_cache
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .font_discovery import find_font


def _lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _hex_rgb(color: str) -> tuple[int, int, int]:
    s = str(color or "#000000").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return (0, 0, 0)
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return (0, 0, 0)


@lru_cache(maxsize=16)
def brand_mark(size: int = 26) -> Image.Image:
    """Return the RGBA brand emblem at ``size`` x ``size`` pixels."""
    ss = 6 if size <= 40 else max(3, 192 // max(1, int(size)))
    S = int(size) * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.30), fill=255)

    # Diagonal royal-blue -> indigo gradient with a hint of teal at the top right.
    grad = Image.new("RGBA", (S, S))
    px = grad.load()
    c1, c2, c3 = (43, 95, 217), (84, 72, 214), (30, 165, 224)
    denom = max(1, 2 * S - 2)
    for y in range(S):
        for x in range(S):
            t = (x + y) / denom
            col = _lerp(c1, c2, min(1.0, t * 1.15))
            col = _lerp(col, c3, max(0.0, (x - y) / max(1, S - 1)) * 0.35)
            px[x, y] = (col[0], col[1], col[2], 255)
    img.paste(grad, (0, 0), mask)

    cx = cy = S / 2.0

    def orbit(rx: float, ry: float, color, width: float, angle: float = -28.0) -> None:
        layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(layer).ellipse(
            [cx - rx, cy - ry, cx + rx, cy + ry], outline=color, width=max(1, int(S * width))
        )
        layer = layer.rotate(angle, resample=Image.Resampling.BICUBIC, center=(cx, cy))
        img.alpha_composite(layer)

    orbit(S * 0.31, S * 0.135, (255, 255, 255, 238), 0.072)
    orbit(S * 0.37, S * 0.10, (150, 225, 255, 160), 0.03, angle=-28.0)

    # Warm planet with a soft halo on the upper-right arc.
    planet = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    pd = ImageDraw.Draw(planet)
    pxp, pyp, pr = cx + S * 0.235, cy - S * 0.135, S * 0.062
    pd.ellipse([pxp - pr * 1.9, pyp - pr * 1.9, pxp + pr * 1.9, pyp + pr * 1.9], fill=(255, 196, 80, 100))
    planet = planet.filter(ImageFilter.GaussianBlur(max(0.5, S * 0.012)))
    img.alpha_composite(planet)
    draw = ImageDraw.Draw(img)
    draw.ellipse([pxp - pr, pyp - pr, pxp + pr, pyp + pr], fill=(255, 228, 145, 255))
    draw.ellipse([pxp - pr * 0.45, pyp - pr * 0.55, pxp + pr * 0.05, pyp - pr * 0.1], fill=(255, 255, 240, 235))
    rr = S * 0.05
    draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(255, 255, 255, 255))

    # Top gloss clipped to the tile.
    gloss = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(gloss).ellipse([-S * 0.15, -S * 0.48, S * 1.15, S * 0.36], fill=(255, 255, 255, 54))
    ga = Image.composite(gloss.getchannel("A"), Image.new("L", (S, S), 0), mask).point(lambda a: int(a * 0.78))
    gloss.putalpha(ga)
    img.alpha_composite(gloss)

    edge = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(edge).rounded_rectangle(
        [S * 0.02, S * 0.02, S * 0.98, S * 0.98],
        radius=int(S * 0.285),
        outline=(255, 255, 255, 95),
        width=max(1, int(S * 0.028)),
    )
    img.alpha_composite(edge)
    alpha = Image.composite(img.getchannel("A"), Image.new("L", (S, S), 0), mask)
    img.putalpha(alpha)
    return img.resize((int(size), int(size)), Image.Resampling.LANCZOS)


# --------------------------------------------------------------------------- ring centre readout
_CENTER_FONT_CANDIDATES = {
    "cn": ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc", "arial.ttf"),
    "cn_b": ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "arialbd.ttf"),
    "num": ("bahnschrift.ttf", "segoeuib.ttf", "arialbd.ttf", "msyhbd.ttc"),
}


def _center_font(kind: str, px: int):
    from PIL import ImageFont

    size = max(6, int(px))
    for filename in _CENTER_FONT_CANDIDATES.get(kind, _CENTER_FONT_CANDIDATES["cn"]):
        path = find_font(filename)
        if path is None:
            continue
        try:
            font = ImageFont.truetype(str(path), size)
        except Exception:
            continue
        if kind == "num":
            try:
                font.set_variation_by_name("Bold")
            except Exception:
                pass
        return font
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


@lru_cache(maxsize=32)
def ring_center_overlay(
    country_count: int,
    has_data: bool,
    size: int = 290,
    accent: str = "#2B5FD9",
    accent2: str = "#6B4BE0",
    text: str = "#13213A",
    muted: str = "#5F7592",
    dim: str = "#7C90AB",
    surface: str = "#F8FAFE",
) -> Image.Image:
    """Transparent RGBA readout drawn over the ring's centre hole.

    The ring renderer leaves the hole free (it shows the pale stage), so this
    overlay carries the "8 国 / 潜在包围网" readout in crisp gradient type.
    Coordinates follow ``ring3d._layout``: the hole centre is at x=50%,
    y=44.3% of the square at the hero pose.
    """
    RS = 3
    S = int(size) * RS
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cx = S * 0.5
    cy = S * 0.443

    # milky frosted halo so the readout stays legible when the ring is tilted
    halo = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(halo)
    sr, sg, sb = _hex_rgb(surface)
    hd.ellipse([cx - 54 * RS, cy - 22 * RS, cx + 54 * RS, cy + 21 * RS], fill=(sr, sg, sb, 168))
    halo = halo.filter(ImageFilter.GaussianBlur(radius=6.5 * RS))
    img.alpha_composite(halo)

    def _gradient_text(target, text_str, font, x, y, anchor, top_hex, bottom_hex, stroke=0):
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).text((x, y), text_str, font=font, fill=255, anchor=anchor, stroke_width=stroke)
        arr = np.asarray(mask, dtype=np.float32) / 255.0
        ys = np.flatnonzero(arr.any(axis=1))
        if not ys.size:
            return
        y0, y1 = int(ys[0]), int(ys[-1])
        t = np.clip((np.arange(S, dtype=np.float32) - y0) / max(1, y1 - y0), 0.0, 1.0)
        c1 = np.array(_hex_rgb(top_hex), dtype=np.float32)
        c2 = np.array(_hex_rgb(bottom_hex), dtype=np.float32)
        grad = c1[None, :] * (1 - t[:, None]) + c2[None, :] * t[:, None]
        layer = np.zeros((S, S, 4), dtype=np.uint8)
        layer[..., :3] = np.broadcast_to((grad + 0.5).astype(np.uint8)[:, None, :], (S, S, 3))
        layer[..., 3] = (arr * 255 + 0.5).astype(np.uint8)
        target.alpha_composite(Image.fromarray(layer, "RGBA"))

    d = ImageDraw.Draw(img)
    if not has_data:
        f_top = _center_font("num", 34 * RS)
        f_bot = _center_font("cn", 10.5 * RS)
        d.text((cx, cy - 5 * RS), "—", font=f_top, fill=muted, anchor="mm")
        caption = "待接入运行时" if country_count else "暂无目标"
        # letter-spaced caption
        caption = " ".join(list(caption)) if country_count else "暂 无 目 标"
        d.text((cx, cy + 21 * RS), caption, font=f_bot, fill=dim, anchor="mm")
        return img.convert("RGBa").resize((int(size), int(size)), Image.Resampling.LANCZOS).convert("RGBA")

    count_txt = str(int(country_count))
    f_num = _center_font("num", 38 * RS)
    f_cn = _center_font("cn_b", 15 * RS)
    f_cap = _center_font("cn_b", 10.0 * RS)
    tmp = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    w_num = tmp.textlength(count_txt, font=f_num)
    w_cn = tmp.textlength("国", font=f_cn)
    gap = 4 * RS
    total_w = w_num + gap + w_cn
    x0 = cx - total_w / 2.0
    y_num = cy - 3.0 * RS
    # gradient number
    _gradient_text(img, count_txt, f_num, x0, y_num, "lm", accent, accent2)
    d = ImageDraw.Draw(img)
    d.text((x0 + w_num + gap, y_num + 6 * RS), "国", font=f_cn, fill=text, anchor="ls")
    d.text((cx, cy + 21 * RS), "潜 在 包 围 网", font=f_cap, fill=muted, anchor="mm")
    return img.convert("RGBa").resize((int(size), int(size)), Image.Resampling.LANCZOS).convert("RGBA")


# --------------------------------------------------------------------------- glassy vertical toggle rail
@lru_cache(maxsize=16)
def toggle_rail(
    on: bool,
    width: int = 30,
    height: int = 54,
    accent: str = "#2B5FD9",
    surface: str = "#F8FAFE",
) -> Image.Image:
    """Return the glossy gradient rail of the vertical "zero out" switch (RGBA).

    The Card draws the porcelain knob as crisp Tk oval items on top (the
    motion and geometry of the knob stay inspectable); this image supplies the
    luminous glass rail, halo, inner rim and travel-line sheen.
    """
    RS = 4
    W, H = int(width) * RS, int(height) * RS
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ar, ag, ab = _hex_rgb(accent)

    rail_box = [2 * RS, 2 * RS, W - 2 * RS, H - 2 * RS]
    radius = (W - 4 * RS) // 2
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [rail_box[0], rail_box[1] + 1.4 * RS, rail_box[2], rail_box[3] + 1.4 * RS],
        radius=radius,
        fill=(ar, ag, ab, 70 if on else 52),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=1.8 * RS))
    img.alpha_composite(shadow)
    if on:
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle(rail_box, radius=radius, fill=(ar, ag, ab, 125))
        glow = glow.filter(ImageFilter.GaussianBlur(radius=2.6 * RS))
        img.alpha_composite(glow)

    rail_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(rail_mask).rounded_rectangle(rail_box, radius=radius, fill=255)
    rail = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rp = rail.load()
    y0, y1 = rail_box[1], rail_box[3]
    for y in range(H):
        t = min(1.0, max(0.0, (y - y0) / max(1, y1 - y0)))
        if on:
            top = (96, 134, 255)
            bot = (ar - 12, ag - 18, ab - 6)
            band = math.exp(-((t - 0.46) / 0.24) ** 2)
            col = _lerp(top, bot, t)
            col = _lerp(col, (140, 176, 255), 0.16 * band)
        else:
            top = (218, 229, 249)
            bot = (180, 199, 234)
            col = _lerp(top, bot, t)
        for x in range(W):
            if rail_mask.getpixel((x, y)):
                rp[x, y] = (col[0], col[1], col[2], 255)
    inner = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(inner).rounded_rectangle(
        [rail_box[0] + 0.8 * RS, rail_box[1] + 0.8 * RS, rail_box[2] - 0.8 * RS, rail_box[3] - 0.8 * RS],
        radius=max(1, radius - RS),
        outline=(255, 255, 255, 120 if on else 170),
        width=max(1, int(0.9 * RS)),
    )
    rail.alpha_composite(inner)
    img.alpha_composite(rail)
    d = ImageDraw.Draw(img)
    line_x = W // 2
    d.line(
        [(line_x, 9 * RS), (line_x, H - 9 * RS)],
        fill=(255, 255, 255, 78) if on else (255, 255, 255, 130),
        width=max(1, int(1.1 * RS)),
    )
    return img.resize((int(width), int(height)), Image.Resampling.LANCZOS)
