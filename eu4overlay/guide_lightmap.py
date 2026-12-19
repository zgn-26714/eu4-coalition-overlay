"""晨雾海图 (morning-mist sea chart) — porcelain-blue map artwork.

Original procedural light-theme counterpart of the dark EU4 map: ice-blue sea,
porcelain-ivory land with sage / coral / powder-blue washes, cobalt ink coasts
and champagne-gold compass.  Everything is drawn with Pillow + numpy at 3x.
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .guide_art import (S, Region, blur_arr, clamp01, dilate, get_font, grad_map, max_filter, mix, rgb, shift, smoothstep)

W = 614


# --------------------------------------------------------------------------
# noise helpers
# --------------------------------------------------------------------------
def value_noise(h: int, w: int, cell: float, rng) -> np.ndarray:
    gh = int(math.ceil(h / cell)) + 2
    gw = int(math.ceil(w / cell)) + 2
    g = rng.random((gh, gw)).astype(np.float32)
    ys = np.arange(h, dtype=np.float32) / cell
    xs = np.arange(w, dtype=np.float32) / cell
    y0 = ys.astype(int); x0 = xs.astype(int)
    fy = (ys - y0)[:, None]; fx = (xs - x0)[None, :]
    fy = fy * fy * (3 - 2 * fy); fx = fx * fx * (3 - 2 * fx)
    a = g[np.ix_(y0, x0)]; b = g[np.ix_(y0, x0 + 1)]
    c = g[np.ix_(y0 + 1, x0)]; d = g[np.ix_(y0 + 1, x0 + 1)]
    top = a * (1 - fx) + b * fx
    bot = c * (1 - fx) + d * fx
    return top * (1 - fy) + bot * fy


def fbm(h, w, cells, weights, rng):
    out = np.zeros((h, w), np.float32)
    for cell, wt in zip(cells, weights):
        out += wt * value_noise(h, w, cell, rng)
    return out / sum(weights)


def up(a: np.ndarray, Hp: int, Wp: int, mode=Image.BICUBIC) -> np.ndarray:
    im = Image.fromarray(a.astype(np.float32), mode="F")
    return np.asarray(im.resize((Wp, Hp), mode), dtype=np.float32)


class Mask:
    """PIL-backed drawing surface in absolute full-res pixels or local Region pixels."""

    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.im = Image.new("L", (w, h), 0)
        self.d = ImageDraw.Draw(self.im)

    def poly(self, pts, v=255):
        self.d.polygon([(float(x), float(y)) for x, y in pts], fill=v)

    def line(self, pts, width, v=255):
        self.d.line([(float(x), float(y)) for x, y in pts], fill=v, width=max(1, int(round(width))), joint="curve")

    def arc(self, box, start, end, width, v=255):
        self.d.arc(box, start, end, fill=v, width=max(1, int(round(width))))

    def ellipse(self, cx, cy, rx, ry, v=255):
        self.d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=v)

    def circle(self, cx, cy, r, v=255):
        self.ellipse(cx, cy, r, r, v)

    def ring(self, cx, cy, r, width, v=255):
        self.d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=v, width=max(1, int(round(width))))

    def arr(self, blur=0.0) -> np.ndarray:
        im = self.im
        if blur > 0:
            im = im.filter(ImageFilter.GaussianBlur(blur))
        return np.asarray(im, dtype=np.float32) / 255.0


def star_pts(cx, cy, r_out, r_in, points=4, rot_deg=0):
    pts = []
    for i in range(points * 2):
        ang = math.radians(rot_deg + i * 180.0 / points)
        rr = r_out if i % 2 == 0 else r_in
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    return pts


# --------------------------------------------------------------------------
# land / sea height field builder
# --------------------------------------------------------------------------
def build_mist_map(Wl: int, Hl: int, seed: int = 20261221):
    """Return (canvas_float_rgb at 3x, info dict).  Designed for the header card (574x138-ish)."""
    rng = np.random.default_rng(seed)
    low = fbm(Hl, Wl, [120, 58, 28, 13], [0.46, 0.26, 0.17, 0.11], rng)
    fine = fbm(Hl, Wl, [8, 4, 2], [0.55, 0.3, 0.15], rng)
    mid = fbm(Hl, Wl, [44, 22, 11], [0.5, 0.3, 0.2], rng)
    yy, xx = np.mgrid[0:Hl, 0:Wl].astype(np.float32)

    blobs = [
        (-22, -12, 122, 36, 1.06), (5, 52, 52, 42, 1.00),          # top-left continent
        (596, -12, 112, 36, 1.06), (609, 44, 40, 40, 1.00),        # top-right continent
        (-8, Hl + 2, 62, 30, 0.96), (582, Hl + 2, 58, 30, 0.96),   # bottom corner coasts
        (108, 118, 17, 8, 0.83), (454, 122, 11, 6, 0.79), (398, 131, 7, 4, 0.75),  # islands
    ]
    bias = np.zeros((Hl, Wl), np.float32)
    for cx, cy, rx, ry, amp in blobs:
        b = amp * np.exp(-(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2) * 1.12)
        bias = np.maximum(bias, b)
    field = bias + 0.86 * (low - 0.5) + 0.20 * (fine - 0.5)
    thr = 0.425
    land_l = smoothstep(thr - 0.014, thr + 0.014, field)

    Hp, Wp = Hl * S, Wl * S
    land = clamp01(up(land_l, Hp, Wp))
    Y, X = np.meshgrid((np.arange(Hp, dtype=np.float32) + 0.5) / S, (np.arange(Wp, dtype=np.float32) + 0.5) / S, indexing="ij")

    # ---------------- sea: morning mist -----------------------------------
    t = Y / Hl
    ocean = grad_map(t, [(0.0, "#E9F4FF"), (0.18, "#D6E9FD"), (0.5, "#C2DEFA"), (0.8, "#B4D4F5"), (1.0, "#A8CCF1")])
    # broad mist patches
    low3 = up(low, Hp, Wp)
    ocean = ocean * (0.945 + 0.115 * low3)[..., None]
    deep = smoothstep(0.50, 0.80, up(mid, Hp, Wp))
    ocean = mix(ocean, rgb("#9CC6F0"), deep * 0.34)
    # warm mist glints near the top
    topmist = np.exp(-((Y / 44.0) ** 2)) * (0.5 + 0.5 * low3)
    ocean = ocean + rgb("#FFF7EA") * (topmist * 0.20)[..., None]

    # soft white shallow halo + aqua rim around coasts
    halo = blur_arr(land, 7.0 * S)
    ocean = ocean + rgb("#FFFFFF") * (halo * 0.62)[..., None] * (1 - land)[..., None]
    halo2 = blur_arr(land, 2.4 * S)
    ocean = ocean + rgb("#DFF6FB") * (halo2 * 0.55)[..., None] * (1 - land)[..., None]

    # engraved coastal ripple rings
    rings = np.zeros((Hl, Wl), np.float32)
    prev = (land_l > 0.5).astype(np.float32)
    for k in range(1, 9):
        cur = max_filter(prev, 3)
        ring = clamp01(cur - prev)
        rings += ring * (0.55 if k <= 2 else 0.36 if k <= 4 else 0.22) * (1.0 - k / 13.0)
        prev = cur
    rings3 = up(rings, Hp, Wp)
    ocean = mix(ocean, rgb("#4E82C4"), clamp01(rings3 * 0.42) * (1 - land))

    # delicate engraved wave lines
    wav = np.sin((Y * 2.1 + 1.7 * np.sin(X * 0.06 + low3 * 5.0) + low3 * 7.0) * 1.0)
    wave_line = smoothstep(0.86, 0.99, wav) * (0.55 + 0.45 * low3)
    ocean = ocean + rgb("#FFFFFF") * (wave_line * 0.16)[..., None]
    wav2 = np.sin((Y * 1.25 - 0.8 * np.sin(X * 0.045 + 1.3) + 2.0) * 1.0)
    wave2 = smoothstep(0.90, 0.995, wav2)
    ocean = mix(ocean, rgb("#6E9DD6"), wave2 * 0.11)

    # ---------------- land: porcelain ivory with soft washes --------------
    elev = fbm(Hl, Wl, [24, 12, 6], [0.5, 0.3, 0.2], rng)
    elev_b = up(blur_arr(elev, 1.2), Hp, Wp)
    gy, gx = np.gradient(elev_b)
    lit = clamp01(0.5 - (gx * 0.55 + gy * 0.85) * 46.0)
    relief = 0.52 + 0.40 * (up(elev, Hp, Wp) - 0.5) + 0.30 * (lit - 0.5)
    land_col = grad_map(clamp01(relief), [(0.0, "#D9CFB8"), (0.28, "#E7DFCC"), (0.52, "#F1EADB"),
                                          (0.78, "#F8F3E8"), (1.0, "#FFFDF6")])

    # province / country washes (vintage pastel, like hand-coloured copperplate)
    sites = [(24, 12), (64, 42), (24, 70), (86, 22), (52, 8),
             (548, 14), (572, 50), (528, 42), (590, 20),
             (22, Hl - 24), (58, Hl - 44), (552, Hl - 26), (522, Hl - 50), (574, Hl - 12)]
    palette = [(0.60, 0.80, 0.70), (0.98, 0.72, 0.62), (0.60, 0.77, 0.95), (0.97, 0.86, 0.60),
               (0.79, 0.72, 0.92), (0.56, 0.80, 0.80), (0.99, 0.78, 0.55), (0.72, 0.85, 0.62),
               (0.62, 0.80, 0.72), (0.97, 0.74, 0.64), (0.62, 0.79, 0.94), (0.98, 0.87, 0.62),
               (0.80, 0.74, 0.92), (0.58, 0.81, 0.78)]
    ids = np.zeros((Hl, Wl), np.int16)
    best = np.full((Hl, Wl), 1e9, np.float32)
    for i, (sx, sy) in enumerate(sites):
        d = (xx - sx) ** 2 + (yy - sy) ** 2 + 0.10 * (low - 0.5) * 800
        m = d < best
        best = np.where(m, d, best)
        ids = np.where(m, i, ids).astype(np.int16)
    bd = np.zeros((Hl, Wl), np.float32)
    bd[:, 1:] = np.maximum(bd[:, 1:], (ids[:, 1:] != ids[:, :-1]).astype(np.float32))
    bd[1:, :] = np.maximum(bd[1:, :], (ids[1:, :] != ids[:-1, :]).astype(np.float32))
    bd3 = smoothstep(0.10, 0.55, up(blur_arr(bd, 0.55), Hp, Wp))
    tint_tab = np.array(palette, np.float32)[ids]
    tint = np.stack([up(tint_tab[..., c], Hp, Wp) for c in range(3)], -1)
    land_col = land_col * (0.56 + 0.50 * tint) * (0.955 + 0.07 * low3)[..., None]

    # rivers
    rm = Mask(Wp, Hp)
    fb = blur_arr(field.astype(np.float32), 2.0)
    fy_, fx_ = np.gradient(fb)
    for (sx, sy, steps) in [(36, 16, 120), (566, 18, 130), (556, 56, 80), (12, 54, 90)]:
        px_, py_ = float(sx), float(sy)
        pts = []
        for _ in range(steps):
            ix, iy = int(px_), int(py_)
            if ix < 1 or iy < 1 or ix >= Wl - 1 or iy >= Hl - 1:
                break
            pts.append((px_ * S, py_ * S))
            px_ -= fx_[iy, ix] * 24.0; py_ -= fy_[iy, ix] * 24.0
            px_ += 0.32 * math.sin(py_ * 0.33 + sx)
            if fb[iy, ix] < thr + 0.02:
                break
        if len(pts) > 6:
            rm.line(pts, width=max(1, int(0.9 * S)), v=255)
    river = rm.arr(blur=0.7) * land

    # ---------------- compose ---------------------------------------------
    canvas = ocean * (1 - land[..., None]) + land_col * land[..., None]
    canvas = mix(canvas, rgb("#3E6DB0"), bd3 * 0.42 * land)
    canvas = mix(canvas, rgb("#3D7BC6"), clamp01(river) * 0.68)

    er = (land_l > 0.5).astype(np.float32)
    k3 = np.asarray(Image.fromarray((er * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(3)), np.float32) / 255
    k5 = np.asarray(Image.fromarray((k3 * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(3)), np.float32) / 255
    ink = up(clamp01(er - k3), Hp, Wp)
    hl = up(clamp01(k3 - k5), Hp, Wp)
    ink = smoothstep(0.12, 0.70, blur_arr(ink, 0.45))
    hl = smoothstep(0.12, 0.70, blur_arr(hl, 0.45))
    canvas = mix(canvas, rgb("#FFFFFF"), hl * 0.72)
    canvas = mix(canvas, rgb("#1B407C"), clamp01(ink) * 0.86)

    grain = blur_arr(rng.normal(0, 1, (Hp, Wp)).astype(np.float32), 0.55)
    canvas *= (1 + 0.026 * grain)[..., None]
    paper = blur_arr(rng.normal(0, 1, (Hp, Wp)).astype(np.float32), 6.0)
    canvas *= (1 + 0.035 * paper)[..., None]
    canvas = clamp01(canvas)
    info = dict(land=land, field=field, elev=elev, xx=xx, yy=yy, land_l=land_l)
    return canvas, info


# --------------------------------------------------------------------------
# terrain glyphs (cobalt ink hills + sage woods) in absolute logical page coords
# --------------------------------------------------------------------------
def _subpix_poly(canvas, pts, color, alpha, op="normal"):
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    H, Wd = canvas.shape[:2]
    x0 = max(0, int(math.floor(min(xs))) - 2); x1 = min(Wd, int(math.ceil(max(xs))) + 3)
    y0 = max(0, int(math.floor(min(ys))) - 2); y1 = min(H, int(math.ceil(max(ys))) + 3)
    if x1 <= x0 or y1 <= y0:
        return
    k = 3
    im = Image.new("L", ((x1 - x0) * k, (y1 - y0) * k), 0)
    ImageDraw.Draw(im).polygon([((px - x0) * k, (py - y0) * k) for px, py in pts], fill=255)
    m = np.asarray(im.resize((x1 - x0, y1 - y0), Image.LANCZOS), dtype=np.float32) / 255.0
    reg = canvas[y0:y1, x0:x1]
    a = (m * alpha)[..., None]
    if op == "normal":
        reg[:] = reg * (1 - a) + np.asarray(color, np.float32) * a
    else:
        reg[:] = clamp01(reg + np.asarray(color, np.float32) * a)


def draw_poly(canvas, pts_px, color, alpha, op="normal"):
    _subpix_poly(canvas, pts_px, color, alpha, op)


def draw_disc(canvas, cx, cy, r, color, alpha, op="normal"):
    _subpix_poly(canvas, [(cx + r * math.cos(a), cy + r * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 16, endpoint=False)],
                 color, alpha, op)


def draw_land_glyphs(canvas: np.ndarray, info: dict, ox: float, oy: float, seed: int = 9):
    """Draw little hills, woods and towns.  ox, oy = logical page offset of the map canvas."""
    elev = info["elev"]
    land_l = info["land_l"]
    Hl, Wl = land_l.shape
    rng = np.random.default_rng(seed)

    def is_land(lx, ly):
        ix, iy = int(lx), int(ly)
        return 0 <= ix < Wl and 0 <= iy < Hl and land_l[iy, ix] > 0.62

    chains = [
        [(28 + t * 1.05, 18 + 6.0 * math.sin(t * 0.5) + t * 0.10) for t in range(0, 24)],
        [(540 + t * 1.0, 20 + 4.5 * math.sin(t * 0.48 + 1.0) - t * 0.08) for t in range(0, 24)],
        [(12 + t * 1.15, 62 + 3.5 * math.sin(t * 0.6)) for t in range(0, 18)],
    ]
    ink = rgb("#2C5596")
    for chain in chains:
        for lx, ly in chain:
            lx += rng.uniform(-2.0, 2.0); ly += rng.uniform(-1.6, 1.6)
            if not (is_land(lx, ly) and is_land(lx - 3, ly + 2.2) and is_land(lx + 3, ly + 2.2)):
                continue
            h = rng.uniform(4.0, 5.8); w = h * rng.uniform(0.9, 1.2)
            x, y = (lx + ox) * S, (ly + oy) * S
            draw_poly(canvas, [(x - w * S, y + 1.0 * S), (x, y - h * S), (x + w * S, y + 1.0 * S)], ink, 0.20)
            # cobalt outline slopes
            draw_poly(canvas, [(x - w * S, y + 1.0 * S), (x, y - h * S), (x - w * 0.10 * S, y + 1.0 * S)], ink, 0.55)
            draw_poly(canvas, [(x, y - h * S), (x + w * S, y + 1.0 * S), (x + w * 0.12 * S, y + 1.0 * S)], ink, 0.38)
            # porcelain-white snow cap
            # snow cap (x,y are already full-res pixels; the earlier version scaled y twice)
            draw_poly(canvas, [(x - w * 0.26 * S, y - h * 0.68 * S), (x, y - h * S), (x + w * 0.20 * S, y - h * 0.70 * S),
                               (x + w * 0.04 * S, y - h * 0.60 * S), (x - w * 0.08 * S, y - h * 0.66 * S)], rgb("#FFFFFF"), 0.92)
    # woods: sage clusters
    for _ in range(230):
        lx = rng.uniform(0, Wl); ly = rng.uniform(0, Hl)
        if not is_land(lx, ly):
            continue
        if elev[int(ly), int(lx)] < 0.47 or rng.random() < 0.42:
            continue
        r = rng.uniform(1.1, 2.1)
        x, y = (lx + ox) * S, (ly + oy) * S
        draw_disc(canvas, x, y, r * S, rgb("#6C9C8A"), 0.40)
        draw_disc(canvas, x - r * 0.3 * S, y - r * 0.35 * S, r * 0.55 * S, rgb("#DDF0E6"), 0.55)
    # towns: tiny coral / cobalt marks
    for (lx, ly) in [(34, 26), (64, 52), (94, 24), (552, 28), (576, 52), (520, 46)]:
        if not is_land(lx, ly):
            continue
        x, y = (lx + ox) * S, (ly + oy) * S
        draw_disc(canvas, x, y, 2.0 * S, rgb("#FFFFFF"), 0.95)
        draw_disc(canvas, x, y, 1.35 * S, rgb("#D95B4B"), 0.95)
        draw_disc(canvas, x - 0.3 * S, y - 0.3 * S, 0.5 * S, rgb("#FFFFFF"), 0.9)


# --------------------------------------------------------------------------
# rhumb lines (cobalt)
# --------------------------------------------------------------------------
def draw_rhumb_light(canvas: np.ndarray, centers, H: int, clip_y1: float = None, alpha: float = 0.20, land=None, color="#2F63AE"):
    Hp, Wp = canvas.shape[:2]
    Wl, Hl = Wp / S, Hp / S
    m = Mask(Wp, Hp)
    for ci, (cx, cy, n, _) in enumerate(centers):
        for k in range(n):
            ang = (2 * math.pi * k) / n + (0.13 if ci == 0 else 0.07)
            dx, dy = math.cos(ang), math.sin(ang)
            ts = []
            for bound, p, d in ((0, cx, dx), (Wl, cx, dx), (0, cy, dy), (Hl, cy, dy)):
                if abs(d) > 1e-6:
                    t = (bound - p) / d
                    if t > 0:
                        ts.append(t)
            if not ts:
                continue
            L = min(ts)
            if clip_y1 is not None and dy > 1e-6:
                L = min(L, (clip_y1 - cy) / dy)
            if L <= 0:
                continue
            x2, y2 = cx + dx * L, cy + dy * L
            major = (k % max(1, n // 8) == 0)
            m.line([(cx * S, cy * S), (x2 * S, y2 * S)], width=int(1.0 * S) if major else max(1, int(0.45 * S)),
                   v=255 if major else 150)
        m.ring(cx * S, cy * S, 48 * S, max(1, int(0.5 * S)), v=110)
        m.ring(cx * S, cy * S, 82 * S, max(1, int(0.45 * S)), v=80)
    arr = m.arr(blur=0.7)
    ys = (np.arange(Hp, dtype=np.float32) + 0.5) / S
    fade = np.ones_like(ys)
    if clip_y1 is not None:
        fade = 1.0 - smoothstep(clip_y1, clip_y1 + 6, ys)
    dim = (1.0 - 0.45 * land) if land is not None else 1.0
    a = clamp01(arr * fade[:, None] * dim * alpha)[..., None]
    c = rgb(color)
    canvas[:] = canvas * (1 - a) + c * a
    return canvas


# --------------------------------------------------------------------------
# compass rose — porcelain / cobalt / champagne
# --------------------------------------------------------------------------
def draw_compass_light(canvas: np.ndarray, cx: float, cy: float, r: float, alpha: float = 1.0):
    R = r + 10
    reg = Region(cx - R, cy - R, 2 * R, 2 * R)
    c = R * S

    def pt(dx, dy):
        return (c + dx * S, c + dy * S)

    def mk_tri(m, pts_log, v=255):
        m.poly([pt(x, y) for x, y in pts_log], v=v)

    # soft shadow + white glass disc
    sm = Mask(reg.wp, reg.hp); sm.circle(c + 0.8 * S, c + 1.6 * S, r * 0.99 * S)
    sh = blur_arr(sm.arr(blur=0.1), 1.6 * S)
    reg.blend(rgb("#1E4788"), sh * 0.24 * alpha, "normal")
    dm = Mask(reg.wp, reg.hp); dm.circle(c, c, (r - 0.6) * S)
    mdisc = dm.arr(blur=0.6)
    X, Y = reg.grid()
    ty = clamp01((Y - (cy - r)) / (2 * r))
    disc_col = grad_map(ty, [(0.0, "#FFFFFF"), (0.45, "#F2F8FF"), (1.0, "#D9EAFE")])
    reg.blend(disc_col, mdisc * 0.86 * alpha, "normal")

    # rings & ticks
    ringm = Mask(reg.wp, reg.hp)
    ringm.ring(c, c, r * S, 1.15 * S)
    ringm.ring(c, c, r * 0.845 * S, 0.5 * S)
    ringm.ring(c, c, r * 0.40 * S, 0.45 * S)
    reg.blend(rgb("#B99052"), ringm.arr(blur=0.5) * 0.95 * alpha, "normal")
    # thin inner cobalt ring
    ring2 = Mask(reg.wp, reg.hp); ring2.ring(c, c, r * 0.905 * S, 0.5 * S)
    reg.blend(rgb("#2B5FD9"), ring2.arr(blur=0.45) * 0.55 * alpha, "normal")
    tk = Mask(reg.wp, reg.hp)
    for k in range(48):
        ang = 2 * math.pi * k / 48
        long_ = (k % 6 == 0)
        r1 = (r * 0.845 + 0.7) if long_ else (r * 0.905 if k % 2 == 0 else r * 0.925)
        r2 = r - 1.2
        tk.line([pt(math.cos(ang) * r1, math.sin(ang) * r1), pt(math.cos(ang) * r2, math.sin(ang) * r2)],
                width=int((0.8 if long_ else 0.5) * S), v=235 if long_ else 150)
    reg.blend(rgb("#2758AC"), tk.arr(blur=0.45) * 0.80 * alpha, "normal")

    def star_point(angle, length, width, light_col, dark_col, outline="#173A7A", strength=1.0):
        ax, ay = math.sin(angle), -math.cos(angle)
        px_, py_ = math.cos(angle), math.sin(angle)
        tip = (ax * length, ay * length)
        bl = (-px_ * width, -py_ * width)
        br = (px_ * width, py_ * width)
        base = (-ax * length * 0.13, -ay * length * 0.13)
        mid = (ax * length * 0.10, ay * length * 0.10)
        lm = Mask(reg.wp, reg.hp); mk_tri(lm, [base, bl, tip, mid]); lma = lm.arr(blur=0.45)
        rm = Mask(reg.wp, reg.hp); mk_tri(rm, [tip, br, base, mid]); rma = rm.arr(blur=0.45)
        om = Mask(reg.wp, reg.hp); mk_tri(om, [bl, tip, br, base])
        outline_m = dilate(om.arr(blur=0.4), 0.55)
        reg.blend(rgb(outline), outline_m * 0.82 * alpha, "normal")
        reg.blend(rgb(dark_col), rma * strength * alpha, "normal")
        reg.blend(rgb(light_col), lma * strength * alpha, "normal")
        ridge = Mask(reg.wp, reg.hp); ridge.line([pt(*base), pt(*tip)], width=max(1, int(0.45 * S)), v=255)
        reg.blend(rgb("#FFFFFF"), ridge.arr(blur=0.4) * 0.7 * strength * alpha, "normal")

    # minor (powder blue), ordinal (champagne gold), cardinal (cobalt)
    for k in range(8):
        star_point(math.pi / 4 + k * math.pi / 4, r * 0.46, r * 0.075, "#DCEEFF", "#7FA9E0", "#1E4A8C", 0.96)
    for k in range(4):
        star_point(math.pi / 4 + k * math.pi / 2, r * 0.72, r * 0.115, "#FFFDF2", "#B99052", "#6E5228", 0.98)
    for k in range(4):
        star_point(k * math.pi / 2, r * 0.935, r * 0.150, "#8FBBFF", "#1E49B8", "#102F70", 1.0)
    # extra bright ridge on north point: thin white left edge overlay
    nm = Mask(reg.wp, reg.hp); mk_tri(nm, [(0, -r * 0.13), (-r * 0.15, r * 0.02), (0, -r * 0.935), (0, -r * 0.10)])
    reg.blend(rgb("#CFE4FF"), nm.arr(blur=0.5) * 0.55 * alpha, "normal")

    # central boss: champagne gold ring + sapphire dot
    bm = Mask(reg.wp, reg.hp); bm.circle(c, c, r * 0.155 * S)
    bma = bm.arr(blur=0.5)
    reg.blend(rgb("#173A78"), dilate(bma, 0.6) * 0.9 * alpha, "normal")
    gy = clamp01((Y - (cy - r * 0.155)) / (r * 0.31))
    gcol = grad_map(gy, [(0, "#FFF6D8"), (0.3, "#F2D596"), (0.62, "#C79A58"), (1, "#8C642E")])
    reg.blend(gcol, bma * alpha, "normal")
    b2 = Mask(reg.wp, reg.hp); b2.circle(c, c, r * 0.092 * S)
    reg.blend(rgb("#1E49B8"), b2.arr(blur=0.45) * alpha, "normal")
    hl = Mask(reg.wp, reg.hp); hl.circle(c - r * 0.03 * S, c - r * 0.035 * S, r * 0.028 * S)
    reg.blend(rgb("#FFFFFF"), hl.arr(blur=0.5) * 0.95 * alpha, "normal")

    # north fleur diamond (coral)
    nm2 = Mask(reg.wp, reg.hp); mk_tri(nm2, [(0, -r - 6.0), (2.3, -r - 2.0), (0, -r - 0.2), (-2.3, -r - 2.0)])
    reg.blend(rgb("#FFFFFF"), dilate(nm2.arr(blur=0.4), 0.6) * 0.9 * alpha, "normal")
    reg.blend(rgb("#D95B4B"), nm2.arr(blur=0.4) * alpha, "normal")
    reg.composite(canvas)


# --------------------------------------------------------------------------
# caravel — ivory sails, cobalt hull, coral pennant
# --------------------------------------------------------------------------
def draw_caravel_light(canvas: np.ndarray, x: float, y: float, scale: float = 1.0, alpha: float = 1.0):
    R = 30 * scale
    reg = Region(x - R, y - R, 2 * R, 2 * R)
    ox = R * S; oy = R * S

    def P(px, py):
        return (ox + px * scale * S, oy + py * scale * S)

    def mask_of(fn, blur=0.55):
        m = Mask(reg.wp, reg.hp); fn(m); return m.arr(blur=blur)

    def layered(fn, col, a=1.0, blur=0.55, dil=0.0, op="normal"):
        m = mask_of(fn, blur)
        if dil > 0:
            m = dilate(m, dil)
        reg.blend(rgb(col), m * a * alpha, op)
        return m

    def sp(m, pts):
        m.poly([P(px, py) for px, py in pts])

    # shadow on the sea
    reg.blend(rgb("#1E4A8C"), mask_of(lambda m: sp(m, [(-17, 3), (17, 2), (11, 6.5), (-10, 6.5)]), 1.5) * 0.30 * alpha, "normal")

    # ---- sails (ivory with soft blue shade panel) ----
    layered(lambda m: sp(m, [(-21, -13), (-9, -21), (-6, -9), (-16, -8)]), "#B7CDE8", 0.95)   # mizzen shade
    layered(lambda m: sp(m, [(-19.5, -13), (-10, -19.5), (-8.5, -10), (-16, -9.5)]), "#F4F8FE", 1.0)
    layered(lambda m: sp(m, [(1, -23), (15, -22), (17, -10), (12, -7.5), (2, -8)]), "#C4D9F1", 0.96)  # main shade
    layered(lambda m: sp(m, [(2, -22.5), (11, -21.8), (12.5, -9.6), (3, -9.6), (5.5, -16)]), "#FFFFFF", 1.0)
    layered(lambda m: sp(m, [(3, -35), (13, -34), (14.5, -25.5), (4, -25.5)]), "#D7E6F8", 0.96)
    layered(lambda m: sp(m, [(4, -34.4), (10, -33.8), (11, -26.4), (4.8, -26.4)]), "#FFFFFF", 1.0)
    layered(lambda m: sp(m, [(15, -26), (24, -25), (25.5, -12), (16, -11)]), "#C4D9F1", 0.96)
    layered(lambda m: sp(m, [(16, -25.4), (21.5, -24.6), (22.5, -12.8), (16.5, -12.2)]), "#FFFFFF", 1.0)
    # sail seams
    def seams(m):
        for x0, y0, x1, y1 in [(7, -22, 8.5, -9), (11, -21.5, 12.5, -9), (7.5, -34, 8.5, -26.5), (19, -24.5, 20, -12.5)]:
            m.line([P(x0, y0), P(x1, y1)], width=max(1, int(0.5 * scale * S)), v=200)
    reg.blend(rgb("#6E93C4"), mask_of(seams) * 0.62 * alpha, "normal")

    # ---- hull: cobalt with champagne gunwale ----
    hull = [(-20, -8), (-17, -0.5), (-8, 3.2), (6, 3.4), (15, 1.2), (22, -6), (15, -3.4), (5, -2.2), (-9, -2.6), (-15, -5.2)]
    layered(lambda m: sp(m, hull), "#173C7C", 0.97, blur=0.5)
    hull_in = [(-18.4, -6.2), (-15.6, -1.4), (-7.6, 1.8), (6, 2.0), (14, 0.1), (19.6, -4.8), (14, -2.4), (5, -1.2), (-9, -1.6), (-14.6, -4.0)]
    layered(lambda m: sp(m, hull_in), "#2E62C2", 0.98, blur=0.5)
    deck = [(-16, -5.6), (-9, -3.4), (5, -3.0), (14, -3.6), (16.5, -4.6), (14, -2.4), (5, -1.4), (-9, -1.8), (-14.6, -4.0)]
    layered(lambda m: sp(m, deck), "#E9C98F", 0.98, blur=0.5)
    layered(lambda m: sp(m, [(-20, -8), (-18.5, -12.5), (-11.5, -11.5), (-10, -7.4)]), "#122E64", 0.96, blur=0.5)
    layered(lambda m: sp(m, [(-19, -9), (-17.8, -11.8), (-12.3, -11.0), (-11.3, -8.4)]), "#3F76D2", 0.96, blur=0.5)
    layered(lambda m: m.line([P(19, -5), P(28, -10.5)], width=max(1, int(1.0 * scale * S))), "#254C8E", 0.96)

    # ---- masts & rigging ----
    def masts(m):
        lw = max(1, int(1.05 * scale * S)); lw2 = max(1, int(0.7 * scale * S))
        m.line([P(8, -5), P(8, -40)], width=lw)
        m.line([P(20, -2), P(20, -32)], width=lw)
        m.line([P(-11, -5), P(-11, -25)], width=lw)
        m.line([P(1.5, -23), P(15.5, -22)], width=lw2)
        m.line([P(2.8, -35.2), P(13.2, -34.4)], width=lw2)
        m.line([P(15, -26), P(25, -25.4)], width=lw2)
        m.line([P(-21.5, -13.2), P(-8, -21.8)], width=lw2)
    reg.blend(rgb("#274A82"), mask_of(masts) * alpha, "normal")

    def rigging(m):
        lw = max(1, int(0.42 * scale * S))
        for a, b in [((8, -40), (28, -10.5)), ((20, -32), (28, -10.5)), ((8, -39), (-20, -8.4)),
                     ((20, -32), (8, -38.5)), ((8, -23), (-9, -6.2)), ((20, -11.5), (16, -3.6))]:
            m.line([P(*a), P(*b)], width=lw, v=190)
    reg.blend(rgb("#5D85BE"), mask_of(rigging) * 0.6 * alpha, "normal")

    # pennants: coral at main mast, champagne at fore
    layered(lambda m: sp(m, [(8, -40), (16.5, -38.2), (10, -36.4), (8, -36.8)]), "#D95B4B", 0.98, blur=0.45)
    layered(lambda m: sp(m, [(23, -33), (29, -31.4), (23, -30.2)]), "#D9B36B", 0.95, blur=0.45)
    # porthole glints
    def ports(m):
        for (px_, py_) in [(-16.6, -9.4), (-14.0, -8.8), (-1, -0.2), (3, 0.0), (10, 0.0)]:
            m.ellipse(*P(px_, py_), 0.95 * scale * S, 0.7 * scale * S)
    reg.blend(rgb("#FFF3C8"), mask_of(ports) * 0.95 * alpha, "normal")
    # wake in white
    def wake(m):
        lw = max(1, int(0.7 * scale * S))
        for (x0, y0, x1, y1) in [(-25, 3.8, -16, 4.2), (-28, 6.4, -14, 7.0), (16, 4.2, 25, 5.0), (20, 6.8, 31, 7.8),
                                 (-18, 8.6, -5, 9.0), (4, 8.8, 17, 9.1)]:
            m.line([P(x0, y0), P(x1, y1)], width=lw, v=200)
    reg.blend(rgb("#FFFFFF"), mask_of(wake) * 0.72 * alpha, "normal")
    reg.composite(canvas)


def draw_dashed_route(canvas: np.ndarray, pts, color="#2B5FD9", alpha=0.55, dash=3.2, gap=2.6, width=0.9):
    Hp, Wp = canvas.shape[:2]
    m = Mask(Wp, Hp)
    samples = []
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]; x1, y1 = pts[i + 1]
        n = max(2, int(math.hypot(x1 - x0, y1 - y0) * 2))
        for j in range(n):
            t = j / n
            samples.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    samples.append(pts[-1])
    acc = 0.0; prev = samples[0]; on = True
    for p in samples[1:]:
        acc += math.hypot(p[0] - prev[0], p[1] - prev[1])
        if on:
            m.line([(prev[0] * S, prev[1] * S), (p[0] * S, p[1] * S)], width=max(1, int(width * S)), v=230)
        if acc > (dash if on else gap):
            acc = 0.0; on = not on
        prev = p
    arr = m.arr(blur=0.5)
    c = rgb(color)
    canvas[:] = canvas * (1 - arr[..., None] * alpha) + c * arr[..., None] * alpha


def draw_sparkle_light(canvas: np.ndarray, x: float, y: float, r: float, color="#FFFFFF", alpha=0.9, glow="#8FB8FF"):
    R = r * 2.8 + 2
    reg = Region(x - R, y - R, 2 * R, 2 * R)
    lx, ly = reg.lx(x), reg.ly(y)
    mk = Mask(reg.wp, reg.hp)
    mk.poly(star_pts(lx, ly, r * S, r * S * 0.16, 4, 0))
    mk.circle(lx, ly, r * S * 0.30)
    m = mk.arr(blur=0.55)
    g = blur_arr(m, 1.5 * S)
    reg.blend(rgb(glow), clamp01(g * 1.8) * alpha * 0.5, "screen")
    reg.blend(rgb(color), clamp01(m * 1.2) * alpha, "normal")
    reg.composite(canvas)


# ==========================================================================
# full-page porcelain sea chart (compact revision: the map is the page)
# ==========================================================================
def build_page_map(Wl: int, Hl: int, seed: int = 20261224):
    """Morning-mist chart designed to sit beneath the whole compact page.

    Land hugs the corners and outer margins; open sea with rhumb lines, islands
    and the caravel fills the top band so the map reads as a continuous sheet.
    """
    rng = np.random.default_rng(seed)
    low = fbm(Hl, Wl, [150, 74, 36, 17], [0.46, 0.26, 0.17, 0.11], rng)
    fine = fbm(Hl, Wl, [8, 4, 2], [0.55, 0.3, 0.15], rng)
    mid = fbm(Hl, Wl, [58, 28, 14], [0.5, 0.3, 0.2], rng)
    yy, xx = np.mgrid[0:Hl, 0:Wl].astype(np.float32)

    blobs = [
        # top-left continent + left margin coast strands
        (-36, -24, 152, 56, 1.08), (4, 36, 56, 40, 1.02), (-18, 92, 36, 46, 0.96),
        (-8, 200, 40, 62, 0.97), (-10, 384, 36, 52, 0.95),
        # top-right continent + right margin coast strands
        (650, -24, 152, 58, 1.08), (620, 30, 52, 38, 1.02), (634, 84, 34, 44, 0.96),
        (622, 158, 42, 60, 0.97), (620, 322, 38, 54, 0.95),
        # bottom corners
        (-18, Hl - 2, 58, 38, 1.00), (632, Hl - 6, 58, 38, 1.00),
        # islands (top band + margins + faint ghosts behind tiles)
        (152, 34, 12.0, 6.4, 0.84), (486, 30, 13.0, 6.6, 0.84), (104, 182, 10, 6.0, 0.80),
        (474, 212, 9.0, 5.2, 0.78), (586, 304, 8.0, 4.8, 0.80), (29, 314, 8.4, 4.8, 0.80),
        (566, 458, 8.6, 4.6, 0.80), (82, 459, 9.6, 4.8, 0.80), (388, 255, 7.0, 4.0, 0.76),
    ]
    bias = np.zeros((Hl, Wl), np.float32)
    for cx, cy, rx, ry, amp in blobs:
        b = amp * np.exp(-(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2) * 1.12)
        bias = np.maximum(bias, b)
    field = bias + 0.86 * (low - 0.5) + 0.20 * (fine - 0.5)
    thr = 0.425
    land_l = smoothstep(thr - 0.014, thr + 0.014, field)

    Hp, Wp = Hl * S, Wl * S
    land = clamp01(up(land_l, Hp, Wp))
    Y, X = np.meshgrid((np.arange(Hp, dtype=np.float32) + 0.5) / S, (np.arange(Wp, dtype=np.float32) + 0.5) / S, indexing="ij")

    # ---- sea: airy porcelain-mist gradient --------------------------------
    t = Y / Hl
    ocean = grad_map(t, [(0.0, "#EAF4FF"), (0.16, "#DCECFF"), (0.42, "#CBE4FC"), (0.72, "#BEDDF9"), (1.0, "#B2D5F6")])
    low3 = up(low, Hp, Wp)
    ocean = ocean * (0.95 + 0.105 * low3)[..., None]
    deep = smoothstep(0.50, 0.80, up(mid, Hp, Wp))
    ocean = mix(ocean, rgb("#A2CAF2"), deep * 0.32)
    topmist = np.exp(-((Y / 42.0) ** 2)) * (0.5 + 0.5 * low3)
    ocean = ocean + rgb("#FFF8EC") * (topmist * 0.22)[..., None]
    # soft mist pools in margins / bottom
    pool = np.exp(-(((X - 560) / 90) ** 2 + ((Y - 430) / 46) ** 2)) + np.exp(-(((X - 60) / 80) ** 2 + ((Y - 456) / 34) ** 2))
    ocean = ocean + rgb("#FFFFFF") * (clamp01(pool) * 0.26)[..., None]

    halo = blur_arr(land, 6.5 * S)
    ocean = ocean + rgb("#FFFFFF") * (halo * 0.62)[..., None] * (1 - land)[..., None]
    halo2 = blur_arr(land, 2.3 * S)
    ocean = ocean + rgb("#E3F7FC") * (halo2 * 0.55)[..., None] * (1 - land)[..., None]

    rings = np.zeros((Hl, Wl), np.float32)
    prev = (land_l > 0.5).astype(np.float32)
    for k in range(1, 10):
        cur = max_filter(prev, 3)
        ring = clamp01(cur - prev)
        rings += ring * (0.52 if k <= 2 else 0.34 if k <= 4 else 0.20) * (1.0 - k / 14.0)
        prev = cur
    rings3 = up(rings, Hp, Wp)
    ocean = mix(ocean, rgb("#4E82C4"), clamp01(rings3 * 0.42) * (1 - land))

    # engraved wave lines
    wav = np.sin((Y * 2.0 + 1.7 * np.sin(X * 0.055 + low3 * 5.0) + low3 * 7.0))
    wave_line = smoothstep(0.86, 0.99, wav) * (0.50 + 0.50 * low3)
    ocean = ocean + rgb("#FFFFFF") * (wave_line * 0.15)[..., None]
    wav2 = np.sin((Y * 1.27 - 0.8 * np.sin(X * 0.04 + 1.3) + 2.0))
    ocean = mix(ocean, rgb("#6E9DD6"), smoothstep(0.90, 0.995, wav2) * 0.11)

    # ---- land: porcelain ivory + pastel washes ----------------------------
    elev = fbm(Hl, Wl, [24, 12, 6], [0.5, 0.3, 0.2], rng)
    elev_b = up(blur_arr(elev, 1.2), Hp, Wp)
    gy, gx = np.gradient(elev_b)
    lit = clamp01(0.5 - (gx * 0.55 + gy * 0.85) * 46.0)
    relief = 0.52 + 0.40 * (up(elev, Hp, Wp) - 0.5) + 0.30 * (lit - 0.5)
    land_col = grad_map(clamp01(relief), [(0.0, "#D9CFB8"), (0.28, "#E7DFCC"), (0.52, "#F1EADB"),
                                          (0.78, "#F8F3E8"), (1.0, "#FFFDF6")])

    sites = [(-10, 6), (34, 20), (60, 44), (10, 52), (30, 82), (6, 120), (16, 190), (2, 232), (22, 380), (8, 410),
             (624, 8), (588, 22), (566, 46), (606, 60), (582, 84), (620, 110), (606, 160), (632, 210), (618, 320), (604, 352),
             (12, Hl - 10), (44, Hl - 16), (602, Hl - 10), (570, Hl - 14), (148, 32), (486, 28)]
    palette = [(0.60, 0.80, 0.70), (0.98, 0.72, 0.62), (0.60, 0.77, 0.95), (0.97, 0.86, 0.60),
               (0.79, 0.72, 0.92), (0.56, 0.80, 0.80), (0.99, 0.78, 0.55), (0.72, 0.85, 0.62),
               (0.62, 0.80, 0.72), (0.97, 0.74, 0.64), (0.62, 0.79, 0.94), (0.98, 0.87, 0.62),
               (0.80, 0.74, 0.92), (0.58, 0.81, 0.78)]
    ids = np.zeros((Hl, Wl), np.int16)
    best = np.full((Hl, Wl), 1e9, np.float32)
    for i, (sx, sy) in enumerate(sites):
        d = (xx - sx) ** 2 + (yy - sy) ** 2 + 0.10 * (low - 0.5) * 900
        m = d < best
        best = np.where(m, d, best)
        ids = np.where(m, i, ids).astype(np.int16)
    ids = np.clip(ids, 0, len(palette) - 1)
    bd = np.zeros((Hl, Wl), np.float32)
    bd[:, 1:] = np.maximum(bd[:, 1:], (ids[:, 1:] != ids[:, :-1]).astype(np.float32))
    bd[1:, :] = np.maximum(bd[1:, :], (ids[1:, :] != ids[:-1, :]).astype(np.float32))
    bd3 = smoothstep(0.10, 0.55, up(blur_arr(bd, 0.55), Hp, Wp))
    tint_tab = np.array(palette, np.float32)[ids]
    tint = np.stack([up(tint_tab[..., c], Hp, Wp) for c in range(3)], -1)
    land_col = land_col * (0.56 + 0.50 * tint) * (0.955 + 0.07 * low3)[..., None]

    # rivers from inland blobs to the sea
    rm = Mask(Wp, Hp)
    fb = blur_arr(field.astype(np.float32), 2.0)
    fy_, fx_ = np.gradient(fb)
    for (sx, sy, steps) in [(26, 18, 120), (590, 20, 130), (6, 66, 80), (608, 70, 80)]:
        px_, py_ = float(sx), float(sy)
        pts = []
        for _ in range(steps):
            ix, iy = int(px_), int(py_)
            if ix < 1 or iy < 1 or ix >= Wl - 1 or iy >= Hl - 1:
                break
            pts.append((px_ * S, py_ * S))
            px_ -= fx_[iy, ix] * 24.0; py_ -= fy_[iy, ix] * 24.0
            px_ += 0.32 * math.sin(py_ * 0.33 + sx)
            if fb[iy, ix] < thr + 0.02:
                break
        if len(pts) > 6:
            rm.line(pts, width=max(1, int(0.9 * S)), v=255)
    river = rm.arr(blur=0.7) * land

    canvas = ocean * (1 - land[..., None]) + land_col * land[..., None]
    canvas = mix(canvas, rgb("#3E6DB0"), bd3 * 0.42 * land)
    canvas = mix(canvas, rgb("#3D7BC6"), clamp01(river) * 0.68)

    er = (land_l > 0.5).astype(np.float32)
    k3 = np.asarray(Image.fromarray((er * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(3)), np.float32) / 255
    k5 = np.asarray(Image.fromarray((k3 * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(3)), np.float32) / 255
    ink = smoothstep(0.12, 0.70, blur_arr(up(clamp01(er - k3), Hp, Wp), 0.45))
    hl = smoothstep(0.12, 0.70, blur_arr(up(clamp01(k3 - k5), Hp, Wp), 0.45))
    canvas = mix(canvas, rgb("#FFFFFF"), hl * 0.72)
    canvas = mix(canvas, rgb("#1B407C"), clamp01(ink) * 0.86)

    grain = blur_arr(rng.normal(0, 1, (Hp, Wp)).astype(np.float32), 0.55)
    canvas *= (1 + 0.024 * grain)[..., None]
    paper = blur_arr(rng.normal(0, 1, (Hp, Wp)).astype(np.float32), 6.0)
    canvas *= (1 + 0.032 * paper)[..., None]
    canvas = clamp01(canvas)
    info = dict(land=land, field=field, elev=elev, xx=xx, yy=yy, land_l=land_l)
    return canvas, info


def draw_page_glyphs(canvas: np.ndarray, info: dict, Wl: int, Hl: int, seed: int = 19):
    """Cobalt ink hills / sage woods / coral towns for the full-page chart (top corners & margins)."""
    elev = info["elev"]; land_l = info["land_l"]
    rng = np.random.default_rng(seed)

    def is_land(lx, ly):
        ix, iy = int(lx), int(ly)
        return 0 <= ix < Wl and 0 <= iy < Hl and land_l[iy, ix] > 0.62

    chains = [
        [(12 + t * 0.92, 24 + 4.4 * math.sin(t * 0.52) + t * 0.06) for t in range(0, 22)],
        [(8 + t * 0.85, 40 + 2.6 * math.sin(t * 0.6 + 1.0)) for t in range(0, 16)],
        [(574 + t * 0.92, 24 + 3.8 * math.sin(t * 0.5 + 1.0) - t * 0.04) for t in range(0, 22)],
        [(586 + t * 0.8, 40 + 2.4 * math.sin(t * 0.65)) for t in range(0, 14)],
        [(10 + t * 0.9, Hl - 16 + 2.4 * math.sin(t * 0.55)) for t in range(0, 12)],
        [(590 + t * 0.9, Hl - 16 + 2.2 * math.sin(t * 0.6)) for t in range(0, 12)],
    ]
    ink = rgb("#2C5596")
    for chain in chains:
        for lx, ly in chain:
            lx += rng.uniform(-1.9, 1.9); ly += rng.uniform(-1.4, 1.4)
            if not (is_land(lx, ly) and is_land(lx - 2.8, ly + 2.0) and is_land(lx + 2.8, ly + 2.0)):
                continue
            h = rng.uniform(3.3, 4.9); w = h * rng.uniform(0.9, 1.2)
            x, y = lx * S, ly * S
            draw_poly(canvas, [(x - w * S, y + 1.0 * S), (x, y - h * S), (x + w * S, y + 1.0 * S)], ink, 0.20)
            draw_poly(canvas, [(x - w * S, y + 1.0 * S), (x, y - h * S), (x - w * 0.10 * S, y + 1.0 * S)], ink, 0.55)
            draw_poly(canvas, [(x, y - h * S), (x + w * S, y + 1.0 * S), (x + w * 0.12 * S, y + 1.0 * S)], ink, 0.38)
            draw_poly(canvas, [(x - w * 0.26 * S, y - h * 0.68 * S), (x, y - h * S), (x + w * 0.20 * S, y - h * 0.70 * S),
                               (x + w * 0.04 * S, y - h * 0.60 * S), (x - w * 0.08 * S, y - h * 0.66 * S)], rgb("#FFFFFF"), 0.92)
    # woods: inside corners + margins
    for _ in range(210):
        lx = rng.uniform(0, Wl); ly = rng.uniform(0, Hl)
        if not is_land(lx, ly):
            continue
        margin_zone = (lx < 20 or lx > Wl - 20 or ly < 46 or ly > Hl - 26)
        if not margin_zone:
            continue
        if elev[int(ly), int(lx)] < 0.47 or rng.random() < 0.5:
            continue
        r = rng.uniform(0.9, 1.7)
        x, y = lx * S, ly * S
        draw_disc(canvas, x, y, r * S, rgb("#6C9C8A"), 0.42)
        draw_disc(canvas, x - r * 0.3 * S, y - r * 0.35 * S, r * 0.55 * S, rgb("#DDF0E6"), 0.55)
    # towns: tiny coral dots with porcelain ring
    for (lx, ly) in [(22, 22), (46, 32), (12, 72), (592, 22), (576, 40), (604, 74), (14, Hl - 14), (596, Hl - 14), (150, 33)]:
        if not is_land(lx, ly):
            continue
        x, y = lx * S, ly * S
        draw_disc(canvas, x, y, 1.7 * S, rgb("#FFFFFF"), 0.95)
        draw_disc(canvas, x, y, 1.1 * S, rgb("#D95B4B"), 0.95)
        draw_disc(canvas, x - 0.25 * S, y - 0.25 * S, 0.42 * S, rgb("#FFFFFF"), 0.9)
