# ForeSight Step 4 — Reference Crash & Black-Spot Data Notes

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
- Candidate news crashes collected: **26**
  - Resolved Grade A: **8**
  - Resolved Grade B: **13**
  - Grade C (police area only, not snapped): **1**
  - Ambiguous: **1**
  - Unresolved (outside corridor or not geocoded within 1 km): **3**
- Named black spots collected: **43** (resolved on pilot corridor: **8**, outside corridor / unresolved: **35**)

Final kept counts after human verification are printed by `validation/finalize_step4.py` into `validation/crash_reference.csv` and `validation/blackspots_reference.csv`.

## 4. Known Biases and Limitations (Important)
**This dataset is NOT complete crash data and must never be treated as an official crash census.**
1. **Severity bias:** News outlets disproportionately cover fatal, multi-vehicle, or dramatic crashes (bus/tanker/pilgrim crashes) and rarely report minor injury or property-damage crashes.
2. **Approximate locations:** News articles describe crashes using nearby landmarks ("near Narayani Chhak", "near Barkul"), so coordinates represent the named landmark rather than exact metre-level impact points.
3. **Small sample size:** Only a fraction of crashes occurring on 107.7 km of NH-16 over 2022–2026 are indexed in English-language online news archives (and some regional sites block automated downloads).
4. **Reporting and geography bias:** Crashes near towns, police stations, or major junctions are named more consistently than crashes on open rural stretches, and the pilot reference line ends near Jankia (`107.7 km`) rather than Khordha town centre, so crashes north of Jankia or south of Chamakhandi fall outside the corridor.
