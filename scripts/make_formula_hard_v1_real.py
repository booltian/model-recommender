"""Crop the user's handwritten formulas (h01-h50) and write tasks/formula_hard_v1/real.yaml (section 56, DRAFT).

Source: phone photos of sheets the user wrote by hand (2026-12-27), kept git-ignored in
tasks/formula_hard_v1/_incoming/. Crops, sRGB conversion and key templates work as in make_formula_v1_real.py; swapped
scripts, \\limits and spelling aliases come from make_formula_hard_v1_synthetic.accepted_forms.
Keys follow the paper, not write_list.txt: h27 and h49 have "+1" on the line, so it is not in the subscript. Where the
handwriting allows two readings (k or K, s or 5, a slanted fraction) every consistent reading is listed.
h08, h18, h32, h36, h37 and h46 come from a second sheet: on the first one a symbol read as another (rho as p, ...).
Run from the project root: python3 scripts/make_formula_hard_v1_real.py
"""
import sys
from pathlib import Path

import yaml
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_formula_hard_v1_synthetic import OUT, accepted_forms, fc, v1  # noqa: E402
from make_formula_v1_real import expand, to_srgb  # noqa: E402

K = {"<K>": ["k", "K"]}
GE = {"<GE>": [r"\geq ", r"\ge ", r"\geqslant "]}
LE = {"<LE>": [r"\leq ", r"\le ", r"\leqslant "]}
ABS = [("|", "|"), (r"\lvert ", r"\rvert "), (r"\vert ", r"\vert ")]


def cell(n: str, d: str) -> list:
    return [r"\frac{%s}{%s}" % (n, d), f"{n}/{d}"]


# photo: (degrees to rotate, {id: (crop box, note, key templates, {placeholder: [choices]})})
PHOTOS = {
    "handwritten_h01_h20.jpg": (0, {
        "h01": ((149, 144, 371, 276), "", [r"\begin{pmatrix}7&-2\\5&3\end{pmatrix}"], {}),
        "h02": ((133, 365, 426, 542), "0 not closed, 8 written over",
                [r"\begin{bmatrix}1&0&4\\-3&6&2\\8&5&-9\end{bmatrix}"], {}),
        "h03": ((160, 614, 553, 752), "", [r"\begin{vmatrix}p&q\\r&s\end{vmatrix}=ps-qr"], {}),
        "h04": ((171, 818, 321, 951), "", [r"\begin{pmatrix}2\\-7\\4\end{pmatrix}"], {}),
        "h05": ((138, 1067, 420, 1217), "", [r"\begin{bmatrix}a_{11}&a_{12}\\a_{21}&a_{22}\end{bmatrix}"], {}),
        "h06": ((697, 111, 1034, 227), "",
                [r"\begin{pmatrix}\cos\theta&\sin\theta\\-\sin\theta&\cos\theta\end{pmatrix}"], {}),
        "h07": ((697, 310, 1029, 426), "", [r"A^{-1}=\frac{1}{6}\begin{bmatrix}4&-1\\-2&2\end{bmatrix}"], {}),
        "h09": ((730, 747, 962, 940), "1/2 and 5/6 written with a slash, 3/4 and 7/8 slanted",
                [r"\begin{bmatrix}<A>&<B>\\<C>&<D>\end{bmatrix}"],
                {"<A>": cell("1", "2"), "<B>": cell("3", "4"), "<C>": cell("5", "6"), "<D>": cell("7", "8")}),
        "h10": ((697, 1018, 990, 1244), "", [r"\begin{vmatrix}1&x&x^2\\1&y&y^2\\1&t&t^2\end{vmatrix}"], {}),
        "h11": ((1228, 72, 1410, 243), "small fractions slanted", [r"\frac{3x+<A>}{5-<B>}"],
                {"<A>": cell("2", "y"), "<B>": cell("x", "4")}),
        "h12": ((1233, 271, 1482, 398), "", [r"\sqrt{7+\sqrt{3+\sqrt{2}}}"], {}),
        "h13": ((1228, 503, 1355, 625), "", [r"\sqrt[4]{\frac{a^3}{b^5}}"], {}),
        "h14": ((1228, 702, 1432, 835), "", [r"\frac{\sqrt{x+9}-3}{x}"], {}),
        "h15": ((1206, 979, 1405, 1156), "", [r"\frac{1}{2+\frac{3}{4+\frac{5}{6}}}"], {}),
        "h16": ((1620, 44, 2018, 194), "c touches a light edge", [r"y=\frac{-5\pm\sqrt{b^2-7ac}}{3a}"], {}),
        "h17": ((1736, 249, 1930, 382), "", [r"\frac{(a+b)^3}{(a-b)^2}"], {}),
        "h19": ((1676, 686, 1825, 846), "", [r"\frac{x^{2n}}{(2n)!}"], {}),
        "h20": ((1659, 957, 1814, 1117), "s looks the same as 5", [r"\left(\frac{r}{<S>}\right)^{\frac{3}{5}}"],
                {"<S>": ["s", "5"]}),
    }),
    "handwritten_h21_h40.jpg": (0, {
        "h21": ((138, 127, 387, 326), "", [r"\sum_{i=2}^{n-1}\frac{i+3}{i^2}"], {}),
        "h22": ((138, 365, 509, 525), "k looks like K",
                [r"\prod_{<K>=0}^{m}\left(1-\frac{x^2}{<K>+4}\right)"], K),
        "h23": ((138, 592, 475, 747), "a stray bracket after dt is cropped out",
                [r"\int_{-2}^{5}(3t^2-t)\,dt"], {}),
        "h24": ((155, 830, 492, 973), "", [r"\int_{0}^{\infty}x^4e^{-6x}\,dx"], {}),
        "h25": ((149, 1045, 459, 1178), "", [r"\lim_{x\to 3}\frac{x^2-9}{x-3}"], {}),
        "h26": ((641, 100, 1006, 282), "", [r"\sum_{i=1}^{m}\sum_{j=1}^{n}a_{ij}b_{ji}"], {}),
        "h27": ((641, 315, 1084, 476), "+1 is on the line, not in the subscript; f looks like F",
                [r"x_n+1=x_n-\frac{<F>(x_n)}{<F><P>(x_n)}"], {"<F>": ["f", "F"], "<P>": ["'", r"^{\prime}"]}),
        "h28": ((658, 525, 874, 669), "", [r"e^{-\frac{(x-4)^2}{18}}"], {}),
        "h29": ((658, 763, 1045, 924), "", [r"\int_{0}^{1}\int_{0}^{y}xy^3\,dx\,dy"], {}),
        "h30": ((625, 984, 1134, 1123), "k looks like K",
                [r"T_{i,j}^{(<K>+1)}=\frac{1}{4}T_{i-1,j}^{(<K>)}"], K),
        "h31": ((1222, 100, 1443, 199), "", [r"\lambda=\frac{h}{mv}"], {}),
        "h33": ((1217, 476, 1427, 581), "k looks like K", [r"\omega=\sqrt{\frac{<K>}{m}}"], K),
        "h34": ((1217, 747, 1443, 857), "", [r"\mu\pm 3\frac{\sigma}{\sqrt{n}}"], {}),
        "h35": ((1211, 957, 1576, 1062), "", [r"E=\hbar\omega\left(n+\frac{1}{2}\right)"], {}),
        "h38": ((1770, 514, 2068, 592), "", [r"\theta\in[0,2\pi)"], {}),
        "h39": ((1753, 719, 2057, 807), "", [rf"{a}x-\xi{b}<\delta" for a, b in ABS], {}),
        "h40": ((1725, 929, 2124, 1023), "", [r"A\cup(B\cap C)<NE><O>"],
                {"<NE>": [r"\neq", r"\ne"], "<O>": [r"\emptyset", r"\varnothing"]}),
    }),
    "handwritten_h41_h50.jpg": (90, {
        "h41": ((127, 50, 625, 205), "",
                [r"f(x)=\begin{cases}x^2<T>x<1\\3-x<T>x<GE>1\end{cases}",
                 r"f(x)=\left\{\begin{array}{ll}x^2<T>x<1\\3-x<T>x<GE>1\end{array}\right."],
                {"<T>": ["&", r"\quad "], **GE}),
        "h42": ((127, 243, 470, 387), "",
                [r"\begin{cases}2x+3y=7\\x-4y=-2\end{cases}",
                 r"\left\{\begin{array}{l}2x+3y=7\\x-4y=-2\end{array}\right.",
                 r"\left\{\begin{aligned}2x+3y=7\\x-4y=-2\end{aligned}\right."], {}),
        "h43": ((138, 442, 542, 614), "", [r"\frac{dy}{dx}=\frac{3x^2-2y}{2x+5y^4}"], {}),
        "h44": ((133, 614, 614, 758), "C looks like c", [r"P(<C><M>D)=\frac{P(<C>\cap D)}{P(D)}"],
                {"<C>": ["C", "c"], "<M>": ["|", r"\mid ", r"\vert "]}),
        "h45": ((111, 791, 769, 912), "", [r"\log_3(x+5)-\log_3(x-1)=2"], {}),
        "h47": ((116, 1045, 553, 1194), "", [r"\int\frac{5x+1}{x^2+4x-6}\,dx"], {}),
        "h48": ((962, 50, 1432, 205), "",
                [r"\sqrt{\frac{1}{n-1}\sum_{i=1}^{n}(x_i-<X>)^2}"], {"<X>": [r"\overline{x}", r"\bar{x}"]}),
        "h49": ((990, 249, 1333, 387), "+1 is on the line, not in the subscript",
                [rf"{a}\frac{{a_n+1}}{{a_n}}{b}<LE>\frac{{2}}{{3}}" for a, b in ABS], LE),
        "h50": ((1001, 448, 1471, 608), "", [r"\frac{a}{\sin A}=\frac{b}{\sin B}=2R"], {}),
    }),
    "handwritten_rewrites.jpg": (90, {
        "h08": ((116, 144, 625, 276), "",
                [r"\begin{pmatrix}3&1\\0&2\end{pmatrix}\begin{pmatrix}x\\y\end{pmatrix}=\begin{pmatrix}5\\8\end{pmatrix}"], {}),
        "h18": ((116, 470, 559, 581), "", [r"\sqrt{(m-n)^2+(p-q)^2}"], {}),
        "h32": ((160, 686, 575, 787), "", [r"\rho gh+\frac{1}{2}\rho v^2=P"], {}),
        "h36": ((160, 940, 686, 1167), "",
                [r"\frac{\partial^2u}{\partial x^2}-\frac{\partial u}{\partial t}=0"], {}),
        "h37": ((907, 122, 1211, 265), "", [r"\nabla\cdot<V>{E}=\frac{\rho}{<EPS>_0}"],
                {"<V>": [r"\vec", r"\overrightarrow"], "<EPS>": [r"\epsilon", r"\varepsilon"]}),
        "h46": ((930, 359, 1598, 476), "", [r"\sin(3\alpha)=3\sin\alpha-4\sin^3\alpha"], {}),
    }),
}


def main() -> int:
    img = OUT / "real"
    img.mkdir(exist_ok=True)
    items = []
    for name, (turn, entries) in PHOTOS.items():
        im = to_srgb(Image.open(OUT / "_incoming" / name))
        im = im.rotate(turn, expand=True)
        assert im.size == (2212, 1659), (name, im.size)
        for item_id, (box, note, templates, choices) in entries.items():
            forms = {}
            for reading in expand(templates, choices):
                for f in accepted_forms(reading):
                    forms.setdefault(fc.normalise_spelling(f), f)
            acc = list(forms.values())
            for a in acc:
                assert fc.passes(a, acc, fc.normalise_spelling), (item_id, a)
                assert not any(c in a for c in choices), (item_id, a)  # every placeholder filled
            path = img / f"{item_id}.png"
            im.crop(box).save(path)
            items.append({"id": item_id, "file": path.relative_to(v1.ROOT).as_posix(), "sha256": v1.sha16(path),
                          "source": "handwritten by the user, photo 2026-12-27", "level": "hard",
                          **({"note": note} if note else {}), "accepted": acc})
    items.sort(key=lambda i: i["id"])
    assert [i["id"] for i in items] == [f"h{n:02d}" for n in range(1, 51)]
    text = yaml.safe_dump({"items": items}, sort_keys=False, allow_unicode=False, width=120)
    (OUT / "real.yaml").write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(items)} items, {sum(len(i['accepted']) for i in items)} forms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
