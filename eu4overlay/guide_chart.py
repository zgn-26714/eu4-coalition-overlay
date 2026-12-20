"""Page 4 “说明” — porcelain-blue sea-chart field guide (Pillow + numpy).

The production page is a light “雪瓷蓝” companion to the three chart views:
a full-page morning-mist chart sits behind frosted porcelain panels, with the
two main mechanic cards carrying glazed heraldic war standards for S(X)
(military strength) and Nu (anger). Copy is read from guide_view at render
time; the procedural chart is cached as a read-only static layer, and the
finished page is memoised per canonical guide/width/theme.

Approved compact revision (2026-12-20): 614×475 logical px, aligned with the
third “世界排行” page; public API preserved for ``charts.py`` / the overlay card.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .theme import LIGHT
from .guide_art import (S, Region, blur_arr, clamp01, dilate, draw_text, get_font, grad_map, mix, poly_mask,
                        quad_curve, rgb, shift, smoothstep, text_advance, text_mask)
from . import guide_lightmap as lm
from .guide_heraldry import (GLAZE_STEEL, GLAZE_EMBER, big_formula, draw_crown, draw_eagle_boss, draw_rod,
                             draw_tassel)

# ==========================================================================
# Shipped copy defaults (every render publishes the supplied guide dict)
# ==========================================================================
TITLE = "核心参数说明"
SUBTITLE = "国力与愤怒 · 图解读本"
CARD_COPY = [
    dict(tag="综合国力", numeral="I", title="兵力值", formula="S(X)", pal=GLAZE_STEEL,
         body="游戏运行时给每个国家算出的综合实力 S(X)，不是单纯的部队人数。靠这个判断国家军事实力够不够强。"
              "暴兵、升军科、换兵种等都会让你更强大！但是海军不会"),
    dict(tag="愤怒门槛", numeral="II", title="愤怒值是什么", formula="Nu", pal=GLAZE_EMBER,
         body="AI会把可能进网的AI与你及盟友以及各自非特殊附庸的兵力值进行换算，"
              "愤怒值大于0代表可能进网，盟友兵力值统计时折半"),
]
MOTTO = "只要你足够强大，AI就不会愤怒喵~"
MOTTO_HEAD = "只要你足够强大，AI就不会愤怒"
MOTTO_TAIL = "喵~"
SECTION_TITLE = "按钮解释"
SECTION_SUB = "3 条线索 · 因果图解"
SECTION_EN = "CAUSE & EFFECT"
FACTORS = [
    ("兵力圆环下的切换全部", "额外统计停战中的国家"),
    ("愤怒值中的外交安抚", "模拟通过拉关系或打入停战让AI无法加网，可能引起其他AI愤怒值同步下降"),
    ("愤怒值滑块",
     "移动滑块降低或提升愤怒值，右侧显示此动作相当于增加或提升多少步兵/骑兵/炮兵；下方可输入自定义要增加兵力，回车后计算更新愤怒值"),
]
SOURCE = "兵力值与愤怒值都来自游戏运行时；游戏没开时对应页面会显示待确认，"
DETAIL = "详细说明"
DETAIL_PENDING = "（暂未接入）"

# Defaults above document the shipped copy; every render applies the supplied
# guide dict to these layout globals inside ``_RENDER_LOCK`` so the renderer is
# still data-driven (and harmless for shorter edited copy in tests/previews).
_DEFAULT_CARDS = copy.deepcopy(CARD_COPY)
_DEFAULT_FACTORS = list(FACTORS)
_DEFAULT_SECTION_TITLE = SECTION_TITLE
_DEFAULT_MOTTO = MOTTO
_RENDER_LOCK = threading.RLock()


def _apply_guide(guide: dict[str, Any]) -> None:
    """Publish guide copy into the compact layout before painting."""
    global CARD_COPY, MOTTO, MOTTO_HEAD, MOTTO_TAIL, SECTION_TITLE, SECTION_SUB
    global FACTORS, SOURCE, DETAIL, DETAIL_PENDING
    src = guide if isinstance(guide, dict) else {}
    cards_in = src.get("cards") if isinstance(src.get("cards"), list) else []
    cards_out = []
    for idx, base in enumerate(_DEFAULT_CARDS):
        card = cards_in[idx] if idx < len(cards_in) and isinstance(cards_in[idx], dict) else {}
        item = copy.deepcopy(base)
        item["title"] = str(card.get("title") or base["title"]).strip()
        item["body"] = str(card.get("body") or base["body"]).strip()
        item["tag"] = str(card.get("tag") or base["tag"]).strip()
        item["formula"] = str(card.get("formula") or base["formula"]).strip()
        item["numeral"] = str(card.get("numeral") or ("I" if idx == 0 else "II"))
        cards_out.append(item)
    CARD_COPY = cards_out

    FACTORS = []
    for factor in (src.get("factors") or []):
        if not isinstance(factor, dict):
            continue
        label = str(factor.get("label") or "").strip()
        text = str(factor.get("text") or "").strip()
        if label or text:
            FACTORS.append((label, text))
    if not FACTORS:
        FACTORS = list(_DEFAULT_FACTORS)

    SECTION_TITLE = str(src.get("factors_title") or _DEFAULT_SECTION_TITLE).strip()
    SECTION_SUB = f"{len(FACTORS)} 条线索 · 因果图解"
    MOTTO = str(src.get("cute_line") or _DEFAULT_MOTTO).strip()
    if MOTTO.endswith("喵~") and len(MOTTO) > 2:
        MOTTO_HEAD, MOTTO_TAIL = MOTTO[:-2], "喵~"
    else:
        MOTTO_HEAD, MOTTO_TAIL = MOTTO, ""
    SOURCE = str(src.get("source_line") or "").strip()
    link = src.get("link") if isinstance(src.get("link"), dict) else {}
    DETAIL = str(link.get("label") or "详细说明").strip()
    note = str(link.get("note") or "暂未接入").strip()
    DETAIL_PENDING = f"（{note}）" if note else ""

# ==========================================================================
# 雪瓷蓝 palette
# ==========================================================================
P = dict(
    surface="#F8FAFE", well="#E8F1FF", ink="#13213A", ink2="#3E5270", muted="#5F7592", dim="#7C90AB",
    blue="#2B5FD9", blue_dark="#1E49B8", border="#D5E1F2", border2="#BDD0EA",
    teal="#0B7D68", coral="#D95B4B", coral_dark="#BF3945",
)

# ==========================================================================
# layout (logical px, W = 614)
# ==========================================================================
W = 614
MX = 18
CW = W - 2 * MX                 # 578
PILL_CY, PILL_H = 23.0, 36.0
CARD_Y = 46
CARD_GAP = 10
CARD_W = (CW - CARD_GAP) // 2   # 284
CARD_X = [MX, MX + CARD_W + CARD_GAP]
CARD_H = 224
HERO_INSET = 4
HERO_H = 120
ROD_REL = 38.0
CLOTH_TOP_REL = 40.0
CLOTH_WT, CLOTH_WB, CLOTH_BODY, CLOTH_TAIL = 166.0, 171.0, 64.0, 15.0
FORMULA_CY_REL = 75.5
CROWN_SCALE = 0.68
S_TARGET_H, NU_TARGET_H = 44.0, 48.0
ROD_W = 180.0
TASSEL_LEN = 7.5
TITLE_BASE_REL = 143.0
BODY_SIZE, BODY_LH, BODY_PAD, BODY_BASE_REL = 13.4, 18.2, 12.0, 161.0
MOTTO_Y, MOTTO_H = 277.0, 28.0
SEC_Y = 309.0
ROWS_Y = 331.5
ROW_LH, ROW_GAP = 17.2, 5.0
FOOT_Y, FOOT_H, FOOT_GAP = 451.0, 21.0, 3.5
H = 475
FT, FS = "NotoSansSC-VF.ttf", "NotoSerifSC-VF.ttf"

# fonts
F_RIBBON = get_font(FS, 20.0, "Black")
F_RIBBON_SUB = get_font(FS, 9.8, "SemiBold")
F_CTITLE = get_font(FT, 16.5, "Bold")
F_BODY = get_font(FT, BODY_SIZE, 480)
F_MOTTO = get_font(FT, 14.6, 800)
F_SEC = get_font(FT, 15.8, "Bold")
F_SEC_SUB = get_font(FT, 10.4, 480)
F_EN = get_font("constanb.ttf", 8.6)
F_LABEL = get_font(FT, 12.8, "Bold")
F_ROW = get_font(FT, 12.6, 470)
F_FOOT = get_font(FT, 11.0, 470)
F_DETAIL = get_font(FT, 12.2, "Bold")
F_PENDING = get_font(FT, 10.8, 480)
F_TAG = get_font(FT, 9.8, "Bold")
F_NUM = get_font("constanb.ttf", 8.4)
F_LABEL_RIGHT = get_font(FT, 10.4, 560)
F_CATLAB = get_font(FT, 9.0, 560)

# ==========================================================================
# CJK wrapping (identical rules to A)
# ==========================================================================
NO_START = set("，。！？、；：）》」』】”’…·")
NO_END = set("（《「『【“‘")
LATIN_OK = set("()+-.%/")


def tokenize_cjk(text: str):
    tokens = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == " ":
            tokens.append(" "); i += 1
        elif ch.isascii() and (ch.isalnum() or ch in LATIN_OK):
            j = i
            while j < len(text) and text[j].isascii() and (text[j].isalnum() or text[j] in LATIN_OK):
                j += 1
            tokens.append(text[i:j]); i = j
        else:
            tokens.append(ch); i += 1
    return tokens


def wrap_plain(text: str, font, max_w: float):
    toks = tokenize_cjk(text)
    lines, cur, cur_w = [], [], 0.0
    for t in toks:
        w = font.getlength(t) / S
        if not cur and t == " ":
            continue
        if cur and cur_w + w > max_w + 0.05:
            if t in NO_START and len(cur) > 1:
                carry = [cur.pop()]
                lines.append(cur)
                cur = carry + [t]
                cur_w = sum(font.getlength(x) / S for x in cur)
            else:
                carry = []
                while cur and cur[-1] in NO_END and len(cur) > 1:
                    carry.insert(0, cur.pop())
                while cur and cur[-1] == " ":
                    cur.pop()
                lines.append(cur)
                cur = carry + ([] if t == " " else [t])
                cur_w = sum(font.getlength(x) / S for x in cur)
        else:
            cur.append(t); cur_w += w
    if cur:
        while cur and cur[-1] == " ":
            cur.pop()
        lines.append(cur)
    return ["".join(l).strip() for l in lines]


def rich_tokens(label: str, body: str):
    out = [(t, "label", F_LABEL.getlength(t) / S) for t in tokenize_cjk(label)]
    sep = "  —  "
    out.append((sep, "sep", F_ROW.getlength(sep) / S))
    out += [(t, "body", F_ROW.getlength(t) / S) for t in tokenize_cjk(body)]
    return out


def wrap_rich(tokens, max_w: float):
    lines, cur, cur_w = [], [], 0.0
    for tok in tokens:
        t, kind, w = tok
        if not cur and t == " ":
            continue
        if cur and cur_w + w > max_w + 0.05:
            if kind == "body" and t in NO_START and len(cur) > 1:
                carry = [cur.pop()]
                while cur and cur[-1][0] in NO_END and len(cur) > 1:
                    carry.insert(0, cur.pop())
                lines.append(cur)
                cur = carry + [tok]
                cur_w = sum(x[2] for x in cur)
            else:
                carry = []
                while cur and cur[-1][0] in NO_END and len(cur) > 1:
                    carry.insert(0, cur.pop())
                while cur and cur[-1][0] == " ":
                    cur.pop()
                lines.append(cur)
                cur = carry + ([] if t == " " else [tok])
                cur_w = sum(x[2] for x in cur)
        else:
            cur.append(tok); cur_w += w
    if cur:
        while cur and cur[-1][0] == " ":
            cur.pop()
        lines.append(cur)
    return lines


ROW_TEXT_OFFSET = 48.0
ROW_MAX_W = CW - ROW_TEXT_OFFSET - 19.0   # 511


def layout_factors():
    return [(lab, body, rich_tokens(lab, body), wrap_rich(rich_tokens(lab, body), ROW_MAX_W)) for lab, body in FACTORS]


# ==========================================================================
# low-level helpers
# ==========================================================================
def erode(m: np.ndarray, r_logical: float) -> np.ndarray:
    return 1.0 - dilate(1.0 - m, r_logical)


class MK:
    def __init__(self, reg: Region):
        self.reg = reg
        self.im = Image.new("L", (reg.wp, reg.hp), 0)
        self.d = ImageDraw.Draw(self.im)

    def poly(self, pts_log, v=255):
        self.d.polygon([(self.reg.lx(x), self.reg.ly(y)) for x, y in pts_log], fill=v)

    def line(self, pts_log, width, v=255):
        self.d.line([(self.reg.lx(x), self.reg.ly(y)) for x, y in pts_log], fill=v, width=max(1, int(round(width * S))), joint="curve")

    def circle(self, cx, cy, r, v=255):
        self.d.ellipse([self.reg.lx(cx - r), self.reg.ly(cy - r), self.reg.lx(cx + r), self.reg.ly(cy + r)], fill=v)

    def ring(self, cx, cy, r, width, v=255):
        self.d.ellipse([self.reg.lx(cx - r), self.reg.ly(cy - r), self.reg.lx(cx + r), self.reg.ly(cy + r)], outline=v,
                       width=max(1, int(round(width * S))))

    def rrect(self, x, y, w, h, r, v=255):
        self.d.rounded_rectangle([self.reg.lx(x), self.reg.ly(y), self.reg.lx(x + w), self.reg.ly(y + h)], radius=r * S, fill=v)

    def arr(self, blur=0.0):
        im = self.im
        if blur > 0:
            im = im.filter(ImageFilter.GaussianBlur(blur))
        return np.asarray(im, dtype=np.float32) / 255.0


def rounded_mask(reg: Region, x, y, w, h, r, blur=0.5):
    mk = MK(reg)
    mk.rrect(x, y, w, h, r)
    return mk.arr(blur=blur * S)


def star_pts(cx, cy, r_out, r_in, points=4, rot_deg=0):
    pts = []
    for i in range(points * 2):
        ang = math.radians(rot_deg + i * 180.0 / points)
        rr = r_out if i % 2 == 0 else r_in
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    return pts


def bg_hint(reg: Region, map_blur: np.ndarray) -> np.ndarray:
    """Blurred full-page map sampled over a local Region (frosted-glass hint)."""
    Hp, Wp = map_blur.shape[:2]
    out = np.zeros((reg.hp, reg.wp, 3), np.float32)
    x0 = max(reg.xp, 0); y0 = max(reg.yp, 0)
    x1 = min(reg.xp + reg.wp, Wp); y1 = min(reg.yp + reg.hp, Hp)
    if x1 > x0 and y1 > y0:
        out[y0 - reg.yp : y1 - reg.yp, x0 - reg.xp : x1 - reg.xp] = map_blur[y0:y1, x0:x1]
    return out


def glass_fill(reg: Region, map_blur, fill_rgb: np.ndarray, opacity: float):
    """Porcelain/ice glass: opaque colour blended over the frosted map hint."""
    hint = bg_hint(reg, map_blur)
    return fill_rgb * opacity + hint * (1.0 - opacity)


def paint_dot(reg: Region, cx, cy, r, color, alpha=1.0):
    X, Y = reg.grid()
    dd = np.sqrt((X - cx) ** 2 + (Y - cy) ** 2)
    reg.blend(color, clamp01((r - dd) * S + 0.5) * alpha, "normal")


def display_text(canvas, text, font, x0, baseline, stops, tracking=0.0, align="left", outline_col="#0C2454", outline_w=0.6,
                 shadow=None, glow=None, glow_alpha=0.0, bevel=0.9, sheen=True):
    pad = 8
    m0 = text_mask(text, font, tracking=tracking * S, pad=pad)
    ys, xs = np.where(m0 > 0.02)
    m0 = m0[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    ih, iw = m0.shape
    wl, hl = iw / S, ih / S
    asc, _desc = font.getmetrics()
    if tracking == 0.0:
        bb = font.getbbox(text)
        ink_left_rel = bb[0] / S; ink_top_rel = (bb[1] - asc) / S
        adv = font.getlength(text) / S
    else:
        tops = [font.getbbox(ch)[1] for ch in text]
        ink_left_rel = 0.0; ink_top_rel = (min(tops) - asc) / S
        adv = (font.getlength(text) + tracking * S * (len(text) - 1)) / S
    if align == "left":
        ix = x0 + ink_left_rel
    elif align == "center":
        ix = x0 - adv / 2 + ink_left_rel
    else:
        ix = x0 - adv + ink_left_rel
    iy = baseline + ink_top_rel
    P_ = 8
    reg = Region(ix - P_, iy - P_, wl + 2 * P_, hl + 2 * P_)
    m = np.zeros((reg.hp, reg.wp), np.float32)
    ox = int(round(ix * S)) - reg.xp; oy = int(round(iy * S)) - reg.yp
    x1 = min(reg.wp, ox + iw); y1 = min(reg.hp, oy + ih)
    m[oy:y1, ox:x1] = m0[: y1 - oy, : x1 - ox]
    X, Y = reg.grid()
    ty = clamp01((Y - iy) / max(hl, 1e-3))
    if glow is not None:
        g = blur_arr(m, 2.4 * S)
        reg.blend(glow, clamp01(g * 1.6) * glow_alpha, "screen")
    if shadow is not None:
        dx, dy, scol, salpha, sblur = shadow
        sh = shift(blur_arr(m, sblur * S), dx * S, dy * S)
        reg.blend(scol, clamp01(sh * 1.4) * salpha, "normal")
    if outline_w > 0:
        reg.blend(outline_col, dilate(m, outline_w) * 0.95, "normal")
    col = grad_map(ty, stops)
    if bevel > 0:
        Hf = blur_arr(m, 0.9 * S)
        gy, gx = np.gradient(Hf)
        lit = -(gx * -0.55 + gy * -0.835) * (S * 2.4) * bevel
        col = col * (1.0 + 0.30 * np.clip(lit, -1, 1))[..., None]
        col = col + np.array([1.0, 0.99, 0.94], np.float32) * clamp01(lit - 0.32)[..., None] * 0.5
    if sheen:
        band = np.exp(-((((X - ix) / wl) * 0.9 - ty * 0.55 - 0.30) / 0.11) ** 2)
        col = col + np.array([1.0, 0.97, 0.88], np.float32) * (band * 0.14)[..., None]
    reg.blend(clamp01(col), m, "normal")
    reg.composite(canvas)
    return (ix, iy, ix + wl, iy + hl)


# ==========================================================================
# full-page morning-mist chart background
# ==========================================================================
@lru_cache(maxsize=1)
def _cached_map_background():
    """Build the static 3x sea-chart layers once (read-only cache)."""
    mapc, info = lm.build_page_map(W, H)
    lm.draw_page_glyphs(mapc, info, W, H)
    lm.draw_rhumb_light(mapc, [(548, 26, 32, 0), (64, 288, 16, 0)], H, alpha=0.34, land=info["land"], color="#2F63AE")
    # dotted sea route: caravel -> island -> behind title pill -> compass
    lm.draw_dashed_route(mapc, [(107, 38), (124, 41), (140, 38), (156, 34), (172, 36), (450, 32), (466, 35), (480, 31),
                                (498, 28), (516, 26), (530, 26)], color="#2B5FD9", alpha=0.66, dash=2.6, gap=2.2, width=0.85)
    lm.draw_compass_light(mapc, 548, 26, 18.0)
    lm.draw_caravel_light(mapc, 84, 34.5, 0.80)
    for (sx, sy, rr, aa, gc) in [(116, 13, 1.9, 0.85, "#BFDCFF"), (468, 15, 1.6, 0.8, "#BFDCFF"), (36, 36, 1.5, 0.7, "#FFFFFF"),
                                 (590, 38, 1.7, 0.8, "#FFFFFF"), (316, 44, 1.5, 0.55, "#BFDCFF")]:
        lm.draw_sparkle_light(mapc, sx, sy, rr, "#FFFFFF", aa, glow=gc)
    map_blur = np.stack([blur_arr(mapc[..., c], 2.5 * S) for c in range(3)], axis=-1).astype(np.float32)
    return mapc, map_blur


def build_map_background():
    """Return a mutable copy of the cached chart canvas plus its frosted hint."""
    mapc, map_blur = _cached_map_background()
    return mapc.copy(), map_blur


# ==========================================================================
# compact cobalt title lock-up (floats on the chart, 36 px tall)
# ==========================================================================
def draw_mini_crest(canvas, cx, cy, r):
    R = r + 4
    reg = Region(cx - R, cy - R, 2 * R, 2 * R)
    mk = MK(reg); mk.circle(cx, cy, r)
    m = mk.arr(blur=0.45 * S)
    sh = shift(blur_arr(m, 1.2 * S), 0.4, 1.2)
    reg.blend("#081C44", clamp01(sh * 1.5) * 0.55, "normal")
    reg.blend("#6B4E24", dilate(m, 0.75) * 0.95, "normal")
    X, Y = reg.grid()
    gy = clamp01((Y - (cy - r)) / (2 * r))
    gcol = grad_map(gy, [(0, "#FFF8DE"), (0.28, "#F3DCA6"), (0.55, "#C89B5A"), (0.8, "#EFD49C"), (1, "#946C3A")])
    reg.blend(clamp01(gcol), m, "normal")
    mk2 = MK(reg); mk2.circle(cx, cy, r - 1.9)
    inner = mk2.arr(blur=0.45 * S)
    fcol = grad_map(gy, [(0, "#2E5EB4"), (0.5, "#1C418C"), (1, "#0F2A62")])
    reg.blend(fcol, inner, "normal")
    # 8-point compass star: 4 long champagne points + 4 short powder-blue
    for k in range(4):
        a = math.pi / 4 + k * math.pi / 2
        tip = (cx + math.cos(a) * r * 0.46, cy + math.sin(a) * r * 0.46)
        n = (-math.sin(a) * r * 0.11, math.cos(a) * r * 0.11)
        mk3 = MK(reg); mk3.poly([(cx, cy), (cx + n[0], cy + n[1]), tip, (cx - n[0], cy - n[1])])
        reg.blend("#CFE2FF", mk3.arr(blur=0.4 * S) * 0.95, "normal")
    for k in range(4):
        a = k * math.pi / 2
        ax, ay = math.cos(a), math.sin(a)
        px_, py_ = -math.sin(a), math.cos(a)
        tip = (cx + ax * r * 0.72, cy + ay * r * 0.72)
        base = (-ax * r * 0.10, -ay * r * 0.10)
        mid = (ax * r * 0.08, ay * r * 0.08)
        wdt = r * 0.155
        ml = MK(reg); ml.poly([(cx + base[0], cy + base[1]), (cx + px_ * wdt + base[0], cy + py_ * wdt + base[1]), tip, (cx + mid[0], cy + mid[1])])
        mr = MK(reg); mr.poly([tip, (cx - px_ * wdt + base[0], cy - py_ * wdt + base[1]), (cx + base[0], cy + base[1]), (cx + mid[0], cy + mid[1])])
        reg.blend("#FFF3C8", ml.arr(blur=0.4 * S) * 0.98, "normal")
        reg.blend("#D2A45B", mr.arr(blur=0.4 * S) * 0.98, "normal")
    mk4 = MK(reg); mk4.circle(cx, cy, r * 0.15)
    reg.blend("#FFF7DA", mk4.arr(blur=0.4 * S), "normal")
    mk5 = MK(reg); mk5.circle(cx - r * 0.52, cy - r * 0.58, r * 0.12)
    reg.blend("#FFFFFF", mk5.arr(blur=0.7 * S) * 0.7, "screen")
    reg.composite(canvas)


def draw_title_pill(canvas, cx=307.0, cy=PILL_CY, h=PILL_H):
    title_track, sub_track = 3.0, 1.25
    tw = text_advance(TITLE, F_RIBBON, title_track)
    sw = text_advance(SUBTITLE, F_RIBBON_SUB, sub_track)
    crest_r = 11.4
    padL, padR = 9.5, 11.5
    gap1, gap2, gap3 = 6.0, 6.5, 6.5
    w = padL + 2 * crest_r + gap1 + tw + gap2 + 1.0 + gap3 + sw + padR
    x = cx - w / 2.0; y = cy - h / 2.0
    R = 10
    reg = Region(x - R, y - R - 2, w + 2 * R, h + 2 * R + 14)
    X, Y = reg.grid()
    m = rounded_mask(reg, x, y, w, h, h / 2, blur=0.5)
    sh = shift(blur_arr(m, 3.0 * S), 0, int(3.4 * S))
    reg.blend("#0E2C66", clamp01(sh * 1.35) * 0.42, "normal")
    halo = blur_arr(m, 1.8 * S)
    reg.blend("#1A3F84", clamp01(halo * 1.6) * 0.24, "normal")
    ty = clamp01((Y - y) / h); tx = clamp01((X - x) / w)
    fill = grad_map(ty, [(0.0, "#2C5BAE"), (0.30, "#224C97"), (0.62, "#1B3F82"), (1.0, "#142F68")])
    sheen_top = np.exp(-(((X - x - w * 0.44) / (w * 0.42)) ** 2 + ((Y - y - 4.5) / 11.0) ** 2))
    fill = fill + rgb("#9CC4FF") * (sheen_top * 0.20)[..., None]
    rng = np.random.default_rng(12)
    stars = np.zeros((reg.hp, reg.wp), np.float32)
    for _ in range(9):
        sx = x + rng.uniform(16, w - 16); sy = y + rng.uniform(6, h - 6)
        rr = rng.uniform(0.45, 1.05)
        dd = np.sqrt((X - sx) ** 2 + (Y - sy) ** 2)
        stars = np.maximum(stars, clamp01((rr - dd) * S + 0.4) * rng.uniform(0.35, 0.8))
    fill = fill + rgb("#DCEBFF") * (stars * 0.8)[..., None]
    reg.blend(clamp01(fill), m, "normal")
    gl = np.exp(-(((Y - y - 1.5) / 0.75) ** 2)) * erode(m, 0.9)
    reg.blend("#D7E8FF", clamp01(gl) * 0.42, "normal")
    rim = clamp01(m - erode(m, 1.15))
    gold = grad_map(ty, [(0.0, "#FFF6D8"), (0.28, "#F2D79C"), (0.55, "#C99C5A"), (0.78, "#EBCB8A"), (1.0, "#A5763C")])
    gold = gold * (0.84 + 0.28 * np.exp(-(((tx - 0.34) / 0.36) ** 2)))[..., None]
    reg.blend(clamp01(gold), rim * 0.97, "normal")
    ring_out = clamp01(dilate(m, 0.7) - m)
    reg.blend("#FFFFFF", ring_out * 0.60, "normal")
    reg.composite(canvas)

    draw_mini_crest(canvas, x + padL + crest_r, cy + 0.2, crest_r)
    text_left = x + padL + 2 * crest_r + gap1
    display_text(canvas, TITLE, F_RIBBON, text_left, cy + 2.15,
                 [(0.0, "#FFFBE6"), (0.28, "#F9E3AC"), (0.55, "#EAC780"), (0.8, "#F3D79A"), (1.0, "#C89A56")],
                 tracking=title_track, align="left", outline_col="#0D2452", outline_w=0.55,
                 shadow=(0.5, 1.25, "#081B42", 0.85, 0.8), glow="#FFD98A", glow_alpha=0.10, bevel=1.0)
    div_x = text_left + tw + gap2
    reg2 = Region(div_x - 3, cy - 10, 6, 20)
    mk = MK(reg2); mk.line([(div_x, cy - 8.2), (div_x, cy + 6.8)], 0.8, v=230)
    reg2.blend("#F3D79A", mk.arr(blur=0.4 * S) * 0.6, "normal")
    reg2.composite(canvas)
    sub_left = div_x + 1.0 + gap3
    display_text(canvas, SUBTITLE, F_RIBBON_SUB, sub_left, cy + 5.15,
                 [(0.0, "#F2F8FF"), (0.55, "#D3E4FF"), (1.0, "#B7D1FB")], tracking=sub_track, align="left",
                 outline_col="#0D2452", outline_w=0.28, shadow=(0.35, 0.8, "#081B42", 0.7, 0.55), bevel=0.45, sheen=False)
    # two tiny gold sparkles at the right end
    for (dxs, rr, aa) in [(w / 2 - 12.5, 2.6, 0.9), (w / 2 - 19.0, 1.3, 0.7)]:
        reg3 = Region(cx + dxs - 5, cy - 5, 10, 10)
        mk3 = MK(reg3); mk3.poly(star_pts(cx + dxs, cy + 0.3, rr, rr * 0.24, 4, 0))
        reg3.blend("#F6DC9E", mk3.arr(blur=0.42) * aa, "normal")
        reg3.composite(canvas)
    return x, x + w, w


# ==========================================================================
# compact glazed war-standard cards
# ==========================================================================
def draw_card_base(canvas, idx, x, y, w, h, map_blur):
    R = 10
    reg = Region(x - R, y - R, w + 2 * R, h + 2 * R + 10)
    X, Y = reg.grid()
    m = rounded_mask(reg, x, y, w, h, 16, blur=0.5)
    ember = idx == 1
    gsh = blur_arr(m, 6.2 * S)
    sh = shift(gsh, 0, int(3.8 * S))
    reg.blend("#1F4A9C" if not ember else "#8A3A48", clamp01(sh * 1.4) * (0.20 if not ember else 0.18), "normal")
    sh2 = shift(blur_arr(m, 1.8 * S), 0, int(1.6 * S))
    reg.blend("#1E3F7E", clamp01(sh2 * 1.5) * 0.11, "normal")
    ty = clamp01((Y - y) / h)
    base = grad_map(ty, [(0.0, "#FFFFFF"), (0.45, "#FDFEFF"), (1.0, "#F8FBFF")])
    wash = np.exp(-(((X - x - w / 2) / (w * 0.62)) ** 2 + ((Y - y - 16) / 52.0) ** 2))
    base = base + (rgb("#E3F0FF") if not ember else rgb("#FFE9E3")) * (wash * 0.40)[..., None]
    # frosted glass over the full-page chart (≈10 % hint)
    glass = glass_fill(reg, map_blur, clamp01(base), 0.90)
    reg.blend(clamp01(glass), m, "normal")
    edge = clamp01(m - erode(m, 1.0))
    bcol = grad_map(np.clip((np.arange(reg.hp, dtype=np.float32)[:, None] + reg.yp) / S - y, 0, h) / h,
                    [(0, "#C6DAF4"), (0.45, "#D2E1F5"), (1, "#DDE8F6")])
    reg.blend(bcol, edge * 0.95, "normal")
    hi = clamp01(erode(m, 1.05) - erode(m, 1.95)) * np.exp(-(((np.arange(reg.hp, dtype=np.float32)[:, None] + reg.yp) / S - y - 2.1) / 8.0) ** 2)
    reg.blend("#FFFFFF", clamp01(hi * 1.2) * 0.92, "normal")
    reg.composite(canvas)


def draw_hero_window(canvas, idx, x, y, w, h, map_blur):
    ember = idx == 1
    reg = Region(x - 3, y - 3, w + 6, h + 6)
    X, Y = reg.grid()
    m = rounded_mask(reg, x, y, w, h, 11, blur=0.5)
    cx = x + w / 2.0
    cy = CARD_Y + FORMULA_CY_REL
    ty = clamp01((Y - y) / h)
    if ember:
        base = grad_map(ty, [(0.0, "#FFEDE8"), (0.42, "#FFF3EF"), (1.0, "#FFFCFB")])
    else:
        base = grad_map(ty, [(0.0, "#E4F0FF"), (0.42, "#EFF6FF"), (1.0, "#FAFDFF")])
    dx = X - cx; dy = Y - cy
    glow = np.exp(-((dx / 90.0) ** 2 + (dy / 62.0) ** 2))
    accent = rgb("#2B5FD9") if not ember else rgb("#E0604F")
    base = base + accent * (glow * 0.13)[..., None]
    base = base + rgb("#FFFFFF") * (np.exp(-(((dx + 62) / 40) ** 2 + ((dy + 34) / 28) ** 2)) * 0.38)[..., None]
    base = base + rgb("#FFFFFF") * (np.exp(-(((dx - 64) / 34) ** 2 + ((dy - 32) / 24) ** 2)) * 0.34)[..., None]
    glass = glass_fill(reg, map_blur, clamp01(base), 0.93)
    reg.blend(clamp01(glass), m, "normal")

    # pale instrument dial (echo of the anger-page glass gauge)
    mk = MK(reg)
    r1, r2, r3 = 58.0, 51.5, 64.0
    mk.ring(cx, cy, r1, 0.8, v=210)
    mk.ring(cx, cy, r2, 0.5, v=150)
    for k in range(48):
        ang = 2 * math.pi * k / 48
        long_ = (k % 6 == 0)
        ra, rb = (r1 + 1.1, r1 + 4.6) if long_ else (r1 + 1.1, r1 + 2.7)
        mk.line([(cx + math.cos(ang) * ra, cy + math.sin(ang) * ra), (cx + math.cos(ang) * rb, cy + math.sin(ang) * rb)],
                0.75 if long_ else 0.45, v=230 if long_ else 150)
    for k in range(40):
        ang = 2 * math.pi * k / 40 + 0.04
        mk.circle(cx + math.cos(ang) * r3, cy + math.sin(ang) * r3, 0.8, v=200)
    for k in range(16):
        ang = 2 * math.pi * k / 16 + 0.13
        mk.line([(cx + math.cos(ang) * 14, cy + math.sin(ang) * 14), (cx + math.cos(ang) * 104, cy + math.sin(ang) * 104)],
                0.45, v=110 if k % 2 else 170)
    dial = mk.arr(blur=0.45) * m
    reg.blend("#2F63C4" if not ember else "#D45C55", clamp01(dial * 1.15) * (0.34 if not ember else 0.32), "normal")
    for (gx, gy, rr, aa) in [(x + 26, y + 26, 2.1, 0.82), (x + w - 24, y + 32, 1.8, 0.75), (x + 34, y + h - 26, 1.5, 0.62),
                             (x + w - 36, y + h - 30, 1.9, 0.72)]:
        mk_s = MK(reg); mk_s.poly(star_pts(gx, gy, rr, rr * 0.22, 4, 0)); mk_s.circle(gx, gy, rr * 0.3)
        reg.blend("#FFFFFF" if not ember else "#FFF7F2", mk_s.arr(blur=0.45) * aa, "normal")
    gl = np.exp(-(((Y - y - 1.3) / 0.8) ** 2)) * erode(m, 0.9)
    reg.blend("#FFFFFF", clamp01(gl) * 0.9, "normal")
    edge = clamp01(m - erode(m, 0.95))
    reg.blend("#BDD5F4" if not ember else "#F3C8BF", edge * 0.92, "normal")
    bl = np.exp(-(((Y - (y + h - 1.2)) / 0.8) ** 2)) * erode(m, 0.9)
    reg.blend(accent, clamp01(bl) * 0.20, "normal")
    reg.composite(canvas)


def cloth_outline_k(cx, top):
    wt, wb = CLOTH_WT / 2, CLOTH_WB / 2
    yb = top + CLOTH_BODY
    pts = [(cx - wt, top), (cx + wt, top)]
    right = quad_curve((cx + wt, top), (cx + wt + 1.2, top + CLOTH_BODY * 0.52), (cx + wb, yb - 8.0), 12)
    pts += right[1:]
    tip_r = (cx + wb + 1.4, yb + CLOTH_TAIL)
    outer_r = quad_curve((cx + wb, yb - 8.0), (cx + wb + 1.0, yb + CLOTH_TAIL * 0.48), tip_r, 8)
    pts += outer_r[1:]
    inner_r = quad_curve(tip_r, (cx + wb * 0.52, yb + CLOTH_TAIL * 0.16), (cx, yb), 16)
    pts += inner_r[1:]
    tip_l = (cx - wb - 1.4, yb + CLOTH_TAIL)
    inner_l = quad_curve((cx, yb), (cx - wb * 0.52, yb + CLOTH_TAIL * 0.16), tip_l, 16)
    pts += inner_l[1:]
    outer_l = quad_curve(tip_l, (cx - wb - 1.0, yb + CLOTH_TAIL * 0.48), (cx - wb, yb - 8.0), 8)
    pts += outer_l[1:]
    left = quad_curve((cx - wb, yb - 8.0), (cx - wt - 1.2, top + CLOTH_BODY * 0.52), (cx - wt, top), 12)
    pts += left[1:]
    return pts, dict(tip_l=tip_l, tip_r=tip_r, inner_r=inner_r, inner_l=inner_l)


def beads_k(reg: Region, pts_logical, r_log, color, alpha=1.0, step=0.22, offset_y=0.0):
    acc = [0.0]
    for i in range(1, len(pts_logical)):
        acc.append(acc[-1] + math.hypot(pts_logical[i][0] - pts_logical[i - 1][0], pts_logical[i][1] - pts_logical[i - 1][1]))
    total = acc[-1]
    n = max(2, int(total / step))
    X, Y = reg.grid()
    arr = np.zeros((reg.hp, reg.wp), np.float32)
    # P0-02: one bead only reaches logical radius ``r_log + 0.5 / S`` (beyond
    # that clamp01((r_log - dd) * S + 0.5) is exactly 0), so evaluate the very
    # same float32 expression on a padded local window of the region grid and
    # merge it with the same maximum.  Pixels outside the window would only
    # have contributed max(arr, 0) == arr.
    reach_px = (r_log + 0.5 / S) * S + 2.0
    wp, hp, xp, yp = reg.wp, reg.hp, reg.xp, reg.yp
    for k in range(n + 1):
        d = total * k / n
        j = 1
        while j < len(acc) - 1 and acc[j] < d:
            j += 1
        t = (d - acc[j - 1]) / max(1e-6, acc[j] - acc[j - 1])
        px = pts_logical[j - 1][0] + (pts_logical[j][0] - pts_logical[j - 1][0]) * t
        py = pts_logical[j - 1][1] + (pts_logical[j][1] - pts_logical[j - 1][1]) * t + offset_y
        # Local column/row index window: pixel i is centred at (i + xp + 0.5) / S.
        cx = px * S - xp - 0.5
        cy = py * S - yp - 0.5
        c0 = max(0, int(math.floor(cx - reach_px)))
        c1 = min(wp, int(math.ceil(cx + reach_px)) + 1)
        r0 = max(0, int(math.floor(cy - reach_px)))
        r1 = min(hp, int(math.ceil(cy + reach_px)) + 1)
        if c1 <= c0 or r1 <= r0:
            continue
        xs = X[r0:r1, c0:c1]
        ys = Y[r0:r1, c0:c1]
        dd = np.sqrt((xs - px) ** 2 + (ys - py) ** 2)
        local = clamp01((r_log - dd) * S + 0.5)
        np.maximum(arr[r0:r1, c0:c1], local, out=arr[r0:r1, c0:c1])
    reg.blend(color, arr * alpha, "normal")


def draw_cloth_k(canvas, cx, top, pal):
    wtop, wbot = CLOTH_WT, CLOTH_WB
    reg = Region(cx - 100, top - 4, 200, CLOTH_BODY + CLOTH_TAIL + 13)
    pts, meta = cloth_outline_k(cx, top)
    m = poly_mask(reg.wp, reg.hp, [[(reg.lx(px), reg.ly(py)) for px, py in pts]], blur=0.55 * S)
    X, Y = reg.grid()
    ember = pal["kind"] == "ember"
    sh = shift(blur_arr(m, 2.6 * S), int(1.4 * S), int(2.6 * S))
    reg.blend(pal["shadow"], clamp01(sh * 1.4) * (0.32 if not ember else 0.28), "normal")

    tcl = clamp01((Y - top) / CLOTH_BODY)
    tfull = clamp01((Y - top) / (CLOTH_BODY + CLOTH_TAIL))
    u = (X - cx) / 84.0
    base = grad_map(tcl, [(0.0, pal["cloth_top"]), (0.46, pal["cloth_mid"]), (1.0, pal["cloth_lo"])])
    fold = np.cos(u * math.pi * 2.5 + 0.50 * np.sin(tcl * 3.1 + u * 1.4) + 0.35)
    fold2 = np.cos(u * math.pi * 5.0 + 1.15 + tcl * 1.9)
    base = base * (0.90 + 0.145 * fold + 0.05 * fold2)[..., None]
    sheen1 = np.exp(-(((u + 0.36) / 0.42) ** 2 + ((tcl - 0.17) / 0.22) ** 2))
    sheen2 = np.exp(-(((u - 0.44) / 0.22) ** 2 + ((tcl - 0.78) / 0.28) ** 2))
    base = base + rgb(pal["fold_hi"]) * (sheen1 * 0.50 + sheen2 * 0.15)[..., None]
    gloss = np.exp(-((((u + 0.42) * 0.75 + (tcl - 0.14) * 0.66) / 0.075) ** 2) * 1.0) * np.exp(-(((tcl - 0.18) / 0.22) ** 2))
    base = base + rgb("#FFFFFF") * (gloss * 0.30)[..., None]
    shadow_f = clamp01(-fold - 0.15) * 0.30 * (0.35 + 0.65 * tcl)
    base = base * (1 - shadow_f[..., None]) + rgb(pal["fold_lo"]) * (shadow_f * 0.55)[..., None]
    lift = np.exp(-((u / 0.62) ** 2 + ((tfull - 0.55) / 0.52) ** 2))
    base = base * (0.93 + 0.14 * lift)[..., None]
    base = base * (0.88 + 0.14 * (1 - tfull))[..., None]
    base = base * (1 - 0.16 * smoothstep(0.82, 1.0, np.abs(u)))[..., None]
    base = base * (1 - 0.34 * np.exp(-(((Y - top) / 4.2) ** 2)))[..., None]
    riml = smoothstep(-1.02, -0.90, u) * (1 - smoothstep(-0.90, -0.80, u))
    base = base + rgb(pal["fold_hi"]) * (riml * 0.30)[..., None]
    # sunburst behind wordmark
    ang = np.arctan2(Y - (top + 33.0), X - cx)
    rr = np.sqrt((X - cx) ** 2 + (Y - (top + 33.0)) ** 2)
    rays = (0.5 + 0.5 * np.cos(ang * 20 + 0.3)) ** 9 * np.exp(-((rr / 46.0) ** 2))
    base = base + rgb("#FFFFFF") * (rays * 0.13)[..., None]
    lat = np.cos((X + Y) * 0.86) * np.cos((X - Y) * 0.86)
    base = base + rgb(pal["fold_hi"]) * (clamp01(lat - 0.55) * 0.07)[..., None]
    rng = np.random.default_rng(17 if not ember else 31)
    weave = blur_arr(rng.normal(0, 1, (reg.hp, reg.wp)).astype(np.float32), 0.5)
    base = base * (1 + 0.030 * weave)[..., None]
    reg.blend(clamp01(base), m, "normal")

    # champagne-gold piping
    er1 = erode(m, 1.7); er2 = erode(m, 2.8)
    pipe = clamp01(er1 - er2)
    ty_g = clamp01((Y - top) / (CLOTH_BODY + CLOTH_TAIL + 4.0))
    gold = grad_map(ty_g, [(0.0, pal["trim_hi"]), (0.22, pal["trim"]), (0.52, pal["trim_lo"]), (0.78, pal["trim"]), (1.0, pal["trim_hi"])])
    gold = gold * (0.94 + 0.16 * np.exp(-(((u + 0.42) / 0.3) ** 2)))[..., None]
    reg.blend(mix(pal["trim_lo"], "#7A4C22", 0.35), clamp01(er2 - erode(m, 3.3)) * 0.50, "normal")
    reg.blend(clamp01(gold), pipe * 0.97, "normal")
    seam = clamp01(erode(m, 3.8) - erode(m, 4.25))
    reg.blend(mix(pal["trim_lo"], "#5E3A1A", 0.5), seam * 0.34, "normal")

    # header band + studs
    band_m = clamp01(erode(m, 0.9)) * clamp01(1 - smoothstep(top + 1.9, top + 2.5, Y)) * (Y >= top - 0.5)
    bcol = grad_map(clamp01((X - (cx - 83)) / 166.0), [(0.0, pal["trim"]), (0.25, pal["trim_hi"]), (0.5, "#FFFDF2"), (0.75, pal["trim_hi"]), (1.0, pal["trim"])])
    reg.blend(bcol, band_m * 0.97, "normal")
    reg.blend(mix(pal["trim_lo"], "#6B4420", 0.4), clamp01(1 - np.abs(Y - (top + 2.45)) / 0.45) * erode(m, 0.9) * 0.42, "normal")
    for sx in (-1, 1):
        px_, py_ = cx + sx * 68.0, top + 7.6
        paint_dot(reg, px_ + 0.35, py_ + 0.5, 2.0, mix(pal["trim_lo"], "#3A2410", 0.3), 0.62)
        paint_dot(reg, px_, py_, 1.45, "#FFF3CE", 1.0)
        paint_dot(reg, px_ + 0.3, py_ + 0.4, 1.1, pal["trim"], 0.9)
    # beaded fringe under the swallow-tail cut
    for curve in (meta["inner_r"], meta["inner_l"]):
        beads_k(reg, curve, 0.86, mix(pal["trim_lo"], "#5E3A1A", 0.35), alpha=0.78, step=0.23, offset_y=1.35)
        beads_k(reg, curve, 0.82, pal["trim_hi"], alpha=0.97, step=0.23, offset_y=0.95)
        beads_k(reg, curve, 0.30, "#FFFFFF", alpha=0.9, step=0.23, offset_y=0.78)
    reg.composite(canvas)
    return meta


def draw_tag_pill(canvas, x, y, text, ember):
    h = 19.0
    font = F_TAG
    tw = text_advance(text, font, tracking=0.4)
    w = 9.5 + 5.4 + 3.4 + tw + 8.2
    reg = Region(x - 4, y - 4, w + 8, h + 10)
    m = rounded_mask(reg, x, y, w, h, 9.5, blur=0.45)
    Y = (np.arange(reg.hp, dtype=np.float32)[:, None] + reg.yp) / S
    t = clamp01((Y - y) / h)
    if ember:
        fill = grad_map(np.broadcast_to(t, (reg.hp, reg.wp)), [(0, "#FFFBF9"), (1, "#FDE9E4")])
        bcol, txtc, dcol, shc = "#F0BFB4", "#B2333F", "#D95B4B", "#9A3E48"
    else:
        fill = grad_map(np.broadcast_to(t, (reg.hp, reg.wp)), [(0, "#FCFEFF"), (1, "#E4EFFF")])
        bcol, txtc, dcol, shc = "#B5CFF5", "#1B47A8", "#2B5FD9", "#1F4A9C"
    sh = shift(blur_arr(m, 1.3 * S), 0, int(1.1 * S))
    reg.blend(shc, clamp01(sh * 1.4) * 0.16, "normal")
    reg.blend(fill, m, "normal")
    edge = clamp01(m - erode(m, 0.95))
    reg.blend(bcol, edge * 0.96, "normal")
    gl = np.exp(-(((Y - y - 1.1) / 0.65) ** 2)) * erode(m, 1.0)
    reg.blend("#FFFFFF", clamp01(gl) * 0.9, "normal")
    dx = x + 10.6; dy = y + h / 2
    mk = MK(reg); mk.poly(star_pts(dx, dy, 2.9, 0.95, 4, 0))
    reg.blend(dcol, mk.arr(blur=0.4 * S), "normal")
    reg.composite(canvas)
    draw_text(canvas, text, font, x + 18.5, y + 13.35, txtc, anchor="ls", tracking=0.4)
    return w


def draw_numeral_k(canvas, x, y, numeral, ember):
    r = 8.6
    reg = Region(x - r - 4, y - r - 4, 2 * r + 8, 2 * r + 8)
    mk = MK(reg); mk.circle(x, y, r)
    m = mk.arr(blur=0.45 * S)
    sh = shift(blur_arr(m, 1.0 * S), 0, int(0.9 * S))
    reg.blend("#1F4A9C" if not ember else "#9A3E48", clamp01(sh * 1.4) * 0.14, "normal")
    reg.blend("#FFFFFF", m * 0.94, "normal")
    edge = clamp01(m - erode(m, 0.95))
    reg.blend("#F0BFB4" if ember else "#B5CFF5", edge * 0.96, "normal")
    reg.composite(canvas)
    draw_text(canvas, numeral, F_NUM, x + 0.1, y + 3.0, "#B2333F" if ember else "#1B47A8", anchor="ms")


def draw_card(canvas, idx, lines, map_blur):
    c = CARD_COPY[idx]; pal = c["pal"]
    x = CARD_X[idx]; y = CARD_Y; w = CARD_W; h = CARD_H
    cx = x + w / 2.0
    ember = idx == 1
    draw_card_base(canvas, idx, x, y, w, h, map_blur)
    hw_x = x + HERO_INSET; hw_y = y + HERO_INSET; hw_w = w - 2 * HERO_INSET; hw_h = HERO_H
    draw_hero_window(canvas, idx, hw_x, hw_y, hw_w, hw_h, map_blur)
    top = y + CLOTH_TOP_REL
    meta = draw_cloth_k(canvas, cx, top, pal)
    tip_y = meta["tip_r"][1] - 1.5
    draw_tassel(canvas, meta["tip_l"][0] + 2.0, tip_y, pal, length=TASSEL_LEN, sgn=-1)
    draw_tassel(canvas, meta["tip_r"][0] - 2.0, tip_y, pal, length=TASSEL_LEN, sgn=1)
    big_formula(canvas, c["formula"], cx, y + FORMULA_CY_REL, pal, target_h=(S_TARGET_H if idx == 0 else NU_TARGET_H), font_name="BOOKOSB.TTF")
    draw_crown(canvas, cx, y + ROD_REL, pal, scale=CROWN_SCALE)
    draw_rod(canvas, cx, y + ROD_REL, ROD_W, pal)
    draw_eagle_boss(canvas, cx, y + ROD_REL + 4.2, 6.4, pal)
    # atmosphere glints
    if idx == 0:
        for (dx_, dy_, rr, aa) in [(-112, 28, 2.4, 0.95), (110, 40, 2.0, 0.9), (-108, 96, 1.9, 0.85), (108, 102, 2.3, 0.9)]:
            lm.draw_sparkle_light(canvas, cx + dx_, y + dy_, rr, "#FFFFFF", aa, glow="#7FB0FF")
    else:
        for (dx_, dy_, rr, aa) in [(108, 96, 2.5, 0.95), (-110, 34, 2.0, 0.9), (106, 54, 2.6, 0.95), (-102, 108, 1.9, 0.85)]:
            lm.draw_sparkle_light(canvas, cx + dx_, y + dy_, rr, "#FFFFFF", aa, glow="#FFB08A")
        reg = Region(x + 8, y + 8, w - 16, 110)
        rng = np.random.default_rng(77)
        X, Y = reg.grid()
        acc = np.zeros((reg.hp, reg.wp), np.float32)
        for _ in range(14):
            ex = rng.uniform(-108, 108) + cx; ey = rng.uniform(22, 112) + y
            er = rng.uniform(0.45, 1.0)
            dd = np.sqrt((X - ex) ** 2 + (Y - ey) ** 2)
            acc = np.maximum(acc, clamp01((er - dd) * S + 0.5) * rng.uniform(0.4, 0.85))
        reg.blend("#F4795C", acc * 0.62, "normal")
        reg.composite(canvas)

    draw_tag_pill(canvas, hw_x + 8.0, hw_y + 8.2, c["tag"], ember)
    draw_numeral_k(canvas, x + w - 20.0, hw_y + 17.6, c["numeral"], ember)
    # title row
    base_title = y + TITLE_BASE_REL
    reg = Region(x + BODY_PAD - 2, base_title - 18, 8, 22)
    mk = MK(reg); mk.rrect(x + BODY_PAD, base_title - 13.3, 3.2, 14.4, 1.6)
    reg.blend("#2B5FD9" if not ember else "#D95B4B", mk.arr(blur=0.42 * S), "normal")
    reg.composite(canvas)
    draw_text(canvas, c["title"], F_CTITLE, x + BODY_PAD + 9.0, base_title, P["ink"], anchor="ls", tracking=0.25)
    # body
    for i, line_txt in enumerate(lines):
        draw_text(canvas, line_txt, F_BODY, x + BODY_PAD, y + BODY_BASE_REL + i * BODY_LH, "#22344F", anchor="ls")


# ==========================================================================
# compact motto ribbon (28 px) with scaled 御猫 medallion
# ==========================================================================
def draw_cat_medallion_k(canvas, cx, cy, r=10.8):
    u = r / 15.0
    R = r + 3.5
    reg = Region(cx - R, cy - R, 2 * R, 2 * R + 3)
    X, Y = reg.grid()
    mk = MK(reg); mk.circle(cx, cy, r); m0 = mk.arr(blur=0.45 * S)
    sh = shift(blur_arr(m0, 1.6 * S), 0.4, 1.4)
    reg.blend("#7A2A3A", clamp01(sh * 1.5) * 0.24, "normal")
    reg.blend("#7E2632", dilate(m0, 0.65) * 0.90, "normal")
    ty = clamp01((Y - (cy - r)) / (2 * r))
    ringc = grad_map(ty, [(0.0, "#FF9C88"), (0.35, "#EE6E62"), (0.7, "#CE4353"), (1.0, "#A62C42")])
    reg.blend(ringc, m0, "normal")
    mk2 = MK(reg); mk2.circle(cx, cy, r - 2.2 * u); reg.blend("#FFFDFB", mk2.arr(blur=0.45 * S), "normal")
    mk3 = MK(reg); mk3.circle(cx, cy, r - 3.9 * u); m2 = mk3.arr(blur=0.45 * S)
    disc = grad_map(ty, [(0.0, "#3E78E6"), (0.45, "#2557C4"), (1.0, "#153B92")])
    gloss = np.exp(-((((X - cx) + (Y - cy) * 0.9 + 3.4 * u) / (5.4 * u)) ** 2)) * ((X - cx) + (Y - cy) < 2 * u)
    disc = disc + rgb("#BFDBFF") * (gloss * 0.26)[..., None]
    reg.blend(clamp01(disc), m2, "normal")

    def P(pts):
        return [(cx + px * u, cy + py * u) for px, py in pts]

    # white cat face
    mk_cat = MK(reg)
    mk_cat.poly(P([(-7.4, 1.4), (-7.0, -5.6), (-2.2, -2.4)]))
    mk_cat.poly(P([(7.4, 1.4), (7.0, -5.6), (2.2, -2.4)]))
    mk_cat.d.ellipse([reg.lx(cx - 7.6 * u), reg.ly(cy - 2.6 * u), reg.lx(cx + 7.6 * u), reg.ly(cy + 8.0 * u)], fill=255)
    mk_cat.d.ellipse([reg.lx(cx - 6.2 * u), reg.ly(cy + 1.0 * u), reg.lx(cx + 6.2 * u), reg.ly(cy + 8.6 * u)], fill=255)
    catm = mk_cat.arr(blur=0.42 * S)
    reg.blend("#EAF3FF", catm, "normal")
    shade = clamp01(((X - cx) * 0.5 + (Y - cy) * 0.85) / (8.0 * u))
    reg.blend("#A9C8F2", catm * shade * 0.55, "normal")
    # eyes
    for sgn in (-1, 1):
        mk_e = MK(reg)
        mk_e.d.ellipse([reg.lx(cx + sgn * 3.1 * u - 1.35 * u), reg.ly(cy + 1.55 * u - 1.05 * u),
                        reg.lx(cx + sgn * 3.1 * u + 1.35 * u), reg.ly(cy + 1.55 * u + 1.05 * u)], fill=255)
        reg.blend("#16357E", mk_e.arr(blur=0.38 * S) * 0.96, "normal")
        mk_g = MK(reg); mk_g.circle(cx + sgn * 3.1 * u - 0.4 * u, cy + 1.2 * u, 0.42 * u)
        reg.blend("#FFFFFF", mk_g.arr(blur=0.32 * S) * 0.95, "normal")
    mk_n = MK(reg); mk_n.poly(P([(-1.05, 3.8), (1.05, 3.8), (0, 4.85)]))
    reg.blend("#E2625A", mk_n.arr(blur=0.32 * S) * 0.95, "normal")
    mk_m = MK(reg)
    mk_m.line(P([(0, 4.85), (0, 5.5)]), 0.40 * u, v=200)
    mk_m.line(P([(0, 5.5), (-1.25, 6.2)]), 0.40 * u, v=200)
    mk_m.line(P([(0, 5.5), (1.25, 6.2)]), 0.40 * u, v=200)
    reg.blend("#3B5FA8", mk_m.arr(blur=0.32 * S) * 0.7, "normal")
    mk_w = MK(reg)
    for sgn in (-1, 1):
        for (y0_, dy_) in [(3.0, -0.9), (4.3, 0.2), (5.5, 1.2)]:
            mk_w.line(P([(sgn * 6.2, y0_), (sgn * 10.4, y0_ + dy_)]), 0.40 * u, v=210)
    reg.blend("#D7E8FF", mk_w.arr(blur=0.32 * S) * 0.85, "normal")
    # crown
    crown = [(-4.2, -3.4), (-4.9, -8.2), (-2.3, -6.2), (-1.0, -9.4), (0.0, -6.9), (1.0, -9.4), (2.3, -6.2), (4.9, -8.2), (4.2, -3.4)]
    mk_k = MK(reg); mk_k.poly(P(crown)); km = mk_k.arr(blur=0.4 * S)
    reg.blend("#7A4E1E", dilate(km, 0.5) * 0.85, "normal")
    kcol = grad_map(clamp01((Y - (cy - 9.6 * u)) / (6.4 * u)), [(0.0, "#FFF8D8"), (0.4, "#FFE08E"), (0.8, "#E6AE55"), (1.0, "#B87A2C")])
    reg.blend(kcol, km, "normal")
    for (kx_, ky_, kr_) in [(-1.0, -9.6, 0.62), (0.0, -9.8, 0.66), (1.0, -9.6, 0.62)]:
        mk_p = MK(reg); mk_p.circle(cx + kx_ * u, cy + ky_ * u, kr_ * u)
        reg.blend("#FFFBE6", mk_p.arr(blur=0.32 * S), "normal")
    # glint on ring
    mk_g = MK(reg); mk_g.poly(P(star_pts(-r * 0.60 / u, -r * 0.62 / u, 1.9, 0.55, 4, 0)))
    reg.blend("#FFFFFF", mk_g.arr(blur=0.38 * S) * 0.7, "normal")
    reg.composite(canvas)


def draw_paw_k(canvas, x, y, s, color="#8FB4E6", alpha=0.85, rot_deg=-18):
    R = 10 * s
    reg = Region(x - R, y - R, 2 * R, 2 * R)
    X, Y = reg.grid()
    ca, sa = math.cos(math.radians(rot_deg)), math.sin(math.radians(rot_deg))
    ux = (X - x) * ca + (Y - y) * sa
    uy = -(X - x) * sa + (Y - y) * ca
    d = np.sqrt((ux / (3.5 * s)) ** 2 + ((uy - 1.7 * s) / (2.8 * s)) ** 2)
    acc = clamp01((1.0 - d) * 6.0 + 0.5)
    for (ox, oy, rr) in [(-3.5, -2.4, 1.4), (-1.2, -4.0, 1.45), (1.3, -4.0, 1.45), (3.6, -2.3, 1.4)]:
        px_ = ox * s * ca - oy * s * sa; py_ = ox * s * sa + oy * s * ca
        dd = np.sqrt((X - (x + px_)) ** 2 + (Y - (y + py_)) ** 2)
        acc = np.maximum(acc, clamp01((rr * s - dd) * S + 0.5))
    reg.blend(color, acc * alpha, "normal")
    reg.composite(canvas)


def draw_motto(canvas, map_blur):
    x, w, h = MX, CW, MOTTO_H
    y = MOTTO_Y
    cy = y + h / 2.0
    R = 10
    reg = Region(x - R, y - R, w + 2 * R, h + 2 * R + 8)
    X, Y = reg.grid()
    m = rounded_mask(reg, x, y, w, h, h / 2, blur=0.5)
    sh = shift(blur_arr(m, 3.2 * S), 0, int(3.0 * S))
    reg.blend("#24509E", clamp01(sh * 1.35) * 0.17, "normal")
    ty = clamp01((Y - y) / h)
    fill = grad_map(ty, [(0.0, "#FFFFFF"), (0.42, "#F3F9FF"), (1.0, "#E2EFFF")])
    heart = np.exp(-(((X - (x + w * 0.5)) / (w * 0.42)) ** 2))
    fill = fill * (0.965 + 0.045 * heart)[..., None]
    fill = fill + rgb("#D9EBFF") * ((1 - np.exp(-(((Y - y - 3.4) / 6.6) ** 2))) * 0.12)[..., None]
    glass = glass_fill(reg, map_blur, clamp01(fill), 0.86)
    reg.blend(clamp01(glass), m, "normal")
    gl = np.exp(-(((Y - y - 2.3) / 1.6) ** 2)) * erode(m, 1.6) * np.exp(-(((X - x - w * 0.36) / (w * 0.36)) ** 2))
    reg.blend("#FFFFFF", clamp01(gl) * 0.85, "normal")
    edge = clamp01(m - erode(m, 1.15))
    bcol = grad_map(np.broadcast_to(ty, (reg.hp, reg.wp)), [(0.0, "#A9C9F5"), (0.45, "#8FB6EC"), (1.0, "#7FA9E4")])
    reg.blend(bcol, edge * 0.96, "normal")
    inner_line = clamp01(erode(m, 2.4) - erode(m, 3.15))
    endw = np.clip(1.0 - np.abs(X - (x + w * 0.5)) / (w * 0.44), 0.25, 1.0)
    reg.blend("#F0A79B", inner_line * endw * 0.72, "normal")
    reg.composite(canvas)

    med_x, med_r = x + 25.0, 10.8
    draw_cat_medallion_k(canvas, med_x, cy, med_r)
    paw_x = x + w - 72.0
    draw_paw_k(canvas, paw_x - 8.0, cy + 2.0, s=0.60, alpha=0.72, rot_deg=-22)
    draw_paw_k(canvas, paw_x + 2.5, cy - 2.2, s=0.64, alpha=0.86, rot_deg=-12)
    draw_text(canvas, "御猫箴言", F_CATLAB, x + w - 13.5, cy + 3.2, "#5F7FA8", anchor="rs", tracking=1.0)
    reg_d = Region(paw_x - 11.0, y + 6.0, 2, h - 12)
    mk = MK(reg_d); mk.line([(paw_x - 10.0, y + 7.0), (paw_x - 10.0, y + h - 7.0)], 0.75, v=200)
    reg_d.blend("#B9D0EE", mk.arr(blur=0.38) * 0.85, "normal")
    reg_d.composite(canvas)

    parts = []
    if MOTTO_HEAD:
        parts.append((MOTTO_HEAD, "#1A43A0"))
    if MOTTO_TAIL:
        parts.append((MOTTO_TAIL, "#C93C4B"))
    if not parts:
        parts = [("", "#1A43A0")]
    gapm = 0.8 if len(parts) > 1 else 0.0
    part_ws = [text_advance(text, F_MOTTO, tracking=0.3) for text, _col in parts]
    total_w = sum(part_ws) + gapm * (len(parts) - 1)
    zone_l = med_x + med_r + 8.0
    zone_r = paw_x - 14.0
    start_x = (zone_l + zone_r) / 2.0 - total_w / 2.0
    base_y = cy + 5.15
    px = start_x
    for (part, col), part_w in zip(parts, part_ws):
        if part:
            draw_text(canvas, part, F_MOTTO, px, base_y, col, anchor="ls", tracking=0.3,
                      shadow=(0.3, 0.9, "#FFFFFF", 0.9, 0.6))
        px += part_w + gapm
    for dxs in (start_x - 8.0, start_x + total_w + 8.0):
        reg3 = Region(dxs - 5, cy - 5, 10, 10)
        mk3 = MK(reg3); mk3.poly(star_pts(dxs, cy + 0.1, 2.4, 0.75, 4, 0))
        reg3.blend("#E0B56E", mk3.arr(blur=0.38 * S) * 0.95, "normal")
        reg3.composite(canvas)


# ==========================================================================
# compact section header
# ==========================================================================
def draw_section_header(canvas, y=SEC_Y):
    x = MX
    cy = y + 7.9
    reg = Region(x - 2, y - 2, 24, 24)
    m = rounded_mask(reg, x, y, 16.0, 16.0, 4.6, blur=0.45)
    X, Y = reg.grid()
    ty = clamp01((Y - y) / 16.0)
    fill = grad_map(ty, [(0.0, "#4C86F2"), (0.45, "#2B5FD9"), (1.0, "#1B44AE")])
    sh = shift(blur_arr(m, 1.3 * S), 0, int(1.2 * S))
    reg.blend("#1B459E", clamp01(sh * 1.4) * 0.28, "normal")
    reg.blend(fill, m, "normal")
    gl = np.exp(-(((Y - y - 1.8) / 1.2) ** 2)) * erode(m, 0.8)
    reg.blend("#FFFFFF", clamp01(gl) * 0.35, "normal")
    mk = MK(reg); mk.poly(star_pts(x + 8.0, y + 8.0, 4.7, 1.4, 4, 0)); mk.circle(x + 8.0, y + 8.0, 0.95)
    reg.blend("#FFFFFF", mk.arr(blur=0.4 * S) * 0.97, "normal")
    reg.composite(canvas)

    tx = x + 22.0
    draw_text(canvas, SECTION_TITLE, F_SEC, tx, y + 14.2, P["ink"], anchor="ls", tracking=0.3)
    title_right = tx + text_advance(SECTION_TITLE, F_SEC, tracking=0.3)
    reg = Region(title_right + 2, y - 2, 12, 22)
    mk = MK(reg); mk.line([(title_right + 7.6, y + 1.8), (title_right + 7.6, y + 14.6)], 0.9, v=230)
    reg.blend("#C3D4EA", mk.arr(blur=0.42) * 0.95, "normal")
    reg.composite(canvas)
    sub_x = title_right + 13.6
    draw_text(canvas, SECTION_SUB, F_SEC_SUB, sub_x, y + 14.0, P["muted"], anchor="ls", tracking=0.45)
    sub_right = sub_x + text_advance(SECTION_SUB, F_SEC_SUB, tracking=0.45)
    en_w = text_advance(SECTION_EN, F_EN, tracking=1.9)
    en_x = x + CW - en_w
    draw_text(canvas, SECTION_EN, F_EN, en_x, y + 14.1, "#6E8BB4", anchor="ls", tracking=1.9)
    xa, xb = sub_right + 10, en_x - 10
    if xb - xa > 16:
        reg = Region(xa - 2, cy - 5, xb - xa + 4, 10)
        X, Y = reg.grid()
        u = clamp01((X - xa) / (xb - xa))
        band = clamp01(1.0 - np.abs(Y - (cy + 0.2)) / 0.5) * clamp01(np.sin(np.pi * u)) ** 0.55
        reg.blend("#A9C1E0", band * 0.72, "normal")
        for xe in (xa, xb):
            mk = MK(reg); mk.poly(star_pts(xe, cy + 0.2, 1.7, 0.55, 4, 0))
            reg.blend("#8FB0DA", mk.arr(blur=0.4 * S) * 0.95, "normal")
        reg.composite(canvas)
    return y + 16.0


# ==========================================================================
# compact row badges (drawn natively at r = 10.4)
# ==========================================================================
def draw_row_icon_k(canvas, kind, cx, cy, r=10.4):
    u = r / 15.4
    R = r + 5
    reg = Region(cx - R, cy - R, 2 * R, 2 * R + 3)
    X, Y = reg.grid()
    if kind == "ring":
        dark, main, light, glowc = "#1C45A6", "#2B5FD9", "#5B92F4", "#2B5FD9"
    elif kind == "dove":
        dark, main, light, glowc = "#0A6355", "#0E8B75", "#35BBA3", "#0B7A68"
    else:
        dark, main, light, glowc = "#A52A38", "#D24C50", "#F58A72", "#D95B4B"
    mk = MK(reg); mk.circle(cx, cy, r)
    m = mk.arr(blur=0.5 * S)
    sh = shift(blur_arr(m, 1.8 * S), 0, int(1.8 * S))
    reg.blend(glowc, clamp01(sh * 1.5) * 0.28, "normal")
    t = clamp01(((X - cx) * 0.55 + (Y - cy) * 0.85) / (2.3 * r) + 0.5)
    reg.blend(grad_map(t, [(0.0, light), (0.38, main), (1.0, dark)]), m, "normal")
    rim = clamp01(m - erode(m, 0.9))
    reg.blend(mix(light, "#FFFFFF", 0.45), rim * 0.80, "normal")
    gloss = np.exp(-((((X - cx) + (Y - cy) * 0.8 + 3.4 * u) / (4.4 * u)) ** 2)) * ((X - cx) + (Y - cy) < 2.6 * u)
    reg.blend("#FFFFFF", clamp01(gloss * m) * 0.30, "normal")

    def P(pts):
        return [(cx + px * u, cy + py * u) for px, py in pts]

    if kind == "ring":
        mk1 = MK(reg)
        box = [reg.lx(cx - 9.0 * u), reg.ly(cy - 9.0 * u), reg.lx(cx + 9.0 * u), reg.ly(cy + 9.0 * u)]
        wdt = max(1, int(round(1.85 * u * S)))
        mk1.d.arc(box, -58, 122, fill=255, width=wdt)
        mk1.d.arc(box, 128, 292, fill=255, width=wdt)
        reg.blend("#FFFFFF", mk1.arr(blur=0.4 * S) * 0.97, "normal")
        for ang_deg in (122, 292):
            a = math.radians(ang_deg)
            tip = (math.cos(a) * 10.6, math.sin(a) * 10.6)
            tx_, ty_ = -math.sin(a), math.cos(a)
            nx_, ny_ = math.cos(a), math.sin(a)
            p1 = (tip[0] - tx_ * 3.9 + nx_ * 2.9, tip[1] - ty_ * 3.9 + ny_ * 2.9)
            p2 = (tip[0] - tx_ * 3.9 - nx_ * 2.9, tip[1] - ty_ * 3.9 - ny_ * 2.9)
            mk = MK(reg); mk.poly(P([tip, p1, p2]))
            reg.blend("#FFFFFF", mk.arr(blur=0.4 * S), "normal")
        from .guide_heraldry import shield_points
        pts = shield_points(cx, cy - 6.1 * u, 9.2 * u, 11.8 * u)
        mk2 = MK(reg); mk2.poly(pts); sm = mk2.arr(blur=0.4 * S)
        reg.blend("#123C92", dilate(sm, 0.45) * 0.85, "normal")
        reg.blend(grad_map(clamp01((Y - (cy - 6.1 * u)) / (12.0 * u)), [(0, "#FFF9E0"), (0.5, "#FFE6A8"), (1, "#E7BC72")]), sm, "normal")
        mk3 = MK(reg); mk3.poly(P([(0, -1.6), (2.5, 0.6), (1.3, 1.9), (0, 0.8), (-1.3, 1.9), (-2.5, 0.6)]))
        reg.blend("#2B5FD9", mk3.arr(blur=0.35 * S) * 0.85, "normal")
    elif kind == "dove":
        tail = [(-3.6, 0.2), (-9.8, -2.4), (-8.2, 0.1), (-11.2, 1.9), (-7.2, 2.2), (-8.8, 4.6), (-3.4, 2.9)]
        body = [(5.6, 0.6), (7.9, -1.2), (8.9, 0.2), (7.0, 2.6), (3.0, 4.4), (-2.4, 4.2), (-5.0, 2.2), (-2.0, 0.4)]
        wing = [(-0.6, -0.2), (-3.2, -8.6), (-0.6, -7.0), (1.0, -10.6), (2.6, -6.8), (4.8, -8.6), (3.8, -3.6), (1.6, -1.0)]
        head = [(4.8, -1.4), (7.2, -3.0), (9.2, -2.2), (9.4, -0.4), (7.0, 1.0), (4.8, 1.0)]
        beak = [(8.8, -1.6), (11.4, -0.4), (8.9, 0.2)]
        mk = MK(reg)
        for p_ in (tail, body, wing, head, beak):
            mk.poly(P(p_))
        mk.d.ellipse([reg.lx(cx - 5.2 * u), reg.ly(cy - 3.2 * u), reg.lx(cx + 5.8 * u), reg.ly(cy + 3.5 * u)], fill=255)
        mm = mk.arr(blur=0.42 * S)
        reg.blend("#064A40", dilate(mm, 0.45) * 0.55, "normal")
        gty = clamp01((Y - (cy - 10.5 * u)) / (17.0 * u))
        dcol = grad_map(gty, [(0, "#FFFFFF"), (0.45, "#F6FDFF"), (1.0, "#CFEFE8")])
        reg.blend(dcol, mm, "normal")
        mk_e = MK(reg); mk_e.circle(cx + 7.6 * u, cy - 1.4 * u, 0.58 * u)
        reg.blend("#0A6355", mk_e.arr(blur=0.32 * S) * 0.95, "normal")
        mk_f = MK(reg)
        for (x0, y0, x1, y1) in [(-0.6, -2.4, -0.2, -6.8), (1.0, -1.6, 1.8, -6.8), (2.4, -1.6, 3.2, -5.4)]:
            mk_f.line(P([(x0, y0), (x1, y1)]), 0.42 * u, v=200)
        reg.blend("#5FA89A", mk_f.arr(blur=0.32 * S) * 0.55, "normal")
        mk_s = MK(reg); mk_s.line(P([(11.2, 0.4), (13.4, 5.0)]), 0.72 * u, v=255)
        reg.blend("#FFF3C8", mk_s.arr(blur=0.38 * S) * 0.95, "normal")
        for (x0, y0) in [(10.9, 2.4), (12.3, 3.3), (13.0, 5.2), (13.9, 3.8)]:
            mk_d = MK(reg); mk_d.circle(cx + x0 * u, cy + y0 * u, 1.08 * u)
            reg.blend("#FFF3C8", mk_d.arr(blur=0.36 * S) * 0.95, "normal")
    else:
        mk = MK(reg)
        mk.line(P([(-10.2, 2.2), (10.2, 2.2)]), 1.85 * u, v=255)
        for tx_ in (-10.2, -5.0, 0.2, 5.4, 10.2):
            mk.line(P([(tx_, -0.8), (tx_, 2.2)]), 0.85 * u, v=255)
        reg.blend("#FFFFFF", mk.arr(blur=0.4 * S) * 0.95, "normal")
        kx, ky = -1.4, 2.0
        mk_k = MK(reg); mk_k.circle(cx + kx * u, cy + ky * u, 4.5 * u); km = mk_k.arr(blur=0.42 * S)
        reg.blend("#8E2030", dilate(km, 0.55) * 0.95, "normal")
        kcol = grad_map(clamp01(((X - (cx + kx * u)) + (Y - (cy + ky * u))) / (9.6 * u) + 0.5),
                        [(0, "#FFFBDF"), (0.35, "#FFE28A"), (0.72, "#FFA650"), (1, "#E1603F")])
        reg.blend(kcol, km, "normal")
        paint_dot(reg, cx + (kx - 1.35) * u, cy + (ky - 1.45) * u, 0.95 * u, "#FFFFFF", 0.92)
        mk_s = MK(reg); mk_s.poly(P([(kx, -5.4), (kx + 1.7, -2.2), (kx, -0.9), (kx - 1.7, -2.2)]))
        reg.blend("#FFE9B0", mk_s.arr(blur=0.4 * S) * 0.96, "normal")
    reg.composite(canvas)


def row_h(n: int) -> int:
    return round(n * ROW_LH + 6.8)


def draw_factors(canvas, rows_lay, map_blur):
    x, w = MX, CW
    accents = [("#2B5FD9", "#1B47A8", "#6EA0F5"), ("#0E8B75", "#0A6F5D", "#3CC2A8"), ("#D95B4B", "#B5303C", "#F58C7C")]
    kinds = ["ring", "dove", "slider"]
    yy = ROWS_Y
    for i, (label, body, toks, lines) in enumerate(rows_lay):
        n = len(lines)
        h = row_h(n)
        acc, acc_dark, acc_light = accents[i % len(accents)]
        R = 8
        reg = Region(x - R, yy - R, w + 2 * R, h + 2 * R + 8)
        X, Y = reg.grid()
        m = rounded_mask(reg, x, yy, w, h, 10.0, blur=0.5)
        sh = shift(blur_arr(m, 2.8 * S), 0, int(2.2 * S))
        reg.blend("#1E4694", clamp01(sh * 1.4) * 0.13, "normal")
        sh2 = shift(blur_arr(m, 1.0 * S), 0, int(0.9 * S))
        reg.blend("#1E3F7E", clamp01(sh2 * 1.5) * 0.08, "normal")
        ty = clamp01((Y - yy) / h)
        base = grad_map(ty, [(0.0, "#FFFFFF"), (0.55, "#FCFDFF"), (1.0, "#F7FAFF")])
        gl = np.exp(-(((X - (x + 27)) / 44.0) ** 2 + ((Y - (yy + h / 2)) / (h * 0.8)) ** 2))
        base = base + rgb(acc) * (gl * 0.10)[..., None]
        glass = glass_fill(reg, map_blur, clamp01(base), 0.90)
        reg.blend(clamp01(glass), m, "normal")
        edge = clamp01(m - erode(m, 0.95))
        reg.blend("#D2E0F3", edge * 0.95, "normal")
        hi = np.exp(-(((Y - yy - 1.2) / 0.7) ** 2)) * erode(m, 0.95)
        reg.blend("#FFFFFF", clamp01(hi) * 0.95, "normal")
        mk_bar = MK(reg); mk_bar.rrect(x + 6.5, yy + 6.2, 2.9, h - 12.4, 1.45)
        reg.blend(grad_map(clamp01((Y - yy) / h), [(0, acc_light), (0.5, acc), (1, acc_dark)]), mk_bar.arr(blur=0.4 * S) * 0.95, "normal")
        reg.composite(canvas)

        draw_row_icon_k(canvas, kinds[i % len(kinds)], x + 26.5, yy + h / 2.0, r=10.4)
        pen_x = x + ROW_TEXT_OFFSET
        ink_h = (n - 1) * ROW_LH + 13.6
        top_pad = (h - ink_h) / 2.0
        base_y = yy + top_pad + 10.8
        for li, ln in enumerate(lines):
            px = pen_x
            by = base_y + li * ROW_LH
            for (txt, kind, tw) in ln:
                if kind == "label":
                    col, f = acc_dark, F_LABEL
                elif kind == "sep":
                    col, f = "#9BAEC6", F_ROW
                else:
                    col, f = "#22344F", F_ROW
                if txt != " ":
                    draw_text(canvas, txt, f, px, by, col, anchor="ls")
                px += tw
        yy += h + ROW_GAP
    return yy - ROW_GAP


# ==========================================================================
# compact frosted footer strip over the chart
# ==========================================================================
def draw_book_icon_k(canvas, x, y, color="#6E8BB4", s=0.62, alpha=0.95):
    reg = Region(x - 9 * s, y - 8 * s, 18 * s, 16 * s)
    lx, ly = reg.lx(x), reg.ly(y)

    def P(pts):
        return [(lx + px * s * S, ly + py * s * S) for px, py in pts]

    left = [(-7.4, -4.6), (-2.6, -5.6), (-0.5, -4.4), (-0.5, 4.4), (-2.8, 3.4), (-7.4, 4.2)]
    right = [(7.4, -4.6), (2.6, -5.6), (0.5, -4.4), (0.5, 4.4), (2.8, 3.4), (7.4, 4.2)]
    mk = MK(reg); mk.poly(P(left)); mk.poly(P(right))
    m = mk.arr(blur=0.4 * S)
    reg.blend("#FFFFFF", dilate(m, 0.55) * 0.65, "normal")
    reg.blend(color, m * alpha, "normal")
    mk2 = MK(reg)
    for sgn in (-1, 1):
        for k, yy_ in enumerate([-2.6, -0.7, 1.2]):
            mk2.line(P([(sgn * 2.4, yy_ + 0.2), (sgn * (5.6 - k * 0.6), yy_ - 0.3)]), 0.52 * s, v=220)
    reg.blend("#FFFFFF", mk2.arr(blur=0.32) * 0.72, "normal")
    reg.composite(canvas)


def draw_footer(canvas, map_blur):
    x, w, y, h = MX, CW, FOOT_Y, FOOT_H
    cy = y + h / 2.0
    R = 8
    reg = Region(x - R, y - R, w + 2 * R, h + 2 * R + 6)
    m = rounded_mask(reg, x, y, w, h, h / 2, blur=0.5)
    sh = shift(blur_arr(m, 2.4 * S), 0, int(1.8 * S))
    reg.blend("#24509E", clamp01(sh * 1.35) * 0.14, "normal")
    fill = grad_map(np.broadcast_to(clamp01(((np.arange(reg.hp, dtype=np.float32)[:, None] + reg.yp) / S - y) / h), (reg.hp, reg.wp)),
                    [(0.0, "#FFFFFF"), (1.0, "#F1F7FF")])
    glass = glass_fill(reg, map_blur, fill, 0.84)
    reg.blend(clamp01(glass), m, "normal")
    edge = clamp01(m - erode(m, 0.95))
    reg.blend("#BBD1EE", edge * 0.95, "normal")
    gl = np.exp(-(((np.arange(reg.hp, dtype=np.float32)[:, None] + reg.yp) / S - y - 1.3) / 0.8) ** 2) * erode(m, 0.95)
    reg.blend("#FFFFFF", clamp01(gl) * 0.9, "normal")
    reg.composite(canvas)

    base_y = y + 14.35
    pend_w = text_advance(DETAIL_PENDING, F_PENDING, tracking=0.15)
    det_w = text_advance(DETAIL, F_DETAIL, tracking=0.3)
    icon_w = 9.5; gap1 = 3.2
    right_total = icon_w + gap1 + det_w + ((0.6 + pend_w) if DETAIL_PENDING else 0.0)
    rx = x + w - 14.0 - right_total
    draw_book_icon_k(canvas, rx + 4.8, base_y - 3.7, color="#2B5FD9", s=0.70, alpha=0.96)
    draw_text(canvas, DETAIL, F_DETAIL, rx + icon_w + gap1, base_y, "#1B47A8", anchor="ls", tracking=0.3)
    if DETAIL_PENDING:
        draw_text(canvas, DETAIL_PENDING, F_PENDING, rx + icon_w + gap1 + det_w + 0.6, base_y - 0.1, "#6C83A1", anchor="ls", tracking=0.15)
    draw_book_icon_k(canvas, x + 14.5 + 4.6, base_y - 3.8, color="#6E8BB4", s=0.70, alpha=0.95)
    draw_text(canvas, SOURCE, F_FOOT, x + 14.5 + 10.0, base_y, "#4E6586", anchor="ls", tracking=0.15)
    src_right = x + 24.5 + text_advance(SOURCE, F_FOOT, tracking=0.15)
    return src_right, rx


# ==========================================================================
# public API — cached chart, uncached QA render
# ==========================================================================
def _wrap_body(text: str, font: Any, max_w: float) -> list[str]:
    lines: list[str] = []
    for paragraph in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not paragraph.strip():
            continue
        lines.extend(wrap_plain(paragraph.strip(), font, max_w))
    return lines or [""]


def _render_master(guide: dict[str, Any]) -> tuple[Image.Image, dict[str, Any]]:
    """Paint once under the content lock and return (3x RGB master, meta)."""
    with _RENDER_LOCK:
        _apply_guide(guide if isinstance(guide, dict) else {})
        card_lines = [_wrap_body(c["body"], F_BODY, CARD_W - 2 * BODY_PAD) for c in CARD_COPY]
        rows_lay = layout_factors()
        rows_end = ROWS_Y + sum(row_h(len(r[3])) + ROW_GAP for r in rows_lay) - ROW_GAP

        canvas, map_blur = build_map_background()
        px0, px1, pwid = draw_title_pill(canvas)
        for i in range(2):
            draw_card(canvas, i, card_lines[i], map_blur)
        draw_motto(canvas, map_blur)
        draw_section_header(canvas)
        draw_factors(canvas, rows_lay, map_blur)
        draw_footer(canvas, map_blur)

        arr = (clamp01(canvas) * 255.0 + 0.5).astype(np.uint8)
        master = Image.fromarray(arr, "RGB")

        blocks: list[dict[str, Any]] = []

        def block(block_id: str, kind: str, text: str, lines: Sequence[str] | None = None,
                  **extra: Any) -> None:
            entry: dict[str, Any] = {
                "id": block_id, "kind": kind, "text": text,
                "lines": [{"text": line} for line in (lines if lines is not None else [text])],
            }
            entry.update(extra)
            blocks.append(entry)

        block("masthead:title", "masthead_title", TITLE)
        block("masthead:subtitle", "masthead_subtitle", SUBTITLE)
        for idx, card in enumerate(CARD_COPY):
            block(f"card:{idx}:tag", "card_tag", card["tag"])
            block(f"card:{idx}:numeral", "card_numeral", card["numeral"])
            block(f"card:{idx}:title", "card_title", card["title"])
            block(f"card:{idx}:formula", "card_formula", card["formula"])
            block(f"card:{idx}:body", "card_body", card["body"], card_lines[idx],
                  rect=[CARD_X[idx] + BODY_PAD, CARD_Y + BODY_BASE_REL, CARD_W - 2 * BODY_PAD,
                        len(card_lines[idx]) * BODY_LH], font_px=BODY_SIZE)
        motto_lines = [p for p in (MOTTO_HEAD, MOTTO_TAIL) if p]
        block("cute_line", "motto", MOTTO, motto_lines)
        block("factors_title", "section_title", SECTION_TITLE)
        block("factors_caption", "section_caption", SECTION_SUB)
        for idx, (_label, _text, _tokens, lines) in enumerate(rows_lay):
            label_txt, body_txt = FACTORS[idx]
            flat_lines = ["".join(tok[0] for tok in line).strip() for line in lines]
            block(f"factor:{idx}:label", "factor_label", label_txt)
            block(f"factor:{idx}:text", "factor_text", body_txt, flat_lines)
        block("source_line", "source_line", SOURCE)
        block("link.label", "link_label", DETAIL)
        link = guide.get("link") if isinstance(guide, dict) and isinstance(guide.get("link"), dict) else {}
        note = str(link.get("note") or "暂未接入").strip()
        block("link.note", "link_note", note)

        meta: dict[str, Any] = {
            "engine": "guide_chart/porcelain-sea-chart",
            "width": W, "height": H, "scale": S,
            "theme": str((guide or {}).get("theme", "light")) if isinstance(guide, dict) else "light",
            "blocks": blocks, "decor": [],
            "layout": {
                "masthead_top": 5.0, "masthead_bottom": 41.0,
                "cards_top": CARD_Y, "cards_bottom": CARD_Y + CARD_H,
                "cards": [{"top": CARD_Y, "height": CARD_H, "x": CARD_X[i], "width": CARD_W} for i in range(2)],
                "motto_top": MOTTO_Y, "motto_bottom": MOTTO_Y + MOTTO_H,
                "factors_heading_top": SEC_Y, "rows_top": ROWS_Y, "rows_bottom": rows_end,
                "footer_top": FOOT_Y, "footer_bottom": FOOT_Y + FOOT_H,
                "card_body_lines": [len(x) for x in card_lines],
                "factor_lines": [len(r[3]) for r in rows_lay],
                "title_pill": [round(px0, 2), round(px1, 2), round(pwid, 2)],
            },
            "fonts": {"sans": FT, "serif": FS, "formula": "BOOKOSB.TTF"},
        }
        return master, meta


def render_guide_with_meta(guide: dict[str, Any], width: int = 614, theme: dict[str, Any] = LIGHT,
                           output_scale: int = 1) -> tuple[Image.Image, dict[str, Any]]:
    """Render the guide page and return (RGB image, QA metadata).

    ``output_scale=1`` returns logical-size pixels; ``2`` returns a 2× image.
    Non-614 widths resample the approved 614-wide composition proportionally.
    No rendered result is cached here: map artwork and fonts are the only shared
    caches, so caller-visible pixels are always freshly produced.
    """
    t0 = time.perf_counter()
    width = int(width)
    scale_out = int(output_scale)
    if width <= 0 or scale_out <= 0:
        raise ValueError("width and output_scale must be positive")
    master, meta = _render_master(guide)
    t_paint = time.perf_counter() - t0
    logical = master.resize((W, H), Image.Resampling.LANCZOS)
    if scale_out == 1:
        out = logical if width == W else logical.resize(
            (width, max(1, round(H * width / W))), Image.Resampling.LANCZOS)
    else:
        out = master.resize((W * scale_out, H * scale_out), Image.Resampling.LANCZOS)
        if width != W:
            out = out.resize((width * scale_out, max(1, round(H * scale_out * width / W))),
                             Image.Resampling.LANCZOS)
    out = out.convert("RGB")
    logical_h = max(1, round(H * width / W))
    meta.update({
        "width": out.width, "height": out.height,
        "logical_width": width, "logical_height": logical_h,
        "theme": str((theme or {}).get("name") or "light") if isinstance(theme, dict) else "light",
        "output_scale": scale_out,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "paint_ms": round(t_paint * 1000.0, 1),
    })
    return out, meta


def _json_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))


# ==========================================================================
# P0-01: shipped default page (614 x 475, LIGHT, current guide_view copy)
# ==========================================================================
# The production guide page is always cm.guide_view(model) at 614 px with the
# LIGHT theme.  A byte-exact PNG of that approved render ships in
# ``eu4overlay/assets`` so the first open of page 4 only verifies + decodes a
# picture.  Everything else (other widths, themes, edited copy, a missing or
# damaged file) falls back to the live renderer below.
#
# Fingerprints are recorded here as code constants on purpose (no manifest
# read, no extra dependency):
#   * GUIDE_RENDERER_VERSION identifies the painting code.  Bump it whenever a
#     renderer change could alter default pixels, regenerate the asset with
#     ``tools/generate_guide_asset.py`` and update the constants below; until
#     then the old ``GUIDE_ASSET_RENDERER_VERSION`` no longer matches and the
#     page is painted dynamically.
#   * GUIDE_ASSET_GUIDE_SHA256 = sha256 of the canonical guide JSON passed to
#     the renderer (here: the shipped ``coalition_model.guide_view`` copy).
#   * GUIDE_ASSET_THEME_SHA256 = sha256 of the canonical LIGHT theme JSON.
#   * GUIDE_ASSET_PIXEL_SHA256 = sha256 of the decoded RGB pixels; it equals
        #     the frozen dynamic-render SHA (42a693b2...) so the asset is pixel-for-
#     pixel the approved page.
#   * GUIDE_ASSET_FILE_SHA256 = sha256 of the PNG file bytes (integrity).
GUIDE_RENDERER_VERSION = "r2"
GUIDE_ASSET_FILENAME = "guide_page_light_614_r2.png"
GUIDE_ASSET_RENDERER_VERSION = "r2"
GUIDE_ASSET_WIDTH = 614
GUIDE_ASSET_HEIGHT = 475
GUIDE_ASSET_DIR = Path(__file__).resolve().parent / "assets"
GUIDE_ASSET_GUIDE_SHA256 = "8418e40da20d902c7cf52bb789e29fc93e03c372efb158fb0ad06fde54021f1f"
GUIDE_ASSET_THEME_SHA256 = "c2612f9832a325c6f1ebb843645aea45b9337dfa2c3d16ec81642800b3f5666f"
GUIDE_ASSET_PIXEL_SHA256 = "42a693b265c8f26ac39fce3bfc33258088f11d06e1d6af0e6a668d1ae15d4f54"
GUIDE_ASSET_FILE_SHA256 = "f6d80802409a274b315a7445a13f3dec667d02352aff769edc4625b3aca48d8d"


def _shipped_guide_asset(guide_key: str, width: int, theme_key: str) -> Image.Image | None:
    """Return the decoded shipped default page, or ``None`` to paint live.

    The asset is only served when renderer version, width, canonical guide
    JSON and canonical theme JSON all match the recorded fingerprints AND the
    PNG file hash, format, mode, dimensions and decoded pixel hash verify.
    Any mismatch, missing file or decode error means "fall back to dynamic".
    """
    try:
        if GUIDE_ASSET_RENDERER_VERSION != GUIDE_RENDERER_VERSION:
            return None
        if int(width) != GUIDE_ASSET_WIDTH:
            return None
        if hashlib.sha256(guide_key.encode("utf-8")).hexdigest() != GUIDE_ASSET_GUIDE_SHA256:
            return None
        if hashlib.sha256(theme_key.encode("utf-8")).hexdigest() != GUIDE_ASSET_THEME_SHA256:
            return None
        raw = (GUIDE_ASSET_DIR / GUIDE_ASSET_FILENAME).read_bytes()
        if hashlib.sha256(raw).hexdigest() != GUIDE_ASSET_FILE_SHA256:
            return None
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format != "PNG" or probe.size != (GUIDE_ASSET_WIDTH, GUIDE_ASSET_HEIGHT) or probe.mode != "RGB":
                return None
            probe.load()
            img = probe.convert("RGB")
        if img.size != (W, H) or img.mode != "RGB":
            return None
        if hashlib.sha256(img.tobytes()).hexdigest() != GUIDE_ASSET_PIXEL_SHA256:
            return None
        return img
    except Exception:
        return None


@lru_cache(maxsize=8)
def _render_cached(guide_key: str, width: int, theme_key: str) -> Image.Image:
    # P0-01: the approved default page is decoded from the bundled PNG; every
    # other key (or any asset problem) paints live through the QA renderer.
    shipped = _shipped_guide_asset(guide_key, width, theme_key)
    if shipped is not None:
        return shipped
    guide = json.loads(guide_key)
    theme = json.loads(theme_key)
    img, _meta = render_guide_with_meta(guide, width=width, theme=theme, output_scale=1)
    return img


def render_guide_chart(guide: dict[str, Any], width: int = 614, theme: dict[str, Any] = LIGHT) -> Image.Image:
    """Return a defensive copy of the cached logical-size chart illustration.

    Cache key = exact canonical guide JSON + width + theme JSON (8 entries).
    Any copy change invalidates the key; each caller gets its own image.
    A key miss first tries the verified shipped PNG for the approved default
    (614 px / LIGHT / current guide_view copy); everything else is painted by
    :func:`render_guide_with_meta`, which itself always renders live.
    """
    key = _json_key(guide if isinstance(guide, dict) else {})
    tkey = _json_key(theme if isinstance(theme, dict) else LIGHT)
    return _render_cached(key, int(width), tkey).copy()


def render_guide_page(guide: dict[str, Any], width: int = 614, theme: dict[str, Any] = LIGHT) -> Image.Image:
    """Alias of :func:`render_guide_chart` (name used by ``charts``)."""
    return render_guide_chart(guide, width=width, theme=theme)


@lru_cache(maxsize=256)
def _font(kind: str, px: int, spacing: float = 0.0) -> Any:
    """Compatibility font probe for path-discovery checks."""
    files = {
        "cn": "msyh.ttc", "cn_b": "msyhbd.ttc", "cn_l": "msyhl.ttc",
        "num": "bahnschrift.ttf", "num_sb": "bahnschrift.ttf", "num_b": "bahnschrift.ttf",
    }
    return get_font(files.get(kind, kind), float(max(1, int(px))), scale=1)


def prewarm() -> None:
    """Optionally prebuild the cached procedural chart layer (in-memory only)."""
    _cached_map_background()


__all__ = [
    "render_guide_with_meta", "render_guide_chart", "render_guide_page", "prewarm",
]
