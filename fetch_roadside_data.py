"""Download roadside layers along NH-16 and check data quality."""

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
    run_roadside_checks_and_report,
    save_roadside_outputs_and_sample,
)


def main() -> int:
    """Download roadside layers, run quality checks, and save diagnostics and offline sample."""
    print("Downloading and checking roadside data along NH-16...")

    print("\nBuilding 300 m corridor buffer and 0.05-degree tiles...")
    buffer_gdf, tiles_gdf, utm_crs = build_corridor_buffer_and_tiles()

    print("\nDownloading building footprints from Overture Maps...")
    buildings, bldg_stats = download_overture_buildings_tiled(tiles_gdf, buffer_gdf)
    print(f"Total unique Overture buildings in buffer: {len(buildings):,}.")

    print("\nDownloading places of interest (POIs) from OpenStreetMap...")
    pois_osm, osm_poi_stats = download_osm_pois_tiled(tiles_gdf, buffer_gdf, utm_crs)
    print(f"Total unique OSM POIs in buffer: {len(pois_osm):,}.")

    print("\nDownloading places from Overture Maps (optional)...")
    pois_ovt, ovt_poi_stats = download_overture_places_tiled(tiles_gdf, buffer_gdf)
    print(f"Total unique Overture places in buffer: {len(pois_ovt):,}.")

    print("\nDownloading OSM road graph, junctions, crossings, and calming...")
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

    print("\nDownloading nearby town and village place names from OpenStreetMap...")
    places = download_place_names(utm_crs)

    print("\nComputing per-segment diagnostic counts...")
    segments_wgs = gpd.read_file(OUTPUTS_DIR / "road_segments_100m.geojson")
    diag_utm = compute_segment_diagnostics(
        segments_wgs=segments_wgs,
        buildings=buildings,
        pois_osm=pois_osm,
        pois_ovt=pois_ovt,
        road_layers=road_layers,
        places=places,
        utm_crs=utm_crs,
    )

    print("\nRunning quality checks, writing report, diagnostics CSV, and sample...")
    summary = run_roadside_checks_and_report(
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
    )
    sample_mb = save_roadside_outputs_and_sample(
        diag_utm=diag_utm,
        buildings=buildings,
        pois_osm=pois_osm,
        pois_ovt=pois_ovt,
        road_layers=road_layers,
        places=places,
        utm_crs=utm_crs,
    )

    print(
        f"\nRoadside data collection finished. Verdict: {summary['verdict']} | "
        f"Offline sample size: {sample_mb:.2f} MB."
    )
    return 0 if summary["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
