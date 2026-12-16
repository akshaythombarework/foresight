"""Run ForeSight Step 2: download NH-16, build 100 m segments, check quality, and map."""

from __future__ import annotations

import osmnx as ox

from src.config import load_corridors, save_corridors
from src.overpass import configure_overpass
from src.roads import (
    attach_attributes,
    build_reference_line,
    cut_segments,
    fetch_corridor_ways,
    make_check_map,
    run_checks,
    save_outputs_and_sample,
)

CORRIDOR_NAME = "nh16_odisha_rural"


def _ensure_corridor_config() -> dict:
    """Load corridor config, geocoding Khordha and Chhatrapur if bbox is missing."""
    corridors_doc = load_corridors()
    cfg = corridors_doc["corridors"][CORRIDOR_NAME]

    if cfg.get("bbox") and cfg.get("start_point") and cfg.get("end_point"):
        print("Reusing saved town coordinates and bounding box from config/corridors.yaml.")
        return cfg

    print("Geocoding Khordha and Chhatrapur in Odisha using OpenStreetMap...")
    configure_overpass()
    kh_lat, kh_lon = ox.geocode("Khordha, Odisha, India")
    ch_lat, ch_lon = ox.geocode("Chhatrapur, Odisha, India")

    west = round(min(kh_lon, ch_lon) - 0.1, 6)
    south = round(min(kh_lat, ch_lat) - 0.1, 6)
    east = round(max(kh_lon, ch_lon) + 0.1, 6)
    north = round(max(kh_lat, ch_lat) + 0.1, 6)

    cfg["bbox"] = [west, south, east, north]
    cfg["start_point"] = {"name": "Chhatrapur, Odisha, India", "lat": ch_lat, "lon": ch_lon}
    cfg["end_point"] = {"name": "Khordha, Odisha, India", "lat": kh_lat, "lon": kh_lon}
    save_corridors(corridors_doc)
    print(f"Saved bounding box {cfg['bbox']} to config/corridors.yaml.")
    return cfg


def main() -> int:
    """Execute Tasks 1 through 7 for Step 2."""
    print("Step 2 starting: NH-16 Odisha pilot corridor...")
    cfg = _ensure_corridor_config()
    start_point = cfg["start_point"]
    end_point = cfg["end_point"]

    print("\n[Task 1] Fetching NH-16 ways from OpenStreetMap (or cache)...")
    main_ways, link_ways, from_cache = fetch_corridor_ways(CORRIDOR_NAME)
    cache_note = "from local cache" if from_cache else "freshly downloaded"
    print(f"Loaded {len(main_ways)} main ways and {len(link_ways)} link ways ({cache_note}).")

    print("\n[Task 2] Building one ordered reference line (Chhatrapur -> Khordha)...")
    ref_line, utm_crs, gaps = build_reference_line(main_ways, start_point, end_point)

    print("\n[Task 3] Cutting reference line into 100 m segments...")
    segments = cut_segments(ref_line, length_m=100.0, utm_crs=utm_crs)
    print(f"Created {len(segments)} segments.")

    print("\n[Task 4] Attaching nearest OSM road tags and legal road types...")
    segments = attach_attributes(segments, main_ways)

    print("\n[Task 5] Running quality checks...")
    checks = run_checks(segments, ref_line, start_point, end_point, gaps=gaps)
    print(f"Quality verdict: {checks['verdict']} (length={checks['total_length_km']} km, ratio={checks['length_ratio']})")

    print("\n[Task 6] Creating interactive Folium check map...")
    make_check_map(segments, main_ways, start_point, end_point, gaps=gaps)

    print("\n[Task 7] Saving GeoJSON/CSV outputs, report, and 5 km offline sample...")
    save_outputs_and_sample(segments, main_ways, checks, cfg)

    print("\nStep 2 finished cleanly.")
    return 0 if checks["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
