"""Single entry point for ForeSight Roads (--from-cache, --demo, --fetch)."""

from __future__ import annotations

import argparse
from pathlib import Path
import time

import geopandas as gpd
from shapely.ops import unary_union

from src.cards import build_audit_cards
from src.config import CACHE_DIR, OUTPUTS_DIR, PROJECT_ROOT, SAMPLE_DIR
from src.features import build_features
from src.report import build_map
from src.score import score_segments
from src.stretches import rank_stretches_and_report

DEMO_OUTPUTS_DIR = PROJECT_ROOT / "outputs_demo"

REQUIRED_SAMPLE_FILES = [
    "nh16_sample_segments.geojson",
    "nh16_sample_ways.geojson",
    "nh16_sample_buildings.parquet",
    "nh16_sample_pois_osm.parquet",
    "nh16_sample_pois_overture.parquet",
    "nh16_sample_junctions.parquet",
    "nh16_sample_footpaths.parquet",
    "nh16_sample_service_roads.parquet",
    "nh16_sample_crossings.parquet",
    "nh16_sample_calming.parquet",
    "nh16_sample_places.parquet",
]


def _ensure_sample_layers() -> bool:
    """Ensure all 11 sample files exist; regenerate missing slices from data/cache if needed."""
    missing = [f for f in REQUIRED_SAMPLE_FILES if not (SAMPLE_DIR / f).exists()]
    if not missing:
        return False

    print(f"Regenerating missing demo sample file(s) from data/cache: {', '.join(missing)}")
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)

    seg_file = SAMPLE_DIR / "nh16_sample_segments.geojson"
    if not seg_file.exists():
        segs = gpd.read_file(OUTPUTS_DIR / "road_segments_100m.geojson").sort_values("dist_start_m")
        sample_segs = segs[segs["dist_end_m"] <= 5000.0].copy()
        sample_segs.to_file(seg_file, driver="GeoJSON")
    else:
        sample_segs = gpd.read_file(seg_file)

    utm_crs = sample_segs.estimate_utm_crs()
    buf_wgs = (
        gpd.GeoSeries(
            [unary_union(sample_segs.to_crs(utm_crs).geometry.tolist()).buffer(300.0)],
            crs=utm_crs,
        )
        .to_crs("EPSG:4326")
        .iloc[0]
    )

    ways_file = SAMPLE_DIR / "nh16_sample_ways.geojson"
    if not ways_file.exists():
        ways = gpd.read_file(CACHE_DIR / "nh16_raw_ways.geojson").to_crs("EPSG:4326")
        ways[ways.geometry.intersects(buf_wgs)].to_file(ways_file, driver="GeoJSON")

    roadside_map = {
        "nh16_sample_buildings.parquet": "buildings.parquet",
        "nh16_sample_pois_osm.parquet": "pois_osm.parquet",
        "nh16_sample_pois_overture.parquet": "pois_overture.parquet",
        "nh16_sample_junctions.parquet": "junctions.parquet",
        "nh16_sample_footpaths.parquet": "footpaths.parquet",
        "nh16_sample_service_roads.parquet": "service_roads.parquet",
        "nh16_sample_crossings.parquet": "crossings.parquet",
        "nh16_sample_calming.parquet": "calming.parquet",
        "nh16_sample_places.parquet": "places.parquet",
    }
    for dst_name, src_name in roadside_map.items():
        dst = SAMPLE_DIR / dst_name
        if not dst.exists():
            layer = gpd.read_parquet(CACHE_DIR / "roadside" / src_name).to_crs("EPSG:4326")
            sliced = layer[layer.geometry.intersects(buf_wgs)].copy() if not layer.empty else layer
            sliced.to_parquet(dst, index=False)

    total_mb = sum(p.stat().st_size for p in SAMPLE_DIR.iterdir() if p.is_file()) / (1024 * 1024)
    if total_mb >= 5.0:
        raise RuntimeError(f"data/sample exceeded 5 MB ({total_mb:.2f} MB).")
    return True


def run_from_cache() -> int:
    """Run scoring, ranking, interactive map, and printable audit cards from cached data."""
    print("Running ForeSight from local cache (no network downloads)...")
    import score_and_rank

    rc = score_and_rank.main()
    if rc != 0:
        return rc
    map_path = build_map(out_dir=OUTPUTS_DIR, include_validation=True)
    cards_index = build_audit_cards(out_dir=OUTPUTS_DIR, top_n=15)
    print(f"Done. Map: {map_path} | Cards: {cards_index}")
    return 0


def run_demo() -> int:
    """Run offline 5 km demo using only data/sample and writing to outputs_demo/."""
    t0 = time.perf_counter()
    print("Running offline 5 km ForeSight demo (writes to outputs_demo/)...")
    _ensure_sample_layers()

    features_gdf = build_features(
        segments_path=SAMPLE_DIR / "nh16_sample_segments.geojson",
        raw_ways_path=SAMPLE_DIR / "nh16_sample_ways.geojson",
        roadside_dir=SAMPLE_DIR,
        out_dir=DEMO_OUTPUTS_DIR,
        sample_prefix="nh16_sample_",
    )
    scored_gdf = score_segments(features_gdf, out_dir=DEMO_OUTPUTS_DIR)
    res = rank_stretches_and_report(
        features_gdf,
        scored_gdf,
        out_dir=DEMO_OUTPUTS_DIR,
        expected_rows=len(features_gdf),
        run_sensitivity=False,
    )
    map_path = build_map(
        out_dir=DEMO_OUTPUTS_DIR,
        include_validation=True,
        places_path=SAMPLE_DIR / "nh16_sample_places.parquet",
    )
    cards_index = build_audit_cards(out_dir=DEMO_OUTPUTS_DIR, top_n=15)
    elapsed = time.perf_counter() - t0
    print(
        f"Demo finished in {elapsed:.2f}s. Verdict: {res['checks_verdict']} | "
        f"Map: {map_path} | Cards: {cards_index}"
    )
    return 0 if res["checks_verdict"] == "PASS" else 1


def run_fetch() -> int:
    """Run corridor and roadside downloads, then run full scoring, map, and cards."""
    import build_segments
    import fetch_roadside_data

    print("Running full fetch (corridor geometry and roadside data downloads)...")
    rc2 = build_segments.main()
    if rc2 != 0:
        return rc2
    rc3 = fetch_roadside_data.main()
    if rc3 != 0:
        return rc3
    return run_from_cache()


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for ForeSight Roads."""
    parser = argparse.ArgumentParser(
        description="ForeSight Roads: screen rural highways for high-risk 500 m stretches."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--from-cache",
        action="store_true",
        help="Run pipeline, map, and audit cards from data/cache without downloading.",
    )
    mode.add_argument(
        "--demo",
        action="store_true",
        help="Run offline 5 km demo from data/sample into outputs_demo/.",
    )
    mode.add_argument(
        "--fetch",
        action="store_true",
        help="Download fresh OSM & Overture corridor and roadside data, then score and map.",
    )

    args = parser.parse_args(argv)
    if args.demo:
        return run_demo()
    if args.fetch:
        return run_fetch()
    return run_from_cache()


if __name__ == "__main__":
    raise SystemExit(main())
