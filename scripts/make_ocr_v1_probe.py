"""Render the 3 ocr_v1 probe images (amendment 50.B): used only to settle deepseek-ocr's prompt, never scored.

Same renderer and fonts as scripts/make_ocr_v1_synthetic.py, different text, so the 45 scored items stay unseen
by the prompt choice. Needs Pillow (session VM only). No model calls.
Run from the project root: python3 scripts/make_ocr_v1_probe.py
Writes tasks/ocr_v1/probe/<id>.png and tasks/ocr_v1/probe.yaml (id, file, sha256, kind, text).
"""
import hashlib
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_ocr_v1_synthetic as syn  # noqa: E402

OUT_DIR = Path("tasks/ocr_v1/probe")
MANIFEST = Path("tasks/ocr_v1/probe.yaml")
PROBES = [
    ("p01", "code", syn.MONO, 15, syn.DARK, 0,
     "def chunk(seq, size):\n    if size < 1:\n        raise ValueError(\"size must be positive\")\n"
     "    return [seq[i:i + size] for i in range(0, len(seq), size)]"),
    ("p02", "ui", syn.SANS2, 16, syn.LIGHT, 0,
     "Export Options\nFormat: FBX 2020\nSmoothing Groups: On\nTangents and Binormals: Off\n[ Export ]   [ Cancel ]"),
    ("p03", "grid", syn.SANS, 13, syn.DARK, 0,
     "Bend      Bridge    Chamfer   Collapse  Connect   Crease\nDetach    Extrude   Flatten   Inset     Knife     "
     "Loft\nMirror    Offset    Pivot     Quadify   Relax     Ripple\nShell     Skew      Smooth    Spin      Taper     "
     "Twist\nUnwrap    Weld      Wrap      Zero      Array     Bevel"),
]


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = []
    for item_id, kind, font, size, colours, rot, text in PROBES:
        path = OUT_DIR / f"{item_id}.png"
        syn.render(font, size, colours, rot, text).save(path, format="PNG", optimize=False)
        manifest.append({"id": item_id, "file": path.as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()[:16],
                         "kind": kind, "text": text})
    MANIFEST.write_bytes(yaml.safe_dump({"items": manifest}, sort_keys=False, allow_unicode=True, width=1000).encode("utf-8"))
    print(f"wrote {len(manifest)} probe images to {OUT_DIR} and {MANIFEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
