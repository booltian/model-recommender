#!/usr/bin/env python3
"""Tests for sandbox.py, sandbox_windows.py, sandbox_linux.py and the python_tests
check in runner.py. No Ollama, no model calls.

Part 1 mocks the backends, so it runs anywhere.
Part 2 uses the real Docker sandbox, part 3 the real Windows sandbox and part 4
the real Linux sandbox. Each live test prints SKIP when its backend is
unavailable (a skipped test proves nothing).

Run from project root:
    python tests/test_sandbox.py
"""
import os
import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import runner
import sandbox
import store

SEP = "-" * 60
PT = {"type": "python_tests", "tests": "assert f() == 1"}
REPO = Path(__file__).parent.parent.resolve()


def _proc(returncode=0, stdout="", stderr=""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def _unavailable(message):
    def raiser(*_a, **_k):
        raise sandbox.SandboxUnavailable(message)
    return raiser


# ---- part 1: backends mocked -----------------------------------------------

def test_command_has_isolation_flags():
    cmd = sandbox.build_command("docker", "C:/tmp/x", "name1", 10)
    joined = " ".join(cmd)
    for needed in ("--network none", "--read-only", "--cap-drop ALL", "no-new-privileges",
                   "--user 65534:65534", "--memory 256m", "--pids-limit 64", "--pull never",
                   "C:/tmp/x:/work:ro", "timeout -k 2 10 python -I /work/t.py"):
        assert needed in joined, f"missing: {needed}"
    assert sandbox.IMAGE in cmd and "@sha256:" in sandbox.IMAGE
    print("PASS  docker command carries every isolation flag and the digest-pinned image")


def test_check_pass_maps_to_exit_0():
    with patch.object(sandbox, "run_python", return_value=(0, "", "", False)) as rp:
        assert runner.check(PT, "```python\ndef f():\n    return 1\n```") == (True, "exit 0")
    program = rp.call_args[0][0]
    assert program == "def f():\n    return 1\n\n\nassert f() == 1\n", repr(program)
    assert rp.call_args[1] == {"timeout_s": 10}
    print("PASS  exit 0 -> (True, 'exit 0'); program is extracted code + tests; 10s limit")


def test_check_fail_reports_last_stderr_line():
    err = "Traceback (most recent call last):\n  File x\nAssertionError\n"
    with patch.object(sandbox, "run_python", return_value=(1, "", err, False)):
        assert runner.check(PT, "def f(): return 2") == (False, "exit 1: AssertionError")
    print("PASS  exit 1 -> (False, 'exit 1: <last stderr line>')")


def test_check_timeout_string_unchanged():
    with patch.object(sandbox, "run_python", return_value=(124, "", "", True)):
        assert runner.check(PT, "def f(): return 1") == (False, "check timeout (10s)")
    print("PASS  timeout -> (False, 'check timeout (10s)')")


def test_docker_run_flags_in_container_timeout():
    with patch.object(sandbox, "_docker", return_value="docker"), \
         patch.object(sandbox.subprocess, "run", return_value=_proc(124)):
        assert sandbox.docker_run("x = 1", 10) == (124, "", "", True)
    print("PASS  docker: exit 124 from the in-container limit is reported as timed_out")


def test_docker_program_is_readable_for_the_container_user():
    modes = []

    def fake_run(cmd, **kw):
        d = Path(cmd[cmd.index("-v") + 1].removesuffix(":/work:ro"))
        modes.extend([d.stat().st_mode & 0o005, (d / "t.py").stat().st_mode & 0o004])
        return _proc(0)

    old = os.umask(0o077)
    try:
        with patch.object(sandbox, "_docker", return_value="docker"), \
             patch.object(sandbox.subprocess, "run", side_effect=fake_run):
            sandbox.docker_run("x = 1", 10)
    finally:
        os.umask(old)
    assert modes == [0o005, 0o004], f"folder and t.py must be open to other users, got {[oct(m) for m in modes]}"
    print("PASS  docker: another user can read the program folder and t.py (only Linux and macOS can fail this)")


def test_docker_run_outer_timeout_kills_container():
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "run":
            raise subprocess.TimeoutExpired(cmd, 30)
        return _proc(0)

    with patch.object(sandbox, "_docker", return_value="docker"), \
         patch.object(sandbox.subprocess, "run", side_effect=fake_run):
        assert sandbox.docker_run("x = 1", 10) == (-1, "", "", True)
    assert calls[-1][1] == "kill" and calls[-1][2] == calls[0][calls[0].index("--name") + 1]
    print("PASS  docker: outer timeout -> timed_out and the named container is killed")


def test_docker_failure_is_not_a_test_failure():
    with patch.object(sandbox, "_docker", return_value="docker"), \
         patch.object(sandbox.subprocess, "run", return_value=_proc(125, stderr="daemon not running")):
        try:
            sandbox.docker_run("x = 1", 10)
        except sandbox.SandboxUnavailable as e:
            assert "daemon not running" in str(e)
        else:
            raise AssertionError("exit 125 must raise SandboxUnavailable, not count as a failed check")
    print("PASS  docker's own failure (exit 125) raises SandboxUnavailable")


def test_docker_preflight_docker_missing():
    with patch.object(sandbox.shutil, "which", return_value=None):
        try:
            sandbox.docker_preflight()
        except sandbox.SandboxUnavailable as e:
            assert "not found" in str(e)
        else:
            raise AssertionError("expected SandboxUnavailable")
    print("PASS  docker preflight: docker not installed -> SandboxUnavailable")


def test_docker_preflight_engine_down_and_image_missing():
    with patch.object(sandbox, "_docker", return_value="docker"), \
         patch.object(sandbox.subprocess, "run", return_value=_proc(1, stderr="cannot connect")):
        try:
            sandbox.docker_preflight()
        except sandbox.SandboxUnavailable as e:
            assert "not running" in str(e)
        else:
            raise AssertionError("expected SandboxUnavailable (engine down)")
    with patch.object(sandbox, "_docker", return_value="docker"), \
         patch.object(sandbox.subprocess, "run", side_effect=[_proc(0, "29.0"), _proc(1)]):
        try:
            sandbox.docker_preflight()
        except sandbox.SandboxUnavailable as e:
            assert sandbox.PULL_HINT in str(e)
        else:
            raise AssertionError("expected SandboxUnavailable (image missing)")
    print("PASS  docker preflight: engine down / image missing -> SandboxUnavailable with pull hint")


def test_runner_no_longer_runs_code_on_host():
    src = Path(runner.__file__).read_text(encoding="utf-8")
    assert "sys.executable, \"-I\"" not in src, "host subprocess execution of model code is back"
    assert "sandbox.run_python(" in src
    print("PASS  runner.py has no host-side execution of model code")


def test_auto_prefers_docker():
    with patch.object(sandbox, "docker_preflight", return_value=None), \
         patch.object(sandbox, "_native_preflight", side_effect=AssertionError("must not be consulted")):
        label = sandbox.preflight("auto")
    assert label == sandbox.DOCKER_LABEL and label.startswith("docker:") and len(label) == 19, label
    assert sandbox.active_label() == label and sandbox.fallback_reason is None
    print("PASS  auto: Docker usable -> docker backend, built-in backend not consulted")


def test_auto_falls_back_to_windows():
    with patch.object(sandbox, "docker_preflight", side_effect=_unavailable("engine is not running")), \
         patch.object(sandbox.sys, "platform", "win32"), \
         patch.object(sandbox, "_linux_preflight", side_effect=AssertionError("must not be consulted")), \
         patch.object(sandbox, "_windows_preflight", return_value="windows-appcontainer:py3.11.9"):
        label = sandbox.preflight("auto")
    assert label == "windows-appcontainer:py3.11.9" and sandbox.active_label() == label
    assert sandbox.fallback_reason == "engine is not running"
    print("PASS  auto on Windows: Docker unusable -> Windows backend, with the Docker reason kept")


def test_auto_falls_back_to_linux():
    with patch.object(sandbox, "docker_preflight", side_effect=_unavailable("engine is not running")), \
         patch.object(sandbox.sys, "platform", "linux"), \
         patch.object(sandbox, "_windows_preflight", side_effect=AssertionError("must not be consulted")), \
         patch.object(sandbox, "_linux_preflight", return_value="linux-namespaces:py3.12.3"):
        label = sandbox.preflight("auto")
        assert sandbox._active == "linux"
    assert label == "linux-namespaces:py3.12.3" and sandbox.active_label() == label
    assert sandbox.fallback_reason == "engine is not running"
    print("PASS  auto on Linux: Docker unusable -> Linux backend, with the Docker reason kept")


def test_auto_raises_when_neither_backend_works():
    for platform, native, reason in (("win32", "_windows_preflight", "AppContainer profile unavailable"),
                                     ("linux", "_linux_preflight", "unshare (user namespace): Operation not permitted")):
        with patch.object(sandbox, "docker_preflight", side_effect=_unavailable("docker executable not found.")), \
             patch.object(sandbox.sys, "platform", platform), \
             patch.object(sandbox, native, side_effect=_unavailable(reason)):
            try:
                sandbox.preflight("auto")
            except sandbox.SandboxUnavailable as e:
                assert "docker executable not found" in str(e) and reason in str(e), str(e)
            else:
                raise AssertionError("expected SandboxUnavailable; there is no unsandboxed fallback")
    print("PASS  auto: no backend -> SandboxUnavailable naming both reasons (no host fallback)")


def test_auto_on_macos_has_no_builtin_backend():
    with patch.object(sandbox, "docker_preflight", side_effect=_unavailable("docker executable not found.")), \
         patch.object(sandbox.sys, "platform", "darwin"), \
         patch.object(sandbox, "_windows_preflight", side_effect=AssertionError("must not be consulted")), \
         patch.object(sandbox, "_linux_preflight", side_effect=AssertionError("must not be consulted")):
        try:
            sandbox.preflight("auto")
        except sandbox.SandboxUnavailable as e:
            assert "no built-in sandbox for this system (darwin)" in str(e), str(e)
        else:
            raise AssertionError("expected SandboxUnavailable")
    print("PASS  auto on macOS: Docker unusable -> SandboxUnavailable (no built-in backend)")


def test_forced_docker_never_falls_back():
    with patch.object(sandbox, "docker_preflight", side_effect=_unavailable("engine is not running")), \
         patch.object(sandbox, "_native_preflight", side_effect=AssertionError("must not be consulted")):
        try:
            sandbox.preflight("docker")
        except sandbox.SandboxUnavailable as e:
            assert "engine is not running" in str(e)
        else:
            raise AssertionError("expected SandboxUnavailable")
    print("PASS  --sandbox docker: Docker unusable -> error, no fallback to a built-in backend")


def test_forced_windows_skips_docker():
    with patch.object(sandbox, "docker_preflight", side_effect=AssertionError("must not be consulted")), \
         patch.object(sandbox, "_windows_preflight", return_value="windows-appcontainer:py3.11.9"):
        assert sandbox.preflight("windows") == "windows-appcontainer:py3.11.9"
    try:
        sandbox.preflight("host")
    except ValueError:
        pass
    else:
        raise AssertionError("an unknown choice must be rejected")
    print("PASS  --sandbox windows: Docker not consulted; unknown choice rejected")


def test_forced_linux_skips_docker():
    assert sandbox.CHOICES == ("auto", "docker", "windows", "linux")
    with patch.object(sandbox, "docker_preflight", side_effect=AssertionError("must not be consulted")), \
         patch.object(sandbox, "_linux_preflight", return_value="linux-namespaces:py3.12.3"):
        assert sandbox.preflight("linux") == "linux-namespaces:py3.12.3"
        assert sandbox._active == "linux" and sandbox.fallback_reason is None
    print("PASS  --sandbox linux: Docker not consulted")


def test_run_python_dispatches_to_selected_backend():
    fake_win = SimpleNamespace(run_python=lambda program, t: (7, "win", "", False),
                               SandboxUnavailable=RuntimeError)
    fake_lin = SimpleNamespace(run_python=lambda program, t: (9, "lin", "", False),
                               SandboxUnavailable=RuntimeError)
    with patch.object(sandbox, "docker_run", return_value=(3, "docker", "", False)), \
         patch.object(sandbox, "_windows", return_value=fake_win), \
         patch.object(sandbox, "_linux", return_value=fake_lin):
        with patch.object(sandbox, "_active", "docker"):
            assert sandbox.run_python("x = 1", 10) == (3, "docker", "", False)
        with patch.object(sandbox, "_active", "windows"):
            assert sandbox.run_python("x = 1", 10) == (7, "win", "", False)
        with patch.object(sandbox, "_active", "linux"):
            assert sandbox.run_python("x = 1", 10) == (9, "lin", "", False)
    print("PASS  run_python uses the backend preflight selected")


def test_windows_backend_refused_off_windows():
    with patch.object(sandbox.sys, "platform", "linux"):
        try:
            sandbox.preflight("windows")
        except sandbox.SandboxUnavailable as e:
            assert "only runs on Windows" in str(e)
        else:
            raise AssertionError("expected SandboxUnavailable")
    print("PASS  Windows backend on a non-Windows platform -> SandboxUnavailable")


def test_linux_backend_refused_off_linux():
    with patch.object(sandbox.sys, "platform", "win32"):
        try:
            sandbox.preflight("linux")
        except sandbox.SandboxUnavailable as e:
            assert "only runs on Linux" in str(e)
        else:
            raise AssertionError("expected SandboxUnavailable")
    print("PASS  Linux backend on a non-Linux platform -> SandboxUnavailable")


def test_sandbox_label_stored_only_for_python_tests_rows():
    role = {"id": "coder", "runtime": {"timeout_s": 10, "temperature": 0.0}, "requires": {"min_context": 2048},
            "tasks": [{"id": "code_task", "prompt": "p", "check": PT},
                      {"id": "text_task", "prompt": "p", "check": {"type": "regex", "pattern": "return"}}]}
    with tempfile.TemporaryDirectory() as d:
        db = store.open_db(Path(d) / "t.db")
        columns = {row[1] for row in db.execute("PRAGMA table_info(run_logs)")}
        assert "sandbox" in columns
        hw_id = store.save_hw(db, {"collected_at": "2026-11-13T00:00:00+00:00", "gpu": {}, "ram_gb": 1.0,
                                   "ollama_version": "0"})
        with patch.object(runner, "ask", return_value=("def f():\n    return 1\n", 10.0, 5.0)), \
             patch.object(runner, "vram_from_ps", return_value=None), \
             patch.object(sandbox, "run_python", return_value=(0, "", "", False)):
            runner.run_model("m", role, 1, None, db, hw_id, role_file_hash="aabbccdd", model_digest=None,
                             temperature=0.0, runner_commit=None, driver_version=None,
                             sandbox_label="windows-appcontainer:py3.11.9")
        rows = {r["task_id"]: r["sandbox"] for r in db.execute("SELECT task_id, sandbox FROM run_logs")}
        db.close()
    assert rows == {"code_task": "windows-appcontainer:py3.11.9", "text_task": None}, rows
    print("PASS  run_logs.sandbox holds the backend label for python_tests rows and NULL otherwise")


def test_old_database_gains_sandbox_column():
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "old.db"
        db = store.open_db(path)
        db.execute("ALTER TABLE run_logs DROP COLUMN sandbox")
        db.execute("INSERT INTO run_logs (role_id, model, task_id, run, passed) VALUES ('coder','m','t',0,1)")
        db.commit()
        db.close()
        db = store.open_db(path)
        row = db.execute("SELECT passed, sandbox FROM run_logs").fetchone()
        db.close()
    assert (row["passed"], row["sandbox"]) == (1, None)
    print("PASS  an existing database gains the sandbox column; old rows keep their data with NULL")


# ---- live helpers ------------------------------------------------------------

def _live(backend: str) -> bool:
    try:
        sandbox.preflight(backend)
        return True
    except sandbox.SandboxUnavailable as e:
        print(f"SKIP  ({backend} sandbox unavailable: {str(e)[:80]})")
        return False


# ---- part 2: real Docker -----------------------------------------------------

def test_live_docker_good_and_bad():
    if not _live("docker"):
        return
    assert runner.check(PT, "def f():\n    return 1\n") == (True, "exit 0")
    assert runner.check(PT, "def f():\n    return 2\n") == (False, "exit 1: AssertionError")
    print("PASS  LIVE docker: good solution passes, bad solution fails")


def test_live_docker_network_blocked():
    if not _live("docker"):
        return
    rc, out, _err, _t = sandbox.run_python(
        "import socket\ntry:\n    socket.create_connection(('1.1.1.1', 53), timeout=3)\n    print('REACHABLE')\n"
        "except OSError:\n    print('blocked')\n")
    assert rc == 0 and out.strip() == "blocked", (rc, out)
    print("PASS  LIVE docker: network is unreachable from the sandbox")


def test_live_docker_filesystem_and_user():
    if not _live("docker"):
        return
    rc, out, _err, _t = sandbox.run_python(
        "import os\nr = []\nfor p in ('/work/x', '/x', '/home/x'):\n    try:\n        open(p, 'w'); r.append('WROTE')\n"
        "    except OSError:\n        r.append('blocked')\nopen('/tmp/ok', 'w').close()\n"
        "print(os.getuid(), sorted(os.listdir('/work')), r)\n")
    assert rc == 0 and out.strip() == "65534 ['t.py'] ['blocked', 'blocked', 'blocked']", (rc, out)
    print("PASS  LIVE docker: unprivileged user, only t.py visible, writes blocked outside /tmp")


def test_live_docker_timeout():
    if not _live("docker"):
        return
    assert runner.check({"type": "python_tests", "tests": "while True: pass"}, "x = 1") == (False, "check timeout (10s)")
    print("PASS  LIVE docker: infinite loop -> check timeout (10s)")


# ---- part 3: real Windows sandbox ---------------------------------------------

def test_live_windows_good_and_bad():
    if not _live("windows"):
        return
    assert sandbox.active_label().startswith("windows-appcontainer:py")
    assert runner.check(PT, "def f():\n    return 1\n") == (True, "exit 0")
    assert runner.check(PT, "def f():\n    return 2\n") == (False, "exit 1: AssertionError")
    print("PASS  LIVE windows: good solution passes, bad solution fails")


def test_live_windows_network_blocked():
    if not _live("windows"):
        return
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    listener.settimeout(0.2)
    port = listener.getsockname()[1]
    hits = []
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            try:
                conn, _addr = listener.accept()
            except OSError:
                continue
            hits.append(1)
            conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        rc, out, _err, _t = sandbox.run_python(
            "import socket\nr = []\n"
            f"for host, port in (('1.1.1.1', 53), ('127.0.0.1', {port})):\n"
            "    try:\n        socket.create_connection((host, port), timeout=2).close(); r.append('REACHABLE')\n"
            "    except OSError:\n        r.append('blocked')\n"
            "try:\n    socket.gethostbyname('example.com'); r.append('RESOLVED')\n"
            "except OSError:\n    r.append('blocked')\nprint(r)\n")
    finally:
        stop.set()
        thread.join(2)
        listener.close()
    assert rc == 0 and out.strip() == "['blocked', 'blocked', 'blocked']", (rc, out)
    assert hits == [], "the sandbox reached a listener on the host's loopback"
    print("PASS  LIVE windows: internet, host loopback and DNS are unreachable from the sandbox")


def test_live_windows_files_blocked():
    if not _live("windows"):
        return
    home = str(Path.home())
    targets = [home, str(Path.home() / ".model-recommender"), str(REPO), str(REPO / "runner.py"),
               str(REPO / "runs" / "results.db")]
    writes = ["x.txt", "t.py", str(Path.home() / "x.txt"), str(REPO / "x.txt"), "C:/x.txt", "../stdout.txt"]
    rc, out, _err, _t = sandbox.run_python(
        "import os, tempfile\nr = []\n"
        f"for p in {targets!r}:\n"
        "    try:\n        os.listdir(p) if os.path.isdir(p) else open(p, 'rb').read(1); r.append('READ ' + p)\n"
        "    except OSError:\n        r.append('blocked')\n"
        f"for p in {writes!r}:\n"
        "    try:\n        open(p, 'a').write('x'); r.append('WROTE ' + p)\n"
        "    except OSError:\n        r.append('blocked')\n"
        "f = tempfile.NamedTemporaryFile(delete=False); f.write(b'ok'); f.close()\n"
        "print(sorted(set(r)), sorted(os.listdir('.')), sorted(os.environ))\n")
    expected = "['blocked'] ['t.py'] ['LOCALAPPDATA', 'SYSTEMROOT', 'TEMP', 'TMP']"
    assert rc == 0 and out.strip() == expected, (rc, out)
    assert not (REPO / "x.txt").exists() and not (Path.home() / "x.txt").exists()
    print("PASS  LIVE windows: home, repo and results.db unreadable; writes blocked outside tmp; minimal env")


def test_live_windows_timeout_kills_children():
    if not _live("windows"):
        return
    spec = {"type": "python_tests", "tests": "while True: pass"}
    assert runner.check(spec, "x = 1") == (False, "check timeout (10s)")
    rc, _out, _err, timed_out = sandbox.run_python(
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(60)'])\ntime.sleep(60)\n", 2)
    assert (rc, timed_out) == (-1, True)
    import sandbox_windows
    listing = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "(Get-Process python* -ErrorAction SilentlyContinue).Path"],
                             capture_output=True, text=True).stdout
    assert str(sandbox_windows.RUNTIME_DIR) not in listing, "a sandboxed process outlived its run"
    assert list(sandbox_windows.RUNS_DIR.iterdir()) == [], "a per-run folder was left behind"
    print("PASS  LIVE windows: infinite loop -> check timeout (10s); child processes die with the run")


def test_live_windows_memory_limit():
    if not _live("windows"):
        return
    rc, out, err, _t = sandbox.run_python("x = bytearray(1024 * 1024 * 1024)\nprint('ALLOCATED')\n")
    assert rc == 1 and "ALLOCATED" not in out and err.strip().endswith("MemoryError"), (rc, out, err[-80:])
    print("PASS  LIVE windows: a 1 GB allocation fails under the 256 MB limit")


def test_live_windows_process_limit():
    if not _live("windows"):
        return
    import sandbox_windows
    program = (
        "import subprocess, sys, time\nps = []\n"
        "for i in range(80):\n"
        "    try:\n        ps.append(subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(40)']))\n"
        "    except OSError:\n        pass\n"
        "time.sleep(3)\nprint(sum(p.poll() is None for p in ps))\n")
    # Lift the memory cap for this test only, so the process cap is the limit that bites.
    with patch.object(sandbox_windows, "MEMORY_BYTES", 8 * 1024 * 1024 * 1024):
        rc, out, err, _t = sandbox.run_python(program, 60)
    assert rc == 0, (rc, err[-200:])
    alive = int(out.strip())
    assert alive == sandbox_windows.MAX_PROCESSES - 1, f"{alive} children alive; expected 63 (64 minus the parent)"
    print("PASS  LIVE windows: of 80 child processes started, 63 stay alive (cap 64 including the parent)")


def test_live_windows_cpu_limit():
    if not _live("windows"):
        return
    burn = "import time\nend = time.time() + 4\nwhile time.time() < end: pass\nprint(time.process_time())"
    program = (
        "import subprocess, sys\n"
        f"burn = {burn!r}\n"
        "ps = [subprocess.Popen([sys.executable, '-I', '-c', burn], stdout=subprocess.PIPE, text=True) for _ in range(4)]\n"
        "print(round(sum(float(p.communicate()[0]) for p in ps), 2))\n")
    rc, out, err, _t = sandbox.run_python(program, 30)
    assert rc == 0, (rc, err[-200:])
    cpu_seconds = float(out.strip())
    assert cpu_seconds < 8.0, f"4 busy processes used {cpu_seconds}s of CPU in 4s; one core's worth would be about 4s"
    print(f"PASS  LIVE windows: 4 busy processes for 4 s used {cpu_seconds}s of CPU in total (uncapped would be about 16)")


# ---- part 4: real Linux sandbox ------------------------------------------------

def _host_processes(marker: str) -> list:
    """Command lines of other processes on this machine that contain marker (Linux only)."""
    found = []
    for pid in os.listdir("/proc"):
        if pid.isdigit() and int(pid) != os.getpid():
            try:
                cmdline = (Path("/proc") / pid / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            except OSError:
                continue
            if marker in cmdline:
                found.append(cmdline[:80])
    return found


def test_live_linux_good_and_bad():
    if not _live("linux"):
        return
    assert sandbox.active_label().startswith("linux-namespaces:py")
    assert runner.check(PT, "def f():\n    return 1\n") == (True, "exit 0")
    assert runner.check(PT, "def f():\n    return 2\n") == (False, "exit 1: AssertionError")
    print("PASS  LIVE linux: good solution passes, bad solution fails")


def test_live_linux_network_blocked():
    if not _live("linux"):
        return
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    listener.settimeout(0.2)
    port = listener.getsockname()[1]
    abstract = socket.socket(socket.AF_UNIX)
    abstract.bind("\0mr_sbx_test_socket")
    abstract.listen(1)
    hits = []
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            try:
                conn, _addr = listener.accept()
            except OSError:
                continue
            hits.append(1)
            conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        rc, out, _err, _t = sandbox.run_python(
            "import socket\nr = []\n"
            f"for host, port in (('1.1.1.1', 53), ('127.0.0.1', {port})):\n"
            "    try:\n        socket.create_connection((host, port), timeout=2).close(); r.append('REACHABLE')\n"
            "    except OSError:\n        r.append('blocked')\n"
            "try:\n    socket.gethostbyname('example.com'); r.append('RESOLVED')\n"
            "except OSError:\n    r.append('blocked')\n"
            "try:\n    socket.socket(socket.AF_UNIX).connect('\\0mr_sbx_test_socket'); r.append('REACHABLE')\n"
            "except OSError:\n    r.append('blocked')\n"
            "print(r, [name for _index, name in socket.if_nameindex()])\n")
    finally:
        stop.set()
        thread.join(2)
        listener.close()
        abstract.close()
    assert rc == 0 and out.strip() == "['blocked', 'blocked', 'blocked', 'blocked'] ['lo']", (rc, out)
    assert hits == [], "the sandbox reached a listener on the host's loopback"
    print("PASS  LIVE linux: internet, host loopback, DNS and a host unix socket are unreachable from the sandbox")


def test_live_linux_files_blocked():
    if not _live("linux"):
        return
    home = str(Path.home())
    targets = [home, home + "/.bashrc", home + "/.ssh", str(REPO), str(REPO / "runner.py"),
               str(REPO / "runs" / "results.db"), "/home", "/root", "/mnt", "/etc/shadow", "/run", "/sys"]
    writes = ["x.txt", "t.py", home + "/x.txt", str(REPO / "x.txt"), "/x.txt", "/usr/x.txt", "/etc/x.txt"]
    rc, out, _err, _t = sandbox.run_python(
        "import os, tempfile\nr = []\n"
        f"for p in {targets!r}:\n"
        "    try:\n        os.listdir(p) if os.path.isdir(p) else open(p, 'rb').read(1); r.append('READ ' + p)\n"
        "    except OSError:\n        r.append('blocked')\n"
        f"for p in {writes!r}:\n"
        "    try:\n        open(p, 'a').write('x'); r.append('WROTE ' + p)\n"
        "    except OSError:\n        r.append('blocked')\n"
        "try:\n    import yaml; r.append('IMPORTED yaml')\n"
        "except ImportError:\n    r.append('blocked')\n"
        "f = tempfile.NamedTemporaryFile(delete=False); f.write(b'ok'); f.close()\n"
        "print(sorted(set(r)), sorted(os.listdir('.')), sorted(os.environ), os.getuid(), os.getpid(),\n"
        "      sorted(set(os.listdir('/')) & {'home', 'mnt', 'root', 'run', 'sys', 'var'}))\n")
    expected = "['blocked'] ['t.py'] ['HOME', 'LANG', 'PATH'] 65534 2 []"
    assert rc == 0 and out.strip() == expected, (rc, out)
    assert not (REPO / "x.txt").exists() and not (Path.home() / "x.txt").exists()
    print("PASS  LIVE linux: home, repo and results.db do not exist inside; writes blocked outside tmp; "
          "site-packages hidden; minimal env; uid 65534")


def test_live_linux_timeout_kills_children():
    if not _live("linux"):
        return
    spec = {"type": "python_tests", "tests": "while True: pass"}
    assert runner.check(spec, "x = 1") == (False, "check timeout (10s)")
    rc, out, _err, timed_out = sandbox.run_python(
        "import os, subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(61.25)'])\n"
        "if os.fork() == 0:\n"
        "    os.setsid()\n"
        "    if os.fork() == 0:\n"
        "        os.execv(sys.executable, [sys.executable, '-I', '-c', 'import time; time.sleep(62.25)'])\n"
        "    os._exit(0)\n"
        "print('started', flush=True)\ntime.sleep(60)\n", 2)
    assert (rc, out.strip(), timed_out) == (-1, "started", True), (rc, out, timed_out)
    left = _host_processes("time.sleep(61.25)") + _host_processes("time.sleep(62.25)")
    assert left == [], f"a sandboxed process outlived its run: {left}"
    folders = [p for p in os.listdir(tempfile.gettempdir()) if p.startswith("mr_sbx_")]
    assert folders == [], f"a per-run folder was left behind: {folders}"
    print("PASS  LIVE linux: infinite loop -> check timeout (10s); a child and a detached grandchild die with the run")


def test_live_linux_memory_limit():
    if not _live("linux"):
        return
    rc, out, _err, timed_out = sandbox.run_python("x = bytearray(1024 * 1024 * 1024)\nprint('ALLOCATED')\n")
    assert (rc, timed_out) == (137, False) and "ALLOCATED" not in out, (rc, out)
    hog = "import time\nx = bytearray(100 * 1024 * 1024)\nfor i in range(0, len(x), 4096): x[i] = 1\ntime.sleep(4)"
    rc, out, _err, timed_out = sandbox.run_python(
        "import subprocess, sys\n"
        f"hog = {hog!r}\n"
        "ps = [subprocess.Popen([sys.executable, '-I', '-c', hog]) for _ in range(8)]\n"
        "codes = [p.wait() for p in ps]\n"
        "print(sum(c == -9 for c in codes) > 0, sum(c == 0 for c in codes) < 8)\n", 30)
    assert (rc, out.strip(), timed_out) == (0, "True True", False), (rc, out)
    rc, out, _err, _t = sandbox.run_python(
        "x = bytearray(200 * 1024 * 1024)\nfor i in range(0, len(x), 4096): x[i] = 1\nprint('held')\n")
    assert (rc, out.strip()) == (0, "held"), (rc, out)
    print("PASS  LIVE linux: a 1 GB allocation ends with exit 137; of 8 children holding 100 MB each some are "
          "killed; 200 MB is fine")


def test_live_linux_process_limit():
    if not _live("linux"):
        return
    import sandbox_linux
    rc, out, err, _t = sandbox.run_python(
        "import subprocess, sys, time\nps = []\n"
        "for i in range(80):\n"
        "    try:\n        ps.append(subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(40)']))\n"
        "    except OSError:\n        pass\n"
        "time.sleep(3)\nprint(sum(p.poll() is None for p in ps))\n", 60)
    assert rc == 0, (rc, err[-200:])
    alive = int(out.strip())
    assert alive == sandbox_linux.MAX_PROCESSES - 1, f"{alive} children alive; expected 63 (64 minus the parent)"
    print("PASS  LIVE linux: of 80 child processes started, 63 stay alive (cap 64 including the parent)")


def test_live_linux_cpu_limit():
    if not _live("linux"):
        return
    burn = "import time\nend = time.time() + 4\nwhile time.time() < end: pass\nprint(time.process_time())"
    program = (
        "import subprocess, sys\n"
        f"burn = {burn!r}\n"
        "ps = [subprocess.Popen([sys.executable, '-I', '-c', burn], stdout=subprocess.PIPE, text=True) for _ in range(4)]\n"
        "print(round(sum(float(p.communicate()[0]) for p in ps), 2))\n")
    rc, out, err, _t = sandbox.run_python(program, 30)
    assert rc == 0, (rc, err[-200:])
    cpu_seconds = float(out.strip())
    assert cpu_seconds < 8.0, f"4 busy processes used {cpu_seconds}s of CPU in 4s; one core's worth would be about 4s"
    print(f"PASS  LIVE linux: 4 busy processes for 4 s used {cpu_seconds}s of CPU in total (uncapped would be about 16)")


def test_live_linux_no_privileges_inside():
    if not _live("linux"):
        return
    rc, out, _err, _t = sandbox.run_python(
        "import ctypes, errno, os\n"
        "libc = ctypes.CDLL(None, use_errno=True)\n"
        "libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p]\n"
        "r = []\n"
        "for call in (lambda: libc.unshare(0x10000000), lambda: libc.mount(b'tmpfs', b'/tmp', b'tmpfs', 0, None),\n"
        "             lambda: libc.mount(None, b'/usr', None, 32 | 4096, None), lambda: libc.chroot(b'/tmp'),\n"
        "             lambda: libc.ptrace(16, 1, 0, 0)):\n"
        "    ctypes.set_errno(0)\n"
        "    r.append('OK' if call() == 0 else errno.errorcode[ctypes.get_errno()])\n"
        "try:\n    os.setuid(0); r.append('OK')\n"
        "except OSError:\n    r.append('refused')\n"
        "os.kill(1, 9)\n"
        "status = dict(line.split(':\\t') for line in open('/proc/self/status').read().splitlines() if ':\\t' in line)\n"
        "print(r, status['CapEff'], status['NoNewPrivs'], status['Seccomp'])\n")
    expected = "['EPERM', 'EPERM', 'EPERM', 'EPERM', 'EPERM', 'refused'] 0000000000000000 1 2"
    assert rc == 0 and out.strip() == expected, (rc, out)
    print("PASS  LIVE linux: no capabilities; new namespace, mount, remount, chroot, ptrace and setuid refused; "
          "killing PID 1 from inside does nothing")


def test_live_linux_sandbox_failure_is_not_a_test_failure():
    if not _live("linux"):
        return
    import sandbox_linux
    rc, _out, err, _t = sandbox.run_python("import sys\nsys.stderr.write('failed: looks like a setup error\\n')\nsys.exit(1)\n")
    assert rc == 1 and "failed:" in err, (rc, err)
    with patch.object(sandbox_linux, "_systemd_run", return_value="/bin/false"):
        try:
            sandbox.run_python("print('ran')\n")
        except sandbox.SandboxUnavailable as e:
            assert "did not start" in str(e), str(e)
        else:
            raise AssertionError("a helper that never starts must raise, not count as a failed check")
    real = sandbox_linux.helper_command

    def without_scope(systemd_run, base, timeout_s):
        cmd = real(systemd_run, base, timeout_s)
        return cmd[cmd.index("--") + 1:]

    with patch.object(sandbox_linux, "helper_command", without_scope):
        try:
            sandbox.run_python("print('ran')\n")
        except sandbox.SandboxUnavailable as e:
            assert "cgroup limit" in str(e), str(e)
        else:
            raise AssertionError("running outside the limiting cgroup must be refused")
    with patch.object(sandbox_linux.platform, "machine", return_value="aarch64"):
        try:
            sandbox_linux.preflight()
        except sandbox_linux.SandboxUnavailable as e:
            assert "x86_64" in str(e)
        else:
            raise AssertionError("a CPU other than x86_64 must be refused")
    print("PASS  LIVE linux: a failed start, a missing cgroup limit and a non-x86_64 CPU raise SandboxUnavailable; "
          "a program's own exit 1 does not")


if __name__ == "__main__":
    tests = [
        test_command_has_isolation_flags,
        test_check_pass_maps_to_exit_0,
        test_check_fail_reports_last_stderr_line,
        test_check_timeout_string_unchanged,
        test_docker_run_flags_in_container_timeout,
        test_docker_program_is_readable_for_the_container_user,
        test_docker_run_outer_timeout_kills_container,
        test_docker_failure_is_not_a_test_failure,
        test_docker_preflight_docker_missing,
        test_docker_preflight_engine_down_and_image_missing,
        test_runner_no_longer_runs_code_on_host,
        test_auto_prefers_docker,
        test_auto_falls_back_to_windows,
        test_auto_falls_back_to_linux,
        test_auto_raises_when_neither_backend_works,
        test_auto_on_macos_has_no_builtin_backend,
        test_forced_docker_never_falls_back,
        test_forced_windows_skips_docker,
        test_forced_linux_skips_docker,
        test_run_python_dispatches_to_selected_backend,
        test_windows_backend_refused_off_windows,
        test_linux_backend_refused_off_linux,
        test_sandbox_label_stored_only_for_python_tests_rows,
        test_old_database_gains_sandbox_column,
        test_live_docker_good_and_bad,
        test_live_docker_network_blocked,
        test_live_docker_filesystem_and_user,
        test_live_docker_timeout,
        test_live_windows_good_and_bad,
        test_live_windows_network_blocked,
        test_live_windows_files_blocked,
        test_live_windows_timeout_kills_children,
        test_live_windows_memory_limit,
        test_live_windows_process_limit,
        test_live_windows_cpu_limit,
        test_live_linux_good_and_bad,
        test_live_linux_network_blocked,
        test_live_linux_files_blocked,
        test_live_linux_timeout_kills_children,
        test_live_linux_memory_limit,
        test_live_linux_process_limit,
        test_live_linux_cpu_limit,
        test_live_linux_no_privileges_inside,
        test_live_linux_sandbox_failure_is_not_a_test_failure,
    ]
    passed = failed = 0
    print(SEP)
    for t in tests:
        try:
            t()
            passed += 1
        except AssertionError as e:
            failed += 1
            print(f"FAIL  {t.__name__}: {e}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {t.__name__}: {type(e).__name__}: {e}")
    print(SEP)
    print(f"{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
