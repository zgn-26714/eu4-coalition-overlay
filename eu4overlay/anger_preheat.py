"""Bounded, cancellable preheat cache for the anger page's downward drag.

Scope: the downward half (plus the centre) of the centred anger slider, on a
fixed 2-logical-pixel grid (positions 0.50, 0.49, ... 0.00; 51 frames).  A
single daemon worker thread does pure computation only (captured real
``cm.anger_view`` + ``charts.render_anger_chart`` through ``_VIEW_FN`` /
``_RENDER_FN``); it never touches Tk, a PhotoImage, the card or any other
mutable UI state.  The caller owns everything Tk: a main-thread ``after`` pump
converts completed PIL frames to ``ImageTk.PhotoImage`` and keeps only the
PhotoImage + immutable view.  Every failure disables the cache for the
current context and leaves the original synchronous path intact.

Two modes share the same controller:

* ordinary (``start(card)``): only the plain downward context (zero custom
  counts, no suppress/pacify/editing) is cached.  Inputs are compared by
  *content* (a canonical digest of the model snapshot plus the other view
  inputs), not by ``model`` object identity, so a refreshed but equivalent
  model object keeps the running preheat (its ``inputs["model"]`` is rebased
  onto the new object).  Failure/skip latches are content-keyed as well.
* pinned (``start_pinned(card, inputs)``): the worker preheats a fixed
  snapshot taken with ``snapshot_inputs(card)`` (custom counts, suppress,
  pacify, ... allowed).  The first frame is the bottom position 0.00 (index
  50), then 0.50, 0.49, ... 0.01.  Live model/counts changes are ignored while
  pinned; the UI owns context changes and invalidates explicitly.

Concurrency: ``RENDER_LOCK`` serializes both the worker and every foreground
anger-chart render (the card renders under the same lock).  ``invalidate()``
(and the ``_fail`` cleanup path) never waits for the worker on the calling
thread: it bumps the generation, sets the worker's cancel event, drops the
queue/frames and returns immediately.  The canceled worker exits at its next
frame boundary; a new generation may start right away (it simply waits on
RENDER_LOCK for the old worker's in-flight frame), and old queue messages are
discarded by queue isolation + generation checks.  ``prepare_foreground_render``
keeps the old bounded join for the ordinary fallback path only.  Lookup
validates one frame position; the 10ms pump only does cheap local state checks
and token comparisons and never calls ``anger_view``.  Very large targeter
lists (more rows than ``MAX_PREHEAT_ROWS``) short-circuit plain preheating and
keep the old path.
"""
from __future__ import annotations

import hashlib
import json
import math
import queue
import threading
from collections import namedtuple

from . import charts
from . import coalition_model as cm
from .theme import LIGHT

# Stable references to the real pure render entry points.  Background preheat
# must stay a pure side service: instrumentation/probes on the foreground
# ``cm.anger_view`` / ``charts.render_anger_chart`` calls must not observe or
# break the worker.  Tests can patch these module-level seams to inject a
# worker error deterministically.
_VIEW_FN = cm.anger_view
_RENDER_FN = charts.render_anger_chart
# Shared with coalition_card's foreground anger render calls (worker + main
# can otherwise touch the same cached FreeTypeFont objects concurrently).
RENDER_LOCK = threading.RLock()

ANGER_CHART_W = 416
ANGER_CHART_H = 320
ANGER_SWITCH_RESERVE = 78

GRID_STEP = 0.01
GRID_COUNT = 51
GRID_POSITIONS = tuple(round(0.5 - i * GRID_STEP, 6) for i in range(GRID_COUNT))
MAX_GRID_POSITION = 0.5
# A 2-logical-pixel cell: nearest-grid error is at most half a cell (0.005 =
# 1 logical px).  Never accept or display a farther frame during a drag.
MAX_NEAREST_ERROR = 0.005
EXACT_GRID_TOLERANCE = 1e-9
PUMP_MS = 10
MAX_PUMP_FRAMES = 2
# Above this many rows one anger_view call is already expensive (N=300 ~7ms,
# N=1000 ~25ms on the probe host); the exact path is cheaper and honest.
MAX_PREHEAT_ROWS = 128
WORKER_JOIN_TIMEOUT = 5.0

# Worker frame order: ordinary top-down (0.50 -> 0.00); pinned bottom-first
# (0.00 first, then 0.50 -> 0.01).  Entries are (grid index, position).
DEFAULT_ORDER = tuple((idx, pos) for idx, pos in enumerate(GRID_POSITIONS))
PINNED_ORDER = (
    ((GRID_COUNT - 1, GRID_POSITIONS[GRID_COUNT - 1]),)
    + tuple((idx, GRID_POSITIONS[idx]) for idx in range(GRID_COUNT - 1))
)

CachedFrame = namedtuple("CachedFrame", ("index", "pos", "view", "photo"))


def _as_float(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _safe_getattr(obj, name, default=None):
    try:
        return getattr(obj, name, default)
    except Exception:
        return default


def exact_grid_index(position):
    """Return the grid index when ``position`` is exactly on the 2px grid."""
    f = _as_float(position)
    if f is None or f < -EXACT_GRID_TOLERANCE or f > MAX_GRID_POSITION + EXACT_GRID_TOLERANCE:
        return None
    raw = (MAX_GRID_POSITION - f) / GRID_STEP
    idx = int(round(raw))
    if idx < 0 or idx >= GRID_COUNT:
        return None
    if abs(GRID_POSITIONS[idx] - f) <= EXACT_GRID_TOLERANCE:
        return idx
    return None


def nearest_grid_index(position, max_error=MAX_NEAREST_ERROR):
    """Nearest grid index within ``max_error`` (only for the 0..0.5 half)."""
    f = _as_float(position)
    if f is None or f < -EXACT_GRID_TOLERANCE or f > MAX_GRID_POSITION + EXACT_GRID_TOLERANCE:
        return None
    raw = (MAX_GRID_POSITION - f) / GRID_STEP
    idx = max(0, min(GRID_COUNT - 1, int(round(raw))))
    if abs(GRID_POSITIONS[idx] - f) > max_error + 1e-12:
        return None
    return idx


def nearest_grid_position(position, max_error=MAX_NEAREST_ERROR):
    idx = nearest_grid_index(position, max_error=max_error)
    return GRID_POSITIONS[idx] if idx is not None else None


# --------------------------------------------------------------------------- inputs
def _copy_pacified_tags(raw):
    if raw is None:
        return set()
    if isinstance(raw, str):
        return {raw}
    try:
        return set(raw)
    except TypeError:
        return set()


def snapshot_inputs(card, *, model=None) -> dict:
    """Capture one complete, self-contained anger computation snapshot.

    The returned dict is a fresh copy of every card input that can influence
    ``cm.anger_view`` / the chart: the model (explicitly supplied or the
    current live poller model), counts, suppress/pacify state, pacified tags,
    cascade hook, targeter scope and gentle hint.  ``"pilot": True`` marks a
    snapshot meant for ``AngerPreheatCache.start_pinned``.  The live card may
    change freely afterwards; the snapshot is never mutated by the cache
    except for rebasing its ``"model"`` entry onto an equivalent live object
    in the ordinary (non-pinned) path.
    """
    if card is None:
        model_out = model
        counts = {arm: 0 for arm in cm.ARMS}
        return {
            "model": model_out,
            "cascade_hook": None,
            "targeter_scope": None,
            "gentle_hint": False,
            "counts": counts,
            "suppress_all": False,
            "pacify_mode": False,
            "pacified_tags": set(),
            "pilot": True,
        }
    if model is None:
        status = None
        status_getter = _safe_getattr(card, "_status_now", None)
        if callable(status_getter):
            try:
                status = status_getter()
            except Exception:
                status = None
        if isinstance(status, dict):
            model = status.get("model")
    raw_counts = _safe_getattr(card, "counts", None)
    if isinstance(raw_counts, dict):
        counts = dict(raw_counts)
    else:
        counts = {}
    for arm in cm.ARMS:
        counts.setdefault(arm, 0)
    return {
        "model": model,
        "cascade_hook": _safe_getattr(card, "cascade_hook", None),
        "targeter_scope": _safe_getattr(card, "targeter_scope", None),
        "gentle_hint": bool(_safe_getattr(card, "anger_gentle_hint", False)),
        "counts": counts,
        "suppress_all": bool(_safe_getattr(card, "suppress_all", False)),
        "pacify_mode": bool(_safe_getattr(card, "pacify_mode", False)),
        "pacified_tags": _copy_pacified_tags(_safe_getattr(card, "pacified_tags", None)),
        "pilot": True,
    }


def _copy_inputs(inputs):
    """Private container copy used for latched (failed) input diagnostics."""
    if not isinstance(inputs, dict):
        return None
    copied = dict(inputs)
    counts = inputs.get("counts")
    copied["counts"] = dict(counts) if isinstance(counts, dict) else {}
    copied["pacified_tags"] = _copy_pacified_tags(inputs.get("pacified_tags"))
    return copied


def _make_view(inputs, position):
    """One pure ``anger_view`` call; fresh containers every call.

    Missing snapshot fields keep the original plain semantics: zero custom
    counts, suppress_all=False, pacify_mode=False and no pacified tags.
    """
    if not isinstance(inputs, dict):
        inputs = {"model": inputs}
    raw_counts = inputs.get("counts")
    if isinstance(raw_counts, dict):
        counts = {}
        for arm in cm.ARMS:
            try:
                counts[arm] = raw_counts.get(arm, 0)
            except Exception:
                counts[arm] = 0
    else:
        counts = {arm: 0 for arm in cm.ARMS}
    return _VIEW_FN(
        inputs.get("model"),
        counts,
        bool(inputs.get("suppress_all", False)),
        cascade_hook=inputs.get("cascade_hook"),
        pacify_mode=bool(inputs.get("pacify_mode", False)),
        pacified_tags=_copy_pacified_tags(inputs.get("pacified_tags")),
        slider_position=float(position),
        gentle_hint=bool(inputs.get("gentle_hint")),
        targeter_scope=inputs.get("targeter_scope"),
    )


def _render_view(view):
    return _RENDER_FN(
        view, ANGER_CHART_W, ANGER_CHART_H, LIGHT, right_reserve=ANGER_SWITCH_RESERVE
    )


def render_locked(view, width, height, theme, right_reserve=ANGER_SWITCH_RESERVE):
    """Foreground anger render under the shared lock (same as the worker)."""
    with RENDER_LOCK:
        return charts.render_anger_chart(
            view, width, height, theme, right_reserve=right_reserve
        )


# --------------------------------------------------------------------------- content keys
_MODEL_TOKEN_LOCK = threading.Lock()
_MODEL_TOKENS = []  # small identity-memo: [(model_obj, full_flag, token), ...]
_MODEL_TOKEN_CACHE_SIZE = 8

# Top-level snapshot fields that ``cm.anger_view`` (and the helpers it calls)
# never reads.  They change for header/chrome/runtime-metadata reasons (for
# example ``refreshing`` flipping) without changing any anger computation, so
# they are excluded from the semantic model token.  Everything else is hashed
# (conservatively), and a present cascade hook switches to the full snapshot
# digest because the hook receives the whole snapshot object.
_ANGER_TOKEN_IGNORED_KEYS = frozenset(
    {"ok", "modelVersion", "game", "decision", "blockers", "probability",
     "refreshing", "source"}
)


def _anger_semantic_projection(model):
    """View-relevant projection of a snapshot for the semantic model token."""
    if not isinstance(model, dict):
        return model
    projected = {key: value for key, value in model.items() if key not in _ANGER_TOKEN_IGNORED_KEYS}
    runtime = model.get("runtime")
    projected["runtime"] = {
        "available": bool(isinstance(runtime, dict) and runtime.get("available") is True)
    }
    return projected


def _hash_semantic(h, value, depth=0):
    """Canonical fallback digest for structures JSON cannot serialize."""
    if depth > 80:
        h.update(b"~;")
        return
    if value is None:
        h.update(b"N;")
        return
    if value is True:
        h.update(b"T;")
        return
    if value is False:
        h.update(b"F;")
        return
    if isinstance(value, (int, float)):
        h.update(f"#{type(value).__name__}:{value!r};".encode("ascii", "backslashreplace"))
        return
    if isinstance(value, str):
        raw = value.encode("utf-8", "surrogatepass")
        h.update(f"S{len(raw)}:".encode("ascii"))
        h.update(raw)
        h.update(b";")
        return
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        h.update(f"B{len(raw)}:".encode("ascii"))
        h.update(raw)
        h.update(b";")
        return
    if isinstance(value, dict):
        entries = []
        for key, item in value.items():
            entry = hashlib.blake2b(digest_size=16)
            _hash_semantic(entry, key, depth + 1)
            _hash_semantic(entry, item, depth + 1)
            entries.append(entry.digest())
        entries.sort()
        h.update(f"D{len(entries)}:".encode("ascii"))
        for digest in entries:
            h.update(digest)
        h.update(b";")
        return
    if isinstance(value, (list, tuple)):
        h.update(f"L{len(value)}:".encode("ascii"))
        for item in value:
            _hash_semantic(h, item, depth + 1)
        h.update(b";")
        return
    if isinstance(value, (set, frozenset)):
        entries = []
        for item in value:
            entry = hashlib.blake2b(digest_size=16)
            _hash_semantic(entry, item, depth + 1)
            entries.append(entry.digest())
        entries.sort()
        h.update(f"E{len(entries)}:".encode("ascii"))
        for digest in entries:
            h.update(digest)
        h.update(b";")
        return
    try:
        text = repr(value)
    except Exception:
        text = f"<{type(value).__name__}@{id(value)}>"
    raw = text.encode("utf-8", "surrogatepass")
    h.update(f"O{type(value).__name__}:{len(raw)}:".encode("ascii", "backslashreplace"))
    h.update(raw)
    h.update(b";")


def _model_token(model, *, full=False):
    """Cheap semantic token for one model object (canonical content digest).

    The digest is computed once per distinct model object (identity-memoized
    with bounded strong references) and then reused in O(1) by every
    sync/pump/lookup.  Models are treated as immutable snapshots, which is how
    the poller publishes them; a new object with identical content yields the
    same token, a new object with changed anger-relevant content yields a
    different one.  ``full=True`` hashes the entire snapshot (used when a
    cascade hook is present, since it may inspect arbitrary snapshot fields).
    """
    if model is None:
        return None
    full = bool(full)
    with _MODEL_TOKEN_LOCK:
        for cached_model, cached_full, token in _MODEL_TOKENS:
            if cached_model is model and cached_full == full:
                return token
    try:
        payload_source = model if full else _anger_semantic_projection(model)
        payload = json.dumps(
            payload_source,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=repr,
        )
        token = ("fb2:" if full else "vb2:") + hashlib.blake2b(
            payload.encode("utf-8", "surrogatepass"), digest_size=16
        ).hexdigest()
    except Exception:
        try:
            digest = hashlib.blake2b(digest_size=16)
            _hash_semantic(digest, model if full else _anger_semantic_projection(model))
            token = ("fh:" if full else "vh:") + digest.hexdigest()
        except Exception:
            token = ("id", id(model))
    with _MODEL_TOKEN_LOCK:
        for cached_model, cached_full, existing in _MODEL_TOKENS:
            if cached_model is model and cached_full == full:
                return existing
        _MODEL_TOKENS.insert(0, (model, full, token))
        del _MODEL_TOKENS[_MODEL_TOKEN_CACHE_SIZE:]
    return token


def _count_key_value(raw):
    try:
        number = cm.as_number(raw)
    except Exception:
        number = None
    if number is None:
        return 0
    return max(0, min(99999, int(number)))


def _scalar_key(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        return ("repr", repr(value))
    except Exception:
        return ("id", id(value))


def _hook_key(hook):
    if hook is None:
        return None
    # A hook is an arbitrary stateful object; its instance identity is the only
    # safe cheap key.  Replacing it invalidates; pinned snapshots freeze it.
    return ("hook", id(hook))


def _inputs_key(inputs):
    """Content key covering every input that can change the anger view."""
    if not isinstance(inputs, dict) or not inputs:
        return None
    counts = inputs.get("counts")
    counts_key = tuple(
        _count_key_value(counts.get(arm, 0) if isinstance(counts, dict) else 0)
        for arm in cm.ARMS
    )
    tags_raw = inputs.get("pacified_tags")
    if isinstance(tags_raw, str):
        tags_key = (tags_raw,)
    elif tags_raw:
        try:
            tags_key = tuple(sorted({tag for tag in tags_raw if isinstance(tag, str)}))
        except Exception:
            tags_key = ()
    else:
        tags_key = ()
    hook = inputs.get("cascade_hook")
    return (
        # A cascade hook receives the whole snapshot object, so with a hook
        # present any snapshot field change must count as changed content.
        _model_token(inputs.get("model"), full=hook is not None),
        counts_key,
        bool(inputs.get("suppress_all", False)),
        bool(inputs.get("pacify_mode", False)),
        tags_key,
        _scalar_key(inputs.get("targeter_scope")),
        bool(inputs.get("gentle_hint", False)),
        _hook_key(hook),
    )


def _inputs_match(a, b):
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    if a.get("model") is None or b.get("model") is None:
        return False
    if a is b:
        return True
    return _inputs_key(a) == _inputs_key(b)


def _plain_view_ok(card, view) -> bool:
    if not isinstance(view, dict) or not view.get("available"):
        return False
    slider = view.get("slider") if isinstance(view.get("slider"), dict) else {}
    if bool(slider.get("locked")) or not bool(slider.get("canDown")):
        return False
    if str(slider.get("state") or "") == "no-intention":
        return False
    if str(slider.get("clearState") or "") == "already-zero":
        return False
    try:
        if bool(card._anger_down_is_preview_only(view)):
            return False
    except Exception:
        if str(slider.get("clearState") or "") == "already-zero":
            return False
    if str(view.get("mode") or "") not in ("actual", "reinforce"):
        return False
    return True


def plain_anger_inputs(card, *, model=None, validate_view=True, allow_above_half=False):
    """Return fixed plain downward-input snapshot, or ``None`` if not plain.

    Local field checks are cheap (no anger_view).  The default only accepts
    positions in the downward half; ``allow_above_half=True`` is used by the
    controller/lifecycle so an already completed downward cache survives the
    old upward/cut path (and a fresh downward-half preheat may start there).
    ``validate_view=True`` computes one view at the current position only
    when it is inside the downward half; pump/lookup use the cheap form and
    a single view only for the selected frame.
    """
    if card is None:
        return None
    try:
        if getattr(card, "_closed", True) or not getattr(card, "visible", False):
            return None
        if getattr(card, "page", None) != "anger":
            return None
        if getattr(card, "_editing_kind", None) is not None:
            return None
        if getattr(card, "suppress_all", False) or getattr(card, "pacify_mode", False):
            return None
        try:
            if bool(getattr(card, "pacified_tags", None)):
                return None
        except Exception:
            return None
        counts = getattr(card, "counts", None)
        if not isinstance(counts, dict):
            return None
        for arm in cm.ARMS:
            try:
                if int(counts.get(arm, 0) or 0) != 0:
                    return None
            except (TypeError, ValueError):
                return None
        if not bool(getattr(card, "_rendered_ok", False)):
            return None
        if getattr(card, "_rendered_page", None) != "anger":
            return None
        label = getattr(card, "_anger_chart_label", None)
        if label is None or getattr(card, "_anger_chart_photo", None) is None:
            return None
        try:
            if not label.winfo_exists():
                return None
        except Exception:
            return None
        if model is None:
            try:
                status = card._status_now()
            except Exception:
                return None
            if not isinstance(status, dict):
                return None
            model = status.get("model")
        if model is None:
            return None
        pos = _as_float(getattr(card, "slider_position", None))
        if pos is None or pos < -EXACT_GRID_TOLERANCE:
            return None
        if not allow_above_half and pos > MAX_GRID_POSITION + EXACT_GRID_TOLERANCE:
            return None
        inputs = {
            "model": model,
            "cascade_hook": getattr(card, "cascade_hook", None),
            "gentle_hint": bool(getattr(card, "anger_gentle_hint", False)),
            "targeter_scope": getattr(card, "targeter_scope", None),
        }
        if validate_view and pos <= MAX_GRID_POSITION + EXACT_GRID_TOLERANCE:
            view = _make_view(inputs, pos)
            if not _plain_view_ok(card, view):
                return None
        return inputs
    except Exception:
        return None


class AngerPreheatCache:
    """Owner-bound preheat controller; all Tk access is main-thread only."""

    def __init__(self, owner):
        self.owner = owner
        self.positions = GRID_POSITIONS
        self.frames = [None] * GRID_COUNT
        self.ready_count = 0
        self.error = None
        self.failed = False
        self.failed_key = None
        self.skipped = False
        self.skipped_key = None
        self.generation = 0
        self.inputs = None
        self.worker = None
        self.worker_done = False
        self.active = False
        self.pump_job = None
        self.queue = None
        self.cancel_event = None
        self.hits = 0
        self.commit_hits = 0
        self.misses = 0
        self.pump_frames = 0
        # Pinned (custom snapshot) mode: bottom-first order fixed in `order`.
        self.pinned = False
        self.order = None
        # Canceled workers finishing their in-flight frame in the background.
        self._retired = []

    # -------------------------------------------------------------- diagnostics
    @property
    def pending(self):
        return bool(
            self.active
            and (
                self.pump_job is not None
                or not self.worker_done
                or (self.worker is not None and self.worker.is_alive())
            )
        )

    @property
    def pinned_order(self):
        return self.order if self.pinned else None

    def cached_view(self, index):
        try:
            f = self.frames[int(index)]
        except Exception:
            return None
        return f.view if f is not None else None

    def cached_photo(self, index):
        try:
            f = self.frames[int(index)]
        except Exception:
            return None
        return f.photo if f is not None else None

    # -------------------------------------------------------------- lifecycle
    def _cancel_pump(self):
        job = self.pump_job
        self.pump_job = None
        if job is None:
            return
        try:
            win = getattr(self.owner, "win", None)
            if win is not None:
                win.after_cancel(job)
        except Exception:
            pass

    def _drop_queue(self):
        q = self.queue
        self.queue = None
        if q is None:
            return
        try:
            while True:
                q.get_nowait()
        except Exception:
            pass

    def _clear_frames(self):
        self.frames = [None] * GRID_COUNT
        self.ready_count = 0

    def _prune_retired(self):
        retired = self._retired
        if not retired:
            return
        alive = []
        for worker in retired:
            try:
                if worker.is_alive():
                    alive.append(worker)
            except Exception:
                pass
        self._retired = alive

    def _join_worker(self, worker):
        if worker is None or worker is threading.current_thread():
            return
        try:
            worker.join(timeout=WORKER_JOIN_TIMEOUT)
        except Exception:
            pass

    def _rebase_live(self, live_inputs):
        """Adopt an equivalent live model object after content match (cheap)."""
        if not isinstance(self.inputs, dict) or not isinstance(live_inputs, dict):
            return False
        current = self.inputs.get("model")
        new_model = live_inputs.get("model")
        if new_model is None or current is new_model:
            return False
        full = (
            self.inputs.get("cascade_hook") is not None
            or live_inputs.get("cascade_hook") is not None
        )
        if current is None or _model_token(current, full=full) != _model_token(new_model, full=full):
            return False
        self.inputs["model"] = new_model
        return True

    def invalidate(self):
        """Cancel the current generation without waiting for its worker.

        Never joins/blocks on the in-flight frame: the old worker notices its
        cancel event at the next frame boundary and exits on its own (its
        queue and generation are already detached, so its messages can never
        reach a newer run).
        """
        self._cancel_pump()
        self.generation += 1
        event = self.cancel_event
        self.cancel_event = None
        if event is not None:
            try:
                event.set()
            except Exception:
                pass
        worker = self.worker
        self.worker = None
        self._drop_queue()
        self._clear_frames()
        self.active = False
        self.inputs = None
        self.pinned = False
        self.order = None
        self.worker_done = False
        self.error = None
        self.failed = False
        self.failed_key = None
        if worker is not None and worker is not threading.current_thread():
            try:
                if worker.is_alive():
                    self._retired.append(worker)
            except Exception:
                pass
        self._prune_retired()

    stop = invalidate

    def _launch(self, inputs, *, pinned):
        """Start one fresh generation (called on the main thread)."""
        self._prune_retired()
        self._cancel_pump()
        self._drop_queue()
        self._clear_frames()
        self.generation += 1
        gen = self.generation
        self.inputs = inputs
        self.error = None
        self.failed = False
        self.failed_key = None
        self.worker_done = False
        self.active = True
        self.pinned = bool(pinned)
        order = PINNED_ORDER if pinned else DEFAULT_ORDER
        self.order = order if pinned else None
        self.cancel_event = threading.Event()
        self.queue = queue.Queue()
        worker = threading.Thread(
            target=self._worker_main,
            args=(gen, inputs, self.cancel_event, self.queue, order),
            name=f"anger-preheat-{gen}",
            daemon=True,
        )
        self.worker = worker
        try:
            worker.start()
        except Exception as exc:
            self._fail(f"worker start failed: {type(exc).__name__}: {exc}", inputs=inputs)
            return False
        self._schedule_pump()
        return True

    def sync_owner(self, *, model=None, page=None):
        """Cheap main-thread validation; invalidate when the owner is not usable.

        A pinned run only checks the card lifecycle and page: live model,
        counts, suppress/pacify state and editing are owned by the pinning UI.
        In the ordinary path an equivalent new model object (same content
        token) keeps the run alive and is rebased into ``inputs["model"]``.
        """
        if not self.active and not self.failed and not (self.worker is not None and self.worker.is_alive()):
            return True
        card = self.owner
        if getattr(card, "_closed", True) or not getattr(card, "visible", False):
            self.invalidate()
            return False
        if page is None:
            page = getattr(card, "page", None)
        if page != "anger" or getattr(card, "_rendered_page", None) != "anger":
            self.invalidate()
            return False
        if self.pinned:
            return True
        if getattr(card, "_editing_kind", None) is not None:
            self.invalidate()
            return False
        if getattr(card, "suppress_all", False) or getattr(card, "pacify_mode", False):
            self.invalidate()
            return False
        try:
            if bool(getattr(card, "pacified_tags", None)):
                self.invalidate()
                return False
        except Exception:
            self.invalidate()
            return False
        counts = getattr(card, "counts", None)
        if not isinstance(counts, dict):
            self.invalidate()
            return False
        try:
            if any(int(counts.get(arm, 0) or 0) != 0 for arm in cm.ARMS):
                self.invalidate()
                return False
        except (TypeError, ValueError):
            self.invalidate()
            return False
        if self.active and model is not None and self.inputs is not None:
            current = self.inputs.get("model")
            if model is not current:
                full = self.inputs.get("cascade_hook") is not None
                if current is not None and _model_token(model, full=full) == _model_token(current, full=full):
                    # Content-equivalent refresh: keep frames, adopt new object.
                    self.inputs["model"] = model
                else:
                    self.invalidate()
                    return False
        return True

    def start(self, card=None):
        """Ensure one plain preheat runs/ready/attempted for the current plain context."""
        card = card if card is not None else self.owner
        self.owner = card
        # Cheap local plain check first; no view call on already-active or
        # latched (failed/skipped) contexts.
        # Above-half is still the same plain/cut context: never invalidate an
        # already warm downward cache just because the slider went upward.
        inputs = plain_anger_inputs(card, validate_view=False, allow_above_half=True)
        if inputs is None:
            if self.active or self.failed or self.ready_count or self.pump_job is not None or (
                self.worker is not None and self.worker.is_alive()
            ):
                self.invalidate()
            return False
        key = _inputs_key(inputs)
        if self.active and _inputs_match(self.inputs, inputs):
            if self.pinned:
                # A plain start supersedes a pinned run whose snapshot is
                # content-identical to plain inputs.
                self.pinned = False
                self.order = None
            self._rebase_live(inputs)
            return False
        if self.failed and self.failed_key is not None and self.failed_key == key:
            # Content-keyed failure latch: an equivalent new model object does
            # not bypass it; invalidate() or a different context clears it.
            return False
        if self.skipped and self.skipped_key == key:
            # Same large/unsupported context: don't recompute a view repeatedly.
            return False
        # One validation view for this start attempt (pump never does this).
        # If the slider is in the upper half, probe the bottom boundary 0.5:
        # the cached half is always the plain downward range, independent of
        # the current cut position.
        pos = _as_float(getattr(card, "slider_position", None))
        if pos is None:
            if self.active or self.failed or self.ready_count or self.pump_job is not None:
                self.invalidate()
            return False
        probe_pos = min(max(pos, 0.0), MAX_GRID_POSITION)
        try:
            view = _make_view(inputs, probe_pos)
        except Exception as exc:
            self._fail(f"view failed: {type(exc).__name__}: {exc}", inputs=inputs, key=key)
            return False
        if not _plain_view_ok(card, view):
            if self.active or self.failed or self.ready_count or self.pump_job is not None:
                self.invalidate()
            return False
        rows = view.get("rows") or []
        if len(rows) > MAX_PREHEAT_ROWS:
            # Large targeter sets: one view is already too heavy for a 16ms
            # drag budget; stay on the old exact path and remember the skip.
            if self.active or self.failed or self.ready_count or self.pump_job is not None:
                self.invalidate()
            self.skipped = True
            self.skipped_key = key
            return False
        self.skipped = False
        self.skipped_key = None
        # Cancel any prior generation without waiting for its worker: the old
        # worker may finish its current frame briefly, the new worker waits on
        # RENDER_LOCK and old queue messages are isolated by gen/queue.
        if self.active or self.failed or self.ready_count or self.pump_job is not None or (
            self.worker is not None and self.worker.is_alive()
        ):
            self.invalidate()
        return self._launch(inputs, pinned=False)

    def start_pinned(self, card, inputs) -> bool:
        """Start a bottom-first preheat for a fixed snapshot of ``inputs``.

        ``inputs`` is normally the dict returned by ``snapshot_inputs(card,
        model=...)``.  The worker bakes that snapshot only (custom counts,
        suppress, pacify, ... allowed) in the order 0.00 (index 50) first,
        then 0.50, 0.49, ... 0.01.  A previously running generation is
        canceled without waiting for its in-flight frame; failure/skip latches
        from an earlier run are cleared by this explicit (re)start.  Returns
        True when this snapshot is (already or newly) pinned and running.
        """
        card = card if card is not None else self.owner
        if card is None or not isinstance(inputs, dict) or inputs.get("model") is None:
            return False
        if getattr(card, "_closed", False):
            return False
        self.owner = card
        if self.active and self.pinned and self.inputs is inputs:
            return True
        self.skipped = False
        self.skipped_key = None
        if self.active or self.failed or self.ready_count or self.pump_job is not None or (
            self.worker is not None and self.worker.is_alive()
        ):
            self.invalidate()
        else:
            self._prune_retired()
        return self._launch(inputs, pinned=True)

    def _schedule_pump(self):
        if self.pump_job is not None or not self.active:
            return
        card = self.owner
        if getattr(card, "_closed", True):
            self.invalidate()
            return
        win = getattr(card, "win", None)
        if win is None:
            self._fail("card window unavailable")
            return
        gen = self.generation
        try:
            # Generation-tagged callback: a stale callback that was already
            # queued when invalidate() ran must not touch the newer run/pump.
            self.pump_job = win.after(PUMP_MS, lambda: self._pump(gen))
        except Exception as exc:
            self.pump_job = None
            if getattr(card, "_closed", True):
                self.invalidate()
            else:
                self._fail(f"pump schedule failed: {type(exc).__name__}: {exc}")

    # -------------------------------------------------------------- worker side
    def _worker_main(self, gen, inputs, cancel_event, q, order=None):
        """Pure compute worker: no Tk/card access, no cache state reads."""
        try:
            for idx, pos in (order if order is not None else DEFAULT_ORDER):
                if cancel_event.is_set():
                    return
                view = _make_view(inputs, pos)
                if cancel_event.is_set():
                    return
                # Serialize with foreground anger renders: the same cached
                # FreeTypeFont objects are shared by anger_chart._font.
                with RENDER_LOCK:
                    if cancel_event.is_set():
                        return
                    pil = _render_view(view)
                if cancel_event.is_set():
                    return
                q.put(("frame", gen, idx, pos, view, pil))
            q.put(("done", gen))
        except BaseException as exc:
            try:
                q.put(("error", gen, f"{type(exc).__name__}: {exc}"))
            except Exception:
                pass

    # -------------------------------------------------------------- main pump
    def _log_error(self, message):
        self.error = str(message)
        try:
            log = getattr(self.owner, "_log", None)
            if callable(log):
                log(f"anger preheat disabled: {self.error}")
        except Exception:
            pass

    def _fail(self, message, *, inputs=None, key=None):
        """Latch a failure for the current content key without joining."""
        current = inputs if inputs is not None else self.inputs
        saved = _copy_inputs(current) if isinstance(current, dict) else None
        if key is None:
            key = _inputs_key(saved) if saved is not None else None
        self._cancel_pump()
        self.generation += 1
        event = self.cancel_event
        self.cancel_event = None
        if event is not None:
            try:
                event.set()
            except Exception:
                pass
        # Keep self.worker pointing at the failed generation for diagnostics;
        # it exits at its frame boundary via cancel_event and is never joined.
        self._drop_queue()
        self._clear_frames()
        self.active = False
        self.worker_done = False
        self.pinned = False
        self.order = None
        self.error = str(message)
        self.failed = True
        self.failed_key = key
        self.inputs = saved
        self._log_error(message)

    def _pump(self, gen=None):
        if gen is None:
            gen = self.generation
        elif gen != self.generation:
            # Stale generation-tagged callback: leave the newer run untouched.
            return
        self.pump_job = None
        if not self.active:
            return
        card = self.owner
        if getattr(card, "_closed", True):
            self.invalidate()
            return
        q = self.queue
        if q is None:
            self.invalidate()
            return
        if self.pinned:
            # Pinned snapshot: only lifecycle/page checks. Live model/counts/
            # pacify state is deliberately ignored (UI owns context changes).
            if (
                not getattr(card, "visible", False)
                or getattr(card, "page", None) != "anger"
                or getattr(card, "_rendered_page", None) != "anger"
            ):
                self.invalidate()
                return
        else:
            # Cheap only: no anger_view call every 10ms during preheat.
            try:
                # Keep an in-progress preheat alive through an upward/cut drag;
                # only local plain state changes invalidate it here. Content-
                # equivalent new model objects match via the token key.
                ctx = plain_anger_inputs(card, validate_view=False, allow_above_half=True)
            except Exception:
                ctx = None
            if ctx is None or not _inputs_match(self.inputs, ctx):
                self.invalidate()
                return
            self._rebase_live(ctx)
        try:
            from PIL import ImageTk
        except Exception as exc:
            self._fail(f"PhotoImage unavailable: {type(exc).__name__}: {exc}")
            return
        # Pinned runs deliver one frame per pump so the bottom-first order is
        # observable frame by frame; ordinary runs keep the old batching.
        max_frames = 1 if self.pinned else MAX_PUMP_FRAMES
        for _ in range(max_frames):
            try:
                item = q.get_nowait()
            except queue.Empty:
                break
            except Exception:
                break
            kind = item[0]
            event_gen = item[1] if len(item) > 1 else None
            if event_gen != gen or gen != self.generation or not self.active:
                continue
            if kind == "frame":
                pil = None
                try:
                    _, _, idx, pos, view, pil = item
                    photo = ImageTk.PhotoImage(pil)
                except Exception as exc:
                    self._fail(f"PhotoImage failed: {type(exc).__name__}: {exc}")
                    return
                finally:
                    item = None
                    pil = None
                if gen != self.generation or not self.active:
                    continue
                if 0 <= idx < GRID_COUNT and self.frames[idx] is None:
                    self.frames[idx] = CachedFrame(index=idx, pos=float(pos), view=view, photo=photo)
                    self.ready_count += 1
                    self.pump_frames += 1
                    if self.ready_count >= GRID_COUNT:
                        self.worker_done = True
                del photo
            elif kind == "error":
                self._fail(item[2] if len(item) > 2 else "worker error")
                return
            elif kind == "done":
                self.worker_done = True
        if not self.active or gen != self.generation:
            return
        try:
            more = not q.empty()
        except Exception:
            more = False
        if self.worker_done and not more:
            if self.ready_count < GRID_COUNT:
                self._fail("worker ended before all frames were ready")
            else:
                self._prune_retired()
            return
        self._schedule_pump()

    # -------------------------------------------------------------- fallback
    def prepare_foreground_render(self):
        """Cancel/wait the worker before a foreground anger render (ordinary path).

        A fully warm cache (worker already finished all 51 frames) is kept and
        reused by later gestures.  A partial running cache is canceled and
        cleared, and the caller waits only for the worker's current frame.
        Pinned runs are never canceled here: RENDER_LOCK already serializes a
        foreground render with the pinned worker, and pinned cache misses are
        rendered by the UI without dropping the partial preheat.
        """
        if self.pinned:
            return
        worker = self.worker
        alive = worker is not None and worker.is_alive()
        if self.active and self.worker_done and self.ready_count >= GRID_COUNT:
            if alive:
                self._join_worker(worker)
            if worker is None or not worker.is_alive():
                return
        if self.active or self.failed or self.pump_job is not None or alive:
            self.invalidate()
            # Ordinary fallback keeps the historical bounded wait so a
            # foreground render never overlaps the old worker's current frame
            # through the shared font cache.
            if worker is not None and alive:
                self._join_worker(worker)
            self._prune_retired()

    # -------------------------------------------------------------- lookup
    def _frame_fresh_ok(self, card, inputs, frame, *, fresh_view=None, pinned=False) -> bool:
        if fresh_view is None:
            try:
                fresh = _make_view(inputs, frame.pos)
            except Exception:
                return False
        else:
            fresh = fresh_view
        if pinned:
            if not isinstance(fresh, dict) or not fresh.get("available"):
                return False
        else:
            if not _plain_view_ok(card, fresh):
                return False
        return fresh == frame.view

    def _lookup(self, card, position, *, exact_only=False, fresh_view=None):
        if not self.active:
            return None
        if card is None:
            card = self.owner
        self.owner = card
        if self.pinned:
            # Pinned snapshot: validate against the frozen inputs, not the
            # live card/model. Position/grid/readiness misses never invalidate.
            ctx = self.inputs
            if not isinstance(ctx, dict) or ctx.get("model") is None:
                self.invalidate()
                return None
        else:
            # Position rejection below is a lookup miss (old upward path), not
            # a cache invalidation: a completed downward cache must survive it.
            ctx = plain_anger_inputs(card, validate_view=False, allow_above_half=True)
            if ctx is None or not _inputs_match(self.inputs, ctx):
                self.invalidate()
                return None
            self._rebase_live(ctx)
        f = _as_float(position)
        if f is None or f < -EXACT_GRID_TOLERANCE or f > MAX_GRID_POSITION + EXACT_GRID_TOLERANCE:
            self.misses += 1
            return None
        if exact_only:
            idx = exact_grid_index(f)
            if idx is None:
                self.misses += 1
                return None
            frame = self.frames[idx]
            if frame is None:
                self.misses += 1
                return None
        else:
            # Only the exact nearest grid cell within half a 2px cell (1px).
            # Never scan farther ready frames.
            idx = nearest_grid_index(f, MAX_NEAREST_ERROR)
            if idx is None:
                self.misses += 1
                return None
            frame = self.frames[idx]
            if frame is None:
                self.misses += 1
                return None
        # Full semantic validation at exactly one frame position.  For exact
        # commits the caller may supply the fresh view it already computed;
        # otherwise this is the single full view call for the selection.
        pinned = bool(self.pinned)
        if not self._frame_fresh_ok(
            card, ctx, frame, fresh_view=fresh_view if exact_only else None, pinned=pinned
        ):
            self.invalidate()
            return None
        return frame

    def lookup_for_drag(self, card, position):
        """Nearest ready downward plain/pinned frame within 1px, or None."""
        return self._lookup(card, position, exact_only=False)

    def lookup_exact(self, card, position, *, fresh_view=None):
        """Exact grid frame whose cached view equals fresh_view, or None."""
        return self._lookup(card, position, exact_only=True, fresh_view=fresh_view)
