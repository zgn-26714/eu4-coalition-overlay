"""Background polling and local backend autostart for the coalition card.

The overlay only talks HTTP to a loopback service.  When that service is not
reachable the poller can start the bundled Node backend itself; nothing here
depends on the DeepSeek Harness web server or its plugin system.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .applog import DEFAULT_MAX_BYTES, resolve_log_dir, rotate_file
from .coalition_model import CoalitionModelError, snapshot_signature, validate_snapshot


ROOT = Path(__file__).resolve().parent.parent
SERVICE_SCRIPT = ROOT / "eu4coalition" / "service.mjs"
DEFAULT_COALITION_API_URL = "http://127.0.0.1:8768/api/snapshot"


def _is_loopback(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host in {"127.0.0.1", "localhost", "::1"}


def _url_port(url: str) -> int:
    parsed = urlsplit(url)
    if parsed.port is not None:
        return int(parsed.port)
    return 443 if parsed.scheme == "https" else 80


def _readable_file(path: str | os.PathLike[str] | None) -> Path | None:
    if not path:
        return None
    candidate = Path(path)
    try:
        return candidate if candidate.is_file() else None
    except OSError:
        return None


def resolve_node() -> str | None:
    """Find a standalone Node executable (explicit env, bundled runtime, then PATH)."""
    candidates: list[str | os.PathLike[str] | None] = [
        os.environ.get("EU4_NODE"),
        ROOT / "runtime" / "node" / "node.exe",
        ROOT / "runtime" / "node" / "bin" / "node.exe",
    ]
    for candidate in candidates:
        file = _readable_file(candidate)
        if file is not None:
            return str(file)
    found = shutil.which("node")
    return found if found else None


class CoalitionPoller(threading.Thread):
    """Fetch the coalition snapshot into memory; never touches Tk."""

    def __init__(
        self,
        api_url: str,
        interval_ms: int,
        *,
        autostart_backend: bool,
        log,
        save_path: str | None = None,
        timeout_s: float = 35.0,
        node_path: str | None = None,
        game_dir: str | None = None,
        user_dir: str | None = None,
        log_event=None,
        log_dir: str | os.PathLike[str] | None = None,
    ) -> None:
        super().__init__(name="eu4-coalition-fetch", daemon=True)
        self.api_url = api_url
        self.interval = max(200, int(interval_ms)) / 1000.0
        self.autostart_backend = bool(autostart_backend)
        self.save_path = save_path
        self.timeout_s = float(timeout_s)
        self.node_path = node_path
        self.game_dir = game_dir
        self.user_dir = user_dir
        self.log_event = log_event
        self.log_dir = Path(log_dir) if log_dir else resolve_log_dir(None)
        self._log = log
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._model: dict | None = None
        self._error: dict | None = None
        self._last_success: float | None = None
        self._last_error_text = ""
        self._backend: subprocess.Popen | None = None
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _emit(self, level: str, event: str, message: str = "", **fields) -> None:
        if self.log_event is not None:
            try:
                self.log_event(level, event, message, **fields)
                return
            except Exception:
                pass
        try:
            self._log(message or event)
        except Exception:
            pass

    def _poll_backend_exit(self) -> None:
        backend = self._backend
        if backend is None:
            return
        try:
            returncode = backend.poll()
        except Exception:
            return
        if returncode is None:
            return
        self._backend = None
        self._emit(
            "WARNING",
            "poll.service_exited",
            "coalition service process exited",
            pid=getattr(backend, "pid", None),
            returncode=returncode,
            child_log=str(self.log_dir / "service.child.log"),
        )

    # ------------------------------------------------------------------ state
    def snapshot(self) -> dict | None:
        with self._lock:
            return self._model

    def status(self) -> dict:
        with self._lock:
            return {
                "error": dict(self._error) if self._error else None,
                "lastSuccess": self._last_success,
                "model": self._model,
            }

    # ------------------------------------------------------------------- fetch
    def _fetch(self) -> dict:
        request = urllib.request.Request(
            self.api_url,
            headers={"Accept": "application/json", "Cache-Control": "no-cache", "User-Agent": "eu4-overlay/2.0"},
        )
        try:
            with self._opener.open(request, timeout=self.timeout_s) as response:
                status = getattr(response, "status", 200)
                raw = response.read()
        except urllib.error.HTTPError as exc:
            body = b""
            try:
                body = exc.read()
            except Exception:
                pass
            code = ""
            try:
                payload = json.loads(body.decode("utf-8", "replace"))
                if isinstance(payload, dict) and isinstance(payload.get("error"), str):
                    code = payload["error"]
            except Exception:
                pass
            raise _ServiceHttpError(exc.code, code) from None
        if status != 200:
            raise _ServiceHttpError(status, "")
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise CoalitionModelError("snapshot payload is not an object")
        return validate_snapshot(payload)

    # ---------------------------------------------------------------- backend
    def _start_backend(self) -> None:
        if self._backend is not None:
            self._poll_backend_exit()
            if self._backend is not None:
                return
        if not self.autostart_backend or not _is_loopback(self.api_url):
            return
        if not SERVICE_SCRIPT.is_file():
            self._emit(
                "ERROR", "poll.service_script_missing",
                f"coalition service script not found: {SERVICE_SCRIPT}",
                path=str(SERVICE_SCRIPT),
            )
            return
        node = self.node_path or resolve_node()
        if not node:
            self._emit(
                "ERROR", "poll.node_missing",
                "coalition service needs Node; set EU4_NODE or pass --node-path",
                node_path=self.node_path, log_dir=str(self.log_dir),
            )
            return
        port = _url_port(self.api_url)
        command = [
            node, str(SERVICE_SCRIPT), "--port", str(port), "--host", "127.0.0.1",
            "--log-dir", str(self.log_dir),
        ]
        if self.save_path:
            command += ["--save", str(self.save_path)]
        if self.game_dir:
            command += ["--game-dir", str(self.game_dir)]
        if self.user_dir:
            command += ["--user-dir", str(self.user_dir)]
        env = dict(os.environ)
        env.setdefault("EU4_LOG_DIR", str(self.log_dir))
        bundled_python = ROOT / "runtime" / "python" / "python.exe"
        if bundled_python.is_file():
            env.setdefault("EU4_PYTHON", str(bundled_python))
        env.setdefault("PYTHONUTF8", "1")
        child_log = self.log_dir / "service.child.log"
        self._emit(
            "INFO", "poll.service_starting", "starting coalition service",
            node=node, port=port, log_dir=str(self.log_dir), child_log=str(child_log),
            save=self.save_path, game_dir=self.game_dir, user_dir=self.user_dir,
        )
        handle = None
        try:
            creationflags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
            try:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                if child_log.exists() and child_log.stat().st_size >= DEFAULT_MAX_BYTES:
                    rotate_file(child_log, DEFAULT_MAX_BYTES, 2)
                handle = open(child_log, "ab")
            except OSError as exc:
                self._emit(
                    "WARNING", "poll.child_log_unavailable",
                    "could not open service child log", path=str(child_log),
                    error=f"{type(exc).__name__}: {exc}",
                )
                handle = None
            try:
                self._backend = subprocess.Popen(
                    command,
                    cwd=str(ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=handle if handle is not None else subprocess.DEVNULL,
                    stderr=subprocess.STDOUT if handle is not None else subprocess.DEVNULL,
                    creationflags=creationflags,
                    env=env,
                )
            finally:
                if handle is not None:
                    handle.close()
            self._emit(
                "INFO", "poll.service_started",
                f"started coalition service pid={self._backend.pid} port={port} node={node}",
                pid=self._backend.pid, port=port, node=node, child_log=str(child_log),
            )
        except Exception as exc:  # pragma: no cover - depends on host environment
            self._emit(
                "ERROR", "poll.service_start_failed",
                f"could not start coalition service: {exc}",
                exc_type=type(exc).__name__, error=str(exc),
            )

    # -------------------------------------------------------------------- loop
    def _set_error(self, error: dict | None, text: str = "") -> None:
        with self._lock:
            self._error = error
        if text and text != self._last_error_text:
            self._emit(
                "WARNING", "poll.error", text,
                kind=(error or {}).get("kind"),
                status=(error or {}).get("status"),
                code=(error or {}).get("code"),
            )
        self._last_error_text = text

    def run(self) -> None:
        while not self._stop.is_set():
            self._poll_backend_exit()
            try:
                payload = self._fetch()
                now = time.time()
                with self._lock:
                    previous = self._model
                    # Keep object identity stable while the visible content is
                    # unchanged so the Tk loop does not rebuild widgets each poll.
                    if previous is None or snapshot_signature(previous) != snapshot_signature(payload):
                        self._model = payload
                    self._error = None
                    self._last_success = now
                if self._last_error_text:
                    self._emit("INFO", "poll.recovered", "coalition snapshot refreshed", previous_error=self._last_error_text)
                self._last_error_text = ""
            except _ServiceHttpError as exc:
                code = exc.code
                if code == "SAVE_NOT_FOUND":
                    message = "没有找到 EU4 存档"
                elif code == "NO_SAVE_FILES":
                    message = "存档目录中没有 .eu4 文件"
                elif code == "SAVE_WRITING":
                    message = "存档正在写入，稍后自动重试"
                else:
                    message = f"包围网服务读取存档失败（HTTP {exc.status}{' · ' + code if code else ''}）"
                self._set_error({"kind": "server", "status": exc.status, "code": code}, message)
            except CoalitionModelError as exc:
                self._set_error({"kind": "schema"}, f"coalition snapshot schema mismatch: {exc}")
            except Exception as exc:
                if isinstance(exc, urllib.error.URLError) or isinstance(exc, (ConnectionError, TimeoutError, OSError)):
                    self._start_backend()
                text = f"coalition snapshot fetch failed: {type(exc).__name__}: {exc}"
                self._set_error({"kind": "fetch"}, text)
            self._stop.wait(self.interval)

    def close(self) -> None:
        self._stop.set()
        backend = self._backend
        self._backend = None
        if backend is not None and backend.poll() is None:
            self._emit("INFO", "poll.service_stopping", "stopping coalition service", pid=getattr(backend, "pid", None))
            try:
                backend.terminate()
            except Exception:
                pass
            try:
                backend.wait(timeout=2.0)
            except Exception:
                try:
                    backend.kill()
                except Exception:
                    pass


class _ServiceHttpError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(f"HTTP {status} {code}".strip())
        self.status = int(status)
        self.code = code
