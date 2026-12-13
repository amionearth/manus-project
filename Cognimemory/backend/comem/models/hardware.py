"""Hardware detection and model-loading policy."""
from __future__ import annotations

import os
import shutil
from dataclasses import asdict, dataclass


@dataclass
class HardwareProfile:
    cpu: str
    physical_cores: int
    logical_cores: int
    ram_total_gb: float
    ram_available_gb: float
    disk_free_gb: float
    gpu: str | None
    vram_total_gb: float
    profile: str          # "lightweight" | "desktop_gpu"
    max_loaded_models: int

    def as_dict(self) -> dict:
        return asdict(self)


def detect() -> HardwareProfile:
    import psutil

    vm = psutil.virtual_memory()
    ram_total = vm.total / 1024 ** 3
    ram_avail = vm.available / 1024 ** 3
    disk = shutil.disk_usage(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")))
    gpu, vram = _gpu()
    physical = psutil.cpu_count(logical=False) or psutil.cpu_count() or 1
    logical = psutil.cpu_count() or physical
    profile = "desktop_gpu" if gpu and vram >= 6 else "lightweight"
    # Keep at most one large model loaded on 8 GB machines; two on 16 GB+.
    max_loaded = 1 if ram_total < 12 else (2 if ram_total < 24 else 3)
    return HardwareProfile(
        cpu=_cpu_name(),
        physical_cores=physical,
        logical_cores=logical,
        ram_total_gb=round(ram_total, 1),
        ram_available_gb=round(ram_avail, 1),
        disk_free_gb=round(disk.free / 1024 ** 3, 1),
        gpu=gpu,
        vram_total_gb=round(vram, 1),
        profile=profile,
        max_loaded_models=max_loaded,
    )


def _cpu_name() -> str:
    if os.name == "nt":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            return str(value).strip()
        except Exception:
            pass
    return os.environ.get("PROCESSOR_IDENTIFIER", "unknown CPU")


def _gpu() -> tuple[str | None, float]:
    """Return (name, vram_gb) using torch when installed; never guesses."""
    try:
        import torch

        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            return props.name, props.total_memory / 1024 ** 3
    except Exception:
        pass
    if os.name == "nt":
        try:
            import subprocess

            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_VideoController | Select-Object -First 1 -ExpandProperty Name)"],
                capture_output=True, text=True, timeout=15)
            name = out.stdout.strip()
            if name:
                return name, 0.0
        except Exception:
            pass
    return None, 0.0


def can_hold(model_mb: int, profile: HardwareProfile, already_loaded_mb: int = 0) -> bool:
    """Fit check: bf16 weights must fit in RAM plus a 1 GB page-file margin.

    The margin is deliberate: Windows can page a bf16 model, and refusing to
    load whenever another application is open would make the product unusable
    on 16 GB machines. The manager still unloads under real memory pressure.
    """
    need = (model_mb + already_loaded_mb) / 1024
    return profile.ram_available_gb + 1.0 >= need and profile.disk_free_gb >= model_mb / 1024
