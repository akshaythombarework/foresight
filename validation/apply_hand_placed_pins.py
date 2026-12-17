"""
Apply hand-placed map pins to the crash reference set.

Run from the project root (with .venv active):
    python validation/apply_hand_placed_pins.py

Reads : validation/hand_placed_pins.csv
        validation/reference_master_table.csv
        outputs/road_segments_100m.geojson
        data/cache/nh16_reference_line.geojson
Writes: validation/reference_master_table.csv
        validation/crash_reference.csv
        validation/blackspots_reference.csv
"""
import argparse, re
from pathlib import Path
import numpy as np
import pandas as pd
import geopandas as gpd
from shapely.geometry import Point
from shapely.ops import linemerge

ap = argparse.ArgumentParser()
ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
ROOT = Path(ap.parse_args().root)
V = ROOT / "validation"

# Plausible box for the Chhatrapur to Khordha corridor. Catches typos and swapped lat/lon.
LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = 19.2, 20.2, 84.8, 85.7

pins = pd.read_csv(V / "hand_placed_pins.csv")
rev = pd.read_csv(V / "reference_master_table.csv")

seg = gpd.read_file(ROOT / "outputs" / "road_segments_100m.geojson")
line = gpd.read_file(ROOT / "data" / "cache" / "nh16_reference_line.geojson")
crs = seg.estimate_utm_crs()
seg = seg.to_crs(crs)
line = line.to_crs(crs)
ref = line.geometry.iloc[0]
if ref.geom_type != "LineString":
    ref = linemerge(ref)
seg["sid"] = pd.to_numeric(seg["segment_id"], errors="coerce").astype("Int64")

pins["manual_lat"] = pd.to_numeric(pins["manual_lat"], errors="coerce")
pins["manual_lon"] = pd.to_numeric(pins["manual_lon"], errors="coerce")
done = pins.dropna(subset=["manual_lat", "manual_lon"])
print(f"{len(done)} of {len(pins)} pins filled in.")

applied = skipped = 0
for _, p in done.iterrows():
    lat, lon = float(p.manual_lat), float(p.manual_lon)
    if not (LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX):
        print(f"SKIP {p.pin_id}: {lat}, {lon} is outside the corridor area. Check for a typo or swapped numbers.")
        skipped += 1
        continue
    pt = gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(crs).iloc[0]
    dists = seg.geometry.distance(pt)
    i = int(np.argmin(dists.values))
    snap = float(dists.iloc[i])
    along_km = ref.project(pt) / 1000.0
    if snap > 300:
        print(f"SKIP {p.pin_id} ({p.place_to_find}): pin is {snap:.0f} m from NH-16. Place it on the highway.")
        skipped += 1
        continue
    tier = 1 if snap <= 100 else 2
    if tier == 2:
        print(f"WARN {p.pin_id}: pin is {snap:.0f} m from the line, kept as tier 2. Move it closer to the highway for tier 1.")
    for eid in [e.strip() for e in str(p.event_ids).split(",")]:
        m = rev.event_id == eid
        if not m.any():
            print(f"  event {eid} not found in review file, ignored")
            continue
        rev.loc[m, ["lat", "lon"]] = [lat, lon]
        rev.loc[m, "snapped_segment_id"] = int(seg["sid"].iloc[i])
        rev.loc[m, "snap_distance_m"] = round(snap, 1)
        rev.loc[m, "dist_along_route_km"] = round(along_km, 3)
        rev.loc[m, "location_precision"] = "A" if tier == 1 else "B"
        rev.loc[m, "match_source"] = "manual_pin"
        rev.loc[m, "status"] = "resolved"
        rev.loc[m, "human_ok"] = "yes"
        rev.loc[m, "tier"] = tier
        if (rev.loc[m, "source_check"] == "excluded").any():
            rev.loc[m, "source_check"] = "plausible_not_reopened"
        note = re.sub(r" \| hand-pinned.*$", "", str(rev.loc[m, "human_note"].iloc[0]))
        rev.loc[m, "human_note"] = f"{note} | hand-pinned ({snap:.0f} m from line)"
        applied += 1

ok = rev.human_ok == "yes"
key = rev.loc[ok, "lat"].round(4).astype(str) + "_" + rev.loc[ok, "lon"].round(4).astype(str)
ids = {k: n + 1 for n, k in enumerate(pd.unique(key))}
rev["cluster_id"] = None
rev.loc[ok, "cluster_id"] = key.map(ids).map(lambda n: f"LOC_{n:02d}")
for c in ["snapped_segment_id", "tier"]:
    rev[c] = pd.to_numeric(rev[c], errors="coerce").astype("Int64")

rev.to_csv(V / "reference_master_table.csv", index=False)
y = rev[rev.human_ok == "yes"]
y[y.list_type == "crash"].to_csv(V / "crash_reference.csv", index=False)
y[y.list_type == "blackspot"].to_csv(V / "blackspots_reference.csv", index=False)

t1 = y[y.tier == 1].copy()
t1["stretch"] = (t1.dist_along_route_km.astype(float) // 0.5).astype(int)
n_str = t1.stretch.nunique()
print(f"\nPins applied to {applied} events, skipped {skipped} pins.")
print(f"Crash events kept: {(y.list_type=='crash').sum()}  | hotspots kept: {(y.list_type=='blackspot').sum()}")
print(f"Tier 1 (point-level): {(t1.list_type=='crash').sum()} crashes, {(t1.list_type=='blackspot').sum()} hotspots, on {n_str} distinct 500 m stretches")
verdict = "INDICATIVE TEST POSSIBLE" if n_str >= 12 else ("THIN, report as indicative only" if n_str >= 6 else "CASE STUDY ONLY")
print("Verdict:", verdict)
