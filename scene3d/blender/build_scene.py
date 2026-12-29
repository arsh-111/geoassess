"""Blender entry point of the scene builder (run by ``scripts/build_scene.py``).

    blender --background --factory-startup --python scene3d/blender/build_scene.py -- \
        <spec_dir> <sources_dir> <out_dir> [--quality=0.25] [--no-bake] [--preview]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sstwin import realise  # noqa: E402

realise.run()
