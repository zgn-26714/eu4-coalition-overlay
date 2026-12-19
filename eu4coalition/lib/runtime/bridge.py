"""Read-only EU4 runtime oracle for the coalition overlay (no code injection).

Everything in this module only calls ReadProcessMemory / ReadProcessMemory-like
queries through runtime_probe.Remote (PROCESS_VM_READ | PROCESS_QUERY_INFORMATION).
The former main-thread CONTEXT hijack and all WriteProcessMemory / VirtualAllocEx
/ SuspendThread / SetThreadContext calls were removed: they could corrupt a
syscall return value (e.g. GetPropW) and crash the game.

The engine helpers are now replicated in pure Python (readonly_model.py):
  * CalcStrCur S: sum of per-regiment Q15 contributions from read-only fields.
  * FUN_140AE01D0 b / FUN_140AE1330 c: per-profile full-strength unit gain.
  * FUN_1409FABE0: subject eligibility from capital geography.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import struct

from readonly_model import (
    C_MODIFIER_IDS,
    PROFILE_SET_GLOBAL_RVA,
    PROFILE_SET_OFFSETS,
    c_from_modifier_pairs,
    compute_b,
    compute_c,
    gain_from_bc,
    poly_land,
    s_from_regiments,
    subject_geography_qualified,
)
from runtime_probe import Remote


RVA_STATUS_OFFSET = 0x1ED1
OFF_LIST_HEAD = 0xD18
OFF_LAND_MORALE = 0x9878
VTABLE_ARMY_RVA = 0x1C42540

# Read-only helper inputs (EU4 1.37.5.0).
OFF_COUNTRY_BTABLE = 0x2440
OFF_MODIFIER_STORE = 0x28C8
OFF_BTABLE_38 = 0x38
OFF_PROVIDER_MANAGER_RVA = 0x2358080
OFF_OVERSEAS_DISTANCE_RVA = 0x233DBC4
OFF_PROVINCE_MGR_PTR_RVA = 0x233FED8
OFF_PROVINCE_ARRAY = 0x6C0
OFF_PROVINCE_COORD = 0x7C
OFF_MAP_WIDTH = 0x28
OFF_MAP_HEIGHT = 0x2C
OFF_DISTANCE_MODE = 0x31
# Modifier providers which can post-process b/c values in AE01D0/AE1330.
# When any of these is non-null, the closed-form read-only model refuses to
# publish unitGains rather than silently dropping that provider's adjustment.
B_PROVIDER_OFFSETS = (
    0x6280, 0x6340, 0x62E0, 0x63A0, 0x8D40, 0x8E60, 0x8E00, 0x6A60,
    0x8EC0, 0x8F20, 0x8DA0, 0xB3E0, 0xB020,
    # Combat-ability providers (V 0x46..0x4c) and tactics provider (B[0x58]).
    0x1A80, 0x1AE0, 0x1B40, 0x1BA0, 0x1C00, 0x1C60, 0x1CC0, 0xB440,
)
DISCIPLINE_PROVIDER_OFFSET = 0x2CE0
DISCIPLINE_PROVIDER_IDS = (0x102, 0x1BB, 0x1D2, 0x1C2)


def tag_of(r: Remote, ptr: int) -> str:
    return r.read(ptr + 0x20, 3).decode("ascii", "replace")


class ModifierStore:
    """Read a CCountryModifiers store using dense or sparse layout."""

    def __init__(self, r: Remote, base: int) -> None:
        self.r = r
        self.dense = bool(r.read(base + 0x18, 1)[0])
        self.array = r.u64(base + 0x60)
        self.count = r.i32(base + 0x6C)
        self._cache: dict[int, int] = {}

    def get(self, ident: int) -> int:
        ident = int(ident)
        if ident in self._cache:
            return self._cache[ident]
        if not self.array:
            return 0
        if self.dense:
            if ident < 0 or ident > 0x4000:
                raise ValueError(f"modifier id out of range: {ident:#x}")
            value = self.r.i32(self.array + (2 * ident + 1) * 4)
        else:
            value = 0
            for index in range(min(max(self.count, 0), 4096)):
                rec = self.r.read(self.array + index * 8, 8)
                if struct.unpack_from("<i", rec, 0)[0] == ident:
                    value = struct.unpack_from("<i", rec, 4)[0]
                    break
        self._cache[ident] = value
        return value


def read_armies(r: Remote, country_ptr: int) -> list[dict]:
    """Read only fields consumed by the read-only strength model."""
    armies: list[dict] = []
    node = r.u64(country_ptr + OFF_LIST_HEAD)
    seen: set[int] = set()
    while node and node not in seen and len(armies) < 500:
        seen.add(node)
        raw = r.read(node, 0x18)
        obj = struct.unpack_from("<Q", raw)[0]
        node = struct.unpack_from("<Q", raw, 0x10)[0]
        if not obj or r.u64(obj) - r.base != VTABLE_ARMY_RVA:
            continue
        start = r.u64(obj + 0x30)
        end = r.u64(obj + 0x38)
        if not start or end < start or (end - start) > 0x4000 or (end - start) % 8:
            continue
        regiments = []
        for index in range((end - start) // 8):
            ptr = r.u64(start + index * 8)
            if not ptr:
                continue
            try:
                reg = r.read(ptr, 0x80)
                parent = struct.unpack_from("<Q", reg, 0x20)[0]
                cat = struct.unpack_from("<i", r.read(parent + 0x10, 4))[0]
                type_id = struct.unpack_from("<i", reg, 0x64)[0]
                regiments.append(
                    {"ptr": ptr, "parent": parent, "cat": cat, "typeId": type_id,
                     "men": struct.unpack_from("<i", reg, 0x28)[0]}
                )
            except OSError:
                continue
        armies.append({"ptr": obj, "regiments": regiments})
    return armies


def _read_b_inputs(r: Remote, country_ptr: int) -> dict:
    btable_ptr = r.u64(country_ptr + OFF_COUNTRY_BTABLE)
    if not btable_ptr:
        raise RuntimeError("country btable pointer is null")
    btable = list(struct.unpack("<9i", r.read(btable_ptr + OFF_BTABLE_38, 0x24)))
    store = ModifierStore(r, country_ptr + OFF_MODIFIER_STORE)
    provider_manager = r.u64(r.base + OFF_PROVIDER_MANAGER_RVA)
    if provider_manager:
        active = [offset for offset in B_PROVIDER_OFFSETS if r.u64(provider_manager + offset)]
        if active:
            raise RuntimeError(
                "active modifier provider(s) prevent exact read-only b: "
                + ",".join(hex(x) for x in active)
            )
    ids = [
        0x77, 0x1E0, 0x46, 0x47, 0x48, 0x106, 0x107, 0x108, 0x109,
        0x11B, 0x1DF, 0x1D5, 0x178, 0x179, 0x17A, 0x17B, 0x17C, 0x17D,
    ]
    v = {ident: store.get(ident) for ident in ids}
    if provider_manager and r.u64(provider_manager + DISCIPLINE_PROVIDER_OFFSET):
        # The discipline provider adds scaled V(0x102)/V(0x1BB)/V(0x1D2)/
        # V(0x1C2) contributions to V(0x77).  With all four zero (the live
        # 1.37.5 save) it is neutral; otherwise the closed form is incomplete.
        extra = {ident: store.get(ident) for ident in DISCIPLINE_PROVIDER_IDS}
        if any(extra.values()):
            raise RuntimeError(
                "discipline provider has non-zero modifier inputs: "
                + ",".join(f"{k:#x}={v}" for k, v in extra.items() if v)
            )
    return {"btable": btable, "v": v}


def _profile_weights(btable: list[int], v: dict[int, int], category: int) -> tuple[int, int]:
    if category == 0:
        return btable[0] + v[0x178], btable[3] + v[0x17B]
    if category == 1:
        return btable[1] + v[0x179], btable[4] + v[0x17C]
    if category == 2:
        return btable[2] + v[0x17A], btable[5] + v[0x17D]
    raise ValueError(f"unsupported arm category {category}")


def _compute_profiles(r: Remote, target: int, armies: list[dict]) -> tuple[dict, int, int]:
    """Return (profiles_by_key, a, land). Raises if exact inputs are missing."""
    inputs = _read_b_inputs(r, target)
    btable, v = inputs["btable"], inputs["v"]
    if r.i32(target + 0x21C) != 0:
        raise RuntimeError("country-specific profile modifiers (country+0x21C) are non-empty")
    profile_c_table = _read_profile_c_table(r)
    land = r.i32(target + OFF_LAND_MORALE)
    a = poly_land(land)
    profiles: dict[tuple[int, int], dict] = {}
    unknown_profiles: set[int] = set()
    for army in armies:
        for reg in army["regiments"]:
            key = (reg["cat"], reg["typeId"])
            if key in profiles or reg["cat"] not in (0, 1, 2):
                continue
            c = compute_c(reg["typeId"], profile_c_table)
            if c is None:
                unknown_profiles.add(reg["typeId"])
                continue
            pips = list(struct.unpack("<6i", r.read(reg["parent"] + 0x1C, 24)))
            wf, ws = _profile_weights(btable, v, reg["cat"])
            b = compute_b(
                pips, reg["cat"], wf, ws,
                combat_ability=v[0x46 + reg["cat"]],
                v106=v[0x106], v107=v[0x107], v108=v[0x108], v109=v[0x109],
                v11b=v[0x11B], v1df=v[0x1DF], v1d5=v[0x1D5],
                v1e0=v[0x1E0], v77=v[0x77], army_base_58=btable[8],
            )
            gain = gain_from_bc(a, b, c)
            profiles[key] = {
                "cat": key[0], "typeId": key[1], "a": a, "b": b, "c": c,
                "pips": pips, "rFull": gain["rFull"], "q15Gain": gain["q15Gain"],
            }
    if unknown_profiles:
        raise ValueError(
            "unknown special-unit profile(s) for exact read-only c: "
            + ",".join(str(x) for x in sorted(unknown_profiles))
        )
    return profiles, a, land


def _read_profile_c_table(r: Remote) -> dict[int, int]:
    """Read the 21 static special-unit modifier sets and derive c (0..22)."""
    table = {0: 1000, 1: 1000}
    global_ptr = r.u64(r.base + PROFILE_SET_GLOBAL_RVA)
    if not global_ptr:
        return table
    for pid, offset in PROFILE_SET_OFFSETS.items():
        store_ptr = r.u64(global_ptr + offset)
        if not store_ptr:
            continue
        dense = bool(r.read(store_ptr + 0x10, 1)[0])
        arr = r.u64(store_ptr + 0x58)
        count = r.i32(store_ptr + 0x64)
        pairs: dict[int, int] = {}
        if arr:
            if dense:
                for ident in C_MODIFIER_IDS:
                    pairs[ident] = r.i32(arr + ident * 8 + 4)
            else:
                for index in range(min(max(count, 0), 256)):
                    ident, value = struct.unpack("<ii", r.read(arr + index * 8, 8))
                    pairs[ident] = pairs.get(ident, 0) + value
        table[pid] = c_from_modifier_pairs(pairs)
    return table


def choose_unit_gain_profiles(profiles: dict[tuple[int, int], dict]) -> dict[str, dict]:
    """Pick the representative full-strength profile for each arm.

    The bridge has always used the lowest ``typeId`` seen for each arm; the
    same choice is kept here (now unit-testable without a live game).
    """
    chosen: dict[str, dict] = {}
    for cat, name in ((0, "infantry"), (1, "cavalry"), (2, "artillery")):
        ps = sorted((p for p in profiles.values() if p["cat"] == cat), key=lambda p: p["typeId"])
        if ps:
            chosen[name] = ps[0]
    return chosen


def build_unit_gains_block(
    profiles: dict[tuple[int, int], dict],
    computed_s: int,
    *,
    s_mismatch: bool,
) -> tuple[dict | None, str | None]:
    """Decide whether per-regiment gains may be published.

    Per-regiment gains depend only on a profile's ``b``/``c`` weights and the
    morale factor ``a``; the S-cache cross-check covers the *sum* of all
    regiments.  While the game is ticking (or right after a load) that sum
    can legitimately differ from the read-only recomputation even though
    every per-regiment profile is valid.  Historically that mismatch
    suppressed ``unitGains`` entirely, which downstream turned into
    "all arms have zero gain" and a misleading all-``+∞`` preview.

    Policy:
      * ``computed_s > 0``, at least one arm profile, and at least one
        positive per-arm gain -> publish.  If the S cache check failed, mark
        the block ``verified: False`` and return an explicit warning.
      * otherwise (no usable profiles / every gain zero, e.g. an
        uninitialised country during loading) -> withhold; callers must
        treat the gains as unknown rather than as zero.

    Returns ``(unit_gains_block_or_None, warning_or_None)``.
    """
    chosen = choose_unit_gain_profiles(profiles)
    positive = any(int(p.get("q15Gain") or 0) > 0 for p in chosen.values())
    if computed_s > 0 and chosen and positive:
        block = {
            **chosen,
            "profiles": list(profiles.values()),
            "basis": "full-strength same-subtype regiment; read-only model (no game code execution)",
            "verified": not s_mismatch,
        }
        warning = None
        if s_mismatch:
            warning = (
                "readonly-unit-gains-unverified: unitGains published despite "
                f"readonly-s-mismatch (model={computed_s}); per-regiment preview only"
            )
        return block, warning
    warning = (
        "readonly-unit-gains-withheld: no positive per-regiment gain "
        f"(computed_s={computed_s}, profiles={len(profiles)}); unitGains stays unpublished"
    )
    return None, warning


# ---------------------------------------------------------------------------
# Subject eligibility (read-only)
# ---------------------------------------------------------------------------

def _read_capital(r: Remote, country_ptr: int, array: int) -> dict | None:
    cap = r.u64(country_ptr + 0x14B0)
    if not cap:
        return None
    plus560 = r.u64(cap + 0x560)
    plus340 = r.u64(cap + 0x340)
    children: list[int] = []
    node = plus340
    if node:
        entry = r.u64(node + 0x20)
        seen: set[int] = set()
        while entry and entry not in seen and len(children) < 64:
            seen.add(entry)
            children.append(r.u64(entry))
            entry = r.u64(entry + 0x18)
    province_id = r.read(cap + 0x20, 4)[0] | (r.read(cap + 0x21, 1)[0] << 8)
    coord = None
    if array and province_id:
        coord = r.i32(array + province_id * 0x230 + OFF_PROVINCE_COORD)
    return {"plus560": plus560, "plus340": plus340, "children": children, "coord": coord}


def _read_geography(r: Remote) -> dict:
    overseas_raw = r.i32(r.base + OFF_OVERSEAS_DISTANCE_RVA)
    mgr = r.u64(r.base + OFF_PROVINCE_MGR_PTR_RVA)
    if not mgr:
        raise RuntimeError("province manager pointer is null")
    array = r.u64(mgr + OFF_PROVINCE_ARRAY)
    width = r.i32(mgr + OFF_MAP_WIDTH)
    height = r.i32(mgr + OFF_MAP_HEIGHT)
    mode = r.read(mgr + OFF_DISTANCE_MODE, 1)[0]
    flag1_params = None
    if mode == 1:
        def f32(off: int) -> float:
            return struct.unpack("<f", r.read(r.base + off, 4))[0]
        flag1_params = {
            "xmin": f32(0x233E9F4), "xmax": f32(0x233EA50),
            "y0": float(r.i32(0x233EA00)), "ymax_lo": f32(0x233E9FC),
            "ymax_hi": f32(0x233E9F8), "ymax": float(height),
        }
    elif mode != 0:
        raise RuntimeError(f"unsupported province distance mode {mode}")
    return {
        "overseas_raw": overseas_raw, "array": array, "width": width,
        "height": height, "mode": mode, "flag1_params": flag1_params,
    }


def qualified_subject(r: Remote, subj: int, owner: int, geo: dict, geo_cache: dict) -> bool:
    """Read-only replica of the per-subject checks in FUN_1403B0220."""
    if r.read(subj + 0x18F7, 1)[0] == 0:
        return False
    idx = (r.u64(subj + 0x18F0) >> 32) & 0xFFFF
    table = r.u64(subj + 0x1510)
    if not table:
        return False
    dep = r.u64(table + idx * 0x48)
    if not dep:
        return False
    key = (r.u64(table + 0x10 + idx * 0x48) >> 32) & 0xFFFF
    start, count = r.u64(dep + 0x128), r.i32(dep + 0x134)
    found = None
    for i in range(min(max(count, 0), 100)):
        rec = r.read(start + i * 16, 16)
        if struct.unpack_from("<i", rec)[0] == key:
            found = struct.unpack_from("<Q", rec, 8)[0]
            break
    if not found:
        return False
    owner_ref = r.u64(found + 0x40)
    if not owner_ref or r.read(owner_ref + 0x121, 1)[0] == 0:
        return False
    if subj not in geo_cache:
        geo_cache[subj] = _read_capital(r, subj, geo["array"])
    if owner not in geo_cache:
        geo_cache[owner] = _read_capital(r, owner, geo["array"])
    sc, oc = geo_cache[subj], geo_cache[owner]
    if not sc or not oc:
        return False
    qualified, _reason = subject_geography_qualified(
        plus560_subject=sc["plus560"], plus560_owner=oc["plus560"],
        plus340_subject=sc["plus340"], plus340_owner=oc["plus340"],
        plus340_subject_children=sc["children"],
        coord_subject=sc["coord"], coord_owner=oc["coord"],
        overseas_distance_raw=geo["overseas_raw"],
        map_scale_x=geo["width"], map_scale_y=geo["height"],
        distance_mode=geo["mode"], flag1_params=geo["flag1_params"],
    )
    return qualified


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--player", default="TUR")
    ap.add_argument("--tags", default="")
    ap.add_argument("--miltech", type=int, default=None)
    ns = ap.parse_args()
    wanted = [x for x in ns.tags.split(",") if x] or [ns.player]
    payload = {
        "schema": 1,
        "available": True,
        "capturedAt": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "gameDateRaw": None,
        "paused": None,
        "cacheByTag": {},
        "calcByTag": {},
        "calcByTagSource": {},
        "unitGains": None,
        "armyForecast": None,
        "playerMilTech": ns.miltech,
        "qualifiedSubjectsByOwner": None,
        "warnings": [],
        "readOnly": True,
        "oracle": "eu4-readonly-model-1.37.5-v1",
    }
    try:
        with Remote() as r:
            payload["pid"] = r.pid
            payload["gameDateRaw"] = r.read(r.game_state_ptr + 0x1DD0, 8).hex()
            ptrs = r.country_ptrs()
            by_tag: dict[str, int] = {}
            for ptr in ptrs:
                if not ptr:
                    continue
                tag = tag_of(r, ptr)
                by_tag.setdefault(tag, ptr)
                payload["cacheByTag"][tag] = r.strength_cache(ptr)

            # calcByTag is kept for API compatibility.  For the player, S is
            # recomputed from the read-only model; other tags use the game's
            # existing S cache because the UI never needs fresh CalcStrCur for
            # them and this avoids touching their object graphs.
            seen_tags: list[str] = []
            for tag in [ns.player, *wanted]:
                if tag not in seen_tags:
                    seen_tags.append(tag)
            for tag in seen_tags:
                if tag in payload["cacheByTag"]:
                    payload["calcByTag"][tag] = payload["cacheByTag"][tag]
                    payload["calcByTagSource"][tag] = "cache"
            payload["calcByTagSource"][ns.player] = "cache"

            target = by_tag.get(ns.player)
            if target:
                try:
                    armies = read_armies(r, target)
                    profiles, a, land = _compute_profiles(r, target, armies)
                    all_regiments = [
                        {"cat": reg["cat"], "typeId": reg["typeId"], "men": reg["men"]}
                        for army in armies for reg in army["regiments"]
                        if reg["cat"] in (0, 1, 2)
                    ]
                    # Exact read-only CalcStrCur S for the player.
                    computed_s = s_from_regiments(a, profiles, all_regiments)
                    payload["calcByTag"][ns.player] = computed_s
                    payload["calcByTagSource"][ns.player] = "readonly-model"
                    # The read-only sum should equal the game's refreshed S
                    # cache.  A mismatch means an unmodelled strength branch
                    # (or a cache caught mid-tick); keep the cache for G4 and
                    # surface the mismatch.  Per-regiment gains are still
                    # published when they are valid, flagged ``verified:
                    # False`` -- see build_unit_gains_block.
                    cache_s = payload["cacheByTag"].get(ns.player)
                    s_mismatch = cache_s is not None and computed_s != cache_s
                    if s_mismatch:
                        payload["warnings"].append(
                            f"readonly-s-mismatch: model={computed_s} cache={cache_s}"
                        )
                        payload["calcByTag"][ns.player] = cache_s
                        payload["calcByTagSource"][ns.player] = "cache-mismatch"
                    gains_block, gains_warning = build_unit_gains_block(
                        profiles, computed_s, s_mismatch=s_mismatch
                    )
                    if gains_warning:
                        payload["warnings"].append(gains_warning)
                    if gains_block is not None:
                        payload["unitGains"] = gains_block
                        forecast_regiments = [
                            {"cat": key[0], "typeId": key[1], "men": reg["men"]}
                            for army in armies for reg in army["regiments"]
                            for key in [(reg["cat"], reg["typeId"])]
                            if key in profiles
                        ]
                        payload["armyForecast"] = {
                            "countryTag": tag_of(r, target),
                            "a": a, "landMoraleX": land,
                            "regiments": forecast_regiments,
                            "profiles": list(profiles.values()),
                        }
                except Exception as exc:  # cache S is still useful if the model cannot run
                    payload["warnings"].append(f"readonly-oracle-unavailable: {type(exc).__name__}: {exc}")

            # Read-only per-subject eligibility for the G4 N/D loops.
            try:
                pairs = json.loads(os.environ.get("EU4_SUBJECT_PAIRS", "[]"))
                if not pairs:
                    payload["qualifiedSubjectsByOwner"] = {}
                    print(json.dumps(payload, ensure_ascii=False))
                    return
                geo = _read_geography(r)
                geo_cache: dict[int, dict | None] = {}
                qualified: dict[str, list[str]] = {}
                missing_pairs: list[str] = []
                for item in pairs:
                    if not isinstance(item, (list, tuple)) or len(item) != 2:
                        continue
                    owner_tag, subject_tag = item
                    op, sp = by_tag.get(owner_tag), by_tag.get(subject_tag)
                    if op and sp:
                        qualified.setdefault(owner_tag, [])
                        if qualified_subject(r, sp, op, geo, geo_cache):
                            qualified[owner_tag].append(subject_tag)
                    else:
                        missing_pairs.append(f"{owner_tag}:{subject_tag}")
                if missing_pairs:
                    raise RuntimeError(
                        "live country missing for subject pair(s): " + ",".join(missing_pairs[:10])
                    )
                payload["qualifiedSubjectsByOwner"] = qualified
            except Exception as exc:
                payload["warnings"].append(f"readonly-subjects-unavailable: {type(exc).__name__}: {exc}")
    except Exception as exc:
        payload["available"] = False
        payload["error"] = f"{type(exc).__name__}: {exc}"
    print(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
