"""Safe-system risk scoring for 100 m highway segments."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd

from src.config import OUTPUTS_DIR, load_scoring

EXPOSURE_FEATURES = [
    "bldg_30m",
    "frontage_10m",
    "ped_poi_50m",
    "junctions_50m",
    "truck_poi_50m",
]


def compute_exposure_components(
    df: pd.DataFrame,
    weights: dict[str, float],
    saturation_k: dict[str, float],
) -> tuple[pd.DataFrame, pd.Series]:
    """Compute saturated exposure features f = 1 - exp(-x / k) and weighted sum E."""
    f_cols: dict[str, pd.Series] = {}
    exposure_e = pd.Series(0.0, index=df.index, dtype=float)
    for feat in EXPOSURE_FEATURES:
        k = float(saturation_k[feat])
        f_vals = 1.0 - np.exp(-df[feat].astype(float) / k)
        f_cols[f"f_{feat}"] = f_vals
        exposure_e = exposure_e + float(weights[feat]) * f_vals
    return pd.DataFrame(f_cols, index=df.index), exposure_e


def assign_conflict_class(
    df: pd.DataFrame,
    conflict_rules: dict[str, Any],
) -> pd.Series:
    """Assign each segment's Safe System conflict class from exposure and carriageway."""
    ped_rules = conflict_rules["pedestrian_conflict_if"]
    junc_rules = conflict_rules["junction_side_impact_if"]

    is_ped = (df["bldg_30m"] >= ped_rules["bldg_30m_at_least"]) | (
        df["ped_poi_50m"] >= ped_rules["ped_poi_50m_at_least"]
    )
    is_junc = df["junctions_50m"] >= junc_rules["junctions_50m_at_least"]
    is_single = df["carriageway_type"].fillna("").str.lower() == "single"

    return pd.Series(
        np.select(
            [is_ped, is_junc, is_single],
            [
                "pedestrian_conflict",
                "junction_side_impact",
                "undivided_head_on",
            ],
            default="separated",
        ),
        index=df.index,
        dtype=object,
    )


def compute_mitigation_factor(
    df: pd.DataFrame,
    mitigation_cfg: dict[str, Any],
) -> pd.Series:
    """Compute mitigation credit m in [0, max_total] from mapped OSM features only."""
    m = pd.Series(0.0, index=df.index, dtype=float)
    m = m + df["has_service_road"].astype(bool).astype(float) * float(mitigation_cfg["service_road"])
    m = m + df["has_footpath"].astype(bool).astype(float) * float(mitigation_cfg["footpath"])
    m = m + df["has_crossing"].astype(bool).astype(float) * float(mitigation_cfg["crossing"])
    m = m + df["has_calming"].astype(bool).astype(float) * float(mitigation_cfg["traffic_calming"])
    return np.minimum(m, float(mitigation_cfg["max_total"]))


def score_dataframe(
    df: pd.DataFrame,
    cfg: dict[str, Any] | None = None,
    weights_override: dict[str, float] | None = None,
    safe_speeds_override: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Score segment DataFrame using fixed or perturbed scoring parameters."""
    scoring = cfg or load_scoring()
    weights = weights_override or scoring["exposure"]["weights"]
    saturation_k = scoring["exposure"]["saturation_k"]
    safe_speeds = safe_speeds_override or scoring["safe_system_speeds_kmh"]
    exponent = float(scoring["speed_exponent"])
    cap = float(scoring["speed_ratio_cap"])

    f_df, exposure_e = compute_exposure_components(df, weights, saturation_k)
    conflict_class = assign_conflict_class(df, scoring["conflict_rules"])
    v_safe = conflict_class.map(safe_speeds).astype(float)

    ratio_linear = np.minimum(df["legal_speed_kmh"].astype(float) / v_safe, cap)
    speed_ratio = np.power(ratio_linear, exponent)

    mitigation_m = compute_mitigation_factor(df, scoring["mitigation_credit"])
    risk_raw = exposure_e * speed_ratio * (1.0 - mitigation_m)
    max_raw = 1.0 * (cap**exponent)
    risk_index = 100.0 * risk_raw / max_raw

    out = df.copy()
    for col in f_df.columns:
        out[col] = np.round(f_df[col], 6)
    out["exposure_E"] = np.round(exposure_e, 6)
    out["conflict_class"] = conflict_class
    out["v_safe_kmh"] = np.round(v_safe, 2)
    out["speed_ratio"] = np.round(speed_ratio, 4)
    out["mitigation_m"] = np.round(mitigation_m, 4)
    out["risk_raw"] = np.round(risk_raw, 6)
    out["risk_index"] = np.round(risk_index, 4)
    return out


def score_segments(
    features_gdf: gpd.GeoDataFrame | None = None,
    out_dir: Path | None = None,
) -> gpd.GeoDataFrame:
    """Compute segment risk scores, baseline comparisons, and data_confidence, and save."""
    cfg = load_scoring()
    dest_dir = out_dir or OUTPUTS_DIR
    segs = (
        features_gdf.copy()
        if features_gdf is not None
        else gpd.read_file(dest_dir / "features.geojson")
    )
    segs = segs.sort_values("dist_start_m").reset_index(drop=True)

    scored_df = score_dataframe(segs, cfg=cfg)
    scored_df["score_bldg_only"] = scored_df["f_bldg_30m"]
    scored_df["score_junction_only"] = scored_df["f_junctions_50m"]
    rng = np.random.default_rng(42)
    scored_df["score_random"] = np.round(rng.uniform(0.0, 1.0, size=len(scored_df)), 6)

    any_mitigation = (
        scored_df["has_service_road"].astype(bool)
        | scored_df["has_footpath"].astype(bool)
        | scored_df["has_crossing"].astype(bool)
        | scored_df["has_calming"].astype(bool)
    )
    mit_share_pct = 100.0 * float(any_mitigation.sum()) / max(len(scored_df), 1)
    confidence = "low" if mit_share_pct < 5.0 else "ok"
    scored_df["data_confidence"] = confidence

    scored_gdf = gpd.GeoDataFrame(scored_df, geometry="geometry", crs=segs.crs)
    dest_dir.mkdir(parents=True, exist_ok=True)
    scored_wgs = scored_gdf.to_crs("EPSG:4326")
    scored_wgs.to_file(dest_dir / "segment_scores.geojson", driver="GeoJSON")
    scored_wgs.drop(columns=["geometry"]).to_csv(
        dest_dir / "segment_scores.csv", index=False
    )

    print(
        f"Scored {len(scored_gdf)} segments. Corridor share with any mapped mitigation: "
        f"{mit_share_pct:.2f}% -> data_confidence = '{confidence}'."
    )
    return scored_gdf
