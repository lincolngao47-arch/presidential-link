from __future__ import annotations

import ctypes
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import psutil

from .workspace import resolve_tool


def capabilities() -> dict:
    screen, control = True, True
    if sys.platform == "darwin":
        try:
            quartz = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            quartz.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
            screen = quartz.CGPreflightScreenCaptureAccess()
            ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
            ax.AXIsProcessTrusted.restype = ctypes.c_bool
            control = ax.AXIsProcessTrusted()
        except (OSError, AttributeError):
            screen = control = False
    return {
        "screen": screen,
        "control": control,
        "codex_cli": bool(resolve_tool("codex")),
        "platform": platform.system(),
        "terminal": True,
        "video_encoder": "Software H.264 / VP8",
        "audio": False,
    }


def snapshot(root: Path) -> dict:
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(str(root))
    battery = psutil.sensors_battery()
    gpu = None
    if shutil.which("nvidia-smi"):
        try:
            process = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if process.returncode == 0:
                fields = process.stdout.splitlines()[0].split(", ")
                gpu = dict(zip(["name", "usage", "memory_used_mb", "memory_total_mb", "temperature"], fields))
        except (OSError, subprocess.SubprocessError, IndexError):
            pass
    processes = []
    for process in psutil.process_iter(["pid", "name", "memory_percent"]):
        try:
            processes.append(process.info)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    processes.sort(key=lambda p: p.get("memory_percent") or 0, reverse=True)
    return {
        "cpu": psutil.cpu_percent(),
        "cpu_count": psutil.cpu_count(),
        "memory_percent": memory.percent,
        "memory_used": memory.used,
        "memory_total": memory.total,
        "disk_percent": disk.percent,
        "disk_free": disk.free,
        "disk_total": disk.total,
        "battery": battery.percent if battery else None,
        "gpu": gpu,
        "processes": processes[:8],
        "platform": platform.system(),
        "machine": platform.machine(),
        "hostname": platform.node(),
    }
