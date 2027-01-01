"""Is a reply the scene that was asked for? Standard library only; the reply is read as data and never run.

accepted (items.yaml): {names: [every object, no others], checks: [[check, argument, ...], ...]}. A pass needs all of:
- the reply is one JSON object {"objects": [...]}, alone or in one ``` fence;
- exactly the item's names, each once, with a known shape, three sizes above 0 and three finite positions;
- nothing below the floor (z 0), and no two bounding boxes overlapping (touching is fine);
- every check of the item. The checks are the functions between CHECKS and its end below.
Lengths are metres and may be off by TOL. size is the full extent and location the centre; +x is right, +y is back,
+z is up. A null in a check means "not tested".
"""
import json
import math
from collections import namedtuple
from itertools import combinations

TOL = 0.002 + 1e-9  # 2 mm: answers rounded to the millimetre pass, also where two objects touch
SHAPES = {"box", "cylinder", "sphere", "cone"}
AXIS = {"x": 0, "y": 1, "z": 2}
Thing = namedtuple("Thing", "shape size at color lo hi")


def _three(values) -> tuple:
    if not isinstance(values, list) or len(values) != 3 or any(type(v) not in (int, float) for v in values):
        raise ValueError(f"not three numbers: {values!r}")
    out = tuple(float(v) for v in values)
    if not all(map(math.isfinite, out)):
        raise ValueError(f"not finite: {values!r}")
    return out


def read(reply: str) -> dict:
    """{name: Thing} from a reply; ValueError when it is not a scene."""
    text = reply.strip()
    if text.startswith("```") and text.endswith("```"):
        tag, brace, rest = text[3:-3].partition("{")
        if not tag.strip() or tag.strip().isalnum():  # ```, ```json or ``` json
            text = brace + rest
    try:
        objects = json.loads(text)["objects"]
        scene = {}
        for o in objects:
            size, at, kind = _three(o["size"]), _three(o["location"]), str(o["shape"]).strip().lower()
            if kind not in SHAPES or min(size) <= 0 or not isinstance(o["name"], str) or o["name"] in scene:
                raise ValueError(f"bad shape, size or name: {o!r}")
            scene[o["name"]] = Thing(kind, size, at, str(o.get("color")).strip().lower().replace("gray", "grey"),
                                     tuple(c - s / 2 for c, s in zip(at, size)),
                                     tuple(c + s / 2 for c, s in zip(at, size)))
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as e:
        raise ValueError(f"not a scene: {type(e).__name__}: {e}") from None
    return scene


def near(a: float, b: float) -> bool:
    return abs(a - b) <= TOL


def _shared(a: Thing, b: Thing, axes) -> bool:
    """The two bounding boxes share more than TOL on every one of these axes."""
    return all(min(a.hi[i], b.hi[i]) - max(a.lo[i], b.lo[i]) > TOL for i in axes)


def _on(upper: Thing, lower: Thing) -> bool:
    return near(upper.lo[2], lower.hi[2]) and _shared(upper, lower, (0, 1))


# CHECKS: each takes the scene and the arguments written in items.yaml.
def shape(s, kind, *names):
    return all(s[n].shape == kind for n in names)


def color(s, wanted, *names):
    return all(s[n].color == wanted for n in names)


def size(s, x, y, z, *names):
    return all(v is None or near(s[n].size[i], v) for n in names for i, v in enumerate((x, y, z)))


def at(s, x, y, z, *names):
    return all(v is None or near(s[n].at[i], v) for n in names for i, v in enumerate((x, y, z)))


def bounds(s, axis, low, high, *names):
    """Every object lies between low and high on this axis."""
    return all(s[n].lo[AXIS[axis]] >= low - TOL and s[n].hi[AXIS[axis]] <= high + TOL for n in names)


def low(s, axis, value, *names):
    """The left, front or bottom face is at this value."""
    return all(near(s[n].lo[AXIS[axis]], value) for n in names)


def high(s, axis, value, *names):
    """The right, back or top face is at this value."""
    return all(near(s[n].hi[AXIS[axis]], value) for n in names)


def on(s, lower, *uppers):
    """Every upper object rests on the lower one."""
    return all(_on(s[n], s[lower]) for n in uppers)


def supported(s, *names):
    """Every object stands on the floor or directly on another object."""
    return all(near(s[n].lo[2], 0) or any(_on(s[n], t) for m, t in s.items() if m != n) for n in names)


def apart(s, distance, *names):
    """At least this much free floor between any two objects, seen from above."""
    def free(a, b):
        return math.hypot(*(max(0.0, a.lo[i] - b.hi[i], b.lo[i] - a.hi[i]) for i in (0, 1)))
    return all(free(s[a], s[b]) >= distance - TOL for a, b in combinations(names, 2))


def empty(s, x0, x1, y0, y1, *names):
    """No object reaches into this part of the floor."""
    area = Thing("box", (), (), "", (x0, y0), (x1, y1))
    return not any(_shared(s[n], area, (0, 1)) for n in names)


CHECKS = {f.__name__: f for f in (shape, color, size, at, bounds, low, high, on, supported, apart, empty)}


def why(reply: str, accepted: dict) -> str:
    """The first reason the reply fails, or "" when it passes."""
    try:
        s = read(reply)
    except ValueError as e:
        return str(e)
    if set(s) != set(accepted["names"]):
        return f"names: missing {sorted(set(accepted['names']) - set(s))}, extra {sorted(set(s) - set(accepted['names']))}"
    for n, t in s.items():
        if t.lo[2] < -TOL:
            return f"below the floor: {n}"
    for a, b in combinations(s, 2):
        if _shared(s[a], s[b], (0, 1, 2)):
            return f"overlap: {a} and {b}"
    for name, *args in accepted["checks"]:
        if not CHECKS[name](s, *args):
            return f"{name}: {args}"
    return ""


def passes(reply: str, accepted: dict) -> bool:
    return not why(reply, accepted)


def verbose(reply: str, accepted: dict) -> bool:
    """Information only: the reply fails, but the scene inside its extra text would pass."""
    inner = reply[reply.find("{"):reply.rfind("}") + 1]
    return not passes(reply, accepted) and passes(inner, accepted)
