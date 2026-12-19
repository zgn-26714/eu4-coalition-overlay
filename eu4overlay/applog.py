"""Small, dependency-free rotating logs for the standalone overlay.

Only the Python standard library is imported here so the package entry point
can record early import/setup failures before Pillow, NumPy or Tk are loaded.
Logging is strictly local and best-effort: a full disk, read-only folder or
race with another process must never take the overlay down.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from typing import Any, Mapping

LOG_APP_DIR = "EU4CoalitionOverlay"
LOG_SUBDIR = "logs"
OVERLAY_LOG_NAME = "overlay.log"
BOOTSTRAP_LOG_NAME = "bootstrap.log"
DEFAULT_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_BACKUPS = 3
_FIELD_LIMIT = 8000
_NEEDS_QUOTING = re.compile(r'[\s="]')


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def default_log_dir(env: Mapping[str, str] | None = None) -> Path:
    """Per-user writable log directory; no drive letter or user name is hard-coded."""
    source = _env(env)
    local = source.get("LOCALAPPDATA")
    if local:
        return Path(local) / LOG_APP_DIR / LOG_SUBDIR
    temp = source.get("TEMP") or source.get("TMP") or tempfile.gettempdir()
    return Path(temp) / LOG_APP_DIR / LOG_SUBDIR


def resolve_log_dir(explicit: str | os.PathLike[str] | None = None, env: Mapping[str, str] | None = None) -> Path:
    """CLI --log-dir > EU4_LOG_DIR > %LOCALAPPDATA% fallback."""
    if explicit is not None and str(explicit).strip():
        return Path(str(explicit).strip()).expanduser()
    source = _env(env)
    configured = source.get("EU4_LOG_DIR")
    if configured and configured.strip():
        return Path(configured.strip()).expanduser()
    return default_log_dir(source)


def _clean(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        try:
            value = json.dumps(list(value), ensure_ascii=False)
        except Exception:
            value = str(list(value))
    elif isinstance(value, Mapping):
        try:
            value = json.dumps(dict(value), ensure_ascii=False, default=str)
        except Exception:
            value = str(dict(value))
    text = str(value)
    text = text.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
    if len(text) > _FIELD_LIMIT:
        text = text[:_FIELD_LIMIT] + "…"
    return text


def _field_value(value: Any) -> str:
    if isinstance(value, (list, tuple, Mapping)):
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except Exception:
            text = str(value)
        text = text.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
        if len(text) > _FIELD_LIMIT:
            text = text[:_FIELD_LIMIT] + "…"
        return text
    text = _clean(value)
    if not text or _NEEDS_QUOTING.search(text):
        return json.dumps(text, ensure_ascii=False)
    return text


def format_line(
    level: str,
    component: str,
    event: str,
    message: str = "",
    fields: Mapping[str, Any] | None = None,
    when: _dt.datetime | None = None,
) -> str:
    stamp = (when or _dt.datetime.now().astimezone()).isoformat(timespec="milliseconds")
    parts = [stamp, f"[{str(level).upper()}]", f"[{component}]", str(event)]
    text = _clean(message)
    if text:
        parts.append(text)
    for key, value in (fields or {}).items():
        if value is None:
            continue
        parts.append(f"{key}={_field_value(value)}")
    return " ".join(parts)


def rotate_file(path: Path, max_bytes: int = DEFAULT_MAX_BYTES, backups: int = DEFAULT_BACKUPS) -> None:
    """Rename the current file to .1 and shift older files up to .backups."""
    path = Path(path)
    if backups <= 0:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return
    for index in range(backups, 1, -1):
        source = Path(f"{path}.{index - 1}")
        if source.exists():
            os.replace(source, Path(f"{path}.{index}"))
    if path.exists():
        os.replace(path, Path(f"{path}.1"))


class RotatingLogger:
    """Append-only line logger with size-based local rotation."""

    def __init__(
        self,
        log_dir: str | os.PathLike[str],
        filename: str = OVERLAY_LOG_NAME,
        component: str = "overlay",
        *,
        max_bytes: int = DEFAULT_MAX_BYTES,
        backups: int = DEFAULT_BACKUPS,
    ) -> None:
        self.log_dir = Path(log_dir)
        self.filename = filename
        self.path = self.log_dir / filename
        self.component = component
        self.max_bytes = max(256, int(max_bytes))
        self.backups = max(0, int(backups))
        self._lock = threading.RLock()
        self.last_error: str | None = None

    def write(self, level: str, event: str, message: str = "", **fields: Any) -> None:
        line = format_line(level, self.component, event, message, fields)
        payload = (line + "\n").encode("utf-8")
        with self._lock:
            try:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                size = self.path.stat().st_size if self.path.exists() else 0
                if size > 0 and size + len(payload) > self.max_bytes:
                    rotate_file(self.path, self.max_bytes, self.backups)
                with open(self.path, "a", encoding="utf-8", newline="") as handle:
                    handle.write(line + "\n")
                self.last_error = None
            except Exception as exc:  # logging must never break the app
                self.last_error = f"{type(exc).__name__}: {exc}"

    def log(self, level: str, event: str, message: str = "", **fields: Any) -> None:
        self.write(level, event, message, **fields)

    def __call__(self, message: str, *, level: str = "INFO", event: str = "overlay", **fields: Any) -> None:
        self.write(level, event, str(message), **fields)

    def debug(self, event: str, message: str = "", **fields: Any) -> None:
        self.write("DEBUG", event, message, **fields)

    def info(self, event: str, message: str = "", **fields: Any) -> None:
        self.write("INFO", event, message, **fields)

    def warning(self, event: str, message: str = "", **fields: Any) -> None:
        self.write("WARNING", event, message, **fields)

    warn = warning

    def error(self, event: str, message: str = "", **fields: Any) -> None:
        self.write("ERROR", event, message, **fields)


_LOGGERS: dict[tuple[str, str, str, int, int], RotatingLogger] = {}
_LOGGERS_LOCK = threading.Lock()


def get_logger(
    log_dir: str | os.PathLike[str] | None = None,
    *,
    filename: str = OVERLAY_LOG_NAME,
    component: str = "overlay",
    max_bytes: int = DEFAULT_MAX_BYTES,
    backups: int = DEFAULT_BACKUPS,
) -> RotatingLogger:
    directory = resolve_log_dir(log_dir)
    key = (os.path.normcase(str(directory)), filename, component, int(max_bytes), int(backups))
    with _LOGGERS_LOCK:
        logger = _LOGGERS.get(key)
        if logger is None:
            logger = RotatingLogger(directory, filename, component, max_bytes=max_bytes, backups=backups)
            _LOGGERS[key] = logger
        return logger


def log_message(message: str, *, log_file: str | os.PathLike[str] | None = None, log_dir: str | os.PathLike[str] | None = None) -> None:
    """Backward-compatible helper: write one human-readable overlay entry."""
    if log_file is None:
        get_logger(log_dir).info("overlay.message", str(message))
        return
    path = Path(log_file)
    RotatingLogger(path.parent, path.name, "overlay").info("overlay.message", str(message))


def write_bootstrap_failure(exc: BaseException) -> Path | None:
    """Record an import/setup failure before the normal overlay logger starts."""
    try:
        logger = get_logger(filename=BOOTSTRAP_LOG_NAME, component="bootstrap")
        detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        logger.error(
            "bootstrap.import_failed",
            f"{type(exc).__name__}: {exc}",
            traceback=detail,
            python=sys.executable,
        )
        return logger.path if logger.last_error is None else None
    except Exception:
        return None


__all__ = [
    "BOOTSTRAP_LOG_NAME",
    "DEFAULT_BACKUPS",
    "DEFAULT_MAX_BYTES",
    "OVERLAY_LOG_NAME",
    "RotatingLogger",
    "default_log_dir",
    "format_line",
    "get_logger",
    "log_message",
    "resolve_log_dir",
    "rotate_file",
    "write_bootstrap_failure",
]
