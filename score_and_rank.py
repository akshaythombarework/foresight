"""Build per-segment features, compute Safe System risk scores, and rank 500 m stretches."""

from __future__ import annotations

from pathlib import Path

from src.features import build_features
from src.score import score_segments
from src.stretches import rank_stretches_and_report

REQUIRED_INPUTS = [
    "outputs/road_segments_100m.geojson",
    "data/cache/nh16_reference_line.geojson",
    "data/cache/nh16_raw_ways.geojson",
    "data/cache/roadside/buildings.parquet",
    "data/cache/roadside/pois_osm.parquet",
    "data/cache/roadside/pois_overture.parquet",
    "data/cache/roadside/junctions.parquet",
    "data/cache/roadside/footpaths.parquet",
    "data/cache/roadside/service_roads.parquet",
    "data/cache/roadside/crossings.parquet",
    "data/cache/roadside/calming.parquet",
    "data/cache/roadside/places.parquet",
    "config/speed_limits.yaml",
    "config/scoring.yaml",
    "config/treatments.yaml",
]


def main() -> int:
    """Verify required inputs and run feature engineering, scoring, and stretch ranking."""
    missing = [p for p in REQUIRED_INPUTS if not Path(p).exists()]
    if missing:
        print(f"FAIL: Missing required input file(s): {', '.join(missing)}")
        return 1

    print("Building 100 m segment features across both carriageways...")
    features_gdf = build_features()

    print("Computing a priori Safe System risk scores...")
    scored_gdf = score_segments(features_gdf)

    print("Ranking 500 m stretches, running sensitivity draws, and writing report...")
    result = rank_stretches_and_report(features_gdf, scored_gdf)

    print(f"Integrity check: {result['checks_verdict']}")
    if result["row_fail_reasons"]:
        for reason in result["row_fail_reasons"]:
            print(f"  - {reason}")
    print(f"Report path: {result['report_path']}")
    return 0 if result["checks_verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
