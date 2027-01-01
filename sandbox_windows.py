"""Windows backend for sandbox.py: run model-written Python without Docker.

Isolation per run:
  * AppContainer with zero capabilities: Windows denies network access and
    every file that does not explicitly grant this container, so the home
    folder and the repo are unreadable. System folders (C:\\Windows,
    C:\\Program Files) stay readable; that is weaker than the Docker backend.
  * Job object: memory limit, process-count limit, CPU capped at one core's
    worth, no UI access, and every process in it is killed when the time
    limit hits or the run ends.
  * A private read-only copy of this interpreter and its standard library
    (no site-packages) under ~/.model-recommender/sandbox-runtime.
  * One per-run folder: work\\ (read-only, holds t.py) and tmp\\ (writable).

The code runs as the current Windows account inside the container, not as a
separate user, and on the host's Python version rather than a pinned image.
Standard library only (ctypes, plus icacls which ships with Windows). No
admin rights needed. Import this module only on Windows.

    preflight()               -> None, or raises SandboxUnavailable
    run_python(program, 10)   -> (exit_code, stdout, stderr, timed_out)
"""
import ctypes
import ctypes.wintypes as wt
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROFILE = "model-recommender.sandbox"
MEMORY_BYTES = 256 * 1024 * 1024
MAX_PROCESSES = 64
# Not under AppData: the Microsoft Store Python silently redirects writes there.
BASE_DIR = Path.home() / ".model-recommender"
RUNTIME_DIR = BASE_DIR / "sandbox-runtime"
RUNS_DIR = BASE_DIR / "sandbox-runs"
RUNTIME_SKIP = ("site-packages", "__pycache__", "test", "tests", "idlelib", "tkinter", "turtledemo",
                "ensurepip", "lib2to3", "venv")
# Anaconda keeps the DLLs these standard-library modules need in Library\bin, not beside python.exe.
CONDA_DLLS = ("libbz2*.dll", "liblzma*.dll", "sqlite3.dll", "ffi*.dll", "libffi*.dll", "libssl*.dll",
              "libcrypto*.dll", "libexpat*.dll", "zlib*.dll")
RUNTIME_FORMAT = "2"          # bump to force every machine to rebuild its runtime copy
# Standard-library modules backed by native DLLs; the self-test refuses a runtime that cannot load them.
SELF_TEST = ("import bz2, ctypes, decimal, hashlib, lzma, sqlite3, ssl, zlib\n"
             "print('sandbox-ok')\n")
LABEL = "windows-appcontainer:py" + ".".join(str(n) for n in sys.version_info[:3])


class SandboxUnavailable(RuntimeError):
    """The Windows sandbox could not be set up; no code was run."""


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
userenv = ctypes.WinDLL("userenv", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

PSID = ctypes.c_void_p
SIZE_T = ctypes.c_size_t


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", wt.LPVOID), ("bInheritHandle", wt.BOOL)]


class SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [("AppContainerSid", PSID), ("Capabilities", wt.LPVOID),
                ("CapabilityCount", wt.DWORD), ("Reserved", wt.DWORD)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", wt.LPVOID), ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE),
                ("hStdError", wt.HANDLE)]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", wt.LPVOID)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", SIZE_T), ("MaximumWorkingSetSize", SIZE_T),
                ("ActiveProcessLimit", wt.DWORD), ("Affinity", SIZE_T), ("PriorityClass", wt.DWORD),
                ("SchedulingClass", wt.DWORD)]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                               "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", SIZE_T), ("JobMemoryLimit", SIZE_T),
                ("PeakProcessMemoryUsed", SIZE_T), ("PeakJobMemoryUsed", SIZE_T)]


class JOBOBJECT_BASIC_UI_RESTRICTIONS(ctypes.Structure):
    _fields_ = [("UIRestrictionsClass", wt.DWORD)]


class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                ("TotalPageFaultCount", wt.DWORD), ("TotalProcesses", wt.DWORD),
                ("ActiveProcesses", wt.DWORD), ("TotalTerminatedProcesses", wt.DWORD)]


class JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(ctypes.Structure):
    _fields_ = [("ControlFlags", wt.DWORD), ("CpuRate", wt.DWORD)]


def _sig(fn, restype, *argtypes) -> None:
    fn.restype = restype
    fn.argtypes = list(argtypes)


_sig(userenv.CreateAppContainerProfile, ctypes.c_long, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPVOID, wt.DWORD,
     ctypes.POINTER(PSID))
_sig(userenv.DeriveAppContainerSidFromAppContainerName, ctypes.c_long, wt.LPCWSTR, ctypes.POINTER(PSID))
_sig(advapi32.ConvertSidToStringSidW, wt.BOOL, PSID, ctypes.POINTER(wt.LPWSTR))
_sig(kernel32.LocalFree, wt.HLOCAL, wt.HLOCAL)
_sig(kernel32.CreateFileW, wt.HANDLE, wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES),
     wt.DWORD, wt.DWORD, wt.HANDLE)
_sig(kernel32.CloseHandle, wt.BOOL, wt.HANDLE)
_sig(kernel32.InitializeProcThreadAttributeList, wt.BOOL, wt.LPVOID, wt.DWORD, wt.DWORD, ctypes.POINTER(SIZE_T))
_sig(kernel32.UpdateProcThreadAttribute, wt.BOOL, wt.LPVOID, wt.DWORD, SIZE_T, wt.LPVOID, SIZE_T, wt.LPVOID,
     wt.LPVOID)
_sig(kernel32.DeleteProcThreadAttributeList, None, wt.LPVOID)
_sig(kernel32.CreateProcessW, wt.BOOL, wt.LPCWSTR, wt.LPWSTR, wt.LPVOID, wt.LPVOID, wt.BOOL, wt.DWORD,
     wt.LPVOID, wt.LPCWSTR, ctypes.POINTER(STARTUPINFOEXW), ctypes.POINTER(PROCESS_INFORMATION))
_sig(kernel32.CreateJobObjectW, wt.HANDLE, wt.LPVOID, wt.LPCWSTR)
_sig(kernel32.SetInformationJobObject, wt.BOOL, wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD)
_sig(kernel32.QueryInformationJobObject, wt.BOOL, wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD, wt.LPVOID)
_sig(kernel32.AssignProcessToJobObject, wt.BOOL, wt.HANDLE, wt.HANDLE)
_sig(kernel32.TerminateJobObject, wt.BOOL, wt.HANDLE, wt.UINT)
_sig(kernel32.ResumeThread, wt.DWORD, wt.HANDLE)
_sig(kernel32.WaitForSingleObject, wt.DWORD, wt.HANDLE, wt.DWORD)
_sig(kernel32.GetExitCodeProcess, wt.BOOL, wt.HANDLE, ctypes.POINTER(wt.DWORD))

INVALID_HANDLE = wt.HANDLE(-1).value
ALREADY_EXISTS_HR = ctypes.c_long(0x800700B7).value
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x00000100
JOB_LIMITS = 0x2000 | 0x0008 | 0x0200 | 0x0400   # kill on close, process count, job memory, no crash dialog
JOB_INFO_UI = 4
JOB_INFO_EXTENDED_LIMITS = 9
JOB_INFO_ACCOUNTING = 1
JOB_INFO_CPU_RATE = 15
CPU_RATE_ENABLE_HARD_CAP = 0x1 | 0x4
CPUS = 1                                         # same budget as the Docker backend
WAIT_TIMEOUT = 0x102


def _fail(what: str) -> SandboxUnavailable:
    return SandboxUnavailable(f"{what} failed (Windows error {ctypes.get_last_error()})")


def _container_sid() -> tuple[PSID, str]:
    """Create the AppContainer profile if needed. Returns (sid pointer, sid string)."""
    sid = PSID()
    hr = userenv.CreateAppContainerProfile(PROFILE, PROFILE, "model-recommender code sandbox", None, 0,
                                           ctypes.byref(sid))
    if hr == ALREADY_EXISTS_HR:
        hr = userenv.DeriveAppContainerSidFromAppContainerName(PROFILE, ctypes.byref(sid))
    if hr != 0:
        raise SandboxUnavailable(f"AppContainer profile unavailable (HRESULT {hr & 0xFFFFFFFF:#x})")
    text = wt.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise _fail("ConvertSidToStringSid")
    sid_str = text.value
    kernel32.LocalFree(ctypes.cast(text, wt.HLOCAL))
    return sid, sid_str


def _grant(path: Path, sid_str: str, rights: str) -> None:
    """Give the sandbox's AppContainer the named rights on path and everything under it."""
    r = subprocess.run(["icacls", str(path), "/grant", f"*{sid_str}:(OI)(CI){rights}", "/T", "/C", "/Q"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SandboxUnavailable("icacls failed: " + (r.stdout + r.stderr).strip()[-200:])


def ensure_runtime(sid_str: str) -> Path:
    """Copy this interpreter and its standard library to a private folder the sandbox may read."""
    marker = RUNTIME_DIR / ".ready"
    stamp = RUNTIME_FORMAT + "|" + sys.version + "|" + sid_str
    if marker.is_file() and marker.read_text(encoding="utf-8") == stamp:
        return RUNTIME_DIR
    src = Path(sys.base_prefix)
    for needed in ("python.exe", "Lib", "DLLs"):
        if not (src / needed).exists():
            raise SandboxUnavailable(f"unsupported Python layout: {src} has no {needed}")
    if RUNTIME_DIR.exists():
        shutil.rmtree(RUNTIME_DIR)
    RUNTIME_DIR.mkdir(parents=True)
    shutil.copy2(src / "python.exe", RUNTIME_DIR / "python.exe")
    for dll in src.glob("*.dll"):
        shutil.copy2(dll, RUNTIME_DIR / dll.name)
    conda_bin = src / "Library" / "bin"
    if conda_bin.is_dir():
        for pattern in CONDA_DLLS:
            for dll in conda_bin.glob(pattern):
                shutil.copy2(dll, RUNTIME_DIR / dll.name)
    skip = shutil.ignore_patterns(*RUNTIME_SKIP)
    shutil.copytree(src / "DLLs", RUNTIME_DIR / "DLLs", ignore=skip)
    shutil.copytree(src / "Lib", RUNTIME_DIR / "Lib", ignore=skip)
    _grant(RUNTIME_DIR, sid_str, "RX")
    marker.write_text(stamp, encoding="utf-8")
    return RUNTIME_DIR


def preflight() -> None:
    """Set the sandbox up and prove it can run a program; raise SandboxUnavailable otherwise."""
    if sys.platform != "win32":
        raise SandboxUnavailable("the Windows sandbox only runs on Windows")
    code, out, err, _timed_out = run_python(SELF_TEST, 10)
    if code != 0 or out.strip() != "sandbox-ok":
        last = err.strip().splitlines()[-1] if err.strip() else ""
        raise SandboxUnavailable(f"Windows sandbox self-test failed (exit {code}): {last[:200]}")


def _open_inheritable(path: str, write: bool) -> int:
    sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
    access = 0x40000000 if write else 0x80000000          # GENERIC_WRITE / GENERIC_READ
    disposition = 2 if write else 3                       # CREATE_ALWAYS / OPEN_EXISTING
    h = kernel32.CreateFileW(path, access, 3, ctypes.byref(sa), disposition, 0x80, None)
    if h == INVALID_HANDLE or h is None:
        raise _fail(f"open {path}")
    return h


def _make_job() -> int:
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise _fail("CreateJobObject")
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_LIMITS
    info.BasicLimitInformation.ActiveProcessLimit = MAX_PROCESSES
    info.JobMemoryLimit = MEMORY_BYTES
    if not kernel32.SetInformationJobObject(job, JOB_INFO_EXTENDED_LIMITS, ctypes.byref(info), ctypes.sizeof(info)):
        raise _fail("SetInformationJobObject(limits)")
    # CpuRate is in 1/100 of a percent of the whole machine; this is CPUS cores' worth.
    rate = max(1, min(10000, 10000 * CPUS // (os.cpu_count() or 1)))
    cpu = JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(CPU_RATE_ENABLE_HARD_CAP, rate)
    if not kernel32.SetInformationJobObject(job, JOB_INFO_CPU_RATE, ctypes.byref(cpu), ctypes.sizeof(cpu)):
        raise _fail("SetInformationJobObject(cpu)")
    ui = JOBOBJECT_BASIC_UI_RESTRICTIONS(0xFF)
    if not kernel32.SetInformationJobObject(job, JOB_INFO_UI, ctypes.byref(ui), ctypes.sizeof(ui)):
        raise _fail("SetInformationJobObject(ui)")
    return job


def _environment(tmp: Path) -> ctypes.Array:
    """A minimal environment block: nothing from the host except what Windows needs."""
    # Windows refuses to start an AppContainer process (error 203) without LOCALAPPDATA.
    env = {"LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""),
           "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
           "TEMP": str(tmp), "TMP": str(tmp)}
    return ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(env.items())) + "\0")


def _spawn(exe: Path, script: Path, cwd: Path, tmp: Path, sid: PSID, handles: list[int]) -> PROCESS_INFORMATION:
    """Start python suspended inside the AppContainer, inheriting only the three std handles."""
    size = SIZE_T(0)
    kernel32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
    attrs = ctypes.create_string_buffer(size.value)
    if not kernel32.InitializeProcThreadAttributeList(attrs, 2, 0, ctypes.byref(size)):
        raise _fail("InitializeProcThreadAttributeList")
    caps = SECURITY_CAPABILITIES(sid, None, 0, 0)
    hlist = (wt.HANDLE * len(handles))(*handles)
    try:
        if not kernel32.UpdateProcThreadAttribute(attrs, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                                                  ctypes.byref(caps), ctypes.sizeof(caps), None, None):
            raise _fail("UpdateProcThreadAttribute(capabilities)")
        if not kernel32.UpdateProcThreadAttribute(attrs, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                                  ctypes.byref(hlist), ctypes.sizeof(hlist), None, None):
            raise _fail("UpdateProcThreadAttribute(handles)")
        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = handles
        si.lpAttributeList = ctypes.cast(attrs, wt.LPVOID)
        cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(exe), "-I", "-X", "utf8", str(script)]))
        pi = PROCESS_INFORMATION()
        flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW
        if not kernel32.CreateProcessW(str(exe), cmdline, None, None, True, flags, _environment(tmp), str(cwd),
                                       ctypes.byref(si), ctypes.byref(pi)):
            raise _fail("CreateProcess")
        return pi
    finally:
        kernel32.DeleteProcThreadAttributeList(attrs)


def _wait_until_empty(job: int, limit_s: float = 10.0) -> None:
    """Block until every process in the job has gone, so none still holds the run folder's files."""
    info = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        if not kernel32.QueryInformationJobObject(job, JOB_INFO_ACCOUNTING, ctypes.byref(info),
                                                  ctypes.sizeof(info), None):
            raise _fail("QueryInformationJobObject")
        if info.ActiveProcesses == 0:
            return
        time.sleep(0.02)
    raise SandboxUnavailable(f"{info.ActiveProcesses} sandboxed processes were still alive after the run was ended")


def _run_in_job(pi: PROCESS_INFORMATION, job: int, timeout_s: int) -> tuple[int, bool]:
    """Put the suspended process in the job, let it run, and end the whole job. Returns (exit_code, timed_out)."""
    code = wt.DWORD(0)
    try:
        if not kernel32.AssignProcessToJobObject(job, pi.hProcess):
            kernel32.TerminateJobObject(job, 1)
            raise _fail("AssignProcessToJobObject")
        kernel32.ResumeThread(pi.hThread)
        timed_out = kernel32.WaitForSingleObject(pi.hProcess, timeout_s * 1000) == WAIT_TIMEOUT
        kernel32.TerminateJobObject(job, 1)      # also ends any child still running
        kernel32.WaitForSingleObject(pi.hProcess, 5000)
        kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        _wait_until_empty(job)
    finally:
        kernel32.CloseHandle(pi.hThread)
        kernel32.CloseHandle(pi.hProcess)
    return ctypes.c_int32(code.value).value, timed_out


def _remove_run_folder(path: Path, limit_s: float = 10.0) -> None:
    """Delete a per-run folder. Windows can keep a killed process's files open for a moment, so retry."""
    deadline = time.monotonic() + limit_s
    while True:
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")


def run_python(program: str, timeout_s: int = 10) -> tuple[int, str, str, bool]:
    """Run program text in the sandbox. Returns (exit_code, stdout, stderr, timed_out)."""
    sid, sid_str = _container_sid()
    runtime = ensure_runtime(sid_str)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="run_", dir=RUNS_DIR))
    try:
        work, tmp = base / "work", base / "tmp"
        work.mkdir()
        tmp.mkdir()
        (work / "t.py").write_text(program, encoding="utf-8")
        _grant(work, sid_str, "RX")
        _grant(tmp, sid_str, "M")
        out_path, err_path = base / "stdout.txt", base / "stderr.txt"   # the sandbox cannot open these by name
        handles = [_open_inheritable("NUL", False), _open_inheritable(str(out_path), True),
                   _open_inheritable(str(err_path), True)]
        job = _make_job()
        try:
            pi = _spawn(runtime / "python.exe", work / "t.py", work, tmp, sid, handles)
            code, timed_out = _run_in_job(pi, job, timeout_s)
        finally:
            kernel32.CloseHandle(job)
            for h in handles:
                kernel32.CloseHandle(h)
        stdout, stderr = _read(out_path), _read(err_path)
    finally:
        _remove_run_folder(base)
    if timed_out:
        return -1, stdout, stderr, True
    return code, stdout, stderr, False
