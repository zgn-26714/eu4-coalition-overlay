"""Heraldic war-banner art: cloth, crowns, eagles, forged-metal formulas."""
from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .guide_art import (S, Region, blur_arr, clamp01, dilate, draw_text, get_font, grad_map, max_filter, metal_gradient,
                        mix, poly_mask, quad_curve, rgb, shift, smoothstep, text_mask, bezier)


# ==========================================================================
# porcelain-glaze palettes (雪瓷蓝)
# ==========================================================================
GLAZE_STEEL = dict(
    kind="steel",
    accent=(0.17, 0.37, 0.85),
    glow="#D6E9FF",
    glow_alpha=0.55,
    cloth_top="#4C88E2", cloth_mid="#2A5EC4", cloth_lo="#1B429B",
    fold_hi="#D2E8FF", fold_lo="#0F2C72",
    trim_hi="#FFF9E6", trim="#E9CA88", trim_lo="#AD7F3D",
    face_stops=[(0.00, "#FFFFFF"), (0.13, "#F0F7FF"), (0.30, "#C4DCF8"), (0.45, "#80A4DA"),
                (0.54, "#5C85C6"), (0.65, "#DDEBFC"), (0.82, "#A5C2E9"), (1.00, "#7A9ACE")],
    rim_stops=[(0.0, "#FFFBE8"), (0.25, "#F6E2B0"), (0.52, "#C39A5A"), (0.74, "#F3DCA6"), (1.0, "#8E6A34")],
    extrude_hi="#2C58AC", extrude_lo="#102A66",
    rim_color="#F4DEAA",
    shadow="#0D2A62",
    outline="#102F70",
    frost=(0.84, 0.94, 1.0),
    sheen=(1.0, 1.0, 1.0),
    sheen_alpha=0.44,
    glow2=None,
)

GLAZE_EMBER = dict(
    kind="ember",
    accent=(0.90, 0.32, 0.27),
    glow="#FFD9A6",
    glow_alpha=0.66,
    cloth_top="#F08370", cloth_mid="#D54A50", cloth_lo="#A5263B",
    fold_hi="#FFD9CC", fold_lo="#701A2B",
    trim_hi="#FFF9E6", trim="#F0C783", trim_lo="#AD6C38",
    face_stops=[(0.00, "#FFFDEA"), (0.13, "#FFF2AE"), (0.30, "#FFD463"), (0.45, "#FFA345"),
                (0.54, "#F26B35"), (0.65, "#FFE38A"), (0.82, "#FFB052"), (1.00, "#E15A30")],
    rim_stops=[(0.0, "#FFF7D6"), (0.25, "#FFE09E"), (0.52, "#D99252"), (0.74, "#FFDB96"), (1.0, "#93481F")],
    extrude_hi="#8A2233", extrude_lo="#4A0F1E",
    rim_color="#FFDCA0",
    shadow="#5E1728",
    outline="#4C1120",
    frost=(1.0, 0.93, 0.74),
    sheen=(1.0, 0.99, 0.92),
    sheen_alpha=0.38,
    glow2="#FF8A4C",
)


# ==========================================================================
# glazed-enamel formula lettering (steel-silver / molten gold) — light theme
# ==========================================================================
def big_formula(canvas: np.ndarray, text: str, cx: float, cy: float, pal: dict, target_h: float,
                font_name: str = "BOOKOSB.TTF", tracking: float = 0.0, rim_w: float = 1.3, depth: float = 3.0):
    """Render huge glazed-metal lettering, centred on logical (cx, cy)."""
    base_px = 240
    font = get_font(font_name, base_px / S)
    m0 = text_mask(text, font, tracking=tracking * S, pad=14)
    ys, xs = np.where(m0 > 0.03)
    m0 = m0[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    h0, w0 = m0.shape
    th = int(round(target_h * S))
    tw = int(round(th * w0 / h0))
    ink = np.asarray(Image.fromarray((m0 * 255).astype(np.uint8)).resize((tw, th), Image.LANCZOS), dtype=np.float32) / 255.0

    P = 16
    x_left = cx - tw / (2 * S); y_top = cy - th / (2 * S)
    reg = Region(x_left - P, y_top - P, tw / S + 2 * P, th / S + 2 * P)
    m = np.zeros((reg.hp, reg.wp), np.float32)
    ox = int(round(x_left * S)) - reg.xp; oy = int(round(y_top * S)) - reg.yp
    m[oy : oy + th, ox : ox + tw] = ink

    imgY, imgX = np.mgrid[0 : reg.hp, 0 : reg.wp].astype(np.float32)
    bx0, bx1 = ox, ox + tw; by0, by1 = oy, oy + th
    ty = clamp01((imgY - by0) / max(1, th))
    tx = clamp01((imgX - bx0) / max(1, tw))
    Lx, Ly = -0.55, -0.835
    ember = pal["kind"] == "ember"

    # ---- 1. soft halo on the cloth ---------------------------------------
    glow = blur_arr(m, 3.4 * S)
    reg.blend(pal["glow"], clamp01(glow * 1.35) * pal["glow_alpha"] * 0.62, "screen")
    if ember and pal.get("glow2"):
        g2 = blur_arr(m, 8.5 * S)
        reg.blend(pal["glow2"], clamp01(g2 * 1.15) * 0.26, "screen")

    # ---- 2. glaze-thick extrusion + outline + soft tinted shadow ----------
    depth_px = max(2, int(round(depth * S)))
    ext = np.zeros_like(m)
    for k in range(1, depth_px + 1):
        ext = np.maximum(ext, shift(m, int(round(k * 0.40)), int(round(k * 0.92))))
    union = np.maximum(m, ext)
    rim_w_px = max(2, int(round(rim_w * S)))
    outer = np.maximum(union, max_filter(m, 2 * rim_w_px + 1))
    outline = dilate(outer, 0.8)
    shadow = shift(blur_arr(union, 1.7 * S), int(0.9 * S), int(1.7 * S))
    reg.blend(pal["shadow"], clamp01(shadow * 1.5) * 0.58, "normal")
    reg.blend(pal["outline"], clamp01(outline * 1.12) * 0.94, "normal")

    ext_only = clamp01(union - m)
    depth_t = clamp01((imgY - by0) / max(1, th + depth_px))
    ext_col = grad_map(depth_t, [(0.0, pal["extrude_hi"]), (0.55, pal["extrude_lo"]), (1.0, mix(pal["extrude_lo"], "#000000", 0.35))])
    rib = 0.92 + 0.08 * np.cos((imgX + imgY) * 0.9)
    reg.blend(ext_col * rib[..., None], ext_only * 0.97, "normal")
    ext_hi = clamp01(ext_only - shift(ext_only, 2, 2)) * clamp01(1 - ty * 1.1)
    reg.blend(mix(pal["rim_color"], "#ffffff", 0.45), ext_hi * 0.5, "normal")

    # ---- 3. champagne-gold rim -------------------------------------------
    rim = clamp01(outer - m)
    rim_h = blur_arr(outer, 1.0 * S)
    gy, gx = np.gradient(rim_h)
    lit_r = -(gx * Lx + gy * Ly) * (S * 2.7)
    rim_col = grad_map(clamp01(ty * 0.95 + 0.03), pal["rim_stops"])
    rim_col = rim_col * (1.0 + 0.36 * lit_r[..., None])
    rim_col = rim_col + np.array([1.0, 0.99, 0.94], np.float32) * clamp01(lit_r - 0.32)[..., None] * 0.62
    rim_col = rim_col * (1.0 - 0.24 * clamp01(-lit_r))[..., None]
    reg.blend(clamp01(rim_col), rim * 0.99, "normal")

    # ---- 4. glazed face ---------------------------------------------------
    Hf = blur_arr(m, 1.45 * S)
    gy, gx = np.gradient(Hf)
    lit = -(gx * Lx + gy * Ly) * (S * 2.45)
    lit = np.clip(lit, -1.4, 1.5)
    face = grad_map(ty, pal["face_stops"])
    face = face * (0.97 + 0.07 * (1 - tx))[..., None]

    rng = np.random.default_rng(11 if not ember else 29)
    streak = rng.normal(0, 1, (reg.hp, 1)).astype(np.float32)
    streak = blurk(np.repeat(streak, reg.wp, axis=1)[: reg.hp, : reg.wp], reg.hp, reg.wp, 1.2)
    streak = streak / (np.abs(streak).max() + 1e-6)
    face = face * (1.0 + 0.04 * streak[..., None])
    pits = rng.normal(0, 1, (reg.hp, reg.wp)).astype(np.float32)
    pits = blurk(pits, reg.hp, reg.wp, 0.6)
    face = face * (1.0 + 0.022 * pits[..., None])

    sheen = np.array(pal["sheen"], np.float32)
    face = face * (1.0 + 0.38 * lit[..., None])
    face = face + sheen * clamp01(lit - 0.28)[..., None] * 0.62
    face = face * (1.0 - 0.34 * clamp01(-lit))[..., None]

    # glossy diagonal sweep
    u = (imgX / S) * 0.80 - (imgY / S) * 0.60
    center_u = (cx - 0.22 * (bx1 - bx0) / S) * 0.80 - (cy - 0.3 * th / S) * 0.60
    band = np.exp(-(((u - center_u) / (tw / S * 0.14)) ** 2))
    face = face + sheen * (band * pal["sheen_alpha"])[..., None]

    if ember:
        rn = np.random.default_rng(5)
        cw, ch = max(8, reg.wp // 14), max(8, reg.hp // 14)
        n = rn.random((ch + 1, cw + 1)).astype(np.float32)
        n_img = Image.fromarray(n, mode="F").resize((reg.wp, reg.hp), Image.BICUBIC)
        n2 = np.asarray(n_img, dtype=np.float32)
        ridge = 1.0 - np.abs(2.0 * n2 - 1.0)
        vein = smoothstep(0.905, 0.985, ridge) * (0.35 + 0.65 * ty)
        vglow = blurk(vein, reg.hp, reg.wp, 1.5 * S)
        face = face + np.array([1.0, 0.66, 0.28], np.float32) * clamp01(vglow * 1.5)[..., None] * 0.5
        face = face + np.array([1.0, 0.97, 0.76], np.float32) * clamp01(vein * 1.4)[..., None] * 0.9
        face = face + np.array([1.0, 0.62, 0.30], np.float32) * (clamp01((ty - 0.52) / 0.48) ** 1.5 * 0.18)[..., None]
        # crisp hot glint along the upper-left shoulders
        g = clamp01(lit) ** 2 * (1 - ty * 0.45)
        face = face + np.array([1.0, 0.99, 0.88], np.float32) * (g * 0.28)[..., None]
    else:
        frost = clamp01(lit) * (1 - ty * 0.5)
        face = face + np.array(pal["frost"], np.float32) * (frost * 0.30)[..., None]
        g = clamp01(lit - 0.25) * (1 - ty * 0.5)
        face = face + np.array([1.0, 1.0, 1.0], np.float32) * (g * 0.42)[..., None]

    inner_edge = clamp01(m - blur_arr(m, 0.7 * S)) * 0.35
    face = face * (1 - inner_edge[..., None] * 0.38)
    reg.blend(clamp01(face), m * 0.995, "normal")
    reg.composite(canvas)
    return dict(x_left=x_left, y_top=y_top, w=tw / S, h=th / S)


def blurk(arr: np.ndarray, h: int, w: int, sigma: float) -> np.ndarray:
    return blur_arr(arr, sigma)


# ==========================================================================
# gold crown (with optional flames) — hangs at the centre of the banner rod
# ==========================================================================
def draw_crown(canvas: np.ndarray, cx: float, base_y: float, pal: dict, scale: float = 1.0):
    ember = pal["kind"] == "ember"
    R = 40 * scale
    reg = Region(cx - R, base_y - 62 * scale, 2 * R, 70 * scale)
    c = reg.lx(cx)
    b = reg.ly(base_y)

    def P(pts):
        return [(c + x * scale * S, b + y * scale * S) for x, y in pts]

    # ---------------- flames behind (ember only) -------------------------
    if ember:
        fm = np.zeros((reg.hp, reg.wp), np.float32)
        tongues = [(-27.0, 30, 5.0, -5.5), (-17.5, 40, 6.0, -3.2), (-6.5, 50, 7.2, -1.2),
                   (5.5, 53, 7.8, 2.4), (16.5, 41, 6.2, 3.6), (26.5, 30, 5.2, 5.6)]
        for (fx, h, w, lean) in tongues:
            n = 30
            left, right = [], []
            for i in range(n + 1):
                t = i / n
                prof = math.sin(math.pi * (t ** 0.70)) ** 0.88
                sway = 2.6 * math.sin(t * 5.4 + fx * 0.6)
                xc = fx + lean * (t ** 1.55) + sway * t
                y = -4.0 - h * t
                wid = w * prof * (1.0 - 0.40 * t)
                left.append((xc - wid, y)); right.append((xc + wid, y))
            pts = left + right[::-1]
            fm = np.maximum(fm, poly_mask(reg.wp, reg.hp, [P(pts)], blur=0.9 * S))
        # wide warm halo
        halo = blur_arr(fm, 6.5 * S)
        reg.blend("#FF9A5E", clamp01(halo * 1.9) * 0.40, "normal")
        fg = blur_arr(fm, 2.6 * S)
        reg.blend("#FFC27E", clamp01(fg * 1.7) * 0.52, "normal")
        fy = clamp01((base_y - 4.0 - (np.arange(reg.hp, dtype=np.float32)[:, None] + reg.yp + 0.5) / S) / (50 * scale))
        fcol = grad_map(fy, [(0.0, "#FFFBDD"), (0.22, "#FFEE9E"), (0.46, "#FFBE58"), (0.72, "#FF7E4C"), (0.92, "#EE4E46"), (1.0, "#D63C40")])
        reg.blend(fcol, clamp01(fm) * 0.97, "normal")
        # hot inner core
        core = clamp01(blur_arr(fm, 1.7 * S) * 1.9 - 0.72)
        reg.blend("#FFFBD8", core * 0.72, "normal")
        # little sparks
        rngs = np.random.default_rng(8)
        spark = np.zeros_like(fm)
        for _ in range(20):
            sx = c + rngs.uniform(-34, 34) * scale * S
            sy = b - rngs.uniform(14, 58) * scale * S
            rr = rngs.uniform(0.45, 1.05) * scale * S
            xi = int(np.clip(sx, 1, reg.wp - 2)); yi = int(np.clip(sy, 1, reg.hp - 2))
            yy, xx = np.mgrid[max(0, yi - 4) : min(reg.hp, yi + 5), max(0, xi - 4) : min(reg.wp, xi + 5)]
            d2 = (xx - sx) ** 2 + (yy - sy) ** 2
            spark[yy, xx] = np.maximum(spark[yy, xx], np.exp(-d2 / (rr * rr)))
        reg.blend("#FFB24E", spark * 0.9, "normal")

    # ---------------- crown silhouette mask ------------------------------
    def add_poly(m, pts):
        return np.maximum(m, poly_mask(reg.wp, reg.hp, [P(pts)], blur=0.55 * S * max(scale, 0.7)))

    def add_circle(m, x, y, r):
        n = 20
        pts = [(x + r * math.cos(2 * math.pi * i / n), y + r * math.sin(2 * math.pi * i / n)) for i in range(n)]
        return np.maximum(m, poly_mask(reg.wp, reg.hp, [P(pts)], blur=0.5 * S * max(scale, 0.7)))

    def add_curve(m, pts, width):
        im = Image.fromarray((clamp01(m) * 255).astype(np.uint8))
        d = ImageDraw.Draw(im)
        # draw on a temp layer so widths add cleanly
        tmp = Image.new("L", (reg.wp, reg.hp), 0)
        ImageDraw.Draw(tmp).line(P(pts), fill=255, width=max(1, int(width * scale * S)), joint="curve")
        tm = np.asarray(tmp.filter(ImageFilter.GaussianBlur(0.45 * S * max(scale, 0.7))), dtype=np.float32) / 255.0
        return np.maximum(m, tm)

    m = np.zeros((reg.hp, reg.wp), np.float32)
    # band
    m = add_poly(m, [(-22.5, -0.4), (-23.4, -3.2), (-22.6, -10.2), (22.6, -10.2), (23.4, -3.2), (22.5, -0.4)])
    # arches (behind peaks)
    for sgn in (-1, 1):
        arch = bezier((sgn * 17.5, -20.5), (sgn * 15.5, -31.5), (sgn * 8.5, -36.0), (0.0, -35.2), n=20)
        m = add_curve(m, arch, 2.5)
    # outer peaks
    for sgn in (-1, 1):
        m = add_poly(m, [(sgn * 20.0, -9.5), (sgn * 23.8, -9.5), (sgn * 25.2, -19.4), (sgn * 21.8, -19.4)])
        m = add_circle(m, sgn * 24.0, -21.6, 2.45)
    # mid peaks
    for sgn in (-1, 1):
        m = add_poly(m, [(sgn * 11.0, -9.5), (sgn * 15.0, -9.5), (sgn * 14.0, -20.8), (sgn * 11.8, -20.8)])
        m = add_circle(m, sgn * 12.9, -22.6, 2.5)
        m = add_circle(m, sgn * 15.8, -20.3, 1.8)
    # centre fleuron + orb + cross
    m = add_poly(m, [(-3.5, -9.5), (-2.6, -22.5), (2.6, -22.5), (3.5, -9.5)])
    m = add_circle(m, -3.2, -24.4, 2.7); m = add_circle(m, 3.2, -24.4, 2.7); m = add_circle(m, 0, -27.6, 3.1)
    m = add_circle(m, 0, -32.2, 2.7)
    m = add_poly(m, [(-0.85, -40.6), (0.85, -40.6), (0.85, -33.6), (-0.85, -33.6)])
    m = add_poly(m, [(-3.3, -37.9), (3.3, -37.9), (3.3, -35.9), (-3.3, -35.9)])
    # pearls along the arches
    for sgn in (-1, 1):
        for (px_, py_, pr) in [(sgn * 13.8, -29.0, 1.45), (sgn * 10.4, -32.5, 1.5), (sgn * 5.2, -35.0, 1.5)]:
            m = add_circle(m, px_, py_, pr)

    m = clamp01(m)
    # soft tinted shadow + coloured outline (avoid near-black on the light page)
    sh = shift(blur_arr(m, 1.6 * S), int(0.9 * S), int(1.9 * S))
    reg.blend("#1E3F86" if not ember else "#7A2030", clamp01(sh * 1.6) * 0.30, "normal")
    outl = dilate(m, 0.85)
    reg.blend("#6B4E24" if not ember else "#742B22", clamp01(outl) * 0.95, "normal")
    # compose shadow under crown but over background: blend darker before body
    # (shadow applied first so the outline/body sit on top)
    # -- body
    yy = (img_y(reg) - b) / (-41 * scale * S)
    ty = clamp01(yy)
    hgt = blur_arr(m, 1.15 * S)
    gy, gx = np.gradient(hgt)
    lit = -(gx * -0.55 + gy * -0.835) * (S * 2.4 * scale)
    if ember:
        stops = [(0.0, "#FFF8D6"), (0.22, "#FFDC98"), (0.5, "#F3A05C"), (0.74, "#CA6C46"), (1.0, "#86402C")]
    else:
        stops = [(0.0, "#FFFDEB"), (0.22, "#F9EAC2"), (0.5, "#DFBB7C"), (0.74, "#BC9056"), (1.0, "#8C673A")]
    col = grad_map(ty, stops)
    # horizontal warmth: a touch darker on the right
    xx = (img_x(reg) - c) / (23 * scale * S)
    col = col * (1.02 - 0.13 * clamp01(xx * 0.5 + 0.5))[..., None]
    hi_tint = np.array([1.0, 0.95, 0.82], np.float32) if ember else np.array([1.0, 1.0, 0.95], np.float32)
    col = col * (1.0 + 0.46 * lit[..., None]) + hi_tint * clamp01(lit - 0.28)[..., None] * 0.62
    col = col * (1.0 - 0.32 * clamp01(-lit))[..., None]
    # engraved band grooves
    yl = (img_y(reg) - b) / (scale * S)   # logical px above base (negative)
    groove = np.exp(-(((yl + 2.3) / 0.55) ** 2)) + np.exp(-(((yl + 8.2) / 0.55) ** 2))
    col = col * (1.0 - 0.28 * clamp01(groove) * (np.abs(xx) < 0.95))[..., None]
    reg.blend(clamp01(col), m * 0.995, "normal")

    # jewels on band
    def jewel(jx, jy, r, c_dark, c_mid, c_hi, c_glint="#fff6e0"):
        pts = [(jx + r * math.cos(2 * math.pi * i / 24), jy + r * math.sin(2 * math.pi * i / 24) * 1.05) for i in range(24)]
        jm = poly_mask(reg.wp, reg.hp, [P(pts)], blur=0.5 * S * max(scale, 0.75))
        ring = clamp01(dilate(jm, 0.65 * scale) - jm)
        reg.blend("#7A5A32" if not ember else "#7A3026", ring * 0.85, "normal")
        reg.blend(c_dark, jm, "normal")
        # inner gradient disc
        dyy = clamp01(((img_y(reg) - (b + (jy - r) * scale * S)) / (2 * r * scale * S)))
        dxx = ((img_x(reg) - (c + (jx - 0.25 * r) * scale * S)) / (2.2 * r * scale * S))
        t = clamp01(np.sqrt(clamp01(1 - (dxx) ** 2)) * 0.9 + (1 - dyy) * 0.15)
        jcol = grad_map(t, [(0.0, c_dark), (0.55, c_mid), (1.0, c_hi)])
        reg.blend(jcol, jm * 0.95, "normal")
        gl = poly_mask(reg.wp, reg.hp, [[(c + (jx - 0.35 * r) * scale * S + 0.55 * r * scale * S * math.cos(a),
                                           b + (jy - 0.35 * r) * scale * S + 0.4 * r * scale * S * math.sin(a))
                                          for a in np.linspace(0, 2 * math.pi, 12, endpoint=False)]], blur=0.4 * S)
        reg.blend(c_glint, gl * 0.85, "normal")

    jewel(0, -5.2, 2.7, "#8E1C26", "#E0454A", "#FF9A86")
    jewel(-11.2, -5.2, 2.1, "#123A8A", "#2B6BE0", "#9FD0FF", "#F2FAFF")
    jewel(11.2, -5.2, 2.1, "#123A8A", "#2B6BE0", "#9FD0FF", "#F2FAFF")
    jewel(-19.0, -5.2, 1.25, "#6B4A1E", "#D9AE63", "#FFF2C8")
    jewel(19.0, -5.2, 1.25, "#6B4A1E", "#D9AE63", "#FFF2C8")
    if ember:
        # amber & ruby jewels for the fire crown
        jewel(-11.2, -5.2, 2.1, "#9A3A14", "#F58A34", "#FFE28A", "#FFF9E0")
        jewel(11.2, -5.2, 2.1, "#9A3A14", "#F58A34", "#FFE28A", "#FFF9E0")
        # fire licking up in front of the outer points
        for (fx, h, w, lean) in [(-26.5, 15, 3.8, -4.2), (26.5, 14, 3.6, 4.4), (-17.0, 12, 3.0, 1.8), (16.5, 13, 3.2, -1.6)]:
            n = 20
            left, right = [], []
            for i in range(n + 1):
                t = i / n
                prof = math.sin(math.pi * (t ** 0.66)) ** 0.9
                sway = 1.6 * math.sin(t * 5.0 + fx)
                xc = fx + lean * (t ** 1.5) + sway * t
                y = -3.0 - h * t
                wid = w * prof * (1.0 - 0.42 * t)
                left.append((xc - wid, y)); right.append((xc + wid, y))
            pts = left + right[::-1]
            fmask = poly_mask(reg.wp, reg.hp, [P(pts)], blur=0.65 * S)
            glowm = blur_arr(fmask, 2.0 * S)
            reg.blend("#FFB36A", clamp01(glowm * 1.6) * 0.42, "normal")
            y_t = clamp01((3.0 - (np.arange(reg.hp, dtype=np.float32)[:, None] + reg.yp + 0.5 - b) / (scale * S)) / 16.0)
            lcol = grad_map(np.broadcast_to(y_t, (reg.hp, reg.wp)), [(0.0, "#FF8E52"), (0.35, "#FFBE66"), (0.72, "#FFE88E"), (1.0, "#FFFBDA")])
            reg.blend(lcol, clamp01(fmask) * 0.97, "normal")

    reg.composite(canvas)


def img_y(reg: Region):
    return np.arange(reg.hp, dtype=np.float32)[:, None] + reg.yp + 0.5


def img_x(reg: Region):
    return np.arange(reg.wp, dtype=np.float32)[None, :] + reg.xp + 0.5


# ==========================================================================
# banner rod with spear finials
# ==========================================================================
def draw_rod(canvas: np.ndarray, cx: float, y: float, width: float, pal: dict):
    ember = pal["kind"] == "ember"
    half = width / 2
    reg = Region(cx - half - 14, y - 12, width + 28, 26)
    cxp = reg.lx(cx); yp = reg.ly(y)

    def P(pts):
        return [(cxp + x * S, yp + yy * S) for x, yy in pts]

    # shadow under rod
    bar = [(-half, -2.6), (half, -2.6), (half, 2.6), (-half, 2.6)]
    shm = poly_mask(reg.wp, reg.hp, [P([(-half, 1.5), (half, 1.5), (half, 5.0), (-half, 5.0)])], blur=1.6 * S)
    reg.blend("#163A78", clamp01(shm * 1.4) * 0.34, "normal")

    # finials: spearhead + collar bead + pendant bead (both ends)
    shapes = []
    for sgn in (-1, 1):
        shapes.append([(sgn * (half + 0.5), 0), (sgn * (half + 3.2), -4.2), (sgn * (half + 10.5), 0),
                       (sgn * (half + 3.2), 4.2)])
    for sgn in (-1, 1):
        shapes.append([(sgn * (half - 1.2), -3.4), (sgn * (half + 1.6), -3.4), (sgn * (half + 1.6), 3.4), (sgn * (half - 1.2), 3.4)])
    fm = poly_mask(reg.wp, reg.hp, [P(s) for s in shapes], blur=0.55 * S)
    bm = poly_mask(reg.wp, reg.hp, [P(bar)], blur=0.55 * S)
    full = clamp01(np.maximum(fm, bm))
    outl = dilate(full, 0.9)
    reg.blend("#6B4E24", outl * 0.95, "normal")
    # vertical cylindrical gradient
    yy = (img_y(reg) - yp) / S  # logical offset from rod axis
    t = clamp01((yy + 5.0) / 10.0)
    if ember:
        stops = [(0.0, "#9A5A2E"), (0.22, "#F7CB8E"), (0.42, "#FFF4D2"), (0.60, "#E7A862"), (1.0, "#8A4A24")]
    else:
        stops = [(0.0, "#8C6A3A"), (0.22, "#F3DCA6"), (0.42, "#FFFBEA"), (0.60, "#E2BC78"), (1.0, "#8A6432")]
    col = grad_map(t, stops)
    # horizontal glint near finials
    xx_abs = np.abs((img_x(reg) - cxp) / S)
    col = col * (1.0 + 0.18 * clamp01(1 - (xx_abs - half) / 10.0) * (xx_abs > half - 2))[..., None]
    reg.blend(clamp01(col), full * 0.995, "normal")

    # collar ring lines
    ringm = np.zeros((reg.hp, reg.wp), np.float32)
    for sgn in (-1, 1):
        ringm = np.maximum(ringm, poly_mask(reg.wp, reg.hp, [P([(sgn * (half - 2.8), -2.6), (sgn * (half - 2.0), -2.6),
                                                               (sgn * (half - 2.0), 2.6), (sgn * (half - 2.8), 2.6)])], blur=0.4 * S))
    reg.blend("#7A5A30", ringm * 0.6, "normal")

    # small ball pendants hanging at the ends
    for sgn in (-1, 1):
        bc = [(sgn * (half - 0.4) + 2.4 * math.cos(a), 6.4 + 2.4 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 16, endpoint=False)]
        bmask = poly_mask(reg.wp, reg.hp, [P(bc)], blur=0.5 * S)
        reg.blend("#6B4E24", dilate(bmask, 0.7) * 0.9, "normal")
        by = clamp01((yy - 4.0) / 4.8)
        reg.blend(grad_map(by, [(0, "#FFF6D8"), (0.45, "#E5B96E"), (1, "#8C642E")]), bmask, "normal")
    reg.composite(canvas)


# ==========================================================================
# heraldic eagle mask (double-headed, displayed)
# ==========================================================================
def eagle_mask(w_px: int, h_px: int) -> np.ndarray:
    """Return an anti-aliased eagle mask fitted into (w_px, h_px)."""
    # design space: x in [-104, 104], y in [-74, 92]
    X0, X1, Y0, Y1 = -104.0, 104.0, -76.0, 92.0
    k = 2  # extra local supersample
    W_, H_ = w_px * k, h_px * k
    sx = W_ / (X1 - X0); sy = H_ / (Y1 - Y0)

    def T(pts):
        return [((x - X0) * sx, (y - Y0) * sy) for x, y in pts]

    im = Image.new("L", (W_, H_), 0)
    d = ImageDraw.Draw(im)

    def poly(pts, fill=255):
        d.polygon(T(pts), fill=fill)

    def circ(x, y, r, fill=255):
        d.ellipse([(x - r - X0) * sx, (y - r - Y0) * sy, (x + r - X0) * sx, (y + r - Y0) * sy], fill=fill)

    def mirror(pts):
        return [(-x, y) for x, y in pts]

    # --- legs / talons
    for sgn in (-1, 1):
        leg = [(sgn * 8, 16), (sgn * 16, 28), (sgn * 32, 38), (sgn * 40, 44), (sgn * 36, 50), (sgn * 26, 44),
               (sgn * 16, 38), (sgn * 7, 30)]
        poly(leg)
        for tip, mid in [((sgn * 48, 58), (sgn * 36, 48)), ((sgn * 54, 48), (sgn * 40, 44)), ((sgn * 50, 39), (sgn * 38, 40)),
                         ((sgn * 27, 55), (sgn * 24, 44))]:
            poly([(mid[0] - sgn * 3.5, mid[1] - 3), (mid[0] + sgn * 3.5, mid[1] + 2), tip])

    # --- tail feathers (fan)
    for i in (-2, -1, 0, 1, 2):
        tipx = i * 12.5; tipy = 90 - abs(i) * 4.0
        basex = i * 4.6
        poly([(basex - 6.2, 28), (tipx - 5.6, tipy - 12), (tipx, tipy), (tipx + 5.6, tipy - 12), (basex + 6.2, 28)])

    # --- wings
    for sgn in (-1, 1):
        wing = [(10, -26), (16, -52), (30, -64), (52, -68), (76, -62), (96, -48),
                (88, -42), (97, -32), (85, -28), (89, -15), (76, -14), (76, 1), (63, -1), (60, 15),
                (49, 11), (44, 28), (35, 21), (26, 30), (20, 16), (11, 14)]
        wing = [(sgn * x, y) for x, y in wing]
        if sgn < 0:
            wing = wing[::-1]
        poly(wing)
        # covert feather ridge (just a visual cut line handled by shading) skip

    # --- body
    body = [(0, -46), (8, -34), (13, -14), (12, 8), (8, 26), (0, 38), (-8, 26), (-12, 8), (-13, -14), (-8, -34)]
    poly(body)

    # --- necks & heads (double-headed)
    for sgn in (-1, 1):
        spine = [(2, -34), (6, -51), (25, -56)]
        left, right = [], []
        n = 14
        for i in range(n + 1):
            t = i / n; u = 1 - t
            px_ = u * u * spine[0][0] + 2 * u * t * spine[1][0] + t * t * spine[2][0]
            py_ = u * u * spine[0][1] + 2 * u * t * spine[1][1] + t * t * spine[2][1]
            dx = 2 * u * (spine[1][0] - spine[0][0]) + 2 * t * (spine[2][0] - spine[1][0])
            dy = 2 * u * (spine[1][1] - spine[0][1]) + 2 * t * (spine[2][1] - spine[1][1])
            ln = math.hypot(dx, dy); nx, ny = -dy / ln, dx / ln
            wdt = 9.5 - 4.2 * t
            left.append((px_ + nx * wdt, py_ + ny * wdt)); right.append((px_ - nx * wdt, py_ - ny * wdt))
        neck = left + right[::-1]
        neck = [(sgn * x, y) for x, y in neck]
        poly(neck)
        # head
        hx, hy = sgn * 30.5, -60.5
        circ(hx, hy, 11.2)
        # crest feather sweeping back
        poly([(sgn * 24, -68), (sgn * 18, -78), (sgn * 29, -73), (sgn * 34, -68)])
        # upper beak (hooked)
        poly([(sgn * 38, -68), (sgn * 52, -68), (sgn * 60, -63), (sgn * 59, -56), (sgn * 55, -61), (sgn * 46, -62), (sgn * 39, -60)])
        # lower beak
        poly([(sgn * 40, -56), (sgn * 52, -57), (sgn * 56, -52), (sgn * 46, -51)])
    # eyes (cut out)
    for sgn in (-1, 1):
        d.ellipse([(sgn * 33.5 - 2.2 - X0) * sx, (-62.5 - 1.8 - Y0) * sy, (sgn * 33.5 + 2.2 - X0) * sx, (-62.5 + 1.8 - Y0) * sy], fill=0)

    out = im.resize((w_px, h_px), Image.LANCZOS)
    return np.asarray(out, dtype=np.float32) / 255.0


# ==========================================================================
# embossed eagle watermark on cloth
# ==========================================================================
def eagle_emboss(reg: Region, cx: float, cy: float, w_log: float, h_log: float, pal: dict, strength: float = 1.0):
    ew, eh = int(round(w_log * S)), int(round(h_log * S))
    em = eagle_mask(ew, eh)
    m = np.zeros((reg.hp, reg.wp), np.float32)
    ox = int(round(reg.lx(cx) - ew / 2)); oy = int(round(reg.ly(cy) - eh / 2))
    x0 = max(ox, 0); y0 = max(oy, 0); x1 = min(ox + ew, reg.wp); y1 = min(oy + eh, reg.hp)
    m[y0:y1, x0:x1] = em[y0 - oy : y1 - oy, x0 - ox : x1 - ox]
    m = clamp01(m)
    hgt = blur_arr(m, 1.1 * S)
    gy, gx = np.gradient(hgt)
    lit = -(gx * -0.55 + gy * -0.835) * (S * 3.0)
    hi = clamp01(lit); lo = clamp01(-lit)
    if pal["kind"] == "ember":
        light = "#ffcf8a"; dark = "#1a0306"
    else:
        light = "#ffe3a6"; dark = "#04101d"
    reg.blend(light, clamp01(hi * 1.5) * (m > 0.02) * 0.52 * strength, "normal")
    reg.blend(dark, clamp01(lo * 1.5) * (m > 0.02) * 0.62 * strength, "normal")
    reg.blend(light, m * 0.075 * strength, "normal")
    # thin dark keyline for legibility
    edge = clamp01(dilate(m, 0.6) - m)
    reg.blend(dark, edge * 0.35 * strength, "normal")


# ==========================================================================
# tassels hanging from banner tails
# ==========================================================================
def draw_tassel(canvas: np.ndarray, x: float, y: float, pal: dict, length: float = 13.0, sgn: int = 1):
    """Gold bullion tassel; (x,y) is the top attachment point."""
    reg = Region(x - 8, y - 3, 16, length + 8)
    c = reg.lx(x); t0 = reg.ly(y)

    def P(pts):
        return [(c + px * S, t0 + py * S) for px, py in pts]

    # cord (slightly slanted outward)
    cord = poly_mask(reg.wp, reg.hp, [P([(-0.55, 0), (0.55, 0), (sgn * 1.8 + 0.55, length * 0.42), (sgn * 1.8 - 0.55, length * 0.42)])], blur=0.4 * S)
    # knot bead
    kx = sgn * 1.8; ky = length * 0.44
    bead = poly_mask(reg.wp, reg.hp, [P([(kx + 2.1 * math.cos(a), ky + math.sin(a) * 2.3) for a in np.linspace(0, 2 * math.pi, 16, endpoint=False)])], blur=0.45 * S)
    # fringe skirt: flared trapezoid with scalloped bottom
    sk = []
    lx0, rx0 = kx - 1.5, kx + 1.5
    lx1, rx1 = kx - 3.7, kx + 3.7
    yb = length
    pts = [(lx0, ky + 1.4), (lx1 - 0.3, yb - 1.2), (lx1 + 0.6, yb + 1.0), (kx - 1.4, yb - 0.6), (kx, yb + 1.0),
           (kx + 1.4, yb - 0.6), (rx1 - 0.6, yb + 1.0), (rx1 + 0.3, yb - 1.2), (rx0, ky + 1.4)]
    skirt = poly_mask(reg.wp, reg.hp, [P(pts)], blur=0.5 * S)
    # vertical thread lines in the skirt
    tm = np.zeros((reg.hp, reg.wp), np.float32)
    for i in range(-3, 4):
        a = kx + i * 0.42; b2 = kx + i * 0.98
        tm = np.maximum(tm, poly_mask(reg.wp, reg.hp, [P([(a - 0.18, ky + 1.8), (a + 0.18, ky + 1.8), (b2 + 0.22, yb + 0.6), (b2 - 0.22, yb + 0.6)])], blur=0.35 * S))
    full = clamp01(np.maximum(np.maximum(cord, bead), skirt))
    reg.blend("#7A5826", dilate(full, 0.75) * 0.88, "normal")
    yy = clamp01(((img_y(reg) - t0) / (length * S)) * 0.9 + 0.08)
    cols = [(0.0, pal["trim_hi"]), (0.35, pal["trim"]), (0.8, pal["trim_lo"]), (1.0, pal["trim"])]
    reg.blend(grad_map(yy, cols), full, "normal")
    reg.blend("#8A642E", tm * 0.5, "normal")
    # bead highlight
    hl = poly_mask(reg.wp, reg.hp, [P([(kx - 0.8, ky - 1.1), (kx - 0.1, ky - 1.1), (kx - 0.1, ky - 0.3), (kx - 0.8, ky - 0.3)])], blur=0.4 * S)
    reg.blend("#fff5cc", hl * 0.85, "normal")
    reg.composite(canvas)


# ==========================================================================
# mini shield / crest helpers
# ==========================================================================
def shield_points(cx: float, top: float, w: float, h: float, n: int = 30):
    """Classic heater shield outline (top-left, top-right, curved point at bottom)."""
    pts = []
    # top edge with tiny curve
    pts += [(cx - w / 2, top + 1.2), (cx - w * 0.30, top + 0.25), (cx, top), (cx + w * 0.30, top + 0.25), (cx + w / 2, top + 1.2)]
    # right side down to point
    for i in range(1, n + 1):
        t = i / n
        # cubic from (w/2, top) to (0, top+h), staying wide then curving inward
        x = (w / 2) * (1 - t ** 2.1)
        y = top + h * (t ** 1.02) * (0.94 + 0.06 * t)
        # blend with a rounded shoulder
        pts.append((cx + x * (1 - 0.08 * t), y))
    for i in range(n - 1, 0, -1):
        t = i / n
        x = (w / 2) * (1 - t ** 2.1)
        y = top + h * (t ** 1.02) * (0.94 + 0.06 * t)
        pts.append((cx - x * (1 - 0.08 * t), y))
    return pts


def draw_star(mask_obj, cx, cy, r_out, r_in, points=5, rot_deg=-90, v=255):
    pts = []
    for i in range(points * 2):
        ang = math.radians(rot_deg + i * 180.0 / points)
        rr = r_out if i % 2 == 0 else r_in
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    mask_obj.poly(pts, v=v)


def draw_star_shape(m, w, h, cx, cy, r_out, r_in, points=5, rot_deg=-90, v=255):
    """Draw a star into an art.Mask-like object that has .poly and pixel coordinates not scaled."""
    pts = []
    for i in range(points * 2):
        ang = math.radians(rot_deg + i * 180.0 / points)
        rr = r_out if i % 2 == 0 else r_in
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    m.poly(pts, v)


# ==========================================================================
# heraldic eagle brooch pinned to the top centre of the banner
# ==========================================================================
def _disc_poly(cx, cy, r, n=32):
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def draw_eagle_boss(canvas, cx: float, cy: float, r: float, pal: dict):
    ember = pal["kind"] == "ember"
    R = r + 5
    reg = Region(cx - R, cy - R, 2 * R, 2 * R)
    cxs, cys = reg.lx(cx), reg.ly(cy)

    def to_px(pts):
        return [(cxs + x * S, cys + y * S) for x, y in pts]

    m = poly_mask(reg.wp, reg.hp, [to_px(_disc_poly(0, 0, r))], blur=0.55 * S)
    Y = img_y(reg)
    Xp = img_x(reg)
    # shadow
    sh = shift(blur_arr(m, 1.5 * S), int(0.4 * S), int(1.8 * S))
    reg.blend("#163A78", clamp01(sh * 1.5) * 0.40, "normal")
    # outline + champagne rim
    reg.blend("#6B4E24" if not ember else "#742B22", dilate(m, 0.9) * 0.94, "normal")
    t = clamp01((Y - (cys - r * S)) / (2 * r * S))
    ts = np.broadcast_to(t, (reg.hp, reg.wp))
    rim = grad_map(ts, [(0, "#FFFBE8"), (0.25, "#F5DFAE"), (0.55, "#C09555"), (0.8, "#F0D8A2"), (1, "#8C6A38")])
    hgt = blur_arr(m, 1.1 * S); gy_, gx_ = np.gradient(hgt)
    litr = -(gx_ * -0.55 + gy_ * -0.835) * (S * 2.4)
    rim = rim * (1 + 0.36 * np.clip(litr, -1, 1))[..., None] + rgb("#fffbe8") * clamp01(litr - 0.4)[..., None] * 0.45
    reg.blend(clamp01(rim), m, "normal")
    # dark field
    inner = 1.0 - dilate(1.0 - m, r * 0.21)
    if ember:
        fcol = grad_map(ts, [(0, "#D24C4E"), (0.5, "#A02C3E"), (1, "#6E1A2E")])
    else:
        fcol = grad_map(ts, [(0, "#3F76D8"), (0.5, "#2354B6"), (1, "#153A8A")])
    reg.blend(fcol, inner, "normal")
    # eagle relief
    ew, eh = int(round(r * 1.62 * S)), int(round(r * 1.36 * S))
    em = eagle_mask(ew, eh)
    mm = np.zeros_like(m)
    ox = int(round(cxs - ew / 2)); oy = int(round(cys - eh / 2))
    mm[oy : oy + eh, ox : ox + ew] = em
    mm = clamp01(mm) * inner
    reg.blend("#1B2F66" if not ember else "#5E1A28", dilate(mm, 0.5) * 0.8, "normal")
    ehgt = blur_arr(mm, 0.7 * S); gy, gx = np.gradient(ehgt)
    lit = -(gx * -0.55 + gy * -0.835) * (S * 2.6)
    if ember:
        ecol = grad_map(ts, [(0, "#FFF9DC"), (0.35, "#FFE3A0"), (0.62, "#FFC070"), (0.85, "#F09A52"), (1, "#FFD58E")])
    else:
        ecol = grad_map(ts, [(0, "#FFFFFF"), (0.35, "#FFF4D4"), (0.62, "#F2D9A6"), (0.85, "#D3B175"), (1, "#F2D9A8")])
    ecol = ecol * (1 + 0.36 * np.clip(lit, -1, 1))[..., None] + np.array([1.0, 0.98, 0.9], np.float32) * clamp01(lit - 0.4)[..., None] * 0.5
    reg.blend(clamp01(ecol), mm * 0.985, "normal")
    # specular glint on the upper-left rim
    dxg = (Xp - (cxs - 0.42 * r * S)) / (0.30 * r * S)
    dyg = (Y - (cys - 0.48 * r * S)) / (0.30 * r * S)
    gl = np.exp(-(dxg * dxg + dyg * dyg))
    reg.blend("#fffbe8", clamp01(gl * 1.2) * 0.55, "screen")
    reg.composite(canvas)
