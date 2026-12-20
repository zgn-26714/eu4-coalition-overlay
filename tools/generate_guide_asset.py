"""Regenerate / verify the shipped default guide page PNG (P0-01).

Run from the repository root with the bundled runtime:

    .\\runtime\\python\\python.exe tools\\generate_guide_asset.py
    .\\runtime\\python\\python.exe tools\\generate_guide_asset.py --check

The asset is a deterministic, byte-exact PNG of the *live* default render
(``coalition_model.guide_view`` copy, 614 x 475, LIGHT theme, output_scale=1).
The live renderer always paints from scratch, so this script is independent of
whether a (possibly stale) asset already exists.

Fingerprints recorded in ``eu4overlay/guide_chart.py`` are the single source of
truth and are all verified here:

* ``GUIDE_ASSET_GUIDE_SHA256``   canonical guide JSON of the shipped copy
* ``GUIDE_ASSET_THEME_SHA256``   canonical LIGHT theme JSON
* ``GUIDE_ASSET_PIXEL_SHA256``   decoded RGB pixels == frozen dynamic render SHA
* ``GUIDE_ASSET_FILE_SHA256``    PNG file bytes (integrity checked at load)
* ``GUIDE_RENDERER_VERSION``     must equal ``GUIDE_ASSET_RENDERER_VERSION``

On a renderer change: bump ``GUIDE_RENDERER_VERSION`` (which makes the old
asset fail closed to the dynamic renderer), run this script, update the
recorded hashes with the reported values, and run it again to confirm.
``--check`` writes nothing and exits non-zero when the shipped file bytes or
any fingerprint differ.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PNG_COMPRESS_LEVEL = 9


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _encode_png(img) -> bytes:
    """Deterministic RGB PNG bytes (fixed zlib level, no metadata/timestamps)."""
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=PNG_COMPRESS_LEVEL, optimize=False)
    return buf.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="verify the shipped asset without writing it")
    parser.add_argument("--report", default="", help="optional path to also write the JSON report")
    args = parser.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    from PIL import Image
    from eu4overlay import coalition_model as cm
    from eu4overlay import guide_chart as gc
    from eu4overlay.theme import LIGHT

    problems: list[str] = []

    def expect(name: str, actual, wanted) -> None:
        if actual != wanted:
            problems.append(f"{name}: actual={actual!r} recorded={wanted!r}")

    # ---- renderer / asset identity ------------------------------------------------
    expect("GUIDE_RENDERER_VERSION == GUIDE_ASSET_RENDERER_VERSION",
           gc.GUIDE_RENDERER_VERSION, gc.GUIDE_ASSET_RENDERER_VERSION)
    expect("GUIDE_ASSET_WIDTH == W == 614", (gc.GUIDE_ASSET_WIDTH, gc.W), (614, gc.W))
    expect("GUIDE_ASSET_HEIGHT == H == 475", (gc.GUIDE_ASSET_HEIGHT, gc.H), (475, gc.H))
    expect("GUIDE_ASSET_DIR", Path(gc.GUIDE_ASSET_DIR).resolve(), (ROOT / "eu4overlay" / "assets").resolve())
    if gc.GUIDE_RENDERER_VERSION not in gc.GUIDE_ASSET_FILENAME:
        problems.append("GUIDE_ASSET_FILENAME does not carry the renderer version")

    # ---- authoritative inputs ------------------------------------------------------
    guide = cm.guide_view({})  # guide_view ignores its snapshot argument
    guide_key = gc._json_key(guide)
    theme_key = gc._json_key(LIGHT)
    guide_sha = _sha256(guide_key.encode("utf-8"))
    theme_sha = _sha256(theme_key.encode("utf-8"))
    expect("GUIDE_ASSET_GUIDE_SHA256", guide_sha, gc.GUIDE_ASSET_GUIDE_SHA256)
    expect("GUIDE_ASSET_THEME_SHA256", theme_sha, gc.GUIDE_ASSET_THEME_SHA256)
    if guide_sha != gc.GUIDE_ASSET_GUIDE_SHA256 and not problems:
        problems.append("canonical guide key differs from the recorded fingerprint")

    # ---- paint the live default page (QA path: never the asset) -------------------
    t0 = time.perf_counter()
    img, meta = gc.render_guide_with_meta(guide, width=gc.GUIDE_ASSET_WIDTH, theme=LIGHT, output_scale=1)
    paint_ms = (time.perf_counter() - t0) * 1000.0
    expect("live image size", tuple(img.size), (gc.GUIDE_ASSET_WIDTH, gc.GUIDE_ASSET_HEIGHT))
    expect("live image mode", img.mode, "RGB")
    pixel_sha = _sha256(img.tobytes())
    expect("GUIDE_ASSET_PIXEL_SHA256", pixel_sha, gc.GUIDE_ASSET_PIXEL_SHA256)

    png = _encode_png(img)
    file_sha = _sha256(png)
    path = Path(gc.GUIDE_ASSET_DIR) / gc.GUIDE_ASSET_FILENAME

    # Round-trip the encoded bytes before touching disk.
    with Image.open(io.BytesIO(png)) as probe:
        expect("encoded format", probe.format, "PNG")
        expect("encoded size", probe.size, (gc.GUIDE_ASSET_WIDTH, gc.GUIDE_ASSET_HEIGHT))
        expect("encoded mode", probe.mode, "RGB")
        probe.load()
        roundtrip_sha = _sha256(probe.convert("RGB").tobytes())
    expect("round-trip pixel SHA", roundtrip_sha, pixel_sha)

    wrote = False
    check = True
    if args.check:
        if not path.is_file():
            problems.append(f"asset missing: {path}")
            check = False
        else:
            existing = path.read_bytes()
            if existing != png:
                problems.append(f"asset bytes differ from a fresh render ({len(existing)} vs {len(png)} bytes)")
                check = False
    elif not problems:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png)
        wrote = True
        if path.read_bytes() != png:
            problems.append("written asset bytes do not read back identically")
    expect("GUIDE_ASSET_FILE_SHA256", file_sha, gc.GUIDE_ASSET_FILE_SHA256)

    # ---- runtime fast-path probe (same process, fresh LRU) -----------------------
    gc._render_cached.cache_clear()
    t0 = time.perf_counter()
    served = gc.render_guide_page(guide, gc.GUIDE_ASSET_WIDTH, LIGHT)
    serve_ms = (time.perf_counter() - t0) * 1000.0
    cache_info = gc._render_cached.cache_info()
    served_sha = _sha256(served.tobytes())
    expect("runtime served SHA", served_sha, gc.GUIDE_ASSET_PIXEL_SHA256)
    expect("runtime cache info after first call", (cache_info.hits, cache_info.misses), (0, 1))
    asset_served = gc._shipped_guide_asset(guide_key, gc.GUIDE_ASSET_WIDTH, theme_key) is not None
    expect("runtime asset verification", asset_served, True)

    report = {
        "ok": not problems and check,
        "mode": "check" if args.check else "write",
        "wrote_file": wrote,
        "asset_path": str(path),
        "relative_path": path.relative_to(ROOT).as_posix(),
        "size": list(img.size),
        "mode_rgb": img.mode,
        "png_bytes": len(png),
        "png_sha256": file_sha,
        "pixels_sha256": pixel_sha,
        "guide_key_sha256": guide_sha,
        "theme_key_sha256": theme_sha,
        "renderer_version": gc.GUIDE_RENDERER_VERSION,
        "recorded_file_sha256": gc.GUIDE_ASSET_FILE_SHA256,
        "png_compress_level": PNG_COMPRESS_LEVEL,
        "live_paint_ms": round(paint_ms, 1),
        "live_meta_duration_ms": meta.get("duration_ms"),
        "runtime_served_sha256": served_sha,
        "runtime_asset_served": asset_served,
        "runtime_first_call_ms": round(serve_ms, 2),
        "problems": problems,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(text + "\n", encoding="utf-8")
    if problems:
        print("\nFINGERPRINT MISMATCH:", file=sys.stderr)
        for item in problems:
            print("  - " + item, file=sys.stderr)
        return 1 if (check and not args.check) or args.check else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
