# 🌊 AquaSentinel

> If a dam breaks, where does the water go, how deep does it get, and who is in its path?

AquaSentinel is a rapid dam-break flood inundation tool built to support evacuation planning. It is Team Pineapples' project for **Smart India Hackathon 2026** (problem statement SIH26161, NTRO, Disaster Management theme, Software category).

*Research prototype: not for real emergency decisions. See [Current limitations](#current-limitations).*

---

## Contents

- [The problem](#the-problem)
- [What AquaSentinel does](#what-aquasentinel-does)
- [How it works](#how-it-works)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [Using the API](#using-the-api)
- [Bundled dams](#bundled-dams)
- [Project structure](#project-structure)
- [Glossary](#glossary)
- [Current limitations](#current-limitations)
- [Built but not yet connected](#built-but-not-yet-connected)
- [Roadmap](#roadmap)

---

## The problem

When a dam fails, a large volume of water is released in a short time. People downstream may have very little warning, and authorities need quick answers:

- Which areas will flood?
- How deep and how fast will the water be?
- Which villages and towns are affected?
- Which roads and buildings are nearby?

AquaSentinel aims to answer these from freely available terrain and map data, so that a first estimate does not depend on a site-specific survey.

## What AquaSentinel does

You give it a dam and a breach scenario. It gives back a picture of the flood over time.

| You provide | You get back |
|---|---|
| A dam (or a location) | Water depth grid at 0, 15 and 30 minutes |
| Breach width | Water speed grid at the same times |
| Reservoir volume | Settlements, with population |
| | Road network |
| | Hospitals and schools, as candidate shelters |

It is currently a **backend service**: results come back as JSON from an API, ready for a map or a routing layer to consume.

### Features

- **Terrain-aware flood simulation** in two dimensions, so water follows valleys and slopes
- **Works offline** for three bundled dams
- **Works for other places** by fetching terrain and map data online, from coordinates or a place name
- **Automatic data repair** that fills gaps in satellite elevation data
- **Graceful fallback** to local data if an online fetch fails

---

## How it works

```mermaid
flowchart LR
    A[Request<br/>dam, breach width, volume] --> B[Load terrain<br/>elevation grid]
    A --> C[Load map data<br/>roads, settlements, shelters]
    B --> D[Place breach<br/>at dam location]
    D --> E[Simulate water flow<br/>step by step]
    E --> F[Take snapshots<br/>0, 15, 30 min]
    C --> G[JSON response]
    F --> G
```

**1. Terrain.** The land is represented as a grid of elevation values (a DEM), with cells about 30 m wide for the bundled dams. Online requests use OpenTopography (SRTM, about 90 m) if an API key is set, and Copernicus GLO-30 (about 30 m) otherwise. Missing cells are filled from the nearest valid neighbour.

**2. Map data.** Roads, settlements, hospitals and schools come from OpenStreetMap. Where OpenStreetMap has no population figure, a rough estimate is used: 100,000 for a city, 20,000 for a town, 3,000 for a village.

**3. Breach.** A water source is placed at the dam, as wide as the requested breach. It is held 15 m deep for a period estimated from the reservoir volume, limited to between 1 and 60 minutes.

**4. Water flow.** At every time step the solver works out how much water moves between neighbouring cells, based on the difference in water level and the friction of the ground (Manning's equation). It then updates the depth in each cell. This is a *local-inertial* scheme. The time step shrinks as water gets deeper to keep the calculation stable (at most 2 s), and water reaching the edge of the map flows out. Numba compiles this loop to machine code for speed.

**5. Output.** Depth and speed are recorded at each snapshot. Only every 8th cell in each direction is sent, to keep responses small.

---

## Tech stack

| Area | Tools |
|---|---|
| API | Python, FastAPI, Uvicorn, Pydantic |
| Numerics | NumPy, Numba, SciPy |
| Geospatial | Rasterio, Shapely |
| Data sources | Copernicus GLO-30, SRTM via OpenTopography, OpenStreetMap (Overpass, Nominatim) |

---

## Getting started

### Prerequisites

- Python 3.10 or newer
- Git

### Install

```bash
git clone https://github.com/srishtiii17/AquaSentinel.git
cd AquaSentinel
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### Configure (optional)

The bundled dams need no API key and no internet. To use OpenTopography for online requests, create a `.env` file with a [free key](https://portal.opentopography.org/myopentopo):

```
OPENTOPO_API_KEY=your_key_here
```

### Run

```bash
uvicorn main:app --reload
```

Then open <http://127.0.0.1:8000/docs> to try requests from your browser. The first startup takes a little longer while Numba compiles.

---

## Using the API

### `GET /dams`

Returns the ID, name and coordinates of each known dam.

### `POST /simulate`

```bash
curl -X POST http://127.0.0.1:8000/simulate \
  -H "Content-Type: application/json" \
  -d '{"dam_id": "khadakwasla", "breach_width_m": 100, "volume_m3": 1e8}'
```

To simulate another location:

```bash
curl -X POST http://127.0.0.1:8000/simulate \
  -H "Content-Type: application/json" \
  -d '{"dam_id": "custom", "use_live_data": true, "require_live_data": true, "place_name": "Koyna Dam, Maharashtra"}'
```

#### Request fields

| Field | Default | Meaning |
|---|---|---|
| `dam_id` | `khadakwasla` | Which dam to simulate |
| `breach_width_m` | `100` | Width of the breach in metres |
| `volume_m3` | `1e8` | Reservoir volume; sets how long the breach is fed and, online, how large an area is fetched |
| `use_live_data` | `false` | Fetch terrain and map data online |
| `lat`, `lon` | none | Breach location; also the centre of the online fetch |
| `place_name` | none | Name to look up, used online when coordinates are not given |
| `require_live_data` | `false` | Return an error instead of falling back to local data |

#### Response fields

| Field | Contents |
|---|---|
| `status` | `success` |
| `dam_selected` | The `dam_id` used |
| `data_source` | Whether data was local, fetched online, or a fallback |
| `grid_metadata` | Grid size, cell size in metres, bounding box `[south, west, north, east]`, coordinate system, breach cell |
| `villages` | Name, latitude, longitude, population |
| `shelters` | Name and location of candidate shelters |
| `roads_geojson` | Roads as a GeoJSON `FeatureCollection` |
| `flood_timeseries` | One entry per snapshot |

Each `flood_timeseries` entry has `timestep_min`, `bounds`, `max_depth_m`, `grid_stride`, `depth_grid` (metres) and `velocity_grid` (m/s). Multiply a row or column index in either grid by `grid_stride` to get the position in the full grid.

A response for a bundled dam is about 2 to 3 MB.

### Helper scripts

With the server running:

```bash
python check_response.py        # smoke test: timing, size, depths
python export_for_domain2.py    # write per-dam files for the routing and risk layer
```

---

## Bundled dams

| `dam_id` | Dam | Settlements | Candidate shelters | Road segments |
|---|---|---|---|---|
| `bhakra` | Bhakra Dam | 20 | 26 | 3,536 |
| `hirakud` | Hirakud Dam | 44 | 32 | 5,866 |
| `khadakwasla` | Khadakwasla Dam (site of the 1961 failure) | 76 | 9 | 2,286 |

---

## Project structure

```
AquaSentinel/
├── main.py                 # API: request handling and pipeline
├── physics_engine.py       # Flood solver
├── dam_config.py           # Known dam sites
├── fetch_dem.py            # Terrain loading, online fetch, gap filling
├── fetch_osm.py            # Roads, settlements, shelters, place lookup
├── fetch_lulc.py           # Land cover to ground roughness
├── fetch_wind.py           # Wind data
├── rasterize_masks.py      # Building and river masks
├── breach_params.py        # Breach width and formation time
├── build_manifest.py       # Lists which prepared outputs exist
├── export_for_domain2.py   # Export for the routing and risk layer
├── check_response.py       # Smoke test
├── config/                 # Simulation settings, roughness table
├── schema/                 # Response format definition
└── datasets/               # Offline terrain and map data per dam
```

---

## Glossary

| Term | Meaning |
|---|---|
| **Breach** | The opening through which water escapes a failed dam |
| **Inundation** | Flooding of land that is normally dry |
| **DEM** | Digital Elevation Model: a grid of ground heights |
| **Manning's n** | A number for how much the ground slows water; higher means rougher |
| **GeoJSON** | A standard text format for map shapes |
| **LULC** | Land use / land cover, such as forest, farmland or built-up area |

---

## Current limitations

- **Not validated** against a historical flood or a reference hydraulic model.
- **Water volume is not conserved against `volume_m3`.** With the default 1e8 m³, the grid holds about 1.0e9 m³ (Bhakra) and 2.7e8 m³ (Khadakwasla) after 30 minutes.
- **Peak depths can be implausible**, for example over 100 m at Bhakra from a 15 m source. Treat depths as indicative only.
- **Unknown dams return synthetic data.** An unrecognised `dam_id` without successful online data gives made-up terrain and settlements, still marked `success`. Use `require_live_data` for custom locations.
- **Short time window:** only the first 30 minutes are simulated through the API.
- Breach coefficients need checking against the published source.
- The response lacks `contract_version`, so it does not yet pass `schema/simulate_v1_schema.json`.

## Built but not yet connected

These modules run on their own, but the simulation does **not** use their output yet. It currently uses a single ground roughness (0.035), one breach location, a fixed 15 m breach depth, and no wind.

| Module | What it prepares |
|---|---|
| `fetch_lulc.py` | Roughness that varies by land cover (ESA WorldCover) |
| `rasterize_masks.py` | Building and river masks |
| `fetch_wind.py` | Wind, from manual input or Open-Meteo |
| `breach_params.py` | Breach width and formation time, split into segments |
| `build_manifest.py` | A record of which of these outputs are ready |

## Roadmap

- [ ] Fix volume conservation and depth accuracy
- [ ] Connect roughness, masks, wind and breach parameters to the solver
- [ ] Evacuation routing that avoids flooded roads
- [ ] Risk score for each settlement
- [ ] Interactive map frontend
- [ ] Validation against historical events

---

## Team

**Team Pineapples**, VIT Vellore.

## License

Not licensed for public reuse. All rights reserved © Team Pineapples.
