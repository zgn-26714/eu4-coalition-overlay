"""Global Windows hotkeys via ``RegisterHotKey`` (no third-party modules)."""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable


MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

_MODIFIERS = {
    "ALT": MOD_ALT,
    "CTRL": MOD_CONTROL,
    "CONTROL": MOD_CONTROL,
    "SHIFT": MOD_SHIFT,
    "WIN": MOD_WIN,
    "WINDOWS": MOD_WIN,
    "SUPER": MOD_WIN,
}
_NAMED_KEYS = {
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "TAB": 0x09,
    "SPACE": 0x20,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "BACKSPACE": 0x08,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "DEL": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Parse ``F8`` or ``Ctrl+Alt+Q`` into ``(modifiers, virtual_key)``.

    Raises ``ValueError`` for anything not understood. We only need the usual
    letter/digit/function/navigation keys so the syntax stays predictable.
    """
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("hotkey must be a non-empty string")
    parts = [p.strip().upper() for p in spec.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError(f"empty hotkey: {spec!r}")
    key = parts[-1]
    modifiers = 0
    for modifier in parts[:-1]:
        if modifier not in _MODIFIERS:
            raise ValueError(f"unknown modifier {modifier!r} in {spec!r}")
        modifiers |= _MODIFIERS[modifier]

    if len(key) == 1 and "A" <= key <= "Z":
        vk = ord(key)
    elif len(key) == 1 and "0" <= key <= "9":
        vk = ord(key)
    elif key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    elif key in _NAMED_KEYS:
        vk = _NAMED_KEYS[key]
    else:
        raise ValueError(f"unknown key {key!r} in {spec!r}")
    return modifiers, vk


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


class HotkeyListener:
    """Own a dedicated Win32 message loop for global hotkeys.

    ``actions`` is a list of ``(action_name, hotkey_spec)``. Pressed hotkeys
    are put into ``queue`` for the Tk main thread; this thread never touches Tk.
    """

    def __init__(
        self,
        actions: list[tuple[str, str]],
        queue: "object",
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.actions = actions
        self.queue = queue
        self.log = log or (lambda _message: None)
        self.ready = threading.Event()
        self.errors: list[str] = []
        self._thread_id: int | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> "HotkeyListener":
        self._thread = threading.Thread(target=self._run, name="eu4-overlay-hotkeys", daemon=True)
        self._thread.start()
        self.ready.wait(2.0)
        return self

    def stop(self) -> None:
        if self._thread is None:
            return
        thread_id = self._thread_id
        if thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        self._thread.join(timeout=1.5)

    def _run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ctypes.POINTER(_MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = ctypes.c_int
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        self._thread_id = int(kernel32.GetCurrentThreadId())
        registered: list[int] = []
        try:
            for index, (action, spec) in enumerate(self.actions, start=1):
                try:
                    modifiers, vk = parse_hotkey(spec)
                except ValueError as exc:
                    self.errors.append(f"{action}: {exc}")
                    self.log(f"hotkey '{spec}' invalid: {exc}")
                    continue
                if not user32.RegisterHotKey(None, index, modifiers | MOD_NOREPEAT, vk):
                    error_code = ctypes.get_last_error()
                    message = f"{action}: RegisterHotKey({spec}) failed (Windows error {error_code})"
                    self.errors.append(message)
                    self.log(message)
                    continue
                registered.append(index)
            self.ready.set()
            if not registered:
                return
            msg = _MSG()
            while True:
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                if msg.message == WM_HOTKEY:
                    index = int(msg.wParam)
                    if 1 <= index <= len(self.actions):
                        try:
                            self.queue.put(self.actions[index - 1][0])
                        except Exception:
                            break
        finally:
            for index in registered:
                try:
                    user32.UnregisterHotKey(None, index)
                except Exception:
                    pass
            self.ready.set()
