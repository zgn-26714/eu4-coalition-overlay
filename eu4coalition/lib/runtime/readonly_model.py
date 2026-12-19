"""Pure-Python, read-only replicas of the EU4 runtime strength helpers.

The former runtime bridge called CalcStrCur / FUN_140AE01D0 / FUN_140AE1330 /
FUN_1409FABE0 inside eu4.exe after hijacking the game's main thread.  This
module contains only deterministic integer arithmetic and geographic rules;
all inputs come from ReadProcessMemory in bridge.py.  No code is executed in
the game process.

Reference: EU4 1.37.5.0 (eu4.exe SHA-256 9AD3EFE1...D771A).  The formulas are
the S-chain (flag 0) used by CalcStrCur and the per-regiment helpers.
"""
from __future__ import annotations

Q15 = 32768
Q15_BASE = 34266
EA_MORALE = 2
EA_FIRE = 3
EA_SHOCK = 3
POLY_BASE = 1000
POLY_X0 = 1000
POLY_LIN = 340
POLY_QUAD = -112

# reg+0x64 special-unit modifier profiles observed in the 1.37.5 oracle data.
# 0/1/2 are the ordinary profiles (c=1000); profile 5 is the Ottoman special
# (Janissary-like) profile with c=1073.  Unknown profiles are not guessed.
KNOWN_PROFILE_C = {0: 1000, 1: 1000, 2: 1000, 5: 1073}

# Static special-unit modifier-set offsets inside *(u64*)(base+0x242BD08)
# (FUN_140AE7600 / FUN_1408ECEC0()+0xf40..0x1080).  Used only by the optional
# read-only general c-table reader in bridge.py.
PROFILE_SET_GLOBAL_RVA = 0x242BD08
PROFILE_SET_OFFSETS = {
    2: 0xF80, 3: 0xF90, 4: 0x1050, 5: 0xF40, 6: 0x1080, 7: 0xF70,
    8: 0x1070, 9: 0xF50, 10: 0x1060, 11: 0xF60, 12: 0xFA0, 13: 0xFB0,
    14: 0xFC0, 15: 0xFF0, 16: 0x1000, 17: 0x1010, 18: 0x1020, 19: 0x1030,
    20: 0x1040, 21: 0xFD0, 22: 0xFE0,
}
C_MODIFIER_IDS = (0x106, 0x107, 0x108, 0x109, 0x1DF, 0x1D5)


def trunc_div(a: int, b: int) -> int:
    """C-style integer division truncating toward zero."""
    if b == 0:
        raise ZeroDivisionError("division by zero")
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def poly_land(x: int) -> int:
    """country+0x9878 -> a (FUN_140AE0F00's Taylor morale factor)."""
    d = x - 4000
    return max(6233 + trunc_div(2057 * d, 1000)
               + trunc_div(82 * trunc_div(d * d, 1000), 1000), 0)


def q15_pow(exp: int, base: int = Q15_BASE) -> int:
    """FUN_140AEDDF0: (base/32768)^exp in Q15 using integer recurrence."""
    if exp < 0:
        raise ValueError("negative exponent")
    if exp == 0:
        return Q15
    if exp <= 15:
        r = base
        for _ in range(1, exp):
            r = (r * base) // Q15
        return r

    def rec(b: int, e: int) -> int:
        if e == 0:
            return Q15
        if e <= 15:
            r = b
            for _ in range(1, e):
                r = (r * b) // Q15
            return r
        squared = (b * b) // Q15
        value = rec(squared, e // 2)
        return (b * value) // Q15 if e & 1 else value

    squared = (base * base) // Q15
    value = rec(squared, exp // 2)
    if exp & 1:
        value = (base * value) // Q15
    return value


def power_milli(exp: int, base: int = Q15_BASE) -> int:
    """Q15 power -> milli int, matching the float32 rounding in AE01D0."""
    return int((q15_pow(exp, base) / 32768.0) * 1000.0 + 0.5)


def pip_xy(pips: list[int]) -> tuple[int, int]:
    """[OM, DM, OF, DF, OS, DS] -> (X fire milli, Y shock milli)."""
    if len(pips) < 6:
        raise ValueError("six parent pips are required")
    om, dm, of, df, os_, ds = pips[:6]
    morale = om + dm
    e_fire = morale * EA_MORALE + (of + df) * EA_FIRE
    e_shock = morale * EA_MORALE + (os_ + ds) * EA_SHOCK
    return power_milli(e_fire), power_milli(e_shock)


def ratio_poly(r: int, clamp: bool = False) -> int:
    """FUN_140AE00E0 polynomial 1000 + 340*d/1000 - 112*(d^2/1000)/1000."""
    d = r - POLY_X0
    value = (POLY_BASE + trunc_div(POLY_LIN * d, 1000)
             + trunc_div(POLY_QUAD * trunc_div(d * d, 1000), 1000))
    if value < 0:
        value = 0
    if clamp:
        value = max(500, min(2000, value))
    return value


def ratio_term(v_num: int, v_den: int) -> int:
    """FUN_140AE00E0 as used for the 0x1df/0x1d5 modifier ratio."""
    den = 1000 + v_den
    if den < 100:
        den = 100
    r = trunc_div((1000 + v_num) * 1000, den)
    return trunc_div(r * 1000, ratio_poly(r, clamp=True))


def compute_b(
    pips: list[int],
    category: int,
    weights_fire: int,
    weights_shock: int,
    *,
    combat_ability: int = 0,
    v106: int = 0,
    v107: int = 0,
    v108: int = 0,
    v109: int = 0,
    v11b: int = 0,
    v1df: int = 0,
    v1d5: int = 0,
    v1e0: int = 0,
    v77: int = 0,
    army_base_58: int = 500,
) -> int:
    """Read-only replica of FUN_140AE01D0's S-chain return value b.

    ``weights_fire``/``weights_shock`` are army_base_{fire,shock} +
    V(0x178..0x17d), before the optional artillery 0x11b multiplier.
    """
    if category not in (0, 1, 2):
        raise ValueError(f"unsupported arm category {category}")
    x, y = pip_xy(pips)
    fire_m = ratio_poly(trunc_div((1000 + v106) * 1000, 1000 + v108)) if (v106 or v108) else 1000
    shock_m = ratio_poly(trunc_div((1000 + v107) * 1000, 1000 + v109)) if (v107 or v109) else 1000
    wf, ws = weights_fire, weights_shock
    if category == 2 and v11b:
        wf = trunc_div((1000 + v11b) * wf, 1000)
        ws = trunc_div((1000 + v11b) * ws, 1000)
    fire_comp = trunc_div(fire_m * x, 1000)
    shock_comp = trunc_div(shock_m * y, 1000)
    b_core = trunc_div(ws * shock_comp, 1000) + trunc_div(wf * fire_comp, 1000)
    b = trunc_div(b_core * (1000 + combat_ability), 1000)
    disc = 1000 + v77
    tactics_factor = trunc_div((army_base_58 + v1e0) * disc, 1000)
    b = trunc_div(b * tactics_factor, 1000)
    if v1df or v1d5:
        b = trunc_div(b * ratio_term(v1df, v1d5), 1000)
    b = trunc_div(b * disc, 1000)
    return b


def c_from_modifier_pairs(values: dict[int, int]) -> int:
    """FUN_140AE1330's c from the temporary profile modifier map."""
    v = lambda ident: int(values.get(ident, 0))  # noqa: E731
    out = ratio_term(v(0x1DF), v(0x1D5))
    r2 = (trunc_div((1000 + v(0x106)) * 1000, 1000 + v(0x108))
          if (v(0x106) or v(0x108)) else 1000)
    out = trunc_div(out * ratio_poly(r2), 1000)
    r3 = (trunc_div((1000 + v(0x107)) * 1000, 1000 + v(0x109))
          if (v(0x107) or v(0x109)) else 1000)
    out = trunc_div(out * ratio_poly(r3), 1000)
    return out


def compute_c(profile_id: int, profile_table: dict[int, int] | None = None) -> int | None:
    """Return the c factor for a reg+0x64 profile, or None if not known.

    With ``profile_table`` (read from the game's static profile modifier sets)
    profiles 0..22 are supported.  Without it the verified fallback covers
    ordinary 0/1/2 and the Ottoman special 5.  Unknown profiles are never
    guessed: callers must degrade explicitly rather than publish a wrong gain.
    """
    pid = int(profile_id)
    if profile_table is not None:
        return profile_table.get(pid)
    return KNOWN_PROFILE_C.get(pid)


def gain_from_bc(a: int, b: int, c: int, men: int = 1000) -> dict:
    """Mirror bridge.py's full-strength integer chain."""
    m = trunc_div(b * c, 1000)
    r_full = trunc_div(m * a, 1000)
    return {
        "m": m,
        "rFull": r_full,
        "q15Gain": trunc_div(r_full * 32768, 1000),
    }


def s_contribution(a: int, b: int, c: int, men: int) -> tuple[int, int]:
    """One regiment's R and Q15 S contribution in CalcStrCur's S chain."""
    s0 = trunc_div(a * men, 1000)
    r = trunc_div(trunc_div(b * c, 1000) * s0, 1000)
    return r, trunc_div(r * 32768, 1000)


def s_from_regiments(a: int, profiles_by_key: dict[tuple[int, int], dict],
                     regiments: list[dict]) -> int:
    """Sum Q15 S contributions for an army list using computed profiles."""
    total = 0
    for reg in regiments:
        profile = profiles_by_key.get((reg["cat"], reg["typeId"]))
        if profile is None:
            raise ValueError(f"missing profile for {(reg['cat'], reg['typeId'])}")
        _, q15 = s_contribution(a, profile["b"], profile["c"], int(reg["men"]))
        total += q15
    return total


# ---------------------------------------------------------------------------
# Subject eligibility (FUN_1409FABE0) - capital geography, not diplomacy
# ---------------------------------------------------------------------------

def s16(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def unpack_coord(dword: int) -> tuple[int, int]:
    return s16(dword & 0xFFFF), s16((dword >> 16) & 0xFFFF)


def distance_squared_flag0(coord_a: int, coord_b: int, width: int) -> int:
    ax, ay = unpack_coord(coord_a)
    bx, by = unpack_coord(coord_b)
    dx = s16(ax - bx)
    dy = s16(ay - by)
    half = int(width / 2)
    if abs(dx) > half:
        dx = width - abs(dx)
    return dy * dy + dx * dx


def distance_flag1(coord_a: int, coord_b: int, width: int,
                   xmin: float, xmax: float, y0: float, ymax_lo: float,
                   ymax_hi: float, ymax: float) -> int:
    """Haversine-like distance used when the map manager's mode byte is 1."""
    import math
    ax, ay = unpack_coord(coord_a)
    bx, by = unpack_coord(coord_b)

    def conv(x: int, y: int) -> tuple[float, float]:
        xx = xmin + (xmax - xmin) * x / width
        if y < y0:
            yy = ymax_lo * (1.0 - y / y0) if y0 else 0.0
        elif y > y0:
            yy = (y - y0) * ymax_hi / (ymax - y0) if ymax != y0 else 0.0
        else:
            yy = 0.0
        return xx, yy

    x1, y1 = conv(ax, ay)
    x2, y2 = conv(bx, by)
    h = (math.sin((x2 - x1) * math.pi / 180.0 * 0.5) ** 2
         + math.cos(y1 * math.pi / 180.0) * math.cos(y2 * math.pi / 180.0)
         * math.sin((y2 - y1) * math.pi / 180.0 * 0.5) ** 2)
    h = max(0.0, min(1.0, h))
    deg = 2.0 * math.asin(math.sqrt(h)) * 180.0 / math.pi
    return int(deg * width / 360.0)


def subject_distance_threshold(overseas_distance_raw: int, mode: int) -> int:
    """Mirror the final threshold constant in FUN_1409FABE0."""
    v = (int(overseas_distance_raw) // 1000) * 1000
    if mode == 0:
        return (v * v) // 1_000_000
    return v // 1000


def subject_geography_qualified(
    *,
    plus560_subject: int,
    plus560_owner: int,
    plus340_subject: int,
    plus340_owner: int,
    plus340_subject_children: list[int],
    coord_subject: int | None,
    coord_owner: int | None,
    overseas_distance_raw: int,
    map_scale_x: int,
    map_scale_y: int,
    distance_mode: int,
    flag1_params: dict | None = None,
) -> tuple[bool, str]:
    """Return (qualified, reason) mirroring FUN_1409FABE0 for a pair.

    Only geography is considered: same +0x560 group, same/child +0x340 group,
    then capital distance below OVERSEAS_DISTANCE.  A missing capital/coord or
    unknown distance mode returns (False, reason) rather than guessing.
    """
    if plus560_subject == plus560_owner:
        return True, "same-+0x560-group"
    if plus340_subject and plus340_owner:
        if plus340_subject == plus340_owner:
            return True, "same-+0x340-group"
        if plus340_owner in plus340_subject_children:
            return True, "+0x340-child"
    if coord_subject is None or coord_owner is None:
        return False, "missing-capital-coordinates"
    if distance_mode == 0:
        dist = distance_squared_flag0(coord_subject, coord_owner, map_scale_x)
    elif distance_mode == 1:
        if not flag1_params:
            return False, "unsupported-distance-mode-1"
        try:
            dist = distance_flag1(coord_subject, coord_owner, map_scale_x, **flag1_params)
        except Exception:
            return False, "distance-mode-1-error"
    else:
        return False, f"unsupported-distance-mode-{distance_mode}"
    threshold = subject_distance_threshold(overseas_distance_raw, distance_mode)
    return dist < threshold, "distance"


# ---------------------------------------------------------------------------
# Read-only memory layout helpers (kept pure/testable)
# ---------------------------------------------------------------------------

def modifier_value_from_store(dense: int, array: int, count: int, sparse: dict[int, int], ident: int) -> int:
    """Decode a modifier id from a captured dense/sparse store description."""
    if dense:
        raise ValueError("dense store values are read directly from memory")
    return int(sparse.get(int(ident), 0))


def btable_weights(btable: list[int]) -> tuple[int, int, int, int, int, int, int]:
    """Return (inf_f, cav_f, art_f, inf_s, cav_s, art_s, base58)."""
    if len(btable) < 9:
        raise ValueError("btable needs 9 dwords")
    return (btable[0], btable[1], btable[2], btable[3], btable[4], btable[5], btable[8])
