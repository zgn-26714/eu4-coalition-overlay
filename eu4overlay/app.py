"""Native Windows always-on-top overlay for the EU4 coalition watch card.

The development/religion dashboard is intentionally detached from this tool.
It now lives in ``standalone/eu4dev_dashboard/`` for a future independent
application.  This module starts only the coalition poller (Node service on
loopback 8768) and the interactive four-page :class:`CoalitionCard`; it never
starts, reads from, or displays the old eu4dev/8765 service.

The card starts hidden.  The global hotkeys F8 (show/hide) and Ctrl+Alt+Q
(exit) drive it through the same small action queue as before.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import queue
import re
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

from . import __version__
from .applog import get_logger, resolve_log_dir
from .coalition_api import CoalitionPoller, DEFAULT_COALITION_API_URL
from .coalition_card import CoalitionCard
from .hotkeys import HotkeyListener, parse_hotkey


ROOT = Path(__file__).resolve().parent.parent
APP_TITLE = "EU4 Coalition Overlay"
WINDOW_CLASS = "EU4CoalitionOverlay"
DEFAULT_TOGGLE_KEY = "F8"
DEFAULT_QUIT_KEY = "Ctrl+Alt+Q"
# Kept for compatibility with stop-overlay.cmd and existing deployments: the
# PID/mutex name is an internal launcher detail and is not a dashboard page.
DEFAULT_INSTANCE_ID = "eu4_development_overlay"
CHROMA = "#010203"

ERROR_ALREADY_EXISTS = 183


def _temp_path(name: str) -> Path:
    return Path(tempfile.gettempdir()) / name


def log_message(message: str, *, log_file: Path | None = None) -> None:
    """Backward-compatible best-effort wrapper around the rotating app logger."""
    from .applog import log_message as _log_message

    _log_message(str(message), log_file=log_file)


def _set_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class SingleInstance:
    def __init__(self, instance_id: str) -> None:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", instance_id) or DEFAULT_INSTANCE_ID
        self.safe = safe
        self.mutex = None
        self.pid_file = _temp_path(f"{safe}.pid")

    def acquire(self) -> bool:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, f"Local\\EU4DevelopmentOverlay_{self.safe}")
        error = ctypes.get_last_error()
        if not handle:
            return True
        if error == ERROR_ALREADY_EXISTS:
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass
            return False
        self.mutex = handle
        try:
            self.pid_file.write_text(str(os.getpid()), encoding="ascii")
        except OSError:
            pass
        return True

    def release(self) -> None:
        try:
            if self.pid_file.exists() and self.pid_file.read_text(encoding="ascii").strip() == str(os.getpid()):
                self.pid_file.unlink()
        except OSError:
            pass
        if self.mutex:
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(self.mutex)
            except Exception:
                pass
            self.mutex = None


class CoalitionHost:
    """Hidden Tk root + hotkey action loop for the single coalition card."""

    def __init__(
        self,
        args: argparse.Namespace,
        poller: CoalitionPoller,
        actions: "queue.Queue[str]",
        log: callable,
        previous_foreground: int = 0,
    ) -> None:
        import tkinter as tk

        self.tk = tk
        self.args = args
        self.poller = poller
        self.actions = actions
        self._log = log
        self._closed = False
        self._previous_foreground = int(previous_foreground or 0)

        self.root = tk.Tk(className=WINDOW_CLASS)
        self.root.title(APP_TITLE)
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.configure(bg=CHROMA, highlightthickness=0, bd=0)
        try:
            self.root.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.card = CoalitionCard(self.root, args, poller, log)
        self._restore_foreground_after_hidden_start()
        self.root.after(35, self._tick)

    @property
    def visible(self) -> bool:
        return bool(self.card.visible)

    def _restore_foreground_after_hidden_start(self) -> None:
        """Undo foreground activation possibly caused by hidden Tk startup."""
        previous = self._previous_foreground
        if not previous:
            return
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.SetForegroundWindow.argtypes = [wintypes.HWND]
            user32.SetForegroundWindow.restype = wintypes.BOOL
            current = int(user32.GetForegroundWindow() or 0)
            ours = {int(self.root.winfo_id()), int(self.card.hwnd)}
            if current in ours:
                user32.SetForegroundWindow(wintypes.HWND(previous))
                if int(user32.GetForegroundWindow() or 0) in ours:
                    self._log("hidden startup could not restore previous foreground")
                else:
                    self._log("hidden startup restored previous foreground")
        except Exception:
            pass

    # --------------------------------------------------------------- visibility
    def show(self) -> None:
        if not self._closed:
            self.card.show()

    def hide(self) -> None:
        if not self._closed:
            self.card.hide()

    def toggle(self) -> None:
        if self._closed:
            return
        if self.card.visible:
            self.card.hide()
        else:
            self.card.show()

    # ------------------------------------------------------------------- loop
    def _tick(self) -> None:
        if self._closed:
            return
        while True:
            try:
                action = self.actions.get_nowait()
            except queue.Empty:
                break
            if action == "quit":
                self._shutdown()
                return
            if action == "toggle":
                try:
                    self.toggle()
                except Exception as exc:
                    self._log(f"coalition toggle failed: {type(exc).__name__}: {exc}")
        try:
            self.card.tick()
        except Exception as exc:
            self._log(f"coalition tick failed: {type(exc).__name__}: {exc}")
        try:
            self.root.after(40, self._tick)
        except Exception:
            pass

    def _shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.card.close()
        except Exception:
            pass
        try:
            self.root.withdraw()
        except Exception:
            pass
        try:
            self.root.after_idle(self.root.quit)
        except Exception:
            pass

    def close(self) -> None:
        if self._closed:
            # _shutdown already requested quit; still make sure the Tk root is
            # gone when main() reaches its finally block.
            try:
                self.root.destroy()
            except Exception:
                pass
            return
        self._closed = True
        try:
            self.card.close()
        except Exception:
            pass
        try:
            self.root.withdraw()
            self.root.destroy()
        except Exception:
            pass


# --------------------------------------------------------------------------- CLI
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m eu4overlay",
        description="EU4 游戏内浮窗：仅包围网观察（四页；F8 显示/隐藏，Ctrl+Alt+Q 退出）",
    )
    parser.add_argument(
        "--coalition-api-url",
        default=os.environ.get("EU4_COALITION_OVERLAY_URL", DEFAULT_COALITION_API_URL),
        help="包围网快照地址（默认 http://127.0.0.1:8768/api/snapshot）",
    )
    parser.add_argument("--coalition-poll-ms", type=int, default=1000, help="包围网快照轮询间隔（毫秒，默认 1000）")
    parser.add_argument("--coalition-alpha", type=float, default=1.0, help="包围网卡片不透明度（默认 1.0；可设 0.94 等）")
    parser.add_argument("--coalition-x", type=int, default=None, help="包围网卡片左上角 X（默认靠屏幕右上角）")
    parser.add_argument("--coalition-y", type=int, default=None, help="包围网卡片左上角 Y（默认使用 --margin-y）")
    parser.add_argument("--x", type=int, default=None, help="--coalition-x 的别名")
    parser.add_argument("--y", type=int, default=None, help="--coalition-y 的别名")
    parser.add_argument("--margin-x", type=int, default=24, help="默认靠右时距屏幕右缘的像素数（默认 24）")
    parser.add_argument("--margin-y", type=int, default=92, help="默认顶部距屏幕顶端的像素数（默认 92）")
    parser.add_argument("--save", default=None, help="传给包围网服务的 EU4 存档路径或目录（默认自动寻找最新存档）")
    parser.add_argument("--game-dir", default=None, help="EU4 游戏安装目录（默认通过 Steam 自动发现；兼容 EU4_GAME_DIR）")
    parser.add_argument("--user-dir", default=None, help="EU4 用户数据目录（默认通过 Windows Documents 自动发现；兼容 EU4_USER_DIR）")
    parser.add_argument("--log-dir", default=None, help="本地日志目录（默认 LOCALAPPDATA 下 EU4CoalitionOverlay\\logs；兼容 EU4_LOG_DIR）")
    parser.add_argument("--node-path", default=None, help="启动包围网服务所用的 node.exe（默认自动查找随包运行时）")
    parser.add_argument("--toggle-key", default=os.environ.get("EU4_OVERLAY_TOGGLE_KEY", DEFAULT_TOGGLE_KEY))
    parser.add_argument("--quit-key", default=os.environ.get("EU4_OVERLAY_QUIT_KEY", DEFAULT_QUIT_KEY))
    parser.add_argument("--show", action="store_true", help="启动后先显示（默认隐藏，等待热键）")
    parser.add_argument("--no-autostart", action="store_true", help="包围网 API 不可达时不自动启动本地 Node 服务（测试/mock 用）")
    parser.add_argument("--instance-id", default=DEFAULT_INSTANCE_ID, help="单实例/PID 文件标识（测试隔离用）")
    parser.add_argument("--exit-after-ms", type=int, default=0, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    log_dir = resolve_log_dir(args.log_dir)
    args.log_dir = str(log_dir)
    logger = get_logger(log_dir)
    if args.coalition_x is None and args.x is not None:
        args.coalition_x = args.x
    if args.coalition_y is None and args.y is not None:
        args.coalition_y = args.y

    # Validate hotkey strings early so bad arguments fail loudly in a console
    # start instead of producing a silent non-working overlay.
    try:
        parse_hotkey(args.toggle_key)
        parse_hotkey(args.quit_key)
    except ValueError as exc:
        logger.error("hotkey.invalid", str(exc), toggle=args.toggle_key, quit=args.quit_key)
        print(f"无效热键：{exc}", file=sys.stderr)
        return 2

    instance = SingleInstance(args.instance_id)
    if not instance.acquire():
        logger.info("app.already_running", "another overlay instance holds the mutex", instance_id=args.instance_id)
        return 0

    # Record the foreground window before Tk initialization; creating the Tk
    # root can briefly activate it even though we immediately withdraw it.
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        previous_foreground = int(user32.GetForegroundWindow() or 0)
    except Exception:
        previous_foreground = 0

    _set_dpi_awareness()
    actions: "queue.Queue[str]" = queue.Queue()
    logger.info(
        "app.start",
        f"starting pid={os.getpid()} coalition_api={args.coalition_api_url}",
        pid=os.getpid(),
        version=__version__,
        log_dir=str(log_dir),
        log_file=str(logger.path),
        python=sys.executable,
        save=args.save,
        game_dir=args.game_dir,
        user_dir=args.user_dir,
        node_path=args.node_path,
        toggle=args.toggle_key,
        quit=args.quit_key,
    )

    poller = CoalitionPoller(
        args.coalition_api_url,
        args.coalition_poll_ms,
        autostart_backend=not args.no_autostart,
        log=logger.__call__,
        log_event=logger.log,
        save_path=args.save,
        node_path=args.node_path,
        game_dir=args.game_dir,
        user_dir=args.user_dir,
        log_dir=str(log_dir),
    )
    listener: HotkeyListener | None = None
    host: CoalitionHost | None = None
    try:
        listener = HotkeyListener(
            [("toggle", args.toggle_key), ("quit", args.quit_key)], actions, logger.__call__
        ).start()
        poller.start()
        host = CoalitionHost(args, poller, actions, logger.__call__, previous_foreground=previous_foreground)
        if args.show:
            host.show()
        if listener.errors:
            logger.warning("hotkey.registration_errors", "hotkey registration errors", errors=" | ".join(listener.errors))
        if args.exit_after_ms > 0:
            host.root.after(int(args.exit_after_ms), host._shutdown)
        host.root.mainloop()
    except Exception as exc:  # keep a traceback in the log when launched under pythonw
        try:
            import traceback

            detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        except Exception:
            detail = ""
        logger.error("app.fatal", f"{type(exc).__name__}: {exc}", exc_type=type(exc).__name__, exc_message=str(exc), traceback=detail)
        return 1
    finally:
        if listener is not None:
            listener.stop()
        poller.close()
        if host is not None:
            try:
                host.close()
            except Exception:
                pass
        instance.release()
        logger.info("app.stop", "overlay stopped", pid=os.getpid())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
