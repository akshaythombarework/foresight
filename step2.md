# ForeSight, Step 2: Download one highway and cut it into 100 m segments

## Context
ForeSight screens rural highways in India for dangerous 500 m stretches using
only open data. Step 1 (workspace) is done. This step proves that we can get a
real highway from OpenStreetMap and turn it into a clean, ordered line cut into
100 m segments. The user is a beginner: explain each action in one plain
sentence. No paid services, no API keys, no Google Maps.

## Rules
- Use the existing `.venv` and the libraries already installed in Step 1
  (osmnx 2.x, geopandas, shapely 2, pyproj, folium, pyyaml).
- osmnx 2.x uses bounding box order (west, south, east, north). Check the
  installed osmnx documentation before calling any function; do not guess.
- Reuse the Overpass mirror fallback logic from `check_setup.py`. Move it into
  `src/overpass.py` as a function `configure_overpass()` and call it before any
  osmnx download. Cache all downloads (osmnx cache on) and also save raw results
  to `data/cache/`.
- Never silently drop data. Every problem found must be written to the report.
- Write clear code with short comments. One function does one job.

## Pilot corridor
NH-16 in Odisha, from Khordha town (north end) to Chhatrapur (south end).
Do not hardcode coordinates from memory.
1. Use `osmnx.geocode` to get the coordinates of "Khordha, Odisha, India" and
   "Chhatrapur, Odisha, India".
2. Build a bounding box around both points with 0.1 degree padding.
3. Save the bounding box and the two town coordinates into
   `config/corridors.yaml` under `nh16_odisha_rural` (replace the TODO).

## Files to create
```
src/config.py        load the YAML files from config/
src/overpass.py      configure_overpass() with mirror fallback
src/roads.py         functions listed in the tasks below
run_step2.py         runs the whole step from start to finish
```

## Task 1: Download the highway ways
In `roads.py`, write `fetch_corridor_ways(corridor_name)`:
1. Download OSM features with tag `highway` in the corridor bounding box for
   these values: trunk, trunk_link, primary, secondary. Split the box into
   tiles if a single request times out.
2. Keep only ways whose `ref` tag matches NH 16 (case-insensitive; accept
   "NH 16", "NH16", "NH 16;AH 45", etc.). Exclude `_link` ways from the main
   line but keep them in a separate file for later (junction analysis).
3. If no ways match, print every distinct `ref` value found in the area and
   stop with a clear message. Do not guess a replacement.
4. Save the raw matched ways to `data/cache/nh16_raw_ways.geojson`.
5. Keep these tag columns when present: ref, name, highway, oneway, lanes,
   maxspeed, surface, lit, divider, bridge, tunnel.

## Task 2: Build one ordered reference line
Highways are often mapped as two one-way carriageways with separate
connecting ways. We need one ordered line, running from the south end
(Chhatrapur) to the north end (Khordha).

In `roads.py`, write `build_reference_line(ways_gdf, start_point, end_point)`:
1. Project to a metric CRS (`estimate_utm_crs()`).
2. Split the ways into carriageways: ways with `oneway=yes` and ways without.
3. Merge each group using `shapely.ops.linemerge` after `unary_union`.
4. Choose the reference line as follows:
   - Take the longest merged line from the oneway group if it exists, and
     bridge gaps in it with the matching two-way ways where they connect.
   - If the corridor has stretches that are single carriageway (no oneway
     ways), the final line must still be continuous. Fill those stretches
     from the two-way group.
5. Trim the line so it starts at the point nearest the Chhatrapur coordinate
   and ends at the point nearest the Khordha coordinate. Orient it
   start to end.
6. Detect gaps: any place where consecutive pieces are more than 25 m apart.
   Do not join them with a straight line. Write each gap (location and size)
   to the report. If the total number of gaps is above 5, stop and tell the
   user what they should check on the map.
7. Save the reference line to `data/cache/nh16_reference_line.geojson`.

## Task 3: Cut into 100 m segments
Write `cut_segments(line, length_m=100)` using `shapely.ops.substring`:
1. Each segment gets: segment_id (0001, 0002, ...), dist_start_m, dist_end_m,
   length_m, geometry. The last segment can be shorter than 100 m; keep it
   but mark it `is_partial = True`.
2. Also store each segment's midpoint latitude and longitude (EPSG:4326).

## Task 4: Attach road attributes
Write `attach_attributes(segments, ways_gdf)`:
1. For each segment find the nearest NH-16 way (use `sjoin_nearest`, maximum
   distance 40 m) and copy: highway, oneway, lanes, maxspeed, surface, lit,
   bridge, tunnel.
2. Create `carriageway_type`:
   - "divided" if the matched way has `oneway=yes`
   - "single" otherwise
   - "unknown" if no way matched
3. Create `legal_road_type` for the speed rules (use values from
   `config/speed_limits.yaml`): "four_lane_divided" if carriageway_type is
   divided and lanes (if present) is 2 or more per carriageway, otherwise
   "other". If lanes is missing on a divided way, still use
   "four_lane_divided" but set `road_type_confidence = "assumed"`. Use
   "tagged" when lanes is present.
4. Do not fill missing values. Leave them empty so we can measure data gaps.

## Task 5: Quality checks (must all be computed and reported)
Write `run_checks(segments, line, start_point, end_point)` and return a dict:
1. Total line length in km.
2. Straight-line distance between the two towns in km, and the ratio of line
   length to straight distance. A ratio between 1.0 and 1.4 is expected.
3. Number of segments, and the number that are partial.
4. Continuity: the largest distance between consecutive segment ends
   (should be near 0).
5. Segment length check: share of non-partial segments that are exactly
   100 m (should be 100 percent).
6. Tag completeness: percentage of segments with a non-empty value for
   lanes, maxspeed, surface, lit, divider, and the share with
   carriageway_type = divided / single / unknown.
7. Number and total length of gaps found in Task 2.
8. Overall verdict: PASS if ratio is 1.0 to 1.4, continuity is under 5 m,
   there are no more than 5 gaps, and unknown carriageway_type is under
   10 percent. Otherwise FAIL with the reasons listed.

## Task 6: Visual check map
Write `make_check_map(segments, ways_gdf, start_point, end_point)` with folium:
1. OpenStreetMap basemap, centred on the corridor.
2. Draw the reference segments as a thick line, colour by carriageway_type
   (divided one colour, single another, unknown red).
3. Draw the raw OSM NH-16 ways as a thin grey line underneath so the user can
   compare.
4. Mark the start (Chhatrapur) and end (Khordha) points and every gap.
5. Show a popup on each segment with segment_id, distance along the route in
   km, and tags found.
6. Save as `outputs/step2_check_map.html`, self-contained, opens by
   double-click.

## Task 7: Outputs and sample
1. `outputs/step2_segments.geojson` and `outputs/step2_segments.csv`
2. `outputs/step2_report.txt` in plain English containing all checks from
   Task 5, the list of gaps, the tag completeness table, and the list of
   assumptions the code made.
3. Save a 5 km piece of the segments plus the matching raw ways into
   `data/sample/` so the project can run offline later.

## Task 8: run_step2.py
One command, `python run_step2.py`, runs Tasks 1 to 7 in order and prints
progress in plain English. If the cache already has the downloads, it should
reuse them and say so.

## Task 9: Git
Commit with message "Step 2: NH-16 reference line and 100 m segments" and push
to origin master. Do not commit files in `data/cache/`.

## Done when
- `python run_step2.py` finishes without errors.
- The report shows PASS or a clear explanation of each FAIL.
- The check map file exists and opens.

## Final message to the user
Tell the user, in plain language:
1. The verdict and the key numbers (length in km, number of segments,
   tag completeness).
2. The exact path of the map file and what to look for when checking it
   (does the coloured line follow the real highway from Chhatrapur to
   Khordha, with no jumps or missing parts).
3. Any problem found and what you did about it.