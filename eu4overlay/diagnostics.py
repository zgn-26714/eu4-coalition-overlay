"""Collect local, support-safe diagnostics into a ZIP (no saves or memory data)."""

from __future__ import annotations

import argparse
import datetime as _dt
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from . import __version__
from .applog import (
    BOOTSTRAP_LOG_NAME,
    OVERLAY_LOG_NAME,
    resolve_log_dir,
)

ROOT = Path(__file__).resolve().parent.parent
LOG_NAMES = (
    OVERLAY_LOG_NAME,
    BOOTSTRAP_LOG_NAME,
    "service.log",
    "service.child.log",
    "runtime.log",
    "discovery.log",
)


def _read_commit(root: Path) -> str | None:
    try:
        git_dir = root / ".git"
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            return (git_dir / ref).read_text(encoding="utf-8").strip()
        return head or None
    except OSError:
        return None


def _run_version(command: list[str], timeout: float = 5.0) -> str | None:
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = (completed.stdout or "").strip().splitlines()
        return output[0].strip() if output else None
    except Exception:
        return None


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except Exception:
        return None


def environment_summary(root: Path = ROOT, log_dir: Path | None = None) -> dict[str, Any]:
    node_exe = root / "runtime" / "node" / "node.exe"
    if not node_exe.is_file():
        found = shutil.which("node")
        node_exe = Path(found) if found else None
    node_version = _run_version([str(node_exe), "--version"]) if node_exe else None
    try:
        import tkinter

        tk_version = str(tkinter.TkVersion)
    except Exception:
        tk_version = None
    return {
        "generatedAt": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "toolVersion": __version__,
        "gitCommit": _read_commit(root),
        "root": str(root),
        "logDir": str(log_dir) if log_dir else None,
        "python": {
            "version": sys.version.split()[0],
            "executable": sys.executable,
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "tk": tk_version,
        "packages": {
            "pillow": _package_version("pillow"),
            "numpy": _package_version("numpy"),
        },
        "node": {"version": node_version, "executable": str(node_exe) if node_exe else None},
    }


def health_summary(url: str = "http://127.0.0.1:8768/api/health", timeout: float = 1.5) -> dict[str, Any]:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=timeout) as response:
            raw = response.read(65536).decode("utf-8", "replace")
            try:
                body = json.loads(raw)
            except Exception:
                body = raw
            return {"ok": True, "status": getattr(response, "status", 200), "url": url, "body": body}
    except Exception as exc:
        return {"ok": False, "url": url, "error": f"{type(exc).__name__}: {exc}"}


def path_summary(root: Path = ROOT, timeout: float = 25.0) -> dict[str, Any]:
    node_exe = root / "runtime" / "node" / "node.exe"
    if not node_exe.is_file():
        found = shutil.which("node")
        node_exe = Path(found) if found else None
    service = root / "eu4coalition" / "service.mjs"
    if node_exe is None or not service.is_file():
        return {"ok": False, "error": "Node executable or service.mjs not found"}
    try:
        completed = subprocess.run(
            [str(node_exe), str(service), "--diagnose"],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        )
        if completed.returncode != 0:
            return {"ok": False, "returncode": completed.returncode, "error": (completed.stderr or "").strip()[-4000:]}
        text = (completed.stdout or "").strip()
        return {"ok": True, "data": json.loads(text)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _redaction_pairs(env: dict[str, str]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for name, token in (
        ("USERPROFILE", "%USERPROFILE%"),
        ("LOCALAPPDATA", "%LOCALAPPDATA%"),
        ("APPDATA", "%APPDATA%"),
        ("TEMP", "%TEMP%"),
        ("TMP", "%TMP%"),
        ("USERNAME", "%USERNAME%"),
        ("COMPUTERNAME", "%COMPUTERNAME%"),
    ):
        value = env.get(name)
        if value and len(value.strip()) >= 3:
            pairs.append((value.strip(), token))
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return pairs


def redact_text(text: str, env: dict[str, str] | None = None) -> str:
    pairs = _redaction_pairs(os.environ if env is None else env)
    result = text
    for value, token in pairs:
        result = re.sub(re.escape(value), lambda _match, replacement=token: replacement, result, flags=re.IGNORECASE)
    return result


def redact_value(value: Any, env: dict[str, str] | None = None) -> Any:
    if isinstance(value, str):
        return redact_text(value, env)
    if isinstance(value, list):
        return [redact_value(item, env) for item in value]
    if isinstance(value, dict):
        return {key: redact_value(item, env) for key, item in value.items()}
    return value


def collect_log_files(log_dir: Path) -> list[Path]:
    files: list[Path] = []
    if not log_dir.is_dir():
        return files
    for entry in sorted(log_dir.iterdir(), key=lambda path: path.name.lower()):
        if not entry.is_file():
            continue
        if entry.name in LOG_NAMES or any(entry.name.startswith(f"{name}.") for name in LOG_NAMES):
            files.append(entry)
    return files


def create_bundle(
    *,
    root: Path = ROOT,
    log_dir: str | os.PathLike[str] | None = None,
    out_dir: str | os.PathLike[str] | None = None,
    redact: bool = False,
    include_health: bool = True,
    health_url: str = "http://127.0.0.1:8768/api/health",
) -> Path:
    resolved_log_dir = resolve_log_dir(log_dir)
    output_dir = Path(out_dir) if out_dir else resolved_log_dir.parent / "diagnostics"
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = output_dir / f"EU4Coalition-diagnostics-{stamp}.zip"
    suffix = 1
    while archive.exists():
        archive = output_dir / f"EU4Coalition-diagnostics-{stamp}-{suffix}.zip"
        suffix += 1

    env_summary = environment_summary(root, resolved_log_dir)
    health = health_summary(health_url) if include_health else {"ok": None, "skipped": True}
    paths = path_summary(root)
    logs = collect_log_files(resolved_log_dir)
    if redact:
        env_summary = redact_value(env_summary)
        health = redact_value(health)
        paths = redact_value(paths)

    readme = "\n".join([
        "EU4 包围网悬浮窗 · 本地诊断包",
        f"生成时间：{env_summary['generatedAt']}",
        f"工具版本：{env_summary['toolVersion']}  提交：{env_summary.get('gitCommit') or '未知'}",
        f"是否脱敏：{'是（用户目录、用户名、计算机名等已替换为环境变量占位符）' if redact else '否（含本机完整路径，分享前请自行检查）'}",
        "",
        "包含：",
        "  environment.json  系统 / Python / Node / 依赖版本与工具版本",
        "  health.json       仅本机 127.0.0.1:8768/api/health 的结果（不触发读档）",
        "  paths.json        自动路径发现摘要：Documents、Steam 库、游戏目录、存档候选",
        "  logs/             本工具自己的 overlay / service / runtime / discovery / bootstrap 日志及轮转副本",
        "",
        "不包含：游戏存档、内存内容、账号凭据、截图、配置覆盖脚本。",
        "本包只生成在本地，不会上传到网络。如日志中有完整路径，请先确认是否允许对外提供。",
        "",
    ])
    if redact:
        readme = redact_text(readme)

    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        bundle.writestr("README.txt", readme.encode("utf-8"))
        bundle.writestr("environment.json", json.dumps(env_summary, ensure_ascii=False, indent=2).encode("utf-8"))
        bundle.writestr("health.json", json.dumps(health, ensure_ascii=False, indent=2).encode("utf-8"))
        bundle.writestr("paths.json", json.dumps(paths, ensure_ascii=False, indent=2).encode("utf-8"))
        for file in logs:
            try:
                data = file.read_bytes()
            except OSError:
                continue
            if redact:
                data = redact_text(data.decode("utf-8", "replace")).encode("utf-8")
            bundle.writestr(f"logs/{file.name}", data)
    return archive


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m eu4overlay.diagnostics",
        description="收集包围网悬浮窗的本地诊断日志与环境摘要，生成本地 ZIP（不上传）。",
    )
    parser.add_argument("--log-dir", default=None, help="日志目录（默认与悬浮窗相同的 LOCALAPPDATA 日志目录）")
    parser.add_argument("--out-dir", default=None, help="ZIP 输出目录（默认日志目录旁的 diagnostics）")
    parser.add_argument("--redact", action="store_true", help="脱敏：将用户目录、用户名、计算机名替换为占位符")
    parser.add_argument("--skip-health", action="store_true", help="不检查 127.0.0.1:8768/api/health")
    parser.add_argument("--health-url", default="http://127.0.0.1:8768/api/health", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        archive = create_bundle(
            log_dir=args.log_dir,
            out_dir=args.out_dir,
            redact=args.redact,
            include_health=not args.skip_health,
            health_url=args.health_url,
        )
        print(f"Diagnostics saved: {archive}")
        print(f"Redacted: {'yes' if args.redact else 'no'}")
        return 0
    except Exception as exc:
        print(f"Could not create diagnostics bundle: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
