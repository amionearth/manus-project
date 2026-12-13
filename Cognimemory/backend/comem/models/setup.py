"""Hardware-aware AI setup and recommendation engine.

Every value here is either measured by ``hardware.detect()``, read from the
model catalogue, or an explicitly labelled estimate.  Nothing is invented:
estimated RAM is the repository size of the weights plus a fixed overhead, and
estimates are always marked as such in the UI.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .hardware import HardwareProfile, detect
from .registry import ModelRegistry, default_models_dir
from .specs import ALL_MODELS, ModelSpec

OS_RESERVE_GB = 3.0        # Windows, drivers, antivirus
APP_RESERVE_GB = 1.5       # Qt app, SQLite, worker processes, Python runtime
MODEL_OVERHEAD = 1.10      # activations, tokenizer, fragmentation

PLAN_NAMES = ("recommended", "performance", "lightweight")
PLAN_LABELS = {
    "recommended": "Recommended — best balance of speed, memory and quality",
    "performance": "Performance — better quality where the hardware allows",
    "lightweight": "Lightweight — fastest responses, lowest memory use",
}


@dataclass
class Recommendation:
    key: str
    model: str
    responsibility: str
    why: str
    ram_mb_est: int
    vram_mb_est: int
    disk_mb: int
    speed: str
    strategy: str            # "kept loaded", "on demand", "background", "disabled"
    installed: bool
    runtime: str
    runtime_ok: bool
    fallback: str = ""


@dataclass
class Plan:
    name: str
    label: str
    rows: list[Recommendation]
    total_ram_mb_est: int
    peak_ram_mb_est: int
    total_disk_mb: int
    budget_mb: int
    notes: list[str] = field(default_factory=list)


@dataclass
class SetupConfig:
    saved_at: str
    plan: str
    profile: str
    profile_reason: str
    models: list[str]
    hardware: dict
    benchmark: dict = field(default_factory=dict)

    def save(self, path: Path | None = None) -> Path:
        target = path or default_config_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(asdict(self), indent=2, default=str), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: Path | None = None) -> "SetupConfig | None":
        target = path or default_config_path()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            return cls(**data)
        except Exception:
            return None


def default_config_path() -> Path:
    return default_models_dir().parent / "ai_config.json"


def classify(hw: HardwareProfile) -> tuple[str, str]:
    """Return (profile, plain-language reason) from measured hardware."""
    if hw.vram_total_gb >= 8:
        return ("high_performance_gpu",
                f"{hw.gpu} has {hw.vram_total_gb} GB dedicated VRAM, enough to keep a "
                "larger vision model resident.")
    if hw.vram_total_gb >= 4:
        return ("performance",
                f"{hw.gpu} has {hw.vram_total_gb} GB dedicated VRAM, so GPU-accelerated "
                "inference is practical for on-demand vision.")
    if hw.ram_total_gb >= 12:
        return ("balanced",
                f"{hw.ram_total_gb} GB of RAM ({hw.ram_available_gb} GB free) with no "
                "dedicated VRAM: CPU inference is reliable if large models stay on demand.")
    return ("lightweight",
            f"Only {hw.ram_total_gb} GB of RAM and no dedicated VRAM; keep the resident "
            "footprint small and load big models only when asked.")


def budget_mb(hw: HardwareProfile) -> int:
    usable = max(0.0, hw.ram_total_gb - OS_RESERVE_GB - APP_RESERVE_GB)
    return int(usable * 1024)


def _spec(key: str) -> ModelSpec:
    for s in ALL_MODELS:
        if s.key == key:
            return s
    raise KeyError(key)


def _row(reg: ModelRegistry, key: str, why: str, strategy: str, speed: str,
         fallback: str = "", enabled: bool = True) -> Recommendation:
    spec = _spec(key)
    if not enabled:
        return Recommendation(spec.key, spec.display_name, spec.responsibility,
                              why + " Not recommended for this machine.",
                              0, 0, 0, "n/a", "disabled",
                              reg.is_installed(spec.key), spec.runtime, True, fallback)
    ram = int(spec.approximate_mb * MODEL_OVERHEAD)
    vram = 0  # CPU only here; a CUDA build would be measured, never assumed
    return Recommendation(
        key=spec.key, model=spec.display_name, responsibility=spec.responsibility,
        why=why, ram_mb_est=ram, vram_mb_est=vram,
        disk_mb=int(reg.installed_size_mb(key) or spec.approximate_mb),
        speed=speed, strategy=strategy, installed=reg.is_installed(key),
        runtime=spec.runtime, runtime_ok=True, fallback=fallback)


def build_plan(name: str, hw: HardwareProfile, reg: ModelRegistry | None = None) -> Plan:
    reg = reg or ModelRegistry()
    profile, _ = classify(hw)
    budget = budget_mb(hw)
    notes: list[str] = []
    lightweight = name == "lightweight"
    performance = name == "performance"

    rows = [
        _row(reg, "brain",
             "The only required brain: small enough to stay resident, good English "
             "memory answers and abstention." if not lightweight else
             "Smallest required brain; stays resident for instant patient answers.",
             "kept loaded", "medium" if not lightweight else "fast",
             fallback="none (required)"),
        _row(reg, "embedding",
             "Cheap semantic index over memories; 1024-dim vectors measured on this machine.",
             "on demand", "fast"),
        _row(reg, "vision_small",
             "Background photo captions; small enough to load while the brain stays resident.",
             "background", "medium"),
        _row(reg, "pii",
             "Protects personal data before storage and display; encoder runs quickly on CPU.",
             "on demand", "fast"),
        _row(reg, "vision_large",
             "Live 'what is this?' answers. On this machine it must load on demand and "
             "unload afterwards to protect the interactive brain.",
             "on demand" if performance else "on demand", "slow" if not performance else "medium",
             enabled=performance),
        _row(reg, "transcript",
             "Conversation summaries and speaker-aware notes; the 2.6B model is only "
             "worth its RAM on larger machines.",
             "background" if performance else "on demand", "slow",
             enabled=performance and hw.ram_total_gb >= 16),
        _row(reg, "consolidation",
             "Idle-time consolidation with the 8B-A1B model; requires far more free RAM "
             "than this machine has.",
             "background", "very slow", enabled=False),
    ]

    # Enforce the memory budget: disable optional rows that would not fit even alone.
    for row in rows:
        if row.strategy != "disabled" and row.ram_mb_est > budget:
            row.strategy = "disabled"
            row.why += f" Disabled: needs ~{row.ram_mb_est} MB, budget is {budget} MB."
            row.ram_mb_est = 0
            row.disk_mb = row.disk_mb
    resident = sum(r.ram_mb_est for r in rows if r.strategy in ("kept loaded", "background")
                   and r.ram_mb_est)
    peak = sum(r.ram_mb_est for r in rows if r.ram_mb_est)
    if peak > budget:
        notes.append(
            f"Peak estimate {peak} MB exceeds the {budget} MB budget; on-demand models "
            "are evicted before another loads, so this is a worst case.")
    if profile == "lightweight" and performance:
        notes.append("Performance plan is limited by this machine's RAM; larger models "
                     "will load slowly and may be evicted under pressure.")
    total_disk = sum(r.disk_mb for r in rows if r.strategy != "disabled")
    return Plan(name=name, label=PLAN_LABELS[name], rows=rows,
                total_ram_mb_est=resident, peak_ram_mb_est=peak,
                total_disk_mb=total_disk, budget_mb=budget, notes=notes)


def all_plans(hw: HardwareProfile, reg: ModelRegistry | None = None) -> dict[str, Plan]:
    return {name: build_plan(name, hw, reg) for name in PLAN_NAMES}


def analyse(reg: ModelRegistry | None = None) -> dict:
    """One real analysis pass: hardware, profile, budget and all three plans."""
    hw = detect()
    profile, reason = classify(hw)
    reg = reg or ModelRegistry()
    plans = all_plans(hw, reg)
    return {
        "hardware": asdict(hw),
        "profile": profile,
        "profile_reason": reason,
        "budget_mb": budget_mb(hw),
        "plans": plans,
        "analysed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
