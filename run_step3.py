"""Run ForeSight Step 3: download roadside layers along NH-16 and check data quality."""

from __future__ import annotations

import geopandas as gpd

from src.config import OUTPUTS_DIR
from src.roadside import (
    build_corridor_buffer_and_tiles,
    compute_segment_diagnostics,
    download_osm_pois_tiled,
    download_overture_buildings_tiled,
    download_overture_places_tiled,
    download_place_names,
    download_road_graph_and_mitigation,
    make_step3_check_map,
    run_step3_checks_and_report,
    save_step3_outputs_and_sample,
)


def main() -> int:
    """Execute Step 3 tasks 1 through 10 in plain English."""
    print("Step 3 starting: downloading and checking roadside data along NH-16...")

    print("\n[Task 1] Building 300 m corridor buffer and 0.05-degree tiles...")
    buffer_gdf, tiles_gdf, utm_crs = build_corridor_buffer_and_tiles()

    print("\n[Task 2] Downloading building footprints from Overture Maps...")
    buildings, bldg_stats = download_overture_buildings_tiled(tiles_gdf, buffer_gdf)
    print(f"Total unique Overture buildings in buffer: {len(buildings):,}.")

    print("\n[Task 3] Downloading places of interest (POIs) from OpenStreetMap...")
    pois_osm, osm_poi_stats = download_osm_pois_tiled(tiles_gdf, buffer_gdf, utm_crs)
    print(f"Total unique OSM POIs in buffer: {len(pois_osm):,}.")

    print("\n[Task 4] Downloading places from Overture Maps (optional)...")
    pois_ovt, ovt_poi_stats = download_overture_places_tiled(tiles_gdf, buffer_gdf)
    print(f"Total unique Overture places in buffer: {len(pois_ovt):,}.")

    print("\n[Task 5] Downloading OSM road graph, junctions, crossings, and calming...")
    road_layers, road_stats = download_road_graph_and_mitigation(
        tiles_gdf, buffer_gdf, utm_crs
    )
    print(
        f"Found {len(road_layers['junctions'])} junctions, "
        f"{len(road_layers['crossings'])} crossings, "
        f"{len(road_layers['calming'])} traffic calming features, "
        f"{len(road_layers['footpaths'])} footpath edges, and "
        f"{len(road_layers['service_roads'])} service road edges."
    )

    print("\n[Task 6] Downloading nearby town and village place names from OpenStreetMap...")
    places = download_place_names(utm_crs)

    print("\n[Task 7] Computing per-segment diagnostic counts...")
    segments_wgs = gpd.read_file(OUTPUTS_DIR / "step2_segments.geojson")
    diag_utm = compute_segment_diagnostics(
        segments_wgs=segments_wgs,
        buildings=buildings,
        pois_osm=pois_osm,
        pois_ovt=pois_ovt,
        road_layers=road_layers,
        places=places,
        utm_crs=utm_crs,
    )

    print("\n[Task 9] Creating interactive Folium check map...")
    map_path, map_note = make_step3_check_map(
        diag_utm=diag_utm,
        buildings=buildings,
        pois_osm=pois_osm,
        pois_ovt=pois_ovt,
        road_layers=road_layers,
        places=places,
        utm_crs=utm_crs,
    )

    print("\n[Task 8 & 10] Running quality checks, writing report, diagnostics CSV, and sample...")
    summary = run_step3_checks_and_report(
        diag_utm=diag_utm,
        buildings=buildings,
        pois_osm=pois_osm,
        pois_ovt=pois_ovt,
        road_layers=road_layers,
        places=places,
        bldg_stats=bldg_stats,
        osm_poi_stats=osm_poi_stats,
        ovt_poi_stats=ovt_poi_stats,
        road_stats=road_stats,
        utm_crs=utm_crs,
        map_note=map_note,
    )
    sample_mb = save_step3_outputs_and_sample(
        diag_utm=diag_utm,
        buildings=buildings,
        pois_osm=pois_osm,
        pois_ovt=pois_ovt,
        road_layers=road_layers,
        places=places,
        utm_crs=utm_crs,
    )

    print(
        f"\nStep 3 finished. Verdict: {summary['verdict']} | "
        f"Map: {map_path} | Offline sample size: {sample_mb:.2f} MB."
    )
    return 0 if summary["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
