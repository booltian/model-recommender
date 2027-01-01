"""Check, run or analyse a role pack: one folder under role_packs/ (guide: role_packs/README.md).

A pack is README.md, role.yaml, check.py and its items (questions, with or without an image). It needs no runner or
analyzer of its own: the run is run_vqa_v1.main with the pack's role file and checker, the decision is
analyze_vqa_v1.main (sign test against the incumbent, Holm 0.05, +4 margin, floor, ceiling).

  python3 experiments/role_pack.py check role_packs/ID                                    no model calls
  python3 experiments/role_pack.py run role_packs/ID --go --smoke --scratch-db PATH       calls Ollama
  python3 experiments/role_pack.py run role_packs/ID --go                                 calls Ollama
  python3 experiments/role_pack.py analyze role_packs/ID RUN_ID [--db PATH] [--json]      read-only

run refuses while check finds a problem. check.py is imported and executed, so read it before using someone else's
pack.
"""
import importlib.util
import math
import re
import sys
from pathlib import Path
from typing import Iterator

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import analyze_vqa_v1 as av  # noqa: E402
import run_vqa_v1 as rv  # noqa: E402

rn = rv.rn
GEN_PREFIX = "g"  # ids of generated items start with g; every other item counts as real (information only)
FILES = ("README.md", "role.yaml", "check.py")
# What the runner reads from role.yaml after the first model call; a missing one would stop the run half way.
NEEDED = ("answer_instruction", "items", "models", "requires.capabilities", "scoring.floor_hits", "runtime.timeout_s",
          "runtime.determinism_items", "runtime.smoke_items", "runtime.options.temperature", "runtime.options.seed",
          "runtime.options.num_ctx", "runtime.options.num_predict")
ITEM_FIELDS = {"id", "question", "accepted", "good", "bad", "file", "sha256", "skill", "note"}
PNG = b"\x89PNG\r\n\x1a\n"
ODD = ("...", "1.2.3", "1/0", "-", "{", "[]", "null", "```\n\n```", "I can't tell from this.", "\u221e \u00b2 \U0001f600")


def load_role(pack: Path) -> dict:
    return yaml.safe_load((pack / "role.yaml").read_text(encoding="utf-8"))


def load_check(pack: Path):
    """The pack's check.py as a module named <pack>_check (the name is stored with every row)."""
    spec = importlib.util.spec_from_file_location(f"{pack.name}_check", pack / "check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _missing(role: dict, dotted: str) -> bool:
    value = role
    for key in dotted.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value is None or value in ("", [], {})


def _pin(pack: Path, path: str, pinned, what: str) -> Iterator[str]:
    f = (ROOT / path).resolve()
    if pack.resolve() not in f.parents:
        yield f"{what}: {path} is outside the pack"
    elif not f.is_file():
        yield f"{what}: {path} is missing"
    else:
        if f.suffix == ".yaml" and b"\r\n" in f.read_bytes():
            yield f"{path}: save it with LF line endings, Git changes CRLF and the pin breaks"
        if pinned != rn.sha16(f):
            yield f"{what}: the sha256 of {path} is {rn.sha16(f)}, pinned is {pinned}"


def _item(pack: Path, item: dict, check) -> Iterator[str]:
    name = item["id"]
    unknown = sorted(set(item) - ITEM_FIELDS)
    if unknown:
        yield f"{name}: unknown fields {unknown}; allowed: {sorted(ITEM_FIELDS)}"
    absent = [k for k in ("question", "accepted", "good", "bad") if _missing(item, k)]
    if absent:
        yield f"{name}: missing {absent}"
        return
    for k in ("good", "bad"):
        if not isinstance(item[k], list) or not all(isinstance(a, str) and a.strip() for a in item[k]):
            yield f"{name}: {k} must be a list of replies in quotes, none empty; found {item[k]!r}"
            return
    if item.get("file"):
        yield from _pin(pack, item["file"], item.get("sha256"), name)
        f = ROOT / item["file"]
        if f.is_file() and not f.read_bytes().startswith(PNG):
            yield f"{name}: {item['file']} is not a PNG image"
    # "" is what a timeout leaves. The odd replies may pass or fail, but an exception in mid-run would lose the run.
    odd = [*ODD, *(wrap.format(item["good"][0]) for wrap in ("```json\n{}\n```", "The answer is {}.", "{0}\n{0}"))]
    for want, answers in ((True, item["good"]), (False, [*item["bad"], ""]), (None, odd)):
        for a in answers:
            try:
                ok = check.passes(a, item["accepted"])
                extra = check.verbose(a, item["accepted"])
            except Exception as e:  # any error in a pack's own checker is a finding about the pack
                yield (f"{name}: check.py stopped on the answer {a!r} with accepted {item['accepted']!r}: "
                       f"{type(e).__name__}: {e} (is accepted written the way check.py expects? are numbers quoted?)")
                return
            if not isinstance(ok, bool) or not isinstance(extra, bool):
                yield f"{name}: passes() and verbose() must return True or False; for {a!r} they returned {ok!r}, {extra!r}"
                return
            if want is not None and ok != want:
                yield f"{name}: {a!r} should {'pass' if want else 'fail'} and does not"


def _problems(pack: Path) -> Iterator[str]:
    for f in sorted(pack.iterdir()):  # first, so that a draft is known as one whatever else is wrong with it
        if f.suffix in (".md", ".yaml", ".py"):
            for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if "TODO" in line:
                    yield f"{f.name} line {n}: TODO left"
    absent = [f for f in FILES if not (pack / f).is_file()]
    if absent:
        yield f"missing files: {absent}"
        return
    if b"\r\n" in (pack / "role.yaml").read_bytes():
        yield "role.yaml: save it with LF line endings, Git changes CRLF and the role hash with it"
    role = load_role(pack)
    if role.get("id") != pack.name:
        yield f"role.yaml: id is {role.get('id')!r}, the folder is {pack.name!r}"
    absent = [k for k in NEEDED if _missing(role, k)]
    if absent:
        yield f"role.yaml: missing {absent}"
        return

    if role["runtime"].get("runs_per_task", 1) != 1:
        yield "role.yaml: runs_per_task must be 1, a pack asks every item once"

    items = []
    for spec in role["items"]:
        yield from _pin(pack, spec["path"], spec.get("sha256"), "role.yaml items")
        path = (ROOT / spec["path"]).resolve()
        if pack.resolve() in path.parents and path.is_file():
            items += yaml.safe_load(path.read_text(encoding="utf-8"))["items"]
    ids = [i.get("id") for i in items]
    if not all(isinstance(i, str) and i for i in ids):
        yield f"every item needs an id that is text; found {ids}"
        return
    yield from (f"item id {i} is used twice" for i in sorted({i for i in ids if ids.count(i) > 1}))
    check = load_check(pack)
    for it in items:
        yield from _item(pack, it, check)
    opts = role["runtime"]["options"]
    room = 3 * (opts["num_ctx"] - opts["num_predict"])  # about 3 characters per token, a careful guess
    yield from (f"{i['id']}: the question may not fit in num_ctx {opts['num_ctx']} next to num_predict; raise num_ctx"
                for i in items if len(str(i.get("question"))) > room)
    yield from (f"smoke item {i} does not exist" for i in role["runtime"]["smoke_items"] if i not in ids)
    images, vision = any(i.get("file") for i in items), "vision" in role["requires"]["capabilities"]
    if images != vision:
        yield f"role.yaml: capabilities {'say' if vision else 'do not say'} vision, but the items have " \
              f"{'images' if images else 'no images'}"

    for m, f in role["models"].items():
        if not re.fullmatch(r"[0-9a-f]{12}", str((f or {}).get("digest"))):
            yield f"{m}: digest {(f or {}).get('digest')!r} is not 12 hex characters in quotes (ollama list)"
    incumbents = [m for m, f in role["models"].items() if (f or {}).get("role") == "incumbent"]
    if len(incumbents) != 1 or len(role["models"]) < 2:
        yield f"role.yaml: needs exactly one model with role: incumbent (found {incumbents}) and a challenger"
    floor, ceiling = role["scoring"]["floor_hits"], math.ceil(0.9 * len(ids))
    if not isinstance(floor, int) or not 0 < floor < ceiling:
        yield f"role.yaml: floor_hits {floor} must be above 0 and under the ceiling, {ceiling} of {len(ids)} items"


def problems(pack: Path) -> list[str]:
    """Everything found that would make a run of this pack wrong or impossible; [] means ready to freeze."""
    out = []
    try:
        for p in _problems(pack):
            out.append(p)
    except Exception as e:  # a typo can break the YAML or its shape anywhere: report it, no traceback
        out.append(f"the check could not go on: {type(e).__name__}: {e}")
    return out


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2 or argv[0] not in ("check", "run", "analyze"):
        print(__doc__)
        return 1
    command, rest = argv[0], argv[2:]
    pack = Path(argv[1]).resolve()
    if command == "analyze":
        role, skills = load_role(pack), {}
        for it in rv.ro.load_items(role):
            if it.get("skill"):
                skills.setdefault(it["skill"], set()).add(it["id"])
        return av.main(rest, role_path=pack / "role.yaml", role_id=role["id"], gen_prefix=GEN_PREFIX, skills=skills)
    found = problems(pack)
    print("\n".join(f"  {p}" for p in found) + f"\n{len(found)} problems" if found else "OK: no problems")
    if command == "check" or found:
        return int(bool(found))
    role = load_role(pack)
    return rv.main(rest, role_path=pack / "role.yaml", role_id=role["id"],
                   smoke_items=tuple(role["runtime"]["smoke_items"]),
                   analyzer=f"role_pack.py analyze role_packs/{pack.name}", check=load_check(pack))


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # a piped Windows console cannot print every character
    sys.exit(main())
