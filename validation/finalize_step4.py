"""Finalize Step 4 crash and black-spot reference files after human review."""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

import pandas as pd

from src.config import PROJECT_ROOT
from validation.geocode_events import REVIEW_COLUMNS

VALIDATION_DIR = PROJECT_ROOT / "validation"


def finalize_review(
    review_path: Path | None = None,
) -> dict[str, Any]:
    """Validate reviewed rows and write crash_reference.csv and blackspots_reference.csv."""
    path = review_path or (VALIDATION_DIR / "crash_reference_REVIEW.csv")
    if not path.exists():
        raise FileNotFoundError(
            f"Review file not found at {path}. Run 'python run_step4.py' first."
        )

    df = pd.read_csv(path, dtype=str).fillna("")

    resolved_mask = df["status"].str.lower().str.strip() == "resolved"
    missing_review = df[resolved_mask & (df["human_ok"].str.strip() == "")]
    if not missing_review.empty:
        sample_ids = ", ".join(missing_review["event_id"].head(5).tolist())
        raise ValueError(
            f"Human review is incomplete: {len(missing_review)} resolved row(s) still have an "
            f"empty 'human_ok' column (e.g. {sample_ids}). Open {path} in Excel, type 'yes' or "
            f"'no' in 'human_ok' for every resolved row, save it, and run finalize_step4.py again."
        )

    keep_mask = (
        (df["human_ok"].str.lower().str.strip() == "yes")
        & (df["location_precision"].str.upper().str.strip().isin(["A", "B"]))
        & resolved_mask
    )
    kept = df[keep_mask].copy()

    crashes = kept[kept["list_type"].str.lower().str.strip() == "crash"].copy()
    blackspots = kept[kept["list_type"].str.lower().str.strip() == "blackspot"].copy()

    crash_out = VALIDATION_DIR / "crash_reference.csv"
    bs_out = VALIDATION_DIR / "blackspots_reference.csv"

    crashes[REVIEW_COLUMNS].to_csv(crash_out, index=False, quoting=csv.QUOTE_MINIMAL)
    blackspots[REVIEW_COLUMNS].to_csv(bs_out, index=False, quoting=csv.QUOTE_MINIMAL)

    # Distinct 500 m stretches containing at least one crash event.
    stretches_500m: set[int] = set()
    for val in crashes["dist_along_route_km"]:
        if val:
            stretches_500m.add(int(math.floor(float(val) * 1000.0 / 500.0)))

    n_crashes = len(crashes)
    n_stretches = len(stretches_500m)

    if n_crashes >= 40 and n_stretches >= 25:
        verdict = "GOOD"
        verdict_note = (
            f"GOOD: {n_crashes} precision A/B crash events across {n_stretches} distinct 500 m stretches."
        )
    elif n_crashes >= 15:
        verdict = "THIN"
        verdict_note = (
            f"THIN: {n_crashes} precision A/B crash events across {n_stretches} distinct 500 m stretches. "
            "Results will be reported as indicative."
        )
    else:
        verdict = "TOO FEW"
        verdict_note = (
            f"TOO FEW: {n_crashes} precision A/B crash events across {n_stretches} distinct 500 m stretches. "
            "Validation will rely on black spot names and a visual check instead."
        )

    by_list = kept["list_type"].value_counts().to_dict()
    by_grade = crashes["location_precision"].value_counts().to_dict()
    by_year = (
        crashes["event_date"]
        .apply(lambda d: d[:4] if len(d) >= 4 else "unknown")
        .value_counts()
        .sort_index()
        .to_dict()
    )
    by_sev = crashes["severity"].value_counts().to_dict()

    print("Step 4 Finalization Summary")
    print("=" * 40)
    print(f"Saved crashes:     {crash_out} ({n_crashes} rows)")
    print(f"Saved black spots: {bs_out} ({len(blackspots)} rows)")
    print(f"Counts by list type: {by_list}")
    print(f"Crash precision grades: {by_grade}")
    print(f"Crash years: {by_year}")
    print(f"Crash severities: {by_sev}")
    print(f"Distinct 500 m stretches with >= 1 crash: {n_stretches}")
    print(f"Verdict: {verdict_note}")

    return {
        "verdict": verdict,
        "verdict_note": verdict_note,
        "crash_count": n_crashes,
        "blackspot_count": len(blackspots),
        "distinct_500m_stretches": n_stretches,
        "by_list": by_list,
        "by_grade": by_grade,
        "by_year": by_year,
        "by_severity": by_sev,
    }


if __name__ == "__main__":
    finalize_review()
