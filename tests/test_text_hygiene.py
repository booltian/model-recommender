#!/usr/bin/env python3
"""Text hygiene for every tracked file: valid UTF-8, no stray control characters.

Catches escape sequences that a script interpreted by accident, for example
"C:\\Claude\\backups" written as "C:\\Claude" + backspace + "ackups" (commit 695d9e1).

Run from project root:
    python tests/test_text_hygiene.py
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
SEP = "-" * 60
# U+0000-U+0008, U+000B, U+000C, U+000E-U+001F. TAB, LF and CR are allowed by this rule.
CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")
# Files allowed to contain TAB characters. Empty on 2026-11-15: no tracked file had one.
TAB_ALLOWED: set[str] = set()


# Binary files tracked on purpose (.gitattributes: *.png binary, the ocr_v1 images, 2026-12-04). A file is skipped
# only when its name ends in one of these AND it starts with that format's signature, so a misnamed text file is
# still checked.
BINARY_SIGNATURES = {".png": b"\x89PNG\r\n\x1a\n"}


def is_binary(f: str) -> bool:
    sig = BINARY_SIGNATURES.get(Path(f).suffix.lower())
    return sig is not None and (ROOT / f).read_bytes()[:len(sig)] == sig


def tracked_files() -> list[str]:
    """Tracked text files: every tracked file except signed binaries (BINARY_SIGNATURES)."""
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [f for f in out.split() if not is_binary(f)]


def control_chars(text: str) -> list[tuple[int, str]]:
    """Return (line number, 'U+XXXX') for every forbidden control character."""
    hits = []
    for n, line in enumerate(text.split("\n"), 1):
        hits.extend((n, f"U+{ord(m.group()):04X}") for m in CONTROL.finditer(line))
    return hits


def test_detector_catches_planted_characters():
    assert control_chars("C:\\Claude" + chr(8) + "ackups") == [(1, "U+0008")]
    assert control_chars("a" + chr(0) + "b\n" + chr(27) + "[0m") == [(1, "U+0000"), (2, "U+001B")]
    assert control_chars("tab\there\r\nok\n") == []
    print("PASS  detector: flags U+0008, U+0000, U+001B; ignores TAB, CR, LF")


def test_only_signed_pngs_are_skipped():
    import tempfile
    global ROOT
    old, tmp = ROOT, Path(tempfile.mkdtemp())
    try:
        ROOT = tmp
        (tmp / "real.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(32)))
        (tmp / "fake.png").write_bytes(b"plain text with a\x08backspace")
        (tmp / "notes.md").write_bytes(b"\x89PNG\r\n\x1a\n")
        assert is_binary("real.png") and not is_binary("fake.png") and not is_binary("notes.md")
    finally:
        ROOT = old
    print("PASS  binary skip: only .png files with the PNG signature")


def test_tracked_files_are_utf8_without_control_characters():
    files = tracked_files()
    assert len(files) > 50, files
    problems = []
    for f in files:
        try:
            text = (ROOT / f).read_bytes().decode("utf-8")
        except UnicodeDecodeError as e:
            problems.append(f"{f}: not UTF-8 ({e})")
            continue
        problems.extend(f"{f}:{n}: {code}" for n, code in control_chars(text))
    assert not problems, "\n  " + "\n  ".join(problems[:20])
    print(f"PASS  {len(files)} tracked files: UTF-8, no control characters")


def test_tabs_only_in_allowed_files():
    with_tabs = [f for f in tracked_files() if b"\t" in (ROOT / f).read_bytes()]
    unexpected = sorted(set(with_tabs) - TAB_ALLOWED)
    assert not unexpected, f"TAB found in {unexpected}; a TAB in a path usually means an interpreted \\t"
    print(f"PASS  TAB characters only in allowed files ({len(with_tabs)} files have tabs)")


if __name__ == "__main__":
    tests = [
        test_detector_catches_planted_characters,
        test_only_signed_pngs_are_skipped,
        test_tracked_files_are_utf8_without_control_characters,
        test_tabs_only_in_allowed_files,
    ]
    passed = failed = 0
    print(SEP)
    for t in tests:
        try:
            t()
            passed += 1
        except AssertionError as e:
            print(f"FAIL  {t.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"ERROR {t.__name__}: {type(e).__name__}: {e}")
            failed += 1
    print(SEP)
    print(f"{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
