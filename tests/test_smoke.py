"""Offline smoke test for ForeSight Roads (--demo mode)."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = PROJECT_ROOT / "outputs_demo"


def test_demo_smoke() -> None:
    """Run 'python run_foresight.py --demo' and verify key outputs and score bounds."""
    proc = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "run_foresight.py"), "--demo"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    print(proc.stdout.strip())

    required_files = [
        DEMO_DIR / "features.csv",
        DEMO_DIR / "segment_scores.csv",
        DEMO_DIR / "foresight_stretches.csv",
        DEMO_DIR / "foresight_stretches_rural.csv",
        DEMO_DIR / "map.html",
        DEMO_DIR / "audit_cards" / "index.html",
        DEMO_DIR / "audit_cards" / "rank_01.html",
    ]
    for path in required_files:
        assert path.exists(), f"Missing demo output: {path}"

    scores = pd.read_csv(DEMO_DIR / "segment_scores.csv")
    assert len(scores) > 0, "segment_scores.csv is empty"

    score_cols = [
        "risk_raw",
        "risk_index",
        "exposure_E",
        "speed_ratio",
        "mitigation_m",
        "conflict_class",
        "v_safe_kmh",
        "legal_speed_kmh",
        "score_bldg_only",
        "score_junction_only",
        "score_random",
        "data_confidence",
    ]
    for col in score_cols:
        assert scores[col].isna().sum() == 0, f"Missing values in score column: {col}"

    assert (scores["risk_index"] >= 0.0).all() and (
        scores["risk_index"] <= 100.0
    ).all(), "risk_index out of [0, 100] bounds"

    map_path = DEMO_DIR / "map.html"
    assert map_path.stat().st_size > 1024, "map.html is empty or unexpectedly tiny"


if __name__ == "__main__":
    try:
        test_demo_smoke()
        print("PASS: tests/test_smoke.py")
    except Exception as exc:
        print(f"FAIL: tests/test_smoke.py - {exc}")
        raise SystemExit(1)
