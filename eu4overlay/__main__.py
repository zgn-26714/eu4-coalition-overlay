"""Entry point for ``python -m eu4overlay``.

The import of the real application is guarded so a missing Tk/Pillow/NumPy (or
any other early setup failure) still leaves a bootstrap.log for support.
"""

from __future__ import annotations


def _run():
    try:
        from .app import main
    except Exception as exc:  # before the normal logger exists under pythonw
        try:
            from .applog import write_bootstrap_failure

            write_bootstrap_failure(exc)
        except Exception:
            pass
        raise
    return main()


if __name__ == "__main__":
    raise SystemExit(_run())
