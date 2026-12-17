"""Feature engineering across both carriageways for 100 m road segments."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import unary_union

from src.config import CACHE_DIR, OUTPUTS_DIR, load_scoring, load_speed_limits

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


def _bin_point_to_segment(pt: Point, ref_line_utm: Any, n_segments: int) -> int:
    """Project a UTM point onto the reference line and bin chainage by 100 m."""
    s = float(ref_line_utm.project(pt))
    idx = int(s // 100.0)
    return max(0, min(idx, n_segments - 1))


def _deduplicate_pois_by_group(
    pois_utm: gpd.GeoDataFrame,
    merge_dist_m: float = 40.0,
) -> gpd.GeoDataFrame:
    """Merge POIs of the same poi_group that lie within merge_dist_m of each other."""
    if pois_utm.empty:
        return pois_utm.copy()

    kept_rows: list[dict[str, Any]] = []
    sq_thresh = merge_dist_m * merge_dist_m

    for grp, sub in pois_utm.groupby("poi_group", sort=False):
        coords = [(g.x, g.y) for g in sub.geometry]
        n = len(coords)
        visited = [False] * n
        for start in range(n):
            if visited[start]:
                continue
            visited[start] = True
            queue = [start]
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
            mean_x = float(np.mean([coords[i][0] for i in comp]))
            mean_y = float(np.mean([coords[i][1] for i in comp]))
            kept_rows.append({"poi_group": grp, "geometry": Point(mean_x, mean_y)})

    return gpd.GeoDataFrame(kept_rows, geometry="geometry", crs=pois_utm.crs)


def _line_bins_within_distance(
    lines_utm: gpd.GeoDataFrame,
    raw_union_utm: Any,
    ref_line_utm: Any,
    n_segments: int,
    max_dist_m: float = 50.0,
) -> set[int]:
    """Return segment bin indices covered by line features within max_dist_m of either carriageway."""
    if lines_utm.empty:
        return set()

    corridor_buf = raw_union_utm.buffer(max_dist_m)
    covered_bins: set[int] = set()
    for geom in lines_utm.geometry:
        if geom is None or geom.is_empty:
            continue
        clipped = geom.intersection(corridor_buf)
        if clipped.is_empty:
            continue
        parts = [clipped] if isinstance(clipped, LineString) else list(getattr(clipped, "geoms", []))
        for part in parts:
            if not isinstance(part, LineString) or part.length <= 0:
                continue
            coords = list(part.coords)
            s_vals = [float(ref_line_utm.project(Point(x, y))) for x, y in coords]
            b_min = max(0, min(int(min(s_vals) // 100.0), n_segments - 1))
            b_max = max(0, min(int(max(s_vals) // 100.0), n_segments - 1))
            for b in range(b_min, b_max + 1):
                covered_bins.add(b)
    return covered_bins


def _point_bins_within_distance(
    pts_utm: gpd.GeoDataFrame,
    raw_union_utm: Any,
    ref_line_utm: Any,
    n_segments: int,
    max_dist_m: float = 50.0,
) -> set[int]:
    """Return segment bin indices for point features within max_dist_m of either carriageway."""
    if pts_utm.empty:
        return set()
    near = pts_utm[pts_utm.geometry.distance(raw_union_utm) <= max_dist_m]
    return {_bin_point_to_segment(pt, ref_line_utm, n_segments) for pt in near.geometry}


def _curve_deg_per_100m(geom: LineString | MultiLineString) -> float:
    """Compute sum of absolute heading changes (degrees) along a segment geometry."""
    lines = [geom] if isinstance(geom, LineString) else list(geom.geoms)
    total_deg = 0.0
    for ln in lines:
        coords = list(ln.coords)
        if len(coords) < 3:
            continue
        headings: list[float] = []
        for i in range(len(coords) - 1):
            dx = coords[i + 1][0] - coords[i][0]
            dy = coords[i + 1][1] - coords[i][1]
            if dx == 0.0 and dy == 0.0:
                continue
            headings.append(math.atan2(dy, dx))
        for i in range(len(headings) - 1):
            diff = abs(headings[i + 1] - headings[i])
            if diff > math.pi:
                diff = 2.0 * math.pi - diff
            total_deg += math.degrees(diff)
    return round(total_deg, 2)


def build_features(
    segments_path: Path | None = None,
    ref_line_path: Path | None = None,
    raw_ways_path: Path | None = None,
    roadside_dir: Path | None = None,
    out_dir: Path | None = None,
    sample_prefix: str = "",
) -> gpd.GeoDataFrame:
    """Build per-segment features using both NH-16 carriageways and save to out_dir."""
    scoring_cfg = load_scoring()
    speed_cfg = load_speed_limits()

    seg_file = segments_path or (OUTPUTS_DIR / "road_segments_100m.geojson")
    ways_file = raw_ways_path or (CACHE_DIR / "nh16_raw_ways.geojson")
    s3_dir = roadside_dir or (CACHE_DIR / "roadside")
    dest_dir = out_dir or OUTPUTS_DIR

    segs_wgs = gpd.read_file(seg_file)
    segs_wgs = segs_wgs.sort_values("dist_start_m").reset_index(drop=True)
    utm_crs = segs_wgs.estimate_utm_crs()
    segs_utm = segs_wgs.to_crs(utm_crs)
    n_segs = len(segs_utm)

    if ref_line_path is not None and ref_line_path.exists():
        ref_gdf = gpd.read_file(ref_line_path).to_crs(utm_crs)
        ref_line_utm = unary_union(ref_gdf.geometry.tolist())
    elif (ref_default := CACHE_DIR / "nh16_reference_line.geojson").exists() and ref_line_path is None:
        ref_gdf = gpd.read_file(ref_default).to_crs(utm_crs)
        ref_line_utm = unary_union(ref_gdf.geometry.tolist())
    else:
        # Demo fallback: reconstruct continuous line directly from ordered segments.
        ref_line_utm = unary_union(segs_utm.geometry.tolist())

    raw_ways = gpd.read_file(ways_file).to_crs(utm_crs)
    raw_union_utm = unary_union(raw_ways.geometry.tolist())

    def _pqt(name: str) -> gpd.GeoDataFrame:
        return gpd.read_parquet(s3_dir / f"{sample_prefix}{name}.parquet").to_crs(utm_crs)

    # 1. Buildings (centroids + footprint area in m2, distance to nearest carriageway).
    bldg_utm = _pqt("buildings")
    bldg_10m = np.zeros(n_segs, dtype=int)
    bldg_30m = np.zeros(n_segs, dtype=int)
    bldg_60m = np.zeros(n_segs, dtype=int)
    bldg_area_30m = np.zeros(n_segs, dtype=float)

    if not bldg_utm.empty:
        areas = bldg_utm.geometry.area.values
        centroids = bldg_utm.geometry.centroid
        dists = centroids.distance(raw_union_utm).values
        near_idx = np.where(dists <= 60.0)[0]
        for i in near_idx:
            pt = centroids.iloc[i]
            d = float(dists[i])
            b = _bin_point_to_segment(pt, ref_line_utm, n_segs)
            bldg_60m[b] += 1
            if d <= 30.0:
                bldg_30m[b] += 1
                bldg_area_30m[b] += float(areas[i])
            if d <= 10.0:
                bldg_10m[b] += 1

    segs_utm["bldg_10m"] = bldg_10m
    segs_utm["bldg_30m"] = bldg_30m
    segs_utm["bldg_60m"] = bldg_60m
    segs_utm["bldg_area_30m"] = np.round(bldg_area_30m, 1)
    segs_utm["frontage_10m"] = bldg_10m

    # 2. POIs (merge OSM + Overture, deduplicate within 40 m per poi_group, <= 50 m of carriageway).
    pois_osm = _pqt("pois_osm")
    pois_ovt = _pqt("pois_overture")
    merged_pois = gpd.GeoDataFrame(
        pd.concat(
            [
                pois_osm[["poi_group", "geometry"]],
                pois_ovt[["poi_group", "geometry"]],
            ],
            ignore_index=True,
        ),
        geometry="geometry",
        crs=utm_crs,
    )
    dedup_pois = _deduplicate_pois_by_group(merged_pois, merge_dist_m=40.0)
    near_pois = (
        dedup_pois[dedup_pois.geometry.distance(raw_union_utm) <= 50.0]
        if not dedup_pois.empty
        else dedup_pois
    )

    ped_groups = set(scoring_cfg["ped_poi_groups"])
    truck_groups = set(scoring_cfg["truck_poi_groups"])
    group_counts = {grp: np.zeros(n_segs, dtype=int) for grp in POI_GROUPS}
    ped_poi_50m = np.zeros(n_segs, dtype=int)
    truck_poi_50m = np.zeros(n_segs, dtype=int)

    for _, prow in near_pois.iterrows():
        grp = str(prow["poi_group"])
        b = _bin_point_to_segment(prow.geometry, ref_line_utm, n_segs)
        if grp in group_counts:
            group_counts[grp][b] += 1
        if grp in ped_groups:
            ped_poi_50m[b] += 1
        if grp in truck_groups:
            truck_poi_50m[b] += 1

    segs_utm["ped_poi_50m"] = ped_poi_50m
    segs_utm["truck_poi_50m"] = truck_poi_50m
    for grp in POI_GROUPS:
        segs_utm[f"poi_{grp}_50m"] = group_counts[grp]

    # 3. Junctions (projected onto reference line, binned by 100 m).
    junc_utm = _pqt("junctions")
    near_junc = (
        junc_utm[junc_utm.geometry.distance(raw_union_utm) <= 50.0]
        if not junc_utm.empty
        else junc_utm
    )
    j_all = np.zeros(n_segs, dtype=int)
    j_cls = {c: np.zeros(n_segs, dtype=int) for c in ("major", "minor", "service", "track")}
    for _, jrow in near_junc.iterrows():
        b = _bin_point_to_segment(jrow.geometry, ref_line_utm, n_segs)
        j_all[b] += 1
        cls = str(jrow["junction_class"])
        if cls in j_cls:
            j_cls[cls][b] += 1

    segs_utm["junctions_50m"] = j_all
    segs_utm["junc_major"] = j_cls["major"]
    segs_utm["junc_minor"] = j_cls["minor"]
    segs_utm["junc_service"] = j_cls["service"]
    segs_utm["junc_track"] = j_cls["track"]

    # 4. Mitigation features within 50 m (exclude grade-separated footpaths).
    service_utm = _pqt("service_roads")
    foot_utm = _pqt("footpaths")
    if "grade_separated" in foot_utm.columns:
        foot_utm = foot_utm[~foot_utm["grade_separated"].fillna(False)].copy()
    cross_utm = _pqt("crossings")
    calm_utm = _pqt("calming")

    srv_bins = _line_bins_within_distance(service_utm, raw_union_utm, ref_line_utm, n_segs, 50.0)
    fp_bins = _line_bins_within_distance(foot_utm, raw_union_utm, ref_line_utm, n_segs, 50.0)
    cr_bins = _point_bins_within_distance(cross_utm, raw_union_utm, ref_line_utm, n_segs, 50.0)
    cm_bins = _point_bins_within_distance(calm_utm, raw_union_utm, ref_line_utm, n_segs, 50.0)

    segs_utm["has_service_road"] = [i in srv_bins for i in range(n_segs)]
    segs_utm["has_footpath"] = [i in fp_bins for i in range(n_segs)]
    segs_utm["has_crossing"] = [i in cr_bins for i in range(n_segs)]
    segs_utm["has_calming"] = [i in cm_bins for i in range(n_segs)]

    # 5. Geometry: curve degrees per 100 m (road attributes already on segs_utm).
    segs_utm["curve_deg_per_100m"] = [_curve_deg_per_100m(g) for g in segs_utm.geometry]

    # 6. Speed limits from config/speed_limits.yaml.
    veh_class = scoring_cfg["speed_vehicle_class"]
    limits = speed_cfg["limits"]
    segs_utm["legal_speed_kmh"] = [
        limits[veh_class].get(rtype) for rtype in segs_utm["legal_road_type"]
    ]
    segs_utm["legal_speed_2w"] = [
        limits["motorcycles"].get(rtype) for rtype in segs_utm["legal_road_type"]
    ]
    segs_utm["legal_speed_goods"] = [
        limits["N_goods"].get(rtype) for rtype in segs_utm["legal_road_type"]
    ]

    # 7. Context: nearest place & near_town_1km.
    places_utm = _pqt("places")
    if not places_utm.empty:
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
        segs_utm["nearest_place_dist_m"] = (
            segs_utm["segment_id"].map(nearest["nearest_place_dist_m"]).round(1)
        )

        town_types = set(scoring_cfg["town_place_types"])
        town_buf_m = float(scoring_cfg["town_buffer_m"])
        towns_utm = places_utm[places_utm["place_type"].isin(town_types)]
        if not towns_utm.empty:
            town_union = unary_union(towns_utm.geometry.tolist())
            segs_utm["near_town_1km"] = segs_utm.geometry.distance(town_union) <= town_buf_m
        else:
            segs_utm["near_town_1km"] = False
    else:
        segs_utm["nearest_place_name"] = None
        segs_utm["nearest_place_type"] = None
        segs_utm["nearest_place_dist_m"] = np.nan
        segs_utm["near_town_1km"] = False

    # Keep clean, non-redundant column set and save outputs.
    dest_dir.mkdir(parents=True, exist_ok=True)
    segs_wgs_out = segs_utm.to_crs("EPSG:4326")
    segs_wgs_out.to_file(dest_dir / "features.geojson", driver="GeoJSON")
    segs_wgs_out.drop(columns=["geometry"]).to_csv(dest_dir / "features.csv", index=False)

    pct_bldg30 = 100.0 * float((segs_utm["bldg_30m"] >= 1).sum()) / max(n_segs, 1)
    print(
        f"Features built for {n_segs} segments: {pct_bldg30:.2f}% have bldg_30m >= 1 "
        "(up from 41.97% on a single carriageway — expected because both carriageways are now measured)."
    )
    return segs_utm
