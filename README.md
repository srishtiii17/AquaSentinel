# 🌊 AquaSentinel

> Intelligent Dam-Break Flood Prediction & Evacuation Assistance System

AquaSentinel is an AI-assisted disaster management platform developed for **Smart India Hackathon (SIH)** to support authorities in responding rapidly to potential dam-break scenarios.

The system predicts flood impact, identifies affected regions, and assists in planning evacuation strategies through an interactive mapping interface.

> **Note:** Certain implementation details have been intentionally omitted as this project is currently under active development for Smart India Hackathon.

---

## 🚀 Features

- 🌊 Dam-break flood simulation
- 🗺️ Interactive flood visualization
- 📍 Identification of affected settlements
- 🚨 Evacuation route assistance
- 📊 Real-time flood impact estimation
- 🛰️ Terrain-aware analysis
- ⚡ Fast backend APIs for simulation requests
- 📡 Integration with geospatial datasets

---

## Problem Statement

Dam failures can lead to catastrophic flooding within minutes, leaving very little time for emergency response.

AquaSentinel aims to assist disaster management authorities by providing:

- Early flood prediction
- Flood extent estimation
- Identification of vulnerable locations
- Decision support for evacuation planning
- Visual flood mapping

---

## Tech Stack

### Backend

- Python
- FastAPI

### Geospatial Processing

- Raster Processing
- Digital Elevation Models (DEM)
- OpenStreetMap (OSM)

### Visualization

- Leaflet Maps
- GeoJSON

### Additional Libraries

- NumPy
- Numba
- Rasterio
- Shapely
- Requests

---

## Project Structure

```
AquaSentinel/
│
├── datasets/
├── cache/
├── main.py
├── physics_engine.py
├── fetch_dem.py
├── fetch_osm.py
├── dam_config.py
├── export_for_domain2.py
├── requirements.txt
└── README.md
```

---

## How It Works

The system follows a multi-stage workflow:

1. User selects a dam.
2. Required terrain and map data are prepared.
3. Flood simulation is executed.
4. Potentially affected regions are identified.
5. Results are visualized on an interactive map.
6. Evacuation assistance is generated.

> Detailed simulation methodology has been withheld until completion of SIH.

---

## Installation

Clone the repository

```bash
git clone https://github.com/yourusername/aquasentinel.git
```

Move into the project

```bash
cd aquasentinel
```

Install dependencies

```bash
pip install -r requirements.txt
```

Create an environment file

```
.env
```

Add the required configuration values.

---

## Running the Project

Start the backend server

```bash
uvicorn main:app --reload
```

The API will be available locally.

---

## Screenshots

Project screenshots and demonstration GIFs will be added soon.

---

## Current Status

🚧 Under Active Development

This repository represents the ongoing development of AquaSentinel for Smart India Hackathon.

Some modules, datasets, and implementation details are intentionally kept private until the competition concludes.

---

## Future Scope

- Live rainfall integration
- Weather forecast support
- Multi-dam simulation
- Mobile alerts
- Emergency response dashboard
- AI-based risk assessment
- Real-time sensor integration

---

## Contributors

Developed by Team AquaSentinel for **Smart India Hackathon (SIH)**.

---

## Disclaimer

This repository is intended for demonstration and evaluation purposes.

Certain algorithms, simulation models, and implementation details have been intentionally omitted to protect the originality of the project during Smart India Hackathon.

---

## License

This project is currently not licensed for public reuse.

All rights reserved © Team AquaSentinel.
