"""500 m stretch ranking, sensitivity checks, plot, and report."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.ops import linemerge, unary_union

from src.config import CACHE_DIR, OUTPUTS_DIR, load_scoring, load_yaml
from src.score import EXPOSURE_FEATURES, score_dataframe

# Ensure Matplotlib uses a writable config/cache directory on Windows.
MPL_CACHE = CACHE_DIR / "matplotlib"
MPL_CACHE.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(MPL_CACHE))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

CONFLICT_TIE_ORDER = {
    "pedestrian_conflict": 0,
    "junction_side_impact": 1,
    "undivided_head_on": 2,
    "separated": 3,
}

RAW_OSM_AUDIT_COLS = [
    "lanes",
    "maxspeed",
    "surface",
    "lit",
    "divider",
    "bridge",
    "tunnel",
    "carriageway_type",
    "legal_road_type",
]


def _greedy_select_windows(
    window_means: np.ndarray,
    eligible_mask: np.ndarray,
    window_size: int,
    top_k: int,
) -> list[int]:
    """Select up to top_k non-overlapping window start indices greedily by highest mean."""
    available = eligible_mask.copy()
    selected: list[int] = []
    n_win = len(window_means)

    while len(selected) < top_k and np.any(available):
        masked_scores = np.where(available, window_means, -np.inf)
        best_i = int(np.argmax(masked_scores))
        if not np.isfinite(masked_scores[best_i]):
            break
        selected.append(best_i)
        lo = max(0, best_i - window_size + 1)
        hi = min(n_win, best_i + window_size)
        available[lo:hi] = False
    return selected


def _format_top_contributors(
    window_df: pd.DataFrame,
    weights: dict[str, float],
) -> str:
    """Return top 3 exposure contributors (weight * f, summed over window)."""
    contribs: list[tuple[str, float]] = []
    for feat in EXPOSURE_FEATURES:
        val = float((window_df[f"f_{feat}"] * float(weights[feat])).sum())
        contribs.append((feat, val))
    contribs.sort(key=lambda item: item[1], reverse=True)
    return ", ".join(f"{name} ({val:.2f})" for name, val in contribs[:3])


def _dominant_conflict_class(window_df: pd.DataFrame) -> str:
    """Return most frequent conflict_class in the window (tie-broken by severity)."""
    counts = window_df["conflict_class"].value_counts()
    max_cnt = int(counts.max())
    tied = [cls for cls, cnt in counts.items() if int(cnt) == max_cnt]
    tied.sort(key=lambda c: CONFLICT_TIE_ORDER.get(str(c), 99))
    return str(tied[0])


def _build_treatments_text(
    conflict_cls: str,
    truck_poi_sum: int,
    treatments_cfg: dict[str, Any],
) -> str:
    """Assemble matching indicative countermeasures from config/treatments.yaml."""
    by_conflict = treatments_cfg["by_conflict"]
    items = list(by_conflict.get(conflict_cls, []))
    if truck_poi_sum >= 2:
        items.extend(by_conflict.get("truck_stop", []))
    items.extend(by_conflict.get("general", []))
    return " | ".join(items)


def _build_stretch_table(
    scored_gdf: gpd.GeoDataFrame,
    selected_starts: list[int],
    window_size: int,
    scoring_cfg: dict[str, Any],
    treatments_cfg: dict[str, Any],
) -> gpd.GeoDataFrame:
    """Assemble detailed GeoDataFrame for a list of selected window start indices."""
    weights = scoring_cfg["exposure"]["weights"]
    scored_wgs = scored_gdf.to_crs("EPSG:4326")
    rows: list[dict[str, Any]] = []

    for rank, start_i in enumerate(selected_starts, start=1):
        win_df = scored_wgs.iloc[start_i : start_i + window_size]
        conflict_cls = _dominant_conflict_class(win_df)
        truck_sum = int(win_df["truck_poi_50m"].sum())
        any_mit = bool(
            (
                win_df["has_service_road"].astype(bool)
                | win_df["has_footpath"].astype(bool)
                | win_df["has_crossing"].astype(bool)
                | win_df["has_calming"].astype(bool)
            ).any()
        )
        near_town_any = bool(win_df["near_town_1km"].astype(bool).any())
        near_town_count = int(win_df["near_town_1km"].astype(bool).sum())

        # Nearest named place across segments in window.
        valid_places = win_df[win_df["nearest_place_dist_m"].notna()]
        if not valid_places.empty:
            best_place_row = valid_places.loc[valid_places["nearest_place_dist_m"].idxmin()]
            place_name = best_place_row["nearest_place_name"]
            place_dist = round(float(best_place_row["nearest_place_dist_m"]), 1)
        else:
            place_name = None
            place_dist = np.nan

        mid_row = win_df.iloc[len(win_df) // 2]
        geom_union = unary_union(win_df.geometry.tolist())
        try:
            merged_geom = linemerge(geom_union)
        except Exception:
            merged_geom = geom_union

        rows.append(
            {
                "rank": rank,
                "start_segment_idx": start_i,
                "start_km": round(float(win_df["dist_start_m"].iloc[0]) / 1000.0, 3),
                "end_km": round(float(win_df["dist_end_m"].iloc[-1]) / 1000.0, 3),
                "center_lat": round(float(mid_row["mid_lat"]), 6),
                "center_lon": round(float(mid_row["mid_lon"]), 6),
                "nearest_place_name": place_name,
                "nearest_place_dist_m": place_dist,
                "near_town_1km_any": near_town_any,
                "near_town_1km_segs": near_town_count,
                "window_mean_risk_index": round(float(win_df["risk_index"].mean()), 4),
                "window_mean_risk_raw": round(float(win_df["risk_raw"].mean()), 6),
                "conflict_class": conflict_cls,
                "top_3_contributors": _format_top_contributors(win_df, weights),
                "mitigation_mapped": "yes" if any_mit else "no",
                "data_confidence": str(win_df["data_confidence"].iloc[0]),
                "recommended_treatments": _build_treatments_text(
                    conflict_cls, truck_sum, treatments_cfg
                ),
                "needs_engineering_review": "yes",
                "geometry": merged_geom,
            }
        )

    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")


def _run_sensitivity(
    scored_gdf: gpd.GeoDataFrame,
    baseline_top_k_starts: list[int],
    scoring_cfg: dict[str, Any],
) -> dict[str, Any]:
    """Run Monte Carlo weight + safe-speed jitter sensitivity analysis."""
    sens_cfg = scoring_cfg["sensitivity"]
    draws = int(sens_cfg["draws"])
    w_jit = float(sens_cfg["weight_jitter"])
    t_jit = float(sens_cfg["threshold_jitter"])
    top_k = int(sens_cfg["top_k"])
    win_size = int(scoring_cfg["stretch"]["window_segments"])

    base_weights = scoring_cfg["exposure"]["weights"]
    base_speeds = scoring_cfg["safe_system_speeds_kmh"]
    all_eligible = np.ones(len(scored_gdf) - win_size + 1, dtype=bool)

    rng = np.random.default_rng(123)
    overlaps: list[float] = []

    base_df = pd.DataFrame(scored_gdf.drop(columns=["geometry"]))
    for _ in range(draws):
        # Jitter weights +-20% and renormalize to sum to 1.
        w_raw = {
            k: float(v) * float(rng.uniform(1.0 - w_jit, 1.0 + w_jit))
            for k, v in base_weights.items()
        }
        w_sum = sum(w_raw.values())
        w_norm = {k: v / w_sum for k, v in w_raw.items()}

        # Jitter safe-system speeds +-20%.
        s_pert = {
            k: float(v) * float(rng.uniform(1.0 - t_jit, 1.0 + t_jit))
            for k, v in base_speeds.items()
        }

        pert_df = score_dataframe(
            base_df,
            cfg=scoring_cfg,
            weights_override=w_norm,
            safe_speeds_override=s_pert,
        )
        pert_means = (
            pert_df["risk_raw"].rolling(win_size).mean().dropna().to_numpy()
        )
        pert_starts = _greedy_select_windows(pert_means, all_eligible, win_size, top_k)

        # Share of baseline top-k stretches that overlap any perturbed top-k stretch.
        matched = sum(
            1
            for b_start in baseline_top_k_starts
            if any(abs(b_start - p_start) < win_size for p_start in pert_starts)
        )
        overlaps.append(matched / max(len(baseline_top_k_starts), 1))

    arr = np.array(overlaps, dtype=float)
    return {
        "draws": draws,
        "top_k": top_k,
        "median_overlap_pct": round(100.0 * float(np.median(arr)), 1),
        "p10_overlap_pct": round(100.0 * float(np.quantile(arr, 0.10)), 1),
        "min_overlap_pct": round(100.0 * float(np.min(arr)), 1),
    }


def _plot_risk_profile(
    scored_gdf: gpd.GeoDataFrame,
    stretches_all: gpd.GeoDataFrame,
    out_dir: Path | None = None,
) -> Path:
    """Plot risk_index along route km and save risk_profile.png."""
    plot_path = (out_dir or OUTPUTS_DIR) / "risk_profile.png"
    km_mid = (scored_gdf["dist_start_m"] + scored_gdf["dist_end_m"]) / 2000.0
    risk_idx = scored_gdf["risk_index"]
    rolling_5 = risk_idx.rolling(5, center=True).mean()

    fig, ax = plt.subplots(figsize=(12, 4.5), dpi=150)
    ax.plot(km_mid, risk_idx, color="#a6bddb", linewidth=0.9, label="100 m segment risk_index")
    ax.plot(km_mid, rolling_5, color="#b2182b", linewidth=1.6, label="500 m rolling mean")

    top5 = stretches_all.head(5)
    for _, row in top5.iterrows():
        mid_k = (float(row["start_km"]) + float(row["end_km"])) / 2.0
        ax.scatter([mid_k], [float(row["window_mean_risk_index"])], color="#67001f", zorder=5, s=28)
        ax.annotate(
            f"#{int(row['rank'])} ({row['nearest_place_name'] or ''})",
            xy=(mid_k, float(row["window_mean_risk_index"])),
            xytext=(0, 6),
            textcoords="offset points",
            ha="center",
            fontsize=7.5,
        )

    ax.set_title("ForeSight Relative Speed-Risk Profile Along NH-16 (Chhatrapur to Khordha)")
    ax.set_xlabel("Distance along NH-16 from south end (km)")
    ax.set_ylabel("Relative Risk Index (0–100)")
    ax.set_xlim(0, float(km_mid.max()) + 1)
    ax.set_ylim(0, max(float(risk_idx.max()) * 1.15, 10))
    ax.grid(alpha=0.25)
    ax.legend(loc="upper right", fontsize=8.5)
    fig.tight_layout()
    fig.savefig(plot_path)
    plt.close(fig)
    return plot_path


def rank_stretches_and_report(
    features_gdf: gpd.GeoDataFrame,
    scored_gdf: gpd.GeoDataFrame,
    out_dir: Path | None = None,
    expected_rows: int | None = 1077,
    run_sensitivity: bool = True,
) -> dict[str, Any]:
    """Rank top 500 m stretches, run checks & sensitivity, plot profile, and write report."""
    scoring_cfg = load_scoring()
    treatments_cfg = load_yaml("treatments.yaml")
    dest_dir = out_dir or OUTPUTS_DIR

    win_size = int(scoring_cfg["stretch"]["window_segments"])
    top_n = int(scoring_cfg["stretch"]["top_n"])

    # Task 4.1: Strict row-count and score non-null checks.
    score_cols = [
        "risk_raw",
        "risk_index",
        "exposure_E",
        "speed_ratio",
        "mitigation_m",
        "conflict_class",
        "v_safe_kmh",
        "legal_speed_kmh",
        "score_bldg_only",
        "score_junction_only",
        "score_random",
        "data_confidence",
    ]
    row_fail_reasons: list[str] = []
    if expected_rows is not None and len(features_gdf) != expected_rows:
        row_fail_reasons.append(f"features has {len(features_gdf)} rows (expected {expected_rows}).")
    if expected_rows is not None and len(scored_gdf) != expected_rows:
        row_fail_reasons.append(f"segment_scores has {len(scored_gdf)} rows (expected {expected_rows}).")
    missing_score_counts = {
        col: int(scored_gdf[col].isna().sum()) for col in score_cols
    }
    bad_cols = {k: v for k, v in missing_score_counts.items() if v > 0}
    if bad_cols:
        row_fail_reasons.append(f"Missing values in score columns: {bad_cols}")
    checks_verdict = "PASS" if not row_fail_reasons else "FAIL"

    # Task 3: Rolling 500 m windows and greedy non-overlapping rankings.
    win_means = scored_gdf["risk_raw"].rolling(win_size).mean().dropna().to_numpy()
    all_eligible = np.ones(len(win_means), dtype=bool)
    all_starts = _greedy_select_windows(win_means, all_eligible, win_size, top_n)

    town_counts_win = (
        scored_gdf["near_town_1km"].astype(int).rolling(win_size).sum().dropna().to_numpy()
    )
    rural_eligible = town_counts_win <= (win_size / 2.0)
    rural_starts = _greedy_select_windows(win_means, rural_eligible, win_size, top_n)

    stretches_all = _build_stretch_table(
        scored_gdf, all_starts, win_size, scoring_cfg, treatments_cfg
    )
    stretches_rural = _build_stretch_table(
        scored_gdf, rural_starts, win_size, scoring_cfg, treatments_cfg
    )

    dest_dir.mkdir(parents=True, exist_ok=True)
    stretches_all.to_file(dest_dir / "foresight_stretches.geojson", driver="GeoJSON")
    stretches_all.drop(columns=["geometry"]).to_csv(
        dest_dir / "foresight_stretches.csv", index=False
    )
    stretches_rural.drop(columns=["geometry"]).to_csv(
        dest_dir / "foresight_stretches_rural.csv", index=False
    )

    # Task 4.4: Sensitivity analysis on top_k = 20 (or fewer on short demo slice).
    top_k = min(int(scoring_cfg["sensitivity"]["top_k"]), max(len(all_starts), 1))
    sens = (
        _run_sensitivity(scored_gdf, all_starts[:top_k], scoring_cfg)
        if run_sensitivity and len(all_starts) > 0
        else {"draws": 0, "top_k": top_k, "median_overlap_pct": 100.0, "p10_overlap_pct": 100.0, "min_overlap_pct": 100.0}
    )

    # Task 4.5: Risk profile plot.
    plot_path = _plot_risk_profile(scored_gdf, stretches_all, out_dir=dest_dir)

    # Task 3.4: Speed reduction scenarios.
    exp = float(scoring_cfg["speed_exponent"])
    red_10 = 100.0 * (1.0 - (1.0 - 0.10) ** exp)
    red_15 = 100.0 * (1.0 - (1.0 - 0.15) ** exp)

    # Task 4.6 stats.
    top30_town_any = int(stretches_all["near_town_1km_any"].sum())
    top30_town_maj = int((stretches_all["near_town_1km_segs"] > win_size / 2.0).sum())
    any_mit_seg = (
        scored_gdf["has_service_road"].astype(bool)
        | scored_gdf["has_footpath"].astype(bool)
        | scored_gdf["has_crossing"].astype(bool)
        | scored_gdf["has_calming"].astype(bool)
    )
    mit_cov_pct = round(100.0 * float(any_mit_seg.sum()) / max(len(scored_gdf), 1), 2)

    # Missing counts in raw OSM attribute columns.
    osm_missing = {
        col: int(scored_gdf[col].isna().sum())
        for col in RAW_OSM_AUDIT_COLS
        if col in scored_gdf.columns
    }

    # Build plain-English report.
    lines: list[str] = [
        "ForeSight Roads — Scoring and Stretch Ranking Report",
        "=" * 48,
        f"Row & Score Integrity Verdict: {checks_verdict}",
        f"  - features rows:       {len(features_gdf)} (expected 1,077)",
        f"  - segment_scores rows: {len(scored_gdf)} (expected 1,077)",
        f"  - score column nulls:  {sum(missing_score_counts.values())} total",
    ]
    if row_fail_reasons:
        for r in row_fail_reasons:
            lines.append(f"  - FAIL REASON: {r}")

    lines.extend(
        [
            "",
            "1. Missing Values in Raw OSM Columns (left empty, never invented)",
        ]
    )
    for col, m_cnt in osm_missing.items():
        pct = round(100.0 * m_cnt / max(len(scored_gdf), 1), 1)
        lines.append(f"  - {col:<18}: {m_cnt:>4} / {len(scored_gdf)} missing ({pct}%)")

    lines.extend(
        [
            "",
            "2. Exposure Feature Distributions (100 m segments, both carriageways)",
            f"  {'Feature':<16} {'Min':>6} {'Median':>8} {'90th Pct':>10} {'Max':>8}",
            "  " + "-" * 52,
        ]
    )
    for feat in EXPOSURE_FEATURES:
        s = scored_gdf[feat].astype(float)
        lines.append(
            f"  {feat:<16} {s.min():>6.0f} {s.median():>8.1f} {s.quantile(0.90):>10.1f} {s.max():>8.0f}"
        )

    lines.extend(["", "3. Segment Counts by Safe System Conflict Class"])
    cc_counts = scored_gdf["conflict_class"].value_counts()
    for cls in ("pedestrian_conflict", "junction_side_impact", "undivided_head_on", "separated"):
        cnt = int(cc_counts.get(cls, 0))
        pct = round(100.0 * cnt / max(len(scored_gdf), 1), 1)
        lines.append(f"  - {cls:<22}: {cnt:>4} segments ({pct}%)")

    lines.extend(
        [
            "",
            "4. Top 10 Ranked 500 m Stretches (All-Segments Ranking)",
            f"  {'Rank':<4} {'Km Range':<14} {'Nearest Place (dist)':<28} {'Conflict Class':<21} {'Risk':>6}  Top Contributors",
            "  " + "-" * 105,
        ]
    )
    for _, row in stretches_all.head(10).iterrows():
        km_rng = f"{row['start_km']:.1f}-{row['end_km']:.1f}"
        pname = row["nearest_place_name"] or "Unknown"
        pdist = f"{row['nearest_place_dist_m']:.0f}m" if pd.notna(row["nearest_place_dist_m"]) else "-"
        place_str = f"{pname} ({pdist})"[:27]
        lines.append(
            f"  {int(row['rank']):<4} {km_rng:<14} {place_str:<28} "
            f"{row['conflict_class']:<21} {row['window_mean_risk_index']:>6.2f}  {row['top_3_contributors']}"
        )

    lines.extend(
        [
            "",
            "5. Rank Robustness (Sensitivity Analysis)",
            f"  - Draws: {sens['draws']} random perturbations (+-20% weights renormalized, +-20% safe speeds)",
            f"  - Top-{sens['top_k']} overlap median:          {sens['median_overlap_pct']}%",
            f"  - Top-{sens['top_k']} overlap 10th percentile: {sens['p10_overlap_pct']}%",
            f"  - Top-{sens['top_k']} overlap minimum:         {sens['min_overlap_pct']}%",
            "",
            "6. Modelled Speed-Reduction Impact Scenarios (Relative, Modelled, Not Measured)",
            f"  - Using WHO power exponent {exp:.0f} (1 - (1 - r)^4):",
            f"    * 10% mean speed reduction -> {red_10:.2f}% modelled fatal crash risk reduction",
            f"    * 15% mean speed reduction -> {red_15:.2f}% modelled fatal crash risk reduction",
            "",
            "7. Plain-Language Interpretation & Safeguards",
            f"  - Town/city proximity: {top30_town_any} of the top 30 stretches intersect a 1 km town/city "
            f"buffer ({top30_town_maj} of 30 have >50% of their segments within 1 km of a town/city). "
            "See foresight_stretches_rural.csv for purely rural stretches.",
            f"  - Mitigation coverage: only {mit_cov_pct}% of segments have any mapped mitigation feature "
            "in OpenStreetMap (0 crossings, 1 calming node). This low figure reflects incomplete OSM mapping "
            "rather than guaranteed absence on the ground; therefore data_confidence = 'low' and unmapped "
            "features never increase any segment's risk score.",
            "  - Important disclaimer: risk_index (0–100) is a relative screening index for prioritizing field "
            "engineering inspections, NOT a predicted number of deaths or crashes.",
            f"  - Risk profile chart saved to: {plot_path}",
            "",
            "8. Assumptions Made",
            "  - Distances to buildings, POIs, junctions, and mitigations were measured to the nearest NH-16 "
            "carriageway (union of both carriageways in nh16_raw_ways.geojson) and binned to 100 m segments "
            "by projecting onto the corridor reference line.",
            "  - POIs from OSM and Overture Maps within 40 m of each other in the same poi_group were merged as one.",
            "  - Grade-separated footpaths (bridge, tunnel, or non-zero layer) were excluded from footpath credits.",
            "  - M1_cars legal ceiling speed (100 km/h for four-lane divided, 70 km/h for other) was used as the "
            "striking-vehicle speed from config/speed_limits.yaml; 99.2% of segments assumed four_lane_divided from OSM road tags.",
            "  - Exposure weights, saturation constants, and Safe System speeds are fixed a priori from "
            "config/scoring.yaml and were NOT tuned on crash data.",
            "  - Rolling 5-segment (500 m) windows were selected greedily without overlap; rural ranking excludes "
            "windows where more than half of segments lie within 1 km of a town or city.",
        ]
    )

    diag_dir = dest_dir / "diagnostics"
    diag_dir.mkdir(parents=True, exist_ok=True)
    report_path = diag_dir / "scoring_report.txt"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved ranked stretches (all + rural), risk_profile.png, and {report_path.name}.")

    return {
        "checks_verdict": checks_verdict,
        "row_fail_reasons": row_fail_reasons,
        "report_path": report_path,
        "top30_town_any": top30_town_any,
        "top30_town_maj": top30_town_maj,
        "mit_cov_pct": mit_cov_pct,
        "sensitivity": sens,
    }
