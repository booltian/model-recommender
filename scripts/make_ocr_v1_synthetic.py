"""Render the synthetic half of the ocr_v1 image set: known text drawn into PNGs, so the right answer is exact.

Needs Pillow and the fonts below (they exist in the session's Linux VM; on Windows the script is not needed: the
PNGs are committed and pinned by sha256 in tasks/ocr_v1/items.yaml, and the benchmark never imports Pillow).
No model calls.

Each item: id, kind, font, size, colours, optional rotation, and the exact text. The text is the ground truth:
the scorer compares a model's transcription to it (embed-free, see ocr_check.py).

Run from the project root: python3 scripts/make_ocr_v1_synthetic.py
Writes tasks/ocr_v1/synthetic/<id>.png and tasks/ocr_v1/synthetic.yaml (id, file, sha256, kind, text).
"""
import hashlib
import sys
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFont

FONTS = Path("/usr/share/fonts/truetype")
MONO = FONTS / "dejavu/DejaVuSansMono.ttf"
MONO2 = FONTS / "liberation2/LiberationMono-Regular.ttf"
MONO3 = FONTS / "noto/NotoSansMono-Regular.ttf"
SANS = FONTS / "dejavu/DejaVuSans.ttf"
SANS2 = FONTS / "liberation2/LiberationSans-Regular.ttf"
SANS3 = FONTS / "lato/Lato-Regular.ttf"
SANS4 = FONTS / "crosextra/Carlito-Regular.ttf"
SERIF = FONTS / "liberation2/LiberationSerif-Regular.ttf"
SERIF2 = FONTS / "dejavu/DejaVuSerif.ttf"

OUT_DIR = Path("tasks/ocr_v1/synthetic")
MANIFEST = Path("tasks/ocr_v1/synthetic.yaml")

LIGHT = ((255, 255, 255), (20, 20, 20))
DARK = ((30, 30, 30), (212, 212, 212))
TERM = ((12, 12, 12), (180, 220, 180))
LOWC = ((236, 236, 236), (150, 150, 150))
BLUE = ((32, 56, 100), (240, 240, 240))
PAPER = ((250, 246, 232), (60, 50, 40))

# (id, kind, font, size, (bg, fg), rotation degrees, text)
ITEMS = [
    ("s01", "code", MONO, 16, LIGHT, 0,
     "def dedupe(items):\n    seen = set()\n    out = []\n    for x in items:\n        if x not in seen:\n"
     "            seen.add(x)\n            out.append(x)\n    return out"),
    ("s02", "code", MONO, 15, DARK, 0,
     "OLLAMA = \"http://127.0.0.1:11434\"\nBATCH = 16\nDET_TOL = 1e-5\nif drift > DET_TOL:\n"
     "    raise RunError(f\"{model}: drift {drift:.2e}\")"),
    ("s03", "code", MONO2, 14, LIGHT, 0,
     "SELECT model, COUNT(*), SUM(passed)\nFROM run_logs\nWHERE run_id = '20261203T232117Z_55438ebc'\n"
     "GROUP BY model ORDER BY 3 DESC;"),
    ("s04", "code", MONO3, 15, DARK, 0,
     "for i in range(0, len(inputs), BATCH):\n    part = inputs[i:i + BATCH]\n"
     "    body = {\"model\": model, \"input\": part}\n    vecs += _post(\"/api/embed\", body)[\"embeddings\"]"),
    ("s05", "code", MONO, 13, LIGHT, 0,
     "roles:\n  embedding:\n    status: FINAL\n    floor: 0.6\n    declared_pick: \"qwen3-embedding:4b\"\n"
     "    pick_settings:\n      num_ctx: 1024"),
    ("s06", "code", MONO2, 16, DARK, 0,
     "git add -A\ngit commit -m \"section 49: num_ctx 1024\"\npython3 tests/run_all.py"),
    ("s07", "terminal", MONO, 14, TERM, 0,
     "run ctx1024_20261203T233914Z_55438ebc  commit 1e7a481\n  passes 36/41 (scored run 36); gained none, lost none\n"
     "  GPU delta 2801 MB (scored run 8745; budget 8273)\nDECISION: ADOPT num_ctx 1024 for qwen3-embedding:4b"),
    ("s08", "terminal", MONO3, 14, TERM, 0,
     "NAME                    ID              SIZE\nqwen3-embedding:4b      df5bd2e3c74c    2.5 GB\n"
     "qwen3-embedding:0.6b    ac6da0dfba84    639 MB\nembeddinggemma:300m     85462619ee72    621 MB"),
    ("s09", "terminal", MONO2, 13, TERM, 0,
     "TOTAL: 677 passed, 0 failed\n[OK]   tests/test_pick_settings.py: 6 passed, 0 failed\n"
     "[FAIL] tests/test_transfer_kit.py: 124 passed, 8 failed"),
    ("s10", "terminal", MONO, 15, DARK, 0,
     "PS C:\\Claude\\model-recommender> ollama ps\nNAME                  SIZE      PROCESSOR    UNTIL\n"
     "qwen3.5:9b            6.6 GB    100% GPU     4 minutes from now"),
    ("s11", "terminal", MONO3, 13, TERM, 0,
     "Traceback (most recent call last):\n  File \"runner.py\", line 615, in ask\n"
     "socket.timeout: The read operation timed out"),
    ("s12", "ui", SANS, 18, LIGHT, 0, "File   Edit   Create   Select   Modify   Display   Windows   Mesh"),
    ("s13", "ui", SANS2, 16, BLUE, 0, "Render Settings\nImage Format: OpenEXR\nCamera (AA): 4\nDiffuse: 2\nSpecular: 2"),
    ("s14", "ui", SANS3, 17, LIGHT, 0, "Save changes before closing?\n[ Save ]   [ Don't Save ]   [ Cancel ]"),
    ("s15", "ui", SANS4, 15, DARK, 0, "Explorer\n  model-recommender\n    experiments\n    roles\n    tasks\n    recommend.py"),
    ("s16", "ui", SANS, 14, LOWC, 0, "Disabled: Export Selection (no objects selected)"),
    ("s17", "numbers", MONO, 18, LIGHT, 0, "sha256 eb8bf86d8361bc84\nsha256 14c84616aacea5b1\nsha256 55438ebcf5595a09"),
    ("s18", "numbers", SANS2, 16, LIGHT, 0, "v0.40.17   v1.5   3.11.9   2026-12-03   16380 MiB   34.1 GB"),
    ("s19", "numbers", MONO2, 15, PAPER, 0,
     "model         hit@5   MB\nqwen3-4b      36/41   2801\ngemma-300m    32/41    653\nnomic-v1.5    23/41    320"),
    ("s20", "numbers", SANS, 15, LIGHT, 0, "Order #A7-0093-KX   Total: $1,284.50   Due 01/15/2027"),
    ("s21", "small", SERIF, 11, PAPER, 0,
     "Pass = a relevant chunk in the top 5. The floor is one more than\nthe keyword baseline, so a pick must beat plain keyword search."),
    ("s22", "small", SANS2, 10, LIGHT, 0, "Headroom: 1500 MB -> 14880 MB available. Single pick fits."),
    ("s23", "small", SANS3, 11, LIGHT, 0,
     "Note: the checker false-fails about 15% of good plans, so the floor\nwas set at 0.35 before any stage 2 result was seen."),
    ("s24", "small", MONO3, 10, DARK, 0, "WARN: /api/ps VRAM (475MB) vs nvidia-smi delta (4909MB) differ by >25%"),
    ("s25", "prose", SERIF2, 16, PAPER, 0,
     "The ceiling rule: a role whose top models pass 90% or more\nof its tasks cannot separate them; it needs a harder tier."),
    ("s26", "prose", SANS4, 17, LIGHT, 0,
     "Import the sculpt, retopologize the head, and bake\nthe displacement map at 4K before texturing."),
    ("s27", "lowcontrast", SANS, 16, LOWC, 0, "Last saved 3 minutes ago - autosave on"),
    ("s28", "lowcontrast", MONO, 15, ((40, 40, 48), (110, 110, 125)), 0, "# TODO: unload the model before the next block"),
    ("s29", "rotated", SANS2, 18, LIGHT, 3, "Ternary Bonsai 2 27B on llama-server"),
    ("s30", "rotated", MONO, 15, DARK, -4, "pipeline.py --task-dir work9 --escalate --go"),
]

PAD = 24


def render(font_path: Path, size: int, colours, rotation: int, text: str) -> Image.Image:
    bg, fg = colours
    font = ImageFont.truetype(str(font_path), size)
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    box = probe.multiline_textbbox((0, 0), text, font=font, spacing=size // 3)
    w, h = box[2] - box[0] + 2 * PAD, box[3] - box[1] + 2 * PAD
    img = Image.new("RGB", (w, h), bg)
    ImageDraw.Draw(img).multiline_text((PAD - box[0], PAD - box[1]), text, font=font, fill=fg, spacing=size // 3)
    if rotation:
        img = img.rotate(rotation, resample=Image.BICUBIC, expand=True, fillcolor=bg)
    return img


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = []
    for item_id, kind, font, size, colours, rot, text in ITEMS:
        path = OUT_DIR / f"{item_id}.png"
        render(font, size, colours, rot, text).save(path, format="PNG", optimize=False)
        manifest.append({"id": item_id, "file": path.as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()[:16],
                         "kind": kind, "font": font.name, "size": size, "rotation": rot, "text": text})
    MANIFEST.write_bytes(yaml.safe_dump({"items": manifest}, sort_keys=False, allow_unicode=True, width=1000)
                         .encode("utf-8"))
    print(f"wrote {len(manifest)} images to {OUT_DIR} and {MANIFEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
