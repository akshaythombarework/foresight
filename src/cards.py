"""Printable Jinja2 HTML audit cards for top-ranked rural stretches (outputs/audit_cards/)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import jinja2
import pandas as pd

from src.config import OUTPUTS_DIR, load_scoring

CARD_TEMPLATE = jinja2.Template(
    """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>ForeSight Audit Card — Rank #{{ "%02d"|format(card.rank) }}</title>
  <style>
    @page { size: A4; margin: 11mm; }
    * { box-sizing: border-box; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif;
      color: #1a1a1a;
      margin: 0;
      padding: 16px;
      font-size: 12.5px;
      line-height: 1.4;
      background: #fff;
    }
    .card {
      max-width: 780px;
      margin: 0 auto;
      border: 1.5px solid #222;
      padding: 14px 18px;
      page-break-inside: avoid;
    }
    .header {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      border-bottom: 2px solid #222;
      padding-bottom: 6px;
      margin-bottom: 10px;
    }
    .header h1 { font-size: 17px; margin: 0; }
    .badge {
      background: #d7191c;
      color: #fff;
      font-weight: 700;
      padding: 3px 9px;
      border-radius: 4px;
      font-size: 12px;
    }
    .grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 6px 16px;
      margin-bottom: 10px;
    }
    .kv b { color: #333; }
    h2 {
      font-size: 13px;
      margin: 10px 0 4px 0;
      border-bottom: 1px solid #ccc;
      padding-bottom: 2px;
      text-transform: uppercase;
      letter-spacing: 0.3px;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      margin: 4px 0 8px 0;
      font-size: 12px;
    }
    th, td {
      border: 1px solid #ccc;
      padding: 4px 7px;
      text-align: left;
    }
    th { background: #f3f4f6; }
    ul { margin: 4px 0 6px 18px; padding: 0; }
    li { margin-bottom: 2px; }
    .checklist label {
      display: block;
      margin-bottom: 3px;
    }
    .caveat {
      background: #fff8e6;
      border-left: 3px solid #d97706;
      padding: 6px 9px;
      margin-top: 8px;
      font-size: 11.5px;
    }
    .disclaimer {
      margin-top: 8px;
      padding-top: 6px;
      border-top: 1px solid #ccc;
      font-size: 11px;
      color: #444;
    }
    .nav {
      max-width: 780px;
      margin: 0 auto 10px auto;
      font-size: 12px;
    }
    @media print {
      body { padding: 0; }
      .nav { display: none; }
    }
  </style>
</head>
<body>
  <div class="nav">
    <a href="index.html">&larr; All audit cards</a> |
    <button onclick="window.print()">Print / Save as PDF</button>
  </div>
  <div class="card">
    <div class="header">
      <h1>ForeSight Field Audit Card — Rural Rank #{{ card.rank }}</h1>
      <span class="badge">Risk Index: {{ "%.2f"|format(card.risk_index) }} / 100</span>
    </div>

    <div class="grid">
      <div class="kv"><b>Corridor Chainage:</b> km {{ "%.2f"|format(card.start_km) }} – {{ "%.2f"|format(card.end_km) }} (500 m)</div>
      <div class="kv"><b>Centre (lat, lon):</b> {{ "%.6f"|format(card.center_lat) }}, {{ "%.6f"|format(card.center_lon) }}</div>
      <div class="kv"><b>Nearest Place:</b> {{ card.nearest_place }} ({{ card.nearest_place_dist }})</div>
      <div class="kv"><b>Dominant Conflict Class:</b> {{ card.conflict_class }}</div>
      <div class="kv"><b>Legal vs Safe System Speed:</b> {{ card.legal_speed_kmh }} km/h vs {{ card.v_safe_kmh }} km/h</div>
      <div class="kv"><b>Mitigation Mapped (OSM):</b> {{ card.mitigation_mapped }} ({{ card.mitigation_detail }})</div>
    </div>

    <h2>Why Flagged (500 m Stretch vs Corridor 500 m Median)</h2>
    <table>
      <thead>
        <tr>
          <th>Roadside Feature</th>
          <th>This 500 m Stretch</th>
          <th>Corridor 500 m Median</th>
          <th>Note</th>
        </tr>
      </thead>
      <tbody>
        {% for row in card.feature_rows %}
        <tr>
          <td>{{ row.label }}</td>
          <td><b>{{ row.stretch_val }}</b></td>
          <td>{{ row.median_val }}</td>
          <td>{{ row.note }}</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>

    <h2>Suggested Countermeasures (Indicative — Needs Engineering Review)</h2>
    <ul>
      {% for m in card.measures %}
      <li>{{ m }}</li>
      {% endfor %}
    </ul>

    <h2>Field Checklist — Confirm on Site</h2>
    <div class="checklist">
      <label><input type="checkbox"> Speed limit signage (presence, visibility, and notified limits)</label>
      <label><input type="checkbox"> School or market frontage and pedestrian crossing demand</label>
      <label><input type="checkbox"> Median openings, informal U-turns, and side-road sightlines</label>
      <label><input type="checkbox"> Street lighting at dusk/night and reflective delineators</label>
      <label><input type="checkbox"> Parked trucks or roadside encroachments narrowing shoulders</label>
    </div>

    <div class="caveat">
      <b>Data Caveats (Data Confidence: {{ card.data_confidence }}):</b>
      OpenStreetMap coverage is incomplete (unmapped crossings, lighting, or service roads never increase risk),
      and this card is not a police crash record. Confirm all conditions on site.
    </div>

    <div class="disclaimer">
      <b>Disclaimer:</b> ForeSight Roads. Relative screening index for prioritising field audits. Not a predicted number of deaths.
    </div>
  </div>
</body>
</html>
""",
    autoescape=True,
)

INDEX_TEMPLATE = jinja2.Template(
    """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>ForeSight Roads — Top Rural Audit Cards</title>
  <style>
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif;
      max-width: 900px;
      margin: 24px auto;
      padding: 0 16px;
      color: #1a1a1a;
      font-size: 13.5px;
    }
    h1 { font-size: 20px; margin-bottom: 4px; }
    .note { color: #444; margin-bottom: 14px; }
    table { width: 100%; border-collapse: collapse; }
    th, td { border: 1px solid #ccc; padding: 6px 8px; text-align: left; }
    th { background: #f3f4f6; }
    a { color: #0b5ed7; text-decoration: none; font-weight: 600; }
    a:hover { text-decoration: underline; }
  </style>
</head>
<body>
  <h1>ForeSight Roads — Printable Field Audit Cards (Top {{ cards|length }} Rural Stretches)</h1>
  <p class="note">
    Relative screening index for prioritising field audits. Not a predicted number of deaths.
    Open any card and use your browser's Print &rarr; Save as PDF for a 1-page field sheet.
  </p>
  <table>
    <thead>
      <tr>
        <th>Rank</th>
        <th>Km Range</th>
        <th>Nearest Place</th>
        <th>Risk Index</th>
        <th>Conflict Class</th>
        <th>Card</th>
      </tr>
    </thead>
    <tbody>
      {% for c in cards %}
      <tr>
        <td>#{{ c.rank }}</td>
        <td>{{ "%.2f"|format(c.start_km) }} – {{ "%.2f"|format(c.end_km) }} km</td>
        <td>{{ c.nearest_place }}</td>
        <td>{{ "%.2f"|format(c.risk_index) }}</td>
        <td>{{ c.conflict_class }}</td>
        <td><a href="{{ c.filename }}">Open Card #{{ "%02d"|format(c.rank) }}</a></td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</body>
</html>
""",
    autoescape=True,
)


def build_audit_cards(
    out_dir: Path | None = None,
    top_n: int = 15,
) -> Path:
    """Generate printable HTML audit cards and index.html inside out_dir/audit_cards/."""
    dest_dir = out_dir or OUTPUTS_DIR
    cards_dir = dest_dir / "audit_cards"
    cards_dir.mkdir(parents=True, exist_ok=True)

    scores_df = pd.read_csv(dest_dir / "segment_scores.csv")
    scores_df = scores_df.sort_values("dist_start_m").reset_index(drop=True)
    rural_df = pd.read_csv(dest_dir / "foresight_stretches_rural.csv")

    scoring_cfg = load_scoring()
    win_size = int(scoring_cfg["stretch"]["window_segments"])

    # Corridor 500 m rolling medians for context on each card.
    med_bldg30 = float(scores_df["bldg_30m"].rolling(win_size).sum().dropna().median())
    med_front10 = float(scores_df["frontage_10m"].rolling(win_size).sum().dropna().median())
    med_ped = float(scores_df["ped_poi_50m"].rolling(win_size).sum().dropna().median())
    med_junc = float(scores_df["junctions_50m"].rolling(win_size).sum().dropna().median())
    med_truck = float(scores_df["truck_poi_50m"].rolling(win_size).sum().dropna().median())

    cards_meta: list[dict[str, Any]] = []
    for _, rrow in rural_df.head(top_n).iterrows():
        rank = int(rrow["rank"])
        start_i = int(rrow["start_segment_idx"])
        win = scores_df.iloc[start_i : start_i + win_size]

        legal_spd = f"{float(win['legal_speed_kmh'].mode().iloc[0]):.0f}"
        safe_spd = f"{float(win['v_safe_kmh'].mode().iloc[0]):.0f}"

        mit_items = []
        if bool(win["has_service_road"].astype(bool).any()):
            mit_items.append("service road")
        if bool(win["has_footpath"].astype(bool).any()):
            mit_items.append("footpath")
        if bool(win["has_crossing"].astype(bool).any()):
            mit_items.append("crossing")
        if bool(win["has_calming"].astype(bool).any()):
            mit_items.append("traffic calming")
        mit_detail = ", ".join(mit_items) if mit_items else "none mapped in OSM"

        pdist = rrow["nearest_place_dist_m"]
        dist_str = f"{float(pdist):.0f} m" if pd.notna(pdist) else "N/A"
        measures = [
            m.strip() for m in str(rrow["recommended_treatments"]).split("|") if m.strip()
        ]

        feature_rows = [
            {
                "label": "Buildings within 30 m",
                "stretch_val": int(win["bldg_30m"].sum()),
                "median_val": f"{med_bldg30:.1f}",
                "note": "Roadside activity exposure",
            },
            {
                "label": "Frontage buildings within 10 m",
                "stretch_val": int(win["frontage_10m"].sum()),
                "median_val": f"{med_front10:.1f}",
                "note": "Immediate edge encroachment",
            },
            {
                "label": "Pedestrian POIs within 50 m",
                "stretch_val": int(win["ped_poi_50m"].sum()),
                "median_val": f"{med_ped:.1f}",
                "note": "Schools, health, markets, worship, bus",
            },
            {
                "label": "Junctions within 50 m",
                "stretch_val": int(win["junctions_50m"].sum()),
                "median_val": f"{med_junc:.1f}",
                "note": "Side-road conflict points",
            },
            {
                "label": "Truck-stop POIs within 50 m",
                "stretch_val": int(win["truck_poi_50m"].sum()),
                "median_val": f"{med_truck:.1f}",
                "note": "Fuel, food, parking proxy",
            },
        ]

        fname = f"rank_{rank:02d}.html"
        card_ctx = {
            "rank": rank,
            "filename": fname,
            "start_km": float(rrow["start_km"]),
            "end_km": float(rrow["end_km"]),
            "center_lat": float(rrow["center_lat"]),
            "center_lon": float(rrow["center_lon"]),
            "nearest_place": str(rrow["nearest_place_name"] or "Unknown"),
            "nearest_place_dist": dist_str,
            "risk_index": float(rrow["window_mean_risk_index"]),
            "conflict_class": str(rrow["conflict_class"]),
            "legal_speed_kmh": legal_spd,
            "v_safe_kmh": safe_spd,
            "mitigation_mapped": str(rrow["mitigation_mapped"]),
            "mitigation_detail": mit_detail,
            "data_confidence": str(rrow["data_confidence"]),
            "feature_rows": feature_rows,
            "measures": measures,
        }
        (cards_dir / fname).write_text(
            CARD_TEMPLATE.render(card=card_ctx), encoding="utf-8"
        )
        cards_meta.append(card_ctx)

    index_path = cards_dir / "index.html"
    index_path.write_text(INDEX_TEMPLATE.render(cards=cards_meta), encoding="utf-8")
    print(f"Saved {len(cards_meta)} printable audit cards and {index_path}.")
    return index_path
