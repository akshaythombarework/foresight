"""Roadside data download, feature extraction, diagnostics, reporting, and map for Step 3."""

from __future__ import annotations

import html
import math
import re
import time
from pathlib import Path
from typing import Any

import folium
from folium.plugins import MarkerCluster
import geopandas as gpd
import networkx as nx
import numpy as np
import osmnx as ox
import pandas as pd
from shapely.geometry import LineString, MultiLineString, Point, box
from shapely.ops import unary_union

from src.config import CACHE_DIR, OUTPUTS_DIR, SAMPLE_DIR, load_corridors
from src.overpass import call_with_overpass_fallback, configure_overpass
from src.overture import (
    BUILDING_COLUMNS,
    PLACE_COLUMNS,
    fetch_overture_buildings,
    fetch_overture_places,
    get_latest_overture_release,
)
from src.roads import _matches_ref

STEP3_CACHE = CACHE_DIR / "step3"

POI_GROUPS = [
    "school",
    "health",
    "market",
    "worship",
    "bus",
    "fuel",
    "food",
    "parking",
    "other_civic",
]

OSM_POI_TAGS: dict[str, Any] = {
    "amenity": [
        "school",
        "kindergarten",
        "college",
        "university",
        "hospital",
        "clinic",
        "doctors",
        "pharmacy",
        "marketplace",
        "place_of_worship",
        "fuel",
        "restaurant",
        "fast_food",
        "cafe",
        "parking",
        "bus_station",
        "bank",
        "police",
        "community_centre",
    ],
    "shop": True,
    "highway": "bus_stop",
    "public_transport": True,
    "landuse": ["retail", "commercial", "industrial"],
    "building": [
        "school",
        "hospital",
        "temple",
        "mosque",
        "church",
        "shrine",
        "retail",
        "commercial",
    ],
}

OSM_MAPPING_TABLE: list[tuple[str, str]] = [
    ("amenity in {school, kindergarten, college, university} or building=school", "school"),
    ("amenity in {hospital, clinic, doctors, pharmacy} or building=hospital", "health"),
    ("shop=* or amenity=marketplace or landuse/building in {retail, commercial}", "market"),
    ("amenity=place_of_worship or building in {temple, mosque, church, shrine}", "worship"),
    ("highway=bus_stop or amenity=bus_station or public_transport=*", "bus"),
    ("amenity=fuel", "fuel"),
    ("amenity in {restaurant, fast_food, cafe}", "food"),
    ("amenity=parking", "parking"),
    ("amenity in {bank, police, community_centre} or landuse=industrial", "other_civic"),
]

OVERTURE_KEYWORD_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("school", ("school", "college", "university", "kindergarten", "education", "academy", "tutor")),
    ("health", ("hospital", "clinic", "doctor", "pharmacy", "medical", "dental", "health", "veterinar")),
    ("fuel", ("gas_station", "fuel", "petrol", "ev_charging")),
    ("bus", ("bus_station", "bus_stop", "transit", "public_transport", "train_station", "railway")),
    ("parking", ("parking",)),
    ("worship", ("church", "temple", "mosque", "shrine", "synagogue", "gurdwara", "place_of_worship", "religious")),
    ("food", ("restaurant", "fast_food", "cafe", "bakery", "coffee", "tea", "food", "eatery", "diner", "sweet")),
    ("market", ("shop", "store", "market", "supermarket", "grocery", "mall", "retail", "boutique", "electronics", "clothing", "hardware", "jewelry", "furniture", "bookstore")),
]

JUNCTION_PRIORITY = {"major": 0, "minor": 1, "track": 2, "service": 3}
MAJOR_HIGHWAYS = {
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "trunk_link",
    "primary_link",
    "secondary_link",
    "tertiary_link",
}
MINOR_HIGHWAYS = {"unclassified", "residential", "living_street"}
FOOTPATH_HIGHWAYS = {"footway", "path", "pedestrian", "cycleway"}


def _clean_str(val: Any) -> str | None:
    """Convert scalar or list values into clean strings or None."""
    if val is None:
        return None
    if isinstance(val, (list, tuple, set)):
        items = [str(v).strip() for v in val if v is not None and str(v).strip()]
        return "; ".join(items) if items else None
    if pd.isna(val):
        return None
    text = str(val).strip()
    return text if text else None


def _is_empty_response_error(exc: Exception) -> bool:
    """Return True when osmnx reports zero matching OSM features or graph nodes."""
    return exc.__class__.__name__ == "InsufficientResponseError" or (
        isinstance(exc, ValueError) and "Found no graph nodes" in str(exc)
    )


def _format_eta(elapsed_s: float, done: int, total: int) -> str:
    """Format an estimated remaining time string from current progress."""
    if done <= 0 or done >= total:
        return "0s left"
    rate = elapsed_s / done
    rem_s = max(0, int(round(rate * (total - done))))
    mins, secs = divmod(rem_s, 60)
    return f"~{mins}m {secs:02d}s left" if mins else f"~{secs}s left"


def _load_reference_line_and_utm() -> tuple[gpd.GeoDataFrame, Any]:
    """Load the Step 2 reference line and resolve its metric UTM CRS."""
    ref_path = CACHE_DIR / "nh16_reference_line.geojson"
    ref_gdf = gpd.read_file(ref_path)
    if ref_gdf.crs is None:
        ref_gdf = ref_gdf.set_crs("EPSG:4326")
    utm_crs = ref_gdf.estimate_utm_crs()
    return ref_gdf, utm_crs


def build_corridor_buffer_and_tiles(
    tile_size_deg: float = 0.05,
    buffer_m: float = 300.0,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, Any]:
    """Build a 300 m corridor buffer and 0.05-degree intersecting tiles (Task 1)."""
    STEP3_CACHE.mkdir(parents=True, exist_ok=True)
    tiles_path = STEP3_CACHE / "tiles.geojson"

    ref_gdf, utm_crs = _load_reference_line_and_utm()
    ref_utm = ref_gdf.to_crs(utm_crs)
    buffer_geom_utm = unary_union(ref_utm.geometry.tolist()).buffer(buffer_m)
    buffer_gdf = gpd.GeoDataFrame(
        [{"name": "NH-16 300 m buffer"}],
        geometry=[buffer_geom_utm],
        crs=utm_crs,
    ).to_crs("EPSG:4326")

    if tiles_path.exists():
        tiles_gdf = gpd.read_file(tiles_path)
        print(f"Reusing {len(tiles_gdf)} cached tiles from {tiles_path.name}.")
        return buffer_gdf, tiles_gdf, utm_crs

    buf_wgs = buffer_gdf.geometry.iloc[0]
    west, south, east, north = buf_wgs.bounds
    x_start = math.floor(west / tile_size_deg) * tile_size_deg
    y_start = math.floor(south / tile_size_deg) * tile_size_deg

    tile_rows: list[dict[str, Any]] = []
    y = y_start
    while y < north:
        x = x_start
        while x < east:
            cell = box(x, y, x + tile_size_deg, y + tile_size_deg)
            if cell.intersects(buf_wgs):
                tile_rows.append(
                    {
                        "west": round(x, 6),
                        "south": round(y, 6),
                        "east": round(x + tile_size_deg, 6),
                        "north": round(y + tile_size_deg, 6),
                        "geometry": cell,
                    }
                )
            x += tile_size_deg
        y += tile_size_deg

    for idx, row in enumerate(tile_rows, start=1):
        row["tile_id"] = f"{idx:03d}"

    tiles_gdf = gpd.GeoDataFrame(
        tile_rows,
        columns=["tile_id", "west", "south", "east", "north", "geometry"],
        geometry="geometry",
        crs="EPSG:4326",
    )
    tiles_gdf.to_file(tiles_path, driver="GeoJSON")
    print(f"Created {len(tiles_gdf)} tiles covering the 300 m corridor buffer.")
    return buffer_gdf, tiles_gdf, utm_crs


def _clip_and_normalize_wgs(
    gdf: gpd.GeoDataFrame,
    buffer_geom_wgs: Any,
    expected_cols: list[str],
) -> gpd.GeoDataFrame:
    """Clip a WGS84 GeoDataFrame to the buffer polygon and ensure standard columns."""
    if gdf is None or gdf.empty:
        return gpd.GeoDataFrame(columns=expected_cols, geometry="geometry", crs="EPSG:4326")
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    clipped = gpd.clip(gdf, buffer_geom_wgs)
    clipped = clipped[clipped.geometry.notna() & ~clipped.geometry.is_empty].copy()
    if clipped.empty:
        return gpd.GeoDataFrame(columns=expected_cols, geometry="geometry", crs="EPSG:4326")
    for col in expected_cols:
        if col not in clipped.columns:
            clipped[col] = None
    return gpd.GeoDataFrame(clipped[expected_cols], geometry="geometry", crs="EPSG:4326")


def download_overture_buildings_tiled(
    tiles_gdf: gpd.GeoDataFrame,
    buffer_gdf: gpd.GeoDataFrame,
) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    """Download Overture buildings per tile, clip, deduplicate, and save (Task 2)."""
    combined_path = STEP3_CACHE / "buildings.parquet"
    tile_dir = STEP3_CACHE / "buildings"
    tile_dir.mkdir(parents=True, exist_ok=True)
    buf_wgs = buffer_gdf.geometry.iloc[0]

    total = len(tiles_gdf)
    failed_tiles: list[str] = []
    tile_frames: list[gpd.GeoDataFrame] = []
    release: str | None = None
    downloaded_count = 0
    started = time.time()

    for idx, row in enumerate(tiles_gdf.itertuples(), start=1):
        tid = row.tile_id
        tile_path = tile_dir / f"tile_{tid}.parquet"
        if tile_path.exists():
            gdf_tile = gpd.read_parquet(tile_path)
            tile_frames.append(gdf_tile)
            downloaded_count += len(gdf_tile)
            print(
                f"  Buildings: tile {idx}/{total} (cached), {downloaded_count:,} buildings so far."
            )
            continue

        if release is None:
            release = get_latest_overture_release()
            print(f"Using Overture Maps release {release} for buildings.")

        bbox = (float(row.west), float(row.south), float(row.east), float(row.north))
        try:
            raw_tile = fetch_overture_buildings(bbox=bbox, release=release, retries=3)
            clipped_tile = _clip_and_normalize_wgs(raw_tile, buf_wgs, BUILDING_COLUMNS)
            clipped_tile.to_parquet(tile_path, index=False)
            tile_frames.append(clipped_tile)
            downloaded_count += len(clipped_tile)
        except Exception as exc:
            failed_tiles.append(f"{tid} ({exc})")
            print(f"  Buildings: tile {idx}/{total} FAILED after 3 retries: {exc}")
            continue

        eta = _format_eta(time.time() - started, idx, total)
        print(
            f"  Buildings: tile {idx}/{total} done, {downloaded_count:,} buildings so far ({eta})."
        )

    fail_pct = 100.0 * len(failed_tiles) / max(total, 1)
    if fail_pct > 5.0:
        raise RuntimeError(
            f"Too many building tiles failed ({len(failed_tiles)}/{total} = {fail_pct:.1f}% > 5%): "
            f"{'; '.join(failed_tiles)}"
        )

    if combined_path.exists() and not failed_tiles and len(tile_frames) == total:
        combined = gpd.read_parquet(combined_path)
    else:
        non_empty = [df for df in tile_frames if not df.empty]
        if non_empty:
            combined = gpd.GeoDataFrame(
                pd.concat(non_empty, ignore_index=True),
                geometry="geometry",
                crs="EPSG:4326",
            )
            combined = combined.drop_duplicates(subset=["id"], keep="first").reset_index(drop=True)
        else:
            combined = gpd.GeoDataFrame(columns=BUILDING_COLUMNS, geometry="geometry", crs="EPSG:4326")
        combined.to_parquet(combined_path, index=False)

    src_counts = combined["source_dataset"].fillna("Unknown").value_counts()
    src_share = {
        str(k): round(100.0 * float(v) / max(len(combined), 1), 2)
        for k, v in src_counts.items()
    }
    stats = {
        "total_tiles": total,
        "failed_tiles": len(failed_tiles),
        "failed_tile_details": failed_tiles,
        "release": release or "from-cache",
        "total_buildings": len(combined),
        "source_counts": {str(k): int(v) for k, v in src_counts.items()},
        "source_share_pct": src_share,
    }
    return combined, stats


def _classify_osm_poi(row: pd.Series) -> tuple[str, str]:
    """Map an OSM POI row to (poi_group, original_tag_string)."""
    tags: list[str] = []
    for key in ("amenity", "shop", "highway", "public_transport", "landuse", "building"):
        val = _clean_str(row.get(key))
        if val:
            tags.append(f"{key}={val}")
    orig_tag = "; ".join(tags) if tags else "unknown"

    amenity = (_clean_str(row.get("amenity")) or "").lower()
    building = (_clean_str(row.get("building")) or "").lower()
    landuse = (_clean_str(row.get("landuse")) or "").lower()
    highway = (_clean_str(row.get("highway")) or "").lower()
    shop = _clean_str(row.get("shop"))
    pub_trans = _clean_str(row.get("public_transport"))

    if amenity in {"school", "kindergarten", "college", "university"} or building == "school":
        return "school", orig_tag
    if amenity in {"hospital", "clinic", "doctors", "pharmacy"} or building == "hospital":
        return "health", orig_tag
    if amenity == "fuel":
        return "fuel", orig_tag
    if highway == "bus_stop" or amenity == "bus_station" or pub_trans:
        return "bus", orig_tag
    if amenity == "parking":
        return "parking", orig_tag
    if amenity == "place_of_worship" or building in {"temple", "mosque", "church", "shrine"}:
        return "worship", orig_tag
    if amenity in {"restaurant", "fast_food", "cafe"}:
        return "food", orig_tag
    if shop or amenity == "marketplace" or landuse in {"retail", "commercial"} or building in {"retail", "commercial"}:
        return "market", orig_tag
    return "other_civic", orig_tag


def _fetch_osm_features_with_retry(
    bbox: tuple[float, float, float, float],
    tags: dict[str, Any],
    retries: int = 3,
) -> gpd.GeoDataFrame:
    """Download OSM features for bbox with retries, treating InsufficientResponseError as empty."""
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            gdf = call_with_overpass_fallback(ox.features_from_bbox, bbox=bbox, tags=tags)
            if gdf is None or gdf.empty:
                return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
            if gdf.crs is None:
                gdf = gdf.set_crs("EPSG:4326")
            return gdf
        except Exception as exc:
            if _is_empty_response_error(exc):
                return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def _to_centroids_wgs(gdf: gpd.GeoDataFrame, utm_crs: Any) -> gpd.GeoSeries:
    """Convert points/lines/polygons to point centroids using metric UTM projection."""
    if gdf.empty:
        return gpd.GeoSeries([], crs="EPSG:4326")
    proj = gdf.to_crs(utm_crs)
    pts_utm = proj.geometry.centroid
    return gpd.GeoSeries(pts_utm, crs=utm_crs).to_crs("EPSG:4326")


def download_osm_pois_tiled(
    tiles_gdf: gpd.GeoDataFrame,
    buffer_gdf: gpd.GeoDataFrame,
    utm_crs: Any,
) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    """Download OSM POIs per tile, convert to centroids, classify, and save (Task 3)."""
    combined_path = STEP3_CACHE / "pois_osm.parquet"
    tile_dir = STEP3_CACHE / "pois_osm"
    tile_dir.mkdir(parents=True, exist_ok=True)
    buf_wgs = buffer_gdf.geometry.iloc[0]

    cols = ["osm_id", "name", "original_tag", "poi_group", "geometry"]
    if combined_path.exists():
        cached = gpd.read_parquet(combined_path)
        print(f"Reusing {len(cached):,} cached OSM POIs from {combined_path.name}.")
        return cached, {"total_tiles": len(tiles_gdf), "failed_tiles": 0, "failed_tile_details": []}

    configure_overpass()
    total = len(tiles_gdf)
    failed_tiles: list[str] = []
    frames: list[gpd.GeoDataFrame] = []
    poi_count = 0
    started = time.time()

    for idx, row in enumerate(tiles_gdf.itertuples(), start=1):
        tid = row.tile_id
        tile_path = tile_dir / f"tile_{tid}.parquet"
        if tile_path.exists():
            gdf_tile = gpd.read_parquet(tile_path)
            frames.append(gdf_tile)
            poi_count += len(gdf_tile)
            print(f"  OSM POIs: tile {idx}/{total} (cached), {poi_count:,} POIs so far.")
            continue

        bbox = (float(row.west), float(row.south), float(row.east), float(row.north))
        try:
            raw = _fetch_osm_features_with_retry(bbox=bbox, tags=OSM_POI_TAGS, retries=3)
            if raw.empty:
                empty_df = gpd.GeoDataFrame(columns=cols, geometry="geometry", crs="EPSG:4326")
                empty_df.to_parquet(tile_path, index=False)
                frames.append(empty_df)
            else:
                raw_reset = raw.reset_index()
                raw_reset["osm_id"] = (
                    raw_reset["element"].astype(str) + "/" + raw_reset["id"].astype(str)
                    if {"element", "id"}.issubset(raw_reset.columns)
                    else raw_reset.index.astype(str)
                )
                raw_reset = raw_reset[raw_reset.geometry.notna() & ~raw_reset.geometry.is_empty].copy()
                centroids = _to_centroids_wgs(raw_reset, utm_crs)
                raw_reset = gpd.GeoDataFrame(raw_reset, geometry=centroids.values, crs="EPSG:4326")
                raw_reset = raw_reset[raw_reset.geometry.within(buf_wgs)].copy()
                if raw_reset.empty:
                    tile_gdf = gpd.GeoDataFrame(columns=cols, geometry="geometry", crs="EPSG:4326")
                else:
                    mapped = raw_reset.apply(_classify_osm_poi, axis=1)
                    tile_gdf = gpd.GeoDataFrame(
                        {
                            "osm_id": raw_reset["osm_id"].astype(str).values,
                            "name": raw_reset["name"].apply(_clean_str).values if "name" in raw_reset.columns else None,
                            "original_tag": [m[1] for m in mapped],
                            "poi_group": [m[0] for m in mapped],
                        },
                        geometry=raw_reset.geometry.values,
                        crs="EPSG:4326",
                    )
                tile_gdf.to_parquet(tile_path, index=False)
                frames.append(tile_gdf)
                poi_count += len(tile_gdf)
        except Exception as exc:
            failed_tiles.append(f"{tid} ({exc})")
            print(f"  OSM POIs: tile {idx}/{total} FAILED: {exc}")
            continue

        eta = _format_eta(time.time() - started, idx, total)
        print(f"  OSM POIs: tile {idx}/{total} done, {poi_count:,} POIs so far ({eta}).")

    non_empty = [df for df in frames if not df.empty]
    if non_empty:
        combined = gpd.GeoDataFrame(
            pd.concat(non_empty, ignore_index=True),
            geometry="geometry",
            crs="EPSG:4326",
        )
        combined = combined.drop_duplicates(subset=["osm_id"], keep="first").reset_index(drop=True)
    else:
        combined = gpd.GeoDataFrame(columns=cols, geometry="geometry", crs="EPSG:4326")
    combined.to_parquet(combined_path, index=False)
    return combined, {
        "total_tiles": total,
        "failed_tiles": len(failed_tiles),
        "failed_tile_details": failed_tiles,
    }


def _classify_overture_category(category: Any) -> tuple[str, bool]:
    """Map an Overture place category using keyword rules. Returns (poi_group, is_mapped)."""
    if not isinstance(category, str) or not category.strip():
        return "other_civic", False
    cat_lower = category.lower()
    for group, keywords in OVERTURE_KEYWORD_RULES:
        if any(kw in cat_lower for kw in keywords):
            return group, True
    if any(kw in cat_lower for kw in ("bank", "police", "post_office", "government", "community", "civic", "courthouse", "library")):
        return "other_civic", True
    return "other_civic", False


def download_overture_places_tiled(
    tiles_gdf: gpd.GeoDataFrame,
    buffer_gdf: gpd.GeoDataFrame,
) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    """Download Overture places per tile (optional, never blocks step) (Task 4)."""
    combined_path = STEP3_CACHE / "pois_overture.parquet"
    tile_dir = STEP3_CACHE / "pois_overture"
    tile_dir.mkdir(parents=True, exist_ok=True)
    buf_wgs = buffer_gdf.geometry.iloc[0]

    out_cols = [*PLACE_COLUMNS[:-1], "poi_group", "geometry"]
    if combined_path.exists() and len(list(tile_dir.glob("tile_*.parquet"))) == len(tiles_gdf):
        cached = gpd.read_parquet(combined_path)
        unmapped = _collect_unmapped_categories(cached)
        print(f"Reusing {len(cached):,} cached Overture places from {combined_path.name}.")
        return cached, {
            "available": True,
            "note": None,
            "total_tiles": len(tiles_gdf),
            "failed_tiles": 0,
            "unmapped_categories": unmapped,
        }

    total = len(tiles_gdf)
    failed_tiles: list[str] = []
    frames: list[gpd.GeoDataFrame] = []
    release: str | None = None
    place_count = 0
    started = time.time()

    try:
        for idx, row in enumerate(tiles_gdf.itertuples(), start=1):
            tid = row.tile_id
            tile_path = tile_dir / f"tile_{tid}.parquet"
            if tile_path.exists():
                gdf_tile = gpd.read_parquet(tile_path)
                frames.append(gdf_tile)
                place_count += len(gdf_tile)
                print(
                    f"  Overture places: tile {idx}/{total} (cached), {place_count:,} places so far."
                )
                continue

            if release is None:
                release = get_latest_overture_release()

            bbox = (float(row.west), float(row.south), float(row.east), float(row.north))
            try:
                raw_tile = fetch_overture_places(bbox=bbox, release=release, retries=3)
                clipped = _clip_and_normalize_wgs(raw_tile, buf_wgs, PLACE_COLUMNS)
                if not clipped.empty:
                    clipped["poi_group"] = clipped["primary_category"].apply(
                        lambda c: _classify_overture_category(c)[0]
                    )
                else:
                    clipped = gpd.GeoDataFrame(columns=out_cols, geometry="geometry", crs="EPSG:4326")
                clipped.to_parquet(tile_path, index=False)
                frames.append(clipped)
                place_count += len(clipped)
            except Exception as exc:
                failed_tiles.append(f"{tid} ({exc})")
                print(f"  Overture places: tile {idx}/{total} failed (non-blocking): {exc}")
                continue

            eta = _format_eta(time.time() - started, idx, total)
            print(
                f"  Overture places: tile {idx}/{total} done, {place_count:,} places so far ({eta})."
            )

        non_empty = [df for df in frames if not df.empty]
        if non_empty:
            combined = gpd.GeoDataFrame(
                pd.concat(non_empty, ignore_index=True),
                geometry="geometry",
                crs="EPSG:4326",
            )
            combined = combined.drop_duplicates(subset=["id"], keep="first").reset_index(drop=True)
        else:
            combined = gpd.GeoDataFrame(columns=out_cols, geometry="geometry", crs="EPSG:4326")
        combined.to_parquet(combined_path, index=False)
        note = (
            f"Overture places partially failed on {len(failed_tiles)}/{total} tiles."
            if failed_tiles
            else None
        )
        return combined, {
            "available": True,
            "note": note,
            "total_tiles": total,
            "failed_tiles": len(failed_tiles),
            "unmapped_categories": _collect_unmapped_categories(combined),
        }
    except Exception as exc:
        empty = gpd.GeoDataFrame(columns=out_cols, geometry="geometry", crs="EPSG:4326")
        empty.to_parquet(combined_path, index=False)
        return empty, {
            "available": False,
            "note": f"Overture places download skipped due to error: {exc}",
            "total_tiles": total,
            "failed_tiles": total,
            "unmapped_categories": [],
        }


def _collect_unmapped_categories(overture_places: gpd.GeoDataFrame) -> list[str]:
    """Return sorted distinct Overture primary_category values that fell back to other_civic unmapped."""
    if overture_places.empty or "primary_category" not in overture_places.columns:
        return []
    unmapped = {
        str(cat)
        for cat in overture_places["primary_category"].dropna().tolist()
        if not _classify_overture_category(str(cat))[1]
    }
    return sorted(unmapped)


def _highway_values(val: Any) -> list[str]:
    """Normalize an OSM highway tag (scalar or list) to lowercase strings."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return []
    if isinstance(val, (list, tuple, set)):
        return [str(v).strip().lower() for v in val if v is not None and str(v).strip()]
    return [part.strip().lower() for part in str(val).split(";") if part.strip()]


def _classify_road_edge(highway_val: Any) -> str | None:
    """Classify a non-NH16 road edge into major, minor, track, or service."""
    vals = _highway_values(highway_val)
    best: str | None = None
    best_rank = 99
    for hv in vals:
        if hv in MAJOR_HIGHWAYS:
            cls = "major"
        elif hv in MINOR_HIGHWAYS:
            cls = "minor"
        elif hv == "track":
            cls = "track"
        elif hv == "service":
            cls = "service"
        else:
            continue
        if JUNCTION_PRIORITY[cls] < best_rank:
            best = cls
            best_rank = JUNCTION_PRIORITY[cls]
    return best


def _merge_nearby_junctions(
    candidates_utm: gpd.GeoDataFrame,
    merge_dist_m: float = 25.0,
) -> gpd.GeoDataFrame:
    """Merge junction nodes closer than merge_dist_m into single junction points."""
    cols = ["junction_class", "other_road_name", "node_count", "geometry"]
    if candidates_utm.empty:
        return gpd.GeoDataFrame(columns=cols, geometry="geometry", crs=candidates_utm.crs)

    coords = [(geom.x, geom.y) for geom in candidates_utm.geometry]
    n = len(coords)
    visited = [False] * n
    merged_rows: list[dict[str, Any]] = []
    sq_thresh = merge_dist_m * merge_dist_m

    for start_idx in range(n):
        if visited[start_idx]:
            continue
        queue = [start_idx]
        visited[start_idx] = True
        comp: list[int] = []
        while queue:
            cur = queue.pop()
            comp.append(cur)
            cx, cy = coords[cur]
            for nxt in range(n):
                if not visited[nxt]:
                    dx = coords[nxt][0] - cx
                    dy = coords[nxt][1] - cy
                    if dx * dx + dy * dy <= sq_thresh:
                        visited[nxt] = True
                        queue.append(nxt)

        sub = candidates_utm.iloc[comp]
        best_cls = min(
            sub["junction_class"].tolist(),
            key=lambda c: JUNCTION_PRIORITY.get(c, 99),
        )
        names = sorted({str(v) for v in sub["other_road_name"].dropna().tolist() if v})
        mean_x = float(np.mean([coords[i][0] for i in comp]))
        mean_y = float(np.mean([coords[i][1] for i in comp]))
        merged_rows.append(
            {
                "junction_class": best_cls,
                "other_road_name": "; ".join(names) if names else None,
                "node_count": len(comp),
                "geometry": Point(mean_x, mean_y),
            }
        )

    return gpd.GeoDataFrame(merged_rows, columns=cols, geometry="geometry", crs=candidates_utm.crs)


def download_road_graph_and_mitigation(
    tiles_gdf: gpd.GeoDataFrame,
    buffer_gdf: gpd.GeoDataFrame,
    utm_crs: Any,
) -> tuple[dict[str, gpd.GeoDataFrame], dict[str, Any]]:
    """Download unsimplified OSM road graphs, crossings, and calming per tile (Task 5)."""
    junc_path = STEP3_CACHE / "junctions.parquet"
    foot_path = STEP3_CACHE / "footpaths.parquet"
    serv_path = STEP3_CACHE / "service_roads.parquet"
    cross_path = STEP3_CACHE / "crossings.parquet"
    calm_path = STEP3_CACHE / "calming.parquet"

    if all(p.exists() for p in (junc_path, foot_path, serv_path, cross_path, calm_path)):
        layers = {
            "junctions": gpd.read_parquet(junc_path),
            "footpaths": gpd.read_parquet(foot_path),
            "service_roads": gpd.read_parquet(serv_path),
            "crossings": gpd.read_parquet(cross_path),
            "calming": gpd.read_parquet(calm_path),
        }
        print("Reusing cached junctions, footpaths, service roads, crossings, and calming layers.")
        return layers, {"graph_failed_tiles": 0, "cc_failed_tiles": 0}

    configure_overpass()
    ref_gdf, _ = _load_reference_line_and_utm()
    ref_line_utm = unary_union(ref_gdf.to_crs(utm_crs).geometry.tolist())
    buf_wgs = buffer_gdf.geometry.iloc[0]

    # 1. Per-tile unsimplified road graph download.
    graph_dir = STEP3_CACHE / "graphs"
    graph_dir.mkdir(parents=True, exist_ok=True)
    tile_graphs: list[nx.MultiDiGraph] = []
    graph_failed = 0
    total = len(tiles_gdf)
    started = time.time()

    for idx, row in enumerate(tiles_gdf.itertuples(), start=1):
        tid = row.tile_id
        gpath = graph_dir / f"tile_{tid}.graphml"
        if gpath.exists():
            tile_graphs.append(ox.load_graphml(gpath))
            print(f"  Road graph: tile {idx}/{total} (cached).")
            continue

        bbox = (float(row.west), float(row.south), float(row.east), float(row.north))
        downloaded: nx.MultiDiGraph | None = None
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                downloaded = call_with_overpass_fallback(
                    ox.graph_from_bbox,
                    bbox=bbox,
                    network_type="all",
                    simplify=False,
                    retain_all=True,
                    truncate_by_edge=True,
                )
                break
            except Exception as exc:
                if _is_empty_response_error(exc):
                    downloaded = nx.MultiDiGraph()
                    break
                last_exc = exc
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))

        if downloaded is None:
            graph_failed += 1
            print(f"  Road graph: tile {idx}/{total} FAILED: {last_exc}")
            continue

        ox.save_graphml(downloaded, gpath)
        tile_graphs.append(downloaded)
        eta = _format_eta(time.time() - started, idx, total)
        print(
            f"  Road graph: tile {idx}/{total} done ({downloaded.number_of_edges():,} edges, {eta})."
        )

    combined_graph = nx.compose_all(tile_graphs) if tile_graphs else nx.MultiDiGraph()

    # 2. Extract junctions, footpaths, and service roads from combined graph.
    if combined_graph.number_of_edges() > 0:
        nodes_gdf, edges_gdf = ox.graph_to_gdfs(combined_graph, nodes=True, edges=True)
        if nodes_gdf.crs is None:
            nodes_gdf = nodes_gdf.set_crs("EPSG:4326")
        if edges_gdf.crs is None:
            edges_gdf = edges_gdf.set_crs("EPSG:4326")
    else:
        nodes_gdf = gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
        edges_gdf = gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

    junction_candidates: list[dict[str, Any]] = []
    for node_id in combined_graph.nodes():
        incident = list(combined_graph.out_edges(node_id, data=True)) + list(
            combined_graph.in_edges(node_id, data=True)
        )
        has_nh16 = False
        other_classes: list[tuple[str, str | None]] = []
        for _, _, data in incident:
            if _matches_ref(data.get("ref"), "NH 16"):
                has_nh16 = True
            else:
                cls = _classify_road_edge(data.get("highway"))
                if cls is not None:
                    road_label = _clean_str(data.get("name")) or _clean_str(data.get("ref"))
                    other_classes.append((cls, road_label))
        if has_nh16 and other_classes:
            best_cls, best_label = min(
                other_classes, key=lambda item: JUNCTION_PRIORITY[item[0]]
            )
            node_row = nodes_gdf.loc[node_id]
            junction_candidates.append(
                {
                    "junction_class": best_cls,
                    "other_road_name": best_label,
                    "geometry": node_row.geometry,
                }
            )

    if junction_candidates:
        cand_gdf = gpd.GeoDataFrame(
            junction_candidates, geometry="geometry", crs="EPSG:4326"
        ).to_crs(utm_crs)
        junctions_utm = _merge_nearby_junctions(cand_gdf, merge_dist_m=25.0)
        junctions_gdf = junctions_utm.to_crs("EPSG:4326")
    else:
        junctions_gdf = gpd.GeoDataFrame(
            columns=["junction_class", "other_road_name", "node_count", "geometry"],
            geometry="geometry",
            crs="EPSG:4326",
        )
    junctions_gdf.to_parquet(junc_path, index=False)

    # Footpaths & service roads within 60 m of reference line, excluding NH 16 itself.
    edge_keep_cols = [
        "osmid",
        "highway",
        "ref",
        "name",
        "oneway",
        "bridge",
        "tunnel",
        "layer",
        "service",
        "length",
    ]
    if not edges_gdf.empty:
        edges_reset = edges_gdf.reset_index()
        edges_reset["edge_pair"] = [
            f"{min(u, v)}-{max(u, v)}-{_clean_str(osmid) or ''}"
            for u, v, osmid in zip(
                edges_reset["u"],
                edges_reset["v"],
                edges_reset.get("osmid", pd.Series([""] * len(edges_reset))),
            )
        ]
        edges_reset = edges_reset.drop_duplicates(subset=["edge_pair"], keep="first")
        for col in edge_keep_cols:
            if col in edges_reset.columns:
                edges_reset[col] = edges_reset[col].apply(_clean_str)
            else:
                edges_reset[col] = None

        is_nh16_edge = edges_reset["ref"].apply(lambda v: _matches_ref(v, "NH 16"))
        non_nh16 = edges_reset[~is_nh16_edge].copy()
        non_nh16_utm = non_nh16.to_crs(utm_crs)
        near_mask = non_nh16_utm.geometry.distance(ref_line_utm) <= 60.0
        near_edges = non_nh16[near_mask].copy()

        fp_mask = near_edges["highway"].apply(
            lambda v: any(hv in FOOTPATH_HIGHWAYS for hv in _highway_values(v))
        )
        footpaths_gdf = near_edges[fp_mask][[*edge_keep_cols, "geometry"]].copy()
        if not footpaths_gdf.empty:
            bridge_flag = footpaths_gdf["bridge"].fillna("").str.lower().isin(["", "no"]) == False
            tunnel_flag = footpaths_gdf["tunnel"].fillna("").str.lower().isin(["", "no"]) == False
            layer_flag = footpaths_gdf["layer"].fillna("0").apply(lambda x: x not in {"", "0"})
            footpaths_gdf["grade_separated"] = bridge_flag | tunnel_flag | layer_flag
        else:
            footpaths_gdf["grade_separated"] = pd.Series(dtype=bool)
        footpaths_gdf = gpd.GeoDataFrame(
            footpaths_gdf.reset_index(drop=True), geometry="geometry", crs="EPSG:4326"
        )

        srv_mask = near_edges["highway"].apply(
            lambda v: "service" in _highway_values(v)
        )
        service_gdf = gpd.GeoDataFrame(
            near_edges[srv_mask][[*edge_keep_cols, "geometry"]].reset_index(drop=True),
            geometry="geometry",
            crs="EPSG:4326",
        )
    else:
        footpaths_gdf = gpd.GeoDataFrame(
            columns=[*edge_keep_cols, "grade_separated", "geometry"],
            geometry="geometry",
            crs="EPSG:4326",
        )
        service_gdf = gpd.GeoDataFrame(
            columns=[*edge_keep_cols, "geometry"],
            geometry="geometry",
            crs="EPSG:4326",
        )

    footpaths_gdf.to_parquet(foot_path, index=False)
    service_gdf.to_parquet(serv_path, index=False)

    # 3. Crossings and traffic calming per tile.
    cc_dir = STEP3_CACHE / "crossings_calming"
    cc_dir.mkdir(parents=True, exist_ok=True)
    cc_tags = {
        "highway": "crossing",
        "crossing": True,
        "footway": "crossing",
        "traffic_calming": True,
    }
    cc_frames: list[gpd.GeoDataFrame] = []
    cc_failed = 0
    cc_cols = ["osm_id", "kind", "feature_type", "geometry"]

    for idx, row in enumerate(tiles_gdf.itertuples(), start=1):
        tid = row.tile_id
        tile_path = cc_dir / f"tile_{tid}.parquet"
        if tile_path.exists():
            cc_frames.append(gpd.read_parquet(tile_path))
            continue

        bbox = (float(row.west), float(row.south), float(row.east), float(row.north))
        try:
            raw_cc = _fetch_osm_features_with_retry(bbox=bbox, tags=cc_tags, retries=3)
            if raw_cc.empty:
                tile_cc = gpd.GeoDataFrame(columns=cc_cols, geometry="geometry", crs="EPSG:4326")
            else:
                raw_cc = raw_cc.reset_index()
                raw_cc["osm_id"] = (
                    raw_cc["element"].astype(str) + "/" + raw_cc["id"].astype(str)
                    if {"element", "id"}.issubset(raw_cc.columns)
                    else raw_cc.index.astype(str)
                )
                raw_cc = raw_cc[raw_cc.geometry.notna() & ~raw_cc.geometry.is_empty].copy()
                pts = _to_centroids_wgs(raw_cc, utm_crs)
                raw_cc = gpd.GeoDataFrame(raw_cc, geometry=pts.values, crs="EPSG:4326")
                raw_cc = raw_cc[raw_cc.geometry.within(buf_wgs)].copy()

                cc_rows: list[dict[str, Any]] = []
                for _, crow in raw_cc.iterrows():
                    tc = _clean_str(crow.get("traffic_calming"))
                    cr = _clean_str(crow.get("crossing"))
                    hw = _clean_str(crow.get("highway"))
                    fw = _clean_str(crow.get("footway"))
                    if tc:
                        cc_rows.append(
                            {
                                "osm_id": str(crow["osm_id"]),
                                "kind": "calming",
                                "feature_type": tc,
                                "geometry": crow.geometry,
                            }
                        )
                    if hw == "crossing" or fw == "crossing" or cr:
                        cc_rows.append(
                            {
                                "osm_id": str(crow["osm_id"]),
                                "kind": "crossing",
                                "feature_type": cr or hw or fw or "crossing",
                                "geometry": crow.geometry,
                            }
                        )
                tile_cc = gpd.GeoDataFrame(cc_rows, columns=cc_cols, geometry="geometry", crs="EPSG:4326")
            tile_cc.to_parquet(tile_path, index=False)
            cc_frames.append(tile_cc)
        except Exception as exc:
            cc_failed += 1
            print(f"  Crossings/calming: tile {idx}/{total} FAILED: {exc}")

    cc_all = (
        gpd.GeoDataFrame(
            pd.concat([f for f in cc_frames if not f.empty], ignore_index=True),
            geometry="geometry",
            crs="EPSG:4326",
        )
        if any(not f.empty for f in cc_frames)
        else gpd.GeoDataFrame(columns=cc_cols, geometry="geometry", crs="EPSG:4326")
    )

    crossings_gdf = (
        cc_all[cc_all["kind"] == "crossing"][["osm_id", "feature_type", "geometry"]]
        .drop_duplicates(subset=["osm_id"], keep="first")
        .reset_index(drop=True)
    )
    calming_gdf = (
        cc_all[cc_all["kind"] == "calming"][["osm_id", "feature_type", "geometry"]]
        .drop_duplicates(subset=["osm_id"], keep="first")
        .reset_index(drop=True)
    )
    crossings_gdf.to_parquet(cross_path, index=False)
    calming_gdf.to_parquet(calm_path, index=False)

    layers = {
        "junctions": gpd.GeoDataFrame(junctions_gdf, geometry="geometry", crs="EPSG:4326"),
        "footpaths": footpaths_gdf,
        "service_roads": service_gdf,
        "crossings": gpd.GeoDataFrame(crossings_gdf, geometry="geometry", crs="EPSG:4326"),
        "calming": gpd.GeoDataFrame(calming_gdf, geometry="geometry", crs="EPSG:4326"),
    }
    return layers, {"graph_failed_tiles": graph_failed, "cc_failed_tiles": cc_failed}


def download_place_names(
    utm_crs: Any,
    corridor_name: str = "nh16_odisha_rural",
) -> gpd.GeoDataFrame:
    """Download OSM place nodes (city, town, village, hamlet, suburb) around corridor + 3 km (Task 6)."""
    places_path = STEP3_CACHE / "places.parquet"
    cols = ["osm_id", "name", "place_type", "geometry"]
    if places_path.exists():
        cached = gpd.read_parquet(places_path)
        print(f"Reusing {len(cached):,} cached place names from {places_path.name}.")
        return cached

    configure_overpass()
    corridors = load_corridors().get("corridors", {})
    west, south, east, north = corridors[corridor_name]["bbox"]
    pad_deg = 0.03  # ~3.3 km expansion
    exp_west, exp_south, exp_east, exp_north = (
        west - pad_deg,
        south - pad_deg,
        east + pad_deg,
        north + pad_deg,
    )

    tile_dir = STEP3_CACHE / "places_osm"
    tile_dir.mkdir(parents=True, exist_ok=True)
    step = 0.15
    tiles: list[tuple[str, tuple[float, float, float, float]]] = []
    idx = 1
    y = exp_south
    while y < exp_north:
        x = exp_west
        while x < exp_east:
            tiles.append(
                (f"{idx:03d}", (x, y, min(x + step, exp_east), min(y + step, exp_north)))
            )
            idx += 1
            x += step
        y += step

    place_tags = {"place": ["city", "town", "village", "hamlet", "suburb"]}
    frames: list[gpd.GeoDataFrame] = []
    for t_i, (tid, bbox) in enumerate(tiles, start=1):
        tile_path = tile_dir / f"tile_{tid}.parquet"
        if tile_path.exists():
            frames.append(gpd.read_parquet(tile_path))
            continue

        raw = _fetch_osm_features_with_retry(bbox=bbox, tags=place_tags, retries=3)
        if raw.empty:
            tile_gdf = gpd.GeoDataFrame(columns=cols, geometry="geometry", crs="EPSG:4326")
        else:
            raw = raw.reset_index()
            raw["osm_id"] = (
                raw["element"].astype(str) + "/" + raw["id"].astype(str)
                if {"element", "id"}.issubset(raw.columns)
                else raw.index.astype(str)
            )
            raw = raw[raw.geometry.notna() & ~raw.geometry.is_empty].copy()
            if "name" not in raw.columns:
                raw["name"] = None
            raw["name"] = raw["name"].apply(_clean_str)
            raw["place_type"] = raw["place"].apply(_clean_str) if "place" in raw.columns else None
            raw = raw[raw["name"].notna()].copy()
            pts = _to_centroids_wgs(raw, utm_crs)
            tile_gdf = gpd.GeoDataFrame(
                {
                    "osm_id": raw["osm_id"].astype(str).values,
                    "name": raw["name"].values,
                    "place_type": raw["place_type"].values,
                },
                geometry=pts.values,
                crs="EPSG:4326",
            )
        tile_gdf.to_parquet(tile_path, index=False)
        frames.append(tile_gdf)
        print(f"  Place names: tile {t_i}/{len(tiles)} done ({len(tile_gdf)} named places).")

    non_empty = [df for df in frames if not df.empty]
    if non_empty:
        combined = gpd.GeoDataFrame(
            pd.concat(non_empty, ignore_index=True),
            geometry="geometry",
            crs="EPSG:4326",
        )
        combined = combined.drop_duplicates(subset=["osm_id"], keep="first").reset_index(drop=True)
    else:
        combined = gpd.GeoDataFrame(columns=cols, geometry="geometry", crs="EPSG:4326")
    combined.to_parquet(places_path, index=False)
    print(f"Saved {len(combined):,} unique named places to {places_path.name}.")
    return combined


def _count_within_distance(
    segs_utm: gpd.GeoDataFrame,
    features_utm: gpd.GeoDataFrame,
    distance_m: float,
) -> pd.Series:
    """Count how many features lie within distance_m of each segment."""
    if features_utm.empty:
        return pd.Series(0, index=segs_utm.index, dtype=int)
    buffers = gpd.GeoDataFrame(
        {"segment_id": segs_utm["segment_id"].values},
        geometry=segs_utm.geometry.buffer(distance_m).values,
        crs=segs_utm.crs,
    )
    joined = gpd.sjoin(buffers, features_utm[["geometry"]], how="left", predicate="intersects")
    counts = joined.dropna(subset=["index_right"]).groupby("segment_id").size()
    return segs_utm["segment_id"].map(counts).fillna(0).astype(int)


def compute_segment_diagnostics(
    segments_wgs: gpd.GeoDataFrame,
    buildings: gpd.GeoDataFrame,
    pois_osm: gpd.GeoDataFrame,
    pois_ovt: gpd.GeoDataFrame,
    road_layers: dict[str, gpd.GeoDataFrame],
    places: gpd.GeoDataFrame,
    utm_crs: Any,
) -> gpd.GeoDataFrame:
    """Compute per-segment counts and nearest place diagnostics (Task 7)."""
    segs_utm = segments_wgs.to_crs(utm_crs).copy()

    # Building centroids for 30 m and 60 m counts.
    bldg_utm = buildings.to_crs(utm_crs).copy()
    if not bldg_utm.empty:
        bldg_utm = gpd.GeoDataFrame(
            bldg_utm.drop(columns=["geometry"]),
            geometry=bldg_utm.geometry.centroid,
            crs=utm_crs,
        )
    segs_utm["buildings_30m"] = _count_within_distance(segs_utm, bldg_utm, 30.0)
    segs_utm["buildings_60m"] = _count_within_distance(segs_utm, bldg_utm, 60.0)

    # POIs by group within 60 m (OSM and Overture separately).
    osm_utm = pois_osm.to_crs(utm_crs) if not pois_osm.empty else pois_osm
    ovt_utm = pois_ovt.to_crs(utm_crs) if not pois_ovt.empty else pois_ovt
    for grp in POI_GROUPS:
        sub_osm = osm_utm[osm_utm["poi_group"] == grp] if not osm_utm.empty else osm_utm
        sub_ovt = ovt_utm[ovt_utm["poi_group"] == grp] if not ovt_utm.empty else ovt_utm
        segs_utm[f"poi_osm_{grp}_60m"] = _count_within_distance(segs_utm, sub_osm, 60.0)
        segs_utm[f"poi_ovt_{grp}_60m"] = _count_within_distance(segs_utm, sub_ovt, 60.0)

    # Junction counts within 50 m by class.
    junc_utm = road_layers["junctions"].to_crs(utm_crs) if not road_layers["junctions"].empty else road_layers["junctions"]
    for cls in ("major", "minor", "track", "service"):
        sub_j = junc_utm[junc_utm["junction_class"] == cls] if not junc_utm.empty else junc_utm
        segs_utm[f"junctions_{cls}_50m"] = _count_within_distance(segs_utm, sub_j, 50.0)

    # Mitigation booleans within 50 m.
    for col, key in (
        ("has_crossing_50m", "crossings"),
        ("has_calming_50m", "calming"),
        ("has_footpath_50m", "footpaths"),
        ("has_service_road_50m", "service_roads"),
    ):
        layer = road_layers[key]
        layer_utm = layer.to_crs(utm_crs) if not layer.empty else layer
        segs_utm[col] = _count_within_distance(segs_utm, layer_utm, 50.0) > 0

    # Nearest place name, type, and distance in meters.
    if not places.empty:
        places_utm = places.to_crs(utm_crs)
        nearest = gpd.sjoin_nearest(
            segs_utm[["segment_id", "geometry"]],
            places_utm[["name", "place_type", "geometry"]],
            how="left",
            distance_col="nearest_place_dist_m",
        )
        nearest = (
            nearest.sort_values(["segment_id", "nearest_place_dist_m"], kind="mergesort")
            .drop_duplicates(subset=["segment_id"], keep="first")
            .set_index("segment_id")
        )
        segs_utm["nearest_place_name"] = segs_utm["segment_id"].map(nearest["name"])
        segs_utm["nearest_place_type"] = segs_utm["segment_id"].map(nearest["place_type"])
        segs_utm["nearest_place_dist_m"] = segs_utm["segment_id"].map(
            nearest["nearest_place_dist_m"]
        ).round(1)
    else:
        segs_utm["nearest_place_name"] = None
        segs_utm["nearest_place_type"] = None
        segs_utm["nearest_place_dist_m"] = np.nan

    return segs_utm


def run_step3_checks_and_report(
    diag_utm: gpd.GeoDataFrame,
    buildings: gpd.GeoDataFrame,
    pois_osm: gpd.GeoDataFrame,
    pois_ovt: gpd.GeoDataFrame,
    road_layers: dict[str, gpd.GeoDataFrame],
    places: gpd.GeoDataFrame,
    bldg_stats: dict[str, Any],
    osm_poi_stats: dict[str, Any],
    ovt_poi_stats: dict[str, Any],
    road_stats: dict[str, Any],
    utm_crs: Any,
    map_note: str | None = None,
) -> dict[str, Any]:
    """Compute all Step 3 quality checks and write outputs/step3_report.txt (Task 8 & 10)."""
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    ref_gdf, _ = _load_reference_line_and_utm()
    ref_line_utm = unary_union(ref_gdf.to_crs(utm_crs).geometry.tolist())
    corridor_km = float(ref_line_utm.length) / 1000.0

    # 1. Tile stats.
    total_tiles = bldg_stats["total_tiles"]
    failed_bldg = bldg_stats["failed_tiles"]
    failed_osm_poi = osm_poi_stats["failed_tiles"]
    failed_graph = road_stats["graph_failed_tiles"]
    failed_cc = road_stats["cc_failed_tiles"]
    max_failed_pct = max(
        100.0 * failed_bldg / max(total_tiles, 1),
        100.0 * failed_osm_poi / max(total_tiles, 1),
        100.0 * failed_graph / max(total_tiles, 1),
        100.0 * failed_cc / max(total_tiles, 1),
    )

    # 2. Buildings within 60 m of reference line.
    if not buildings.empty:
        bldg_centroids_utm = buildings.to_crs(utm_crs).geometry.centroid
        bldg_within_60m = int((bldg_centroids_utm.distance(ref_line_utm) <= 60.0).sum())
    else:
        bldg_within_60m = 0

    # 3 & 4. Segments with buildings_30m >= 1 and distribution.
    b30 = diag_utm["buildings_30m"]
    pct_segs_with_b30 = round(100.0 * float((b30 >= 1).sum()) / max(len(diag_utm), 1), 2)
    b30_min = int(b30.min())
    b30_med = float(b30.median())
    b30_p90 = float(b30.quantile(0.90))
    b30_max = int(b30.max())

    # 5. POI counts side by side.
    poi_table: list[tuple[str, int, int, str]] = []
    nonzero_groups = 0
    for grp in POI_GROUPS:
        c_osm = int((pois_osm["poi_group"] == grp).sum()) if not pois_osm.empty else 0
        c_ovt = int((pois_ovt["poi_group"] == grp).sum()) if not pois_ovt.empty else 0
        if c_osm + c_ovt > 0:
            nonzero_groups += 1
        leader = "OSM" if c_osm > c_ovt else ("Overture" if c_ovt > c_osm else "Tie")
        poi_table.append((grp, c_osm, c_ovt, leader))

    # 6. Junction counts and density per 10 km.
    junc_gdf = road_layers["junctions"]
    junc_counts = junc_gdf["junction_class"].value_counts() if not junc_gdf.empty else pd.Series(dtype=int)
    total_junctions = len(junc_gdf)
    junc_per_10km = round(10.0 * total_junctions / max(corridor_km, 0.001), 2)

    # 7. Mitigation counts and segment coverage within 50 m.
    mitigation_summary: list[tuple[str, int, float]] = []
    for label, layer_key, flag_col in (
        ("Crossings", "crossings", "has_crossing_50m"),
        ("Traffic calming nodes", "calming", "has_calming_50m"),
        ("Footpath edges", "footpaths", "has_footpath_50m"),
        ("Service road edges", "service_roads", "has_service_road_50m"),
    ):
        layer = road_layers[layer_key]
        if not layer.empty:
            within_50 = int((layer.to_crs(utm_crs).geometry.distance(ref_line_utm) <= 50.0).sum())
        else:
            within_50 = 0
        seg_pct = round(100.0 * float(diag_utm[flag_col].sum()) / max(len(diag_utm), 1), 2)
        mitigation_summary.append((label, within_50, seg_pct))

    # 8. Sanity test: top 10 segments by buildings_30m.
    top10 = diag_utm.sort_values("buildings_30m", ascending=False).head(10)
    within_3km_count = int((top10["nearest_place_dist_m"].fillna(1e9) <= 3000.0).sum())

    # 9. Warning check: median buildings_30m near city/town (<= 1 km) vs far (> 5 km).
    urban_places = places[places["place_type"].isin(["city", "town"])] if not places.empty else places
    warn_line: str | None = None
    if not urban_places.empty:
        urban_geom = unary_union(urban_places.to_crs(utm_crs).geometry.tolist())
        dist_urban = diag_utm.geometry.distance(urban_geom)
        near_urban = diag_utm.loc[dist_urban <= 1000.0, "buildings_30m"]
        far_urban = diag_utm.loc[dist_urban > 5000.0, "buildings_30m"]
        near_med = float(near_urban.median()) if len(near_urban) else 0.0
        far_med = float(far_urban.median()) if len(far_urban) else 0.0
        if far_med > 0:
            urban_ratio = near_med / far_med
            ratio_text = f"{urban_ratio:.2f}"
            if urban_ratio < 1.5:
                warn_line = (
                    f"WARN: Median buildings_30m near city/town ({near_med:.1f}) vs >5 km away "
                    f"({far_med:.1f}) gives ratio {urban_ratio:.2f} < 1.5."
                )
        else:
            ratio_text = "inf (far median = 0)" if near_med > 0 else "0.0 (both medians = 0)"
            if near_med <= 0:
                warn_line = "WARN: Median buildings_30m near city/town is 0.0 (ratio < 1.5)."
    else:
        near_med, far_med, ratio_text = 0.0, 0.0, "N/A (no city/town nodes found)"
        warn_line = "WARN: No OSM city or town nodes found in area to compute urban-vs-rural ratio."

    # 10. Verdict.
    fail_reasons: list[str] = []
    if max_failed_pct >= 5.0:
        fail_reasons.append(f"Tile failures reached {max_failed_pct:.1f}% (expected < 5%).")
    if bldg_within_60m < 1000:
        fail_reasons.append(
            f"Only {bldg_within_60m} buildings within 60 m of the reference line (expected >= 1,000)."
        )
    if not (10.0 <= pct_segs_with_b30 <= 98.0):
        fail_reasons.append(
            f"{pct_segs_with_b30}% of segments have >= 1 building within 30 m (expected 10% to 98%)."
        )
    if nonzero_groups < 3:
        fail_reasons.append(f"Only {nonzero_groups} poi_group values are non-zero (expected >= 3).")
    if total_junctions < 20:
        fail_reasons.append(f"Only {total_junctions} junctions found (expected >= 20).")
    if within_3km_count < 8:
        fail_reasons.append(
            f"Only {within_3km_count}/10 highest-building segments are within 3 km of a named place (expected >= 8)."
        )

    verdict = "PASS" if not fail_reasons else "FAIL"

    # Build plain-English report.
    lines: list[str] = [
        "ForeSight Roads — Step 3 Roadside Data Report (NH-16 Odisha)",
        "=" * 64,
        f"Overall Verdict: {verdict}",
    ]
    if fail_reasons:
        lines.append("Failure reasons:")
        for r in fail_reasons:
            lines.append(f"  - {r}")
    if warn_line:
        lines.append(warn_line)
    if ovt_poi_stats.get("note"):
        lines.append(f"Note (Overture Places): {ovt_poi_stats['note']}")
    if map_note:
        lines.append(f"Note (Map size): {map_note}")

    lines.extend(
        [
            "",
            "1. Download Tiles Summary",
            f"  - Total tiles intersecting 300 m buffer: {total_tiles}",
            f"  - Failed tiles (Buildings / OSM POIs / Road graph / Crossings): "
            f"{failed_bldg} / {failed_osm_poi} / {failed_graph} / {failed_cc}",
            "",
            "2. Buildings (Overture Maps)",
            f"  - Release used: {bldg_stats['release']}",
            f"  - Total unique buildings inside 300 m buffer: {bldg_stats['total_buildings']:,}",
            f"  - Buildings within 60 m of reference line:     {bldg_within_60m:,}",
            "  - Share by source dataset:",
        ]
    )
    for src, pct in bldg_stats["source_share_pct"].items():
        cnt = bldg_stats["source_counts"][src]
        lines.append(f"    * {src}: {cnt:,} ({pct}%)")

    lines.extend(
        [
            "",
            "3. Segment Building Exposure (buildings_30m)",
            f"  - Segments with >= 1 building within 30 m: {pct_segs_with_b30}%",
            f"  - Distribution (min / median / 90th pct / max): "
            f"{b30_min} / {b30_med:.1f} / {b30_p90:.1f} / {b30_max}",
            "  - IMPORTANT NOTE: NH-16 is a divided highway and the Step 2 reference line "
            "follows only one carriageway, so buildings on the far side of the highway are "
            "20 to 40 m further away. Step 5 will handle both carriageways properly.",
            "",
            "4. Points of Interest (POI) Counts by Group (OSM vs Overture)",
            f"  {'POI Group':<14} {'OSM':>8} {'Overture':>10} {'More Data':>12}",
            "  " + "-" * 48,
        ]
    )
    for grp, c_osm, c_ovt, leader in poi_table:
        lines.append(f"  {grp:<14} {c_osm:>8,} {c_ovt:>10,} {leader:>12}")

    lines.extend(
        [
            "",
            "5. Junctions Along NH-16 (merged within 25 m)",
            f"  - Total junctions: {total_junctions} ({junc_per_10km} junctions per 10 km)",
        ]
    )
    for cls in ("major", "minor", "track", "service"):
        lines.append(f"    * {cls:<8}: {int(junc_counts.get(cls, 0))}")

    lines.extend(
        [
            "",
            "6. Mitigation Features Within 50 m of Reference Line",
            "  (Note: A low count in OSM can mean 'not mapped yet' rather than 'does not exist on the ground'.)",
        ]
    )
    for label, feat_cnt, seg_pct in mitigation_summary:
        lines.append(f"  - {label:<24}: {feat_cnt:>4} features within 50 m ({seg_pct}% of segments)")

    lines.extend(
        [
            "",
            "7. Sanity Test — Top 10 Segments by buildings_30m",
            f"  - Segments within 3 km of a named place: {within_3km_count} / 10",
        ]
    )
    for _, srow in top10.iterrows():
        pname = srow["nearest_place_name"] or "Unknown"
        ptype = srow["nearest_place_type"] or "-"
        pdist = srow["nearest_place_dist_m"]
        dist_str = f"{pdist:.0f} m" if pd.notna(pdist) else "N/A"
        lines.append(
            f"    * Seg {srow['segment_id']} (km {srow['dist_start_m']/1000:.1f}): "
            f"{int(srow['buildings_30m'])} buildings_30m | nearest: {pname} ({ptype}, {dist_str})"
        )

    lines.extend(
        [
            "",
            "8. Urban vs Rural Warning Check",
            f"  - Median buildings_30m within 1 km of city/town: {near_med:.1f}",
            f"  - Median buildings_30m > 5 km from city/town:    {far_med:.1f}",
            f"  - Ratio: {ratio_text}",
            "",
            "9. OSM POI Tag Mapping Table",
        ]
    )
    for rule_desc, grp in OSM_MAPPING_TABLE:
        lines.append(f"  - {rule_desc} -> {grp}")

    unmapped_ovt = ovt_poi_stats.get("unmapped_categories", [])
    lines.append("")
    lines.append(f"10. Unmapped Overture Categories ({len(unmapped_ovt)} -> assigned other_civic)")
    if unmapped_ovt:
        lines.append("  " + ", ".join(unmapped_ovt))
    else:
        lines.append("  (None)")

    lines.extend(
        [
            "",
            "11. Assumptions Made",
            "  - All metric distances and buffers were computed in EPSG:32645 (UTM Zone 45N), matching Step 2.",
            "  - Building polygons were represented by their centroids when counting buildings within 30 m / 60 m.",
            "  - Bidirectional OSM graph edges were deduplicated by node-pair before counting footpaths and service roads.",
            "  - Junction nodes within 25 m of each other were merged to combine opposite-carriageway intersections into one junction.",
            "  - Footpaths with bridge, tunnel, or non-zero layer tags were flagged as grade_separated=True.",
        ]
    )

    report_path = OUTPUTS_DIR / "step3_report.txt"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved plain-English report to {report_path}.")

    return {
        "verdict": verdict,
        "fail_reasons": fail_reasons,
        "warn_line": warn_line,
        "total_buildings": bldg_stats["total_buildings"],
        "bldg_within_60m": bldg_within_60m,
        "pct_segs_with_b30": pct_segs_with_b30,
        "total_junctions": total_junctions,
        "junc_per_10km": junc_per_10km,
        "mitigation_summary": mitigation_summary,
    }


def make_step3_check_map(
    diag_utm: gpd.GeoDataFrame,
    buildings: gpd.GeoDataFrame,
    pois_osm: gpd.GeoDataFrame,
    pois_ovt: gpd.GeoDataFrame,
    road_layers: dict[str, gpd.GeoDataFrame],
    places: gpd.GeoDataFrame,
    utm_crs: Any,
) -> tuple[Path, str | None]:
    """Build outputs/step3_check_map.html and enforce the < 40 MB size limit (Task 9)."""
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    map_path = OUTPUTS_DIR / "step3_check_map.html"

    segs_wgs = diag_utm.to_crs("EPSG:4326")
    center_lat = float(segs_wgs["mid_lat"].mean())
    center_lon = float(segs_wgs["mid_lon"].mean())

    # Identify top segment for 3 km building polygon window.
    top_seg = diag_utm.sort_values("buildings_30m", ascending=False).iloc[0]
    top_window_utm = top_seg.geometry.buffer(3000.0)
    bldg_utm = buildings.to_crs(utm_crs)
    bldg_win = (
        bldg_utm[bldg_utm.geometry.intersects(top_window_utm)].to_crs("EPSG:4326")
        if not bldg_utm.empty
        else bldg_utm
    )

    def _build_map(compact_markers: bool = False) -> folium.Map:
        fmap = folium.Map(location=[center_lat, center_lon], zoom_start=10, tiles="OpenStreetMap")

        # 5 quantile-style classes for buildings_30m.
        vals = segs_wgs["buildings_30m"].values
        nonzero = vals[vals > 0]
        if len(nonzero) >= 4:
            q25, q50, q75 = np.quantile(nonzero, [0.25, 0.50, 0.75])
            bins = [0, max(1, int(q25)), max(2, int(q50)), max(3, int(q75))]
        else:
            bins = [0, 1, 3, 6]
        palette = ["#d9d9d9", "#fee08b", "#fdae61", "#f46d43", "#a50026"]

        def _seg_color(count: int) -> str:
            if count <= bins[0]:
                return palette[0]
            if count <= bins[1]:
                return palette[1]
            if count <= bins[2]:
                return palette[2]
            if count <= bins[3]:
                return palette[3]
            return palette[4]

        seg_layer = folium.FeatureGroup(name="NH-16 segments (buildings within 30 m)")
        for _, row in segs_wgs.iterrows():
            coords = [(y, x) for x, y in row.geometry.coords]
            color = _seg_color(int(row["buildings_30m"]))
            popup = (
                f"<b>Seg {row['segment_id']}</b> (km {row['dist_start_m']/1000:.2f})<br>"
                f"Buildings 30m: <b>{int(row['buildings_30m'])}</b> | 60m: {int(row['buildings_60m'])}<br>"
                f"Junctions 50m (maj/min/trk/srv): "
                f"{int(row['junctions_major_50m'])}/{int(row['junctions_minor_50m'])}/"
                f"{int(row['junctions_track_50m'])}/{int(row['junctions_service_50m'])}<br>"
                f"Nearest place: {html.escape(str(row['nearest_place_name'] or 'Unknown'))}"
            )
            folium.PolyLine(
                locations=coords,
                color=color,
                weight=6,
                opacity=0.9,
                popup=folium.Popup(popup, max_width=280),
            ).add_to(seg_layer)
        seg_layer.add_to(fmap)

        # Building footprints only around the top buildings_30m segment (3 km window).
        if not bldg_win.empty:
            bldg_layer = folium.FeatureGroup(
                name=f"Building footprints (3 km around Seg {top_seg['segment_id']})",
                show=True,
            )
            folium.GeoJson(
                bldg_win[["source_dataset", "geometry"]].fillna({"source_dataset": "Unknown"}),
                style_function=lambda _: {
                    "fillColor": "#3182bd",
                    "color": "#08519c",
                    "weight": 1,
                    "fillOpacity": 0.45,
                },
            ).add_to(bldg_layer)
            bldg_layer.add_to(fmap)

        # POIs by group using clustered markers.
        poi_frames = []
        if not pois_osm.empty:
            p1 = pois_osm[["name", "poi_group", "original_tag", "geometry"]].copy()
            p1["src"] = "OSM"
            p1 = p1.rename(columns={"original_tag": "detail"})
            poi_frames.append(p1)
        if not pois_ovt.empty:
            p2 = pois_ovt[["primary_name", "poi_group", "primary_category", "geometry"]].copy()
            p2["src"] = "Overture"
            p2 = p2.rename(columns={"primary_name": "name", "primary_category": "detail"})
            poi_frames.append(p2)

        if poi_frames:
            all_pois = gpd.GeoDataFrame(pd.concat(poi_frames, ignore_index=True), geometry="geometry", crs="EPSG:4326")
            if compact_markers and len(all_pois) > 2500:
                all_pois = all_pois.iloc[:2500]
            for grp in POI_GROUPS:
                sub = all_pois[all_pois["poi_group"] == grp]
                if sub.empty:
                    continue
                fg = folium.FeatureGroup(name=f"POIs: {grp} ({len(sub)})", show=False)
                cluster = MarkerCluster().add_to(fg)
                for _, prow in sub.iterrows():
                    pt = prow.geometry
                    label = html.escape(str(prow["name"] or "(unnamed)"))
                    detail = html.escape(str(prow["detail"] or ""))
                    folium.Marker(
                        location=[pt.y, pt.x],
                        popup=f"<b>{label}</b><br>{prow['src']} ({grp})<br>{detail}",
                    ).add_to(cluster)
                fg.add_to(fmap)

        # Junctions.
        junc_gdf = road_layers["junctions"]
        if not junc_gdf.empty:
            j_layer = folium.FeatureGroup(name=f"Junctions ({len(junc_gdf)})", show=True)
            j_colors = {
                "major": "#d62728",
                "minor": "#ff7f0e",
                "track": "#7f7f7f",
                "service": "#7f7f7f",
            }
            for _, jrow in junc_gdf.iterrows():
                pt = jrow.geometry
                cls = jrow["junction_class"]
                col = j_colors.get(cls, "#7f7f7f")
                rname = html.escape(str(jrow["other_road_name"] or "Unnamed side road"))
                folium.CircleMarker(
                    location=[pt.y, pt.x],
                    radius=5 if cls == "major" else 4,
                    color=col,
                    fill=True,
                    fill_color=col,
                    fill_opacity=0.85,
                    popup=f"<b>Junction ({cls})</b><br>Side road: {rname}",
                ).add_to(j_layer)
            j_layer.add_to(fmap)

        # Crossings and calming nodes.
        for label, key, col in (
            ("Crossings", "crossings", "#2ca02c"),
            ("Traffic calming", "calming", "#9467bd"),
        ):
            gdf = road_layers[key]
            if not gdf.empty:
                fg = folium.FeatureGroup(name=f"{label} ({len(gdf)})", show=False)
                for _, crow in gdf.iterrows():
                    pt = crow.geometry
                    ftype = html.escape(str(crow["feature_type"] or label))
                    folium.CircleMarker(
                        location=[pt.y, pt.x],
                        radius=4,
                        color=col,
                        fill=True,
                        fill_color=col,
                        fill_opacity=0.85,
                        popup=f"<b>{label}</b>: {ftype}",
                    ).add_to(fg)
                fg.add_to(fmap)

        # Footpaths and service roads.
        for label, key, col in (
            ("Footpaths", "footpaths", "#17becf"),
            ("Service roads", "service_roads", "#8c564b"),
        ):
            gdf = road_layers[key]
            if not gdf.empty:
                fg = folium.FeatureGroup(name=f"{label} ({len(gdf)})", show=False)
                for _, lrow in gdf.iterrows():
                    geom = lrow.geometry
                    lines = [geom] if isinstance(geom, LineString) else list(geom.geoms)
                    for ln in lines:
                        coords = [(y, x) for x, y in ln.coords]
                        folium.PolyLine(
                            locations=coords,
                            color=col,
                            weight=3,
                            opacity=0.8,
                            popup=html.escape(str(lrow.get("name") or label)),
                        ).add_to(fg)
                fg.add_to(fmap)

        # Place names.
        if not places.empty:
            p_layer = folium.FeatureGroup(name=f"Place names ({len(places)})", show=False)
            p_cluster = MarkerCluster().add_to(p_layer)
            for _, prow in places.iterrows():
                pt = prow.geometry
                pname = html.escape(str(prow["name"]))
                ptype = html.escape(str(prow["place_type"] or ""))
                folium.Marker(
                    location=[pt.y, pt.x],
                    popup=f"<b>{pname}</b> ({ptype})",
                    icon=folium.Icon(color="cadetblue", icon="info-sign"),
                ).add_to(p_cluster)
            p_layer.add_to(fmap)

        legend_html = f"""
        <div style="position: fixed; bottom: 25px; left: 25px; z-index: 9999;
                    background: white; padding: 10px 14px; border: 1px solid #bbb;
                    border-radius: 6px; font-family: sans-serif; font-size: 12px;
                    box-shadow: 0 2px 6px rgba(0,0,0,0.2);">
          <b>Buildings within 30 m</b><br>
          <span style="color:{palette[0]};">&#9644;&#9644;</span> 0<br>
          <span style="color:{palette[1]};">&#9644;&#9644;</span> 1 – {bins[1]}<br>
          <span style="color:{palette[2]};">&#9644;&#9644;</span> {bins[1]+1} – {bins[2]}<br>
          <span style="color:{palette[3]};">&#9644;&#9644;</span> {bins[2]+1} – {bins[3]}<br>
          <span style="color:{palette[4]};">&#9644;&#9644;</span> &gt; {bins[3]}<br>
          <hr style="margin:4px 0;">
          <b>Junctions:</b>
          <span style="color:#d62728;">&#9679;</span> major
          <span style="color:#ff7f0e;">&#9679;</span> minor
          <span style="color:#7f7f7f;">&#9679;</span> track/srv
        </div>
        """
        fmap.get_root().html.add_child(folium.Element(legend_html))
        folium.LayerControl(collapsed=True).add_to(fmap)
        return fmap

    fmap = _build_map(compact_markers=False)
    fmap.save(str(map_path))
    size_mb = map_path.stat().st_size / (1024 * 1024)
    map_note: str | None = None
    if size_mb > 40.0:
        fmap = _build_map(compact_markers=True)
        fmap.save(str(map_path))
        new_mb = map_path.stat().st_size / (1024 * 1024)
        map_note = (
            f"Initial check map exceeded 40 MB ({size_mb:.1f} MB); "
            f"capped POI markers to 2,500 so saved map is {new_mb:.1f} MB."
        )
        size_mb = new_mb
    print(f"Saved Step 3 check map ({size_mb:.2f} MB) to {map_path}.")
    return map_path, map_note


def save_step3_outputs_and_sample(
    diag_utm: gpd.GeoDataFrame,
    buildings: gpd.GeoDataFrame,
    pois_osm: gpd.GeoDataFrame,
    pois_ovt: gpd.GeoDataFrame,
    road_layers: dict[str, gpd.GeoDataFrame],
    places: gpd.GeoDataFrame,
    utm_crs: Any,
) -> float:
    """Save outputs/step3_diagnostics.csv and a <5 MB offline sample slice (Task 10)."""
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)

    diag_csv_path = OUTPUTS_DIR / "step3_diagnostics.csv"
    diag_utm.drop(columns=["geometry"]).to_csv(diag_csv_path, index=False)
    print(f"Saved per-segment diagnostics ({len(diag_utm)} rows) to {diag_csv_path.name}.")

    sample_segs = gpd.read_file(SAMPLE_DIR / "nh16_sample_segments.geojson")
    sample_buf_utm = unary_union(sample_segs.to_crs(utm_crs).geometry.tolist()).buffer(300.0)
    sample_buf_wgs = (
        gpd.GeoSeries([sample_buf_utm], crs=utm_crs).to_crs("EPSG:4326").iloc[0]
    )

    sample_layers = {
        "nh16_sample_buildings.parquet": buildings,
        "nh16_sample_pois_osm.parquet": pois_osm,
        "nh16_sample_pois_overture.parquet": pois_ovt,
        "nh16_sample_junctions.parquet": road_layers["junctions"],
        "nh16_sample_crossings.parquet": road_layers["crossings"],
        "nh16_sample_calming.parquet": road_layers["calming"],
        "nh16_sample_footpaths.parquet": road_layers["footpaths"],
        "nh16_sample_service_roads.parquet": road_layers["service_roads"],
        "nh16_sample_places.parquet": places,
    }
    for fname, layer in sample_layers.items():
        if layer.empty:
            sliced = layer.copy()
        else:
            sliced = layer[layer.geometry.intersects(sample_buf_wgs)].copy()
        sliced.to_parquet(SAMPLE_DIR / fname, index=False)

    total_bytes = sum(p.stat().st_size for p in SAMPLE_DIR.iterdir() if p.is_file())
    total_mb = total_bytes / (1024 * 1024)
    print(f"Saved Step 3 offline sample layers to {SAMPLE_DIR} (total {total_mb:.2f} MB).")
    return round(total_mb, 3)
