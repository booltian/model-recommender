"""Hardware profile: GPU, RAM, Ollama version, how busy the CPU was.

Collected once per runner invocation and attached to every log row.
No external dependencies; uses subprocess (nvidia-smi), ctypes, and
the Ollama HTTP API.
"""
import ctypes
import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from typing import Optional

OLLAMA = "http://127.0.0.1:11434"  # not localhost: it resolves to ::1 first and Ollama listens on IPv4 only (2 s fallback)


def _gpu_nvidia() -> Optional[dict]:
    """Return GPU info via nvidia-smi, or None if unavailable."""
    try:
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=name,memory.total,driver_version",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        if out.returncode != 0:
            return None
        line = out.stdout.strip().splitlines()[0]
        name, vram, driver = [s.strip() for s in line.split(",")]
        return {"name": name, "vram_mb": int(vram), "driver": driver}
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
        return None


def _ram_gb() -> Optional[float]:
    """Return total physical RAM in GB."""
    if sys.platform == "win32":
        class MemStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        ms = MemStatus()
        ms.dwLength = ctypes.sizeof(ms)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
        return round(ms.ullTotalPhys / 1e9, 1)
    # Linux/macOS fallback
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / 1e6, 1)
    except OSError:
        pass
    return None


def _ollama_version() -> Optional[str]:
    """Return Ollama version string, or None if unreachable."""
    try:
        with urllib.request.urlopen(OLLAMA + "/api/version", timeout=5) as r:
            return json.load(r).get("version")
    except OSError:
        return None


BUSY_PCT = 25.0  # above this, speed numbers may be low (the limit holaOS's benchmark uses)
CPU_SAMPLE_S = 1.0


def _cpu_times() -> Optional[tuple[int, int]]:
    """(idle, total) CPU time counters since boot, or None where unsupported."""
    if sys.platform == "win32":
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return idle.value, kernel.value + user.value  # kernel time includes idle time
    try:
        with open("/proc/stat", encoding="utf-8") as f:
            vals = [int(v) for v in f.readline().split()[1:]]
        return vals[3] + vals[4], sum(vals)  # idle + iowait
    except (OSError, ValueError, IndexError):
        return None


def busy_pct(before: tuple[int, int], after: tuple[int, int]) -> Optional[float]:
    """Percent of CPU time not idle between two _cpu_times() samples."""
    d_idle, d_total = after[0] - before[0], after[1] - before[1]
    if d_total <= 0:
        return None
    return round(100.0 * (d_total - d_idle) / d_total, 1)


def _cpu_busy_pct(sample_s: float = CPU_SAMPLE_S) -> Optional[float]:
    """How busy the CPU is over sample_s seconds, measured before a run (None if unknown)."""
    before = _cpu_times()
    if before is None:
        return None
    time.sleep(sample_s)
    after = _cpu_times()
    return None if after is None else busy_pct(before, after)


def collect() -> dict:
    """Return a hardware profile dict for the current machine."""
    return {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "gpu": _gpu_nvidia(),
        "ram_gb": _ram_gb(),
        "ollama_version": _ollama_version(),
        "cpu_busy_pct": _cpu_busy_pct(),
    }


def summarize(profile: dict) -> str:
    """One-line summary for log headers; flags a busy machine."""
    gpu = profile.get("gpu")
    gpu_str = f"{gpu['name']} {gpu['vram_mb']}MB" if gpu else "no GPU"
    ram = profile.get("ram_gb")
    ram_str = f"{ram}GB RAM" if ram else "RAM unknown"
    ver = profile.get("ollama_version", "?")
    line = f"{gpu_str} | {ram_str} | Ollama {ver}"
    cpu = profile.get("cpu_busy_pct")
    if cpu is not None:
        line += f" | CPU busy {cpu:.0f}%"
        if cpu > BUSY_PCT:
            line += f" (WARNING: over {BUSY_PCT:.0f}%, speed results may be low)"
    return line
