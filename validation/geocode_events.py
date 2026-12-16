"""Geocode and snap Step 4 crash findings and black-spot names onto NH-16 segments."""

from __future__ import annotations

import csv
import json
import re
import time
from pathlib import Path
from typing import Any

import geopandas as gpd
import osmnx as ox
import pandas as pd
from shapely.geometry import Point
from shapely.ops import unary_union

from src.config import CACHE_DIR, OUTPUTS_DIR, PROJECT_ROOT

VALIDATION_DIR = PROJECT_ROOT / "validation"
GEOCODE_CACHE_PATH = CACHE_DIR / "step4_geocode_cache.json"

REVIEW_COLUMNS = [
    "event_id",
    "list_type",
    "event_date",
    "severity",
    "fatalities",
    "injured",
    "source_name",
    "source_url",
    "place_phrase",
    "match_source",
    "candidates_count",
    "lat",
    "lon",
    "snapped_segment_id",
    "snap_distance_m",
    "dist_along_route_km",
    "location_precision",
    "status",
    "human_ok",
    "human_note",
]

GENERIC_TOKENS = {
    "nh-16",
    "nh 16",
    "nh16",
    "odisha",
    "ganjam",
    "khordha",
    "khurda",
    "ganjam-khordha border",
    "ganjam-khurda border",
    "india",
    "district",
    "highway",
    "national highway",
}

POINT_HINT_WORDS = (
    "chhak",
    "chowk",
    "square",
    "junction",
    "overbridge",
    "bridge",
    "petrol",
    "pump",
    "dhaba",
    "temple",
    "school",
    "college",
    "station",
    "bus stop",
    "haat",
    "ghat",
    "ghati",
    "bypass",
    "cut",
    "crossing",
)

SPELLING_ALIASES = {
    "chandeshwar": ["chandeswar"],
    "chandeswar": ["chandeshwar"],
    "khalikote": ["khallikote", "khallikot"],
    "khallikote": ["khalikote", "khallikot"],
    "keshpur": ["kesapur"],
    "kesapur": ["keshpur"],
    "humma": ["huma"],
}


def _load_geocode_cache() -> dict[str, list[float] | None]:
    """Load cached Nominatim geocodes from data/cache/step4_geocode_cache.json."""
    if GEOCODE_CACHE_PATH.exists():
        try:
            return json.loads(GEOCODE_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_geocode_cache(cache: dict[str, list[float] | None]) -> None:
    """Persist Nominatim geocode cache to disk."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    GEOCODE_CACHE_PATH.write_text(json.dumps(cache, indent=2), encoding="utf-8")


def _is_police_or_district_only(phrase: str) -> bool:
    """Detect phrases that specify only a police station jurisdiction or district."""
    low = phrase.lower()
    if " to " in low:
        return False
    has_police = "police limits" in low or "police station" in low
    if not has_police:
        return False
    # Strip the police limits clause and generic corridor tags; check if any specific place remains.
    cleaned = re.sub(
        r"(under|within)\s+[a-z\s]+\s+police\s+(limits|station)", "", low
    )
    parts = [p.strip() for p in re.split(r"[,;]", cleaned) if p.strip()]
    specific = [p for p in parts if p not in GENERIC_TOKENS and p not in {"near", "at", "in"}]
    return len(specific) == 0


def _extract_search_terms(phrase: str) -> tuple[list[tuple[str, bool]], bool]:
    """Extract ordered (term, is_parent_fallback) pairs and stretch flag from a place phrase."""
    text = re.sub(r"\bclose\s+to\b", "", phrase.strip(), flags=re.IGNORECASE)
    is_stretch = bool(re.search(r"\bto\b", text, re.IGNORECASE))

    raw_parts: list[str] = []
    if is_stretch:
        sides = re.split(r"\bto\b", text, maxsplit=1, flags=re.IGNORECASE)
        for side in sides:
            raw_parts.append(side.strip())
    else:
        raw_parts.extend(re.split(r"[,;]", text))

    terms: list[tuple[str, bool]] = []
    seen: set[str] = set()

    def _add_term(cand: str, is_fallback: bool) -> None:
        c = re.sub(
            r"^(near|close to|opposite|at|in|overbridge at)\s+",
            "",
            cand.strip(),
            flags=re.I,
        )
        c = re.sub(r"\s+", " ", c).strip(" .,-")
        if len(c) < 3 or c.lower() in GENERIC_TOKENS:
            return
        if c.lower() not in seen:
            seen.add(c.lower())
            terms.append((c, is_fallback))

    for idx, part in enumerate(raw_parts):
        is_fallback = (idx > 0) and not is_stretch
        _add_term(part, is_fallback)
        stripped = re.sub(
            r"\b(village|locality|area|police station|police limits|junction|chhak|chowk|square|petrol pump|railway station|overbridge|bypass|haat|ghat|ghati|slope)\b",
            "",
            part,
            flags=re.I,
        )
        _add_term(stripped, is_fallback)

    # Expand with spelling aliases (e.g. Chandeshwar -> Chandeswar).
    expanded: list[tuple[str, bool]] = []
    exp_seen: set[str] = set()
    for t, fb in terms:
        if t.lower() not in exp_seen:
            exp_seen.add(t.lower())
            expanded.append((t, fb))
        for word, alts in SPELLING_ALIASES.items():
            if re.search(rf"\b{re.escape(word)}\b", t, re.I):
                for alt in alts:
                    rep = re.sub(rf"\b{re.escape(word)}\b", alt, t, flags=re.I)
                    if rep.lower() not in exp_seen:
                        exp_seen.add(rep.lower())
                        expanded.append((rep, fb))
    return expanded, is_stretch


def _max_pairwise_dist_m(points_utm: list[Point]) -> float:
    """Compute the largest pairwise distance in meters among candidate points."""
    if len(points_utm) < 2:
        return 0.0
    max_d = 0.0
    for i in range(len(points_utm)):
        for j in range(i + 1, len(points_utm)):
            d = float(points_utm[i].distance(points_utm[j]))
            if d > max_d:
                max_d = d
    return max_d


def _match_layer(
    terms: list[str],
    layer_utm: gpd.GeoDataFrame,
    name_col: str,
    ref_line_utm: Any,
    max_line_dist_m: float = 1000.0,
) -> tuple[list[tuple[float, Point, str]], str | None]:
    """Search a local layer for the most specific term that yields points <= 1000 m of line."""
    if layer_utm.empty or name_col not in layer_utm.columns:
        return [], None

    names_series = layer_utm[name_col].fillna("").astype(str)
    for term in terms:
        t_low = term.lower()
        # Prefer whole-word / substring match on non-empty names.
        pattern = rf"\b{re.escape(t_low)}\b"
        exact_mask = names_series.str.lower().str.strip() == t_low
        word_mask = names_series.str.lower().str.contains(pattern, regex=True, na=False)
        sub = layer_utm[exact_mask] if exact_mask.any() else layer_utm[word_mask]
        if sub.empty:
            continue

        qualifying: list[tuple[float, Point, str]] = []
        for _, row in sub.iterrows():
            geom = row.geometry
            pt = geom if isinstance(geom, Point) else geom.centroid
            dist_m = float(pt.distance(ref_line_utm))
            if dist_m <= max_line_dist_m:
                qualifying.append((dist_m, pt, str(row[name_col])))
        if qualifying:
            qualifying.sort(key=lambda item: item[0])
            return qualifying, term
    return [], None


def _nominatim_lookup(
    terms: list[str],
    ref_line_utm: Any,
    utm_crs: Any,
    cache: dict[str, list[float] | None],
    last_call_ts: list[float],
) -> tuple[Point | None, str | None]:
    """Query osmnx.geocode with '<term>, Odisha, India' at <= 1 req/sec as last resort."""
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(CACHE_DIR / "osmnx")
    ox.settings.http_user_agent = "ForeSight-Roads/0.1 (road-safety-validation; local)"
    for term in terms[:2]:
        query = f"{term}, Odisha, India"
        if query in cache:
            coords = cache[query]
        else:
            elapsed = time.time() - last_call_ts[0]
            if elapsed < 1.05:
                time.sleep(1.05 - elapsed)
            last_call_ts[0] = time.time()
            try:
                lat, lon = ox.geocode(query)
                coords = [float(lat), float(lon)]
            except Exception:
                coords = None
            cache[query] = coords
            _save_geocode_cache(cache)

        if coords is None:
            continue
        pt_wgs = Point(coords[1], coords[0])
        pt_utm = gpd.GeoSeries([pt_wgs], crs="EPSG:4326").to_crs(utm_crs).iloc[0]
        if float(pt_utm.distance(ref_line_utm)) <= 1000.0:
            return pt_utm, query
    return None, None


def _resolve_one_phrase(
    phrase: str,
    places_utm: gpd.GeoDataFrame,
    junctions_utm: gpd.GeoDataFrame,
    pois_all_utm: gpd.GeoDataFrame,
    ref_line_utm: Any,
    segments_utm: gpd.GeoDataFrame,
    utm_crs: Any,
    geocode_cache: dict[str, list[float] | None],
    last_call_ts: list[float],
    is_blackspot: bool = False,
) -> dict[str, Any]:
    """Resolve one place_phrase through sources a -> b -> c -> d and snap to segment."""
    base_result = {
        "match_source": "",
        "candidates_count": 0,
        "lat": "",
        "lon": "",
        "snapped_segment_id": "",
        "snap_distance_m": "",
        "dist_along_route_km": "",
        "location_precision": "",
        "status": "unresolved",
    }

    if _is_police_or_district_only(phrase):
        base_result["location_precision"] = "C"
        base_result["status"] = "unresolved"
        return base_result

    terms_with_flags, is_stretch = _extract_search_terms(phrase)
    if not terms_with_flags:
        return base_result

    candidates: list[tuple[float, Point, str]] = []
    match_source = ""
    used_fallback = False
    ambiguous_hit: tuple[str, int] | None = None

    for term, is_fallback in terms_with_flags:
        term_candidates: list[tuple[float, Point, str]] = []
        term_source = ""

        # a. places.parquet
        c_a, _ = _match_layer([term], places_utm, "name", ref_line_utm)
        if c_a:
            term_candidates, term_source = c_a, "a:places"

        # b. junctions.parquet (other_road_name)
        if not term_candidates:
            c_b, _ = _match_layer([term], junctions_utm, "other_road_name", ref_line_utm)
            if c_b:
                term_candidates, term_source = c_b, "b:junctions"

        # c. OSM POIs + Overture places
        if not term_candidates:
            c_c, _ = _match_layer([term], pois_all_utm, "poi_name", ref_line_utm)
            if c_c:
                term_candidates, term_source = c_c, "c:pois"

        # d. Last resort: osmnx.geocode (<= 1 req/sec)
        if not term_candidates:
            pt_nom, q_nom = _nominatim_lookup(
                [term], ref_line_utm, utm_crs, geocode_cache, last_call_ts
            )
            if pt_nom is not None:
                term_candidates = [(float(pt_nom.distance(ref_line_utm)), pt_nom, q_nom or "")]
                term_source = "d:osmnx_geocode"

        if not term_candidates:
            continue

        pts_only = [c[1] for c in term_candidates]
        spread_m = _max_pairwise_dist_m(pts_only)
        if len(term_candidates) > 1 and spread_m > 1000.0:
            if ambiguous_hit is None:
                ambiguous_hit = (term_source, len(term_candidates))
            continue

        candidates = term_candidates
        match_source = term_source
        used_fallback = is_fallback
        break

    if not candidates:
        if ambiguous_hit is not None:
            base_result["match_source"] = ambiguous_hit[0]
            base_result["candidates_count"] = ambiguous_hit[1]
            base_result["status"] = "ambiguous"
        return base_result

    best_dist_line, best_pt_utm, _ = candidates[0]
    best_wgs = gpd.GeoSeries([best_pt_utm], crs=utm_crs).to_crs("EPSG:4326").iloc[0]

    # Snap to nearest Step 2 100 m segment.
    seg_dists = segments_utm.geometry.distance(best_pt_utm)
    nearest_idx = seg_dists.idxmin()
    seg_row = segments_utm.loc[nearest_idx]
    snap_dist_m = float(seg_dists.loc[nearest_idx])
    route_km = float(ref_line_utm.project(best_pt_utm)) / 1000.0

    # Assign precision A or B.
    has_point_hint = any(w in phrase.lower() for w in POINT_HINT_WORDS)
    if is_stretch or used_fallback or best_dist_line > 300.0:
        precision = "B"
    elif match_source in {"b:junctions", "c:pois"} or has_point_hint or best_dist_line <= 300.0:
        precision = "A"
    else:
        precision = "B"

    return {
        "match_source": match_source,
        "candidates_count": len(candidates),
        "lat": round(float(best_wgs.y), 6),
        "lon": round(float(best_wgs.x), 6),
        "snapped_segment_id": str(seg_row["segment_id"]),
        "snap_distance_m": round(snap_dist_m, 1),
        "dist_along_route_km": round(route_km, 3),
        "location_precision": precision,
        "status": "resolved",
    }


def build_review_file() -> tuple[Path, dict[str, Any]]:
    """Geocode raw_findings.csv + blackspot_names.csv and write crash_reference_REVIEW.csv."""
    ref_gdf = gpd.read_file(CACHE_DIR / "nh16_reference_line.geojson")
    if ref_gdf.crs is None:
        ref_gdf = ref_gdf.set_crs("EPSG:4326")
    utm_crs = ref_gdf.estimate_utm_crs()
    ref_line_utm = unary_union(ref_gdf.to_crs(utm_crs).geometry.tolist())

    segments_utm = gpd.read_file(OUTPUTS_DIR / "step2_segments.geojson").to_crs(utm_crs)
    places_utm = gpd.read_parquet(CACHE_DIR / "step3" / "places.parquet").to_crs(utm_crs)
    junctions_utm = gpd.read_parquet(CACHE_DIR / "step3" / "junctions.parquet").to_crs(utm_crs)
    pois_osm = gpd.read_parquet(CACHE_DIR / "step3" / "pois_osm.parquet").to_crs(utm_crs)
    pois_ovt = gpd.read_parquet(CACHE_DIR / "step3" / "pois_overture.parquet").to_crs(utm_crs)

    p1 = pois_osm[["name", "geometry"]].rename(columns={"name": "poi_name"})
    p2 = pois_ovt[["primary_name", "geometry"]].rename(columns={"primary_name": "poi_name"})
    pois_all_utm = gpd.GeoDataFrame(
        pd.concat([p1, p2], ignore_index=True), geometry="geometry", crs=utm_crs
    )

    raw_df = pd.read_csv(VALIDATION_DIR / "raw_findings.csv", dtype=str).fillna("")
    bs_df = pd.read_csv(VALIDATION_DIR / "blackspot_names.csv", dtype=str).fillna("")

    geocode_cache = _load_geocode_cache()
    last_call_ts = [0.0]

    review_rows: list[dict[str, Any]] = []
    crash_seq = 1
    for _, row in raw_df.iterrows():
        geo = _resolve_one_phrase(
            row["place_phrase"],
            places_utm,
            junctions_utm,
            pois_all_utm,
            ref_line_utm,
            segments_utm,
            utm_crs,
            geocode_cache,
            last_call_ts,
            is_blackspot=False,
        )
        review_rows.append(
            {
                "event_id": f"CR_{crash_seq:03d}",
                "list_type": "crash",
                "event_date": row["event_date"],
                "severity": row["severity"],
                "fatalities": row["fatalities"],
                "injured": row["injured"],
                "source_name": row["source_name"],
                "source_url": row["source_url"],
                "place_phrase": row["place_phrase"],
                **geo,
                "human_ok": "",
                "human_note": "",
            }
        )
        crash_seq += 1

    bs_seq = 1
    for _, row in bs_df.iterrows():
        # Skip attempting Nominatim on explicit out-of-corridor guesses only if already tagged "no"?
        # Task 3 says decide later in geocoding, so run the same matcher on all blackspots!
        geo = _resolve_one_phrase(
            row["name"],
            places_utm,
            junctions_utm,
            pois_all_utm,
            ref_line_utm,
            segments_utm,
            utm_crs,
            geocode_cache,
            last_call_ts,
            is_blackspot=True,
        )
        review_rows.append(
            {
                "event_id": f"BS_{bs_seq:03d}",
                "list_type": "blackspot",
                "event_date": "",
                "severity": "",
                "fatalities": "",
                "injured": "",
                "source_name": row["source_name"],
                "source_url": row["source_url"],
                "place_phrase": row["name"],
                **geo,
                "human_ok": "",
                "human_note": row["notes_short"],
            }
        )
        bs_seq += 1

    # Sort resolved A/B rows by dist_along_route_km; put unresolved/ambiguous/C at bottom.
    resolved_ab = [
        r
        for r in review_rows
        if r["status"] == "resolved" and r["location_precision"] in {"A", "B"}
    ]
    bottom = [
        r
        for r in review_rows
        if not (r["status"] == "resolved" and r["location_precision"] in {"A", "B"})
    ]
    resolved_ab.sort(key=lambda r: float(r["dist_along_route_km"]))
    ordered = resolved_ab + bottom

    review_path = VALIDATION_DIR / "crash_reference_REVIEW.csv"
    with review_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_COLUMNS)
        writer.writeheader()
        writer.writerows(ordered)

    crashes = [r for r in ordered if r["list_type"] == "crash"]
    blackspots = [r for r in ordered if r["list_type"] == "blackspot"]
    stats = {
        "total_rows": len(ordered),
        "crash_total": len(crashes),
        "crash_A": sum(1 for r in crashes if r["status"] == "resolved" and r["location_precision"] == "A"),
        "crash_B": sum(1 for r in crashes if r["status"] == "resolved" and r["location_precision"] == "B"),
        "crash_C": sum(1 for r in crashes if r["location_precision"] == "C"),
        "crash_ambiguous": sum(1 for r in crashes if r["status"] == "ambiguous"),
        "crash_unresolved": sum(1 for r in crashes if r["status"] == "unresolved" and r["location_precision"] != "C"),
        "blackspot_total": len(blackspots),
        "blackspot_resolved": sum(1 for r in blackspots if r["status"] == "resolved"),
        "blackspot_unresolved": sum(1 for r in blackspots if r["status"] != "resolved"),
    }
    return review_path, stats


if __name__ == "__main__":
    out_path, summary = build_review_file()
    print(f"Wrote {out_path}")
    for k, v in summary.items():
        print(f"  {k}: {v}")
