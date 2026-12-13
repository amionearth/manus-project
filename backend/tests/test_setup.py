"""Tests for the hardware-aware AI setup engine (no UI, no downloads)."""
from __future__ import annotations

from dataclasses import replace

from comem.models.hardware import detect
from comem.models.setup import (SetupConfig, all_plans, budget_mb, classify,
                                default_config_path)


def test_classification_matches_measured_hardware():
    hw = detect()
    profile, reason = classify(hw)
    assert profile in {"lightweight", "balanced", "performance", "high_performance_gpu"}
    assert str(hw.ram_total_gb) in reason or "RAM" in reason


def test_classification_uses_dedicated_vram_only():
    hw = replace(detect(), vram_total_gb=8.0, gpu="Test GPU")
    assert classify(hw)[0] == "high_performance_gpu"
    hw = replace(detect(), vram_total_gb=0.0, ram_total_gb=8.0)
    assert classify(hw)[0] == "lightweight"


def test_plans_never_exceed_memory_budget():
    hw = detect()
    budget = budget_mb(hw)
    for plan in all_plans(hw).values():
        for row in plan.rows:
            if row.strategy != "disabled":
                assert row.ram_mb_est <= budget, (plan.name, row.key)
        if plan.name != "performance":
            assert plan.peak_ram_mb_est <= budget, (plan.name, plan.peak_ram_mb_est, budget)


def test_recommended_plan_has_required_roles():
    plan = all_plans(detect())["recommended"]
    active = {r.key for r in plan.rows if r.strategy != "disabled"}
    assert {"brain", "embedding", "vision_small", "pii"} <= active
    assert all(r.why for r in plan.rows)


def test_config_round_trip(tmp_path):
    path = tmp_path / "ai_config.json"
    cfg = SetupConfig(saved_at="2026-01-01 00:00:00", plan="recommended",
                      profile="balanced", profile_reason="test", models=["brain"],
                      hardware={"ram_total_gb": 16}, benchmark={"answer": "4"})
    assert cfg.save(path) == path
    loaded = SetupConfig.load(path)
    assert loaded and loaded.models == ["brain"] and loaded.benchmark["answer"] == "4"


def test_default_config_is_outside_install_dir():
    assert "Program Files" not in str(default_config_path())
