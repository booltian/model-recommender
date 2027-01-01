"""Generate the 20 formula_v1 images (g01-g20) and tasks/formula_v1/synthetic.yaml (section 55, DRAFT).

Each image is one formula drawn with matplotlib's mathtext (generator-only dependency, user approval 2026-12-17;
never imported at run time). The accepted answers are the formula's own LaTeX plus the variants from ALIASES, a
fixed table of spellings that draw the same picture (\\to / \\rightarrow, \\lim_ / \\lim\\limits_ ...). Every
item asserts that its drawn string normalises to an accepted form (formula_check.normalise).
Famous formulas use changed letters or constants so a model must read the image, not recite.
Deterministic: same matplotlib version -> byte-identical PNGs (PNG metadata stripped).
Run from the project root: python3 scripts/make_formula_v1_synthetic.py
"""
import hashlib
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import yaml  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import formula_check  # noqa: E402

OUT = ROOT / "tasks" / "formula_v1"
IMG = OUT / "synthetic"
FONTSETS = ("cm", "stix", "dejavusans")
FONT_OVERRIDE = {"g17": "cm"}  # stix ignores the space after \lim and the fraction touches it

# (id, level, LaTeX key). The image draws the key with \frac shown as \dfrac (display size); same after normalising.
ITEMS = [
    ("g01", "simple", r"x^2+3x-4"),
    ("g02", "simple", r"e^{-x^2}"),
    ("g03", "simple", r"a_n=a_1+(n-1)d"),
    ("g04", "simple", r"\log_2 8=3"),
    ("g05", "simple", r"\frac{a+b}{c-d}"),
    ("g06", "simple", r"\sqrt{x^2+y^2}"),
    ("g07", "medium", r"\sqrt[3]{27}=3"),
    ("g08", "medium", r"\alpha^2+\beta^2=\gamma^2"),
    ("g09", "medium", r"\frac{\partial f}{\partial y}"),
    ("g10", "medium", r"e^{i\varphi}=\cos\varphi+i\sin\varphi"),
    ("g11", "medium", r"\sum_{k=1}^{m}k^2=\frac{m(m+1)(2m+1)}{6}"),
    ("g12", "medium", r"\int_{0}^{\pi}\sin x\,dx=2"),
    ("g13", "medium", r"\lim_{t\to 0}\frac{\tan 3t}{t}=3"),
    ("g14", "hard", r"t=\frac{-q\pm\sqrt{q^2-4pr}}{2p}"),
    ("g15", "hard", r"\binom{m}{j}=\frac{m!}{j!(m-j)!}"),
    ("g16", "hard", r"\prod_{k=1}^{n}(1+x_k)"),
    ("g17", "hard", r"f'(x)=\lim_{h\to 0}\frac{f(x+h)-f(x)}{h}"),
    ("g18", "hard", r"\int_{-\infty}^{\infty}e^{-3x^2}\,dx=\sqrt{\frac{\pi}{3}}"),
    ("g19", "hard", r"\frac{1}{1+\frac{1}{x}}"),
    ("g20", "hard", r"\sigma^2=\frac{1}{n}\sum_{i=1}^{n}(x_i-\mu)^2"),
]

# Spellings that draw the same picture. Applied to every key; each listed form becomes an accepted answer.
ALIASES = [
    (r"\to ", r"\rightarrow "),
    (r"\lim_", r"\lim\limits_"),
    (r"\sum_", r"\sum\limits_"),
    (r"\prod_", r"\prod\limits_"),
    (r"\int_", r"\int\limits_"),
    (r"f'", r"f^{\prime}"),
    (r"\binom{m}{j}", r"{m \choose j}"),
]


def accepted_forms(key: str) -> list:
    forms = [key]
    for a, b in ALIASES:
        forms += [f.replace(a, b) for f in forms if a in f]
    out = []
    for f in forms:  # keep first spelling of each normalised form
        if formula_check.normalise(f) not in {formula_check.normalise(o) for o in out}:
            out.append(f)
    return out


def sha16(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def draw(tex: str, fontset: str, path: Path) -> None:
    plt.rcParams.update({"mathtext.fontset": fontset, "font.size": 26})
    fig = plt.figure(figsize=(8, 1.6), dpi=100)
    fig.text(0.5, 0.5, "$" + tex + "$", ha="center", va="center")
    fig.savefig(path, dpi=100, facecolor="white", bbox_inches="tight", pad_inches=0.25,
                metadata={"Software": None})
    plt.close(fig)


def main() -> int:
    IMG.mkdir(parents=True, exist_ok=True)
    items = []
    for n, (item_id, level, key) in enumerate(ITEMS):
        drawn = key.replace(r"\frac", r"\dfrac").replace(r"\to 0}", r"\to 0}\;")  # \; keeps lim off the fraction
        acc = accepted_forms(key)
        assert formula_check.passes(drawn, acc), item_id
        for a in acc:
            assert formula_check.passes(a, acc) and formula_check.normalise(a), (item_id, a)
        path = IMG / f"{item_id}.png"
        fontset = FONT_OVERRIDE.get(item_id, FONTSETS[n % 3])
        draw(drawn, fontset, path)
        items.append({"id": item_id, "file": f"tasks/formula_v1/synthetic/{item_id}.png", "sha256": sha16(path),
                      "level": level, "fontset": fontset, "accepted": acc})
    assert len({i["id"] for i in items}) == 20
    text = yaml.safe_dump({"items": items}, sort_keys=False, allow_unicode=False, width=120)
    (OUT / "synthetic.yaml").write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(items)} items, matplotlib {matplotlib.__version__}")
    for i in items:
        print(i["id"], i["sha256"], len(i["accepted"]), "forms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
