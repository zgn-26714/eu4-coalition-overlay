"""Procedural illustration toolkit for the porcelain sea-chart guide page.

Drawn with Pillow + numpy at 3x supersampling; logical page coordinates are
614 px wide and every helper scales by ``S``.
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .font_discovery import find_font

S = 3  # supersampling factor


# --------------------------------------------------------------------------
# colour helpers
# --------------------------------------------------------------------------
def rgb(h: str) -> np.ndarray:
    h = h.lstrip("#")
    return np.array([int(h[i : i + 2], 16) for i in (0, 2, 4)], dtype=np.float32) / 255.0


def clamp01(x):
    return np.clip(x, 0.0, 1.0)


def smoothstep(e0, e1, x):
    t = clamp01((x - e0) / (e1 - e0 + 1e-9))
    return t * t * (3.0 - 2.0 * t)


def mix(a, b, t):
    if isinstance(a, str):
        a = rgb(a)
    if isinstance(b, str):
        b = rgb(b)
    t = np.asarray(t, dtype=np.float32)
    a_arr = np.asarray(a, dtype=np.float32)
    b_arr = np.asarray(b, dtype=np.float32)
    if t.ndim == 2 and a_arr.ndim == 3:
        t = t[..., None]
    return a_arr * (1.0 - t) + b_arr * t


def grad_map(t: np.ndarray, stops) -> np.ndarray:
    """Map scalar field t (0..1) through colour stops [(pos, '#hex'), ...]."""
    pos = np.array([s[0] for s in stops], dtype=np.float32)
    cols = np.stack([rgb(s[1]) if isinstance(s[1], str) else np.asarray(s[1], np.float32) for s in stops])
    t = clamp01(t)
    out = np.empty(t.shape + (3,), dtype=np.float32)
    for c in range(3):
        out[..., c] = np.interp(t, pos, cols[:, c])
    return out


def radial(cx, cy, rx, ry=None):
    return None  # (placeholder, regions build their own grids)


# --------------------------------------------------------------------------
# fonts & text masks
# --------------------------------------------------------------------------
_FONT_CACHE: dict = {}


def get_font(name: str, logical_size: float, variation: str | int | None = None, scale: int = S):
    px = max(1, int(round(logical_size * scale)))
    key = (name, px, variation)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    path = find_font(name)
    if path is None:
        raise FileNotFoundError(f"Required guide font not found: {name}")
    f = ImageFont.truetype(str(path), px)
    if variation is not None:
        if isinstance(variation, str):
            f.set_variation_by_name(variation)
        else:
            f.set_variation_by_axes([variation])
    _FONT_CACHE[key] = f
    return f


def text_width(text: str, font) -> float:
    return font.getlength(text)


def text_mask(text: str, font, tracking: float = 0.0, pad: int = 6, scale: int = S) -> np.ndarray:
    """Rasterise text to a float mask cropped to its ink bbox (+pad full px).

    ``tracking`` is extra letter spacing in full-resolution pixels.
    """
    if tracking == 0.0:
        l, t, r, b = font.getbbox(text)
        w = int(math.ceil(r - l)) + 2 * pad
        h = int(math.ceil(b - t)) + 2 * pad
        img = Image.new("L", (max(w, 2), max(h, 2)), 0)
        ImageDraw.Draw(img).text((pad - l, pad - t), text, font=font, fill=255)
        return np.asarray(img, dtype=np.float32) / 255.0
    # per-glyph layout with tracking
    x = 0.0
    boxes = []
    for ch in text:
        bb = font.getbbox(ch)
        adv = font.getlength(ch)
        boxes.append((ch, x, bb, adv))
        x += adv + tracking
    total_w = x - tracking
    top = min(bb[1] for _, _, bb, _ in boxes)
    bot = max(bb[3] for _, _, bb, _ in boxes)
    w = int(math.ceil(total_w)) + 2 * pad
    h = int(math.ceil(bot - top)) + 2 * pad
    img = Image.new("L", (max(w, 2), max(h, 2)), 0)
    d = ImageDraw.Draw(img)
    for ch, gx, bb, _ in boxes:
        d.text((pad + gx, pad - top), ch, font=font, fill=255)
    return np.asarray(img, dtype=np.float32) / 255.0


def draw_text(canvas: np.ndarray, text: str, font, x: float, y: float, color, anchor: str = "la",
              tracking: float = 0.0, alpha: float = 1.0, shadow: tuple | None = None, spacing_logical: float = 0.0):
    """Draw plain text on the full 3x canvas.  x,y are LOGICAL anchor coordinates.

    anchor: 'la' left-ascender, 'ma' middle-ascender, 'ra', 'ls' left-baseline,
            'ms' middle-baseline, 'lm', 'mm', 'rm'.
    tracking is logical px.
    """
    H, W = canvas.shape[:2]
    col = rgb(color) if isinstance(color, str) else np.asarray(color, np.float32)
    trk_px = tracking * S
    if tracking == 0.0:
        m = text_mask(text, font, 0.0, pad=4)
    else:
        m = text_mask(text, font, trk_px, pad=4)
    mh, mw = m.shape
    # ink bbox inside the mask: mask was padded by 4 px around the ink of the
    # ascender-box referenced text.  For anchor math we need the original
    # layout box (advance width, ascender/descender), so compute positions.
    # horizontal
    adv = (font.getlength(text) + trk_px * (len(text) - 1)) if tracking else font.getlength(text)
    if anchor[0] == "l":
        ink_left_layout = 0.0
    elif anchor[0] == "m":
        ink_left_layout = -adv / 2.0
    else:
        ink_left_layout = -adv
    if tracking == 0.0:
        l, t, r, b = font.getbbox(text)
        mask_origin_x = ink_left_layout + l - 4
        mask_origin_y = t - 4
    else:
        # text_mask with tracking places chars relative to x=0, top = min top
        tops = [font.getbbox(ch)[1] for ch in text]
        mask_origin_x = ink_left_layout - 4
        mask_origin_y = min(tops) - 4
    # vertical anchor
    asc, desc = font.getmetrics()
    if anchor[1] == "a":
        base_y = 0.0
    elif anchor[1] == "s":
        base_y = -asc
    else:  # middle
        base_y = -asc / 2.0 - desc / 2.0
    px = int(round(x * S + mask_origin_x))
    py = int(round(y * S + base_y + mask_origin_y))

    def _blit(mask, ox, oy, colr, a):
        nonlocal canvas
        mh2, mw2 = mask.shape
        x0 = max(ox, 0); y0 = max(oy, 0)
        x1 = min(ox + mw2, W); y1 = min(oy + mh2, H)
        if x1 <= x0 or y1 <= y0:
            return
        sub = mask[y0 - oy : y1 - oy, x0 - ox : x1 - ox]
        a_arr = (sub * a)[..., None]
        reg = canvas[y0:y1, x0:x1]
        if isinstance(colr, np.ndarray) and colr.ndim == 3:
            csub = colr[y0 - oy : y1 - oy, x0 - ox : x1 - ox]
            reg[:] = reg * (1 - a_arr) + csub * a_arr
        else:
            reg[:] = reg * (1 - a_arr) + colr * a_arr

    if shadow is not None:
        sdx, sdy, scolor, salpha, sblur = shadow
        sm = m
        if sblur > 0:
            im = Image.fromarray((m * 255).astype(np.uint8))
            im = im.filter(ImageFilter.GaussianBlur(sblur * S))
            sm = np.asarray(im, dtype=np.float32) / 255.0
        scol = rgb(scolor) if isinstance(scolor, str) else scolor
        _blit(sm, px + int(round(sdx * S)), py + int(round(sdy * S)), scol, salpha)
    _blit(m, px, py, col, alpha)


def text_advance(text: str, font, tracking: float = 0.0) -> float:
    w = font.getlength(text)
    if tracking and len(text) > 1:
        w += (len(text) - 1) * tracking * S
    return w / S  # logical px


# --------------------------------------------------------------------------
# array / mask helpers
# --------------------------------------------------------------------------
def blur_arr(m: np.ndarray, sigma_px: float) -> np.ndarray:
    """Gaussian blur for float32 2-D or 3-D arrays (Pillow's filter rejects mode 'F').

    Small sigmas use direct separable taps; large sigmas are computed on a
    downsampled copy and upsampled again, which is plenty accurate for glows.
    """
    if sigma_px <= 0.05:
        return m
    m = np.asarray(m, dtype=np.float32)
    h, w = m.shape[:2]
    if sigma_px > 4.5 and (h > 96 and w > 96):
        f = max(2, int(sigma_px / 2.0))
        sw, sh = max(8, w // f), max(8, h // f)
        small = np.asarray(Image.fromarray(m, mode="F").resize((sw, sh), Image.BILINEAR), dtype=np.float32)
        small = blur_arr(small, sigma_px / f)
        return np.asarray(Image.fromarray(small, mode="F").resize((w, h), Image.BICUBIC), dtype=np.float32)
    r = max(1, int(math.ceil(sigma_px * 2.7)))
    xs = np.arange(-r, r + 1, dtype=np.float32)
    k = np.exp(-0.5 * (xs / sigma_px) ** 2)
    k /= k.sum()
    pad = np.pad(m, ((r, r), (0, 0)), mode="edge")
    out = np.zeros_like(m)
    for i, kv in enumerate(k):
        out += kv * pad[i : i + h, :]
    pad = np.pad(out, ((0, 0), (r, r)), mode="edge")
    out2 = np.zeros_like(m)
    for i, kv in enumerate(k):
        out2 += kv * pad[:, i : i + w]
    return out2


def max_filter(m: np.ndarray, k: int) -> np.ndarray:
    """Dilate a float mask with a k×k max filter (k odd, k>=3)."""
    if k <= 1:
        return m
    im = Image.fromarray((clamp01(m) * 255).astype(np.uint8))
    im = im.filter(ImageFilter.MaxFilter(k))
    return np.asarray(im, dtype=np.float32) / 255.0


def min_filter(m: np.ndarray, k: int) -> np.ndarray:
    if k <= 1:
        return m
    im = Image.fromarray((clamp01(m) * 255).astype(np.uint8))
    im = im.filter(ImageFilter.MinFilter(k))
    return np.asarray(im, dtype=np.float32) / 255.0


def dilate(m: np.ndarray, r_logical: float) -> np.ndarray:
    """Dilate by radius in logical px (max-filter for small radii, blur-threshold for large)."""
    r = r_logical * S
    if r <= 4.5:
        k = int(2 * round(r) + 1)
        return max_filter(m, max(3, k))
    b = blur_arr(m, r * 0.55)
    return smoothstep(0.04, 0.16, b)


def shift(a: np.ndarray, dx: int, dy: int, fill: float = 0.0) -> np.ndarray:
    dx = int(round(dx)); dy = int(round(dy))
    out = np.full_like(a, fill)
    h, w = a.shape[:2]
    xs0 = max(0, -dx); xs1 = min(w, w - dx)
    ys0 = max(0, -dy); ys1 = min(h, h - dy)
    if xs1 > xs0 and ys1 > ys0:
        out[ys0 + dy : ys1 + dy, xs0 + dx : xs1 + dx] = a[ys0:ys1, xs0:xs1]
    return out


def poly_mask(w_px: int, h_px: int, polys, closes=(), width_px: int = 0, blur: float = 0.7) -> np.ndarray:
    """Rasterise filled polygons (pixel coordinates) into a float mask.

    polys: list of point lists (filled) OR the int `closes` is unused legacy.
    width_px: if > 0 draw outlined polylines instead of fills.
    """
    im = Image.new("L", (w_px, h_px), 0)
    d = ImageDraw.Draw(im)
    for p in polys:
        pts = [(float(px), float(py)) for px, py in p]
        if width_px > 0:
            if len(pts) >= 2:
                d.line(pts, fill=255, width=width_px, joint="curve")
        elif len(pts) >= 3:
            d.polygon(pts, fill=255)
    if blur > 0:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    return np.asarray(im, dtype=np.float32) / 255.0


def bezier(p0, p1, p2, p3, n: int = 24):
    pts = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        x = u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0]
        y = u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def quad_curve(p0, p1, p2, n: int = 20):
    pts = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        pts.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                    u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))
    return pts


def rot(pts, cx, cy, ang):
    c, s = math.cos(ang), math.sin(ang)
    return [(cx + (x - cx) * c - (y - cy) * s, cy + (x - cx) * s + (y - cy) * c) for x, y in pts]


class Region:
    """A local float RGBA scratch layer covering a logical rectangle of the page."""

    def __init__(self, x: float, y: float, w: float, h: float):
        self.xp = int(round(x * S)); self.yp = int(round(y * S))
        self.wp = max(1, int(round(w * S))); self.hp = max(1, int(round(h * S)))
        self.rgb = np.zeros((self.hp, self.wp, 3), np.float32)
        self.a = np.zeros((self.hp, self.wp), np.float32)

    # coordinate helpers: logical page -> local pixel
    def lx(self, x):
        return x * S - self.xp

    def ly(self, y):
        return y * S - self.yp

    def grid(self):
        ys = (np.arange(self.hp, dtype=np.float32) + self.yp + 0.5) / S
        xs = (np.arange(self.wp, dtype=np.float32) + self.xp + 0.5) / S
        return np.meshgrid(xs, ys)  # xx, yy logical shapes (hp, wp)

    def blend(self, color, alpha, mode: str = "normal"):
        """Composite colour (hex / rgb vector / (hp,wp,3) array) with alpha field/scalar."""
        c = rgb(color) if isinstance(color, str) else np.asarray(color, np.float32)
        a = np.asarray(alpha, np.float32)
        if a.ndim == 0:
            a = np.full((self.hp, self.wp), float(a), np.float32)
        a = clamp01(a)
        if mode == "normal":
            self.rgb = self.rgb * (1 - a[..., None]) + c * a[..., None]
            self.a = self.a + a * (1 - self.a)
        elif mode == "screen":
            newc = 1 - (1 - self.rgb) * (1 - c)
            self.rgb = self.rgb * (1 - a[..., None]) + newc * a[..., None]
            self.a = self.a + a * (1 - self.a)
        elif mode == "add":
            self.rgb = clamp01(self.rgb + c * a[..., None])
            self.a = self.a + a * (1 - self.a)

    def stamp(self, mask: np.ndarray, ox_px: int, oy_px: int, color, alpha=1.0, mode: str = "normal"):
        """Blend a float mask placed with its top-left at local pixel (ox_px, oy_px)."""
        mh, mw = mask.shape
        x0 = max(ox_px, 0); y0 = max(oy_px, 0)
        x1 = min(ox_px + mw, self.wp); y1 = min(oy_px + mh, self.hp)
        if x1 <= x0 or y1 <= y0:
            return
        sub = mask[y0 - oy_px : y1 - oy_px, x0 - ox_px : x1 - ox_px]
        c = rgb(color) if isinstance(color, str) else np.asarray(color, np.float32)
        a = clamp01(sub * alpha)
        if mode == "normal":
            reg = self.rgb[y0:y1, x0:x1]
            if c.ndim == 3:
                csub = c[y0 - oy_px : y1 - oy_px, x0 - ox_px : x1 - ox_px]
                reg[:] = reg * (1 - a[..., None]) + csub * a[..., None]
            else:
                reg[:] = reg * (1 - a[..., None]) + c * a[..., None]
            ar = self.a[y0:y1, x0:x1]
            ar[:] = ar + a * (1 - ar)
        elif mode == "screen":
            reg = self.rgb[y0:y1, x0:x1]
            if c.ndim == 3:
                csub = c[y0 - oy_px : y1 - oy_px, x0 - ox_px : x1 - ox_px]
                newc = 1 - (1 - reg) * (1 - csub)
            else:
                newc = 1 - (1 - reg) * (1 - c)
            reg[:] = reg * (1 - a[..., None]) + newc * a[..., None]
            ar = self.a[y0:y1, x0:x1]
            ar[:] = ar + a * (1 - ar)
        elif mode == "add":
            reg = self.rgb[y0:y1, x0:x1]
            reg[:] = clamp01(reg + c * a[..., None])
            ar = self.a[y0:y1, x0:x1]
            ar[:] = ar + a * (1 - ar)

    def composite(self, canvas: np.ndarray):
        H, W = canvas.shape[:2]
        x0 = max(self.xp, 0); y0 = max(self.yp, 0)
        x1 = min(self.xp + self.wp, W); y1 = min(self.yp + self.hp, H)
        if x1 <= x0 or y1 <= y0:
            return
        la = self.a[y0 - self.yp : y1 - self.yp, x0 - self.xp : x1 - self.xp]
        lc = self.rgb[y0 - self.yp : y1 - self.yp, x0 - self.xp : x1 - self.xp]
        reg = canvas[y0:y1, x0:x1]
        reg[:] = reg * (1 - la[..., None]) + lc * la[..., None]


def metal_gradient(t: np.ndarray, kind: str = "gold") -> np.ndarray:
    if kind == "gold":
        stops = [(0.0, "#fff3c6"), (0.22, "#eccb7c"), (0.46, "#c79a4a"), (0.62, "#8f6528"),
                 (0.78, "#d2aa5e"), (1.0, "#7a5220")]
    elif kind == "antique":
        stops = [(0.0, "#e7c987"), (0.25, "#bd9955"), (0.55, "#8a6a34"), (0.8, "#6a4d22"), (1.0, "#4a3416")]
    elif kind == "silver":
        stops = [(0.0, "#ffffff"), (0.25, "#dbe6f1"), (0.5, "#a8bccf"), (0.68, "#7289a1"),
                 (0.84, "#c2d2e2"), (1.0, "#63788f")]
    elif kind == "copper":
        stops = [(0.0, "#ffecc2"), (0.22, "#f6be74"), (0.48, "#d57a36"), (0.68, "#8f3f1a"),
                 (0.84, "#e08a44"), (1.0, "#5a220d")]
    else:
        raise ValueError(kind)
    return grad_map(t, stops)
