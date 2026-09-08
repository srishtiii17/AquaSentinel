import requests
import time

BASE_URL = "http://127.0.0.1:8000"


def run_test(label, payload):
    print(f"\n=== {label} ===")
    t0 = time.time()
    try:
        r = requests.post(f"{BASE_URL}/simulate", json=payload, timeout=180)
    except requests.exceptions.ConnectionError:
        print("Could not connect -- is main.py running?")
        return
    elapsed = time.time() - t0

    print("HTTP status:", r.status_code)
    print("Time taken (s):", round(elapsed, 1))

    if r.status_code != 200:
        print("Error body:", r.text[:500])
        return

    print("Response size (KB):", round(len(r.content) / 1024, 1))
    print("Response size (MB):", round(len(r.content) / 1024 / 1024, 2))

    data = r.json()
    print("data_source:", data.get("data_source"))
    print("grid rows/cols:", data["grid_metadata"]["rows"], data["grid_metadata"]["cols"])
    print("cell_size_m:", round(data["grid_metadata"]["cell_size_m"], 1))
    print("villages found:", len(data.get("villages", [])))
    print("shelters found:", len(data.get("shelters", [])))

    ts = data["flood_timeseries"]
    print("timesteps:", [t["timestep_min"] for t in ts])
    print("max_depth_m per step:", [round(t["max_depth_m"], 2) for t in ts])


# --- 1. Offline / local backup data (should always work, no internet needed) ---
run_test(
    "OFFLINE - khadakwasla (local real backup data)",
    {
        "dam_id": "khadakwasla",
        "breach_width_m": 100,
        "volume_m3": 1e8,
        "use_live_data": False,
    },
)

# --- 2. Live data for a known preset dam ---
run_test(
    "LIVE - khadakwasla (fetched fresh from OpenTopography/Copernicus + OSM)",
    {
        "dam_id": "khadakwasla",
        "breach_width_m": 100,
        "volume_m3": 1e8,
        "use_live_data": True,
        "require_live_data": True,
    },
)

# --- 3. Live data for ANY dam, by name (tests geocoding too) ---
run_test(
    "LIVE - any dam by name (Hirakud)",
    {
        "dam_id": "custom",
        "place_name": "Hirakud Dam, Odisha",
        "breach_width_m": 100,
        "volume_m3": 1e8,
        "use_live_data": True,
        "require_live_data": True,
    },
)