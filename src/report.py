"""Interactive Folium map generator for ForeSight Roads (outputs/map.html)."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import folium
import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString
from shapely.ops import linemerge, unary_union

from src.config import CACHE_DIR, OUTPUTS_DIR, PROJECT_ROOT, load_scoring

PALETTE_5 = ["#1a9641", "#a6d96a", "#fee08b", "#fdae61", "#d7191c"]

PLAIN_CONTRIB_NAMES = {
    "bldg_30m": "Buildings within 30 m",
    "frontage_10m": "Frontage buildings within 10 m",
    "ped_poi_50m": "Pedestrian POIs within 50 m",
    "junctions_50m": "Junctions within 50 m",
    "truck_poi_50m": "Truck-stop POIs within 50 m",
}


def _plain_why_flagged(top_3_text: str) -> str:
    """Translate raw feature contributor string into plain-language phrases."""
    out = str(top_3_text)
    for key, label in PLAIN_CONTRIB_NAMES.items():
        out = out.replace(key, label)
    return out


RISK_BANDS: list[tuple[str, float | None, str]] = [
    ("0 (no mapped exposure)", 0.0, PALETTE_5[0]),
    ("Above 0 – 2", 2.0, PALETTE_5[1]),
    ("2 – 8", 8.0, PALETTE_5[2]),
    ("8 – 15", 15.0, PALETTE_5[3]),
    ("Above 15", None, PALETTE_5[4]),
]


def _color_for_value(val: float) -> str:
    """Map risk_index value to one of the 5 fixed risk bands (green to red)."""
    for _, upper, color in RISK_BANDS:
        if upper is None or val <= upper:
            return color
    return PALETTE_5[-1]


def _band_shares(values: np.ndarray) -> list[tuple[str, str, int, float]]:
    """Compute segment count and percentage for each fixed risk_index band."""
    total = max(len(values), 1)
    shares: list[tuple[str, str, int, float]] = []
    prev_upper = -np.inf
    for label, upper, color in RISK_BANDS:
        if upper is None:
            cnt = int(np.sum(values > prev_upper))
        else:
            cnt = int(np.sum((values > prev_upper) & (values <= upper)))
            prev_upper = upper
        shares.append((label, color, cnt, round(100.0 * cnt / total, 2)))
    return shares


def _speed_pair_label(win_segs: pd.DataFrame) -> str:
    """Format typical legal speed vs Safe System speed for a stretch window."""
    if win_segs.empty:
        return "N/A"
    leg = float(win_segs["legal_speed_kmh"].mode().iloc[0])
    safe = float(win_segs["v_safe_kmh"].mode().iloc[0])
    return f"{leg:.0f} km/h vs {safe:.0f} km/h"


def _add_polyline(fg: folium.FeatureGroup, geom: Any, **kwargs: Any) -> None:
    """Add LineString or MultiLineString geometry to a Folium FeatureGroup."""
    if geom is None or geom.is_empty:
        return
    lines = [geom] if isinstance(geom, LineString) else list(geom.geoms)
    for ln in lines:
        coords = [(y, x) for x, y in ln.coords]
        folium.PolyLine(locations=coords, **kwargs).add_to(fg)


def _add_place_labels_layer(
    fmap: folium.Map,
    segs_wgs: gpd.GeoDataFrame,
    places_file: Path | None,
) -> None:
    """Add small grey DivIcon text labels for towns, cities, and villages within 2 km."""
    if places_file is None or not places_file.exists():
        return

    places = gpd.read_parquet(places_file)
    if places.empty or "place_type" not in places.columns or "name" not in places.columns:
        return

    if places.crs is None:
        places = places.set_crs("EPSG:4326")

    utm_crs = segs_wgs.estimate_utm_crs()
    corridor_utm = unary_union(segs_wgs.to_crs(utm_crs).geometry.tolist())
    places_utm = places.to_crs(utm_crs).copy()
    places_utm["dist_m"] = places_utm.geometry.distance(corridor_utm)

    keep = places_utm[
        places_utm["place_type"].isin(["city", "town", "village"])
        & (places_utm["dist_m"] <= 2000.0)
        & places_utm["name"].notna()
    ].copy()
    if keep.empty:
        return

    keep["name_key"] = keep["name"].astype(str).str.strip().str.lower()
    keep = (
        keep.sort_values("dist_m", kind="mergesort")
        .drop_duplicates(subset=["name_key"], keep="first")
        .to_crs("EPSG:4326")
    )

    labels_fg = folium.FeatureGroup(name="Place labels", show=True)
    for _, prow in keep.iterrows():
        pt = prow.geometry
        label = html.escape(str(prow["name"]).strip())
        is_major = prow["place_type"] in {"city", "town"}
        cls = "foresight-place-label foresight-place-major" if is_major else "foresight-place-label"
        folium.Marker(
            location=[pt.y, pt.x],
            icon=folium.DivIcon(
                icon_size=(0, 0),
                icon_anchor=(0, 0),
                html=f'<div class="{cls}">{label}</div>',
            ),
        ).add_to(labels_fg)
    labels_fg.add_to(fmap)


def build_map(
    out_dir: Path | None = None,
    include_validation: bool = True,
    places_path: Path | None = None,
) -> Path:
    """Create self-contained interactive map.html inside out_dir."""
    dest_dir = out_dir or OUTPUTS_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    map_path = dest_dir / "map.html"

    segs = gpd.read_file(dest_dir / "segment_scores.geojson").to_crs("EPSG:4326")
    segs = segs.sort_values("dist_start_m").reset_index(drop=True)
    stretches_all = gpd.read_file(dest_dir / "foresight_stretches.geojson").to_crs("EPSG:4326")
    rural_df = pd.read_csv(dest_dir / "foresight_stretches_rural.csv")

    scoring_cfg = load_scoring()
    win_size = int(scoring_cfg["stretch"]["window_segments"])

    center_lat = float(segs["mid_lat"].mean())
    center_lon = float(segs["mid_lon"].mean())
    fmap = folium.Map(location=[center_lat, center_lon], zoom_start=10, tiles=None)

    # Selectable basemaps: Plain offline background selected by default, tile layers off.
    blank_tile = (
        "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4"
        "2mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
    )
    folium.TileLayer(
        tiles=blank_tile,
        attr="Offline plain background",
        name="Plain",
        overlay=False,
        control=True,
        show=True,
    ).add_to(fmap)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        attr="Tiles &copy; Esri",
        name="Esri streets",
        overlay=False,
        control=True,
        show=False,
    ).add_to(fmap)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Tiles &copy; Esri",
        name="Esri satellite",
        overlay=False,
        control=True,
        show=False,
    ).add_to(fmap)
    folium.TileLayer(
        tiles="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        attr="&copy; OpenStreetMap contributors",
        name="OpenStreetMap",
        overlay=False,
        control=True,
        show=False,
    ).add_to(fmap)

    # 1. All segments colored green -> red by fixed risk_index bands.
    band_shares = _band_shares(segs["risk_index"].to_numpy(dtype=float))
    seg_layer = folium.FeatureGroup(name="All segments (risk_index)", show=True)
    for _, row in segs.iterrows():
        val = float(row["risk_index"])
        col = _color_for_value(val)
        pname = html.escape(str(row["nearest_place_name"] or "Unknown"))
        popup = (
            f"<div style='font-family:sans-serif;font-size:12px;'>"
            f"<b>Seg {row['segment_id']}</b> ({float(row['dist_start_m'])/1000:.2f}–{float(row['dist_end_m'])/1000:.2f} km)<br>"
            f"<b>Risk index:</b> {val:.2f} / 100<br>"
            f"<b>Conflict class:</b> {html.escape(str(row['conflict_class']))}<br>"
            f"<b>Speed (legal vs Safe System):</b> {float(row['legal_speed_kmh']):.0f} vs {float(row['v_safe_kmh']):.0f} km/h<br>"
            f"<b>Buildings 30m:</b> {int(row['bldg_30m'])} | <b>Junctions 50m:</b> {int(row['junctions_50m'])}<br>"
            f"<b>Nearest place:</b> {pname}</div>"
        )
        _add_polyline(
            seg_layer,
            row.geometry,
            color=col,
            weight=5,
            opacity=0.88,
            popup=folium.Popup(popup, max_width=280),
        )
    seg_layer.add_to(fmap)

    # 2. Top 15 stretches (rural ranking) with thick outlines and detailed popups.
    rural_top15 = rural_df.head(15)
    rural_layer = folium.FeatureGroup(name="Top 15 stretches (rural)", show=True)
    for _, rrow in rural_top15.iterrows():
        start_i = int(rrow["start_segment_idx"])
        win_segs = segs.iloc[start_i : start_i + win_size]
        geom_union = unary_union(win_segs.geometry.tolist())
        try:
            geom = linemerge(geom_union)
        except Exception:
            geom = geom_union

        why_txt = html.escape(_plain_why_flagged(str(rrow["top_3_contributors"])))
        spd_txt = _speed_pair_label(win_segs)
        measures_list = [
            m.strip() for m in str(rrow["recommended_treatments"]).split("|") if m.strip()
        ]
        measures_html = "".join(f"<li>{html.escape(m)}</li>" for m in measures_list)
        place_txt = html.escape(str(rrow["nearest_place_name"] or "Unknown"))
        popup_html = (
            f"<div style='font-family:sans-serif;font-size:12px;line-height:1.35;'>"
            f"<b>Rural Rank #{int(rrow['rank'])}</b> "
            f"({float(rrow['start_km']):.2f}–{float(rrow['end_km']):.2f} km)<br>"
            f"<b>Nearest place:</b> {place_txt}<br>"
            f"<b>Conflict class:</b> {html.escape(str(rrow['conflict_class']))}<br>"
            f"<b>Mean risk index:</b> {float(rrow['window_mean_risk_index']):.2f} / 100<br>"
            f"<b>Why flagged:</b> {why_txt}<br>"
            f"<b>Legal vs Safe System speed:</b> {spd_txt}<br>"
            f"<b>Mitigation mapped:</b> {html.escape(str(rrow['mitigation_mapped']))} | "
            f"<b>Data confidence:</b> {html.escape(str(rrow['data_confidence']))}<br>"
            f"<b>Suggested measures (indicative, needs engineering review):</b>"
            f"<ul style='margin:4px 0 0 16px;padding:0;'>{measures_html}</ul>"
            f"</div>"
        )
        # Thick black outline + bright magenta core so top 15 rural stretches stand out.
        _add_polyline(rural_layer, geom, color="#111111", weight=11, opacity=0.85)
        _add_polyline(
            rural_layer,
            geom,
            color="#e7298a",
            weight=6,
            opacity=0.95,
            popup=folium.Popup(popup_html, max_width=340),
            tooltip=f"Rural #{int(rrow['rank'])}: {place_txt} ({float(rrow['start_km']):.1f}–{float(rrow['end_km']):.1f} km)",
        )
    rural_layer.add_to(fmap)

    # 3. Top stretches (all-segments ranking, toggleable).
    all_layer = folium.FeatureGroup(name="Top stretches (all)", show=False)
    for _, arow in stretches_all.head(15).iterrows():
        start_i = int(arow["start_segment_idx"])
        win_segs = segs.iloc[start_i : start_i + win_size]
        spd_txt = _speed_pair_label(win_segs)
        place_txt = html.escape(str(arow["nearest_place_name"] or "Unknown"))
        popup_html = (
            f"<div style='font-family:sans-serif;font-size:12px;'>"
            f"<b>All-Segments Rank #{int(arow['rank'])}</b> "
            f"({float(arow['start_km']):.2f}–{float(arow['end_km']):.2f} km)<br>"
            f"<b>Nearest place:</b> {place_txt}<br>"
            f"<b>Conflict class:</b> {html.escape(str(arow['conflict_class']))}<br>"
            f"<b>Mean risk index:</b> {float(arow['window_mean_risk_index']):.2f} / 100<br>"
            f"<b>Legal vs Safe System speed:</b> {spd_txt}<br>"
            f"<b>Why flagged:</b> {html.escape(_plain_why_flagged(str(arow['top_3_contributors'])))}</div>"
        )
        _add_polyline(all_layer, arow.geometry, color="#00008b", weight=9, opacity=0.75)
        _add_polyline(
            all_layer,
            arow.geometry,
            color="#386cb0",
            weight=5,
            opacity=0.95,
            popup=folium.Popup(popup_html, max_width=320),
            tooltip=f"All #{int(arow['rank'])}: {place_txt}",
        )
    all_layer.add_to(fmap)

    # 4. Reference crash & black-spot markers (news-reported, approximate).
    if include_validation:
        west, south, east, north = segs.total_bounds
        pad = 0.02

        crash_csv = PROJECT_ROOT / "validation" / "crash_reference.csv"
        if crash_csv.exists():
            cdf = pd.read_csv(crash_csv, dtype=str).fillna("")
            crash_fg = folium.FeatureGroup(
                name="Reference crashes (news-reported, approximate)", show=True
            )
            for _, crow in cdf.iterrows():
                if not crow["lat"] or not crow["lon"]:
                    continue
                lat, lon = float(crow["lat"]), float(crow["lon"])
                if not (west - pad <= lon <= east + pad and south - pad <= lat <= north + pad):
                    continue
                url = html.escape(crow["source_url"], quote=True)
                src = html.escape(crow["source_name"] or "Source")
                popup_html = (
                    f"<div style='font-family:sans-serif;font-size:12px;'>"
                    f"<b>Crash ({html.escape(crow['event_id'])})</b> — news-reported, approximate<br>"
                    f"<b>Date:</b> {html.escape(crow['event_date'])}<br>"
                    f"<b>Severity:</b> {html.escape(crow['severity'])}<br>"
                    f"<b>Place:</b> {html.escape(crow['place_phrase'])}<br>"
                    f"<a href='{url}' target='_blank'>Open source ({src})</a></div>"
                )
                folium.CircleMarker(
                    location=[lat, lon],
                    radius=6,
                    color="#99000d",
                    fill=True,
                    fill_color="#ef3b2c",
                    fill_opacity=0.9,
                    popup=folium.Popup(popup_html, max_width=280),
                    tooltip=f"Crash {crow['event_date']}: {crow['place_phrase']}",
                ).add_to(crash_fg)
            crash_fg.add_to(fmap)

        bs_csv = PROJECT_ROOT / "validation" / "blackspots_reference.csv"
        if bs_csv.exists():
            bdf = pd.read_csv(bs_csv, dtype=str).fillna("")
            bs_fg = folium.FeatureGroup(
                name="Hotspots / black spots (news-reported, approximate)", show=True
            )
            for _, brow in bdf.iterrows():
                if not brow["lat"] or not brow["lon"]:
                    continue
                lat, lon = float(brow["lat"]), float(brow["lon"])
                if not (west - pad <= lon <= east + pad and south - pad <= lat <= north + pad):
                    continue
                url = html.escape(brow["source_url"], quote=True)
                src = html.escape(brow["source_name"] or "Source")
                popup_html = (
                    f"<div style='font-family:sans-serif;font-size:12px;'>"
                    f"<b>Hotspot ({html.escape(brow['event_id'])})</b> — news-reported, approximate<br>"
                    f"<b>Place:</b> {html.escape(brow['place_phrase'])}<br>"
                    f"<a href='{url}' target='_blank'>Open source ({src})</a></div>"
                )
                folium.CircleMarker(
                    location=[lat, lon],
                    radius=7,
                    color="#4a1486",
                    fill=True,
                    fill_color="#807dba",
                    fill_opacity=0.9,
                    popup=folium.Popup(popup_html, max_width=280),
                    tooltip=f"Hotspot: {brow['place_phrase']}",
                ).add_to(bs_fg)
            bs_fg.add_to(fmap)

    # Place-name text labels within 2 km of corridor (on by default).
    resolved_places = (CACHE_DIR / "roadside" / "places.parquet") if places_path is None else places_path
    _add_place_labels_layer(fmap, segs, resolved_places)

    # Custom light canvas CSS, label styling, and layer control note.
    style_and_note_html = """
    <style>
      .leaflet-container { background: #f5f6f8 !important; }
      .foresight-place-label {
        font-family: sans-serif;
        font-size: 10px;
        color: #555555;
        white-space: nowrap;
        pointer-events: none;
        transform: translate(6px, -6px);
        text-shadow: 1px 1px 2px #ffffff, -1px -1px 2px #ffffff, 1px -1px 2px #ffffff, -1px 1px 2px #ffffff;
      }
      .foresight-place-major {
        font-size: 11px;
        font-weight: 600;
        color: #3f3f3f;
      }
      .foresight-layer-note {
        margin-top: 6px;
        padding-top: 5px;
        border-top: 1px solid #ddd;
        font-size: 10.5px;
        line-height: 1.3;
        color: #555;
        max-width: 220px;
        white-space: normal;
      }
    </style>
    <script>
      window.addEventListener('load', function() {
        var ctrl = document.querySelector('.leaflet-control-layers-list');
        if (ctrl && !document.querySelector('.foresight-layer-note')) {
          var note = document.createElement('div');
          note.className = 'foresight-layer-note';
          note.textContent = 'OpenStreetMap tiles load only when this page is served over http (for example GitHub Pages). Opened from a local file it may show a blocked-tile message.';
          ctrl.appendChild(note);
        }
        document.querySelectorAll('.leaflet-tile-pane').forEach(function(pane) {
          pane.addEventListener('error', function(e) {
            if (e.target && e.target.tagName === 'IMG') {
              e.target.style.opacity = '0';
            }
          }, true);
        });
      });
    </script>
    """

    # Fixed header box + legend.
    header_html = """
    <div style="position: fixed; top: 12px; left: 55px; z-index: 9999;
                background: rgba(255,255,255,0.95); padding: 10px 14px;
                border: 1px solid #999; border-radius: 6px; max-width: 520px;
                font-family: sans-serif; font-size: 13px;
                box-shadow: 0 2px 6px rgba(0,0,0,0.2);">
      <b>ForeSight Roads.</b> Relative screening index for prioritising field audits.
      Not a predicted number of deaths.
    </div>
    """
    legend_html = f"""
    <div style="position: fixed; bottom: 22px; left: 22px; z-index: 9999;
                background: rgba(255,255,255,0.95); padding: 10px 14px;
                border: 1px solid #bbb; border-radius: 6px;
                font-family: sans-serif; font-size: 12px; line-height: 1.45;
                box-shadow: 0 2px 6px rgba(0,0,0,0.2);">
      <b>Risk index (relative, 0-100)</b><br>
      <span style="color:{PALETTE_5[0]};">&#9644;&#9644;</span> {RISK_BANDS[0][0]}<br>
      <span style="color:{PALETTE_5[1]};">&#9644;&#9644;</span> {RISK_BANDS[1][0]}<br>
      <span style="color:{PALETTE_5[2]};">&#9644;&#9644;</span> {RISK_BANDS[2][0]}<br>
      <span style="color:{PALETTE_5[3]};">&#9644;&#9644;</span> {RISK_BANDS[3][0]}<br>
      <span style="color:{PALETTE_5[4]};">&#9644;&#9644;</span> {RISK_BANDS[4][0]}<br>
      <span style="color:#e7298a;">&#9644;&#9644;</span> Top 15 rural stretches<br>
      <span style="color:#ef3b2c;">&#9679;</span> Crash / <span style="color:#807dba;">&#9679;</span> Hotspot (approx.)<br>
      <div style="margin-top:4px;font-size:11px;color:#444;">
        Note: Unmapped safety features never raise the score.
      </div>
    </div>
    """
    fmap.get_root().html.add_child(folium.Element(style_and_note_html))
    fmap.get_root().html.add_child(folium.Element(header_html))
    fmap.get_root().html.add_child(folium.Element(legend_html))
    folium.LayerControl(collapsed=False).add_to(fmap)

    bounds = segs.total_bounds
    fmap.fit_bounds([[bounds[1], bounds[0]], [bounds[3], bounds[2]]])
    fmap.save(str(map_path))

    size_mb = map_path.stat().st_size / (1024 * 1024)
    band_summary = ", ".join(f"{lbl}: {cnt} ({pct}%)" for lbl, _, cnt, pct in band_shares)
    print(f"Saved interactive map to {map_path} ({size_mb:.2f} MB). Bands -> {band_summary}")
    return map_path
