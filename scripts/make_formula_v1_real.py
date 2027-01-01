"""Crop the user's handwritten formulas (w01-w11) and write tasks/formula_v1/real.yaml (section 55, DRAFT).

Source: one phone photo of a sheet the user wrote by hand (2026-12-26), kept git-ignored at
tasks/formula_v1/_incoming/handwritten_sheet1.jpg. Each formula is cropped by a fixed box, converted once to sRGB
(the photo carries an ICC profile) and saved as PNG. Keys follow what is on the paper, not the list it was copied
from: where the handwriting allows two readings (z or 2, k or K, a slanted solidus or a stacked fraction, >= drawn
with two bars) every consistent reading is listed. Every key is asserted to pass itself (formula_check).
Run from the project root: python3 scripts/make_formula_v1_real.py
"""
import hashlib
import io
import itertools
import sys
from pathlib import Path

import yaml
from PIL import Image, ImageCms, ImageOps

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import formula_check  # noqa: E402

B = chr(92)  # a backslash

OUT = ROOT / "tasks" / "formula_v1"
SRC = OUT / "_incoming" / "handwritten_sheet1.jpg"

# id: (crop box in the 1659x2212 photo, level, note, list of key templates, {placeholder: [choices]})
ITEMS = {
    "w01": ((110, 160, 370, 270), "simple", "", [r"y=mx+b"], {}),
    "w02": ((110, 380, 660, 495), "simple", "written inline with a slash", [r"(x^2-1)/(x+1)=x-1"], {}),
    "w03": ((120, 545, 590, 710), "simple", "same formula stacked; parentheses kept",
            [r"\frac{(x^2-1)}{(x+1)}=x-1"], {}),
    "w04": ((130, 825, 360, 940), "simple", "parentheses inside the root", [r"\sqrt{(a^2+b^2)}"], {}),
    "w05": ((110, 1060, 540, 1210), "medium", "1/sqrt(x) written as a slanted fraction",
            [r"INT_{1}^{4}\frac{1}{\sqrt{x}}dx=2", r"INT_{1}^{4}1/\sqrt{x}dx=2"],
            {"INT": [r"\int", r"\int\limits"]}),
    "w06": ((140, 1300, 540, 1520), "medium", "z written like 2: both consistent readings accepted",
            [r"SUM_{j=0}^{\infty}\frac{V^j}{j!}=e^V", r"SUM_{j=0}^{\infty}V^j/j!=e^V"],
            {"SUM": [r"\sum", r"\sum\limits"], "V": ["2", "z"]}),
    "w07": ((130, 1570, 350, 1710), "medium", "matrix in round brackets",
            [r"\begin{pmatrix}1&2\\3&4\end{pmatrix}", r"\left(\begin{matrix}1&2\\3&4\end{matrix}\right)",
             r"\left(\begin{array}{cc}1&2\\3&4\end{array}\right)"], {}),
    "w08": ((960, 100, 1530, 270), "hard", "exponent k looks like K; fraction bar touches k",
            [r"LIM_{kTO\infty}(1+\frac{2}{k})^E=e^2"],
            {"LIM": [r"\lim", r"\lim\limits"], "TO": [r"\to ", r"\rightarrow "], "E": ["k", "K"]}),
    "w09": ((980, 420, 1470, 540), "medium", "", [r"\sin^2\alpha+\cos^2\alpha=1"], {}),
    "w10": ((990, 620, 1420, 780), "hard", "determinant bars",
            [r"\begin{vmatrix}a&b\\c&d\end{vmatrix}=ad-bc", r"\left|\begin{matrix}a&b\\c&d\end{matrix}\right|=ad-bc",
             r"\left|\begin{array}{cc}a&b\\c&d\end{array}\right|=ad-bc"], {}),
    "w11": ((1000, 860, 1400, 1010), "hard", ">= drawn with two bars; hbar/2 slanted",
            [r"\Delta x\Delta pGE\frac{\hbar}{2}", r"\Delta x\Delta pGE\hbar/2"],
            {"GE": [r"\geq ", r"\ge ", r"\geqq "]}),
}


def expand(templates: list, choices: dict) -> list:
    out = []
    names = list(choices)
    for tpl in templates:
        for combo in itertools.product(*(choices[n] for n in names)) if names else [()]:
            s = tpl
            for n, v in zip(names, combo):
                s = s.replace(n, v)
            if formula_check.normalise(s) not in {formula_check.normalise(o) for o in out}:
                out.append(s)
    return out


def to_srgb(im: Image.Image) -> Image.Image:
    icc = im.info.get("icc_profile")
    if icc:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        im = ImageCms.profileToProfile(im, src, ImageCms.createProfile("sRGB"), outputMode="RGB")
    out = im.convert("RGB")
    out.info = {}  # no embedded profile: a freshly created sRGB profile carries a timestamp and changes every PNG
    return out


def main() -> int:
    im = to_srgb(ImageOps.exif_transpose(Image.open(SRC)))
    assert im.size == (1659, 2212), im.size
    (OUT / "real").mkdir(exist_ok=True)
    items = []
    for item_id, (box, level, note, templates, choices) in ITEMS.items():
        acc = expand(templates, choices)
        for a in acc:
            assert formula_check.normalise(a) and formula_check.passes(a, acc), (item_id, a)
            assert (B + B) not in a or "matrix" in a or "array" in a, (item_id, a)  # only matrix row breaks
            assert not any(n in a for n in choices), (item_id, a)  # every placeholder filled
        path = OUT / "real" / f"{item_id}.png"
        im.crop(box).save(path)
        items.append({"id": item_id, "file": f"tasks/formula_v1/real/{item_id}.png",
                      "sha256": hashlib.sha256(path.read_bytes()).hexdigest()[:16],
                      "source": "handwritten by the user, photo 2026-12-26", "level": level,
                      **({"note": note} if note else {}), "accepted": acc})
    text = yaml.safe_dump({"items": items}, sort_keys=False, allow_unicode=False, width=120)
    (OUT / "real.yaml").write_text(text, encoding="utf-8", newline="\n")
    for i in items:
        print(i["id"], i["sha256"], len(i["accepted"]), "forms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
