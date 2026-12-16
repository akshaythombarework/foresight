"""OpenStreetMap road download, reference line building, segmentation, and reporting."""

from __future__ import annotations

import html
import re
from typing import Any

import folium
import geopandas as gpd
import osmnx as ox
import pandas as pd
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import linemerge, substring, unary_union

from src.config import CACHE_DIR, OUTPUTS_DIR, SAMPLE_DIR, load_corridors, load_speed_limits
from src.overpass import call_with_overpass_fallback, configure_overpass

TARGET_HIGHWAY_TYPES = ["trunk", "trunk_link", "primary", "secondary"]
KEEP_TAG_COLUMNS = [
    "ref",
    "name",
    "highway",
    "oneway",
    "lanes",
    "maxspeed",
    "surface",
    "lit",
    "divider",
    "bridge",
    "tunnel",
]
SEGMENT_ATTR_COLUMNS = [
    "highway",
    "oneway",
    "lanes",
    "maxspeed",
    "surface",
    "lit",
    "divider",
    "bridge",
    "tunnel",
]
COMPLETENESS_COLUMNS = ["lanes", "maxspeed", "surface", "lit", "divider"]
NH16_PATTERN = re.compile(r"(?<![A-Z0-9])NH\s*-?\s*16(?![0-9])", re.IGNORECASE)


def _clean_tag_value(value: Any) -> str | None:
    """Convert list/scalar OSM tag values into clean strings or None."""
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        items = [str(v).strip() for v in value if v is not None and str(v).strip()]
        return "; ".join(items) if items else None
    if pd.isna(value):
        return None
    text = str(value).strip()
    return text if text else None


def _matches_ref(ref_value: Any, target_ref: str) -> bool:
    """Check whether an OSM ref tag contains the target highway ref (e.g. NH 16)."""
    cleaned = _clean_tag_value(ref_value)
    if not cleaned:
        return False
    if target_ref.upper().replace(" ", "") == "NH16":
        return bool(NH16_PATTERN.search(cleaned))
    tokens = [tok.strip().lower() for tok in re.split(r"[;,/]", cleaned)]
    return target_ref.strip().lower() in tokens


def _download_bbox_tiled(
    bbox: tuple[float, float, float, float],
    tags: dict[str, list[str]],
) -> gpd.GeoDataFrame:
    """Download OSM features for bbox, splitting into 2x2 tiles on timeout."""
    try:
        return call_with_overpass_fallback(ox.features_from_bbox, bbox=bbox, tags=tags)
    except Exception as first_exc:
        print(
            f"Single Overpass download failed ({first_exc}); retrying in 2x2 tiles..."
        )
        west, south, east, north = bbox
        mid_x = (west + east) / 2.0
        mid_y = (south + north) / 2.0
        tiles = [
            (west, south, mid_x, mid_y),
            (mid_x, south, east, mid_y),
            (west, mid_y, mid_x, north),
            (mid_x, mid_y, east, north),
        ]
        frames: list[gpd.GeoDataFrame] = []
        for idx, tile in enumerate(tiles, start=1):
            print(f"  Downloading tile {idx}/4...")
            gdf_tile = call_with_overpass_fallback(
                ox.features_from_bbox, bbox=tile, tags=tags
            )
            if not gdf_tile.empty:
                frames.append(gdf_tile)
        if not frames:
            return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
        combined = gpd.GeoDataFrame(
            pd.concat(frames, ignore_index=False),
            crs=frames[0].crs or "EPSG:4326",
        )
        combined = combined[~combined.index.duplicated(keep="first")]
        return combined


def _prepare_way_columns(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Keep LineString geometries and standard OSM tag columns."""
    out = gdf.copy()
    if "osmid" not in out.columns:
        out = out.reset_index()
        if "id" in out.columns:
            out = out.rename(columns={"id": "osmid"})

    out = out[out.geometry.notna() & ~out.geometry.is_empty].copy()
    out = out[out.geometry.geom_type.isin(["LineString", "MultiLineString"])].copy()
    if out.empty:
        return gpd.GeoDataFrame(
            columns=["osmid", *KEEP_TAG_COLUMNS, "geometry"],
            geometry="geometry",
            crs="EPSG:4326",
        )
    out = out.explode(index_parts=False).reset_index(drop=True)

    keep_cols = ["osmid"] if "osmid" in out.columns else []
    for col in KEEP_TAG_COLUMNS:
        if col in out.columns:
            out[col] = out[col].apply(_clean_tag_value)
            keep_cols.append(col)

    out = out[[*keep_cols, "geometry"]].copy()
    return gpd.GeoDataFrame(out, geometry="geometry", crs=gdf.crs or "EPSG:4326")


def fetch_corridor_ways(
    corridor_name: str,
    use_cache: bool = True,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, bool]:
    """Fetch OSM ways for a named corridor, separating main ways and _link ways.

    Returns (main_ways_gdf, link_ways_gdf, loaded_from_cache).
    """
    raw_cache_path = CACHE_DIR / "nh16_raw_ways.geojson"
    link_cache_path = CACHE_DIR / "nh16_link_ways.geojson"

    if use_cache and raw_cache_path.exists() and link_cache_path.exists():
        print(f"Reusing cached NH-16 ways from {raw_cache_path.name}.")
        main_gdf = gpd.read_file(raw_cache_path)
        link_gdf = gpd.read_file(link_cache_path)
        return main_gdf, link_gdf, True

    corridors = load_corridors().get("corridors", {})
    if corridor_name not in corridors:
        raise KeyError(f"Corridor '{corridor_name}' not found in config/corridors.yaml.")

    cfg = corridors[corridor_name]
    bbox = tuple(cfg["bbox"])
    target_ref = cfg.get("osm_ref") or "NH 16"

    endpoint = configure_overpass()
    print(f"Configured Overpass endpoint: {endpoint}")
    print(f"Downloading OSM highway ways inside bbox {bbox}...")

    all_features = _download_bbox_tiled(
        bbox=bbox,
        tags={"highway": TARGET_HIGHWAY_TYPES},
    )
    all_ways = _prepare_way_columns(all_features)

    if "ref" not in all_ways.columns or all_ways.empty:
        raise RuntimeError(
            "No highway ways with a 'ref' tag were returned inside the bounding box."
        )

    matched = all_ways[all_ways["ref"].apply(lambda v: _matches_ref(v, target_ref))].copy()
    if matched.empty:
        distinct_refs = sorted(
            {val for val in all_ways["ref"].dropna().tolist() if val}
        )
        print(f"Distinct ref values found in area ({len(distinct_refs)}):")
        for ref_val in distinct_refs:
            print(f"  - {ref_val}")
        raise RuntimeError(f"No ways matched ref='{target_ref}' in the bounding box.")

    is_link = matched["highway"].fillna("").str.endswith("_link")
    main_ways = matched[~is_link].reset_index(drop=True)
    link_ways = matched[is_link].reset_index(drop=True)

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    main_ways.to_file(raw_cache_path, driver="GeoJSON")
    link_ways.to_file(link_cache_path, driver="GeoJSON")
    print(
        f"Saved {len(main_ways)} main ways to {raw_cache_path.name} "
        f"and {len(link_ways)} link ways to {link_cache_path.name}."
    )
    return main_ways, link_ways, False


def _extract_linestrings(geom: LineString | MultiLineString) -> list[LineString]:
    """Return a list of LineStrings sorted longest-first from a merged geometry."""
    if geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom]
    if isinstance(geom, MultiLineString):
        return sorted(list(geom.geoms), key=lambda g: g.length, reverse=True)
    parts: list[LineString] = []
    for sub in getattr(geom, "geoms", []):
        if isinstance(sub, LineString):
            parts.append(sub)
        elif isinstance(sub, MultiLineString):
            parts.extend(sub.geoms)
    return sorted(parts, key=lambda g: g.length, reverse=True)


def _orient_line(line: LineString, start_pt: Point, end_pt: Point) -> LineString:
    """Orient a LineString so it runs from start_pt toward end_pt."""
    d_start = line.project(start_pt)
    d_end = line.project(end_pt)
    if d_start <= d_end:
        return line
    return LineString(list(line.coords)[::-1])


def _trim_line(line: LineString, start_pt: Point, end_pt: Point) -> LineString:
    """Trim a LineString between the projections of start_pt and end_pt, oriented start->end."""
    d_start = line.project(start_pt)
    d_end = line.project(end_pt)
    if d_start <= d_end:
        return substring(line, d_start, d_end)
    trimmed = substring(line, d_end, d_start)
    return LineString(list(trimmed.coords)[::-1])


def _safe_linemerge(geoms: list[LineString]) -> list[LineString]:
    """Run unary_union + linemerge safely, even if unary_union yields a single LineString."""
    if not geoms:
        return []
    unioned = unary_union(geoms)
    if isinstance(unioned, LineString):
        return [unioned]
    merged = linemerge(unioned)
    return _extract_linestrings(merged)


def _bridge_with_twoway(
    base_pieces: list[LineString],
    twoway_pieces: list[LineString],
    max_connect_m: float = 25.0,
) -> list[LineString]:
    """Merge connecting two-way stretches with one-way pieces at endpoints if needed."""
    if not base_pieces:
        return twoway_pieces
    if not twoway_pieces:
        return base_pieces

    selected_twoway: list[LineString] = []
    for tw in twoway_pieces:
        if tw.length < 25.0:
            # Skip tiny median crossovers/U-turns that split continuous carriageways.
            continue
        tw_ends = [Point(tw.coords[0]), Point(tw.coords[-1])]
        for bp in base_pieces:
            bp_ends = [Point(bp.coords[0]), Point(bp.coords[-1])]
            if any(te.distance(be) <= max_connect_m for te in tw_ends for be in bp_ends):
                selected_twoway.append(tw)
                break

    if not selected_twoway:
        return base_pieces

    return _safe_linemerge([*base_pieces, *selected_twoway])


def _detect_gaps(
    pieces: list[LineString],
    utm_crs: Any,
    threshold_m: float = 25.0,
) -> list[dict[str, Any]]:
    """Detect gaps larger than threshold_m between consecutive ordered line pieces."""
    gaps: list[dict[str, Any]] = []
    for idx in range(len(pieces) - 1):
        end_pt = Point(pieces[idx].coords[-1])
        start_pt = Point(pieces[idx + 1].coords[0])
        gap_m = float(end_pt.distance(start_pt))
        if gap_m > threshold_m:
            mid_utm = Point(
                (end_pt.x + start_pt.x) / 2.0,
                (end_pt.y + start_pt.y) / 2.0,
            )
            mid_wgs = gpd.GeoSeries([mid_utm], crs=utm_crs).to_crs("EPSG:4326").iloc[0]
            gaps.append(
                {
                    "gap_index": len(gaps) + 1,
                    "after_piece": idx + 1,
                    "size_m": round(gap_m, 2),
                    "mid_lat": round(float(mid_wgs.y), 6),
                    "mid_lon": round(float(mid_wgs.x), 6),
                }
            )
    return gaps


def _point_from_input(pt: tuple[float, float] | dict[str, float] | Point) -> Point:
    """Convert (lat, lon), {'lat': ..., 'lon': ...}, or Point(lon, lat) to WGS84 Point."""
    if isinstance(pt, Point):
        return pt
    if isinstance(pt, dict):
        return Point(float(pt["lon"]), float(pt["lat"]))
    lat, lon = pt
    return Point(float(lon), float(lat))


def build_reference_line(
    ways_gdf: gpd.GeoDataFrame,
    start_point: tuple[float, float] | dict[str, float] | Point,
    end_point: tuple[float, float] | dict[str, float] | Point,
) -> tuple[LineString | MultiLineString, Any, list[dict[str, Any]]]:
    """Build one ordered metric reference line from start_point (south) to end_point (north).

    Returns (reference_line_utm, utm_crs, gaps).
    """
    utm_crs = ways_gdf.estimate_utm_crs()
    ways_utm = ways_gdf.to_crs(utm_crs)

    start_wgs = _point_from_input(start_point)
    end_wgs = _point_from_input(end_point)
    pts_utm = gpd.GeoSeries([start_wgs, end_wgs], crs="EPSG:4326").to_crs(utm_crs)
    start_utm = pts_utm.iloc[0]
    end_utm = pts_utm.iloc[1]

    oneway_mask = ways_utm["oneway"].fillna("").str.lower().isin(["yes", "true", "1"])
    oneway_gdf = ways_utm[oneway_mask]
    twoway_gdf = ways_utm[~oneway_mask]

    oneway_parts = _safe_linemerge(oneway_gdf.geometry.tolist())
    twoway_parts = _safe_linemerge(twoway_gdf.geometry.tolist())

    if oneway_parts:
        primary = oneway_parts[0]
        # Bridge with two-way stretches only if primary does not already span both towns.
        start_near_end = Point(primary.coords[0]).distance(start_utm) < 10000 and Point(
            primary.coords[-1]
        ).distance(end_utm) < 10000
        end_near_start = Point(primary.coords[-1]).distance(start_utm) < 10000 and Point(
            primary.coords[0]
        ).distance(end_utm) < 10000
        if start_near_end or end_near_start:
            candidate_pieces = [primary]
        else:
            candidate_pieces = _bridge_with_twoway([primary], twoway_parts)
            # Also include non-overlapping collinear oneway pieces if primary has gaps.
            if len(candidate_pieces) == 1 and candidate_pieces[0].distance(start_utm) > 15000:
                candidate_pieces = oneway_parts
    else:
        candidate_pieces = twoway_parts

    if not candidate_pieces:
        raise RuntimeError("Could not merge any road geometry into a reference line.")

    # Trim single continuous line or order multi-piece corridor along start->end vector.
    if len(candidate_pieces) == 1:
        trimmed = _trim_line(candidate_pieces[0], start_utm, end_utm)
        ordered_pieces = [trimmed]
        ref_line: LineString | MultiLineString = trimmed
    else:
        dx = end_utm.x - start_utm.x
        dy = end_utm.y - start_utm.y
        norm = max((dx * dx + dy * dy) ** 0.5, 1.0)
        ux, uy = dx / norm, dy / norm

        def _along_axis(pt: Point) -> float:
            return (pt.x - start_utm.x) * ux + (pt.y - start_utm.y) * uy

        oriented = [_orient_line(p, start_utm, end_utm) for p in candidate_pieces]
        oriented.sort(key=lambda g: _along_axis(g.interpolate(0.5, normalized=True)))

        # Keep pieces inside [start_proj, end_proj] and trim first/last pieces.
        s_min = _along_axis(start_utm)
        s_max = _along_axis(end_utm)
        filtered = [
            p
            for p in oriented
            if _along_axis(Point(p.coords[-1])) >= s_min
            and _along_axis(Point(p.coords[0])) <= s_max
        ]
        if not filtered:
            filtered = [oriented[0]]
        filtered[0] = _trim_line(
            filtered[0],
            start_utm,
            Point(filtered[0].coords[-1]) if len(filtered) > 1 else end_utm,
        )
        if len(filtered) > 1:
            filtered[-1] = _trim_line(
                filtered[-1], Point(filtered[-1].coords[0]), end_utm
            )
        ordered_pieces = filtered
        ref_line = MultiLineString(ordered_pieces) if len(ordered_pieces) > 1 else ordered_pieces[0]

    gaps = _detect_gaps(ordered_pieces, utm_crs=utm_crs, threshold_m=25.0)

    ref_cache_path = CACHE_DIR / "nh16_reference_line.geojson"
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    ref_gdf = gpd.GeoDataFrame(
        [{"name": "NH-16 Reference Line", "length_km": round(ref_line.length / 1000.0, 3), "gaps": len(gaps)}],
        geometry=[ref_line],
        crs=utm_crs,
    ).to_crs("EPSG:4326")
    ref_gdf.to_file(ref_cache_path, driver="GeoJSON")
    print(
        f"Saved reference line ({ref_line.length / 1000.0:.2f} km, {len(gaps)} gap(s) > 25 m) "
        f"to {ref_cache_path.name}."
    )

    if len(gaps) > 5:
        gap_lines = "; ".join(
            f"gap #{g['gap_index']}: {g['size_m']} m at ({g['mid_lat']}, {g['mid_lon']})"
            for g in gaps
        )
        raise RuntimeError(
            f"Found {len(gaps)} gaps larger than 25 m (limit is 5). "
            f"Please inspect these locations on the OSM map: {gap_lines}"
        )

    return ref_line, utm_crs, gaps


def cut_segments(
    line: LineString | MultiLineString,
    length_m: float = 100.0,
    utm_crs: Any = None,
) -> gpd.GeoDataFrame:
    """Cut a metric reference line into equal segments (last piece marked is_partial)."""
    pieces = [line] if isinstance(line, LineString) else list(line.geoms)
    rows: list[dict[str, Any]] = []
    seg_idx = 1
    cumulative_m = 0.0

    for piece in pieces:
        piece_len = float(piece.length)
        pos = 0.0
        while pos < piece_len - 1e-6:
            end_pos = min(pos + length_m, piece_len)
            seg_geom = substring(piece, pos, end_pos)
            seg_len = float(seg_geom.length)
            if seg_len < 1e-3:
                break
            is_partial = seg_len < (length_m - 1e-3)
            rows.append(
                {
                    "segment_id": f"{seg_idx:04d}",
                    "dist_start_m": round(cumulative_m + pos, 2),
                    "dist_end_m": round(cumulative_m + end_pos, 2),
                    "length_m": round(seg_len, 2),
                    "is_partial": bool(is_partial),
                    "geometry": seg_geom,
                }
            )
            seg_idx += 1
            pos = end_pos
        cumulative_m += piece_len

    segments = gpd.GeoDataFrame(rows, geometry="geometry", crs=utm_crs)
    midpoints_utm = segments.geometry.interpolate(0.5, normalized=True)
    if utm_crs is not None:
        midpoints_wgs = gpd.GeoSeries(midpoints_utm, crs=utm_crs).to_crs("EPSG:4326")
        segments["mid_lat"] = midpoints_wgs.y.round(6)
        segments["mid_lon"] = midpoints_wgs.x.round(6)
    else:
        segments["mid_lat"] = midpoints_utm.y.round(6)
        segments["mid_lon"] = midpoints_utm.x.round(6)
    return segments


def _parse_lanes_count(lanes_val: Any) -> int | None:
    """Extract numeric lane count if tagged cleanly, else None."""
    cleaned = _clean_tag_value(lanes_val)
    if not cleaned:
        return None
    match = re.search(r"\d+", cleaned)
    return int(match.group(0)) if match else None


def attach_attributes(
    segments: gpd.GeoDataFrame,
    ways_gdf: gpd.GeoDataFrame,
) -> gpd.GeoDataFrame:
    """Attach nearest NH-16 OSM attributes and legal road type to each 100 m segment."""
    if segments.crs is None:
        raise ValueError("segments GeoDataFrame must have a metric CRS before sjoin_nearest.")

    ways_proj = ways_gdf.to_crs(segments.crs).copy()
    for col in SEGMENT_ATTR_COLUMNS:
        if col not in ways_proj.columns:
            ways_proj[col] = None

    joined = gpd.sjoin_nearest(
        segments,
        ways_proj[[*SEGMENT_ATTR_COLUMNS, "geometry"]],
        how="left",
        max_distance=40.0,
        distance_col="match_distance_m",
    )

    # Deduplicate ties (e.g., where two consecutive OSM ways meet at distance 0).
    joined = (
        joined.sort_values(["segment_id", "match_distance_m"], kind="mergesort")
        .drop_duplicates(subset=["segment_id"], keep="first")
        .sort_values("segment_id", kind="mergesort")
        .reset_index(drop=True)
    )
    if "index_right" in joined.columns:
        joined = joined.drop(columns=["index_right"])

    for col in SEGMENT_ATTR_COLUMNS:
        joined[col] = joined[col].apply(_clean_tag_value)

    valid_road_types = set(load_speed_limits().get("road_types", []))
    four_lane_type = (
        "four_lane_divided" if "four_lane_divided" in valid_road_types else "other"
    )
    other_type = "other" if "other" in valid_road_types else "other"

    carriageway_types: list[str] = []
    legal_types: list[str] = []
    confidences: list[str] = []

    for _, row in joined.iterrows():
        if pd.isna(row["match_distance_m"]):
            carriageway_types.append("unknown")
            legal_types.append(other_type)
            confidences.append("assumed")
            continue

        oneway_val = (row["oneway"] or "").lower()
        cw = "divided" if oneway_val in {"yes", "true", "1"} else "single"
        carriageway_types.append(cw)

        lanes_num = _parse_lanes_count(row["lanes"])
        if cw == "divided":
            if lanes_num is not None:
                legal_types.append(four_lane_type if lanes_num >= 2 else other_type)
                confidences.append("tagged")
            else:
                legal_types.append(four_lane_type)
                confidences.append("assumed")
        else:
            legal_types.append(other_type)
            confidences.append("tagged" if lanes_num is not None else "assumed")

    joined["carriageway_type"] = carriageway_types
    joined["legal_road_type"] = legal_types
    joined["road_type_confidence"] = confidences
    return gpd.GeoDataFrame(joined, geometry="geometry", crs=segments.crs)


def run_checks(
    segments: gpd.GeoDataFrame,
    line: LineString | MultiLineString,
    start_point: tuple[float, float] | dict[str, float] | Point,
    end_point: tuple[float, float] | dict[str, float] | Point,
    gaps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute all Step 2 quality checks and return a structured report dictionary."""
    utm_crs = segments.crs
    start_wgs = _point_from_input(start_point)
    end_wgs = _point_from_input(end_point)
    pts_utm = gpd.GeoSeries([start_wgs, end_wgs], crs="EPSG:4326").to_crs(utm_crs)
    straight_km = float(pts_utm.iloc[0].distance(pts_utm.iloc[1])) / 1000.0
    total_km = float(line.length) / 1000.0
    ratio = total_km / straight_km if straight_km > 0 else 0.0

    num_segments = len(segments)
    num_partial = int(segments["is_partial"].sum())

    # Measure largest distance between consecutive segment ends.
    max_cont_gap = 0.0
    geoms = list(segments.geometry)
    for idx in range(len(geoms) - 1):
        end_i = Point(geoms[idx].coords[-1])
        start_next = Point(geoms[idx + 1].coords[0])
        gap = float(end_i.distance(start_next))
        if gap > max_cont_gap:
            max_cont_gap = gap

    non_partial = segments[~segments["is_partial"]]
    if len(non_partial) > 0:
        exact_count = int((non_partial["length_m"].sub(100.0).abs() <= 0.01).sum())
        exact_100m_pct = round(100.0 * exact_count / len(non_partial), 2)
    else:
        exact_100m_pct = 0.0

    tag_completeness_pct: dict[str, float] = {}
    for col in COMPLETENESS_COLUMNS:
        non_empty = int(segments[col].notna().sum()) if col in segments.columns else 0
        tag_completeness_pct[col] = round(100.0 * non_empty / max(num_segments, 1), 2)

    cw_counts = segments["carriageway_type"].value_counts()
    cw_share_pct = {
        key: round(100.0 * float(cw_counts.get(key, 0)) / max(num_segments, 1), 2)
        for key in ["divided", "single", "unknown"]
    }

    gap_list = gaps if gaps is not None else []
    num_gaps = len(gap_list)
    total_gap_m = round(sum(float(g["size_m"]) for g in gap_list), 2)

    fail_reasons: list[str] = []
    if not (1.0 <= ratio <= 1.4):
        fail_reasons.append(
            f"Length-to-straight-line ratio is {ratio:.3f} (expected 1.0 to 1.4)."
        )
    if max_cont_gap >= 5.0:
        fail_reasons.append(
            f"Largest continuity gap between consecutive segments is {max_cont_gap:.2f} m (expected < 5 m)."
        )
    if num_gaps > 5:
        fail_reasons.append(f"Found {num_gaps} gaps > 25 m (expected <= 5).")
    if cw_share_pct["unknown"] >= 10.0:
        fail_reasons.append(
            f"Unknown carriageway share is {cw_share_pct['unknown']:.2f}% (expected < 10%)."
        )

    verdict = "PASS" if not fail_reasons else "FAIL"
    return {
        "total_length_km": round(total_km, 3),
        "straight_distance_km": round(straight_km, 3),
        "length_ratio": round(ratio, 3),
        "num_segments": num_segments,
        "num_partial_segments": num_partial,
        "max_continuity_gap_m": round(max_cont_gap, 4),
        "exact_100m_share_pct": exact_100m_pct,
        "tag_completeness_pct": tag_completeness_pct,
        "carriageway_share_pct": cw_share_pct,
        "num_gaps": num_gaps,
        "total_gap_length_m": total_gap_m,
        "gaps": gap_list,
        "verdict": verdict,
        "fail_reasons": fail_reasons,
    }


def make_check_map(
    segments: gpd.GeoDataFrame,
    ways_gdf: gpd.GeoDataFrame,
    start_point: tuple[float, float] | dict[str, float] | Point,
    end_point: tuple[float, float] | dict[str, float] | Point,
    gaps: list[dict[str, Any]] | None = None,
) -> folium.Map:
    """Create a self-contained Folium map comparing the 100 m segments to raw OSM ways."""
    segs_wgs = segments.to_crs("EPSG:4326")
    ways_wgs = ways_gdf.to_crs("EPSG:4326")

    start_wgs = _point_from_input(start_point)
    end_wgs = _point_from_input(end_point)
    center_lat = (start_wgs.y + end_wgs.y) / 2.0
    center_lon = (start_wgs.x + end_wgs.x) / 2.0

    fmap = folium.Map(
        location=[center_lat, center_lon],
        zoom_start=10,
        tiles="OpenStreetMap",
    )

    # Raw OSM ways underneath in thin grey.
    raw_layer = folium.FeatureGroup(name="Raw OSM NH-16 ways (grey)")
    for _, row in ways_wgs.iterrows():
        geom = row.geometry
        lines = [geom] if isinstance(geom, LineString) else list(geom.geoms)
        for ln in lines:
            coords = [(y, x) for x, y in ln.coords]
            folium.PolyLine(
                locations=coords,
                color="#666666",
                weight=2,
                opacity=0.65,
            ).add_to(raw_layer)
    raw_layer.add_to(fmap)

    color_map = {
        "divided": "#1f77b4",
        "single": "#ff7f0e",
        "unknown": "#d62728",
    }

    seg_layer = folium.FeatureGroup(name="ForeSight 100 m reference segments")
    for _, row in segs_wgs.iterrows():
        geom = row.geometry
        coords = [(y, x) for x, y in geom.coords]
        cw = row["carriageway_type"]
        color = color_map.get(cw, "#d62728")

        tags_html = "<br>".join(
            f"<b>{col}:</b> {html.escape(str(row[col])) if pd.notna(row[col]) else '<i>missing</i>'}"
            for col in SEGMENT_ATTR_COLUMNS
            if col in row.index
        )
        popup_html = (
            f"<div style='font-family: sans-serif; font-size: 12px;'>"
            f"<b>Segment:</b> {row['segment_id']}<br>"
            f"<b>Distance:</b> {row['dist_start_m'] / 1000.0:.2f} – {row['dist_end_m'] / 1000.0:.2f} km "
            f"({row['length_m']:.1f} m)<br>"
            f"<b>Carriageway:</b> {cw}<br>"
            f"<b>Legal type:</b> {row['legal_road_type']} ({row['road_type_confidence']})<br>"
            f"<hr style='margin: 4px 0;'>{tags_html}</div>"
        )
        folium.PolyLine(
            locations=coords,
            color=color,
            weight=5,
            opacity=0.85,
            popup=folium.Popup(popup_html, max_width=280),
        ).add_to(seg_layer)
    seg_layer.add_to(fmap)

    # Start, end, and gap markers.
    folium.Marker(
        location=[start_wgs.y, start_wgs.x],
        tooltip="Start: Chhatrapur, Odisha",
        popup="<b>Start:</b> Chhatrapur (km 0.0)",
        icon=folium.Icon(color="green", icon="play"),
    ).add_to(fmap)
    folium.Marker(
        location=[end_wgs.y, end_wgs.x],
        tooltip="End: Khordha, Odisha",
        popup="<b>End:</b> Khordha",
        icon=folium.Icon(color="purple", icon="flag"),
    ).add_to(fmap)

    for gap in gaps or []:
        folium.Marker(
            location=[gap["mid_lat"], gap["mid_lon"]],
            tooltip=f"Gap #{gap['gap_index']}: {gap['size_m']} m",
            popup=f"<b>Gap #{gap['gap_index']}</b><br>Size: {gap['size_m']} m",
            icon=folium.Icon(color="red", icon="exclamation-sign"),
        ).add_to(fmap)

    legend_html = """
    <div style="position: fixed; bottom: 25px; left: 25px; z-index: 9999;
                background: white; padding: 10px 14px; border: 1px solid #bbb;
                border-radius: 6px; font-family: sans-serif; font-size: 12px;
                box-shadow: 0 2px 6px rgba(0,0,0,0.2);">
      <b>ForeSight NH-16 Reference Line</b><br>
      <span style="color:#1f77b4;">&#9644;&#9644;</span> Divided carriageway<br>
      <span style="color:#ff7f0e;">&#9644;&#9644;</span> Single carriageway<br>
      <span style="color:#d62728;">&#9644;&#9644;</span> Unknown match<br>
      <span style="color:#666666;">&#9472;&#9472;</span> Raw OSM NH-16 ways
    </div>
    """
    fmap.get_root().html.add_child(folium.Element(legend_html))
    folium.LayerControl(collapsed=False).add_to(fmap)

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    map_path = OUTPUTS_DIR / "step2_check_map.html"
    fmap.save(str(map_path))
    print(f"Saved interactive check map to {map_path}.")
    return fmap


def save_outputs_and_sample(
    segments: gpd.GeoDataFrame,
    ways_gdf: gpd.GeoDataFrame,
    checks: dict[str, Any],
    corridor_cfg: dict[str, Any],
) -> None:
    """Write GeoJSON/CSV segments, plain-English report, and a 5 km offline sample."""
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)

    segs_wgs = segments.to_crs("EPSG:4326")
    geojson_path = OUTPUTS_DIR / "step2_segments.geojson"
    segs_wgs.to_file(geojson_path, driver="GeoJSON")

    csv_path = OUTPUTS_DIR / "step2_segments.csv"
    segs_wgs.drop(columns=["geometry"]).to_csv(csv_path, index=False)

    # Save first 5 km (up to 50 segments) plus nearby raw ways for offline tests.
    sample_segs = segs_wgs[segs_wgs["dist_end_m"] <= 5000.0].copy()
    if sample_segs.empty:
        sample_segs = segs_wgs.head(50).copy()
    sample_segs.to_file(SAMPLE_DIR / "nh16_sample_segments.geojson", driver="GeoJSON")

    sample_bounds = sample_segs.total_bounds
    pad = 0.01
    ways_wgs = ways_gdf.to_crs("EPSG:4326")
    sample_ways = ways_wgs.cx[
        sample_bounds[0] - pad : sample_bounds[2] + pad,
        sample_bounds[1] - pad : sample_bounds[3] + pad,
    ].copy()
    sample_ways.to_file(SAMPLE_DIR / "nh16_sample_ways.geojson", driver="GeoJSON")

    # Plain-English report.
    report_lines = [
        "ForeSight Roads — Step 2 Report (NH-16 Odisha Pilot)",
        "=" * 58,
        f"Overall Verdict: {checks['verdict']}",
    ]
    if checks["fail_reasons"]:
        report_lines.append("Failure reasons:")
        for reason in checks["fail_reasons"]:
            report_lines.append(f"  - {reason}")

    report_lines.extend(
        [
            "",
            "1. Corridor Geometry & Length Checks",
            f"  - Start town: {corridor_cfg['start_point']['name']} "
            f"({corridor_cfg['start_point']['lat']}, {corridor_cfg['start_point']['lon']})",
            f"  - End town:   {corridor_cfg['end_point']['name']} "
            f"({corridor_cfg['end_point']['lat']}, {corridor_cfg['end_point']['lon']})",
            f"  - Total reference line length: {checks['total_length_km']} km",
            f"  - Straight-line town distance: {checks['straight_distance_km']} km",
            f"  - Length-to-straight ratio:    {checks['length_ratio']} (expected 1.0 to 1.4)",
            "",
            "2. Segmentation & Continuity Checks",
            f"  - Total segments:              {checks['num_segments']}",
            f"  - Partial (end) segments:      {checks['num_partial_segments']}",
            f"  - Max consecutive end gap:     {checks['max_continuity_gap_m']} m (expected < 5 m)",
            f"  - Non-partial segments = 100m: {checks['exact_100m_share_pct']}%",
            "",
            "3. Gaps (> 25 m) in Reference Line",
            f"  - Gap count:        {checks['num_gaps']}",
            f"  - Total gap length: {checks['total_gap_length_m']} m",
        ]
    )
    if checks["gaps"]:
        for g in checks["gaps"]:
            report_lines.append(
                f"    * Gap #{g['gap_index']}: {g['size_m']} m near ({g['mid_lat']}, {g['mid_lon']})"
            )
    else:
        report_lines.append("    * No gaps > 25 m detected.")

    report_lines.extend(
        [
            "",
            "4. Carriageway Breakdown",
            f"  - Divided: {checks['carriageway_share_pct']['divided']}%",
            f"  - Single:  {checks['carriageway_share_pct']['single']}%",
            f"  - Unknown: {checks['carriageway_share_pct']['unknown']}%",
            "",
            "5. Tag Completeness (% of segments with a non-empty OSM value)",
        ]
    )
    for col, pct in checks["tag_completeness_pct"].items():
        report_lines.append(f"  - {col:<10}: {pct}%")

    assumed_count = int((segments["road_type_confidence"] == "assumed").sum())
    report_lines.extend(
        [
            "",
            "6. Assumptions Made",
            "  - Start and end coordinates were taken directly from osmnx.geocode() for "
            "'Chhatrapur, Odisha, India' and 'Khordha, Odisha, India' with 0.1 degree padding.",
            "  - The longest merged oneway=yes line was chosen as the single reference "
            "carriageway to avoid double-counting parallel carriageways.",
            "  - Small two-way turnaround/crossover ways (< 25 m) were not merged onto the "
            "one-way spine so they do not split the continuous reference line.",
            "  - Each 100 m segment was matched to its nearest NH-16 way within 40 m "
            "(keeping the closest match when adjacent OSM ways meet at a shared node).",
            f"  - Divided segments missing an OSM 'lanes' tag were assigned "
            f"'four_lane_divided' with road_type_confidence='assumed' "
            f"({assumed_count} of {checks['num_segments']} segments).",
            "  - Missing OSM tags (such as lit or divider) were left empty rather than guessed.",
        ]
    )

    report_path = OUTPUTS_DIR / "step2_report.txt"
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    print(f"Saved segments to {geojson_path.name} and {csv_path.name}.")
    print(f"Saved plain-English report to {report_path.name}.")
    print(f"Saved 5 km offline sample ({len(sample_segs)} segments, {len(sample_ways)} ways) to {SAMPLE_DIR}.")
