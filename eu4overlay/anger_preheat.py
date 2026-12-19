"""Bounded, cancellable preheat cache for the anger page's downward drag.

Scope: only the plain downward half of the centred anger slider, on a fixed
2-logical-pixel grid (positions 0.50, 0.49, ... 0.00; 51 frames).  A single
daemon worker thread does pure computation only (captured real
``cm.anger_view`` + ``charts.render_anger_chart`` through ``_VIEW_FN`` /
``_RENDER_FN``); it never touches Tk, a PhotoImage, the card or any other
mutable UI state.  The caller owns everything Tk: a main-thread ``after`` pump
converts completed PIL frames to ``ImageTk.PhotoImage`` and keeps only the
PhotoImage + immutable view.  Every failure disables the cache for the
current context and leaves the original synchronous path intact.

Concurrency: ``RENDER_LOCK`` serializes both the worker and every foreground
anger-chart render (the card renders under the same lock).  Before a
foreground render / rebuild the card cancels and joins the worker (at most
its current frame); ``invalidate``/``start``/``_fail`` never leave an old
worker running beside a new one.  Lookup validates one frame position with
one full view call; the 10ms pump only does cheap local state checks and never
calls ``anger_view``.  Very large targeter lists (more rows than
``MAX_PREHEAT_ROWS``) short-circuit preheating and keep the old path.
"""
from __future__ import annotations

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

CachedFrame = namedtuple("CachedFrame", ("index", "pos", "view", "photo"))


def _as_float(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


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


def _make_view(inputs, position):
    """One pure ``anger_view`` call; fresh containers every call."""
    return _VIEW_FN(
        inputs["model"],
        {arm: 0 for arm in cm.ARMS},
        False,
        cascade_hook=inputs.get("cascade_hook"),
        pacify_mode=False,
        pacified_tags=set(),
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


def _inputs_key(inputs):
    if not inputs:
        return None
    model = inputs.get("model")
    return (
        id(model) if model is not None else None,
        inputs.get("targeter_scope"),
        bool(inputs.get("gentle_hint")),
        id(inputs.get("cascade_hook")) if inputs.get("cascade_hook") is not None else None,
    )


def _inputs_match(a, b):
    if not a or not b:
        return False
    return (
        a.get("model") is b.get("model")
        and a.get("model") is not None
        and a.get("targeter_scope") == b.get("targeter_scope")
        and bool(a.get("gentle_hint")) == bool(b.get("gentle_hint"))
        and a.get("cascade_hook") is b.get("cascade_hook")
    )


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

    def _join_worker(self, worker):
        if worker is None or worker is threading.current_thread():
            return
        try:
            worker.join(timeout=WORKER_JOIN_TIMEOUT)
        except Exception:
            pass

    def invalidate(self):
        """Stop worker/pump, wait for the current worker frame, release frames."""
        self._cancel_pump()
        self.generation += 1
        event = self.cancel_event
        if event is not None:
            try:
                event.set()
            except Exception:
                pass
        worker = self.worker
        self._drop_queue()
        self._clear_frames()
        self.active = False
        self.inputs = None
        self.worker_done = False
        self.error = None
        self.failed = False
        self.failed_key = None
        self._join_worker(worker)

    stop = invalidate

    def sync_owner(self, *, model=None, page=None):
        """Cheap main-thread validation; invalidate when the owner is not plain."""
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
        if not isinstance(counts, dict) or any(int(counts.get(arm, 0) or 0) != 0 for arm in cm.ARMS):
            self.invalidate()
            return False
        if self.active and model is not None and self.inputs is not None:
            if model is not self.inputs.get("model"):
                self.invalidate()
                return False
        return True

    def start(self, card=None):
        """Ensure one preheat runs/ready/attempted for the current plain context."""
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
            return False
        if self.failed and self.failed_key is not None and self.failed_key == key and (
            self.inputs is not None and self.inputs.get("model") is inputs.get("model")
        ):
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
            self._fail(f"view failed: {type(exc).__name__}: {exc}")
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
        # Clear any prior generation and wait for its worker before starting.
        if self.active or self.failed or self.ready_count or self.pump_job is not None or (
            self.worker is not None and self.worker.is_alive()
        ):
            self.invalidate()
        old_worker = self.worker
        if old_worker is not None and old_worker.is_alive():
            self.error = "previous preheat worker still running"
            self.failed = True
            self.failed_key = key
            self.inputs = {"model": inputs.get("model")}
            try:
                self.owner._log(f"anger preheat disabled: {self.error}")
            except Exception:
                pass
            return False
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
        self.cancel_event = threading.Event()
        self.queue = queue.Queue()
        worker = threading.Thread(
            target=self._worker_main,
            args=(gen, inputs, self.cancel_event, self.queue),
            name=f"anger-preheat-{gen}",
            daemon=True,
        )
        self.worker = worker
        try:
            worker.start()
        except Exception as exc:
            self._fail(f"worker start failed: {type(exc).__name__}: {exc}")
            return False
        self._schedule_pump()
        return True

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
        try:
            self.pump_job = win.after(PUMP_MS, self._pump)
        except Exception as exc:
            self.pump_job = None
            if getattr(card, "_closed", True):
                self.invalidate()
            else:
                self._fail(f"pump schedule failed: {type(exc).__name__}: {exc}")

    # -------------------------------------------------------------- worker side
    def _worker_main(self, gen, inputs, cancel_event, q):
        """Pure compute worker: no Tk/card access, no cache state reads."""
        try:
            for idx, pos in enumerate(GRID_POSITIONS):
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

    def _fail(self, message):
        key = _inputs_key(self.inputs) if self.inputs is not None else None
        failed_model = self.inputs.get("model") if self.inputs is not None else None
        self._cancel_pump()
        self.generation += 1
        if self.cancel_event is not None:
            try:
                self.cancel_event.set()
            except Exception:
                pass
        worker = self.worker
        self._drop_queue()
        self._clear_frames()
        self.active = False
        self.worker_done = False
        self.error = str(message)
        self.failed = True
        self.failed_key = key
        self.inputs = {"model": failed_model} if failed_model is not None else None
        self._join_worker(worker)
        self._log_error(message)

    def _pump(self):
        self.pump_job = None
        gen = self.generation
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
        # Cheap only: no anger_view call every 10ms during preheat.
        try:
            # Keep an in-progress preheat alive through an upward/cut drag;
            # only local plain state changes invalidate it here.
            ctx = plain_anger_inputs(card, validate_view=False, allow_above_half=True)
        except Exception:
            ctx = None
        if ctx is None or not _inputs_match(self.inputs, ctx):
            self.invalidate()
            return
        try:
            from PIL import ImageTk
        except Exception as exc:
            self._fail(f"PhotoImage unavailable: {type(exc).__name__}: {exc}")
            return
        for _ in range(MAX_PUMP_FRAMES):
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
            return
        self._schedule_pump()

    # -------------------------------------------------------------- fallback
    def prepare_foreground_render(self):
        """Cancel/wait the worker before a foreground anger render.

        A fully warm cache (worker already finished all 51 frames) is kept and
        reused by later gestures.  A partial running cache is canceled and
        cleared, and the caller waits only for the worker's current frame.
        """
        worker = self.worker
        alive = worker is not None and worker.is_alive()
        if self.active and self.worker_done and self.ready_count >= GRID_COUNT:
            if alive:
                self._join_worker(worker)
            if worker is None or not worker.is_alive():
                return
        if self.active or self.failed or self.pump_job is not None or alive:
            self.invalidate()

    # -------------------------------------------------------------- lookup
    def _frame_fresh_ok(self, card, inputs, frame, *, fresh_view=None) -> bool:
        if fresh_view is None:
            try:
                fresh = _make_view(inputs, frame.pos)
            except Exception:
                return False
        else:
            fresh = fresh_view
        if not _plain_view_ok(card, fresh):
            return False
        return fresh == frame.view

    def _lookup(self, card, position, *, exact_only=False, fresh_view=None):
        if not self.active:
            return None
        if card is None:
            card = self.owner
        self.owner = card
        # Position rejection below is a lookup miss (old upward path), not a
        # cache invalidation: a completed downward cache must survive it.
        ctx = plain_anger_inputs(card, validate_view=False, allow_above_half=True)
        if ctx is None or not _inputs_match(self.inputs, ctx):
            self.invalidate()
            return None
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
        if not self._frame_fresh_ok(card, ctx, frame, fresh_view=fresh_view if exact_only else None):
            self.invalidate()
            return None
        return frame

    def lookup_for_drag(self, card, position):
        """Nearest ready plain downward frame within 1px, or None."""
        return self._lookup(card, position, exact_only=False)

    def lookup_exact(self, card, position, *, fresh_view=None):
        """Exact grid frame whose cached view equals fresh_view, or None."""
        return self._lookup(card, position, exact_only=True, fresh_view=fresh_view)
