"""Run ForeSight Step 4: geocode crash/black-spot references, map them, and document data."""

from __future__ import annotations

import html
from pathlib import Path

import folium
import geopandas as gpd
import pandas as pd

from src.config import OUTPUTS_DIR, PROJECT_ROOT
from validation.geocode_events import build_review_file

VALIDATION_DIR = PROJECT_ROOT / "validation"


def make_step4_check_map(review_df: pd.DataFrame) -> Path:
    """Create outputs/step4_check_map.html showing segments, crashes, and black spots."""
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    map_path = OUTPUTS_DIR / "step4_check_map.html"

    segs = gpd.read_file(OUTPUTS_DIR / "step2_segments.geojson").to_crs("EPSG:4326")
    center_lat = float(segs["mid_lat"].mean())
    center_lon = float(segs["mid_lon"].mean())

    fmap = folium.Map(location=[center_lat, center_lon], zoom_start=10, tiles="OpenStreetMap")

    # Faint highway line underneath.
    road_layer = folium.FeatureGroup(name="NH-16 reference segments (faint)", show=True)
    for _, row in segs.iterrows():
        coords = [(y, x) for x, y in row.geometry.coords]
        folium.PolyLine(
            locations=coords,
            color="#555555",
            weight=3,
            opacity=0.4,
        ).add_to(road_layer)
    road_layer.add_to(fmap)

    resolved = review_df[
        (review_df["status"] == "resolved")
        & (review_df["lat"] != "")
        & (review_df["lon"] != "")
    ].copy()

    crashes_a = folium.FeatureGroup(name="Crashes — Precision A (<= 300 m)", show=True)
    crashes_b = folium.FeatureGroup(name="Crashes — Precision B (300–1000 m)", show=True)
    blackspots_fg = folium.FeatureGroup(name="Named Black Spots (purple)", show=True)

    for _, row in resolved.iterrows():
        lat = float(row["lat"])
        lon = float(row["lon"])
        ltype = row["list_type"]
        prec = row["location_precision"]
        place = html.escape(row["place_phrase"])
        src_name = html.escape(row["source_name"])
        src_url = html.escape(row["source_url"], quote=True)
        seg_id = html.escape(row["snapped_segment_id"])
        km = html.escape(str(row["dist_along_route_km"]))

        if ltype == "crash":
            date_str = html.escape(row["event_date"] or "unknown")
            sev = html.escape(row["severity"] or "unknown")
            fat = row["fatalities"] or "-"
            inj = row["injured"] or "-"
            popup_html = (
                f"<div style='font-family:sans-serif;font-size:12px;'>"
                f"<b>{row['event_id']}</b> (Precision {prec})<br>"
                f"<b>Date:</b> {date_str}<br>"
                f"<b>Severity:</b> {sev} (fatalities: {fat}, injured: {inj})<br>"
                f"<b>Place:</b> {place}<br>"
                f"<b>Route:</b> km {km} (Seg {seg_id})<br>"
                f"<b>Source:</b> <a href='{src_url}' target='_blank'>{src_name}</a>"
                f"</div>"
            )
            color = "#2ca02c" if prec == "A" else "#ff7f0e"
            target_fg = crashes_a if prec == "A" else crashes_b
            folium.CircleMarker(
                location=[lat, lon],
                radius=6,
                color=color,
                fill=True,
                fill_color=color,
                fill_opacity=0.9,
                popup=folium.Popup(popup_html, max_width=300),
                tooltip=f"{row['event_id']}: {place} ({date_str})",
            ).add_to(target_fg)
        else:
            popup_html = (
                f"<div style='font-family:sans-serif;font-size:12px;'>"
                f"<b>{row['event_id']} — Black Spot</b> (Precision {prec})<br>"
                f"<b>Place:</b> {place}<br>"
                f"<b>Route:</b> km {km} (Seg {seg_id})<br>"
                f"<b>Source:</b> <a href='{src_url}' target='_blank'>{src_name}</a>"
                f"</div>"
            )
            folium.Marker(
                location=[lat, lon],
                popup=folium.Popup(popup_html, max_width=300),
                tooltip=f"Black spot: {place}",
                icon=folium.Icon(color="purple", icon="warning-sign"),
            ).add_to(blackspots_fg)

    crashes_a.add_to(fmap)
    crashes_b.add_to(fmap)
    blackspots_fg.add_to(fmap)

    legend_html = """
    <div style="position: fixed; bottom: 25px; left: 25px; z-index: 9999;
                background: white; padding: 10px 14px; border: 1px solid #bbb;
                border-radius: 6px; font-family: sans-serif; font-size: 12px;
                box-shadow: 0 2px 6px rgba(0,0,0,0.2);">
      <b>Step 4 Answer Key Check Map</b><br>
      <span style="color:#2ca02c;">&#9679;</span> Crash — Precision A (&le; 300 m)<br>
      <span style="color:#ff7f0e;">&#9679;</span> Crash — Precision B (300–1000 m)<br>
      <span style="color:#800080;">&#9679;</span> Named Black Spot<br>
      <span style="color:#555555;">&#9472;&#9472;</span> NH-16 100 m segments
    </div>
    """
    fmap.get_root().html.add_child(folium.Element(legend_html))
    folium.LayerControl(collapsed=False).add_to(fmap)
    fmap.save(str(map_path))
    print(f"Saved Step 4 check map to {map_path}.")
    return map_path


def write_readme_data(stats: dict) -> Path:
    """Write validation/README_data.md documenting sources, grading, counts, and biases."""
    readme_path = VALIDATION_DIR / "README_data.md"
    content = f"""# ForeSight Step 4 — Reference Crash & Black-Spot Data Notes

## 1. Purpose
Official Odisha Police FIR crash records cannot be downloaded in bulk from open public portals. To sanity-check ForeSight's risk ranking along the **107.7 km NH-16 pilot corridor (Chhatrapur to Jankia/Khordha)**, Step 4 assembles a small, transparent reference answer key from two public sources:
1. **Reference List A (News-reported crashes, 2022–2026):** Individual crashes found by searching corridor town and village names (`places.parquet` within 1 km of NH-16) across regional and national news outlets (OrissaPOST, Sambad English, OdishaBytes, Ommcom News, OdishaTV, Prameya News, Kanak News, The New Indian Express, The Times of India, and Yugabdha).
2. **Reference List B (Named black spots):** Official/media-reported accident-prone spots and highway safety lists from Sambad English (State Transport Authority Khordha list), OrissaPOST (CRRI survey, Gopalpur/Chhatrapur reports, NHAI overbridge/underpass plans, and Khordha Road Safety Committee parking hotspot list), and Ommcom News. The 2015 MoRTH PDF link (`morth.gov.in`) currently serves an Angular web-app shell rather than the PDF binary, so no spots could be extracted from that URL directly.

## 2. How Locations Are Geocoded and Graded
Each place phrase is matched strictly in order against:
- **a.** `data/cache/step3/places.parquet` (OSM towns/villages)
- **b.** `data/cache/step3/junctions.parquet` (intersecting road names)
- **c.** `data/cache/step3/pois_osm.parquet` and `pois_overture.parquet` (junctions, stops, temples, shops, schools)
- **d.** `osmnx.geocode("<phrase>, Odisha, India")` at 1 request/second as a last resort.

Only matches within **1,000 m** of the NH-16 reference line are accepted. If multiple candidates from the winning source sit more than 1 km apart, the row is marked **ambiguous** and not snapped. Resolved points are assigned a location precision grade:
- **Grade A:** Specific point feature (junction, chhak, chowk, overbridge, ghat, or village centre) resolving within **300 m** of the NH-16 reference line.
- **Grade B:** Village/town or named stretch resolving **300 m to 1,000 m** from the reference line (or spanning a short `"A to B"` segment).
- **Grade C:** Only a police station jurisdiction or district was stated; **not snapped** and excluded from spatial validation.

## 3. Current Counts (Before Manual Review)
- Candidate news crashes collected: **{stats['crash_total']}**
  - Resolved Grade A: **{stats['crash_A']}**
  - Resolved Grade B: **{stats['crash_B']}**
  - Grade C (police area only, not snapped): **{stats['crash_C']}**
  - Ambiguous: **{stats['crash_ambiguous']}**
  - Unresolved (outside corridor or not geocoded within 1 km): **{stats['crash_unresolved']}**
- Named black spots collected: **{stats['blackspot_total']}** (resolved on pilot corridor: **{stats['blackspot_resolved']}**, outside corridor / unresolved: **{stats['blackspot_unresolved']}**)

Final kept counts after human verification are printed by `validation/finalize_step4.py` into `validation/crash_reference.csv` and `validation/blackspots_reference.csv`.

## 4. Known Biases and Limitations (Important)
**This dataset is NOT complete crash data and must never be treated as an official crash census.**
1. **Severity bias:** News outlets disproportionately cover fatal, multi-vehicle, or dramatic crashes (bus/tanker/pilgrim crashes) and rarely report minor injury or property-damage crashes.
2. **Approximate locations:** News articles describe crashes using nearby landmarks ("near Narayani Chhak", "near Barkul"), so coordinates represent the named landmark rather than exact metre-level impact points.
3. **Small sample size:** Only a fraction of crashes occurring on 107.7 km of NH-16 over 2022–2026 are indexed in English-language online news archives (and some regional sites block automated downloads).
4. **Reporting and geography bias:** Crashes near towns, police stations, or major junctions are named more consistently than crashes on open rural stretches, and the pilot reference line ends near Jankia (`107.7 km`) rather than Khordha town centre, so crashes north of Jankia or south of Chamakhandi fall outside the corridor.
"""
    readme_path.write_text(content, encoding="utf-8")
    print(f"Saved data documentation to {readme_path}.")
    return readme_path


def main() -> int:
    """Run Step 4 geocoding, map generation, and README_data.md creation."""
    print("Step 4 starting: geocoding and snapping reference crashes and black spots...")
    review_path, stats = build_review_file()
    print(f"Wrote review file to {review_path}.")
    print(
        f"Crashes: {stats['crash_total']} total | "
        f"Grade A={stats['crash_A']}, Grade B={stats['crash_B']}, "
        f"Grade C={stats['crash_C']}, Ambiguous={stats['crash_ambiguous']}, "
        f"Unresolved={stats['crash_unresolved']}"
    )
    print(
        f"Black spots: {stats['blackspot_total']} total | "
        f"Resolved on corridor={stats['blackspot_resolved']}, "
        f"Outside/unresolved={stats['blackspot_unresolved']}"
    )

    review_df = pd.read_csv(review_path, dtype=str).fillna("")
    make_step4_check_map(review_df)
    write_readme_data(stats)
    print("\nStep 4 post-processing finished. Ready for human review.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
