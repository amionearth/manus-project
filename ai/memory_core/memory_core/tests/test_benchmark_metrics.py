from benchmarks.run_benchmark import summarize


def _row(category: str, latency_ms: float) -> dict:
    return {
        "category": category,
        "evidence_recall_at5": 1.0,
        "correct": True,
        "abstained": False,
        "_must_abstain": False,
        "hallucinated_claims": 0,
        "wrong_person_error": False,
        "latency_ms": latency_ms,
    }


def test_category_latency_uses_category_rows() -> None:
    rows = [_row("fast", 100.0), _row("slow", 300.0), _row("fast", 500.0)]
    result = summarize(rows, [100.0, 300.0, 500.0], peak_ram_mib=12.0)

    assert result["overall"]["latency_ms_mean"] == 300.0
    assert result["by_category"]["fast"]["latency_ms_mean"] == 300.0
    assert result["by_category"]["fast"]["latency_ms_p50"] == 300.0
    assert result["by_category"]["slow"]["latency_ms_mean"] == 300.0
