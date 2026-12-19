"""3D smooth clear-glass ring for the strength chart - v3-A "琉璃清透".

This is the glass-finish refinement of the smooth v2 vector ring.  The
geometry is unchanged from v2-A (no ridge, no facets, no valleys, no chrome
strips); only the material adds the glass look back:

* the tube cross-section is a single **continuous superellipse** (exponent
  2.2): plump, rounded, no ridge, no valleys, no chrome lips, no flat crown;
* the ring is tessellated densely (about 2.6 degrees along the circumference
  and 48 steps around the tube, ~6 400 quads) and every quad is shaded with
  the **smooth analytic surface normal** at its centre.  The v3 glass shader
  adds a wide glassy gloss, crisp clear-coat glints from the warm key and cool
  fill lights, a translucent inner body glow, and Schlick-Fresnel reflection
  of a soft studio environment (cool sky at grazing angles plus a broad warm
  reflection ribbon).  There are no hard window panes or metallic bands;
* a lighter **soft-focus pass** (RGB blur + blurred alpha mask, sigma 1.35px)
  melts the remaining per-quad steps while keeping the wet-glass highlights
  crisp.  The pass is composited over the real backdrop so the silhouette and
  the thin slice seams stay clean and softly anti-aliased;
* slice separators are narrow (1.4 deg) openings with plain dark-glaze recess
  caps (single flat polygons, no fan-facets, no chrome); at rest they read as
  delicate grooves between the colours;
* hover still pops a slice out radially + upwards; the empty state is a smooth
  frosted-glass ice-blue ring with a cool clear-coat rim and no facets or
  ridges whatsoever.

API is identical to the faceted ring::

    img = render_ring(dist, size=320, yaw=0.0, elev=52.0, theme=LIGHT, hover=None)
    idx = pick_ring(dist, x, y, size=320, yaw=0.0, elev=52.0, theme=LIGHT)

Layout constants (CAM_DIST, FILL, EXTENT_HALF, Y_SHIFT, R_IN, R_OUT) are kept
from v1 so the card's ``decor.ring_center_overlay`` readout stays aligned in
the centre hole at the hero pose (hole centre x=50%, y~44.3%).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Sequence

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

# --------------------------------------------------------------------------- theme
try:  # works when the repository root is on sys.path
    from eu4overlay.theme import LIGHT as _OVERLAY_LIGHT  # type: ignore
except Exception:  # pragma: no cover - standalone fallback
    _OVERLAY_LIGHT = None

_FALLBACK_LIGHT = {
    "surface": "#F8FAFE",
    "accent": "#2B5FD9",
    "neutral": "#8A99AD",
    "text": "#13213A",
    "muted": "#5F7592",
    "border": "#BDD0EA",
}
LIGHT: dict[str, str] = dict(_OVERLAY_LIGHT) if _OVERLAY_LIGHT else dict(_FALLBACK_LIGHT)

# --------------------------------------------------------------------------- shape (smooth tube)
R_OUT = 1.0                       # outer radius (same framing as v1)
R_IN = 0.635                      # hole radius (same hole as v1)
R_MID = (R_OUT + R_IN) * 0.5      # tube centre radius
TUBE_A = (R_OUT - R_IN) * 0.5     # radial half-width of the tube
TUBE_B = 0.242                    # vertical half-height of the tube
TUBE_C = 0.0                      # tube centre height
TUBE_POW = 2.20                   # superellipse exponent: 2 = ellipse, >2 = fuller cushion
PROFILE_SEG = 48                  # quads around the tube cross-section (finer = no grazing bands)
Z_BOT = TUBE_C - TUBE_B
Z_TOP = TUBE_C + TUBE_B

FACET_DEG = 2.6                   # target angular quad size (smooth silhouette)
GAP_DEG = 1.4                     # angular gap between neighbouring slices
CAM_DIST = 5.4                    # perspective strength (camera distance in R_out units)
FILL = 0.80                       # largest ring dimension as a fraction of the canvas
EXTENT_HALF = 1.05                # worst-case perspective half-width of the solid
Y_SHIFT = -0.020                  # small upward optical shift of the ring centre (v1 compatible)
LIFT_R = 0.050                    # hover: radial pop-out
LIFT_Z = 0.075                    # hover: vertical pop-out
SOFT_SIGMA = 1.35                 # soft-focus sigma in logical px (glass: keep glints crisp, no quad bands)


def _profile_pts() -> tuple[tuple[float, float], ...]:
    """Closed smooth tube cross-section (r, z), counter-clockwise in (r, z)."""
    pts = []
    for i in range(PROFILE_SEG):
        a = 2.0 * math.pi * i / PROFILE_SEG
        c, s = math.cos(a), math.sin(a)
        u = math.copysign(abs(c) ** (2.0 / TUBE_POW), c)
        v = math.copysign(abs(s) ** (2.0 / TUBE_POW), s)
        pts.append((R_MID + TUBE_A * u, TUBE_C + TUBE_B * v))
    return tuple(pts)


def _profile_normals() -> tuple[tuple[float, float], ...]:
    """Analytic outward unit normals (n_r, n_z) of the superellipse at each sample."""
    out = []
    e = TUBE_POW - 1.0
    for i in range(PROFILE_SEG):
        a = 2.0 * math.pi * i / PROFILE_SEG
        c, s = math.cos(a), math.sin(a)
        u = math.copysign(abs(c) ** (2.0 / TUBE_POW), c)
        v = math.copysign(abs(s) ** (2.0 / TUBE_POW), s)
        gr = math.copysign(abs(u) ** e, u) / TUBE_A
        gz = math.copysign(abs(v) ** e, v) / TUBE_B
        ln = math.hypot(gr, gz) or 1.0
        out.append((gr / ln, gz / ln))
    return tuple(out)


PROFILE_RZ: tuple[tuple[float, float], ...] = _profile_pts()
PROFILE_NRZ: tuple[tuple[float, float], ...] = _profile_normals()
P_COUNT = PROFILE_SEG


# --------------------------------------------------------------------------- colour maths
def _hex_rgb(color: str) -> tuple[int, int, int]:
    c = str(color or "").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return (138, 153, 173)
    try:
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except ValueError:
        return (138, 153, 173)


def _to_lin(values: np.ndarray) -> np.ndarray:
    v = np.asarray(values, dtype=np.float64)
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def _lin_to_srgb8(col: np.ndarray) -> np.ndarray:
    c = np.clip(col, 0.0, 1.0)
    s = np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1.0 / 2.4) - 0.055)
    return s * 255.0


def _hex_lin(color: str) -> np.ndarray:
    return _to_lin(np.array(_hex_rgb(color), dtype=np.float64) / 255.0)


def _mix_hex(a: str, b: str, wa: float) -> str:
    ra, rb = _hex_rgb(a), _hex_rgb(b)
    return "#%02X%02X%02X" % tuple(
        max(0, min(255, int(round(ra[i] * wa + rb[i] * (1.0 - wa))))) for i in range(3)
    )


# --------------------------------------------------------------------------- lights & single glaze material
def _norm3(*v: float) -> np.ndarray:
    a = np.array(v, dtype=np.float64)
    return a / np.linalg.norm(a)


L_KEY = _norm3(-0.50, -0.48, 0.72)    # warm key light: upper-left, camera side
L_RIM = _norm3(0.72, 0.22, 0.48)      # cool fill / rim: right, slightly behind
L_LOW = _norm3(0.18, -0.62, -0.62)    # soft bounce from the pale plinth below

NAVY_LIN = _hex_lin("#16264A")
SKY_LIN = _hex_lin("#9FC6FF")
SPEC_KEY = np.array([1.0, 0.98, 0.94])     # warm-white soft highlight
SPEC_FILL = np.array([0.80, 0.89, 1.0])    # cool fill highlight

# v3-A "琉璃清透" (clear glass): one continuous glass material for the whole
# smooth ring (no chrome strips / no facets / no hard ridges).  All values are
# linear-light multipliers.  The geometry, layout, pick mesh and slice colours
# are untouched from v2-A; only the material and post-processing differ.
G_AMB = 0.105         # ambient (deeper, so the luminous glass body stays rich)
G_KEY = 0.56          # key diffuse
G_RIM = 0.24          # cool fill diffuse
G_LOW = 0.16          # bounce diffuse (pale plinth light on the underside)
G_WRAP = 0.15         # wrap width of the diffuse terminator
G_KPOW = 1.85         # shaping exponent of the key diffuse
G_KS1 = 0.24          # broad soft highlight strength
G_P1 = 14.0           # broad highlight exponent
G_KS2 = 1.52          # smooth glass body gloss
G_P2 = 74.0           # medium gloss exponent
G_KS3 = 0.95          # crisp clear-coat glass glint
G_P3 = 280.0          # sharp glint exponent (wet glass)
G_KSF = 0.46          # cool fill highlight strength
G_PF = 26.0           # cool fill highlight exponent
G_KSF3 = 0.86         # crisp cool secondary reflection
G_PF3 = 185.0         # cool secondary glint exponent
G_FRES = 0.52         # translucent Fresnel rim kicker (environment adds more)
G_INNER = 0.16        # light scattered inside the glass body
G_AO = 0.70           # ambient occlusion at the underside
G_ENVREFL = 0.50      # Schlick-Fresnel environment / clear-coat reflection gain
G_SHOULDER = 0.84     # linear value above which highlights roll off gently
CAP_AMB = 0.42        # recess caps are intentionally simple & dark (calm grooves)
CAP_KEY = 0.30


# --------------------------------------------------------------------------- layers & mesh
Layer = tuple[str, str, float, bool]  # key, color, value, isOther


def _normalise_layers(dist: Any, ghost_color: str) -> tuple[tuple[Layer, ...], bool]:
    """Return positive-value slices as an immutable tuple (empty -> ghost)."""
    raw: list[Layer] = []
    slices = dist.get("slices") if isinstance(dist, dict) else None
    for i, sl in enumerate(slices or []):
        if not isinstance(sl, dict):
            continue
        try:
            value = float(sl.get("value") or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if not (value > 0.0):
            continue
        color = str(sl.get("color") or "") or ghost_color
        key = str(sl.get("key") or sl.get("label") or f"slice{i}")
        raw.append((key, color, value, bool(sl.get("isOther"))))
    total = sum(layer[2] for layer in raw)
    if not raw or not (total > 0.0):
        return (("__ghost__", ghost_color, 1.0, True),), True
    return tuple(raw), False


def _arcs(layers: Sequence[Layer]) -> list[tuple[float, float, float]]:
    """Angular spans (start, end, extent) in degrees, clockwise from the top."""
    total = sum(layer[2] for layer in layers)
    multi = len(layers) > 1
    out: list[tuple[float, float, float]] = []
    angle = 0.0
    for layer in layers:
        extent = 360.0 * layer[2] / total
        gap = min(GAP_DEG, extent * 0.34) if multi else 0.0
        a0 = angle + gap * 0.5
        a1 = angle + extent - gap * 0.5
        if a1 - a0 < 1e-6:
            a0, a1 = angle, angle + extent
        out.append((a0, a1, extent))
        angle += extent
    return out


@dataclass(frozen=True)
class _Mesh:
    rest: np.ndarray            # (V,3) rest vertices (world, yaw = 0)
    lift_dir: np.ndarray        # (V,3) radial unit direction (+ hover lift)
    v_slice: np.ndarray         # (V,) slice index per vertex
    quad_v: np.ndarray          # (Q,4) vertex indices of each body quad
    q_slice: np.ndarray         # (Q,) slice index per quad
    q_normals: np.ndarray       # (Q,3) smooth outward normals at quad centres (rest frame)
    q_base: np.ndarray          # (Q,3) linear base colour per quad (= slice colour)
    cap_v: np.ndarray           # (C,P) vertex indices of each recess cap polygon
    cap_normals: np.ndarray     # (C,3) rest normals of the caps
    cap_base: np.ndarray        # (C,3) linear base colour of the caps
    cap_slice: np.ndarray       # (C,) slice index per cap
    pick_tv: np.ndarray         # (T,3) triangles for exact picking
    pick_ts: np.ndarray         # (T,) slice index per picking triangle
    n_slices: int
    keys: tuple[str, ...]
    colors: tuple[str, ...]


@lru_cache(maxsize=32)
def _mesh_for(layers: tuple[Layer, ...]) -> _Mesh:
    arcs = _arcs(layers)
    verts: list[tuple[float, float, float]] = []
    lift_dir: list[tuple[float, float, float]] = []
    v_slice: list[int] = []
    quad_v: list[tuple[int, int, int, int]] = []
    q_slice: list[int] = []
    q_normals: list[tuple[float, float, float]] = []
    cap_v: list[tuple[int, ...]] = []
    cap_normals: list[tuple[float, float, float]] = []
    cap_slice: list[int] = []

    # average of the two profile normals around each quad (smooth normals)
    pn = PROFILE_NRZ

    for si, (a0, a1, _extent) in enumerate(arcs):
        seg = int(min(150, max(3, round((a1 - a0) / FACET_DEG))))
        base_i = len(verts)
        for j in range(seg + 1):
            t = math.radians(a0 + (a1 - a0) * j / seg)
            st, ct = math.sin(t), math.cos(t)
            for r, z in PROFILE_RZ:
                verts.append((r * st, r * ct, z))
                lift_dir.append((st, ct, 0.0))
                v_slice.append(si)

        def vid(j: int, s: int) -> int:
            return base_i + j * P_COUNT + s

        for j in range(seg):
            tm = math.radians(a0 + (a1 - a0) * (j + 0.5) / seg)
            s_t, c_t = math.sin(tm), math.cos(tm)
            for s in range(P_COUNT):
                s2 = (s + 1) % P_COUNT
                n_r = 0.5 * (pn[s][0] + pn[s2][0])
                n_z = 0.5 * (pn[s][1] + pn[s2][1])
                ln = math.hypot(n_r, n_z) or 1.0
                n_r /= ln
                n_z /= ln
                quad_v.append((vid(j, s), vid(j + 1, s), vid(j + 1, s2), vid(j, s2)))
                q_slice.append(si)
                q_normals.append((n_r * s_t, n_r * c_t, n_z))

        # recess caps at the two ends of the slice (plain, dark, one flat polygon
        # each).  A single full 360-degree slice (incl. the ghost ring) is a
        # closed torus with no seam at all, so it gets no caps.
        if len(layers) > 1:
            for j, sign in ((0, -1.0), (seg, 1.0)):
                t = math.radians(a0 if j == 0 else a1)
                st, ct = math.sin(t), math.cos(t)
                cap_v.append(tuple(vid(j, s) for s in range(P_COUNT)))
                cap_normals.append((sign * ct, -sign * st, 0.0))
                cap_slice.append(si)

    rest = np.asarray(verts, dtype=np.float64)
    lift = np.asarray(lift_dir, dtype=np.float64)
    vs = np.asarray(v_slice, dtype=np.int32)
    QV = np.asarray(quad_v, dtype=np.int32)
    QS = np.asarray(q_slice, dtype=np.int32)
    QN = np.asarray(q_normals, dtype=np.float64)
    CV = np.asarray(cap_v, dtype=np.int32).reshape(len(cap_v), P_COUNT)
    CN = np.asarray(cap_normals, dtype=np.float64).reshape(len(cap_normals), 3)
    CS = np.asarray(cap_slice, dtype=np.int32)

    lin_colors = {layer[1]: _hex_lin(layer[1]) for layer in layers}
    tri_colors = np.stack([lin_colors[layers[int(i)][1]] for i in QS], axis=0)
    if len(CS):
        cap_colors = np.stack([lin_colors[layers[int(i)][1]] for i in CS], axis=0)
        cap_base = cap_colors * 0.64 + NAVY_LIN[None, :] * 0.36
    else:
        cap_base = np.zeros((0, 3), dtype=np.float64)

    # triangles in the same vertex order for exact ray picking
    pick_tv: list[tuple[int, int, int]] = []
    pick_ts: list[int] = []
    for qi in range(len(QV)):
        a, b, c, d = (int(v) for v in QV[qi])
        pick_tv.append((a, b, c))
        pick_tv.append((a, c, d))
        pick_ts.extend((int(QS[qi]), int(QS[qi])))
    P = int(CV.shape[1])
    for ci in range(len(CV)):
        row = CV[ci]
        for k in range(1, P - 1):
            pick_tv.append((int(row[0]), int(row[k]), int(row[k + 1])))
            pick_ts.append(int(CS[ci]))

    return _Mesh(
        rest=rest,
        lift_dir=lift,
        v_slice=vs,
        quad_v=QV,
        q_slice=QS,
        q_normals=QN,
        q_base=tri_colors,
        cap_v=CV,
        cap_normals=CN,
        cap_base=cap_base,
        cap_slice=CS,
        pick_tv=np.asarray(pick_tv, dtype=np.int32),
        pick_ts=np.asarray(pick_ts, dtype=np.int32),
        n_slices=len(layers),
        keys=tuple(layer[0] for layer in layers),
        colors=tuple(layer[1] for layer in layers),
    )


# --------------------------------------------------------------------------- camera layout
@dataclass(frozen=True)
class _Layout:
    size: int
    ss: int
    W: int
    s: float
    cx: float
    cy: float
    D: float
    yaw: float
    elev: float
    ce: float
    se: float
    cw: float
    sw: float


# The framing/centering canonical model is kept identical to the v1 faceted
# ring (same outer radius, same top/bottom extents) so that the card's fixed
# centre readout overlay (decor.ring_center_overlay: x=50%, y=44.3%) stays
# aligned with the hole at every pose, even though the visible tube profile
# is now a shorter, rounder superellipse.
_LAYOUT_PROFILE_RZ = tuple(
    (R_IN + u * (R_OUT - R_IN), z)
    for u, z in (
        (0.000, -0.170), (0.000, 0.060), (0.020, 0.135), (0.078, 0.162),
        (0.240, 0.080), (0.500, 0.270), (0.760, 0.080), (0.922, 0.162),
        (0.980, 0.135), (1.000, 0.060), (1.000, -0.050), (1.000, -0.170),
        (0.965, -0.215), (0.860, -0.235), (0.140, -0.235), (0.035, -0.215),
    )
)
_CANON_T = np.linspace(0.0, 2.0 * math.pi, 120, endpoint=False)
_CANON = np.array(
    [(r * math.sin(t), r * math.cos(t), z) for t in _CANON_T for r, z in _LAYOUT_PROFILE_RZ], dtype=np.float64
)


@lru_cache(maxsize=256)
def _layout(size: int, yaw: float, elev: float, ss: int) -> _Layout:
    W = int(size) * int(ss)
    D = CAM_DIST
    e = math.radians(max(8.0, min(89.5, float(elev))))
    ce, se = math.cos(e), math.sin(e)
    yw = math.radians(float(yaw))
    cw, sw = math.cos(yw), math.sin(yw)
    x, y, z = _CANON[:, 0], _CANON[:, 1], _CANON[:, 2]
    xr = x * cw + y * sw
    yr = -x * sw + y * cw
    d = -yr * ce + z * se
    f = D / (D - d)
    sx = xr * f
    sy = -(yr * se + z * ce) * f
    s = FILL * 0.5 * W / EXTENT_HALF
    cx = W * 0.5 - s * 0.5 * (float(sx.min()) + float(sx.max()))
    cy = W * 0.5 - s * 0.5 * (float(sy.min()) + float(sy.max())) + Y_SHIFT * W
    return _Layout(int(size), int(ss), W, s, cx, cy, D, float(yaw), float(elev), ce, se, cw, sw)


# --------------------------------------------------------------------------- frame geometry & glaze shading
@dataclass
class _Frame:
    px: np.ndarray
    py: np.ndarray
    quad_v: np.ndarray
    cap_v: np.ndarray
    n_quads: int
    order: np.ndarray          # item indices (0..Q-1 body quads, Q.. caps), far -> near
    item_rgb: np.ndarray       # (Q+C, 3) uint8 lit colours
    q_centroid: np.ndarray     # (Q,2) logical px quad centroid (diagnostics)
    spec_max: float


def _shade(
    n: np.ndarray,
    v: np.ndarray,
    base: np.ndarray,
    *,
    amb: float = G_AMB,
    key: float = G_KEY,
    rim: float = G_RIM,
    low: float = G_LOW,
    spec: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Clear-glass shading: translucent body, wet glints and a soft studio
    environment reflected through a Schlick Fresnel clear coat.  Normals,
    geometry and base colours are the smooth v2-A ones (no ridges)."""
    ndv_raw = np.einsum("ij,ij->i", n, v)
    ndv = np.clip(ndv_raw, 0.0, 1.0)
    nk = np.clip((n @ L_KEY + G_WRAP) / (1.0 + G_WRAP), 0.0, 1.0) ** G_KPOW
    nr = np.clip((n @ L_RIM + G_WRAP) / (1.0 + G_WRAP), 0.0, 1.0) ** 1.15
    nl = np.clip((n @ L_LOW + G_WRAP) / (1.0 + G_WRAP), 0.0, 1.0)
    occ = G_AO + (1.0 - G_AO) * np.clip(0.5 + 0.5 * n[:, 2], 0.0, 1.0)
    diff = amb + key * nk + rim * nr + low * nl
    # translucent inner body: light appears to glow from inside the clear coat
    inner = G_INNER * (0.30 + 0.70 * np.clip(n[:, 2], 0.0, 1.0))
    col = base * (diff * occ + inner)[:, None]
    if spec:
        hk = L_KEY[None, :] + v
        hk /= np.linalg.norm(hk, axis=1, keepdims=True)
        hr = L_RIM[None, :] + v
        hr /= np.linalg.norm(hr, axis=1, keepdims=True)
        dhk = np.clip(np.einsum("ij,ij->i", n, hk), 0.0, 1.0)
        dhr = np.clip(np.einsum("ij,ij->i", n, hr), 0.0, 1.0)
        spec_amt = (G_KS1 * dhk ** G_P1 + G_KS2 * dhk ** G_P2 + G_KS3 * dhk ** G_P3
                    + G_KSF * dhr ** G_PF + G_KSF3 * dhr ** G_PF3)
        # A breath of body colour inside the highlight: coloured caustics in glass.
        spec_rgb = SPEC_KEY[None, :] * (0.88 + 0.12 * base) + 0.05 * base
        col = col + spec_amt[:, None] * spec_rgb
        col = col + (G_FRES * (1.0 - ndv) ** 3.15)[:, None] * SKY_LIN[None, :]
        # Schlick Fresnel reflection of a soft studio environment: the clear
        # coat picks up cool sky at grazing angles plus a broad warm key
        # reflection ribbon.  Everything is C-infinity smooth - no hard window
        # panes, no chrome strips, no angular reflections.
        rf = 2.0 * ndv[:, None] * n - v
        rf /= np.maximum(np.linalg.norm(rf, axis=1, keepdims=True), 1e-9)
        sky = np.clip(rf[:, 2], 0.0, 1.0)
        key_r = np.clip(rf @ L_KEY, 0.0, 1.0)
        ribbon = np.exp(-((key_r - 0.995) / 0.085) ** 2)
        env = (sky[:, None] * (SKY_LIN[None, :] * 0.55 + SPEC_KEY[None, :] * 0.30)
               + (0.30 * sky ** 2 + 0.58 * ribbon)[:, None] * SPEC_KEY[None, :])
        fres_env = 0.045 + 0.955 * (1.0 - ndv) ** 4.2
        col = col + (fres_env * G_ENVREFL)[:, None] * env
    else:
        spec_amt = np.zeros(len(n))
    return col, spec_amt


def _rasterise(mesh: _Mesh, lay: _Layout, hover_idx: int, exposure: float = 1.0) -> _Frame:
    rest = mesh.rest
    if hover_idx >= 0:
        sel = mesh.v_slice == hover_idx
        if bool(sel.any()):
            rest = rest.copy()
            rest[sel] += mesh.lift_dir[sel] * LIFT_R
            rest[sel, 2] += LIFT_Z
    cw, sw, ce, se, D, s, cx, cy = lay.cw, lay.sw, lay.ce, lay.se, lay.D, lay.s, lay.cx, lay.cy
    x, y, z = rest[:, 0], rest[:, 1], rest[:, 2]
    xr = x * cw + y * sw
    yr = -x * sw + y * cw
    d = -yr * ce + z * se
    f = D / (D - d)
    sx = xr * f
    sy = -(yr * se + z * ce) * f
    px = cx + s * sx
    py = cy + s * sy

    ex, ey, ez = 0.0, -D * ce, D * se

    def _rot_normals(n0: np.ndarray) -> np.ndarray:
        out = np.empty_like(n0)
        out[:, 0] = n0[:, 0] * cw + n0[:, 1] * sw
        out[:, 1] = -n0[:, 0] * sw + n0[:, 1] * cw
        out[:, 2] = n0[:, 2]
        return out

    # ---------------- body quads
    QV = mesh.quad_v
    qd = d[QV]
    depth_q = qd.mean(axis=1)
    qx = xr[QV].mean(axis=1)
    qy = yr[QV].mean(axis=1)
    qz = z[QV].mean(axis=1)
    vx, vy, vz = ex - qx, ey - qy, ez - qz
    vl = np.sqrt(vx * vx + vy * vy + vz * vz)
    vl[vl < 1e-12] = 1.0
    vx, vy, vz = vx / vl, vy / vl, vz / vl
    Vq = np.stack([vx, vy, vz], axis=1)
    nq = _rot_normals(mesh.q_normals)
    ndv_q = np.einsum("ij,ij->i", nq, Vq)
    front_q = ndv_q > -0.025          # tiny overlap avoids hairline gaps at the silhouette
    col_q, spec_q = _shade(nq, Vq, mesh.q_base)

    # ---------------- recess caps (single flat dark-glaze polygons)
    CV = mesh.cap_v
    depth_c = d[CV].mean(axis=1)
    cxw = xr[CV].mean(axis=1)
    cyw = yr[CV].mean(axis=1)
    czw = z[CV].mean(axis=1)
    cvx, cvy, cvz = ex - cxw, ey - cyw, ez - czw
    cvl = np.sqrt(cvx * cvx + cvy * cvy + cvz * cvz)
    cvl[cvl < 1e-12] = 1.0
    Vc = np.stack([cvx / cvl, cvy / cvl, cvz / cvl], axis=1)
    nc = _rot_normals(mesh.cap_normals)
    ndv_c = np.einsum("ij,ij->i", nc, Vc)
    front_c = ndv_c > 0.0
    cap_diff = CAP_AMB + CAP_KEY * np.clip((np.einsum("ij,ij->i", nc, Vc) + 0.25) / 1.25, 0.0, 1.0)
    cap_col = mesh.cap_base * cap_diff[:, None]
    cap_col = cap_col + (0.10 * (1.0 - np.clip(ndv_c, 0.0, 1.0)) ** 3.0)[:, None] * SKY_LIN[None, :]

    # ---------------- unite quads & caps into one depth-sorted item list
    nq_all, nc_all = len(depth_q), len(depth_c)
    all_depth = np.concatenate([depth_q, depth_c])
    all_front = np.concatenate([front_q, front_c])
    col = np.concatenate([col_q, cap_col], axis=0) * float(exposure)
    # gentle shoulder only above G_SHOULDER so the glaze keeps its colour saturation
    hi = col > G_SHOULDER
    col = np.where(hi, G_SHOULDER + (1.0 - G_SHOULDER) * (1.0 - np.exp(-(col - G_SHOULDER) / (1.0 - G_SHOULDER))), col)
    rgb_all = np.clip(np.rint(_lin_to_srgb8(col)), 0, 255).astype(np.uint8)

    order = np.flatnonzero(all_front)
    order = order[np.argsort(all_depth[order], kind="stable")]
    qpx = px[QV].mean(axis=1)
    qpy = py[QV].mean(axis=1)
    spec_max = float(spec_q[front_q].max()) if bool(front_q.any()) else 0.0
    return _Frame(
        px=px, py=py, quad_v=QV, cap_v=CV, n_quads=nq_all, order=order,
        item_rgb=rgb_all, q_centroid=np.stack([qpx, qpy], axis=1), spec_max=spec_max,
    )


# --------------------------------------------------------------------------- background / plinth
@lru_cache(maxsize=8)
def _bg_gradient(W: int, surface_hex: str, accent_hex: str) -> Image.Image:
    surf = np.array(_hex_rgb(surface_hex), dtype=np.float64)
    acc = np.array(_hex_rgb(accent_hex), dtype=np.float64)
    yy, xx = np.mgrid[0:W, 0:W].astype(np.float64)
    nx = (xx - W * 0.5) / (W * 0.5)
    ny = (yy - W * 0.5) / (W * 0.5)
    r2 = nx * nx + ny * ny
    light_surface = float(surf.mean()) > 140.0
    if light_surface:
        lift = 0.58 * np.exp(-r2 * 1.75)
        col = surf[None, None, :] + (255.0 - surf)[None, None, :] * lift[..., None]
        halo = np.exp(-((np.sqrt(np.maximum(r2, 1e-9)) - 0.80) / 0.24) ** 2)
        col = col + (acc - surf)[None, None, :] * (halo * 0.050)[..., None]
    else:
        lift = np.exp(-r2 * 1.9)
        col = surf[None, None, :] + (acc * 0.45 + 40.0 - surf)[None, None, :] * (lift * 0.42)[..., None]
        halo = np.exp(-((np.sqrt(np.maximum(r2, 1e-9)) - 0.80) / 0.24) ** 2)
        col = col + (acc - surf)[None, None, :] * (halo * 0.16)[..., None]
    return Image.fromarray(np.clip(col, 0, 255).astype(np.uint8), "RGB")


def _proj_world(x: np.ndarray, y: np.ndarray, z: float, lay: _Layout) -> tuple[np.ndarray, np.ndarray]:
    """Project unrotated world points (x, y, z) through yaw + camera."""
    xr = x * lay.cw + y * lay.sw
    yr = -x * lay.sw + y * lay.cw
    d = -yr * lay.ce + z * lay.se
    f = lay.D / (lay.D - d)
    sx = xr * f
    sy = -(yr * lay.se + z * lay.ce) * f
    return lay.cx + lay.s * sx, lay.cy + lay.s * sy


def _circle_xy(r: float, n: int = 72, offset: tuple[float, float] = (0.0, 0.0)):
    t = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
    return offset[0] + r * np.sin(t), offset[1] + r * np.cos(t)


PLINTH_R = 1.100
PLINTH_TOP = -0.335
PLINTH_BOT = -0.405


def _ellipse_points(lay: _Layout, r: float, z: float, offset=(0.0, 0.0), n: int = 72) -> list[tuple[float, float]]:
    x, y = _circle_xy(r, n, offset)
    px, py = _proj_world(x, y, z, lay)
    return list(map(tuple, np.stack([px, py], axis=1).tolist()))


def _spill_arcs(base: Image.Image, lay: _Layout, layers: Sequence[Layer], dark_surface: bool) -> None:
    """Translucent slice-coloured light spilling from the ring onto the glass."""
    dr = ImageDraw.Draw(base, "RGBA")
    for layer, (a0, a1, _ext) in zip(layers, _arcs(layers)):
        cr, cg, cb = _hex_rgb(layer[1])
        n_arc = max(2, int(round((a1 - a0) / 7.0)))
        angs = np.radians(np.linspace(a0, a1, n_arc + 1))
        for r_in_s, r_out_s, alpha_s in ((0.997, 1.060, 0.46), (1.060, 1.086, 0.20)):
            xi, yi = r_in_s * np.sin(angs), r_in_s * np.cos(angs)
            xo, yo = r_out_s * np.sin(angs), r_out_s * np.cos(angs)
            pxi, pyi = _proj_world(xi, yi, PLINTH_TOP + 0.002, lay)
            pxo, pyo = _proj_world(xo, yo, PLINTH_TOP + 0.002, lay)
            pts = list(zip(pxi.tolist(), pyi.tolist())) + list(zip(pxo.tolist()[::-1], pyo.tolist()[::-1]))
            alpha = int(alpha_s * (255 if dark_surface else 150))
            dr.polygon(pts, fill=(cr, cg, cb, max(0, min(255, alpha))))


@lru_cache(maxsize=12)
def _backdrop_static(size: int, ss: int, elev_key: float, surface: str, accent: str, shadow: bool) -> Image.Image:
    """Frosted-glass plinth + holographic orbit + ground shadows (independent of yaw)."""
    lay = _layout(int(size), 0.0, float(elev_key), int(ss))
    W, ss = lay.W, lay.ss
    base = _bg_gradient(W, surface, accent).copy()
    dr = ImageDraw.Draw(base, "RGBA")
    acc_rgb = _hex_rgb(accent)
    dark_surface = float(np.mean(_hex_rgb(surface))) < 128.0

    # ---- frosted-glass plinth (a low cylinder lying on the floor plane)
    seg = 72
    ang = np.linspace(0.0, 2.0 * math.pi, seg, endpoint=False)
    x_top, y_top = PLINTH_R * np.sin(ang), PLINTH_R * np.cos(ang)
    px_t, py_t = _proj_world(x_top, y_top, PLINTH_TOP, lay)
    px_b, py_b = _proj_world(x_top * 0.985, y_top * 0.985, PLINTH_BOT, lay)
    eye = np.array([0.0, -lay.D * lay.ce, lay.D * lay.se])
    edge_glass = np.array(_hex_rgb("#B7CDEC"), dtype=np.float64)
    hi_glass = np.array([250.0, 253.0, 255.0])
    for j in range(seg):
        k = (j + 1) % seg
        mid = (j + 0.5) * 2.0 * math.pi / seg
        nrot = np.array([math.sin(mid), math.cos(mid), 0.0])
        ctr = np.array([(x_top[j] + x_top[k]) * 0.5, (y_top[j] + y_top[k]) * 0.5, (PLINTH_TOP + PLINTH_BOT) * 0.5])
        view = eye - ctr
        view /= np.linalg.norm(view)
        facing = float(nrot @ view)
        if facing <= 0.0:
            continue
        light = max(0.0, float(nrot @ L_KEY))
        rim = max(0.0, float(nrot @ L_RIM))
        bright = 0.34 + 0.46 * light + 0.22 * rim + 0.24 * facing
        shade = float(np.clip(bright, 0.0, 1.0))
        if dark_surface:
            col = edge_glass * (0.45 + 0.45 * shade)
        else:
            col = edge_glass * (1.0 - 0.35 * shade) + hi_glass * (0.35 * shade) + 26.0 * shade
        col = tuple(int(max(0, min(255, v))) for v in col) + (255,)
        dr.polygon(
            [(float(px_t[j]), float(py_t[j])), (float(px_t[k]), float(py_t[k])),
             (float(px_b[k]), float(py_b[k])), (float(px_b[j]), float(py_b[j]))],
            fill=col,
        )
    # top surface: concentric vector gradient (outer steel-blue -> inner porcelain)
    rings = 16
    if dark_surface:
        c_edge = np.array(_hex_rgb("#2D4363"), dtype=np.float64)
        c_mid = np.array(_hex_rgb("#4A668C"), dtype=np.float64)
        c_center = np.array(_hex_rgb("#C9DBF4"), dtype=np.float64)
    else:
        c_edge = np.array(_hex_rgb("#C3D8F3"), dtype=np.float64)
        c_mid = np.array(_hex_rgb("#E9F1FD"), dtype=np.float64)
        c_center = np.array(_hex_rgb("#FDFEFF"), dtype=np.float64)
    for k in range(rings + 1):
        t = k / rings
        r = PLINTH_R * (1.0 - t * 0.992)
        if t < 0.55:
            u = t / 0.55
            cc = c_edge * (1 - u) + c_mid * u
        else:
            u = (t - 0.55) / 0.45
            cc = c_mid * (1 - u) + c_center * u
        dr.polygon(_ellipse_points(lay, r, PLINTH_TOP, n=48), fill=(int(cc[0]), int(cc[1]), int(cc[2]), 255))

    # holographic orbit engraved on the glass: solid hairline + tick marks
    orbit_pts = _ellipse_points(lay, 1.066, PLINTH_TOP + 0.002, n=96)
    dr.line(orbit_pts + [orbit_pts[0]], fill=acc_rgb + (96 if not dark_surface else 150,), width=max(1, int(round(1.0 * ss))))
    tick_n = 64
    ti = np.arange(tick_n)
    ta = 2.0 * math.pi * ti / tick_n
    tlong = (ti % 4) == 0
    tr0 = np.full(tick_n, 1.071)
    tr1 = np.where(tlong, 1.112, 1.091)
    tx0, ty0 = _proj_world(tr0 * np.sin(ta), tr0 * np.cos(ta), PLINTH_TOP + 0.002, lay)
    tx1, ty1 = _proj_world(tr1 * np.sin(ta), tr1 * np.cos(ta), PLINTH_TOP + 0.002, lay)
    tick_short = acc_rgb + (74 if not dark_surface else 190,)
    tick_long = acc_rgb + (118 if not dark_surface else 190,)
    tick_w_long = max(1, int(round(1.4 * ss)))
    tick_w_short = max(1, int(round(1.0 * ss)))
    for i in range(tick_n):
        lg = bool(tlong[i])
        dr.line([(float(tx0[i]), float(ty0[i])), (float(tx1[i]), float(ty1[i]))],
                fill=tick_long if lg else tick_short, width=tick_w_long if lg else tick_w_short)
    outer_pts = _ellipse_points(lay, 1.128, PLINTH_TOP + 0.002, n=96)
    dr.line(outer_pts + [outer_pts[0]], fill=(34, 160, 200, 62 if not dark_surface else 130), width=max(1, int(round(0.9 * ss))))
    rim_pts = _ellipse_points(lay, PLINTH_R - 0.004, PLINTH_TOP + 0.003, n=96)
    dr.line(rim_pts + [rim_pts[0]], fill=(255, 255, 255, 165 if not dark_surface else 80), width=max(1, int(round(1.2 * ss))))

    # ---- ground shadows (soft half-resolution masks, composited as cool navy)
    if shadow:
        d = 2 if (ss >= 2 and W >= 400) else 1
        Wm = W // d

        def _shadow_mask(r_out: float, r_in: float, offset: tuple[float, float], blur_px: float, gain: float) -> Image.Image:
            mask = Image.new("L", (Wm, Wm), 0)
            md = ImageDraw.Draw(mask)
            pts = _ellipse_points(lay, r_out, PLINTH_TOP + 0.004, offset, n=44)
            md.polygon([(x / d, y / d) for x, y in pts], fill=255)
            if r_in > 0.01:
                pts = _ellipse_points(lay, max(0.02, r_in), PLINTH_TOP + 0.004, offset, n=44)
                md.polygon([(x / d, y / d) for x, y in pts], fill=0)
            mask = mask.filter(ImageFilter.GaussianBlur(radius=blur_px / d))
            if d != 1:
                mask = mask.resize((W, W), Image.Resampling.NEAREST)
            return mask.point(lambda v: int(v * gain))

        m1 = _shadow_mask(1.038, 0.618, (0.020, 0.025), 5.6 * ss, 0.32)
        m2 = _shadow_mask(1.030, 0.642, (0.066, 0.092), 2.1 * ss, 0.37)
        m = ImageChops.add(m1, m2)
        shadow_col = (22, 40, 76) if not dark_surface else (0, 4, 14)
        base.paste(shadow_col, (0, 0), m)

    for k, (rr, alpha) in enumerate(((1.200, 7), (1.175, 9), (1.155, 11))):
        dr.polygon(_ellipse_points(lay, rr, PLINTH_TOP - 0.01, n=56), fill=acc_rgb + (alpha + (8 if dark_surface else 0),))
    return base


def _render_backdrop(
    lay: _Layout,
    theme: dict[str, str],
    *,
    shadow: bool = True,
    layers: Sequence[Layer] | None = None,
    spill: bool = True,
) -> Image.Image:
    surface = str(theme.get("surface") or _FALLBACK_LIGHT["surface"])
    accent = str(theme.get("accent") or _FALLBACK_LIGHT["accent"])
    elev_key = round(float(lay.elev) * 4.0) / 4.0
    base = _backdrop_static(lay.size, lay.ss, elev_key, surface, accent, bool(shadow)).copy()
    if spill and layers and not (len(layers) == 1 and layers[0][0] == "__ghost__"):
        _spill_arcs(base, lay, layers, float(np.mean(_hex_rgb(surface))) < 128.0)
    return base


@lru_cache(maxsize=6)
def _sheen_rgb(W: int) -> Image.Image:
    """Screen-space glass sheen (RGB, additive via ImageChops.screen)."""
    yy, xx = np.mgrid[0:W, 0:W].astype(np.float64) / max(1.0, float(W - 1))
    g = np.exp(-(((xx * 0.74 + yy * 0.26) - 0.29) / 0.085) ** 2) * (0.50 + 0.50 * (1.0 - yy))
    g += 0.40 * np.exp(-(((xx * 0.24 + yy * 0.76) - 0.19) / 0.050) ** 2)
    v = np.clip(g * 9.0 + (1.0 - yy) * 2.0, 0.0, 14.0)
    arr = np.stack([v * 0.96, v * 0.985, np.minimum(255.0, v * 1.05)], axis=-1)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


# --------------------------------------------------------------------------- hover & picking
def _resolve_hover(mesh: _Mesh, hover: Any) -> int:
    if hover is None or isinstance(hover, bool):
        return -1
    if isinstance(hover, (int, np.integer)):
        idx = int(hover)
        return idx if 0 <= idx < mesh.n_slices else -1
    if isinstance(hover, str):
        for i, key in enumerate(mesh.keys):
            if key == hover:
                return i
        return -1
    return -1


def pick_ring(
    dist: Any,
    x: float,
    y: float,
    size: int = 320,
    yaw: float = 0.0,
    elev: float = 52.0,
    theme: dict[str, str] | None = None,
    supersample: int = 2,
    hover: Any = None,
) -> int | None:
    """Return the slice index under logical pixel (x, y), or None.

    Casts the pixel-centre viewing ray through the *same* quad/cap mesh that
    ``render_ring`` draws (vectorised Moller-Trumbore over its triangles) and
    returns the slice of the nearest hit.  Pass the same ``hover`` value that
    was rendered so a popped-out slice picks correctly.  (x + 0.5, y + 0.5) is
    used as the pixel centre; background, centre hole and the ghost ring
    return None.
    """
    th = dict(theme or LIGHT)
    size = int(size)
    ss = max(1, int(supersample))
    lay = _layout(size, float(yaw), float(elev), ss)
    ghost_color = _mix_hex(str(th.get("neutral") or "#8A99AD"), "#DCE7F5", 0.35)
    layers, ghost = _normalise_layers(dist, ghost_color)
    if ghost:
        return None
    mesh = _mesh_for(layers)
    hover_idx = _resolve_hover(mesh, hover)

    D = lay.D
    sx_u = (float(x) * ss - lay.cx) / lay.s
    sy_u = -(float(y) * ss - lay.cy) / lay.s
    origin = np.array([0.0, -D * lay.ce, D * lay.se])
    ray = np.array([sx_u / D, lay.ce + (sy_u / D) * lay.se, -lay.se + (sy_u / D) * lay.ce])

    rest = mesh.rest
    if hover_idx >= 0:
        sel = mesh.v_slice == hover_idx
        if bool(sel.any()):
            rest = rest.copy()
            rest[sel] += mesh.lift_dir[sel] * LIFT_R
            rest[sel, 2] += LIFT_Z
    xr = rest[:, 0] * lay.cw + rest[:, 1] * lay.sw
    yr = -rest[:, 0] * lay.sw + rest[:, 1] * lay.cw
    verts = np.stack([xr, yr, rest[:, 2]], axis=1)
    TV = mesh.pick_tv
    v0 = verts[TV[:, 0]]
    e1 = verts[TV[:, 1]] - v0
    e2 = verts[TV[:, 2]] - v0
    pvec = np.cross(ray[None, :], e2)
    det = np.einsum("ij,ij->i", e1, pvec)
    ok = np.abs(det) > 1e-12
    inv = np.zeros_like(det)
    inv[ok] = 1.0 / det[ok]
    tvec = origin[None, :] - v0
    u = np.einsum("ij,ij->i", tvec, pvec) * inv
    qvec = np.cross(tvec, e1)
    v = (qvec @ ray) * inv
    t = np.einsum("ij,ij->i", e2, qvec) * inv
    hit = ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1.0 + 1e-9) & (t > 1e-9)
    if not bool(hit.any()):
        return None
    idx = np.flatnonzero(hit)
    best = idx[int(np.argmin(t[idx]))]
    return int(mesh.pick_ts[best])


# --------------------------------------------------------------------------- public renderer
def render_ring(
    dist: Any,
    size: int = 320,
    yaw: float = 0.0,
    elev: float = 52.0,
    theme: dict[str, str] | None = None,
    hover: Any = None,
    supersample: int = 2,
    *,
    shadow: bool = True,
    glow: bool = True,
    sheen: bool = True,
    sparkle: bool = False,
    soft: bool = True,
    soft_sigma: float = SOFT_SIGMA,
    exposure: float = 1.0,
) -> Image.Image:
    """Render the smooth 3D glazed ring as a ``size`` x ``size`` RGB image.

    Parameters
    ----------
    dist : strength-distribution dict (``slices`` with ``color``/``value``/``key``).
    size : logical output edge in pixels (300-340 recommended; any int works).
    yaw  : rotation about the ring axis in degrees (any float; clockwise from top).
    elev : camera elevation in degrees (clamped to 8..89.5; 12..88 supported).
    theme: overlay theme dict (uses ``surface``, ``accent``, ``neutral``).
    hover: slice index or slice key to pop out / brighten, or None.
    supersample : integer supersampling factor (2 -> 2x canvas then LANCZOS).
    shadow, sheen : optional effect switches (both on by default).
    glow   : accepted for API compatibility; a soft bloom is added when True.
    sparkle: accepted for API compatibility; ignored (v2 has no hard sparkles).
    soft / soft_sigma : soft-focus pass that melts per-quad steps into continuous glaze gradients.
    exposure : overall light multiplier (1.0 = tuned default).

    The centre hole contains no ring geometry (only the soft plinth backdrop
    shows through) so the card can overlay its centred readout.  Deterministic;
    no global mutable state.
    """
    th = dict(theme or LIGHT)
    size = int(size)
    ss = max(1, int(supersample))
    lay = _layout(size, float(yaw), float(elev), ss)
    W = lay.W
    neutral = str(th.get("neutral") or "#8A99AD")
    ghost_color = _mix_hex(neutral, "#DCE7F5", 0.38)
    layers, ghost = _normalise_layers(dist, ghost_color)
    mesh = _mesh_for(layers)
    hover_idx = -1 if ghost else _resolve_hover(mesh, hover)

    frame = _rasterise(mesh, lay, hover_idx, exposure=exposure)
    base = _render_backdrop(lay, th, shadow=shadow, layers=layers)

    ring = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    plist = list(zip(frame.px.tolist(), frame.py.tolist()))
    QV = mesh.quad_v
    CV = mesh.cap_v
    nq = frame.n_quads
    P = int(CV.shape[1])
    rgb_items = frame.item_rgb.tolist()
    for i in frame.order.tolist():
        r, g, b = rgb_items[i]
        fill = (r, g, b, 255)
        if i < nq:
            a, bb, c, dd = (int(v) for v in QV[i])
            rd.polygon([plist[a], plist[bb], plist[c], plist[dd]], fill=fill, outline=fill)
        else:
            row = CV[i - nq]
            coords = [plist[int(v)] for v in row]
            rd.polygon(coords, fill=fill, outline=fill)

    # ---- composite ring onto the plinth backdrop at the 2x canvas
    comp = base.copy()
    comp.paste(ring, (0, 0), ring)
    alpha = ring.getchannel("A")

    # ---- everything after rasterisation is low-frequency and is done at the
    # logical output resolution: one LANCZOS reduction, then soft-focus, sheen
    # and bloom are cheap (4x fewer pixels than the supersampled canvas).
    if ss > 1:
        out = comp.resize((size, size), Image.Resampling.LANCZOS)
        alpha_s = alpha.resize((size, size), Image.Resampling.LANCZOS)
    else:
        out = comp
        alpha_s = alpha

    # ---- soft-focus glaze pass: blur the composited frame and bring it back
    # inside a blurred ring mask; melts per-quad steps into continuous glaze
    # gradients while silhouette & slice seams stay softly anti-aliased.
    if soft and soft_sigma > 0.0:
        sigma = float(soft_sigma)
        blurred = out.filter(ImageFilter.GaussianBlur(radius=sigma))
        # keep the crisp (LANCZOS-antialiased) silhouette & seam edges: the
        # soft-focus is applied only where the ring is opaque.
        out = Image.composite(blurred, out, alpha_s)

    # ---- gentle glass sheen inside the ring (continuous specular sweep)
    if sheen:
        screened = ImageChops.screen(out, _sheen_rgb(size))
        out = Image.composite(screened, out, alpha_s)

    # ---- optional soft bloom: bright ring pixels blurred wider and screen-added
    if glow:
        arr = np.asarray(out, dtype=np.float32)
        lum = arr @ np.array([0.30, 0.55, 0.15], dtype=np.float32)
        bright = np.clip((lum - 200.0) / 55.0, 0.0, 1.0)
        bright = bright * (np.asarray(alpha_s, dtype=np.float32) / 255.0)
        if float(bright.max()) > 0.02:
            gimg = Image.fromarray(np.clip(bright * 255.0, 0, 255).astype(np.uint8), "L")
            gimg = gimg.filter(ImageFilter.GaussianBlur(radius=2.4))
            gm = gimg.point(lambda v: int(v * 0.42))
            out = ImageChops.screen(out, Image.merge("RGB", (gm, gm, gm)))
    return out


__all__ = [
    "render_ring",
    "pick_ring",
    "LIGHT",
    "GAP_DEG",
    "R_IN",
    "R_OUT",
]
