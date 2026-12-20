"""Native Tk floating card for the EU4 coalition watch (four light pages).

The card is a borderless, translucent, always-on-top Toplevel.  It normally
uses WS_EX_NOACTIVATE so tab/switch clicks never pull keyboard focus from the
game.  Page 2's custom troop boxes temporarily drop WS_EX_NOACTIVATE while
they are being edited so real typing works, then restore the game's foreground
window when editing ends or F8 hides the overlay.
"""

from __future__ import annotations

import ctypes
import math
import os
import queue
import threading
import time
from collections.abc import Mapping
from ctypes import wintypes

from . import charts
from . import coalition_model as cm
from . import anger_preheat
from . import anger_chart
from . import ring3d
from . import strength_flags
from . import unit_models
from .decor import brand_mark, ring_center_overlay
from .orbit import OrbitState
from .theme import LIGHT, darken, lighten, mix, soft


T = LIGHT

CHROMA = "#010203"
CARD_BG = T["surface"]
CARD_BORDER = T["border"]
TEXT_MAIN = T["text"]
TEXT_MEMBER = T["text2"]
TEXT_MUTED = T["muted"]
TEXT_DIM = T["dim"]
DIVIDER = T["divider"]
ROW_DIVIDER = T["row_divider"]
PANEL_BG = T["runtime_bg"]
PANEL_BORDER = T["runtime_border"]
ACCENT = T["accent"]
ACCENT_SOFT = T["accent_soft"]
TONES = {
    "good": T["good"],
    "bad": T["bad"],
    "warn": T["warn"],
    "info": T["info"],
    "muted": T["muted"],
    "neutral": T["neutral"],
}
STATUS_COLORS = {"joined": T["bad"], "atwar": T["warn"], "other": T["muted"]}

WIDTH = 660
BORDER = 1
PAD_X = 22
PAD_Y = 16
INNER_W = WIDTH - 2 * (BORDER + PAD_X)
RADIUS = 14

# Page 2 chart geometry: the one-click switch lives *inside* the chart panel at
# its far-right edge (chart renderer reserves this strip).
ANGER_CHART_W = 416
ANGER_CHART_H = 320
ANGER_SWITCH_RESERVE = 78
ANGER_COLUMN_GAP = 16
ANGER_CONTROLS_W = INNER_W - ANGER_CHART_W - ANGER_COLUMN_GAP
ANGER_UNIT_LABELS = {"infantry": "步兵", "cavalry": "骑兵", "artillery": "炮兵"}
ANGER_UNIT_ROW_H = 88
ANGER_UNIT_ART_W = 118
ANGER_UNIT_NUM_W = 54
ANGER_UNIT_MAX_W = 114
ANGER_UNIT_MAX_H = 84
# Page-1 left column: ring 290 + legend 16 + hint ~20 + the shared page-1/2
# targeter-scope toggle (~20).  Both the 8-row and the 11-row layouts use it.
STRENGTH_SIDE_H = 346
# OPT-13: only large expanded "Other" member lists are built in chunks; small
# fixtures (<= threshold rows) keep the exact original synchronous loop.
OTHER_LIST_CHUNK_FIRST_ROWS = 20
OTHER_LIST_CHUNK_BATCH_ROWS = 10
OTHER_LIST_CHUNK_DELAY_MS = 2
OTHER_LIST_CHUNK_SYNC_THRESHOLD = 40
# Shared page-1/2 targeter-scope toggle copy.  The product default is
# "eligible" (only targeters that prefer us AND can currently coalition us);
# "all" restores the original full targeter list.  When all is active the
# caption names the way back, like page 3's "切回玩家视野".
TARGETER_SCOPE_TOGGLE_TEXT = {
    cm.TARGETER_SCOPE_ELIGIBLE: "切换全部",
    cm.TARGETER_SCOPE_ALL: "切回可包围",
}
# Page-2 neutral empty-state copy for eligible scope with hidden targeters.
NO_ELIGIBLE_STRENGTH_TEXT = "当前没有可以包围我国的国家"

PAGE_KEYS = ("strength", "anger", "world", "guide")
PAGE_TABS = (
    ("strength", "兵力分布"),
    ("anger", "愤怒值"),
    ("world", "世界排行"),
    ("guide", "说明"),
)

# Page-2 case-3 locked-slider feedback: horizontal jitter of the chart Label
# inside its fixed holder (never a page relayout, never per-frame Pillow).
ANGER_SHAKE_OFFSETS = (0, -4, 4, -3, 3, -2, 2, 0)
ANGER_SHAKE_STEP_MS = 35
# Page-2 slider gestures: hold 1 s (without dragging) glides to the bottom
# clamp; double-click resets to the centre actual baseline.
ANGER_LONGPRESS_MS = 1000
ANGER_LONGPRESS_SLOP = 6.0

# Page-2 "调教AI" snapshot-lock pilot (replaces the old always-live preheat
# auto-start).  LOCKED is the resting state: the slider ignores every gesture
# and only the bottom button responds.  A click captures one immutable pinned
# snapshot (live model + current local context) and unlocks the slider; the
# chart then only ever shows that pinned snapshot until the user leaves it.
ANGER_PILOT_FEEDBACK_MS = 100
ANGER_PILOT_HINT_LOCKED = "点「调教AI」解锁并锁定快照\n本地试算 · 上滑裁军 下滑增兵"
ANGER_PILOT_HINT_ACTIVE = "快照已锁定 · 本地试算\n再点「调教AI」关闭 · 双击复位"
ANGER_PILOT_HINT_FEEDBACK = "本地试算中…（100 ms 后进入快照）"
# Page-2 custom reinforcement inputs: trailing debounce before the chart is
# recomputed (each keypress only restarts this timer; unchanged/invalid values
# never trigger a refresh).
ANGER_CUSTOM_DEBOUNCE_MS = 200

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
SW_SHOWNOACTIVATE = 4


def _round_rect_points(x1: float, y1: float, x2: float, y2: float, radius: float) -> list[float]:
    r = max(0.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


def _canonical_key(value, _depth: int = 0):
    """Deterministic, type-tagged hashable form of a derived view/state value.

    Used for the per-page body signatures (OPT-06).  It walks the actual
    derived view so every field that controls pixels/copy takes part in the
    key; mapping insertion order, sets and equal-content copies never change
    the result, while bool/int, NaN/Inf and changed field values always do.
    """
    if value is None:
        return ("none",)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int):
        return ("int", value)
    if isinstance(value, float):
        if math.isnan(value):
            return ("float", "nan")
        if math.isinf(value):
            return ("float", "inf" if value > 0 else "-inf")
        return ("float", value)
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, (bytes, bytearray)):
        return ("bytes", bytes(value))
    if _depth >= 10:
        return ("repr", type(value).__name__, repr(value))
    if isinstance(value, Mapping):
        items = [(_canonical_key(k, _depth + 1), _canonical_key(v, _depth + 1)) for k, v in value.items()]
        items.sort(key=repr)
        return ("map", tuple(items))
    if isinstance(value, (list, tuple)):
        return ("seq", tuple(_canonical_key(item, _depth + 1) for item in value))
    if isinstance(value, (set, frozenset)):
        items = [_canonical_key(item, _depth + 1) for item in value]
        items.sort(key=repr)
        return ("set", tuple(items))
    return ("repr", type(value).__name__, repr(value))


class CoalitionCard:
    def __init__(self, root, args, poller, log, cascade_hook=None) -> None:
        import tkinter as tk
        import tkinter.font as tkfont

        self.tk = tk
        self.root = root
        self.args = args
        self.poller = poller
        self._log = log
        self.cascade_hook = cascade_hook
        self._closed = False
        self.visible = False
        self.page = "strength"
        self.counts = {"infantry": 0, "cavalry": 0, "artillery": 0}
        self.suppress_all = False
        # Page-2 "外交安抚" sandbox: the pill toggles the mode, and each click
        # on a hot red pillar adds that AI's tag to this set.  Both survive
        # snapshot refreshes / page switches (like suppress_all and counts)
        # until the pill is clicked off; switching suppress on exits pacify.
        self.pacify_mode = False
        self.pacified_tags: set[str] = set()
        # Page-2 centred bidirectional slider: visual position in [0, 1].
        # 0.5 = current actual baseline (initial and rest): drag down to add
        # troops until every AI's anger is cleared (bottom), drag up to simulate
        # army cuts making the AI angrier (top).  Persists across snapshot
        # refreshes and page switches until reset by a mutually exclusive
        # pacify/custom interaction.  gentle_hint is the persistent Circle-3
        # reply flag set after the first denied upward swipe.
        self.slider_position = 0.5
        self.anger_gentle_hint = False
        # Page-3 ranking scope: "player" (default: only countries in the
        # player's own view) or "global" (the original worldwide top 10).
        # Survives snapshot refreshes and page switches until clicked back or
        # the overlay restarts.
        self.world_scope = cm.WORLD_SCOPE_PLAYER
        # Page-1/2 targeter scope: "eligible" (default: only countries that
        # prefer us as a target and can currently coalition us) or "all" (the
        # original full potential-target list).  Shared by pages 1 and 2,
        # independent of world_scope, and persisted across snapshot refreshes
        # and page switches until the overlay restarts.
        self.targeter_scope = cm.TARGETER_SCOPE_ELIGIBLE
        # Page-1 right list: whether the gray "其他 N 国" row is expanded into
        # its scrollable list of hidden countries.  Survives snapshot redraws
        # while staying on page 1; switching page collapses it again.
        self._other_expanded = False
        # Legacy compatibility/diagnostic key only (see _state_key); tick()/
        # show() never invalidate on it.  The authoritative rendered state is
        # _rendered_ok/_rendered_page/_rendered_body_key/_rendered_chrome_key.
        self._render_key: object = object()
        # OPT-04/06 rendered-state record: only a completed _finish_render
        # (or a completed dynamic chart refresh) may advance these; failed
        # renders leave _rendered_ok False so the next tick/show retries.
        self._rendered_ok = False
        self._rendered_page: str | None = None
        self._rendered_body_key: object = None
        self._rendered_chrome_key: object = None
        self._built_body_key: object = None
        # OPT-06/K2 single-entry body-key cache: reuse the last raw page key
        # while the exact same published model object, page, error and local
        # state fingerprint are still current.  Holds a strong model reference
        # so object identity can never be recycled while the entry is valid.
        self._key_cache_valid = False
        self._key_cache_model = None
        self._key_cache_page: str | None = None
        self._key_cache_local: object = None
        self._key_cache_error: object = None
        self._key_cache_body_key: object = None
        self._body_key_cache_hits = 0
        self._body_key_cache_misses = 0
        self._height = 470
        self._editing_kind: str | None = None
        self._saved_game_focus: int | None = None
        # Header drag state.  _manual_position is the last position chosen by
        # dragging; it survives snapshot refreshes, page/height changes and
        # hide/show until the process exits.  The default top-right anchor is
        # still used until the first actual movement.
        self._manual_position: tuple[int, int] | None = None
        self._window_drag_active = False
        self._window_drag_moved = False
        self._window_drag_origin: tuple[int, int] | None = None
        self._window_drag_start: tuple[int, int] | None = None
        self._window_drag_last: tuple[int, int] | None = None
        self._photos: list[object] = []
        # Persistent per-card cache of row-flag ImageTk.PhotoImage objects.
        # Kept across _render()/_reset_dynamic_refs() so list refreshes, page
        # flips and Other expand/collapse reuse the Tk images instead of
        # decoding/re-creating them.  Never cleared by _photos = [].
        self._flag_photos: dict[tuple[str, str], object] = {}
        # Persistent turntable state for the 3-D strength ring (page 1).  It
        # survives snapshot re-renders; only the canvas / timer refs reset.
        self._ring_orbit = OrbitState()
        self._ring_gen = 0
        self._ring_after_id: str | None = None
        self._ring_last_press = 0.0
        self._ring_last_press_xy = (-99.0, -99.0)
        self._ring_drag_moved = False
        # OPT-12: drag/hover redraw coalescing.  Drag events update OrbitState
        # immediately but only set this flag; the single auto tick chain is the
        # sole redraw point (plus the synchronous final release frame).
        self._ring_pending_draw = False
        # OPT-13: chunked large Other-list build diagnostics/state.  All fields
        # are reset and any pending chunk job cancelled by _reset_dynamic_refs.
        self._other_build_job: str | None = None
        self._other_build_token = 0
        self._other_build_done = 0
        self._other_build_total = 0
        self._anger_display_position: float | None = None
        self._anger_display_view = None
        self._anger_display_from_cached_drag = False
        self._anger_display_model = None
        self._anger_preheat = anger_preheat.AngerPreheatCache(self)
        # P0-05 pilot state machine (LOCKED == _anger_pilot_active False).
        self._anger_pilot_active = False
        self._anger_pinned_model = None
        self._anger_pinned_inputs = None
        self._anger_pinned_context: dict | None = None
        self._anger_pilot_feedback_job: str | None = None
        self._anger_pilot_key_local: object = None
        self._anger_pilot_key_model = None
        self._anger_pilot_key_body: object = None
        self._anger_hint_label = None
        # P0-06 custom input trailing debounce (one shared timer).
        self._custom_input_job: str | None = None
        self._custom_input_pending = False
        # Persistent "故障诊断" chrome: the button is rebuilt with each page's
        # tab bar (and with placeholder cards), but its run state / result
        # queue survive page switches and snapshot rebuilds.
        self._diagnostics_running = False
        self._diagnostics_queue: "queue.Queue[tuple]" = queue.Queue()
        self._diagnostics_button = None
        self._diagnostics_notice: tuple[str, str] | None = None
        self._diagnostics_notice_shown = False
        self._reset_dynamic_refs()

        self._tkfont = tkfont
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.title("EU4 Coalition Overlay")
        self.win.configure(bg=CHROMA, highlightthickness=0, bd=0)

        try:
            self.win.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            self.win.attributes("-transparentcolor", CHROMA)
        except tk.TclError:
            self.win.configure(bg=CARD_BG)
        try:
            self.win.attributes("-alpha", float(getattr(args, "coalition_alpha", 1.0)))
        except tk.TclError:
            pass

        # Resolve the top-level wrapper only after Tk has finished creating
        # its window hierarchy; before update_idletasks winfo_id() still
        # points at an inner child and style changes would miss the wrapper.
        try:
            self.win.update_idletasks()
        except Exception:
            pass
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        try:
            user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            user32.GetAncestor.restype = wintypes.HWND
            wrapper = user32.GetAncestor(int(self.win.winfo_id()), 2)
        except Exception:
            wrapper = None
        self.hwnd = int(wrapper or int(self.win.winfo_id()))
        if self._set_passive_style(True):
            self._reapply_layered_attributes()

        self.canvas = tk.Canvas(self.win, width=WIDTH, height=self._height, bg=CHROMA, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.content = tk.Frame(self.canvas, bg=CARD_BG)
        self._content_item = self.canvas.create_window(
            BORDER + PAD_X, BORDER + PAD_Y, anchor="nw", window=self.content, width=INNER_W
        )

        families = set(tkfont.families(self.win))

        def pick(*choices: str) -> str:
            for choice in choices:
                if choice in families:
                    return choice
            return choices[-1]

        self.font_cn = pick("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Arial")
        self.font_num = pick("Bahnschrift", "Segoe UI Semibold", "Segoe UI", "Arial")

        self.f_title = (self.font_cn, -19, "bold")
        self.f_section = (self.font_cn, -15, "bold")
        self.f_body = (self.font_cn, -14)
        self.f_body_bold = (self.font_cn, -14, "bold")
        self.f_small = (self.font_cn, -12)
        self.f_small_bold = (self.font_cn, -12, "bold")
        self.f_tiny = (self.font_cn, -11)
        self.f_tiny_bold = (self.font_cn, -11, "bold")
        self.f_num = (self.font_num, -14)
        self.f_num_small = (self.font_num, -12)
        self.f_num_small_bold = (self.font_num, -12, "bold")
        self.f_num_required = (self.font_num, -19, "bold")

        self._digits_vcmd = (self.win.register(self._validate_digits), "%P")
        self._apply_styles(show=False)
        self._render()

    # ----------------------------------------------------- slider compat views
    @property
    def drawdown_fraction(self) -> float:
        """Legacy upward progress 0..1 derived from the centred position.

        0.0 at/below the centre (actual or reinforcing) and 1.0 at the top
        (zero own troops).  Kept read-only so older diagnostics keep working;
        the single source of truth is :attr:`slider_position`.
        """
        try:
            position = float(self.slider_position)
        except (AttributeError, TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, (position - 0.5) / 0.5))

    @property
    def reinforce_fraction(self) -> float:
        """Downward progress 0..1 from the centre toward the cleared end."""
        try:
            position = float(self.slider_position)
        except (AttributeError, TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, (0.5 - position) / 0.5))

    # ------------------------------------------------------------------ Win32
    def _set_passive_style(self, enabled: bool = True) -> bool:
        """Mark the wrapper as a tool window; optionally non-activating."""
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        if is_64:
            get_long = user32.GetWindowLongPtrW
            set_long = user32.SetWindowLongPtrW
            get_long.restype = ctypes.c_ssize_t
            set_long.restype = ctypes.c_ssize_t
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        else:
            get_long = user32.GetWindowLongW
            set_long = user32.SetWindowLongW
            get_long.restype = wintypes.LONG
            set_long.restype = wintypes.LONG
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            set_long.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
        style = int(get_long(self.hwnd, GWL_EXSTYLE))
        # Deliberately no WS_EX_TRANSPARENT: the card accepts clicks.  It keeps
        # WS_EX_NOACTIVATE unless an Entry is being typed into.
        want = (style | WS_EX_TOOLWINDOW) & ~0x00000020
        if enabled:
            want |= WS_EX_NOACTIVATE
        else:
            want &= ~WS_EX_NOACTIVATE
        if want != style:
            set_long(self.hwnd, GWL_EXSTYLE, want)
            return True
        return False

    def _reapply_layered_attributes(self) -> None:
        """Re-apply Tk's -transparentcolor/-alpha after changing the ex-style."""
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        red = int(CHROMA[1:3], 16)
        green = int(CHROMA[3:5], 16)
        blue = int(CHROMA[5:7], 16)
        colorref = (blue << 16) | (green << 8) | red
        alpha = max(0.0, min(1.0, float(getattr(self.args, "coalition_alpha", 1.0))))
        alpha_byte = max(0, min(255, int(round(alpha * 255))))
        user32.SetLayeredWindowAttributes(self.hwnd, colorref, alpha_byte, 0x0001 | 0x0002)

    def _apply_styles(self, *, show: bool) -> None:
        if not show:
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        if self._editing_kind is None and self._set_passive_style(True):
            self._reapply_layered_attributes()
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        x, y = self._position()
        user32.SetWindowPos(
            self.hwnd,
            wintypes.HWND(HWND_TOPMOST),
            int(x),
            int(y),
            WIDTH,
            self._height,
            SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_FRAMECHANGED,
        )

    # -------------------------------------------------------- text-edit focus
    def _begin_editing(self, kind: str, entry) -> None:
        """Allow real keyboard typing in one Entry (temporarily activatable)."""
        if self._closed:
            return
        # Typing in a custom input changes the calculation context: leave any
        # pinned snapshot first and release its worker.
        if getattr(self, "_anger_pilot_active", False):
            self._anger_pilot_exit(refresh=False, reset_position=False)
        self._anger_preheat_invalidate()
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        if self._editing_kind is None:
            try:
                self._saved_game_focus = int(user32.GetForegroundWindow()) or None
            except Exception:
                self._saved_game_focus = None
        self._editing_kind = kind
        if self._set_passive_style(False):
            self._reapply_layered_attributes()
        try:
            user32.SetForegroundWindow.argtypes = [wintypes.HWND]
            user32.SetForegroundWindow.restype = wintypes.BOOL
            user32.SetForegroundWindow(wintypes.HWND(self.hwnd))
        except Exception:
            pass
        try:
            self.win.focus_force()
            entry.focus_force()
            entry.selection_range(0, "end")
            entry.icursor("end")
        except Exception:
            pass

    def _finish_editing(self, *, restore_focus: bool = True) -> None:
        # Enter / Escape / focus-out / hide / page switch all land here: apply
        # the latest valid custom values once (if a debounce is pending) and
        # cancel its timer before leaving the edit state.
        if getattr(self, "_custom_input_pending", False):
            self._flush_custom_inputs()
        if self._editing_kind is None:
            return
        self._editing_kind = None
        if self._set_passive_style(True):
            self._reapply_layered_attributes()
        saved = self._saved_game_focus
        self._saved_game_focus = None
        if restore_focus and saved and not self._closed:
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                fg = int(user32.GetForegroundWindow())
                if fg == self.hwnd:
                    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
                    user32.SetForegroundWindow.restype = wintypes.BOOL
                    user32.SetForegroundWindow(wintypes.HWND(saved))
            except Exception:
                pass

    # ------------------------------------------- custom input debounce (P0-06)
    def _cancel_custom_input_job(self) -> None:
        """Cancel the pending custom-input timer and forget its pending state."""
        job = getattr(self, "_custom_input_job", None)
        if job is not None:
            win = getattr(self, "win", None)
            if win is not None:
                try:
                    win.after_cancel(job)
                except Exception:
                    pass
        self._custom_input_job = None
        self._custom_input_pending = False

    def _custom_candidates(self) -> dict:
        """Latest valid values of the three visible custom boxes."""
        candidates = {}
        for arm in cm.ARMS:
            if arm in getattr(self, "_anger_vars", {}):
                candidates[arm] = self._parse_entry_value(arm)
            else:
                try:
                    candidates[arm] = int(self.counts.get(arm, 0) or 0)
                except (TypeError, ValueError):
                    candidates[arm] = 0
        return candidates

    def _flush_custom_inputs(self) -> bool:
        """Apply the latest valid custom values once and refresh if needed.

        Called by the debounce timer and synchronously by Enter / focus-out /
        page switch / hide / close.  Unchanged or rejected values never cause
        a chart refresh.  If a pinned snapshot is somehow still active it is
        released first so the recompute always uses the live model.
        """
        pending = bool(getattr(self, "_custom_input_pending", False))
        self._cancel_custom_input_job()
        if self._closed:
            return False
        was_pilot = bool(getattr(self, "_anger_pilot_active", False))
        if not pending and not was_pilot:
            return False
        candidates = self._custom_candidates()
        changed = any(
            candidates[arm] != int(self.counts.get(arm, 0) or 0) for arm in cm.ARMS
        )
        editing = self._editing_kind is not None
        any_positive = any(value > 0 for value in candidates.values())
        # Editing a positive mix leaves the "归零~" demo, as before.
        mode_change = bool(editing and any_positive and self.suppress_all)
        if was_pilot:
            self._anger_pilot_exit(refresh=False)
        if not (changed or mode_change or was_pilot):
            return False
        for arm, value in candidates.items():
            self.counts[arm] = value
        if mode_change:
            self.suppress_all = False
        self.slider_position = 0.5
        self._refresh_anger_dynamic()
        return True

    def _on_custom_input_debounce(self) -> None:
        self._custom_input_job = None
        self._flush_custom_inputs()

    # --------------------------------------------------------------- geometry
    def _clamp_position(
        self, x: float, y: float, *, keep_inside: bool = False
    ) -> tuple[int, int]:
        screen_w = int(self.root.winfo_screenwidth())
        screen_h = int(self.root.winfo_screenheight())
        if keep_inside:
            # Dragged cards stay fully visible, including their dynamic height.
            max_x = max(8, screen_w - WIDTH - 8)
            max_y = max(8, screen_h - max(1, int(self._height)) - 8)
        else:
            # Preserve the historical startup clamp for explicit/default x/y.
            max_x = max(8, screen_w - 120)
            max_y = max(8, screen_h - 80)
        return max(8, min(int(x), max_x)), max(8, min(int(y), max_y))

    def _position(self) -> tuple[int, int]:
        manual = getattr(self, "_manual_position", None)
        if manual is not None:
            x, y = self._clamp_position(manual[0], manual[1], keep_inside=True)
            self._manual_position = (x, y)
            return x, y
        screen_w = int(self.root.winfo_screenwidth())
        if getattr(self.args, "coalition_x", None) is not None:
            x = int(self.args.coalition_x)
        else:
            margin_x = int(getattr(self.args, "margin_x", 24))
            # Coalition-only overlay: anchor the single card to the top-right.
            # (The old layout reserved an extra 328 px + gap for the detached
            # development card, which is no longer part of this tool.)
            x = screen_w - WIDTH - margin_x
        if getattr(self.args, "coalition_y", None) is not None:
            y = int(self.args.coalition_y)
        else:
            y = int(getattr(self.args, "margin_y", 92))
        return self._clamp_position(x, y)

    def _place(self) -> None:
        x, y = self._position()
        self.win.geometry(f"{WIDTH}x{self._height}+{x}+{y}")

    @staticmethod
    def _window_drag_point(event) -> tuple[int, int] | None:
        try:
            return int(round(float(event.x_root))), int(round(float(event.y_root)))
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None

    def _cancel_window_drag(self) -> None:
        self._window_drag_active = False
        self._window_drag_moved = False
        self._window_drag_origin = None
        self._window_drag_start = None
        self._window_drag_last = None

    def _drag_window_to(self, point: tuple[int, int]) -> bool:
        if (
            self._closed
            or not self._window_drag_active
            or self._window_drag_origin is None
            or self._window_drag_start is None
        ):
            return False
        dx = point[0] - self._window_drag_origin[0]
        dy = point[1] - self._window_drag_origin[1]
        nx, ny = self._clamp_position(
            self._window_drag_start[0] + dx,
            self._window_drag_start[1] + dy,
            keep_inside=True,
        )
        if (nx, ny) == self._window_drag_last:
            return False
        self._manual_position = (nx, ny)
        self._window_drag_last = (nx, ny)
        self._window_drag_moved = True
        self._place()
        return True

    def _on_window_drag_start(self, event):
        if self._closed:
            return "break"
        point = self._window_drag_point(event)
        if point is None:
            return "break"
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=True)
        x, y = self._position()
        self._window_drag_active = True
        self._window_drag_moved = False
        self._window_drag_origin = point
        self._window_drag_start = (x, y)
        self._window_drag_last = (x, y)
        return "break"

    def _on_window_drag_motion(self, event):
        if not self._window_drag_active or self._closed:
            return "break"
        point = self._window_drag_point(event)
        if point is not None:
            self._drag_window_to(point)
        return "break"

    def _on_window_drag_end(self, event=None):
        if not self._window_drag_active:
            return "break"
        was_moved = self._window_drag_moved
        if was_moved and event is not None and not self._closed:
            point = self._window_drag_point(event)
            if point is not None:
                self._drag_window_to(point)
        self._cancel_window_drag()
        return "break"

    def _bind_window_drag(self, widget) -> None:
        """Make one header widget a drag handle without activating the card."""
        widget.bind("<ButtonPress-1>", self._on_window_drag_start, add="+")
        widget.bind("<B1-Motion>", self._on_window_drag_motion, add="+")
        widget.bind("<ButtonRelease-1>", self._on_window_drag_end, add="+")
        try:
            widget.configure(cursor="fleur")
        except Exception:
            pass

    def _bind_window_drag_tree(self, widget) -> None:
        self._bind_window_drag(widget)
        for child in widget.winfo_children():
            self._bind_window_drag_tree(child)

    # ------------------------------------------------------------- lifecycle
    def show(self) -> None:
        if self._closed:
            return
        self.visible = True
        status = self._status_now()
        model = status.get("model")
        error = status.get("error")
        page = self._effective_page()
        try:
            body_key = self._cached_body_key_for(model, error, page)
        except Exception:
            body_key = None
        try:
            chrome_key = self._chrome_key_for(model, error)
        except Exception:
            chrome_key = None
        needs_render = (
            not self._rendered_ok
            or self._rendered_page != page
            or body_key is None
            # K1-A: a degraded (placeholder) anger page retries on the next
            # show(), but never hot-loops through the 40 ms tick while stable.
            or self._is_degraded_body_key(self._rendered_body_key)
            or not self._body_key_matches(body_key, self._rendered_body_key)
        )
        if needs_render:
            # A changed body/page, or a previous render that failed: rebuild
            # the page from this same status snapshot (never trust a failed
            # render's key).
            self._safe_render(status)
        else:
            # Same page + same body content and the last full render succeeded:
            # restore only window/style + lightweight chrome, then resume the
            # page-1 ring animation schedule that hide() stopped.
            if chrome_key is None or chrome_key != self._rendered_chrome_key:
                if model is not None and self._age_label is not None:
                    self._update_chrome(status)
                else:
                    self._refresh_header_age(status)
            else:
                self._refresh_header_age(status)
            if page == "strength" and self._ring_canvas is not None:
                self._schedule_ring(33)
        self._place()
        try:
            self.win.deiconify()
        except Exception:
            pass
        try:
            self.win.update_idletasks()
        except Exception:
            pass
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        self._apply_styles(show=True)
        # P0-05: no automatic preheat.  The anger cache is only ever started
        # by an explicit "调教AI" click (start_pinned); other pages just make
        # sure no stray worker survives.
        if self._effective_page() != "anger":
            self._anger_preheat_invalidate()
        self._drain_diagnostics_results()
        self._present_diagnostics_notice()

    def hide(self) -> None:
        if self._closed:
            return
        # Hiding leaves the pinned snapshot and restores the live (LOCKED)
        # baseline; the next show() rebuilds live data if it changed.  Preserve
        # the local slider position as before P0-05.
        self._anger_pilot_exit(refresh=False, reset_position=False)
        self._cancel_window_drag()
        self._finish_editing(restore_focus=True)
        self._stop_ring_animation()
        self._cancel_anger_transient(commit_hint=True)
        self.visible = False
        self.win.withdraw()
        self._anger_preheat_invalidate()

    def toggle(self) -> None:
        if self.visible:
            self.hide()
        else:
            self.show()

    def tick(self) -> None:
        if self._closed:
            return
        self._drain_diagnostics_results()
        if not self.visible:
            return
        status = self._status_now()
        model = status.get("model")
        error = status.get("error")
        page = self._effective_page()
        # P0-05: while ACTIVE the pinned snapshot owns the anger body.  New
        # live models may only update header/footer chrome in place; they must
        # never rebuild the body, overwrite the chart or cancel the pinned
        # preheat worker.
        pilot_body = bool(self._anger_pilot_active and page == "anger" and self._anger_pinned_model is not None)
        self._anger_preheat_sync_tick(self._anger_pinned_model if pilot_body else model, page)
        try:
            # K2: one-entry cache keyed by exact model object + page + error +
            # full local-state fingerprint; repeated ticks are O(local tuple).
            if pilot_body:
                body_key = self._anger_pilot_body_key(error)
            else:
                body_key = self._cached_body_key_for(model, error, page)
        except Exception:
            body_key = None
        try:
            chrome_key = self._chrome_key_for(model, error)
        except Exception:
            chrome_key = None
        body_dirty = (
            not self._rendered_ok
            or self._rendered_page != page
            or body_key is None
            or not self._body_key_matches(body_key, self._rendered_body_key)
        )
        chrome_dirty = chrome_key is None or chrome_key != self._rendered_chrome_key
        # Keep the header date/age, war/stale pills and footer status current
        # in place from this same status snapshot, even if a body rebuild has
        # to wait for an active drag/edit gesture.
        if chrome_dirty and model is not None and self._age_label is not None:
            self._update_chrome(status)
        elif not chrome_dirty:
            self._refresh_header_age(status)
        # Never destroy an Entry the user is actively typing into.
        if self._editing_kind is not None:
            if self._is_foreground():
                return
            # The user clicked back to the game or another app: close the
            # edit state silently so polling/rendering resumes normally.
            self._finish_editing(restore_focus=False)
        # Never tear down and rebuild the page under an active drag, a pending
        # throttled cut redraw, or the short locked-slider shake animation.
        if (
            self._window_drag_active
            or self._anger_drag_active
            or self._anger_refresh_job is not None
            or self._anger_shake_job is not None
        ):
            return
        if body_dirty:
            if pilot_body:
                # The pinned chart owns the body: never rebuild it from the
                # live model.  Only retry a failed pinned paint in place.
                if not self._rendered_ok:
                    self._refresh_anger_dynamic()
                return
            self._safe_render(status)

    def _is_foreground(self) -> bool:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetForegroundWindow.restype = wintypes.HWND
            return int(user32.GetForegroundWindow() or 0) == self.hwnd
        except Exception:
            return False

    def _on_entry_focus_out(self, _event=None):
        try:
            self.win.after_idle(self._finish_editing_if_blurred)
        except Exception:
            pass

    def _finish_editing_if_blurred(self) -> None:
        if self._closed or self._editing_kind is None:
            return
        if not self._is_foreground():
            self._finish_editing(restore_focus=False)

    def _safe_render(self, status: dict | None = None) -> None:
        """Render without letting a Tk callback error disappear silently."""
        # A full rebuild always renders live data: leave any pinned snapshot
        # (and release its worker) before touching the widget tree.  Preserve
        # the slider position for page switches/live refreshes; explicit
        # resets centre it instead.
        self._anger_pilot_exit(refresh=False, reset_position=False)
        self._anger_preheat_invalidate()
        self._rendered_ok = False
        try:
            self._render(status)
        except Exception:
            import traceback

            try:
                self._log("coalition render failed: " + traceback.format_exc().replace("\n", " | "))
            except Exception:
                pass
            # Never record a failed render as complete: the next tick()/show()
            # must retry (the old code stored the current key here, so a failed
            # render was never retried until some later state change).
            self._rendered_ok = False
            self._render_key = None

    def close(self) -> None:
        if self._closed:
            return
        self._anger_pilot_exit(refresh=False)
        self._stop_ring_animation()
        self._finish_editing(restore_focus=False)
        self._closed = True
        # Cancel pending cut-redraw / shake callbacks and reset the chart Label.
        self._reset_dynamic_refs()
        try:
            self.win.withdraw()
            self.win.destroy()
        except Exception:
            pass
        try:
            self._flag_photos.clear()
        except Exception:
            pass

    # --------------------------------------------------------------- helpers
    def _cancel_anger_jobs(self) -> None:
        win = getattr(self, "win", None)
        for attr in (
            "_anger_refresh_job", "_anger_shake_job",
            "_anger_longpress_job", "_anger_longpress_anim_job",
        ):
            job = getattr(self, attr, None)
            if job is not None and win is not None:
                try:
                    win.after_cancel(job)
                except Exception:
                    pass
            setattr(self, attr, None)

    def _cancel_anger_transient(self, *, commit_hint: bool = True) -> None:
        """Cancel page-2 gesture work; hide() = cancel the current gesture.

        Persistent state (slider_position, counts, pacify_mode, pacified_tags,
        suppress_all and an already-committed gentle_hint) is kept.  Every
        pending refresh/long-press/shake after() is cancelled and all gesture
        transients are cleared so the next press after show() starts fresh.
        A shake already in flight is normalised to its old completion state:
        the chart Label returns to x=y=0, the shake frame is cleared, and for
        the locked non-no-eligible view the gentle reply hint is committed so
        the next show() rebuilds the gentle quote (no render during hide).
        """
        was_shaking = (
            getattr(self, "_anger_shake_job", None) is not None
            or int(getattr(self, "_anger_shake_frame", 0) or 0) != 0
        )
        self._cancel_anger_jobs()
        self._anger_shake_token = int(getattr(self, "_anger_shake_token", 0)) + 1
        self._anger_longpress_token = int(getattr(self, "_anger_longpress_token", 0)) + 1
        self._anger_longpress_anim_token = int(getattr(self, "_anger_longpress_anim_token", 0)) + 1
        self._anger_refresh_due = False
        self._anger_drag_active = False
        self._anger_drag_changed = False
        self._anger_drag_offset = 0.0
        self._anger_drag_last_y = None
        self._anger_drag_origin_y = None
        self._anger_press_origin = None
        self._anger_longpress_triggered = False
        self._anger_force_preview = False
        self._anger_shake_latched = False
        self._anger_last_click_at = 0.0
        self._anger_after_double = False
        self._anger_wheel_last_shake = 0.0
        self._anger_longpress_start = 0.0
        self._anger_longpress_frame = 0
        self._anger_shake_frame = 0
        if was_shaking:
            label = getattr(self, "_anger_chart_label", None)
            if label is not None:
                try:
                    if label.winfo_exists():
                        label.place_configure(x=0, y=0)
                except Exception:
                    pass
            if commit_hint and not self.anger_gentle_hint:
                # Old _finish_anger_shake set the reply flag only when the
                # locked view completed; no-eligible is a neutral empty state
                # whose dynamic refresh clears it again, so never commit it.
                if not self._anger_view_is_no_eligible(getattr(self, "_anger_view", None)):
                    self.anger_gentle_hint = True

    def _reset_dynamic_refs(self) -> None:
        # Cancel any pending slider redraw / shake callbacks from the previous
        # widget tree before its Labels are destroyed.  Persistent state
        # (slider_position, anger_gentle_hint) is intentionally kept here.
        self._anger_preheat_invalidate()
        self._anger_display_position = None
        self._anger_display_view = None
        self._anger_display_from_cached_drag = False
        self._anger_display_model = None
        self._cancel_custom_input_job()
        self._cancel_anger_pilot_feedback()
        other_job = getattr(self, "_other_build_job", None)
        if other_job is not None:
            win = getattr(self, "win", None)
            if win is not None:
                try:
                    win.after_cancel(other_job)
                except Exception:
                    pass
        self._other_build_job = None
        self._other_build_token = int(getattr(self, "_other_build_token", 0)) + 1
        self._other_build_done = 0
        self._other_build_total = 0
        self._cancel_window_drag()
        self._cancel_anger_jobs()
        self._anger_shake_token = int(getattr(self, "_anger_shake_token", 0)) + 1
        self._anger_longpress_token = int(getattr(self, "_anger_longpress_token", 0)) + 1
        self._anger_longpress_anim_token = int(getattr(self, "_anger_longpress_anim_token", 0)) + 1
        self._anger_refresh_due = False
        self._anger_drag_active = False
        self._anger_drag_changed = False
        self._anger_drag_offset = 0.0
        self._anger_drag_last_y = None
        self._anger_drag_origin_y = None
        self._anger_press_origin = None
        self._anger_longpress_triggered = False
        self._anger_force_preview = False
        self._anger_longpress_start = 0.0
        self._anger_longpress_frame = 0
        self._anger_shake_frame = 0
        self._anger_last_click_at = 0.0
        self._anger_after_double = False
        self._anger_shake_latched = False
        self._anger_wheel_last_shake = 0.0
        self._anger_chart_label = None
        self._diagnostics_button = None
        self._anger_mode_label = None
        self._anger_scope_label = None
        self._anger_switch_canvas = None
        self._anger_switch_state = None
        self._anger_cut_panel = None
        self._anger_cut_title = None
        self._anger_cut_unit = None
        self._anger_cut_counts = None
        self._anger_cut_values: dict[str, object] = {}
        self._anger_cut_note = None
        self._anger_cut_counts_shown = False
        self._anger_unit_rows: dict[str, object] = {}
        self._anger_unit_numbers: dict[str, object] = {}
        self._anger_unit_photos: dict[str, object] = {}
        self._anger_unit_group: str | None = None
        self._anger_entries: dict[str, object] = {}
        self._anger_vars: dict[str, object] = {}
        self._anger_chart_photo = None
        self._anger_switch_photo = None
        self._anger_view = None
        self._anger_hint_label = None
        self._anger_pilot_overlay = None
        self._ring_canvas = None
        self._ring_photo = None
        self._ring_image_item = None
        self._ring_overlay_photo = None
        self._ring_dist = None
        self._ring_size = 0
        self._ring_hover: str | None = None
        self._ring_pending_draw = False
        self._ring_rows: dict[str, dict[str, object]] = {}
        self._other_member_rows: dict[str, dict[str, object]] = {}
        self._other_canvas = None
        self._other_scrollbar = None
        self._strength_scope_label = None
        self._world_chart_label = None
        self._world_chart_photo = None
        self._world_chart_height = 0
        self._world_view = None
        self._header_frame = None
        self._header_left = None
        self._war_pill = None
        self._stale_pill = None
        self._footer_status_label = None
        self._age_label = None
        self._age_model = None

    # ---------------------------------------------------- anger preheat (A)
    @property
    def _anger_preheat_pending(self) -> bool:
        cache = getattr(self, "_anger_preheat", None)
        return bool(cache.pending) if cache is not None else False

    @property
    def _anger_preheat_ready_count(self) -> int:
        cache = getattr(self, "_anger_preheat", None)
        return int(cache.ready_count) if cache is not None else 0

    @property
    def _anger_preheat_error(self):
        cache = getattr(self, "_anger_preheat", None)
        return cache.error if cache is not None else None

    @property
    def _anger_preheat_cache(self):
        cache = getattr(self, "_anger_preheat", None)
        return cache.frames if cache is not None else []

    @property
    def _anger_preheat_hits(self) -> int:
        cache = getattr(self, "_anger_preheat", None)
        return int(cache.hits) if cache is not None else 0

    def _anger_preheat_invalidate(self) -> None:
        cache = getattr(self, "_anger_preheat", None)
        if cache is not None:
            try:
                cache.invalidate()
            except Exception:
                pass

    def _anger_preheat_request_start(self) -> bool:
        cache = getattr(self, "_anger_preheat", None)
        if cache is None:
            return False
        try:
            return bool(cache.start(self))
        except Exception as exc:
            try:
                cache.invalidate()
                self._log(f"anger preheat disabled: {type(exc).__name__}: {exc}")
            except Exception:
                pass
            return False

    def _anger_preheat_sync_tick(self, model, page) -> None:
        cache = getattr(self, "_anger_preheat", None)
        if cache is None:
            return
        if model is None:
            cache.invalidate()
        else:
            cache.sync_owner(model=model, page=page)

    # ------------------------------------------- "调教AI" snapshot pilot (P0-05)
    def _anger_pilot_button_at(self, x: float, y: float) -> bool:
        """True when logical chart pixel (x, y) is on the bottom "调教AI" button."""
        try:
            return bool(
                anger_chart.anger_pilot_button_hit(
                    x, y, ANGER_CHART_W, ANGER_CHART_H, ANGER_SWITCH_RESERVE
                )
            )
        except Exception:
            return False

    def _anger_pilot_can_activate(self, view=None) -> bool:
        """LOCKED -> ACTIVE gate: chart available and the slider may move.

        Uses the same ``_anger_can_slide`` / locked semantics as the gestures,
        so no-intention / no-eligible / already-zero-only charts stay locked.
        """
        if self._closed or self._effective_page() != "anger":
            return False
        if getattr(self, "_anger_chart_label", None) is None:
            return False
        view = view if isinstance(view, dict) else getattr(self, "_anger_view", None)
        if not isinstance(view, dict) or not view.get("available"):
            return False
        try:
            if self._anger_is_locked(view):
                return False
            return bool(self._anger_can_slide(view))
        except Exception:
            return False

    def _snapshot_pilot_inputs(self, model):
        """Capture the core's pinned input snapshot for ``model`` (or None)."""
        fn = getattr(anger_preheat, "snapshot_inputs", None)
        if not callable(fn):
            return None
        try:
            result = fn(self, model=model)
        except Exception as exc:
            try:
                self._log(f"anger pilot snapshot failed: {type(exc).__name__}: {exc}")
            except Exception:
                pass
            return None
        return result if isinstance(result, dict) else None

    def _freeze_pilot_inputs(self, inputs, model) -> dict:
        """Card-side immutable copy of the captured context for fallback renders.

        ``counts`` and ``pacified_tags`` are copied so later live-state edits
        (for example the legacy ``_enter_cut_mode`` clearing a preview mode)
        can never mutate the snapshot used by foreground pinned renders.
        """
        ctx = {
            "model": model,
            "counts": {arm: int(self.counts.get(arm, 0) or 0) for arm in cm.ARMS},
            "suppress_all": bool(self.suppress_all),
            "pacify_mode": bool(self.pacify_mode),
            "pacified_tags": set(self.pacified_tags),
            "cascade_hook": self.cascade_hook,
            "targeter_scope": cm.normalize_targeter_scope(self.targeter_scope),
            "gentle_hint": bool(self.anger_gentle_hint),
        }
        if isinstance(inputs, dict):
            raw_counts = inputs.get("counts")
            if isinstance(raw_counts, dict):
                try:
                    ctx["counts"] = {
                        arm: int(raw_counts.get(arm, ctx["counts"][arm]) or 0) for arm in cm.ARMS
                    }
                except (TypeError, ValueError):
                    pass
            if "suppress_all" in inputs:
                ctx["suppress_all"] = bool(inputs.get("suppress_all"))
            if "pacify_mode" in inputs:
                ctx["pacify_mode"] = bool(inputs.get("pacify_mode"))
            if "pacified_tags" in inputs:
                try:
                    ctx["pacified_tags"] = set(inputs.get("pacified_tags") or ())
                except Exception:
                    pass
            if "cascade_hook" in inputs:
                ctx["cascade_hook"] = inputs.get("cascade_hook")
            if "targeter_scope" in inputs:
                try:
                    ctx["targeter_scope"] = cm.normalize_targeter_scope(inputs.get("targeter_scope"))
                except Exception:
                    pass
            if "gentle_hint" in inputs:
                ctx["gentle_hint"] = bool(inputs.get("gentle_hint"))
        return ctx

    def _anger_pinned_context_matches_live(self, live_model) -> bool:
        """Whether the captured context equals the current live local state."""
        ctx = self._anger_pinned_context
        if not isinstance(ctx, dict) or ctx.get("model") is not live_model:
            return False
        return self._anger_pinned_local_matches_live()

    def _anger_pinned_local_matches_live(self) -> bool:
        """Whether local inputs still match the pinned snapshot (model ignored)."""
        ctx = self._anger_pinned_context
        if not isinstance(ctx, dict):
            return False
        try:
            for arm in cm.ARMS:
                if int((ctx.get("counts") or {}).get(arm, 0) or 0) != int(self.counts.get(arm, 0) or 0):
                    return False
            return (
                bool(ctx.get("suppress_all")) == bool(self.suppress_all)
                and bool(ctx.get("pacify_mode")) == bool(self.pacify_mode)
                and set(ctx.get("pacified_tags") or ()) == set(self.pacified_tags)
                and bool(ctx.get("gentle_hint")) == bool(self.anger_gentle_hint)
                and ctx.get("cascade_hook") is self.cascade_hook
                and ctx.get("targeter_scope") == cm.normalize_targeter_scope(self.targeter_scope)
            )
        except Exception:
            return False

    def _anger_pinned_view(self, position=None):
        """Build one view from the pinned model + captured inputs only."""
        model = self._anger_pinned_model
        if model is None:
            return None, None
        ctx = self._anger_pinned_context if isinstance(self._anger_pinned_context, dict) else {}
        counts = ctx.get("counts") if isinstance(ctx.get("counts"), dict) else self.counts
        pos = self.slider_position if position is None else position
        try:
            view = cm.anger_view(
                model,
                counts,
                bool(ctx.get("suppress_all", False)),
                cascade_hook=ctx.get("cascade_hook", self.cascade_hook),
                pacify_mode=bool(ctx.get("pacify_mode", False)),
                pacified_tags=set(ctx.get("pacified_tags") or ()),
                slider_position=pos,
                gentle_hint=bool(ctx.get("gentle_hint", self.anger_gentle_hint)),
                targeter_scope=ctx.get("targeter_scope", self.targeter_scope),
            )
        except Exception:
            return model, None
        return model, view

    def _anger_pilot_start_preheat(self) -> bool:
        """Start the pinned bottom-first preheat worker (only explicit trigger)."""
        cache = getattr(self, "_anger_preheat", None)
        inputs = getattr(self, "_anger_pinned_inputs", None)
        if cache is None or not isinstance(inputs, dict):
            return False
        starter = getattr(cache, "start_pinned", None)
        if not callable(starter):
            return False
        try:
            return bool(starter(self, inputs))
        except Exception as exc:
            try:
                self._log(f"anger pilot preheat failed: {type(exc).__name__}: {exc}")
            except Exception:
                pass
            try:
                cache.invalidate()
            except Exception:
                pass
            return False

    def _anger_pilot_body_key(self, error=None):
        """Body signature of the pinned snapshot (cached per local state)."""
        model = self._anger_pinned_model
        if model is None:
            return None
        local = self._body_key_local_state()
        if (
            self._anger_pilot_key_body is not None
            and self._anger_pilot_key_model is model
            and self._anger_pilot_key_local == local
        ):
            return self._anger_pilot_key_body
        _, view = self._anger_pinned_view(self.slider_position)
        if not isinstance(view, dict):
            return None
        key = self._anger_body_key_from_view(view, model)
        self._anger_pilot_key_model = model
        self._anger_pilot_key_local = local
        self._anger_pilot_key_body = key
        return key

    def _update_anger_pilot_hint(self) -> None:
        hint = getattr(self, "_anger_hint_label", None)
        if hint is None:
            return
        active = bool(getattr(self, "_anger_pilot_active", False))
        try:
            hint.configure(
                text=ANGER_PILOT_HINT_ACTIVE if active else ANGER_PILOT_HINT_LOCKED,
                fg=(T["accent"] if active else TEXT_DIM),
            )
        except Exception:
            pass
        self._update_anger_pilot_button()

    def _update_anger_pilot_button(self) -> None:
        """Show the bright azure pill ONLY while the snapshot is ACTIVE.

        The chart's own pill is always the muted/neutral porcelain style, so
        the default page doesn't look enabled.  While ACTIVE, this Tk Canvas
        overlays the drawn pill with the highlighted azure state.  Hiding the
        overlay returns to the muted base artwork.
        """
        canvas = getattr(self, "_anger_pilot_overlay", None)
        if canvas is None:
            return
        try:
            if not canvas.winfo_exists():
                return
            active = bool(getattr(self, "_anger_pilot_active", False))
            if not active:
                canvas.place_forget()
                return
            bg = getattr(self, "_anger_pilot_overlay_bg", None) or CARD_BG
            w = getattr(self, "_anger_pilot_overlay_w", 54)
            h = getattr(self, "_anger_pilot_overlay_h", 21)
            canvas.configure(bg=bg)
            canvas.delete("all")
            # Rounded capsule drawn as a thick round-capped line.
            r = max(1.0, h / 2.0)
            canvas.create_line(r, h / 2.0, w - r, h / 2.0, width=h,
                               fill="#2F7DF6", capstyle="round")
            canvas.create_line(r + 1.0, h / 2.0 - 1.0, w - r - 1.0, h / 2.0 - 1.0,
                               width=max(2, h - 4), fill="#4C9BFF", capstyle="round")
            canvas.create_text(w / 2.0, h / 2.0, text=anger_chart.PILOT_BUTTON_LABEL,
                               font=(self.font_cn, -10, "bold"), fill="#FFFFFF")
            x = int(round(getattr(self, "_anger_pilot_overlay_x", 0)))
            y = int(round(getattr(self, "_anger_pilot_overlay_y", 0)))
            canvas.place(x=x, y=y, width=w, height=h)
            canvas.lift()
        except Exception:
            pass

    def _on_anger_pilot_overlay_click(self, event=None):
        return self._on_anger_pilot_button(event)

    def _cancel_anger_pilot_feedback(self) -> None:
        job = getattr(self, "_anger_pilot_feedback_job", None)
        if job is not None:
            win = getattr(self, "win", None)
            if win is not None:
                try:
                    win.after_cancel(job)
                except Exception:
                    pass
        self._anger_pilot_feedback_job = None

    def _finish_anger_pilot_feedback(self) -> None:
        self._anger_pilot_feedback_job = None
        if self._closed:
            return
        # Retire the short visible acknowledgement; normal active/locked hint
        # returns with the current state.
        self._update_anger_pilot_hint()

    def _anger_pilot_feedback(self) -> None:
        """100 ms non-blocking acknowledgement; never sleep or block input."""
        self._cancel_anger_pilot_feedback()
        win = getattr(self, "win", None)
        if win is None:
            return
        try:
            hint = getattr(self, "_anger_hint_label", None)
            if hint is not None:
                hint.configure(text=ANGER_PILOT_HINT_FEEDBACK, fg=T["accent"])
            self._anger_pilot_feedback_job = win.after(
                ANGER_PILOT_FEEDBACK_MS, self._finish_anger_pilot_feedback
            )
        except Exception:
            self._anger_pilot_feedback_job = None

    def _anger_pilot_exit(self, *, refresh: bool = False, reset_position: bool = True) -> bool:
        """ACTIVE -> LOCKED: release the pinned snapshot and its worker.

        Non-blocking: ``invalidate`` only signals the old worker.  The slider
        returns to the 0.5 actual baseline.  With ``refresh=True`` the chart is
        immediately repainted from the current live model.
        """
        was = bool(getattr(self, "_anger_pilot_active", False))
        self._anger_pilot_active = False
        self._anger_pinned_model = None
        self._anger_pinned_inputs = None
        self._anger_pinned_context = None
        self._anger_pilot_key_local = None
        self._anger_pilot_key_model = None
        self._anger_pilot_key_body = None
        self._anger_after_double = False
        if was:
            if reset_position:
                self.slider_position = 0.5
            self._cancel_anger_longpress_timer()
            self._cancel_anger_longpress_animation()
            self._cancel_anger_jobs()
            self._anger_refresh_due = False
            self._anger_drag_active = False
            self._anger_drag_changed = False
            self._anger_drag_offset = 0.0
            self._anger_drag_last_y = None
            self._anger_drag_origin_y = None
            self._anger_press_origin = None
            self._anger_longpress_triggered = False
            self._anger_force_preview = False
            self._anger_shake_latched = False
            self._anger_shake_frame = 0
            label = getattr(self, "_anger_chart_label", None)
            if label is not None:
                try:
                    if label.winfo_exists():
                        label.place_configure(x=0, y=0)
                except Exception:
                    pass
        self._anger_preheat_invalidate()
        self._cancel_anger_pilot_feedback()
        self._update_anger_pilot_hint()
        if refresh and was and not self._closed:
            self._refresh_anger_dynamic()
        return was

    def _anger_pilot_activate(self) -> bool:
        """LOCKED -> ACTIVE: pin the current live model + local context."""
        if self._closed:
            return False
        if self._anger_pilot_active:
            return self._anger_pilot_recapture()
        if not self._anger_pilot_can_activate():
            return False
        status = self._status_now()
        model = status.get("model")
        if model is None:
            return False
        inputs = self._snapshot_pilot_inputs(model)
        ctx = self._freeze_pilot_inputs(inputs, model)
        self._cancel_anger_longpress_timer()
        self._cancel_anger_longpress_animation()
        self._anger_drag_active = False
        self._anger_drag_changed = False
        self._anger_drag_offset = 0.0
        self._anger_drag_last_y = None
        self._anger_drag_origin_y = None
        self._anger_press_origin = None
        self._anger_longpress_triggered = False
        self._anger_force_preview = False
        self._anger_pilot_active = True
        self._anger_pinned_model = model
        self._anger_pinned_inputs = inputs
        self._anger_pinned_context = ctx
        self._anger_pilot_key_local = None
        self._anger_pilot_key_model = None
        self._anger_pilot_key_body = None
        # Release any legacy/stale cache state, then start the pinned worker.
        self._anger_preheat_invalidate()
        self._anger_pilot_start_preheat()
        self._update_anger_pilot_hint()
        self._anger_pilot_feedback()
        # The first screen is already correct when the slider sits at the
        # centre and the chart shows this exact live model: skip the redraw.
        try:
            disp_pos = (
                float(self._anger_display_position)
                if self._anger_display_position is not None else None
            )
        except (TypeError, ValueError):
            disp_pos = None
        at_centre = abs(float(self.slider_position) - 0.5) <= 1e-12
        displayed_live = bool(
            at_centre
            and disp_pos is not None
            and abs(disp_pos - 0.5) <= 1e-9
            and self._anger_display_model is model
            and isinstance(self._anger_display_view, dict)
        )
        if not displayed_live:
            # Preserve the local knob position when activation happens after a
            # page switch/hide (the slider may still sit at an old preview
            # position).  Only an explicit re-click (recapture) / double-click
            # reset parks the knob back at the centre.
            self._refresh_anger_dynamic()
        return True

    def _anger_pilot_recapture(self) -> bool:
        """ACTIVE re-click: cancel the old worker and pin a fresh live snapshot."""
        if not self._anger_pilot_active:
            return self._anger_pilot_activate()
        if self._closed or self._effective_page() != "anger" or self._anger_chart_label is None:
            return False
        status = self._status_now()
        live_model = status.get("model")
        if live_model is None:
            # Nothing newer to pin: keep the current snapshot untouched.
            return False
        try:
            disp_pos = (
                float(self._anger_display_position)
                if self._anger_display_position is not None else None
            )
        except (TypeError, ValueError):
            disp_pos = None
        at_centre = abs(float(self.slider_position) - 0.5) <= 1e-12
        displayed_current = bool(
            at_centre
            and disp_pos is not None
            and abs(disp_pos - 0.5) <= 1e-9
            and self._anger_display_model is live_model
            and isinstance(self._anger_display_view, dict)
            and self._anger_pinned_context_matches_live(live_model)
        )
        # Cancel the old worker first (non-blocking) and park at the centre.
        self._anger_preheat_invalidate()
        self._cancel_anger_longpress_timer()
        self._cancel_anger_longpress_animation()
        self.slider_position = 0.5
        inputs = self._snapshot_pilot_inputs(live_model)
        self._anger_pinned_model = live_model
        self._anger_pinned_inputs = inputs
        self._anger_pinned_context = self._freeze_pilot_inputs(inputs, live_model)
        self._anger_pilot_key_local = None
        self._anger_pilot_key_model = None
        self._anger_pilot_key_body = None
        self._anger_after_double = False
        try:
            new_group = unit_models.unit_group_from_snapshot(live_model)
        except Exception:
            new_group = self._anger_unit_group
        if new_group != self._anger_unit_group or not self._rendered_ok:
            # The right-column unit art belongs to the previous model's
            # country: rebuild the page for the fresh live snapshot and lock
            # that new page again.
            self._anger_pilot_active = False
            self._anger_pinned_model = None
            self._anger_pinned_inputs = None
            self._anger_pinned_context = None
            self._anger_preheat_invalidate()
            self.slider_position = 0.5
            self._update_anger_pilot_hint()
            self._safe_render(status)
            return self._anger_pilot_activate()
        self._anger_pilot_start_preheat()
        self._update_anger_pilot_hint()
        self._anger_pilot_feedback()
        if not displayed_current:
            self._refresh_anger_dynamic()
        return True

    def _on_anger_pilot_button(self, event=None):
        """Bottom "调教AI" toggle: ON when LOCKED, OFF when ACTIVE."""
        if self._closed:
            return "break"
        if self._anger_pilot_active:
            # Explicit OFF: release the pinned snapshot/worker, unlock the
            # slider (LOCKED), centre it and repaint the current live data.
            # To take a newer snapshot the user simply clicks ON again.
            self._anger_pilot_exit(refresh=True)
        else:
            self._anger_pilot_activate()
        return "break"

    def _anger_preheat_cancel_refresh_job(self) -> None:
        job = getattr(self, "_anger_refresh_job", None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except Exception:
                pass
            self._anger_refresh_job = None
        self._anger_refresh_due = False

    def _anger_preheat_show_drag_frame(self) -> bool:
        """After exact drag state update, show nearest ready cached frame if valid."""
        if self._closed or not getattr(self, "_anger_drag_active", False):
            return False
        cache = getattr(self, "_anger_preheat", None)
        if cache is None or not cache.active or cache.ready_count <= 0:
            # A previously shown cached drag frame must never linger once the
            # cache has been invalidated/mismatched; replace it synchronously.
            if getattr(self, "_anger_display_from_cached_drag", False):
                return self._anger_preheat_drag_fallback()
            return False
        try:
            pos = float(self.slider_position)
        except (TypeError, ValueError):
            pos = float("nan")
        if not (pos <= anger_preheat.MAX_GRID_POSITION + 1e-9):
            # Upward / out-of-range drag keeps the old path.  It must still
            # replace a cached downward frame that was already on screen.
            if getattr(self, "_anger_display_from_cached_drag", False):
                return self._anger_preheat_drag_fallback()
            return False
        label = self._anger_chart_label
        if label is None:
            return False
        try:
            frame = cache.lookup_for_drag(self, self.slider_position)
        except Exception:
            self._anger_preheat_invalidate()
            if getattr(self, "_anger_display_from_cached_drag", False):
                return self._anger_preheat_drag_fallback()
            return False
        if frame is None:
            if getattr(self, "_anger_display_from_cached_drag", False):
                return self._anger_preheat_drag_fallback()
            return False
        applied = self._anger_preheat_apply_drag_frame(label, frame)
        if not applied and getattr(self, "_anger_display_from_cached_drag", False):
            return self._anger_preheat_drag_fallback()
        return applied

    def _anger_preheat_prepare_foreground(self) -> None:
        """Serialize a foreground render with any running preheat worker."""
        cache = getattr(self, "_anger_preheat", None)
        if cache is None:
            return
        try:
            cache.prepare_foreground_render()
        except Exception:
            try:
                cache.invalidate()
            except Exception:
                pass

    def _anger_preheat_drag_fallback(self) -> bool:
        """Immediately replace a cached drag frame with the exact current render.

        Used only when the drag was previously showing a cached frame and the
        next motion has no valid frame within the 1px half-cell bound (cache
        partial/invalidated/mismatch/apply failure).  The cached frame is
        replaced synchronously; no stale cached position survives a 40ms wait.
        """
        if self._closed or not getattr(self, "_anger_drag_active", False):
            return False
        self._anger_display_from_cached_drag = False
        self._anger_preheat_cancel_refresh_job()
        self._refresh_anger_dynamic()
        return True

    def _anger_preheat_apply_drag_frame(self, label, frame) -> bool:
        cache = getattr(self, "_anger_preheat", None)
        if cache is None or not cache.active or label is None or frame is None:
            return False
        photo = getattr(frame, "photo", None)
        frame_pos = float(getattr(frame, "pos", self.slider_position))
        if photo is None:
            self._anger_preheat_invalidate()
            return False
        exact = float(self.slider_position)
        old_photo = self._anger_chart_photo
        old_display = self._anger_display_position
        old_display_view = getattr(self, "_anger_display_view", None)
        old_cached_flag = bool(getattr(self, "_anger_display_from_cached_drag", False))
        already = (
            self._anger_chart_photo is photo
            and self._anger_display_position is not None
            and abs(float(self._anger_display_position) - frame_pos) <= 1e-12
        )
        if not already:
            try:
                label.configure(image=photo)
            except Exception as exc:
                try:
                    self._log(f"anger chart refresh failed: {exc}")
                except Exception:
                    pass
                self._rendered_ok = False
                self._anger_preheat_invalidate()
                return False
            # Install the in-memory reference only after Label.configure
            # succeeded; the exact numeric slider_position is never changed
            # permanently to the cached grid position.
            self._anger_chart_photo = photo
            self._anger_display_position = frame_pos
        try:
            self.slider_position = frame_pos
            self._apply_anger_view_text(frame.view)
        except Exception as exc:
            try:
                self._log(f"anger chart refresh failed: {exc}")
            except Exception:
                pass
            # Roll back the image/photo position and old text view together;
            # the pending old trailing job (or immediate drag fallback) then
            # repaints the exact frame.  Never leave new photo + old/mixed text.
            try:
                if old_photo is not None:
                    label.configure(image=old_photo)
                self._anger_chart_photo = old_photo
                self._anger_display_position = old_display
                self._anger_display_view = old_display_view
                self._anger_display_from_cached_drag = old_cached_flag
                if isinstance(old_display_view, dict) and old_display is not None:
                    self.slider_position = float(old_display)
                    try:
                        self._apply_anger_view_text(old_display_view)
                    except Exception:
                        pass
            except Exception:
                pass
            self._rendered_ok = False
            self._anger_preheat_invalidate()
            return False
        finally:
            self.slider_position = exact
        self._anger_display_view = frame.view
        self._anger_display_from_cached_drag = True
        if self._anger_pilot_active:
            self._anger_display_model = self._anger_pinned_model
        else:
            inputs = getattr(cache, "inputs", None)
            if isinstance(inputs, dict) and inputs.get("model") is not None:
                self._anger_display_model = inputs.get("model")
        cache.hits += 1
        # Cached paint covers this position: drop any pending 40ms trailing
        # redraw so it cannot repaint the whole frame behind the drag.
        self._anger_preheat_cancel_refresh_job()
        return True

    def _anger_apply_cached_exact(self, frame, view, status, model) -> bool:
        """Commit an exact grid frame through the same success tail as refresh."""
        label = self._anger_chart_label
        if label is None or frame is None or getattr(frame, "photo", None) is None:
            return False
        try:
            if not label.winfo_exists():
                return False
        except Exception:
            return False
        old_photo = self._anger_chart_photo
        old_display = self._anger_display_position
        old_display_view = getattr(self, "_anger_display_view", None)
        old_cached_flag = bool(getattr(self, "_anger_display_from_cached_drag", False))
        old_display_model = getattr(self, "_anger_display_model", None)
        exact = float(self.slider_position)
        try:
            label.configure(image=frame.photo)
        except Exception as exc:
            # K1: failed paint never applies the new copy/numbers or advances
            # keys; disable the cache and leave the old frame untouched.
            try:
                self._log(f"anger chart refresh failed: {exc}")
            except Exception:
                pass
            self._rendered_ok = False
            self._anger_preheat_invalidate()
            return False
        try:
            self._anger_chart_photo = frame.photo
            no_eligible = self._apply_anger_view(view)
            self._apply_anger_view_text(view, no_eligible)
            self._anger_display_position = float(self.slider_position)
            self._anger_display_view = view
            self._anger_display_from_cached_drag = False
            self._anger_display_model = model
            unit_group = unit_models.unit_group_from_snapshot(model)
            raw_key = self._anger_body_key_from_view(view, model)
            self._rendered_ok = True
            self._store_body_key_cache(model, status.get("error"), self._effective_page(), raw_key)
            if unit_group == self._anger_unit_group and self._rendered_page == self._effective_page():
                self._rendered_body_key = raw_key
                self._render_key = self._state_key_from_parts(
                    self._rendered_page,
                    self._rendered_body_key,
                    self._rendered_chrome_key,
                    model=model,
                    error=status.get("error"),
                )
        except Exception as exc:
            try:
                self._log(f"anger chart refresh failed: {exc}")
            except Exception:
                pass
            try:
                if old_photo is not None:
                    label.configure(image=old_photo)
                self._anger_chart_photo = old_photo
                self._anger_display_position = old_display
                self._anger_display_view = old_display_view
                self._anger_display_from_cached_drag = old_cached_flag
                self._anger_display_model = old_display_model
                if isinstance(old_display_view, dict) and old_display is not None:
                    self.slider_position = float(old_display)
                    try:
                        self._apply_anger_view_text(old_display_view)
                    except Exception:
                        pass
                self.slider_position = exact
            except Exception:
                pass
            self._rendered_ok = False
            self._anger_preheat_invalidate()
            return False
        cache = getattr(self, "_anger_preheat", None)
        if cache is not None:
            cache.commit_hits += 1
        return True

    def _anger_preheat_commit_final(self) -> bool:
        """Fast exact-grid release commit; False lets the old sync render run."""
        cache = getattr(self, "_anger_preheat", None)
        if cache is None or not cache.active:
            return False
        # Only an exact grid point can commit from the cache; avoid a
        # throwaway foreground view when the release is non-grid/upward.
        if anger_preheat.exact_grid_index(self.slider_position) is None:
            return False
        if not getattr(self, "_closed", False) and self._effective_page() != "anger":
            return False
        label = self._anger_chart_label
        if label is None:
            return False
        try:
            status = self._status_now()
            if self._anger_pilot_active:
                # Pinned: same model + same captured inputs as the worker.
                model, view = self._anger_pinned_view(self.slider_position)
            else:
                model = status.get("model")
                if model is None:
                    return False
                view = cm.anger_view(
                    model, self.counts, self.suppress_all, cascade_hook=self.cascade_hook,
                    pacify_mode=self.pacify_mode, pacified_tags=self.pacified_tags,
                    slider_position=self.slider_position, gentle_hint=self.anger_gentle_hint,
                    targeter_scope=self.targeter_scope,
                )
            if model is None or not isinstance(view, dict) or not view.get("available"):
                return False
            frame = cache.lookup_exact(self, self.slider_position, fresh_view=view)
        except Exception as exc:
            try:
                self._log(f"anger chart refresh failed: {exc}")
            except Exception:
                pass
            self._rendered_ok = False
            self._anger_preheat_invalidate()
            return False
        if frame is None:
            return False
        if not self._anger_apply_cached_exact(frame, view, status, model):
            return False
        # Release owns the exact final state now; no new preheat should start.
        return True

    # ------------------------------------------------- state signatures (OPT-06)
    def _status_now(self) -> dict:
        status = self.poller.status()
        return status if isinstance(status, dict) else {}

    def _effective_page(self) -> str:
        return self.page if self.page in PAGE_KEYS else "strength"

    @staticmethod
    def _error_key(error) -> object:
        if isinstance(error, dict):
            return (error.get("kind"), error.get("code"), error.get("status"))
        if error is None:
            return None
        return type(error).__name__

    def _placeholder_body_key(self, error) -> object:
        return ("placeholder", error is not None, self._error_key(error))

    def _header_right_text(self, model) -> str:
        if model is None:
            return "EU4 独立悬浮窗"
        game = model.get("game") or {}
        player = model.get("player") or {}
        source = model.get("source") or {}
        age = cm.fmt_age(source.get("refreshedAt"))
        return f"{game.get('date') or '—'} · {player.get('name') or player.get('tag') or '—'} · {age}"

    def _footer_status(self, model, error) -> tuple[str, str]:
        if model is None:
            return "", TEXT_DIM
        source = model.get("source") or {}
        if error is not None:
            return "服务重连中，显示上次结果…", TONES["warn"]
        if model.get("refreshing") is True:
            return "读取存档中…", TONES["warn"]
        if source.get("stale") is True:
            return "存档读取失败，重试中 · 显示上次结果", TONES["warn"]
        return f"更新于 {cm.fmt_clock(source.get('refreshedAt'))}", TEXT_DIM

    def _chrome_key_for(self, model, error) -> object:
        """Only the header/footer chrome: never part of the page body key."""
        if model is None:
            return ("no-model", error is not None)
        try:
            intent = model.get("intention") or {}
            source = model.get("source") or {}
            stale = bool(source.get("stale")) or error is not None
            status_text, status_tone = self._footer_status(model, error)
            return (
                "chrome",
                bool(intent.get("atWar") is True),
                bool(stale),
                self._header_right_text(model),
                status_text,
                status_tone,
            )
        except Exception:
            return ("chrome-error", type(model).__name__, repr(error))

    def _strength_body_key_from_dist(self, dist) -> object:
        list_items = dist.get("listItems") or dist.get("items") or []
        other_item = next((it for it in list_items if isinstance(it, dict) and it.get("isOther")), None)
        other_members = list(other_item.get("memberItems") or []) if other_item is not None else []
        expanded = bool(self._other_expanded and other_members)
        return ("strength", _canonical_key({"dist": dist, "expanded": expanded}))

    def _anger_body_key_from_view(self, view, model=None, *, degraded: bool = False) -> object:
        if not isinstance(view, dict) or not view.get("available"):
            return ("anger-unavailable", _canonical_key(view))
        no_eligible = self._anger_view_is_no_eligible(view)
        dd = self._anger_drawdown(view)
        locked = bool(dd.get("locked")) or str(dd.get("state") or "") == "no-intention"
        effective_gentle = bool(self.anger_gentle_hint) if (locked and not no_eligible) else False
        effective_slider = self._anger_slider_position(view)
        live_tags = {str(r.get("tag") or "") for r in (view.get("rows") or []) if isinstance(r, dict)}
        effective_pacified = tuple(sorted(self.pacified_tags & live_tags)) if self.pacified_tags else ()
        group = unit_models.unit_group_from_snapshot(model) if model is not None else self._anger_unit_group
        payload = {
            "view": view,
            "slider": effective_slider,
            "gentle": effective_gentle,
            "pacified": effective_pacified,
            "counts": [int(self.counts.get(kind, 0) or 0) for kind in cm.ARMS],
            "suppress": bool(self.suppress_all),
            "pacify": bool(self.pacify_mode),
            "targeterScope": cm.normalize_targeter_scope(self.targeter_scope),
            "unitGroup": group,
        }
        key = ("anger", _canonical_key(payload))
        # K1 option A: a page whose chart PhotoImage/Label could not be built
        # still shows the placeholder, but its rendered key is explicitly
        # marked degraded so it is never mistaken for a completed real chart.
        return ("anger-degraded", key) if degraded else key

    def _body_key_for(self, model, error, page) -> object:
        """Content signature of everything that decides the current page body."""
        if model is None:
            return self._placeholder_body_key(error)
        if page == "anger":
            view = cm.anger_view(
                model, self.counts, self.suppress_all, cascade_hook=self.cascade_hook,
                pacify_mode=self.pacify_mode, pacified_tags=self.pacified_tags,
                slider_position=self.slider_position, gentle_hint=self.anger_gentle_hint,
                targeter_scope=self.targeter_scope,
            )
            return self._anger_body_key_from_view(view, model)
        if page == "world":
            view = cm.world_strength_view(model, scope=self.world_scope)
            return ("world", _canonical_key(view))
        if page == "guide":
            return ("guide", _canonical_key(cm.guide_view(model)))
        dist = cm.strength_distribution(model, targeter_scope=self.targeter_scope)
        return self._strength_body_key_from_dist(dist)

    # ---------------------------------------------- OPT-06/K2 key cache helpers
    @staticmethod
    def _is_degraded_body_key(key) -> bool:
        return isinstance(key, tuple) and len(key) == 2 and key[0] == "anger-degraded"

    def _raw_body_key(self, body_key) -> object:
        return body_key[1] if self._is_degraded_body_key(body_key) else body_key

    def _body_key_matches(self, fresh_key, rendered_key) -> bool:
        """Compare a fresh raw page key with the last rendered key.

        A degraded anger key wraps the raw content key it degraded from: the
        40 ms tick treats that raw content as current (no hot retry loop while
        the placeholder is stable); show() explicitly retries degraded pages.
        """
        if fresh_key == rendered_key:
            return True
        if self._is_degraded_body_key(rendered_key):
            return fresh_key == rendered_key[1]
        return False

    def _body_key_local_state(self) -> object:
        """Every local input that can influence any page's derived body key."""
        counts = []
        for kind in cm.ARMS:
            try:
                counts.append(int(self.counts.get(kind, 0) or 0))
            except Exception:
                counts.append(("raw", repr(self.counts.get(kind))))
        try:
            slider = repr(float(self.slider_position))
        except Exception:
            slider = repr(self.slider_position)
        try:
            pacified = tuple(sorted(str(tag) for tag in self.pacified_tags))
        except Exception:
            pacified = repr(self.pacified_tags)
        return (
            self.page,
            tuple(counts),
            bool(self.suppress_all),
            slider,
            bool(self.anger_gentle_hint),
            bool(self.pacify_mode),
            pacified,
            cm.normalize_targeter_scope(self.targeter_scope),
            cm.normalize_world_scope(self.world_scope),
            bool(self._other_expanded),
            id(self.cascade_hook),
        )

    def _store_body_key_cache(self, model, error, page, raw_body_key) -> None:
        self._key_cache_valid = True
        # Strong reference to the exact published model object; a new equal
        # deepcopy is a different object => one recompute, never an id() hit.
        self._key_cache_model = model
        self._key_cache_page = page
        self._key_cache_local = self._body_key_local_state()
        self._key_cache_error = self._error_key(error)
        self._key_cache_body_key = raw_body_key

    def _seed_body_key_cache(self, model, error, page, body_key) -> None:
        self._store_body_key_cache(model, error, page, self._raw_body_key(body_key))

    def _cached_body_key_for(self, model, error, page) -> object:
        """Single-entry cache used by the 40 ms tick()/show() body comparison."""
        local = self._body_key_local_state()
        error_key = self._error_key(error)
        if (
            self._key_cache_valid
            and self._key_cache_model is model
            and self._key_cache_page == page
            and self._key_cache_local == local
            and self._key_cache_error == error_key
        ):
            self._body_key_cache_hits += 1
            return self._key_cache_body_key
        self._body_key_cache_misses += 1
        key = self._body_key_for(model, error, page)
        self._store_body_key_cache(model, error, page, key)
        return key

    def _state_key_from_parts(self, page, body_key, chrome_key, model=None, error=None) -> object:
        # O2: legacy diagnostic tuple (id(model) + old local/status fields +
        # page/body/chrome keys), used only by _state_key()/tests/diagnostics.
        # It is NOT the invalidation source of truth; the rendered state lives
        # in _rendered_ok/_rendered_page/_rendered_body_key/_rendered_chrome_key.
        err_key = self._error_key(error)
        source = (model or {}).get("source") or {}
        return (
            self.page,
            self.counts["infantry"],
            self.counts["cavalry"],
            self.counts["artillery"],
            self.suppress_all,
            round(float(self.slider_position), 6),
            bool(self.anger_gentle_hint),
            self.pacify_mode,
            tuple(sorted(self.pacified_tags)),
            self.world_scope,
            self.targeter_scope,
            id(model),
            bool((model or {}).get("refreshing")),
            bool(source.get("stale")),
            err_key,
            page,
            body_key,
            chrome_key,
        )

    def _state_key(self) -> object:
        """Legacy diagnostic key (kept compatible for existing callers/tests).

        tick()/show() no longer invalidate on this identity-bearing tuple; they
        compare the content signatures `_body_key_for` / `_chrome_key_for`
        through the authoritative `_rendered_*` record.  This method always
        recomputes (uncached) so diagnostics stay honest even if a test mutates
        a model dict in place.
        """
        status = self._status_now()
        model = status.get("model")
        error = status.get("error")
        page = self._effective_page()
        try:
            body_key = self._body_key_for(model, error, page)
        except Exception as exc:
            body_key = ("key-error", type(exc).__name__, repr(exc))
        try:
            chrome_key = self._chrome_key_for(model, error)
        except Exception as exc:
            chrome_key = ("chrome-error", type(exc).__name__, repr(exc))
        return self._state_key_from_parts(page, body_key, chrome_key, model=model, error=error)

    def _refresh_header_age(self, status: dict | None = None) -> None:
        # Age text advances with wall time; always read the latest model so a
        # lightweight tick (no full rebuild) never shows a stale age/date.
        label = self._age_label
        if label is None:
            return
        if status is None:
            status = self._status_now()
        model = status.get("model") if isinstance(status, dict) else None
        if model is None:
            model = self._age_model
        if model is None:
            return
        try:
            if not label.winfo_exists():
                return
            text = self._header_right_text(model)
            self._age_model = model
            if str(label.cget("text")) != text:
                label.configure(text=text)
        except Exception:
            pass

    def _update_chrome(self, status: dict | None = None) -> bool:
        """Update header/footer text + pills in place without touching the body."""
        if self._closed:
            return False
        if status is None:
            status = self._status_now()
        model = status.get("model")
        error = status.get("error")
        header = getattr(self, "_header_frame", None)
        left = getattr(self, "_header_left", None)
        label = getattr(self, "_age_label", None)
        if model is None or label is None or header is None or left is None:
            return False
        try:
            if not label.winfo_exists():
                return False
            source = model.get("source") or {}
            stale = bool(source.get("stale")) or error is not None
            at_war = (model.get("intention") or {}).get("atWar") is True
            structure_changed = (
                (self._war_pill is not None) != at_war
                or (self._stale_pill is not None) != stale
            )
            # K4: never destroy/recreate a pill (possibly the widget currently
            # under the pressed pointer) while a header drag is active.  Text
            # widgets are still updated in place below; the structural change
            # stays pending (rendered chrome key is not advanced), so the next
            # tick after release -- or the next show -- completes it.
            pending_structure = bool(getattr(self, "_window_drag_active", False)) and structure_changed
            if not pending_structure:
                # Only the optional pill canvases are ever created/destroyed,
                # and only when their visible state actually changes; the
                # brand tile, wordmark and date/age Label stay alive.  New
                # pills get the whole-header drag bindings/cursor as build.
                if not at_war and self._war_pill is not None:
                    try:
                        self._war_pill.destroy()
                    except Exception:
                        pass
                    self._war_pill = None
                if at_war and self._war_pill is None:
                    pill = self._pill_widget(
                        left, "战争中", T["warn"], T["warn_soft"], font=self.f_tiny_bold
                    )
                    if self._stale_pill is not None:
                        pill.pack(side="left", anchor="center", padx=(9, 0), before=self._stale_pill)
                    else:
                        pill.pack(side="left", anchor="center", padx=(9, 0))
                    self._bind_window_drag_tree(pill)
                    self._war_pill = pill
                if not stale and self._stale_pill is not None:
                    try:
                        self._stale_pill.destroy()
                    except Exception:
                        pass
                    self._stale_pill = None
                if stale and self._stale_pill is None:
                    pill = self._pill_widget(
                        left, "上次结果", T["accent"], ACCENT_SOFT, font=self.f_tiny_bold
                    )
                    pill.pack(side="left", anchor="center", padx=(6, 0))
                    self._bind_window_drag_tree(pill)
                    self._stale_pill = pill
            right_text = self._header_right_text(model)
            if str(label.cget("text")) != right_text:
                label.configure(text=right_text)
            self._age_model = model
            status_text, status_tone = self._footer_status(model, error)
            footer_label = getattr(self, "_footer_status_label", None)
            if footer_label is not None:
                try:
                    if not footer_label.winfo_exists():
                        footer_label = None
                except Exception:
                    footer_label = None
            if footer_label is not None:
                if str(footer_label.cget("text")) != status_text:
                    footer_label.configure(text=status_text)
                if str(footer_label.cget("fg")) != status_tone:
                    footer_label.configure(fg=status_tone)
            if pending_structure:
                # Keep the old rendered chrome key so every tick while the
                # drag lasts (and the first tick after release) sees chrome
                # dirty and retries the structural completion.  The text
                # widgets above are already current in place.
                return False
            self._rendered_chrome_key = self._chrome_key_for(model, error)
            # O2: legacy diagnostic mirror only.
            self._render_key = self._state_key_from_parts(
                self._rendered_page or self._effective_page(),
                self._rendered_body_key,
                self._rendered_chrome_key,
                model=model,
                error=error,
            )
            return True
        except Exception:
            return False

    def _label(self, parent, text: str, font, fg: str, bg: str = CARD_BG, **kw):
        options = dict(
            text=text,
            font=font,
            fg=fg,
            bg=bg,
            anchor="w",
            justify="left",
            padx=0,
            pady=0,
            bd=0,
            highlightthickness=0,
        )
        options.update(kw)
        return self.tk.Label(parent, **options)

    def _frame(self, parent, bg: str = CARD_BG, **kw):
        thickness = kw.pop("highlightthickness", 0)
        highlight = kw.pop("highlightbackground", None)
        options = dict(bg=bg, bd=0, highlightthickness=thickness)
        if highlight is not None:
            options["highlightbackground"] = highlight
        options.update(kw)
        return self.tk.Frame(parent, **options)

    def _round_rect(self, canvas, x1: float, y1: float, x2: float, y2: float, radius: float, *, fill: str,
                    outline: str | None = None, width: int = 1, tags: tuple[str, ...] | None = None):
        return canvas.create_polygon(
            _round_rect_points(x1, y1, x2, y2, radius),
            smooth=True,
            splinesteps=32,
            fill=fill,
            outline=outline or fill,
            width=width,
            tags=tags,
        )

    def _pill_widget(self, parent, text: str, fg: str, bg: str, *, parent_bg: str = CARD_BG, font=None):
        f = self._tkfont.Font(root=self.win, font=font or self.f_tiny_bold)
        width = int(f.measure(text)) + 18
        height = 23
        canvas = self.tk.Canvas(parent, width=width, height=height, bg=parent_bg, highlightthickness=0, bd=0, takefocus=0)
        self._round_rect(canvas, 0.5, 0.5, width - 0.5, height - 0.5, height / 2, fill=bg, outline=bg)
        canvas.create_text(width / 2, height / 2 - 1, text=text, font=font or self.f_tiny_bold, fill=fg)
        return canvas

    # ------------------------------------------- page 1/2 targeter scope
    def _targeter_scope_toggle_text(self) -> str:
        """Caption of the shared page-1/2 toggle (next action, page-3 style)."""
        scope = cm.normalize_targeter_scope(
            getattr(self, "targeter_scope", cm.TARGETER_SCOPE_ELIGIBLE)
        )
        return TARGETER_SCOPE_TOGGLE_TEXT.get(scope, TARGETER_SCOPE_TOGGLE_TEXT[cm.TARGETER_SCOPE_ELIGIBLE])

    def _targeter_scope_toggle_label(self, parent):
        """Small muted Tk Label switching page 1/2 between eligible and all.

        Visual language mirrors page 3's footer caption: Microsoft YaHei
        regular (``f_tiny``), theme muted grey, no fill/border/underline, a
        hand cursor only over the label itself.  It is a real Tk widget, so it
        stays visible and clickable in the empty eligible state and never
        overlaps the page-2 chart's own pointer targets.
        """
        label = self._label(
            parent,
            self._targeter_scope_toggle_text(),
            self.f_tiny,
            TEXT_MUTED,
            bg=CARD_BG,
            anchor="center",
            justify="center",
            padx=9,
            pady=1,
            cursor="hand2",
            takefocus=0,
        )
        label.bind("<Button-1>", self._on_targeter_scope_toggle)
        return label

    def _reset_targeter_preview(self) -> None:
        """Drop transient previews when the visible targeter set changes.

        Custom troop counts (user input) and the independent page-3
        ``world_scope`` are intentionally left untouched.
        """
        if getattr(self, "_anger_pilot_active", False):
            self._anger_pilot_exit(refresh=False)
        self._anger_preheat_invalidate()
        self.slider_position = 0.5
        self.suppress_all = False
        self.pacify_mode = False
        self.pacified_tags.clear()
        self.anger_gentle_hint = False
        self._other_expanded = False

    def _on_targeter_scope_toggle(self, _event=None):
        """Flip the shared page-1/2 targeter scope and re-render the page."""
        if self.page not in ("strength", "anger"):
            return "break"
        if getattr(self, "_anger_pilot_active", False):
            self._anger_pilot_exit(refresh=False)
        self._anger_preheat_invalidate()
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=True)
        current = cm.normalize_targeter_scope(
            getattr(self, "targeter_scope", cm.TARGETER_SCOPE_ELIGIBLE)
        )
        self.targeter_scope = (
            cm.TARGETER_SCOPE_ALL if current != cm.TARGETER_SCOPE_ALL else cm.TARGETER_SCOPE_ELIGIBLE
        )
        self._reset_targeter_preview()
        self._safe_render()
        return "break"

    @staticmethod
    def _anger_view_is_no_eligible(view) -> bool:
        """True for the available-but-empty eligible-scope page-2 view.

        ``no-eligible`` means the snapshot has potential targeters but none
        can currently coalition us, as opposed to ``no-intention`` (no
        targeters at all) or the ordinary all-zero baseline.
        """
        if not isinstance(view, dict):
            return False
        if str(view.get("emptyState") or "") == "no-eligible":
            return True
        if str(view.get("scopeState") or "") == "no-eligible":
            return True
        for key in ("drawdown", "slider"):
            sub = view.get(key)
            if isinstance(sub, dict) and str(sub.get("state") or "") == "no-eligible":
                return True
        try:
            all_count = int(view.get("allCount") or 0)
        except (TypeError, ValueError):
            all_count = 0
        return (
            str(view.get("targeterScope") or "").strip().lower() == cm.TARGETER_SCOPE_ELIGIBLE
            and not (view.get("rows") or [])
            and all_count > 0
        )

    def _divider(self, parent, pady=(0, 0), *, color: str = DIVIDER) -> None:
        line = self.tk.Frame(parent, bg=color, height=1, bd=0, highlightthickness=0)
        line.pack(fill="x", pady=pady)

    def _bind_wheel(self, widget, canvas) -> None:
        def on_wheel(event):
            try:
                delta = int(event.delta)
            except Exception:
                return "break"
            steps = -1 if delta > 0 else 1
            # Tk on Windows reports 120 per notch; smaller deltas scroll less.
            if abs(delta) >= 120:
                steps = int(-delta / 120)
            canvas.yview_scroll(steps, "units")
            return "break"

        widget.bind("<MouseWheel>", on_wheel)

    def _truncate(self, text: str, font, max_px: float) -> str:
        f = self._tkfont.Font(root=self.win, font=font)
        if f.measure(text) <= max_px:
            return text
        ell = "…"
        out = text
        while out and f.measure(out + ell) > max_px:
            out = out[:-1]
        return (out + ell) if out else ell

    # ----------------------------------------------------------------- pages
    def _clear(self) -> None:
        for child in self.content.winfo_children():
            child.destroy()

    def _build_header(self, model: dict | None, *, stale: bool) -> None:
        header = self._frame(self.content)
        header.pack(fill="x")
        self._header_frame = header
        self._war_pill = None
        self._stale_pill = None
        left = self._frame(header)
        left.pack(side="left", anchor="w")
        self._header_left = left
        # Little porcelain "orrery" brand tile before the wordmark.
        try:
            from PIL import ImageTk

            mark_photo = ImageTk.PhotoImage(brand_mark(27))
            self._photos.append(mark_photo)
            self.tk.Label(left, image=mark_photo, bg=CARD_BG, bd=0, highlightthickness=0).pack(
                side="left", anchor="center", padx=(0, 8)
            )
        except Exception:
            pass
        self._label(left, "包围网观察", self.f_title, TEXT_MAIN).pack(side="left", anchor="center")
        if model is not None:
            intent = model.get("intention") or {}
            if intent.get("atWar") is True:
                self._war_pill = self._pill_widget(
                    left, "战争中", T["warn"], T["warn_soft"], font=self.f_tiny_bold
                )
                self._war_pill.pack(side="left", anchor="center", padx=(9, 0))
            if stale:
                self._stale_pill = self._pill_widget(
                    left, "上次结果", T["accent"], ACCENT_SOFT, font=self.f_tiny_bold
                )
                self._stale_pill.pack(side="left", anchor="center", padx=(6, 0))
        right_text = self._header_right_text(model)
        age_label = self._label(header, right_text, self.f_small, TEXT_MUTED, anchor="e", justify="right")
        age_label.pack(side="right", anchor="center")
        if model is not None:
            self._age_label = age_label
            self._age_model = model
        else:
            self._age_label = None
            self._age_model = None
        # The whole header (brand tile, wordmark, status pills and date/age
        # line) is a drag handle.  Binding after construction covers every
        # rebuilt header on all four pages and the loading/error card too.
        self._bind_window_drag_tree(header)

    # ------------------------------------------------------- fault diagnostics
    def _style_diagnostics_button(self, *, hover: bool = False) -> None:
        canvas = getattr(self, "_diagnostics_button", None)
        if canvas is None:
            return
        try:
            if not canvas.winfo_exists():
                return
            if self._diagnostics_running:
                fill, outline, fg, cursor = ACCENT_SOFT, "#B9D0FB", ACCENT, ""
            elif hover:
                fill, outline, fg, cursor = "#EAF3FF", "#A9C4F7", ACCENT, "hand2"
            else:
                fill, outline, fg, cursor = "#F4F8FE", "#D5E4F7", TEXT_MUTED, "hand2"
            canvas.itemconfigure("diagnostics_bg", fill=fill, outline=outline)
            canvas.itemconfigure("diagnostics_text", text=("正在诊断…" if self._diagnostics_running else "故障诊断"), fill=fg)
            canvas.configure(cursor=cursor)
        except Exception:
            pass

    def _diagnostics_hover(self, entering: bool) -> None:
        if not self._diagnostics_running:
            self._style_diagnostics_button(hover=entering)

    def _build_diagnostics_button(self, parent):
        canvas = self.tk.Canvas(
            parent, width=88, height=22, bg=CARD_BG, highlightthickness=0, bd=0, takefocus=0
        )
        self._round_rect(
            canvas, 0.5, 0.5, 87.5, 21.5, 8,
            fill="#F4F8FE", outline="#D5E4F7", tags=("diagnostics_link", "diagnostics_bg"),
        )
        canvas.create_text(
            44, 10.5, text="故障诊断", font=self.f_tiny, fill=TEXT_MUTED,
            tags=("diagnostics_link", "diagnostics_text"),
        )
        canvas.tag_bind("diagnostics_link", "<Enter>", lambda _e: self._diagnostics_hover(True))
        canvas.tag_bind("diagnostics_link", "<Leave>", lambda _e: self._diagnostics_hover(False))
        canvas.tag_bind("diagnostics_link", "<Button-1>", self._on_diagnostics_click)
        self._diagnostics_button = canvas
        self._style_diagnostics_button(hover=False)
        return canvas

    def _build_diagnostics_strip(self) -> None:
        """Keep the diagnostics entry reachable before any snapshot exists."""
        strip = self.tk.Canvas(
            self.content, width=INNER_W, height=24, bg=CARD_BG, highlightthickness=0, bd=0, takefocus=0
        )
        strip.pack(fill="x", pady=(8, 0))
        button = self._build_diagnostics_button(strip)
        strip.create_window(INNER_W - 2, 12, anchor="e", window=button, width=88, height=22)

    def _on_diagnostics_click(self, _event=None):
        if self._closed or self._diagnostics_running:
            return "break"
        self._diagnostics_running = True
        self._diagnostics_notice = None
        self._diagnostics_notice_shown = False
        self._style_diagnostics_button(hover=False)
        log_dir = getattr(self.args, "log_dir", None)
        self._log("故障诊断：开始收集本地诊断包")

        def worker() -> None:
            try:
                from .diagnostics import create_bundle

                archive = create_bundle(log_dir=log_dir, redact=True)
                self._diagnostics_queue.put(("ok", str(archive)))
            except Exception as exc:
                try:
                    import traceback

                    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                except Exception:
                    detail = ""
                self._diagnostics_queue.put(("error", f"{type(exc).__name__}: {exc}", detail))

        threading.Thread(target=worker, name="eu4-coalition-diagnostics", daemon=True).start()
        return "break"

    def _drain_diagnostics_results(self) -> None:
        while True:
            try:
                result = self._diagnostics_queue.get_nowait()
            except queue.Empty:
                break
            self._diagnostics_running = False
            kind = result[0] if result else "error"
            if kind == "ok":
                archive = result[1]
                self._diagnostics_notice = ("ok", archive)
                self._diagnostics_notice_shown = False
                self._log(f"故障诊断包已生成：{archive}")
            else:
                error = result[1] if len(result) > 1 else "未知错误"
                detail = result[2] if len(result) > 2 else ""
                self._diagnostics_notice = ("error", error)
                self._diagnostics_notice_shown = False
                self._log(f"故障诊断失败：{error} | {detail}")
            self._style_diagnostics_button(hover=False)
            if self.visible:
                self._present_diagnostics_notice()

    def _present_diagnostics_notice(self) -> None:
        if self._closed or not self.visible:
            return
        notice = self._diagnostics_notice
        if notice is None or self._diagnostics_notice_shown:
            return
        kind, payload = notice
        self._diagnostics_notice_shown = True
        try:
            from tkinter import messagebox
        except Exception:
            return
        if kind == "ok":
            opened = False
            try:
                startfile = getattr(os, "startfile", None)
                if callable(startfile):
                    startfile(os.path.dirname(payload))
                    opened = True
            except Exception:
                opened = False
            message = (
                "诊断包已生成：\n\n"
                f"{payload}\n\n"
                "已包含日志、环境和路径摘要，默认已脱敏，不会上传网络。"
            )
            if opened:
                message += "\n\n已打开所在文件夹，把该 ZIP 发给开发者即可。"
            try:
                messagebox.showinfo("故障诊断", message, parent=self.win)
            except Exception:
                pass
        else:
            try:
                messagebox.showerror(
                    "故障诊断",
                    f"诊断包生成失败：\n\n{payload}\n\n详细信息已写入日志，可稍后重试。",
                    parent=self.win,
                )
            except Exception:
                pass

    def _build_tabs(self, model: dict) -> None:
        bar = self.tk.Canvas(self.content, width=INNER_W, height=34, bg=CARD_BG, highlightthickness=0, bd=0, takefocus=0)
        bar.pack(fill="x", pady=(10, 0))
        f_active = self._tkfont.Font(root=self.win, family=self.font_cn, size=-13, weight="bold")
        f_idle = self._tkfont.Font(root=self.win, family=self.font_cn, size=-13)
        track_fill = "#EEF4FE"
        track_edge = "#DEE9F9"
        tabs = []
        for key, label in PAGE_TABS:
            active = key == self.page
            font = f_active if active else f_idle
            tabs.append((key, label, active, font, float(font.measure(label)) + 26.0))
        total_w = sum(t[4] for t in tabs) + 4.0 * (len(tabs) + 1)
        h = 30.0
        y = 2.0
        # A soft pill-shaped glass rail groups the four tabs.
        self._round_rect(bar, 0.5, 1.0, total_w - 0.5, 33.0, 11, fill=track_fill, outline=track_edge, tags=("tab_track",))
        x = 4.0
        for key, label, active, font, tab_w in tabs:
            tag = f"tab_{key}"
            if active:
                # pale halo + saturated royal pill + crisp white label
                self._round_rect(bar, x - 1.0, y - 0.5, x + tab_w + 1.0, y + h + 0.5, 9, fill="#C4D6FF", outline="#C4D6FF", tags=(tag,))
                self._round_rect(bar, x + 0.5, y + 0.5, x + tab_w - 0.5, y + h - 0.5, 7, fill=ACCENT, tags=(tag,))
                bar.create_line(x + 12, y + 3.2, x + tab_w - 12, y + 3.2, fill="#7FA2FF", width=1, tags=(tag,))
                text_item = bar.create_text(x + tab_w / 2, y + h / 2 - 1, text=label, font=font, fill=T["on_accent"], tags=(tag,))
            else:
                bg_item = self._round_rect(
                    bar, x + 0.5, y + 0.5, x + tab_w - 0.5, y + h - 0.5, 7, fill=track_fill, outline=track_fill, tags=(tag,)
                )
                text_item = bar.create_text(x + tab_w / 2, y + h / 2 - 1, text=label, font=font, fill=TEXT_MUTED, tags=(tag,))
                bar.tag_bind(tag, "<Enter>", lambda _e, it=bg_item, ti=text_item: (
                    bar.itemconfigure(it, fill="#FFFFFF", outline="#C7D9F5"),
                    bar.itemconfigure(ti, fill=ACCENT),
                    bar.configure(cursor="hand2"),
                ))
                bar.tag_bind(tag, "<Leave>", lambda _e, it=bg_item, ti=text_item: (
                    bar.itemconfigure(it, fill=track_fill, outline=track_fill),
                    bar.itemconfigure(ti, fill=TEXT_MUTED),
                    bar.configure(cursor=""),
                ))
            bar.tag_bind(tag, "<Button-1>", lambda _e, page=key: self._select_page(page))
            x += tab_w + 4.0
        diagnostics_button = self._build_diagnostics_button(bar)
        bar.create_window(
            INNER_W - 2, 16, anchor="e", window=diagnostics_button, width=88, height=22
        )
        self._divider(self.content, pady=(4, 0))

    def _build_footer(self, model: dict | None, *, error: dict | None) -> None:
        self._divider(self.content, pady=(12, 0))
        footer = self._frame(self.content)
        footer.pack(fill="x", pady=(8, 0))
        self._label(
            footer,
            "F8 隐藏 · Ctrl+Alt+Q 退出 · 拖动页眉移动 · 点击标签切页",
            self.f_tiny,
            TEXT_DIM,
        ).pack(side="left")
        status_text, status_tone = self._footer_status(model, error)
        self._footer_status_label = self._label(
            footer, status_text, self.f_tiny, status_tone, anchor="e", justify="right"
        )
        self._footer_status_label.pack(side="right")

    # ------------------------------------------------------------------ render
    def _render(self, status: dict | None = None) -> None:
        if self._closed:
            return
        # A full render always shows live data; never keep a pinned snapshot.
        if getattr(self, "_anger_pilot_active", False):
            self._anger_pilot_exit(refresh=False, reset_position=False)
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=False)
        self._stop_ring_animation()
        self._clear()
        self._reset_dynamic_refs()
        self._photos = []
        if status is None:
            status = self._status_now()
        model = status.get("model")
        error = status.get("error")
        self._built_body_key = None
        if model is None:
            self._build_header(None, stale=False)
            self._build_diagnostics_strip()
            self._build_loading_or_error(error)
            self._build_footer(None, error=error)
            self._built_body_key = self._placeholder_body_key(error)
            self._finish_render(model, error)
            return
        source = model.get("source") or {}
        stale = bool(source.get("stale")) or error is not None
        self._build_header(model, stale=stale)
        self._build_tabs(model)
        body = self._frame(self.content)
        body.pack(fill="x", pady=(11, 0))
        page = self._effective_page()
        if page == "anger":
            self._build_anger(body, model)
        elif page == "world":
            self._build_world(body, model)
        elif page == "guide":
            self._build_guide(body, model)
        else:
            self._build_strength(body, model)
        self._build_footer(model, error=error)
        self._finish_render(model, error)

    def _finish_render(self, model, error) -> None:
        self.content.update_idletasks()
        required = int(self.content.winfo_reqheight())
        screen_h = int(self.root.winfo_screenheight())
        max_height = max(240, screen_h - 16)
        self._height = int(min(BORDER * 2 + PAD_Y * 2 + required, max_height))
        self.canvas.configure(width=WIDTH, height=self._height)
        self.canvas.delete("bg")
        self._round_rect(self.canvas, 0.5, 0.5, WIDTH - 0.5, self._height - 0.5, RADIUS + 1, fill=CARD_BORDER, outline=CARD_BORDER, tags=("bg",))
        self._round_rect(self.canvas, 1.5, 1.5, WIDTH - 1.5, self._height - 1.5, RADIUS, fill=CARD_BG, outline=CARD_BG, tags=("bg",))
        self.canvas.tag_lower("bg")
        self._place()
        if self.visible:
            self._apply_styles(show=True)
        page = self._effective_page()
        body_key = self._built_body_key
        chrome_key = self._chrome_key_for(model, error)
        self._rendered_page = page
        self._rendered_body_key = body_key
        self._rendered_chrome_key = chrome_key
        self._rendered_ok = True
        # K2: seed the one-entry raw-key cache for the page just rendered (the
        # raw key under a degraded marker is the normal content key).
        self._seed_body_key_cache(model, error, page, body_key)
        # O2: legacy diagnostic mirror only; invalidation uses the _rendered_*
        # fields above, never this identity-bearing tuple.
        self._render_key = self._state_key_from_parts(
            page, body_key, chrome_key, model=model, error=error
        )
        # P0-05: no automatic preheat here.  Only the explicit "调教AI"
        # button starts the pinned worker.

    def _build_loading_or_error(self, error: dict | None) -> None:
        body = self._frame(self.content)
        body.pack(fill="x", pady=(18, 4))
        if error is None:
            self._label(body, "正在读取包围网数据…", self.f_section, TEXT_MAIN).pack(anchor="w")
            self._label(
                body,
                "首次启动需要解码存档（约 8–10 秒），随后会自动刷新。\n读取完成后可在四个标签页查看兵力分布、愤怒值、世界排行与说明。",
                self.f_small,
                TEXT_MUTED,
                wraplength=INNER_W,
            ).pack(anchor="w", pady=(6, 0))
            return
        kind = error.get("kind")
        code = error.get("code") or ""
        if kind == "schema":
            message = "快照格式不兼容，请确认悬浮窗与包围网服务来自同一版本后重新启动。"
        elif kind == "server":
            if code == "NO_SAVE_FILES":
                message = "存档目录中没有找到 .eu4 文件，请确认游戏已保存过。"
            elif code == "SAVE_NOT_FOUND":
                message = "未找到 EU4 存档，请检查存档路径或 Documents 下的存档目录。"
            elif code == "SAVE_WRITING":
                message = "存档正在写入，悬浮窗会自动重试。"
            else:
                message = "包围网服务读取存档失败，悬浮窗会自动重试。"
        else:
            message = "无法连接包围网服务。悬浮窗会自动重试；也可以先运行 start-overlay.cmd 或等待服务启动。"
        self._label(body, "无法读取包围网数据", self.f_section, TONES["warn"]).pack(anchor="w")
        self._label(body, message, self.f_small, TEXT_MUTED, wraplength=INNER_W).pack(anchor="w", pady=(6, 0))
        self._label(
            body,
            "若长时间没有恢复：双击 stop-overlay.cmd 后再双击 start-overlay.cmd。",
            self.f_tiny,
            TEXT_DIM,
            wraplength=INNER_W,
        ).pack(anchor="w", pady=(6, 0))

    def _build_unavailable(self, body, title: str, message: str) -> None:
        panel = self._frame(body, bg=PANEL_BG, highlightthickness=1, highlightbackground=PANEL_BORDER)
        panel.pack(fill="x")
        inner = self._frame(panel, bg=PANEL_BG)
        inner.pack(fill="x", padx=18, pady=18)
        self._label(inner, title, self.f_section, TEXT_MAIN, bg=PANEL_BG).pack(anchor="w")
        self._label(inner, message, self.f_body, TEXT_MUTED, bg=PANEL_BG, wraplength=INNER_W - 38, justify="left").pack(
            anchor="w", pady=(8, 0)
        )

    def _photo_label(self, image, parent, *, width: int, height: int, bg: str = CARD_BG):
        try:
            from PIL import ImageTk

            photo = ImageTk.PhotoImage(image)
            label = self.tk.Label(parent, image=photo, bg=bg, bd=0, highlightthickness=0)
            return label, photo
        except Exception as exc:
            self._log(f"chart image unavailable: {exc}")
            label = self._label(parent, "图表渲染不可用", self.f_small, TEXT_DIM, bg=bg, width=1)
            return label, None

    # ---------------------------------------------------------- page-1 row flags
    def _row_flag_photo(self, tag: str, variant: str = "normal"):
        """Return the persistent PhotoImage for one row's 22px flag tile.

        ``tag="__other__"`` returns the neutral aggregate placeholder tile and
        never a country flag.  All other tags go through
        ``strength_flags.badge_tile``; missing/invalid assets return ``None`` so
        the caller draws a small fallback block in the same slot.  The cache is
        instance-local because PhotoImage objects belong to this card's Tk
        interpreter and must outlive every individual Tk Label.
        """
        raw = str(tag or "").strip().upper()
        is_other = raw == "__OTHER__"
        mode = "other" if is_other else ("member" if str(variant or "").strip().lower() == "member" else "normal")
        cache_key = ("__other__" if is_other else raw, mode)
        photo = self._flag_photos.get(cache_key)
        if photo is not None:
            return photo
        try:
            image = strength_flags.other_tile() if is_other else strength_flags.badge_tile(raw, mode)
            if image is None:
                return None
            from PIL import ImageTk

            photo = ImageTk.PhotoImage(image)
        except Exception as exc:
            try:
                self._log(f"row flag badge unavailable: {exc}")
            except Exception:
                pass
            return None
        self._flag_photos[cache_key] = photo
        return photo

    def _row_flag_badge(self, parent, *, bg: str, photo, fallback_color: str, x: int):
        """Build the fixed 22px leading badge: image Label, or a safe fallback block."""
        if photo is not None:
            label = self.tk.Label(
                parent,
                image=photo,
                bg=bg,
                bd=0,
                highlightthickness=0,
                takefocus=0,
                padx=0,
                pady=0,
            )
            label.place(x=x, rely=0.5, anchor="w")
            return label
        # Missing asset or PhotoImage failure: keep the exact same 22px slot
        # and draw a small neutral / sector-colour block inside it.  The
        # surrounding rail (mark) is still the full-size colour cue.
        canvas = self.tk.Canvas(
            parent,
            width=strength_flags.TILE,
            height=strength_flags.TILE,
            bg=bg,
            highlightthickness=0,
            bd=0,
            takefocus=0,
        )
        canvas.create_rectangle(4, 4, 17, 17, fill=fallback_color, outline=fallback_color)
        canvas.place(x=x, rely=0.5, anchor="w")
        return canvas

    # ------------------------------------------------- 3-D ring animation / drag
    def _stop_ring_animation(self) -> None:
        self._ring_pending_draw = False
        self._ring_gen = int(getattr(self, "_ring_gen", 0)) + 1
        after_id = getattr(self, "_ring_after_id", None)
        self._ring_after_id = None
        if after_id is not None:
            try:
                self.win.after_cancel(after_id)
            except Exception:
                pass

    def _schedule_ring(self, delay_ms: float = 33.0) -> None:
        if self._closed or not self.visible or self.page != "strength":
            return
        if self._ring_canvas is None or self._ring_after_id is not None:
            return
        gen = self._ring_gen
        try:
            self._ring_after_id = self.win.after(
                max(1, int(round(delay_ms))), lambda: self._ring_tick(gen)
            )
        except Exception:
            self._ring_after_id = None

    def _ring_tick(self, gen: int) -> None:
        self._ring_after_id = None
        if gen != self._ring_gen or self._closed or not self.visible or self.page != "strength":
            return
        canvas = self._ring_canvas
        if canvas is None:
            return
        try:
            if not canvas.winfo_exists():
                return
        except Exception:
            return
        started = time.perf_counter()
        changed = self._ring_orbit.tick(time.monotonic())
        pending = bool(self._ring_pending_draw)
        if changed or pending:
            # OPT-12: one redraw for the latest pose/hover queued since the
            # previous frame; OrbitState.tick() above still advances inertia.
            self._ring_pending_draw = False
            self._ring_redraw()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        # Aim for a ~30 fps cadence including the render time itself.
        self._schedule_ring(max(4.0, 33.0 - elapsed_ms))

    def _ring_redraw(self) -> None:
        canvas = self._ring_canvas
        if canvas is None or self._ring_dist is None or self._ring_size <= 0:
            return
        try:
            frame = ring3d.render_ring(
                self._ring_dist,
                size=self._ring_size,
                yaw=math.degrees(self._ring_orbit.yaw),
                elev=math.degrees(self._ring_orbit.elev),
                theme=T,
                hover=self._ring_hover,
            )
            from PIL import ImageTk

            photo = ImageTk.PhotoImage(frame)
            self._ring_photo = photo
            if self._ring_image_item is not None:
                canvas.itemconfigure(self._ring_image_item, image=photo)
        except Exception as exc:
            try:
                self._log(f"3d ring frame failed: {exc}")
            except Exception:
                pass

    def _ring_pick_key(self, x: float, y: float) -> str | None:
        dist = self._ring_dist
        if dist is None:
            return None
        try:
            idx = ring3d.pick_ring(
                dist,
                x,
                y,
                size=self._ring_size,
                yaw=math.degrees(self._ring_orbit.yaw),
                elev=math.degrees(self._ring_orbit.elev),
                theme=T,
            )
        except Exception:
            return None
        if idx is None:
            return None
        slices = [s for s in (dist.get("slices") or []) if (s.get("value") or 0) > 0]
        if 0 <= idx < len(slices):
            sl = slices[idx]
            if sl.get("isOther"):
                # Hovering the aggregated gray slice highlights the matching
                # gray "其他 N 国" row at the bottom of the list.
                return "__other__"
            return str(sl.get("key") or sl.get("label") or "")
        return None

    def _ring_apply_hover(self, key: str | None) -> None:
        for tag, parts in self._ring_rows.items():
            bg = ACCENT_SOFT if tag == key else CARD_BG
            try:
                parts["frame"].configure(bg=bg)
                parts["mark"].configure(bg=bg)
                for lbl in parts["labels"]:
                    lbl.configure(bg=bg)
                for extra in parts.get("extra_bg", ()):
                    extra.configure(bg=bg)
            except Exception:
                pass

    def _draw_other_arrow(self, canvas, expanded: bool) -> None:
        """Small neutral toggle chip drawn on the Other row (▸ collapsed, ▾ expanded)."""
        canvas.delete("all")
        canvas.create_oval(1, 1, 17, 17, fill=T["neutral_soft"], outline=T["border_soft"])
        if expanded:
            pts = (5.5, 7.0, 12.5, 7.0, 9.0, 12.0)
        else:
            pts = (7.0, 5.0, 12.0, 9.0, 7.0, 13.0)
        canvas.create_polygon(*pts, fill=T["muted"], outline=T["muted"])

    def _on_other_toggle(self, _event=None):
        """Click anywhere on the gray Other row: expand / collapse its countries."""
        if self.page != "strength":
            return "break"
        self._other_expanded = not bool(getattr(self, "_other_expanded", False))
        self._safe_render()
        return "break"

    @property
    def _other_build_pending(self) -> bool:
        """Read-only diagnostic: True while a scheduled Other-row chunk job exists."""
        return getattr(self, "_other_build_job", None) is not None

    def _ring_set_hover(self, key: str | None, *, immediate: bool = False) -> None:
        if key == self._ring_hover:
            return
        self._ring_hover = key
        self._ring_apply_hover(key)
        if self._ring_after_id is None:
            # Idle/static card (or no animation chain yet): keep the old
            # immediate hover feedback and establish the single auto chain.
            immediate = True
        if immediate:
            self._ring_pending_draw = False
            self._ring_redraw()
            if self._ring_after_id is None:
                self._schedule_ring(33.0)
        else:
            # An auto chain is already in flight: paint the latest hover once
            # on its next tick instead of redrawing per pointer-move event.
            self._ring_pending_draw = True

    def _on_ring_press(self, event):
        canvas = self._ring_canvas
        if canvas is None:
            return "break"
        now = time.monotonic()
        last_t, last_xy = self._ring_last_press, self._ring_last_press_xy
        if now - last_t < 0.42 and abs(event.x - last_xy[0]) < 7 and abs(event.y - last_xy[1]) < 7:
            # Double click: glide back to the hero pose (nearest full turn).
            self._ring_last_press = 0.0
            self._ring_orbit.cancel_drag()
            self._ring_hover = None
            self._ring_apply_hover(None)
            self._ring_pending_draw = False
            self._ring_orbit.reset(now, animate=True)
            try:
                canvas.configure(cursor="hand2")
            except Exception:
                pass
            if self._ring_after_id is None:
                self._schedule_ring(1.0)
            return "break"
        self._ring_last_press = now
        self._ring_last_press_xy = (float(event.x), float(event.y))
        self._ring_drag_moved = False
        self._ring_orbit.begin_drag(event.x, event.y, now)
        # While dragging the hover pop-out is cleared; the ring stays paused.
        if self._ring_hover is not None:
            self._ring_hover = None
            self._ring_apply_hover(None)
            self._ring_pending_draw = False
            self._ring_redraw()
        try:
            canvas.configure(cursor="fleur")
        except Exception:
            pass
        return "break"

    def _on_ring_drag(self, event):
        if self._ring_canvas is None or not self._ring_orbit.dragging:
            return "break"
        now = time.monotonic()
        self._ring_orbit.drag(event.x, event.y, now)
        if self._ring_orbit.dragged or self._ring_drag_moved:
            self._ring_drag_moved = True
            self._ring_pending_draw = True
            # Only establish the single auto chain if none is in flight; every
            # drag event still updates OrbitState's pose/speed exactly as before.
            if self._ring_after_id is None:
                self._schedule_ring(1.0)
        return "break"

    def _on_ring_release(self, event):
        canvas = self._ring_canvas
        if canvas is None or not self._ring_orbit.dragging:
            return "break"
        now = time.monotonic()
        moved = bool(self._ring_orbit.dragged or self._ring_drag_moved)
        self._ring_orbit.end_drag(now)
        try:
            canvas.configure(cursor="hand2")
        except Exception:
            pass
        if not moved:
            # A plain click just acknowledges the ring; inertia is not started.
            self._ring_orbit.poke(now)
        key = self._ring_pick_key(event.x, event.y)
        self._ring_orbit.set_hover(key is not None, now)
        self._ring_set_hover(key, immediate=True)
        if self._ring_pending_draw:
            # Final release frame: draw once with the release pose + hover.
            self._ring_pending_draw = False
            self._ring_redraw()
        if self._ring_after_id is None:
            self._schedule_ring(1.0)
        return "break"

    def _on_ring_motion(self, event):
        if self._ring_canvas is None or self._ring_orbit.dragging:
            return "break"
        now = time.monotonic()
        key = self._ring_pick_key(event.x, event.y)
        self._ring_orbit.set_hover(key is not None, now)
        self._ring_set_hover(key)
        return "break"

    def _on_ring_leave(self, _event=None):
        if self._ring_canvas is None or self._ring_orbit.dragging:
            return "break"
        now = time.monotonic()
        self._ring_orbit.set_hover(False, now)
        self._ring_set_hover(None)
        return "break"

    # -------------------------------------------------------- page 1: strength
    def _build_strength(self, body, model: dict) -> None:
        dist = cm.strength_distribution(model, targeter_scope=self.targeter_scope)
        items = dist["items"]
        list_items = dist.get("listItems") or items
        scope = str(dist.get("scope") or self.targeter_scope).strip().lower()
        all_count = int(dist.get("allCount") or 0)
        # Eligible scope with targeters present but none able to coalition us:
        # an empty *filtered* view, not a missing-runtime/missing-value view.
        no_eligible = scope == cm.TARGETER_SCOPE_ELIGIBLE and all_count > 0 and not items
        other_item = next((it for it in list_items if it.get("isOther")), None)
        other_members = list(other_item.get("memberItems") or []) if other_item is not None else []
        if not other_members:
            self._other_expanded = False
        expanded = bool(self._other_expanded and other_members)
        member_rows = other_members if expanded else []
        self._built_body_key = self._strength_body_key_from_dist(dist)
        wrap = self._frame(body)
        wrap.pack(fill="x")
        head = self._frame(wrap)
        head.pack(fill="x")
        self._label(head, "潜在包围网国家 · 兵力值 S（X）", self.f_section, TEXT_MAIN).pack(side="left")
        if no_eligible:
            caption = "共 0 国"
        elif not dist["runtime"]:
            caption = f"共 {dist['countryCount']} 国 · 等待游戏运行时，兵力值待确认"
        elif dist["hasValues"]:
            caption = f"共 {dist['countryCount']} 国"
        else:
            caption = f"共 {dist['countryCount']} 国 · 暂未取到兵力值"
        self._label(head, caption, self.f_tiny, TEXT_MUTED).pack(side="right", anchor="e")

        row = self._frame(wrap)
        row.pack(fill="x", pady=(10, 0))

        # ---- left: interactive 3-D crystal-crown ring + interaction hint
        left_w = 290
        ring_h = left_w
        left = self._frame(row, width=left_w, height=STRENGTH_SIDE_H)
        left.pack(side="left", anchor="n")
        left.pack_propagate(False)
        self._ring_dist = dist
        self._ring_size = left_w
        self._ring_hover = None
        ring_canvas = self.tk.Canvas(
            left, width=left_w, height=ring_h, bg=CARD_BG, highlightthickness=0, bd=0,
            cursor="hand2", takefocus=0,
        )
        ring_canvas.pack(anchor="w")
        self._ring_canvas = ring_canvas
        try:
            from PIL import ImageTk

            first_frame = ring3d.render_ring(
                dist,
                size=left_w,
                yaw=math.degrees(self._ring_orbit.yaw),
                elev=math.degrees(self._ring_orbit.elev),
                theme=T,
                hover=self._ring_hover,
            )
            self._ring_photo = ImageTk.PhotoImage(first_frame)
            self._ring_image_item = ring_canvas.create_image(0, 0, anchor="nw", image=self._ring_photo)
            has_slices = any((s.get("value") or 0) > 0 for s in (dist.get("slices") or []))
            overlay = ring_center_overlay(
                int(dist.get("countryCount") or 0),
                has_slices,
                left_w,
                T["accent"],
                "#6B4BE0",
                T["text"],
                T["text2"],
                T["dim"],
                T["surface"],
            )
            self._ring_overlay_photo = ImageTk.PhotoImage(overlay)
            ring_canvas.create_image(0, 0, anchor="nw", image=self._ring_overlay_photo, tags=("ring_center",))
        except Exception as exc:
            self._log(f"3d ring unavailable: {exc}")
            ring_canvas.create_text(
                left_w / 2, ring_h / 2, text="3D 星环暂不可用", font=self.f_small, fill=TEXT_DIM
            )
        ring_canvas.bind("<ButtonPress-1>", self._on_ring_press)
        ring_canvas.bind("<B1-Motion>", self._on_ring_drag)
        ring_canvas.bind("<ButtonRelease-1>", self._on_ring_release)
        ring_canvas.bind("<Motion>", self._on_ring_motion)
        ring_canvas.bind("<Leave>", self._on_ring_leave)
        if self.visible:
            self._schedule_ring(33)
        # Keep the old legend row under the ring as an empty 16px slot for
        # future copy, so the interaction hint stays where it was.
        legend_slot = self._frame(left, height=16)
        legend_slot.pack(fill="x")
        legend_slot.pack_propagate(False)
        self._label(
            left, "拖动旋转 · 上下拖动俯仰 · 双击复位 · 悬停高亮", self.f_tiny, TEXT_DIM
        ).pack(anchor="center", pady=(4, 0))
        # Shared page-1/2 targeter-scope toggle: centered under the ring hint,
        # matching the ring-column centre (window x~168).  Built before the
        # empty-list early return so it stays visible and clickable when the
        # default eligible scope has zero countries.
        self._strength_scope_label = self._targeter_scope_toggle_label(left)
        self._strength_scope_label.pack(anchor="center", pady=(2, 0))

        # ---- right: detailed country list (top 10 + one Other row)
        # Collapsed: at most 11 rows fit without scrolling (tight 26px pitch).
        # Expanded: the gray Other row reveals its hidden countries underneath
        # in the same canvas; a scrollbar + mouse wheel scroll the inner list.
        list_count = len(list_items)
        total_rows = list_count + len(member_rows)
        row_h = 26 if total_rows >= 10 else 30
        row_step = row_h + 1  # row + 1px divider
        overflow = total_rows * row_step > 306
        gap = 14
        right_w = INNER_W - left_w - gap
        status_legend_h = 16
        status_legend_gap = 8
        list_viewport_h = min(total_rows * row_step, 306) if items else 120
        right_h = max(STRENGTH_SIDE_H, 25 + list_viewport_h + status_legend_gap + status_legend_h)
        right = self._frame(row, width=right_w, height=right_h)
        right.pack(side="left", anchor="n", padx=(gap, 0))
        right.pack_propagate(False)
        list_w = right_w - (9 if overflow else 0)
        # 22px flag-slot row anatomy:
        #   [4x16 sector rail][gap 3][22x22 flag tile][gap 4][name ... value pct]
        # The rail keeps the static colour linkage to the ring slice; the flag
        # tile is the leading identity mark.  Member rows are indented further.
        rail_x = 2
        rail_w = 4
        rail_h = 16
        badge_x = 9
        name_x = 35
        member_rail_x = 14
        member_badge_x = 22
        member_name_x = 48
        value_right = list_w - (60 if not overflow else 56)
        pct_right = list_w - 2
        # Explicit value-column budget (58/56px, covers 7-digit comma values at
        # the Bahnschrift -12 face) + a 6px gap.  This replaces the old opaque
        # ``- 82 - (name_x - swatch_x)`` shortcut; 151px (collapsed, list_w=310)
        # / 148px (with 8px scrollbar, list_w=301) still fits every fixture
        # name including "黑塞哥维那（HRZ）" (110px) and "波兰立陶宛联邦（POL）" (133px).
        value_col_w = 58 if not overflow else 56
        col_gap = 6
        name_max = max(60, value_right - value_col_w - col_gap - name_x)
        member_name_max = max(60, value_right - value_col_w - col_gap - member_name_x)

        header = self._frame(right, width=right_w, height=24)
        header.pack(fill="x")
        header.pack_propagate(False)
        self._label(header, "国家", self.f_tiny, TEXT_DIM).place(x=name_x, rely=0.5, anchor="w")
        self._label(header, "兵力值", self.f_tiny, TEXT_DIM).place(x=value_right, rely=0.5, anchor="e")
        self._label(header, "占比", self.f_tiny, TEXT_DIM).place(x=pct_right, rely=0.5, anchor="e")
        self.tk.Frame(right, bg=DIVIDER, height=1, bd=0, highlightthickness=0).pack(fill="x")

        if not items:
            empty = self._frame(right, height=120)
            empty.pack(fill="x", pady=(28, 0))
            if no_eligible:
                self._label(empty, NO_ELIGIBLE_STRENGTH_TEXT, self.f_body, TEXT_MUTED).pack(anchor="center")
                self._label(
                    empty,
                    f"偏好我国为目标的 {all_count} 国暂不满足可包围条件，可切换查看全部",
                    self.f_tiny,
                    TEXT_DIM,
                    anchor="center",
                    justify="center",
                    wraplength=right_w - 24,
                ).pack(anchor="center", pady=(4, 0))
            else:
                self._label(empty, "暂无可分析的潜在包围网国家", self.f_body, TEXT_MUTED).pack(anchor="center")
            self._build_strength_status_legend(right)
            return

        # The list gets its own fixed-height viewport, so the status legend can
        # sit directly beneath the visible rows (and outside the scrollbar).
        list_area = self._frame(right, width=right_w, height=list_viewport_h)
        list_area.pack(fill="x")
        list_area.pack_propagate(False)
        canvas = self.tk.Canvas(
            list_area, bg=CARD_BG, highlightthickness=0, bd=0, takefocus=0, width=list_w, height=list_viewport_h
        )
        canvas.pack(side="left", fill="both", expand=True)
        inner = self._frame(canvas)
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw", width=list_w)
        canvas.configure(scrollregion=(0, 0, list_w, max(1, total_rows * row_step)))
        if overflow:
            canvas.configure(yscrollincrement=row_step)

        planned_scroll_h = max(1, total_rows * row_step)

        def on_inner_cfg(_event, _planned_h=planned_scroll_h):
            # OPT-13: start with the complete planned scroll height and only
            # ever grow it as chunks append; never shrink/reset the yview while
            # a partial member list is being populated.
            bbox = canvas.bbox("all")
            try:
                bbox_bottom = int(bbox[3]) if bbox else 0
            except Exception:
                bbox_bottom = 0
            canvas.configure(
                scrollregion=(0, 0, list_w, max(int(_planned_h), bbox_bottom))
            )

        inner.bind("<Configure>", on_inner_cfg)
        for idx, item in enumerate(list_items):
            # The 4x16 rail matches this country's donut slice; the leading
            # 22px badge is the real flag (normal saturated enamel) and the
            # text colour = at war (yellow) > joined (red) > otherwise ink.
            # The aggregated Other row is deliberately always neutral gray,
            # regardless of whether any grouped member is at war or joined:
            # neutral rail + neutral placeholder tile, never a country flag.
            is_other = bool(item.get("isOther"))
            swatch_color = (T["neutral"] if is_other else item.get("color")) or T["muted"]
            status_key = item.get("statusKey")
            if is_other:
                name_color = T["muted"]
            elif status_key == "atwar":
                name_color = T["warn"]
            elif item.get("isMember") or status_key == "joined":
                name_color = T["bad"]
            else:
                name_color = T["text"]
            row_bg = CARD_BG
            rowf = self._frame(inner, bg=row_bg, width=list_w, height=row_h)
            rowf.pack(fill="x")
            rowf.pack_propagate(False)
            name_font = (self.font_cn, -12, "bold")
            shown = self._truncate(item["label"], name_font, name_max)
            # Keep ``mark`` as the leading Canvas: it is now a narrow sector
            # colour rail (rather than a 10x10 square) so hover, Other clicks
            # and the existing rectangle-colour contract all keep working.
            mark = self.tk.Canvas(
                rowf, width=rail_w, height=rail_h, bg=row_bg, highlightthickness=0, bd=0, takefocus=0
            )
            mark.create_rectangle(0, 0, rail_w - 1, rail_h - 1, fill=swatch_color, outline=swatch_color)
            mark.place(x=rail_x, rely=0.5, anchor="w")
            if is_other:
                badge_photo = self._row_flag_photo("__other__", "other")
                badge_fallback = T["neutral"]
            else:
                badge_photo = self._row_flag_photo(item.get("tag") or "", "normal")
                badge_fallback = swatch_color
            badge = self._row_flag_badge(
                rowf, bg=row_bg, photo=badge_photo, fallback_color=badge_fallback, x=badge_x
            )
            name_lbl = self._label(rowf, shown, name_font, name_color, bg=row_bg)
            name_lbl.place(x=name_x, rely=0.5, anchor="w")
            value_txt = cm.fmt_int(item["value"]) if item["value"] is not None else "—"
            if item["value"] is None:
                value_color = TEXT_DIM
            elif is_other:
                value_color = T["muted"]
            else:
                value_color = TEXT_MAIN
            pct_txt = cm.fmt_pct(item["pct"]) if item["pct"] is not None else "—"
            value_lbl = self._label(rowf, value_txt, self.f_num_small, value_color, bg=row_bg)
            value_lbl.place(x=value_right, rely=0.5, anchor="e")
            pct_lbl = self._label(rowf, pct_txt, self.f_num_small, TEXT_MUTED, bg=row_bg)
            pct_lbl.place(x=pct_right, rely=0.5, anchor="e")
            row_parts = {
                "frame": rowf,
                "mark": mark,
                "badge": badge,
                "labels": (name_lbl, value_lbl, pct_lbl),
            }
            wheel_widgets = [rowf, mark, badge, name_lbl, value_lbl, pct_lbl]
            if is_other:
                # Make the whole Other row a clickable disclosure control:
                # rail + neutral placeholder + name + "展开/收起" hint + hand
                # cursor + chevron chip (the placeholder is not a country flag).
                hint_txt = "收起" if expanded else "展开"
                hint_lbl = self._label(rowf, hint_txt, self.f_tiny_bold, T["accent"], bg=row_bg, cursor="hand2")
                shown_w = self._tkfont.Font(root=self.win, font=name_font).measure(shown)
                hint_x = name_x + min(shown_w, name_max) + 8
                hint_lbl.place(x=hint_x, rely=0.5, anchor="w")
                hint_w = self._tkfont.Font(root=self.win, font=self.f_tiny_bold).measure(hint_txt)
                arrow = self.tk.Canvas(
                    rowf, width=18, height=18, bg=row_bg, highlightthickness=0, bd=0, takefocus=0, cursor="hand2"
                )
                arrow.place(x=hint_x + hint_w + 3, rely=0.5, anchor="w")
                self._draw_other_arrow(arrow, expanded)
                row_parts["hint"] = hint_lbl
                row_parts["arrow"] = arrow
                row_parts["extra_bg"] = (badge, hint_lbl, arrow)
                wheel_widgets.extend((hint_lbl, arrow))
                rowf.configure(cursor="hand2")
                mark.configure(cursor="hand2")
                badge.configure(cursor="hand2")
                for w in (rowf, mark, badge, name_lbl, value_lbl, pct_lbl, hint_lbl, arrow):
                    w.bind("<Button-1>", self._on_other_toggle)
            else:
                row_parts["extra_bg"] = (badge,)
            self._ring_rows[item["tag"]] = row_parts
            border = self.tk.Frame(inner, bg=ROW_DIVIDER, height=1, bd=0, highlightthickness=0)
            border.pack(fill="x")
            wheel_widgets.append(border)
            for w in wheel_widgets:
                self._bind_wheel(w, canvas)
        self._other_build_job = None
        self._other_build_done = 0
        self._other_build_total = len(member_rows)
        if member_rows:
            # Expanded Other sub-list: indented, neutral-gray country rows.
            # Each real member keeps its neutral gray rail and shows a greyed
            # real flag when a bundled asset exists; missing assets fall back
            # to a neutral gray block in the same 22px slot (e.g. synthetic
            # AAA).  Text stays muted/regular regardless of war/joined state.
            # OPT-13: small lists stay fully synchronous; only large lists
            # (> OTHER_LIST_CHUNK_SYNC_THRESHOLD) use the frame-sliced pump
            # below, with the first chunk built right here in the handler.
            member_font = (self.font_cn, -12)
            member_rows_all = member_rows
            member_total = len(member_rows)
            member_token = self._other_build_token

            def _append_member_range(_lo, _hi):
                for member in member_rows_all[_lo:_hi]:
                    row_bg = CARD_BG
                    rowf = self._frame(inner, bg=row_bg, width=list_w, height=row_h)
                    rowf.pack(fill="x")
                    rowf.pack_propagate(False)
                    member_tag = str(member.get("tag") or "")
                    shown = self._truncate(
                        str(member.get("label") or member_tag), member_font, member_name_max
                    )
                    mark = self.tk.Canvas(
                        rowf, width=rail_w, height=rail_h, bg=row_bg, highlightthickness=0, bd=0, takefocus=0
                    )
                    mark.create_rectangle(0, 0, rail_w - 1, rail_h - 1, fill=T["neutral"], outline=T["neutral"])
                    mark.place(x=member_rail_x, rely=0.5, anchor="w")
                    badge = self._row_flag_badge(
                        rowf,
                        bg=row_bg,
                        photo=self._row_flag_photo(member_tag, "member"),
                        fallback_color=T["neutral"],
                        x=member_badge_x,
                    )
                    name_lbl = self._label(rowf, shown, member_font, T["muted"], bg=row_bg)
                    name_lbl.place(x=member_name_x, rely=0.5, anchor="w")
                    member_value = member.get("value")
                    value_txt = cm.fmt_int(member_value) if member_value is not None else "—"
                    value_color = T["muted"] if member_value is not None else TEXT_DIM
                    value_lbl = self._label(rowf, value_txt, self.f_num_small, value_color, bg=row_bg)
                    value_lbl.place(x=value_right, rely=0.5, anchor="e")
                    member_pct = member.get("pct")
                    pct_txt = cm.fmt_pct(member_pct) if member_pct is not None else "—"
                    pct_lbl = self._label(rowf, pct_txt, self.f_num_small, TEXT_MUTED, bg=row_bg)
                    pct_lbl.place(x=pct_right, rely=0.5, anchor="e")
                    self._other_member_rows[member_tag] = {
                        "frame": rowf,
                        "mark": mark,
                        "badge": badge,
                        "labels": (name_lbl, value_lbl, pct_lbl),
                        "extra_bg": (badge,),
                    }
                    border = self.tk.Frame(inner, bg=ROW_DIVIDER, height=1, bd=0, highlightthickness=0)
                    border.pack(fill="x")
                    for w in (rowf, mark, badge, name_lbl, value_lbl, pct_lbl, border):
                        self._bind_wheel(w, canvas)

            def _pump_other_members(_start, _token=member_token):
                if _token != self._other_build_token:
                    return
                # This callback's timer has fired; a new one is installed only
                # below if more rows remain.
                self._other_build_job = None
                if self._closed or self.page != "strength" or not self._other_expanded:
                    return
                try:
                    if not canvas.winfo_exists() or not inner.winfo_exists():
                        return
                except Exception:
                    return
                _count = (
                    OTHER_LIST_CHUNK_FIRST_ROWS
                    if _start == 0
                    else OTHER_LIST_CHUNK_BATCH_ROWS
                )
                _end = min(member_total, _start + max(1, int(_count)))
                _append_member_range(_start, _end)
                self._other_build_done = _end
                if _end < member_total:
                    _job = None
                    try:
                        _job = self.win.after(
                            int(OTHER_LIST_CHUNK_DELAY_MS),
                            lambda: _pump_other_members(_end, _token),
                        )
                    except Exception:
                        _job = None
                    if _token == self._other_build_token and not self._closed:
                        self._other_build_job = _job
                    elif _job is not None:
                        try:
                            self.win.after_cancel(_job)
                        except Exception:
                            pass
                else:
                    self._other_build_job = None

            if member_total <= OTHER_LIST_CHUNK_SYNC_THRESHOLD:
                _append_member_range(0, member_total)
                self._other_build_done = member_total
            else:
                # First chunk synchronously inside the click/render handler;
                # remaining chunks are scheduled at <=2 ms intervals.
                _pump_other_members(0)
        self._other_canvas = canvas
        if overflow:
            scroll = self.tk.Scrollbar(
                list_area, orient="vertical", command=canvas.yview, width=8, bd=0,
                highlightthickness=0, relief="flat", troughcolor=CARD_BG,
                bg=T["border"], activebackground=T["accent"], elementborderwidth=0,
            )
            scroll.pack(side="right", fill="y")
            canvas.configure(yscrollcommand=scroll.set)
            self._other_scrollbar = scroll
        if member_rows and overflow:
            # Bring the opened Other group into view immediately (the canvas
            # clamps to the bottom when the group is near the end).
            other_index = next((i for i, it in enumerate(list_items) if it.get("isOther")), None)
            if other_index is not None and total_rows > 0:
                try:
                    canvas.yview_moveto(max(0.0, min(1.0, float(other_index) / float(total_rows))))
                except Exception:
                    pass
        self._build_strength_status_legend(right)

    def _build_strength_status_legend(self, parent) -> None:
        """Three-state legend directly below the right-hand country list."""
        legend = self._frame(parent)
        legend.pack(anchor="center", pady=(8, 0))
        self._label(legend, "已入网", self.f_tiny_bold, T["bad"]).pack(side="left")
        self._label(legend, "交战中", self.f_tiny_bold, T["warn"]).pack(side="left", padx=(6, 0))
        self._label(legend, "未入网", self.f_tiny_bold, T["text"]).pack(side="left", padx=(6, 0))

    # ----------------------------------------------------------- page 2: anger
    def _validate_digits(self, proposed: str) -> bool:
        return proposed == "" or (proposed.isdigit() and len(proposed) <= 5)

    def _parse_entry_value(self, kind: str) -> int:
        var = self._anger_vars.get(kind)
        if var is None:
            return int(self.counts.get(kind, 0))
        text = str(var.get() or "").strip()
        if not text:
            return 0
        try:
            value = int(text)
        except ValueError:
            return int(self.counts.get(kind, 0))
        return max(0, min(99999, value))

    def _apply_anger_view(self, view) -> bool:
        """Apply one derived anger view to the persistent local state once.

        Shared by the single-pass page build and the later independent
        dynamic refreshes (slider drag/wheel, long-press glide, double-click
        reset, pacify/suppress/custom input).  Returns ``no_eligible``.
        """
        self._anger_view = view
        no_eligible = self._anger_view_is_no_eligible(view)
        dd = self._anger_drawdown(view)
        # Keep the persistent reply flag only while the no-intention lock
        # holds; no-eligible is a neutral empty state, never a gentle reply.
        if not bool(dd.get("locked")) or no_eligible:
            self.anger_gentle_hint = False
        # The model is authoritative: unavailable directions clamp the knob
        # back to the centre (e.g. a live all-zero baseline has no downward
        # travel; a fresh no-intention snapshot locks it at the centre).
        self.slider_position = self._anger_slider_position(view)
        # Drop tags of countries that vanished from the current rows.
        live_tags = {
            str(r.get("tag") or "") for r in (view.get("rows") or []) if isinstance(r, dict)
        }
        if self.pacified_tags:
            self.pacified_tags.intersection_update(live_tags)
        return no_eligible

    def _apply_anger_view_text(self, view, no_eligible: bool | None = None) -> None:
        """Apply the right-top mode text and the right-column unit numbers."""
        if no_eligible is None:
            no_eligible = self._anger_view_is_no_eligible(view)
        angry = int(view.get("angryCount") or 0)
        mode = view.get("mode")
        state = self._anger_slider(view)
        if mode == "cut":
            trig = self._anger_trigger(view)
            try:
                up = max(0.0, min(1.0, float(state.get("upFraction") or 0.0)))
            except (TypeError, ValueError):
                up = self.drawdown_fraction
            position = self.slider_position
            at_notch = bool(trig is not None and abs(position - trig) <= 1e-5)
            if at_notch:
                suffix = " · 首国开始愤怒"
            elif up >= 0.9995 and not bool(state.get("extendedRange")):
                suffix = " · 裁至0"
            else:
                suffix = f" · 裁军 {int(round(up * 100.0))}%"
            mode_text = f"{angry} 国愤怒{suffix}"
            mode_color = T["accent"]
        elif mode == "reinforce":
            try:
                down = max(0.0, min(1.0, float(state.get("downFraction") or 0.0)))
            except (TypeError, ValueError):
                down = self.reinforce_fraction
            zero_baseline = (
                str(state.get("clearState") or "") == "already-zero"
                or int(state.get("angryAtBaseline") or 0) == 0
            )
            if zero_baseline and down < 0.9995:
                mode_text = f"0 国愤怒 · 清零预览 {int(round(down * 100.0))}%"
            elif zero_baseline:
                mode_text = "全部为 0 · 已清零"
            elif down >= 0.9995:
                mode_text = "全部为 0 · 增兵清零"
            else:
                mode_text = f"{angry} 国愤怒 · 增兵清零 {int(round(down * 100.0))}%"
            mode_color = T["good"]
        elif mode == "suppress":
            mode_text = "全部为 0 · 一键归零"
            mode_color = T["good"]
        elif mode == "pacify":
            mode_text = f"{angry} 国愤怒 · 外交安抚"
            mode_color = T["accent"] if angry else T["good"]
        elif mode == "custom":
            mode_text = f"{angry} 国愤怒 · 自定义增兵后"
            mode_color = T["accent"]
        else:
            mode_text = f"{angry} 国愤怒 · 当前实际"
            mode_color = T["muted"] if angry else T["good"]
        if no_eligible:
            # There are targeters, but none can currently coalition us: do not
            # pretend this is an "actual 0 angry" reading or a gentle hint.
            mode_text = NO_ELIGIBLE_STRENGTH_TEXT
            mode_color = TEXT_MUTED
        # A signed preview depends on the player's per-arm marginal gains.
        # When the runtime did not publish one (or published an unverified
        # block during a transient S-cache mismatch) say so next to the title
        # instead of letting the numbers imply more certainty than we have.
        if mode in ("cut", "reinforce") and not no_eligible:
            try:
                preview_strength = float(
                    view.get("removedS") if mode == "cut" else view.get("reinforcedS")
                ) or 0.0
            except (TypeError, ValueError):
                preview_strength = 0.0
            if preview_strength > 0.0:
                known_map = state.get("gainsKnown") if isinstance(state.get("gainsKnown"), dict) else {}
                if any(known_map.get(arm) is False for arm in cm.ARMS):
                    mode_text += " · 增益暂不可用"
                if state.get("gainsVerified") is False:
                    mode_text += " · 增益未校核"
        cascade_rounds = int(view.get("cascadeRounds") or 0)
        if cascade_rounds:
            mode_text += f" · 连锁 {cascade_rounds} 轮"
        if self._anger_mode_label is not None:
            self._anger_mode_label.configure(text=mode_text, fg=mode_color)
        self._update_anger_cut_panel(view)

    def _build_anger(self, body, model: dict) -> None:
        view = cm.anger_view(
            model, self.counts, self.suppress_all, cascade_hook=self.cascade_hook,
            pacify_mode=self.pacify_mode, pacified_tags=self.pacified_tags,
            slider_position=self.slider_position, gentle_hint=self.anger_gentle_hint,
            targeter_scope=self.targeter_scope,
        )
        if not view.get("available"):
            self._built_body_key = self._anger_body_key_from_view(view, model)
            self._build_unavailable(body, view["title"], view["message"])
            return
        # One derived view drives the whole page build: apply the persistent
        # local state first, then paint the single chart/PhotoImage, then apply
        # the final mode text + unit numbers from that same view.
        no_eligible = self._apply_anger_view(view)
        self._anger_display_position = float(self.slider_position)
        self._anger_display_view = view
        self._anger_display_from_cached_drag = False
        self._anger_display_model = model

        head = self._frame(body)
        head.pack(fill="x")
        title_left = self._frame(head)
        title_left.pack(side="left")
        self._label(title_left, "AI 愤怒值", self.f_section, TEXT_MAIN).pack(side="left")
        self._label(title_left, "愤怒的话，后面很严重呢~", self.f_tiny, T["warn"]).pack(side="left", padx=(9, 0))
        self._anger_mode_label = self._label(head, "", self.f_small_bold, TEXT_MUTED)
        self._anger_mode_label.pack(side="right", anchor="e")

        main = self._frame(body)
        main.pack(fill="x", pady=(8, 0))
        chart_w, chart_h = ANGER_CHART_W, ANGER_CHART_H
        chart_holder = self._frame(main, width=chart_w, height=chart_h)
        chart_holder.pack(side="left", anchor="n")
        chart_holder.pack_propagate(False)
        anger_pil = anger_preheat.render_locked(
            view, chart_w, chart_h, T, right_reserve=ANGER_SWITCH_RESERVE
        )
        # OPT-02: one chart render -> one final chart PhotoImage.  The Label is
        # constructed with that image directly (no throwaway _photo_label
        # PhotoImage and no replacement later in this build).
        self._anger_chart_photo = None
        chart_failed = False
        try:
            from PIL import ImageTk

            chart_photo = ImageTk.PhotoImage(anger_pil)
            chart_label = self.tk.Label(
                chart_holder, image=chart_photo, bg=CARD_BG, bd=0, highlightthickness=0
            )
            self._anger_chart_photo = chart_photo
        except Exception as exc:
            chart_failed = True
            self._log(f"chart image unavailable: {exc}")
            chart_label = self._label(
                chart_holder, "图表渲染不可用", self.f_small, TEXT_DIM, bg=CARD_BG, width=1
            )
        # place (not pack) in the fixed-size holder so the whole artwork can
        # jitter horizontally for the case-3 denied-swipe feedback without
        # disturbing either the right column or the embedded pacify pill.
        chart_label.place(x=0, y=0, width=chart_w, height=chart_h)
        self._anger_chart_label = chart_label

        # ---- The centred bidirectional slider (up = army-cut preview, down =
        # reinforce-until-clear preview) and the small "外交安抚" pill are
        # painted directly inside the chart artwork.  The chart Label routes
        # pointer input by the exported logical hit rectangles in this order:
        # pacify pill -> slider -> (only in pacify mode) hot pillars.
        # _anger_switch_canvas stays None (no floating Tk switch widgets).
        self._anger_switch_canvas = None
        self._anger_switch_state = None
        chart_label.bind("<Button-1>", self._on_anger_chart_click)
        chart_label.bind("<B1-Motion>", self._on_anger_chart_drag)
        chart_label.bind("<ButtonRelease-1>", self._on_anger_chart_release)
        chart_label.bind("<Motion>", self._on_anger_chart_motion)
        chart_label.bind("<Leave>", self._on_anger_chart_leave)
        chart_label.bind("<MouseWheel>", self._on_anger_chart_wheel)
        chart_label.bind("<Double-Button-1>", self._on_anger_chart_double_click)

        # The chart's own "调教AI" pill is always the neutral (muted) artwork.
        # Only while the pilot snapshot is ACTIVE does this small transparent-
        # looking Canvas overlay paint the bright azure highlighted state.
        # It is also a real click target for the toggle (the Label's bindings
        # still handle event_generate calls used by tests/accessibility).
        self._anger_pilot_overlay = None
        if not chart_failed:
            try:
                px0, py0, px1, py1 = anger_chart.anger_pilot_button_pill_rect(
                    chart_w, chart_h, ANGER_SWITCH_RESERVE
                )
                if px1 > px0 and py1 > py0:
                    ox = int(math.floor(px0))
                    oy = int(math.floor(py0))
                    ow = max(1, int(math.ceil(px1)) - ox)
                    oh = max(1, int(math.ceil(py1)) - oy)
                    mid_y = min(chart_h - 1, max(0, oy + oh // 2))
                    c1 = anger_pil.getpixel((max(0, ox - 2), mid_y))
                    c2 = anger_pil.getpixel((min(chart_w - 1, ox + ow + 2), mid_y))
                    bg = "#%02x%02x%02x" % tuple(
                        int(round((c1[i] + c2[i]) / 2.0)) for i in range(3)
                    )
                    overlay = self.tk.Canvas(
                        chart_holder, width=ow, height=oh, bg=bg,
                        highlightthickness=0, bd=0,
                    )
                    overlay.bind("<Button-1>", self._on_anger_pilot_overlay_click)
                    self._anger_pilot_overlay_x = ox
                    self._anger_pilot_overlay_y = oy
                    self._anger_pilot_overlay_w = ow
                    self._anger_pilot_overlay_h = oh
                    self._anger_pilot_overlay_bg = bg
                    self._anger_pilot_overlay = overlay
            except Exception:
                self._anger_pilot_overlay = None

        controls = self._frame(main, width=ANGER_CONTROLS_W, height=chart_h)
        controls.pack(side="left", anchor="n", padx=(ANGER_COLUMN_GAP, 0))
        controls.pack_propagate(False)

        # ---- Right column: the current country's three game unit models in
        # game order (infantry -> cavalry -> artillery), no boxed panels.  The
        # numbers beside them stay blank at the centre/rest and only appear
        # while the slider preview is away from it (up = negative/disarm,
        # down = positive/reinforce).
        self._anger_unit_group = unit_models.unit_group_from_snapshot(model)
        unit_images = unit_models.unit_model_images(
            self._anger_unit_group,
            max_width=ANGER_UNIT_MAX_W,
            max_height=ANGER_UNIT_MAX_H,
        )
        self._anger_unit_rows = {}
        self._anger_unit_numbers = {}
        self._anger_unit_photos = {}
        try:
            from PIL import ImageTk
        except Exception:  # pragma: no cover - Pillow always bundled in runtime
            ImageTk = None
        for arm in cm.ARMS:
            row = self._frame(controls, height=ANGER_UNIT_ROW_H)
            row.pack(fill="x")
            row.pack_propagate(False)
            art_holder = self._frame(row, width=ANGER_UNIT_ART_W, height=ANGER_UNIT_ROW_H)
            art_holder.pack(side="left", padx=(4, 0))
            art_holder.pack_propagate(False)
            pic = self.tk.Label(art_holder, bg=CARD_BG, bd=0, highlightthickness=0)
            image = unit_images.get(arm)
            if image is not None and ImageTk is not None:
                try:
                    photo = ImageTk.PhotoImage(image)
                    self._anger_unit_photos[arm] = photo
                    pic.configure(image=photo)
                except Exception as exc:
                    self._log(f"unit model image unavailable ({arm}): {exc}")
                    pic.configure(text=ANGER_UNIT_LABELS[arm], font=self.f_tiny, fg=TEXT_DIM)
            else:
                pic.configure(text=ANGER_UNIT_LABELS[arm], font=self.f_tiny, fg=TEXT_DIM)
            pic.place(relx=0.5, rely=0.5, anchor="center")
            num_holder = self._frame(row, width=ANGER_UNIT_NUM_W, height=ANGER_UNIT_ROW_H)
            num_holder.pack(side="right", padx=(0, 4))
            num_holder.pack_propagate(False)
            num = self.tk.Label(
                num_holder,
                text="",
                font=(self.font_num, -32, "bold"),
                fg=TEXT_MAIN,
                bg=CARD_BG,
                bd=0,
                padx=0,
                pady=0,
                anchor="e",
                justify="right",
            )
            num.place(relx=1.0, rely=0.5, anchor="e")
            self._anger_unit_rows[arm] = row
            self._anger_unit_numbers[arm] = num

        hint = self._label(
            controls,
            ANGER_PILOT_HINT_ACTIVE if self._anger_pilot_active else ANGER_PILOT_HINT_LOCKED,
            self.f_tiny,
            T["accent"] if self._anger_pilot_active else TEXT_DIM,
            wraplength=ANGER_CONTROLS_W - 8,
            justify="center",
            anchor="center",
        )
        hint.pack(anchor="center", pady=(5, 0))
        self._anger_hint_label = hint
        self._update_anger_pilot_button()

        # Shared page-1/2 targeter-scope toggle: its own 18px row directly
        # beneath the 416x320 chart artwork (centred on the chart, window
        # x~231 / y~460 when the card sits at its default position).  It is
        # outside the PNG and outside the chart Label, so every logical chart
        # hit coordinate remains 416x320 and the three model rows keep their
        # place.  Built for every available view, including empty/locked ones.
        toggle_holder = self._frame(body, width=chart_w, height=18)
        toggle_holder.pack(anchor="w")
        toggle_holder.pack_propagate(False)
        self._anger_scope_label = self._targeter_scope_toggle_label(toggle_holder)
        self._anger_scope_label.place(relx=0.5, rely=0.5, anchor="center")

        # ---- custom troop input panel
        custom_panel = self._frame(body, bg=PANEL_BG, highlightthickness=1, highlightbackground=PANEL_BORDER)
        custom_panel.pack(fill="x", pady=(2, 0))
        custom_inner = self._frame(custom_panel, bg=PANEL_BG)
        custom_inner.pack(fill="x", padx=12, pady=9)
        custom_head = self._frame(custom_inner, bg=PANEL_BG)
        custom_head.pack(fill="x")
        left_h = self._frame(custom_head, bg=PANEL_BG)
        left_h.pack(side="left")
        self._label(left_h, "自定义增兵", self.f_small_bold, TEXT_MEMBER, bg=PANEL_BG).pack(side="left")
        self._label(left_h, "输入步/骑/炮团数，立即重算上方图表", self.f_tiny, TEXT_MUTED, bg=PANEL_BG).pack(side="left", padx=(10, 0))
        clear_btn = self.tk.Button(
            custom_head,
            text="清空",
            command=self._on_clear_custom,
            font=(self.font_cn, -11),
            fg=T["accent"],
            bg=PANEL_BG,
            activebackground=ACCENT_SOFT,
            activeforeground=ACCENT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=6,
            pady=1,
            cursor="hand2",
            takefocus=0,
        )
        clear_btn.pack(side="right")
        inputs = self._frame(custom_inner, bg=PANEL_BG)
        inputs.pack(fill="x", pady=(6, 0))
        self._anger_entries = {}
        self._anger_vars = {}
        for kind, label in (("infantry", "步兵"), ("cavalry", "骑兵"), ("artillery", "炮兵")):
            group = self._frame(inputs, bg=PANEL_BG)
            group.pack(side="left", padx=(0, 18))
            self._label(group, label, self.f_small, TEXT_MEMBER, bg=PANEL_BG).pack(side="left", padx=(0, 6))
            var = self.tk.StringVar(master=self.win, value=str(int(self.counts.get(kind, 0))))
            entry = self.tk.Entry(
                group,
                textvariable=var,
                width=5,
                font=(self.font_num, -14, "bold"),
                fg=TEXT_MAIN,
                bg="#FFFFFF",
                disabledbackground=PANEL_BG,
                insertbackground=TEXT_MAIN,
                relief="flat",
                highlightthickness=1,
                highlightbackground=PANEL_BORDER,
                highlightcolor=ACCENT,
                justify="center",
                bd=0,
                validate="key",
                validatecommand=self._digits_vcmd,
                exportselection=False,
                takefocus=1,
            )
            entry.pack(side="left", ipady=3)
            self._label(group, "团", self.f_tiny, TEXT_DIM, bg=PANEL_BG).pack(side="left", padx=(5, 0))
            entry.bind("<Button-1>", lambda event, k=kind, e=entry: self._on_entry_click(event, k, e))
            entry.bind("<KeyRelease>", lambda _event, k=kind: self._on_custom_key(k))
            entry.bind("<Return>", lambda _event: self._finish_editing(restore_focus=True))
            entry.bind("<Escape>", lambda _event: self._finish_editing(restore_focus=True))
            entry.bind("<FocusOut>", self._on_entry_focus_out)
            self._anger_vars[kind] = var
            self._anger_entries[kind] = entry

        self._apply_anger_view_text(view, no_eligible)
        # K1-A: PhotoImage/Label failure leaves the visible placeholder; mark
        # the rendered key explicitly degraded (never a completed real chart).
        # Stable content is not hot-retried by tick(); show()/state change retry.
        self._built_body_key = self._anger_body_key_from_view(view, model, degraded=chart_failed)

    def _anger_slider_at(self, x: float, y: float) -> bool:
        """True when logical chart pixel (x, y) is on the centred slider."""
        try:
            return bool(charts.anger_slider_hit(x, y, ANGER_CHART_W, ANGER_CHART_H, ANGER_SWITCH_RESERVE))
        except Exception:
            return False

    def _anger_drawdown(self, view=None) -> dict:
        """Legacy upward-only view mapping (kept for diagnostics/gentle flag)."""
        view = view if isinstance(view, dict) else self._anger_view
        dd = view.get("drawdown") if isinstance(view, dict) else None
        return dd if isinstance(dd, dict) else {}

    def _anger_slider(self, view=None) -> dict:
        """Model-provided centred slider state (position/up/down capabilities)."""
        view = view if isinstance(view, dict) else self._anger_view
        state = view.get("slider") if isinstance(view, dict) else None
        return state if isinstance(state, dict) else {}

    def _anger_slider_position(self, view=None) -> float:
        """Normalized visual knob position 0..1 (0.5 = actual centre)."""
        state = self._anger_slider(view)
        try:
            value = float(state.get("position"))
        except (TypeError, ValueError):
            return 0.5
        return max(0.0, min(1.0, value)) if math.isfinite(value) else 0.5

    def _anger_can_slide(self, view=None) -> bool:
        """Whether the knob can move in either direction from its position."""
        return self._anger_can_slide_up(view) or self._anger_can_slide_down(view)

    def _anger_can_slide_up(self, view=None) -> bool:
        state = self._anger_slider(view)
        return bool(state.get("canUp")) and not bool(state.get("locked"))

    def _anger_can_slide_down(self, view=None) -> bool:
        state = self._anger_slider(view)
        return bool(state.get("canDown")) and not bool(state.get("locked"))

    def _anger_down_is_preview_only(self, view=None) -> bool:
        """True when the baseline is already all-zero (no anger to clear).

        In this state there is no meaningful partial reinforcement amount:
        the lower half has no intermediate detents.  A downward gesture from
        above walks back through the upper half to the centre first; only a
        further downward movement at the centre snaps instantly to the bottom
        cleared preview (zero extra troops).  From the bottom, moving up goes
        to the centre first.  The one-second long press still jumps straight
        to the bottom deliberately.

        The empty upward stretch between the centre and the first-anger red
        dot also has no intermediate cells: any upward move from the centre
        lands on the red dot at once, and moving down from the dot returns to
        the centre at once.
        """
        state = self._anger_slider(view)
        return str(state.get("clearState") or "") == "already-zero"

    def _anger_slider_range(self, view=None):
        """Allowed visual position range from the current snapshot."""
        if self._anger_is_locked(view):
            return 0.5, 0.5
        low = 0.0 if self._anger_can_slide_down(view) else 0.5
        high = 1.0 if self._anger_can_slide_up(view) else 0.5
        return low, high

    def _anger_can_longpress_bottom(self) -> bool:
        """Long press is meaningful only when the chart has usable data and
        the knob is not already parked at the bottom."""
        state = self._anger_slider()
        if not state or self._anger_is_locked():
            return False
        if not (self._anger_can_slide_up() or self._anger_can_slide_down()):
            return False
        return float(self.slider_position) > 0.0005

    def _anger_is_locked(self, view=None) -> bool:
        state = self._anger_slider(view)
        if state:
            return bool(state.get("locked")) or str(state.get("state") or "") == "no-intention"
        dd = self._anger_drawdown(view)
        return bool(dd.get("locked")) or str(dd.get("state") or "") == "no-intention"

    def _anger_trigger(self, view=None):
        """Visual position of the first-anger detent (above the centre), or None."""
        state = self._anger_slider(view)
        raw = state.get("triggerPosition") if state else None
        if raw is None:
            raw = self._anger_drawdown(view).get("triggerFraction")
        if not state:
            try:
                fraction = float(raw)
            except (TypeError, ValueError):
                return None
            raw = 0.5 + 0.5 * fraction if math.isfinite(fraction) else None
        try:
            trig = float(raw)
        except (TypeError, ValueError):
            return None
        return trig if math.isfinite(trig) and 0.5 < trig < 1.0 else None

    def _anger_knob_cy(self, position=None):
        value = self.slider_position if position is None else position
        try:
            return charts.anger_slider_knob_cy(value, ANGER_CHART_W, ANGER_CHART_H, ANGER_SWITCH_RESERVE)
        except Exception:
            return None

    def _anger_pacify_at(self, x: float, y: float) -> bool:
        """True when logical image coordinate (x, y) is on the "外交安抚" pill."""
        try:
            return bool(charts.anger_pacify_hit(x, y, ANGER_CHART_W, ANGER_CHART_H, ANGER_SWITCH_RESERVE))
        except Exception:
            return False

    def _anger_bar_at(self, x: float, y: float):
        """Tag of the hot red pillar under (x, y) in pacify mode, else None."""
        view = self._anger_view
        if not self.pacify_mode or view is None:
            return None
        try:
            return charts.anger_bar_hit(x, y, view, ANGER_CHART_W, ANGER_CHART_H, ANGER_SWITCH_RESERVE)
        except Exception:
            return None

    def _anger_cursor_at(self, x: float, y: float) -> str:
        """Unified hand-cursor rule for page 2's three click targets."""
        if self._anger_pilot_button_at(x, y):
            return "hand2" if (self._anger_pilot_active or self._anger_pilot_can_activate()) else ""
        if self._anger_pacify_at(x, y):
            return "hand2"
        # P0-05: the slider is only a hand target after "调教AI" unlocks it.
        if self._anger_slider_at(x, y):
            return "hand2" if (self._anger_pilot_active and self._anger_can_slide()) else ""
        if self._anger_bar_at(x, y):
            return "hand2"
        return ""

    def _set_anger_cursor(self, x: float, y: float) -> None:
        label = self._anger_chart_label
        if label is None:
            return
        try:
            label.configure(cursor=self._anger_cursor_at(x, y))
        except Exception:
            pass

    @staticmethod
    def _anger_row_is_clickable(row) -> bool:
        """A red (hot) row: finite value > 0, matching the renderer's hot_idx."""
        if not isinstance(row, dict):
            return False
        try:
            value = float(row.get("value") or 0.0)
        except (TypeError, ValueError):
            return False
        return bool(math.isfinite(value) and value > 0.0)

    def _on_anger_chart_click(self, event):
        # 1) the small "外交安抚" pill (always the top-priority target)
        if self._anger_pacify_at(event.x, event.y):
            return self._on_toggle_pacify(event)
        # 2) P0-05: bottom "调教AI" button.  It sits inside the old slider hit
        # corridor, so it must be tested before the slider and must never
        # begin a drag.
        if self._anger_pilot_button_at(event.x, event.y):
            return self._on_anger_pilot_button(event)
        # 3) the centred bidirectional slider (up = cut, down = reinforce/clear)
        # is usable only while the explicit pilot snapshot is ACTIVE.
        if self._anger_slider_at(event.x, event.y):
            if not self._anger_pilot_active and not self._anger_is_locked():
                return "break"
            if self._editing_kind is not None:
                self._finish_editing(restore_focus=True)
            self._cancel_anger_longpress_timer()
            self._cancel_anger_longpress_animation()
            self._anger_drag_active = True
            self._anger_shake_latched = False
            self._anger_drag_changed = False
            self._anger_drag_origin_y = float(event.y)
            self._anger_drag_last_y = float(event.y)
            self._anger_press_origin = (float(event.x), float(event.y))
            self._anger_longpress_triggered = False
            self._anger_force_preview = False
            self._anger_last_click_at = time.monotonic()
            self._anger_after_double = False
            self._anger_drag_offset = 0.0
            knob = self._anger_knob_cy()
            # Grab relatively from wherever the knob currently sits.  Pressing
            # lower/higher on the rail must not teleport the knob (or make an
            # already-zero chart jump straight to the bottom).
            if knob is not None:
                self._anger_drag_offset = float(event.y) - knob
            if self._anger_can_slide():
                if self._apply_anger_slider_y(event.y, self._anger_drag_offset, schedule=True):
                    self._anger_drag_changed = True
            self._arm_anger_longpress()
            return "break"
        # 3) a hot red pillar, only while pacify mode is on
        if self.pacify_mode:
            tag = self._anger_bar_at(event.x, event.y)
            if tag:
                return self._on_pacify_bar(tag, event)
        return "break"

    def _zero_custom_inputs(self) -> None:
        """Clear custom reinforcement counts + visible Entry vars silently."""
        for kind in cm.ARMS:
            self.counts[kind] = 0
            var = self._anger_vars.get(kind)
            if var is not None:
                try:
                    var.set("0")
                except Exception:
                    pass

    def _enter_cut_mode(self) -> None:
        """Make the slider preview active (clears pacify/legacy suppress/custom)."""
        if self.pacify_mode:
            self.pacify_mode = False
            self.pacified_tags.clear()
        self.suppress_all = False
        has_custom = any(int(self.counts.get(kind, 0)) > 0 for kind in cm.ARMS)
        if not has_custom:
            for var in self._anger_vars.values():
                try:
                    if str(var.get() or "").strip() not in ("", "0"):
                        has_custom = True
                        break
                except Exception:
                    continue
        if has_custom:
            self._zero_custom_inputs()

    def _apply_slider_position(
        self,
        position,
        *,
        snap=True,
        schedule=True,
        leave_detent=False,
        downward: bool | None = None,
        force_bottom: bool = False,
    ) -> bool:
        """Set the live centred position in [0, 1], gated by the model.

        The allowed range respects the snapshot: upward travel needs the
        army-cut plan, downward travel needs at least one angry AI to clear.
        With no direction available (locked / incomplete) the knob stays at the
        centre.  Upward positions magnetically snap to the first-anger detent.
        """
        low, high = self._anger_slider_range()
        if high <= low:
            return False
        try:
            f = float(position)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(f):
            return False
        f = max(low, min(high, f))
        if self._anger_down_is_preview_only() and not force_bottom:
            old = float(self.slider_position)
            centre = 0.5
            eps = 1e-9
            first_anger = self._anger_trigger()
            if f < centre - eps:
                if old <= eps:
                    # Leaving the bottom: only the centre is reachable; the
                    # lower half has no intermediate resting/detent states.
                    f = 0.0 if f <= eps else centre
                elif old <= centre + eps:
                    # At the centre: only a further downward movement snaps to
                    # the bottom cleared preview.
                    f = 0.0 if downward is True else centre
                else:
                    # Coming down from above: this event parks the knob at the
                    # centre.  A further downward event performs the snap.
                    f = centre
            elif f <= centre + eps:
                f = centre
            elif first_anger is not None and f > centre + eps:
                if old <= centre + eps:
                    # No-information gap: nothing on the chart changes between
                    # the centre and the red first-anger gem, so treat the gap
                    # as one cell.  The first upward move from the centre
                    # lands on the gem even if the pointer jumped further;
                    # the next upward event above the gem moves normally.
                    if downward is False:
                        f = first_anger
                    elif downward is True:
                        f = centre
                elif f < first_anger - eps:
                    # Between centre and gem: downward returns straight to the
                    # centre; upward lands on the gem (from above, park on the
                    # gem first).
                    if old < first_anger - eps:
                        f = centre if downward is True else first_anger
                    elif old <= first_anger + eps:
                        f = centre if downward is True else first_anger
                    else:
                        f = first_anger
                elif (
                    old <= first_anger + eps
                    and downward is None
                    and f > first_anger + eps
                ):
                    # A release at the gem must not let a far-off pointer
                    # coordinate skip the cell the drag actually landed on.
                    f = first_anger
        if snap:
            try:
                trig = self._anger_trigger()
                # A mouse-wheel notch (±0.01) is smaller than the ±0.035
                # magnet band.  Once exactly on the detent, stepping away must
                # leave it instead of being pulled straight back; approaching
                # from outside still snaps magnetically.
                leaving_detent = bool(
                    leave_detent
                    and trig is not None
                    and abs(self.slider_position - trig) <= 1e-9
                    and abs(f - trig) > 1e-12
                )
                if not leaving_detent:
                    # Magnet band: ±0.0175 of the full rail = ±3.5 px at
                    # 416x320.  On the upper half that is ±0.035 of army-cut
                    # progress, the same feel the upward-only slider had.
                    f = float(charts.anger_slider_snap(f, trig, 0.0175))
            except Exception:
                f = max(low, min(high, f))
        f = max(low, min(high, f))
        had_other = (
            self.pacify_mode
            or self.suppress_all
            or any(int(self.counts.get(kind, 0)) > 0 for kind in cm.ARMS)
        )
        if abs(f - 0.5) > 1e-12:
            self._enter_cut_mode()
        changed = abs(f - self.slider_position) > 1e-12
        if changed:
            self.slider_position = float(f)
        if changed or (abs(f - 0.5) > 1e-12 and had_other):
            if schedule:
                self._schedule_anger_refresh()
            return True
        return False

    def _apply_anger_slider_y(self, y, offset=0.0, *, schedule=True, downward=None) -> bool:
        try:
            raw = charts.anger_slider_fraction(
                float(y) - float(offset), ANGER_CHART_W, ANGER_CHART_H, ANGER_SWITCH_RESERVE
            )
        except Exception:
            raw = None
        if raw is None:
            return False
        return self._apply_slider_position(raw, snap=True, schedule=schedule, downward=downward)

    def _schedule_anger_refresh(self) -> None:
        """Coalesce high-rate drag/scroll events into a 40 ms trailing redraw."""
        self._anger_refresh_due = True
        if self._anger_refresh_job is not None:
            return
        try:
            self._anger_refresh_job = self.win.after(40, self._run_scheduled_anger_refresh)
        except Exception:
            self._anger_refresh_job = None
            self._anger_refresh_due = False
            self._refresh_anger_dynamic()

    def _run_scheduled_anger_refresh(self) -> None:
        self._anger_refresh_job = None
        if self._closed or not self._anger_refresh_due:
            return
        self._anger_refresh_due = False
        if self._anger_drag_active:
            if self._anger_preheat_show_drag_frame():
                return
            if getattr(self, "_anger_display_from_cached_drag", False):
                self._anger_preheat_drag_fallback()
                return
        self._refresh_anger_dynamic()

    def _on_anger_chart_drag(self, event):
        if not self._anger_drag_active:
            self._set_anger_cursor(event.x, event.y)
            return "break"
        if not self._anger_pilot_active and not self._anger_is_locked():
            self._anger_drag_active = False
            return "break"
        previous_y = self._anger_drag_last_y
        self._anger_drag_last_y = float(event.y)
        if self._anger_longpress_triggered:
            # The zero-animation auto-bottom owns the knob until release.
            return "break"
        if self._anger_longpress_job is not None and self._anger_press_origin is not None:
            ox, oy = self._anger_press_origin
            if abs(float(event.x) - ox) > ANGER_LONGPRESS_SLOP or abs(float(event.y) - oy) > ANGER_LONGPRESS_SLOP:
                self._cancel_anger_longpress_timer()
        if not self._anger_can_slide():
            if self._anger_is_locked() and not self._anger_shake_latched:
                centre = self._anger_knob_cy(0.5)
                origin = self._anger_drag_origin_y if self._anger_drag_origin_y is not None else event.y
                candidate = float(event.y) - self._anger_drag_offset
                if centre is not None and candidate < centre - 3.0 and float(event.y) < origin - 2.0:
                    self._anger_shake_latched = True
                    self._start_anger_shake()
            return "break"
        downward = None
        if self._anger_down_is_preview_only():
            downward = previous_y is not None and float(event.y) > float(previous_y) + 1e-9
            try:
                raw = charts.anger_slider_fraction(
                    float(event.y) - self._anger_drag_offset,
                    ANGER_CHART_W, ANGER_CHART_H, ANGER_SWITCH_RESERVE,
                )
            except Exception:
                raw = None
            # Already-zero baseline: the knob walks back through the upper
            # half normally; only a further downward motion *at the centre*
            # snaps straight to the bottom cleared preview.
            if (
                raw is not None
                and raw < 0.5 - 1e-9
                and abs(self.slider_position - 0.5) <= 1e-9
                and downward
            ):
                self._start_anger_glide_to_bottom()
                return "break"
        if self._apply_anger_slider_y(
            event.y, self._anger_drag_offset, schedule=True, downward=downward
        ):
            self._anger_drag_changed = True
        if not self._anger_preheat_show_drag_frame() and getattr(
            self, "_anger_display_from_cached_drag", False
        ):
            self._anger_preheat_drag_fallback()
        return "break"

    def _on_anger_chart_release(self, event=None):
        was_active = self._anger_drag_active
        self._anger_drag_active = False
        self._anger_shake_latched = False
        self._anger_press_origin = None
        self._cancel_anger_longpress_timer()
        if self._anger_longpress_triggered:
            # A fired long press / auto-bottom already committed the zero-
            # animation snap to the bottom; releasing must not undo it.
            self._anger_drag_offset = 0.0
            self._anger_drag_changed = False
            if self._anger_longpress_anim_job is None:
                self._anger_longpress_triggered = False
                self._anger_force_preview = False
            return "break"
        self._anger_drag_origin_y = None
        self._anger_drag_last_y = None
        if not was_active:
            return "break"
        if event is not None and self._anger_can_slide():
            if self._apply_anger_slider_y(event.y, self._anger_drag_offset, schedule=False):
                self._anger_drag_changed = True
        self._anger_drag_offset = 0.0
        if self._anger_refresh_job is not None:
            try:
                self.win.after_cancel(self._anger_refresh_job)
            except Exception:
                pass
            self._anger_refresh_job = None
        self._anger_refresh_due = False
        if self._anger_drag_changed:
            self._anger_drag_changed = False
            if not self._anger_preheat_commit_final():
                self._refresh_anger_dynamic()
        self._anger_display_from_cached_drag = False
        return "break"

    def _on_anger_chart_wheel(self, event):
        """Mouse wheel over the slider: up = disarm preview, down = reinforce/clear."""
        if self._closed or self._anger_chart_label is None:
            return None
        try:
            x, y, delta = float(event.x), float(event.y), float(event.delta)
        except (AttributeError, TypeError, ValueError):
            return None
        if not self._anger_slider_at(x, y):
            return None
        # Wheel is part of the slider gesture: locked until "调教AI", and
        # never active over the bottom button itself.
        if self._anger_pilot_button_at(x, y):
            return "break"
        # A native no-intention/no-eligible lock may still show the old cute
        # shake feedback; otherwise a pilot-LOCKED slider ignores the wheel.
        if not self._anger_pilot_active and not self._anger_is_locked():
            return "break"
        if delta == 0.0:
            return "break"
        self._cancel_anger_longpress_timer()
        if (
            delta < 0.0
            and self._anger_down_is_preview_only()
            and self._anger_can_slide_down()
            and abs(self.slider_position - 0.5) <= 1e-9
        ):
            # No anger at baseline -> downward notches walk back through the
            # upper half normally; once the knob is parked at the centre, one
            # more downward notch snaps straight to the bottom (zero animation).
            self._start_anger_glide_to_bottom()
            return "break"
        self._cancel_anger_longpress_animation()
        if not self._anger_can_slide():
            if self._anger_is_locked() and delta > 0.0 and self._anger_shake_job is None:
                self._start_anger_shake()
            return "break"
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=True)
        notches = delta / 120.0 if abs(delta) >= 120.0 else (1.0 if delta > 0.0 else -1.0)
        # One standard notch moves the knob by 1% of the full rail (2 logical
        # px).  The upper half is the army-cut range: 50 notches from the
        # centre to the zero-army top, still 2% of the cut range per notch.
        preview_only = self._anger_down_is_preview_only()
        self._apply_slider_position(
            self.slider_position + 0.01 * notches,
            snap=True,
            schedule=True,
            leave_detent=True,
            downward=(notches < 0.0) if preview_only else None,
        )
        return "break"

    def _cancel_anger_longpress_timer(self) -> None:
        """Cancel a pending 1 s hold without touching the position."""
        job = getattr(self, "_anger_longpress_job", None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except Exception:
                pass
        self._anger_longpress_job = None
        self._anger_longpress_token = int(getattr(self, "_anger_longpress_token", 0)) + 1

    def _cancel_anger_longpress_animation(self) -> None:
        """Cancel any legacy auto-slide callback and drop transient flags."""
        job = getattr(self, "_anger_longpress_anim_job", None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except Exception:
                pass
        self._anger_longpress_anim_job = None
        self._anger_longpress_triggered = False
        self._anger_force_preview = False
        self._anger_longpress_anim_token = int(getattr(self, "_anger_longpress_anim_token", 0)) + 1

    def _arm_anger_longpress(self) -> None:
        """Arm the hold-to-bottom timer for the just-pressed slider."""
        if self._closed or not self._anger_can_longpress_bottom():
            return
        self._anger_longpress_job = None
        try:
            self._anger_longpress_job = self.win.after(
                ANGER_LONGPRESS_MS, lambda t=self._anger_longpress_token: self._on_anger_longpress_timeout(t)
            )
        except Exception:
            self._anger_longpress_job = None

    def _on_anger_longpress_timeout(self, token: int) -> None:
        if token != getattr(self, "_anger_longpress_token", -1):
            return
        self._anger_longpress_job = None
        if self._closed or not self._anger_drag_active or self._anger_longpress_triggered:
            return
        if not self._anger_pilot_active:
            return
        if not self._anger_can_longpress_bottom():
            return
        self._start_anger_glide_to_bottom()

    def _start_anger_glide_to_bottom(self) -> None:
        """Zero-animation auto-bottom: snap straight to the bottom clamp.

        No after() frame chain is created; the position, view, artwork and
        numbers are all updated synchronously in this event handler.
        """
        if self._closed:
            return
        self._cancel_anger_longpress_timer()
        self._cancel_anger_longpress_animation()
        # A held drag keeps ownership until release so extra motion events do
        # not try to scrub away from the already-cleared bottom position.
        self._anger_longpress_triggered = bool(self._anger_drag_active)
        self._anger_force_preview = False
        self._anger_longpress_start = float(self.slider_position)
        self._anger_longpress_frame = 0
        self._anger_longpress_anim_job = None
        self._apply_slider_position(0.0, snap=False, schedule=False, force_bottom=True)
        if self._anger_refresh_job is not None:
            try:
                self.win.after_cancel(self._anger_refresh_job)
            except Exception:
                pass
            self._anger_refresh_job = None
        self._anger_refresh_due = False
        self._refresh_anger_dynamic()

    def _on_anger_chart_double_click(self, event):
        """Double-click on the slider resets it to the centre actual baseline."""
        try:
            x, y = float(event.x), float(event.y)
        except (AttributeError, TypeError, ValueError):
            return "break"
        if self._anger_pacify_at(x, y):
            # Tk's <Double-Button-1> replaces the second <Button-1>; keep the
            # pacify pill / calm-pillar clicks behaving as normal clicks.
            return self._on_toggle_pacify(event)
        if self._anger_pilot_button_at(x, y):
            # A rapid double press on the button is two explicit button
            # activations (re-pin), never a slider reset/drag.
            return self._on_anger_pilot_button(event)
        if not self._anger_slider_at(x, y):
            return self._on_anger_chart_click(event)
        if bool(getattr(self, "_anger_after_double", False)):
            # A third rapid press after a double-click reset begins a fresh
            # single press instead of resetting again.
            return self._on_anger_chart_click(event)
        # Tk promotes a repeated synthetic <Button-1> at the same point to
        # <Double-Button-1> regardless of elapsed time.  Only a genuinely
        # rapid second click (or a direct handler test with no prior click)
        # is a reset; an older first click is handled as a fresh single click.
        last_click = float(getattr(self, "_anger_last_click_at", 0.0) or 0.0)
        if last_click > 0.0 and (time.monotonic() - last_click) > 0.5:
            return self._on_anger_chart_click(event)
        if not self._anger_pilot_active and not self._anger_is_locked():
            # Pilot-LOCKED normal slider: no reset/drag until "调教AI".
            # Native no-intention/no-eligible locks keep the old cute shake
            # feedback path (they cannot move the knob either way).
            return "break"
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=True)
        self._cancel_anger_longpress_timer()
        self._cancel_anger_longpress_animation()
        self._anger_drag_active = False
        self._anger_shake_latched = False
        self._anger_press_origin = None
        self._anger_drag_origin_y = None
        self._anger_drag_last_y = None
        self._anger_drag_offset = 0.0
        self._anger_drag_changed = False
        self._anger_longpress_triggered = False
        self._anger_force_preview = False
        self._anger_after_double = True
        if self._anger_refresh_job is not None:
            try:
                self.win.after_cancel(self._anger_refresh_job)
            except Exception:
                pass
            self._anger_refresh_job = None
        self._anger_refresh_due = False
        # Reset means back to "current actual": leave pacify/custom/suppress
        # previews as well, and cancel any pending gentle-only nothing.
        self._enter_cut_mode()
        # P0-05: double-click is the explicit reset: release the pinned
        # snapshot/worker, unlock to LOCKED, centre and repaint live data.
        self._anger_pilot_exit(refresh=True)
        # The next press is a fresh single click (or a fresh "调教AI"
        # activation), never a second reset; preserve the legacy guard.
        self._anger_after_double = True
        return "break"

    def _on_anger_chart_motion(self, event):
        self._set_anger_cursor(event.x, event.y)

    def _on_anger_chart_leave(self, _event=None):
        label = self._anger_chart_label
        if label is None:
            return
        try:
            label.configure(cursor="")
        except Exception:
            pass

    def _start_anger_shake(self) -> bool:
        """Start the 8-frame, 280 ms horizontal jitter of the locked chart.

        The Label lives in the fixed 416x320 holder via place(), so moving only
        its x offset never reflows the right column or the pacify pill.
        """
        label = self._anger_chart_label
        if self._closed or label is None or self._anger_shake_job is not None:
            return False
        self._anger_shake_token = int(getattr(self, "_anger_shake_token", 0)) + 1
        token = self._anger_shake_token
        self._anger_shake_frame = 0
        try:
            label.place_configure(x=ANGER_SHAKE_OFFSETS[0], y=0)
            self._anger_shake_job = self.win.after(
                ANGER_SHAKE_STEP_MS, lambda t=token: self._advance_anger_shake(t)
            )
        except Exception:
            self._anger_shake_job = None
            return False
        return True

    def _advance_anger_shake(self, token: int) -> None:
        self._anger_shake_job = None
        if self._closed or token != getattr(self, "_anger_shake_token", -1):
            return
        label = self._anger_chart_label
        if label is None:
            return
        try:
            if not label.winfo_exists():
                return
        except Exception:
            return
        frame = int(getattr(self, "_anger_shake_frame", 0)) + 1
        if frame >= len(ANGER_SHAKE_OFFSETS):
            self._finish_anger_shake(token)
            return
        try:
            label.place_configure(x=ANGER_SHAKE_OFFSETS[frame], y=0)
            self._anger_shake_frame = frame
            self._anger_shake_job = self.win.after(
                ANGER_SHAKE_STEP_MS, lambda t=token: self._advance_anger_shake(t)
            )
        except Exception:
            self._anger_shake_job = None

    def _finish_anger_shake(self, token: int) -> None:
        self._anger_shake_job = None
        if self._closed or token != getattr(self, "_anger_shake_token", -1):
            return
        label = self._anger_chart_label
        if label is None:
            return
        try:
            label.place_configure(x=0, y=0)
        except Exception:
            pass
        self._anger_shake_frame = 0
        # Quote switches in only after the shake has finished.  Later upward
        # gestures may shake again, but do not need to redraw the same quote.
        if not self.anger_gentle_hint:
            self.anger_gentle_hint = True
            self._refresh_anger_dynamic()

    def _on_toggle_pacify(self, _event=None):
        """Toggle the pacify sandbox; leaving it clears the calmed tags."""
        if self._anger_chart_label is None:
            return "break"
        # Pacify is a different calculation context: release an ACTIVE pilot
        # snapshot first so the live mode change is visible (P0-05).
        if getattr(self, "_anger_pilot_active", False):
            self._anger_pilot_exit(refresh=False)
        self._anger_preheat_invalidate()
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=True)
        if self.pacify_mode:
            self.pacify_mode = False
            self.pacified_tags.clear()
        else:
            self.pacify_mode = True
            # Pacify, legacy suppress and the slider preview are mutually
            # exclusive: entering pacify parks the knob back at the centre.
            self.suppress_all = False
            self.pacified_tags.clear()
        self.slider_position = 0.5
        self._refresh_anger_dynamic()
        return "break"

    def _on_pacify_bar(self, tag: str, event=None):
        """Zero one hot red pillar (add its tag to the pacify set) and redraw."""
        if not self.pacify_mode or self._anger_chart_label is None:
            return "break"
        if getattr(self, "_anger_pilot_active", False):
            self._anger_pilot_exit(refresh=False)
        self._anger_preheat_invalidate()
        view = self._anger_view
        if not isinstance(view, dict) or not tag:
            return "break"
        row = next(
            (r for r in (view.get("rows") or [])
             if isinstance(r, dict) and str(r.get("tag") or "") == tag),
            None,
        )
        if row is None or not self._anger_row_is_clickable(row) or tag in self.pacified_tags:
            return "break"
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=True)
        self.pacified_tags.add(tag)
        self._refresh_anger_dynamic()
        # The clicked pillar has just turned into a calm jade bead; recompute
        # the cursor for the same pointer position instead of leaving hand2.
        if event is not None:
            self._set_anger_cursor(event.x, event.y)
        return "break"

    def _update_anger_cut_panel(self, view) -> None:
        """Update signed regiment numbers beside the unit models.

        At the centre/rest no numbers are shown at all.  While the slider is
        in its upward army-cut preview each model gets a negative number
        (``-N`` = remove N full-strength regiments of that arm); while it is in
        the downward reinforce/clear preview each gets a plus number
        (``+N`` = add N regiments).  Arms whose *known* marginal gain is zero
        and can therefore never reach the strength alone show ``-∞`` /
        ``+∞``.  Arms whose gain the runtime did not publish show ``—``: missing
        data is not a zero gain, and must never be rendered as an infinity.
        An already-zero baseline adds no strength in its clear preview, so it
        truthfully shows no plus numbers.
        """
        labels = self._anger_unit_numbers
        if not labels:
            return
        state = self._anger_slider(view)
        mode = str(view.get("mode") or "")
        sign = ""
        counts: dict = {}
        infinite: dict = {}
        unavailable: dict = {}
        try:
            removed = float(view.get("removedS") or 0.0)
        except (TypeError, ValueError):
            removed = 0.0
        try:
            added = float(view.get("reinforcedS") or 0.0)
        except (TypeError, ValueError):
            added = 0.0
        if mode == "cut" and removed > 0.0:
            sign = "-"
            raw_counts = state.get("upCounts")
            raw_inf = state.get("upInfinite")
            raw_unavailable = state.get("upUnavailable")
            counts = raw_counts if isinstance(raw_counts, dict) else {}
            infinite = raw_inf if isinstance(raw_inf, dict) else {}
            unavailable = raw_unavailable if isinstance(raw_unavailable, dict) else {}
        elif mode == "reinforce" and added > 0.0:
            sign = "+"
            raw_counts = state.get("downCounts")
            raw_inf = state.get("downInfinite")
            raw_unavailable = state.get("downUnavailable")
            counts = raw_counts if isinstance(raw_counts, dict) else {}
            infinite = raw_inf if isinstance(raw_inf, dict) else {}
            unavailable = raw_unavailable if isinstance(raw_unavailable, dict) else {}
        if not sign:
            for label in labels.values():
                try:
                    if str(label.cget("text")) != "":
                        label.configure(text="")
                except Exception:
                    pass
            return
        color = T["bad"] if sign == "-" else T["good"]
        for arm, label in labels.items():
            value = counts.get(arm)
            is_unavailable = bool(unavailable.get(arm)) and not bool(infinite.get(arm))
            # Legacy views without the availability map keep the old
            # "None means it cannot be reached alone" reading.
            is_infinite = bool(infinite.get(arm)) or (value is None and not is_unavailable)
            if is_infinite:
                text = f"{sign}∞"
                font = (self.font_cn, -25, "bold")
                label_color = color
            elif is_unavailable:
                text = "—"
                font = (self.font_num, -26, "bold")
                label_color = TEXT_MUTED
            else:
                try:
                    number = max(0, int(value))
                except (TypeError, ValueError):
                    number = 0
                text = f"{sign}{number}"
                font = (self.font_num, -32, "bold")
                label_color = color
            try:
                label.configure(text=text, font=font, fg=label_color)
            except Exception:
                pass

    def _refresh_anger_dynamic(self) -> None:
        label = self._anger_chart_label
        if label is None:
            return
        try:
            if not label.winfo_exists():
                return
        except Exception:
            return
        status = self._status_now()
        if self._anger_pilot_active:
            # A direct local-state change (custom counts, pacify, scope,
            # editing flags, ...) invalidates the pinned calculation context.
            # UI handlers exit explicitly; this is the safety net for direct
            # state mutations/legacy callers and never reacts to a new live
            # model object.
            if self._editing_kind is not None or not self._anger_pinned_local_matches_live():
                # Keep the position the user just dragged to; this implicit
                # context change is not an explicit double-click reset.
                self._anger_pilot_exit(refresh=False, reset_position=False)
        if self._anger_pilot_active:
            # P0-05 ACTIVE: always the pinned model + the same captured inputs
            # as the pinned preheat worker, never the newest live model.
            model, view = self._anger_pinned_view(self.slider_position)
        else:
            model = status.get("model")
            if model is None:
                return
            view = cm.anger_view(
                model, self.counts, self.suppress_all, cascade_hook=self.cascade_hook,
                pacify_mode=self.pacify_mode, pacified_tags=self.pacified_tags,
                slider_position=self.slider_position, gentle_hint=self.anger_gentle_hint,
                targeter_scope=self.targeter_scope,
            )
        if model is None or not isinstance(view, dict) or not view.get("available"):
            return
        cache = getattr(self, "_anger_preheat", None)
        if cache is not None and cache.active:
            try:
                cached = cache.lookup_exact(self, self.slider_position, fresh_view=view)
            except Exception:
                cached = None
                self._anger_preheat_invalidate()
            if cached is not None:
                if self._anger_apply_cached_exact(cached, view, status, model):
                    return
                # Cached apply failed (cache invalidated above): fall through to
                # the original render path with its K1 failure semantics.
        try:
            from PIL import ImageTk

            # Pinned miss: render directly under RENDER_LOCK (may wait for the
            # worker's current frame) WITHOUT prepare_foreground_render(), so
            # the partial pinned preheat is never cleared.
            if not self._anger_pilot_active:
                self._anger_preheat_prepare_foreground()
            pil = anger_preheat.render_locked(
                view, ANGER_CHART_W, ANGER_CHART_H, T, right_reserve=ANGER_SWITCH_RESERVE
            )
            photo = ImageTk.PhotoImage(pil)
            label.configure(image=photo)
        except Exception as exc:
            # K1: a failed dynamic paint must not apply the new copy/numbers,
            # replace the view/photo or advance any rendered key.  Keep the old
            # image/view/text consistent and mark not-ok so the next tick does
            # a full retry render.
            self._log(f"anger chart refresh failed: {exc}")
            self._rendered_ok = False
            return
        # Install the in-memory photo reference only after all three steps
        # (render -> PhotoImage -> Label.configure) succeeded.
        self._anger_chart_photo = photo
        no_eligible = self._apply_anger_view(view)
        self._anger_display_position = float(self.slider_position)
        self._apply_anger_view_text(view, no_eligible)
        self._anger_display_view = view
        self._anger_display_from_cached_drag = False
        self._anger_display_model = model
        # Advance the rendered body signature from this same status/model/view
        # so the next tick() does not rebuild the whole page for data already
        # painted here.  Header/footer chrome is deliberately NOT claimed: if
        # this model changed chrome, the next tick updates it via the
        # lightweight path instead of repainting the body.
        unit_group = unit_models.unit_group_from_snapshot(model)
        raw_key = self._anger_body_key_from_view(view, model)
        self._rendered_ok = True
        self._store_body_key_cache(model, status.get("error"), self._effective_page(), raw_key)
        if unit_group == self._anger_unit_group and self._rendered_page == self._effective_page():
            self._rendered_body_key = raw_key
            # O2: legacy diagnostic mirror only.
            self._render_key = self._state_key_from_parts(
                self._rendered_page,
                self._rendered_body_key,
                self._rendered_chrome_key,
                model=model,
                error=status.get("error"),
            )
        # P0-05: no automatic preheat.  Only an explicit "调教AI" click starts
        # the pinned worker (see _anger_pilot_activate/_recapture).

    def _on_toggle_suppress(self, _event=None):
        if self._anger_chart_label is None:
            return "break"
        if self._anger_pilot_active:
            self._anger_pilot_exit(refresh=False)
        self._anger_preheat_invalidate()
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=True)
        # The old "归零~" demo and pacify mode are mutually exclusive: entering
        # suppress exits pacify (and clears its calmed tags).
        self.pacify_mode = False
        self.pacified_tags.clear()
        self.suppress_all = not self.suppress_all
        self.slider_position = 0.5
        self._refresh_anger_dynamic()
        return "break"

    def _on_entry_click(self, _event, kind: str, entry):
        was_pilot = bool(getattr(self, "_anger_pilot_active", False))
        was_cut = abs(float(self.slider_position) - 0.5) > 1e-12 or (
            isinstance(self._anger_view, dict) and self._anger_view.get("mode") in ("cut", "reinforce")
        )
        if was_pilot:
            self._anger_pilot_exit(refresh=False)
        self._anger_preheat_invalidate()
        # Typing a custom reinforcement preview is mutually exclusive with the
        # slider preview; park the knob back at the centre while editing.
        self.slider_position = 0.5
        self._begin_editing(kind, entry)
        # Leaving a pinned preview can change the displayed values even when
        # the knob was already centred (the live model may have advanced).
        if was_pilot or was_cut:
            self._refresh_anger_dynamic()
        return "break"

    def _on_custom_key(self, kind: str) -> None:
        """P0-06: debounce custom troop edits instead of repainting per key.

        The visible Entry value is parsed only at flush time; an invalid or
        unchanged value never costs a full chart render.  ``counts`` changes
        only when the single trailing timer fires (or Enter/focus-out flushes).
        """
        if self._editing_kind is None:
            return
        if self._closed:
            return
        self._cancel_custom_input_job()
        self._custom_input_pending = True
        try:
            self._custom_input_job = self.win.after(
                ANGER_CUSTOM_DEBOUNCE_MS, self._on_custom_input_debounce
            )
        except Exception:
            # A destroyed/withdrawn window must not trap the typed value.
            self._custom_input_job = None
            self._flush_custom_inputs()

    def _on_clear_custom(self) -> None:
        # Explicit clear is immediate: never flush the values that were about
        # to be replaced by zero.
        self._cancel_custom_input_job()
        if getattr(self, "_anger_pilot_active", False):
            self._anger_pilot_exit(refresh=False)
        self._anger_preheat_invalidate()
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=True)
        for kind in cm.ARMS:
            self.counts[kind] = 0
            var = self._anger_vars.get(kind)
            if var is not None:
                try:
                    var.set("0")
                except Exception:
                    pass
        self.slider_position = 0.5
        self.suppress_all = False
        self._refresh_anger_dynamic()

    # ----------------------------------------------------------- page 3: world
    def _build_world(self, body, model: dict) -> None:
        view = cm.world_strength_view(model, scope=self.world_scope)
        self._built_body_key = ("world", _canonical_key(view))
        if not view["available"]:
            self._build_unavailable(body, view["title"], view["message"])
            return
        self._world_view = view
        # The leaderboard paints its own midnight-and-gold title band
        # ("WORLD POWER INDEX · 世界兵力排行"), so no extra Tk heading is needed.
        # Default scope is the player's own view; the small grey caption at the
        # bottom switches to the global top 10 (and back).
        chart = charts.render_world_ranking(view, INNER_W, T)
        label, photo = self._photo_label(chart, body, width=INNER_W, height=chart.height)
        if photo is not None:
            self._photos.append(photo)
        self._world_chart_label = label
        self._world_chart_photo = photo
        self._world_chart_height = int(chart.height)
        label.pack(anchor="w", pady=(0, 0))
        label.bind("<Button-1>", self._on_world_chart_click)
        label.bind("<Motion>", self._on_world_chart_motion)
        label.bind("<Leave>", self._on_world_chart_leave)

    def _world_toggle_at(self, x: float, y: float) -> bool:
        """True when logical image coordinate (x, y) is on the footer caption."""
        height = int(self._world_chart_height or 0)
        if height <= 0:
            return False
        try:
            return bool(charts.world_scope_toggle_hit(x, y, INNER_W, height))
        except Exception:
            return False

    def _on_world_chart_click(self, event):
        if not self._world_toggle_at(event.x, event.y):
            return "break"
        return self._on_world_scope_toggle(event)

    def _on_world_chart_motion(self, event):
        label = self._world_chart_label
        if label is None:
            return
        try:
            label.configure(cursor="hand2" if self._world_toggle_at(event.x, event.y) else "")
        except Exception:
            pass

    def _on_world_chart_leave(self, _event=None):
        label = self._world_chart_label
        if label is None:
            return
        try:
            label.configure(cursor="")
        except Exception:
            pass

    def _on_world_scope_toggle(self, event=None):
        if self.page != "world":
            return "break"
        self.world_scope = (
            cm.WORLD_SCOPE_GLOBAL if self.world_scope != cm.WORLD_SCOPE_GLOBAL else cm.WORLD_SCOPE_PLAYER
        )
        self._safe_render()
        # Re-rendering rebuilds the image Label; keep the hand cursor while the
        # pointer is still over the footer caption so the control feels stable.
        label = self._world_chart_label
        if label is not None and event is not None:
            try:
                label.configure(cursor="hand2" if self._world_toggle_at(event.x, event.y) else "")
            except Exception:
                pass
        return "break"

    # ----------------------------------------------------------- page 4: guide
    def _build_guide(self, body, model: dict) -> None:
        guide = cm.guide_view(model)
        self._built_body_key = ("guide", _canonical_key(guide))
        # "星盘手札": one illustrated field-guide image.  Every word is read
        # from guide_view at render time; the unwired "详细说明（暂未接入）"
        # footer is painted by the renderer and has no click binding.
        chart = charts.render_guide_page(guide, INNER_W, T)
        label, photo = self._photo_label(chart, body, width=INNER_W, height=chart.height)
        if photo is not None:
            self._photos.append(photo)
        label.pack(anchor="w")

    # ------------------------------------------------------------- navigation
    def _select_page(self, page: str) -> None:
        if page not in PAGE_KEYS or page == self.page:
            return
        self._anger_preheat_invalidate()
        if self._editing_kind is not None:
            self._finish_editing(restore_focus=True)
        self.page = page
        self._other_expanded = False
        self._safe_render()
