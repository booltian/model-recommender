"""Run all test files matching tests/test_*.py and print total pass/fail counts."""
import subprocess
import sys
import re
import os
from pathlib import Path

# Discover test files from disk; normalise to "tests/test_*.py" relative paths
_tests_dir = Path(__file__).parent
TEST_FILES = sorted(
    "tests/" + p.name for p in _tests_dir.glob("test_*.py")
)

total_passed = 0
total_failed = 0

# Self-check: discovery via glob must match the set returned by os.listdir,
# so a future rename, addition, or OS-level anomaly cannot silently hide a file.
listdir_files = sorted(
    "tests/" + name
    for name in os.listdir(_tests_dir)
    if name.startswith("test_") and name.endswith(".py")
)
if TEST_FILES != listdir_files:
    print("[FAIL] discovery: glob result does not match os.listdir")
    print(f"  glob:    {TEST_FILES}")
    print(f"  listdir: {listdir_files}")
    total_failed += 1
else:
    print(f"[OK]   discovery: {len(TEST_FILES)} test files found, matches os.listdir")

for path in TEST_FILES:
    result = subprocess.run(
        [sys.executable, path],
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr
    # handles two output formats:
    #   custom runner: "N passed, M failed"
    #   unittest:      "Ran N tests in ..." + "OK" / "FAILED (failures=M)"
    passed_matches = re.findall(r"(\d+) passed", output)
    failed_matches = re.findall(r"(\d+) failed", output)
    ran_match = re.search(r"Ran (\d+) tests", output)
    ut_fail_match = re.search(r"FAILED.*failures=(\d+)", output)
    ut_err_match = re.search(r"FAILED.*errors=(\d+)", output)
    if ran_match:
        # unittest format
        total_ran = int(ran_match.group(1))
        failed_count = (int(ut_fail_match.group(1)) if ut_fail_match else 0) + \
                       (int(ut_err_match.group(1)) if ut_err_match else 0)
        passed = total_ran - failed_count
        failed = failed_count
    else:
        passed = sum(int(m) for m in passed_matches)
        failed = sum(int(m) for m in failed_matches)
    # An erroring file (non-zero exit, no failures parsed) counts as 1 failure.
    if result.returncode != 0 and failed == 0:
        failed = 1
    total_passed += passed
    total_failed += failed
    status = "OK" if result.returncode == 0 else "FAIL"
    print(f"[{status}]   {path}: {passed} passed, {failed} failed")
    if result.returncode != 0:
        lines = output.splitlines()
        for line in lines[-15:]:
            print("    " + line)

print()
print(f"TOTAL: {total_passed} passed, {total_failed} failed")
if total_failed:
    sys.exit(1)
