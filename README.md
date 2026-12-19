<div align="center">

# ForeSight Roads

### Find dangerous rural highway stretches *before* they become black spots

Free, software-only screening of rural highways using open data. No hardware, no API keys, no crash records needed.

![Theme](https://img.shields.io/badge/Theme%2001-Safer%20Speeds%20on%20Rural%20Roads%20and%20Highways-1f6feb?style=flat-square)
![Status](https://img.shields.io/badge/Status-Working%20PoC-2da44e?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab?style=flat-square)
![Data](https://img.shields.io/badge/Data-OpenStreetMap%20%2B%20Overture%20Maps-f0883e?style=flat-square)
![Licence](https://img.shields.io/badge/Licence-MIT-lightgrey?style=flat-square)

**Theme 01** &nbsp;·&nbsp; **Working PoC** &nbsp;·&nbsp; **Python 3.11+** &nbsp;·&nbsp; **OpenStreetMap + Overture Maps** &nbsp;·&nbsp; **MIT licence**

**Team TrioDotCom** &nbsp;|&nbsp; Road Safety Hackathon 2027 &nbsp;|&nbsp; IIT Madras CoERS

[Quick start](#judges-quick-start) &nbsp;·&nbsp; [Results](#6-results) &nbsp;·&nbsp; [Demo and pitch](#7-demo-and-pitch-links) &nbsp;·&nbsp; [Team](#8-team)

</div>

---

## At a glance

| | |
|---|---|
| **Theme** | Theme 01: Safer Speeds on Rural Roads and Highways |
| **Road users protected** | Pedestrians, two-wheeler riders and villagers who live, shop and cross beside high-speed highways |
| **What it does** | Ranks every 500 m stretch of a highway by a relative risk index, explains why, and suggests low-cost fixes for engineers to confirm |
| **Pilot corridor** | NH-16, Odisha, Chhatrapur to Khordha: **107.7 km, 1,077 segments of 100 m** |
| **Outputs** | Interactive map, one-page audit cards, ranked CSV and GeoJSON |
| **Hardware / cost** | None. All data is free and open. Runs on a laptop. |
| **Honest headline** | Reported crash places rank above chance (mean percentile **0.62** vs 0.50), but **not better than a plain building count**. ForeSight is a prioritisation aid, not a crash predictor. See [Results](#6-results). |

## Judges' quick start

| Time | What to do | Needs |
|---|---|---|
| **30 seconds** | Open `outputs/map.html` and `outputs/audit_cards/index.html` in a browser | Nothing to install |
| **2 minutes** | Run the offline demo on the bundled 5 km sample (steps in [section 4](#4-setup-and-run)) | Python 3.11+ |
| **Full rebuild** | Download all data and rebuild the whole 107.7 km pipeline | Python 3.11+, internet |

## Contents

1. [Theme and problem](#1-theme-and-problem)
2. [Solution overview](#2-solution-overview)
3. [How it works](#3-how-it-works)
4. [Setup and run](#4-setup-and-run)
5. [Data or components](#5-data-or-components)
6. [Results](#6-results)
7. [Demo and pitch links](#7-demo-and-pitch-links)
8. [Team](#8-team)

[Repository layout](#repository-layout) · [Licence and acknowledgements](#licence-and-acknowledgements)

---

## 1. Theme and problem

**Theme 01: Safer Speeds on Rural Roads and Highways.**

**The problem.** Dangerous rural highway stretches are identified only after people have died there. A National Highway black spot is declared only after roughly 5 fatal or grievous crashes, or 10 deaths, within about 500 m over three years. Legal speed limits also follow road category alone: the central notification **S.O. 1522(E) (6 April 2018)** allows cars **100 km/h** on any divided four-lane road and **70 km/h** on other roads, whatever stands beside the road. A village market on a highway keeps the same ceiling as open countryside. There is no cheap way to find the *next* dangerous stretch in advance, especially on state highways and other roads that carry most of the deaths.

**Who gets hurt, where and when.** Pedestrians, two-wheeler riders, pilgrims on foot and villagers crossing or waiting beside the highway, at village junctions (*chhaks*), market frontages, bus stops and median openings where vehicles wait to turn. Reported crashes on our pilot corridor include three deaths at Chamakhandi Chhak when a truck hit vehicles waiting at a median gap (October 2026), three deaths including two kanwariya pilgrims at Dimiria Chhak (August 2024), and repeated deaths at Narayani Chhak and DRDA Square, Chhatrapur.

**Evidence.**

| Fact | Source |
|---|---|
| About 1.85 lakh road deaths in 2025. National Highways 36.6%, state highways 21.8%, other roads 41.6% | MoRTH, *Road Accidents in India 2025*, as reported by Business Standard, 12 Dec 2026 |
| Over-speeding linked to about 76.5% of National Highway deaths | Same report |
| Rural areas had 70.8% of road deaths in 2024; over-speeding linked to about 70% of crashes | Hackathon theme brief |
| Each 1% rise in mean speed raises fatal crash risk by about 4% | WHO speed management evidence |
| Odisha recorded 6,483 road deaths in 2025 and announced zero-fatality corridors based on audits of vulnerable stretches | News reports (Deccan Chronicle, Aug 2026) |
| iRAP-style video surveys have covered about 12,000 km in India | iRAP |

**Pilot corridor:** NH-16, Odisha, from Chhatrapur to Khordha (107.7 km).

---

## 2. Solution overview

**ForeSight** takes a highway from OpenStreetMap, cuts it into 100 m segments, measures what stands beside each one (buildings, places of interest, junctions), and compares the legal speed with a **Safe System speed** for the likely conflict. These combine into a relative **risk index**. Neighbouring segments are grouped into the official **500 m stretch** unit and ranked.

**Who uses it.** State PWD and NHAI project units, district road safety committees and road safety auditors, to decide **where to send audit teams first**. It fits Odisha's zero-fatality corridor programme, which starts from audits of vulnerable stretches.

**What you get.**

- `outputs/map.html`: interactive map with risk bands, top stretches, reference crash places and place labels
- `outputs/audit_cards/`: a printable one-page card per top stretch (why flagged, data-confidence warning, field checklist, indicative low-cost measures)
- `outputs/foresight_stretches*.csv` / `.geojson`: ranked 500 m stretches (all-segment and rural-only rankings)
- `outputs/segment_scores.csv`: all 1,077 segments with features and scores

**What is new compared with today.**

| Today | ForeSight |
|---|---|
| Black spots appear only after repeated deaths | Screens a corridor **before** crash history builds up |
| Survey tools need video of every road and cost time and money | Needs no survey: open data and a laptop |
| Risk lists are opaque | Every flag lists its top contributors, legal vs Safe System speed and a data-confidence warning |
| Missing safety data is read as "no safety features" | **Unmapped safety features never raise the score** |
| Results are presented as prediction | States plainly that it is a relative screening index and reports where it fails |

**Road safety impact.** *Target outcome:* audits and low-cost speed and conflict measures (advance signs, rumble strips, transverse bars, village gateway treatment, crossings, lighting) reach the highest-exposure stretches first, lowering speeds where people mix with traffic. *How to measure:* (1) share of the top 15 flagged stretches where engineers confirm an unmanaged hazard in a field pilot; (2) before-and-after mean speeds and conflicts at treated stretches; (3) a modelled estimate with the WHO power relationship: a **10% fall in mean speed implies about 34% lower fatal crash risk, and 15% implies about 48%**. These are modelled, not measured.

**Feasibility, cost and scalability.** Data is free (OpenStreetMap, Overture Maps), the tool runs on a laptop, and the map and cards are static files that can be hosted free, so the pilot cost is staff time for field verification. Any corridor in India can be added through `config/corridors.yaml`; the limit is how well OpenStreetMap covers it. Planned next steps: a state highway with varying speed limits, validation against official crash records, and a pilot audit of the top 15 stretches.

---

## 3. How it works

```mermaid
flowchart LR
  A["OpenStreetMap<br/>NH-16 roads"] --> B["build_segments.py<br/>reference line + 100 m segments"]
  C["OSM + Overture Maps<br/>buildings, places, junctions"] --> D["fetch_roadside_data.py<br/>roadside layers"]
  B --> E["score_and_rank.py<br/>features, risk index, 500 m stretches"]
  D --> E
  E --> F["map.html"]
  E --> G["audit cards"]
  E --> H["CSV / GeoJSON"]
  I["Reference crash set<br/>news-reported, hand-checked"] -.-> J["validation/run_validation.py"]
  E --> J
```

| Stage | Code | What it does |
|---|---|---|
| Road extraction | `build_segments.py`, `src/roads.py` | NH-16 ways from OpenStreetMap merged into one reference line, cut into 100 m segments |
| Roadside data | `fetch_roadside_data.py`, `src/roadside.py`, `src/overture.py` | Buildings, places of interest, junctions, crossings, calming, footpaths, service roads and place names within 300 m |
| Features | `src/features.py` | Per segment: buildings within 10, 30, 60 m; pedestrian-type places within 50 m; junctions; truck-stop proxies; mapped mitigation; legal speed. Distances use the **nearest of both carriageways** |
| Score | `src/score.py`, `config/scoring.yaml` | Exposure, conflict class, speed term, mitigation credit, relative risk index (0 to 100) |
| Stretches | `src/stretches.py` | Rolling 500 m windows, ranked without overlap; rural-only ranking drops windows near towns |
| Report | `src/report.py`, `src/cards.py` | Map and audit cards. Measures come from `config/treatments.yaml` |

**The score.**

`risk = exposure × (legal speed ÷ Safe System speed)⁴ × (1 − mitigation credit)`

- **Exposure (0 to 1):** weighted sum of saturating features: buildings within 30 m (0.30), pedestrian places within 50 m (0.25), junctions within 50 m (0.25), frontage within 10 m (0.10), truck-stop proxies (0.10).
- **Legal speed:** from `config/speed_limits.yaml` (S.O. 1522(E)); cars are used as the striking vehicle.
- **Safe System speed** depends on the dominant conflict:

| Conflict class | Rule | Safe System speed |
|---|---|---|
| Pedestrian conflict | 5 or more buildings within 30 m, or a pedestrian place within 50 m | 30 km/h |
| Junction side impact | a junction within 50 m | 50 km/h |
| Undivided head-on | single carriageway | 70 km/h |
| Separated | none of the above | 100 km/h |

- **Exponent 4** follows the WHO speed and fatal-crash relationship. The ratio is capped at 3.5.
- **Mitigation credit** applies only where a crossing, footpath, service road or calming feature is **mapped**; capped at 0.50.

**Design decisions that matter.**

- Weights and thresholds are set in `config/scoring.yaml` and were **fixed before any comparison with crash data**. They were not tuned on the reference set.
- OpenStreetMap barely maps safety features (0 crossings and 1 calming node over 107.7 km), so absence never raises risk and every stretch carries a **data-confidence** flag.
- The index is a **relative screening score for prioritising field inspections**. It is not a predicted number of deaths.

---

## 4. Setup and run

**Requirements:** Python 3.11 or newer (developed and tested on 3.12, Windows). Git is optional. Internet is needed only for the full rebuild.

### Step 1: get the code

```bash
git clone https://github.com/akshaythombarework/foresight.git
cd foresight
```

If you received a ZIP, unzip it and open a terminal inside the `foresight` folder.

### Step 2: create the environment and install

**Windows (PowerShell)**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Your prompt should now start with `(.venv)`.

### Step 3: choose how to run

**A. Look at the results (no install needed).** Open `outputs/map.html` and `outputs/audit_cards/index.html`. The map works offline: a plain background with place labels. Street or satellite tiles can be picked in the layer control but depend on third-party servers and may be blocked when the page is opened as a local file.

**B. Offline demo (a few seconds).** Runs the complete pipeline on the bundled 5 km sample and writes to `outputs_demo/`, never touching `outputs/`:

```bash
python run_foresight.py --demo
python tests/test_smoke.py
```

Open `outputs_demo/map.html` to see the result.

**C. Full rebuild (slow, needs internet).** Downloads roads, buildings and places for the 107.7 km corridor, then runs the pipeline. It can take 4 to 6 minutes or more, depending on the load on the free Overpass servers. Downloads are cached, so a re-run resumes where it stopped:

```bash
python run_foresight.py --fetch
```

Once `data/cache/` exists, re-run only the scoring, ranking, map and cards:

```bash
python run_foresight.py --from-cache
```

**D. Reproduce the validation numbers:**

```bash
python validation/run_validation.py
```

This reads `outputs/segment_scores.csv` and the reference set in `validation/`, and writes `validation/validation_results.md`, `validation/validation_per_place.csv` and `outputs/risk_profile_with_events.png`. A fixed random seed is used.

### Troubleshooting

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError` (for example matplotlib) | The environment is not active. Run the activate line again and check for `(.venv)` |
| PowerShell blocks the activate script | Run `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`, then retry |
| Overpass timeouts or errors during `--fetch` | Free servers get busy. Re-run the same command; it resumes from the cache |
| Blank map background | Expected: the default basemap is plain. Use the layer control for tiles |
| Check your setup | `python check_environment.py` |

---

## 5. Data or components

| Data | Used for | Source and licence |
|---|---|---|
| Road geometry, places, junctions, places of interest | Reference line, segments, exposure | OpenStreetMap contributors, ODbL |
| Building footprints (20,641 unique in the 300 m buffer; 98.85% from Google Open Buildings, 1.15% from OSM) | Roadside exposure | Overture Maps Foundation, release 2026-11-18.0. Terms at docs.overturemaps.org |
| Places of interest (53 OSM POIs, 168 Overture places) and 394 named places | Pedestrian-type exposure, labels | OpenStreetMap, Overture Maps |
| Legal speed limits | Speed term | MoRTH notification S.O. 1522(E), 6 April 2018 (states may set lower limits) |
| Reference crash and hotspot set | Validation only (never used to set scores) | Public news reports and published hotspot lists, links in the CSVs |

**Reference set.** We reviewed 69 candidate rows from 49 pages (26 news-reported crashes and 43 named hotspot entries). After checking each source by hand and removing town-only locations, rows with no casualties and ranges matched to a single point, **22 crashes (at 19 distinct places) and 5 hotspots** remain. Each was placed by hand on the highway and snapped to a 100 m segment. No victim names or personal details are stored. Method and known biases: `validation/README_data.md`.

**Mapped detail along the corridor:** 199 junctions (107 major, 75 minor, 17 service), 51 footpath edges, 60 service-road edges, 0 crossings, 1 calming node. Only 2.41% of segments have any mapped mitigation feature. OSM tags `maxspeed`, `surface`, `lit` and `divider` are empty on this corridor.

**Libraries:** geopandas, shapely, pyproj, pandas, numpy, pyarrow (spatial data); osmnx, overturemaps, duckdb (data download); folium, jinja2 (map and cards); pyyaml (configuration); scikit-learn, scipy, matplotlib (validation and charts). Versions are pinned in `requirements.txt`.

**Optional basemaps:** Esri World Street Map, Esri World Imagery and OpenStreetMap tiles, selectable in the map. Not required.

**Hardware and cost:** none. No paid services, API keys or Google Maps.

---

## 6. Results

### Pilot run: NH-16, Chhatrapur to Khordha

| Check | Result |
|---|---|
| Corridor length / segments | 107.7 km, 1,077 segments of 100 m, no gaps |
| Integrity checks | Pass: 1,077 rows in features and scores, 0 missing values |
| Conflict classes | Pedestrian 141 (13.1%) · junction side impact 125 (11.6%) · separated 811 (75.3%) · undivided head-on 0 |
| Segment exposure | Median buildings within 30 m: 0; 90th percentile: 5; maximum: 21 |
| Rank stability under ±20% jitter of weights and safe speeds | Top-20 overlap: median 100%, 10th percentile 95%, minimum 90% |
| Modelled speed benefit | 10% lower mean speed: about 34% lower fatal crash risk. 15%: about 48% (modelled, not measured) |

The 100% stability is partly by construction, since jitter cannot reorder segments that share a conflict class. Treat it as weak evidence.

### Top flagged stretches (all-segment ranking)

| Rank | Km | Nearest place | Conflict class | Risk index |
|---|---|---|---|---|
| 1 | 18.8 to 19.3 | Humma | Pedestrian conflict | 34.0 |
| 2 | 3.5 to 4.0 | Chhatrapur | Pedestrian conflict | 23.3 |
| 3 | 3.0 to 3.5 | Chhatrapur | Pedestrian conflict | 21.8 |
| 4 | 48.1 to 48.6 | Langaleswar | Pedestrian conflict | 21.3 |
| 5 | 42.0 to 42.5 | Kesapur | Pedestrian conflict | 21.0 |
| 6 | 41.3 to 41.8 | Kesapur | Pedestrian conflict | 20.7 |
| 7 | 0.0 to 0.5 | Kalia Bali | Pedestrian conflict | 17.8 |
| 8 | 45.2 to 45.7 | Bhejiput | Pedestrian conflict | 17.2 |
| 9 | 84.2 to 84.7 | Chandeswar | Pedestrian conflict | 16.8 |
| 10 | 14.5 to 15.0 | Puintola | Pedestrian conflict | 16.4 |

The map and cards highlight the top 15 of the rural-only ranking, which excludes windows near towns.

### Validation against reported crash places

**Setup.** 19 distinct places (22 news-reported crashes) and 5 hotspots on NH-16. A place's score is the maximum over a ±200 m window, converted to a percentile of all segments (0.50 = chance). Scores were not tuned on these places.

![ForeSight risk profile with reported crash locations](outputs/risk_profile_with_events.png)

| Model | Mean percentile (95% CI) | Places in top 20% | p vs random placement | p vs random built-up placement |
|---|---|---|---|---|
| **ForeSight** | **0.62** (0.48 to 0.75) | 26% | 0.036 | 0.45 |
| Building count only | 0.66 (0.53 to 0.78) | 42% | 0.008 | 0.24 |
| Junction count only | 0.53 (0.41 to 0.65) | 11% | 0.318 | 0.62 |
| Building + junction (equal) | 0.60 (0.48 to 0.73) | 32% | 0.060 | 0.51 |

- **37% of reference places fall inside ForeSight's top 30 stretches, which cover 14% of the corridor. Chance gives 19%.** A building count also gives 37%; junction count alone gives 26%.
- The 5 hotspots average the **0.91** percentile for ForeSight against 0.75 for a building count (5 places only, anecdotal).
- Without the four doubtful pins (15 places): ForeSight 0.64 (0.47 to 0.79); building count 0.70.
- Leave-one-feature-out: removing buildings within 30 m lowers ForeSight to 0.56. The other terms change it by 0.02 or less, so **the building term does most of the work**.

### Where it fails, and what we do not claim

- **ForeSight is not better than a plain building count on this corridor**, and it scores about the same as random built-up places (p = 0.45). We do not claim it predicts crashes. It is a transparent prioritisation aid that adds conflict-based reasoning, legal speed, mitigation handling, data-confidence flags and a ready-to-use output.
- **Misses:** Haridamula (percentile 0.03), Badapokharia Chhak (0.11), Barkul (0.24) and Gudiadhipa (0.29) have few or no mapped buildings or junctions beside the road. Likely causes: skids, overturns or rear-end crashes with parked trucks, missing map data, or a pin a few hundred metres off.
- **Speed term untested:** NH-16 here is divided four-lane throughout, so the legal speed is constant. A corridor with mixed road types is needed to test it.
- **Night, rain and rural roads:** the tool uses static open map data. It does not model night visibility, lighting (the `lit` tag is empty), rain or traffic volume. It was tested on one rural national highway only; its rural-only ranking excludes windows within 1 km of a town.
- **Data limits:** OpenStreetMap safety features are almost unmapped; machine-learned building footprints are less precise than surveyed ones.
- **Reference set limits:** small, approximate and biased toward fatal, newsworthy crashes. Four pins (CR_009, CR_010, CR_017, CR_023) conflict with other evidence, so results are reported with and without them. Official crash records are needed for a proper test.

Full tables: [`validation/validation_results.md`](validation/validation_results.md).

---

## 7. Demo and pitch links

| Item | Link |
|---|---|
| Demo video (2 minutes) | [Watch on Google Drive](https://drive.google.com/file/d/18kZcNRM3yS1utuj0cQXdcns-k8UltJO6/view?usp=drive_link) |
| Pitch deck | [Open the deck](https://docs.google.com/presentation/d/1bxRAmpsMg654DHTpxYyThvwLgFScfk_H/edit?usp=drive_link) |
| Idea submission | [Read on Google Drive](https://drive.google.com/file/d/1PZ9NPx6Pmmk4hNvxggvRMGtgtM-wJqZI/view?usp=drive_link) |
| Code repository | https://github.com/akshaythombarework/foresight |

Everything shown in the demo video runs from this repository.

---

## 8. Team

**Team TrioDotCom**

| Member | Role | About |
|---|---|---|
| **Akshay Thombare** | Team Leader | A motivated and enthusiastic student with an interest in leadership, innovation and problem-solving. Skilled in team coordination, communication, project planning and decision-making. |
| **Samruddhi Waykar** | Research & Data Analysis | An enthusiastic learner interested in research, data collection and analytical thinking. Skilled in information gathering, data organisation, documentation and teamwork. |
| **Bhakti Surnar** | Project Coordination & Presentation | A creative and enthusiastic student interested in research, innovation and problem-solving. Skilled in communication, documentation, presentation and idea development. |

<div align="center">

*Three Minds. One Vision. Safer Roads.*

</div>

---

## Repository layout

```
run_foresight.py          one command: --demo, --from-cache, --fetch
build_segments.py         road extraction: NH-16 reference line and 100 m segments
fetch_roadside_data.py    buildings, places, junctions and mitigation features
score_and_rank.py         features, risk score, ranked 500 m stretches
check_environment.py      checks Python, libraries and network access
src/                      roads, roadside data, features, score, stretches, map, cards
config/                   speed limits, scoring weights, treatments menu, corridors
data/sample/              5 km offline sample
outputs/                  map.html, audit_cards/, ranked stretches, scores, charts, diagnostics/
validation/               reference crash set, validation script and results
tests/                    smoke test
```

## Licence and acknowledgements

Code is released under the MIT licence (see `LICENSE`). Data remains under its original licences: © OpenStreetMap contributors (ODbL); Overture Maps Foundation data (terms at docs.overturemaps.org), including Google Open Buildings footprints. Speed limits from MoRTH notification S.O. 1522(E). The speed-risk relationship is from WHO evidence. Reference crash locations come from public news reports; each row links to its source.

Thanks to the Road Safety Hackathon 2027 organisers (IIT Madras CoERS, PanIIT Alumni India and the Government of Odisha) for the challenge.

*ForeSight outputs are a relative screening index to help prioritise field audits. They are not predictions of crashes or deaths, and every suggested measure needs confirmation by a road safety engineer.*
