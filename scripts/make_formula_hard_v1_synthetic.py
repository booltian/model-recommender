"""Generate the 10 printed formula_hard_v1 images (p01-p10) and tasks/formula_hard_v1/synthetic.yaml (section 56, DRAFT).

Long, dense formulas, none used in formula_v1. Drawing, fonts and spelling aliases come from
make_formula_v1_synthetic.py (matplotlib mathtext, a generator-only dependency; it cannot draw matrices, so those are
only in the handwritten items). Scripts written in the other order (x^b_a for x_a^b) draw the same and are accepted.
Every accepted form is asserted to pass itself under formula_check.normalise_spelling.
Deterministic with the same matplotlib version. Run from the project root:
python3 scripts/make_formula_hard_v1_synthetic.py
"""
import re
import sys
from pathlib import Path

import matplotlib
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_formula_v1_synthetic as v1  # noqa: E402

fc = v1.formula_check
OUT = v1.ROOT / "tasks" / "formula_hard_v1"

ITEMS = [
    ("p01", r"\frac{2x^3-5x^2+7x-11}{\sqrt{4x^2+9}}"),
    ("p02", r"S_n=\sum_{k=1}^{n}\frac{(-1)^{k+1}}{k(k+2)}"),
    ("p03", r"\int_{0}^{\pi}\frac{x\sin x}{3+\cos^2 x}\,dx"),
    ("p04", r"\frac{\partial^2\psi}{\partial r^2}+\frac{2}{r}\frac{\partial\psi}{\partial r}=-k^2\psi"),
    ("p05", r"\sqrt[3]{\frac{p}{2}+\sqrt{\frac{p^2}{4}+\frac{q^3}{27}}}"),
    ("p06", r"\frac{1}{\sqrt{2\pi}\tau}\int_{-\infty}^{w}e^{-\frac{(s-\nu)^2}{2\tau^2}}\,ds"),
    ("p07", r"\left(\frac{a_1+b_1}{c_1-d_1}\right)^{m+n}=\left(1+\frac{\zeta}{\eta}\right)^{2m}"),
    ("p08", r"\lim_{n\to \infty}\left(\frac{n^2+3n}{n^2-n+1}\right)^{2n}=e^8"),
    ("p09", r"\prod_{j=2}^{N}\left(1-\frac{1}{j^2}\right)=\frac{N+1}{2N}"),
    ("p10", r"\omega_{i,j}^{(t+1)}=\omega_{i,j}^{(t)}-\eta\frac{\partial L}{\partial\omega_{i,j}^{(t)}}"),
]
FONT_OVERRIDE = {"p06": "cm"}  # in dejavusans the Greek nu looks the same as v
SCRIPTS = re.compile(r"_(\{[^{}]*\})\^(\{[^{}]*\})")


def accepted_forms(key: str) -> list:
    swaps = [(m.group(0), f"^{m.group(2)}_{m.group(1)}") for m in SCRIPTS.finditer(key)]
    forms = [key]
    for a, b in list(dict.fromkeys(swaps)) + v1.ALIASES:
        forms += [f.replace(a, b) for f in forms if a in f]
    # \lim, \sum, \prod and \int take \limits right after the command, also when the scripts are swapped
    forms += [re.sub(r"\\(sum|prod|int)\^", r"\\\1\\limits^", f) for f in forms]
    out = {}
    for f in forms:  # keep the first spelling of each normalised form
        out.setdefault(fc.normalise_spelling(f), f)
    return list(out.values())


def main() -> int:
    img = OUT / "synthetic"
    img.mkdir(parents=True, exist_ok=True)
    items = []
    for n, (item_id, key) in enumerate(ITEMS):
        acc = accepted_forms(key)
        assert acc[0] == key, item_id
        # large fractions as in formula_v1, but not inside an exponent; \; keeps lim off the bracket
        drawn = re.sub(r"(?<!\^\{-)\\frac", r"\\dfrac", key).replace(r"\infty}\left", r"\infty}\;\left")
        for a in acc + [drawn]:
            assert fc.normalise_spelling(a) and fc.passes(a, acc, fc.normalise_spelling), (item_id, a)
        path, fontset = img / f"{item_id}.png", FONT_OVERRIDE.get(item_id, v1.FONTSETS[n % 3])
        v1.draw(drawn, fontset, path)
        items.append({"id": item_id, "file": path.relative_to(v1.ROOT).as_posix(), "sha256": v1.sha16(path),
                      "level": "hard", "fontset": fontset, "accepted": acc})
    text = yaml.safe_dump({"items": items}, sort_keys=False, allow_unicode=False, width=120)
    (OUT / "synthetic.yaml").write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(items)} items, matplotlib {matplotlib.__version__}")
    for i in items:
        print(i["id"], i["sha256"], i["fontset"], len(i["accepted"]), "forms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
