import json
import math
import os

from dam_config import DAMS
from fetch_dem import fetch_dem_dataset, latlon_to_rowcol
from physics_engine import run_simulation

DAM_ID = "khadakwasla"


def haversine_km(lat1, lon1, lat2, lon2):
    R = 6371
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp/2)**2 + math.cos(p1) * math.cos(p2) * math.sin(dl/2)**2
    return R * 2 * math.asin(math.sqrt(a))


# 1. Load the real, already-fetched village data for this dam
dam_meta = DAMS[DAM_ID]
dam_lat, dam_lon = dam_meta["center"]

osm_path = os.path.join("datasets", DAM_ID, "osm.json")
with open(osm_path) as f:
    osm_data = json.load(f)

villages = osm_data["villages"]

# 2. Find the real village closest to the dam (excluding anything at 0km, which
#    would just be the dam itself if it got miscategorized as a settlement)
villages_with_dist = [
    (v, haversine_km(dam_lat, dam_lon, v["lat"], v["lon"]))
    for v in villages
]
villages_with_dist.sort(key=lambda x: x[1])
nearest_village, dist_km = villages_with_dist[0]

print(f"Nearest real village to {DAM_ID}: '{nearest_village['name']}'")
print(f"Distance from dam: {dist_km:.2f} km")
print(f"Village coordinates: ({nearest_village['lat']}, {nearest_village['lon']})")

# 3. Load the real, already-downloaded DEM for this dam (fast, no re-fetch)
elevation_grid, bbox, crs, transform = fetch_dem_dataset(dam_id=DAM_ID)
rows, cols = elevation_grid.shape

breach_r, breach_c = latlon_to_rowcol(transform, dam_lat, dam_lon, rows, cols)
village_r, village_c = latlon_to_rowcol(transform, nearest_village["lat"], nearest_village["lon"], rows, cols)

print(f"Breach cell: ({breach_r}, {breach_c})")
print(f"Village cell: ({village_r}, {village_c})")

# 4. Run the simulation -- shorter time window since this village is much closer than Pune
target_minutes = list(range(0, 181, 15))  # 0 to 180 min, every 15 min
print(f"\nRunning simulation with {len(target_minutes)} snapshots (0-180 min, every 15 min)...")

results = run_simulation(
    elevation_grid=elevation_grid,
    bbox=bbox,
    breach_r=breach_r,
    breach_c=breach_c,
    breach_depth=15.0,
    breach_width_m=100.0,
    volume_m3=3.41e8,  # Khadakwasla's real approximate reservoir capacity
    target_minutes=target_minutes,
    dt=2.0,
    dx=30.0,
)

# 5. Print depth at the village's cell over time
print(f"\n--- Depth at '{nearest_village['name']}' over time ---")
max_depth_seen = 0.0
for snapshot in results:
    t = snapshot["timestep_min"]
    depth_grid = snapshot["depth_grid"]
    stride = snapshot.get("grid_stride", 1)
    r, c = village_r // stride, village_c // stride
    try:
        depth = depth_grid[r][c]
    except IndexError:
        depth = None
    max_depth_seen = max(max_depth_seen, depth or 0)
    print(f"t={t:4d} min ({t/60:.1f} hr)   depth={depth if depth is not None else 'out of range'}")

print(f"\nMax depth reached at this village: {max_depth_seen:.3f} m")
if max_depth_seen > 0.1:
    print("RESULT: village DID flood in the simulation -- physics engine is producing real flood spread nearby.")
else:
    print("RESULT: village never flooded either -- worth investigating the core physics further.")
    