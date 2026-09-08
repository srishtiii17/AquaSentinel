import os
import json
import rasterio

from dam_config import DAMS
from fetch_dem import fetch_dem_live
from fetch_osm import fetch_osm_live

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def save_real_backup(dam_id, config):
    """
    Returns a dict recording exactly what succeeded/failed for this dam,
    instead of just letting an exception propagate up and get lumped into
    one generic "FAILED" line -- DEM and OSM are independent fetches and
    can fail separately (this happened for real: Hirakud's DEM succeeded
    while its OSM fetch failed on a flaky Overpass server).
    """
    result = {"dam_id": dam_id, "dem_ok": False, "osm_ok": False, "error": None}
    folder = os.path.join(_BASE_DIR, "datasets", dam_id)
    os.makedirs(folder, exist_ok=True)
    lat, lon = config["center"]
    print(f"\n--- Fetching REAL backup data for {dam_id} ({config['name']}) ---")

    try:
        elevation, bbox, crs, transform = fetch_dem_live(lat=lat, lon=lon, volume_m3=1e8)
        dem_path = os.path.join(folder, "dem.tif")
        with rasterio.open(
            dem_path, "w", driver="GTiff",
            height=elevation.shape[0], width=elevation.shape[1],
            count=1, dtype=elevation.dtype, crs=crs, transform=transform,
        ) as dst:
            dst.write(elevation, 1)
        print(f"[{dam_id}] Saved REAL DEM: {dem_path} ({elevation.shape[0]}x{elevation.shape[1]})")
        result["dem_ok"] = True
    except Exception as e:
        print(f"[{dam_id}] DEM fetch FAILED: {e}")
        result["error"] = f"DEM: {e}"
        return result  # can't fetch OSM sensibly without a bbox from the DEM step

    try:
        roads_geojson, villages, shelters = fetch_osm_live(bbox=bbox)
        osm_path = os.path.join(folder, "osm.json")
        with open(osm_path, "w") as f:
            json.dump(
                {"roads_geojson": roads_geojson, "villages": villages, "shelters": shelters},
                f, indent=2,
            )
        print(f"[{dam_id}] Saved REAL OSM data: {osm_path} ({len(villages)} villages, {len(shelters)} shelters)")
        result["osm_ok"] = True
    except Exception as e:
        print(f"[{dam_id}] OSM fetch FAILED: {e}")
        result["error"] = f"OSM: {e}"

    return result


if __name__ == "__main__":
    results = [save_real_backup(dam_id, config) for dam_id, config in DAMS.items()]

    print("\n" + "=" * 50)
    print("SUMMARY")
    print("=" * 50)
    all_ok = True
    for r in results:
        status = "OK" if (r["dem_ok"] and r["osm_ok"]) else "INCOMPLETE"
        if status == "INCOMPLETE":
            all_ok = False
        print(f"  {r['dam_id']:12s} DEM={'OK' if r['dem_ok'] else 'FAIL':4s}  "
              f"OSM={'OK' if r['osm_ok'] else 'FAIL':4s}  -> {status}"
              + (f"  ({r['error']})" if r["error"] else ""))

    print()
    if all_ok:
        print("Done. datasets/ now holds REAL data as the permanent offline "
              "fallback for ALL dams. Do NOT run build_datasets.py again -- "
              "it will overwrite these with synthetic fake data.")
    else:
        print("INCOMPLETE -- one or more dams above are missing real DEM "
              "and/or OSM data. Re-run this script to retry just those "
              "(dams that already succeeded will just show a fast cache "
              "hit and won't be re-downloaded). Do NOT treat datasets/ as "
              "a complete, reliable offline fallback until every dam shows OK.")