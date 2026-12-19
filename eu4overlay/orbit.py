"""Turntable state for the interactive 3D strength ring (pure Python, no Tk).

The card feeds pointer/tick events into :class:`OrbitState`; the renderer only
receives ``(yaw, elev)``.  Keeping the motion logic separate makes the
feel of the drag, inertia, auto-rotation and double-click reset testable
without creating a window.

Angles are radians.  ``yaw`` spins the ring around its own axis; ``elev`` is
the camera elevation above the ring plane (0 = edge-on, pi/2 = top-down).
"""

from __future__ import annotations

import math

DEFAULT_ELEV = math.radians(52.0)
MIN_ELEV = math.radians(12.0)
MAX_ELEV = math.radians(88.0)

YAW_PER_PX = 0.0115       # radians of spin per horizontal pixel dragged
ELEV_PER_PX = 0.0055      # radians of tilt per vertical pixel dragged
MAX_INERTIA = 5.0         # rad/s
AUTO_SPEED = 0.24         # rad/s (~13.7 deg/s): a calm showcase turn
IDLE_RESUME = 1.15        # seconds after the last interaction before auto-turn
SPIN_DOWN = 5.5           # how quickly motion settles when hovered / released


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class OrbitState:
    """Yaw/elevation plus drag inertia and a gentle idle auto-rotation."""

    def __init__(
        self,
        yaw: float = 0.0,
        elev: float = DEFAULT_ELEV,
        *,
        auto_speed: float = AUTO_SPEED,
        idle_resume: float = IDLE_RESUME,
        start_yaw: float | None = None,
    ) -> None:
        self.yaw = float(start_yaw if start_yaw is not None else yaw)
        self.elev = _clamp(float(elev), MIN_ELEV, MAX_ELEV)
        self.auto_speed = float(auto_speed)
        self.idle_resume = float(idle_resume)
        self.vel = self.auto_speed
        self.dragging = False
        self.hovering = False
        self.dragged = False
        self.resetting = False
        self._reset_t = 0.0
        self._reset_from = (self.yaw, self.elev)
        self._reset_to = (self.yaw, DEFAULT_ELEV)
        self._last_x = 0.0
        self._last_y = 0.0
        self._last_t = 0.0
        self._last_interaction = -1e9
        self._accum_dx = 0.0

    # ------------------------------------------------------------------ tick
    def tick(self, now: float) -> bool:
        """Advance the state; returns True when the pose changed."""
        if self._last_t == 0.0:
            self._last_t = now
            return False
        dt = _clamp(now - self._last_t, 0.0, 0.1)
        self._last_t = now
        if self.resetting:
            self._reset_t = min(1.0, self._reset_t + dt / 0.42)
            # easeOutCubic
            k = 1.0 - (1.0 - self._reset_t) ** 3
            self.yaw = self._reset_from[0] + (self._reset_to[0] - self._reset_from[0]) * k
            self.elev = self._reset_from[1] + (self._reset_to[1] - self._reset_from[1]) * k
            self.vel = 0.0
            if self._reset_t >= 1.0:
                self.resetting = False
                self.yaw = self._reset_to[0]
                self.elev = self._reset_to[1]
                self._last_interaction = now
            return True
        if self.dragging:
            return False
        idle_for = now - self._last_interaction
        want_auto = (not self.hovering) and idle_for >= self.idle_resume
        target = self.auto_speed if want_auto else 0.0
        # Exponential settle: quick when stopping for hover, lazy when resuming.
        rate = SPIN_DOWN if target == 0.0 else 1.6
        self.vel += (target - self.vel) * (1.0 - math.exp(-rate * dt))
        if abs(self.vel) < 1e-4 and target == 0.0:
            self.vel = 0.0
            return False
        self.yaw += self.vel * dt
        return abs(self.vel) > 1e-4

    def animating(self, now: float) -> bool:
        """Whether a frame would change the pose right now."""
        return bool(self.dragging or self.resetting or abs(self.vel) > 1e-3)

    # ----------------------------------------------------------- interactions
    def begin_drag(self, x: float, y: float, now: float) -> None:
        self.resetting = False
        self.dragging = True
        self.dragged = False
        self.hovering = False
        self.vel = 0.0
        self._last_x = float(x)
        self._last_y = float(y)
        self._last_t = now
        self._accum_dx = 0.0
        self._last_interaction = now

    def drag(self, x: float, y: float, now: float) -> bool:
        if not self.dragging:
            return False
        dx = float(x) - self._last_x
        dy = float(y) - self._last_y
        dt = _clamp(now - self._last_t, 1e-3, 0.08)
        self._last_x = float(x)
        self._last_y = float(y)
        self._last_t = now
        if abs(dx) + abs(dy) > 0.5:
            self.dragged = True
        self.yaw += dx * YAW_PER_PX
        # Drag down -> look more from above (the ring tilts down with the
        # pointer); drag up -> flatter, more side-on.
        self.elev = _clamp(self.elev + dy * ELEV_PER_PX, MIN_ELEV, MAX_ELEV)
        instant = _clamp((dx * YAW_PER_PX) / dt, -MAX_INERTIA, MAX_INERTIA)
        self.vel = 0.55 * self.vel + 0.45 * instant
        self._last_interaction = now
        return True

    def end_drag(self, now: float) -> None:
        if not self.dragging:
            return
        self.dragging = False
        self._last_interaction = now
        if not self.dragged:
            self.vel = 0.0
        else:
            self.vel = _clamp(self.vel, -MAX_INERTIA, MAX_INERTIA)
        if abs(self.vel) > MAX_INERTIA:
            self.vel = math.copysign(MAX_INERTIA, self.vel)

    def cancel_drag(self) -> None:
        self.dragging = False
        self.vel = 0.0

    def set_hover(self, hovering: bool, now: float) -> None:
        if hovering == self.hovering:
            return
        self.hovering = bool(hovering)
        if not hovering:
            # Leaving the ring: show the feature again after the idle delay.
            self._last_interaction = now

    def poke(self, now: float) -> None:
        """Note non-drag activity (e.g. a click selection) so auto-turn waits."""
        self._last_interaction = now
        self.resetting = False

    def reset(self, now: float, *, animate: bool = True) -> None:
        """Return to the hero pose. Yaw goes to the nearest full turn."""
        self.dragging = False
        self.hovering = False
        nearest = round(self.yaw / (2.0 * math.pi)) * (2.0 * math.pi)
        if animate:
            self.resetting = True
            self._reset_t = 0.0
            self._reset_from = (self.yaw, self.elev)
            self._reset_to = (nearest, DEFAULT_ELEV)
            self.vel = 0.0
        else:
            self.resetting = False
            self.yaw = nearest
            self.elev = DEFAULT_ELEV
            self.vel = 0.0
        self._last_interaction = now
