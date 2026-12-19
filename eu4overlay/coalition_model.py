"""Pure view-model logic for the four-page coalition watch card.

Page 1  兵力分布  potential-coalition countries' strength share + country list
Page 2  愤怒值    AI anger/strength-gate bars, zero-all switch, troop preview
Page 3  世界排行  top-10 world strength ranking
Page 4  说明      what strength/anger mean and what affects them

No Tkinter imports here: everything is testable without a desktop session.
The page 1/2/3 verdicts are plain-language; raw engine tables stay in the
backend and are not displayed in the overlay.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Protocol

from .theme import LIGHT as LIGHT_THEME, generate_country_colors


class CoalitionModelError(ValueError):
    """The coalition snapshot is missing or incompatible."""


ARMS = ("infantry", "cavalry", "artillery")
ARM_LABELS = {"infantry": "步兵", "cavalry": "骑兵", "artillery": "炮兵"}
GATE_STATUSES = ("joined", "blocked", "power_unknown", "power_pass")
G4_PASS_OUT1 = 750
ANGER_THRESHOLD = 750
MAX_CASCADE_ROUNDS = 32
Q15 = 32768
GENTLE_NO_INTENTION_MESSAGE = "像您这样的温柔玩家，AI是不会愤怒的喵~"
# Page 1 shows the ten largest countries individually; only countries ranked
# 11th or lower are grouped into the neutral gray "其他 N 国" slice / row.
# The value counts total slices including that one aggregated slice.
STRENGTH_MAX_SLICES = 11
PSEUDO_COUNTRY_TAGS = frozenset({"REB", "PIR", "NAT", "---"})

# Page 3 has two ranking universes.  `player` (default) only includes
# countries in the player's own view (discovered provinces / diplomatic
# contacts recorded by the service); `global` is the original worldwide top 10.
WORLD_SCOPE_PLAYER = "player"
WORLD_SCOPE_GLOBAL = "global"
WORLD_SCOPES = (WORLD_SCOPE_PLAYER, WORLD_SCOPE_GLOBAL)

# Page 1/2 targeter universe.  ``all`` keeps the legacy full preference list
# (every country whose preferred coalition target is the player); ``eligible``
# is the product default selected explicitly by the card: every targeter that
# is not under a truce with the player (gate G2-G5 outcomes do not hide rows).
# Pure model functions default to ``all`` so existing callers and tests keep
# their historical behaviour.
TARGETER_SCOPE_ELIGIBLE = "eligible"
TARGETER_SCOPE_ALL = "all"
TARGETER_SCOPES = (TARGETER_SCOPE_ELIGIBLE, TARGETER_SCOPE_ALL)


def normalize_world_scope(scope: Any) -> str:
    """Return ``"global"`` only for explicit global aliases; default player."""
    text = str(scope or WORLD_SCOPE_PLAYER).strip().lower()
    return WORLD_SCOPE_GLOBAL if text in {"global", "world", "all"} else WORLD_SCOPE_PLAYER


def normalize_targeter_scope(scope: Any) -> str:
    """Return ``"all"`` only for the explicit all alias; default eligible.

    ``None``, empty strings and unknown values normalise to the product-safe
    default ``"eligible"``.  Model-level function signatures still default to
    ``TARGETER_SCOPE_ALL`` for backward compatibility; only an explicit scope
    selects the filtered universe there.
    """
    text = str(scope).strip().lower() if scope is not None else ""
    return TARGETER_SCOPE_ALL if text == TARGETER_SCOPE_ALL else TARGETER_SCOPE_ELIGIBLE


STATUS_KEYS = ("joined", "atwar", "other")
STATUS_LABELS = {"joined": "已入网", "atwar": "交战中", "other": "其他"}
STATUS_TONES = {"joined": "bad", "atwar": "warn", "other": "neutral"}


# --------------------------------------------------------------------------- anger cascade extension
@dataclass(frozen=True)
class CascadeActor:
    """One AI's state passed to a future snowball/diplomacy cascade hook."""

    tag: str
    out1: float | None
    anger_value: int
    angry: bool
    is_member: bool = False


@dataclass(frozen=True)
class CascadeContext:
    """Input of an ``AngerCascadeHook`` resolution round.

    ``calmed_tags`` are actors that just became non-angry in this round (from
    the military preview or a previous cascade update).  ``snapshot`` is
    included so a future diplomacy implementation can consult save state.
    """

    round_index: int
    action: str
    calmed_tags: tuple[str, ...]
    actors: tuple[CascadeActor, ...]
    snapshot: dict[str, Any]


@dataclass(frozen=True)
class CascadeUpdate:
    """Hook response for one actor: replace its out1 with a *lower* value."""

    out1: float | None = None
    note: str = ""


class AngerCascadeHook(Protocol):
    """Extension point for coupled/avalanche anger clearing.

    The default (``cascade_hook=None``) is the pure-military synchronous model:
    one shared ΔS lowers every AI's out1 once; an AI becoming calm never
    changes another AI's out1.  A future diplomacy/cascade model can implement
    this protocol, inspect the whole targeter state and return lower out1
    values for other actors.  ``anger_view`` applies updates iteratively and
    invokes the hook again for each newly calmed wave, up to
    ``MAX_CASCADE_ROUNDS`` rounds.  Updates may never increase an out1.
    """

    def resolve(self, context: CascadeContext) -> Mapping[str, CascadeUpdate | float | int]: ...


# --------------------------------------------------------------------------- formatting
def as_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str) and value.strip():
        try:
            number = float(value)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def js_round(value: float) -> int:
    """JavaScript Math.round semantics (half rounds toward +infinity)."""
    return int(math.floor(value + 0.5))


def fmt_int(value: Any) -> str:
    number = as_number(value)
    if number is None:
        return "—"
    return f"{js_round(number):,}"


def fmt_pct(value: Any) -> str:
    number = as_number(value)
    if number is None:
        return "—"
    if float(number).is_integer():
        return f"{int(number)}%"
    return f"{number:.1f}%"


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def fmt_clock(value: Any) -> str:
    parsed = _parse_iso(value)
    if parsed is None:
        return "—"
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def fmt_age(value: Any, now: datetime | None = None) -> str:
    parsed = _parse_iso(value)
    if parsed is None:
        return "未知"
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    seconds = max(0, js_round((now - parsed).total_seconds()))
    if seconds < 45:
        return "刚刚"
    minutes = js_round(seconds / 60)
    if minutes < 60:
        return f"{minutes} 分钟前"
    hours = js_round(minutes / 60)
    if hours < 24:
        return f"{hours} 小时前"
    return f"{js_round(hours / 24)} 天前"


# --------------------------------------------------------------------------- validation
def _finite(value: Any) -> bool:
    return as_number(value) is not None


def _valid_tag(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 3 and value.isalnum()


def validate_snapshot(value: Any) -> dict[str, Any]:
    """Raise CoalitionModelError unless the payload is a usable snapshot."""
    if not isinstance(value, dict) or value.get("ok") is not True:
        raise CoalitionModelError("payload is not a successful snapshot")
    if not isinstance(value.get("modelVersion"), str) or not value["modelVersion"]:
        raise CoalitionModelError("missing modelVersion")
    for key in ("game", "player", "source"):
        if not isinstance(value.get(key), dict):
            raise CoalitionModelError(f"missing {key}")

    intent = value.get("intention")
    if not isinstance(intent, dict):
        raise CoalitionModelError("missing intention")
    for key in ("preferredCount", "memberCount"):
        if not _finite(intent.get(key)):
            raise CoalitionModelError(f"bad intention.{key}")
    targeters = intent.get("targeters")
    if not isinstance(targeters, list):
        raise CoalitionModelError("missing intention.targeters")
    for item in targeters:
        if not isinstance(item, dict) or not isinstance(item.get("tag"), str) or not item["tag"]:
            raise CoalitionModelError("bad targeter")
        if not isinstance(item.get("name"), str) or not isinstance(item.get("isMember"), bool):
            raise CoalitionModelError("bad targeter fields")
        gate = item.get("gate")
        if not isinstance(gate, dict) or gate.get("status") not in GATE_STATUSES:
            raise CoalitionModelError("bad targeter gate")
    if not isinstance(intent.get("members"), list):
        raise CoalitionModelError("missing intention.members")
    if not isinstance(intent.get("anomalies"), dict):
        raise CoalitionModelError("missing intention.anomalies")

    decision = value.get("decision")
    if not isinstance(decision, dict):
        raise CoalitionModelError("missing decision")
    if decision.get("state") not in ("formed", "started", "not_started"):
        raise CoalitionModelError("bad decision.state")
    for key in ("joinedCount", "threshold", "unresolvedCount"):
        if not _finite(decision.get(key)):
            raise CoalitionModelError(f"bad decision.{key}")
    if not isinstance(decision.get("observed"), bool):
        raise CoalitionModelError("bad decision.observed")

    probability = value.get("probability")
    if not isinstance(probability, dict) or probability.get("available") is not False:
        raise CoalitionModelError("bad probability block")
    if probability.get("value") is not None:
        raise CoalitionModelError("unexpected probability value")

    blockers = value.get("blockers")
    if not isinstance(blockers, dict) or blockers.get("kind") != "gate-attribution":
        raise CoalitionModelError("bad blockers")
    if not isinstance(blockers.get("applicable"), bool) or not _finite(blockers.get("totalUnjoined")):
        raise CoalitionModelError("bad blockers fields")
    if not isinstance(blockers.get("shares"), list):
        raise CoalitionModelError("bad blockers.shares")

    advice = value.get("advice")
    if not isinstance(advice, dict) or not isinstance(advice.get("items"), list):
        raise CoalitionModelError("missing advice")
    if not isinstance(advice.get("warContext"), dict) or not isinstance(advice.get("totals"), dict):
        raise CoalitionModelError("bad advice fields")

    ui = value.get("ui")
    if ui is not None:
        if not isinstance(ui, dict):
            raise CoalitionModelError("bad ui metadata")
        war_tags = ui.get("playerAtWarWith")
        if war_tags is not None and (not isinstance(war_tags, list) or not all(_valid_tag(tag) for tag in war_tags)):
            raise CoalitionModelError("bad ui.playerAtWarWith")
        for field in ("worldStrengthTop", "playerVisionStrengthTop"):
            top = ui.get(field)
            if top is not None:
                if not isinstance(top, list):
                    raise CoalitionModelError(f"bad ui.{field}")
                for entry in top:
                    if not isinstance(entry, dict) or not _valid_tag(entry.get("tag")):
                        raise CoalitionModelError(f"bad ui.{field} entry")
                    if not _finite(entry.get("value")) or as_number(entry.get("value")) <= 0:
                        raise CoalitionModelError(f"bad ui.{field} value")

    power = value.get("power")
    if power is not None and runtime_available(value):
        if not isinstance(power, dict) or power.get("available") is not True:
            raise CoalitionModelError("bad power block")
        if not isinstance(power.get("actors"), dict):
            raise CoalitionModelError("bad power.actors")
    return value


# --------------------------------------------------------------------------- shared runtime helpers
def runtime_available(snapshot: dict[str, Any]) -> bool:
    runtime = snapshot.get("runtime")
    return isinstance(runtime, dict) and runtime.get("available") is True


def power_block(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    power = snapshot.get("power")
    if isinstance(power, dict) and power.get("available") is True and runtime_available(snapshot):
        return power
    return None


def _targeters(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    intent = snapshot.get("intention") or {}
    return [item for item in (intent.get("targeters") or []) if isinstance(item, dict)]


def _advice_has_truce(tag: str, snapshot: dict[str, Any] | None) -> bool:
    """Legacy truce fallback for snapshots written before ``gate.truce``.

    Only the advice group ``nonmember_truce`` for the same tag is recognised;
    it does not cover members or rivals, so new Node snapshots always carry
    the explicit boolean gate field.
    """
    if not tag or not isinstance(snapshot, dict):
        return False
    advice = snapshot.get("advice")
    items = advice.get("items") if isinstance(advice, dict) else None
    if not isinstance(items, list):
        return False
    for item in items:
        if (
            isinstance(item, dict)
            and item.get("tag") == tag
            and item.get("group") == "nonmember_truce"
        ):
            return True
    return False


def _targeter_has_truce(item: dict[str, Any], snapshot: dict[str, Any] | None) -> bool:
    """Whether a targeter is under truce with the player.

    The explicit ``gate.truce`` boolean is authoritative.  When it is absent or
    null (older snapshots), ``advice.items`` with the same tag in group
    ``nonmember_truce`` is the legacy fallback; otherwise the country counts as
    not under truce.
    """
    gate = item.get("gate")
    gate = gate if isinstance(gate, dict) else {}
    truce = gate.get("truce")
    if truce is True:
        return True
    if truce is None and _advice_has_truce(str(item.get("tag") or ""), snapshot):
        return True
    return False


def is_eligible_targeter(item: Any, snapshot: dict[str, Any] | None = None) -> bool:
    """Whether a targeter is shown in the default ``可包围`` scope.

    ``intention.targeters`` already guarantees G1 (preferred target == player)
    and excludes the human player, its subjects and invalid tags.  The default
    scope now hides only targeters under truce with the player; gate outcomes
    (G2-G5) never hide a row.  In particular formal members and non-members that
    fail G2 and/or G4 (for example only because of the strength threshold)
    stay visible.  ``all`` keeps even the truce targeters.

    When the explicit ``gate.truce`` field is absent/None (older snapshots),
    ``advice.items`` with the same tag in group ``nonmember_truce`` is used as
    a truce fallback; otherwise the country counts as not under truce.
    """
    if not isinstance(item, dict):
        return False
    return not _targeter_has_truce(item, snapshot)


def _eligible_targeters(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in _targeters(snapshot) if is_eligible_targeter(item, snapshot)]


def _scoped_targeters(
    snapshot: dict[str, Any],
    targeter_scope: str = TARGETER_SCOPE_ALL,
) -> list[dict[str, Any]]:
    """``intention.targeters`` restricted to the requested page-1/2 scope."""
    if normalize_targeter_scope(targeter_scope) == TARGETER_SCOPE_ALL:
        return _targeters(snapshot)
    return _eligible_targeters(snapshot)


def player_at_war_with(snapshot: dict[str, Any]) -> set[str]:
    """Tags the player is currently at war with.

    The service exposes ui.playerAtWarWith from the save's
    current_at_war_with.  Older/offline snapshots fall back to the war
    defenders recorded by the advice layer.
    """
    ui = snapshot.get("ui")
    if isinstance(ui, dict) and isinstance(ui.get("playerAtWarWith"), list):
        return {str(tag) for tag in ui["playerAtWarWith"] if _valid_tag(tag)}
    war = ((snapshot.get("advice") or {}).get("warContext")) or {}
    defenders = war.get("warDefenders") if isinstance(war, dict) else None
    if isinstance(defenders, list):
        return {str(tag) for tag in defenders if _valid_tag(tag)}
    return set()


def targeter_status(item: dict[str, Any], war_tags: set[str]) -> dict[str, str]:
    """Status rule for the country list: at war > joined > other.

    A country that is already a coalition member but is currently at war with
    the player (as VEN/GEN/CIR are in the reference save) must still be
    visibly marked yellow; peacetime members use red, the rest ink black.
    """
    tag = str(item.get("tag") or "")
    if tag in war_tags:
        key = "atwar"
    elif item.get("isMember") is True:
        key = "joined"
    else:
        key = "other"
    return {
        "key": key,
        "label": STATUS_LABELS[key],
        "tone": STATUS_TONES[key],
    }


# --------------------------------------------------------------------------- page 1: strength pie + list
def _strength_value(power: dict[str, Any] | None, tag: str) -> int | None:
    if not isinstance(power, dict):
        return None
    cache = power.get("cacheByTag")
    value = as_number(cache.get(tag)) if isinstance(cache, dict) else None
    if value is None:
        calc = power.get("calcByTag")
        value = as_number(calc.get(tag)) if isinstance(calc, dict) else None
    if value is None or value < 0:
        return None
    return int(value)


def strength_distribution(
    snapshot: dict[str, Any],
    max_slices: int = STRENGTH_MAX_SLICES,
    theme: dict[str, Any] | None = None,
    targeter_scope: str = TARGETER_SCOPE_ALL,
) -> dict[str, Any]:
    """Page 1 data: every potential-coalition country plus donut slices.

    Every potential country gets its own colour from the theme/count palette
    generator; the same ``color`` paints its donut slice and the small square
    in front of its name in the right-hand legend list.  With the default
    ``max_slices`` the ten largest positive countries are drawn individually;
    only countries ranked 11th or lower are summed into one neutral gray
    "其他 N 国" slice.  Fewer than eleven countries therefore never produce an
    Other slice.

    ``items`` keeps every country (for data consumers and colour stability).
    ``listItems`` is what the right-hand list renders: the top ten countries
    followed by a single aggregated Other row when countries remain.  The
    Other row always uses the neutral gray swatch, has no status colour (it is
    gray whether its members are at war, joined, or neither), and carries the
    summed value / percentage plus the hidden member tags.
    """
    requested_scope = normalize_targeter_scope(targeter_scope)
    all_targeters = _targeters(snapshot)
    eligible_targeters = [item for item in all_targeters if is_eligible_targeter(item, snapshot)]
    scoped_targeters = all_targeters if requested_scope == TARGETER_SCOPE_ALL else eligible_targeters
    all_count = len(all_targeters)
    eligible_count = len(eligible_targeters)
    runtime_ok = runtime_available(snapshot)
    power = power_block(snapshot)
    war_tags = player_at_war_with(snapshot)
    max_slices = max(2, int(max_slices))

    items: list[dict[str, Any]] = []
    for order, item in enumerate(scoped_targeters):
        tag = str(item.get("tag") or "")
        name = str(item.get("name") or "") or tag
        status = targeter_status(item, war_tags)
        value = _strength_value(power, tag) if runtime_ok else None
        items.append(
            {
                "order": order,
                "tag": tag,
                "name": name,
                "label": f"{name}（{tag}）" if name and name != tag else tag,
                "isMember": item.get("isMember") is True,
                "statusKey": status["key"],
                "statusLabel": status["label"],
                "tone": status["tone"],
                "value": value,
                "pct": None,
            }
        )

    active_theme = theme or LIGHT_THEME
    palette = generate_country_colors(active_theme, len(items))
    for item in items:
        item["color"] = palette[item["order"]]

    has_values = any(item["value"] is not None for item in items)
    total_value = sum(item["value"] for item in items if item["value"]) if has_values else None
    positive = [item for item in items if item["value"] and item["value"] > 0]
    if has_values and total_value and total_value > 0:
        for item in items:
            if item["value"] is not None:
                item["pct"] = round(item["value"] * 100.0 / total_value, 1)
        positive.sort(key=lambda it: (-(it["value"] or 0), it["order"]))
        items.sort(key=lambda it: (-(it["value"] if it["value"] is not None else -1), it["order"]))

    top_count = max_slices - 1
    head, tail = positive, []
    if len(positive) > top_count:
        head, tail = positive[:top_count], positive[top_count:]
    neutral_color = str(active_theme.get("neutral") or "#8A99AD")
    # Countries left after the ten named rows (includes zero-strength ones).
    list_tail = items[top_count:]
    slices: list[dict[str, Any]] = []
    for item in head:
        slices.append(
            {
                "key": item["tag"],
                "label": item["tag"],
                "value": item["value"],
                "pct": item["pct"],
                "tone": item["tone"],
                "color": item["color"],
                "isOther": False,
            }
        )
    if tail and total_value:
        tail_value = sum(item["value"] for item in tail if item["value"])
        slices.append(
            {
                "key": "__other__",
                # Count every country grouped into Other (including any
                # zero-strength countries), so the ring caption matches the
                # gray Other row in the right-hand list exactly.
                "label": f"其他 {len(list_tail)} 国",
                "value": tail_value,
                "pct": round(tail_value * 100.0 / total_value, 1),
                "tone": "neutral",
                "color": neutral_color,
                "isOther": True,
            }
        )

    # Right-hand list rows: top N countries (by value when available, stable
    # targeter order otherwise) plus one neutral Other row for the rest.
    list_items: list[dict[str, Any]] = list(items[:top_count])
    if list_tail:
        tail_values = [item.get("value") for item in list_tail]
        if tail_values and all(value is not None for value in tail_values):
            other_value: int | None = int(sum(tail_values))
        else:
            other_value = None
        if other_value is not None and total_value and total_value > 0:
            other_pct: float | None = round(other_value * 100.0 / total_value, 1)
        elif other_value == 0:
            other_pct = 0.0
        else:
            other_pct = None
        other_label = f"其他 {len(list_tail)} 国"
        list_items.append(
            {
                "order": len(items),
                "tag": "__other__",
                "key": "__other__",
                "name": other_label,
                "label": other_label,
                "value": other_value,
                "pct": other_pct,
                "color": neutral_color,
                "isOther": True,
                "isMember": False,
                "statusKey": "other",
                "statusLabel": "其他",
                "tone": "neutral",
                "members": [str(item.get("tag") or "") for item in list_tail],
                # Full rows for the expandable Other list (sorted strongest
                # first; includes every tail country, even zero-strength ones).
                "memberItems": [dict(item) for item in list_tail],
            }
        )
    return {
        "runtime": runtime_ok,
        "hasValues": bool(slices),
        "totalValue": int(total_value) if total_value else None,
        "items": items,
        "listItems": list_items,
        "topCount": top_count,
        "listOmitted": len(list_tail),
        "slices": slices,
        "omittedSlices": len(list_tail),
        "maxSlices": max_slices,
        "countryCount": len(items),
        "countryCountWithValue": len(positive),
        "warTags": sorted(war_tags),
        "scope": requested_scope,
        "allCount": all_count,
        "eligibleCount": eligible_count,
        "hiddenCount": all_count - eligible_count,
    }


# --------------------------------------------------------------------------- page 2: anger chart + troop preview
def _unit_gain_states(power: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per-arm marginal gain *and* whether the runtime actually published it.

    ``known`` is True only when ``power.unitGains`` carries a non-negative
    finite number for that arm.  A known gain of ``0`` is a real zero
    marginal gain (e.g. artillery before it contributes); a missing key, a
    ``null`` block or a non-numeric value is *unknown* data.  The two must
    never be conflated: the runtime bridge deliberately withholds
    ``unitGains`` when its read-only model is not usable, and treating that
    as "every arm has zero gain" produced a false all-``+∞`` preview.
    """
    gains = power.get("unitGains") if isinstance(power.get("unitGains"), dict) else {}
    result: dict[str, dict[str, Any]] = {}
    for kind in ARMS:
        entry = gains.get(kind)
        raw = entry if isinstance(entry, (int, float)) and not isinstance(entry, bool) else (
            entry.get("q15Gain") if isinstance(entry, dict) else None
        )
        number = as_number(raw)
        known = number is not None and number >= 0
        result[kind] = {"known": bool(known), "gain": int(number) if known else None}
    return result


def _unit_gains(power: dict[str, Any]) -> dict[str, int | None]:
    """Per-arm marginal gains, ``None`` where the runtime did not publish one."""
    return {kind: state["gain"] for kind, state in _unit_gain_states(power).items()}


def _gain_display_state(
    counts: dict[str, Any], gains_known: dict[str, bool]
) -> tuple[dict[str, bool], dict[str, bool]]:
    """Return ``(infinite, unavailable)`` per arm for the signed preview labels.

    ``∞`` is reserved for arms whose *known* marginal gain is zero (an
    explicit zero in ``power.unitGains``).  An arm whose gain was never
    published is reported as unavailable, so the card can show ``—`` instead
    of inventing ``∞`` from missing data.
    """
    infinite = {kind: bool(counts.get(kind) is None and gains_known.get(kind)) for kind in ARMS}
    unavailable = {kind: bool(counts.get(kind) is None and not gains_known.get(kind)) for kind in ARMS}
    return infinite, unavailable


def unit_gain(power: dict[str, Any] | None, kind: str) -> int | None:
    if not isinstance(power, dict):
        return None
    return _unit_gains(power).get(kind)


def runtime_out1(n: float, d: float) -> int | None:
    if not (d > 0) or not (n >= 0):
        return None
    q = math.floor((n * Q15) / d)
    return (q * 1000 * 2 + Q15) // (2 * Q15)


def anger_from_out1(out1: Any) -> tuple[int, bool]:
    """Return ``(anger_value, is_angry)`` from a raw strength-gate out1.

    The displayed anger is the *excess* over the 750 threshold:
    ``anger = out1 - 750`` while ``out1 > 750``; at ``out1 == 750`` and below
    it is 0 (not angry).  out1 itself is never shown on the vertical axis.
    """
    value = as_number(out1)
    if value is None or value <= ANGER_THRESHOLD:
        return 0, False
    excess = int(round(value - ANGER_THRESHOLD))
    if excess <= 0:
        return 0, False
    return excess, True


def _minimum_added_s_to_zero_anger(actor: dict[str, Any]) -> int | None:
    """Smallest added S that makes this actor's anger exactly 0 (out1 <= 750)."""
    n = as_number(actor.get("n"))
    d = as_number(actor.get("d"))
    out1 = as_number(actor.get("out1"))
    if out1 is None:
        return None
    if out1 <= ANGER_THRESHOLD:
        return 0
    if n is None or d is None or d <= 0:
        return None
    if runtime_out1(n, d + 1) is None:
        return None
    low, high = 0, 1
    while high < 1 << 50:
        value = runtime_out1(n, d + high)
        if value is not None and value <= ANGER_THRESHOLD:
            break
        high *= 2
    if high >= 1 << 50:
        return None
    while low + 1 < high:
        mid = (low + high) // 2
        value = runtime_out1(n, d + mid)
        if value is not None and value <= ANGER_THRESHOLD:
            high = mid
        else:
            low = mid
    return high


def _clean_counts(counts: dict[str, Any] | None) -> dict[str, int]:
    counts = counts or {}
    out: dict[str, int] = {}
    for kind in ARMS:
        number = as_number(counts.get(kind)) if isinstance(counts, dict) else None
        out[kind] = max(0, min(99999, int(number))) if number is not None else 0
    return out


def anger_required(
    snapshot: dict[str, Any],
    targeter_scope: str = TARGETER_SCOPE_ALL,
) -> dict[str, Any]:
    """Troops needed (one arm alone) to make every currently angry AI's anger 0.

    With the anger definition ``max(0, out1 - 750)``, every angry actor must
    reach ``out1 <= 750``.  A ``None`` count means that arm cannot do it with
    the current marginal gain (in particular artillery when gain is 0); the UI
    renders that as ``∞`` rather than 0.
    """
    power = power_block(snapshot)
    if not isinstance(power, dict):
        return {
            "available": False,
            "angryCount": 0,
            "counts": {k: None for k in ARMS},
            "infinite": {k: False for k in ARMS},
            "maxMinS": None,
            "allZero": False,
        }
    scope = normalize_targeter_scope(targeter_scope)
    targeters = _scoped_targeters(snapshot, scope)
    actors = power.get("actors") if isinstance(power.get("actors"), dict) else {}
    gains = _unit_gains(power)
    if not targeters and _targeters(snapshot):
        # The scope is empty although targeters exist (eligible shown none):
        # never claim "all zero, nothing to clear" for an empty selection.
        return {
            "available": True,
            "angryCount": 0,
            "counts": {kind: None for kind in ARMS},
            "infinite": {kind: False for kind in ARMS},
            "maxMinS": None,
            "gains": gains,
            "allZero": False,
            "reason": "no-eligible",
            "state": "no-eligible",
            "scope": scope,
        }
    angry: list[str] = []
    max_min: int | None = 0
    for item in targeters:
        tag = str(item.get("tag") or "")
        actor = actors.get(tag)
        if not isinstance(actor, dict) or actor.get("unknown") is True:
            continue
        out1 = as_number(actor.get("out1"))
        if out1 is None or out1 <= ANGER_THRESHOLD:
            continue
        angry.append(tag)
        minimum = _minimum_added_s_to_zero_anger(actor)
        if minimum is None:
            max_min = None
        elif max_min is not None:
            max_min = max(max_min, minimum)
    if not angry:
        return {
            "available": True,
            "angryCount": 0,
            "counts": {kind: 0 for kind in ARMS},
            "infinite": {kind: False for kind in ARMS},
            "maxMinS": 0,
            "gains": gains,
            "allZero": True,
        }
    counts: dict[str, int | None] = {}
    for kind in ARMS:
        gain = gains.get(kind)
        if max_min is None or max_min <= 0:
            counts[kind] = 0 if max_min == 0 else None
        elif gain and gain > 0:
            counts[kind] = int(math.ceil(max_min / gain))
        else:
            counts[kind] = None
    infinite = {kind: counts[kind] is None for kind in ARMS}
    return {
        "available": True,
        "angryCount": len(angry),
        "counts": counts,
        "infinite": infinite,
        "maxMinS": max_min,
        "gains": gains,
        "allZero": False,
    }


def _layoff_counts(gains: dict[str, int | None], strength: float | None) -> tuple[dict[str, int | None], dict[str, bool]]:
    """Convert an S(X) cut into per-arm full-strength regiment counts."""
    counts: dict[str, int | None] = {}
    infinite: dict[str, bool] = {}
    number = as_number(strength)
    if number is None or number < 0:
        return ({kind: None for kind in ARMS}, {kind: False for kind in ARMS})
    for kind in ARMS:
        gain = gains.get(kind)
        if number == 0:
            counts[kind] = 0
        elif gain and gain > 0:
            counts[kind] = int(math.ceil(number / gain))
        else:
            counts[kind] = None
        infinite[kind] = counts[kind] is None
    return counts, infinite


def _first_anger_cut(n: float, d: float, max_cut: int) -> int | None:
    """Smallest integer R in [0, max_cut] with out1(n, d - R) > 750."""
    if n is None or d is None or not (d > 0) or n < 0 or max_cut < 0:
        return None
    if (runtime_out1(n, d) or 0) > ANGER_THRESHOLD:
        return 0
    if (runtime_out1(n, d - max_cut) or 0) <= ANGER_THRESHOLD:
        return None
    low, high = 0, int(max_cut)
    while low + 1 < high:
        mid = (low + high) // 2
        value = runtime_out1(n, d - mid)
        if value is not None and value > ANGER_THRESHOLD:
            high = mid
        else:
            low = mid
    return high


def army_cut_plan(
    snapshot: dict[str, Any],
    targeter_scope: str = TARGETER_SCOPE_ALL,
) -> dict[str, Any]:
    """Return the page-2 upward army-cut slider plan for the current snapshot.

    The slider is a frozen-baseline what-if: removing R strength units from the
    player lowers every actor's denominator ``D`` to ``d - R`` (N unchanged).
    ``R = S(T)`` is the model's "no player army" point.

    Three product states:

    * ``angry``      at least one targeter already has out1 > 750.  Travel is
                     ``0..S(T)`` so the top is the zero-army counterfactual.
    * ``no-angry``   some countries still prefer a coalition against us but no
                     one is angry yet.  A detent is placed at the exact first
                     anger threshold R*.  When R* exceeds S(T) (possible when
                     allies/subjects keep D large even at zero own army) the
                     travel is extended to ``d_min - Q15`` so the threshold is
                     still an interior, reachable detent.  Such a value is a
                     theoretical sensitivity preview and flagged beyondArmy.
    * ``no-intention`` runtime is usable but nobody targets us: no upward
                     travel; the UI shakes and shows the gentle message.

    Missing runtime/power is ``unavailable`` (or ``incomplete`` when usable
    data is missing) and never masquerades as the cute no-intention state.
    """
    if not runtime_available(snapshot):
        return {"available": False, "canSlide": False, "reason": "unavailable"}
    power = power_block(snapshot)
    if not isinstance(power, dict):
        return {"available": False, "canSlide": False, "reason": "unavailable"}
    scope = normalize_targeter_scope(targeter_scope)
    all_targeters = _targeters(snapshot)
    targeters = _scoped_targeters(snapshot, scope)
    if not targeters and all_targeters:
        # The eligible scope is empty while the full preference list is not.
        # This is a distinct locked state, never "no-intention" (nobody
        # targets us) and never a slide-able zero/angry plan.
        return {
            "available": True,
            "canSlide": False,
            "locked": True,
            "reason": "no-eligible",
            "state": "no-eligible",
            "angryCount": 0,
            "totalCount": 0,
            "armyCutMax": 0,
            "armyCutNotch": None,
            "notchFraction": None,
            "triggerTags": (),
            "triggerOut1": None,
            "triggerAnger": None,
            "gentleMessage": None,
            "scope": scope,
            "allCount": len(all_targeters),
            "eligibleCount": 0,
            "hiddenCount": len(all_targeters),
        }
    intention = snapshot.get("intention") if isinstance(snapshot.get("intention"), dict) else {}
    baseline_angry = 0
    try:
        baseline_angry = sum(
            1 for item in targeters
            if as_number(((power.get("actors") or {}).get(str(item.get("tag") or "")) or {}).get("out1")) is not None
            and (as_number(((power.get("actors") or {}).get(str(item.get("tag") or "")) or {}).get("out1")) or 0) > ANGER_THRESHOLD
        )
    except Exception:
        baseline_angry = 0
    if not targeters:
        members = intention.get("members") if isinstance(intention.get("members"), list) else []
        if members:
            return {
                "available": True, "canSlide": False, "reason": "incomplete",
                "angryCount": 0, "totalCount": 0, "gentleMessage": GENTLE_NO_INTENTION_MESSAGE,
            }
        return {
            "available": True, "canSlide": False, "reason": "no-intention",
            "angryCount": 0, "totalCount": 0, "armyCutMax": 0,
            "armyCutNotch": None, "notchFraction": None,
            "triggerTags": (), "triggerOut1": None, "triggerAnger": None,
            "gentleMessage": GENTLE_NO_INTENTION_MESSAGE,
        }
    actors = power.get("actors") if isinstance(power.get("actors"), dict) else {}
    cache = power.get("cacheByTag") if isinstance(power.get("cacheByTag"), dict) else {}
    target_block = power.get("target") if isinstance(power.get("target"), dict) else {}
    player_tag = str(
        target_block.get("tag")
        or (snapshot.get("player") or {}).get("tag") if isinstance(snapshot.get("player"), dict) else snapshot.get("player")
        or ""
    ).strip().upper()
    target_s = as_number(target_block.get("cacheS"))
    if target_s is None and player_tag:
        target_s = as_number(cache.get(player_tag))
    army_strength = int(math.floor(target_s)) if target_s is not None and math.isfinite(target_s) and target_s > 0 else None
    metas: list[dict[str, Any]] = []
    for item in targeters:
        tag = str(item.get("tag") or "")
        actor = actors.get(tag)
        if not isinstance(actor, dict) or actor.get("unknown") is True:
            return {
                "available": True, "canSlide": False, "reason": "incomplete",
                "angryCount": baseline_angry, "totalCount": len(targeters),
                "armyStrength": army_strength, "gentleMessage": GENTLE_NO_INTENTION_MESSAGE,
            }
        n = as_number(actor.get("n"))
        d = as_number(actor.get("d"))
        out1 = as_number(actor.get("out1"))
        if out1 is None and n is not None and d is not None:
            out1 = runtime_out1(n, d)
        if n is None or n < 0 or d is None or not (d > 0) or out1 is None:
            return {
                "available": True, "canSlide": False, "reason": "incomplete",
                "angryCount": baseline_angry, "totalCount": len(targeters),
                "armyStrength": army_strength, "gentleMessage": GENTLE_NO_INTENTION_MESSAGE,
            }
        metas.append({"tag": tag, "n": n, "d": d, "out1": out1})
    gains = _unit_gains(power)
    angry_tags = [meta["tag"] for meta in metas if meta["out1"] > ANGER_THRESHOLD]
    if army_strength is None or army_strength <= 0:
        return {
            "available": True, "canSlide": False, "reason": "incomplete",
            "angryCount": len(angry_tags), "totalCount": len(targeters),
            "armyStrength": army_strength, "gentleMessage": GENTLE_NO_INTENTION_MESSAGE,
        }
    d_min = min(float(meta["d"]) for meta in metas)
    extreme_max = int(math.floor(max(0.0, d_min - Q15)))
    layoff_zero, infinite_zero = _layoff_counts(gains, float(army_strength))
    base = {
        "available": True,
        "angryCount": len(angry_tags),
        "totalCount": len(targeters),
        "armyStrength": army_strength,
        "armyCutZero": army_strength,
        "armyCutZeroExtended": extreme_max,
        "layoffAtZeroArmy": layoff_zero,
        "layoffAtZeroArmyInfinite": infinite_zero,
        "gentleMessage": GENTLE_NO_INTENTION_MESSAGE,
    }
    if angry_tags:
        cut_max = army_strength
        layoff_max, infinite_max = _layoff_counts(gains, float(cut_max))
        return {
            **base,
            "canSlide": True,
            "reason": "angry",
            "state": "angry",
            "armyCutMax": cut_max,
            "armyCutExtended": False,
            "beyondArmy": False,
            "armyCutNotch": None,
            "notchFraction": None,
            "triggerTags": (),
            "triggerOut1": None,
            "triggerAnger": None,
            "layoffRequired": {kind: None for kind in ARMS},
            "layoffInfinite": {kind: False for kind in ARMS},
            "layoffAtMax": layoff_max,
            "layoffAtMaxInfinite": infinite_max,
            "angryTags": tuple(angry_tags),
        }
    # No one is angry yet, but targeters exist: find the first threshold.
    best_r: int | None = None
    for meta in metas:
        candidate = _first_anger_cut(meta["n"], meta["d"], extreme_max)
        if candidate is not None and candidate > 0 and (best_r is None or candidate < best_r):
            best_r = candidate
    if best_r is None:
        return {
            **base,
            "canSlide": False,
            "reason": "incomplete",
            "state": "incomplete",
            "armyCutMax": 0,
            "armyCutExtended": False,
            "beyondArmy": False,
            "armyCutNotch": None,
            "notchFraction": None,
            "triggerTags": (),
            "triggerOut1": None,
            "triggerAnger": None,
            "layoffRequired": {kind: None for kind in ARMS},
            "layoffInfinite": {kind: False for kind in ARMS},
            "angryTags": (),
        }
    extended = best_r > army_strength
    cut_max = max(army_strength, best_r) if extended else army_strength
    if extended:
        cut_max = max(cut_max, extreme_max)
    notch_fraction = max(0.0, min(1.0, float(best_r) / float(cut_max))) if cut_max > 0 else None
    trigger_tags = tuple(
        meta["tag"] for meta in metas
        if best_r <= extreme_max and (runtime_out1(meta["n"], meta["d"] - best_r) or 0) > ANGER_THRESHOLD
    )
    trigger_out1 = runtime_out1(
        next(meta["n"] for meta in metas if meta["tag"] in trigger_tags),
        next(meta["d"] for meta in metas if meta["tag"] in trigger_tags) - best_r,
    ) if trigger_tags else None
    layoff, infinite = _layoff_counts(gains, float(best_r))
    layoff_max, infinite_max = _layoff_counts(gains, float(cut_max))
    return {
        **base,
        "canSlide": True,
        "reason": "no-angry",
        "state": "no-angry",
        "armyCutMax": cut_max,
        "armyCutExtended": bool(extended),
        "beyondArmy": bool(extended),
        "armyCutNotch": best_r,
        "notchFraction": notch_fraction,
        "triggerTags": trigger_tags,
        "triggerOut1": trigger_out1,
        "triggerAnger": max(0, (trigger_out1 or 0) - ANGER_THRESHOLD) if trigger_out1 is not None else None,
        "layoffRequired": layoff,
        "layoffInfinite": infinite,
        "layoffAtMax": layoff_max,
        "layoffAtMaxInfinite": infinite_max,
        "angryTags": (),
    }


def army_clear_plan(
    snapshot: dict[str, Any],
    targeter_scope: str = TARGETER_SCOPE_ALL,
) -> dict[str, Any]:
    """Return the downward ("reinforce until anger is cleared") slider plan.

    This is the mirror image of :func:`army_cut_plan`: adding ``ΔS`` strength
    to the player raises every actor's denominator to ``d + ΔS`` (N stays the
    same).  ``anger_required`` already computes the smallest total added
    strength that makes every currently angry AI reach ``out1 <= 750`` and the
    per-arm regiment counts; here that strength becomes the downward travel
    range of the centred slider.

    When runtime is usable and targeters exist but nobody is angry yet, the
    downward gesture is still available as a truthful "clear preview": no
    extra strength is needed (``armyClearMax=0``), the rows stay at 0 and the
    bottom shows the cleared ice-blue zero stage.  A no-intention snapshot
    (nobody targets us) remains locked at the centre, exactly like the upward
    direction.  Missing runtime data is unavailable / incomplete rather than
    "cleared".
    """
    if not runtime_available(snapshot):
        return {"available": False, "canClear": False, "reason": "unavailable", "state": "unavailable"}
    power = power_block(snapshot)
    if not isinstance(power, dict):
        return {"available": False, "canClear": False, "reason": "unavailable", "state": "unavailable"}
    scope = normalize_targeter_scope(targeter_scope)
    all_targeters = _targeters(snapshot)
    targeters = _scoped_targeters(snapshot, scope)
    if not targeters and all_targeters:
        return {
            "available": True,
            "canClear": False,
            "locked": True,
            "reason": "no-eligible",
            "state": "no-eligible",
            "angryCount": 0,
            "clearCounts": {kind: None for kind in ARMS},
            "clearInfinite": {kind: False for kind in ARMS},
            "clearAllZero": False,
            "armyClearMax": 0,
            "gentleMessage": None,
            "scope": scope,
            "allCount": len(all_targeters),
            "eligibleCount": 0,
            "hiddenCount": len(all_targeters),
        }
    required = anger_required(snapshot, targeter_scope=scope)
    if not required.get("available"):
        return {"available": False, "canClear": False, "reason": "unavailable", "state": "unavailable"}
    counts = {kind: (required.get("counts") or {}).get(kind) for kind in ARMS}
    infinite = {kind: bool((required.get("infinite") or {}).get(kind)) for kind in ARMS}
    max_min = as_number(required.get("maxMinS"))
    all_zero = bool(required.get("allZero"))
    base = {
        "available": True,
        "angryCount": int(required.get("angryCount") or 0),
        "clearCounts": counts,
        "clearInfinite": infinite,
        "clearAllZero": all_zero,
        "armyClearMax": 0,
        "reason": "incomplete",
        "state": "incomplete",
        "canClear": False,
    }
    if all_zero:
        if not targeters:
            return base
        # Already-zero baseline with real targeters: allow the downward
        # gesture as a zero-cost clear preview (no strength is added).
        return {
            **base,
            "canClear": True,
            "reason": "already-zero",
            "state": "already-zero",
        }
    if max_min is None or max_min <= 0 or not math.isfinite(max_min):
        return base
    clear_max = int(math.floor(max_min))
    if clear_max <= 0:
        return base
    return {
        **base,
        "armyClearMax": clear_max,
        "reason": "angry",
        "state": "angry",
        "canClear": True,
    }


def _page2_chart_rows(
    rows: list[dict[str, Any]],
    power: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Page-2 display rows: same top-10 as page 1, remainder as one Other row.

    The first page single-lists the ten strongest scoped targeters (strength
    value from ``cacheByTag`` descending when values exist, otherwise the
    stable targeter order) and folds every remaining country into a neutral
    ``__other__`` row.  Page 2 now mirrors that visibility: its chart receives
    those same ten single-country rows plus one ``__other__`` row carrying the
    arithmetic mean of the remaining countries' displayed anger values.
    The full per-country ``rows`` stay in the view for totals, plans, the
    slider, pacify membership and diagnostics; only this chart projection is
    grouped.  With ten countries or fewer nothing is folded (no Other row).
    """
    top_count = STRENGTH_MAX_SLICES - 1
    if len(rows) <= top_count:
        return list(rows)
    values_by_tag = {
        str(row.get("tag") or ""): _strength_value(power, str(row.get("tag") or ""))
        for row in rows
    }
    has_values = any(value is not None for value in values_by_tag.values())
    if has_values:
        ordered = sorted(
            rows,
            key=lambda row: (
                -(values_by_tag.get(str(row.get("tag") or "")) if values_by_tag.get(str(row.get("tag") or "")) is not None else -1),
                int(row.get("order") or 0),
            ),
        )
    else:
        ordered = list(rows)
    head = [dict(row) for row in ordered[:top_count]]
    tail = ordered[top_count:]
    # Keep page 2's existing anger-descending order among the ten visible
    # countries; the neutral Other column always sits at the far right.
    head.sort(key=lambda row: (-(row["out1"] if row.get("out1") is not None else -1), int(row.get("order") or 0)))
    member_values = [float(row.get("value") or 0) for row in tail]
    mean_value = sum(member_values) / float(len(member_values))
    # Anger values are integers per country; the aggregate shows the mean to
    # one decimal place (trailing .0 is trimmed by the chart's number label).
    average_value = float(math.floor(mean_value * 10.0 + 0.5) / 10.0)
    member_count = len(tail)
    other_label = f"其他 {member_count} 国"
    other = {
        "order": len(rows),
        "tag": "__other__",
        "name": other_label,
        "label": other_label,
        "chartLabel": f"其他 {member_count}",
        "out1": None,
        "rawAfter": None,
        "value": average_value,
        "meanValue": mean_value,
        "angry": average_value > 0.0,
        "calm": average_value <= 0.0,
        "missing": False,
        "pacified": False,
        "isOther": True,
        "memberCount": member_count,
        "members": tuple(str(row.get("tag") or "") for row in tail),
        "memberValues": tuple(float(row.get("value") or 0) for row in tail),
        "memberAngryCount": sum(1 for row in tail if row.get("angry")),
    }
    return head + [other]


def anger_view(
    snapshot: dict[str, Any],
    custom_counts: dict[str, Any] | None = None,
    suppress_all: bool = False,
    cascade_hook: AngerCascadeHook | None = None,
    pacify_mode: bool = False,
    pacified_tags: Any = None,
    removed_s: Any = 0,
    drawdown_fraction: Any = None,
    gentle_hint: bool = False,
    slider_position: Any = None,
    clear_fraction: Any = None,
    reinforced_s: Any = 0,
    targeter_scope: str = TARGETER_SCOPE_ALL,
) -> dict[str, Any]:
    """Page 2 view under the updated anger definition.

    * ``anger = max(0, out1 - 750)``: out1 at 750 means anger 0 (not angry);
      out1 942 shows anger 192.  The chart's vertical axis shows anger values
      only, never 750 or an out1 threshold line.
    * Pressing the visual switch previews every bar at 0.
    * Custom troop counts lower every AI's out1 in the same pass through the
      engine's marginal S gains.  A newly calmed AI does not by itself change
      other AIs' out1 in this pure-military model.
    * ``cascade_hook`` is the interface for a future diplomacy/coupled model:
      it is called for each newly calmed wave and may lower other actors'
      out1; the view iterates to a fixpoint and records every round.
    * ``pacify_mode`` is the page-2 "外交安抚" sandbox: pressing the embedded
      button activates the mode, and clicking an angry bar adds that AI to
      ``pacified_tags``.  The clicked AI is shown at 0; its strength plus
      qualified direct subjects, ``W(X) = S(X) + sum(S(qualified subjects))``,
      is removed from the other actors' numerator N in each wave.  Actors
      newly calmed by that removal leave the same way in the next wave
      (fixpoint, at most ``MAX_CASCADE_ROUNDS`` rounds); custom troop ΔS still
      enters D.  A supplied cascade hook may then continue lowering other
      actors for newly calmed waves.  This is a transparent scenario preview
      (an approximation, not a claim about actual game diplomacy).  Mode
      precedence is suppress > pacify > custom > actual.
    * ``removed_s`` / ``drawdown_fraction`` drive the upward army-cut
      slider (page 2 right rail).  ``D`` becomes
      ``d + custom_delta_s - removed_s`` so zero own troops (``removed_s =
      S(T)``) raises every AI's out1.  ``drawdown_fraction`` (0..1) scales the
      travel range from :func:`army_cut_plan` (including the no-angry
      first-anger detent and its optional theoretical extension).  The
      returned ``drawdown`` mapping carries fraction, detent/state data for
      the renderer and card; positive removal switches the mode to ``"cut"``.
      ``gentle_hint`` only affects the no-intention empty chart quote.
    * ``slider_position`` is the centred bidirectional slider position in
      [0, 1]: 0.5 is the current actual baseline (initial), 1.0 is the top
      (full army cut, same as ``drawdown_fraction=1``) and 0.0 is the bottom
      (reinforce by the strength needed to clear every angry AI's anger).
      ``clear_fraction`` (0..1 downward progress) and ``reinforced_s`` are the
      equivalent direct inputs.  Adding troops uses ``d + added_s`` while
      cutting uses ``d - removed_s``; both are pure what-if previews.  The
      legacy ``drawdown_fraction`` argument remains upward progress 0..1 so
      existing callers/tests keep their meaning.  ``view["slider"]`` exposes
      the centred state to the renderer/card; ``view["drawdown"]`` is kept as
      the upward-only legacy mapping.
    """
    if not runtime_available(snapshot):
        return {
        "available": False,
        "title": "AI 愤怒值需要游戏运行时数据",
        "message": "当前没有连接游戏运行时（游戏未运行或运行时桥不可用）。\n进入游戏后会自动采集各国实力值，这里才会画出愤怒值柱图并启用一键归零。",
        }
    power = power_block(snapshot)
    if not isinstance(power, dict):
        return {"available": False, "title": "运行时数据不可用", "message": "未能取得实力门槛数据，AI 愤怒值暂不可用。"}

    scope = normalize_targeter_scope(targeter_scope)
    all_targeters = _targeters(snapshot)
    eligible_targeters = [item for item in all_targeters if is_eligible_targeter(item, snapshot)]
    all_count = len(all_targeters)
    eligible_count = len(eligible_targeters)
    hidden_count = all_count - eligible_count
    scoped_targeters = all_targeters if scope == TARGETER_SCOPE_ALL else eligible_targeters
    no_eligible = all_count > 0 and not scoped_targeters
    no_intention = all_count == 0
    empty_state = "no-eligible" if no_eligible else ("no-intention" if no_intention else None)

    counts = _clean_counts(custom_counts)
    if no_eligible:
        # With no visible rows no preview (custom/suppress/pacify/cut) may be
        # active; the view stays on the actual empty state.
        counts = {kind: 0 for kind in ARMS}
    gain_states = _unit_gain_states(power)
    gains = {kind: gain_states[kind]["gain"] for kind in ARMS}
    gains_known = {kind: bool(gain_states[kind]["known"]) for kind in ARMS}
    verified_raw = power.get("unitGainsVerified")
    gains_verified = verified_raw if isinstance(verified_raw, bool) else None
    delta_s = sum((gains.get(kind) or 0) * counts[kind] for kind in ARMS)
    custom_active = any(counts[kind] > 0 for kind in ARMS)
    plan = army_cut_plan(snapshot, targeter_scope=scope)
    required = anger_required(snapshot, targeter_scope=scope)
    clear_plan = army_clear_plan(snapshot, targeter_scope=scope)
    clear_can = bool(clear_plan.get("canClear"))
    clear_max_s = int(clear_plan.get("armyClearMax") or 0) if clear_can else 0
    up_cut_max = int(plan.get("armyCutMax") or 0) if plan.get("canSlide") else 0

    def _unit_fraction(value: Any) -> float:
        number = as_number(value)
        return max(0.0, min(1.0, number)) if number is not None and math.isfinite(number) else 0.0

    up_cut_fraction = 0.0
    clear_progress = 0.0
    if slider_position is not None:
        position_raw = as_number(slider_position)
        position = (
            max(0.0, min(1.0, position_raw))
            if position_raw is not None and math.isfinite(position_raw)
            else 0.5
        )
        if position >= 0.5:
            up_cut_fraction = min(1.0, max(0.0, (position - 0.5) / 0.5))
        else:
            clear_progress = min(1.0, max(0.0, (0.5 - position) / 0.5))
    else:
        if drawdown_fraction is not None:
            up_cut_fraction = _unit_fraction(drawdown_fraction)
        if clear_fraction is not None:
            clear_progress = _unit_fraction(clear_fraction)
    locked = str(plan.get("reason") or "") in ("no-intention", "no-eligible")
    if not plan.get("canSlide") or locked:
        up_cut_fraction = 0.0
    if not clear_can or locked:
        clear_progress = 0.0

    direct_inputs = slider_position is None and drawdown_fraction is None and clear_fraction is None
    if direct_inputs:
        removed_raw = as_number(removed_s)
        added_raw = as_number(reinforced_s)
    else:
        removed_raw = None
        added_raw = None
    if direct_inputs:
        removed_value = (
            float(removed_raw)
            if removed_raw is not None and math.isfinite(removed_raw) and removed_raw > 0
            else 0.0
        )
        added_value = (
            float(added_raw)
            if added_raw is not None and math.isfinite(added_raw) and added_raw > 0
            else 0.0
        )
        if not plan.get("canSlide"):
            removed_value = 0.0
        if not clear_can or clear_max_s <= 0:
            added_value = 0.0
        if up_cut_max > 0:
            up_cut_fraction = max(0.0, min(1.0, removed_value / float(up_cut_max)))
        if clear_max_s > 0:
            clear_progress = max(0.0, min(1.0, added_value / float(clear_max_s)))
    else:
        removed_value = (
            float(int(round(up_cut_fraction * up_cut_max)))
            if plan.get("canSlide") and up_cut_max > 0 else 0.0
        )
        added_value = (
            float(int(round(clear_progress * clear_max_s)))
            if clear_can and clear_max_s > 0 else 0.0
        )
    drawdown_fraction_value = up_cut_fraction
    cut_active = removed_value > 0.0
    clear_active = clear_progress > 0.0
    slider_pos_value = round(max(0.0, min(1.0, 0.5 + 0.5 * up_cut_fraction - 0.5 * clear_progress)), 12)
    actors = power.get("actors") if isinstance(power.get("actors"), dict) else {}
    targeter_meta: list[dict[str, Any]] = []
    for order, item in enumerate(scoped_targeters):
        tag = str(item.get("tag") or "")
        name = str(item.get("name") or "") or tag
        actor = actors.get(tag) if isinstance(actors.get(tag), dict) else None
        base_out1 = as_number(actor.get("out1")) if actor else None
        n = as_number(actor.get("n")) if actor else None
        d = as_number(actor.get("d")) if actor else None
        if base_out1 is None and actor and actor.get("unknown") is not True and n is not None and d is not None:
            base_out1 = runtime_out1(n, d)
        base_angry = bool(anger_from_out1(base_out1)[1])
        targeter_meta.append(
            {
                "order": order,
                "tag": tag,
                "name": name,
                "base_out1": base_out1,
                "n": n,
                "d": d,
                "isMember": bool(item.get("isMember")),
                "base_angry": base_angry,
            }
        )
    baseline_angry = sum(1 for meta in targeter_meta if meta["base_angry"])

    targeter_tags = [meta["tag"] for meta in targeter_meta]
    if isinstance(pacified_tags, str):
        raw_pacified = [pacified_tags]
    elif pacified_tags is None:
        raw_pacified = []
    else:
        try:
            raw_pacified = list(pacified_tags)
        except TypeError:
            raw_pacified = []
    requested_set = {str(tag) for tag in raw_pacified if isinstance(tag, str)}
    # Real current targeters only, deduplicated in chart/row order.
    pacified_requested = [tag for tag in targeter_tags if tag in requested_set]
    pacify_on = bool(pacify_mode or pacified_requested)
    if suppress_all:
        mode = "suppress"
    elif pacify_on:
        mode = "pacify"
    elif cut_active:
        mode = "cut"
    elif clear_active:
        mode = "reinforce"
    elif custom_active:
        mode = "custom"
    else:
        mode = "actual"
    if no_eligible:
        mode = "actual"

    # 1) proposed out1 after the direct action (military preview / suppress)
    proposed: dict[str, float | None] = {}
    for meta in targeter_meta:
        tag = meta["tag"]
        base_out1 = meta["base_out1"]
        if mode == "suppress":
            proposed[tag] = 0.0 if base_out1 is not None else None
        elif mode in ("custom", "pacify", "cut", "reinforce") and (custom_active or cut_active or clear_active):
            if base_out1 is None or meta["n"] is None or meta["d"] is None:
                proposed[tag] = None
            else:
                computed = runtime_out1(
                    meta["n"],
                    meta["d"] + (delta_s if custom_active else 0.0) + added_value - removed_value,
                )
                proposed[tag] = float(computed) if computed is not None else None
        else:
            proposed[tag] = base_out1

    # 1b) built-in pacify what-if: the clicked AI is shown at 0; its S(X) plus
    #     qualified direct-subject strengths W(X) are removed from every other
    #     actor's numerator N.  Newly calmed actors leave the same way in the
    #     next wave, up to MAX_CASCADE_ROUNDS (a threshold feedback preview).
    cascade_active = cascade_hook is not None
    cascade_rounds = 0
    cascade_events: list[dict[str, Any]] = []
    cascade_round = 0
    pre_pacify_angry: dict[str, bool] = {}
    if mode == "pacify":
        pre_pacify_angry = {
            tag: (raw is not None and bool(anger_from_out1(raw)[1]))
            for tag, raw in proposed.items()
        }
        pacified_set = set(pacified_requested)
        for tag in pacified_requested:
            if proposed.get(tag) is not None:
                proposed[tag] = 0.0
        power_cache = power.get("cacheByTag") if isinstance(power.get("cacheByTag"), dict) else {}
        qualified = (
            power.get("qualifiedSubjectsByOwner")
            if isinstance(power.get("qualifiedSubjectsByOwner"), dict) else {}
        )

        def _cached_strength(owner: str) -> int:
            number = as_number(power_cache.get(owner)) if power_cache else None
            return int(number) if number is not None and number > 0 else 0

        contributions: dict[str, int] = {}
        for meta in targeter_meta:
            tag = meta["tag"]
            total = _cached_strength(tag)
            subs = qualified.get(tag)
            if isinstance(subs, (list, tuple, set)):
                for sub in sorted({str(item) for item in subs}):
                    if sub != tag and _valid_tag(sub):
                        total += _cached_strength(sub)
            contributions[tag] = total

        removed = set(pacified_requested)
        triggered_by = list(pacified_requested)
        iteration_angry = pre_pacify_angry
        while removed and cascade_round < MAX_CASCADE_ROUNDS:
            removed_strength = sum(contributions.get(tag, 0) for tag in removed)
            changes: list[dict[str, Any]] = []
            if removed_strength > 0:
                for meta in targeter_meta:
                    tag = meta["tag"]
                    if tag in removed:
                        continue
                    before = proposed.get(tag)
                    n, d = meta["n"], meta["d"]
                    if before is None or n is None or d is None or d <= 0:
                        continue
                    effective_d = d + (delta_s if custom_active else 0.0) + added_value - removed_value
                    candidate = runtime_out1(max(0.0, n - removed_strength), effective_d)
                    if candidate is None:
                        continue
                    candidate_f = float(candidate)
                    if candidate_f < before:
                        proposed[tag] = candidate_f
                        changes.append(
                            {
                                "tag": tag,
                                "before": float(before),
                                "after": candidate_f,
                                "note": "pacify:N-=W(X)",
                            }
                        )
            after_angry = {
                meta["tag"]: (
                    proposed.get(meta["tag"]) is not None
                    and bool(anger_from_out1(proposed.get(meta["tag"]))[1])
                )
                for meta in targeter_meta
            }
            calmed_wave = [
                tag for tag in targeter_tags
                if iteration_angry.get(tag) and not after_angry.get(tag)
                and proposed.get(tag) is not None
            ]
            new_to_remove = [tag for tag in calmed_wave if tag not in removed]
            if changes:
                cascade_active = True
                cascade_rounds += 1
                cascade_round += 1
                cascade_events.append(
                    {
                        "round": cascade_round,
                        "triggeredBy": list(triggered_by),
                        "changes": changes,
                    }
                )
            if not new_to_remove:
                break
            removed.update(new_to_remove)
            iteration_angry = after_angry
            triggered_by = new_to_remove

    # 2) optional coupled cascade: only newly calmed actors trigger a wave;
    #    a hook update may only lower another actor's out1, never raise it.
    if cascade_hook is not None and mode == "custom":
        cascade_active = True
        previous_angry = {meta["tag"]: meta["base_angry"] for meta in targeter_meta}
        while cascade_round < MAX_CASCADE_ROUNDS:
            current_raw = {
                meta["tag"]: proposed.get(meta["tag"]) for meta in targeter_meta
            }
            current_angry = {
                tag: (raw is not None and bool(anger_from_out1(raw)[1]))
                for tag, raw in current_raw.items()
            }
            calmed_now = [
                meta["tag"]
                for meta in targeter_meta
                if previous_angry.get(meta["tag"]) and not current_angry.get(meta["tag"])
                and current_raw.get(meta["tag"]) is not None
            ]
            if not calmed_now:
                break
            actor_states = tuple(
                CascadeActor(
                    tag=meta["tag"],
                    out1=current_raw.get(meta["tag"]),
                    anger_value=anger_from_out1(current_raw.get(meta["tag"]))[0],
                    angry=current_angry.get(meta["tag"], False),
                    is_member=meta["isMember"],
                )
                for meta in targeter_meta
            )
            context = CascadeContext(
                round_index=cascade_round,
                action="custom_troops",
                calmed_tags=tuple(calmed_now),
                actors=actor_states,
                snapshot=snapshot,
            )
            try:
                raw_updates = cascade_hook.resolve(context) or {}
            except Exception:
                # A future extension must never take down the chart.
                raw_updates = {}
            valid_tags = {meta["tag"] for meta in targeter_meta}
            changes: list[dict[str, Any]] = []
            for tag, update in raw_updates.items():
                if tag not in valid_tags:
                    continue
                before = proposed.get(tag)
                if before is None:
                    continue
                if isinstance(update, CascadeUpdate):
                    candidate, note = update.out1, update.note
                else:
                    candidate, note = update, ""
                number = as_number(candidate)
                if number is None or number < 0 or number >= before:
                    continue
                proposed[tag] = float(number)
                changes.append(
                    {
                        "tag": tag,
                        "before": before,
                        "after": float(number),
                        "note": str(note or ""),
                    }
                )
            if not changes:
                break
            cascade_rounds += 1
            cascade_events.append(
                {
                    "round": cascade_round + 1,
                    "triggeredBy": list(calmed_now),
                    "changes": changes,
                }
            )
            previous_angry = current_angry
            cascade_round += 1
    elif cascade_hook is not None and mode == "pacify":
        cascade_active = True
        previous_angry = pre_pacify_angry
        while cascade_round < MAX_CASCADE_ROUNDS:
            current_raw = {
                meta["tag"]: proposed.get(meta["tag"]) for meta in targeter_meta
            }
            current_angry = {
                tag: (raw is not None and bool(anger_from_out1(raw)[1]))
                for tag, raw in current_raw.items()
            }
            calmed_now = [
                meta["tag"]
                for meta in targeter_meta
                if previous_angry.get(meta["tag"]) and not current_angry.get(meta["tag"])
                and current_raw.get(meta["tag"]) is not None
            ]
            if not calmed_now:
                break
            actor_states = tuple(
                CascadeActor(
                    tag=meta["tag"],
                    out1=current_raw.get(meta["tag"]),
                    anger_value=anger_from_out1(current_raw.get(meta["tag"]))[0],
                    angry=current_angry.get(meta["tag"], False),
                    is_member=meta["isMember"],
                )
                for meta in targeter_meta
            )
            context = CascadeContext(
                round_index=cascade_round,
                action="pacify",
                calmed_tags=tuple(calmed_now),
                actors=actor_states,
                snapshot=snapshot,
            )
            try:
                raw_updates = cascade_hook.resolve(context) or {}
            except Exception:
                raw_updates = {}
            valid_tags = {meta["tag"] for meta in targeter_meta}
            changes: list[dict[str, Any]] = []
            for tag, update in raw_updates.items():
                if tag not in valid_tags:
                    continue
                before = proposed.get(tag)
                if before is None:
                    continue
                if isinstance(update, CascadeUpdate):
                    candidate, note = update.out1, update.note
                else:
                    candidate, note = update, ""
                number = as_number(candidate)
                if number is None or number < 0 or number >= before:
                    continue
                proposed[tag] = float(number)
                changes.append(
                    {
                        "tag": tag,
                        "before": before,
                        "after": float(number),
                        "note": str(note or ""),
                    }
                )
            if not changes:
                break
            cascade_rounds += 1
            cascade_round += 1
            cascade_events.append(
                {
                    "round": cascade_round,
                    "triggeredBy": list(calmed_now),
                    "changes": changes,
                }
            )
            previous_angry = current_angry

    # 3) materialize final rows from the post-cascade out1 values
    rows: list[dict[str, Any]] = []
    for meta in targeter_meta:
        tag = meta["tag"]
        raw_after = proposed.get(tag)
        displayed, angry = anger_from_out1(raw_after)
        name = meta["name"]
        rows.append(
            {
                "order": meta["order"],
                "tag": tag,
                "name": name,
                "label": f"{name}（{tag}）" if name and name != tag else tag,
                "out1": meta["base_out1"],
                "rawAfter": raw_after,
                "value": displayed,
                "angry": angry,
                "calm": not angry,
                "missing": meta["base_out1"] is None,
                "pacified": mode == "pacify" and tag in set(pacified_requested),
            }
        )
    rows.sort(key=lambda row: (-(row["out1"] if row["out1"] is not None else -1), row["order"]))
    chart_rows = _page2_chart_rows(rows, power)
    peak = max([0] + [row["value"] for row in chart_rows])
    y_max = max(200, int(math.ceil(peak / 100.0) * 100))
    y_ticks = [0, y_max // 4, y_max // 2, (y_max * 3) // 4, y_max]
    angry_count = sum(1 for row in rows if row["angry"])
    mode_labels = {
        "actual": "当前实际",
        "custom": "自定义增兵后",
        "suppress": "一键归零（演示）",
        "pacify": "外交安抚",
        "cut": "裁军试算",
        "reinforce": "增兵清零",
    }
    if mode == "suppress":
        summary = "已按下降为 0：全部 AI 愤怒值显示为 0"
    elif mode == "custom":
        summary = f"自定义增兵后：{angry_count} 国仍愤怒，其余已平息"
        if cascade_rounds:
            summary += f" · 连锁 {cascade_rounds} 轮"
    elif mode == "pacify":
        if pacified_requested:
            summary = f"外交安抚试算：已安抚 {len(pacified_requested)} 国，{angry_count} 国仍愤怒"
            if cascade_rounds:
                summary += f" · 连锁 {cascade_rounds} 轮"
        else:
            summary = "外交安抚模式：点击红色愤怒值柱使其归 0"
    elif mode == "cut":
        summary = f"裁军试算：已裁 {int(round(removed_value))} 兵力值，{angry_count} 国愤怒"
        if cascade_rounds:
            summary += f" · 连锁 {cascade_rounds} 轮"
    elif mode == "reinforce":
        if added_value <= 0.0 and baseline_angry == 0:
            summary = "清零预览：当前已全部清零，无需增兵"
        else:
            summary = f"增兵清零试算：已增 {int(round(added_value))} 兵力值，{angry_count} 国愤怒"
        if cascade_rounds:
            summary += f" · 连锁 {cascade_rounds} 轮"
    elif angry_count:
        summary = f"{angry_count} 国 out1 超过 750（愤怒），其余已平息"
    else:
        summary = "当前没有 AI 的 out1 超过 750（全部已平息）"
    if no_eligible:
        summary = "当前没有可以包围我国的国家"
    reason = str(plan.get("reason") or "incomplete")
    can_slide = bool(plan.get("canSlide"))
    locked = reason in ("no-intention", "no-eligible")
    gentle = bool(gentle_hint and locked and reason == "no-intention")
    gentle_message = None if reason == "no-eligible" else (plan.get("gentleMessage") or GENTLE_NO_INTENTION_MESSAGE)
    plan_max = int(plan.get("armyCutMax") or 0) if can_slide else 0
    zero_fraction = (
        max(0.0, min(1.0, float(plan.get("armyStrength") or 0) / float(plan_max)))
        if can_slide and plan_max > 0 else None
    )
    # Plan-level "infinite" flags come from _layoff_counts/anger_required,
    # which answer "can this arm alone reach the amount?" with None for any
    # arm they cannot size.  Only an explicitly-known zero marginal gain is a
    # true infinity; a gain the runtime never published is "unavailable".
    trigger_counts = dict(plan.get("layoffRequired") or {kind: None for kind in ARMS})
    trigger_infinite_raw = dict(plan.get("layoffInfinite") or {kind: False for kind in ARMS})
    trigger_infinite = {
        kind: bool(trigger_infinite_raw.get(kind)) and bool(gains_known.get(kind)) for kind in ARMS
    }
    trigger_unavailable = {
        kind: bool(trigger_infinite_raw.get(kind)) and not bool(gains_known.get(kind)) for kind in ARMS
    }
    drawdown = {
        "fraction": float(drawdown_fraction_value if can_slide else 0.0),
        "locked": locked,
        "canSlide": can_slide,
        "state": reason,
        "triggerFraction": plan.get("notchFraction") if can_slide else None,
        "triggerCounts": trigger_counts,
        "triggerInfinite": trigger_infinite,
        "extendedRange": bool(plan.get("armyCutExtended")),
        "beyondArmy": bool(plan.get("beyondArmy")),
        "zeroTroopsFraction": zero_fraction,
        "removedS": float(removed_value),
        "armyStrength": plan.get("armyStrength"),
        "armyCutMax": plan_max,
        "triggerTags": tuple(plan.get("triggerTags") or ()),
        "layoffAtZeroArmy": dict(plan.get("layoffAtZeroArmy") or {kind: None for kind in ARMS}),
        "layoffAtMax": dict(plan.get("layoffAtMax") or {kind: None for kind in ARMS}),
        "gentle": gentle,
        "gentleMessage": gentle_message,
        "triggerOut1": plan.get("triggerOut1"),
        "triggerAnger": plan.get("triggerAnger"),
    }
    trigger_fraction = plan.get("notchFraction") if can_slide else None
    trigger_position = None
    try:
        trigger_number = float(trigger_fraction)
    except (TypeError, ValueError):
        trigger_number = None
    if trigger_number is not None and math.isfinite(trigger_number) and 0.0 < trigger_number < 1.0:
        trigger_position = 0.5 + 0.5 * trigger_number
    clear_counts = dict(required.get("counts") or {kind: None for kind in ARMS}) if required.get("available") else {
        kind: None for kind in ARMS
    }
    clear_infinite_raw = dict(required.get("infinite") or {kind: False for kind in ARMS}) if required.get("available") else {
        kind: False for kind in ARMS
    }
    clear_infinite = {
        kind: bool(clear_infinite_raw.get(kind)) and bool(gains_known.get(kind)) for kind in ARMS
    }
    clear_unavailable = {
        kind: bool(clear_infinite_raw.get(kind)) and not bool(gains_known.get(kind)) for kind in ARMS
    }
    # Per-regiment preview for the currently held slider position.  Upward =
    # how many full-strength regiments of each arm alone would cut the shown
    # strength (displayed with a minus sign by the card); downward = how many
    # would add it (displayed with a plus sign).  An arm with a known zero
    # marginal gain can never reach the amount alone (shown as +/-∞); an arm
    # whose gain the runtime did not publish gets counts None and
    # infinite False with unavailable True (shown as an em dash, never ∞).
    up_counts, _up_infinite_raw = _layoff_counts(gains, float(removed_value))
    down_counts, _down_infinite_raw = _layoff_counts(gains, float(added_value))
    up_infinite, up_unavailable = _gain_display_state(up_counts, gains_known)
    down_infinite, down_unavailable = _gain_display_state(down_counts, gains_known)
    slider = {
        "position": float(slider_pos_value),
        "neutral": 0.5,
        "upFraction": float(up_cut_fraction),
        "downFraction": float(clear_progress),
        "canUp": bool(can_slide),
        "canDown": bool(clear_can and not locked),
        "locked": bool(locked),
        "state": reason,
        "triggerPosition": trigger_position,
        "triggerFraction": ((trigger_position - 0.5) / 0.5) if trigger_position is not None else None,
        "triggerCounts": trigger_counts,
        "triggerInfinite": trigger_infinite,
        "triggerUnavailable": trigger_unavailable,
        "extendedRange": bool(plan.get("armyCutExtended")),
        "beyondArmy": bool(plan.get("beyondArmy")),
        "removedS": float(removed_value),
        "reinforcedS": float(added_value),
        "clearMaxS": int(clear_max_s),
        "clearCounts": clear_counts,
        "clearInfinite": clear_infinite,
        "clearUnavailable": clear_unavailable,
        "clearAllZero": bool(required.get("allZero")),
        "clearState": clear_plan.get("state"),
        "angryAtBaseline": int(baseline_angry),
        "upCounts": up_counts,
        "upInfinite": up_infinite,
        "upUnavailable": up_unavailable,
        "downCounts": down_counts,
        "downInfinite": down_infinite,
        "downUnavailable": down_unavailable,
        "gainsKnown": dict(gains_known),
        "gainsVerified": gains_verified,
        "armyStrength": plan.get("armyStrength"),
        "armyCutMax": plan_max,
        "active": bool(cut_active or clear_active),
        "direction": "up" if cut_active else ("down" if clear_active else "center"),
        "gentle": gentle,
        "gentleMessage": gentle_message,
    }
    return {
        "available": True,
        "mode": mode,
        "modeLabel": mode_labels[mode],
        "threshold": ANGER_THRESHOLD,
        "angerDefinition": "max(0, out1 - 750)",
        "rows": rows,
        # Page-2 chart projection: same top 10 as page 1 + one neutral Other
        # row (arithmetic mean of the remaining countries' anger values).
        "chartRows": chart_rows,
        "counts": counts,
        "customActive": custom_active,
        "deltaS": delta_s,
        "gains": gains,
        "gainsKnown": dict(gains_known),
        "gainsVerified": gains_verified,
        "required": required,
        "angryCount": angry_count,
        "totalCount": len(rows),
        "baselineAngryCount": baseline_angry,
        "yMax": y_max,
        "yTicks": y_ticks,
        "cascadeActive": cascade_active,
        "cascadeRounds": cascade_rounds,
        "cascadeEvents": cascade_events,
        "pacifyActive": mode == "pacify",
        "pacifiedTags": tuple(pacified_requested) if mode == "pacify" else (),
        "cutActive": mode == "cut",
        "reinforceActive": mode == "reinforce",
        "removedS": float(removed_value),
        "reinforcedS": float(added_value),
        "drawdown": drawdown,
        "slider": slider,
        "allZero": bool(rows) and angry_count == 0,
        "summary": summary,
        "targeterScope": scope,
        "allCount": all_count,
        "eligibleCount": eligible_count,
        "hiddenCount": hidden_count,
        "scopeState": empty_state or "ok",
        "emptyState": empty_state,
    }


# --------------------------------------------------------------------------- page 3: world top 10
def world_strength_view(
    snapshot: dict[str, Any],
    scope: str = WORLD_SCOPE_PLAYER,
) -> dict[str, Any]:
    """Top-10 countries by runtime strength cache.

    ``scope="player"`` (default) uses the service's
    ``ui.playerVisionStrengthTop`` — the strongest countries the player can
    actually see (discovered provinces / diplomatic contacts).  ``scope="global"``
    uses the original worldwide ``ui.worldStrengthTop``.  Snapshots produced
    before the player-vision field existed fall back to the global list so old
    services/fixtures still render instead of going blank.
    """
    requested = normalize_world_scope(scope)
    if not runtime_available(snapshot):
        return {
            "available": False,
            "title": "世界兵力排行需要游戏运行时数据",
            "message": "当前没有连接游戏运行时。进入存档后会自动采集各国兵力值，这里会显示前 10 名。",
        }
    power = power_block(snapshot)
    if not isinstance(power, dict):
        return {"available": False, "title": "运行时数据不可用", "message": "未能取得兵力缓存，世界排行暂不可用。"}

    names = {str(item.get("tag")): str(item.get("name")) for item in _targeters(snapshot) if item.get("name")}
    ui = snapshot.get("ui") if isinstance(snapshot.get("ui"), dict) else {}

    def _parse_ui_top(listing: Any) -> list[dict[str, Any]]:
        parsed: list[dict[str, Any]] = []
        if not isinstance(listing, list):
            return parsed
        for entry in listing:
            if not isinstance(entry, dict) or not _valid_tag(entry.get("tag")):
                continue
            value = as_number(entry.get("value"))
            if value is None or value <= 0:
                continue
            parsed.append(
                {
                    "tag": str(entry["tag"]),
                    "name": str(entry.get("name") or names.get(str(entry["tag"])) or entry["tag"]),
                    "value": int(value),
                }
            )
        parsed.sort(key=lambda e: (-e["value"], e["tag"]))
        return parsed[:10]

    vision_top = ui.get("playerVisionStrengthTop")
    global_top = ui.get("worldStrengthTop")
    has_vision_list = isinstance(vision_top, list)
    has_global_list = isinstance(global_top, list)
    entries_out: list[dict[str, Any]] = []
    if requested == WORLD_SCOPE_GLOBAL:
        if has_global_list:
            entries_out = _parse_ui_top(global_top)
    elif has_vision_list:
        entries_out = _parse_ui_top(vision_top)
        # Never strand the default page on an empty/malformed vision list when
        # the global ranking is available (e.g. older/degraded service data).
        if not entries_out and has_global_list:
            entries_out = _parse_ui_top(global_top)
    elif has_global_list:
        # Backward compatibility with snapshots that predate the vision list.
        entries_out = _parse_ui_top(global_top)
    if not (has_global_list or (requested == WORLD_SCOPE_PLAYER and has_vision_list)):
        cache = power.get("cacheByTag")
        if isinstance(cache, dict):
            raw_entries = []
            for tag, value in cache.items():
                if not _valid_tag(tag) or tag in PSEUDO_COUNTRY_TAGS:
                    continue
                number = as_number(value)
                if number is None or number <= 0:
                    continue
                raw_entries.append({"tag": tag, "name": names.get(tag, tag), "value": int(number)})
            raw_entries.sort(key=lambda e: (-e["value"], e["tag"]))
            entries_out = raw_entries[:10]

    if not entries_out:
        return {"available": False, "title": "暂无世界兵力排行", "message": "运行时没有取得正数兵力值。"}
    max_value = max(entry["value"] for entry in entries_out)
    rows = []
    for index, entry in enumerate(entries_out, start=1):
        rows.append(
            {
                "rank": index,
                "tag": entry["tag"],
                "name": entry["name"],
                "label": f"{entry['name']}（{entry['tag']}）" if entry["name"] != entry["tag"] else entry["tag"],
                "value": entry["value"],
                "frac": max(0.02, entry["value"] / max_value),
            }
        )
    return {"available": True, "rows": rows, "maxValue": max_value, "scope": requested}


# --------------------------------------------------------------------------- page 4: guide
def guide_view(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "cards": [
            {
                "key": "strength",
                "tag": "综合国力",
                "numeral": "I",
                "formula": "S(X)",
                "title": "兵力值",
                "tone": "accent",
                "body": (
                    "游戏运行时给每个国家算出的综合实力 S(X)，不是单纯的部队人数。靠这个判断国家军事实力够不够强。"
                    "暴兵、升军科、换兵种等都会让你更强大！但是海军不会"
                ),
            },
            {
                "key": "anger",
                "tag": "愤怒门槛",
                "numeral": "II",
                "formula": "Nu",
                "title": "愤怒值是什么",
                "tone": "warn",
                "body": (
                    "AI会把可能进网的AI与你及盟友以及各自非特殊附庸的兵力值进行换算，"
                    "愤怒值大于0代表可能进网，盟友兵力值统计时折半"
                ),
            },
        ],
        "cute_line": "只要你足够强大，AI就不会愤怒喵~",
        "factors_title": "按钮解释",
        "factors": [
            {
                "label": "兵力圆环下的切换全部",
                "text": "额外统计停战中的国家",
            },
            {
                "label": "愤怒值中的外交安抚",
                "text": "模拟通过拉关系或打入停战让AI无法加网，可能引起其他AI愤怒值同步下降",
            },
            {
                "label": "愤怒值滑块",
                "text": (
                    "移动滑块降低或提升愤怒值，右侧显示此动作相当于增加或提升多少步兵/骑兵/炮兵；"
                    "下方可输入自定义要增加兵力，回车后计算更新愤怒值"
                ),
            },
        ],
        "link": {"label": "详细说明", "note": "暂未接入", "url": None},
        "source_line": "兵力值与愤怒值都来自游戏运行时；游戏没开时对应页面会显示待确认，",
    }


# --------------------------------------------------------------------------- signatures
def snapshot_signature(snapshot: dict[str, Any] | None) -> Any:
    """Fields that can change what the overlay renders (age/time noise excluded)."""
    if not isinstance(snapshot, dict):
        return None
    source = snapshot.get("source") or {}
    runtime = snapshot.get("runtime") or {}
    return (
        snapshot.get("game"),
        snapshot.get("player"),
        snapshot.get("intention"),
        snapshot.get("decision"),
        snapshot.get("blockers"),
        snapshot.get("advice"),
        snapshot.get("power"),
        snapshot.get("ui"),
        bool(runtime.get("available")),
        bool(source.get("stale")),
        source.get("saveMtimeMs"),
        source.get("saveSize"),
        snapshot.get("refreshing"),
    )
