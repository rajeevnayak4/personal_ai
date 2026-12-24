"""Host system information and local AI runtime availability."""

from __future__ import annotations

import json
import platform
import subprocess
import urllib.request
from pathlib import Path

import psutil

OLLAMA_URL = "http://127.0.0.1:11434"


def _cpu_model() -> str:
    try:
        return subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout.strip()
    except Exception:
        return platform.processor() or "unknown"


_CPU_MODEL = _cpu_model()


def ollama_status(timeout: float = 0.75) -> dict:
    """Probe the local Ollama server. Loopback only; nothing leaves the machine."""
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/version", timeout=timeout) as resp:
            data = json.loads(resp.read())
        return {"reachable": True, "version": data.get("version"), "url": OLLAMA_URL}
    except Exception:
        return {"reachable": False, "version": None, "url": OLLAMA_URL}


def system_status(data_dir: Path) -> dict:
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(str(data_dir))
    proc = psutil.Process()
    return {
        "os": {"name": "macOS", "version": platform.mac_ver()[0], "arch": platform.machine()},
        "cpu": {
            "model": _CPU_MODEL,
            "physical_cores": psutil.cpu_count(logical=False),
            "logical_cores": psutil.cpu_count(logical=True),
            "percent": psutil.cpu_percent(interval=None),
        },
        "memory": {"total_bytes": mem.total, "available_bytes": mem.available, "percent": mem.percent},
        "disk": {"total_bytes": disk.total, "free_bytes": disk.free, "percent": disk.percent},
        "backend": {"python": platform.python_version(), "rss_bytes": proc.memory_info().rss},
        "ollama": ollama_status(),
    }
