"""
Diagnostic: measure the ACTUAL simulated flood arrival time at Pune, from
a Khadakwasla breach (NOT Panshet -- Panshet is 50km from Pune, beyond
fetch_dem_live's hard 25km radius cap; Khadakwasla is only ~21km away and
is what the historical record says actually caused Pune's 1961 flooding).

Historical target: real sources disagree on Khadakwasla's exact breach
time (7:30am per Wikipedia vs. 2:30am per one detailed eyewitness blog
account) -- so instead of a single false-precise number, we validate
against a WIDE bracket: 1-7 hours from breach to serious flooding in
central Pune.

Run this on your machine (needs the real fetched DEM for khadakwasla --
add it to dam_config.py first, see below).

    python debug_khadakwasla_arrival.py

Expect a long runtime: this checks out to 8 simulated hours on a real DEM.
"""
import numpy as np

from dam_config import DAMS
from fetch_dem import fetch_dem_dataset, fetch_dem_live, latlon_to_rowcol, transform_to_dx_meters
from physics_engine import run_simulation

DAM_ID = "khadakwasla"
USE_LIVE = True  # True: fetch fresh (needed first time, since there's no local backup yet)
FLOOD_DEPTH_THRESHOLD_M = 0.10

HISTORICAL_ARRIVAL_MIN_LOW = 1 * 60    # 1 hour (fast case: 7:30am breach)
HISTORICAL_ARRIVAL_MIN_HIGH = 7 * 60   # 7 hours (slow case: 2:30am breach)

# volume_m3 here is used ONLY to widen fetch_dem_live's search radius
# enough to reach Pune (21km away) -- it is NOT Khadakwasla's real
# reservoir capacity (that's ~3.41e8 m3). fetch_dem_live's radius formula
# caps out at 25km no matter how large this number gets, so this is safely
# oversized on purpose, just to guarantee the fetched area covers Pune.
FETCH_RADIUS_VOLUME_M3 = 5e9

# Central Pune, near the Mutha river / areas named in eyewitness accounts
# (Apte Road, Deccan Gymkhana). Adjust if you have a more precise point.
PUNE_LAT = 18.5204
PUNE_LON = 73.8567


def main():
    dam_lat, dam_lon = DAMS[DAM_ID]["center"]

    if USE_LIVE:
        elevation_grid, bbox, crs, transform = fetch_dem_live(
            lat=dam_lat, lon=dam_lon, volume_m3=FETCH_RADIUS_VOLUME_M3
        )
    else:
        elevation_grid, bbox, crs, transform = fetch_dem_dataset(dam_id=DAM_ID)

    rows, cols = elevation_grid.shape
    dx_m = transform_to_dx_meters(transform, dam_lat)
    print(f"Grid: {rows}x{cols}, dx={dx_m:.1f}m, bbox={bbox}")

    breach_r, breach_c = latlon_to_rowcol(transform, dam_lat, dam_lon, rows, cols)
    print(f"Breach cell (Khadakwasla): ({breach_r}, {breach_c})")

    target_r, target_c = latlon_to_rowcol(transform, PUNE_LAT, PUNE_LON, rows, cols)
    print(f"Pune target cell: ({target_r}, {target_c})")

    dist_cells = np.sqrt((target_r - breach_r) ** 2 + (target_c - breach_c) ** 2)
    dist_km = dist_cells * dx_m / 1000
    print(f"Straight-line distance Khadakwasla -> Pune target: {dist_km:.2f} km")
    if dist_km > 30 or dist_km < 10:
        print(
            f"  NOTE: real distance is ~21km -- {dist_km:.1f}km suggests the target "
            f"point may be near/outside the fetched bbox. Check PUNE_LAT/PUNE_LON "
            f"fall inside: {bbox}"
        )
    print()

    fine_minutes = list(range(0, 481, 10))  # 0 to 480 min (8 hours), every 10 min

    print(f"Running simulation with {len(fine_minutes)} snapshots (0-480 min, every 10 min).")
    print("Expect a long runtime on a large real grid.\n")

    time_series = run_simulation(
        elevation_grid=elevation_grid,
        bbox=bbox,
        breach_r=breach_r,
        breach_c=breach_c,
        breach_depth=15.0,
        breach_width_m=100.0,
        volume_m3=3.41e8,  # Khadakwasla's REAL capacity, used correctly here for the physics
        target_minutes=fine_minutes,
        dt=2.0,
        dx=dx_m,
    )

    print("\n--- Depth at Pune target cell over time ---")
    arrival_min = None
    for snap in time_series:
        stride = snap.get("grid_stride", 1)
        r_small, c_small = target_r // stride, target_c // stride
        depth_grid = np.array(snap["depth_grid"])
        r_small = min(r_small, depth_grid.shape[0] - 1)
        c_small = min(c_small, depth_grid.shape[1] - 1)
        depth_here = depth_grid[r_small, c_small]
        flag = ""
        if arrival_min is None and depth_here >= FLOOD_DEPTH_THRESHOLD_M:
            arrival_min = snap["timestep_min"]
            flag = "  <-- FIRST ARRIVAL"
        print(f"t={snap['timestep_min']:>4} min ({snap['timestep_min']/60:>4.1f} hr)   depth={depth_here:.3f} m{flag}")

    print()
    low_hr, high_hr = HISTORICAL_ARRIVAL_MIN_LOW / 60, HISTORICAL_ARRIVAL_MIN_HIGH / 60
    if arrival_min is None:
        print(f"RESULT: never exceeded {FLOOD_DEPTH_THRESHOLD_M}m at Pune's target cell within 8 hours.")
        print(f"Historical window: {low_hr:.0f}-{high_hr:.0f} hours -- this is a genuine under-flooding "
              f"finding, or a placement issue (check the distance sanity check above).")
    else:
        arrival_hr = arrival_min / 60
        print(f"RESULT: first exceeded {FLOOD_DEPTH_THRESHOLD_M}m at t={arrival_min} min ({arrival_hr:.1f} hr).")
        print(f"Historical window: {low_hr:.0f}-{high_hr:.0f} hours.")
        if low_hr <= arrival_hr <= high_hr:
            print("Falls WITHIN the plausible historical window.")
        elif arrival_hr < low_hr:
            print(f"FASTER than the historical window by {low_hr - arrival_hr:.1f}+ hours.")
        else:
            print(f"SLOWER than the historical window by {arrival_hr - high_hr:.1f}+ hours.")


if __name__ == "__main__":
    main()