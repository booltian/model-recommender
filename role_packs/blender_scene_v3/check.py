"""The checker of blender_scene_v1, unchanged: this pack only has other items. The rules are at the top of that file."""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "blender_scene_v1_check", Path(__file__).resolve().parent.parent / "blender_scene_v1" / "check.py")
_v1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_v1)
read, why, passes, verbose = _v1.read, _v1.why, _v1.passes, _v1.verbose
