"""Run model-written Python in a sandbox. Standard library only.

Three backends, chosen once per process by preflight():

  docker   A locked-down container: no network, read-only root filesystem,
           the program folder mounted read-only, unprivileged user, all
           capabilities dropped, no new privileges, memory / CPU / process
           limits, a time limit enforced inside the container, and an
           interpreter pinned by image digest. Preferred when available.
  windows  No Docker needed (sandbox_windows.py): an AppContainer with no
           capabilities plus a job object. No network, no home folder or
           repo access, memory / process / time limits. Weaker than docker:
           system folders stay readable and the interpreter is the host's.
  linux    No Docker needed (sandbox_linux.py): user, mount, PID and network
           namespaces, a systemd cgroup scope and a seccomp filter. No
           network, no home folder or repo access, memory / process / CPU /
           time limits. Weaker than docker: /usr stays readable and the
           interpreter is the host's. Refuses to start where the system
           forbids unprivileged user namespaces or has no systemd session.

preflight("auto") uses docker when it is usable, otherwise the built-in
backend for this system (windows or linux), otherwise raises. macOS has no
built-in backend. There is no unsandboxed fallback, and the backend never
changes mid-process.

    preflight(choice="auto")     -> label of the backend now in use, or raises SandboxUnavailable
    run_python(program, 10)      -> (exit_code, stdout, stderr, timed_out)
    active_label()               -> label of the selected backend, or None
"""
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Optional

# python:3.11-slim, pinned by digest so every run uses the same interpreter.
IMAGE = "python@sha256:07d4824036af339fa1b6ef769cc99d9c10a141769538b52b3b597c84f7a7b535"
PULL_HINT = "docker pull " + IMAGE
MEMORY = "256m"
PIDS = "64"
CPUS = "1"
STARTUP_ALLOWANCE_S = 20     # outer guard on top of the in-container limit
TIMEOUT_EXIT = 124           # coreutils `timeout` exit code when the limit is hit
CHOICES = ("auto", "docker", "windows", "linux")
DOCKER_LABEL = "docker:" + IMAGE.split("sha256:")[1][:12]

_active: Optional[str] = None          # "docker", "windows" or "linux" once preflight() has chosen
_active_label: Optional[str] = None
fallback_reason: Optional[str] = None  # why "auto" did not use docker, when it did not

_DOCKER_DIRS = [
    Path.home() / "AppData" / "Local" / "Programs" / "DockerDesktop" / "resources" / "bin",
    Path("C:/Program Files/Docker/Docker/resources/bin"),
]


class SandboxUnavailable(RuntimeError):
    """No usable sandbox; no code was run."""


def _env() -> dict:
    env = dict(os.environ)
    extra = os.pathsep.join(str(d) for d in _DOCKER_DIRS if d.is_dir())
    if extra:
        env["PATH"] = extra + os.pathsep + env.get("PATH", "")
    return env


def _docker() -> str:
    exe = shutil.which("docker", path=_env()["PATH"])
    if not exe:
        raise SandboxUnavailable("docker executable not found. Install Docker and start it.")
    return exe


def docker_preflight() -> None:
    """Raise SandboxUnavailable unless the engine responds and the pinned image is present."""
    docker = _docker()
    try:
        info = subprocess.run([docker, "info", "--format", "{{.ServerVersion}}"],
                              capture_output=True, text=True, timeout=30, env=_env())
    except subprocess.TimeoutExpired:
        raise SandboxUnavailable("docker engine did not respond within 30s. Is Docker running?")
    if info.returncode != 0:
        raise SandboxUnavailable("docker engine is not running: " + info.stderr.strip()[:200])
    img = subprocess.run([docker, "image", "inspect", IMAGE], capture_output=True, text=True,
                         timeout=30, env=_env())
    if img.returncode != 0:
        raise SandboxUnavailable(f"sandbox image not present. Run once: {PULL_HINT}")


def build_command(docker: str, host_dir: str, name: str, timeout_s: int) -> list[str]:
    return [docker, "run", "--rm", "--name", name,
            "--network", "none",
            "--read-only", "--tmpfs", "/tmp:size=16m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--user", "65534:65534",
            "--memory", MEMORY, "--memory-swap", MEMORY, "--pids-limit", PIDS, "--cpus", CPUS,
            "--pull", "never",
            "-v", f"{host_dir}:/work:ro", "-w", "/work",
            IMAGE, "timeout", "-k", "2", str(timeout_s), "python", "-I", "/work/t.py"]


def docker_run(program: str, timeout_s: int = 10) -> tuple[int, str, str, bool]:
    """Run program text in the Docker sandbox. Returns (exit_code, stdout, stderr, timed_out)."""
    docker = _docker()
    name = "mr_sbx_" + uuid.uuid4().hex[:12]
    with tempfile.TemporaryDirectory(prefix="mr_sbx_") as d:
        (Path(d) / "t.py").write_text(program, encoding="utf-8")
        # mkdtemp folders are 0700: on native Linux the container's user could not read the program
        os.chmod(Path(d) / "t.py", 0o644)
        os.chmod(d, 0o755)
        cmd = build_command(docker, d, name, timeout_s)
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=timeout_s + STARTUP_ALLOWANCE_S, env=_env(),
                               stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            subprocess.run([docker, "kill", name], capture_output=True, env=_env())
            return -1, "", "", True
    if p.returncode == 125:      # docker itself failed (engine down, image missing, bad mount)
        raise SandboxUnavailable("docker run failed: " + p.stderr.strip()[-300:])
    return p.returncode, p.stdout, p.stderr, p.returncode == TIMEOUT_EXIT


# ---- backend selection ---------------------------------------------------

def _windows():
    """Import the Windows backend (only importable on Windows)."""
    if sys.platform != "win32":
        raise SandboxUnavailable("the Windows sandbox only runs on Windows.")
    import sandbox_windows
    return sandbox_windows


def _windows_preflight() -> str:
    """Set up the Windows sandbox and return its label, or raise SandboxUnavailable."""
    win = _windows()
    try:
        win.preflight()
    except win.SandboxUnavailable as e:
        raise SandboxUnavailable(str(e))
    return win.LABEL


def _linux():
    """Import the Linux backend (only importable on Linux)."""
    if sys.platform != "linux":
        raise SandboxUnavailable("the Linux sandbox only runs on Linux.")
    import sandbox_linux
    return sandbox_linux


def _linux_preflight() -> str:
    """Prove the Linux sandbox works here and return its label, or raise SandboxUnavailable."""
    lin = _linux()
    try:
        lin.preflight()
    except lin.SandboxUnavailable as e:
        raise SandboxUnavailable(str(e))
    return lin.LABEL


def _native_preflight() -> tuple[str, str]:
    """(backend name, label) of the built-in sandbox for this system, or raise SandboxUnavailable."""
    if sys.platform == "win32":
        return "windows", _windows_preflight()
    if sys.platform == "linux":
        return "linux", _linux_preflight()
    raise SandboxUnavailable(f"there is no built-in sandbox for this system ({sys.platform}).")


def _select(name: str, label: str) -> str:
    global _active, _active_label
    _active, _active_label = name, label
    return label


def preflight(choice: str = "auto") -> str:
    """Choose the backend for this process and return its label, or raise SandboxUnavailable."""
    global fallback_reason
    if choice not in CHOICES:
        raise ValueError(f"unknown sandbox choice: {choice!r}")
    fallback_reason = None
    if choice == "windows":
        return _select("windows", _windows_preflight())
    if choice == "linux":
        return _select("linux", _linux_preflight())
    try:
        docker_preflight()
        return _select("docker", DOCKER_LABEL)
    except SandboxUnavailable as docker_error:
        if choice == "docker":
            raise
        try:
            name, label = _native_preflight()
        except SandboxUnavailable as native_error:
            raise SandboxUnavailable(f"no sandbox available. Docker: {docker_error} "
                                     f"Built-in sandbox: {native_error}")
        fallback_reason = str(docker_error)
        return _select(name, label)


def active_label() -> Optional[str]:
    return _active_label


def run_python(program: str, timeout_s: int = 10) -> tuple[int, str, str, bool]:
    """Run program text in the selected sandbox. Returns (exit_code, stdout, stderr, timed_out)."""
    if _active is None:
        preflight("auto")
    if _active == "docker":
        return docker_run(program, timeout_s)
    backend = _windows() if _active == "windows" else _linux()
    try:
        return backend.run_python(program, timeout_s)
    except backend.SandboxUnavailable as e:
        raise SandboxUnavailable(str(e))
