from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, HTTPException
import numpy as np
from pydantic import BaseModel

from dam_config import DAMS
from fetch_dem import fetch_dem_dataset, fetch_dem_live, latlon_to_rowcol, transform_to_dx_meters
from fetch_osm import fetch_osm_dataset, fetch_osm_live, geocode_place
from physics_engine import run_inertial_step, run_simulation

app = FastAPI(title="AquaSentinel Domain 1 Engine")

@app.on_event("startup")
def warmup_numba():
    print("[Startup] Warming up Numba JIT compiler...", flush=True)
    E = np.zeros((10, 10), dtype=np.float64)
    W = np.zeros((10, 10), dtype=np.float64)
    q_x = np.zeros((10, 10), dtype=np.float64)
    q_y = np.zeros((10, 10), dtype=np.float64)
    run_inertial_step(E, W, q_x, q_y, dt=1.0)
    print("[Startup] Numba ready! Dataset mode active.", flush=True)


class SimulationRequest(BaseModel):
    dam_id: str = "khadakwasla"
    breach_width_m: float = 100.0
    volume_m3: float = 1e8
    use_live_data: bool = False
    lat: float | None = None
    lon: float | None = None
    place_name: str | None = None  
    require_live_data: bool = False  # TESTING ONLY: if True, a live-fetch failure raises a real
                                      # error instead of silently falling back to local data --
                                      # use this to confirm the API path actually works, since a
                                      # silent fallback still returns 200 OK and can look like success


@app.get("/dams")
def list_known_dams():
    return [
        {"dam_id": dam_id, "name": config["name"], "center": config["center"]}
        for dam_id, config in DAMS.items()
    ]
@app.post("/simulate")
def simulate_dam_breach(request: SimulationRequest):
    try:
        data_source = "local_file"
        if request.use_live_data:
            lat = request.lat
            lon = request.lon
            if (lat is None or lon is None) and request.place_name:
                try:
                    lat, lon, resolved_name = geocode_place(request.place_name)
                    print(f"[Geocode] '{request.place_name}' -> {resolved_name} ({lat:.4f},{lon:.4f})", flush=True)
                except Exception as geo_err:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Could not geocode place_name '{request.place_name}': {geo_err}",
                    )
            if lat is None or lon is None:
                dam_meta = DAMS.get(request.dam_id)
                if dam_meta:
                    lat, lon = dam_meta["center"]
            if lat is None or lon is None:
                raise HTTPException(
                    status_code=400,
                    detail="use_live_data=True requires lat/lon, place_name, or a known dam_id.",
                )
            try:
                elevation_grid, bbox, crs, transform = fetch_dem_live(
                    lat=lat, lon=lon, volume_m3=request.volume_m3
                )
                roads_geojson, villages, shelters = fetch_osm_live(bbox=bbox)
                data_source = "live_fetch"
            except Exception as live_err:
                if request.require_live_data:
                    # Testing mode: surface the real failure instead of masking it.
                    raise HTTPException(
                        status_code=502,
                        detail=f"Live data fetch failed (require_live_data=True, no fallback used): {live_err}",
                    )
                # Never let a flaky network/API take the whole demo down --
                # fall back to the offline dataset for this dam_id if we
                # have one, and say plainly in the response that we did.
                print(f"[Live Fetch Warning] {live_err} -- falling back to local dataset", flush=True)
                elevation_grid, bbox, crs, transform = fetch_dem_dataset(dam_id=request.dam_id)
                roads_geojson, villages, shelters = fetch_osm_dataset(
                    dam_id=request.dam_id, bbox=bbox
                )
                data_source = f"local_fallback (live fetch failed: {live_err})"
        else:
            elevation_grid, bbox, crs, transform = fetch_dem_dataset(dam_id=request.dam_id)
            roads_geojson, villages, shelters = fetch_osm_dataset(
                dam_id=request.dam_id, bbox=bbox
            )

        rows, cols = elevation_grid.shape
        if request.lat is not None and request.lon is not None:
            # Live-fetch case with an explicit, possibly-unknown location.
            breach_r, breach_c = latlon_to_rowcol(transform, request.lat, request.lon, rows, cols)
            center_lat_for_dx = request.lat
        else:
            dam_meta = DAMS.get(request.dam_id)
            if dam_meta:
                lat, lon = dam_meta["center"]
                breach_r, breach_c = latlon_to_rowcol(transform, lat, lon, rows, cols)
                center_lat_for_dx = lat
            else:
                # Unknown dam_id (not in our config) -- fall back to grid
                # center rather than a corner, so at least it's a sane default.
                breach_r, breach_c = rows // 2, cols // 2
                center_lat_for_dx = (bbox[0] + bbox[2]) / 2

        real_dx = transform_to_dx_meters(transform, center_lat_for_dx)
        print(
            f"[Physics] Real pixel spacing for {request.dam_id}: {real_dx:.1f} m (was hardcoded to 30.0)",
            flush=True,
        )

        flood_timeseries = run_simulation(

            elevation_grid=elevation_grid,
            bbox=bbox,
            breach_r=breach_r,
            breach_c=breach_c,
            breach_depth=15.0,
            breach_width_m=request.breach_width_m,
            volume_m3=request.volume_m3,
            target_minutes=[0, 15, 30],
            dt=2.0,
            dx=real_dx,
        )

        return {
            "status": "success",
            "dam_selected": request.dam_id,
            "data_source": data_source,
            "grid_metadata": {
                "rows": elevation_grid.shape[0],
                "cols": elevation_grid.shape[1],
                "cell_size_m": real_dx,
                "bbox": bbox,
                "crs": crs,
                "breach_cell": [breach_r, breach_c],
            },
            "villages": villages,
            "shelters": shelters,
            "roads_geojson": roads_geojson,
            "flood_timeseries": flood_timeseries,
        }

    except HTTPException:
        raise  # already a proper, intentional error response -- pass it through as-is
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Simulation Engine Error: {str(e)}"
        )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)