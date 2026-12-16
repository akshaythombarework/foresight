"""Overture Maps release detection and feature download helpers."""

from __future__ import annotations

import re
import time
from typing import Any

import geopandas as gpd
import overturemaps
import overturemaps.core
import pandas as pd
import requests

_CACHED_RELEASE: str | None = None

BUILDING_COLUMNS = [
    "id",
    "class",
    "subtype",
    "height",
    "num_floors",
    "source_dataset",
    "confidence",
    "geometry",
]

PLACE_COLUMNS = [
    "id",
    "primary_name",
    "primary_category",
    "confidence",
    "geometry",
]


def get_latest_overture_release() -> str:
    """Resolve the current Overture Maps release version from docs.overturemaps.org."""
    global _CACHED_RELEASE
    if _CACHED_RELEASE is not None:
        return _CACHED_RELEASE

    try:
        resp = requests.get(
            "https://docs.overturemaps.org/release/latest/",
            timeout=20,
            allow_redirects=True,
        )
        resp.raise_for_status()
        matches = re.findall(r"20\d{2}-\d{2}-\d{2}\.\d+", resp.text)
        if matches:
            _CACHED_RELEASE = sorted(set(matches))[-1]
            return _CACHED_RELEASE
    except Exception:
        pass

    _CACHED_RELEASE = overturemaps.core.get_latest_release()
    return _CACHED_RELEASE


def _first_source_info(sources_val: Any) -> tuple[str | None, float | None]:
    """Extract (dataset_name, confidence) from the first entry in Overture sources."""
    if sources_val is None or (isinstance(sources_val, float) and pd.isna(sources_val)):
        return None, None
    try:
        entries = list(sources_val)
    except TypeError:
        return None, None
    if not entries:
        return None, None

    first = entries[0]
    if not isinstance(first, dict):
        return None, None
    dataset = first.get("dataset")
    conf = first.get("confidence")
    conf_val = float(conf) if conf is not None and not pd.isna(conf) else None
    return (str(dataset).strip() if dataset else None), conf_val


def _extract_primary_name(names_val: Any) -> str | None:
    """Extract primary name string from Overture names struct."""
    if not isinstance(names_val, dict):
        return None
    primary = names_val.get("primary")
    return str(primary).strip() if primary else None


def _extract_primary_category(row: pd.Series) -> str | None:
    """Extract primary category from taxonomy/categories/basic_category across schemas."""
    for field in ("taxonomy", "categories"):
        val = row.get(field)
        if isinstance(val, dict) and val.get("primary"):
            return str(val["primary"]).strip()
    basic = row.get("basic_category")
    if basic is not None and not pd.isna(basic):
        text = str(basic).strip()
        if text:
            return text
    return None


def _empty_gdf(columns: list[str]) -> gpd.GeoDataFrame:
    """Return an empty WGS84 GeoDataFrame with fixed columns."""
    return gpd.GeoDataFrame(columns=columns, geometry="geometry", crs="EPSG:4326")


def _download_with_retries(
    overture_type: str,
    bbox: tuple[float, float, float, float],
    release: str | None = None,
    retries: int = 3,
    wait_seconds: float = 2.0,
) -> gpd.GeoDataFrame:
    """Download an Overture feature type for a bbox with retry backoff."""
    rel = release or get_latest_overture_release()
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            gdf = overturemaps.geodataframe(
                overture_type,
                bbox=bbox,
                release=rel,
                connect_timeout=20,
                request_timeout=45,
            )
            if gdf is None or gdf.empty:
                return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
            if gdf.crs is None:
                gdf = gdf.set_crs("EPSG:4326")
            return gdf
        except Exception as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(wait_seconds * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def fetch_overture_buildings(
    bbox: tuple[float, float, float, float],
    release: str | None = None,
    retries: int = 3,
) -> gpd.GeoDataFrame:
    """Download Overture buildings inside bbox and keep clean scalar fields."""
    raw = _download_with_retries(
        overture_type="building",
        bbox=bbox,
        release=release,
        retries=retries,
    )
    if raw.empty:
        return _empty_gdf(BUILDING_COLUMNS)

    source_pairs = raw["sources"].apply(_first_source_info) if "sources" in raw.columns else [(None, None)] * len(raw)
    out = pd.DataFrame(
        {
            "id": raw["id"].astype(str) if "id" in raw.columns else [None] * len(raw),
            "class": raw["class"].where(raw["class"].notna(), None) if "class" in raw.columns else None,
            "subtype": raw["subtype"].where(raw["subtype"].notna(), None) if "subtype" in raw.columns else None,
            "height": pd.to_numeric(raw["height"], errors="coerce") if "height" in raw.columns else None,
            "num_floors": pd.to_numeric(raw["num_floors"], errors="coerce") if "num_floors" in raw.columns else None,
            "source_dataset": [pair[0] for pair in source_pairs],
            "confidence": [pair[1] for pair in source_pairs],
        }
    )
    return gpd.GeoDataFrame(out, geometry=raw.geometry.values, crs=raw.crs or "EPSG:4326")


def fetch_overture_places(
    bbox: tuple[float, float, float, float],
    release: str | None = None,
    retries: int = 3,
) -> gpd.GeoDataFrame:
    """Download Overture places inside bbox and keep clean scalar fields."""
    raw = _download_with_retries(
        overture_type="place",
        bbox=bbox,
        release=release,
        retries=retries,
    )
    if raw.empty:
        return _empty_gdf(PLACE_COLUMNS)

    out = pd.DataFrame(
        {
            "id": raw["id"].astype(str) if "id" in raw.columns else [None] * len(raw),
            "primary_name": raw["names"].apply(_extract_primary_name) if "names" in raw.columns else None,
            "primary_category": raw.apply(_extract_primary_category, axis=1),
            "confidence": pd.to_numeric(raw["confidence"], errors="coerce") if "confidence" in raw.columns else None,
        }
    )
    return gpd.GeoDataFrame(out, geometry=raw.geometry.values, crs=raw.crs or "EPSG:4326")
