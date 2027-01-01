"""Deterministic scoring for the formula role (formula_v1, NOTES_PIPELINE_HARNESS.md section 55). Standard library
only; no model calls here.

Each item has one formula image and a hand-written list of accepted LaTeX answers (user decisions 2026-12-17:
output LaTeX; exact match after a small normaliser; no math equivalence, no sympy). A model's answer passes when,
after normalisation, it equals one accepted form exactly. No containment match.

Normalisation, the same for the answer and every accepted form, in this order:
1. Unicode NFKC; granite-docling's DocTags wrappers removed (<formula>, </formula>, <loc_N>, and everything from
   <end_of_utterance on, as Docling's own clean-up does); surrounding whitespace removed.
2. Wrappers removed: a ```latex / ``` code fence around the whole answer. Then every \\\\ (matrix row break) is
   protected, so no later step can read it as \\ plus a character; then math delimiters $$ $ \\[ \\] \\( \\).
3. \\displaystyle and \\textstyle removed; \\left and \\right removed (with a following '.' when they are invisible
   delimiters). \\leftarrow, \\rightarrow and the like are untouched.
4. \\dfrac and \\tfrac become \\frac.
5. Spacing commands removed: \\, \\; \\: \\! \\quad \\qquad and backslash-space.
6. Braces around a single token removed: {x} -> x, {\\alpha} -> \\alpha (repeated until nothing changes; escaped
   braces \\{ \\} are literal and kept).
7. Whitespace removed, except one space where a \\command is followed by a letter ('\\in t' stays '\\in t' and can
   never become '\\int'; '\\frac{a}{b}' becomes '\\frac ab').
Case is kept (LaTeX is case-sensitive). Aliases (\\le / \\leq, \\to / \\rightarrow), sub/superscript order and the
like are not guessed: the item lists them as accepted forms.

formula_hard_v1 (section 56) passes norm=normalise_spelling, which also ignores spelling that does not change the
formula. formula_v1 is frozen on the default, normalise.
"""
import re
import unicodedata

_DOCTAGS = re.compile(r"</?formula>|<loc_\d+>|<end_of_utterance.*", re.S)
_FENCE = re.compile(r"^```[a-zA-Z]*\s*(.*?)\s*```$", re.S)
_DELIMS = re.compile(r"\$\$|\$|\\\[|\\\]|\\\(|\\\)")
_STYLE = re.compile(r"\\(?:displaystyle|textstyle)(?![a-zA-Z])")
_LEFTRIGHT = re.compile(r"\\(?:left|right)(?![a-zA-Z])\.?")
_DFRAC = re.compile(r"\\[dt]frac(?![a-zA-Z])")
_SPACING = re.compile(r"\\(?:qquad|quad)(?![a-zA-Z])|\\[,;:! ]")
_SINGLE = re.compile(r"(?<!\\)\{\s*(\\[a-zA-Z]+|[^{}\\\s])\s*\}")
_CMD_SPACE = re.compile(r"(\\[a-zA-Z]+)\s+(?=[a-zA-Z])")
_WS = re.compile(r"\s+")
_KEEP = "\x00"
_ROWBREAK = "\x01"  # a protected \\ (matrix row break / line break): no step may read it as \ plus something


def normalise(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    t = _DOCTAGS.sub("", t).strip()
    m = _FENCE.match(t)
    if m:
        t = m.group(1)
    t = t.replace("\\\\", _ROWBREAK)
    t = _DELIMS.sub(" ", t)
    t = _STYLE.sub(" ", t)
    t = _LEFTRIGHT.sub(" ", t)
    t = _DFRAC.sub(r"\\frac", t)
    t = _SPACING.sub(" ", t)
    prev = None
    while prev != t:
        prev = t
        t = _SINGLE.sub(r" \1 ", t)
    t = _CMD_SPACE.sub(lambda mm: mm.group(1) + _KEEP, t)
    t = _WS.sub("", t)
    return t.replace(_KEEP, " ").replace(_ROWBREAK, "\\\\")


_FUNCS = ("arccos arcsin arctan cos cosh cot csc det exp gcd inf lim ln log max min sec sin sinh sup tan tanh").split()
_OPNAME = re.compile(r"\\operatorname\s*\*?\s*\{([a-zA-Z\s]+)\}")
_SCRIPTSTYLE = re.compile(r"\\(?:scriptstyle|scriptscriptstyle)(?![a-zA-Z])")
_COLSPEC = re.compile(r"\\begin\{array\}(?:\{[lcr]+\}|[lcr])")  # normalise() has already made {c} a bare c
_FENCES = {"pmatrix": ("(", ")"), "bmatrix": ("[", "]"), "vmatrix": ("|", "|")}
_TOKEN = re.compile(r"\\[a-zA-Z]+ ?|\\.|.", re.S)
# Commands whose next group(s) are arguments: those braces stay. \begin and \end take the environment name.
_ARITY = {**dict.fromkeys(("frac", "binom", "overset", "underset", "stackrel"), 2),
          **dict.fromkeys(("begin", "end", "sqrt", "overline", "underline", "overbrace", "underbrace", "vec", "hat",
                           "widehat", "bar", "tilde", "widetilde", "dot", "ddot", "text", "textbf", "textit", "mathrm",
                           "mathbf", "mathit", "mathcal", "mathbb", "mathsf", "mathfrak", "boldsymbol", "operatorname",
                           "overrightarrow", "phantom", "boxed", "pmod"), 1)}
_INFIX = re.compile(r"\\(?:choose|over|atop)(?![a-zA-Z])")  # {m \choose j}: braces say what it applies to; not \overline


def _drop_grouping(t: str) -> str:
    """Remove {...} that only groups: not an argument, not a script, no script on the group, no infix command in it."""
    toks = _TOKEN.findall(t)
    pos = 0

    def join(parts):
        out = ""
        for p in parts:
            if re.search(r"\\[a-zA-Z]+$", out) and p[:1].isalpha():
                out += " "
            out += p
        return out

    def group():  # toks[pos] is "{": its content, without the braces
        nonlocal pos
        pos += 1
        parts = []
        while toks[pos] != "}":
            parts.append(atom())
        pos += 1
        return join(parts)

    def argument():
        return "{" + group() + "}" if toks[pos] == "{" else atom()

    def atom():
        nonlocal pos
        tok = toks[pos].rstrip(" ")
        if tok == "{":
            inner = group()
            follows = toks[pos] if pos < len(toks) else ""
            keep = follows in ("^", "_", "'") or _INFIX.search(inner)
            return "{" + inner + "}" if keep else inner
        if tok == "}":
            raise IndexError("unbalanced braces")
        pos += 1
        if tok in ("^", "_"):
            return join([tok, argument()])
        parts = [tok]
        if tok == "\\sqrt" and pos < len(toks) and toks[pos] == "[":
            while toks[pos] != "]":
                parts.append(atom())
            parts.append(atom())  # the closing ]
        for _ in range(_ARITY.get(tok[1:], 0) if tok[0] == "\\" else 0):
            parts.append(argument())
        return join(parts)

    parts = []
    try:
        while pos < len(toks):
            parts.append(atom())
    except (IndexError, RecursionError):  # not valid LaTeX, or a looping model's endless nesting: leave it as it is
        return t
    return join(parts)


def normalise_spelling(text: str) -> str:
    r"""normalise(), then spelling that draws the same formula (section 56): \operatorname{lim} = \lim, script sizes,
    array column specs, bracketed array/matrix = pmatrix/bmatrix/vmatrix, braces that only group."""
    t = _SCRIPTSTYLE.sub(" ", text or "")

    def func(m):
        name = re.sub(r"\s", "", m.group(1))
        return f" \\{name} " if name in _FUNCS else m.group(0)
    t = normalise(_OPNAME.sub(func, t))
    t = _COLSPEC.sub(lambda m: r"\begin{matrix}", t).replace(r"\end{array}", r"\end{matrix}")
    for env, (a, b) in _FENCES.items():
        t = t.replace(r"\begin{%s}" % env, a + r"\begin{matrix}").replace(r"\end{%s}" % env, r"\end{matrix}" + b)
    return _drop_grouping(t)


def passes(answer: str, accepted: list, norm=normalise) -> bool:
    """True when the normalised answer equals a normalised accepted form. An empty answer never passes."""
    a = norm(answer)
    return bool(a) and a in {norm(x) for x in accepted if norm(x)}


def verbose(answer: str, accepted: list, norm=normalise) -> bool:
    """Information only: the answer fails but a normalised accepted form appears inside it (extra text added)."""
    a = norm(answer)
    if not a or passes(answer, accepted, norm):
        return False
    return any(n and n in a for n in (norm(x) for x in accepted))
