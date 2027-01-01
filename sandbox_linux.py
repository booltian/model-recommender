"""Linux backend for sandbox.py: run model-written Python without Docker.

Isolation per run:
  * New user, mount, PID, network, IPC and UTS namespaces, created without
    root. The program sees a private read-only root holding only /usr (and
    /lib*, /bin, /sbin as the host has them), the interpreter's own folder
    if it is elsewhere, /work with t.py, a 16 MB /tmp and /dev/shm, a fresh
    /proc and five device nodes. The home folder and the repo do not exist
    there. site-packages folders are covered by an empty folder.
  * The network namespace has only its own loopback: no route to the
    internet, the local network or the host's loopback.
  * A systemd user scope (cgroup v2) holds the limits: memory for the whole
    run, task count, one core's worth of CPU. When the run goes over the
    memory limit the kernel kills its largest process (exit code 137 when
    that is the program itself), as in the Docker backend.
  * The program is not PID 1: a small init process is, and when it exits
    (program finished, or time limit hit) the kernel kills every process
    left in the namespace.
  * no_new_privs and a seccomp filter that refuses new namespaces, mounting,
    ptrace and similar calls.

Weaker than the Docker backend: /usr stays readable, the interpreter is the
host's rather than a pinned image, and the code runs as the current account
mapped to uid 65534 instead of as a separate user. Refuses to start where it
cannot do all of the above: no unprivileged user namespaces (the default on
Ubuntu 24.04 and later), no systemd user session, or a CPU other than x86_64.
Standard library only (ctypes, plus systemd-run which ships with systemd). No
root needed. Import this module only on Linux.

    preflight()               -> None, or raises SandboxUnavailable
    run_python(program, 10)   -> (exit_code, stdout, stderr, timed_out)
"""
import ctypes
import errno
import fcntl
import os
import platform
import re
import resource
import shutil
import signal
import site
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

MEMORY_MB = 256
HELPER_MEMORY_MB = 8          # the helper and init processes share the scope with the program
MAX_PROCESSES = 64
HELPER_PROCESSES = 2
CPUS = 1                      # same budget as the Docker backend
TMP_SIZE = "16m"
INNER_ID = 65534              # uid and gid the program sees
STARTUP_ALLOWANCE_S = 20      # outer guard on top of the limit init enforces
TIMEOUT_EXIT = 124
SELF_TEST = ("import bz2, ctypes, decimal, hashlib, lzma, sqlite3, ssl, zlib\n"
             "print('sandbox-ok')\n")
LABEL = "linux-namespaces:py" + ".".join(str(n) for n in sys.version_info[:3])

CLONE_NEWNS, CLONE_NEWCGROUP, CLONE_NEWUTS, CLONE_NEWIPC = 0x00020000, 0x02000000, 0x04000000, 0x08000000
CLONE_NEWUSER, CLONE_NEWPID, CLONE_NEWNET = 0x10000000, 0x20000000, 0x40000000
NAMESPACES = CLONE_NEWNS | CLONE_NEWUTS | CLONE_NEWIPC | CLONE_NEWUSER | CLONE_NEWPID | CLONE_NEWNET
MS_RDONLY, MS_NOSUID, MS_NODEV, MS_NOEXEC, MS_REMOUNT = 1, 2, 4, 8, 32
MS_NOATIME, MS_NODIRATIME, MS_BIND, MS_REC, MS_PRIVATE, MS_RELATIME = 1024, 2048, 4096, 16384, 1 << 18, 1 << 21
ST_RELATIME = 4096
MNT_DETACH = 2
PR_SET_PDEATHSIG, PR_SET_SECCOMP, PR_SET_NO_NEW_PRIVS = 1, 22, 38
SECCOMP_MODE_FILTER = 2
SIOCGIFFLAGS, SIOCSIFFLAGS, IFF_UP = 0x8913, 0x8914, 1

# x86_64 system call numbers. The filter answers EPERM for each of these.
SYS_PIVOT_ROOT = 155
DENIED_SYSCALLS = {
    "unshare": 272, "setns": 308, "mount": 165, "umount2": 166, "pivot_root": 155, "chroot": 161,
    "open_tree": 428, "move_mount": 429, "fsopen": 430, "fsconfig": 431, "fsmount": 432, "fspick": 433,
    "mount_setattr": 442, "open_by_handle_at": 304, "name_to_handle_at": 303,
    "ptrace": 101, "process_vm_readv": 310, "process_vm_writev": 311, "kcmp": 312,
    "keyctl": 250, "add_key": 248, "request_key": 249, "bpf": 321, "perf_event_open": 298, "userfaultfd": 323,
    "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
    "kexec_load": 246, "kexec_file_load": 320, "init_module": 175, "finit_module": 313, "delete_module": 176,
    "swapon": 167, "swapoff": 168, "reboot": 169, "sethostname": 170, "setdomainname": 171,
    "acct": 163, "quotactl": 179, "settimeofday": 164, "clock_settime": 227, "adjtimex": 159,
    "clock_adjtime": 305, "syslog": 103, "iopl": 172, "ioperm": 173, "vhangup": 153,
}
SYS_CLONE, SYS_CLONE3 = 56, 435
AUDIT_ARCH_X86_64 = 0xC000003E
X32_SYSCALL_BIT = 0x40000000
SECCOMP_ALLOW, SECCOMP_KILL, SECCOMP_ERRNO = 0x7FFF0000, 0x80000000, 0x00050000
BPF_LOAD, BPF_JEQ, BPF_JGE, BPF_JSET, BPF_RET = 0x20, 0x15, 0x35, 0x45, 0x06

libc = ctypes.CDLL(None, use_errno=True)
libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p]
libc.umount2.argtypes = [ctypes.c_char_p, ctypes.c_int]
libc.syscall.restype = ctypes.c_long


class SandboxUnavailable(RuntimeError):
    """The Linux sandbox could not be set up; no code was run."""


class SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]


def _os_error(what: str) -> OSError:
    number = ctypes.get_errno()
    return OSError(number, f"{what}: {os.strerror(number)}")


# ---- seccomp filter -------------------------------------------------------

def _instruction(code: int, jump_true: int, jump_false: int, value: int) -> bytes:
    return struct.pack("HBBI", code, jump_true, jump_false, value)


def seccomp_program() -> bytes:
    """A BPF program: refuse the listed calls and clone() with a namespace flag; allow the rest."""
    refuse = _instruction(BPF_RET, 0, 0, SECCOMP_ERRNO | errno.EPERM)
    prog = [_instruction(BPF_LOAD, 0, 0, 4),                           # architecture
            _instruction(BPF_JEQ, 1, 0, AUDIT_ARCH_X86_64),
            _instruction(BPF_RET, 0, 0, SECCOMP_KILL),
            _instruction(BPF_LOAD, 0, 0, 0),                           # system call number
            _instruction(BPF_JGE, 0, 1, X32_SYSCALL_BIT), refuse]
    for number in sorted(set(DENIED_SYSCALLS.values())):
        prog += [_instruction(BPF_JEQ, 0, 1, number), refuse]
    # clone3 hides its flags behind a pointer; "not implemented" makes glibc fall back to clone.
    prog += [_instruction(BPF_JEQ, 0, 1, SYS_CLONE3), _instruction(BPF_RET, 0, 0, SECCOMP_ERRNO | errno.ENOSYS)]
    prog += [_instruction(BPF_JEQ, 0, 3, SYS_CLONE),
             _instruction(BPF_LOAD, 0, 0, 16),                         # first argument: the flags
             _instruction(BPF_JSET, 0, 1, NAMESPACES | CLONE_NEWCGROUP), refuse,
             _instruction(BPF_RET, 0, 0, SECCOMP_ALLOW)]
    return b"".join(prog)


def _install_seccomp() -> None:
    raw = seccomp_program()
    buffer = ctypes.create_string_buffer(raw, len(raw))
    prog = SockFprog(len(raw) // 8, ctypes.addressof(buffer))
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(prog), 0, 0) != 0:
        raise _os_error("prctl(seccomp)")


# ---- helper side: runs as `python -I sandbox_linux.py --inner <folder> <seconds>` ----------

def _report(status: int, text: str) -> None:
    """Append a line to the run's status file. The sandboxed program can never reach this file."""
    os.write(status, (text + "\n").encode("utf-8", "replace"))


def _give_up(status: int, error: Exception) -> None:
    _report(status, f"failed: {type(error).__name__}: {error}")
    os._exit(1)


def _write(path: str, text: str) -> None:
    with open(path, "w") as f:
        f.write(text)


def _mount(source: Optional[str], target: str, fstype: Optional[str], flags: int, data: Optional[str] = None) -> None:
    def raw(s: Optional[str]) -> Optional[bytes]:
        return os.fsencode(s) if s is not None else None
    if libc.mount(raw(source), raw(target), raw(fstype), flags, raw(data)) != 0:
        raise _os_error(f"mount {target}")


def _mounts_under(path: str) -> list[str]:
    """Mount points at or below path, from /proc/self/mountinfo (octal escapes decoded)."""
    found = []
    with open("/proc/self/mountinfo", "rb") as f:
        for line in f:
            raw = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m.group(1), 8)]), line.split(b" ")[4])
            point = os.fsdecode(raw)
            if point == path or point.startswith(path + "/"):
                found.append(point)
    return found


def _current_mount_flags(path: str) -> int:
    """The flags a remount has to repeat; the kernel refuses to drop them inside a user namespace."""
    f = os.statvfs(path).f_flag
    flags = f & (MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC | MS_NOATIME | MS_NODIRATIME)
    return flags | (MS_RELATIME if f & ST_RELATIME else 0)


def _bind_read_only(source: str, target: str) -> None:
    """Show source (with anything mounted below it) at target: read-only, no setuid, no devices."""
    _mount(source, target, None, MS_BIND | MS_REC)
    for point in _mounts_under(target):
        _mount(None, point, None, MS_REMOUNT | MS_BIND | MS_RDONLY | MS_NOSUID | MS_NODEV | _current_mount_flags(point))


def _check_cgroup_limits() -> None:
    """Refuse to continue unless this process sits in a cgroup that really carries the limits."""
    lines = Path("/proc/self/cgroup").read_text().splitlines()
    own = [line[3:] for line in lines if line.startswith("0::")]
    if not own:
        raise OSError("cgroup v2 is required")
    base = Path("/sys/fs/cgroup" + own[0])
    expected = {"memory.max": str((MEMORY_MB + HELPER_MEMORY_MB) * 1024 * 1024), "memory.swap.max": "0",
                "pids.max": str(MAX_PROCESSES + HELPER_PROCESSES)}
    for name, wanted in expected.items():
        got = (base / name).read_text().strip() if (base / name).is_file() else "missing"
        if got != wanted:
            raise OSError(f"cgroup limit {name} is {got}, expected {wanted}")
    cpu = (base / "cpu.max").read_text().split() if (base / "cpu.max").is_file() else ["missing"]
    if len(cpu) != 2 or not cpu[0].isdigit() or int(cpu[0]) > CPUS * int(cpu[1]):
        raise OSError(f"cgroup limit cpu.max is {' '.join(cpu)}, expected {CPUS} core")


def _python_layout() -> tuple[str, str, list[str]]:
    """(interpreter, its install folder, site-packages folders to hide), all as real paths."""
    exe = os.path.realpath(sys.executable)
    prefix = os.path.realpath(sys.base_prefix)
    packages = site.getsitepackages() + site.getsitepackages([sys.base_prefix, sys.base_exec_prefix])
    return exe, prefix, sorted({os.path.realpath(p) for p in packages})


def _enter_namespaces() -> None:
    uid, gid = os.getuid(), os.getgid()
    if libc.unshare(NAMESPACES) != 0:
        raise _os_error("unshare (user namespace)")
    _write("/proc/self/setgroups", "deny")
    _write("/proc/self/uid_map", f"{INNER_ID} {uid} 1")
    _write("/proc/self/gid_map", f"{INNER_ID} {gid} 1")


def _add_system_folders(root: str, prefix: str, hidden: list[str]) -> None:
    os.mkdir(root + "/usr")
    _bind_read_only("/usr", root + "/usr")
    for name in ("bin", "sbin", "lib", "lib32", "lib64", "libx32"):
        host = "/" + name
        if os.path.islink(host):
            os.symlink(os.readlink(host), root + host)
        elif os.path.isdir(host):
            os.mkdir(root + host)
            _bind_read_only(host, root + host)
    if prefix != "/usr" and not prefix.startswith("/usr/"):
        os.makedirs(root + prefix)
        _bind_read_only(prefix, root + prefix)
    for folder in hidden:
        if os.path.isdir(root + folder):
            _mount("tmpfs", root + folder, "tmpfs", MS_RDONLY | MS_NOSUID | MS_NODEV, "size=4k,mode=555")


def _add_etc_dev_proc_tmp(root: str) -> None:
    for folder in ("etc", "dev", "dev/shm", "proc", "tmp"):
        os.mkdir(f"{root}/{folder}")
    if os.path.isfile("/etc/ld.so.cache"):
        _write(root + "/etc/ld.so.cache", "")
        _bind_read_only("/etc/ld.so.cache", root + "/etc/ld.so.cache")
    _write(root + "/etc/passwd", f"nobody:x:{INNER_ID}:{INNER_ID}:nobody:/nonexistent:/usr/sbin/nologin\n")
    _write(root + "/etc/group", f"nogroup:x:{INNER_ID}:\n")
    for device in ("null", "zero", "full", "random", "urandom"):
        _write(f"{root}/dev/{device}", "")
        _mount("/dev/" + device, f"{root}/dev/{device}", None, MS_BIND)
    os.symlink("/proc/self/fd", root + "/dev/fd")
    _mount("tmpfs", root + "/dev/shm", "tmpfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, f"size={TMP_SIZE},mode=1777")
    _mount("tmpfs", root + "/tmp", "tmpfs", MS_NOSUID | MS_NODEV, f"size={TMP_SIZE},mode=1777")
    _mount("proc", root + "/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC)


def _build_root(base: str, prefix: str, hidden: list[str]) -> None:
    """Build the private root under base/root and make it this process's /."""
    root = base + "/root"
    _mount(None, "/", None, MS_REC | MS_PRIVATE)              # nothing done here reaches the host's mounts
    _mount("tmpfs", root, "tmpfs", MS_NOSUID | MS_NODEV, "size=1m,mode=755")
    _add_system_folders(root, prefix, hidden)
    _add_etc_dev_proc_tmp(root)
    os.mkdir(root + "/work")
    _bind_read_only(base + "/work", root + "/work")
    os.chdir(root)
    if libc.syscall(SYS_PIVOT_ROOT, b".", b".") != 0:
        raise _os_error("pivot_root")
    if libc.umount2(b".", MNT_DETACH) != 0:                   # the host's filesystem is now unreachable
        raise _os_error("unmount of the old root")
    os.chdir("/")
    _mount(None, "/", None, MS_REMOUNT | MS_BIND | MS_RDONLY | MS_NOSUID | MS_NODEV)


def _loopback_up() -> None:
    """Enable the private namespace's own loopback, as Docker's --network none has it."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        request = struct.pack("16sH14s", b"lo", 0, b"")
        flags = struct.unpack("16sH14s", fcntl.ioctl(s, SIOCGIFFLAGS, request))[1]
        fcntl.ioctl(s, SIOCSIFFLAGS, struct.pack("16sH14s", b"lo", flags | IFF_UP, b""))


def _become_program(exe: str, status: int) -> None:
    """In the forked child: apply the last restrictions, then replace this process with the program."""
    try:
        signal.pthread_sigmask(signal.SIG_SETMASK, set())
        os.chdir("/work")
        tasks = MAX_PROCESSES + HELPER_PROCESSES
        resource.setrlimit(resource.RLIMIT_NPROC, (tasks, tasks))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            raise _os_error("prctl(no_new_privs)")
        _install_seccomp()
        _report(status, "started")
        env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8"}
        os.execve(exe, [exe, "-I", "-X", "utf8", "/work/t.py"], env)
    except Exception as e:
        _give_up(status, e)


def _exit_code(wait_status: int) -> int:
    if os.WIFSIGNALED(wait_status):
        return 128 + os.WTERMSIG(wait_status)
    return os.WEXITSTATUS(wait_status)


def _reap(program: int) -> Optional[int]:
    """Collect finished children. Returns the program's exit code once it has ended."""
    while True:
        try:
            pid, wait_status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return 1
        if pid == 0:
            return None
        if pid == program:
            return _exit_code(wait_status)


def _wait_for_program(program: int, timeout_s: int) -> Optional[int]:
    """Exit code of the program, or None when the time limit passed. SIGCHLD must be blocked."""
    deadline = time.monotonic() + timeout_s
    while True:
        code = _reap(program)
        if code is not None:
            return code
        remaining = deadline - time.monotonic()
        if remaining <= 0 or signal.sigtimedwait({signal.SIGCHLD}, remaining) is None:
            return _reap(program)


def _init_main(base: str, layout: tuple[str, str, list[str]], timeout_s: int, status: int) -> None:
    """PID 1 of the new PID namespace. When it exits, the kernel kills whatever is left inside."""
    exe, prefix, hidden = layout
    try:
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
        _build_root(base, prefix, hidden)
        _loopback_up()
        socket.sethostname("sandbox")
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGCHLD})
    except Exception as e:
        _give_up(status, e)
    program = os.fork()
    if program == 0:
        _become_program(exe, status)
    code = _wait_for_program(program, timeout_s)
    if code is None:
        _report(status, "timeout")
        os._exit(TIMEOUT_EXIT)
    os._exit(code)


def helper_main(base: str, timeout_s: int) -> None:
    """Entry point of the helper process: create the namespaces, fork init, pass its exit code on."""
    status = os.open(base + "/status", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
        _check_cgroup_limits()
        layout = _python_layout()
        _enter_namespaces()
    except Exception as e:
        _give_up(status, e)
    init = os.fork()
    if init == 0:
        _init_main(base, layout, timeout_s, status)
    _pid, wait_status = os.waitpid(init, 0)
    os._exit(_exit_code(wait_status))


# ---- runner side ----------------------------------------------------------

def _systemd_run() -> str:
    exe = shutil.which("systemd-run")
    if not exe:
        raise SandboxUnavailable("systemd-run not found; the Linux sandbox needs a systemd user session.")
    return exe


def helper_command(systemd_run: str, base: str, timeout_s: int) -> list[str]:
    """The helper, started inside a systemd user scope that carries the limits."""
    return [systemd_run, "--user", "--scope", "--quiet", "--collect",
            "-p", f"MemoryMax={MEMORY_MB + HELPER_MEMORY_MB}M", "-p", "MemorySwapMax=0", "-p", "OOMPolicy=continue",
            "-p", f"TasksMax={MAX_PROCESSES + HELPER_PROCESSES}", "-p", f"CPUQuota={CPUS * 100}%",
            "--", sys.executable, "-I", os.path.abspath(__file__), "--inner", base, str(timeout_s)]


def _hint(reason: str) -> str:
    if "bus" in reason.lower():
        return " The Linux sandbox needs a systemd user session (log in normally rather than through su or cron)."
    if "Operation not permitted" in reason or "Permission denied" in reason:
        return (" This system may forbid unprivileged user namespaces (the default on Ubuntu 24.04 and later)."
                " Use Docker, or have an administrator allow them.")
    return ""


def _result(returncode: int, out: str, err: str, status: str, guard_hit: bool) -> tuple[int, str, str, bool]:
    """Turn what the helper left behind into run_python's result, or raise if the sandbox itself failed."""
    lines = status.splitlines()
    failures = [line for line in lines if line.startswith("failed: ")]
    if failures:
        reason = failures[0][len("failed: "):]
        raise SandboxUnavailable(f"Linux sandbox setup failed: {reason[:300]}.{_hint(reason)}")
    if "started" not in lines:
        reason = err.strip()[-300:] or f"helper exit code {returncode}"
        raise SandboxUnavailable(f"the Linux sandbox did not start: {reason}.{_hint(reason)}")
    if guard_hit or "timeout" in lines:
        return -1, out, err, True
    code = returncode if returncode >= 0 else 128 - returncode
    return code, out, err, False


def run_python(program: str, timeout_s: int = 10) -> tuple[int, str, str, bool]:
    """Run program text in the sandbox. Returns (exit_code, stdout, stderr, timed_out)."""
    systemd_run = _systemd_run()
    with tempfile.TemporaryDirectory(prefix="mr_sbx_") as base:
        os.mkdir(base + "/root")
        os.mkdir(base + "/work")
        Path(base, "work", "t.py").write_text(program, encoding="utf-8")
        p = subprocess.Popen(helper_command(systemd_run, base, timeout_s), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                             errors="replace", start_new_session=True)
        guard_hit = False
        try:
            out, err = p.communicate(timeout=timeout_s + STARTUP_ALLOWANCE_S)
        except subprocess.TimeoutExpired:
            guard_hit = True
            os.killpg(p.pid, signal.SIGKILL)      # the helper and init; init's death ends the namespace
            out, err = p.communicate()
        status_file = Path(base, "status")
        status = status_file.read_text(encoding="utf-8", errors="replace") if status_file.is_file() else ""
    return _result(p.returncode, out, err, status, guard_hit)


def preflight() -> None:
    """Prove the sandbox can run a program on this machine; raise SandboxUnavailable otherwise."""
    if sys.platform != "linux":
        raise SandboxUnavailable("the Linux sandbox only runs on Linux")
    if platform.machine() != "x86_64":
        raise SandboxUnavailable(f"the Linux sandbox is only built for x86_64, not {platform.machine()}")
    code, out, err, _timed_out = run_python(SELF_TEST, 10)
    if code != 0 or out.strip() != "sandbox-ok":
        last = err.strip().splitlines()[-1] if err.strip() else ""
        raise SandboxUnavailable(f"Linux sandbox self-test failed (exit {code}): {last[:200]}")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--inner":
        helper_main(sys.argv[2], int(sys.argv[3]))
    else:
        sys.exit("This file is the Linux backend of sandbox.py; it is not run directly.")
