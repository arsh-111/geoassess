"""Build and install a realistic scene: config -> spec -> Blender -> 3D Tiles.

    python scripts/build_scene.py scene3d/configs/dam.json [--quality 0.5] [--preview]

Blender: ``--blender PATH``, else ``SENSORSENSE_BLENDER``, else ``blender`` on PATH.
Output: ``data/scene3d/<asset_type>/<version>/`` (version = content hash of spec + realiser)
and ``data/scene3d/<asset_type>/current.json``; served at ``/static/scene/...``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import config, package, sources, spec

ROOT = Path(__file__).resolve().parents[3]
BLENDER_SCRIPT = ROOT / "scene3d" / "blender" / "build_scene.py"


def scene_root() -> Path:
    return Path(os.getenv("SENSORSENSE_SCENE_DIR", ROOT / "data" / "scene3d"))


def find_blender(arg: str | None) -> str:
    exe = arg or os.getenv("SENSORSENSE_BLENDER") or shutil.which("blender")
    if not exe or not Path(exe).exists():
        raise SystemExit("Blender not found: pass --blender or set SENSORSENSE_BLENDER")
    return exe


def realiser_digest() -> str:
    h = hashlib.sha256()
    for p in sorted(BLENDER_SCRIPT.parent.rglob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()[:8]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("config")
    ap.add_argument("--blender")
    ap.add_argument("--quality", type=float, default=1.0, help="texture size factor (0.25 = draft)")
    ap.add_argument("--preview", action="store_true", help="also render preview stills")
    ap.add_argument("--keep", help="keep intermediate files in this directory")
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    blender = find_blender(a.blender)
    root = scene_root()
    work = Path(a.keep) if a.keep else Path(tempfile.mkdtemp(prefix="scene3d-"))
    try:
        spec_dir, raw, built = work / "spec", work / "raw", work / "built"
        for d in (raw, built):
            shutil.rmtree(d, ignore_errors=True)
        s = spec.build(cfg, spec_dir)
        version = f"{spec.digest(spec_dir)[:10]}-{realiser_digest()}" + \
            ("" if a.quality == 1.0 else f"-q{a.quality:g}")
        print(f"spec {cfg.id}: version {version}")
        used = sources.fetch(sorted(s["sources"]), root / "sources")
        cmd = [blender, "--background", "--factory-startup", "--python", str(BLENDER_SCRIPT), "--",
               str(spec_dir), str(root / "sources"), str(raw), f"--quality={a.quality}"]
        if a.preview:
            cmd.append("--preview")
        r = subprocess.run(cmd, cwd=ROOT)
        if r.returncode or not (raw / "blender_outputs.json").is_file():
            print("Blender build failed", file=sys.stderr)
            return 1
        manifest = package.package(s, raw, built, version, used)
        target = package.install(built, root, cfg.asset_type, version)
        for p in raw.glob("preview_*.png"):
            shutil.copy(p, target / p.name)
        print(json.dumps({"installed": str(target), "layers": manifest["layers"]}, indent=1))
        return 0
    finally:
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
